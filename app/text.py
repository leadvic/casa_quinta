"""Utilidades de texto: números en formato chileno, precios, tipo de propiedad, etc."""
from __future__ import annotations

import re

from .comunas import norm


def parse_number(s: str | None) -> float | None:
    """Convierte '12.500', '3.500,50', '41439.89', '1,200.5' o '85 m2' a float."""
    if s is None:
        return None
    s = str(s).strip()
    m = re.search(r"\d[\d.,\s]*", s)
    if not m:
        return None
    t = re.sub(r"\s", "", m.group(0)).rstrip(".,")
    if "." in t and "," in t:
        if t.rfind(",") > t.rfind("."):  # 3.500,50 (es-CL)
            t = t.replace(".", "").replace(",", ".")
        else:  # 3,500.50 (en-US)
            t = t.replace(",", "")
    elif "," in t:
        parts = t.split(",")
        # 3,5  -> decimal ; 1,200,000 -> miles
        t = t.replace(",", ".") if len(parts) == 2 and len(parts[1]) != 3 else t.replace(",", "")
    elif "." in t:
        parts = t.split(".")
        # 12.500 / 150.000.000 -> miles ; 41439.89 / 3.5 -> decimal
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3):
            t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return None


# Rangos razonables para una vivienda en venta.
UF_MIN, UF_MAX = 250, 250_000
CLP_MIN, CLP_MAX = 8_000_000, 12_000_000_000

_NUM = r"(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)"
UF_PRE = re.compile(r"\bU\.?F\.?\s*:?\s*\$?\s*" + _NUM, re.I)   # "UF 3.500"
UF_POST = re.compile(_NUM + r"\s*U\.?F\.?\b", re.I)              # "3.500 UF"
CLP_RE = re.compile(r"(?:\$|CLP\s*\$?)\s*(\d{1,3}(?:\.\d{3}){2,}|\d{7,})", re.I)
# Montos que NO son el precio de venta.
NOT_PRICE_CTX = re.compile(
    r"(gasto|g\.?\s?c\.?|contribuc|arriendo|mensual|al mes|/mes|reserva|pie\b|dividendo|cuota|comisi|"
    r"avaluo|aval[uú]o|tasaci|garant)", re.I)


def find_prices(text: str) -> list[tuple[str, float]]:
    """Precios (moneda, valor) en orden de aparición, filtrando gastos comunes y similares."""
    out: list[tuple[str, float]] = []
    spans: list[tuple[int, str, float]] = []
    taken: list[tuple[int, int]] = []
    for rx in (UF_PRE, UF_POST):
        for m in rx.finditer(text):
            v = parse_number(m.group(1))
            if not v or not (UF_MIN <= v <= UF_MAX):
                continue
            if any(a < m.end() and m.start() < b for a, b in taken):
                continue
            taken.append(m.span())
            spans.append((m.start(), "UF", v))
    for m in CLP_RE.finditer(text):
        v = parse_number(m.group(1))
        if v and CLP_MIN <= v <= CLP_MAX:
            spans.append((m.start(), "CLP", v))
    for start, cur, v in sorted(spans):
        # Solo cuenta el tramo inmediatamente anterior (hasta un separador): "Gastos comunes $X · Precio UF Y"
        ctx = re.split(r"[·|;\n•]|\.\s|,\s|\)\s", text[max(0, start - 40):start])[-1]
        if NOT_PRICE_CTX.search(ctx):
            continue
        out.append((cur, v))
    return out


def pick_price(prices: list[tuple[str, float]]) -> tuple[str, float] | None:
    """Primer precio; si hay UF entre los primeros 3 se prefiere (moneda original habitual)."""
    if not prices:
        return None
    for cur, v in prices[:3]:
        if cur == "UF":
            return cur, v
    return prices[0]


# ---- Tipo de propiedad y operación -------------------------------------------------

_DEPTO = re.compile(r"\b(departamento|departamentos|depto|deptos|dpto|dptos|apartamento|apartamentos|"
                    r"duplex|penthouse|pent house|loft|studio|estudio|monoambiente)\b")
_CASA = re.compile(r"\b(casa|casas|chalet|cabana|cabanas|townhouse|town house)\b")
_OTRO = re.compile(r"\b(terreno|terrenos|sitio|sitios|parcela|parcelas|lote|lotes|oficina|oficinas|local|"
                   r"locales|bodega|bodegas|galpon|estacionamiento|estacionamientos|industrial|agricola|"
                   r"fundo|hotel|motel|derecho de llaves|comercial|hectareas|ha\b)")


def classify_type(*texts: str) -> str | None:
    """'casa', 'departamento', 'otro' o None según el primer texto concluyente."""
    for t in texts:
        n = norm(t or "")
        if not n:
            continue
        d, c, o = _DEPTO.search(n), _CASA.search(n), _OTRO.search(n)
        hits = sorted([(m.start(), k) for m, k in ((d, "departamento"), (c, "casa"), (o, "otro")) if m])
        if not hits:
            continue
        first = hits[0][1]
        if first == "casa" and o and re.search(r"casa comercial|casa oficina", n):
            return "otro"
        return first
    return None


_RENT = re.compile(r"\b(arriendo|arriendos|arrienda|arrendar|alquiler|alquila|arriendo diario|temporada|"
                   r"por dia|por noche|rent|rental)\b")
_SALE = re.compile(r"\b(venta|vende|vendo|se vende|en venta|sale)\b")
_SOLD = re.compile(r"\b(vendid[oa]|arrendad[oa]|no disponible|reservad[oa]|sold)\b")


def is_rent_only(*texts: str) -> bool:
    for t in texts:
        n = norm(t or "")
        if not n:
            continue
        r, s = _RENT.search(n), _SALE.search(n)
        if r and not s:
            return True
        if s:
            return False
    return False


def is_sold(text: str) -> bool:
    return bool(_SOLD.search(norm(text or "")))


_BED = re.compile(r"(\d{1,2})\s*(?:dormitorios?|dorms?\b\.?|habitaciones|habitacion|hab\b\.?|recamaras|"
                  r"piezas|bedrooms?|d\b)", re.I)
_BATH = re.compile(r"(\d{1,2})\s*(?:banos?|bathrooms?|b\b)", re.I)
_M2_BUILT = re.compile(r"(\d[\d.,]*)\s*(?:m2|mt2|mts2|mts|m)\s*(?:utiles?|construid[oa]s?|const\.?|edificad[oa]s?|"
                       r"interiores?|habitables?)", re.I)
_M2_TOTAL = re.compile(r"(\d[\d.,]*)\s*(?:m2|mt2|mts2|mts|m)\s*(?:totales?|terreno|de terreno|sup\.? total)", re.I)
_M2_ANY = re.compile(r"(\d[\d.,]*)\s*(?:m2|mt2|mts2)\b", re.I)
_UTIL_LBL = re.compile(r"(?:superficie\s+)?(?:util|utiles|construida|construidos|edificada)\s*:?\s*(\d[\d.,]*)", re.I)
_TOTAL_LBL = re.compile(r"(?:superficie\s+)?(?:total|terreno)\s*:?\s*(\d[\d.,]*)", re.I)
_BED_LBL = re.compile(r"(?:dormitorios?|habitaciones|dorm\.?)\s*:?\s*(\d{1,2})\b", re.I)
_BATH_LBL = re.compile(r"(?:banos?)\s*:?\s*(\d{1,2})\b", re.I)


def _first_int(rx: re.Pattern, text: str, lo: int, hi: int) -> int | None:
    for m in rx.finditer(text):
        try:
            v = int(m.group(1))
        except ValueError:
            continue
        if lo <= v <= hi:
            return v
    return None


def _first_area(rx: re.Pattern, text: str) -> float | None:
    for m in rx.finditer(text):
        v = parse_number(m.group(1))
        if v and 12 <= v <= 200_000:
            return v
    return None


def specs(text: str) -> dict:
    """Dormitorios, baños y superficies desde texto libre (normalizado sin tildes)."""
    n = norm(text).replace(" m 2", " m2").replace(" mt 2", " mt2")
    # norm() elimina puntos y comas, así que las superficies se leen del texto original.
    raw = re.sub(r"m²|mts²|mt²", "m2", text or "", flags=re.I)
    beds = _first_int(_BED, n, 0, 30)
    if beds is None:
        beds = _first_int(_BED_LBL, n, 0, 30)
    baths = _first_int(_BATH, n, 1, 20)
    if baths is None:
        baths = _first_int(_BATH_LBL, n, 1, 20)
    raw_ascii = _ascii_keep_numbers(raw)
    built = _first_area(_M2_BUILT, raw_ascii) or _first_area(_UTIL_LBL, raw_ascii)
    total = _first_area(_M2_TOTAL, raw_ascii) or _first_area(_TOTAL_LBL, raw_ascii)
    if built is None and total is None:
        built = _first_area(_M2_ANY, raw_ascii)
    return {"bedrooms": beds, "bathrooms": baths, "m2_built": built, "m2_total": total}


def _ascii_keep_numbers(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower()
    return re.sub(r"\s+", " ", s)


def clean(s: str | None, limit: int = 0) -> str | None:
    if not s:
        return None
    s = re.sub(r"\s+", " ", str(s)).strip()
    if limit and len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0] + "…"
    return s or None
