from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Postgres
    db_url: str = "postgresql+asyncpg://macalla:macalla@127.0.0.1:5432/macalla"

    # Redis
    redis_url: str = "redis://127.0.0.1:6379/0"

    # Telegram
    telegram_bot_token: str = ""

    # Anthropic
    anthropic_api_key: str = ""

    # API auth
    api_key: str = ""  # empty only for the worker, which does not get it; the API refuses to start without it
    api_url: str = "http://localhost:8000"  # used by the bot
    allowed_user_ids: list[int] = []  # empty = deny everyone

    # RQ
    queue_name: str = "macalla-tasks"

    # Whisper
    whisper_model: str = "base"

    # Rate limits
    api_rate_limit: int = 10  # POST /api/links per minute
    auth_fail_limit: int = 10  # failed X-Api-Key attempts per minute per client IP, then 429; 0 = off
    docs_enabled: bool = False  # /docs, /redoc, /openapi.json (dev only: DOCS_ENABLED=true)

    # TikTok download
    download_delay_min: int = 3
    download_delay_max: int = 10
    download_timeout: int = 60

    max_duration_sec: int = 1800
    max_filesize_mb: int = 500
    ffmpeg_timeout: int = 120

    # RQ job: covers download x2 + ffmpeg + whisper (up to 2 x max_duration_sec) + LLM + pacing; retries back off by these intervals (seconds)
    job_timeout: int = 4000
    job_retry_intervals: list[int] = [30, 120, 480]

    # Redis Stream with finished-video events (read by the bot, step 1.5)
    events_stream: str = "macalla:events"
    events_maxlen: int = 10000

    # Bot UX (step 1.5-D..H)
    bot_note_timeout: int = 60  # seconds the bot waits for the text of a note
    bot_tag_timeout: int = 60
    bot_search_timeout: int = 60
    bot_batch_threshold: int = 4  # this many links or more in one message are handled as a batch
    bot_edit_interval: float = 2.0  # min seconds between edits of one message (Telegram limit)
    bot_msg_ttl: int = 86400  # how long the bot remembers which message shows which video

    # Transcribe
    transcribe_timeout: int = 300

    # LLM
    llm_model: str = "claude-haiku-5-5"
    llm_timeout: int = 30
    llm_max_input_chars: int = 20000  # transcript is cut for the prompt only; the DB keeps it whole

    model_config = {"env_file": ".env", "extra": "ignore"}


settings = Settings()