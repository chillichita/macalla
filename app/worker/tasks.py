"""RQ worker tasks — video processing pipeline."""


def process_video(video_id: int) -> None:
    """Download → transcribe → summarize → save."""
    ...