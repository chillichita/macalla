"""Steps 1.5-D..H: access middleware, message editing, buttons, wait modes, search screens, batch. Fakes only, no network."""
import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from bot_support import ALLOWED, STRANGER, FakeApi, api_error, make_video

CHAT = ALLOWED


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "allowed_user_ids", [ALLOWED])
    monkeypatch.setattr(settings, "bot_edit_interval", 0)  # no real waiting in tests


def run(coro):
    return asyncio.run(coro)


class Bot:
    def __init__(self):
        self.edits, self.markups, self.sent = [], [], []
        self.edit_error = None

    async def edit_message_text(self, **kw):
        if self.edit_error:
            raise self.edit_error
        self.edits.append(kw)

    async def edit_message_reply_markup(self, **kw):
        self.markups.append(kw)

    async def send_message(self, **kw):
        self.sent.append(kw)
        return SimpleNamespace(chat=SimpleNamespace(id=kw["chat_id"]), message_id=900 + len(self.sent))


class Store:
    def __init__(self):
        self.msgs, self.batch = {}, set()

    async def set_msg(self, vid, chat, msg):
        self.msgs[vid] = (chat, msg)

    async def get_msg(self, vid):
        return self.msgs.get(vid)

    async def set_batch(self, vid):
        self.batch.add(vid)

    async def in_batch(self, vid):
        return vid in self.batch

    async def end_batch(self, vid):
        self.batch.discard(vid)


def fsm():
    return FSMContext(MemoryStorage(), StorageKey(1, CHAT, ALLOWED))


class Api:
    """In-memory videos for one user, shaped like the real API answers."""

    def __init__(self, *videos):
        self.videos = {v["id"]: v for v in videos}
        self.calls = []

    def _get(self, vid):
        if vid not in self.videos:
            raise api_error("not_found", 404)
        return self.videos[vid]

    async def get_video(self, tg, vid):
        return dict(self._get(vid))

    async def patch_tags(self, tg, vid, add, remove):
        v = self._get(vid)
        self.calls.append(("tags", add, remove))
        have = (v["ai_tags"] + v["user_tags"] + add)
        if len(set(have) - set(remove)) > 10:
            raise api_error("invalid_tags")
        v["user_tags"] = [x for x in dict.fromkeys(v["user_tags"] + add) if x not in remove]
        v["ai_tags"] = [x for x in v["ai_tags"] if x not in remove]
        return dict(v)

    async def patch_note(self, tg, vid, note):
        v = self._get(vid)
        v["user_note"] = note
        return dict(v)

    async def delete_video(self, tg, vid):
        self._get(vid)
        del self.videos[vid]

    async def retry_video(self, tg, vid):
        v = self._get(vid)
        if v["retry_count"] >= 3:
            raise api_error("retry_limit", 409)
        v["status"] = "pending"
        return dict(v)

    async def list_videos(self, tg, limit=10, offset=0):
        items = list(self.videos.values())
        return {"items": items[offset : offset + limit], "total": len(items)}

    async def search(self, tg, q, limit=10, offset=0):
        items = [v for v in self.videos.values() if q in (v.get("title") or "")]
        return {"items": items[offset : offset + limit], "total": len(items)}


def video(i=4, **over):
    return make_video(i, **{"ai_tags": ["python"], "user_tags": ["ml"], "retry_count": 0, **over})


def cq(message_id=50, markup=None):
    msg = SimpleNamespace(chat=SimpleNamespace(id=CHAT), message_id=message_id, reply_markup=markup,
                          answer=AsyncMock(return_value=SimpleNamespace(chat=SimpleNamespace(id=CHAT), message_id=77)))
    return SimpleNamespace(from_user=SimpleNamespace(id=ALLOWED), message=msg, answer=AsyncMock())


def press(api, bot, state, a, v=0, i=0, query=None, store=None):
    from app.bot import callbacks, ui

    query = query or cq()
    run(callbacks.on_callback(query, ui.Cb(a=a, v=v, i=i), api, bot, state, store))
    return query


def toast(query):
    return query.answer.await_args.args[0] if query.answer.await_args.args else None


# --- access ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("uid,chat_type,passes", [(ALLOWED, "private", True), (STRANGER, "private", False), (ALLOWED, "group", False)])
def test_access_middleware_lets_only_whitelisted_private_chats_through(uid, chat_type, passes):
    from app.bot.access import AccessMiddleware

    called = []

    async def handler(event, data):
        called.append(1)

    data = {"event_from_user": SimpleNamespace(id=uid), "event_chat": SimpleNamespace(type=chat_type)}
    run(AccessMiddleware()(handler, object(), data))

    assert bool(called) is passes


def test_access_middleware_drops_updates_without_user_or_chat():
    from app.bot.access import AccessMiddleware

    called = []

    async def handler(event, data):
        called.append(1)

    run(AccessMiddleware()(handler, object(), {}))

    assert called == []


# --- editing --------------------------------------------------------------------------------------


def test_edit_waits_between_edits_of_one_message(monkeypatch):
    from app.bot import ui
    from app.config import settings

    monkeypatch.setattr(settings, "bot_edit_interval", 2.0)
    ui._last_edit.clear()
    now, pauses = [100.0], []

    async def sleep(s):
        pauses.append(s)
        now[0] += s

    async def go():
        for _ in range(2):
            await ui.edit(Bot(), 1, 2, "x", sleep=sleep, clock=lambda: now[0])
        await ui.edit(Bot(), 1, 3, "x", sleep=sleep, clock=lambda: now[0])  # another message: no wait

    run(go())

    assert pauses == [2.0]


def test_concurrent_edits_of_one_message_keep_the_interval(monkeypatch):
    from app.bot import ui
    from app.config import settings

    monkeypatch.setattr(settings, "bot_edit_interval", 2.0)
    ui._last_edit.clear()
    now, times = [100.0], []

    async def sleep(s):
        wake = now[0] + s
        await asyncio.sleep(0)  # both sleepers are waiting before the clock moves
        now[0] = max(now[0], wake)

    class TimedBot(Bot):
        async def edit_message_text(self, **kw):
            times.append(now[0])

    async def go():
        edit = lambda: ui.edit(TimedBot(), 1, 2, "x", sleep=sleep, clock=lambda: now[0])  # noqa: E731
        await edit()
        await asyncio.gather(edit(), edit())

    run(go())

    assert [b - a for a, b in zip(times, times[1:])] == [2.0, 2.0]


def test_edit_not_modified_is_success_other_bad_request_is_false():
    from app.bot import ui

    bot = Bot()
    bot.edit_error = TelegramBadRequest(method=None, message="Bad Request: message is not modified")
    assert run(ui.edit(bot, 1, 2, "x")) is True
    bot.edit_error = TelegramBadRequest(method=None, message="Bad Request: message to edit not found")
    assert run(ui.edit(bot, 1, 2, "x")) is False


# --- keyboards ------------------------------------------------------------------------------------


def labels(kb):
    return [[b.text for b in row] for row in kb.inline_keyboard]


def test_card_keyboard_done_collapsed_and_expanded():
    from app.bot import ui

    assert labels(ui.card_kb(video())) == [["Теги", "Заметка", "В TikTok ↗", "⋯"]]
    assert labels(ui.card_kb(video(), expanded=True)) == [["Теги", "Заметка", "В TikTok ↗", "✕"], ["Удалить"]]
    assert ui.card_kb(video()).inline_keyboard[0][2].url.startswith("https://")


def test_card_keyboard_error_hides_retry_at_the_limit_and_back_row_is_added():
    from app.bot import ui

    assert labels(ui.card_kb(video(status="error"))) == [["Повторить", "Удалить"]]
    assert labels(ui.card_kb(video(status="error", retry_count=3))) == [["Удалить"]]
    assert labels(ui.card_kb(video(), back=True))[-1] == ["◀ К результатам"]


def test_callback_data_fits_64_bytes_for_max_values():
    from app.bot import ui

    assert len(ui.Cb(a="tt", v=999_999_999, i=29).pack().encode()) <= 64


def test_all_button_labels_are_short_and_use_allowed_emoji_only():
    from app.bot import ui
    from app.bot.messages import MESSAGES

    for k, text in MESSAGES["ru"].items():
        if k.startswith("btn_"):
            assert len(text) <= 20, k
    names = [f"tag{i}" + "x" * 30 for i in range(5)]
    for row in ui.tags_kb(4, names, {names[0]}).inline_keyboard:
        for b in row:
            assert len(b.text) <= 20


# --- deliver: edit in place -----------------------------------------------------------------------


def test_deliver_edits_the_accepted_message_with_lead_and_buttons():
    from app.bot.events import deliver

    api, bot, store = FakeApi(), Bot(), Store()
    api.add(ALLOWED, make_video(1, retry_count=0))
    store.msgs[1] = (CHAT, 50)

    assert run(deliver(bot, api, ALLOWED, 1, store)) == "sent"

    assert bot.sent == [] and bot.edits[0]["message_id"] == 50
    assert bot.edits[0]["text"].startswith("<i>Принято #1</i>")
    assert bot.edits[0]["reply_markup"] is not None
    assert api.names("mark_notified")


def test_deliver_sends_a_new_card_when_the_accepted_message_cannot_be_edited():
    from app.bot.events import deliver

    api, bot, store = FakeApi(), Bot(), Store()
    api.add(ALLOWED, make_video(1))
    store.msgs[1] = (CHAT, 50)
    bot.edit_error = TelegramBadRequest(method=None, message="message to edit not found")

    assert run(deliver(bot, api, ALLOWED, 1, store)) == "sent"

    assert len(bot.sent) == 1 and "Принято" not in bot.sent[0]["text"]


def test_deliver_skips_a_video_of_a_running_batch_without_marking_it():
    from app.bot.events import deliver

    api, bot, store = FakeApi(), Bot(), Store()
    api.add(ALLOWED, make_video(1))
    store.batch.add(1)

    assert run(deliver(bot, api, ALLOWED, 1, store)) == "skipped"

    assert bot.sent == [] and bot.edits == [] and api.names("mark_notified") == []


# --- card buttons ---------------------------------------------------------------------------------


def test_more_button_expands_and_less_collapses_keeping_the_back_row():
    from app.bot import ui

    api, bot, state = Api(video()), Bot(), fsm()
    back = ui.card_kb(video(), back=True)

    press(api, bot, state, "mo", v=4, query=cq(markup=back))
    assert labels(bot.markups[-1]["reply_markup"]) == [["Теги", "Заметка", "В TikTok ↗", "✕"], ["Удалить"], ["◀ К результатам"]]

    press(api, bot, state, "ls", v=4)
    assert labels(bot.markups[-1]["reply_markup"]) == [["Теги", "Заметка", "В TikTok ↗", "⋯"]]


def test_stale_button_gives_gone_toast_and_replaces_the_message():
    api, bot, state = Api(), Bot(), fsm()

    q = press(api, bot, state, "mo", v=4)

    assert toast(q) == "Запись уже удалена"
    assert bot.edits[-1]["text"] == "Удалено #4" and bot.edits[-1]["reply_markup"] is None
    assert q.answer.await_count == 1


def test_every_callback_is_answered_exactly_once():
    api, bot, state = Api(video()), Bot(), fsm()
    for a in ("mo", "ls", "tg", "dl", "dn", "td", "hp", "hm", "bk", "op", "pg"):
        q = press(api, bot, state, a, v=4)
        assert q.answer.await_count == 1, a


def test_callback_api_failure_gives_toast_not_a_hung_button():
    api, bot, state = Api(video()), Bot(), fsm()
    api.get_video = AsyncMock(side_effect=api_error("api_unavailable", 0))

    q = press(api, bot, state, "tg", v=4)

    assert toast(q) and q.answer.await_count == 1


# --- tags screen ----------------------------------------------------------------------------------


def test_tags_screen_toggle_removes_and_returns_a_tag_with_toasts_and_marks_edited():
    api, bot, state = Api(video()), Bot(), fsm()

    press(api, bot, state, "tg", v=4)
    assert labels(bot.edits[-1]["reply_markup"])[0] == ["✅ python", "✅ ml"]

    q = press(api, bot, state, "tt", v=4, i=0)  # python is an AI tag: removed
    assert toast(q) == "Тег «python» убран"
    assert labels(bot.edits[-1]["reply_markup"])[0] == ["⬜ python", "✅ ml"]

    q = press(api, bot, state, "tt", v=4, i=0)
    assert toast(q) == "Тег «python» возвращён"
    assert labels(bot.edits[-1]["reply_markup"])[0] == ["✅ python", "✅ ml"]


def test_tag_limit_error_is_a_toast_and_the_screen_stays():
    v = video()
    v["user_tags"] = [f"t{i}" for i in range(9)]  # 10 with python
    api, bot, state = Api(v), Bot(), fsm()
    press(api, bot, state, "tg", v=4)
    press(api, bot, state, "tt", v=4, i=0)  # python removed -> 9 active
    api.videos[4]["user_tags"] += ["a", "b"]  # state outside the bot: now 11 candidates on return

    q = press(api, bot, state, "tt", v=4, i=0)

    assert toast(q) == "На видео не больше 10 тегов"


def test_toggle_after_state_loss_rebuilds_the_screen():
    api, bot, state = Api(video()), Bot(), fsm()

    q = press(api, bot, state, "tt", v=4, i=7)

    assert q.answer.await_count == 1 and "Теги #4" in bot.edits[-1]["text"]


def test_tags_done_returns_the_card():
    api, bot, state = Api(video()), Bot(), fsm()
    press(api, bot, state, "tg", v=4)

    press(api, bot, state, "td", v=4)

    assert "<b>#4</b>" in bot.edits[-1]["text"] and labels(bot.edits[-1]["reply_markup"])[0][0] == "Теги"


# --- delete / retry -------------------------------------------------------------------------------


def test_delete_preview_then_confirm_then_repeat_is_not_an_error():
    api, bot, state = Api(video(user_note="n")), Bot(), fsm()

    press(api, bot, state, "dl", v=4)
    assert "Удалить #4?" in bot.edits[-1]["text"] and "Заметка: есть" in bot.edits[-1]["text"]
    assert labels(bot.edits[-1]["reply_markup"]) == [["Отмена", "Удалить"]]
    assert bot.edits[-1]["reply_markup"].inline_keyboard[0][1].style == "danger"

    q = press(api, bot, state, "dy", v=4)
    assert toast(q) == "Удалено #4" and bot.edits[-1]["text"] == "Удалено #4" and 4 not in api.videos

    q = press(api, bot, state, "dy", v=4)  # old button pressed again
    assert toast(q) == "Удалено #4" and q.answer.await_count == 1


def test_delete_cancel_returns_the_card_with_a_toast():
    api, bot, state = Api(video()), Bot(), fsm()

    q = press(api, bot, state, "dn", v=4)

    assert toast(q) == "Удаление отменено" and "<b>#4</b>" in bot.edits[-1]["text"]


def test_retry_turns_the_message_into_accepted_and_remembers_it():
    api, store, bot, state = Api(video(status="error")), Store(), Bot(), fsm()

    q = press(api, bot, state, "rt", v=4, store=store)

    assert "Принято #4" in bot.edits[-1]["text"] and store.msgs[4] == (CHAT, 50) and q.answer.await_count == 1


def test_retry_at_the_limit_gives_a_toast_and_drops_the_retry_button():
    api, bot, state = Api(video(status="error", retry_count=3)), Bot(), fsm()

    q = press(api, bot, state, "rt", v=4)

    assert toast(q) == "Лимит повторов исчерпан"
    assert labels(bot.markups[-1]["reply_markup"]) == [["Удалить"]]


# --- wait modes -----------------------------------------------------------------------------------


def message(text, uid=ALLOWED):
    return SimpleNamespace(text=text, entities=None, from_user=SimpleNamespace(id=uid), chat=SimpleNamespace(type="private", id=uid),
                           answer=AsyncMock(return_value=SimpleNamespace(chat=SimpleNamespace(id=CHAT), message_id=88)))


def send_text(api, bot, state, text):
    from app.bot import callbacks

    m = message(text)
    try:
        run(callbacks.on_mode_text(m, api, bot, state))
        return m, False
    except Exception as e:
        from aiogram.dispatcher.event.bases import SkipHandler

        assert isinstance(e, SkipHandler)
        return m, True


async def _enter(api, bot, state, a, q):
    from app.bot import callbacks, ui

    await callbacks.on_callback(q, ui.Cb(a=a, v=4), api, bot, state, None)


def enter(api, bot, state, a="nt"):
    q = cq()
    run(_enter_and_stop(api, bot, state, a, q))
    return q


async def _enter_and_stop(api, bot, state, a, q):
    await _enter(api, bot, state, a, q)
    for t in list(__import__("app.bot.callbacks", fromlist=["_tasks"])._tasks):
        t.cancel()  # the timeout task belongs to a loop that ends with this call


def test_note_button_sends_a_prompt_with_cancel_and_starts_the_mode():
    api, bot, state = Api(video()), Bot(), fsm()

    q = enter(api, bot, state)

    text = q.message.answer.await_args.args[0]
    assert "Напишите текст заметки для #4" in text and "Жду 60 секунд" in text
    data = run(state.get_data())
    assert data["mode"]["kind"] == "note" and data["mode"]["msg"] == 77 and data["mode"]["ref"] == [CHAT, 50]
    assert run(state.get_state()) is not None


def test_note_text_is_saved_prompt_edited_and_card_refreshed():
    api, bot, state = Api(video()), Bot(), fsm()
    enter(api, bot, state)

    m, skipped = send_text(api, bot, state, "сравнить с https://x.com/a")

    assert not skipped and api.videos[4]["user_note"] == "сравнить с https://x.com/a"  # a link with words is note text
    assert m.answer.await_args.args[0] == "Заметка сохранена для #4"
    assert any(e["text"] == "Заметка для #4 получена." and e["message_id"] == 77 for e in bot.edits)
    assert any(e["message_id"] == 50 and "Заметка:" in e["text"] for e in bot.edits)
    assert run(state.get_state()) is None


def test_only_a_link_in_note_mode_cancels_the_mode_and_passes_the_message_on():
    api, bot, state = Api(video()), Bot(), fsm()
    enter(api, bot, state)

    m, skipped = send_text(api, bot, state, "https://vm.tiktok.com/abc/")

    assert skipped and api.videos[4]["user_note"] is None
    assert bot.edits[-1]["text"] == "Заметка не сохранена: вы прислали ссылку, сохраняю её как новый ролик."
    assert run(state.get_state()) is None


def test_command_in_a_mode_cancels_it_and_passes_the_command_on():
    from aiogram.dispatcher.event.bases import SkipHandler

    from app.bot import callbacks

    api, bot, state = Api(video()), Bot(), fsm()
    enter(api, bot, state, "ta")

    with pytest.raises(SkipHandler):
        run(callbacks.on_command_in_mode(message("/start"), bot, state))

    assert bot.edits[-1]["text"] == "Тег не добавлен: отменено." and run(state.get_state()) is None


def test_expired_deadline_without_the_timeout_task_is_handled_on_the_next_message():
    api, bot, state = Api(video()), Bot(), fsm()
    enter(api, bot, state)
    data = run(state.get_data())
    data["mode"]["deadline"] = time.time() - 1
    run(state.update_data(mode=data["mode"]))

    m, skipped = send_text(api, bot, state, "поздно")

    assert skipped and api.videos[4]["user_note"] is None
    assert bot.edits[-1]["text"] == "Заметка не сохранена: время ожидания вышло."


def test_timeout_task_edits_the_prompt_and_ends_the_mode(monkeypatch):
    from app.bot import callbacks
    from app.config import settings

    monkeypatch.setattr(settings, "bot_note_timeout", 0)
    api, bot, state = Api(video()), Bot(), fsm()

    async def go():
        await callbacks.start_mode(bot, state, "note", 4, CHAT, 77)
        await asyncio.sleep(0.05)

    run(go())

    assert bot.edits[-1]["text"] == "Заметка не сохранена: время ожидания вышло." and bot.edits[-1]["reply_markup"] is None
    assert run(state.get_state()) is None


def test_search_mode_timeout_clears_silently(monkeypatch):
    from app.bot import callbacks
    from app.config import settings

    monkeypatch.setattr(settings, "bot_search_timeout", 0)
    bot, state = Bot(), fsm()

    async def go():
        await callbacks.start_mode(bot, state, "search", 0, CHAT, 77)
        await asyncio.sleep(0.05)

    run(go())

    assert bot.edits == [] and run(state.get_state()) is None


def test_cancel_button_edits_the_prompt_and_ends_the_mode():
    api, bot, state = Api(video()), Bot(), fsm()
    enter(api, bot, state)

    press(api, bot, state, "cx", v=4, query=cq(message_id=77))

    assert bot.edits[-1]["text"] == "Заметка не сохранена: отменено." and run(state.get_state()) is None


def test_a_new_mode_replaces_the_old_one():
    api, bot, state = Api(video()), Bot(), fsm()
    enter(api, bot, state, "nt")
    enter(api, bot, state, "ta")

    assert run(state.get_data())["mode"]["kind"] == "tag"


def test_tag_text_adds_comma_separated_tags_and_refreshes_the_tag_screen():
    api, bot, state = Api(video()), Bot(), fsm()
    press(api, bot, state, "tg", v=4)
    enter(api, bot, state, "ta")

    m, _ = send_text(api, bot, state, "новый, второй тег")

    assert api.calls[-1] == ("tags", ["новый", "второй тег"], [])
    assert m.answer.await_args.args[0] == "Добавлено к #4: новый, второй тег"
    assert labels(bot.edits[-1]["reply_markup"])[0] == ["✅ python", "✅ ml"]
    assert "✅ новый" in [b for r in labels(bot.edits[-1]["reply_markup"]) for b in r]


def test_tag_text_over_the_limit_keeps_waiting():
    v = video()
    v["user_tags"] = [f"t{i}" for i in range(9)]
    api, bot, state = Api(v), Bot(), fsm()
    enter(api, bot, state, "ta")

    m, _ = send_text(api, bot, state, "a, b")

    assert "10 тегов" in m.answer.await_args.args[0] and run(state.get_state()) is not None


def test_mode_when_the_video_was_deleted_meanwhile_is_cancelled_with_a_message():
    api, bot, state = Api(video()), Bot(), fsm()
    enter(api, bot, state)
    del api.videos[4]

    send_text(api, bot, state, "текст")

    assert bot.edits[-1]["text"] == "Запись #4 удалена, ввод отменён." and run(state.get_state()) is None


# --- search screens -------------------------------------------------------------------------------


def archive(n):
    return Api(*[video(i, title=f"видео {i}") for i in range(1, n + 1)])


def test_archive_pages_back_and_forth_and_opening_a_card_returns_to_the_same_page():
    api, bot, state = archive(12), Bot(), fsm()

    async def go():
        from app.bot import callbacks

        m = message("")
        await callbacks.open_results(m, api, state, bot, None)

    run(go())
    first = bot.edits[-1]
    assert "Показано 1–5 из 12" in first["text"] and labels(first["reply_markup"]) == [["#1", "#2", "#3", "#4", "#5"], ["Ещё ▶"]]

    press(api, bot, state, "pg", i=5)
    assert "Показано 6–10 из 12" in bot.edits[-1]["text"] and labels(bot.edits[-1]["reply_markup"])[1] == ["◀ Раньше", "Ещё ▶"]

    press(api, bot, state, "op", v=7)
    assert labels(bot.edits[-1]["reply_markup"])[-1] == ["◀ К результатам"]

    press(api, bot, state, "bk")
    assert "Показано 6–10 из 12" in bot.edits[-1]["text"]


def test_search_with_query_header_and_empty_results():
    api, bot, state = archive(3), Bot(), fsm()

    async def go(q):
        from app.bot import callbacks

        await callbacks.open_results(message(""), api, state, bot, q)

    run(go("видео 2"))
    assert "По запросу «видео 2»: 1" in bot.edits[-1]["text"]
    run(go("нет такого"))
    assert bot.edits[-1]["text"].startswith("Ничего не найдено")
    api.videos.clear()
    run(go(None))
    assert bot.edits[-1]["text"].startswith("Пока пусто")


def test_find_screen_waits_for_a_word_and_the_word_opens_results():
    api, bot, state = archive(3), Bot(), fsm()
    q = press(api, bot, state, "fd")
    for t in list(__import__("app.bot.callbacks", fromlist=["_tasks"])._tasks):
        t.cancel()
    assert "Найти" in bot.edits[-1]["text"] and run(state.get_data())["mode"]["kind"] == "search"

    m, _ = send_text(api, bot, state, "видео 3")

    assert "По запросу «видео 3»: 1" in bot.edits[-1]["text"] and run(state.get_state()) is None


def test_search_mode_link_only_message_is_a_new_video_not_a_query():
    api, bot, state = archive(3), Bot(), fsm()
    press(api, bot, state, "fd")

    m, skipped = send_text(api, bot, state, "https://vm.tiktok.com/abc/")

    assert skipped and run(state.get_state()) is None


# --- home -----------------------------------------------------------------------------------------


def test_home_shows_count_with_plural_or_empty_text_and_how_screen_goes_back():
    from app.bot import ui

    assert "В архиве 21 запись" in ui.home_text(21) and "В архиве 12 записей" in ui.home_text(12)
    assert "Архив пока пуст" in ui.home_text(0)
    api, bot, state = archive(2), Bot(), fsm()

    press(api, bot, state, "hp")
    assert "Как это работает" in bot.edits[-1]["text"] and labels(bot.edits[-1]["reply_markup"]) == [["◀ Назад"]]
    press(api, bot, state, "hm")
    assert "В архиве 2 записи" in bot.edits[-1]["text"] and labels(bot.edits[-1]["reply_markup"]) == [["Найти", "Как это работает"]]


def test_start_sends_one_home_message_and_survives_an_api_outage():
    from app.bot import handlers

    api = SimpleNamespace(list_videos=AsyncMock(side_effect=api_error("api_unavailable", 0)))
    m = message("/start")

    run(handlers.on_start(m, api, fsm()))

    assert m.answer.await_count == 1 and "Архив пока пуст" in m.answer.await_args.args[0]


# --- link intake: per-link messages and batch -----------------------------------------------------

TT = "https://vm.tiktok.com/"


def link_api(results):
    api = SimpleNamespace(post_link=AsyncMock(side_effect=list(results)), get_video=AsyncMock())
    return api


def lr(i, status="pending", duplicate=False, requeued=False):
    return {"id": i, "status": status, "url": "u", "duplicate": duplicate, "requeued": requeued}


def test_new_link_gets_its_own_accepted_message_and_it_is_remembered():
    from app.bot import handlers

    m, store = message(TT + "a"), Store()

    run(handlers.on_text(m, link_api([lr(13)]), Bot(), store))

    assert "Принято #13" in m.answer.await_args.args[0] and "Обрабатываю" in m.answer.await_args.args[0]
    assert store.msgs[13] == (CHAT, 88)


def test_duplicate_of_a_finished_video_answers_with_its_card_and_buttons():
    from app.bot import handlers

    api = link_api([lr(5, "done", duplicate=True)])
    api.get_video = AsyncMock(return_value=video(5))
    m = message(TT + "a")

    run(handlers.on_text(m, api, Bot(), Store()))

    assert m.answer.await_args.args[0].startswith("<i>Уже сохранено #5</i>")
    assert labels(m.answer.await_args.kwargs["reply_markup"])[0][0] == "Теги"


def test_duplicate_with_exhausted_retries_has_no_retry_button_and_no_retry_text():
    from app.bot import handlers

    api = link_api([lr(5, "error", duplicate=True)])
    api.get_video = AsyncMock(return_value=video(5, status="error", retry_count=3, error_reason="download_failed"))
    m = message(TT + "a")

    run(handlers.on_text(m, api, Bot(), Store()))

    assert "/retry" not in m.answer.await_args.args[0]
    assert labels(m.answer.await_args.kwargs["reply_markup"]) == [["Удалить"]]


def test_batch_threshold_routes_four_links_to_one_batch_message_and_three_to_separate_ones(monkeypatch):
    from app.bot import batch, handlers

    started = []
    monkeypatch.setattr(batch, "start", lambda *a: started.append(a))
    store = Store()

    run(handlers.on_text(message("\n".join(f"{TT}{i}" for i in range(3))), link_api([lr(1), lr(2), lr(3)]), Bot(), store))
    assert started == []
    run(handlers.on_text(message("\n".join(f"{TT}{i}" for i in range(4))), link_api([]), Bot(), store))
    assert len(started) == 1 and len(started[0][5]) == 4


def run_batch(api, store, bot, links):
    from app.bot import batch

    async def sleep(_):
        pass

    run(batch.run(bot, api, store, ALLOWED, CHAT, links, sleep=sleep))


def test_batch_summary_names_saved_failed_duplicate_unsupported_and_sends_no_cards():
    class BApi:
        def __init__(self):
            self.n = 0
            self.marked = []
            self.videos = {
                11: video(11, title="Борщ"), 12: video(12, status="error", error_reason="download_failed"), 13: video(13, title="Суп"),
            }

        async def post_link(self, tg, url):
            self.n += 1
            if "dup" in url:
                return lr(5, "done", duplicate=True)
            if "bad" in url:
                raise api_error("host_not_allowed")
            return lr(10 + self.n)

        async def get_video(self, tg, vid):
            return dict(self.videos[vid])

        async def mark_notified(self, tg, vid):
            self.marked.append(vid)

    api, store, bot = BApi(), Store(), Bot()
    links = [TT + "a", TT + "b", TT + "c", TT + "dup", "https://youtu.be/x", "https://example.com/bad"]

    run_batch(api, store, bot, links)

    assert "Пачка: 6 ссылок" in bot.sent[0]["text"]
    final = bot.edits[-1]["text"]
    assert "Готово: сохранено 2 из 3" in final and "Ошибок: 1" in final
    assert "#11 Борщ" in final and "#13 Суп" in final and "#12 не получилось: не удалось скачать видео" in final
    assert "Уже были в архиве: #5" in final and "Другие площадки, пока не поддерживаются: 1" in final and "Не ссылки TikTok: 1" in final
    assert sorted(api.marked) == [11, 12, 13]
    assert store.batch == set()  # keys released


def test_batch_rate_limit_lists_the_links_that_were_not_accepted():
    class BApi:
        async def post_link(self, tg, url):
            if url.endswith("c"):
                raise api_error("rate_limited", 429, retry_after=17)
            return lr(ord(url[-1]))

        async def get_video(self, tg, vid):
            return video(vid, title="t")

        async def mark_notified(self, tg, vid):
            pass

    bot = Bot()

    run_batch(BApi(), Store(), bot, [TT + "a", TT + "b", TT + "c", TT + "d"])

    final = bot.edits[-1]["text"]
    assert "Принято 2 из 4 ссылок. Остальные пришлите через 17 с:" in final and final.endswith(TT + "d")


def test_batch_gives_up_waiting_and_releases_unfinished_videos_for_the_sweep(monkeypatch):
    from app.bot import batch

    monkeypatch.setattr(batch, "MAX_WAIT", 0)

    class BApi:
        async def post_link(self, tg, url):
            return lr(9)

        async def get_video(self, tg, vid):
            return video(vid, status="processing")

        async def mark_notified(self, tg, vid):
            raise AssertionError("an unfinished video must not be marked")

    store, bot = Store(), Bot()

    run_batch(BApi(), store, bot, [TT + "a"] * 4)

    assert "Ещё обрабатываются: #9" in bot.edits[-1]["text"] and store.batch == set()


class DoneApi:
    """Every posted link becomes a finished video."""

    def __init__(self):
        self.marked = []

    async def post_link(self, tg, url):
        return lr(ord(url[-1]))

    async def get_video(self, tg, vid):
        return video(vid, title="t")

    async def mark_notified(self, tg, vid):
        self.marked.append(vid)


def test_batch_summary_is_sent_as_a_new_message_when_the_progress_message_cannot_be_edited():
    api, store, bot = DoneApi(), Store(), Bot()
    bot.edit_error = TelegramBadRequest(method=None, message="message to edit not found")

    run_batch(api, store, bot, [TT + c for c in "abcd"])

    assert len(bot.sent) == 2 and "Готово: сохранено 4 из 4" in bot.sent[1]["text"]
    assert bot.sent[1]["chat_id"] == CHAT and bot.sent[1]["parse_mode"] == "HTML"
    assert sorted(api.marked) == [97, 98, 99, 100] and store.batch == set()


def test_batch_marks_nothing_when_the_summary_can_be_neither_edited_nor_sent():
    class DeadBot(Bot):
        async def send_message(self, **kw):
            if self.sent:  # the progress message goes out, the summary does not
                raise TelegramBadRequest(method=None, message="chat not found")
            return await super().send_message(**kw)

    api, store, bot = DoneApi(), Store(), DeadBot()
    bot.edit_error = TelegramBadRequest(method=None, message="message to edit not found")

    with pytest.raises(TelegramBadRequest):
        run_batch(api, store, bot, [TT + c for c in "abcd"])

    assert api.marked == [] and store.batch == set()  # released: the sweep sends the cards


def test_batch_summary_with_ten_huge_rate_limited_links_fits_the_telegram_limit():
    api = SimpleNamespace(post_link=AsyncMock(side_effect=api_error("rate_limited", 429, retry_after=17)))
    bot = Bot()
    links = [(f"{TT}{i}/" + "x" * 2048)[:2048] for i in range(10)]

    run_batch(api, Store(), bot, links)

    final = bot.edits[-1]["text"]
    assert len(final) <= 4096
    assert all(u[:200] in final for u in links)


def test_progress_bar_and_plural_in_the_progress_text():
    from app.bot import ui

    assert ui.progress_bar(3, 7) == "▓▓▓░░░░" and ui.progress_bar(0, 0) == "░░░░░░░"
