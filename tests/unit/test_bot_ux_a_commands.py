"""Commands with and without a video number, and their errors compared with the buttons."""

import asyncio
from types import SimpleNamespace

import pytest
from bot_support import ALLOWED, STRANGER, api_error

from unit.test_bot_ux_a_base import (
    OTHER,
    VID,
    World,
    lines,
    patch_settings,
    plain,
    rows,
    run,
    video,
    with_label,
)

UNAVAILABLE = "❗ Сервис временно недоступен. Повторите через пару минут."
INTERNAL = "❗ Что-то пошло не так. Попробуйте ещё раз, а если повторяется, сообщите администратору"
NOT_READY = "❗ Видео #4 ещё не обработано"
NOT_PROCESSED = "❗ Видео #4 не обработано: сначала повторите обработку"
ONLY_FAILED = "❗ Повторить можно только видео с ошибкой (#4)"
TEXT_IGNORED = "❗ Текст после номера не сохранён. Добавьте его кнопками ниже."
HEADERS = {
    "note": "Откройте видео и нажмите «Заметка».",
    "tag": "Откройте видео и нажмите «Теги».",
    "delete": "Откройте видео и нажмите «Удалить».",
    "retry": "Откройте видео. Кнопка «Повторить» есть там, где повтор возможен.",
}
NUMBERED = list(HEADERS)
WRITES = ["patch_note", "patch_tags", "delete_video", "retry_video"]


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def writes(w: World) -> list:
    return [c for c in w.api.calls if c[0] in WRITES]


def texts(messages) -> list[str]:
    return [plain(m.text) for m in messages]


def failed(reason="llm_error", **over):
    return video(status="error", error_reason=reason, **over)


def test_note_command_with_a_note_shows_the_same_screen_as_the_button():
    pressed = World(video(user_note="заметка"))
    pressed.press("nt")
    w = World(video(user_note="заметка"))

    new = w.command("note", "4")

    (m,) = new
    assert m.text == pressed.chat.msgs[50].text and rows(m.markup) == pressed.rows()
    assert w.mode() is None


def test_note_command_without_a_note_sends_the_prompt():
    w = World(video(user_note=None))

    new = w.command("note", "4")

    (prompt,) = new
    assert "Напишите текст заметки для #4." in plain(prompt.text) and "Жду 5 минут" in plain(prompt.text)
    assert rows(prompt.markup) == [["Отмена"]]
    assert w.mode()["kind"] == "note" and w.mode()["vid"] == VID


def test_note_saved_from_the_command_screen_refreshes_that_message():
    w = World(video(user_note="старая"))
    (screen,) = w.command("note", "4")
    w.tap(screen.id, "Заменить")

    w.say("новая")

    assert "новая" in w.text(screen.id) and "Заменить" in [x for r in w.rows(screen.id) for x in r]


def test_tag_command_shows_the_same_screen_as_the_button():
    pressed = World(video())
    pressed.press("tg")
    w = World(video())

    new = w.command("tag", "4")

    (m,) = new
    assert m.text == pressed.chat.msgs[50].text and rows(m.markup) == pressed.rows()


def test_delete_command_shows_the_same_confirmation_as_the_button():
    pressed = World(video())
    pressed.press("dl")
    w = World(video())

    new = w.command("delete", "4")

    (m,) = new
    assert m.text == pressed.chat.msgs[50].text
    assert rows(m.markup) == [["Отмена", "Удалить"]] == pressed.rows()
    assert writes(w) == []


def test_delete_command_cancel_shows_the_card():
    w = World(video())
    (m,) = w.command("delete", "4")

    w.tap(m.id, "Отмена")

    assert "Борщ" in w.text(m.id) and ["Поделиться", "Удалить"] in w.rows(m.id)
    assert writes(w) == []


def test_delete_command_confirmed_by_button_deletes_the_video():
    w = World(video())
    (m,) = w.command("delete", "4")

    result = w.tap(m.id, "Удалить")

    assert result.toast == "🗑 Удалено #4" and w.text(m.id) == "🗑 Удалено #4"
    assert writes(w) == [("delete_video", ALLOWED, VID)]


def test_retry_command_sends_accepted_and_remembers_the_message():
    w = World(failed())

    new = w.command("retry", "4")

    (m,) = new
    assert lines(m.text) == ["Принято #4", "⏳ В очереди"]
    assert w.store.msgs[ALLOWED, VID] == (ALLOWED, m.id)
    assert writes(w) == [("retry_video", ALLOWED, VID)]


def test_retry_command_accepted_message_later_becomes_the_card():
    from app.bot.events import deliver

    w = World(failed())
    (m,) = w.command("retry", "4")
    w.api.videos[VID].update(status="done", error_reason=None, notified_at=None)

    run(deliver(w.bot, w.api, ALLOWED, VID, w.store))

    assert "Борщ" in w.text(m.id) and "В очереди" not in w.text(m.id)


@pytest.mark.parametrize("args", [None, "", "abc", "0", "-1", "#4", "1.5", "1234567890"])
@pytest.mark.parametrize("name", NUMBERED)
def test_command_without_a_valid_number_opens_the_archive_with_a_hint(name, args):
    # /retry opens the list of failed videos, the other commands the whole archive.
    w = World(video(status="error", error_reason="llm_error") if name == "retry" else video())

    new = w.command(name, args)

    final = new[-1]
    assert lines(final.text)[0] == HEADERS[name] and "#4" in plain(final.text)
    assert any("#4" in r for r in rows(final.markup))
    assert writes(w) == [] and w.api.names("get_video") == [] and w.mode() is None
    assert w.api.names("list_videos") == [("list_videos", ALLOWED)]


@pytest.mark.parametrize("name", NUMBERED)
def test_command_without_a_number_on_an_empty_archive_has_no_hint(name):
    w = World()

    new = w.command(name)

    assert new and all("Откройте видео" not in x for x in texts(new))
    assert plain(new[-1].text).strip()


@pytest.mark.parametrize("status,expected", [("pending", NOT_READY), ("processing", NOT_READY), ("error", NOT_PROCESSED)])
@pytest.mark.parametrize("name", ["note", "tag"])
def test_note_and_tag_commands_refuse_an_unfinished_video(name, status, expected):
    w = World(video(status=status))

    new = w.command(name, "4")

    assert texts(new) == [expected] and w.mode() is None and writes(w) == []


@pytest.mark.parametrize("status,expected", [("pending", NOT_READY), ("processing", NOT_READY), ("error", NOT_PROCESSED)])
@pytest.mark.parametrize("code", ["nt", "tg", "ta"])
def test_note_and_tag_buttons_refuse_an_unfinished_video_with_the_same_toast(code, status, expected):
    w = World(video(status=status))

    result = w.press(code)

    assert result.toast == expected and result.new == [] and w.mode() is None


@pytest.mark.parametrize("name", NUMBERED)
def test_command_with_an_unknown_number_says_not_found(name):
    w = World(video())

    new = w.command(name, "999")

    assert texts(new)[-1] == "❗ Видео #999 не найдено" and w.mode() is None


@pytest.mark.parametrize("name", NUMBERED)
def test_command_for_another_users_video_says_not_found_and_leaks_nothing(name):
    w = World(failed(title="Чужое видео"))
    w.api.owner[VID] = OTHER

    new = w.command(name, "4")

    assert texts(new)[-1] == "❗ Видео #4 не найдено"
    assert all("Чужое видео" not in x for x in texts(new))
    assert {c[1] for c in w.api.calls} == {ALLOWED}


@pytest.mark.parametrize(
    "reason,expected",
    [("too_long", "❗ Видео длиннее 30 минут"), ("too_large", "❗ Файл видео слишком большой")],
)
def test_retry_command_for_a_final_error_shows_the_card_without_asking_the_api(reason, expected):
    w = World(failed(reason))

    new = w.command("retry", "4")

    (m,) = new
    assert expected in plain(m.text) and rows(m.markup) == [["В TikTok ↗"], ["Поделиться", "Удалить"]]
    assert w.api.names("retry_video") == []


def test_retry_command_at_the_limit_shows_the_card_with_the_reason():
    w = World(failed(retry_count=3))

    new = w.command("retry", "4")

    (m,) = new
    assert "Попытки закончились" in plain(m.text)
    assert rows(m.markup) == [["В TikTok ↗"], ["Поделиться", "Удалить"]]
    assert (ALLOWED, VID) not in w.store.msgs


@pytest.mark.parametrize("status", ["done", "pending"])
def test_retry_command_for_a_video_without_an_error_is_refused(status):
    w = World(video(status=status))

    new = w.command("retry", "4")

    assert texts(new) == [ONLY_FAILED]


@pytest.mark.parametrize("args", ["4 новый текст", "4 -"])
def test_note_command_with_extra_text_warns_and_saves_nothing(args):
    w = World(video(user_note="старая"))

    new = w.command("note", args)

    shown = [line for m in new for line in lines(m.text)]
    assert TEXT_IGNORED in shown and "Заметка #4" in shown
    with_label(new, "Заменить")
    assert writes(w) == [] and w.api.videos[VID]["user_note"] == "старая"


def test_note_command_with_extra_text_and_no_note_warns_and_sends_the_prompt():
    w = World(video(user_note=None))

    new = w.command("note", "4 новый текст")

    shown = [line for m in new for line in lines(m.text)]
    assert TEXT_IGNORED in shown and "Напишите текст заметки для #4." in shown
    assert w.mode()["kind"] == "note" and writes(w) == []


def test_tag_command_with_extra_text_warns_and_changes_nothing():
    w = World(video())

    new = w.command("tag", "4 +a -суп")

    shown = [line for m in new for line in lines(m.text)]
    assert TEXT_IGNORED in shown and "Теги #4" in shown
    with_label(new, "+ Добавить")
    assert writes(w) == []


@pytest.mark.parametrize("args", ["4 да", "4 ДА", "4 что-то"])
def test_delete_command_ignores_extra_text_and_only_asks(args):
    w = World(video())

    new = w.command("delete", args)

    (m,) = new
    assert rows(m.markup) == [["Отмена", "Удалить"]] and writes(w) == []


def test_retry_command_ignores_extra_text():
    w = World(failed())

    new = w.command("retry", "4 сейчас")

    assert lines(new[-1].text)[0] == "Принято #4"
    assert writes(w) == [("retry_video", ALLOWED, VID)]


@pytest.mark.parametrize("who", [{"uid": STRANGER}, {"chat_type": "group"}], ids=["stranger", "group"])
@pytest.mark.parametrize("name,args", [(n, a) for n in NUMBERED for a in ("4", None)])
def test_numbered_command_from_a_foreign_user_or_group_is_silent(name, args, who):
    from app.bot import commands

    w = World(failed())
    message = w.message(f"/{name}")
    message.from_user = SimpleNamespace(id=who.get("uid", ALLOWED))
    message.chat = SimpleNamespace(type=who.get("chat_type", "private"), id=message.from_user.id)

    handler = getattr(commands, f"on_{name}")
    asyncio.run(handler(message, SimpleNamespace(args=args), w.api, w.bot, w.state, w.store))

    assert w.chat.new == [] and w.api.calls == []


@pytest.mark.parametrize(
    "name,args,method",
    [("note", "4", "get_video"), ("tag", "4", "get_video"), ("delete", "4", "get_video"),
     ("retry", "4", "retry_video"), ("retry", "4", "get_video"), ("archive", None, "list_videos"),
     ("archive", None, "list_videos"), ("search", "борщ", "search"), ("note", None, "list_videos")],
)
@pytest.mark.parametrize("err", [api_error("api_unavailable", 0), api_error("internal_error", 500)], ids=["down", "500"])
def test_command_during_a_server_failure_says_the_service_is_unavailable(name, args, method, err):
    w = World(failed())
    w.api.errors[method] = err
    if name == "retry" and method == "get_video":
        w.api.errors["retry_video"] = err

    new = w.command(name, args)

    assert UNAVAILABLE in texts(new)


@pytest.mark.parametrize("code,method", [("nt", "get_video"), ("tg", "get_video"), ("dl", "get_video"),
                                         ("rt", "retry_video"), ("tv", "get_video"), ("dy", "delete_video")])
def test_button_during_a_server_failure_toasts_the_same_text(code, method):
    w = World(failed())
    w.api.errors[method] = api_error("api_unavailable", 0)
    if code == "rt":
        w.api.errors["get_video"] = api_error("api_unavailable", 0)

    result = w.press(code)

    assert result.toast == UNAVAILABLE


@pytest.mark.parametrize(
    "err,expected",
    [(api_error("weird_code", 418), INTERNAL),
     (api_error("rate_limited", 429, retry_after=7), "❗ Лимит запросов. Подождите 7 с")],
    ids=["unknown", "rate_limit"],
)
@pytest.mark.parametrize("name,args,method", [("tag", "4", "get_video"), ("archive", None, "list_videos")])
def test_command_with_another_error_keeps_its_text_with_the_icon(name, args, method, err, expected):
    w = World(video())
    w.api.errors[method] = err

    new = w.command(name, args)

    assert expected in texts(new)


def test_button_with_a_rate_limit_toasts_the_same_text_as_the_command():
    w = World(video())
    w.api.errors["get_video"] = api_error("rate_limited", 429, retry_after=7)

    result = w.press("tg")

    assert result.toast == "❗ Лимит запросов. Подождите 7 с"


@pytest.mark.parametrize("name,args", [("note", "4"), ("tag", "4"), ("delete", "4"), ("retry", "4"), ("note", None)])
def test_command_calls_the_api_with_the_current_users_id(name, args):
    w = World(failed() if name == "retry" else video(), uid=OTHER)

    w.command(name, args)

    assert w.api.calls and {c[1] for c in w.api.calls} == {OTHER}
