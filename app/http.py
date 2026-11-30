"""Cliente HTTP compartido por los hilos de un proceso: reintentos, límite de
concurrencia y pausa por host, robots.txt, decodificación robusta y, opcionalmente,
renderizado con Chromium (Playwright) para sitios SPA."""
from __future__ import annotations

import queue
import random
import re
import threading
import time
import urllib.robotparser
from concurrent.futures import Future
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from . import log
from .settings import settings

_log = log.get("http")


class FetchError(Exception):
    pass


class RobotsBlocked(FetchError):
    pass


@dataclass
class Page:
    url: str
    status: int
    text: str
    content_type: str


def _decode(content: bytes, header_ct: str) -> str:
    m = re.search(r"charset=([\w-]+)", header_ct or "", re.I)
    enc = m.group(1) if m else None
    if not enc:
        m = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", content[:4096], re.I)
        enc = m.group(1).decode("ascii", "ignore") if m else None
    for e in filter(None, [enc, "utf-8"]):
        try:
            return content.decode(e)
        except (LookupError, UnicodeDecodeError):
            continue
    return content.decode("cp1252", errors="replace")


class _HostGate:
    """Limita conexiones simultáneas por host y separa las peticiones en el tiempo."""

    def __init__(self, concurrency: int, delay: float):
        self.sem = threading.BoundedSemaphore(concurrency)
        self.delay = delay
        self.lock = threading.Lock()
        self.next_at = 0.0

    def __enter__(self):
        self.sem.acquire()
        with self.lock:
            now = time.monotonic()
            wait = self.next_at - now
            self.next_at = max(now, self.next_at) + self.delay
        if wait > 0:
            time.sleep(wait)

    def __exit__(self, *exc):
        self.sem.release()


class _Renderer(threading.Thread):
    """Hilo dueño de Playwright (su API síncrona no es multi-hilo)."""

    def __init__(self):
        super().__init__(daemon=True, name="renderer")
        self.q: queue.Queue = queue.Queue()
        self.ready = threading.Event()
        self.error: Exception | None = None

    def run(self):
        try:
            from playwright.sync_api import sync_playwright
        except Exception as e:  # playwright no instalado
            self.error = e
            self.ready.set()
            return
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=settings.chrome_path or None,
                                             args=["--no-sandbox", "--disable-dev-shm-usage"])
                ctx = browser.new_context(user_agent=settings.user_agent, locale="es-CL")
                self.ready.set()
                while True:
                    item = self.q.get()
                    if item is None:
                        break
                    url, fut = item
                    try:
                        page = ctx.new_page()
                        page.route(re.compile(r"\.(png|jpe?g|webp|gif|svg|woff2?|mp4)(\?|$)"),
                                   lambda r: r.abort())
                        resp = page.goto(url, wait_until="networkidle", timeout=int(settings.timeout * 2000))
                        page.wait_for_timeout(800)
                        html = page.content()
                        fut.set_result(Page(page.url, resp.status if resp else 200, html, "text/html"))
                        page.close()
                    except Exception as e:  # noqa: BLE001
                        fut.set_exception(FetchError(f"render: {e}"))
                browser.close()
        except Exception as e:  # noqa: BLE001
            self.error = e
            self.ready.set()

    def render(self, url: str) -> Page:
        self.ready.wait(60)
        if self.error:
            raise FetchError(f"navegador no disponible: {self.error}")
        fut: Future = Future()
        self.q.put((url, fut))
        return fut.result(timeout=settings.timeout * 3)


class Fetcher:
    def __init__(self, respect_robots: bool = True, insecure: bool = False):
        self.client = httpx.Client(
            http2=False,
            follow_redirects=True,
            timeout=httpx.Timeout(settings.timeout, connect=15),
            verify=not insecure,
            limits=httpx.Limits(max_connections=settings.threads * 2, max_keepalive_connections=settings.threads),
            headers={
                "User-Agent": settings.user_agent,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.7",
                "Accept-Language": "es-CL,es;q=0.9,en;q=0.5",
            },
        )
        self.respect_robots = respect_robots
        self._gates: dict[str, _HostGate] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._lock = threading.Lock()
        self._renderer: _Renderer | None = None
        self.requests = 0
        self.robots_blocked = 0

    # -- utilidades ---------------------------------------------------------------
    def _gate(self, host: str) -> _HostGate:
        with self._lock:
            g = self._gates.get(host)
            if g is None:
                g = self._gates[host] = _HostGate(settings.per_host, settings.host_delay)
            return g

    def allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        parts = urlsplit(url)
        key = f"{parts.scheme}://{parts.netloc}"
        with self._lock:
            known = key in self._robots
        if not known:
            rp: urllib.robotparser.RobotFileParser | None = urllib.robotparser.RobotFileParser()
            try:
                r = self.client.get(key + "/robots.txt", timeout=10)
                if r.status_code == 200 and "html" not in r.headers.get("content-type", ""):
                    rp.parse(r.text.splitlines())
                else:
                    rp = None  # sin robots.txt => todo permitido
            except httpx.HTTPError:
                rp = None
            with self._lock:
                self._robots[key] = rp
        rp = self._robots.get(key)
        return True if rp is None else rp.can_fetch(settings.user_agent, url)

    def sitemaps_from_robots(self, base: str) -> list[str]:
        parts = urlsplit(base)
        try:
            r = self.get(f"{parts.scheme}://{parts.netloc}/robots.txt", check_robots=False)
        except FetchError:
            return []
        return re.findall(r"(?im)^\s*sitemap:\s*(\S+)", r.text)

    # -- descarga -----------------------------------------------------------------
    def get(self, url: str, render: bool = False, check_robots: bool = True) -> Page:
        if check_robots and not self.allowed(url):
            self.robots_blocked += 1
            raise RobotsBlocked(f"bloqueado por robots.txt: {url}")
        host = urlsplit(url).netloc
        if render and settings.browser:
            with self._gate(host):
                self.requests += 1
                return self._get_renderer().render(url)
        last: Exception | None = None
        for attempt in range(settings.retries + 1):
            try:
                with self._gate(host):
                    self.requests += 1
                    r = self.client.get(url)
                if r.status_code in (429, 502, 503, 504) and attempt < settings.retries:
                    time.sleep(_backoff(attempt, r.headers.get("retry-after")))
                    continue
                if r.status_code >= 400:
                    raise FetchError(f"HTTP {r.status_code} {url}")
                ct = r.headers.get("content-type", "")
                return Page(str(r.url), r.status_code, _decode(r.content, ct), ct)
            except (httpx.TransportError, httpx.DecodingError) as e:
                last = e
                if attempt < settings.retries:
                    time.sleep(_backoff(attempt))
                    continue
        raise FetchError(f"{type(last).__name__}: {last} {url}")

    def _get_renderer(self) -> _Renderer:
        with self._lock:
            if self._renderer is None:
                self._renderer = _Renderer()
                self._renderer.start()
            return self._renderer

    def close(self):
        if self._renderer is not None:
            self._renderer.q.put(None)
        self.client.close()


def _backoff(attempt: int, retry_after: str | None = None) -> float:
    if retry_after and retry_after.isdigit():
        return min(float(retry_after), 60)
    return min(2 ** attempt * 2 + random.random(), 30)
