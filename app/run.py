"""Corrida completa: todas las fuentes en paralelo (un proceso por núcleo, varios
hilos por proceso), luego conversión UF/CLP, deduplicación y resumen en el log."""
from __future__ import annotations

import multiprocessing as mp
import os
import threading
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

from psycopg.types.json import Jsonb

from . import db, dedup, log, sources, uf
from .scrape import scrape_source
from .settings import settings

_log = log.get("scraper")
_running = threading.Lock()


def _fmt_clp(v: float) -> str:
    return f"${v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _dur(s: float) -> str:
    m, s = divmod(int(s), 60)
    h, m = divmod(m, 60)
    return f"{h}h{m:02d}m{s:02d}s" if h else f"{m}m{s:02d}s"


def sync_sources(conn, srcs: list[sources.Source]) -> None:
    with conn.transaction():
        for s in srcs:
            conn.execute(
                "INSERT INTO sources (id, name, preset, base_url, enabled) VALUES (%s, %s, %s, %s, %s) "
                "ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, preset = EXCLUDED.preset, "
                "base_url = EXCLUDED.base_url, enabled = EXCLUDED.enabled",
                (s.id, s.name, s.preset, s.base or (s.templates[0] if s.templates else s.directory), s.enabled))
        conn.execute("UPDATE sources SET enabled = false WHERE id <> ALL(%s)", ([s.id for s in srcs],))


def _init_worker():
    # Cada proceso hijo configura su propio logging.
    log.setup()


def run_all(only: list[str] | None = None) -> dict | None:
    """Ejecuta una corrida. Devuelve el resumen o None si ya había una en curso."""
    if not _running.acquire(blocking=False):
        _log.warning("Ya hay un scraping en curso; se omite este disparo")
        return None
    try:
        return _run_all(only)
    finally:
        _running.release()


def _run_all(only: list[str] | None) -> dict:
    t0 = time.monotonic()
    db.migrate()
    conn = db.connect()
    # Bloqueo entre contenedores: evita dos corridas simultáneas sobre la misma base.
    got = conn.execute("SELECT pg_try_advisory_lock(777) AS ok").fetchone()["ok"]
    if not got:
        _log.warning("Otro proceso tiene el bloqueo de scraping; se omite esta corrida")
        conn.close()
        return {"skipped": True}
    try:
        srcs = sources.load(settings.sources_file)
        sync_sources(conn, srcs)
        enabled = [s for s in srcs if s.enabled and (not only or s.id in only)]
        uf_value, uf_provider, uf_day = uf.get_uf(conn)
        run_id = conn.execute(
            "INSERT INTO scrape_runs (status, uf, sources_total) VALUES ('running', %s, %s) RETURNING id",
            (uf_value, len(enabled))).fetchone()["id"]

        # Las fuentes grandes primero para equilibrar la carga entre procesos.
        prev = {r["id"]: r["last_seen"] or 0 for r in conn.execute("SELECT id, last_seen FROM sources")}
        enabled.sort(key=lambda s: (-(prev.get(s.id) or 0), -len(s.templates)))
        nproc = settings.processes or os.cpu_count() or 2
        nproc = max(1, min(nproc, len(enabled)))
        _log.info("Iniciando scraping: %d fuentes, %d procesos x %d hilos, UF %s (%s)",
                  len(enabled), nproc, settings.threads, _fmt_clp(uf_value), uf_provider)

        results: list[dict] = []
        ctx = mp.get_context("spawn")
        with ProcessPoolExecutor(max_workers=nproc, mp_context=ctx, initializer=_init_worker) as ex:
            futs = {ex.submit(scrape_source, s.to_dict(), uf_value): s for s in enabled}
            for fut in as_completed(futs):
                s = futs[fut]
                try:
                    r = fut.result()
                except Exception as e:  # noqa: BLE001 - p.ej. proceso hijo muerto por memoria
                    r = {"id": s.id, "name": s.name, "status": "error", "fatal": f"{type(e).__name__}: {e}",
                         "seen": 0, "new": 0, "deactivated": 0, "errors": 1, "error_samples": [],
                         "duration_s": 0, "pages": 0, "requests": 0, "robots_blocked": 0, "rejected": {},
                         "discovered": 0}
                results.append(r)
                _log_source(r)

        # Precios en ambas monedas con la UF del día (los avisos en CLP cambian de valor en UF).
        conn.execute("UPDATE listings SET price_uf = round(price_value / %s::numeric, 2) "
                     "WHERE price_currency = 'CLP' AND active", (uf_value,))
        conn.execute("UPDATE listings SET price_clp = round(price_value * %s::numeric) "
                     "WHERE price_currency = 'UF' AND active", (uf_value,))
        dstats = dedup.rebuild(conn)
        conn.execute("DELETE FROM url_rejects WHERE checked_at < now() - interval '60 days'")

        ok = [r for r in results if r["status"] in ("ok", "partial", "empty")]
        failed = [r for r in results if r not in ok]
        empty = [r for r in results if r["status"] == "empty"]
        seen = sum(r["seen"] for r in results)
        new = sum(r["new"] for r in results)
        deact = sum(r.get("deactivated", 0) for r in results)
        active_props = conn.execute("SELECT count(*) AS n FROM properties WHERE active").fetchone()["n"]
        summary = {
            "uf": uf_value, "uf_provider": uf_provider, "uf_day": str(uf_day),
            "sources_ok": len(ok), "sources_failed": len(failed), "sources_empty": len(empty),
            "pages": sum(r["pages"] for r in results), "requests": sum(r["requests"] for r in results),
            "robots_blocked": sum(r["robots_blocked"] for r in results), "dedup": dstats,
            "failed": [{"id": r["id"], "error": r.get("fatal")} for r in failed],
            "duration_s": round(time.monotonic() - t0, 1),
        }
        conn.execute(
            "UPDATE scrape_runs SET finished_at = now(), status = %s, sources_ok = %s, sources_failed = %s, "
            "listings_seen = %s, listings_new = %s, listings_deactivated = %s, properties_active = %s, "
            "summary = %s WHERE id = %s",
            ("ok" if not failed else "con_errores", len(ok), len(failed), seen, new, deact, active_props,
             Jsonb(summary), run_id))

        line = (f"{len(ok)}/{len(results)} fuentes scrapeadas OK"
                + (f" ({len(empty)} sin avisos válidos)" if empty else "") + f" · {summary['pages']} páginas de listado · "
                f"{seen} avisos vigentes ({new} nuevos, {deact} dados de baja) · {active_props} propiedades "
                f"únicas ({dstats['merged']} avisos duplicados fusionados) · UF {_fmt_clp(uf_value)} "
                f"({uf_provider}) · {_dur(summary['duration_s'])}")
        if failed:
            _log.warning("Scraping terminado CON ERRORES: %s · %d fuentes fallaron: %s", line, len(failed),
                         ", ".join(r["id"] for r in failed))
        else:
            _log.info("Scraping completo: %s", line)
        if summary["robots_blocked"]:
            _log.info("%d URLs no se descargaron porque robots.txt lo prohíbe (RESPECT_ROBOTS)",
                      summary["robots_blocked"])
        return summary
    finally:
        try:
            conn.execute("SELECT pg_advisory_unlock(777)")
        finally:
            conn.close()


def _log_source(r: dict) -> None:
    rej = ", ".join(f"{k}={v}" for k, v in sorted(r.get("rejected", {}).items(), key=lambda x: -x[1])[:4])
    base = (f"[{r['id']}] {r['seen']} avisos ({r['new']} nuevos), {r.get('discovered', 0)} URLs, "
            f"{r['pages']} listados, {r['requests']} req, {r['duration_s']}s"
            + (f", descartadas: {rej}" if rej else ""))
    if r["status"] == "error":
        samples = " | ".join(str(s).replace("\n", " ")[:300] for s in r.get("error_samples", [])[:3]
                             if str(s) not in str(r.get("fatal") or ""))
        _log.error("%s — FALLÓ: %s%s", base, r.get("fatal") or "errores de descarga",
                   f" — ejemplos: {samples}" if samples else "")
    elif r["status"] == "partial":
        _log.warning("%s — incompleta: se alcanzó SOURCE_TIMEOUT_MINUTES", base)
    elif r["status"] == "empty":
        _log.warning("%s — sin avisos válidos (revisar preset o URL de inicio)", base)
    elif r.get("errors") or r.get("discover_errors"):
        _log.warning("%s — %d errores de descarga, ej.: %s", base,
                     r.get("errors", 0) + r.get("discover_errors", 0),
                     " | ".join(str(s)[:200] for s in r.get("error_samples", [])[:2]))
    else:
        _log.debug("%s", base)
