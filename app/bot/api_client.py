import asyncio
from typing import Any

import aiohttp


# Hold only the status and code, so that the body, URL and key never reach str() or logs.
class BotApiError(Exception):

    def __init__(self, status: int, code: str, retry_after: int | None = None):
        super().__init__(f"api error {status} {code}")
        self.status, self.code, self.retry_after = status, code, retry_after


class ApiClient:
    def __init__(self, base_url: str, api_key: str, session: aiohttp.ClientSession | None = None, timeout: float = 40):
        # The default timeout must outlast the 20 s the API may spend resolving a short link.
        self._base, self._key, self._session, self._timeout = base_url.rstrip("/"), api_key, session, timeout

    async def request(self, method: str, path: str, telegram_id: int, *, json=None, params=None, data=None) -> Any:
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=self._timeout))
        headers = {"X-Api-Key": self._key, "X-Telegram-Id": str(telegram_id)}
        try:
            async with self._session.request(
                    method, self._base + path, headers=headers, json=json, params=params, data=data) as r:
                if r.status < 400:
                    return None if r.status == 204 else await r.json(content_type=None)
                try:
                    code = (await r.json(content_type=None))["detail"]["code"]
                except Exception:
                    code = "unknown"
                try:
                    retry_after = int(r.headers["Retry-After"]) if r.status == 429 else None
                except (KeyError, ValueError):
                    retry_after = None
                raise BotApiError(r.status, str(code), retry_after)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            # The original exception text holds the host and port.
            raise BotApiError(0, "api_unavailable") from None

    async def post_link(self, telegram_id: int, url: str) -> dict:
        return await self.request("POST", "/api/links", telegram_id, json={"url": url, "source": "tiktok"})

    async def defer_links(self, telegram_id: int, urls: list[str]) -> None:
        await self.request("POST", "/api/deferred", telegram_id, json={"urls": urls})

    async def first_link(self, telegram_id: int) -> dict | None:
        return (await self.request("GET", "/api/deferred", telegram_id))["item"]

    async def drop_link(self, telegram_id: int, link_id: int) -> None:
        await self.request("DELETE", f"/api/deferred/{link_id}", telegram_id)

    async def get_video(self, telegram_id: int, video_id: int) -> dict:
        return await self.request("GET", f"/api/videos/{video_id}", telegram_id)

    async def list_unnotified(self, telegram_id: int, limit: int = 100) -> dict:
        return await self.request("GET", "/api/videos", telegram_id, params={"unnotified": "true", "limit": limit})

    async def mark_notified(self, telegram_id: int, video_id: int) -> None:
        await self.request("POST", f"/api/videos/{video_id}/notified", telegram_id)

    async def search(self, telegram_id: int, q: str, limit: int = 10, offset: int = 0) -> dict:
        params = {"q": q, "limit": limit, **({"offset": offset} if offset else {})}
        return await self.request("GET", "/api/videos", telegram_id, params=params)

    async def list_tags(self, telegram_id: int, limit: int = 10, offset: int = 0) -> dict:
        params = {"limit": limit, **({"offset": offset} if offset else {})}
        return await self.request("GET", "/api/tags", telegram_id, params=params)

    async def list_videos(self, telegram_id: int, limit: int = 10, offset: int = 0, status: str | list[str] | None = None,
                          tag: str | None = None) -> dict:
        filters = {k: v for k, v in (("status", status), ("tag", tag)) if v}
        params = {"limit": limit, **({"offset": offset} if offset else {}), **filters}
        return await self.request("GET", "/api/videos", telegram_id, params=params)

    async def patch_tags(self, telegram_id: int, video_id: int, add: list[str], remove: list[str]) -> dict:
        return await self.request("PATCH", f"/api/videos/{video_id}/tags", telegram_id, json={"add": add, "remove": remove})

    async def patch_note(self, telegram_id: int, video_id: int, note: str | None) -> dict:
        return await self.request("PATCH", f"/api/videos/{video_id}/note", telegram_id, json={"note": note})

    async def delete_video(self, telegram_id: int, video_id: int) -> None:
        await self.request("DELETE", f"/api/videos/{video_id}", telegram_id)

    async def retry_video(self, telegram_id: int, video_id: int) -> dict:
        return await self.request("POST", f"/api/videos/{video_id}/retry", telegram_id)

    async def ask(self, telegram_id: int, question: str) -> dict:
        return await self.request("POST", "/api/ask", telegram_id, json={"question": question})

    async def get_question(self, telegram_id: int, question_id: int) -> dict:
        return await self.request("GET", f"/api/questions/{question_id}", telegram_id)

    async def post_voice(self, telegram_id: int, audio: bytes) -> dict:
        # aiohttp sends bytes as application/octet-stream.
        return await self.request("POST", "/api/voice", telegram_id, data=audio)

    async def get_voice(self, telegram_id: int, voice_id: str) -> dict:
        return await self.request("GET", f"/api/voice/{voice_id}", telegram_id)

    async def get_settings(self, telegram_id: int) -> dict:
        return await self.request("GET", "/api/settings", telegram_id)

    async def patch_settings(self, telegram_id: int, **fields: str) -> dict:
        return await self.request("PATCH", "/api/settings", telegram_id, json=fields)

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None
