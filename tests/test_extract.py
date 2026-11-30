import datetime as dt
import re

from app import comunas
from app.extract import extract
from app.scheduler import next_run
from app.sources import AUTO_DETAIL
from app.text import classify_type, find_prices, parse_number, pick_price, specs
from app.uf import parse_sii

DET = re.compile(AUTO_DETAIL, re.I)

TP_PAGE = """<html><head><title>Casa en Reñaca</title>
<meta property="og:title" content="Casa en Venta en Reñaca, Viña del Mar por Propiedades Viña Limitada ®">
<meta property="og:image" content="https://www.toppropiedades.cl/imagenes/c182u360coc50720.jpg">
</head><body>
<header><nav><a href="/">Inicio</a> Oficina en Valparaíso</nav></header>
<div class="container"><h1>Vende casa con vista al mar, Reñaca</h1>
<div class="precio-propiedad"><span>$517.998.625</span> <span>12.500 UF</span></div>
<ul class="caracteristicas"><li>4 Habitaciones</li><li>3 Baños</li><li>180 M2 Construido</li>
<li>450 M2 Terreno</li></ul>
<p>Gastos comunes $ 150.000. Comuna: Viña del Mar</p>
<div class="galeria"><a href="/imagenes/c182u360co68e6cb.jpg"><img src="/imagenes/th_c182u360co68e6cb.jpg"></a>
<img data-src="/imagenes/c182u360coee6441.jpg"><img src="/img/logo-corredora.png"></div>
<iframe src="https://www.google.com/maps?q=-32.96402170,-71.54833610&hl=es&z=15&output=embed"></iframe>
</div><footer>Desarrolla Top Propiedades - Viña del Mar</footer></body></html>"""


def test_tp_page():
    r = extract("https://www.propiedadesvina.cl/propiedad/192743-casa-renaca", TP_PAGE, DET)
    assert r.kind == "detail", r.reason
    d = r.data
    assert d["ptype"] == "casa"
    assert d["comuna"] == "Viña del Mar"
    assert (d["price_currency"], d["price_value"]) == ("UF", 12500)
    assert d["bedrooms"] == 4 and d["bathrooms"] == 3
    assert d["m2_built"] == 180 and d["m2_total"] == 450
    assert (d["lat"], d["lng"]) == (-32.964022, -71.548336)
    assert d["images"][0].endswith("c182u360coc50720.jpg")
    assert not any("logo" in i for i in d["images"])
    assert d["ext_key"] == "tp:192743"


JSONLD_PAGE = """<html><head>
<script type="application/ld+json">{"@context":"https://schema.org","@graph":[
 {"@type":"BreadcrumbList","itemListElement":[{"@type":"ListItem","position":1,"name":"Venta"},
   {"@type":"ListItem","position":2,"name":"Departamentos"},{"@type":"ListItem","position":3,"name":"Concón"}]},
 {"@type":["Product","Apartment"],"name":"Departamento 3D2B con terraza",
  "description":"Hermoso departamento en Bosques de Montemar.",
  "image":["https://cdn.ejemplo.cl/fotos/depto-1.jpg","https://cdn.ejemplo.cl/fotos/depto-2.jpg"],
  "numberOfRooms":3,"numberOfBathroomsTotal":2,"floorSize":{"@type":"QuantitativeValue","value":"98,5"},
  "geo":{"@type":"GeoCoordinates","latitude":-32.9420,"longitude":-71.5310},
  "address":{"@type":"PostalAddress","streetAddress":"Av. Edmundo Eluchans 1234","addressLocality":"Concón"},
  "offers":{"@type":"Offer","price":"7900","priceCurrency":"CLF"}}]}</script>
</head><body><h1>Departamento 3D2B con terraza</h1><div class="footer">Oficina Viña del Mar</div></body></html>"""


def test_jsonld():
    r = extract("https://www.ejemplo.cl/propiedades/departamento-3d2b-terraza-concon/", JSONLD_PAGE, DET)
    assert r.kind == "detail", r.reason
    d = r.data
    assert d["ptype"] == "departamento" and d["comuna"] == "Concón"
    assert (d["price_currency"], d["price_value"]) == ("UF", 7900)
    assert d["bedrooms"] == 3 and d["bathrooms"] == 2 and d["m2_built"] == 98.5
    assert d["lat"] == -32.942 and len(d["images"]) == 2


CLP_PAGE = """<html><body><h1>Departamento en venta Curauma</h1>
<div class="detalle">Precio: $ 145.000.000 · Gastos comunes: $95.000 · 2 dormitorios · 1 baño · 55 m2 útiles</div>
<script>var map = L.map('m').setView([-33.1235, -71.5601], 16); L.marker([-33.1235, -71.5601]).addTo(map);</script>
</body></html>"""


def test_clp_and_alias():
    r = extract("https://x.cl/ficha.php?id=123", CLP_PAGE, DET)
    assert r.kind == "detail", r.reason
    d = r.data
    assert d["comuna"] == "Valparaíso"  # Curauma
    assert (d["price_currency"], d["price_value"]) == ("CLP", 145_000_000)
    assert d["bedrooms"] == 2 and d["bathrooms"] == 1 and d["m2_built"] == 55
    assert d["lat"] == -33.1235


def test_rejects():
    rent = "<html><body><h1>Arriendo departamento en Viña del Mar</h1><p>$ 650.000 mensual</p></body></html>"
    assert extract("https://x.cl/propiedad/1234-arriendo", rent, DET).reason == "arriendo"
    stgo = ("<html><body><h1>Casa en venta en Las Condes, Santiago</h1><p>UF 15.000</p>"
            "<p>4 dormitorios</p></body></html>")
    assert extract("https://x.cl/propiedad/555-casa", stgo, DET).reason == "fuera_de_region"
    terreno = "<html><body><h1>Terreno en venta en Quilpué</h1><p>UF 3.000</p></body></html>"
    assert extract("https://x.cl/propiedad/556-terreno", terreno, DET).reason.startswith("tipo:")
    sold = "<html><body><h1>Casa VENDIDA en Limache</h1><p>UF 4.000</p></body></html>"
    assert extract("https://x.cl/propiedad/557", sold, DET).reason == "vendida"


def test_listing_detection():
    cards = "".join(f'<div class="card"><a href="/propiedad/{i}000-casa-quilpue">Casa {i}</a>'
                    f'<span class="precio">UF {3000 + i * 100}</span></div>' for i in range(8))
    page = f"<html><body><h1>Casas en venta</h1>{cards}</body></html>"
    r = extract("https://x.cl/propiedades/quilpue/5/1", page, DET)
    assert r.kind == "listing" and len(r.links) == 8


def test_numbers_and_prices():
    assert parse_number("12.500") == 12500
    assert parse_number("3.500,50") == 3500.5
    assert parse_number("41439.89") == 41439.89
    assert parse_number("$ 150.000.000") == 150_000_000
    assert parse_number("98,5 m2") == 98.5
    assert pick_price(find_prices("Gastos comunes $120.000 · Precio UF 4.200")) == ("UF", 4200)
    assert pick_price(find_prices("Valor: $ 89.900.000 (UF 2.170 aprox)")) == ("UF", 2170)
    assert find_prices("Contribuciones UF 3.000 trimestrales") == []


def test_types_and_specs():
    assert classify_type("Vendo Depto 2D 1B Viña") == "departamento"
    assert classify_type("Casa comercial en Quillota") == "otro"
    assert classify_type("Parcela con casa en Olmué") == "otro"
    s = specs("3D 2B · 120 m² útiles · 300 m2 terreno")
    assert (s["bedrooms"], s["bathrooms"], s["m2_built"], s["m2_total"]) == (3, 2, 120, 300)


def test_comunas():
    assert comunas.find("Venta casa en Rocas de Santo Domingo") == "Santo Domingo"
    assert comunas.find("Depto en Reñaca Alto, Región de Valparaíso") == "Viña del Mar"
    assert comunas.find("Casa en Peñablanca") == "Villa Alemana"
    assert comunas.find("Propiedad en la Región de Valparaíso") is None
    assert comunas.find("Maitencillo") == "Puchuncaví"
    assert comunas.nearest(-33.05, -71.44) == "Quilpué"
    assert len(comunas.COMUNAS) == 38


def test_sii_table():
    rows = "".join(f"<tr><td><strong>{d}</strong></td>" + "".join(
        f"<td>{40000 + m * 100 + d:,.2f}</td>".replace(",", "X").replace(".", ",").replace("X", ".")
        for m in range(12)) + "</tr>" for d in range(1, 32))
    page = ("<table><tr><th>Día</th>" + "".join(f"<th>{m}</th>" for m in
            ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]) + "</tr>"
            + rows + "</table>")
    assert parse_sii(page, dt.date(2026, 11, 30)) == 40000 + 10 * 100 + 30


def test_next_run_chile():
    tz = "America/Santiago"
    now = dt.datetime(2026, 11, 30, 10, 0, tzinfo=dt.timezone.utc)  # 07:00 en Chile (verano, UTC-3)
    n = next_run(now, "04:00", tz)
    assert (n.day, n.hour, n.minute) == (1, 4, 0)
    assert n.utcoffset() == dt.timedelta(hours=-3)
    winter = next_run(dt.datetime(2026, 6, 15, 12, 0, tzinfo=dt.timezone.utc), "04:00", tz)
    assert winter.hour == 4 and winter.utcoffset() == dt.timedelta(hours=-4)
