"""Languages: order of one user's updates, totals of a long batch, the bottom keyboard and a restart."""

import asyncio
from types import SimpleNamespace

import pytest
from bot_support import ALLOWED

from unit.test_bot_lang_base import (
    RU_BUTTON,
    UK_BUTTON,
    UK_SUMMARY,
    in_lang,
    lang_harness,
    said,
    say,
    table,
    tap,
)
from unit.test_bot_ux_a_base import TT, link, video


def test_language_middleware_hands_over_one_users_updates_in_arrival_order():
    from app.bot.language import LanguageMiddleware

    order = []

    class Api:
        def __init__(self):
            self.calls = 0

        async def get_settings(self, tg):
            self.calls += 1
            # The answer about the first update arrives later than the second one would.
            if self.calls == 1:
                for _ in range(20):
                    await asyncio.sleep(0)
            return {"language": "ru", "summary_language": "ru"}

    class Bot:
        session = type("Session", (), {})()

        async def set_my_commands(self, commands, scope=None):
            return True

    async def go():
        middleware, data = LanguageMiddleware(), {"api": Api(), "bot": Bot()}
        data["event_from_user"] = SimpleNamespace(id=ALLOWED, language_code="ru")

        async def handler(event, data):
            order.append(event)

        await asyncio.gather(*[middleware(handler, n, data) for n in (1, 2, 3)])

    asyncio.run(go())

    assert order == [1, 2, 3]


@pytest.mark.parametrize("before,after", [("ru", "uk"), ("uk", "ru")])
def test_language_changed_while_a_batch_runs_is_used_for_its_totals(monkeypatch, before, after):
    ids = [1, 2, 3, 4]
    with lang_harness(monkeypatch, *[video(i) for i in ids], saved=(before, before)) as h:
        h.api.links = [link(i) for i in ids]
        real = h.api.get_video

        async def get_video(tg, vid):
            h.api.store_languages(tg, after, after)
            return await real(tg, vid)

        h.api.get_video = get_video

        (m,) = say(h, " ".join(f"{TT}x{i}" for i in ids))

        assert h.lines(m.id)[0] == said(after, "batch_done", ok=4, n=4)[0]


def keyboards(messages) -> list[list[str]]:
    return [[b.text for b in m.markup.keyboard[0]] for m in messages if hasattr(m.markup, "keyboard")]


def screen_of(h):
    (m,) = say(h, "/language")
    return m


def test_language_switch_sends_the_new_bottom_keyboard(monkeypatch):
    with lang_harness(monkeypatch, saved=("ru", "ru")) as h:
        m = screen_of(h)

        result = tap(h, m.id, UK_BUTTON)

        (sent,) = result.new
        assert h.lines(sent.id) == said("uk", "toast_lang_bot")
        assert keyboards([sent]) == [[table("uk")["btn_archive"], table("uk")["btn_by_tags"]]]


@pytest.mark.parametrize("button", [f"• {RU_BUTTON}", UK_SUMMARY], ids=["same_language", "summary_only"])
def test_language_button_that_keeps_the_interface_sends_no_message(monkeypatch, button):
    with lang_harness(monkeypatch, saved=("ru", "ru")) as h:
        m = screen_of(h)

        result = tap(h, m.id, button)

        assert result.new == []


def test_language_of_an_interrupted_voice_message_is_the_one_it_waited_in(monkeypatch):
    from app.bot import voice
    from app.bot.store import Store

    with lang_harness(monkeypatch, saved=("uk", "uk")) as h:
        (m,) = say(h, "що завгодно")
        store = Store(h.kv)

        # The task of the loop takes the language that is set while it is created.
        in_lang("uk", lambda: h.loop.run_until_complete(store.add_waiting(ALLOWED, m.id)))
        h.loop.run_until_complete(voice.close_interrupted(h.bot, store))

        assert h.lines(m.id) == said("uk", "voice_failed")
