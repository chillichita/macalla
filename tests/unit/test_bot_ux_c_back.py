"""The button that leads back to the video: where it appears and what a press does."""

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from bot_support import ALLOWED, api_error

from unit.test_bot_ux_a_base import (
    CARD,
    OTHER,
    TT,
    VID,
    Msg,
    World,
    link,
    patch_settings,
    plain,
    rows,
    run,
    video,
    with_label,
)
from unit.test_bot_ux_a_input import (
    KINDS,
    METHOD,
    TOO_LONG,
    editing,
    waiting,
)
from unit.test_bot_ux_a_note import CHANGE_FAILED, GONE, RESTORE, erase, save, screen
from unit.test_bot_ux_b_base import BACK, UNAVAILABLE, B
from unit.test_bot_ux_c_base import AGAIN, to_video

ONLY = [[to_video()]]
WITH_RESTORE = [[RESTORE], [to_video()]]


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def test_video_text_message_has_the_to_video_button():
    w = World(video(41, transcript="речь"))

    (m,) = w.press("tv", v=41).new

    assert rows(m.markup) == [[to_video(41)]]
    assert (w.data(m.id, to_video(41)).a, w.data(m.id, to_video(41)).v) == ("kv", 41)


def test_video_text_file_has_the_to_video_button():
    w = World(video(transcript="a" * 4097))

    (m,) = w.press("tv").new

    assert len(w.chat.docs) == 1 and rows(m.markup) == ONLY


def test_long_note_file_has_the_to_video_button():
    w = World(video(user_note="😀" * 2100))

    (m,) = w.press("nt").new

    assert len(w.chat.docs) == 1 and rows(m.markup) == ONLY


def test_first_saved_note_message_has_only_the_to_video_button():
    w = World(video(user_note=None))
    w.press("nt")

    (m,) = w.say("первая")

    assert rows(m.markup) == ONLY


@pytest.mark.parametrize("action", ["Дописать", "Заменить"])
def test_changed_note_message_has_the_to_video_row_under_the_return_button(action):
    w = screen("старая")

    (m,) = save(w, action, "новая")

    assert rows(m.markup) == WITH_RESTORE


def test_saved_note_without_a_kept_previous_one_has_only_the_to_video_button():
    w = screen("старая")

    async def broken(*args):
        raise ConnectionError

    w.store.set_prev_note = broken

    (m,) = save(w, "Заменить", "новая")

    assert rows(m.markup) == ONLY


def test_erased_note_message_has_the_to_video_row_under_the_return_button():
    w = screen("старая")

    m = erase(w)

    assert rows(m.markup) == WITH_RESTORE


def test_returned_note_message_keeps_both_rows_after_each_return():
    w = screen("старая")
    m = erase(w)

    w.tap(m.id, RESTORE)
    first = w.rows(m.id)
    w.tap(m.id, RESTORE)

    assert first == WITH_RESTORE and w.rows(m.id) == WITH_RESTORE


def test_return_of_an_old_version_removes_only_the_return_button():
    w = screen("первая")
    old = with_label(save(w, "Заменить", "вторая"), RESTORE)
    save(w, "Заменить", "третья")

    result = w.tap(old.id, RESTORE)

    assert result.toast == GONE and w.rows(old.id) == ONLY


def test_return_after_expiry_removes_only_the_return_button():
    w = screen("старая")
    m = erase(w)
    w.store.prev.clear()

    w.tap(m.id, RESTORE)

    assert w.rows(m.id) == ONLY


def test_added_tags_message_has_the_to_video_button():
    w, _ = waiting("tag")

    (m,) = w.say("новый")

    assert plain(m.text).startswith("✅ Добавлено к #4") and rows(m.markup) == ONLY


@pytest.mark.parametrize("kind", KINDS)
def test_input_cancelled_by_its_button_has_only_the_to_video_button(kind):
    w, prompt = waiting(kind)

    w.tap(prompt.id, "Отмена")

    assert w.rows(prompt.id) == ONLY


@pytest.mark.parametrize("kind", KINDS)
def test_input_cancelled_by_another_button_has_only_the_to_video_button(kind):
    w, prompt = waiting(kind)

    w.press("dl")

    assert w.rows(prompt.id) == ONLY


@pytest.mark.parametrize("kind", KINDS)
def test_input_cancelled_by_a_command_has_only_the_to_video_button(kind):
    w, prompt = waiting(kind)

    w.command("archive")

    assert w.rows(prompt.id) == ONLY


@pytest.mark.parametrize("first,second", [("nt", "ta"), ("ta", "nt")])
def test_input_replaced_by_a_new_one_leads_to_its_own_video(first, second):
    w = World(video(user_note=None), video(5, user_note=None))
    (old,) = w.press(first).new

    w.press(second, v=5)

    assert w.rows(old.id) == ONLY


@pytest.mark.parametrize("kind", KINDS)
def test_input_cancelled_by_a_link_has_only_the_to_video_button(kind):
    w, prompt = waiting(kind)
    w.api.links = [link(13)]

    w.say(TT + "abc/")

    assert w.rows(prompt.id) == ONLY and AGAIN not in str(w.rows(prompt.id))


@pytest.mark.parametrize(
    "err", [api_error("api_unavailable", 0), api_error("weird_code", 418)], ids=["unavailable", "other"]
)
@pytest.mark.parametrize("kind", KINDS)
def test_save_failure_message_has_the_to_video_button(kind, err):
    w, prompt = waiting(kind)
    w.api.errors[METHOD[kind]] = err

    (m,) = w.say("текст")

    assert rows(m.markup) == ONLY and w.rows(prompt.id) == [["Отмена"]]


def test_append_read_failure_message_has_the_to_video_button():
    w = editing("Дописать")
    w.api.errors["get_video"] = api_error("api_unavailable", 0)

    new = w.say("ещё")

    assert rows(new[-1].markup) == ONLY


@pytest.mark.parametrize(
    "tags,text", [([f"t{i}" for i in range(10)], "лишний"), ([], "x" * 33)], ids=["limit", "length"]
)
def test_refused_tag_message_has_the_to_video_button(tags, text):
    w, _ = waiting("tag", video(ai_tags=[], user_tags=tags))

    new = w.say(text)

    assert rows(new[-1].markup) == ONLY


@pytest.mark.parametrize("action", ["first", "Дописать", "Заменить"])
def test_over_long_note_message_has_the_to_video_button(action):
    w = editing(action)

    (m,) = w.say("я" * 4001)

    assert plain(m.text) == TOO_LONG and rows(m.markup) == ONLY


def test_note_that_does_not_fit_message_has_the_to_video_button():
    w = editing("Дописать", note="a" * 3990)

    (m,) = w.say("b" * 20)

    assert plain(m.text).startswith("❗ Не помещается") and rows(m.markup) == ONLY


def test_erase_failure_message_has_the_to_video_button():
    w = screen("старая")
    w.api.errors["patch_note"] = api_error("internal_error", 500)

    w.tap(CARD, "Стереть")

    (m,) = [x for x in w.chat.msgs.values() if plain(x.text) == CHANGE_FAILED]
    assert rows(m.markup) == ONLY


@pytest.mark.parametrize("status", ["pending", "processing", "error"])
@pytest.mark.parametrize("name", ["note", "tag"])
def test_command_refusal_for_an_unfinished_video_has_the_to_video_button(name, status):
    w = World(video(status=status))

    (m,) = w.command(name, "4")

    assert rows(m.markup) == ONLY


@pytest.mark.parametrize("status", ["done", "pending"])
def test_retry_command_refusal_has_the_to_video_button(status):
    w = World(video(status=status))

    (m,) = w.command("retry", "4")

    assert plain(m.text).startswith("❗ Повторить можно только видео с ошибкой") and rows(m.markup) == ONLY


FALLBACKS = [("done", "Уже в архиве #5"), ("error", "Ошибка обработки #5")]


@pytest.mark.parametrize("status,expected", FALLBACKS)
def test_link_answer_without_a_card_has_the_to_video_button(status, expected):
    w = World()
    w.api.links = [link(5, status, duplicate=True)]
    w.api.errors["get_video"] = api_error("api_unavailable", 0)

    (m,) = w.say(TT + "abc")

    assert expected in plain(m.text) and rows(m.markup) == [[to_video(5)]]


@pytest.mark.parametrize("status,expected", FALLBACKS)
def test_link_answer_without_a_card_sent_anew_keeps_the_to_video_button(status, expected):
    w = World()
    w.api.links = [link(5, status, duplicate=True)]
    w.api.errors["get_video"] = api_error("api_unavailable", 0)
    w.bot.edit_error = TelegramBadRequest(method=None, message="message to edit not found")

    new = w.say(TT + "abc")

    assert expected in plain(new[-1].text) and rows(new[-1].markup) == [[to_video(5)]]


def note_message(*videos, uid=ALLOWED) -> B:
    """Put a message with the to-video button into the chat as message CARD."""
    from app.bot import ui

    w = B(*videos, uid=uid)
    data = ui.Cb(a="kv", v=VID).pack()
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=to_video(), callback_data=data)]])
    w.chat.msgs[CARD] = Msg(CARD, "about the video", kb)
    return w


def assert_message_untouched(w: B, markup):
    assert w.chat.msgs[CARD].text == "about the video" and w.chat.msgs[CARD].markup is markup
    assert all(i != CARD for i, _ in w.chat.edits)


def test_to_video_press_sends_the_card_as_a_new_message_and_keeps_the_pressed_one():
    w = note_message(video())
    markup = w.chat.msgs[CARD].markup

    (card,) = w.tap(CARD, to_video()).new

    assert "Борщ" in w.text(card.id) and "Удалить" in w.labels(card.id)
    assert_message_untouched(w, markup)
    assert w.api.names("get_video") == [("get_video", ALLOWED, VID)]


def test_to_video_card_has_no_way_back_to_results_even_after_the_tags_screen():
    w = note_message(video())
    w.show("archive")
    (card,) = w.tap(CARD, to_video()).new
    first = w.labels(card.id)

    w.tap(card.id, "Теги (2)")
    w.tap(card.id, "◀ Готово")

    assert BACK[0] not in first and BACK[0] not in w.labels(card.id) and "Удалить" in w.labels(card.id)


def test_to_video_press_on_a_failed_video_sends_its_error_card():
    w = note_message(video(status="error", error_reason="llm_error"))

    (card,) = w.tap(CARD, to_video()).new

    assert "Повторить" in w.labels(card.id)


@pytest.mark.parametrize("kind", KINDS)
def test_to_video_press_keeps_the_input_open(kind):
    w = note_message(video())
    (prompt,) = w.press({"note": "nt", "tag": "ta"}[kind], on=60).new
    mode = w.mode()
    markup = w.chat.msgs[CARD].markup

    w.tap(CARD, to_video())

    assert w.mode() == mode and w.rows(prompt.id) == [["Отмена"]]
    assert_message_untouched(w, markup)
    w.say("после просмотра")
    assert len(w.api.names(METHOD[kind])) == 1


def test_to_video_press_keeps_the_search_waiting_for_a_word():
    w = note_message(video())
    (find,) = w.command("search")

    w.tap(CARD, to_video())

    assert w.mode()["kind"] == "search" and w.rows(find.id) == [["Отмена"]]
    w.say("борщ")
    assert w.api.searched == [(ALLOWED, "борщ", 0)]


@pytest.mark.parametrize("foreign", [False, True], ids=["deleted", "other_user"])
def test_to_video_press_for_a_missing_video_gives_only_a_toast(foreign):
    w = note_message(*([video(title="Чужое видео")] if foreign else []))
    if foreign:
        w.api.owner[VID] = OTHER
    markup = w.chat.msgs[CARD].markup

    result = w.tap(CARD, to_video())

    assert result.toast == "❗ Видео уже удалено" and result.new == []
    assert_message_untouched(w, markup)
    assert all("Чужое видео" not in plain(m.text) for m in w.chat.msgs.values())


def test_to_video_press_during_a_server_failure_toasts_and_keeps_the_message():
    w = note_message(video())
    w.api.errors["get_video"] = api_error("api_unavailable", 0)
    markup = w.chat.msgs[CARD].markup

    result = w.tap(CARD, to_video())

    assert result.toast == UNAVAILABLE and result.new == []
    assert_message_untouched(w, markup)


def test_to_video_press_asks_with_the_current_users_id():
    w = note_message(video(), uid=OTHER)

    run(w.apress("kv"))

    assert w.api.names("get_video") == [("get_video", OTHER, VID)]
