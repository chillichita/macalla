"""The settings calls of the bot's API client."""

import pytest
from aiohttp import web

from unit.test_bot_api_client import _error_of
from unit.test_bot_commands import KEY, _call

BODY = {"language": "uk", "summary_language": None}


def test_get_settings_gets_the_settings_of_the_user_and_returns_both_fields():
    res, seen = _call(lambda c: c.get_settings(321), BODY)

    assert seen == {"method": "GET", "path": "/api/settings", "query": {}, "key": KEY, "tg": "321", "body": None}
    assert res == BODY


@pytest.mark.parametrize(
    "changes",
    [{"language": "uk"}, {"summary_language": "ru"}, {"language": "ru", "summary_language": "uk"}],
    ids=["language", "summary_language", "both"],
)
def test_patch_settings_sends_only_the_given_fields_and_returns_both(changes):
    res, seen = _call(lambda c: c.patch_settings(321, **changes), BODY)

    assert seen == {
        "method": "PATCH", "path": "/api/settings", "query": {}, "key": KEY, "tg": "321", "body": changes}
    assert res == BODY


@pytest.mark.parametrize(
    "call",
    [lambda c: c.get_settings(1), lambda c: c.patch_settings(1, language="uk")],
    ids=["get", "patch"],
)
def test_settings_call_server_error_raises_bot_api_error(call):
    async def handler(request):
        return web.json_response({"detail": {"code": "internal_error"}}, status=500)

    err = _error_of(handler, call)

    assert (err.status, err.code) == (500, "internal_error")
