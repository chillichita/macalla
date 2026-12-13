import logging
from contextlib import suppress

from app.shared.logs import setup_logging

with suppress(ImportError):
    import huggingface_hub.utils  # noqa: F401
# It prints through a handler of its own as well, so each of its lines would come out twice.
logging.getLogger("huggingface_hub").handlers.clear()

# Also loaded by `rq worker -c app.worker`, so that RQ finds a handler and adds none of its own.
setup_logging()
