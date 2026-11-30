"""Definición de fuentes (config/sources.yaml) y presets por plataforma."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from urllib.parse import quote_plus, urlsplit

import yaml

from .comunas import COMUNAS

# Detecta URLs de ficha individual en la mayoría de los sitios chilenos.
AUTO_DETAIL = (
    r"(?:/(?:propiedad|propiedades|property|properties|inmueble|inmuebles|ficha|fichas|detalle|aviso|avisos|"
    r"ver-publicacion|publicacion|expose|exposes|listing|listings|anuncio|prop|casa|casas|departamento|"
    r"departamentos|venta)/[^?#]*?\d{3,}[^/?#]*/?(?:[?#]|$))"
    r"|(?:/(?:propiedad|property|ficha|inmueble|detalle|propiedades|properties)/[a-z0-9%]+(?:-[a-z0-9%]+){2,}/?(?:[?#]|$))"
    r"|(?:(?:propiedad|property|ficha|detalle|aviso|inmueble|prop)[a-z_]*\.(?:php|asp|aspx|html?)\?[^#]*"
    r"(?:id|idpro|cod|codigo|prop)[a-z_]*=\w+)"
    r"|(?:MLC-?\d{6,})"
)
# Páginas que nunca son fichas aunque calcen con lo anterior.
NOT_DETAIL = (
    r"/(?:page|pagina|zona|categoria|category|operacion|ciudad|comuna|tipo|status|tag|buscar|busqueda|search|"
    r"author|feed|wp-json|wp-content|wp-admin|login|contacto|contact|nosotros|quienes|blog|noticias|"
    r"tasacion|publicar|favoritos|corredora|corredores|agente|agentes|agent|agency|tienda)(?:/|$)"
    r"|\.(?:jpe?g|png|gif|webp|pdf|docx?|xlsx?|zip|mp4)(?:\?|$)|^mailto:|^tel:|whatsapp|wa\.me|facebook\.com|"
    r"instagram\.com|twitter\.com|linkedin\.com|youtube\.com|arriendo-diario|/arriendo(?:/|$)"
)
# Enlaces que probablemente llevan a más listados (para la exploración en anchura).
LIST_HINT = (
    r"venta|vende|propiedades|propiedad(?:es)?/?$|buscar|busqueda|search|listado|listing|catalogo|zona|"
    r"operacion|/page/\d+|pagina|ciudad|comuna|categoria|status|casas|departamentos|inmuebles|properties|"
    r"[?&](?:p|page|pag|pagina|paged|offset|desde|start|pg)=\d+|/\d{1,3}/?$|_Desde_|Todos_los_tipos"
)


@dataclass
class Source:
    id: str
    name: str
    preset: str = "generic"
    base: str = ""
    enabled: bool = True
    start: list[str] = field(default_factory=list)
    templates: list[str] = field(default_factory=list)
    tipo_map: dict[str, str] = field(default_factory=lambda: {"casa": "casa", "departamento": "departamento"})
    comuna_slugs: dict[str, str] = field(default_factory=dict)
    paginate: dict | None = None
    detail: str = ""
    sitemap: bool = True
    wp_api: bool = False
    bfs: bool = True
    max_depth: int = 3
    directory: str = ""
    directory_link: str = ""
    extra_starts: list[str] = field(default_factory=list)
    render: bool = False
    host_only: bool = True
    respect_robots: bool = True
    insecure: bool = False
    max_pages: int | None = None
    max_details: int | None = None
    notes: str = ""

    def detail_re(self) -> re.Pattern:
        return re.compile(self.detail or AUTO_DETAIL, re.I)

    def host(self) -> str:
        return urlsplit(self.base).netloc

    def to_dict(self) -> dict:
        return asdict(self)


PRESETS: dict[str, dict] = {
    "generic": {},
    "wordpress": {"wp_api": True},
    "spa": {"render": True, "sitemap": True},
    # Sitios hechos por Top Propiedades ("Desarrolla Top Propiedades")
    "tp_site": {"start": ["{base}", "{base}/operacion/venta"], "detail": r"/propiedad/\d{4,}-[^/?#]+",
                "sitemap": False, "paginate": {"style": "path", "fmt": "/{n}", "start": 2, "on": "{base}"}},
    # Portal Top Propiedades: directorio de corredoras de la región -> perfil de cada una.
    "toppropiedades": {"directory": "https://www.toppropiedades.cl/corredores/valparaiso",
                       "directory_link": r"toppropiedades\.cl/corredora/\d+/?$",
                       "detail": r"toppropiedades\.cl/propiedad/\d{4,}/?$", "sitemap": False, "max_depth": 1},
    "portalinmobiliario": {
        "templates": ["https://www.portalinmobiliario.com/venta/{tipo}/{comuna}-valparaiso"],
        "paginate": {"style": "desde", "step": 48, "max": 42},
        "detail": r"(?:portalinmobiliario\.com|mercadolibre\.cl)/MLC-?\d{6,}",
        "host_only": False, "sitemap": False, "bfs": False},
    "chilepropiedades": {
        "templates": ["https://chilepropiedades.cl/propiedades/venta/{tipo}/{comuna}/0"],
        "paginate": {"style": "lastnum", "max": 60},
        "detail": r"chilepropiedades\.cl/ver-publicacion/venta/", "sitemap": False, "bfs": False},
    "yapo": {
        "templates": ["https://www.yapo.cl/bienes-raices-venta-de-propiedades-{tipo}/valparaiso-{comuna}"],
        "tipo_map": {"casa": "casas", "departamento": "apartamentos"},
        "paginate": {"style": "suffix", "fmt": ".{n}", "start": 2, "max": 40},
        "detail": r"yapo\.cl/[^?#]*?(?:\d{7,}|[0-9a-f]{8}-[0-9a-f]{4}-)", "sitemap": False, "bfs": False},
    "economicos": {
        "templates": ["https://www.economicos.cl/search/propiedades/{comuna}/0"],
        "paginate": {"style": "lastnum", "max": 40}, "sitemap": False, "bfs": False},
    "asp": {"start": ["{base}", "{base}/listing.asp?tipoOperacion=VE"],
            "detail": r"property\.asp\?idPro=\d+", "sitemap": False},
    "wasi": {"detail": r"/[a-z0-9%-]+-\d{5,}/?$|/[a-z0-9%-]+/\d{5,}/?$"},
    "kiteprop": {"start": ["{base}", "{base}/site/properties"],
                 "detail": r"/(?:site/)?propert(?:y|ies)/[^?#]*\d{3,}|/propiedad/[^?#]*\d{3,}"},
    "convecta": {},
}


def _expand(s: str, base: str) -> str:
    return s.replace("{base}", base.rstrip("/"))


def load(path: str) -> list[Source]:
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    out: list[Source] = []
    seen: set[str] = set()
    for item in raw.get("sources", []):
        preset = item.get("preset", "generic")
        if preset not in PRESETS:
            raise ValueError(f"preset desconocido '{preset}' en {item.get('name')}")
        cfg = {**PRESETS[preset], **{k: v for k, v in item.items() if v is not None}}
        cfg["preset"] = preset
        base = cfg.get("base", "")
        cfg["start"] = [_expand(s, base) for s in (cfg.get("start") or ([base] if base else []))]
        cfg["start"] += [_expand(s, base) for s in cfg.pop("extra_starts", []) or []]
        if cfg.get("paginate") and "on" in cfg["paginate"]:
            cfg["paginate"] = {**cfg["paginate"], "on": _expand(cfg["paginate"]["on"], base)}
        sid = cfg.get("id") or slugify(cfg["name"])
        if sid in seen:
            raise ValueError(f"id de fuente duplicado: {sid}")
        seen.add(sid)
        cfg["id"] = sid
        known = set(Source.__dataclass_fields__)
        unknown = set(cfg) - known
        if unknown:
            raise ValueError(f"campos desconocidos {sorted(unknown)} en fuente {sid}")
        out.append(Source(**cfg))
    return out


def slugify(s: str) -> str:
    from .comunas import norm
    return norm(s).replace(" ", "-")[:60]


def template_urls(src: Source) -> list[str]:
    urls = []
    for tpl in src.templates:
        for tipo, tipo_slug in src.tipo_map.items():
            if "{comuna" in tpl:
                for name, _, slug, _ in COMUNAS:
                    slug = src.comuna_slugs.get(name, slug)
                    if not slug:
                        continue
                    urls.append(tpl.replace("{tipo}", tipo_slug).replace("{comuna}", slug)
                                .replace("{comuna_q}", quote_plus(name)))
            else:
                urls.append(tpl.replace("{tipo}", tipo_slug))
    return list(dict.fromkeys(urls))
