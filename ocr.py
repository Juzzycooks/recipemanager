"""Text recognition for recipe photos and screenshots (Tesseract, runs locally).

Nothing leaves the server: images are OCR'd in-process and only the resulting
text is kept. Tesseract is installed in the Docker image; when it is missing
(local dev without it) `ocr_available()` is False and the UI says so.
"""
import io
import math
import shutil

from PIL import Image, ImageOps, ImageStat

# Importing images also sets Image.MAX_IMAGE_PIXELS to the shared cap
from images import MAX_IMAGE_PIXELS as MAX_PIXELS

MAX_IMAGES = 8
TESSERACT_TIMEOUT = 45  # seconds; must stay under gunicorn's 60 s worker timeout
_TOO_LARGE = "That image is too large to read; try a smaller screenshot."


class OcrError(Exception):
    """Raised with a user-presentable message."""


def ocr_available():
    if not shutil.which("tesseract"):
        return False
    try:
        import pytesseract  # noqa: F401
    except ImportError:
        return False
    return True


def _prepare(img):
    """Make a screenshot or phone photo friendlier to Tesseract."""
    img = ImageOps.exif_transpose(img)
    img = img.convert("L")
    # Small screenshots OCR badly: scale text up to a comfortable size
    # but never past MAX_PIXELS (a very narrow, tall image would otherwise
    # blow up to gigapixels).
    if img.width < 1400:
        scale = min(1600 / img.width,
                    math.sqrt(MAX_PIXELS / (img.width * img.height)))
        if scale > 1:
            img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
    # Dark-mode screenshots (light text on dark) confuse it: invert them
    if ImageStat.Stat(img).mean[0] < 110:
        img = ImageOps.invert(img)
    return ImageOps.autocontrast(img)


def image_to_text(data: bytes) -> str:
    import pytesseract

    try:
        img = Image.open(io.BytesIO(data))
        # Header-only size check before any pixel data is decoded
        if img.width * img.height > MAX_PIXELS:
            raise OcrError(_TOO_LARGE)
        img.load()
    except OcrError:
        raise
    except Image.DecompressionBombError:  # not an OSError subclass
        raise OcrError(_TOO_LARGE)
    except Exception:
        raise OcrError("That file isn't a readable image.")
    prepared = _prepare(img)
    text = pytesseract.image_to_string(prepared, config="--oem 1 --psm 4",
                                       timeout=TESSERACT_TIMEOUT)
    if len(text.strip()) < 20:
        text = pytesseract.image_to_string(prepared, config="--oem 1 --psm 6",
                                           timeout=TESSERACT_TIMEOUT)
    return text.strip()


def images_to_text(blobs):
    """OCR several images (e.g. a recipe split over multiple screenshots) in order."""
    if not ocr_available():
        raise OcrError("Photo import needs Tesseract, which isn't installed on this server.")
    if not blobs:
        raise OcrError("No images were uploaded.")
    if len(blobs) > MAX_IMAGES:
        raise OcrError(f"Please upload at most {MAX_IMAGES} images at a time.")
    parts = [image_to_text(b) for b in blobs]
    return "\n".join(p for p in parts if p)
