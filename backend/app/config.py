"""Application configuration loaded from environment variables / .env."""

from __future__ import annotations

from enum import Enum
from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class ServiceMode(str, Enum):
    """How an external service is provided."""

    LIVE = "live"
    MOCK = "mock"
    AUTO = "auto"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- LLM provider: ollama (local, default) | groq | auto ---
    llm_provider: str = "auto"   # auto: groq if GROQ_API_KEY set, else ollama
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:7b"
    ollama_num_ctx: int = Field(default=4096, ge=1024)
    ollama_timeout_seconds: int = Field(default=300, ge=10)

    # --- LLM (Groq, optional) ---
    groq_api_key: SecretStr | None = None
    groq_model: str = "openai/gpt-oss-120b"
    groq_fallback_models: str = "openai/gpt-oss-20b,qwen/qwen3.8-27b"
    llm_temperature: float = 0.2
    llm_timeout_seconds: int = 60
    llm_max_retries: int = Field(default=2, ge=0, le=5)
    llm_mode: ServiceMode = ServiceMode.AUTO

    # --- Web search (Tavily) ---
    tavily_api_key: SecretStr | None = None
    tavily_max_results: int = Field(default=5, ge=1, le=10)
    search_max_retries: int = Field(default=2, ge=0, le=5)
    search_mode: ServiceMode = ServiceMode.AUTO

    # --- Observability (Langfuse, optional) ---
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str = Field(
        default="https://cloud.langfuse.com",
        validation_alias=AliasChoices("LANGFUSE_HOST", "LANGFUSE_BASE_URL", "langfuse_host"),
    )

    # --- Workflow limits ---
    max_review_attempts: int = Field(default=3, ge=1, le=10)
    max_human_revisions: int = Field(default=3, ge=1, le=10)
    max_research_queries: int = Field(default=4, ge=1, le=8)
    graph_recursion_limit: int = Field(default=60, ge=10, le=200)
    workflow_timeout_seconds: int = Field(default=900, ge=30)

    # --- Files ---
    max_upload_mb: int = Field(default=10, ge=1, le=100)
    max_dataset_rows: int = Field(default=200_000, ge=100)
    data_dir: Path = PROJECT_ROOT / "data"

    # --- Assistant (MCP tools, sandbox) ---
    sandbox_roots: str = ""            # os.pathsep-separated folders agents may touch; default <project>/workspace
    mcp_servers_file: Path = PROJECT_ROOT / "mcp_servers.json"   # extra MCP servers (no code changes needed)
    mcp_call_timeout_seconds: int = Field(default=60, ge=5)
    headless_browser: bool = False
    enabled_servers: str = "fs,documents,terminal,web,browser,desktop"

    # --- API ---
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    cors_origins: str = "http://localhost:8501,http://127.0.0.1:8501"
    log_level: str = "INFO"

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def artifact_dir(self) -> Path:
        return self.data_dir / "artifacts"

    @property
    def checkpoint_db_path(self) -> Path:
        return self.data_dir / "checkpoints.sqlite"

    @property
    def app_db_path(self) -> Path:
        return self.data_dir / "agenthive.sqlite"

    @property
    def effective_llm_mode(self) -> ServiceMode:
        if self.llm_provider in ("ollama", "auto") and self.llm_mode != ServiceMode.MOCK:
            return ServiceMode.LIVE
        return _resolve_mode(self.llm_mode, self.groq_api_key)

    @property
    def effective_search_mode(self) -> ServiceMode:
        return _resolve_mode(self.search_mode, self.tavily_api_key)

    @property
    def langfuse_enabled(self) -> bool:
        return bool(_secret(self.langfuse_public_key) and _secret(self.langfuse_secret_key))

    @property
    def is_demo(self) -> bool:
        return (
            self.effective_llm_mode == ServiceMode.MOCK
            or self.effective_search_mode == ServiceMode.MOCK
        )

    @property
    def workspace_dir(self) -> Path:
        return PROJECT_ROOT / "workspace"

    @property
    def sandbox_root_list(self) -> list[Path]:
        raw = [p for p in self.sandbox_roots.split(";") if p.strip()] or [str(self.workspace_dir)]
        return [Path(p).resolve() for p in raw]

    @property
    def tasks_db_path(self) -> Path:
        return self.data_dir / "tasks.sqlite"

    @property
    def audit_db_path(self) -> Path:
        return self.data_dir / "audit.sqlite"

    @property
    def task_checkpoint_db_path(self) -> Path:
        return self.data_dir / "task_checkpoints.sqlite"

    @property
    def memory_db_path(self) -> Path:
        return self.data_dir / "memory.sqlite"

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.upload_dir, self.artifact_dir, *self.sandbox_root_list):
            path.mkdir(parents=True, exist_ok=True)


def _secret(value: SecretStr | None) -> str:
    return value.get_secret_value().strip() if value else ""


def _resolve_mode(mode: ServiceMode, key: SecretStr | None) -> ServiceMode:
    if mode == ServiceMode.AUTO:
        return ServiceMode.LIVE if _secret(key) else ServiceMode.MOCK
    return mode


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    return settings
