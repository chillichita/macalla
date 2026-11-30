from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

# Fixed texts: never echo the URL, hosts, exception text or paths back to the client.
MESSAGES = {
    "unauthorized": "Invalid API key",
    "bad_telegram_id": "Invalid Telegram id",
    "forbidden": "Access denied",
    "not_found": "Not found",
    "not_retryable": "Only videos in error status can be retried",
    "retry_limit": "Retry limit reached",
    "empty_patch": "Nothing to change",
    "internal_error": "Internal error",
    "rate_limited": "Too many requests",
    "daily_limit": "Daily limit of questions reached",
    "question_pending": "The previous question is not answered yet",
    "archive_empty": "There is nothing to ask about yet",
    "voice_limit": "Hourly limit of voice messages reached",
    "voice_too_large": "The voice message is too large",
    "invalid_url": "Not a supported TikTok video link",
    "host_not_allowed": "Link host is not allowed",
    "unresolved_link": "Link could not be resolved to a TikTok video",
    "photo_unsupported": "Photo posts are not supported yet",
    "invalid_tags": "Invalid tags",
    "invalid_request": "Invalid request",
    "resolve_failed": "Could not resolve the link, try again later",
    "queue_unavailable": "Queue is unavailable, try again later",
    "rate_limiter_unavailable": "Service temporarily unavailable",
}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str | None = None, headers: dict | None = None):
        self.status, self.code, self.headers = status, code, headers
        self.message = message or MESSAGES[code]
        super().__init__(code)


def register(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, e: ApiError):
        return JSONResponse({"detail": {"code": e.code, "message": e.message}}, e.status, e.headers)

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: Request, e: RequestValidationError):
        return JSONResponse({"detail": {"code": "invalid_request", "message": MESSAGES["invalid_request"]}}, 422)

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, e: Exception):
        return JSONResponse({"detail": {"code": "internal_error", "message": MESSAGES["internal_error"]}}, 500)
