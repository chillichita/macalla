"""Waiting for note or tag text: cancelling, timeouts, save failures and over-long notes."""

import asyncio
import time

import pytest
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.storage.memory import MemoryStorage
from bot_support import ALLOWED, api_error

from unit.test_bot_ux_a_base import (
    CARD,
    TT,
    VID,
    World,
    lines,
    link,
    patch_settings,
    plain,
    run,
    video,
)

PROMPT = 77
BUTTON = {"note": "nt", "tag": "ta"}
METHOD = {"note": "patch_note", "tag": "patch_tags"}
CANCELLED = {"note": "Заметка не сохранена: отменено.", "tag": "Тег не добавлен: отменено."}
TIMED_OUT = {
    "note": "❗ Заметка не сохранена: время ожидания вышло.",
    "tag": "❗ Тег не добавлен: время ожидания вышло.",
}
LINK_SENT = {
    "note": "❗ Заметка не сохранена: вы прислали ссылку, сохраняю её как новое видео.",
    "tag": "❗ Тег не добавлен: вы прислали ссылку, сохраняю её как новое видео.",
}
DEAD_CANCEL = {
    "note": "❗ Время ввода вышло, заметка не изменена.",
    "tag": "❗ Время ввода вышло, тег не добавлен.",
}
UNAVAILABLE = {
    kind: f"❗ Не удалось сохранить {word} для #4: сервис временно недоступен. Пришлите текст ещё раз через пару минут."
    for kind, word in (("note", "заметку"), ("tag", "тег"))
}
OTHER_FAILURE = {
    kind: f"❗ Не удалось сохранить {word} для #4. Попробуйте ещё раз, а если повторяется, сообщите администратору."
    for kind, word in (("note", "заметку"), ("tag", "тег"))
}
TOO_LONG = (
    "❗ Заметка не сохранена: она длиннее 4000 символов. "
    "Нажмите «Заметка» под видео и пришлите текст короче."
)
DELETED = "❗ Видео #4 удалено, ввод отменён."
KINDS = ["note", "tag"]


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def waiting(kind="note", *videos, **kw):
    """Start an input from a button and return the world with the prompt message."""
    w = World(*(videos or (video(),)), **kw)
    (prompt,) = w.press(BUTTON[kind]).new
    return w, prompt


def shown(messages) -> list[str]:
    return [plain(m.text) for m in messages]


def anywhere(w: World) -> list[str]:
    return [plain(m.text) for m in w.chat.msgs.values()]


@pytest.mark.parametrize("seconds,expected", [(600, "Жду 10 минут"), (120, "Жду 2 минуты")])
def test_note_prompt_wait_time_follows_the_setting(monkeypatch, seconds, expected):
    from app.config import settings

    monkeypatch.setattr(settings, "bot_note_timeout", seconds)

    w, prompt = waiting()

    assert expected in w.text(prompt.id)


@pytest.mark.parametrize("kind", KINDS)
def test_input_deadline_is_five_minutes_ahead(kind):
    w, _ = waiting(kind)

    assert 290 < w.mode()["deadline"] - time.time() <= 301


@pytest.mark.parametrize("kind", KINDS)
def test_input_timeout_edits_the_prompt_and_ends_the_mode(monkeypatch, kind):
    from app.bot import modes
    from app.config import settings

    monkeypatch.setattr(settings, f"bot_{kind}_timeout", 0)
    w = World(video())

    async def go():
        await modes.start_mode(w.bot, w.state, kind, VID, ALLOWED, PROMPT)
        loop = asyncio.get_running_loop()
        await asyncio.wait_for(asyncio.gather(*[x for x in modes._tasks if x.get_loop() is loop]), 5)

    run(go())

    assert w.text(PROMPT) == TIMED_OUT[kind] and w.rows(PROMPT) == [["Написать заново"], ["◀ К видео #4"]]
    assert w.mode() is None


@pytest.mark.parametrize("kind", KINDS)
def test_text_after_the_deadline_is_not_saved(kind):
    w, prompt = waiting(kind)
    w.set_deadline(time.time() - 1)

    w.say("поздно")

    assert w.api.names(METHOD[kind]) == [] and w.text(prompt.id) == TIMED_OUT[kind]


@pytest.mark.parametrize("kind", KINDS)
def test_link_during_input_cancels_it_and_is_taken_as_a_new_video(kind):
    w, prompt = waiting(kind)
    w.api.links = [link(13)]

    w.say(TT + "abc/")

    assert w.text(prompt.id) == LINK_SENT[kind] and w.mode() is None
    assert w.api.names(METHOD[kind]) == []
    assert w.api.names("post_link") == [("post_link", ALLOWED, TT + "abc/")]


@pytest.mark.parametrize("kind", KINDS)
def test_cancel_button_of_the_prompt_ends_the_input_without_an_icon(kind):
    w, prompt = waiting(kind)

    w.tap(prompt.id, "Отмена")

    assert w.text(prompt.id) == CANCELLED[kind] and w.rows(prompt.id) == [["◀ К видео #4"]]
    assert w.mode() is None


@pytest.mark.parametrize("kind,index", [("note", 0), ("tag", 1)])
def test_cancel_after_the_state_was_lost_says_the_time_ran_out(kind, index):
    w = World(video())

    result = w.press("cx", i=index, on=PROMPT)

    assert DEAD_CANCEL[kind] in (result.toast, w.text(PROMPT))
    assert w.api.names(METHOD[kind]) == []


@pytest.mark.parametrize("kind", KINDS)
def test_cancel_after_the_deadline_says_the_time_ran_out(kind):
    w, prompt = waiting(kind)
    w.set_deadline(time.time() - 1)

    result = w.tap(prompt.id, "Отмена")

    assert DEAD_CANCEL[kind] in (result.toast, w.text(prompt.id))


@pytest.mark.parametrize("first,second", [("note", "tag"), ("tag", "note"), ("note", "note")])
def test_a_new_input_closes_the_previous_prompt(first, second):
    w, prompt = waiting(first)

    (newer,) = w.press(BUTTON[second]).new

    assert w.text(prompt.id) == CANCELLED[first] and w.rows(prompt.id) == [["◀ К видео #4"]]
    assert w.mode()["kind"] == second and w.mode()["msg"] == newer.id


@pytest.mark.parametrize(
    "code,vid",
    [("tg", 4), ("tg", 5), ("tm", 4), ("tt", 4), ("td", 4), ("dl", 4), ("dn", 4), ("rt", 4), ("mo", 4),
     ("op", 5), ("pg", 0), ("bk", 0), ("fd", 0), ("hm", 0), ("hp", 0)],
)
def test_another_button_cancels_the_current_input(code, vid):
    w, prompt = waiting("note", video(), video(5))

    w.press(code, v=vid)

    assert w.text(prompt.id) == CANCELLED["note"]
    mode = w.mode()
    assert mode is None or mode["kind"] == "search"


def test_text_after_another_button_is_not_saved_as_a_note():
    w, _ = waiting()
    w.press("tg")

    w.say("это уже не заметка")

    assert w.api.names("patch_note") == []


@pytest.mark.parametrize(
    "name,args",
    [("note", None), ("note", "5"), ("tag", "5"), ("delete", "5"), ("retry", "5"), ("archive", None),
     ("archive", None), ("search", "борщ")],
)
def test_a_command_cancels_the_current_input(name, args):
    w, prompt = waiting("note", video(), video(5, status="error", error_reason="llm_error"))

    w.command(name, args)

    assert w.text(prompt.id) == CANCELLED["note"]
    mode = w.mode()
    assert mode is None or mode["vid"] != VID


def test_video_text_button_keeps_the_input_open():
    w, prompt = waiting("note", video(transcript="речь"))
    before = (w.chat.msgs[prompt.id].text, w.rows(prompt.id))

    w.press("tv")
    w.say("заметка после чтения")

    assert w.api.videos[VID]["user_note"] == "заметка после чтения"
    assert before[1] == [["Отмена"]]
    assert all("отменено" not in text for _, text in w.chat.edits)


def held_save(w: World, kind: str, text: str, press: str):
    """Press a button while the save of the sent text is still waiting for the API."""

    async def go():
        entered, gate = asyncio.Event(), asyncio.Event()

        async def hold():
            entered.set()
            await gate.wait()

        w.api.before[METHOD[kind]] = hold
        saving = asyncio.create_task(w.asay(text))
        await asyncio.wait_for(entered.wait(), 5)
        result = await w.apress(press)
        gate.set()
        await asyncio.wait_for(saving, 5)
        return result

    return run(go())


@pytest.mark.parametrize("kind", KINDS)
def test_button_during_a_save_does_not_mark_the_prompt_cancelled(kind):
    w, prompt = waiting(kind)

    held_save(w, kind, "текст", "dl")

    assert all("отменено" not in text for _, text in w.chat.edits)
    assert w.api.names(METHOD[kind])


@pytest.mark.parametrize("err", [api_error("internal_error", 500), api_error("queue_unavailable", 503),
                                 api_error("api_unavailable", 0)], ids=["500", "503", "unreachable"])
@pytest.mark.parametrize("kind", KINDS)
def test_save_during_a_server_failure_explains_it_in_the_saving_message(kind, err):
    w, _ = waiting(kind)
    w.api.errors[METHOD[kind]] = err

    new = w.say("текст")

    assert shown(new) == [UNAVAILABLE[kind]]
    assert new[0].sent.startswith("⏳ Сохраняю")


@pytest.mark.parametrize("err", [api_error("unauthorized", 401), api_error("weird_code", 418)], ids=["401", "418"])
@pytest.mark.parametrize("kind", KINDS)
def test_save_with_another_failure_suggests_the_administrator(kind, err):
    w, _ = waiting(kind)
    w.api.errors[METHOD[kind]] = err

    new = w.say("текст")

    assert shown(new) == [OTHER_FAILURE[kind]]


def test_append_failing_to_read_the_note_explains_it_and_saves_nothing():
    w = World(video(user_note="старая"))
    w.press("nt")
    w.tap(CARD, "Дописать")
    w.api.errors["get_video"] = api_error("api_unavailable", 0)

    new = w.say("ещё")

    assert UNAVAILABLE["note"] in shown(new) and w.api.names("patch_note") == []
    assert w.mode()["kind"] == "note"


@pytest.mark.parametrize("kind", KINDS)
def test_failed_save_keeps_the_input_open_for_a_fresh_five_minutes(kind):
    w, prompt = waiting(kind)
    w.set_deadline(time.time() + 5)
    w.api.errors[METHOD[kind]] = api_error("internal_error", 500)

    w.say("текст")

    assert w.mode()["kind"] == kind and w.mode()["deadline"] > time.time() + 290
    assert w.rows(prompt.id) == [["Отмена"]]


@pytest.mark.parametrize("kind", KINDS)
def test_text_sent_again_after_a_failed_save_is_saved(kind):
    w, _ = waiting(kind)
    w.api.errors[METHOD[kind]] = api_error("internal_error", 500)
    w.say("текст")
    del w.api.errors[METHOD[kind]]

    new = w.say("текст")

    assert shown(new)[-1].startswith("✅") and w.mode() is None


@pytest.mark.parametrize(
    "tags,text", [([f"t{i}" for i in range(10)], "лишний"), ([], "x" * 33)], ids=["limit", "length"]
)
def test_refused_tag_keeps_the_input_open_for_a_fresh_five_minutes(tags, text):
    w, prompt = waiting("tag", video(ai_tags=[], user_tags=tags))
    w.set_deadline(time.time() + 5)

    new = w.say(text)

    assert shown(new)[-1].startswith("❗")
    assert w.mode()["kind"] == "tag" and w.mode()["deadline"] > time.time() + 290
    assert w.rows(prompt.id) == [["Отмена"]]
    assert w.api.videos[VID]["user_tags"] == tags


def test_failed_save_does_not_interrupt_a_newer_input():
    w, _ = waiting("note")
    w.api.errors["patch_note"] = api_error("internal_error", 500)

    result = held_save(w, "note", "текст", "ta")

    (newer,) = [m for m in result.new if "Напишите новый тег" in m.sent]
    assert w.mode()["kind"] == "tag" and w.mode()["msg"] == newer.id
    assert w.rows(newer.id) == [["Отмена"]]


@pytest.mark.parametrize("kind", KINDS)
def test_input_for_a_video_deleted_meanwhile_is_cancelled(kind):
    w, _ = waiting(kind)
    del w.api.videos[VID]

    w.say("текст")

    assert DELETED in anywhere(w) and w.mode() is None


def editing(action: str, note="старая", **kw) -> World:
    """Wait for note text: Дописать and Заменить start from the screen, anything else from a video without a note."""
    if action == "first":
        return waiting(**kw)[0]
    w = World(video(user_note=note), **kw)
    w.press("nt")
    w.tap(CARD, action)
    return w


@pytest.mark.parametrize("action", ["first", "Дописать", "Заменить"])
def test_over_long_note_is_refused_and_the_input_closes(action):
    w = editing(action)

    new = w.say("я" * 4001)

    assert shown(new) == [TOO_LONG]
    assert w.api.names("patch_note") == [] and w.mode() is None


def test_note_of_exactly_4000_characters_is_saved():
    w = editing("Заменить")

    w.say("я" * 4000)

    assert w.api.videos[VID]["user_note"] == "я" * 4000


def test_next_part_of_an_over_long_note_is_skipped_silently():
    w = editing("first")
    w.say("я" * 4096)

    new = w.say("хвост того же сообщения")

    assert new == [] and w.api.names("patch_note") == []


def test_link_right_after_an_over_long_note_is_accepted():
    w = editing("first")
    w.say("я" * 4096)
    w.api.links = [link(13)]

    new = w.say(TT + "abc/")

    assert w.api.names("post_link") == [("post_link", ALLOWED, TT + "abc/")]
    assert lines(new[-1].text)[0] == "Принято #13"


def test_text_after_the_skip_window_is_answered_again(monkeypatch):
    from app.bot import modes

    monkeypatch.setattr(modes, "SKIP_SECONDS", -1)
    w = editing("first")
    w.say("я" * 4096)

    new = w.say("привет")

    assert len(new) == 1 and w.api.names("patch_note") == []


class YieldingStorage(MemoryStorage):
    """Yield on every access, as Redis storage does, so that concurrent handlers interleave."""

    async def get_state(self, *args, **kwargs):
        await asyncio.sleep(0)
        return await super().get_state(*args, **kwargs)

    async def set_state(self, *args, **kwargs):
        await asyncio.sleep(0)
        await super().set_state(*args, **kwargs)

    async def get_data(self, *args, **kwargs):
        await asyncio.sleep(0)
        return await super().get_data(*args, **kwargs)

    async def set_data(self, *args, **kwargs):
        await asyncio.sleep(0)
        await super().set_data(*args, **kwargs)


@pytest.mark.parametrize("action", ["first", "Дописать", "Заменить"])
def test_concurrent_second_part_of_an_over_long_note_is_not_saved(action):
    from app.bot import handlers, modes

    w = editing(action, storage=YieldingStorage())
    note_before = w.api.videos[VID]["user_note"]
    sent_before = len(w.chat.new)

    async def part(text):
        # Both parts passed the state filter before either handler ran.
        message = w.message(text)
        try:
            await modes.on_mode_text(message, w.api, w.bot, w.state, w.store)
        except SkipHandler:
            await handlers.on_text(message, w.api, w.bot, w.store, w.state)

    async def go():
        await asyncio.gather(part("я" * 4096), part("б" * 900))

    run(go())

    assert w.api.names("patch_note") == [] and w.api.videos[VID]["user_note"] == note_before
    assert shown(w.chat.new[sent_before:]) == [TOO_LONG]


@pytest.mark.parametrize("have,send,left", [(3990, 20, 9), (3900, 100, 99), (4000, 1, 0), (3999, 5, 0)])
def test_append_that_does_not_fit_says_how_many_characters_are_left(have, send, left):
    w = editing("Дописать", note="a" * have)

    new = w.say("b" * send)

    word = "символов"
    assert shown(new) == [f"❗ Не помещается: в заметке осталось {left} {word}. Пришлите короче."]
    assert w.api.names("patch_note") == []


def test_append_that_does_not_fit_keeps_the_input_open_for_a_fresh_five_minutes():
    w = editing("Дописать", note="a" * 3990)
    w.set_deadline(time.time() + 5)

    w.say("b" * 20)

    assert w.mode()["kind"] == "note" and w.mode()["op"] == "append"
    assert w.mode()["deadline"] > time.time() + 290


def test_append_that_fits_exactly_is_saved():
    w = editing("Дописать", note="a" * 3990)

    w.say("b" * 9)

    assert w.api.videos[VID]["user_note"] == "a" * 3990 + "\n" + "b" * 9


def test_search_failure_from_the_find_mode_sends_a_separate_error_message():
    w = World(video())
    w.command("search")
    w.api.errors["search"] = api_error("api_unavailable", 0)

    new = w.say("борщ")

    assert "❗ Сервис временно недоступен. Повторите через пару минут." in [plain(m.sent) for m in new]
    assert any(plain(m.sent).startswith("⏳ Ищу…") for m in new)
