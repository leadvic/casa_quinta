"""Logging a stdout (docker logs). Una línea por evento, sin ruido de librerías."""
from __future__ import annotations

import logging
import sys

from .settings import settings

_FMT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def setup(level: str | None = None) -> None:
    root = logging.getLogger()
    if getattr(root, "_casaquinta", False):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(_FMT, "%Y-%m-%d %H:%M:%S"))
    root.handlers[:] = [handler]
    root.setLevel(level or settings.log_level)
    for noisy in ("httpx", "httpcore", "urllib3", "asyncio", "uvicorn.access", "playwright"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    root._casaquinta = True  # type: ignore[attr-defined]


def get(name: str) -> logging.Logger:
    setup()
    return logging.getLogger(name)
