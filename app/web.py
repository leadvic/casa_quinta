"""API pública (sin autenticación) y frontend estático."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from . import comunas, db, log
from .settings import settings

_log = log.get("web")
STATIC = Path(__file__).parent / "static"
pool: ConnectionPool | None = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global pool
    db.migrate()
    pool = ConnectionPool(settings.database_url, min_size=1, max_size=10, kwargs={"row_factory": dict_row},
                          open=True)
    yield
    pool.close()


app = FastAPI(title="CasaQuinta", docs_url="/api/docs", redoc_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def q(sql: str, params=None) -> list[dict]:
    assert pool is not None
    with pool.connection() as conn:
        return conn.execute(sql, params or {}).fetchall()


SORTS = {
    "recientes": "p.first_seen DESC, p.id DESC",
    "precio_asc": "p.price_uf ASC NULLS LAST, p.id",
    "precio_desc": "p.price_uf DESC NULLS LAST, p.id",
    "m2_desc": "p.m2_built DESC NULLS LAST, p.id",
    "uf_m2_asc": "(p.price_uf / NULLIF(p.m2_built, 0)) ASC NULLS LAST, p.id",
    "fuentes": "p.source_count DESC, p.first_seen DESC",
}


def _filters(comuna: list[str], tipo: list[str], moneda: str, min_: float | None, max_: float | None,
             dorm: int | None, banos: int | None, m2: float | None, texto: str | None, mapa: bool,
             fotos: bool, multi: bool) -> tuple[str, dict]:
    where = ["p.active"]
    params: dict = {}
    valid = [c for c in comuna if c in comunas.BY_NAME]
    if valid:
        where.append("p.comuna = ANY(%(comuna)s)")
        params["comuna"] = valid
    tipos = [t for t in tipo if t in ("casa", "departamento")]
    if tipos:
        where.append("p.ptype = ANY(%(tipo)s)")
        params["tipo"] = tipos
    col = "p.price_clp" if moneda == "CLP" else "p.price_uf"
    if min_ is not None:
        where.append(f"{col} >= %(min)s")
        params["min"] = min_
    if max_ is not None:
        where.append(f"{col} <= %(max)s")
        params["max"] = max_
    if dorm:
        where.append("p.bedrooms >= %(dorm)s")
        params["dorm"] = dorm
    if banos:
        where.append("p.bathrooms >= %(banos)s")
        params["banos"] = banos
    if m2:
        where.append("p.m2_built >= %(m2)s")
        params["m2"] = m2
    if texto and texto.strip():
        where.append("p.search @@ websearch_to_tsquery('spanish', cq_unaccent(%(texto)s))")
        params["texto"] = texto.strip()[:200]
    if mapa:
        where.append("p.lat IS NOT NULL")
    if fotos:
        where.append("cardinality(p.images) > 0")
    if multi:
        where.append("p.source_count > 1")
    return " AND ".join(where), params


Multi = Annotated[list[str], Query()]


@app.get("/api/properties")
def properties(comuna: Multi = [], tipo: Multi = [], moneda: str = "UF",  # noqa: B006
               pmin: Annotated[float | None, Query(alias="min")] = None,
               pmax: Annotated[float | None, Query(alias="max")] = None,
               dorm: int | None = None, banos: int | None = None, m2: float | None = None,
               texto: str | None = None, mapa: bool = False, fotos: bool = False, multi: bool = False,
               orden: str = "recientes", page: int = 1, per: int = 24):
    per = min(max(per, 1), 100)
    page = max(page, 1)
    where, params = _filters(comuna, tipo, moneda, pmin, pmax, dorm, banos, m2, texto, mapa, fotos, multi)
    total = q(f"SELECT count(*) AS n FROM properties p WHERE {where}", params)[0]["n"]
    rows = q(f"""
        SELECT p.id, p.ptype, p.comuna, p.title, p.price_uf, p.price_clp, p.bedrooms, p.bathrooms,
               p.m2_built, p.m2_total, p.images[1] AS image, cardinality(p.images) AS images_count,
               p.source_count, p.lat, p.lng, p.first_seen,
               CASE WHEN p.images[1] IS NULL THEN NULL
                    ELSE '/thumb/' || p.id || '?v=' || substr(md5(p.images[1]), 1, 8) END AS thumb
        FROM properties p WHERE {where}
        ORDER BY {SORTS.get(orden, SORTS['recientes'])}
        LIMIT %(lim)s OFFSET %(off)s""", {**params, "lim": per, "off": (page - 1) * per})
    return {"total": total, "page": page, "per": per, "items": rows}


@app.get("/api/map")
def map_points(comuna: Multi = [], tipo: Multi = [], moneda: str = "UF",  # noqa: B006
               pmin: Annotated[float | None, Query(alias="min")] = None,
               pmax: Annotated[float | None, Query(alias="max")] = None,
               dorm: int | None = None, banos: int | None = None, m2: float | None = None,
               texto: str | None = None, fotos: bool = False, multi: bool = False):
    where, params = _filters(comuna, tipo, moneda, pmin, pmax, dorm, banos, m2, texto, True, fotos, multi)
    rows = q(f"SELECT p.id, p.lat, p.lng, p.price_uf, p.ptype FROM properties p WHERE {where} "
             f"ORDER BY p.first_seen DESC LIMIT 6000", params)
    return {"points": [[r["id"], r["lat"], r["lng"], float(r["price_uf"] or 0), r["ptype"]] for r in rows]}


@app.get("/api/properties/{pid}")
def property_detail(pid: int):
    rows = q("SELECT * FROM properties WHERE id = %(id)s", {"id": pid})
    if not rows:
        raise HTTPException(404, "Propiedad no encontrada")
    p = rows[0]
    p.pop("search", None)
    p.pop("thumb", None)
    p["sources"] = q("""
        SELECT s.name AS source, s.preset, l.url, l.price_currency, l.price_value, l.price_uf, l.price_clp,
               l.broker, l.first_seen, l.last_seen, l.title
        FROM listings l JOIN sources s ON s.id = l.source_id
        WHERE l.property_id = %(id)s AND l.active
        ORDER BY l.price_uf NULLS LAST, s.name""", {"id": pid})
    return p


@app.get("/thumb/{pid}")
def thumb(pid: int):
    rows = q("SELECT thumb, images[1] AS image FROM properties WHERE id = %(id)s", {"id": pid})
    if not rows:
        raise HTTPException(404, "Propiedad no encontrada")
    row = rows[0]
    if row["thumb"]:
        return Response(row["thumb"], media_type="image/webp",
                        headers={"Cache-Control": "public, max-age=31536000, immutable"})
    if row["image"]:
        return RedirectResponse(row["image"], status_code=307)
    raise HTTPException(404, "Sin foto")


@app.get("/api/comunas")
def comunas_list():
    counts = {r["comuna"]: r["n"] for r in q(
        "SELECT comuna, count(*) AS n FROM properties WHERE active GROUP BY comuna")}
    return [{"comuna": n, "provincia": prov, "count": counts.get(n, 0)} for n, prov, _, _ in comunas.COMUNAS]


@app.get("/api/meta")
def meta():
    ufr = q("SELECT day, value, provider FROM uf_values ORDER BY day DESC LIMIT 1")
    run = q("SELECT started_at, finished_at, status, sources_total, sources_ok, sources_failed, listings_seen, "
            "properties_active FROM scrape_runs WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 1")
    running = q("SELECT started_at FROM scrape_runs WHERE finished_at IS NULL "
                "AND started_at > now() - interval '12 hours' ORDER BY id DESC LIMIT 1")
    counts = q("SELECT (SELECT count(*) FROM properties WHERE active) AS properties, "
               "(SELECT count(*) FROM listings WHERE active) AS listings, "
               "(SELECT count(*) FROM properties WHERE active AND lat IS NOT NULL) AS with_map, "
               "(SELECT count(*) FROM sources WHERE enabled) AS sources")[0]
    return {"uf": ufr[0] if ufr else None, "last_run": run[0] if run else None,
            "running_since": running[0]["started_at"] if running else None, "counts": counts}


@app.get("/api/sources")
def sources_status():
    return q("""
        SELECT s.id, s.name, s.preset, s.base_url, s.enabled, s.last_run_at, s.last_status, s.last_seen,
               s.last_new, s.last_error, s.last_duration_s,
               (SELECT count(*) FROM listings l WHERE l.source_id = s.id AND l.active) AS active_listings
        FROM sources s ORDER BY s.enabled DESC, active_listings DESC, s.name""")


@app.get("/healthz")
def healthz():
    try:
        q("SELECT 1")
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": str(e)}, status_code=503)
    return {"ok": True}


@app.get("/")
@app.get("/propiedad/{_pid}")
@app.get("/fuentes")
def index(_pid: int | None = None):
    return FileResponse(STATIC / "index.html")
