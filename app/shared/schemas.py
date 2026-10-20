from pydantic import BaseModel


class VideoCreate(BaseModel):
    url: str
    source: str = "tiktok"
    user_id: int


class VideoOut(BaseModel):
    id: int
    url: str
    status: str
    transcript: str | None = None
    ai_summary: str | None = None
    ai_tags: list[str] = []
    user_tags: list[str] = []
    user_note: str | None = None
    duration_sec: float | None = None
    created_at: str | None = None