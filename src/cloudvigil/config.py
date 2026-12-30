from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Unified runtime configuration for all 7 inner layers of CloudVigil."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    request_timeout_seconds: int = 30
    database_url: str = (
        "postgresql+psycopg://vigil_user:vigil_pass@localhost:5435/cloudvigil"
    )
    redis_url: str = "redis://localhost:6382/0"
    api_keys: str = "alpha:vigil-alpha-key,beta:vigil-beta-key"
    rate_limit_per_minute: int = 30
    trace_export_path: str = "traces/spans.jsonl"

    def parsed_api_keys(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for pair in self.api_keys.split(","):
            item = pair.strip()
            if ":" in item:
                tenant_id, key = item.split(":", 1)
                if tenant_id.strip() and key.strip():
                    mapping[key.strip()] = tenant_id.strip()
        return mapping


@lru_cache
def get_settings() -> Settings:
    return Settings()