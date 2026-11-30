"""Agrupa avisos de distintas fuentes que corresponden a la misma propiedad.

Reglas (de más a menos fuertes):
1. Misma clave externa: ID global de Top Propiedades (sitio del corredor y portal) o ID MLC
   (Portal Inmobiliario / Mercado Libre).
2. Misma foto principal (misma URL sin parámetros), mismo tipo y comuna.
3. Mismo tipo, comuna, dormitorios y baños, precio en UF a menos de 2 %, y además superficie
   a menos de 4 % o coordenadas a menos de 150 m. Coordenadas a más de 1,5 km lo impiden."""
from __future__ import annotations

import re
from collections import defaultdict
from urllib.parse import urlsplit

from . import log
from .comunas import haversine_km

_log = log.get("dedup")


class _UF:
    def __init__(self, n: int):
        self.p = list(range(n))

    def find(self, a: int) -> int:
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a

    def union(self, a: int, b: int):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


def _img_key(u: str | None) -> str | None:
    if not u:
        return None
    p = urlsplit(u)
    path = re.sub(r"-\d{2,4}x\d{2,4}(?=\.\w+$)", "", p.path)  # miniaturas de WordPress
    name = path.rsplit("/", 1)[-1]
    if len(name) < 8 or re.fullmatch(r"(img|foto|image|photo)?_?\d{1,3}\.\w+", name, re.I):
        return None
    return p.netloc.lower() + path


def _close(a, b, tol: float) -> bool:
    if a is None or b is None or a <= 0 or b <= 0:
        return False
    return abs(a - b) / max(a, b) <= tol


def cluster(rows: list[dict]) -> list[list[int]]:
    uf = _UF(len(rows))
    by_key: dict[str, int] = {}
    by_img: dict[tuple, int] = {}
    for i, r in enumerate(rows):
        if r["ext_key"]:
            j = by_key.setdefault(r["ext_key"], i)
            uf.union(i, j)
        k = _img_key((r["images"] or [None])[0])
        if k:
            j = by_img.setdefault((k, r["ptype"], r["comuna"]), i)
            uf.union(i, j)

    blocks: dict[tuple, list[int]] = defaultdict(list)
    for i, r in enumerate(rows):
        if r["bedrooms"] is not None and r["bathrooms"] is not None and r["price_uf"]:
            blocks[(r["comuna"], r["ptype"], r["bedrooms"], r["bathrooms"])].append(i)
    for idx in blocks.values():
        idx.sort(key=lambda i: float(rows[i]["price_uf"]))
        for a_pos, a in enumerate(idx):
            ra = rows[a]
            pa = float(ra["price_uf"])
            for b in idx[a_pos + 1:]:
                rb = rows[b]
                if float(rb["price_uf"]) > pa * 1.02:
                    break
                if ra["source_id"] == rb["source_id"]:
                    continue
                dist = None
                if ra["lat"] is not None and rb["lat"] is not None:
                    dist = haversine_km((ra["lat"], ra["lng"]), (rb["lat"], rb["lng"]))
                    if dist > 1.5:
                        continue
                if _close(ra["m2_built"], rb["m2_built"], 0.04) or (dist is not None and dist <= 0.15):
                    uf.union(a, b)
    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(len(rows)):
        groups[uf.find(i)].append(i)
    return list(groups.values())


def _score(r: dict) -> float:
    return ((3 if r["lat"] is not None else 0) + min(len(r["images"] or []), 10) / 2 +
            (1 if r["m2_built"] else 0) + (1 if r["description"] else 0) + (1 if r["address"] else 0))


def rebuild(conn) -> dict:
    rows = conn.execute(
        "SELECT id, source_id, ext_key, ptype, comuna, bedrooms, bathrooms, m2_built, m2_total, price_uf, "
        "price_clp, lat, lng, images, title, description, address, property_id, first_seen "
        "FROM listings WHERE active AND comuna IS NOT NULL AND ptype IS NOT NULL ORDER BY id").fetchall()
    groups = cluster(rows)
    assign: list[tuple[int, int]] = []  # (listing_id, property_id)
    used_pids: set[int] = set()
    created = updated = 0
    with conn.transaction():
        for g in groups:
            members = [rows[i] for i in g]
            best = max(members, key=_score)
            pids = sorted({m["property_id"] for m in members if m["property_id"]} - used_pids)
            pid = pids[0] if pids else None
            coords = next(((m["lat"], m["lng"]) for m in sorted(members, key=_score, reverse=True)
                           if m["lat"] is not None), (None, None))
            images: list[str] = []
            for m in [best] + [m for m in members if m is not best]:
                for u in m["images"] or []:
                    if u not in images:
                        images.append(u)
            image0 = images[0] if images else None

            def pick(field):
                return best[field] if best[field] is not None else next(
                    (m[field] for m in members if m[field] is not None), None)
            vals = {
                "ptype": best["ptype"], "comuna": best["comuna"], "title": best["title"],
                "description": best["description"], "address": pick("address"),
                "bedrooms": pick("bedrooms"), "bathrooms": pick("bathrooms"), "m2_built": pick("m2_built"),
                "m2_total": pick("m2_total"),
                "price_uf": min(float(m["price_uf"]) for m in members if m["price_uf"] is not None),
                "price_clp": min(int(m["price_clp"]) for m in members if m["price_clp"] is not None),
                "lat": coords[0], "lng": coords[1], "images": images[:24],
                "source_count": len({m["source_id"] for m in members}),
                "first_seen": min(m["first_seen"] for m in members),
            }
            if pid is None:
                pid = conn.execute(
                    "INSERT INTO properties (ptype, comuna, title, description, address, bedrooms, bathrooms, "
                    "m2_built, m2_total, price_uf, price_clp, lat, lng, images, source_count, first_seen) "
                    "VALUES (%(ptype)s, %(comuna)s, %(title)s, %(description)s, %(address)s, %(bedrooms)s, "
                    "%(bathrooms)s, %(m2_built)s, %(m2_total)s, %(price_uf)s, %(price_clp)s, %(lat)s, %(lng)s, "
                    "%(images)s, %(source_count)s, %(first_seen)s) RETURNING id", vals).fetchone()["id"]
                created += 1
            else:
                conn.execute(
                    "UPDATE properties SET ptype=%(ptype)s, comuna=%(comuna)s, title=%(title)s, "
                    "description=%(description)s, address=%(address)s, bedrooms=%(bedrooms)s, "
                    "bathrooms=%(bathrooms)s, m2_built=%(m2_built)s, m2_total=%(m2_total)s, "
                    "price_uf=%(price_uf)s, price_clp=%(price_clp)s, lat=%(lat)s, lng=%(lng)s, "
                    "images=%(images)s, "
                    "thumb=CASE WHEN images[1] IS NOT DISTINCT FROM %(image0)s THEN thumb ELSE NULL END, "
                    "source_count=%(source_count)s, "
                    "first_seen=LEAST(first_seen, %(first_seen)s), updated_at=now(), active=true "
                    "WHERE id=%(id)s", {**vals, "id": pid, "image0": image0})
                updated += 1
            used_pids.add(pid)
            assign += [(m["id"], pid) for m in members if m["property_id"] != pid]

        conn.execute("CREATE TEMP TABLE IF NOT EXISTS assign (lid bigint, pid bigint) ON COMMIT DROP")
        with conn.cursor() as cur, cur.copy("COPY assign (lid, pid) FROM STDIN") as cp:
            for a in assign:
                cp.write_row(a)
        conn.execute("UPDATE listings l SET property_id = a.pid FROM assign a WHERE l.id = a.lid")
        # Avisos inactivos dejan de sumar; propiedades sin avisos activos se ocultan.
        conn.execute("UPDATE listings SET property_id = NULL WHERE NOT active AND property_id IS NOT NULL "
                     "AND property_id <> ALL(%s)", (list(used_pids) or [0],))
        cur = conn.execute("UPDATE properties p SET active = false, updated_at = now() WHERE active AND "
                           "NOT EXISTS (SELECT 1 FROM listings l WHERE l.property_id = p.id AND l.active) "
                           "RETURNING id")
        hidden = len(cur.fetchall())
    stats = {"listings": len(rows), "properties": len(groups), "created": created, "updated": updated,
             "hidden": hidden, "merged": len(rows) - len(groups)}
    _log.debug("dedup: %s", stats)
    return stats
