"""Note screen, its actions and returning the previous note."""

import asyncio
import re

import pytest
from aiogram.types import BufferedInputFile
from bot_support import ALLOWED, api_error

from unit.test_bot_ux_a_base import (
    CARD,
    OTHER,
    VID,
    World,
    buttons,
    lines,
    patch_settings,
    plain,
    run,
    utf16,
    video,
    with_label,
)

SCREEN_ROWS = [["Дописать", "Заменить"], ["Стереть", "◀ Готово"]]
EMPTY_ROWS = [["Добавить", "◀ Готово"]]
RESTORE = "Вернуть прежнюю"
TO_VIDEO = ["◀ К видео #4"]
RESTORED = "✅ Прежняя заметка возвращена для #4"
GONE = "❗ Прежняя заметка уже недоступна"
CHANGE_FAILED = "❗ Не удалось изменить заметку для #4. Попробуйте ещё раз через пару минут."


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def screen(note="старая", **over) -> World:
    w = World(video(user_note=note, **over))
    w.press("nt")
    return w


def note(w: World):
    return w.api.videos[VID]["user_note"]


def pre(w: World) -> str:
    found = re.search(r"<pre>(.*?)</pre>", w.chat.msgs[CARD].text, re.S)
    assert found, w.chat.msgs[CARD].text
    return plain(found.group(1)).strip("\n")


def save(w: World, action: str, text: str):
    """Press a note screen button, send the text and return the messages sent in answer to it."""
    w.tap(CARD, action)
    return w.say(text)


def erase(w: World):
    return with_label(w.tap(CARD, "Стереть").new, RESTORE)


def has_restore(messages) -> bool:
    return any(b.text == RESTORE for m in messages for b in buttons(m.markup))


def test_note_button_without_a_note_sends_a_prompt_at_once():
    w = World(video(user_note=None))

    result = w.press("nt")

    (prompt,) = result.new
    text = w.text(prompt.id)
    assert "Напишите текст заметки для #4." in text and "Жду 5 минут" in text
    assert w.rows(prompt.id) == [["Отмена"]]
    assert w.mode()["kind"] == "note" and w.mode()["vid"] == VID


def test_note_button_without_a_note_leaves_the_card_in_place():
    w = World(video(user_note=None))
    w.press("dn")
    before = (w.chat.msgs[CARD].text, w.rows())

    w.press("nt")

    assert (w.chat.msgs[CARD].text, w.rows()) == before


def test_note_button_with_a_note_turns_the_card_into_the_note_screen():
    w = World(video(user_note="первая строка\nвторая"))

    result = w.press("nt")

    assert result.new == []
    assert lines(w.chat.msgs[CARD].text)[0] == "Заметка #4"
    assert pre(w) == "первая строка\nвторая"
    assert w.rows() == SCREEN_ROWS and w.mode() is None


def test_note_screen_escapes_the_note():
    w = screen("</pre><b>x</b> & y")

    assert "&lt;/pre&gt;&lt;b&gt;x&lt;/b&gt; &amp; y" in w.chat.msgs[CARD].text
    assert w.chat.msgs[CARD].text.count("</pre>") == 1


def test_note_screen_that_fits_sends_no_file():
    w = screen("я" * 3900)

    assert w.chat.docs == [] and pre(w) == "я" * 3900


def test_note_screen_over_the_limit_shows_the_start_and_sends_a_file():
    long = "😀" * 2100

    w = screen(long)

    text = w.chat.msgs[CARD].text
    assert utf16(plain(text)) <= 4096 and "…" in text and "😀" * 100 in text
    assert w.rows() == SCREEN_ROWS
    ((document, caption),) = w.chat.docs
    assert isinstance(document, BufferedInputFile) and document.filename == "note-4.txt"
    assert document.data.decode("utf-8-sig") == long and plain(caption) == "Заметка #4"


def test_note_screen_refresh_does_not_send_the_file_again():
    w = screen("😀" * 2100)

    save(w, "Дописать", "хвост")

    assert note(w).endswith("\nхвост") and len(w.chat.docs) == 1


def test_note_screen_done_returns_the_card():
    w = screen()

    w.tap(CARD, "◀ Готово")

    labels = [x for row in w.rows() for x in row]
    assert "Борщ" in w.text() and "Заметка" in labels and "Дописать" not in labels


@pytest.mark.parametrize(
    "button,prompt_text,op",
    [
        ("Дописать", "Пришлите, что дописать в заметку #4.", "append"),
        ("Заменить", "Напишите новый текст заметки #4, он заменит старый.", "replace"),
    ],
)
def test_note_screen_action_sends_its_prompt(button, prompt_text, op):
    w = screen()

    result = w.tap(CARD, button)

    (prompt,) = result.new
    assert prompt_text in w.text(prompt.id) and "Жду 5 минут" in w.text(prompt.id)
    assert w.rows(prompt.id) == [["Отмена"]]
    assert w.mode()["kind"] == "note" and w.mode()["op"] == op


def test_note_append_adds_a_new_line_to_the_note_read_at_save_time():
    w = screen("старая")
    w.tap(CARD, "Дописать")
    w.api.videos[VID]["user_note"] = "изменена снаружи"

    w.say("ещё")

    assert note(w) == "изменена снаружи\nещё"


def test_note_replace_overwrites_the_note():
    w = screen("старая")

    save(w, "Заменить", "новая")

    assert note(w) == "новая"
    assert w.api.names("patch_note") == [("patch_note", ALLOWED, VID, "новая")]


@pytest.mark.parametrize("action,expected", [("Дописать", "старая\nновая"), ("Заменить", "новая")])
def test_note_save_from_the_screen_refreshes_the_screen(action, expected):
    w = screen("старая")

    save(w, action, "новая")

    assert pre(w) == expected and w.rows() == SCREEN_ROWS


def test_single_dash_in_note_mode_is_ordinary_text():
    w = screen("старая")

    save(w, "Заменить", "-")

    assert note(w) == "-"


def test_erase_shows_erasing_before_the_api_is_called():
    w = screen()
    seen = []

    async def record():
        seen.append(plain(w.chat.new[-1].text))

    w.api.before["patch_note"] = record

    w.tap(CARD, "Стереть")

    assert seen == ["⏳ Стираю заметку…"]


def test_erase_clears_the_note_and_offers_to_return_it():
    w = screen()

    result = w.tap(CARD, "Стереть")

    (m,) = result.new
    assert m.sent == "⏳ Стираю заметку…" and plain(m.text) == "🗑 Заметка к #4 стёрта"
    assert w.rows(m.id) == [[RESTORE], TO_VIDEO]
    assert w.api.names("patch_note") == [("patch_note", ALLOWED, VID, None)]


def test_erase_updates_the_screen_to_no_note():
    w = screen()

    w.tap(CARD, "Стереть")

    assert lines(w.chat.msgs[CARD].text) == ["Заметка #4", "Заметки нет."]
    assert w.rows() == EMPTY_ROWS


def test_erase_when_the_note_is_already_gone_only_updates_the_screen():
    w = screen()
    w.api.videos[VID]["user_note"] = None

    result = w.tap(CARD, "Стереть")

    assert result.new == [] and w.api.names("patch_note") == []
    assert "Заметки нет." in w.text() and w.rows() == EMPTY_ROWS


def test_add_on_the_empty_screen_sends_the_replace_prompt_and_saves():
    w = screen()
    w.tap(CARD, "Стереть")

    (prompt,) = w.tap(CARD, "Добавить").new
    w.say("снова")

    assert "Напишите новый текст заметки #4, он заменит старый." in prompt.sent
    assert note(w) == "снова" and pre(w) == "снова"


def test_first_note_has_no_return_button():
    w = World(video(user_note=None))
    w.press("nt")

    new = w.say("первая")

    assert not has_restore(new)


@pytest.mark.parametrize("action", ["Дописать", "Заменить"])
def test_changed_note_offers_return_with_the_stored_version(action):
    w = screen("старая")

    new = save(w, action, "новая")

    m = with_label(new, RESTORE)
    stored = run(w.store.get_prev_note(ALLOWED, VID))
    assert plain(m.text) == "✅ Заметка сохранена для #4" and stored["note"] == "старая"
    cb = w.data(m.id, RESTORE)
    assert (cb.a, cb.v, cb.i) == ("nu", VID, stored["ver"])


def test_erased_note_is_stored_for_this_user_and_video_only():
    w = screen("старая")

    w.tap(CARD, "Стереть")

    assert list(w.store.prev) == [(ALLOWED, VID)] and w.store.prev[(ALLOWED, VID)]["note"] == "старая"


@pytest.mark.parametrize("action", ["Дописать", "Заменить"])
def test_return_restores_the_previous_note_in_the_same_message(action):
    w = screen("старая")
    m = with_label(save(w, action, "новая"), RESTORE)

    result = w.tap(m.id, RESTORE)

    assert result.new == [] and note(w) == "старая"
    assert w.text(m.id) == RESTORED and w.rows(m.id) == [[RESTORE], TO_VIDEO]


def test_return_pressed_again_swaps_the_notes_back():
    w = screen("старая")
    m = with_label(save(w, "Заменить", "новая"), RESTORE)
    w.tap(m.id, RESTORE)

    w.tap(m.id, RESTORE)

    assert note(w) == "новая" and w.rows(m.id) == [[RESTORE], TO_VIDEO]


def test_return_after_erase_can_go_back_to_no_note():
    w = screen("старая")
    m = erase(w)
    w.tap(m.id, RESTORE)

    w.tap(m.id, RESTORE)

    assert note(w) is None and w.api.names("patch_note")[-1] == ("patch_note", ALLOWED, VID, None)


def test_return_updates_the_note_screen_of_that_video():
    w = screen("старая")
    m = erase(w)

    w.tap(m.id, RESTORE)

    assert pre(w) == "старая" and w.rows() == SCREEN_ROWS


def test_return_updates_the_card_the_screen_was_closed_into():
    w = screen("старая")
    m = erase(w)
    w.tap(CARD, "◀ Готово")

    w.tap(m.id, RESTORE)

    assert "старая" in w.text(CARD) and "Удалить" in [x for row in w.rows() for x in row]


def test_return_leaves_a_message_that_now_shows_another_screen():
    w = screen("старая")
    m = erase(w)
    w.tap(CARD, "◀ Готово")
    w.tap(CARD, "Теги (2)")

    w.tap(m.id, RESTORE)

    assert lines(w.chat.msgs[CARD].text)[0] == "Теги #4" and note(w) == "старая"


def test_return_button_of_an_old_version_is_refused_and_removed():
    w = screen("первая")
    old = with_label(save(w, "Заменить", "вторая"), RESTORE)
    save(w, "Заменить", "третья")
    writes = len(w.api.names("patch_note"))

    result = w.tap(old.id, RESTORE)

    assert result.toast == GONE
    assert note(w) == "третья" and len(w.api.names("patch_note")) == writes
    assert not has_restore([w.chat.msgs[old.id]])


def test_return_after_the_stored_note_expired_is_refused_and_removed():
    w = screen("старая")
    m = erase(w)
    w.store.prev.clear()

    result = w.tap(m.id, RESTORE)

    assert result.toast == GONE and note(w) is None
    assert not has_restore([w.chat.msgs[m.id]])


def test_return_does_not_use_another_users_previous_note():
    w = World(video(user_note="своя"))
    ver = run(w.store.set_prev_note(OTHER, VID, "чужая"))

    result = w.press("nu", i=ver)

    assert result.toast == GONE and note(w) == "своя"
    assert w.api.names("patch_note") == []


def test_return_tapped_twice_at_once_keeps_both_notes():
    w = screen("старая")
    m = with_label(save(w, "Заменить", "новая"), RESTORE)
    cb = w.data(m.id, RESTORE)

    async def go():
        await asyncio.gather(*[w.apress(cb.a, cb.v, cb.i, on=m.id) for _ in range(2)])

    run(go())

    assert note(w) == "старая" and w.store.prev[(ALLOWED, VID)]["note"] == "новая"
    assert w.rows(m.id) == [[RESTORE], TO_VIDEO]


def test_return_button_is_refused_after_a_note_was_added_over_an_erased_one():
    w = screen("старая")
    m = erase(w)
    save(w, "Добавить", "другая")

    result = w.tap(m.id, RESTORE)

    assert result.toast == GONE and note(w) == "другая"


def test_erase_failure_is_explained():
    w = screen()
    w.api.errors["patch_note"] = api_error("internal_error", 500)

    result = w.tap(CARD, "Стереть")

    shown = [result.toast, *(plain(m.text) for m in result.new)]
    assert CHANGE_FAILED in shown and "⏳ Стираю заметку…" not in shown
    assert note(w) == "старая"


def test_return_failure_is_explained():
    w = screen()
    m = erase(w)
    w.api.errors["patch_note"] = api_error("internal_error", 500)

    result = w.tap(m.id, RESTORE)

    assert CHANGE_FAILED in [result.toast, *(plain(x.text) for x in w.chat.msgs.values())]
    assert note(w) is None


def test_every_api_call_of_the_note_tag_and_delete_flows_carries_the_current_user():
    w = World(video(user_note="n", transcript="речь"), uid=OTHER)
    w.press("nt")
    m = with_label(save(w, "Дописать", "ещё"), RESTORE)
    w.tap(m.id, RESTORE)
    w.tap(CARD, "Стереть")
    w.tap(CARD, "◀ Готово")
    w.tap(CARD, "Текст видео")
    w.tap(CARD, "Теги (2)")
    w.tap(CARD, "+ Добавить")
    w.say("новый")
    w.tap(CARD, "− Удалить")
    w.tap(CARD, "✕ суп")
    w.tap(CARD, "Вернуть «суп»")
    w.tap(CARD, "◀ Назад")
    w.tap(CARD, "◀ Готово")
    w.tap(CARD, "Удалить")
    w.tap(CARD, "Удалить")

    assert {c[1] for c in w.api.calls} == {OTHER}
    assert {c[0] for c in w.api.calls} >= {"get_video", "patch_note", "patch_tags", "delete_video"}
    assert all(key[0] == OTHER for key in w.store.prev)
