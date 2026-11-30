"""Descubrimiento de URLs de fichas: sitemaps, API REST de WordPress, plantillas
paginadas (portales), directorios (Top Propiedades) y exploración en anchura."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from lxml import etree
from lxml import html as lhtml

from .extract import _base_host
from .http import Fetcher, FetchError
from .settings import settings
from .sources import LIST_HINT, NOT_DETAIL, Source, template_urls

_NOT_DETAIL = re.compile(NOT_DETAIL, re.I)
_LIST_HINT = re.compile(LIST_HINT, re.I)
_RENT_ONLY = re.compile(r"arriendo|alquiler|arrienda|rent", re.I)
_SALE = re.compile(r"venta|vende|sale", re.I)
_SKIP_LIST = re.compile(r"\.(jpe?g|png|gif|webp|pdf|zip|mp4|css|js)(\?|$)|mailto:|tel:|javascript:|whatsapp|"
                        r"/wp-(?:content|admin|login)|/(?:login|registro|contacto|contact|blog|noticias|tasacion|"
                        r"publicar|nosotros|quienes-somos|politica|terminos)(?:/|$)|#", re.I)
_NEXT_TXT = re.compile(r"^\s*(siguiente|sig\.?|next|›|»|>|>>|más|ver más)\s*$", re.I)


@dataclass
class Discovery:
    urls: list[str] = field(default_factory=list)
    pages: int = 0
    errors: list[str] = field(default_factory=list)
    from_sitemap: int = 0

    def add(self, urls, cap: int) -> int:
        n = 0
        have = set(self.urls)
        for u in urls:
            if len(self.urls) >= cap:
                break
            if u not in have:
                self.urls.append(u)
                have.add(u)
                n += 1
        return n


def _canon(u: str) -> str:
    """Normaliza una URL de ficha: sin fragmento ni parámetros de tracking."""
    p = urlsplit(u)
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
         if not re.match(r"utm_|fbclid|gclid|ref$|source$|position$|search_layout|tracking", k, re.I)]
    path = p.path
    if "_JM" in path:  # Mercado Libre agrega sufijos de tracking
        path = path.split("#")[0]
    return urlunsplit((p.scheme, p.netloc.lower(), path, urlencode(q), ""))


def _links(doc, base: str) -> list[tuple[str, str, str]]:
    base_el = doc.find(".//base[@href]")
    if base_el is not None:
        base = urljoin(base, (base_el.get("href") or "").strip())
    out = []
    for a in doc.iter("a"):
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:")):
            continue
        out.append((urljoin(base, href), (a.text_content() or "").strip()[:40], f"{a.get('rel', '')} {a.get('class', '')}"))
    return out


class Discoverer:
    def __init__(self, src: Source, fetcher: Fetcher, pool: ThreadPoolExecutor):
        self.src = src
        self.f = fetcher
        self.pool = pool
        self.detail_re = src.detail_re()
        self.cap = src.max_details or settings.max_details
        self.max_pages = src.max_pages or settings.max_list_pages
        self.d = Discovery()

    # ------------------------------------------------------------------------
    def is_detail(self, u: str) -> bool:
        if not self.detail_re.search(u) or _NOT_DETAIL.search(urlsplit(u).path + "?" + urlsplit(u).query):
            return False
        if self.src.host_only and self.src.base:
            return _base_host(urlsplit(u).netloc) == _base_host(self.src.host())
        return True

    def _fetch_doc(self, url: str):
        page = self.f.get(url, render=self.src.render)
        self.d.pages += 1
        return lhtml.fromstring(page.text or "<html/>"), page.url

    def _harvest(self, url: str, end_ok: bool = False) -> tuple[list[str], list[tuple[str, str, str]]]:
        """Descarga una página de listado y devuelve (fichas, todos los enlaces).

        end_ok=True: un 404/410 es el fin normal de una paginación, no un error."""
        try:
            doc, final = self._fetch_doc(url)
        except (FetchError, ValueError, etree.ParserError) as e:
            if not (end_ok and re.search(r"HTTP (404|410)", str(e))):
                self.d.errors.append(str(e)[:200])
            return [], []
        links = _links(doc, final)
        details = [_canon(u) for u, _, _ in links if self.is_detail(u)]
        return list(dict.fromkeys(details)), links

    # ------------------------------------------------------------------------
    def run(self) -> Discovery:
        s = self.src
        if s.wp_api and s.base:
            self.wp_api()
        if s.sitemap and s.base:
            self.sitemaps()
        if s.directory:
            self.directory()
        starts = list(s.start)
        if s.templates and s.paginate:
            self.paginated(template_urls(s))
        elif s.templates:  # sin paginación conocida: se exploran siguiendo los enlaces "siguiente"
            starts = template_urls(s) + starts
        elif s.paginate and s.paginate.get("on"):
            self.paginated([s.paginate["on"]])
        if s.bfs and starts:
            self.bfs(starts)
        return self.d

    # -- WordPress REST -------------------------------------------------------
    def wp_api(self):
        base = self.src.base.rstrip("/")
        try:
            types = self.f.client.get(base + "/wp-json/wp/v2/types", timeout=15).json()
        except Exception:  # noqa: BLE001 - sitio sin API
            return
        if not isinstance(types, dict):
            return
        rest = [t.get("rest_base") for k, t in types.items() if isinstance(t, dict)
                and re.search(r"propert|propiedad|inmueble|listing|estate", k + str(t.get("rest_base")), re.I)]
        for rb in filter(None, rest):
            for page in range(1, 60):
                try:
                    r = self.f.client.get(f"{base}/wp-json/wp/v2/{rb}",
                                          params={"per_page": 100, "page": page, "_fields": "link"}, timeout=20)
                except Exception:  # noqa: BLE001
                    break
                if r.status_code != 200:
                    break
                try:
                    items = r.json()
                except ValueError:
                    break
                if not items:
                    break
                self.d.add([_canon(i["link"]) for i in items if isinstance(i, dict) and i.get("link")], self.cap)
                if len(items) < 100:
                    break

    # -- Sitemaps -------------------------------------------------------------
    def sitemaps(self):
        base = self.src.base.rstrip("/")
        root = f"{urlsplit(base).scheme}://{urlsplit(base).netloc}"
        queue = self.f.sitemaps_from_robots(base) + [root + p for p in
                                                    ("/sitemap.xml", "/sitemap_index.xml", "/wp-sitemap.xml")]
        seen: set[str] = set()
        fetched = 0
        before = len(self.d.urls)
        while queue and fetched < 40:
            sm = queue.pop(0)
            if sm in seen:
                continue
            seen.add(sm)
            try:
                page = self.f.get(sm)
            except FetchError:
                continue
            fetched += 1
            if "<" not in page.text[:200] or "html" in page.content_type and "<urlset" not in page.text[:2000]:
                continue
            try:
                xml = etree.fromstring(page.text.encode("utf-8", "replace"),
                                       etree.XMLParser(recover=True, huge_tree=True))
            except etree.XMLSyntaxError:
                continue
            if xml is None:
                continue
            locs = [(e.text or "").strip() for e in xml.iter() if isinstance(e.tag, str) and e.tag.endswith("loc")]
            if xml.tag.endswith("sitemapindex"):
                # Primero los sitemaps de propiedades; se omiten imágenes, categorías, autores, etc.
                good = [u for u in locs if re.search(r"propert|propiedad|inmueble|listing|aviso|post|venta", u, re.I)]
                rest = [u for u in locs if u not in good and not re.search(
                    r"image|category|categoria|tag|author|page-sitemap|attachment|media|taxonomy", u, re.I)]
                queue = good + queue + rest
                continue
            prop_map = bool(re.search(r"propert|propiedad|inmueble|listing", sm, re.I))
            urls = [_canon(u) for u in locs if self.is_detail(u) or (
                prop_map and urlsplit(u).path.strip("/") and not _NOT_DETAIL.search(u))]
            self.d.add(urls, self.cap)
        self.d.from_sitemap += len(self.d.urls) - before

    # -- Directorio (Top Propiedades) ------------------------------------------
    def directory(self):
        rx = re.compile(self.src.directory_link, re.I)
        profiles = list(self.src.start)
        try:
            doc, final = self._fetch_doc(self.src.directory)
            profiles += [u for u, _, _ in _links(doc, final) if rx.search(u)]
        except (FetchError, ValueError, etree.ParserError) as e:
            self.d.errors.append(f"directorio: {e}"[:200])
        profiles = list(dict.fromkeys(profiles))
        self.src.start = []  # ya cubiertos aquí
        for details, links in self.pool.map(self._harvest, profiles):
            self.d.add(details, self.cap)
            # Paginación del perfil, si existe con enlaces reales
            nxt = [u for u, t, rel in links if (_NEXT_TXT.match(t) or "next" in rel.lower())
                   and rx.search(u.split("?")[0])]
            for u in nxt[:1]:
                more, _ = self._harvest(u)
                self.d.add(more, self.cap)

    # -- Plantillas paginadas (portales) ----------------------------------------
    def _page_url(self, first: str, n: int) -> str | None:
        p = self.src.paginate or {}
        style = p.get("style")
        if style == "desde":
            return first.rstrip("/") + f"/_Desde_{1 + p.get('step', 48) * (n - 1)}_NoIndex_True"
        if style == "lastnum":
            m = re.search(r"/(\d+)/?$", first)
            if not m:
                return None
            return first[:m.start()] + f"/{int(m.group(1)) + n - 1}"
        if style == "suffix":
            return first + p.get("fmt", ".{n}").replace("{n}", str(n))
        if style == "path":
            return first.rstrip("/") + p.get("fmt", "/{n}").replace("{n}", str(n))
        if style == "query":
            sp = urlsplit(first)
            q = dict(parse_qsl(sp.query))
            q[p.get("param", "page")] = str(n if not p.get("step") else (n - 1) * p["step"])
            return urlunsplit((sp.scheme, sp.netloc, sp.path, urlencode(q), ""))
        return None

    def _series(self, first: str) -> None:
        p = self.src.paginate or {}
        max_n = min(p.get("max", 30), self.max_pages)
        start = p.get("start", 1)
        n = 1
        while n <= max_n and len(self.d.urls) < self.cap:
            url = first if n == 1 else self._page_url(first, n if start <= 2 else n + start - 2)
            if url is None:
                break
            details, _ = self._harvest(url, end_ok=n > 1)
            added = self.d.add(details, self.cap)
            if added == 0:
                break
            n += 1

    def paginated(self, firsts: list[str]):
        list(self.pool.map(self._series, firsts))

    # -- Exploración en anchura -----------------------------------------------
    def bfs(self, starts: list[str]):
        host = _base_host(urlsplit(self.src.base or starts[0]).netloc)
        visited: set[str] = set()
        frontier = list(dict.fromkeys(starts))
        budget = self.max_pages
        for depth in range(self.src.max_depth + 1):
            frontier = [u for u in frontier if u not in visited][:budget]
            if not frontier or len(self.d.urls) >= self.cap:
                break
            visited.update(frontier)
            budget -= len(frontier)
            pagers: list[str] = []
            nxt: list[str] = []
            for details, links in self.pool.map(self._harvest, frontier):
                self.d.add(details, self.cap)
                if depth == self.src.max_depth:
                    continue
                for u, txt, rel in links:
                    u = u.split("#")[0]
                    sp = urlsplit(u)
                    if _base_host(sp.netloc) != host or u in visited or _SKIP_LIST.search(u):
                        continue
                    if self.is_detail(u):
                        continue
                    pathq = sp.path + "?" + sp.query
                    if _RENT_ONLY.search(pathq) and not _SALE.search(pathq):
                        continue
                    if _NEXT_TXT.match(txt) or "next" in rel.lower() or re.search(r"pagin|pager", rel, re.I):
                        pagers.append(u)
                    elif _LIST_HINT.search(pathq):
                        nxt.append(u)
            # La paginación va primero para que el presupuesto de páginas la cubra.
            frontier = [u for u in dict.fromkeys(pagers + nxt) if u not in visited]
            if budget <= 0:
                break
