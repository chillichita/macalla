"""Step 1.5-A: app.bot.api_client (A13-A15). A local aiohttp test server stands in for the API; no external network."""
import asyncio
import socket
from contextlib import asynccontextmanager

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

KEY = "bot-test-key"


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


def _run(handler, call, timeout=5):
    """Run call(client) against a server driven by handler; returns call's result."""
    from app.bot.api_client import ApiClient

    async def go():
        async with _server(handler) as base:
            client = ApiClient(base, KEY, timeout=timeout)
            try:
                return await call(client)
            finally:
                await client.close()

    return asyncio.run(go())


def _error_of(handler, call, timeout=5):
    from app.bot.api_client import BotApiError

    with pytest.raises(BotApiError) as ei:
        _run(handler, call, timeout)
    return ei.value


def test_request_sends_api_key_telegram_id_and_joins_url():
    seen = {}

    async def handler(request):
        seen["key"] = request.headers.get("X-Api-Key")
        seen["tg"] = request.headers.get("X-Telegram-Id")
        seen["path"] = request.path
        seen["method"] = request.method
        return web.json_response({"ok": 1})

    _run(handler, lambda c: c.request("GET", "/api/videos", 12345))

    assert seen == {"key": KEY, "tg": "12345", "path": "/api/videos", "method": "GET"}


def test_request_passes_params_and_json_body():
    seen = {}

    async def handler(request):
        seen["query"] = dict(request.query)
        seen["body"] = await request.json()
        return web.json_response({})

    _run(handler, lambda c: c.request("POST", "/x", 1, json={"a": 1}, params={"q": "v"}))

    assert seen == {"query": {"q": "v"}, "body": {"a": 1}}


def test_request_2xx_returns_parsed_json():
    async def handler(request):
        return web.json_response({"id": 5, "status": "pending"}, status=201)

    assert _run(handler, lambda c: c.request("GET", "/x", 1)) == {"id": 5, "status": "pending"}


def test_request_204_returns_none():
    async def handler(request):
        return web.Response(status=204)

    assert _run(handler, lambda c: c.request("DELETE", "/x", 1)) is None


def test_post_link_posts_url_with_source_tiktok():
    seen = {}

    async def handler(request):
        seen["method"] = request.method
        seen["path"] = request.path
        seen["body"] = await request.json()
        seen["tg"] = request.headers.get("X-Telegram-Id")
        return web.json_response({"id": 9, "status": "pending", "duplicate": False}, status=201)

    res = _run(handler, lambda c: c.post_link(777, "https://vm.tiktok.com/abc"))

    assert seen == {
        "method": "POST",
        "path": "/api/links",
        "body": {"url": "https://vm.tiktok.com/abc", "source": "tiktok"},
        "tg": "777",
    }
    assert res["id"] == 9


@pytest.mark.parametrize(
    "status,code",
    [(422, "invalid_url"), (403, "forbidden"), (401, "unauthorized"), (502, "resolve_failed"), (503, "queue_unavailable")],
)
def test_request_error_status_with_detail_code_raises_bot_api_error(status, code):
    async def handler(request):
        return web.json_response({"detail": {"code": code, "message": "m"}}, status=status)

    err = _error_of(handler, lambda c: c.request("GET", "/x", 1))

    assert (err.status, err.code) == (status, code)


def test_request_429_carries_retry_after():
    async def handler(request):
        return web.json_response(
            {"detail": {"code": "rate_limited", "message": "m"}}, status=429, headers={"Retry-After": "17"}
        )

    err = _error_of(handler, lambda c: c.request("GET", "/x", 1))

    assert (err.status, err.code, err.retry_after) == (429, "rate_limited", 17)


def test_request_non_429_error_has_no_retry_after():
    async def handler(request):
        return web.json_response({"detail": {"code": "invalid_url", "message": "m"}}, status=422)

    assert _error_of(handler, lambda c: c.request("GET", "/x", 1)).retry_after is None


def test_request_error_body_without_code_gives_unknown():
    async def handler(request):
        return web.json_response({"detail": "boom"}, status=400)

    err = _error_of(handler, lambda c: c.request("GET", "/x", 1))

    assert (err.status, err.code) == (400, "unknown")


def test_request_non_json_error_body_gives_unknown():
    async def handler(request):
        return web.Response(status=500, text="<html>internal</html>")

    err = _error_of(handler, lambda c: c.request("GET", "/x", 1))

    assert (err.status, err.code) == (500, "unknown")


def test_bot_api_error_str_has_status_and_code_but_not_body():
    async def handler(request):
        return web.json_response({"detail": {"code": "invalid_url", "message": "SECRET-RAW-MESSAGE"}}, status=422)

    err = _error_of(handler, lambda c: c.request("GET", "/x", 1))

    text = str(err)
    assert "422" in text and "invalid_url" in text
    assert "SECRET-RAW-MESSAGE" not in text
    assert KEY not in text


def test_request_timeout_gives_api_unavailable_status_0():
    async def handler(request):
        await asyncio.Event().wait()  # never answers; the client times out

    err = _error_of(handler, lambda c: c.request("GET", "/x", 1), timeout=0.2)

    assert (err.status, err.code) == (0, "api_unavailable")


def test_request_connection_refused_gives_api_unavailable_status_0():
    from app.bot.api_client import ApiClient, BotApiError

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]  # closed again on exit: nothing listens there

    async def go():
        client = ApiClient(f"http://127.0.0.1:{port}", KEY, timeout=3)
        try:
            await client.request("GET", "/x", 1)
        finally:
            await client.close()

    with pytest.raises(BotApiError) as ei:
        asyncio.run(go())

    assert (ei.value.status, ei.value.code) == (0, "api_unavailable")
    assert KEY not in str(ei.value)
    assert "127.0.0.1" not in str(ei.value)
