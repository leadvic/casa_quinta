"""Configuración por variables de entorno (ver .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "si", "sí", "on"}


@dataclass(frozen=True)
class Settings:
    database_url: str = field(default_factory=lambda: os.environ.get(
        "DATABASE_URL", "postgresql://casaquinta:casaquinta@db:5432/casaquinta"))
    sources_file: str = field(default_factory=lambda: os.environ.get("SOURCES_FILE", "/app/config/sources.yaml"))
    log_level: str = field(default_factory=lambda: os.environ.get("LOG_LEVEL", "INFO").upper())
    tz: str = field(default_factory=lambda: os.environ.get("SCRAPE_TZ", "America/Santiago"))
    # Hora diaria del scraping completo, "HH:MM" en SCRAPE_TZ.
    scrape_at: str = field(default_factory=lambda: os.environ.get("SCRAPE_AT", "04:00"))
    # "auto": corre al iniciar si la base está vacía. "always" / "never".
    run_on_start: str = field(default_factory=lambda: os.environ.get("RUN_ON_START", "auto").lower())
    # Procesos (0 = uno por núcleo) e hilos por proceso.
    processes: int = field(default_factory=lambda: _int("SCRAPER_PROCESSES", 0))
    threads: int = field(default_factory=lambda: _int("SCRAPER_THREADS", 16))
    per_host: int = field(default_factory=lambda: _int("PER_HOST_CONCURRENCY", 4))
    host_delay: float = field(default_factory=lambda: _float("PER_HOST_DELAY_SECONDS", 0.25))
    timeout: float = field(default_factory=lambda: _float("HTTP_TIMEOUT_SECONDS", 25))
    retries: int = field(default_factory=lambda: _int("HTTP_RETRIES", 2))
    max_list_pages: int = field(default_factory=lambda: _int("MAX_LIST_PAGES", 80))
    max_details: int = field(default_factory=lambda: _int("MAX_DETAILS_PER_SOURCE", 4000))
    source_timeout_min: int = field(default_factory=lambda: _int("SOURCE_TIMEOUT_MINUTES", 120))
    detail_refresh_days: int = field(default_factory=lambda: _int("DETAIL_REFRESH_DAYS", 3))
    reject_retry_days: int = field(default_factory=lambda: _int("REJECT_RETRY_DAYS", 14))
    # Un aviso que no aparece en N corridas exitosas seguidas de su fuente se da de baja.
    missing_runs_to_deactivate: int = field(default_factory=lambda: _int("MISSING_RUNS_TO_DEACTIVATE", 2))
    keep_types: tuple[str, ...] = field(default_factory=lambda: tuple(
        t.strip() for t in os.environ.get("KEEP_TYPES", "casa,departamento").split(",") if t.strip()))
    browser: bool = field(default_factory=lambda: _bool("ENABLE_BROWSER", True))
    respect_robots: bool = field(default_factory=lambda: _bool("RESPECT_ROBOTS", True))
    chrome_path: str = field(default_factory=lambda: os.environ.get("CHROME_PATH", ""))
    cmf_api_key: str = field(default_factory=lambda: os.environ.get("CMF_API_KEY", ""))
    user_agent: str = field(default_factory=lambda: os.environ.get(
        "USER_AGENT",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"))
    web_port: int = field(default_factory=lambda: _int("PORT", 8080))


settings = Settings()
