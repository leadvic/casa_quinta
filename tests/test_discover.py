from lxml import html

from app.discover import _links


def test_links_respect_base_href():
    doc = html.fromstring('<html><head><base href="/"></head><body>'
                          '<a href="operacion/venta/casa">Casa</a><a href="/contacto">Contacto</a>'
                          '</body></html>')
    urls = [u for u, _, _ in _links(doc, "https://www.gohome.cl/operacion/venta")]
    assert urls == ["https://www.gohome.cl/operacion/venta/casa", "https://www.gohome.cl/contacto"]


def test_links_without_base_use_page_url():
    doc = html.fromstring('<html><body><a href="casa">Casa</a></body></html>')
    urls = [u for u, _, _ in _links(doc, "https://www.ejemplo.cl/venta/")]
    assert urls == ["https://www.ejemplo.cl/venta/casa"]
