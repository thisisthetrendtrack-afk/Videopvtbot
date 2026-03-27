from __future__ import annotations

from dotenv import load_dotenv

from bot.config import load_settings
from bot.database import init_engine
from bot.logging_config import setup_logging
from bot.models import Base
from bot.services.modelslab_client import ModelsLabClient
from bot.services.rate_limiter import RateLimiter
from bot.telegram_bot import build_application


def main() -> None:
    load_dotenv()
    setup_logging()

    settings = load_settings()
    engine = init_engine(settings.database_url)
    Base.metadata.create_all(bind=engine)

    client = ModelsLabClient(
        api_key=settings.modelslab_api_key,
        request_timeout_seconds=settings.request_timeout_seconds,
        fetch_poll_interval_seconds=settings.fetch_poll_interval_seconds,
        fetch_poll_attempts=settings.fetch_poll_attempts,
    )
    limiter = RateLimiter(max_requests_per_minute=settings.rate_limit_per_minute)

    application = build_application(settings=settings, modelslab_client=client, rate_limiter=limiter)
    application.run_polling()


if __name__ == "__main__":
    main()
