import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    telegram_bot_token: str
    modelslab_api_key: str
    database_url: str
    admin_id: int
    admin_username: str
    buy_plan_url: str
    request_timeout_seconds: int
    fetch_poll_interval_seconds: int
    fetch_poll_attempts: int
    rate_limit_per_minute: int


def load_settings() -> Settings:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    api_key = os.getenv("MODELSLAB_API_KEY", "").strip()
    if not token:
        raise ValueError("TELEGRAM_BOT_TOKEN is required.")
    if not api_key:
        raise ValueError("MODELSLAB_API_KEY is required.")

    return Settings(
        telegram_bot_token=token,
        modelslab_api_key=api_key,
        database_url=os.getenv("DATABASE_URL", "sqlite:///data/bot.db"),
        admin_id=int(os.getenv("ADMIN_ID", "7872634386")),
        admin_username=os.getenv("ADMIN_USERNAME", "honeyhoney").lstrip("@").lower(),
        buy_plan_url=os.getenv("BUY_PLAN_URL", "https://example.com/buy-plan"),
        request_timeout_seconds=int(os.getenv("REQUEST_TIMEOUT_SECONDS", "90")),
        fetch_poll_interval_seconds=int(os.getenv("FETCH_POLL_INTERVAL_SECONDS", "3")),
        fetch_poll_attempts=int(os.getenv("FETCH_POLL_ATTEMPTS", "20")),
        rate_limit_per_minute=int(os.getenv("RATE_LIMIT_PER_MINUTE", "20")),
    )
