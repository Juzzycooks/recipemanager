import io
import logging

import requests

log = logging.getLogger(__name__)


REQUEST_TIMEOUT = 15  # seconds — prevents a dead Mealie host hanging a worker


def validate_mealie_url(base_url):
    """Mealie usually lives on the LAN, so private IPs are allowed —
    but only http(s) schemes, and this is admin-only at the route level."""
    from urllib.parse import urlparse
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Mealie URL must start with http:// or https://")


def mealie_auth(base_url, email, password):
    """Authenticate with Mealie and return a bearer token."""
    validate_mealie_url(base_url)
    resp = requests.post(
        f"{base_url.rstrip('/')}/api/auth/token",
        data={"username": email, "password": password, "grant_type": ""},
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    return resp.json()["access_token"]


def mealie_get_recipes(base_url, token, page=1, per_page=50):
    """Fetch a page of recipe summaries from Mealie."""
    resp = requests.get(
        f"{base_url.rstrip('/')}/api/recipes",
        params={"page": page, "perPage": per_page},
        headers={"Authorization": f"Bearer {token}"},
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()
    return data.get("items", []), data.get("total", 0)


def mealie_get_recipe_detail(base_url, token, slug):
    """Fetch full recipe detail by slug."""
    resp = requests.get(
        f"{base_url.rstrip('/')}/api/recipes/{slug}",
        headers={"Authorization": f"Bearer {token}"},
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    return resp.json()


MAX_IMAGE_BYTES = 15 * 1024 * 1024  # a recipe photo; anything bigger is refused before Pillow sees it


def download_mealie_image(base_url, token, recipe_id, uploads_dir):
    """Download a recipe's picture from Mealie and store it like any upload: Pillow checks it is a real image within
    the size limits, then it is re-encoded (metadata stripped, resized, thumbnail made).

    Returns (filename, rejected). filename is "" when nothing was stored; rejected is True when Mealie sent something
    that isn't a usable image (too large, not an image, a decompression bomb) rather than just having no picture.
    Mealie usually lives on the LAN, so this can't use security.safe_get (which refuses private addresses); it
    streams with its own size cap and doesn't follow redirects, so the token is only ever sent to the Mealie host."""
    from werkzeug.datastructures import FileStorage
    from images import save_uploaded_image
    if not recipe_id:
        return "", False
    image_url = f"{base_url.rstrip('/')}/api/media/recipes/{recipe_id}/images/original.webp"
    try:
        with requests.get(image_url, headers={"Authorization": f"Bearer {token}"}, timeout=30,
                          stream=True, allow_redirects=False) as resp:
            if resp.status_code != 200:
                return "", False  # no picture for this recipe
            declared = resp.headers.get("Content-Length", "")
            if declared.isdigit() and int(declared) > MAX_IMAGE_BYTES:
                log.warning("Mealie picture for %s skipped: %s bytes is too large", recipe_id, declared)
                return "", True
            data = bytearray()
            for chunk in resp.iter_content(64 * 1024):
                data += chunk
                if len(data) > MAX_IMAGE_BYTES:
                    log.warning("Mealie picture for %s skipped: larger than %s bytes", recipe_id, MAX_IMAGE_BYTES)
                    return "", True
    except requests.RequestException as e:
        log.warning("Mealie picture for %s couldn't be downloaded: %s", recipe_id, e)
        return "", False
    filename = save_uploaded_image(FileStorage(stream=io.BytesIO(bytes(data)), filename="mealie-image"),
                                   uploads_dir, prefix="recipe")
    if not filename:
        log.warning("Mealie picture for %s skipped: not a valid image", recipe_id)
        return "", True
    return filename, False


def parse_mealie_recipe(data, base_url=""):
    """Convert a Mealie recipe JSON into our internal format."""
    # Ingredients: Mealie stores as list of objects with 'display' or 'note'
    ingredients = []
    for ing in data.get("recipeIngredient", []):
        if isinstance(ing, dict):
            ingredients.append(ing.get("display") or ing.get("note", ""))
        else:
            ingredients.append(str(ing))

    # Instructions: list of objects with 'text'
    instructions = []
    for step in data.get("recipeInstructions", []):
        if isinstance(step, dict):
            instructions.append(step.get("text", ""))
        else:
            instructions.append(str(step))

    # Image URL
    image_url = ""
    slug = data.get("slug", "")
    recipe_id = data.get("id", "")
    if slug and base_url:
        image_url = f"{base_url.rstrip('/')}/api/media/recipes/{recipe_id}/images/original.webp"

    # Categories
    categories = []
    for cat in data.get("recipeCategory", []):
        if isinstance(cat, dict):
            categories.append(cat.get("name", ""))
        elif isinstance(cat, str):
            categories.append(cat)

    prep_time = data.get("prepTime") or ""
    cook_time = data.get("totalTime") or ""
    servings = data.get("recipeYield") or ""

    return {
        "title": data.get("name", "Imported Recipe"),
        "description": data.get("description", ""),
        "ingredients": "\n".join(filter(None, ingredients)),
        "instructions": "\n".join(filter(None, instructions)),
        "prep_time": prep_time,
        "cook_time": cook_time,
        "servings": servings,
        "image_url": image_url,
        "source_url": data.get("orgURL", ""),
        "categories": [c for c in categories if c],
    }
