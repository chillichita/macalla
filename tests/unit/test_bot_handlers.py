import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from conftest import FakeStore

ALLOWED = 111
STRANGER = 999
TT = "https://vm.tiktok.com/"


@pytest.fixture(autouse=True)
def _allowed(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "allowed_user_ids", [ALLOWED])
    # These tests cover the per-link path; test_bot_ux covers batches.
    monkeypatch.setattr(settings, "bot_batch_threshold", 100)
    monkeypatch.setattr(settings, "bot_edit_interval", 0)


def make_message(text="", *, user_id=ALLOWED, chat_type="private", entities=None):
    # shown holds each answer as the user sees it, after any later edit.
    shown = []

    async def answer(text, **kw):
        shown.append(text)
        return SimpleNamespace(chat=SimpleNamespace(id=user_id), message_id=len(shown) - 1)

    return SimpleNamespace(
        text=text,
        entities=entities,
        from_user=SimpleNamespace(id=user_id),
        chat=SimpleNamespace(type=chat_type, id=user_id),
        answer=AsyncMock(side_effect=answer),
        reply=AsyncMock(),
        shown=shown,
    )


def make_api(results=None):
    """Return a fake API whose post_link replays results (dicts or exceptions) or returns new links."""
    api = SimpleNamespace()
    queue = list(results) if results is not None else None
    counter = {"n": 0}

    async def post_link(telegram_id, url):
        counter["n"] += 1
        if queue is not None:
            item = queue.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        return link_result(100 + counter["n"])

    api.post_link = AsyncMock(side_effect=post_link)
    api.request = AsyncMock()
    return api


def link_result(id_, status="pending", duplicate=False, requeued=False):
    return {"id": id_, "status": status, "url": "u", "duplicate": duplicate, "requeued": requeued}


def api_error(code, status=422, retry_after=None):
    from app.bot.api_client import BotApiError

    return BotApiError(status=status, code=code, retry_after=retry_after)


def run_text(message, api):
    from app.bot.handlers import on_text

    async def edit_message_text(**kw):
        message.shown[kw["message_id"]] = kw["text"]

    asyncio.run(on_text(message, api, SimpleNamespace(edit_message_text=edit_message_text), FakeStore()))


def sent(message) -> list[str]:
    return message.shown + [(c.args[0] if c.args else c.kwargs.get("text", "")) for c in message.reply.await_args_list]


def assert_silent(message, api):
    assert message.answer.await_count == 0
    assert message.reply.await_count == 0
    assert api.post_link.await_count == 0
    assert api.request.await_count == 0


def test_is_allowed_listed_private_user_true():
    from app.bot.handlers import is_allowed

    assert is_allowed(make_message()) is True


def test_is_allowed_unlisted_user_false():
    from app.bot.handlers import is_allowed

    assert is_allowed(make_message(user_id=STRANGER)) is False


def test_is_allowed_group_chat_false():
    from app.bot.handlers import is_allowed

    assert is_allowed(make_message(chat_type="group")) is False


def test_is_allowed_reads_settings_on_every_call(monkeypatch):
    from app.bot.handlers import is_allowed
    from app.config import settings

    msg = make_message(user_id=STRANGER)
    assert is_allowed(msg) is False
    monkeypatch.setattr(settings, "allowed_user_ids", [STRANGER])
    assert is_allowed(msg) is True


def test_on_text_stranger_is_silent_and_api_untouched():
    msg, api = make_message(TT + "a", user_id=STRANGER), make_api()

    run_text(msg, api)

    assert_silent(msg, api)


def test_on_text_empty_whitelist_is_silent(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "allowed_user_ids", [])
    msg, api = make_message(TT + "a"), make_api()

    run_text(msg, api)

    assert_silent(msg, api)


def test_on_text_group_chat_from_allowed_user_is_silent():
    msg, api = make_message(TT + "a", chat_type="supergroup"), make_api()

    run_text(msg, api)

    assert_silent(msg, api)


def test_on_text_message_without_text_is_silent():
    msg, api = make_message(None), make_api()

    run_text(msg, api)

    assert_silent(msg, api)


def test_on_help_stranger_is_silent():
    from app.bot.handlers import on_help

    msg = make_message("/start", user_id=STRANGER)

    asyncio.run(on_help(msg))

    assert msg.answer.await_count == 0 and msg.reply.await_count == 0


def test_on_text_three_links_posted_in_order_with_sender_id_and_one_reply():
    urls = [TT + "a", TT + "b", TT + "c"]
    msg, api = make_message("\n".join(urls)), make_api([link_result(41), link_result(42), link_result(43)])

    run_text(msg, api)

    assert [(c.args[0], c.args[1]) for c in api.post_link.await_args_list] == [(ALLOWED, u) for u in urls]
    out = sent(msg)
    assert len(out) == 3
    assert all(str(i) in o for i, o in zip((41, 42, 43), out))


def test_on_text_link_with_text_and_punctuation_is_sent_without_trailing_comma():
    msg, api = make_message(f"смотри {TT}abc/, класс!"), make_api()

    run_text(msg, api)

    assert [c.args[1] for c in api.post_link.await_args_list] == [TT + "abc/"]


def test_on_text_repeated_link_is_sent_once():
    msg, api = make_message(f"{TT}a {TT}a"), make_api()

    run_text(msg, api)

    assert api.post_link.await_count == 1


def test_on_text_text_link_entity_is_sent():
    ent = SimpleNamespace(type="text_link", url=TT + "hidden", offset=0, length=5)
    msg, api = make_message("видео", entities=[ent]), make_api()

    run_text(msg, api)

    assert [c.args[1] for c in api.post_link.await_args_list] == [TT + "hidden"]


def test_on_text_more_than_10_links_only_10_sent_and_reply_notes_dropped():
    many = make_message("\n".join(f"{TT}{i}" for i in range(12)))
    exact = make_message("\n".join(f"{TT}{i}" for i in range(10)))
    api12, api10 = make_api(), make_api()

    run_text(many, api12)
    run_text(exact, api10)

    assert api12.post_link.await_count == 10
    assert api10.post_link.await_count == 10
    assert len(sent(many)) == len(sent(exact)) + 1
    assert f"{TT}10" not in "".join(sent(many)) and f"{TT}11" not in "".join(sent(many))


@pytest.mark.parametrize(
    "url",
    [
        "https://youtube.com/watch?v=abc",
        "https://youtu.be/abc",
        "https://m.youtube.com/watch?v=abc",
        "https://www.instagram.com/reel/abc/",
    ],
)
def test_on_text_unsupported_host_not_sent_to_api_and_reply_says_unsupported(url):
    msg, api = make_message(url), make_api()

    run_text(msg, api)

    assert api.post_link.await_count == 0
    out = sent(msg)
    assert len(out) == 1
    assert "поддерж" in out[0].lower()


def test_on_text_tiktok_plus_youtube_sends_tiktok_and_marks_youtube():
    msg = make_message(f"{TT}a https://youtu.be/abc")
    api = make_api([link_result(77)])

    run_text(msg, api)

    assert [c.args[1] for c in api.post_link.await_args_list] == [TT + "a"]
    out = " ".join(sent(msg))
    assert "77" in out and "поддерж" in out.lower()


@pytest.mark.parametrize("url", ["https://notyoutube.com/", "https://youtube.com.evil.com/"])
def test_on_text_lookalike_host_goes_to_api(url):
    msg, api = make_message(url), make_api()

    run_text(msg, api)

    assert [c.args[1] for c in api.post_link.await_args_list] == [url]


def test_on_text_link_results_give_distinct_texts():
    variants = {
        "new": link_result(5),
        "pending": link_result(5, "pending", duplicate=True),
        "processing": link_result(5, "processing", duplicate=True),
        "done": link_result(5, "done", duplicate=True),
        "requeued": link_result(5, "done", duplicate=True, requeued=True),
        "error": link_result(5, "error", duplicate=True),
    }
    texts = {}
    for name, res in variants.items():
        msg, api = make_message(TT + "a"), make_api([res])
        api.get_video = AsyncMock(return_value={"id": 5, "status": res["status"], "url": "u", "title": "T", "error_reason": "llm_error"})
        run_text(msg, api)
        texts[name] = sent(msg)[0]

    assert all("5" in t for t in texts.values())
    # Pending and processing may share one text.
    assert len(set(texts.values())) >= 5
    assert texts["new"] != texts["done"] != texts["requeued"]
    assert texts["error"] not in (texts["new"], texts["done"], texts["requeued"])


@pytest.mark.parametrize("text", ["привет, без ссылок", "/start", "/help", "/x"])
def test_on_text_without_links_or_unknown_command_gives_one_hint_and_no_api(text):
    msg, api = make_message(text), make_api()

    run_text(msg, api)

    assert len(sent(msg)) == 1 and sent(msg)[0]
    assert api.post_link.await_count == 0


@pytest.mark.parametrize("text", ["/start", "/help"])
def test_on_help_allowed_user_gets_one_hint(text):
    from app.bot.handlers import on_help

    msg = make_message(text)

    asyncio.run(on_help(msg))

    assert len(sent(msg)) == 1 and sent(msg)[0]


def test_router_is_aiogram_router():
    from aiogram import Router

    from app.bot.handlers import router

    assert isinstance(router, Router)


def test_on_text_rate_limit_on_second_link_stops_third_and_reports_wait_and_first_result():
    msg = make_message(f"{TT}a {TT}b {TT}c")
    api = make_api([link_result(31), api_error("rate_limited", 429, retry_after=23)])

    run_text(msg, api)

    assert api.post_link.await_count == 2
    out = sent(msg)
    assert len(out) == 2
    assert "31" in out[0]
    assert "23" in out[1] and "подождите" in out[1].lower() and "2" in out[1]


@pytest.mark.parametrize(
    "code,status",
    [
        ("invalid_url", 422),
        ("host_not_allowed", 422),
        ("unresolved_link", 422),
        ("resolve_failed", 502),
        ("queue_unavailable", 503),
        ("rate_limiter_unavailable", 503),
        ("unauthorized", 401),
        ("forbidden", 403),
        ("bad_telegram_id", 400),
        ("something_new", 418),
        ("api_unavailable", 0),
    ],
)
def test_on_text_api_error_gives_human_text_without_leaks(code, status):
    url = TT + "secret-path-xyz"
    msg, api = make_message(url), make_api([api_error(code, status)])

    run_text(msg, api)

    out = sent(msg)
    assert len(out) == 1 and out[0].strip()
    assert "secret-path-xyz" not in out[0]
    assert code not in out[0]
    assert "BotApiError" not in out[0] and "Traceback" not in out[0]


def test_on_text_error_texts_differ_by_class():
    def reply_for(code, status):
        msg = make_message(TT + "a")
        run_text(msg, make_api([api_error(code, status)]))
        return sent(msg)[0]

    bad_link = reply_for("invalid_url", 422)
    assert bad_link == reply_for("host_not_allowed", 422) == reply_for("unresolved_link", 422)
    assert reply_for("resolve_failed", 502) != bad_link
    unavailable = reply_for("queue_unavailable", 503)
    assert unavailable == reply_for("rate_limiter_unavailable", 503) == reply_for("api_unavailable", 0)
    internal = reply_for("unauthorized", 401)
    assert internal == reply_for("forbidden", 403) == reply_for("bad_telegram_id", 400) == reply_for("zzz", 418)
    assert len({bad_link, reply_for("resolve_failed", 502), unavailable, internal}) == 4


def test_on_text_failed_middle_link_does_not_stop_the_others():
    msg = make_message(f"{TT}a {TT}b {TT}c")
    api = make_api([link_result(51), api_error("invalid_url"), link_result(53)])

    run_text(msg, api)

    assert api.post_link.await_count == 3
    out = sent(msg)
    assert len(out) == 3 and "51" in out[0] and "53" in out[2]


def test_on_text_link_in_a_media_caption_is_taken():
    msg = make_message(None)
    msg.caption, msg.caption_entities = TT + "cap", None
    api = make_api()

    run_text(msg, api)

    assert [c.args[1] for c in api.post_link.await_args_list] == [TT + "cap"]
