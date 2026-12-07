"""Fakes for the voice tests: the API over an in-memory Redis, the job queue and speech recognition."""

import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path
from types import SimpleNamespace

import redis
import redis.exceptions
import rq
from api_support import TG_A
from memory_redis_support import AsyncClient, Commands, SyncClient

AUDIO = b"OggS-voice-marker-5f1c"
JOB = "app.worker.voice.recognize"
QUEUE = "macalla-fast"


class Clock:
    def __init__(self, monkeypatch):
        real, self.offset = time.time, 0.0
        monkeypatch.setattr(time, "time", lambda: real() + self.offset)

    def advance(self, seconds: float):
        self.offset += seconds


class Speech:
    """Fake faster-whisper and ffmpeg, with every temporary file under base."""

    def __init__(self, monkeypatch, tmp_path: Path):
        self.base = tmp_path / "tmp"
        self.base.mkdir()
        monkeypatch.setattr(tempfile, "tempdir", str(self.base))
        self.say("купить свёклу")
        self.error: Exception | None = None
        # This runs while the recognition is in progress.
        self.during = None
        # Each entry is (path given to the model, bytes of that file).
        self.heard: list[tuple[Path, bytes]] = []
        self.models: list[list] = []
        # The language asked for in each call, None for the detection one.
        self.languages: list[str | None] = []
        self.vad: list = []
        self.detected = ("ru", 0.9)
        self.by_language: dict = {}
        real_run = subprocess.run

        def run(cmd, *args, **kwargs):
            argv = [str(c) for c in cmd]
            if "ffmpeg" not in argv[0]:
                return real_run(cmd, *args, **kwargs)
            Path(argv[-1]).write_bytes(Path(argv[argv.index("-i") + 1]).read_bytes())
            return subprocess.CompletedProcess(cmd, 0, "", "")

        monkeypatch.setattr(subprocess, "run", run)
        speech = self

        class Model:
            def __init__(self, *args, **kwargs):
                speech.models.append([*args, *kwargs.values()])

            def transcribe(self, audio, *args, **kwargs):
                path = Path(str(audio))
                speech.heard.append((path, path.read_bytes()))
                if speech.during:
                    speech.during()
                if speech.error:
                    raise speech.error
                language = kwargs.get("language")
                speech.languages.append(language)
                speech.vad.append(kwargs.get("vad_filter"))
                segments = speech.by_language.get(language, speech.segments)
                found, probability = speech.detected
                return iter(segments), SimpleNamespace(language=language or found, language_probability=probability)

        module = types.ModuleType("faster_whisper")
        module.WhisperModel = Model
        monkeypatch.setitem(sys.modules, "faster_whisper", module)

    def say(self, *texts: str, silence: float = 0.0):
        self.segments = [SimpleNamespace(text=t, no_speech_prob=silence, avg_logprob=-0.5) for t in texts]

    def leftovers(self) -> list[Path]:
        return list(self.base.iterdir())


class VoiceApp:
    """The API with a fake Redis and queue, and the worker job fed with what the API queued."""

    def __init__(self, api, monkeypatch, tmp_path: Path):
        self.api, self.monkeypatch = api, monkeypatch
        self.redis = Commands()
        self.jobs: list[SimpleNamespace] = []
        self.queue_down = False
        self.speech = Speech(monkeypatch, tmp_path)
        api.app.dependency_overrides[api.deps.get_redis] = lambda: AsyncClient(self.redis)

        def enqueue(queue, func, *args, **kwargs):
            if self.queue_down:
                raise redis.exceptions.ConnectionError("queue-secret-host:6379 refused")
            self.jobs.append(SimpleNamespace(queue=queue.name, func=func, args=args, kwargs=kwargs))
            return SimpleNamespace(id=f"job-{len(self.jobs)}")

        monkeypatch.setattr(rq.Queue, "enqueue", enqueue)

    def post(self, audio=AUDIO, tg=TG_A):
        headers = {"Content-Type": "application/octet-stream"}
        return self.api.request("POST", "/api/voice", tg=tg, content=audio, headers=headers)

    def accept(self, audio=AUDIO, tg=TG_A):
        """Post a voice message that must be accepted and return its id."""
        r = self.post(audio, tg)
        assert r.status_code == 202, r.text
        return r.json()["id"]

    def get(self, voice_id, tg=TG_A):
        return self.api.request("GET", f"/api/voice/{voice_id}", tg=tg)

    def target(self, index=-1) -> tuple:
        """Return (user_id, voice_id) of a queued job, however they were passed."""
        job = self.jobs[index]
        named = job.kwargs.get("kwargs") or job.kwargs
        values = list(job.kwargs.get("args") or job.args)
        values += [named[n] for n in ("user_id", "voice_id")[len(values) :]]
        return tuple(values)

    def recognize(self, index=-1):
        """Run the worker job as it was queued and return what it returns."""
        from app.worker.voice import recognize

        args = self.target(index)
        # Only here, because the cached API queues must not be built on the fake client.
        with self.monkeypatch.context() as m:
            m.setattr(redis.Redis, "from_url", classmethod(lambda cls, *a, **kw: SyncClient(self.redis)))
            return recognize(*args)

    def recognize_failing(self, index=-1):
        # A missing module must still fail the test.
        from app.worker import voice  # noqa: F401

        try:
            self.recognize(index)
        except Exception:
            # Whether a failed job also raises is not part of the behaviour.
            pass


def error_code(response):
    detail = response.json()["detail"]
    return detail["code"] if isinstance(detail, dict) else detail


def unit_app(api_nodb, monkeypatch, tmp_path: Path) -> VoiceApp:
    """Return the app without Postgres: the user id is the Telegram id plus 1000."""
    from fastapi import Header

    def user(x_telegram_id: str = Header()):
        return SimpleNamespace(id=int(x_telegram_id) + 1000, telegram_id=int(x_telegram_id))

    api_nodb.app.dependency_overrides[api_nodb.deps.current_user] = user
    return VoiceApp(api_nodb, monkeypatch, tmp_path)
