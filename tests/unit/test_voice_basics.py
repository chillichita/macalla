"""Voice messages: settings, the compose service of the fast worker and the bot's API calls."""

import pytest
from aiohttp import web

from unit.test_bot_api_client import _error_of
from unit.test_bot_api_client import _run as call_client

AUDIO = b"OggS\x00\x01\xff-audio"
HF_CACHE = "hf_cache:/home/app/.cache/huggingface"


@pytest.mark.parametrize(
    "name,value",
    [("voice_max_seconds", 30), ("voice_max_bytes", 2097152), ("voice_hour_limit", 20), ("voice_audio_ttl", 120),
     ("voice_queue_ttl", 60), ("voice_result_ttl", 600), ("voice_transcribe_timeout", 60), ("bot_voice_wait", 90)],
)
def test_settings_voice_default_has_the_agreed_value(name, value):
    from app.config import Settings

    assert name in Settings.model_fields and Settings.model_fields[name].default == value


def test_compose_gives_each_worker_the_whisper_model_it_uses(compose):
    fast, worker = (compose["services"][n]["environment"] for n in ("fast-worker", "worker"))

    assert worker["WHISPER_MODEL"] == "${WHISPER_MODEL:-small}"
    assert fast["VOICE_WHISPER_MODEL"] == "${VOICE_WHISPER_MODEL:-small}"


def test_compose_fast_worker_keeps_the_whisper_model_in_the_shared_volume(compose):
    fast = compose["services"]["fast-worker"]

    assert HF_CACHE in fast.get("volumes", [])
    assert "hf_cache" in compose["volumes"]


def test_api_client_post_voice_sends_the_raw_audio_and_returns_its_id():
    seen = {}

    async def handler(request):
        seen.update(method=request.method, path=request.path, body=await request.read(),
                    type=request.content_type, tg=request.headers.get("X-Telegram-Id"))
        return web.json_response({"id": "v1"}, status=202)

    result = call_client(handler, lambda c: c.post_voice(777, AUDIO))

    assert result == {"id": "v1"}
    assert seen == {"method": "POST", "path": "/api/voice", "body": AUDIO, "type": "application/octet-stream",
                    "tg": "777"}


def test_api_client_get_voice_reads_the_result_of_the_user():
    seen = {}

    async def handler(request):
        seen.update(method=request.method, path=request.path, tg=request.headers.get("X-Telegram-Id"))
        return web.json_response({"status": "done", "text": "борщ"})

    result = call_client(handler, lambda c: c.get_voice(777, "v1"))

    assert result == {"status": "done", "text": "борщ"}
    assert seen == {"method": "GET", "path": "/api/voice/v1", "tg": "777"}


@pytest.mark.parametrize(
    "status,code,headers,retry",
    [(429, "voice_limit", {"Retry-After": "900"}, 900), (413, "voice_too_large", {}, None)],
    ids=["limit", "too_large"],
)
def test_api_client_post_voice_refusal_keeps_the_code_and_retry_after(status, code, headers, retry):
    async def handler(request):
        return web.json_response({"detail": {"code": code}}, status=status, headers=headers)

    error = _error_of(handler, lambda c: c.post_voice(777, AUDIO))

    assert (error.status, error.code, error.retry_after) == (status, code, retry)
