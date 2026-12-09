import logging
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery

from app.bot import actions, ask, language, modes, results, ui, voice
from app.bot.api_client import ApiClient, BotApiError
from app.bot.messages import (
    CARD_MAX,
    GREETINGS,
    NO_RETRY,
    THANKS,
    Raw,
    can_retry,
    card_text,
    error_line,
    lang,
    t,
    tg_len,
)

log = logging.getLogger("macalla.bot")
router = Router()

# The video text and the card are read while a note is being typed, and the prompt's own Cancel ends the input itself.
# "vs" and "vc" decide about the input themselves.
KEEP_INPUT = {"tv", "kv", "cx", "vs", "vc"}
# After any other button the message no longer shows the note screen or the card that a note change would redraw.
NOTE_ACTIONS = {"nt", "na", "nw", "ne", "nd", "nu", "tv", "kv"}


class Ctx:
    def __init__(self, cq: CallbackQuery, cb: ui.Cb, api: ApiClient, bot, state: FSMContext, store):
        self.cq, self.cb, self.api, self.bot, self.state, self.store = cq, cb, api, bot, state, store
        self.tg = cq.from_user.id
        self.chat, self.msg = cq.message.chat.id, cq.message.message_id
        self.screen = (self.chat, self.msg)
        self.answered = False

    async def ack(self, text: str | None = None) -> None:
        if not self.answered:
            self.answered = True
            try:
                await self.cq.answer(text)
            # Telegram rejects an answer to an old query; the message edit has already told the user.
            except TelegramBadRequest:
                pass

    def has_button(self, action: str) -> bool:
        rows = getattr(getattr(self.cq.message, "reply_markup", None), "inline_keyboard", None) or []
        return any(f":{action}:" in (getattr(b, "callback_data", None) or "") for r in rows for b in r)

    async def back(self) -> bool:
        """Tell whether a card in this message needs the way back to results."""
        # The button itself still tells it for a message too old to be remembered.
        return self.has_button("bk") or await ui.from_results(self.state, self.chat, self.msg)

    async def show_gone(self) -> None:
        await ui.edit(self.bot, self.chat, self.msg, t(lang(), "gone", id=self.cb.v), ui.gone_kb(await self.back()))

    async def video(self) -> dict | None:
        """Return the current record, or None after showing it as deleted in the message and a toast."""
        try:
            return await self.api.get_video(self.tg, self.cb.v)
        except BotApiError as e:
            if e.code != "not_found":
                raise
            await self.ack(t(lang(), "toast_gone"))
            await self.show_gone()
            return None

    async def done_video(self) -> dict | None:
        """Like video(), but also None, with a toast, while notes and tags cannot be changed."""
        v = await self.video()
        if v and (problem := ui.not_ready(v)):
            await self.ack(problem)
            return None
        return v


async def a_redraw(c: Ctx) -> None:
    v = await c.video()
    if v:
        await ui.show_card(c.bot, c.chat, c.msg, v, back=await c.back())


async def a_text(c: Ctx) -> None:
    v = await c.video()
    if not v:
        return
    transcript, vid = v.get("transcript"), v["id"]
    if not transcript:
        await c.ack(t(lang(), "toast_no_text", id=vid))
        return
    caption = t(lang(), "transcript_caption", id=vid)
    if tg_len(caption) + 1 + tg_len(transcript) <= CARD_MAX:
        await c.cq.message.answer(t(lang(), "transcript", id=vid, text=transcript), reply_markup=ui.video_kb(vid))
    else:
        document = BufferedInputFile(transcript.encode(), filename=f"video-{vid}.txt")
        await c.cq.message.answer_document(document, caption=caption, reply_markup=ui.video_kb(vid))


async def a_tags(c: Ctx) -> None:
    v = await c.done_video()
    if v:
        await actions.open_tags(c.cq.message, c.bot, c.state, v, c.screen)


async def a_tags_remove(c: Ctx) -> None:
    v = await c.done_video()
    if not v:
        return
    names = ui.tag_names(v)
    # The message id ties the button indexes to this keyboard: another screen may have fixed a different list.
    await c.state.update_data(tags={"vid": v["id"], "names": names, "msg": c.msg})
    await ui.edit(c.bot, c.chat, c.msg, t(lang(), "tags_remove", id=v["id"]), ui.remove_kb(v["id"], names, set(names)))


async def a_tag(c: Ctx, remove: bool) -> None:
    data = (await c.state.get_data()).get("tags")
    if not data or data["vid"] != c.cb.v or data.get("msg") != c.msg or c.cb.i >= len(data["names"]):
        # The state is lost after a restart or belongs to another message, so rebuild the screen.
        await a_tags(c)
        return
    v = await c.done_video()
    if not v:
        return
    name = data["names"][c.cb.i]
    try:
        v2 = await c.api.patch_tags(c.tg, v["id"], [] if remove else [name], [name] if remove else [])
    except BotApiError as e:
        if e.code != "invalid_tags":
            raise
        await c.ack(t(lang(), "toast_tag_limit"))
        return
    # A toast is plain text, so the name must not be escaped.
    await c.ack(t(lang(), "toast_tag_removed" if remove else "toast_tag_restored", tag=Raw(name)))
    await ui.edit(c.bot, c.chat, c.msg, t(lang(), "tags_remove", id=v["id"]),
                  ui.remove_kb(v["id"], data["names"], set(ui.tag_names(v2)), c.cb.i if remove else None))


async def _back_to_card(c: Ctx, v: dict) -> None:
    await ui.show_card(c.bot, c.chat, c.msg, v, back=await c.back())
    # A note returned later must still update this card.
    await ui.remember_view(c.state, v["id"], c.chat, c.msg, "card")


async def a_tags_done(c: Ctx) -> None:
    screens = (await c.state.get_data()).get("tag_screens") or {}
    await c.state.update_data(tags=None, tag_screens={k: x for k, x in screens.items() if x != [c.chat, c.msg]})
    v = await c.video()
    if v:
        await _back_to_card(c, v)


async def a_share(c: Ctx) -> None:
    v = await c.video()
    if v:
        await ui.edit_markup(c.bot, c.chat, c.msg, ui.share_kb(v, back=await c.back()))


async def a_note(c: Ctx) -> None:
    v = await c.done_video()
    if v:
        await actions.open_note(c.cq.message, c.bot, c.state, v, c.screen)


async def a_input(c: Ctx, kind: str, ask: str) -> None:
    v = await c.done_video()
    if not v:
        return
    if kind == "note":
        await ui.remember_view(c.state, v["id"], c.chat, c.msg, "note")
    else:
        # An input started over from the expiry notice must still find the tags screen it came from.
        screens = {**((await c.state.get_data()).get("tag_screens") or {}), str(v["id"]): [c.chat, c.msg]}
        await c.state.update_data(tag_screens=dict(list(screens.items())[-ui.MAX_VIEWS:]))
    await modes.start_input(c.cq.message, c.bot, c.state, kind, v["id"], ask, c.screen)


async def a_search_text(c: Ctx) -> None:
    question = await ask.remembered(c.state, c.chat, c.msg)
    if question:
        await _results(c, question)
    else:
        await actions.open_find(c.cq.message, c.state, c.bot)


async def a_write_again(c: Ctx) -> None:
    prompt = ui.ASKS[c.cb.i]
    if prompt == "ask_ask":
        await actions.open_ask(c.cq.message, c.api, c.bot, c.state, c.tg, None)
        return
    v = await c.done_video()
    if not v:
        return
    # A first note may have been written meanwhile, and asking for one again would overwrite it.
    if prompt == "note_ask":
        await actions.open_note(c.cq.message, c.bot, c.state, v)
        return
    kind = "tag" if prompt == "tag_ask" else "note"
    screen = ((await c.state.get_data()).get("tag_screens") or {}).get(str(v["id"])) if kind == "tag" else None
    if screen:
        # Another video's tags screen may have been opened since, and only the current one is redrawn.
        await c.state.update_data(tags={"vid": v["id"], "names": ui.tag_names(v)})
    await modes.start_input(c.cq.message, c.bot, c.state, kind, v["id"], prompt, screen)


async def a_note_done(c: Ctx) -> None:
    v = await c.video()
    if v:
        await _back_to_card(c, v)


async def a_erase(c: Ctx) -> None:
    async with modes.user_lock(c.state, f"note:{c.cb.v}"):
        await _erase(c)


async def _erase(c: Ctx) -> None:
    v = await c.done_video()
    if not v:
        return
    vid, old = v["id"], v.get("user_note")
    if old:
        status = await ui.try_answer(c.cq.message, t(lang(), "note_erasing"))
        try:
            v = await c.api.patch_note(c.tg, vid, None)
        except Exception as e:
            log.warning("note erase failed: %s", type(e).__name__)
            await ui.report(c.cq.message, c.bot, status, t(lang(), "note_change_failed", id=vid), ui.video_kb(vid))
            return
        ver = await modes.remember_note(c.store, c.tg, vid, old)
        await ui.report(c.cq.message, c.bot, status, t(lang(), "note_erased", id=vid), ui.restore_kb(vid, ver))
    await ui.try_edit(c.bot, c.chat, c.msg, ui.note_text(v), ui.note_kb(v))
    await ui.remember_view(c.state, vid, c.chat, c.msg, "note")


async def a_restore(c: Ctx) -> None:
    tap = modes.user_lock(c.state, f"restore:{c.cb.v}")
    # A second tap during a return would store the returned note as the previous one and lose the other.
    if tap.locked():
        return
    async with tap, modes.user_lock(c.state, f"note:{c.cb.v}"):
        await _restore(c)


async def _restore(c: Ctx) -> None:
    prev = await c.store.get_prev_note(c.tg, c.cb.v)
    if not prev or prev["ver"] != c.cb.i:
        await c.ack(t(lang(), "note_prev_gone"))
        await ui.edit_markup(c.bot, c.chat, c.msg, ui.video_kb(c.cb.v))
        return
    v = await c.video()
    if not v:
        return
    vid = v["id"]
    try:
        v2 = await c.api.patch_note(c.tg, vid, prev["note"])
    except BotApiError as e:
        log.warning("note return failed: status=%s code=%s", e.status, e.code)
        await c.ack(t(lang(), "note_change_failed", id=vid))
        return
    ver = await modes.remember_note(c.store, c.tg, vid, v.get("user_note"))
    await ui.report(c.cq.message, c.bot, c.cq.message, t(lang(), "note_restored", id=vid), ui.restore_kb(vid, ver))
    await ui.redraw_view(c.bot, c.state, v2)


async def a_cancel(c: Ctx) -> None:
    prompt = ui.CANCELS[c.cb.i]
    kind = prompt.split("_")[0]
    m = await modes.get_mode(c.state)
    outcome = "dead"
    if m and m["kind"] == kind and m["msg"] == c.msg:
        await modes.end_mode(c.state)
        if time.time() <= m["deadline"]:
            outcome = "cancel"
    # A search has nothing that could be lost, so a late Cancel reads like a timely one.
    if kind == "search":
        outcome = "cancel"
    if kind == "search":
        markup = None
    else:
        markup = ui.video_kb(c.cb.v) if outcome == "cancel" else ui.again_kb(c.cb.v, prompt)
    # Edit in every case: a prompt whose mode is long gone must close too.
    await ui.edit(c.bot, c.chat, c.msg, t(lang(), f"{kind}_{outcome}"), markup)


async def a_delete_preview(c: Ctx) -> None:
    v = await c.video()
    if v:
        await actions.open_delete(c.cq.message, c.bot, v, c.screen)


async def a_delete_cancel(c: Ctx) -> None:
    v = await c.video()
    if v:
        await c.ack(t(lang(), "toast_delete_cancel"))
        await _back_to_card(c, v)


async def a_delete(c: Ctx) -> None:
    try:
        await c.api.delete_video(c.tg, c.cb.v)
    except BotApiError as e:
        if e.code != "not_found":
            raise
    await c.ack(t(lang(), "toast_deleted", id=c.cb.v))
    await c.show_gone()


async def a_retry(c: Ctx) -> None:
    v = await c.video()
    if not v:
        return
    # The API accepts a retry of a video that is over the limits, so an old button is refused here.
    if v.get("status") == "error" and not can_retry(v):
        await c.ack(error_line(lang(), v) if v.get("error_reason") in NO_RETRY else t(lang(), "toast_retry_limit"))
        await ui.show_card(c.bot, c.chat, c.msg, v, back=await c.back())
        return
    try:
        await c.api.retry_video(c.tg, c.cb.v)
    except BotApiError as e:
        if e.code == "not_found":
            # This call turns the message into the deleted notice.
            await c.video()
            return
        if e.code in ("retry_limit", "not_retryable"):
            await c.ack(ui.error_text(e, c.cb.v))
            await a_redraw(c)
            return
        raise
    await c.store.forget_msg(c.chat, c.cb.v)
    await c.ack(t(lang(), "toast_retried"))
    if await ui.edit(c.bot, c.chat, c.msg, t(lang(), "accepted", id=c.cb.v), None):
        await c.store.set_msg(c.cb.v, c.chat, c.msg, back=await c.back())


async def _results(c: Ctx, q: str | None, offset: int = 0, errors: bool = False, processing: bool = False) -> None:
    await results.show_results(c.bot, c.api, c.state, c.tg, c.chat, c.msg, q, offset, errors=errors,
                               processing=processing)


async def _tag_index(c: Ctx, offset: int = 0) -> None:
    await results.show_tag_index(c.bot, c.api, c.state, c.tg, c.chat, c.msg, offset)


async def _tag_list(c: Ctx, view: dict, tag: str, offset: int = 0) -> None:
    await results.show_tag(c.bot, c.api, c.state, c.tg, c.chat, c.msg, view, tag, offset)


async def _list_view(c: Ctx) -> dict:
    """Return the list this message shows, or for a message too old to be remembered the last list opened."""
    view = await results.list_view(c.state, c.chat, c.msg)
    return view or (await c.state.get_data()).get("search") or {}


async def _tag_view(c: Ctx) -> dict | None:
    """Return what the tag buttons of this message refer to, or None after saying that they are out of date."""
    view = await results.list_view(c.state, c.chat, c.msg)
    if not view:
        await c.ack(t(lang(), "toast_stale_search"))
    return view


async def a_page(c: Ctx) -> None:
    if c.cb.v == results.PAGE_OF_TAG:
        view = await results.list_view(c.state, c.chat, c.msg)
        if view and view.get("tag"):
            await _tag_list(c, view, view["tag"], c.cb.i)
        # A list opened from the tag screen can start over there once its tag is no longer remembered.
        elif c.has_button("tb"):
            await _tag_index(c)
        else:
            await c.ack(t(lang(), "toast_stale_search"))
        return
    errors, processing = c.cb.v == 1, c.cb.v == 3
    q = None if errors or processing else (await _list_view(c)).get("q")
    await _results(c, q, c.cb.i, errors, processing)


async def a_open_tag(c: Ctx) -> None:
    view = await results.list_view(c.state, c.chat, c.msg)
    if not view or "tags_at" not in view:
        await _tag_index(c)
        return
    # The names of another page may already be stored while this keyboard is still on screen.
    if view["tags_at"] != c.cb.v or c.cb.i >= len(view["names"]):
        await _tag_index(c, c.cb.v)
        return
    await _tag_list(c, view, view["names"][c.cb.i])


async def a_to_tags(c: Ctx) -> None:
    # The last list opened may belong to another message, so a forgotten one starts at the first page.
    view = await results.list_view(c.state, c.chat, c.msg) or {}
    await _tag_index(c, view.get("tags_at", 0))


async def a_tag_results(c: Ctx) -> None:
    view = await _tag_view(c)
    if not view:
        return
    if c.cb.i >= len(view.get("names") or []):
        await c.ack(t(lang(), "toast_stale_search"))
        return
    await _tag_list(c, view, view["names"][c.cb.i])


async def a_to_search(c: Ctx) -> None:
    view = await _tag_view(c)
    if view:
        await _results(c, view["q"], view["offset"])


async def a_search_word(c: Ctx) -> None:
    await _results(c, (THANKS + GREETINGS)[c.cb.i])


async def a_open(c: Ctx) -> None:
    v = await c.video()
    if v:
        await ui.remember_results(c.state, c.chat, c.msg)
        await ui.show_card(c.bot, c.chat, c.msg, v, back=True)


async def a_send_card(c: Ctx) -> None:
    # The pressed message must stay as it is, so even a deleted video only gets a toast.
    try:
        v = await c.api.get_video(c.tg, c.cb.v)
    except BotApiError as e:
        if e.code != "not_found":
            raise
        await c.ack(t(lang(), "toast_gone"))
        return
    await c.cq.message.answer(card_text(lang(), v), reply_markup=ui.card_kb(v))


async def a_back(c: Ctx) -> None:
    view = await _list_view(c)
    if view.get("tag"):
        await _tag_list(c, view, view["tag"], view["tag_offset"])
        return
    await _results(c, view.get("q"), view.get("offset", 0), view.get("errors", False), view.get("processing", False))


# "mo", "ls" and "tt" come from keyboards that are no longer sent; they redraw the current screen.
_ACTIONS = {
    "mo": a_redraw, "ls": a_redraw, "tv": a_text, "sh": a_share,
    "tg": a_tags, "tt": a_tags, "tm": a_tags_remove, "tx": lambda c: a_tag(c, True), "tr": lambda c: a_tag(c, False),
    "td": a_tags_done, "ta": lambda c: a_input(c, "tag", "tag_ask"),
    "nt": a_note, "na": lambda c: a_input(c, "note", "note_append"), "nw": lambda c: a_input(c, "note", "note_replace"),
    "ne": a_erase, "nd": a_note_done, "nu": a_restore, "cx": a_cancel,
    "dl": a_delete_preview, "dn": a_delete_cancel, "dy": a_delete, "rt": a_retry,
    "pg": a_page, "fl": lambda c: _results(c, None, errors=c.cb.i == 1, processing=c.cb.i == 2), "ar": lambda c: _results(c, None), "op": a_open, "bo": a_send_card, "kv": a_send_card, "ag": a_write_again, "bk": a_back,
    "sw": a_search_word, "st": a_tag_results, "sb": a_to_search,
    "tl": lambda c: _tag_index(c, c.cb.i), "to": a_open_tag, "tb": a_to_tags,
    **dict.fromkeys(voice.BUTTONS, voice.press), "lg": language.press,
    "ak": lambda c: actions.ask_search(c.cq.message, c.api, c.bot, c.state, c.tg, c.screen),
    "aa": lambda c: actions.ask_again(c.cq.message, c.api, c.bot, c.state, c.tg, c.screen), "as": a_search_text,
}


@router.callback_query(F.data.startswith("m:"))
async def on_old_button(cq: CallbackQuery) -> None:
    await cq.answer(t(lang(), "toast_old_button"), show_alert=True)


@router.callback_query(ui.Cb.filter())
async def on_callback(cq: CallbackQuery, callback_data: ui.Cb, api: ApiClient, bot, state: FSMContext, store) -> None:
    # Telegram omits the message for inline queries and for messages too old to edit.
    if cq.message is None:
        await cq.answer()
        return
    c = Ctx(cq, callback_data, api, bot, state, store)
    handler = _ACTIONS.get(callback_data.a)
    try:
        if callback_data.a not in KEEP_INPUT:
            await modes.cancel_input(bot, state)
        if callback_data.a not in NOTE_ACTIONS:
            await ui.forget_view(state, c.chat, c.msg)
        if handler:
            await handler(c)
        # Answer after the work: a toast needs its result, and a failure must still show the error toast.
        await c.ack()
    except BotApiError as e:
        log.log(logging.ERROR if e.status in (400, 401, 403) else logging.WARNING, "callback failed: status=%s code=%s", e.status, e.code)
        await c.ack(ui.error_text(e, callback_data.v))
    # Answer even after a bug, otherwise the button keeps spinning.
    except Exception as e:
        log.error("callback crashed: %s", type(e).__name__)
        await c.ack(t(lang(), "err_internal"))
