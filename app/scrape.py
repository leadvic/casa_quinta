"""Scraping de UNA fuente. Se ejecuta dentro de un proceso del pool; usa un
pool de hilos para descargar listados y fichas en paralelo."""
from __future__ import annotations

import datetime as dt
import time
import traceback
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from . import db, log
from .discover import Discoverer, _canon
from .extract import Result, extract
from .http import Fetcher, FetchError, RobotsBlocked
from .settings import settings
from .sources import Source

_log = log.get("scrape")

UPSERT = """
INSERT INTO listings (source_id, url, ext_key, title, description, address, ptype, comuna, price_value,
    price_currency, price_uf, price_clp, bedrooms, bathrooms, m2_built, m2_total, lat, lng, images, broker,
    first_seen, last_seen, detail_at, missed_runs, active)
VALUES (%(source_id)s, %(url)s, %(ext_key)s, %(title)s, %(description)s, %(address)s, %(ptype)s, %(comuna)s,
    %(price_value)s, %(price_currency)s, %(price_uf)s, %(price_clp)s, %(bedrooms)s, %(bathrooms)s,
    %(m2_built)s, %(m2_total)s, %(lat)s, %(lng)s, %(images)s, %(broker)s, now(), now(), now(), 0, true)
ON CONFLICT (url) DO UPDATE SET
    source_id = EXCLUDED.source_id, ext_key = EXCLUDED.ext_key, title = EXCLUDED.title,
    description = EXCLUDED.description, address = EXCLUDED.address, ptype = EXCLUDED.ptype,
    comuna = EXCLUDED.comuna, price_value = EXCLUDED.price_value, price_currency = EXCLUDED.price_currency,
    price_uf = EXCLUDED.price_uf, price_clp = EXCLUDED.price_clp, bedrooms = EXCLUDED.bedrooms,
    bathrooms = EXCLUDED.bathrooms, m2_built = EXCLUDED.m2_built, m2_total = EXCLUDED.m2_total,
    lat = EXCLUDED.lat, lng = EXCLUDED.lng,
    images = CASE WHEN cardinality(EXCLUDED.images) > 0 THEN EXCLUDED.images ELSE listings.images END,
    broker = EXCLUDED.broker, last_seen = now(), detail_at = now(), missed_runs = 0, active = true
RETURNING (xmax = 0) AS inserted
"""


def _prices(cur: str, val: float, uf: float) -> tuple[float, int]:
    if cur == "UF":
        return round(val, 2), int(round(val * uf))
    return round(val / uf, 2), int(round(val))


def scrape_source(src_dict: dict, uf: float, dry_run: bool = False, limit: int | None = None) -> dict:
    """Punto de entrada del proceso hijo. Nunca lanza excepciones: devuelve un resumen."""
    src = Source(**src_dict)
    t0 = time.monotonic()
    res = {"id": src.id, "name": src.name, "status": "ok", "discovered": 0, "seen": 0, "new": 0,
           "updated": 0, "skipped_fresh": 0, "rejected": Counter(), "errors": 0, "discover_errors": 0,
           "error_samples": [],
           "pages": 0, "requests": 0, "robots_blocked": 0, "deactivated": 0, "prev_seen": None,
           "duration_s": 0.0, "fatal": None}
    fetcher = Fetcher(respect_robots=src.respect_robots and settings.respect_robots, insecure=src.insecure)
    conn = None if dry_run else db.connect()
    try:
        _run(src, uf, fetcher, conn, res, dry_run, limit)
    except Exception as e:  # noqa: BLE001
        res["status"] = "error"
        res["fatal"] = f"{type(e).__name__}: {e}"
        res["error_samples"].append(traceback.format_exc(limit=3)[-600:])
    finally:
        res["requests"] = fetcher.requests
        res["robots_blocked"] = fetcher.robots_blocked
        res["duration_s"] = round(time.monotonic() - t0, 1)
        res["rejected"] = dict(res["rejected"])
        fetcher.close()
        if conn is not None:
            try:
                _save_status(conn, src, res)
            finally:
                conn.close()
    return res


def _run(src: Source, uf: float, fetcher: Fetcher, conn, res: dict, dry_run: bool, limit: int | None):
    deadline = time.monotonic() + settings.source_timeout_min * 60
    pool = ThreadPoolExecutor(max_workers=settings.threads, thread_name_prefix=src.id[:12])
    try:
        disc = Discoverer(src, fetcher, pool).run()
    except Exception:
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    res["discovered"] = len(disc.urls)
    res["pages"] = disc.pages
    res["discover_errors"] = len(disc.errors)
    res["error_samples"] += disc.errors[:3]
    urls = disc.urls[:limit] if limit else disc.urls

    known: dict[str, dict] = {}
    rejects: set[str] = set()
    if conn is not None:
        row = conn.execute("SELECT last_seen FROM sources WHERE id = %s", (src.id,)).fetchone()
        res["prev_seen"] = row["last_seen"] if row else None
        for r in conn.execute("SELECT url, detail_at, active FROM listings WHERE source_id = %s", (src.id,)):
            known[r["url"]] = r
        for r in conn.execute(
                "SELECT url FROM url_rejects WHERE source_id = %s AND checked_at > now() - make_interval(days => %s)",
                (src.id, settings.reject_retry_days)):
            rejects.add(r["url"])

    # Si no se descubrió nada pero antes había avisos, es una falla (no se dan de baja avisos).
    if not urls:
        if disc.errors:
            res["status"] = "error"
            res["fatal"] = f"no se pudo listar: {disc.errors[0]}"
        elif res["prev_seen"]:
            res["status"] = "error"
            res["fatal"] = f"0 avisos encontrados (antes {res['prev_seen']}): posible cambio en el sitio"
        else:
            res["status"] = "empty"
        return

    fresh_cut = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=settings.detail_refresh_days)
    seen_now: set[str] = set()
    to_fetch: list[str] = []
    for u in urls:
        k = known.get(u)
        if k and k["active"] and k["detail_at"] and k["detail_at"] > fresh_cut:
            seen_now.add(u)
            res["skipped_fresh"] += 1
        elif u in rejects:
            continue
        else:
            to_fetch.append(u)

    detail_re = src.detail_re()
    queued = set(to_fetch)
    rows: list[dict] = []
    reject_rows: list[tuple] = []
    coords_count: Counter = Counter()

    def work(url: str) -> tuple[str, Result | None, str | None]:
        if time.monotonic() > deadline:
            return url, None, "timeout"
        try:
            page = fetcher.get(url, render=src.render)
            return page.url, extract(url, page.text, detail_re, settings.keep_types), None
        except RobotsBlocked:
            return url, None, "robots"
        except FetchError as e:
            return url, None, str(e)[:200]
        except Exception as e:  # noqa: BLE001 - un HTML raro no debe botar la fuente
            return url, None, f"{type(e).__name__}: {e}"[:200]

    pending = {pool.submit(work, u): u for u in to_fetch}
    extra_budget = settings.max_details
    try:
        while pending:
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            for fut in done:
                url = pending.pop(fut)
                final_url, result, err = fut.result()
                if err:
                    if err == "robots":
                        continue
                    if err == "timeout":
                        res["status"] = "partial"
                        continue
                    if "HTTP 404" in err or "HTTP 410" in err:
                        reject_rows.append((url, src.id, "http_404"))
                        continue
                    res["errors"] += 1
                    if len(res["error_samples"]) < 5:
                        res["error_samples"].append(err)
                    continue
                if result.kind == "listing":
                    # Página de listado que calzó como ficha: se agregan sus enlaces a la cola.
                    reject_rows.append((url, src.id, "es_listado"))
                    for link in result.links:
                        link = _canon(link)
                        if link in queued or link in seen_now or link in rejects or extra_budget <= 0:
                            continue
                        if detail_re.search(link):
                            queued.add(link)
                            extra_budget -= 1
                            pending[pool.submit(work, link)] = link
                    continue
                if result.kind == "reject":
                    res["rejected"][result.reason] += 1
                    reject_rows.append((url, src.id, result.reason))
                    continue
                data = result.data
                p_uf, p_clp = _prices(data["price_currency"], data["price_value"], uf)
                row = {**data, "source_id": src.id, "url": url, "price_uf": p_uf, "price_clp": p_clp}
                rows.append(row)
                seen_now.add(url)
                if data["lat"] is not None:
                    coords_count[(data["lat"], data["lng"])] += 1
                if dry_run and len(rows) <= 3:
                    _log.info("ejemplo %s: %s", src.id, {k: row[k] for k in (
                        "url", "title", "ptype", "comuna", "price_currency", "price_value", "bedrooms",
                        "bathrooms", "m2_built", "lat", "lng")} | {"imagenes": len(row["images"])})
            if conn is not None and len(rows) >= 200:
                _flush(conn, rows, reject_rows, res)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    # Coordenadas repetidas en muchos avisos = mapa de la oficina, no de la propiedad.
    office = {c for c, n in coords_count.items() if n >= 3 and n >= 0.3 * max(1, sum(coords_count.values()))}
    for r in rows:
        if (r["lat"], r["lng"]) in office:
            r["lat"] = r["lng"] = None
    if conn is None:
        res["seen"] = len(seen_now)
        res["new"] = len(rows)
        return
    if office:
        for lat, lng in office:
            conn.execute("UPDATE listings SET lat = NULL, lng = NULL WHERE source_id = %s AND lat = %s AND lng = %s",
                         (src.id, lat, lng))
    _flush(conn, rows, reject_rows, res)
    res["seen"] = len(seen_now)

    # Marca como vistos los avisos que no se re-descargaron y da de baja los ausentes.
    with conn.transaction():
        conn.execute("CREATE TEMP TABLE IF NOT EXISTS seen_urls (url text PRIMARY KEY) ON COMMIT DROP")
        with conn.cursor() as cur, cur.copy("COPY seen_urls (url) FROM STDIN") as cp:
            for u in seen_now:
                cp.write_row((u,))
        conn.execute("UPDATE listings l SET last_seen = now(), missed_runs = 0, active = true "
                     "FROM seen_urls s WHERE l.url = s.url AND l.source_id = %s", (src.id,))
        if res["status"] == "ok":
            cur = conn.execute(
                "UPDATE listings l SET missed_runs = missed_runs + 1, "
                "active = (missed_runs + 1) < %s "
                "WHERE l.source_id = %s AND l.active AND NOT EXISTS (SELECT 1 FROM seen_urls s WHERE s.url = l.url) "
                "RETURNING active", (settings.missing_runs_to_deactivate, src.id))
            res["deactivated"] = sum(1 for r in cur if not r["active"])
    if res["errors"] and res["errors"] >= max(10, 0.5 * max(1, len(to_fetch))):
        res["status"] = "error"
        res["fatal"] = res["fatal"] or (
            f"{res['errors']} de {len(to_fetch)} fichas fallaron" if to_fetch
            else f"{res['errors']} fichas fallaron")


def _flush(conn, rows: list[dict], reject_rows: list[tuple], res: dict):
    if rows:
        with conn.transaction():
            with conn.cursor() as cur:
                for r in rows:
                    cur.execute(UPSERT, r)
                    if cur.fetchone()["inserted"]:
                        res["new"] += 1
                    else:
                        res["updated"] += 1
        rows.clear()
    if reject_rows:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO url_rejects (url, source_id, reason, checked_at) VALUES (%s, %s, %s, now()) "
                    "ON CONFLICT (url) DO UPDATE SET reason = EXCLUDED.reason, checked_at = now()", reject_rows)
                cur.executemany("UPDATE listings SET active = false WHERE url = %s",
                                [(u,) for u, _, _ in reject_rows])
        reject_rows.clear()


def _save_status(conn, src: Source, res: dict):
    ok = res["status"] in ("ok", "partial", "empty")
    err = res["fatal"] or (" | ".join(res["error_samples"][:3])
                           if (res["errors"] or res.get("discover_errors")) else None)
    conn.execute(
        "UPDATE sources SET last_run_at = now(), last_status = %s, last_error = %s, last_duration_s = %s, "
        "prev_seen = CASE WHEN %s THEN last_seen ELSE prev_seen END, "
        "last_seen = CASE WHEN %s THEN %s ELSE last_seen END, last_new = %s, "
        "last_ok_at = CASE WHEN %s THEN now() ELSE last_ok_at END WHERE id = %s",
        (res["status"], err[:2000] if err else None, res["duration_s"], ok, ok, res["seen"], res["new"], ok,
         src.id))
