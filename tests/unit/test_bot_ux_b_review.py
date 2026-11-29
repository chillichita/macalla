"""Concurrent opening of the Find screen, the back row after a retry, and a failed answer during link intake."""

import asyncio

import pytest
from aiogram.exceptions import TelegramNetworkError
from bot_support import ALLOWED

from unit.test_bot_ux_a_base import VID, link, patch_settings, real_store, rows, run
from unit.test_bot_ux_b_base import BACK, B, failed

CANCEL = [["Отмена"]]
ITEM = "#4 · Борщ"


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def slow(w: B, text: str):
    """Return a message whose answers take long enough for another handler to run to the end meanwhile."""
    message = w.message(text)

    async def answer(reply, **kw):
        for _ in range(20):
            await asyncio.sleep(0)
        return await w.chat.answer(reply, **kw)

    message.answer = answer
    return message


def test_find_pressed_twice_at_once_leaves_one_screen_with_cancel():
    from app.bot import commands

    w = B()

    async def go():
        await asyncio.gather(*[commands.on_find(w.message("Найти"), w.bot, w.state) for _ in range(2)])

    run(go())

    open_screens = [m.id for m in w.chat.new if rows(m.markup) == CANCEL]
    assert len(w.chat.new) == 2 and open_screens == [w.mode()["msg"]]


def test_note_pressed_while_find_is_opening_waits_for_the_note():
    from app.bot import commands

    w = B(failed(status="done", error_reason=None, user_note=None))

    async def go():
        await asyncio.gather(commands.on_find(slow(w, "Найти"), w.bot, w.state), w.apress("nt"))

    run(go())

    assert w.mode()["kind"] == "note"
    assert all(rows(m.markup) != CANCEL or m.id == w.mode()["msg"] for m in w.chat.new)


def retried_and_delivered(w: B, on: int):
    from app.bot import events

    w.tap(on, "Повторить")
    w.api.videos[VID].update(status="done", error_reason=None)
    run(events.deliver(w.bot, w.api, ALLOWED, VID, w.store))


def test_card_after_a_retry_from_results_has_the_back_row():
    w = B(failed())
    m = w.show("errors")
    w.tap(m.id, ITEM)

    retried_and_delivered(w, m.id)

    assert "Принято #4" in w.text(m.id) and w.rows(m.id)[-1] == BACK


def test_card_after_a_retry_outside_results_has_no_back_row():
    w = B(failed())
    m = w.command("retry", str(VID))[-1]
    w.api.videos[VID].update(status="error", error_reason="llm_error")
    w.press("mo", on=m.id)

    retried_and_delivered(w, m.id)

    assert "Борщ" in w.text(m.id) and BACK[0] not in w.labels(m.id)


def test_store_keeps_the_back_flag_until_the_next_message_is_recorded():
    store, _ = real_store()

    run(store.set_msg(VID, 1, 2, back=True))
    first = run(store.get_msg(VID)), run(store.msg_has_back(VID))
    run(store.set_msg(VID, 1, 3))

    assert first == ((1, 2), True)
    assert (run(store.get_msg(VID)), run(store.msg_has_back(VID))) == ((1, 3), False)


def test_links_after_a_failed_unsupported_answer_are_still_taken():
    from app.bot import handlers

    w = B()
    w.api.links = [link(13)]
    message = w.message("https://youtu.be/abc https://vm.tiktok.com/abc/")
    failures = [TelegramNetworkError(method=None, message="connection reset")]

    async def answer(text, **kw):
        if failures:
            raise failures.pop()
        return await w.chat.answer(text, **kw)

    message.answer = answer

    run(handlers.on_text(message, w.api, w.bot, w.store, w.state))

    assert [c[2] for c in w.api.names("post_link")] == ["https://vm.tiktok.com/abc/"]
