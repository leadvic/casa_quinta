"""Valor de la UF del día con varias fuentes en cascada.

Orden: mindicador.cl -> boostr.cl -> findic.cl -> CMF (si hay CMF_API_KEY) -> tabla del SII
-> último valor guardado en la base. Cada proveedor se valida (rango razonable y fecha)."""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import httpx
from lxml import html as lhtml

from . import log
from .settings import settings
from .text import parse_number

_log = log.get("uf")
_UF_MIN, _UF_MAX = 20_000, 120_000


def _today() -> dt.date:
    return dt.datetime.now(ZoneInfo(settings.tz)).date()


def _ok(v: float | None) -> bool:
    return v is not None and _UF_MIN < v < _UF_MAX


def _mindicador(c: httpx.Client, day: dt.date) -> float | None:
    r = c.get(f"https://mindicador.cl/api/uf/{day:%d-%m-%Y}")
    r.raise_for_status()
    serie = r.json().get("serie") or []
    return float(serie[0]["valor"]) if serie else None


def _boostr(c: httpx.Client, day: dt.date) -> float | None:
    r = c.get("https://api.boostr.cl/economy/indicator/uf.json")
    r.raise_for_status()
    data = r.json().get("data") or {}
    if str(data.get("date", ""))[:10] != day.isoformat():
        return None
    return float(data["value"])


def _findic(c: httpx.Client, day: dt.date) -> float | None:
    r = c.get("https://findic.cl/api/uf")
    r.raise_for_status()
    for item in r.json().get("serie") or []:
        if str(item.get("fecha", ""))[:10] == day.isoformat():
            return float(item["valor"])
    return None


def _cmf(c: httpx.Client, day: dt.date) -> float | None:
    if not settings.cmf_api_key:
        return None
    r = c.get(f"https://api.cmfchile.cl/api-sbifv3/recursos_api/uf/{day:%Y/%m/dias/%d}",
              params={"apikey": settings.cmf_api_key, "formato": "json"})
    r.raise_for_status()
    ufs = r.json().get("UFs") or []
    return parse_number(ufs[0]["Valor"]) if ufs else None


_MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def _sii(c: httpx.Client, day: dt.date) -> float | None:
    r = c.get(f"https://www.sii.cl/valores_y_fechas/uf/uf{day.year}.htm")
    r.raise_for_status()
    return parse_sii(r.text, day)


def parse_sii(page: str, day: dt.date) -> float | None:
    """Tabla anual del SII: cabecera 'Día | Ene | Feb ...' y una fila por día."""
    doc = lhtml.fromstring(page)
    for table in doc.iter("table"):
        rows = table.findall(".//tr")
        if not rows:
            continue
        header = [c.text_content().strip().lower()[:3] for c in rows[0]]
        if not header or not header[0].startswith("d") or "ene" not in header:
            continue
        col = header.index(_MESES[day.month - 1]) if _MESES[day.month - 1] in header else None
        if col is None:
            continue
        for tr in rows[1:]:
            cells = [c.text_content().strip() for c in tr]
            if cells and cells[0].isdigit() and int(cells[0]) == day.day and col < len(cells):
                return parse_number(cells[col])
    return None


PROVIDERS = [("mindicador", _mindicador), ("boostr", _boostr), ("findic", _findic),
             ("cmf", _cmf), ("sii", _sii)]


def fetch_today(day: dt.date | None = None) -> tuple[float, str] | None:
    """Consulta los proveedores en orden y devuelve (valor, proveedor) del primero válido."""
    day = day or _today()
    failures = []
    with httpx.Client(timeout=15, follow_redirects=True,
                      headers={"User-Agent": settings.user_agent, "Accept": "application/json,text/html"}) as c:
        for name, fn in PROVIDERS:
            try:
                v = fn(c, day)
            except Exception as e:  # noqa: BLE001
                failures.append(f"{name}: {type(e).__name__} {e}"[:160])
                continue
            if _ok(v):
                if failures:
                    _log.warning("UF obtenida desde %s tras fallar: %s", name, " | ".join(failures))
                return float(v), name
            if name != "cmf" or settings.cmf_api_key:
                failures.append(f"{name}: sin valor para {day}")
    _log.error("Ninguna API de UF respondió para %s: %s", day, " | ".join(failures))
    return None


def get_uf(conn, day: dt.date | None = None) -> tuple[float, str, dt.date]:
    """UF del día: la guardada en la base, o la consulta y guarda. Último recurso: la más reciente."""
    day = day or _today()
    row = conn.execute("SELECT value, provider FROM uf_values WHERE day = %s", (day,)).fetchone()
    if row:
        return float(row["value"]), row["provider"], day
    got = fetch_today(day)
    if got:
        v, prov = got
        conn.execute(
            "INSERT INTO uf_values (day, value, provider) VALUES (%s, %s, %s) "
            "ON CONFLICT (day) DO UPDATE SET value = EXCLUDED.value, provider = EXCLUDED.provider",
            (day, v, prov))
        return v, prov, day
    row = conn.execute("SELECT day, value FROM uf_values ORDER BY day DESC LIMIT 1").fetchone()
    if row:
        _log.error("Usando la última UF guardada (%s, $%s)", row["day"], row["value"])
        return float(row["value"]), "base (último valor)", row["day"]
    raise RuntimeError("No hay valor de UF disponible (APIs caídas y base vacía)")
