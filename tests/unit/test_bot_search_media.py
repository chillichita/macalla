"""Messages without text: the hint, media with a link, media during a note or tag input and albums."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from aiogram.methods import EditMessageText, SendMessage
from aiogram.types import (
    Animation,
    Audio,
    Chat,
    Contact,
    Dice,
    Document,
    Location,
    Message,
    MessageAutoDeleteTimerChanged,
    MessageEntity,
    PhotoSize,
    Poll,
    PollOption,
    ReplyKeyboardMarkup,
    Sticker,
    Update,
    User,
    Venue,
    Video,
    VideoNote,
    Voice,
)
from bot_support import ALLOWED, STRANGER, make_video

from unit.test_bot_ux_a_base import TT, patch_settings
from unit.test_bot_wiring import NOW, button, feed, msg, setup

HINT = "Я понимаю ссылки TikTok и слова для поиска. Пришлите ссылку или напишите слово."
WAITING = {
    kind: f"Жду {what} для #4. Напишите его сообщением или нажмите «Отмена» выше."
    for kind, what in (("note", "текст заметки"), ("tag", "тег"))
}
OPENER = {"note": "m:nt:4:0", "tag": "m:ta:4:0"}
METHOD = {"note": "patch_note", "tag": "patch_tags"}
LINK = TT + "abc"
FILE = {"file_id": "f", "file_unique_id": "u"}
PHOTO = [PhotoSize(**FILE, width=1, height=1)]
PLACE = Location(latitude=0.0, longitude=0.0)
MEDIA = {
    "voice": {"voice": Voice(**FILE, duration=1)},
    "video": {"video": Video(**FILE, width=1, height=1, duration=1)},
    "document": {"document": Document(**FILE)},
    "sticker": {
        "sticker": Sticker(**FILE, type="regular", width=1, height=1, is_animated=False, is_video=False)
    },
    "photo": {"photo": PHOTO},
    # Telegram sends a GIF with the document field filled too.
    "animation": {"animation": Animation(**FILE, width=1, height=1, duration=1), "document": Document(**FILE)},
    "video_note": {"video_note": VideoNote(**FILE, length=1, duration=1)},
    "audio": {"audio": Audio(**FILE, duration=1)},
    "location": {"location": PLACE},
    # Telegram sends a venue with the location field filled too.
    "venue": {"venue": Venue(location=PLACE, title="t", address="a"), "location": PLACE},
    "contact": {"contact": Contact(phone_number="1", first_name="a")},
    "poll": {
        "poll": Poll(
            id="1", question="q", options=[PollOption(persistent_id="1", text="a", voter_count=0)],
            total_voter_count=0, is_closed=False, is_anonymous=True, type="regular", allows_multiple_answers=False,
            allows_revoting=False, members_only=False,
        )
    },
    "dice": {"dice": Dice(emoji="\U0001F3B2", value=1)},
}


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def media(kind: str, mid: int = 1, uid: int = ALLOWED, chat_type: str = "private", **extra) -> Update:
    message = Message(
        message_id=mid, date=NOW, chat=Chat(id=uid, type=chat_type),
        from_user=User(id=uid, is_bot=False, first_name="u"), **MEDIA[kind], **extra,
    )
    return Update(update_id=mid, message=message)


def dispatcher():
    dp, bot, api, calls = setup()
    api.search = AsyncMock(return_value={"items": [], "total": 0})
    api.patch_tags = AsyncMock(return_value=make_video(4, ai_tags=["a"], user_tags=["x"], retry_count=0))
    return dp, bot, api, calls


def sent(calls) -> list:
    return [c for c in calls if isinstance(c, SendMessage)]


def texts(calls) -> list[str]:
    return [c.text for c in sent(calls)]


def posted(api) -> list[str]:
    return [c.args[1] for c in api.post_link.await_args_list]


@pytest.mark.parametrize("kind", MEDIA)
def test_on_media_without_a_link_gets_one_hint_with_the_bottom_keyboard(kind):
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, media(kind))

    (m,) = sent(calls)
    assert m.text == HINT and isinstance(m.reply_markup, ReplyKeyboardMarkup)
    assert [[b.text for b in row] for row in m.reply_markup.keyboard] == [["Архив", "По тегам"]]
    assert m.reply_markup.input_field_placeholder == "Ссылка TikTok или слово для поиска"
    assert api.search.await_count == 0 and api.post_link.await_count == 0


@pytest.mark.parametrize("kind", ["photo", "video", "document"])
def test_on_media_caption_without_a_link_gets_the_hint_and_is_not_searched(kind):
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, media(kind, caption="борщ"))

    assert texts(calls) == [HINT]
    assert api.search.await_count == 0 and api.post_link.await_count == 0


@pytest.mark.parametrize("kind", ["photo", "video", "document"])
def test_media_with_a_link_in_the_caption_is_accepted_without_a_hint(kind):
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, media(kind, caption=f"смотри {LINK}"))

    assert posted(api) == [LINK] and HINT not in texts(calls) and api.search.await_count == 0


def test_media_with_a_hidden_link_in_the_caption_is_accepted_without_a_hint():
    dp, bot, api, calls = dispatcher()
    entity = MessageEntity(type="text_link", offset=0, length=3, url=LINK)

    feed(dp, bot, media("photo", caption="тут", caption_entities=[entity]))

    assert posted(api) == [LINK] and HINT not in texts(calls)


def test_media_with_another_platforms_link_gets_no_hint_and_no_search():
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, media("photo", caption="https://youtu.be/abc"))

    assert len(sent(calls)) == 1 and HINT not in texts(calls)
    assert api.search.await_count == 0 and api.post_link.await_count == 0


@pytest.mark.parametrize(
    "extra",
    [{"pinned_message": Message(message_id=9, date=NOW, chat=Chat(id=ALLOWED, type="private"), text="x")},
     {"message_auto_delete_timer_changed": MessageAutoDeleteTimerChanged(message_auto_delete_time=60)}],
    ids=["pinned", "auto_delete"],
)
def test_service_message_gets_no_answer(extra):
    dp, bot, api, calls = dispatcher()
    message = Message(
        message_id=1, date=NOW, chat=Chat(id=ALLOWED, type="private"),
        from_user=User(id=ALLOWED, is_bot=False, first_name="u"), **extra,
    )

    feed(dp, bot, Update(update_id=1, message=message))

    assert calls == []


@pytest.mark.parametrize("who", [{"uid": STRANGER}, {"chat_type": "group"}], ids=["stranger", "group"])
def test_media_from_a_stranger_or_a_group_gets_no_answer(who):
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, media("voice", **who))

    assert calls == [] and api.post_link.await_count == 0


@pytest.mark.parametrize("media_kind", ["voice", "photo", "sticker", "document"])
@pytest.mark.parametrize("kind", ["note", "tag"])
def test_media_during_an_input_says_the_bot_waits_for_text_and_offers_the_video(kind, media_kind):
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, button(OPENER[kind]), media(media_kind, mid=3))

    answer = sent(calls)[-1]
    assert answer.text == WAITING[kind] and HINT not in texts(calls)
    ((back,),) = answer.reply_markup.inline_keyboard
    assert (back.text, back.callback_data) == ("◀ К видео #4", "m:kv:4:0")


@pytest.mark.parametrize("kind", ["note", "tag"])
def test_media_during_an_input_keeps_it_open_for_the_text(kind):
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, button(OPENER[kind]), media("voice", mid=3), msg("мойтекст", mid=4))

    assert getattr(api, METHOD[kind]).await_count == 1
    assert not any(isinstance(c, EditMessageText) and "отменено" in c.text for c in calls)
    assert api.search.await_count == 0


def test_caption_during_a_note_input_is_not_saved_as_the_note():
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, button(OPENER["note"]), media("photo", mid=3, caption="подпись"))

    assert api.patch_note.await_count == 0 and texts(calls)[-1] == WAITING["note"]


def test_media_with_a_link_during_a_note_input_is_accepted_and_the_input_stays_open():
    dp, bot, api, calls = dispatcher()

    feed(dp, bot, button(OPENER["note"]), media("video", mid=3, caption=LINK), msg("заметка", mid=4))

    assert posted(api) == [LINK] and WAITING["note"] not in texts(calls)
    api.patch_note.assert_awaited_once_with(ALLOWED, 4, "заметка")


def test_settings_album_wait_defaults_to_one_second():
    from app.config import Settings

    assert Settings.model_fields["bot_album_wait"].default == 1.0


def album(*captions, group: str = "g1", start: int = 10) -> list[Update]:
    return [
        media("photo", mid=start + i, media_group_id=group, **({"caption": c} if c else {}))
        for i, c in enumerate(captions)
    ]


def feed_together(monkeypatch, dp, bot, updates):
    """Handle the updates at the same time, as polling does with the parts of an album."""
    from app.config import settings

    monkeypatch.setattr(settings, "bot_album_wait", 0.05)

    async def go():
        await asyncio.wait_for(asyncio.gather(*[dp.feed_update(bot, u) for u in updates]), 5)
        from app.bot import modes

        for task in list(modes._tasks):
            task.cancel()

    asyncio.run(go())


@pytest.mark.parametrize("captions", [(None, None, None), ("борщ", None, "суп")], ids=["bare", "captions"])
def test_album_without_a_link_gets_exactly_one_hint(monkeypatch, captions):
    dp, bot, api, calls = dispatcher()

    feed_together(monkeypatch, dp, bot, album(*captions))

    assert texts(calls) == [HINT]
    assert api.search.await_count == 0 and api.post_link.await_count == 0


@pytest.mark.parametrize("position", [0, 1, 2], ids=["first", "middle", "last"])
def test_album_with_a_link_in_any_caption_gets_no_hint(monkeypatch, position):
    dp, bot, api, calls = dispatcher()
    captions = [None, None, None]
    captions[position] = LINK

    feed_together(monkeypatch, dp, bot, album(*captions))

    assert posted(api) == [LINK] and HINT not in texts(calls)


def test_two_albums_get_one_hint_each(monkeypatch):
    dp, bot, api, calls = dispatcher()

    feed_together(monkeypatch, dp, bot, album(None, None) + album(None, None, group="g2", start=20))

    assert texts(calls) == [HINT, HINT]


def test_album_during_an_input_gets_one_waiting_answer(monkeypatch):
    dp, bot, api, calls = dispatcher()
    feed(dp, bot, button(OPENER["note"]))
    before = len(sent(calls))

    feed_together(monkeypatch, dp, bot, album(None, None, None))

    assert texts(calls)[before:] == [WAITING["note"]]
    assert api.patch_note.await_count == 0
