"""Result list buttons, the archive filter, empty screens, /errors, /retry without a number and removed texts."""

import re

import pytest
from aiohttp import web
from bot_support import ALLOWED, STRANGER, api_error

from unit.test_bot_api_client import _run as call_client
from unit.test_bot_ux_a_base import (
    OTHER,
    VID,
    lines,
    patch_settings,
    plain,
    run,
    video,
)
from unit.test_bot_ux_b_base import (
    ALL,
    ERRORS,
    NEXT,
    PREV,
    UNAVAILABLE,
    B,
    failed,
    numbered,
)

EMPTY_ARCHIVE = "Пока пусто. Сначала пришлите ссылку на TikTok."
NOTHING_FOUND = "Ничего не найдено. Попробуйте другое слово."
NO_ERRORS = "Ошибок нет"
RETRY_HINT = "Откройте видео и нажмите «Повторить»."


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def item_rows(w: B, on) -> list[list[str]]:
    return [row for row in w.rows(on) if row[0].startswith("#")]


@pytest.mark.parametrize("name,args", [("archive", None), ("search", "видео")])
def test_results_show_one_video_per_row_with_number_and_title(name, args):
    w = B(*numbered(3))

    m = w.show(name, args)

    assert item_rows(w, m.id) == [["#1 · видео 1"], ["#2 · видео 2"], ["#3 · видео 3"]]


def test_result_button_opens_that_video_in_the_same_message():
    w = B(*numbered(3))
    m = w.show("archive")

    result = w.tap(m.id, "#2 · видео 2")

    assert result.new == [] and "#2" in w.text(m.id) and "Удалить" in w.labels(m.id)
    assert w.api.names("get_video") == [("get_video", ALLOWED, 2)]


@pytest.mark.parametrize(
    "status,word",
    [("pending", "обрабатывается"), ("processing", "обрабатывается"), ("error", "не обработано"), ("done", "без названия")],
)
def test_result_button_without_a_title_names_the_status(status, word):
    w = B(video(title=None, status=status, error_reason="llm_error" if status == "error" else None))

    m = w.show("archive")

    assert item_rows(w, m.id) == [[f"#4 · {word}"]]


def test_result_button_of_exactly_40_characters_is_not_cut():
    title = "а" * 35
    w = B(video(title=title))

    m = w.show("archive")

    assert item_rows(w, m.id) == [[f"#4 · {title}"]]


@pytest.mark.parametrize("vid,length", [(4, 36), (4, 500), (123456789, 100)])
def test_result_button_longer_than_40_characters_is_cut_with_an_ellipsis(vid, length):
    w = B(video(vid, title="а" * length))

    m = w.show("archive")

    ((label,),) = item_rows(w, m.id)
    assert len(label) <= 40 and label.endswith("…")
    assert label.startswith(f"#{vid} · " + "а" * 20)


def test_result_button_title_is_not_html_escaped():
    w = B(video(title="Tom & <Jerry>"))

    m = w.show("archive")

    assert item_rows(w, m.id) == [["#4 · Tom & <Jerry>"]]


def test_paging_row_follows_the_videos_and_changes_with_the_page():
    w = B(*numbered(12))
    m = w.show("archive")
    seen = [w.rows(m.id)[-1]]

    w.tap(m.id, NEXT)
    seen.append(w.rows(m.id)[-1])
    w.tap(m.id, NEXT)
    seen.append(w.rows(m.id)[-1])

    assert seen == [[NEXT], [PREV, NEXT], [PREV]]
    assert item_rows(w, m.id) == [["#11 · видео 11"], ["#12 · видео 12"]]


def test_one_full_page_has_no_paging_row():
    w = B(*numbered(5))

    m = w.show("archive")

    assert w.rows(m.id) == [ALL, *[[f"#{i} · видео {i}"] for i in range(1, 6)]]


def test_archive_has_the_filter_row_first_and_its_own_header():
    w = B(video(1), failed(2))

    m = w.show("archive")

    assert w.rows(m.id)[0] == ALL and lines(w.chat.msgs[m.id].text)[0] == "Архив: 2"
    assert [(w.data(m.id, x).a, w.data(m.id, x).i) for x in ALL] == [("fl", 0), ("fl", 1)]
    assert w.api.listed == [(ALLOWED, 0, None)]


def test_search_results_have_no_filter_row():
    w = B(*numbered(2))

    m = w.show("search", "видео")

    assert w.rows(m.id) == [["#1 · видео 1"], ["#2 · видео 2"]]


def test_errors_filter_lists_only_failed_videos_with_its_header():
    w = B(video(1), failed(2), video(3))
    m = w.show("archive")

    result = w.tap(m.id, "Ошибки")

    assert result.new == [] and w.rows(m.id)[0] == ERRORS
    assert lines(w.chat.msgs[m.id].text)[0] == "Ошибки: 1"
    assert [r[0].split(" ")[0] for r in item_rows(w, m.id)] == ["#2"]
    assert w.api.listed[-1] == (ALLOWED, 0, "error")


@pytest.mark.parametrize(
    "opener,label,status", [("archive", "Ошибки", "error"), ("archive", "• Все", None), ("errors", "Все", None)]
)
def test_filter_press_opens_the_first_page(opener, label, status):
    w = B(*numbered(7), *numbered(7, start=8, status="error", error_reason="llm_error"))
    m = w.show(opener)
    w.tap(m.id, NEXT)

    w.tap(m.id, label)

    assert w.api.listed[-1] == (ALLOWED, 0, status)
    assert "Показано 1–5 из" in plain(w.chat.msgs[m.id].text)


def test_paging_in_the_errors_list_keeps_the_filter():
    w = B(video(100), *numbered(12, status="error", error_reason="llm_error"))
    m = w.show("errors")
    pressed = w.data(m.id, NEXT)

    w.tap(m.id, NEXT)

    assert (pressed.a, pressed.v, pressed.i) == ("pg", 1, 5)
    assert w.api.listed[-1] == (ALLOWED, 5, "error")
    assert w.rows(m.id)[0] == ERRORS and lines(w.chat.msgs[m.id].text)[0] == "Ошибки: 12"
    assert w.results_state() == {"q": None, "offset": 5, "errors": True}


def test_paging_in_the_archive_has_no_errors_flag():
    w = B(*numbered(12))
    m = w.show("archive")
    pressed = w.data(m.id, NEXT)

    w.tap(m.id, NEXT)

    assert (pressed.a, pressed.v, pressed.i) == ("pg", 0, 5)
    assert w.results_state() == {"q": None, "offset": 5, "errors": False}


def test_paging_an_older_errors_list_stays_in_errors_after_the_archive_was_opened():
    w = B(video(100), *numbered(12, status="error", error_reason="llm_error"))
    old = w.show("errors")
    w.show("archive")

    w.tap(old.id, NEXT)

    assert lines(w.chat.msgs[old.id].text)[0] == "Ошибки: 12" and w.rows(old.id)[0] == ERRORS


@pytest.mark.parametrize("name,args,expected", [("archive", None, EMPTY_ARCHIVE), ("search", "нет такого", NOTHING_FOUND)])
def test_empty_archive_and_empty_search_have_no_buttons(name, args, expected):
    w = B()

    m = w.show(name, args)

    assert plain(w.chat.msgs[m.id].text) == expected and w.rows(m.id) == []


@pytest.mark.parametrize("videos", [[], [video()]], ids=["empty_archive", "no_failed"])
def test_errors_command_without_failed_videos_keeps_the_filter_row(videos):
    w = B(*videos)

    m = w.show("errors")

    assert plain(w.chat.msgs[m.id].text) == NO_ERRORS and w.rows(m.id) == [ERRORS]


def test_empty_errors_screen_leads_back_to_all_videos():
    w = B(video())
    m = w.show("archive")
    w.tap(m.id, "Ошибки")
    empty = (plain(w.chat.msgs[m.id].text), w.rows(m.id))

    w.tap(m.id, "Все")

    assert empty == (NO_ERRORS, [ERRORS])
    assert w.rows(m.id) == [ALL, ["#4 · Борщ"]]


def test_errors_command_shows_the_searching_message_then_the_errors_list_without_a_hint():
    w = B(video(1), failed(2))

    new = w.command("errors")

    (m,) = new
    assert m.sent == "⏳ Ищу…"
    assert lines(w.chat.msgs[m.id].text)[0] == "Ошибки: 1" and w.rows(m.id)[0] == ERRORS
    assert "Откройте видео" not in plain(w.chat.msgs[m.id].text)
    assert w.api.listed == [(ALLOWED, 0, "error")]


def test_errors_command_asks_only_for_the_current_users_videos():
    w = B(failed(), uid=OTHER)

    w.command("errors")

    assert w.api.calls and {c[1] for c in w.api.calls} == {OTHER}


@pytest.mark.parametrize("who", [{"uid": STRANGER}, {"chat_type": "group"}], ids=["stranger", "group"])
def test_errors_command_from_a_foreign_user_or_group_is_silent(who):
    from app.bot import commands

    w = B(failed())
    message = w.message("/errors")
    message.from_user.id = message.chat.id = who.get("uid", ALLOWED)
    message.chat.type = who.get("chat_type", "private")

    run(commands.on_errors(message, w.api, w.bot, w.state))

    assert w.chat.new == [] and w.api.calls == []


@pytest.mark.parametrize("err", [api_error("api_unavailable", 0), api_error("internal_error", 500)], ids=["down", "500"])
@pytest.mark.parametrize("name", ["errors", "archive", "list"])
def test_list_command_during_a_server_failure_says_the_service_is_unavailable(name, err):
    w = B(failed())
    w.api.errors["list_videos"] = err

    new = w.command(name)

    assert UNAVAILABLE in [plain(m.text) for m in new]


@pytest.mark.parametrize("label", ["Ошибки", NEXT])
def test_filter_or_page_press_during_a_server_failure_toasts_and_keeps_the_screen(label):
    w = B(*numbered(7))
    m = w.show("archive")
    before = (w.chat.msgs[m.id].text, w.rows(m.id))
    w.api.errors["list_videos"] = api_error("api_unavailable", 0)

    result = w.tap(m.id, label)

    assert result.toast == UNAVAILABLE
    assert (w.chat.msgs[m.id].text, w.rows(m.id)) == before


@pytest.mark.parametrize("args", [None, "abc", "0"])
def test_retry_without_a_number_opens_the_errors_list_with_the_hint(args):
    w = B(video(1), failed(2))

    m = w.show("retry", args)

    shown = lines(w.chat.msgs[m.id].text)
    assert shown[0] == RETRY_HINT and "Ошибки: 1" in shown
    assert w.rows(m.id) == [ERRORS, ["#2 · Борщ"]]
    assert w.api.listed == [(ALLOWED, 0, "error")] and w.api.names("retry_video") == []


@pytest.mark.parametrize("videos", [[], [video()]], ids=["empty_archive", "no_failed"])
def test_retry_without_a_number_and_without_errors_has_no_hint(videos):
    w = B(*videos)

    m = w.show("retry")

    assert plain(w.chat.msgs[m.id].text) == NO_ERRORS and w.rows(m.id) == [ERRORS]


@pytest.mark.parametrize(
    "name,label", [("note", "Заметка"), ("tag", "Теги"), ("delete", "Удалить")], ids=["note", "tag", "delete"]
)
def test_command_without_a_number_opens_all_videos_with_its_hint(name, label):
    w = B(video(1), failed(2))

    m = w.show(name)

    shown = lines(w.chat.msgs[m.id].text)
    assert shown[0] == f"Откройте видео и нажмите «{label}»." and "Архив: 2" in shown
    assert w.rows(m.id)[0] == ALL and w.api.listed == [(ALLOWED, 0, None)]


def test_list_command_shows_the_same_screen_as_archive():
    archive, listed = B(video(VID), failed(5)), B(video(VID), failed(5))

    a = archive.show("archive")
    b = listed.show("list")

    assert listed.chat.msgs[b.id].text == archive.chat.msgs[a.id].text
    assert listed.rows(b.id) == archive.rows(a.id) and listed.rows(b.id)[0] == ALL


def api_query(**kw) -> dict:
    seen = {}

    async def handler(request):
        seen.update(request.query)
        seen["_tg"] = request.headers.get("X-Telegram-Id")
        return web.json_response({"items": [], "total": 0})

    call_client(handler, lambda c: c.list_videos(321, 5, **kw))
    return seen


@pytest.mark.parametrize(
    "kw,expected",
    [({"status": "error"}, {"limit": "5", "status": "error"}),
     ({"offset": 10, "status": "error"}, {"limit": "5", "offset": "10", "status": "error"}),
     ({}, {"limit": "5"}),
     ({"status": None}, {"limit": "5"})],
    ids=["status", "status_and_offset", "default", "none"],
)
def test_api_client_list_videos_sends_status_only_when_set(kw, expected):
    assert api_query(**kw) == {**expected, "_tg": "321"}


def all_texts() -> dict[str, str]:
    from app.bot.messages import MESSAGES

    return MESSAGES["ru"]


def test_messages_call_every_video_a_video():
    old_words = re.compile(r"ролик|\bзапис(?:ь|и|ей|ью|ям|ями|ях)\b", re.IGNORECASE)

    assert [k for k, v in all_texts().items() if old_words.search(v)] == []


def test_messages_have_no_unused_keys_from_the_old_screens():
    gone = ("cmd_usage_search", "link_new", "menu_archive")

    assert [k for k in all_texts() if k in gone or k.startswith("how_")] == []


def test_messages_use_only_the_allowed_emoji():
    allowed = set("✅🗑❗⏳◀▶✕↗")
    # Arrows, technical signs, geometric shapes, dingbats and the emoji planes; box blocks are not emoji.
    ranges = ((0x2190, 0x21FF), (0x2300, 0x23FF), (0x25A0, 0x27BF), (0x2B00, 0x2BFF), (0x1F000, 0x1FAFF))

    found = {c for v in all_texts().values() for c in v if any(a <= ord(c) <= b for a, b in ranges)}

    # The arrow between two quoted menu items is punctuation, not an emoji.
    assert found <= allowed | {"→"}, found - allowed


def test_messages_use_the_cross_only_for_removing_a_tag():
    assert [k for k, v in all_texts().items() if "✕" in v and "{tag}" not in v] == []


@pytest.mark.parametrize("name", ["on_list", "list_text"])
def test_commands_text_list_is_removed(name):
    from app.bot import commands

    assert not hasattr(commands, name)
