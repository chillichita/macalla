import logging

from aiogram import Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from app.bot import modes, ui
from app.bot.api_client import ApiClient, BotApiError
from app.bot.links import MAX_LINKS
from app.bot.messages import DEFAULT_LANG, t
from app.config import settings

log = logging.getLogger("macalla.bot")
router = Router()


async def total_records(api: ApiClient, tg: int) -> int:
    return (await api.list_videos(tg, 1)).get("total", 0)


class Ctx:
    def __init__(self, cq: CallbackQuery, cb: ui.Cb, api: ApiClient, bot, state: FSMContext, store):
        self.cq, self.cb, self.api, self.bot, self.state, self.store = cq, cb, api, bot, state, store
        self.tg = cq.from_user.id
        self.chat, self.msg = cq.message.chat.id, cq.message.message_id
        self.answered = False

    async def ack(self, text: str | None = None) -> None:
        if not self.answered:
            self.answered = True
            try:
                await self.cq.answer(text)
            # Telegram rejects an answer to an old query; the message edit has already told the user.
            except TelegramBadRequest:
                pass

    def has_back(self) -> bool:
        rows = getattr(getattr(self.cq.message, "reply_markup", None), "inline_keyboard", None) or []
        return any(getattr(b, "callback_data", "") and ":bk" in (b.callback_data or "") for r in rows for b in r)

    async def video(self) -> dict | None:
        """Return the current record, or None after showing it as deleted in the message and a toast."""
        try:
            return await self.api.get_video(self.tg, self.cb.v)
        except BotApiError as e:
            if e.code != "not_found":
                raise
            await self.ack(t(DEFAULT_LANG, "toast_gone"))
            await ui.edit(self.bot, self.chat, self.msg, t(DEFAULT_LANG, "gone", id=self.cb.v), None)
            return None


async def a_more(c: Ctx, expanded: bool) -> None:
    v = await c.video()
    if v:
        await ui.edit_markup(c.bot, c.chat, c.msg, ui.card_kb(v, expanded=expanded, back=c.has_back()))


async def a_tags(c: Ctx) -> None:
    v = await c.video()
    if not v:
        return
    names = ui.tag_names(v)
    await c.state.update_data(tags={"vid": v["id"], "names": names})
    await ui.edit(c.bot, c.chat, c.msg, ui.tags_text(v["id"], names), ui.tags_kb(v["id"], names, set(names)))


async def a_toggle(c: Ctx) -> None:
    data = (await c.state.get_data()).get("tags")
    if not data or data["vid"] != c.cb.v or c.cb.i >= len(data["names"]):
        # The state is lost after a restart or for an old message, so rebuild the screen.
        await a_tags(c)
        return
    v = await c.video()
    if not v:
        return
    name, active = data["names"][c.cb.i], set(ui.tag_names(v))
    try:
        v2 = await (c.api.patch_tags(c.tg, v["id"], [], [name]) if name in active else c.api.patch_tags(c.tg, v["id"], [name], []))
    except BotApiError as e:
        if e.code != "invalid_tags":
            raise
        await c.ack(t(DEFAULT_LANG, "toast_tag_limit"))
        return
    await c.ack(t(DEFAULT_LANG, "toast_tag_removed" if name in active else "toast_tag_restored", tag=name))
    await ui.edit(c.bot, c.chat, c.msg, ui.tags_text(v["id"], data["names"]), ui.tags_kb(v["id"], data["names"], set(ui.tag_names(v2))))


async def a_tags_done(c: Ctx) -> None:
    await c.state.update_data(tags=None)
    m = await modes.get_mode(c.state)
    if m and m["kind"] == "tag" and m["vid"] == c.cb.v:
        await modes.end_mode(c.state)
        await modes.close_prompt(c.bot, m, "tag_cancel")
    v = await c.video()
    if v:
        await ui.show_card(c.bot, c.chat, c.msg, v)


async def a_prompt(c: Ctx, kind: str) -> None:
    v = await c.video()
    if not v:
        return
    key = "note_ask" if kind == "note" else "tag_ask"
    seconds = getattr(settings, modes.TIMEOUT[kind])
    sent = await c.cq.message.answer(t(DEFAULT_LANG, key, id=v["id"], s=seconds), reply_markup=ui.cancel_kb(v["id"], kind == "tag"))
    await modes.start_mode(c.bot, c.state, kind, v["id"], sent.chat.id, sent.message_id, ref=(c.chat, c.msg))


async def a_cancel(c: Ctx) -> None:
    kind = "tag" if c.cb.i else "note"
    m = await modes.get_mode(c.state)
    if m and m["kind"] == kind and m["msg"] == c.msg:
        await modes.end_mode(c.state)
    # Edit outside the condition: a prompt whose mode is long gone must close too.
    await ui.edit(c.bot, c.chat, c.msg, t(DEFAULT_LANG, f"{kind}_cancel"), None)


async def a_delete_preview(c: Ctx) -> None:
    v = await c.video()
    if v:
        await ui.edit(c.bot, c.chat, c.msg, ui.delete_text(v), ui.delete_kb(v["id"]))


async def a_delete_cancel(c: Ctx) -> None:
    v = await c.video()
    if v:
        await c.ack(t(DEFAULT_LANG, "toast_delete_cancel"))
        await ui.show_card(c.bot, c.chat, c.msg, v, back=c.has_back())


async def a_delete(c: Ctx) -> None:
    try:
        await c.api.delete_video(c.tg, c.cb.v)
    except BotApiError as e:
        if e.code != "not_found":
            raise
    await c.ack(t(DEFAULT_LANG, "toast_deleted", id=c.cb.v))
    await ui.edit(c.bot, c.chat, c.msg, t(DEFAULT_LANG, "gone", id=c.cb.v), None)


async def a_retry(c: Ctx) -> None:
    try:
        await c.api.retry_video(c.tg, c.cb.v)
    except BotApiError as e:
        if e.code == "not_found":
            # This call turns the message into the deleted notice.
            await c.video()
            return
        if e.code in ("retry_limit", "not_retryable"):
            await c.ack(t(DEFAULT_LANG, "toast_retry_limit"))
            v = await c.video()
            if v:
                await ui.edit_markup(c.bot, c.chat, c.msg, ui.card_kb(v))
            return
        raise
    await c.ack(t(DEFAULT_LANG, "toast_retried"))
    if await ui.edit(c.bot, c.chat, c.msg, t(DEFAULT_LANG, "accepted", id=c.cb.v), None):
        await c.store.set_msg(c.cb.v, c.chat, c.msg)


async def a_home(c: Ctx) -> None:
    await modes.end_mode(c.state)
    await ui.edit(c.bot, c.chat, c.msg, ui.home_text(await total_records(c.api, c.tg)), ui.home_kb())


async def a_how(c: Ctx) -> None:
    await ui.edit(c.bot, c.chat, c.msg, ui.how_text(MAX_LINKS), ui.back_kb())


async def a_find(c: Ctx) -> None:
    await ui.edit(c.bot, c.chat, c.msg, ui.find_text(), ui.back_kb())
    await modes.start_mode(c.bot, c.state, "search", 0, c.chat, c.msg)


async def a_page(c: Ctx) -> None:
    q = ((await c.state.get_data()).get("search") or {}).get("q")
    await ui.show_results(c.bot, c.api, c.state, c.tg, c.chat, c.msg, q, c.cb.i)


async def a_open(c: Ctx) -> None:
    v = await c.video()
    if v:
        await ui.show_card(c.bot, c.chat, c.msg, v, back=True)


async def a_back(c: Ctx) -> None:
    s = (await c.state.get_data()).get("search") or {}
    await ui.show_results(c.bot, c.api, c.state, c.tg, c.chat, c.msg, s.get("q"), s.get("offset", 0))


_ACTIONS = {
    "mo": lambda c: a_more(c, True), "ls": lambda c: a_more(c, False), "tg": a_tags, "tt": a_toggle, "td": a_tags_done,
    "ta": lambda c: a_prompt(c, "tag"), "nt": lambda c: a_prompt(c, "note"), "cx": a_cancel,
    "dl": a_delete_preview, "dn": a_delete_cancel, "dy": a_delete, "rt": a_retry,
    "hm": a_home, "hp": a_how, "fd": a_find, "pg": a_page, "op": a_open, "bk": a_back,
}


@router.callback_query(ui.Cb.filter())
async def on_callback(cq: CallbackQuery, callback_data: ui.Cb, api: ApiClient, bot, state: FSMContext, store) -> None:
    # Telegram omits the message for inline queries and for messages too old to edit.
    if cq.message is None:
        await cq.answer()
        return
    c = Ctx(cq, callback_data, api, bot, state, store)
    handler = _ACTIONS.get(callback_data.a)
    try:
        if handler:
            await handler(c)
        # Answer after the work: a toast needs its result, and a failure must still show the error toast.
        await c.ack()
    except BotApiError as e:
        log.log(logging.ERROR if e.status in (400, 401, 403) else logging.WARNING, "callback failed: status=%s code=%s", e.status, e.code)
        await c.ack(t(DEFAULT_LANG, "toast_error"))
    # Answer even after a bug, otherwise the button keeps spinning.
    except Exception as e:
        log.error("callback crashed: %s", type(e).__name__)
        await c.ack(t(DEFAULT_LANG, "toast_error"))
