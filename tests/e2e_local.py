"""Prueba de punta a punta contra sitios falsos locales y una base PostgreSQL real.

Uso:  DATABASE_URL=postgresql://... python tests/e2e_local.py
Borra y recrea las tablas de esa base: usar solo una base de prueba."""
from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fake_sites import serve  # noqa: E402

def main():
    srv, port = serve()
    base = f"http://127.0.0.1:{port}"
    cfg = f"""sources:
      - {{name: Demo TP, id: demo-tp, preset: tp_site, base: "{base}/tp"}}
      - {{name: Demo WP, id: demo-wp, preset: wordpress, base: "{base}/wp", bfs: false}}
      - {{name: Demo Portal, id: demo-portal, base: "{base}/portal", start: ["{base}/portal/venta"], sitemap: false}}
    """
    tmp = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False)
    tmp.write(cfg)
    tmp.close()
    os.environ.update(SOURCES_FILE=tmp.name, SCRAPER_PROCESSES="2", SCRAPER_THREADS="4", PER_HOST_DELAY_SECONDS="0",
                      HTTP_RETRIES="0", ENABLE_BROWSER="false")

    import datetime as dt  # noqa: E402

    from app import db  # noqa: E402
    from app.run import run_all  # noqa: E402

    with db.connect() as c:
        c.execute("DROP TABLE IF EXISTS listings, properties, sources, url_rejects, uf_values, scrape_runs CASCADE")
    db.migrate()
    with db.connect() as c:  # Las APIs de UF no son alcanzables en el entorno de prueba
        c.execute("INSERT INTO uf_values (day, value, provider) VALUES (%s, 41439.89, 'test')",
                  (dt.datetime.now(dt.timezone(dt.timedelta(hours=-3))).date(),))

    res = run_all()
    print("RESUMEN", res)
    with db.connect() as c:
        L = c.execute("SELECT source_id, url, comuna, ptype, price_currency, price_value, price_uf, price_clp, lat, "
                      "property_id FROM listings WHERE active ORDER BY url").fetchall()
        P = c.execute("SELECT id, comuna, ptype, price_uf, source_count, lat FROM properties WHERE active "
                      "ORDER BY id").fetchall()
        R = c.execute("SELECT url, reason FROM url_rejects ORDER BY url").fetchall()
    for r in L:
        print("L", r)
    for r in P:
        print("P", r)
    for r in R:
        print("R", r)

    assert res["sources_failed"] == 0, res
    assert len(L) == 7, len(L)  # 3 TP + 2 WP + 2 portal (Limache, Llolleo)
    by_url = {r["url"].replace(base, ""): r for r in L}
    assert by_url["/portal/ficha.php?id=503"]["comuna"] == "San Antonio"
    assert by_url["/tp/propiedad/1002-depto-vina"]["price_currency"] == "CLP"
    assert float(by_url["/tp/propiedad/1002-depto-vina"]["price_uf"]) == round(160_000_000 / 41439.89, 2)
    reasons = {r["url"].replace(base, ""): r["reason"] for r in R}
    assert reasons["/tp/propiedad/1009-arriendo-depto"] == "arriendo"
    assert reasons["/portal/ficha.php?id=502"] == "fuera_de_region"
    assert not any("privado" in u for u in by_url), "robots.txt debía bloquear /privado"
    merged = [p for p in P if p["source_count"] == 2]
    assert len(merged) == 1 and merged[0]["comuna"] == "Viña del Mar", "la casa de Reñaca debía fusionarse"
    assert len(P) == 6, len(P)

    # Segunda corrida: todo fresco, no se re-descargan fichas, nada se da de baja.
    res2 = run_all()
    assert res2["sources_failed"] == 0 and res2["dedup"]["properties"] == 6, res2
    with db.connect() as c:
        n = c.execute("SELECT count(*) AS n FROM listings WHERE active").fetchone()["n"]
    assert n == 7
    print("E2E OK")
    srv.shutdown()


if __name__ == "__main__":
    main()
