"""The original language on a card, previews without a source label, and cards and stages sent by events."""

import asyncio

import pytest
from bot_support import ALLOWED, NOW, FakeApi, FakeBot, Sleeper, eid, fields, make_video
from conftest import FakeStore

from unit.test_bot_lang_base import in_lang, label, russian_left, tr
from unit.test_bot_stages import stage_fields
from unit.test_bot_ux_a_base import OTHER, World, lines, patch_settings, plain, video

META = "Author · 1:05"
NAMES = [
    ("ru", "русский"), ("uk", "украинский"), ("en", "английский"), ("pl", "польский"), ("de", "немецкий"),
    ("fr", "французский"), ("es", "испанский"), ("it", "итальянский"), ("pt", "португальский"),
    ("tr", "турецкий"), ("ja", "другой"), ("zz", "другой"), ("<b", "другой"),
]
UK_LABELS = ["За мовленням", "За описом", "За мовленням і описом"]


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def card(lang: str, **over) -> list[str]:
    from app.bot.messages import card_text

    return in_lang(lang, lambda: lines(card_text(lang, video(**over))))


def under_author(lang: str, code: str) -> str:
    shown = card(lang, original_language=code)
    return shown[shown.index(META) + 1]


@pytest.mark.parametrize("code,name", NAMES)
def test_card_names_the_original_language_right_under_the_author(code, name):
    assert under_author("ru", code) == f"Оригинал: {name}"


def test_card_original_language_adds_exactly_one_line():
    plain_card = card("ru")

    shown = card("ru", original_language="en")

    assert [x for x in shown if x != "Оригинал: английский"] == plain_card
    assert len(shown) == len(plain_card) + 1


@pytest.mark.parametrize("over", [{}, {"original_language": None}, {"original_language": ""}],
                         ids=["field_absent", "none", "empty"])
def test_card_without_an_original_language_code_has_no_such_line(over):
    with_code = card("ru", original_language="en")

    without = card("ru", **over)

    assert "Оригинал: английский" in with_code
    assert [x for x in without if x.startswith("Оригинал")] == []


@pytest.mark.parametrize("summary", ["По описанию: о борще.", None], ids=["with_summary", "without_summary"])
def test_card_of_a_video_without_speech_has_no_original_language_line(summary):
    spoken = card("ru", original_language="en")

    silent = card("ru", original_language="en", error_reason="no_speech", ai_summary=summary)

    assert "Оригинал: английский" in spoken
    assert [x for x in silent if x.startswith("Оригинал")] == []


def test_card_names_the_original_language_in_the_language_of_the_interface():
    shown = {code: under_author("uk", code) for code in ("ru", "en", "zz", "ja")}

    assert shown["en"] != under_author("ru", "en")
    assert len({shown["ru"], shown["en"], shown["zz"]}) == 3 and shown["zz"] == shown["ja"]
    assert russian_left(shown.values()) == []


@pytest.mark.parametrize(
    "over",
    [{"title": None, "edited_by_user": True, "user_note": "n", "original_language": "en"},
     {"status": "error", "error_reason": "llm_error", "ai_summary": None},
     {"status": "pending", "ai_summary": None},
     {"error_reason": "no_speech"}],
    ids=["done", "error", "pending", "no_speech"],
)
def test_card_in_ukrainian_holds_no_russian_text(over):
    shown = card("uk", **over)

    assert shown and russian_left(shown) == []


def test_card_in_ukrainian_names_a_video_without_a_title_by_its_author():
    shown = card("uk", title=None, ai_title=None)

    assert plain(tr("uk", "title_by_author", author="Author")) in shown[0]


def test_card_with_maximal_fields_and_an_original_language_fits_the_limit():
    from app.bot.messages import card_text

    big = "&<" * 10000
    v = video(title=big, author=big, ai_summary=big, user_note=big, ai_tags=[big] * 30, original_language="en")

    text = card_text("ru", v)

    assert len(text.encode("utf-16-le")) // 2 <= 4096
    assert "Оригинал: английский" in lines(text)


@pytest.mark.parametrize("source", UK_LABELS)
def test_archive_preview_leaves_out_the_ukrainian_source_label(source):
    w = World(video(ai_summary=f"{source}: як зварити борщ."))

    new = w.command("archive")

    shown = lines(w.chat.msgs[new[-1].id].text)
    assert "як зварити борщ." in shown and not any(source in x for x in shown)


@pytest.mark.parametrize("source", UK_LABELS)
def test_delete_preview_leaves_out_the_ukrainian_source_label(source):
    w = World(video(ai_summary=f"{source}: як зварити борщ."))

    (m,) = w.command("delete", "4")

    shown = lines(w.chat.msgs[m.id].text)
    assert "як зварити борщ." in shown and not any(source in x for x in shown)


class EventApi(FakeApi):
    def __init__(self):
        super().__init__()
        # Telegram id -> (language, summary_language); a user not listed has chosen nothing.
        self.languages: dict[int, tuple] = {}
        self.reads: list[int] = []
        self.patched: list[tuple] = []

    async def get_settings(self, telegram_id):
        self.reads.append(telegram_id)
        language, summary = self.languages.get(telegram_id, (None, None))
        return {"language": language, "summary_language": summary}

    async def patch_settings(self, telegram_id, **changes):
        self.patched.append((telegram_id, changes))
        return await self.get_settings(telegram_id)


class EventBot(FakeBot):
    def __init__(self):
        super().__init__()
        self.edits: list[dict] = []

    async def edit_message_text(self, **kw):
        self.edits.append(kw)


def event_api(languages: tuple | None = None, **over) -> EventApi:
    api = EventApi()
    api.add(ALLOWED, make_video(1, original_language="en", **over))
    if languages:
        api.languages[ALLOWED] = languages
    return api


async def handle(bot, api, f, store) -> bool:
    from app.bot.events import handle_entry

    return await handle_entry(bot, api, eid(), f, now=lambda: NOW, sleep=Sleeper(), store=store)


def full_card(lang: str, v: dict, lead: str | None = None) -> str:
    from app.bot.messages import card_text

    return in_lang(lang, lambda: card_text(lang, v, lead=lead))


# (saved settings, language the card must use); an empty setting reads as Ukrainian.
SAVED = [(("uk", "ru"), "uk"), (("ru", "uk"), "ru"), (None, "uk"), ((None, "ru"), "uk")]


@pytest.mark.parametrize("saved,expected", SAVED)
def test_event_card_is_sent_in_the_saved_interface_language(saved, expected):
    api, bot = event_api(saved), EventBot()
    v = dict(api.videos[1])

    asyncio.run(handle(bot, api, fields(video_id=1), FakeStore()))

    (sent,) = bot.sent
    assert sent["text"] == full_card(expected, v)
    offered = [b.text for row in sent["reply_markup"].inline_keyboard for b in row]
    assert label(expected, "btn_delete") in offered and label(expected, "btn_note") in offered
    assert set(api.reads) == {ALLOWED} and api.patched == []


@pytest.mark.parametrize("saved,expected", SAVED)
def test_event_card_replacing_the_accepted_message_uses_the_saved_language(saved, expected):
    api, bot, store = event_api(saved), EventBot(), FakeStore()
    store.msgs[ALLOWED, 1] = (ALLOWED, 50)
    v = dict(api.videos[1])

    asyncio.run(handle(bot, api, fields(video_id=1), store))

    (edit,) = bot.edits
    assert edit["text"] == full_card(expected, v, lead=tr(expected, "accepted_lead", id=1))
    assert bot.sent == []


@pytest.mark.parametrize("stage", ["downloading", "transcribing", "summarizing", "retrying"])
@pytest.mark.parametrize("saved,expected", [(("uk", "ru"), "uk"), (None, "uk"), (("ru", "uk"), "ru")])
def test_event_stage_is_shown_in_the_saved_language(stage, saved, expected):
    api, bot, store = event_api(saved, status="processing"), EventBot(), FakeStore()
    store.msgs[ALLOWED, 1] = (ALLOWED, 50)

    asyncio.run(handle(bot, api, stage_fields(stage, video_id=1), store))

    (edit,) = bot.edits
    assert edit["text"] == tr(expected, f"stage_{stage}", id=1)
    assert set(api.reads) == {ALLOWED}


@pytest.mark.parametrize("first,second", [("uk", "ru"), ("ru", "uk")])
def test_sweep_sends_each_user_the_card_in_their_own_language(first, second):
    from app.bot.events import sweep

    api, bot = EventApi(), EventBot()
    api.add(ALLOWED, make_video(1))
    api.add(OTHER, make_video(2))
    api.languages = {ALLOWED: (first, first), OTHER: (second, second)}
    expected = {ALLOWED: full_card(first, make_video(1)), OTHER: full_card(second, make_video(2))}

    asyncio.run(sweep(bot, api, FakeStore()))

    assert {m["chat_id"]: m["text"] for m in bot.sent} == expected


@pytest.mark.parametrize("first,second", [("ru", "uk"), ("uk", "ru")])
def test_event_card_follows_a_language_changed_between_two_events(first, second):
    api, bot = EventApi(), EventBot()
    for vid in (1, 2):
        api.add(ALLOWED, make_video(vid))

    async def go():
        for vid, code in ((1, first), (2, second)):
            api.languages[ALLOWED] = (code, code)
            await handle(bot, api, fields(video_id=vid), FakeStore())

    asyncio.run(go())

    assert [m["text"] for m in bot.sent] == [
        full_card(first, make_video(1)), full_card(second, make_video(2))]
