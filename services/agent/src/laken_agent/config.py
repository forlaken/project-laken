import os

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LAKEN_", env_file=".env", extra="ignore")

    database_url: str = "postgresql://laken:laken@localhost:5432/laken"
    gemini_api_key: str | None = None
    chat_model: str = "gemini-3.1-pro-preview"
    rules_model: str = "gemini-4-neon"  # translates world data and writes the game during Generate
    fast_model: str = "gemini-3.5-flash-lite"  # sorts change requests by kind (changes.py)
    chat_temperature: float | None = None
    # a build reply runs to thousands of tokens; a runaway one (a number with thousands of digits) stops here
    chat_max_output_tokens: int = 32768
    image_model: str = "gemini-nano-banana-3"  # draws Art-phase concepts
    tripo_api_key: str | None = None  # makes 3D models from approved concepts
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

    def resolved_tripo_key(self) -> str | None:
        return self.tripo_api_key or os.environ.get("TRIPO_API_KEY")
