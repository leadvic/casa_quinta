import io

from PIL import Image

from app.thumbs import _to_webp


def test_thumbnail_limits_size_and_encodes_webp():
    src = io.BytesIO()
    Image.new("RGB", (1200, 800), "red").save(src, "JPEG")
    out = _to_webp(src.getvalue())
    assert out
    with Image.open(io.BytesIO(out)) as img:
        assert img.format == "WEBP"
        assert max(img.size) <= 480


def test_invalid_image_returns_none():
    assert _to_webp(b"not an image") is None
