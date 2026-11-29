import asyncio
import re
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from bot_support import make_video

ALLOWED = 111
STRANGER = 999
KEY = "bot-test-key"
ALLOWED_TAGS = re.compile(r"</?(b|i|code|blockquote)>")
HOSTILE = "<b>x</b> & <script>alert(1)</script>"

# These message keys must exist in MESSAGES["ru"].
REQUIRED_KEYS = ["err_unavailable", "err_internal", "help"]

API_METHODS = ["search", "list_videos", "patch_tags", "patch_note", "delete_video", "retry_video", "get_video", "request"]


@pytest.fixture(autouse=True)
def _allowed(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "allowed_user_ids", [ALLOWED])


def make_message(*, user_id=ALLOWED, chat_type="private"):
    return SimpleNamespace(
        text="",
        entities=None,
        from_user=SimpleNamespace(id=user_id),
        chat=SimpleNamespace(type=chat_type, id=user_id),
        answer=AsyncMock(),
        reply=AsyncMock(),
    )


def make_api(**over):
    api = SimpleNamespace(
        search=AsyncMock(return_value={"items": [], "total": 0}),
        list_videos=AsyncMock(return_value={"items": [], "total": 0}),
        patch_tags=AsyncMock(return_value=make_video(5)),
        patch_note=AsyncMock(return_value=make_video(5)),
        delete_video=AsyncMock(return_value=None),
        retry_video=AsyncMock(return_value=make_video(5, status="pending")),
        get_video=AsyncMock(return_value=make_video(5)),
        request=AsyncMock(),
    )
    for k, v in over.items():
        setattr(api, k, v)
    return api


def api_error(code, status=422, retry_after=None):
    from app.bot.api_client import BotApiError

    return BotApiError(status=status, code=code, retry_after=retry_after)


def run(name, message, api, args=None):
    """Call commands.on_list or commands.on_search."""
    from app.bot import commands

    fn = getattr(commands, f"on_{name}")
    if name == "list":
        asyncio.run(fn(message, api))
    else:
        from aiogram.fsm.context import FSMContext
        from aiogram.fsm.storage.base import StorageKey
        from aiogram.fsm.storage.memory import MemoryStorage

        bot = SimpleNamespace(edit_message_text=AsyncMock(), edit_message_reply_markup=AsyncMock())
        message.fake_bot = bot
        message.answer = AsyncMock(return_value=SimpleNamespace(chat=SimpleNamespace(id=message.chat.id), message_id=9))
        asyncio.run(fn(message, SimpleNamespace(args=args), api, bot, FSMContext(MemoryStorage(), StorageKey(1, 1, 1))))


def sent(message) -> list[str]:
    calls = message.answer.await_args_list + message.reply.await_args_list
    return [(c.args[0] if c.args else c.kwargs.get("text", "")) for c in calls]


def reply_text(message) -> str:
    texts = sent(message)
    assert len(texts) == 1, texts
    return texts[0]


def assert_no_api_calls(api):
    for name in API_METHODS:
        assert getattr(api, name).await_count == 0, name


def assert_valid_html(text):
    stripped = ALLOWED_TAGS.sub("", text)
    assert "<" not in stripped
    assert "&amp;amp;" not in text
    assert "&" not in re.sub(r"&(amp|lt|gt);", "", text), "dangling or unescaped ampersand"


def listing(n, total=None, **over):
    return {"items": [make_video(i + 1, **over) for i in range(n)], "total": n if total is None else total}


CALLS = [("search", "text"), ("list", None)]


@pytest.mark.parametrize("name,args", CALLS)
@pytest.mark.parametrize("who", [{"user_id": STRANGER}, {"chat_type": "group"}], ids=["stranger", "group"])
def test_handlers_foreign_user_or_non_private_chat_is_silent_and_api_untouched(name, args, who):
    msg, api = make_message(**who), make_api()

    run(name, msg, api, args)

    assert sent(msg) == []
    assert_no_api_calls(api)


def edited(message) -> str:
    return message.fake_bot.edit_message_text.await_args.kwargs["text"]


def test_search_calls_api_with_text_page_size_and_offset():
    msg, api = make_message(), make_api()

    run("search", msg, api, "текст")

    api.search.assert_awaited_once_with(ALLOWED, "текст", 5, 0)


def test_search_reply_has_ids_and_shown_counter_and_result_buttons():
    api = make_api(search=AsyncMock(return_value=listing(2, total=12)))
    msg = make_message()

    run("search", msg, api, "кошки")

    text = edited(msg)
    assert "#1" in text and "#2" in text
    assert "Показано 1–2 из 12" in text
    kb = msg.fake_bot.edit_message_text.await_args.kwargs["reply_markup"]
    assert [b.text for b in kb.inline_keyboard[0]] == ["#1", "#2"]
    assert [b.text for b in kb.inline_keyboard[1]] == ["Ещё ▶"]


@pytest.mark.parametrize("args", [None, "", "   "])
def test_search_empty_argument_opens_find_screen_without_api_call(args):
    msg, api = make_message(), make_api()

    run("search", msg, api, args)

    assert "Найти" in reply_text(msg)
    assert_no_api_calls(api)


def test_search_no_results_says_nothing_found():
    msg, api = make_message(), make_api()

    run("search", msg, api, "zzz")

    assert "ничего не найдено" in edited(msg).lower()


def test_search_api_error_answers_with_human_text():
    msg, api = make_message(), make_api(search=AsyncMock(side_effect=api_error("invalid_request", 422)))

    run("search", msg, api, "q")

    assert sent(msg)[-1].strip() and "invalid_request" not in sent(msg)[-1]


def test_list_calls_api_with_limit_10():
    msg, api = make_message(), make_api()

    run("list", msg, api)

    api.list_videos.assert_awaited_once_with(ALLOWED, 10)


def test_list_reply_has_ids_and_shown_counter():
    api = make_api(list_videos=AsyncMock(return_value=listing(3, total=3)))
    msg = make_message()

    run("list", msg, api)

    text = reply_text(msg)
    assert all(f"#{i}" in text for i in (1, 2, 3))
    assert "Показано 3 из 3" in text


def test_list_empty_archive_has_own_text_distinct_from_empty_search():
    m1 = make_message()

    from app.bot.messages import t

    run("list", m1, make_api())

    assert reply_text(m1) and "Показано" not in reply_text(m1)
    assert reply_text(m1) != t("ru", "cmd_empty_search")


def test_list_shows_at_most_three_tags_per_entry():
    api = make_api(list_videos=AsyncMock(return_value=listing(1, ai_tags=["tagone", "tagtwo", "tagthree", "tagfour", "tagfive"], user_tags=[])))
    msg = make_message()

    run("list", msg, api)

    assert sum(f"tag{n}" in reply_text(msg) for n in ("one", "two", "three", "four", "five")) == 3


def test_list_text_hostile_title_author_tags_escaped_once():
    from app.bot.commands import list_text
    from app.bot.messages import t  # noqa: F401

    data = listing(1, title=HOSTILE, author=HOSTILE, ai_tags=[HOSTILE], user_tags=["<i>t</i> & co"])

    text = list_text("ru", data)

    assert_valid_html(text)
    assert "&lt;script&gt;" in text and "<script>" not in text


def test_list_text_ampersand_in_title_escaped_exactly_once():
    from app.bot.commands import list_text

    text = list_text("ru", listing(1, title="Tom & Jerry"))

    assert "Tom &amp; Jerry" in text and "&amp;amp;" not in text


def test_list_text_ten_entries_with_maximal_fields_fit_telegram_limit():
    from app.bot.commands import list_text

    big = "&<" * 5000
    data = listing(10, total=500, title=big, author=big, ai_tags=[big] * 30, user_tags=[big] * 30, ai_summary=big)

    text = list_text("ru", data)

    assert len(text) <= 4096
    assert_valid_html(text)
    assert "#1" in text


def test_list_text_with_emoji_fits_telegram_limit_counted_in_utf16_units():
    from app.bot.commands import list_text

    # Emoji double the UTF-16 length, and '&' pushes the escaped text close to 4096 code points.
    data = listing(10, title="😀" * 100, ai_tags=["&" * 17 + "x" * 15] * 3, user_tags=[])

    text = list_text("ru", data)

    assert len(text.encode("utf-16-le")) // 2 <= 4096
    assert_valid_html(text)


def test_list_text_none_fields_produce_no_none_text():
    from app.bot.commands import list_text

    data = listing(2, title=None, author=None, duration_sec=None, ai_summary=None, ai_tags=[], user_tags=[], user_note=None)

    text = list_text("ru", data)

    assert "None" not in text
    assert "#1" in text and "#2" in text


@pytest.mark.parametrize("arg,expected", [("007", 7), ("5", 5), ("123456789", 123456789), ("1", 1)])
def test_parse_id_valid(arg, expected):
    from app.bot.commands import parse_id

    assert parse_id(arg) == expected


@pytest.mark.parametrize("arg", [None, "", " ", "abc", "-1", "0", "000", "1.5", "#5", "١٢", "1234567890", "5x"])
def test_parse_id_invalid_returns_none(arg):
    from app.bot.commands import parse_id

    assert parse_id(arg) is None


def test_non_api_exception_does_not_crash_handler_or_leak_details():
    msg, api = make_message(), make_api(list_videos=AsyncMock(side_effect=RuntimeError("secret detail")))

    run("list", msg, api)

    text = reply_text(msg)
    assert text.strip() and "secret detail" not in text


def test_card_error_has_no_retry_command_text_the_button_replaces_it():
    from app.bot.messages import card_text

    assert "/retry" not in card_text("ru", make_video(7, status="error", error_reason="download_failed"))


def test_card_error_with_maximal_fields_still_fits_limit():
    from app.bot.messages import card_text

    big = "&<" * 10000
    text = card_text("ru", make_video(123456789, status="error", error_reason="llm_error", title=big, author=big, ai_summary=big, ai_tags=[big] * 30, user_tags=[big] * 30, user_note=big))

    assert len(text) <= 4096
    assert_valid_html(text)


@pytest.mark.parametrize("v", [make_video(7), make_video(7, error_reason="no_speech")])
def test_card_done_has_no_retry_hint(v):
    from app.bot.messages import card_text

    assert "/retry" not in card_text("ru", v)


@pytest.mark.parametrize("key", REQUIRED_KEYS)
def test_messages_ru_has_required_key(key):
    from app.bot.messages import MESSAGES

    assert key in MESSAGES["ru"]


@pytest.mark.parametrize("lang", ["xx", None])
@pytest.mark.parametrize("key", REQUIRED_KEYS)
def test_t_unknown_or_missing_language_falls_back_to_ru(lang, key):
    from app.bot.messages import MESSAGES, t

    kwargs = {"id": 7} if "{id}" in MESSAGES["ru"][key] else {}

    assert t(lang, key, **kwargs) == t("ru", key, **kwargs)


def test_help_lists_all_commands():
    from app.bot.messages import t

    text = t("ru", "help")

    for cmd in ("/search", "/archive", "/list", "/tag", "/note", "/delete", "/retry"):
        assert cmd in text


def test_main_includes_commands_router_before_handlers_router(monkeypatch):
    import redis.asyncio
    from bot_support import FakeRedis

    from app.bot import commands, handlers, modes
    from app.bot import main as bot_main
    from app.config import settings

    included = []

    class FakeBotCls:
        def __init__(self, *a, **k):
            async def close():
                pass

            self.session = SimpleNamespace(close=close)

    class FakeApiCls:
        def __init__(self, *a, **k):
            pass

        async def close(self):
            pass

    async def _close_storage():
        pass

    class FakeDp:
        update = SimpleNamespace(outer_middleware=lambda m: None)
        storage = SimpleNamespace(close=_close_storage)

        def __init__(self, *a, **k):
            pass

        def include_router(self, r, *a):
            included.append(r)

        def __setitem__(self, k, v):
            pass

        async def start_polling(self, *a, **k):
            return None

    async def idle(*a, **k):
        return None

    fake_r = FakeRedis()
    monkeypatch.setattr(settings, "telegram_bot_token", "123:token")
    monkeypatch.setattr(redis.asyncio.Redis, "from_url", classmethod(lambda cls, *a, **k: fake_r))
    monkeypatch.setattr(redis.asyncio, "from_url", lambda *a, **k: fake_r, raising=False)
    monkeypatch.setattr(bot_main, "consume", idle, raising=False)
    monkeypatch.setattr(bot_main, "sweep_loop", idle, raising=False)
    monkeypatch.setattr(bot_main, "Bot", FakeBotCls)
    monkeypatch.setattr(bot_main, "ApiClient", FakeApiCls)
    monkeypatch.setattr(bot_main, "Dispatcher", FakeDp)

    asyncio.run(bot_main.main())

    assert commands.router in included and handlers.router in included
    assert included.index(commands.router) < included.index(handlers.router)
    # Text typed in a wait mode must not reach the commands or the link intake first.
    assert included.index(modes.router) < included.index(commands.router)


@asynccontextmanager
async def _server(handler):
    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", handler)
    srv = TestServer(app)
    await srv.start_server()
    try:
        yield str(srv.make_url("")).rstrip("/")
    finally:
        await srv.close()


def _call(call, response=None, status=200):
    from app.bot.api_client import ApiClient

    seen = {}

    async def handler(request):
        seen.update(
            method=request.method, path=request.path, query=dict(request.query),
            key=request.headers.get("X-Api-Key"), tg=request.headers.get("X-Telegram-Id"),
            body=await request.json() if request.can_read_body else None,
        )
        if status == 204:
            return web.Response(status=204)
        return web.json_response(response if response is not None else {}, status=status)

    async def go():
        async with _server(handler) as base:
            client = ApiClient(base, KEY, timeout=5)
            try:
                return await call(client)
            finally:
                await client.close()

    return asyncio.run(go()), seen


def test_api_client_search_gets_videos_with_q_and_limit():
    res, seen = _call(lambda c: c.search(321, "текст", 10), {"items": [], "total": 0})

    assert seen == {"method": "GET", "path": "/api/videos", "query": {"q": "текст", "limit": "10"}, "key": KEY, "tg": "321", "body": None}
    assert res == {"items": [], "total": 0}


def test_api_client_list_videos_gets_videos_with_limit_only():
    _, seen = _call(lambda c: c.list_videos(321, 10), {"items": [], "total": 0})

    assert seen == {"method": "GET", "path": "/api/videos", "query": {"limit": "10"}, "key": KEY, "tg": "321", "body": None}


def test_api_client_patch_tags_patches_tags_with_add_and_remove():
    res, seen = _call(lambda c: c.patch_tags(321, 5, ["a"], ["b"]), {"id": 5})

    assert seen == {"method": "PATCH", "path": "/api/videos/5/tags", "query": {}, "key": KEY, "tg": "321", "body": {"add": ["a"], "remove": ["b"]}}
    assert res == {"id": 5}


def test_api_client_patch_note_patches_note_text():
    res, seen = _call(lambda c: c.patch_note(321, 5, "hello"), {"id": 5})

    assert seen == {"method": "PATCH", "path": "/api/videos/5/note", "query": {}, "key": KEY, "tg": "321", "body": {"note": "hello"}}
    assert res == {"id": 5}


def test_api_client_patch_note_none_sends_null():
    _, seen = _call(lambda c: c.patch_note(321, 5, None), {"id": 5})

    assert seen["body"] == {"note": None}


def test_api_client_delete_video_deletes_and_returns_none_on_204():
    res, seen = _call(lambda c: c.delete_video(321, 5), status=204)

    assert res is None
    assert (seen["method"], seen["path"], seen["key"], seen["tg"]) == ("DELETE", "/api/videos/5", KEY, "321")


def test_api_client_retry_video_posts_retry_and_returns_202_body():
    res, seen = _call(lambda c: c.retry_video(321, 5), {"id": 5, "status": "pending"}, status=202)

    assert (seen["method"], seen["path"], seen["key"], seen["tg"]) == ("POST", "/api/videos/5/retry", KEY, "321")
    assert res == {"id": 5, "status": "pending"}
