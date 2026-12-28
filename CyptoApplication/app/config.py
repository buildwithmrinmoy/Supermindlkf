from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "SuperMind LKF Trading Portal"
    APP_ENV: str = "development"
    HOST: str = "0.0.0.0"
    PORT: int = 8000
    LOG_LEVEL: str = "INFO"

    JWT_SECRET_KEY: str = "dev-only-jwt-secret-change-in-production-32chars"
    ENCRYPTION_MASTER_KEY: str = ""
    SESSION_COOKIE_SECURE: bool = False
    # Minutes without real user activity before the PIN is asked again.
    PIN_IDLE_TIMEOUT_MINUTES: int = 5
    DEMO_ENABLED: bool = True
    DEMO_SESSION_SECONDS: int = 7200
    DEMO_STARTING_BALANCE_INR: int = 100000

    DEFAULT_OPERATOR_EMAIL: str = "trader@niyam.internal"
    DEFAULT_OPERATOR_MOBILE: str = "9999999999"
    DEFAULT_OPERATOR_PASSWORD: str = "ChangeMeStrong!2026"
    DEFAULT_OPERATOR_PIN: str = "1234"

    DATABASE_URL: str = "sqlite+aiosqlite:///./niyam_portal.db"
    REDIS_URL: str = "redis://localhost:6379/0"
    REDIS_ALLOW_MEMORY_FALLBACK: bool = True

    NIYAM_API_BASE_URL: str = "https://api.niyam.exchange"
    NIYAM_BASE_URL: str = "https://api.niyam.exchange"
    NIYAM_API_KEY: str = ""
    NIYAM_API_SECRET: str = ""
    NIYAM_DEFAULT_SYMBOL: str = "BTCINR"
    NIYAM_HTTP_TIMEOUT_SECONDS: float = 6.0

    BOT_SCHEDULER_ENABLED: bool = True
    BOT_TICK_INTERVAL_SECONDS: int = 5


@lru_cache
def get_settings() -> Settings:
    return Settings()
