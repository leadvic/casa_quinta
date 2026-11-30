"""Planificador: una corrida completa cada día a SCRAPE_AT (por defecto 04:00) en
hora de Chile (America/Santiago, con horario de verano incluido)."""
from __future__ import annotations

import datetime as dt
import signal
import threading
from zoneinfo import ZoneInfo

from . import db, dedup, log
from .run import run_all
from .settings import settings

_log = log.get("scheduler")
_stop = threading.Event()


def next_run(now: dt.datetime, at: str, tz: str) -> dt.datetime:
    hh, mm = (int(x) for x in at.split(":"))
    z = ZoneInfo(tz)
    local = now.astimezone(z)
    target = local.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if target <= local:
        target = (local + dt.timedelta(days=1)).replace(hour=hh, minute=mm, second=0, microsecond=0)
    # Normaliza por si la fecha cae en un cambio de hora.
    return target.astimezone(dt.timezone.utc).astimezone(z)


def _thumbs_bg():
    try:
        with db.connect() as conn:
            if not conn.execute("SELECT pg_try_advisory_lock(778) AS ok").fetchone()["ok"]:
                return
            try:
                from . import thumbs
                thumbs.ensure(conn)
            finally:
                conn.execute("SELECT pg_advisory_unlock(778)")
    except Exception:  # noqa: BLE001 - las miniaturas no deben tumbar el planificador
        _log.exception("No se pudieron generar las miniaturas")


def _safe_run():
    try:
        run_all()
    except Exception:  # noqa: BLE001 - el planificador nunca debe morir
        _log.exception("La corrida de scraping falló con una excepción no controlada")
    threading.Thread(target=_thumbs_bg, daemon=True).start()


def main():
    signal.signal(signal.SIGTERM, lambda *_: _stop.set())
    signal.signal(signal.SIGINT, lambda *_: _stop.set())
    db.migrate()
    with db.connect() as conn:
        locked = conn.execute("SELECT pg_try_advisory_lock(777) AS ok").fetchone()["ok"]
        try:
            if locked:
                # Un reinicio a mitad de corrida la deja abierta y la UI muestra "Actualizando…" para siempre.
                conn.execute("UPDATE scrape_runs SET finished_at = now(), status = 'interrumpido' "
                             "WHERE finished_at IS NULL")
                if conn.execute("SELECT 1 FROM listings WHERE active AND property_id IS NULL "
                                "AND comuna IS NOT NULL AND ptype IS NOT NULL LIMIT 1").fetchone():
                    try:
                        _log.info("Reconstruyendo propiedades desde avisos existentes: %s", dedup.rebuild(conn))
                    except Exception:  # noqa: BLE001 - no impedir que arranque el planificador
                        _log.exception("No se pudieron reconstruir las propiedades al arrancar")
        finally:
            if locked:
                conn.execute("SELECT pg_advisory_unlock(777)")
        n = conn.execute("SELECT count(*) AS n FROM properties").fetchone()["n"]
    if settings.run_on_start == "always" or (settings.run_on_start == "auto" and n == 0):
        _log.info("Base vacía: se ejecuta una corrida inicial ahora")
        _safe_run()
    else:
        threading.Thread(target=_thumbs_bg, daemon=True).start()
    while not _stop.is_set():
        nxt = next_run(dt.datetime.now(dt.timezone.utc), settings.scrape_at, settings.tz)
        _log.info("Próximo scraping: %s (%s)", nxt.strftime("%Y-%m-%d %H:%M"), settings.tz)
        wait_s = (nxt - dt.datetime.now(dt.timezone.utc)).total_seconds()
        # Despierta cada minuto para tolerar cambios de reloj o suspensión del host.
        while wait_s > 0 and not _stop.is_set():
            _stop.wait(min(wait_s, 60))
            wait_s = (nxt - dt.datetime.now(dt.timezone.utc)).total_seconds()
        if not _stop.is_set():
            _safe_run()
    _log.info("Planificador detenido")
