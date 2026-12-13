"""One log format for every service, and a description of a failure that is safe to log."""

import logging
import sys
import time
import traceback
from pathlib import Path

from app.config import settings

_APP = Path(__file__).resolve().parents[1]
# On DEBUG and INFO these write request URLs and bodies, which hold links and transcripts.
_QUIET = ("httpx", "httpx2", "httpcore", "httpcore2", "anthropic")


def _without_exception_texts(line: str) -> str:
    """Keep only the frames and the exception types of every traceback: a message may hold user data."""
    out, part = [], "head"
    for row in line.split("\n"):
        if "Traceback (most recent call last):" in row:
            out.append(row)
            part = "frames"
        elif part == "head":
            out.append(row)
        elif part == "frames" and row.lstrip(" |+").startswith('File "'):
            out.append(row)
        elif part == "frames" and row and not row[0].isspace():
            out.append(row.split(":", 1)[0])
            part = "message"
    return "\n".join(out)


# The finished line is filtered, because RQ puts the traceback into the message itself.
class _Formatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return _without_exception_texts(super().format(record))


def setup_logging() -> None:
    level = settings.log_level.strip().upper()
    # A typo must not keep the service from starting.
    unknown = level not in logging.getLevelNamesMapping()
    if unknown:
        level = "INFO"
    handler = logging.StreamHandler(sys.stdout)
    # RQ and uvicorn set the level of their own loggers, so the handler has to filter too.
    handler.setLevel(level)
    formatter = _Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%dT%H:%M:%SZ")
    formatter.converter = time.gmtime
    handler.setFormatter(formatter)
    # A no-op when the root already has a handler.
    logging.basicConfig(level=level, handlers=[handler])
    for name in _QUIET:
        logging.getLogger(name).setLevel(logging.WARNING)
    uvicorn = logging.getLogger("uvicorn")
    uvicorn.handlers.clear()
    uvicorn.propagate = True
    if unknown:
        logging.getLogger(__name__).warning("unknown LOG_LEVEL, INFO is used")


def where(e: BaseException) -> str:
    """Return "file:line in function" of the failure, without the exception text, which may hold user data."""
    frames = traceback.extract_tb(e.__traceback__)
    if not frames:
        return "unknown"
    for frame in reversed(frames):
        path = Path(frame.filename).resolve()
        if path.is_relative_to(_APP):
            return f"{path.relative_to(_APP.parent).as_posix()}:{frame.lineno} in {frame.name}"
    return f"{Path(frames[-1].filename).name}:{frames[-1].lineno} in {frames[-1].name}"
