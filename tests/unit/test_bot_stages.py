"""Loading stages: the accepted message shows the queue, then each stage event, and ends as the card."""

import asyncio

import pytest
import redis.exceptions
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
)
from bot_support import (
    ALLOWED,
    NOW,
    STRANGER,
    FakeRedis,
    Sleeper,
    api_error,
    eid,
    fields,
    run_until_cancel,
)

from unit.test_bot_ux_a_base import (
    CARD,
    OTHER,
    TT,
    VID,
    World,
    link,
    patch_settings,
    plain,
    rows,
    run,
    video,
)
from unit.test_bot_ux_b_base import BACK

QUEUED = ["⏳ В очереди"]
STAGES = {
    "downloading": ["⏳ Скачиваю видео…"],
    "transcribing": ["✅ Скачано", "⏳ Распознаю речь…"],
    "summarizing": ["✅ Скачано", "⏳ Пишу резюме…"],
    "retrying": ["⏳ Не получилось, скоро попробую ещё раз"],
}


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def screen(lines: list[str], vid: int = VID) -> str:
    return "\n".join([f"Принято #{vid}", *lines])


def stage_fields(stage="downloading", video_id=VID, telegram_id=ALLOWED, **over) -> dict:
    f = {
        "schema_version": "1", "event": "video_stage", "video_id": str(video_id), "user_id": "7",
        "telegram_id": str(telegram_id), "stage": stage,
    }
    f.update(over)
    return {k: v for k, v in f.items() if v is not None}


def unfinished(status="processing"):
    return video(status=status, ai_summary=None)


def working(status="processing") -> World:
    """A chat whose message CARD is remembered as the accepted message of an unfinished video."""
    w = World(unfinished(status))
    run(w.store.set_msg(VID, ALLOWED, CARD))
    return w


async def ahandle(w: World, f: dict, seq: int = 0) -> bool:
    from app.bot.events import handle_entry

    return await handle_entry(w.bot, w.api, eid(seq), f, now=lambda: NOW, sleep=Sleeper(), store=w.store)


def handle(w: World, f: dict) -> bool:
    return run(ahandle(w, f))


def assert_untouched(w: World):
    assert w.chat.edits == [] and w.chat.new == []
    assert w.chat.msgs[CARD].text == "card"


def finish(w: World, vid: int = VID):
    w.api.videos[vid].update(status="done", ai_summary="Summary", notified_at=None)


def test_link_intake_accepted_message_shows_the_queued_stage():
    w = World()
    w.api.links = [link(13)]

    (m,) = w.say(TT + "a")

    assert plain(m.text) == screen(QUEUED, 13)
    assert m.text.split("\n")[0] == "<b>Принято #13</b>"


def test_retry_button_accepted_message_shows_the_queued_stage():
    w = World(video(status="error", error_reason="llm_error"))

    w.press("rt")

    assert w.text(CARD) == screen(QUEUED)
    assert w.chat.msgs[CARD].text.split("\n")[0] == f"<b>Принято #{VID}</b>"
    assert w.store.msgs[ALLOWED, VID] == (ALLOWED, CARD)


def test_retry_command_accepted_message_shows_the_queued_stage():
    w = World(video(status="error", error_reason="llm_error"))

    (m,) = w.command("retry", str(VID))

    assert plain(m.text) == screen(QUEUED)
    assert m.text.split("\n")[0] == f"<b>Принято #{VID}</b>"


@pytest.mark.parametrize("stage", STAGES)
def test_stage_event_rewrites_the_accepted_message(stage):
    w = working("pending" if stage == "retrying" else "processing")

    assert handle(w, stage_fields(stage)) is True

    assert w.text(CARD) == screen(STAGES[stage])


@pytest.mark.parametrize("stage", STAGES)
def test_stage_event_keeps_the_first_line_bold(stage):
    w = working()

    handle(w, stage_fields(stage))

    assert w.chat.msgs[CARD].text.split("\n")[0] == f"<b>Принято #{VID}</b>"


@pytest.mark.parametrize("status", ["pending", "processing"])
def test_stage_event_is_shown_for_any_unfinished_status(status):
    w = working(status)

    handle(w, stage_fields("downloading"))

    assert w.text(CARD) == screen(STAGES["downloading"])


def test_stage_event_checks_the_video_as_the_user_of_the_event():
    w = working()

    handle(w, stage_fields())

    assert w.api.names("get_video") == [("get_video", ALLOWED, VID)]


def test_stage_event_only_edits_without_new_message_or_notified_mark():
    w = working()

    handle(w, stage_fields())

    assert [m for m, _ in w.chat.edits] == [CARD]
    assert w.chat.new == [] and w.api.names("mark_notified") == []
    assert w.store.msgs == {(ALLOWED, VID): (ALLOWED, CARD)}


@pytest.mark.parametrize("entry", ["button", "command"])
def test_stage_event_after_a_retry_edits_the_retried_message(entry):
    w = World(video(status="error", error_reason="llm_error"))
    if entry == "button":
        w.press("rt")
        shown = CARD
    else:
        (m,) = w.command("retry", str(VID))
        shown = m.id
    sent = len(w.chat.new)

    handle(w, stage_fields("transcribing"))

    assert w.text(shown) == screen(STAGES["transcribing"])
    assert len(w.chat.new) == sent


def test_link_intake_message_goes_through_the_stages_into_the_card():
    w = World()
    w.api.links = [link(13)]
    (m,) = w.say(TT + "a")
    w.api.videos[13] = video(13, status="processing", ai_summary=None)
    w.api.owner[13] = ALLOWED
    order = ["downloading", "transcribing", "summarizing", "retrying", "downloading"]
    seen = []

    for stage in order:
        handle(w, stage_fields(stage, video_id=13))
        seen.append(w.text(m.id))
    finish(w, 13)
    handle(w, fields(video_id=13))

    assert seen == [screen(STAGES[s], 13) for s in order]
    assert "Борщ" in w.text(m.id) and "⏳" not in w.text(m.id)
    assert len(w.chat.new) == 1


def test_stage_event_keeps_the_way_back_to_results_for_the_card():
    w = World(unfinished())
    run(w.store.set_msg(VID, ALLOWED, CARD, back=True))

    handle(w, stage_fields("summarizing"))
    finish(w)
    handle(w, fields(video_id=VID))

    assert rows(w.chat.msgs[CARD].markup)[-1] == BACK


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("status", ["done", "error"])
def test_stage_event_for_a_finished_video_leaves_the_message(status, stage):
    w = working(status)

    assert handle(w, stage_fields(stage)) is True

    assert_untouched(w)


def test_stage_event_arriving_after_the_card_leaves_the_card():
    w = working()
    finish(w)
    handle(w, fields(video_id=VID))
    card = w.chat.msgs[CARD].text

    assert handle(w, stage_fields("summarizing")) is True

    assert w.chat.msgs[CARD].text == card and len(w.chat.edits) == 1


def test_stage_event_racing_with_the_finished_event_ends_with_the_card():
    w = working()
    real, finished = w.api.get_video, []

    async def get_video(tg, vid):
        snapshot = await real(tg, vid)
        if not finished:
            finish(w)
            finished.append(asyncio.create_task(ahandle(w, fields(video_id=vid), seq=1)))
            # Room for the card to go out right now, unless a lock holds it back until the stage is shown.
            for _ in range(50):
                await asyncio.sleep(0)
        return snapshot

    w.api.get_video = get_video

    async def both():
        await ahandle(w, stage_fields("summarizing"))
        assert finished, "the stage event did not check the video"
        await finished[0]

    run(both())

    assert "Борщ" in w.text(CARD) and "Пишу резюме" not in w.text(CARD)


def test_stage_event_without_a_recorded_message_does_nothing():
    w = World(unfinished())

    assert handle(w, stage_fields()) is True

    assert_untouched(w)
    assert w.store.msgs == {}


@pytest.mark.parametrize("recorded", [True, False], ids=["with_message", "without_message"])
def test_stage_event_for_a_batch_video_does_nothing(recorded):
    w = working() if recorded else World(unfinished())
    run(w.store.set_batch(ALLOWED, VID))

    assert handle(w, stage_fields()) is True

    assert_untouched(w)


def test_stage_event_of_a_user_who_does_not_own_the_video_does_nothing():
    w = working()

    assert handle(w, stage_fields(telegram_id=OTHER)) is True

    assert_untouched(w)
    assert all(c[1] == OTHER for c in w.api.calls)


def test_stage_event_from_outside_the_whitelist_touches_nothing():
    w = working()

    assert handle(w, stage_fields(telegram_id=STRANGER)) is True

    assert w.api.calls == []
    assert_untouched(w)


@pytest.mark.parametrize(
    "over",
    [
        {"stage": "uploading"},
        {"stage": ""},
        {"stage": None},
        {"video_id": None},
        {"video_id": "abc"},
        {"telegram_id": None},
        {"telegram_id": "abc"},
        {"schema_version": "2"},
        {"schema_version": None},
        {"event": "video_progress"},
    ],
    ids=["unknown_stage", "empty_stage", "no_stage", "no_video", "bad_video", "no_tg", "bad_tg", "schema2",
         "no_schema", "unknown_event"],
)
def test_unknown_or_malformed_stage_event_is_acked_and_ignored(over):
    w = working()

    assert handle(w, stage_fields(**over)) is True

    assert_untouched(w)


def failing_edit(w: World, error: Exception) -> list:
    attempts = []

    async def edit(**kw):
        attempts.append(kw)
        raise error

    w.bot.edit_message_text = edit
    return attempts


@pytest.mark.parametrize(
    "error",
    [
        TelegramBadRequest(method=None, message="message to edit not found"),
        TelegramForbiddenError(method=None, message="bot was blocked by the user"),
        TelegramNetworkError(method=None, message="timeout"),
        TelegramRetryAfter(method=None, message="flood", retry_after=7),
        RuntimeError("boom"),
    ],
    ids=["gone", "blocked", "network", "retry_after", "unexpected"],
)
def test_stage_event_that_cannot_be_shown_is_acked_after_one_try(error):
    w = working()
    attempts = failing_edit(w, error)

    assert handle(w, stage_fields()) is True

    assert len(attempts) == 1
    assert w.chat.new == [] and w.api.names("mark_notified") == []


@pytest.mark.parametrize(
    "error",
    [
        api_error("api_unavailable", 0),
        api_error("rate_limited", 429, retry_after=5),
        api_error("unknown", 500),
        api_error("not_found", 404),
        api_error("unauthorized", 401),
        RuntimeError("boom"),
    ],
    ids=["unreachable", "429", "500", "404", "401", "unexpected"],
)
def test_stage_event_with_a_failed_status_check_is_acked_without_editing(error):
    w = working()
    w.api.errors["get_video"] = error

    assert handle(w, stage_fields()) is True

    assert len(w.api.names("get_video")) == 1
    assert_untouched(w)


def test_stage_event_with_the_store_down_is_acked_without_editing():
    w = working()

    async def down(vid):
        raise redis.exceptions.ConnectionError("down")

    w.store.get_msg = down

    assert handle(w, stage_fields()) is True

    assert_untouched(w)


def test_consume_acks_a_stage_that_failed_to_show_and_goes_on_to_the_card():
    from app.bot.events import consume

    w = working()
    real, attempts = w.bot.edit_message_text, []

    async def edit(**kw):
        attempts.append(kw["text"])
        if len(attempts) == 1:
            finish(w)
            raise TelegramNetworkError(method=None, message="timeout")
        await real(**kw)

    w.bot.edit_message_text = edit
    r = FakeRedis(max_reads=4)
    r.add(eid(0), stage_fields("downloading"))
    r.add(eid(1), fields(video_id=VID))

    run_until_cancel(consume(w.bot, w.api, r, sleep=Sleeper(), now=lambda: NOW, store=w.store))

    assert r.acked == [eid(0), eid(1)]
    assert len(attempts) == 2 and "Борщ" in w.text(CARD)


@pytest.mark.parametrize("entry", ["command", "requeued_link"])
def test_stage_event_before_the_new_message_is_recorded_leaves_the_old_one(entry):
    w = World(video(status="error", error_reason="llm_error"))
    run(w.store.set_msg(VID, ALLOWED, CARD))
    w.api.links = [link(VID, duplicate=True, requeued=True)]
    real = w.store.set_msg

    async def set_msg(vid, chat, msg, back=False):
        w.api.videos[VID]["status"] = "processing"
        await ahandle(w, stage_fields())
        await real(vid, chat, msg, back)

    w.store.set_msg = set_msg

    if entry == "command":
        w.command("retry", str(VID))
    else:
        w.say(TT + "a")

    assert w.chat.msgs[CARD].text == "card"


def test_store_forget_msg_removes_the_recorded_message():
    from unit.test_bot_ux_a_base import real_store

    store, _ = real_store()
    run(store.set_msg(VID, ALLOWED, CARD, back=True))

    run(store.forget_msg(ALLOWED, VID))

    assert run(store.get_msg(ALLOWED, VID)) is None


def test_stage_event_before_the_retried_message_is_recorded_leaves_the_old_one():
    w = World(video(status="error", error_reason="llm_error"))
    run(w.store.set_msg(VID, ALLOWED, CARD))
    real = w.store.set_msg

    async def set_msg(vid, chat, msg, back=False):
        await ahandle(w, stage_fields())
        await real(vid, chat, msg, back)

    w.store.set_msg = set_msg

    # The button sits on another message than the recorded one.
    w.press("rt", on=CARD + 1)

    assert w.chat.msgs[CARD].text == "card"


def test_stage_event_after_a_batch_stopped_waiting_leaves_the_earlier_message():
    from app.bot import batch

    w = working("pending")
    w.api.links = [link(VID, duplicate=True, requeued=True)]
    times = iter([0, batch.MAX_WAIT + 1])

    run(batch.run(w.bot, w.api, w.store, ALLOWED, ALLOWED, [TT + "a"], clock=lambda: next(times)))
    handle(w, stage_fields())

    assert w.chat.msgs[CARD].text == "card"
