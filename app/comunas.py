"""Comunas de la Región de Valparaíso: nombres, provincias, alias de localidades,
centroides aproximados y detección de comuna en texto libre."""
from __future__ import annotations

import math
import re
import unicodedata

# (nombre oficial, provincia, slug, (lat, lng) aproximado)
COMUNAS: list[tuple[str, str, str, tuple[float, float]]] = [
    ("Valparaíso", "Valparaíso", "valparaiso", (-33.047, -71.612)),
    ("Viña del Mar", "Valparaíso", "vina-del-mar", (-33.024, -71.552)),
    ("Concón", "Valparaíso", "concon", (-32.923, -71.519)),
    ("Quintero", "Valparaíso", "quintero", (-32.780, -71.530)),
    ("Puchuncaví", "Valparaíso", "puchuncavi", (-32.700, -71.420)),
    ("Casablanca", "Valparaíso", "casablanca", (-33.320, -71.410)),
    ("Juan Fernández", "Valparaíso", "juan-fernandez", (-33.640, -78.830)),
    ("Quilpué", "Marga Marga", "quilpue", (-33.047, -71.442)),
    ("Villa Alemana", "Marga Marga", "villa-alemana", (-33.044, -71.373)),
    ("Limache", "Marga Marga", "limache", (-33.000, -71.270)),
    ("Olmué", "Marga Marga", "olmue", (-33.000, -71.190)),
    ("Quillota", "Quillota", "quillota", (-32.880, -71.250)),
    ("La Calera", "Quillota", "la-calera", (-32.790, -71.190)),
    ("La Cruz", "Quillota", "la-cruz", (-32.830, -71.230)),
    ("Hijuelas", "Quillota", "hijuelas", (-32.800, -71.140)),
    ("Nogales", "Quillota", "nogales", (-32.720, -71.200)),
    ("San Antonio", "San Antonio", "san-antonio", (-33.590, -71.610)),
    ("Cartagena", "San Antonio", "cartagena", (-33.550, -71.600)),
    ("El Tabo", "San Antonio", "el-tabo", (-33.460, -71.660)),
    ("El Quisco", "San Antonio", "el-quisco", (-33.400, -71.690)),
    ("Algarrobo", "San Antonio", "algarrobo", (-33.360, -71.670)),
    ("Santo Domingo", "San Antonio", "santo-domingo", (-33.630, -71.630)),
    ("La Ligua", "Petorca", "la-ligua", (-32.450, -71.230)),
    ("Cabildo", "Petorca", "cabildo", (-32.430, -71.070)),
    ("Papudo", "Petorca", "papudo", (-32.510, -71.450)),
    ("Zapallar", "Petorca", "zapallar", (-32.550, -71.460)),
    ("Petorca", "Petorca", "petorca", (-32.250, -70.930)),
    ("San Felipe", "San Felipe de Aconcagua", "san-felipe", (-32.750, -70.720)),
    ("Putaendo", "San Felipe de Aconcagua", "putaendo", (-32.630, -70.720)),
    ("Santa María", "San Felipe de Aconcagua", "santa-maria", (-32.750, -70.660)),
    ("Panquehue", "San Felipe de Aconcagua", "panquehue", (-32.800, -70.840)),
    ("Llay-Llay", "San Felipe de Aconcagua", "llay-llay", (-32.840, -70.960)),
    ("Catemu", "San Felipe de Aconcagua", "catemu", (-32.780, -70.960)),
    ("Los Andes", "Los Andes", "los-andes", (-32.830, -70.600)),
    ("Calle Larga", "Los Andes", "calle-larga", (-32.860, -70.630)),
    ("Rinconada", "Los Andes", "rinconada", (-32.830, -70.700)),
    ("San Esteban", "Los Andes", "san-esteban", (-32.800, -70.580)),
    ("Isla de Pascua", "Isla de Pascua", "isla-de-pascua", (-27.120, -109.350)),
]

NAMES = [c[0] for c in COMUNAS]
BY_NAME = {c[0]: c for c in COMUNAS}
SLUG = {c[0]: c[2] for c in COMUNAS}
PROVINCIA = {c[0]: c[1] for c in COMUNAS}

# Localidades, sectores y variantes de escritura -> comuna oficial.
ALIASES: dict[str, str] = {
    # Viña del Mar
    "vina": "Viña del Mar", "vina del mar": "Viña del Mar", "renaca": "Viña del Mar",
    "renaca alto": "Viña del Mar", "recreo": "Viña del Mar", "jardin del mar": "Viña del Mar",
    "gomez carreno": "Viña del Mar", "miraflores": "Viña del Mar", "chorrillos": "Viña del Mar",
    "santa ines": "Viña del Mar", "forestal": "Viña del Mar", "achupallas": "Viña del Mar",
    "agua santa": "Viña del Mar", "santa julia": "Viña del Mar", "nueva aurora": "Viña del Mar",
    "lomas de renaca": "Viña del Mar", "coraceros": "Viña del Mar", "sausalito": "Viña del Mar",
    "el salto": "Viña del Mar", "glorias navales": "Viña del Mar", "vina oriente": "Viña del Mar",
    # Valparaíso
    "curauma": "Valparaíso", "placilla": "Valparaíso", "placilla de penuelas": "Valparaíso",
    "laguna verde": "Valparaíso", "playa ancha": "Valparaíso", "cerro alegre": "Valparaíso",
    "cerro concepcion": "Valparaíso", "cerro baron": "Valparaíso", "rodelillo": "Valparaíso",
    "cerro placeres": "Valparaíso", "los placeres": "Valparaíso", "cerro esperanza": "Valparaíso",
    "valparaiso centro": "Valparaíso", "lago penuelas": "Valparaíso",
    # Concón
    "con con": "Concón", "concon": "Concón", "bosques de montemar": "Concón",
    "lomas de montemar": "Concón", "costa de montemar": "Concón", "montemar": "Concón",
    "higuerillas": "Concón", "costa brava": "Concón",
    # Marga Marga
    "penablanca": "Villa Alemana", "pena blanca": "Villa Alemana",
    "el belloto": "Quilpué", "belloto": "Quilpué", "los pinos quilpue": "Quilpué",
    "paso hondo": "Quilpué", "valencia quilpue": "Quilpué", "colliguay": "Quilpué",
    "limache viejo": "Limache", "san francisco de limache": "Limache", "lliu lliu": "Limache",
    "el granizo": "Olmué", "quebrada alvarado": "Olmué",
    # Puchuncaví / Quintero
    "maitencillo": "Puchuncaví", "horcon": "Puchuncaví", "ventanas": "Puchuncaví",
    "la laguna": "Puchuncaví", "marbella": "Puchuncaví", "campiche": "Puchuncaví",
    "la chocota": "Puchuncaví", "pucalan": "Puchuncaví",
    "mantagua": "Quintero", "loncura": "Quintero", "ritoque": "Quintero",
    "valle alegre": "Quintero", "santa julia de quintero": "Quintero",
    # Casablanca
    "quintay": "Casablanca", "tunquen": "Casablanca", "lo vasquez": "Casablanca",
    "las dichas": "Casablanca", "lagunillas": "Casablanca",
    # Litoral central
    "las cruces": "El Tabo", "san carlos el tabo": "El Tabo", "chepica el tabo": "El Tabo",
    "isla negra": "El Quisco", "punta de tralca": "El Quisco", "el totoral": "El Quisco",
    "mirasol": "Algarrobo", "san alfonso del mar": "Algarrobo", "el canelo": "Algarrobo",
    "canelillo": "Algarrobo", "punta de lobos": "Algarrobo",
    "rocas de santo domingo": "Santo Domingo", "rocas": "Santo Domingo",
    "llolleo": "San Antonio", "barrancas": "San Antonio", "lo gallardo": "San Antonio",
    "tejas verdes": "San Antonio", "leyda": "San Antonio",
    # Petorca
    "cachagua": "Zapallar", "costa cachagua": "Zapallar", "laguna de zapallar": "Zapallar",
    "catapilco": "Zapallar", "pullally": "Papudo", "punta puyai": "Papudo",
    # Quillota
    "artificio": "La Calera", "calera": "La Calera", "ocoa": "Hijuelas",
    "el melon": "Nogales", "san pedro de quillota": "Quillota", "boco": "Quillota",
    "pocochay": "La Cruz",
    # Aconcagua
    "llaillay": "Llay-Llay", "llay llay": "Llay-Llay",
    "rapa nui": "Isla de Pascua", "hanga roa": "Isla de Pascua",
    "robinson crusoe": "Juan Fernández",
}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


# Diccionario término normalizado -> comuna. Términos largos primero para que
# "vina del mar" gane a "vina" y "rocas de santo domingo" a "rocas".
_TERMS: dict[str, str] = {norm(n): n for n in NAMES}
for k, v in ALIASES.items():
    _TERMS[norm(k)] = v
_ORDERED = sorted(_TERMS, key=len, reverse=True)
# Términos ambiguos solo cuentan si vienen de un campo estructurado o de la URL.
_WEAK = {"rocas", "vina", "calera", "belloto", "forestal", "la laguna", "valparaiso", "montemar",
         "renaca", "recreo", "boco", "ocoa"}
_RE = re.compile(r"\b(" + "|".join(re.escape(t) for t in _ORDERED) + r")\b")

# Palabras que delatan que la comuna aparece fuera de la región (Santiago, etc.)
OUTSIDE = re.compile(
    r"\b(santiago|providencia|las condes|vitacura|lo barnechea|nunoa|la reina|penalolen|maipu|"
    r"la florida|puente alto|san bernardo|rancagua|talca|la serena|coquimbo|concepcion|temuco|"
    r"chillan|puerto montt|valdivia|antofagasta|iquique|pucon|machali|colina|chicureo|"
    r"huechuraba|recoleta|estacion central|san miguel|quilicura|pudahuel|ovalle|curico|"
    r"region metropolitana|rm)\b"
)


def find(text: str, strict: bool = False) -> str | None:
    """Primera comuna de la región mencionada en `text`.

    strict=True ignora términos ambiguos (se usa para descripciones largas)."""
    t = _REGION.sub(" ", norm(text))
    if not t.strip():
        return None
    for m in _RE.finditer(t):
        term = m.group(1)
        if strict and term in _WEAK:
            continue
        return _TERMS[term]
    return None


_REGION = re.compile(r"\b(region de valparaiso|region del valparaiso|v region|quinta region|"
                     r"provincia de valparaiso|provincia de san antonio|provincia de quillota|"
                     r"provincia de los andes|provincia de san felipe|provincia de petorca)\b")


def find_all(text: str) -> list[str]:
    t = _REGION.sub(" ", norm(text))
    out: list[str] = []
    for m in _RE.finditer(t):
        c = _TERMS[m.group(1)]
        if c not in out:
            out.append(c)
    return out


def mentions_outside(text: str) -> bool:
    return bool(OUTSIDE.search(norm(text)))


def in_region(lat: float | None, lng: float | None) -> bool:
    if lat is None or lng is None:
        return False
    if -33.98 <= lat <= -32.0 and -71.95 <= lng <= -70.0:
        return True
    if abs(lat + 27.12) < 0.3 and abs(lng + 109.35) < 0.4:  # Isla de Pascua
        return True
    if abs(lat + 33.64) < 0.5 and abs(lng + 79.0) < 1.2:  # Juan Fernández
        return True
    return False


def haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    d = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(d))


def nearest(lat: float, lng: float, max_km: float = 12.0) -> str | None:
    best, dist = None, 1e9
    for name, _, _, c in COMUNAS:
        d = haversine_km((lat, lng), c)
        if d < dist:
            best, dist = name, d
    return best if dist <= max_km else None
