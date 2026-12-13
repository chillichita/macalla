"""Recognize one voice message: take the audio from Redis, run the pipeline's recognition and store the text."""

import json
import logging
import tempfile
from pathlib import Path

from app.config import settings
from app.shared.logs import where
from app.shared.voice import audio_key, result_key
from app.worker.infra import get_redis
from app.worker.pipeline import transcribe

log = logging.getLogger(__name__)


def _recognize(audio: bytes) -> str:
    with tempfile.TemporaryDirectory(prefix="macalla_") as tmp:
        path = Path(tmp) / "voice.oga"
        path.write_bytes(audio)
        # A command may be a single short word, so nothing is dropped as too short.
        return transcribe(path, min_chars=1, limit=settings.voice_transcribe_timeout, voice=True)[0]


def recognize(user_id: int, voice_id: str) -> None:
    """Store the recognized text, or an error; the audio is deleted as soon as it is taken."""
    r = get_redis()
    audio = r.getdel(audio_key(user_id, voice_id))
    result = {"status": "error", "text": None}
    # Without audio it has expired, and the bot has stopped waiting for it.
    if audio is not None:
        try:
            result = {"status": "done", "text": _recognize(audio)}
        except Exception as e:
            # Log no exception text, which may hold paths or speech.
            log.warning("voice not recognized: %s %s at %s", type(e).__name__, getattr(e, "code", ""), where(e))
    r.set(result_key(user_id, voice_id), json.dumps(result, ensure_ascii=False), ex=settings.voice_result_ttl)
