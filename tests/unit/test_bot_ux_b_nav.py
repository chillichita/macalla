"""The way back to the results, the buttons left after a delete and the number buttons under a batch summary."""

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from bot_support import ALLOWED, api_error
from conftest import FakeStore

from unit.test_bot_ux import Bot as BatchBot
from unit.test_bot_ux import lr
from unit.test_bot_ux_a_base import (
    CARD,
    OTHER,
    TT,
    VID,
    Msg,
    lines,
    link,
    patch_settings,
    plain,
    run,
    video,
    with_label,
)
from unit.test_bot_ux_b_base import (
    ALL,
    ARCHIVE,
    BACK,
    ERRORS,
    NEXT,
    UNAVAILABLE,
    B,
    failed,
    numbered,
)

ITEM = "#4 · Борщ"
DELETED = "🗑 Удалено #4"
TAGS = "Теги (2)"


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def opened(v=None, source="archive") -> tuple[B, int]:
    """Open video 4 from the results and return the world and the message that held them."""
    w = B(v or video())
    m = w.show("search", "борщ") if source == "search" else w.show(source)
    w.tap(m.id, ITEM)
    return w, m.id


def assert_back_card(w: B, on: int):
    assert "Борщ" in w.text(on) and w.rows(on)[-1] == BACK and "Удалить" in w.labels(on)


def assert_plain_card(w: B, on: int):
    assert "Борщ" in w.text(on) and "Удалить" in w.labels(on) and BACK[0] not in w.labels(on)


@pytest.mark.parametrize("source", ["archive", "search"])
def test_card_opened_from_results_has_the_back_row(source):
    w, m = opened(source=source)

    assert_back_card(w, m)
    assert w.data(m, BACK[0]).a == "bk"


@pytest.mark.parametrize("source", ["archive", "search"])
@pytest.mark.parametrize(
    "go,back",
    [(TAGS, "◀ Готово"), ("Заметка", "◀ Готово"), ("Удалить", "Отмена")],
    ids=["tags_done", "note_done", "delete_cancel"],
)
def test_return_from_a_card_screen_keeps_the_back_row(go, back, source):
    w, m = opened(video(user_note="старая"), source)
    w.tap(m, go)

    w.tap(m, back)

    assert_back_card(w, m)


def test_card_redrawn_after_saving_a_new_note_keeps_the_back_row():
    w, m = opened(video(user_note=None))
    w.tap(m, "Заметка")

    w.say("новая заметка")

    assert "новая заметка" in w.text(m)
    assert_back_card(w, m)


def test_done_after_replacing_a_note_keeps_the_back_row():
    w, m = opened(video(user_note="старая"))
    w.tap(m, "Заметка")
    w.tap(m, "Заменить")
    w.say("новая")

    w.tap(m, "◀ Готово")

    assert_back_card(w, m)


def test_card_redrawn_after_restoring_a_note_keeps_the_back_row():
    w, m = opened(video(user_note="старая"))
    w.tap(m, "Заметка")
    w.tap(m, "Заменить")
    saved = with_label(w.say("новая"), "Вернуть прежнюю")
    w.tap(m, "◀ Готово")

    w.tap(saved.id, "Вернуть прежнюю")

    assert "старая" in w.text(m)
    assert_back_card(w, m)
    assert BACK[0] not in w.labels(saved.id)


@pytest.mark.parametrize("code", ["mo", "ls"])
def test_old_button_redraw_keeps_the_back_row(code):
    w, m = opened()

    w.press(code, on=m)

    assert_back_card(w, m)


def test_old_tag_toggle_then_done_keeps_the_back_row():
    w, m = opened()
    w.press("tt", on=m)

    w.tap(m, "◀ Готово")

    assert_back_card(w, m)


@pytest.mark.parametrize("change", [{"retry_count": 3}, {"status": "done", "error_reason": None}], ids=["limit", "not_failed"])
def test_refused_retry_redraws_the_card_with_the_back_row(change):
    w, m = opened(failed(retry_count=0), "errors")
    w.api.videos[VID].update(change)

    result = w.tap(m, "Повторить")

    assert result.toast.startswith("❗")
    assert w.rows(m)[-1] == BACK and "Повторить" not in w.labels(m)


@pytest.mark.parametrize("name,back", [("delete", "Отмена"), ("note", "◀ Готово"), ("tag", "◀ Готово")])
def test_card_reached_from_a_command_has_no_back_row(name, back):
    w = B(video(user_note="старая"))
    w.show("archive")
    m = w.show(name, "4")

    w.tap(m.id, back)

    assert_plain_card(w, m.id)


def test_error_card_from_the_retry_command_has_no_back_row():
    w = B(failed(retry_count=3))
    w.show("errors")

    m = w.show("retry", "4")

    assert BACK[0] not in w.labels(m.id) and "Удалить" in w.labels(m.id)


def test_card_from_a_link_has_no_back_row_even_after_the_tags_screen():
    w = B(video())
    w.show("archive")
    w.api.links = [link(VID, "done", duplicate=True)]
    m = w.say(TT + "abc")[-1]
    assert_plain_card(w, m.id)

    w.tap(m.id, TAGS)
    w.tap(m.id, "◀ Готово")

    assert_plain_card(w, m.id)


def test_old_button_on_a_card_outside_results_adds_no_back_row():
    w = B(video())
    w.show("archive")

    w.press("mo")

    assert_plain_card(w, CARD)


def test_back_restores_the_search_query_and_page():
    w = B(*numbered(12))
    m = w.show("search", "видео")
    w.tap(m.id, NEXT)
    w.tap(m.id, "#7 · видео 7")

    w.tap(m.id, BACK[0])

    shown = lines(w.chat.msgs[m.id].text)
    assert shown[0] == "По запросу «видео»: 12" and "Показано 6–10 из 12" in shown
    assert w.api.searched[-1] == (ALLOWED, "видео", 5)
    assert w.results_state() == {"q": "видео", "offset": 5, "errors": False}


@pytest.mark.parametrize("source,status,head", [("errors", "error", "Ошибки: 12"), ("archive", None, "Архив: 13")])
def test_back_restores_the_filter_and_page(source, status, head):
    w = B(*numbered(12, status="error", error_reason="llm_error"), video(100))
    m = w.show(source)
    w.tap(m.id, NEXT)
    w.tap(m.id, "#7 · видео 7")

    w.tap(m.id, BACK[0])

    assert lines(w.chat.msgs[m.id].text)[0] == head
    assert w.rows(m.id)[0] == (ERRORS if status else ALL)
    assert w.api.listed[-1] == (ALLOWED, 5, status)


@pytest.mark.parametrize("source", ["archive", "search"])
def test_delete_in_the_results_message_leaves_only_the_back_button(source):
    w, m = opened(source=source)
    w.tap(m, "Удалить")

    w.tap(m, "Удалить")

    assert w.text(m) == DELETED and w.rows(m) == [BACK]


def test_back_after_a_delete_shows_the_results_without_the_video():
    w = B(video(), video(5, title="Суп"))
    m = w.show("archive")
    w.tap(m.id, ITEM)
    w.tap(m.id, "Удалить")
    w.tap(m.id, "Удалить")

    w.tap(m.id, BACK[0])

    assert w.rows(m.id) == [ALL, ["#5 · Суп"]]


@pytest.mark.parametrize("code", ["mo", "tg", "dy"])
def test_old_button_of_a_deleted_video_in_results_leaves_the_back_button(code):
    w, m = opened()
    del w.api.videos[VID]

    w.press(code, on=m)

    assert w.text(m) == DELETED and w.rows(m) == [BACK]


def test_delete_after_a_command_leaves_only_the_archive_button():
    w = B(video())
    w.show("archive")
    m = w.show("delete", "4")

    w.tap(m.id, "Удалить")

    assert w.text(m.id) == DELETED and w.rows(m.id) == [ARCHIVE]
    assert w.data(m.id, "Архив").a == "ar"


@pytest.mark.parametrize("code", ["mo", "tg", "nt", "dl", "rt", "tv", "dy"])
def test_old_button_of_a_deleted_video_outside_results_leaves_the_archive_button(code):
    w = B()

    w.press(code)

    assert w.text() == DELETED and w.rows() == [ARCHIVE]


def test_archive_button_after_a_delete_opens_all_videos_in_the_same_message():
    w = B(video(), failed(5, title="Суп"))
    w.show("errors")
    m = w.show("delete", "4")
    w.tap(m.id, "Удалить")

    result = w.tap(m.id, "Архив")

    assert result.new == [] and w.rows(m.id) == [ALL, ["#5 · Суп"]]
    assert w.api.listed[-1] == (ALLOWED, 0, None)


def test_archive_button_after_deleting_the_last_video_shows_the_empty_archive():
    w = B(video())
    m = w.show("delete", "4")
    w.tap(m.id, "Удалить")

    w.tap(m.id, "Архив")

    assert w.text(m.id) == "Пока пусто. Сначала пришлите ссылку на TikTok." and w.rows(m.id) == []


def test_browsing_buttons_call_the_api_with_the_current_users_id():
    w = B(*numbered(7, start=10), video(), uid=OTHER)
    m = w.show("archive")
    w.tap(m.id, NEXT)
    w.tap(m.id, "Ошибки")
    w.tap(m.id, "Все")
    w.press("bo", v=VID)
    w.tap(m.id, "#10 · видео 10")
    w.tap(m.id, BACK[0])
    w.press("ar")

    assert {c[1] for c in w.api.calls} == {OTHER}


SUMMARY = "summary text"


def summary_world(*videos) -> tuple[B, InlineKeyboardMarkup]:
    w = B(*videos)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="#4", callback_data="m:bo:4:0")]])
    w.chat.msgs[CARD] = Msg(CARD, SUMMARY, kb)
    return w, kb


def assert_summary_untouched(w: B, kb):
    assert w.chat.msgs[CARD].text == SUMMARY and w.chat.msgs[CARD].markup is kb


def test_summary_number_sends_the_card_as_a_new_message_without_a_back_row():
    w, kb = summary_world(video())
    w.show("archive")

    result = w.press("bo")

    (card,) = result.new
    assert_plain_card(w, card.id)
    assert_summary_untouched(w, kb)
    assert w.api.names("get_video") == [("get_video", ALLOWED, VID)]


def test_card_from_a_summary_number_stays_without_a_back_row_after_the_tags_screen():
    w, _ = summary_world(video())
    (card,) = w.press("bo").new

    w.tap(card.id, TAGS)
    w.tap(card.id, "◀ Готово")

    assert_plain_card(w, card.id)


@pytest.mark.parametrize("foreign", [False, True], ids=["deleted", "other_user"])
def test_summary_number_of_a_missing_video_gives_only_a_toast(foreign):
    w, kb = summary_world(*([video(title="Чужое видео")] if foreign else []))
    if foreign:
        w.api.owner[VID] = OTHER

    result = w.press("bo")

    assert result.toast == "❗ Видео уже удалено" and result.new == []
    assert_summary_untouched(w, kb)
    assert all("Чужое видео" not in plain(m.text) for m in w.chat.msgs.values())


def test_summary_number_during_a_server_failure_toasts_and_keeps_the_summary():
    w, kb = summary_world(video())
    w.api.errors["get_video"] = api_error("api_unavailable", 0)

    result = w.press("bo")

    assert result.toast == UNAVAILABLE and result.new == []
    assert_summary_untouched(w, kb)


class BatchApi:
    """post_link returns or raises the next prepared result; get_video reads the final states."""

    def __init__(self, accepted, *videos):
        self.accepted = list(accepted)
        self.videos = {v["id"]: v for v in videos}

    async def post_link(self, tg, url):
        result = self.accepted.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    async def get_video(self, tg, vid):
        return dict(self.videos[vid])

    async def mark_notified(self, tg, vid):
        pass


def run_batch(api, bot=None):
    from app.bot import batch

    bot = bot or BatchBot()
    now = [0.0]

    async def sleep(_):
        # Several polls happen before the wait runs out, so finished videos are collected first.
        now[0] += batch.MAX_WAIT / 3

    links = [f"{TT}{i}" for i in range(len(api.accepted))]
    run(batch.run(bot, api, FakeStore(), ALLOWED, ALLOWED, links, sleep=sleep, clock=lambda: now[0]))
    return bot


def number_rows(markup) -> list[list[str]]:
    return [[b.text for b in row] for row in markup.inline_keyboard] if markup else []


def test_batch_summary_has_a_button_for_every_number_it_names_in_ascending_order():
    api = BatchApi(
        [lr(13), lr(11), lr(12), lr(5, "done", duplicate=True), lr(14)],
        video(13), video(11), failed(12), video(5), video(14, status="processing"),
    )

    bot = run_batch(api)

    markup = bot.edits[-1]["reply_markup"]
    assert number_rows(markup) == [["#5", "#11", "#12", "#13", "#14"]]
    assert [b.callback_data for b in markup.inline_keyboard[0]] == [f"m:bo:{i}:0" for i in (5, 11, 12, 13, 14)]


def test_batch_summary_puts_five_numbers_in_a_row():
    ids = range(11, 18)
    api = BatchApi([lr(i) for i in ids], *[video(i) for i in ids])

    bot = run_batch(api)

    assert number_rows(bot.edits[-1]["reply_markup"]) == [["#11", "#12", "#13", "#14", "#15"], ["#16", "#17"]]


def test_batch_summary_shows_a_repeated_number_once():
    api = BatchApi(
        [lr(11), lr(11, duplicate=True), lr(5, "done", duplicate=True), lr(5, "done", duplicate=True)],
        video(11), video(5),
    )

    bot = run_batch(api)

    assert number_rows(bot.edits[-1]["reply_markup"]) == [["#5", "#11"]]


def test_batch_summary_without_numbers_has_no_buttons():
    api = BatchApi([api_error("host_not_allowed") for _ in range(4)])

    bot = run_batch(api)

    assert "Не ссылки TikTok: 4" in bot.edits[-1]["text"]
    assert number_rows(bot.edits[-1].get("reply_markup")) == []


def test_batch_summary_sent_as_a_new_message_carries_the_number_buttons():
    api = BatchApi([lr(i) for i in range(11, 15)], *[video(i) for i in range(11, 15)])
    bot = BatchBot()
    bot.edit_error = TelegramBadRequest(method=None, message="message to edit not found")

    run_batch(api, bot)

    assert number_rows(bot.sent[-1]["reply_markup"]) == [["#11", "#12", "#13", "#14"]]
