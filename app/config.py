"""Configuration loaded from environment variables / .env.

Everything has a safe default so the project runs with zero configuration.
The synthetic provider is the default, which keeps the demo deterministic and
fully offline.  Point it at any OpenAI-compatible endpoint by setting
LLM_PROVIDER=openai plus an API key.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# Load .env from the project root, but never override real environment vars.
load_dotenv(BASE_DIR / ".env", override=False)


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class Settings:
    base_dir: Path = BASE_DIR
    db_path: Path = field(
        default_factory=lambda: Path(
            os.getenv("PROOFROUTE_DB", str(BASE_DIR / "data" / "proofroute.db"))
        ).resolve()
    )

    # --- Sentry -----------------------------------------------------------
    sentry_dsn: str = os.getenv("SENTRY_DSN", "").strip()
    sentry_environment: str = os.getenv("SENTRY_ENVIRONMENT", "development")
    sentry_release: str = os.getenv("SENTRY_RELEASE", "proofroute@1.0.0")
    sentry_traces_sample_rate: float = _float("SENTRY_TRACES_SAMPLE_RATE", 1.0)
    sentry_debug: bool = _bool("SENTRY_DEBUG", False)
    sentry_send_pii: bool = _bool("SENTRY_SEND_DEFAULT_PII", False)
    sentry_trace_url_template: str = os.getenv(
        "SENTRY_TRACE_URL_TEMPLATE",
        "https://sentry.io/explore/traces/trace/{trace_id}/",
    )
    # Opaque id used for the Conversations user column. The demo has no auth,
    # so this defaults to a stable, non-PII value.
    demo_user_id: str = os.getenv("PROOFROUTE_USER_ID", "proofroute-demo-user").strip() or (
        "proofroute-demo-user"
    )

    # --- LLM --------------------------------------------------------------
    llm_provider: str = os.getenv("LLM_PROVIDER", "auto").strip().lower()
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "").strip()
    openai_base_url: str = os.getenv(
        "OPENAI_BASE_URL", "https://api.openai.com/v1"
    ).rstrip("/")
    openai_model: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip()
    llm_timeout_seconds: float = _float("LLM_TIMEOUT_SECONDS", 45.0)
    llm_max_tokens: int = _int("LLM_MAX_TOKENS", 1600)
    llm_temperature: float = _float("LLM_TEMPERATURE", 0.0)

    # --- Evidence policy --------------------------------------------------
    freshness_months: int = _int("PROOFROUTE_FRESHNESS_MONTHS", 18)
    min_scope_confidence: float = _float("PROOFROUTE_MIN_SCOPE_CONFIDENCE", 0.28)
    max_checklist_items: int = _int("PROOFROUTE_MAX_CHECKLIST_ITEMS", 12)
    trace_content: bool = _bool("PROOFROUTE_TRACE_CONTENT", True)
    retention_days: int = _int("PROOFROUTE_RETENTION_DAYS", 30)

    @property
    def sentry_enabled(self) -> bool:
        return bool(self.sentry_dsn)

    @property
    def effective_provider(self) -> str:
        """Resolve 'auto' and missing credentials to the synthetic provider."""
        if self.llm_provider in {"openai", "openai-compatible", "compatible"}:
            return "openai" if self.openai_api_key else "synthetic"
        if self.llm_provider == "synthetic":
            return "synthetic"
        return "openai" if self.openai_api_key else "synthetic"

    @property
    def provider_reason(self) -> str:
        if self.llm_provider == "synthetic":
            return "LLM_PROVIDER=synthetic"
        if self.effective_provider == "synthetic" and not self.openai_api_key:
            return "OPENAI_API_KEY is not set, using the deterministic synthetic provider"
        if self.effective_provider == "synthetic":
            return "unknown LLM_PROVIDER value, using the deterministic synthetic provider"
        return f"OpenAI-compatible endpoint at {self.openai_base_url}"

    def trace_url(self, trace_id: str) -> str | None:
        if not trace_id or not self.sentry_enabled:
            return None
        return self.sentry_trace_url_template.format(trace_id=trace_id)


settings = Settings()
