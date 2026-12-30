import os

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LAKEN_", env_file=".env", extra="ignore")

    database_url: str = "postgresql://laken:laken@localhost:5432/laken"
    gemini_api_key: str | None = None
    chat_model: str = "gemini-3.5-flash-lite"
    rules_model: str = "gemini-4-neon"  # translates world data into viewer settings during Generate
    generated_game: bool = False  # Generate also has the rules model write the whole game (see game.py)
    chat_temperature: float | None = None
    embedding_model: str = "gemini-embedding-001"
    embedding_dim: int = 768
    max_draft_attempts: int = 3
    # Google sign-in. Without a client id the API runs unauthenticated as a single local user (localhost only).
    google_client_id: str | None = None
    session_secret: str | None = None

    @property
    def sqlalchemy_url(self) -> str:
        return self.database_url.replace("postgresql://", "postgresql+psycopg://", 1)

    def resolved_gemini_key(self) -> str | None:
        return self.gemini_api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
