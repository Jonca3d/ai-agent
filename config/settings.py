from typing import Literal

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql://postgres:postgres@localhost:5432/aidata"
    cli_host: str = "127.0.0.1"
    cli_port: int = 8765
    cli_max_frame_bytes: int = 10 * 1024 * 1024
    web_host: str = "127.0.0.1"
    web_port: int = 8000
    media_storage_backend: str = "minio"  # auto | minio | local
    media_local_dir: str = "data/media"
    debug: bool = Field(False, validation_alias=AliasChoices("APP_DEBUG", "DEBUG_MODE"))
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str = "poolside/laguna-m.1:free"
    openrouter_fast_model: str = "poolside/laguna-m.1:free"
    openrouter_strong_model: str = "poolside/laguna-m.1:free"
    openrouter_receipt_extraction_model: str = "poolside/laguna-xs.2:free"
    openrouter_vision_model: str = "google/gemini-2.0-flash-exp:free"
    receipt_image_engine: Literal["auto", "paddleocr", "vision"] = "auto"
    default_llm_profile: str = "default"
    llm_fast_profile: str = "fast"
    llm_strong_profile: str = "strong"
    llm_vision_profile: str = "vision"
    llm_receipt_extraction_profile: str = "receipt_extraction"
    llm_profiles: dict[str, str] = Field(default_factory=dict)
    llm_temperature: float = 0.0
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_embedding_model: str = "nomic-embed-text"
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_receipt_patterns_collection: str = "receipt_patterns"
    qdrant_product_name_aliases_collection: str = "product_name_aliases"
    receipt_pattern_match_threshold: float = 0.82
    receipt_pattern_hitl_enabled: bool = True
    product_name_alias_match_threshold: float = 0.88
    product_name_normalization_enabled: bool = True
    product_name_llm_low_confidence_threshold: float = 0.65
    expense_categorization_enabled: bool = True
    expense_category_llm_low_confidence_threshold: float = 0.65
    minio_enabled: bool = False
    minio_endpoint_url: str = "http://127.0.0.1:9000"
    minio_access_key: str = ""
    minio_secret_key: str = ""
    minio_bucket: str = "receipt-media"
    minio_region: str = "us-east-1"
    minio_secure: bool = False
    minio_key_prefix: str = "uploads"
    whisper_enabled: bool = False
    whisper_base_url: str = "http://127.0.0.1:9001"
    whisper_model: str = "base"
    langfuse_enabled: bool = False
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"

    @field_validator("receipt_image_engine", mode="before")
    @classmethod
    def normalize_receipt_image_engine(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @property
    def sqlalchemy_url(self) -> str:
        """SQLAlchemy async URL derived from database_url (psycopg3 driver)."""
        url = self.database_url
        if url.startswith("postgresql+"):
            return url
        if url.startswith("postgresql://"):
            return "postgresql+psycopg://" + url[len("postgresql://"):]
        if url.startswith("postgres://"):
            return "postgresql+psycopg://" + url[len("postgres://"):]
        return url

    @property
    def sqlalchemy_sync_url(self) -> str:
        """Synchronous SQLAlchemy URL for Alembic migrations."""
        return self.sqlalchemy_url

settings = Settings()
