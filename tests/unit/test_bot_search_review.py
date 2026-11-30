"""Each result message keeps its own list; live photos and paid media; long and failed inputs."""

import asyncio
import time

import pytest
from aiogram.types import LivePhoto, PaidMediaInfo, PaidMediaPreview

from unit.test_bot_search import expired_input
from unit.test_bot_search_media import (
    FILE,
    HINT,
    LINK,
    OPENER,
    dispatcher,
    media,
    posted,
    texts,
)
from unit.test_bot_search_results import S, only, searched, shown, tags
from unit.test_bot_ux_a_base import TT, patch_settings, run, video
from unit.test_bot_ux_b_base import BACK, NEXT, B, numbered
from unit.test_bot_ux_c_base import AGAIN, to_video
from unit.test_bot_wiring import button, feed, msg


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def test_paging_an_archive_after_a_search_stays_in_the_archive():
    w = B(*numbered(7))
    archive = w.show("archive")
    searched(w, "видео")

    w.tap(archive.id, NEXT)

    assert shown(w, archive.id)[0] == "Архив: 7" and w.api.listed[-1][1] == 5


def test_paging_an_older_search_keeps_its_own_query():
    w = B(*numbered(7))
    old = searched(w, "видео")
    searched(w, "виде")

    w.tap(old, NEXT)

    assert w.api.searched[-1][1:] == ("видео", 5)


def test_way_back_from_a_card_returns_to_the_list_of_that_message():
    w = B(*numbered(3))
    old = searched(w, "видео")
    w.tap(old, "#2")
    searched(w, "виде")

    w.tap(old, BACK[0])

    assert shown(w, old)[0] == "По запросу «видео»: 3"


def test_way_back_returns_to_the_tag_list_of_that_message_after_a_newer_search():
    w = S(video(1, user_tags=["суп"]), video(2, user_tags=["суп"]))
    w.api.extra["tags"] = tags(("суп", 2))
    old = searched(w, "суп")
    w.tap(old, only("суп", 2))
    w.tap(old, "#1")
    w.api.extra["tags"] = []
    searched(w, "паста")

    w.tap(old, BACK[0])

    assert shown(w, old)[0] == "По тегу #суп: 2"


@pytest.mark.parametrize(
    "extra",
    [{"live_photo": LivePhoto(**FILE, width=1, height=1, duration=1)},
     {"paid_media": PaidMediaInfo(star_count=1, paid_media=[PaidMediaPreview()])}],
    ids=["live_photo", "paid_media"],
)
@pytest.mark.parametrize("caption,expected_links,hint", [(LINK, [LINK], False), (None, [], True)], ids=["link", "bare"])
def test_live_photo_and_paid_media_are_handled_like_other_media(extra, caption, expected_links, hint):
    dp, bot, api, calls = dispatcher()
    update = media("dice", caption=caption)
    message = update.message.model_copy(update={"dice": None, **extra})

    feed(dp, bot, update.model_copy(update={"message": message}))

    assert posted(api) == expected_links and (HINT in texts(calls)) is hint


@pytest.mark.parametrize("kind", ["note", "tag"])
def test_media_after_a_lost_timeout_gets_the_timeout_notice(kind):
    dp, bot, api, calls = dispatcher()
    state = dp.fsm.get_context(bot, 111, 111)
    feed(dp, bot, button(OPENER[kind]))

    async def expire():
        mode = (await state.get_data())["mode"]
        await state.update_data(mode={**mode, "deadline": time.time() - 1})

    asyncio.run(expire())
    feed(dp, bot, media("sticker", mid=3))

    assert "время ожидания вышло" in texts(calls)[-1]
    answer = [c for c in calls if getattr(c, "text", None) == texts(calls)[-1]][-1]
    assert [[b.text for b in row] for row in answer.reply_markup.inline_keyboard] == [[AGAIN], [to_video()]]
    assert asyncio.run(state.get_state()) is None


@pytest.mark.parametrize("kind", ["note", "tag"])
def test_rest_of_a_long_text_after_a_lost_timeout_is_not_searched(kind):
    w, _ = expired_input(kind)

    w.say("а" * 4096)
    w.say("хвост того же текста")

    assert w.api.searched == []


def test_link_right_after_a_long_expired_text_is_still_taken():
    w, _ = expired_input("note")
    w.api.links = [{"id": 9, "status": "pending", "url": "u", "duplicate": False, "requeued": False}]
    w.say("а" * 4096)

    w.say(TT + "abc")

    assert len(w.api.names("post_link")) == 1


def test_long_author_is_cut_in_the_where_found_line():
    w = S(video())
    w.api.matches[4] = {"field": "author", "text": "я" * 5000}

    m = searched(w)

    (line,) = [x for x in shown(w, m) if x.startswith("Автор: ")]
    assert len(line) <= len("Автор: ") + 80 and line.endswith("…")


def test_album_is_forgotten_when_taking_its_link_fails(monkeypatch):
    from app.bot import handlers

    async def broken(*args, **kwargs):
        raise RuntimeError("storage down")

    w = B()
    message = w.message(None)
    message.caption, message.media_group_id = LINK, "broken-album"
    monkeypatch.setattr(handlers, "on_text", broken)

    with pytest.raises(RuntimeError):
        run(handlers.on_media(message, w.api, w.bot, w.store, w.state))

    assert "broken-album" not in handlers._albums


def test_search_text_through_the_dispatcher_still_works_after_a_media_message():
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, media("sticker"), msg("борщ", mid=2))

    assert api.search.await_count == 1
