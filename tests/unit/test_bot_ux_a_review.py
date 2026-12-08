"""Races between presses, Telegram failures around a save and the delete confirmation."""

import asyncio

import pytest
from aiogram.exceptions import TelegramNetworkError
from bot_support import ALLOWED, api_error, make_video

from unit.test_bot_ux_a_base import (
    CARD,
    TT,
    VID,
    World,
    buttons,
    link,
    patch_settings,
    plain,
    run,
    video,
    with_label,
)
from unit.test_bot_ux_a_input import YieldingStorage

RESTORE = "Вернуть прежнюю"
SAVED = "✅ Заметка сохранена для #4"
NOTE_FAILED = "❗ Не удалось сохранить заметку для #4. Попробуйте ещё раз, а если повторяется, сообщите администратору."


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def network_error():
    return TelegramNetworkError(method=None, message="connection reset")


def shown(messages) -> list[str]:
    return [plain(m.text) for m in messages]


def prompting(note=None, **kw) -> World:
    w = World(video(user_note=note, **kw))
    w.press("nt")
    if note:
        w.tap(CARD, "Заменить")
    return w


def test_remove_button_of_another_tag_screen_changes_nothing():
    w = World(video(ai_tags=["a", "b", "c"], user_tags=[]))
    w.press("tg")
    w.tap(CARD, "− Удалить")
    w.tap(CARD, "✕ a")
    old = w.data(CARD, "✕ b")
    w.command("tag", "4")

    w.press(old.a, old.v, old.i)

    assert w.api.names("patch_tags") == [("patch_tags", ALLOWED, VID, [], ["a"])]


def test_tag_over_the_request_limits_gets_the_tag_refusal():
    w = World(video())
    w.press("tg")
    w.press("ta")
    w.api.errors["patch_tags"] = api_error("invalid_request")

    new = w.say("x" * 70)

    assert shown(new)[-1].startswith("❗ Не удалось изменить теги") and w.mode()["kind"] == "tag"


def test_saved_note_is_reported_saved_when_later_edits_fail():
    w = prompting()
    w.bot.edit_error = network_error()

    new = w.say("заметка")

    assert shown(new)[-1] == SAVED and w.mode() is None
    assert w.api.videos[VID]["user_note"] == "заметка"


def test_note_is_saved_when_the_saving_message_cannot_be_sent():
    w = prompting()
    send = w.chat.answer

    async def flaky(text=None, **kw):
        if text.startswith("⏳"):
            raise network_error()
        return await send(text, **kw)

    w.chat.answer = flaky

    new = w.say("заметка")

    assert shown(new) == [SAVED] and w.api.videos[VID]["user_note"] == "заметка"


def test_link_intake_answers_anew_when_the_edit_fails_on_the_network():
    w = World()
    w.api.links = [link(13), link(14)]
    w.bot.edit_error = network_error()

    new = w.say(f"{TT}a {TT}b")

    assert len(w.api.names("post_link")) == 2 and len(new) == 4
    assert w.store.msgs == {(ALLOWED, 13): (ALLOWED, new[1].id), (ALLOWED, 14): (ALLOWED, new[3].id)}


def test_unexpected_save_crash_is_explained_and_keeps_waiting():
    w = prompting()
    w.api.errors["patch_note"] = RuntimeError("boom")

    new = w.say("заметка")

    assert shown(new) == [NOTE_FAILED] and w.mode()["kind"] == "note"


@pytest.mark.parametrize("action,done", [("Заменить", SAVED), ("Стереть", "🗑 Заметка к #4 стёрта")])
def test_changed_note_without_a_kept_previous_one_has_no_return_button(action, done):
    w = World(video(user_note="старая"))
    w.press("nt")

    async def broken(*args):
        raise ConnectionError

    w.store.set_prev_note = broken

    new = w.tap(CARD, action).new
    if action == "Заменить":
        new = w.say("новая")

    assert shown(new) == [done] and [b.text for b in buttons(new[-1].markup)] == ["◀ К видео #4"]


def test_erase_during_a_slow_save_keeps_the_saved_text_returnable():
    w = prompting("старая")

    async def go():
        entered, gate = asyncio.Event(), asyncio.Event()

        async def hold():
            if not entered.is_set():
                entered.set()
                await gate.wait()

        w.api.before["patch_note"] = hold
        saving = asyncio.create_task(w.asay("новая"))
        await asyncio.wait_for(entered.wait(), 5)
        erasing = asyncio.create_task(w.apress("ne"))
        for _ in range(20):
            await asyncio.sleep(0)
        gate.set()
        await asyncio.wait_for(asyncio.gather(saving, erasing), 5)

    run(go())

    assert w.api.videos[VID]["user_note"] is None
    assert w.store.prev[(ALLOWED, VID)]["note"] == "новая"


@pytest.mark.parametrize("code", ["nt", "ta"])
def test_double_tap_leaves_one_open_prompt(code):
    w = World(video(user_note=None), storage=YieldingStorage())

    async def go():
        await asyncio.gather(w.apress(code), w.apress(code))

    run(go())

    open_prompts = [m for m in w.chat.new if "Отмена" in [b.text for b in buttons(m.markup)]]
    assert len(open_prompts) == 1 and w.mode()["msg"] == open_prompts[0].id


@pytest.mark.parametrize(
    "reason,toast", [("too_long", "❗ Видео длиннее 30 минут"), ("too_large", "❗ Файл видео слишком большой")]
)
def test_old_retry_button_is_refused_for_a_video_over_the_limits(reason, toast):
    w = World(video(status="error", error_reason=reason))

    result = w.press("rt")

    assert result.toast.startswith(toast) and w.api.names("retry_video") == []


@pytest.mark.parametrize("way", ["tags", "delete"])
def test_returned_note_updates_the_card_reached_from_another_screen(way):
    w = World(video(user_note="старая"))
    w.press("nt")
    m = with_label(w.tap(CARD, "Стереть").new, RESTORE)
    w.tap(CARD, "◀ Готово")
    if way == "tags":
        w.tap(CARD, "Теги (2)")
        w.tap(CARD, "◀ Готово")
    else:
        w.tap(CARD, "Удалить")
        w.tap(CARD, "Отмена")

    w.tap(m.id, RESTORE)

    assert "старая" in w.text(CARD)


def test_delete_preview_counts_tags_and_marks_the_note():
    from app.bot.ui import delete_text

    text = plain(delete_text(make_video(5, ai_tags=["a", "b", "c"], user_tags=["d", "e"], user_note="n")))

    assert "Тегов: 5" in text and "Заметка: есть" in text


def test_delete_preview_prefers_the_summary_and_cuts_it():
    from app.bot.ui import delete_text

    text = plain(delete_text(make_video(5, title="Название", ai_summary="р" * 200)))

    assert "р" * 89 in text and "р" * 91 not in text and "Название" not in text


@pytest.mark.parametrize("title,expected", [("Название", "Название"), (None, "Удалить #5?")])
def test_delete_preview_without_a_summary_falls_back_without_none(title, expected):
    from app.bot.ui import delete_text

    text = plain(delete_text(make_video(5, title=title, ai_summary=None)))

    assert expected in text and "None" not in text
