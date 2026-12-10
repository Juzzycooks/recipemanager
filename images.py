"""Image upload processing: content verification, resizing, EXIF stripping,
and thumbnail generation (Pillow)."""
import io
import os
import re
import uuid

from PIL import Image, UnidentifiedImageError

MAX_DIMENSION = 1600   # main image long edge
THUMB_DIMENSION = 480  # thumbnail long edge

# Hard cap on decoded image size (F-10). Set on Pillow globally so anything
# importing this module (ocr.py too) gets the same decompression-bomb limit.
MAX_IMAGE_PIXELS = 40_000_000
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
MAX_GIF_FRAMES = 500   # animated GIFs are stored raw, so cap their length

# Pillow format -> (extension, save kwargs)
_FORMATS = {
    "JPEG": ("jpg", {"quality": 85, "optimize": True}),
    "PNG": ("png", {"optimize": True}),
    "WEBP": ("webp", {"quality": 85}),
    "GIF": ("gif", {}),
}


# Names the app gives stored images (save_uploaded_image, the Mealie import and collection
# covers), with an optional thumb_ twin. Backup restores accept nothing else.
UPLOAD_NAME_RE = re.compile(r"^(thumb_)?(recipe|cook|logo|cover)_[0-9a-f]{12}\.(jpg|jpeg|png|webp|gif)\Z")
# A recipe's own picture: the only stored name a user may put in Recipe.image_url. Naming a
# logo, cover or cook photo there would let the trash purge delete someone else's file.
RECIPE_IMAGE_RE = re.compile(r"^recipe_[0-9a-f]{12}\.(jpg|jpeg|png|webp|gif)\Z")

# Extensions /admin/uploads will serve, and the Pillow formats each may hold
IMAGE_EXTENSIONS = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "webp": "WEBP", "gif": "GIF"}


def is_valid_image_bytes(data, ext):
    """True if `data` decodes as an image of the format its extension claims, within the size
    limits (header size check before verify(), so a decompression bomb is refused cheaply)."""
    expected = IMAGE_EXTENSIONS.get((ext or "").lower())
    if not expected:
        return False
    try:
        img = Image.open(io.BytesIO(data))
        width, height = img.size
        if width * height > MAX_IMAGE_PIXELS:
            return False
        if (img.format or "").upper() != expected:
            return False
        if expected == "GIF" and getattr(img, "n_frames", 1) > MAX_GIF_FRAMES:
            return False
        img.verify()
    except Image.DecompressionBombError:
        return False
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        return False
    return True


def save_uploaded_image(file_storage, uploads_dir, prefix="recipe",
                        max_dim=MAX_DIMENSION, make_thumb=True):
    """Verify, sanitise and save an uploaded image.

    - Verifies the file really is an image (content, not just extension)
    - Re-encodes to strip EXIF/metadata
    - Resizes to max_dim on the long edge
    - Writes a thumb_<name> alongside (skipped for animated GIFs)

    Returns the saved filename, or "" if the file is missing/invalid.
    """
    if not file_storage or not file_storage.filename:
        return ""
    os.makedirs(uploads_dir, exist_ok=True)

    try:
        img = Image.open(file_storage.stream)
        # Header-only size check before anything decodes pixel data
        width, height = img.size
        if width * height > MAX_IMAGE_PIXELS:
            return ""
        img.verify()  # cheap integrity check
        file_storage.stream.seek(0)
        img = Image.open(file_storage.stream)  # reopen after verify()
        img.load()
    except Image.DecompressionBombError:  # not an OSError subclass
        return ""
    except (UnidentifiedImageError, OSError, ValueError):
        return ""

    fmt = (img.format or "").upper()
    if fmt not in _FORMATS:
        return ""
    ext, save_kwargs = _FORMATS[fmt]
    filename = f"{prefix}_{uuid.uuid4().hex[:12]}.{ext}"
    filepath = os.path.join(uploads_dir, filename)

    n_frames = getattr(img, "n_frames", 1) if fmt == "GIF" else 1
    if n_frames > MAX_GIF_FRAMES:
        return ""
    animated = n_frames > 1
    try:
        if animated:
            # Re-encoding would lose animation; save raw bytes (already
            # verified as a real GIF). GIFs carry no EXIF.
            file_storage.stream.seek(0)
            with open(filepath, "wb") as f:
                f.write(file_storage.stream.read())
        else:
            out = img
            if fmt == "JPEG" and out.mode not in ("RGB", "L"):
                out = out.convert("RGB")
            out.thumbnail((max_dim, max_dim))  # no-op if already smaller
            # Re-save without the exif kwarg -> metadata stripped
            out.save(filepath, format=fmt, **save_kwargs)

        if make_thumb and not animated:
            thumb = img.copy()
            if fmt == "JPEG" and thumb.mode not in ("RGB", "L"):
                thumb = thumb.convert("RGB")
            thumb.thumbnail((THUMB_DIMENSION, THUMB_DIMENSION))
            thumb.save(os.path.join(uploads_dir, f"thumb_{filename}"),
                       format=fmt, **save_kwargs)
    except OSError:
        # Clean up partial writes
        for p in (filepath, os.path.join(uploads_dir, f"thumb_{filename}")):
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        return ""

    return filename


def delete_image(uploads_dir, filename):
    """Remove an uploaded image and its thumbnail if present."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return
    for name in (filename, f"thumb_{filename}"):
        path = os.path.join(uploads_dir, name)
        if os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass


def image_in_use(filename):
    """True if any recipe, collection cover, cook-log photo or the site logo names this file."""
    from models import Collection, CookLog, Recipe, SiteSetting
    if not filename:
        return False
    return bool(Recipe.query.filter_by(image_url=filename).first()
                or Collection.query.filter_by(cover_image=filename).first()
                or CookLog.query.filter_by(photo=filename).first()
                or SiteSetting.query.filter_by(key="logo_file", value=filename).first())


def is_public_upload(filename):
    """True if pages anyone can open show this file: the site logo, the picture of a shared recipe,
    and the cover and recipe pictures of a shared collection (recipes linked by category too).
    Thumbnails follow their picture."""
    from models import Collection, Recipe, SiteSetting
    name = filename[len("thumb_"):] if filename.startswith("thumb_") else filename
    if not name:
        return False
    if SiteSetting.query.filter_by(key="logo_file", value=name).first():
        return True
    shared = Collection.live().filter(Collection.share_token.isnot(None), Collection.share_token != "")
    if shared.filter(Collection.cover_image == name).first():
        return True
    for recipe in Recipe.query.filter_by(image_url=name).all():
        if recipe.share_token:
            return True
        collections = list(recipe.collections)
        for category in recipe.categories:
            collections.extend(category.linked_collections)
        if any(c.share_token and c.deleted_at is None for c in collections):
            return True
    return False
