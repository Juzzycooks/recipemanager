"""Simple JSON API for external integrations (e.g., PantryTracker).

Provides read-only access to recipes for ingredient matching and suggestions.

Authentication: every /api/recipes request must send an X-API-Key header.
The expected key is the PANTRY_API_KEY env var when set; otherwise it is the
auto-generated key in DATA_DIR/.api_key (default /app/data/.api_key), created
with mode 0600 the first time it is needed. A missing or wrong key gets a 401.
A logged-in admin can read the key from GET /api/key (web session) to copy it
into PantryTracker; everyone else gets a 403.
"""

import hmac
import os
import secrets
from functools import wraps
from flask import Blueprint, jsonify, request, abort, current_app
from flask_login import current_user

from models import db, Recipe

api_bp = Blueprint("api", __name__, url_prefix="/api")


def _data_dir():
    return current_app.config.get("DATA_DIR") or os.environ.get("DATA_DIR", "/app/data")


def _get_api_key():
    """The PANTRY_API_KEY env var if set, else the key in DATA_DIR/.api_key
    (generated with mode 0600 on first use)."""
    env_key = os.environ.get("PANTRY_API_KEY", "")
    if env_key:
        return env_key

    data_dir = _data_dir()
    key_path = os.path.join(data_dir, ".api_key")
    if os.path.exists(key_path):
        with open(key_path, "r") as f:
            key = f.read().strip()
        if key:
            return key

    key = secrets.token_urlsafe(32)
    os.makedirs(data_dir, exist_ok=True)
    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(key)
    os.chmod(key_path, 0o600)  # the mode above is ignored if the file already existed
    return key


def _check_api_key(f):
    """Require an X-API-Key header matching _get_api_key(); 401 otherwise."""
    @wraps(f)
    def decorated(*args, **kwargs):
        provided = request.headers.get("X-API-Key", "")
        expected = _get_api_key()
        if not provided or not hmac.compare_digest(provided.encode(), expected.encode()):
            return jsonify({"error": "UNAUTHORIZED", "message": "Invalid or missing API key"}), 401
        return f(*args, **kwargs)
    return decorated


@api_bp.route("/key", methods=["GET"])
def show_api_key():
    """Show the API key to a logged-in admin (web session) for PantryTracker setup."""
    if not current_user.is_authenticated or not current_user.is_admin:
        abort(403)

    key = _get_api_key()
    return jsonify({"api_key": key, "usage": "Set this as RECIPEMANAGER_API_KEY in your PantryTracker container"})


@api_bp.route("/recipes", methods=["GET"])
@_check_api_key
def list_recipes():
    """List all recipes as JSON.
    
    Returns: [{id, title, ingredients, description, prep_time, cook_time, servings, image_url}]
    """
    recipes = Recipe.query.order_by(Recipe.title).all()
    return jsonify([
        {
            "id": r.id,
            "title": r.title,
            "ingredients": r.ingredients,
            "description": r.description,
            "prep_time": r.prep_time,
            "cook_time": r.cook_time,
            "servings": r.servings,
            "image_url": r.image_url,
        }
        for r in recipes
    ])


@api_bp.route("/recipes/<int:recipe_id>", methods=["GET"])
@_check_api_key
def get_recipe(recipe_id):
    """Get a single recipe by ID.
    
    Returns: {id, title, ingredients, instructions, description, prep_time, cook_time, servings, image_url}
    """
    recipe = Recipe.query.get_or_404(recipe_id)
    return jsonify({
        "id": recipe.id,
        "title": recipe.title,
        "ingredients": recipe.ingredients,
        "instructions": recipe.instructions,
        "description": recipe.description,
        "prep_time": recipe.prep_time,
        "cook_time": recipe.cook_time,
        "servings": recipe.servings,
        "image_url": recipe.image_url,
    })
