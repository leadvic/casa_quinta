"""Miniaturas WebP de la foto principal, guardadas en Postgres."""
from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor, as_completed

import httpx
from PIL import Image, ImageOps

from . import log
from .settings import settings

_log = log.get("thumbs")
_SIZE = 480
_QUALITY = 75
_MAX_BYTES = 12 * 1024 * 1024
_WORKERS = 8
Image.MAX_IMAGE_PIXELS = 40_000_000


def _to_webp(data: bytes) -> bytes | None:
    try:
        with Image.open(io.BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((_SIZE, _SIZE))
            out = io.BytesIO()
            img.save(out, "WEBP", quality=_QUALITY, method=4)
            return out.getvalue()
    except Exception as e:  # noqa: BLE001 - una foto rota no debe romper el lote
        _log.debug("miniatura fallida: %s", e)
        return None


def _render(url: str, client: httpx.Client) -> bytes | None:
    try:
        r = client.get(url)
        r.raise_for_status()
        if len(r.content) > _MAX_BYTES:
            return None
        return _to_webp(r.content)
    except Exception as e:  # noqa: BLE001
        _log.debug("miniatura fallida %s: %s", url, e)
        return None


def ensure(conn, limit: int | None = None) -> dict:
    """Genera las que falten. Las que fallen quedan en NULL y se reintentan en la próxima corrida."""
    sql = ("SELECT id, images[1] AS image FROM properties "
           "WHERE active AND thumb IS NULL AND cardinality(images) > 0 ORDER BY first_seen DESC")
    rows = conn.execute(sql + (" LIMIT %s" if limit else ""), (limit,) if limit else ()).fetchall()
    stats = {"pending": len(rows), "ok": 0, "failed": 0}
    if not rows:
        return stats
    batch: list[tuple[bytes, int]] = []
    with httpx.Client(timeout=20, follow_redirects=True,
                      headers={"User-Agent": settings.user_agent}) as client:
        with ThreadPoolExecutor(max_workers=_WORKERS, thread_name_prefix="thumb") as pool:
            futures = {pool.submit(_render, r["image"], client): r["id"] for r in rows}
            for fut in as_completed(futures):
                data = fut.result()
                if data:
                    batch.append((data, futures[fut]))
                    stats["ok"] += 1
                else:
                    stats["failed"] += 1
                if len(batch) >= 100:
                    with conn.transaction(), conn.cursor() as cur:
                        cur.executemany("UPDATE properties SET thumb = %s WHERE id = %s", batch)
                    batch.clear()
    if batch:
        with conn.transaction(), conn.cursor() as cur:
            cur.executemany("UPDATE properties SET thumb = %s WHERE id = %s", batch)
    _log.info("Miniaturas: %s", stats)
    return stats
