"""The language middleware: the first contact, the saved choice, an API failure and the menu of a chat."""

import asyncio

import pytest
from bot_support import ALLOWED, STRANGER, api_error

from unit import test_bot_ask_base as ask_base
from unit.test_bot_lang_base import (
    COMMANDS,
    lang_harness,
    message_update,
    old_button,
    press,
    said,
    say,
    table,
    tr,
)
from unit.test_bot_ux_a_base import OTHER, lines, video


def help_lines(messages) -> list[str]:
    assert len(messages) == 1, [m.sent for m in messages]
    return lines(messages[0].sent)


def menu_of(lang: str) -> dict:
    return {c: table(lang)[f"menu_{c}"] for c in COMMANDS}


def home(lang: str, total: int) -> list[str]:
    from app.bot.links import MAX_LINKS
    from app.bot.messages import Raw

    meta = tr(lang, "home_meta", n=total) if total else tr(lang, "home_meta_empty")
    return said(lang, "start", max=MAX_LINKS, meta=Raw(meta))


@pytest.mark.parametrize("code,expected", [("ru", "ru"), ("uk", "uk"), ("en", "en"), ("de", "en"), (None, "en")])
def test_middleware_new_user_saves_both_languages_from_telegram_and_answers_in_it(monkeypatch, code, expected):
    with lang_harness(monkeypatch) as h:
        new = say(h, "/help", code=code)

        assert h.api.saved() == (expected, expected)
        assert help_lines(new) == said(expected, "help")


@pytest.mark.parametrize(
    "saved,code,after",
    [(("uk", None), "ru", ("uk", "uk")), ((None, "uk"), "ru", ("ru", "ru")), (("ru", None), "en", ("ru", "ru")),
     (("uk", "ru"), "ru", ("uk", "uk"))],
    ids=["summary_empty", "language_empty", "summary_empty_other_telegram", "chosen_apart"],
)
def test_middleware_makes_the_summary_language_follow_the_bot(monkeypatch, saved, code, after):
    with lang_harness(monkeypatch, saved=saved) as h:
        new = say(h, "/help", code=code)

        assert h.api.saved() == after
        assert help_lines(new) == said(after[0], "help")


@pytest.mark.parametrize("saved,code", [(("uk", "uk"), "ru"), (("ru", "ru"), "uk"), (("uk", "uk"), None)])
def test_middleware_saved_choice_wins_over_telegram_and_is_not_changed(monkeypatch, saved, code):
    with lang_harness(monkeypatch, saved=saved) as h:
        new = say(h, "/help", code=code)

        assert help_lines(new) == said(saved[0], "help")
        assert h.api.patches == [] and h.api.saved() == saved and ALLOWED in h.api.reads


def test_middleware_second_message_with_another_telegram_language_keeps_the_first_choice(monkeypatch):
    with lang_harness(monkeypatch) as h:
        say(h, "/help", code="uk")
        first = list(h.api.patches)

        new = say(h, "/help", code="ru")

        assert first and h.api.patches == first
        assert help_lines(new) == said("uk", "help")


def test_middleware_reads_and_saves_the_settings_of_the_sender_only(monkeypatch):
    with lang_harness(monkeypatch) as h:
        h.api.store_languages(ALLOWED, "ru", "ru")

        say(h, "/help", code="uk", uid=OTHER)

        assert set(h.api.reads) == {OTHER} and {tg for tg, _ in h.api.patches} == {OTHER}
        assert h.api.saved(ALLOWED) == ("ru", "ru") and h.api.saved(OTHER) == ("uk", "uk")


def test_middleware_two_users_in_turn_get_each_their_own_language(monkeypatch):
    with lang_harness(monkeypatch) as h:
        h.api.store_languages(ALLOWED, "uk", "uk")
        h.api.store_languages(OTHER, "ru", "ru")

        shown = [help_lines(say(h, "/help", uid=uid)) for uid in (ALLOWED, OTHER, ALLOWED, OTHER)]

        assert shown == [said("uk", "help"), said("ru", "help")] * 2


def test_middleware_concurrent_updates_keep_their_own_language(monkeypatch):
    with lang_harness(monkeypatch, video(4)) as h:
        h.api.store_languages(ALLOWED, "uk", "uk")
        h.api.store_languages(OTHER, "ru", "ru")
        arrived = []

        async def meet():
            arrived.append(1)
            while len(arrived) < 2:
                await ask_base.REAL_SLEEP(0)

        # Both handlers wait here, so each answers after the other has set its language.
        h.api.before["list_videos"] = meet
        updates = [message_update(h, uid, None, text="/start") for uid in (ALLOWED, OTHER)]

        async def go():
            await asyncio.wait_for(asyncio.gather(*[h.dp.feed_update(h.bot, u) for u in updates]), 10)
            await h._settle()

        h.loop.run_until_complete(go())

        by_chat = {h.tg.chats[m.id]: lines(m.sent) for m in h.tg.new}
        # The video belongs to the first user, so the second one has an empty archive.
        assert by_chat == {ALLOWED: home("uk", 1), OTHER: home("ru", 0)}


def test_middleware_stranger_costs_no_settings_request(monkeypatch):
    with lang_harness(monkeypatch) as h:
        ignored = say(h, "/help", code="uk", uid=STRANGER)
        reads, patches = list(h.api.reads), list(h.api.patches)
        say(h, "/help", code="uk")

        assert ignored == [] and reads == [] and patches == []
        assert set(h.api.reads) == {ALLOWED}


@pytest.mark.parametrize("code,expected", [("ru", "ru"), ("uk", "uk"), ("en", "en"), (None, "en")])
def test_middleware_settings_not_readable_answers_in_the_telegram_language_without_saving(monkeypatch, code, expected):
    saved = ("uk", "uk") if expected == "ru" else ("ru", "ru")
    with lang_harness(monkeypatch, saved=saved) as h:
        h.api.errors["get_settings"] = api_error("api_unavailable", 0)

        new = say(h, "/help", code=code)

        assert help_lines(new) == said(expected, "help")
        assert h.api.reads and h.api.patches == [] and h.api.saved() == saved


@pytest.mark.parametrize("code,expected", [("ru", "ru"), ("en", "en")])
def test_middleware_settings_not_writable_answers_in_the_telegram_language(monkeypatch, code, expected):
    with lang_harness(monkeypatch) as h:
        h.api.errors["patch_settings"] = api_error("internal_error", 500)

        new = say(h, "/help", code=code)

        assert help_lines(new) == said(expected, "help")
        assert h.api.names("patch_settings") and h.api.saved() == (None, None)


def test_middleware_saves_the_language_once_the_api_works_again(monkeypatch):
    with lang_harness(monkeypatch) as h:
        h.api.errors["get_settings"] = api_error("api_unavailable", 0)
        say(h, "/help", code="ru")
        del h.api.errors["get_settings"]

        say(h, "/help", code="uk")

        assert h.api.saved() == ("uk", "uk")


def test_middleware_first_contact_by_a_button_chooses_the_language_too(monkeypatch):
    with lang_harness(monkeypatch, video(4)) as h:
        shown = old_button(h, "n:ar:0:0")

        press(h, shown, "n:ar:0:0", code="uk")

        assert h.api.saved() == ("uk", "uk")
        assert h.lines(shown)[0] == said("uk", "results_head_all", total=1)[0]


@pytest.mark.parametrize("saved,code", [(("uk", "ru"), "ru"), (("ru", "uk"), "uk")])
def test_menu_first_contact_sets_the_menu_of_the_chat_in_the_saved_language(monkeypatch, saved, code):
    with lang_harness(monkeypatch, saved=saved) as h:
        say(h, "/help", code=code)

        ((chat, language_code, commands),) = h.tg.chat_menus
        assert chat == ALLOWED and not language_code
        assert dict(commands) == menu_of(saved[0]) and len(commands) == len(COMMANDS)


def test_menu_of_a_new_russian_user_names_the_language_command(monkeypatch):
    with lang_harness(monkeypatch) as h:
        say(h, "/help", code="ru")

        ((_, _, commands),) = h.tg.chat_menus
        assert ("language", "Язык") in commands


def test_menu_is_set_once_for_several_messages(monkeypatch):
    with lang_harness(monkeypatch, saved=("uk", "uk")) as h:
        for _ in range(3):
            say(h, "/help")

        assert len(h.tg.chat_menus) == 1


def test_menu_each_chat_gets_its_own_language(monkeypatch):
    with lang_harness(monkeypatch) as h:
        say(h, "/help", code="uk", uid=ALLOWED)
        say(h, "/help", code="ru", uid=OTHER)

        menus = {chat: dict(commands) for chat, _, commands in h.tg.chat_menus}
        assert menus == {ALLOWED: menu_of("uk"), OTHER: menu_of("ru")}


def test_menu_failure_does_not_cost_the_answer(monkeypatch):
    with lang_harness(monkeypatch, saved=("uk", "uk")) as h:
        h.tg.menu_error = RuntimeError("telegram down")

        new = say(h, "/help")

        assert help_lines(new) == said("uk", "help")


def test_menu_registered_at_startup_has_the_language_command_and_every_older_one(monkeypatch):
    with lang_harness(monkeypatch) as h:
        commands = [name for name, _ in h.tg.menu]

        assert ("language", "Язык") in h.tg.menu
        assert sorted(commands) == sorted(COMMANDS)
