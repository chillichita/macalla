from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Postgres
    db_url: str = "postgresql+asyncpg://macalla:macalla@localhost:5432/macalla"

    # Redis
    redis_url: str = "redis://localhost:6379/0"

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

    # TikTok download
    download_delay_min: int = 3
    download_delay_max: int = 10
    download_concurrency: int = 2
    download_timeout: int = 60

    # Transcribe
    transcribe_timeout: int = 300

    # LLM
    llm_model: str = "claude-haiku-5-5"
    llm_timeout: int = 30

    model_config = {"env_file": ".env", "extra": "ignore"}


settings = Settings()