from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    db_url: str = "postgresql+asyncpg://macalla:macalla@127.0.0.1:5432/macalla"

    redis_url: str = "redis://127.0.0.1:6379/0"

    telegram_bot_token: str = ""

    anthropic_api_key: str = ""

    # This is empty only in the worker; the API refuses to start without a key.
    api_key: str = ""
    api_url: str = "http://localhost:8000"
    allowed_user_ids: list[int] = []  # An empty list denies everyone.

    queue_name: str = "macalla-tasks"

    log_level: str = "INFO"

    whisper_model: str = "small"
    voice_whisper_model: str = "small"

    api_rate_limit: int = 10  # Limits POST /api/links per minute.
    # Failed X-Api-Key attempts per minute per client IP before a 429; 0 turns the limit off.
    auth_fail_limit: int = 10
    # Serve /docs, /redoc and /openapi.json; enable this in development only.
    docs_enabled: bool = False

    download_delay_min: int = 3
    download_delay_max: int = 10
    download_timeout: int = 60

    max_duration_sec: int = 1800
    max_filesize_mb: int = 500
    ffmpeg_timeout: int = 120

    # The job timeout covers two downloads, ffmpeg, Whisper (up to 2 x max_duration_sec), the LLM and pacing.
    job_timeout: int = 4000
    job_retry_intervals: list[int] = [30, 120, 480]  # These intervals are in seconds.

    events_stream: str = "macalla:events"
    events_maxlen: int = 10000

    bot_note_timeout: int = 300  # Wait for note text, in seconds.
    bot_tag_timeout: int = 300
    bot_batch_threshold: int = 4  # This many links make a batch.
    bot_album_wait: float = 1.0  # Wait for the other parts of an album, in seconds.
    bot_edit_interval: float = 2.0  # Telegram limits message edits.
    bot_msg_ttl: int = 86400  # This TTL is in seconds.

    transcribe_timeout: int = 300

    llm_model: str = "claude-haiku-5-5"
    llm_timeout: int = 30
    # This cuts the transcript for the prompt only; the database keeps it whole.
    llm_max_input_chars: int = 20000

    # Questions about the archive go to their own queue, so that they do not wait for videos.
    ask_queue_name: str = "macalla-fast"
    ask_daily_limit: int = 50  # Per user in any 24 hours.
    ask_rate_limit: int = 5  # Per user in a minute.
    # This is the archive text sent with one question, roughly 100 thousand tokens.
    ask_max_input_chars: int = 200000
    ask_queue_ttl: int = 60  # A question not taken from the queue within this time is dropped.
    ask_llm_timeout: int = 50
    bot_ask_wait: int = 120  # How long the bot waits for an answer, in seconds.
    bot_ask_timeout: int = 300  # Wait for the text of a question, in seconds.

    voice_max_seconds: int = 30
    voice_max_bytes: int = 2097152
    voice_hour_limit: int = 20  # Per user in any hour.
    voice_audio_ttl: int = 120  # The audio is deleted when it is taken; this covers one that never is.
    voice_queue_ttl: int = 60
    voice_result_ttl: int = 600  # How long the recognized text stays in Redis.
    voice_transcribe_timeout: int = 60
    bot_voice_wait: int = 90

    model_config = {"env_file": ".env", "extra": "ignore"}


settings = Settings()