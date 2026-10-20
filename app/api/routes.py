from fastapi import APIRouter

router = APIRouter()


@router.post("/api/links")
async def create_link():
    """Accept a video URL for processing."""
    ...


@router.get("/api/videos")
async def list_videos():
    """Search and list archived videos."""
    ...


@router.get("/api/videos/{video_id}")
async def get_video(video_id: int):
    """Get video details."""
    ...


@router.patch("/api/videos/{video_id}/tags")
async def update_tags(video_id: int):
    """Update user tags for a video."""
    ...


@router.patch("/api/videos/{video_id}/note")
async def update_note(video_id: int):
    """Update user note for a video."""
    ...