"""Servidor HTTP local con tres 'sitios' falsos para la prueba de punta a punta."""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CASA_RENACA = dict(title="Casa en venta Reñaca con vista", price="UF 12.500", beds=4, baths=3, m2=180,
                   lat=-32.9640, lng=-71.5483, img="https://img.ejemplo.cl/fotos/casa-renaca-principal.jpg")


def tp_detail(pid, title, price, beds, baths, m2, lat, lng, img, comuna_txt=""):
    return f"""<html><head><meta property="og:title" content="{title}">
<meta property="og:image" content="{img}"></head><body>
<header>Propiedades Demo · Oficina Viña del Mar</header>
<h1>{title}</h1><div class="precio">{price}</div>
<ul class="caracteristicas"><li>{beds} Habitaciones</li><li>{baths} Baños</li><li>{m2} M2 Construido</li></ul>
<p>{comuna_txt}</p>
<iframe src="https://www.google.com/maps?q={lat},{lng}&output=embed"></iframe>
<footer>Desarrolla Top Propiedades</footer></body></html>"""


PAGES: dict[str, tuple[str, str]] = {}


def page(path, body, ct="text/html; charset=utf-8"):
    PAGES[path] = (body, ct)


# --- Sitio 1: plataforma Top Propiedades (paginación /2) -----------------------------
page("/tp", """<html><body><a href="/tp/propiedad/1001-casa-renaca">Casa Reñaca</a>
<a href="/tp/propiedad/1002-depto-vina">Depto Viña</a><a href="/tp/propiedad/1009-arriendo-depto">Arriendo</a>
<a href="/tp/2">2</a><a href="/tp/zona/venta/casa/quilpue">Quilpué</a></body></html>""")
page("/tp/operacion/venta", "<html><body><a href='/tp/propiedad/1001-casa-renaca'>x</a></body></html>")
page("/tp/2", "<html><body><a href='/tp/propiedad/1003-casa-quilpue'>Casa Quilpué</a></body></html>")
page("/tp/zona/venta/casa/quilpue", "<html><body><a href='/tp/propiedad/1003-casa-quilpue'>x</a></body></html>")
page("/tp/propiedad/1001-casa-renaca", tp_detail(1001, **CASA_RENACA))
page("/tp/propiedad/1002-depto-vina", tp_detail(1002, "Departamento 2D en Viña del Mar", "$ 160.000.000", 2, 2, 70,
                                                -33.0150, -71.5500, "https://img.ejemplo.cl/fotos/depto-vina-01.jpg"))
page("/tp/propiedad/1003-casa-quilpue", tp_detail(1003, "Casa en El Belloto", "3.900 UF", 3, 2, 95,
                                                  -33.0480, -71.4100, "https://img.ejemplo.cl/fotos/belloto-001.jpg"))
page("/tp/propiedad/1009-arriendo-depto", tp_detail(1009, "Arriendo departamento Viña", "$ 600.000", 2, 1, 60,
                                                    -33.02, -71.55, "https://img.ejemplo.cl/fotos/arr.jpg"))

# --- Sitio 2: WordPress con sitemap y JSON-LD (incluye la MISMA casa de Reñaca) --------------
page("/robots.txt", "User-agent: *\nDisallow: /privado\nSitemap: http://{host}/wp/sitemap.xml\n", "text/plain")
page("/wp", "<html><body>Inicio corredora</body></html>")
page("/wp/sitemap.xml", """<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>http://{host}/wp/propiedades/casa-renaca-vista-mar-4d/</loc></url>
<url><loc>http://{host}/wp/propiedades/depto-concon-3d2b-terraza/</loc></url>
<url><loc>http://{host}/privado/propiedades/secreta-casa-123/</loc></url></urlset>""", "application/xml")


def ld(name, typ, price, cur, beds, baths, m2, lat, lng, locality, img):
    return f"""<html><head><script type="application/ld+json">{{"@context":"https://schema.org",
"@type":["Product","{typ}"],"name":"{name}","image":["{img}"],"numberOfRooms":{beds},
"numberOfBathroomsTotal":{baths},"floorSize":{{"value":{m2}}},
"geo":{{"latitude":{lat},"longitude":{lng}}},"address":{{"addressLocality":"{locality}"}},
"offers":{{"price":"{price}","priceCurrency":"{cur}"}}}}</script></head>
<body><h1>{name}</h1></body></html>"""


page("/wp/propiedades/casa-renaca-vista-mar-4d", ld("Casa 4D con vista al mar", "House", 12500, "CLF", 4, 3, 181,
                                                   -32.9641, -71.5484, "Reñaca",
                                                   "https://wp.ejemplo.cl/uploads/renaca-otra-foto.jpg"))
page("/wp/propiedades/depto-concon-3d2b-terraza", ld("Departamento 3D2B con terraza", "Apartment", 7900, "CLF",
                                                    3, 2, 98, -32.942, -71.531, "Concón",
                                                    "https://wp.ejemplo.cl/uploads/concon-1.jpg"))

# --- Sitio 3: listado con "Siguiente" y ficha con ?id= ---------------------------------
page("/portal/venta", """<html><body><a href="/portal/ficha.php?id=501">Casa Limache</a>
<a href="/portal/ficha.php?id=502">Casa Santiago</a><a href="/portal/venta?page=2" rel="next">Siguiente</a></body></html>""")
page("/portal/venta?page=2", "<html><body><a href='/portal/ficha.php?id=503'>Depto</a></body></html>")
page("/portal/ficha.php?id=501", "<html><body><h1>Casa en venta en Limache</h1><div class='detalle'>Valor UF 5.100 · "
                                 "3 dormitorios · 2 baños · 140 m2 útiles</div></body></html>")
page("/portal/ficha.php?id=502", "<html><body><h1>Casa en venta en Providencia, Santiago</h1>"
                                 "<div>UF 9.000 · 3 dormitorios</div></body></html>")
page("/portal/ficha.php?id=503", "<html><body><h1>Departamento en venta en San Antonio (Llolleo)</h1>"
                                 "<div class='precio'>$ 98.000.000</div><p>2 dormitorios 1 baño 52 m2</p>"
                                 "<img class='foto' src='/portal/fotos/llolleo-7781.jpg'></body></html>")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        path = self.path.rstrip("/") if self.path != "/" else "/"
        hit = PAGES.get(path) or PAGES.get(self.path)
        if not hit:
            self.send_response(404)
            self.end_headers()
            return
        body, ct = hit
        body = body.replace("{host}", self.headers.get("Host", "127.0.0.1"))
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def serve(port: int = 0) -> tuple[ThreadingHTTPServer, int]:
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]
