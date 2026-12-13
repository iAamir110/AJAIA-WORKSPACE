from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration loaded from environment variables."""

    APP_NAME: str = "WorkSpace"
    SECRET_KEY: str = "change-me-in-production"
    DATABASE_URL: str = "sqlite:///./workspace.db"
    DEBUG: bool = False
    SESSION_MAX_AGE: int = 86400

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
