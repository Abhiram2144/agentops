from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Database
    database_url: str = "postgresql+asyncpg://agentops:agentops@localhost:5432/agentops"

    # Redis
    redis_url: str = "redis://localhost:6379"

    # Auth
    secret_key: str = "dev-secret-change-in-production"
    access_token_expire_minutes: int = 30

    # LLM
    llm_provider: str = "openai"
    llm_primary_model: str = "gpt-4o-mini"
    llm_fallback_model: str = "gpt-3.5-turbo"
    llm_embedding_model: str = "text-embedding-3-small"
    anthropic_api_key: str = ""
    openai_api_key: str = ""

    # Agent
    confidence_threshold: float = 0.75

    # Tracing
    tracing_exporter: str = "none"
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"
    otlp_endpoint: str = "http://localhost:4317"


settings = Settings()
