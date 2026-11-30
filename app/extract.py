"""Extracción genérica de un aviso inmobiliario desde su HTML.

Combina, en orden de confianza: JSON-LD (schema.org), metadatos OpenGraph/geo,
bloques con clases típicas (precio, características, dirección, galería) y
expresiones regulares sobre el texto. Funciona sin conocer la plantilla del sitio;
los presets solo ajustan cómo se descubren las URLs."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

from lxml import etree
from lxml import html as lhtml

from . import comunas
from .text import (classify_type, clean, find_prices, is_rent_only, is_sold, parse_number, pick_price,
                   specs)


@dataclass
class Result:
    kind: str  # "detail" | "listing" | "reject"
    data: dict = field(default_factory=dict)
    reason: str = ""
    links: list[str] = field(default_factory=list)


_SKIP_TAGS = ("script", "style", "noscript", "template", "svg", "iframe")
_CHROME = re.compile(r"(^|[\s_-])(footer|header|navbar|nav|menu|sidebar|aside|breadcrumb-?less|related|similar|"
                     r"similares|relacionad|recomendad|otras-propiedades|cookie|modal|popup|"
                     r"newsletter|widget-area)([\s_-]|$)", re.I)
_PRICE_CLS = re.compile(r"price|precio|valor|money|amount|monto|costo", re.I)
_SPEC_CLS = re.compile(r"caracter|feature|spec|detalle|detail|ficha|amenit|attribute|atribut|info|resumen|"
                       r"summary|datos|icons|meta", re.I)
_ADDR_CLS = re.compile(r"address|direcci|ubicaci|location|localidad|comuna|sector|zona|barrio|city|ciudad", re.I)
_GALLERY_CLS = re.compile(r"galer|gallery|slider|carousel|swiper|slick|fotos|photos|images|lightbox|fancybox|"
                          r"owl|splide|glide|media", re.I)
_BAD_IMG = re.compile(r"logo|icon|sprite|avatar|banner|placeholder|whatsapp|facebook|instagram|twitter|youtube|"
                      r"marker|pin\.|flag|bandera|loading|spinner|blank|pixel|qr|corredor|agent|perfil|"
                      r"profile|favicon|badge|sello|captcha|maps\.googleapis|gstatic|/emoji", re.I)
_IMG_EXT = re.compile(r"\.(jpe?g|png|webp|avif)(\?|#|$)|/(images?|imagenes|fotos?|photos?|uploads?|media)/", re.I)

_COORD_PATTERNS = [
    re.compile(r"[?&](?:q|ll|center|query|daddr|destination|sll)=(-?\d{1,3}\.\d{3,})\s*(?:,|%2C)\s*"
               r"(-?\d{1,3}\.\d{3,})"),
    re.compile(r"@(-?\d{1,3}\.\d{3,}),(-?\d{1,3}\.\d{3,}),\d"),
    re.compile(r"LatLng\(\s*['\"]?(-?\d{1,3}\.\d{3,})['\"]?\s*,\s*['\"]?(-?\d{1,3}\.\d{3,})"),
    re.compile(r"(?:setView|marker|circle|flyTo|panTo)\(\s*\[\s*(-?\d{1,3}\.\d{3,})\s*,\s*(-?\d{1,3}\.\d{3,})"),
    re.compile(r"\[\s*(-(?:2[67]|3[234])\.\d{4,})\s*,\s*(-(?:7[01]|78|79|109)\.\d{4,})\s*\]"),
    re.compile(r"[\"']?(?:lat|latitude|latitud)[\"']?\s*[:=]\s*[\"']?(-?\d{1,3}\.\d{3,})[\"']?\s*[,;]\s*"
               r"[\"']?(?:lng|lon|long|longitude|longitud)[\"']?\s*[:=]\s*[\"']?(-?\d{1,3}\.\d{3,})", re.I),
    re.compile(r"data-lat(?:itude)?=[\"'](-?\d{1,3}\.\d{3,})[\"'][^>]*?data-(?:lng|lon|long|longitude)="
               r"[\"'](-?\d{1,3}\.\d{3,})", re.I),
]
_LAT_SOLO = re.compile(r"[\"']?(?:lat|latitude|latitud)[\"']?\s*[:=]\s*[\"']?(-?\d{1,3}\.\d{3,})", re.I)
_LNG_SOLO = re.compile(r"[\"']?(?:lng|lon|long|longitude|longitud)[\"']?\s*[:=]\s*[\"']?(-?\d{1,3}\.\d{3,})", re.I)

_TP_ID = re.compile(r"/propiedad/(\d{4,})(?:-|/|$|\?)")
_MLC_ID = re.compile(r"MLC-?(\d{6,})", re.I)


# ---------------------------------------------------------------------------------
def _jsonld(doc) -> list[dict]:
    out: list[dict] = []

    def walk(x):
        if isinstance(x, list):
            for i in x:
                walk(i)
        elif isinstance(x, dict):
            out.append(x)
            for k in ("@graph", "mainEntity", "itemOffered", "about"):
                if k in x:
                    walk(x[k])

    for s in doc.xpath('//script[@type="application/ld+json"]'):
        raw = (s.text or "").strip()
        if not raw:
            continue
        try:
            walk(json.loads(raw))
        except json.JSONDecodeError:
            try:  # JSON con comas finales u otros detalles
                walk(json.loads(re.sub(r",\s*([}\]])", r"\1", raw)))
            except json.JSONDecodeError:
                continue
    return out


def _types(d: dict) -> set[str]:
    t = d.get("@type", [])
    return {str(x).lower() for x in (t if isinstance(t, list) else [t])}


_LISTING_TYPES = {"product", "offer", "realestatelisting", "singlefamilyresidence", "house", "apartment",
                  "residence", "accommodation", "place", "apartmentcomplex", "individualproduct",
                  "realestate", "landmarksorhistoricalbuildings"}


def _first(v):
    if isinstance(v, list):
        return v[0] if v else None
    return v


def _img_urls(v) -> list[str]:
    out = []
    for i in (v if isinstance(v, list) else [v]):
        if isinstance(i, str):
            out.append(i)
        elif isinstance(i, dict):
            u = i.get("url") or i.get("contentUrl")
            if isinstance(u, str):
                out.append(u)
    return out


def _from_jsonld(items: list[dict]) -> dict:
    data: dict = {"images": [], "breadcrumbs": []}
    for d in items:
        types = _types(d)
        if "breadcrumblist" in types:
            for el in d.get("itemListElement") or []:
                if isinstance(el, dict):
                    item = el.get("item")
                    name = el.get("name") or (item.get("name") if isinstance(item, dict) else None)
                    if name:
                        data["breadcrumbs"].append(str(name))
            continue
        if not types & _LISTING_TYPES:
            continue
        data.setdefault("title", d.get("name"))
        data.setdefault("description", d.get("description"))
        data.setdefault("ld_type", " ".join(sorted(types)))
        data["images"] += _img_urls(d.get("image") or d.get("photo") or [])
        offers = d.get("offers")
        for off in (offers if isinstance(offers, list) else [offers] if offers else []):
            if not isinstance(off, dict):
                continue
            price = off.get("price") or off.get("lowPrice")
            ps = off.get("priceSpecification")
            if price is None and isinstance(ps, dict):
                price = ps.get("price")
            cur = str(off.get("priceCurrency") or "").upper()
            v = parse_number(str(price)) if price is not None else None
            if v and "price" not in data:
                data["price"] = ("UF" if cur in ("CLF", "UF") else "CLP" if cur in ("CLP", "") else cur, v)
            seller = off.get("seller") or off.get("offeredBy")
            if isinstance(seller, dict) and seller.get("name"):
                data.setdefault("broker", seller["name"])
        geo = d.get("geo")
        if isinstance(geo, dict):
            lat, lng = parse_float(geo.get("latitude")), parse_float(geo.get("longitude"))
            if lat is not None and lng is not None:
                data.setdefault("coords", (lat, lng))
        addr = d.get("address")
        if isinstance(addr, dict):
            parts = [addr.get(k) for k in ("streetAddress", "addressLocality", "addressRegion")]
            data.setdefault("address", ", ".join(str(p) for p in parts if p))
            if addr.get("addressLocality"):
                data.setdefault("locality", str(addr["addressLocality"]))
        elif isinstance(addr, str):
            data.setdefault("address", addr)
        for k_out, keys in (("bedrooms", ("numberOfBedrooms", "numberOfRooms")),
                            ("bathrooms", ("numberOfBathroomsTotal", "numberOfFullBathrooms",
                                           "numberOfBathrooms"))):
            for k in keys:
                v = _first(d.get(k))
                if isinstance(v, dict):
                    v = v.get("value")
                n = parse_number(str(v)) if v is not None else None
                if n is not None and k_out not in data:
                    data[k_out] = int(n)
        fs = d.get("floorSize")
        if isinstance(fs, dict):
            v = parse_number(str(fs.get("value")))
            if v:
                data.setdefault("m2_built", v)
    return data


def parse_float(v) -> float | None:
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _meta(doc, *names) -> list[str]:
    out = []
    for n in names:
        out += doc.xpath(f'//meta[@property="{n}" or @name="{n}" or @itemprop="{n}"]/@content')
    return [o.strip() for o in out if o and o.strip()]


def _cls(el) -> str:
    return f"{el.get('class', '')} {el.get('id', '')}"


def _text(el) -> str:
    """Texto visible con espacios entre elementos (text_content() pega 'Santiago' y 'UF')."""
    try:
        return re.sub(r"\s+", " ", " ".join(el.itertext())).strip()
    except ValueError:
        return ""


def _main_tree(doc):
    """Copia del documento sin scripts, cabecera, pie, menús ni bloques de 'propiedades similares'."""
    body = doc.find("body")
    root = body if body is not None else doc
    tree = lhtml.fromstring(lhtml.tostring(root))
    for el in list(tree.iter(*_SKIP_TAGS, "header", "footer", "nav", "aside", "form")):
        if el.getparent() is not None:
            el.drop_tree()
    for el in list(tree.iter()):
        if not isinstance(el.tag, str):
            continue
        if el.getparent() is not None and _CHROME.search(_cls(el)) and len(_text(el)) < 20000:
            # No borrar contenedores gigantes (a veces <div class="main-header-wrapper"> envuelve todo).
            if len(list(el.iter())) < 1500:
                el.drop_tree()
    return tree


def _coords(doc, raw_html: str, ld: dict, meta_lat: list[str], meta_lng: list[str]) -> tuple[float, float] | None:
    cands: list[tuple[float, float]] = []
    if ld.get("coords"):
        cands.append(ld["coords"])
    if meta_lat and meta_lng:
        a, b = parse_float(meta_lat[0]), parse_float(meta_lng[0])
        if a is not None and b is not None:
            cands.append((a, b))
    for gp in _meta(doc, "geo.position", "ICBM"):
        parts = re.split(r"[;,]\s*", gp)
        if len(parts) == 2:
            a, b = parse_float(parts[0]), parse_float(parts[1])
            if a is not None and b is not None:
                cands.append((a, b))
    # Atributos src/href de iframes y enlaces a mapas
    for u in doc.xpath('//iframe/@src | //iframe/@data-src | //a[contains(@href,"maps")]/@href | '
                       '//img[contains(@src,"staticmap")]/@src'):
        for rx in _COORD_PATTERNS[:2]:
            m = rx.search(u)
            if m:
                cands.append((float(m.group(1)), float(m.group(2))))
    for rx in _COORD_PATTERNS:
        for m in rx.finditer(raw_html):
            cands.append((float(m.group(1)), float(m.group(2))))
            break
    m1 = _LAT_SOLO.search(raw_html)
    if m1:
        m2 = _LNG_SOLO.search(raw_html, m1.end(), m1.end() + 400)
        if m2:
            cands.append((float(m1.group(1)), float(m2.group(1))))
    for lat, lng in cands:
        if comunas.in_region(lat, lng):
            return round(lat, 6), round(lng, 6)
        if comunas.in_region(lng, lat):  # invertidas
            return round(lng, 6), round(lat, 6)
    return None


def _images(doc, base: str, ld_imgs: list[str], og_imgs: list[str]) -> list[str]:
    urls: list[str] = []

    def add(u: str | None):
        if not u:
            return
        u = u.strip().split(" ")[0]
        if u.startswith("//"):
            u = "https:" + u
        u = urljoin(base, u)
        if not u.startswith("http") or _BAD_IMG.search(u) or u in urls:
            return
        if not _IMG_EXT.search(u):
            return
        urls.append(u)

    for u in ld_imgs + og_imgs:
        add(u)
    attrs = ("data-src", "data-lazy-src", "data-original", "data-lazy", "data-full", "data-large", "src",
             "data-image", "data-bg", "data-zoom-image")
    galleries = [el for el in doc.iter() if isinstance(el.tag, str) and _GALLERY_CLS.search(_cls(el))]
    scopes = galleries or [doc]
    for scope in scopes:
        for a in scope.iter("a"):
            href = a.get("href", "")
            if re.search(r"\.(jpe?g|png|webp)(\?|$)", href, re.I):
                add(href)
        for img in scope.iter("img", "source"):
            srcset = img.get("srcset") or img.get("data-srcset")
            if srcset:
                best = sorted(((p.strip().split(" ")[0], p.strip().split(" ")[-1]) for p in srcset.split(",")
                               if p.strip()), key=lambda x: parse_number(x[1]) or 0)
                if best:
                    add(best[-1][0])
            for at in attrs:
                if img.get(at):
                    add(img.get(at))
                    break
        if len(urls) >= 25:
            break
    return urls[:20]


def detail_links(doc, base: str, detail_re: re.Pattern, host_only: bool = True) -> list[str]:
    host = urlsplit(base).netloc
    seen: list[str] = []
    for href in doc.xpath("//a/@href"):
        u = urljoin(base, href.strip()).split("#")[0]
        if not u.startswith("http"):
            continue
        if host_only and _base_host(urlsplit(u).netloc) != _base_host(host):
            continue
        if detail_re.search(u) and u not in seen and u.rstrip("/") != base.rstrip("/"):
            seen.append(u)
    return seen


def _base_host(h: str) -> str:
    h = h.lower().split(":")[0]
    return h[4:] if h.startswith("www.") else h


# ---------------------------------------------------------------------------------
def extract(url: str, html: str, detail_re: re.Pattern | None = None, keep_types=("casa", "departamento"),
            force_detail: bool = False) -> Result:
    try:
        doc = lhtml.fromstring(html)
    except (etree.ParserError, ValueError):
        return Result("reject", reason="html_invalido")
    base = (doc.xpath("//base/@href") or [url])[0]

    # ¿Es en realidad una página de listado? (muchos enlaces a fichas y varios precios)
    if detail_re is not None and not force_detail:
        links = detail_links(doc, url, detail_re, host_only=False)
        if len(links) >= 4:
            main_txt = _text(_main_tree(doc))
            if len({v for _, v in find_prices(main_txt)}) >= 3:
                return Result("listing", links=links)

    items = _jsonld(doc)
    ld = _from_jsonld(items)
    og_title = (_meta(doc, "og:title", "twitter:title") or [None])[0]
    og_desc = (_meta(doc, "og:description", "description", "twitter:description") or [None])[0]
    og_imgs = _meta(doc, "og:image", "og:image:url", "og:image:secure_url", "twitter:image")
    h1 = next((t for t in (_text(e) for e in doc.iter("h1")) if t), None)
    page_title = _text(doc.find(".//title")) if doc.find(".//title") is not None else None
    title = clean(h1 or ld.get("title") or og_title or page_title, 300)

    main = _main_tree(doc)
    main_text = _text(main)
    breadcrumbs = list(ld.get("breadcrumbs", []))
    for el in doc.iter():
        if isinstance(el.tag, str) and re.search(r"breadcrumb|migas", _cls(el), re.I):
            breadcrumbs.append(_text(el))
            break
    bc_text = " | ".join(breadcrumbs)

    # --- operación / estado ---------------------------------------------------
    path = urlsplit(url).path.replace("-", " ").replace("_", " ").replace("/", " ")
    if is_rent_only(path, title or "", bc_text):
        return Result("reject", reason="arriendo")
    # Insignias cortas tipo "VENDIDA" en el contenido principal (no en menús ni pies de página).
    badges = (t for t in (_text(e) for e in main.iter() if isinstance(e.tag, str)
                          and re.search(r"estado|status|badge|etiqueta|ribbon|sold|vendid|tag", _cls(e), re.I))
              if 0 < len(t) <= 30)
    if is_sold(title or "") or any(is_sold(t) for t in badges):
        return Result("reject", reason="vendida")

    # --- tipo -----------------------------------------------------------------
    ld_type = ld.get("ld_type", "")
    ptype = ("departamento" if "apartment" in ld_type else "casa" if re.search(r"house|singlefamily", ld_type)
             else None)
    ptype = ptype or classify_type(title or "", bc_text, path, og_title or "", (og_desc or "")[:200],
                                   main_text[:400])
    if ptype is None or ptype not in keep_types:
        return Result("reject", reason=f"tipo:{ptype or 'desconocido'}")

    # --- precio ---------------------------------------------------------------
    price = ld.get("price")
    if not price:
        meta_price = _meta(doc, "product:price:amount", "og:price:amount")
        meta_cur = (_meta(doc, "product:price:currency", "og:price:currency") or [""])[0].upper()
        if meta_price:
            v = parse_number(meta_price[0])
            if v:
                price = ("UF" if meta_cur in ("CLF", "UF") else "CLP", v)
    if not price:
        for el in main.iter():
            if isinstance(el.tag, str) and _PRICE_CLS.search(_cls(el)):
                got = pick_price(find_prices(_text(el)[:300]))
                if got:
                    price = got
                    break
    if not price:
        price = pick_price(find_prices(" ".join(filter(None, [title, main_text[:6000]]))))
    if not price:
        return Result("reject", reason="sin_precio")
    cur, val = price
    if cur == "UF" and not (250 <= val <= 250_000):
        if 8_000_000 <= val <= 12_000_000_000:
            cur = "CLP"
        else:
            return Result("reject", reason="precio_fuera_de_rango")
    if cur == "CLP" and not (8_000_000 <= val <= 12_000_000_000):
        if 250 <= val <= 250_000:
            cur = "UF"
        else:
            return Result("reject", reason="precio_fuera_de_rango")

    # --- características ------------------------------------------------------
    spec_parts: list[str] = []
    for el in main.iter():
        if isinstance(el.tag, str) and _SPEC_CLS.search(_cls(el)):
            spec_parts.append(_text(el)[:600])
            if sum(map(len, spec_parts)) > 4000:
                break
    spec_txt = " ".join(spec_parts)
    sp = specs(" ".join(filter(None, [title, spec_txt, main_text[:3000]])))
    bedrooms = ld.get("bedrooms") if ld.get("bedrooms") is not None else sp["bedrooms"]
    bathrooms = ld.get("bathrooms") if ld.get("bathrooms") is not None else sp["bathrooms"]
    m2_built = ld.get("m2_built") or sp["m2_built"]
    m2_total = sp["m2_total"]

    # --- ubicación ------------------------------------------------------------
    addr_txt = ld.get("address") or next((t for t in (_text(el) for el in main.iter()
                                                      if isinstance(el.tag, str) and _ADDR_CLS.search(_cls(el)))
                                          if 3 < len(t) < 200), None)
    coords = _coords(doc, html, ld, _meta(doc, "place:location:latitude", "og:latitude", "latitude"),
                     _meta(doc, "place:location:longitude", "og:longitude", "longitude"))
    comuna = None
    for txt, strict in ((ld.get("locality"), False), (addr_txt, False), (bc_text, False), (title, False),
                        (urlsplit(url).path.replace("-", " "), False), (og_title, False),
                        (og_desc, True), (main_text[:2500], True)):
        if txt:
            comuna = comunas.find(txt, strict=strict)
            if comuna:
                break
    if comuna is None and coords:
        comuna = comunas.nearest(*coords)
    if comuna is None:
        outside = any(comunas.mentions_outside(t or "") for t in (ld.get("locality"), addr_txt, bc_text, title))
        return Result("reject", reason="fuera_de_region" if outside else "sin_comuna")
    head = " ".join(filter(None, [ld.get("locality"), addr_txt, title]))
    if comunas.mentions_outside(head) and comuna not in comunas.find_all(head):
        return Result("reject", reason="fuera_de_region")

    description = clean(ld.get("description") or og_desc or main_text[:1500], 3000)
    images = _images(doc, base, ld.get("images", []), og_imgs)

    ext_key = None
    m = _TP_ID.search(url)
    if m and ("toppropiedades" in url or "Desarrolla Top Propiedades" in html or "toppropiedades.cl" in html):
        ext_key = f"tp:{m.group(1)}"
    m = _MLC_ID.search(url)
    if m:
        ext_key = f"mlc:{m.group(1)}"

    return Result("detail", data={
        "title": title,
        "description": description,
        "address": clean(addr_txt, 250),
        "ptype": ptype,
        "comuna": comuna,
        "price_currency": cur,
        "price_value": round(val, 2),
        "bedrooms": bedrooms,
        "bathrooms": bathrooms,
        "m2_built": m2_built,
        "m2_total": m2_total,
        "lat": coords[0] if coords else None,
        "lng": coords[1] if coords else None,
        "images": images,
        "broker": clean(ld.get("broker"), 120),
        "ext_key": ext_key,
    })
