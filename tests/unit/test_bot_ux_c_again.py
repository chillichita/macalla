"""The button that starts an expired note or tag input over."""

import asyncio
import time

import pytest
from bot_support import api_error

from unit.test_bot_ux_a_base import (
    CARD,
    OTHER,
    VID,
    World,
    lines,
    patch_settings,
    run,
    video,
)
from unit.test_bot_ux_a_commands import NOT_PROCESSED, NOT_READY
from unit.test_bot_ux_a_input import DEAD_CANCEL, TIMED_OUT
from unit.test_bot_ux_b_base import UNAVAILABLE
from unit.test_bot_ux_c_base import AGAIN, to_video

# The position of an operation is the i of its callback data.
OPS = ["first", "append", "replace", "tag"]
EXPIRED_ROWS = [[AGAIN], [to_video()]]
PROMPTS = {
    "first": "Напишите текст заметки для #4.",
    "append": "Пришлите, что дописать в заметку #4.",
    "replace": "Напишите новый текст заметки #4, он заменит старый.",
    "tag": "Напишите новый тег для #4. Несколько тегов через запятую.",
}


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def kind(op: str) -> str:
    return "tag" if op == "tag" else "note"


def world(op: str, **kw) -> World:
    return World(video(user_note=None if op == "first" else "старая"), **kw)


async def ask(w: World, op: str):
    """Start the input of one operation from its buttons and return the prompt."""
    if op in ("append", "replace"):
        await w.apress("nt")
    code = {"first": "nt", "append": "na", "replace": "nw", "tag": "ta"}[op]
    (prompt,) = (await w.apress(code)).new
    return prompt


def expired(monkeypatch, op: str, **kw):
    """Let the timer of one input run out and return the world and the former prompt."""
    from app.bot import modes
    from app.config import settings

    names = ("bot_note_timeout", "bot_tag_timeout")
    for name in names:
        monkeypatch.setattr(settings, name, 0)
    w = world(op, **kw)

    async def go():
        prompt = await ask(w, op)
        loop = asyncio.get_running_loop()
        await asyncio.wait_for(asyncio.gather(*[x for x in modes._tasks if x.get_loop() is loop]), 5)
        return prompt

    prompt = run(go())
    for name in names:
        monkeypatch.setattr(settings, name, 300)
    return w, prompt


def writes(w: World) -> list:
    return [c for c in w.api.calls if c[0] in ("patch_note", "patch_tags")]


@pytest.mark.parametrize("op", OPS)
def test_input_timeout_offers_to_write_again_above_the_to_video_button(monkeypatch, op):
    w, prompt = expired(monkeypatch, op)

    assert w.text(prompt.id) == TIMED_OUT[kind(op)]
    assert w.rows(prompt.id) == EXPIRED_ROWS
    cb = w.data(prompt.id, AGAIN)
    assert (cb.a, cb.v, cb.i) == ("ag", VID, OPS.index(op))


@pytest.mark.parametrize("op", OPS)
def test_text_after_the_deadline_offers_to_write_again(op):
    w = world(op)
    prompt = run(ask(w, op))
    w.set_deadline(time.time() - 1)

    w.say("поздно")

    assert writes(w) == [] and w.rows(prompt.id) == EXPIRED_ROWS
    assert w.data(prompt.id, AGAIN).i == OPS.index(op)


@pytest.mark.parametrize("how", ["state_lost", "deadline_passed"])
@pytest.mark.parametrize("op", OPS)
def test_dead_cancel_offers_to_write_again_the_same_input(op, how):
    w = world(op)
    prompt = run(ask(w, op))
    if how == "state_lost":
        run(w.state.clear())
    else:
        w.set_deadline(time.time() - 1)

    result = w.tap(prompt.id, "Отмена")

    assert DEAD_CANCEL[kind(op)] in (result.toast, w.text(prompt.id))
    assert w.rows(prompt.id) == EXPIRED_ROWS
    cb = w.data(prompt.id, AGAIN)
    assert (cb.a, cb.v, cb.i) == ("ag", VID, OPS.index(op))


@pytest.mark.parametrize("op", OPS)
def test_write_again_sends_a_new_prompt_for_the_same_input(monkeypatch, op):
    w, old = expired(monkeypatch, op)

    (prompt,) = w.tap(old.id, AGAIN).new

    assert PROMPTS[op] in w.text(prompt.id) and "Жду 5 минут" in w.text(prompt.id)
    assert w.rows(prompt.id) == [["Отмена"]]
    mode = w.mode()
    assert (mode["kind"], mode["vid"], mode["msg"]) == (kind(op), VID, prompt.id)
    if op in ("append", "replace"):
        assert mode["op"] == op


@pytest.mark.parametrize("op,saved", [("first", "новый"), ("append", "старая\nновый"), ("replace", "новый")])
def test_note_sent_after_write_again_is_saved_the_same_way(monkeypatch, op, saved):
    w, old = expired(monkeypatch, op)
    w.tap(old.id, AGAIN)

    w.say("новый")

    assert w.api.videos[VID]["user_note"] == saved and w.mode() is None


def test_tag_sent_after_write_again_is_added(monkeypatch):
    w, old = expired(monkeypatch, "tag")
    w.tap(old.id, AGAIN)

    w.say("новый")

    assert "новый" in w.api.videos[VID]["user_tags"] and w.mode() is None


def test_write_again_for_a_first_note_opens_the_screen_when_a_note_appeared(monkeypatch):
    w, old = expired(monkeypatch, "first")
    w.api.videos[VID]["user_note"] = "появилась"

    w.tap(old.id, AGAIN)

    screens = [m for m in w.chat.msgs.values() if lines(m.text)[:1] == ["Заметка #4"]]
    assert len(screens) == 1 and "появилась" in lines(screens[0].text)
    assert "Дописать" in [b for row in w.rows(screens[0].id) for b in row]
    assert w.mode() is None and writes(w) == []


@pytest.mark.parametrize("status,toast", [("pending", NOT_READY), ("processing", NOT_READY), ("error", NOT_PROCESSED)])
@pytest.mark.parametrize("op", OPS)
def test_write_again_for_an_unfinished_video_is_refused_with_a_toast(monkeypatch, op, status, toast):
    w, old = expired(monkeypatch, op)
    w.api.videos[VID]["status"] = status

    result = w.tap(old.id, AGAIN)

    assert result.toast == toast and result.new == [] and w.mode() is None


@pytest.mark.parametrize("foreign", [False, True], ids=["deleted", "other_user"])
@pytest.mark.parametrize("op", OPS)
def test_write_again_for_a_missing_video_marks_the_message_deleted(monkeypatch, op, foreign):
    w, old = expired(monkeypatch, op)
    if foreign:
        w.api.owner[VID] = OTHER
    else:
        del w.api.videos[VID]

    result = w.tap(old.id, AGAIN)

    assert result.toast == "❗ Видео уже удалено" and result.new == [] and w.mode() is None
    assert w.text(old.id) == "🗑 Удалено #4" and w.rows(old.id) == [["Архив"]]


@pytest.mark.parametrize("op", OPS)
def test_write_again_works_without_any_stored_state(op):
    w = world(op)

    (prompt,) = w.press("ag", i=OPS.index(op)).new

    assert PROMPTS[op] in w.text(prompt.id) and w.mode()["kind"] == kind(op)


@pytest.mark.parametrize(
    "op,other,cancelled",
    [("first", "ta", "Тег не добавлен: отменено."), ("tag", "nt", "Заметка не сохранена: отменено.")],
)
def test_write_again_cancels_another_current_input(op, other, cancelled):
    w = world("first")
    (current,) = w.press(other).new

    w.press("ag", i=OPS.index(op))

    assert w.text(current.id) == cancelled and w.rows(current.id) == [[to_video()]]
    assert w.mode()["kind"] == kind(op)


def test_write_again_during_a_server_failure_toasts_and_starts_nothing():
    w = world("first")
    w.api.errors["get_video"] = api_error("api_unavailable", 0)

    result = w.press("ag", i=0, on=CARD)

    assert result.toast == UNAVAILABLE and result.new == [] and w.mode() is None


@pytest.mark.parametrize("op", OPS)
def test_write_again_calls_the_api_with_the_current_users_id(monkeypatch, op):
    w, old = expired(monkeypatch, op, uid=OTHER)
    w.tap(old.id, AGAIN)

    w.say("новый")

    assert writes(w) and {c[1] for c in w.api.calls} == {OTHER}
