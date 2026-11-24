"""Step 1.5-A: bot entry point (A18)."""
import asyncio
import logging
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SECRET_KEY = "api-key-must-not-leak-123"


def test_dockerfile_bot_cmd_points_to_app_bot_main():
    cmd = next(l for l in (ROOT / "Dockerfile.bot").read_text(encoding="utf-8").splitlines() if l.startswith("CMD"))

    assert "app.bot.main" in cmd
    assert "app.bot.handlers" not in cmd


def test_main_empty_token_exits_with_error_and_leaks_no_secrets(monkeypatch, caplog):
    from app.bot import main as bot_main
    from app.config import settings

    monkeypatch.setattr(settings, "telegram_bot_token", "")
    monkeypatch.setattr(settings, "api_key", SECRET_KEY)

    with caplog.at_level(logging.DEBUG), pytest.raises(BaseException) as ei:
        asyncio.run(bot_main.main())

    err = ei.value
    assert isinstance(err, (SystemExit, RuntimeError, ValueError))
    if isinstance(err, SystemExit):
        assert err.code not in (0, None)  # non-zero exit: the container must restart-loop
    assert SECRET_KEY not in str(err)
    assert SECRET_KEY not in caplog.text
