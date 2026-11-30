"""CLI:  python -m app <comando>

  web                     API + frontend (uvicorn)
  scheduler               scraping diario a SCRAPE_AT (America/Santiago)
  scrape [ids...]         corrida completa ahora (o solo las fuentes indicadas)
  test-source ID [-n 5]   prueba una fuente sin escribir en la base (muestra ejemplos)
  uf                      consulta la UF de hoy (con respaldo) y la guarda
  migrate                 aplica el esquema
  thumbs                  genera las miniaturas WebP que falten
  sources                 lista las fuentes configuradas
"""
from __future__ import annotations

import argparse
import json
import sys

from . import log


def main(argv: list[str] | None = None) -> int:
    log.setup()
    ap = argparse.ArgumentParser(prog="python -m app", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("web")
    sub.add_parser("scheduler")
    sp = sub.add_parser("scrape")
    sp.add_argument("ids", nargs="*")
    tp = sub.add_parser("test-source")
    tp.add_argument("id")
    tp.add_argument("-n", type=int, default=5, help="máximo de fichas a descargar")
    sub.add_parser("uf")
    sub.add_parser("migrate")
    sub.add_parser("thumbs")
    sub.add_parser("sources")
    a = ap.parse_args(argv)

    from .settings import settings

    if a.cmd == "web":
        import uvicorn
        uvicorn.run("app.web:app", host="0.0.0.0", port=settings.web_port, proxy_headers=True,
                    forwarded_allow_ips="*", log_level="warning", workers=1)
    elif a.cmd == "scheduler":
        from .scheduler import main as sched
        sched()
    elif a.cmd == "scrape":
        from .run import run_all
        res = run_all(a.ids or None)
        return 0 if res and not res.get("sources_failed") else 1
    elif a.cmd == "test-source":
        from . import sources
        from .scrape import scrape_source
        src = next((s for s in sources.load(settings.sources_file) if s.id == a.id), None)
        if src is None:
            print(f"No existe la fuente '{a.id}'", file=sys.stderr)
            return 2
        res = scrape_source(src.to_dict(), uf=40000.0, dry_run=True, limit=a.n)
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0 if res["status"] in ("ok", "partial") else 1
    elif a.cmd == "uf":
        from . import db, uf
        db.migrate()
        with db.connect() as conn:
            v, prov, day = uf.get_uf(conn)
        print(f"UF {day}: {v} ({prov})")
    elif a.cmd == "migrate":
        from . import db
        db.migrate()
        print("ok")
    elif a.cmd == "thumbs":
        from . import db, thumbs
        db.migrate()
        with db.connect() as conn:
            print(json.dumps(thumbs.ensure(conn), ensure_ascii=False))
    elif a.cmd == "sources":
        from . import sources
        for s in sources.load(settings.sources_file):
            print(f"{'✓' if s.enabled else '·'} {s.id:45s} {s.preset:18s} {s.base or s.directory or (s.templates or [''])[0]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
