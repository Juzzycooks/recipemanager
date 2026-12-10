import secrets
from functools import wraps
from flask import Blueprint, render_template, redirect, url_for, flash, request, current_app
from flask_login import login_required, current_user, login_user
from models import db, User, Category, Recipe, Calculator, SiteSetting, revoke_all_access
from links import clean_http_url, clean_image_ref
from mailer import send_welcome_email
from routes.auth import find_user, needs_mfa_enrolment
import mfa
from mealie_import import (
    mealie_auth, mealie_get_recipes, mealie_get_recipe_detail, parse_mealie_recipe,
    download_mealie_image,
)
from nutrition import parse_calories, parse_source_nutrition, source_nutrition_json

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


def admin_required(f):
    @wraps(f)
    @login_required
    def decorated(*args, **kwargs):
        if not current_user.is_admin:
            flash("That page is for admins only. Ask an admin if you need something changed.", "error")
            return redirect(url_for("recipes.index"))
        if needs_mfa_enrolment(current_user):
            flash("This site needs admins to use two-step sign-in. Set it up below to reach the admin pages.", "error")
            return redirect(url_for("auth.profile", _anchor="mfa"))
        return f(*args, **kwargs)
    return decorated


@admin_bp.route("/")
@admin_required
def dashboard():
    users = User.query.order_by(User.created_at.desc()).all()
    categories = Category.query.order_by(Category.name).all()
    calculators = Calculator.query.order_by(Calculator.sort_order, Calculator.name).all()
    user_count = len(users)
    recipe_count = Recipe.query.count()
    remote_images = _remote_image_recipes().count()
    return render_template("admin/dashboard.html", users=users,
                           categories=categories, user_count=user_count,
                           recipe_count=recipe_count, calculators=calculators,
                           remote_image_count=remote_images)


def _remote_image_recipes():
    """Recipes whose picture is a link to another site (Mealie API links are unusable, so skipped)."""
    return Recipe.query.filter(
        db.or_(Recipe.image_url.like("http://%"), Recipe.image_url.like("https://%")),
        ~Recipe.image_url.like("%/api/media/recipes/%"))


@admin_bp.route("/localise-images", methods=["POST"])
@admin_required
def localise_images():
    """Keep our own copy of remote recipe pictures (in batches, so the request stays quick)."""
    from routes.recipes import _localise_remote_image
    BATCH = 25
    saved = failed = 0
    for recipe in _remote_image_recipes().order_by(Recipe.id).limit(BATCH).all():
        local = _localise_remote_image(recipe.image_url)
        if local:
            recipe.image_url = local
            saved += 1
        else:
            failed += 1
            recipe.image_url = ""  # the link is dead or blocked: better the monogram tile than a broken box
    db.session.commit()
    left = _remote_image_recipes().count()
    msg = f"Saved {saved} picture{'' if saved == 1 else 's'} to this server."
    if failed:
        msg += f" {failed} couldn't be downloaded (the site blocks it or the image is gone), so those recipes now show a letter tile."
    if left:
        msg += f" {left} more to go: run it again."
    flash(msg, "success")
    return redirect(url_for("admin.dashboard"))


# ── User Management ──

@admin_bp.route("/users/add", methods=["GET", "POST"])
@admin_required
def add_user():
    from routes.auth import is_valid_email
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip()
        is_admin = request.form.get("is_admin") == "on"
        gen_password = secrets.token_urlsafe(12)

        if not username:
            flash("Enter a username.", "error")
            return redirect(url_for("admin.add_user"))
        if email and not is_valid_email(email):
            flash("That email address doesn't look right. Check it for typos.", "error")
            return redirect(url_for("admin.add_user"))
        if find_user(username):
            flash("That username is taken. Try another.", "error")
            return redirect(url_for("admin.add_user"))

        user = User(username=username, email=email, is_admin=is_admin, must_change_password=True)
        user.set_password(gen_password)
        db.session.add(user)
        db.session.commit()

        email_sent = False
        if email:
            email_sent = send_welcome_email(email, username, gen_password)

        if email_sent:
            flash(f"User '{username}' created. Credentials emailed to {email}.", "success")
        else:
            flash(f"User '{username}' created. Temporary password: {gen_password}", "success")
        return redirect(url_for("admin.dashboard"))
    return render_template("admin/user_form.html", user=None)


@admin_bp.route("/users/<int:user_id>/edit", methods=["GET", "POST"])
@admin_required
def edit_user(user_id):
    from routes.auth import is_valid_email
    user = User.query.get_or_404(user_id)
    if request.method == "POST":
        user.username = request.form.get("username", "").strip() or user.username
        email = request.form.get("email", "").strip()
        if email and not is_valid_email(email):
            flash("That email address doesn't look right. Check it for typos.", "error")
            return redirect(url_for("admin.edit_user", user_id=user_id))
        user.email = email
        user.is_admin = request.form.get("is_admin") == "on"
        new_pass = request.form.get("new_password", "").strip()
        if new_pass:
            # Validate password strength
            if len(new_pass) < 8:
                flash("Password must be at least 8 characters.", "error")
                return redirect(url_for("admin.edit_user", user_id=user_id))
            if new_pass.isdigit() or new_pass.isalpha():
                flash("Password must contain both letters and numbers.", "error")
                return redirect(url_for("admin.edit_user", user_id=user_id))
            user.set_password(new_pass)
            user.must_change_password = user.id != current_user.id  # they choose their own at next sign-in
            revoke_all_access(user)  # signs them out of every browser and the app
        db.session.commit()
        if new_pass and user.id == current_user.id:
            login_user(user)  # keep this browser signed in
        flash(f"User '{user.username}' updated.", "success")
        return redirect(url_for("admin.dashboard"))
    return render_template("admin/user_form.html", user=user)


@admin_bp.route("/users/<int:user_id>/delete", methods=["POST"])
@admin_required
def delete_user(user_id):
    from models import ShoppingListItem
    user = User.query.get_or_404(user_id)
    if user.id == current_user.id:
        flash("You can't delete yourself.", "error")
        return redirect(url_for("admin.dashboard"))
    username = user.username
    # Shopping items have no ORM relationship — clean up explicitly
    ShoppingListItem.query.filter_by(user_id=user.id).delete()
    from households import leave
    leave(user)  # hand the household on (or remove it) before the account goes
    revoke_all_access(user)
    # ORM delete so cascades fire: the user's recipes (and those recipes'
    # ratings/comments/favorites/meal plans from ALL users), plus the user's
    # own ratings/comments/favorites/meal plans/cook logs/collections.
    db.session.delete(user)
    db.session.commit()
    flash(f"User '{username}' deleted.", "success")
    return redirect(url_for("admin.dashboard"))


def reset_mfa_for(admin, user, confirm, ip):
    """Turn off `user`'s two-step sign-in on behalf of `admin` (shared by the web page and the API).
    `confirm` is the admin's own authenticator code if they use two-step sign-in, otherwise their password.
    Failures count toward the sign-in limiter. Returns "ok", "self", "not_enabled", "limited",
    "wrong_code" or "wrong_password". On "ok" the user is signed out everywhere and the change committed."""
    from flask import current_app
    from routes.auth import _is_rate_limited, _record_attempt, recheck_password
    if user.id == admin.id:
        return "self"
    if not user.mfa_enabled:
        return "not_enabled"
    if _is_rate_limited(ip, admin.username):
        return "limited"
    if admin.mfa_enabled:
        if not mfa.check_second_factor(admin, confirm, allow_recovery=False):
            _record_attempt(ip, admin.username)
            return "wrong_code"
    else:
        result = recheck_password(admin, confirm, ip)  # counts a failure itself
        if result != "ok":
            return "limited" if result == "limited" else "wrong_password"
    mfa.disable(user)
    revoke_all_access(user)
    db.session.commit()
    current_app.logger.warning("Admin %r reset two-step sign-in for user %r (id %s)",
                               admin.username, user.username, user.id)
    return "ok"


@admin_bp.route("/users/<int:user_id>/reset-mfa", methods=["POST"])
@admin_required
def reset_user_mfa(user_id):
    """Turn off someone's two-step sign-in (a lost phone and no recovery codes). Needs the admin's own
    authenticator code, or their password if they don't use two-step sign-in themselves."""
    user = User.query.get_or_404(user_id)
    result = reset_mfa_for(current_user._get_current_object(), user, request.form.get("confirm", ""),
                           request.remote_addr or "unknown")
    if result == "ok":
        flash(f"Two-step sign-in reset for '{user.username}'. They've been signed out and can set it up again "
              "from their profile.", "success")
        return redirect(url_for("admin.dashboard"))
    flash({"self": "Turn your own two-step sign-in off on your profile page.",
           "not_enabled": f"'{user.username}' doesn't use two-step sign-in.",
           "limited": "Too many tries. Wait a few minutes, then try again.",
           "wrong_code": "That code didn't work. Enter the newest code from your authenticator app.",
           "wrong_password": "That isn't your password. Try again."}[result], "error")
    return redirect(url_for("admin.edit_user", user_id=user.id))


# ── Category Management ──

@admin_bp.route("/categories/add", methods=["POST"])
@admin_required
def add_category():
    name = request.form.get("name", "").strip()
    if not name:
        flash("Give the category a name.", "error")
    elif Category.query.filter_by(name=name).first():
        flash("That category already exists.", "error")
    else:
        db.session.add(Category(name=name))
        db.session.commit()
        flash(f"Category '{name}' added.", "success")
    return redirect(url_for("admin.dashboard"))


@admin_bp.route("/categories/<int:cat_id>/delete", methods=["POST"])
@admin_required
def delete_category(cat_id):
    cat = Category.query.get_or_404(cat_id)
    db.session.delete(cat)
    db.session.commit()
    flash(f"Category '{cat.name}' deleted.", "success")
    return redirect(url_for("admin.dashboard"))


# ── Mealie Import ──

@admin_bp.route("/mealie", methods=["GET", "POST"])
@admin_required
def mealie_import_page():
    from flask import current_app
    
    if request.method == "POST":
        base_url = request.form.get("mealie_url", "").strip().rstrip("/")
        email = request.form.get("mealie_email", "").strip()
        password = request.form.get("mealie_password", "")

        if not base_url or not email or not password:
            flash("Fill in all the Mealie connection fields first.", "error")
            return redirect(url_for("admin.mealie_import_page"))

        try:
            token = mealie_auth(base_url, email, password)
        except Exception as e:
            flash(f"Mealie auth failed: {e}", "error")
            return redirect(url_for("admin.mealie_import_page"))

        # Setup uploads directory for images
        data_dir = current_app.config.get("DATA_DIR", os.environ.get("DATA_DIR", "/app/data"))
        uploads_dir = os.path.join(data_dir, "uploads")
        os.makedirs(uploads_dir, exist_ok=True)

        imported = bad_images = 0
        page = 1
        while True:
            items, total = mealie_get_recipes(base_url, token, page=page, per_page=50)
            if not items:
                break
            for item in items:
                slug = item.get("slug", "")
                if not slug:
                    continue
                try:
                    detail = mealie_get_recipe_detail(base_url, token, slug)
                    parsed = parse_mealie_recipe(detail, base_url)
                    
                    # Download image locally instead of using URL
                    recipe_id = detail.get("id", "")
                    local_image, rejected = download_mealie_image(base_url, token, recipe_id, uploads_dir)
                    if rejected:
                        bad_images += 1
                    
                    recipe = Recipe(
                        title=parsed["title"],
                        description=parsed["description"],
                        ingredients=parsed["ingredients"],
                        instructions=parsed["instructions"],
                        prep_time=parsed["prep_time"],
                        cook_time=parsed["cook_time"],
                        servings=parsed["servings"],
                        source_url=clean_http_url(parsed["source_url"])[:500],
                        image_url=local_image,  # Store local filename
                        user_id=current_user.id,
                    )
                    # Assign categories
                    for cat_name in parsed.get("categories", []):
                        cat = Category.query.filter_by(name=cat_name).first()
                        if not cat:
                            cat = Category(name=cat_name)
                            db.session.add(cat)
                            db.session.flush()
                        recipe.categories.append(cat)
                    db.session.add(recipe)
                    imported += 1
                except Exception:
                    continue
            page += 1
            if (page - 1) * 50 >= total:
                break

        db.session.commit()
        msg = f"Imported {imported} recipes from Mealie."
        if bad_images:
            msg += (f" Skipped {bad_images} picture(s) that weren't valid images or were too large;"
                    " those recipes were imported without one.")
        flash(msg, "success")
        return redirect(url_for("admin.dashboard"))

    return render_template("admin/mealie_import.html")


# ── Calculator Management ──

@admin_bp.route("/calculators/add", methods=["GET", "POST"])
@admin_required
def add_calculator():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        url = request.form.get("url", "").strip()
        description = request.form.get("description", "").strip()
        icon = request.form.get("icon", "🧮").strip() or "🧮"
        sort_order = request.form.get("sort_order", type=int) or 0

        if not name or not url:
            flash("Enter both a name and a web address.", "error")
            return redirect(url_for("admin.add_calculator"))
        url = clean_http_url(url)
        if not url:
            flash("The web address has to start with http:// or https://.", "error")
            return redirect(url_for("admin.add_calculator"))

        calc = Calculator(name=name, url=url, description=description,
                          icon=icon, sort_order=sort_order)
        db.session.add(calc)
        db.session.commit()
        flash(f"Calculator '{name}' added.", "success")
        return redirect(url_for("admin.dashboard"))
    return render_template("admin/calculator_form.html", calc=None)


@admin_bp.route("/calculators/<int:calc_id>/edit", methods=["GET", "POST"])
@admin_required
def edit_calculator(calc_id):
    calc = Calculator.query.get_or_404(calc_id)
    if request.method == "POST":
        calc.name = request.form.get("name", "").strip() or calc.name
        new_url = request.form.get("url", "").strip()
        if new_url:
            if not clean_http_url(new_url):
                flash("The web address has to start with http:// or https://.", "error")
                return redirect(url_for("admin.edit_calculator", calc_id=calc.id))
            calc.url = clean_http_url(new_url)[:500]
        calc.description = request.form.get("description", "").strip()
        calc.icon = request.form.get("icon", "🧮").strip() or "🧮"
        calc.sort_order = request.form.get("sort_order", type=int) or 0
        db.session.commit()
        flash(f"Calculator '{calc.name}' updated.", "success")
        return redirect(url_for("admin.dashboard"))
    return render_template("admin/calculator_form.html", calc=calc)


@admin_bp.route("/calculators/<int:calc_id>/delete", methods=["POST"])
@admin_required
def delete_calculator(calc_id):
    calc = Calculator.query.get_or_404(calc_id)
    db.session.delete(calc)
    db.session.commit()
    flash(f"Calculator '{calc.name}' deleted.", "success")
    return redirect(url_for("admin.dashboard"))


# ── Site Settings ──

import os
from images import save_uploaded_image, delete_image, is_valid_image_bytes, UPLOAD_NAME_RE

# SVG removed: inline-served SVGs can contain scripts (stored XSS)
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp'}

def _allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def _set_setting(key, value):
    setting = SiteSetting.query.filter_by(key=key).first()
    if setting:
        setting.value = value
    else:
        setting = SiteSetting(key=key, value=value)
        db.session.add(setting)
    db.session.commit()


@admin_bp.route("/settings", methods=["GET", "POST"])
@admin_required
def settings():
    from flask import current_app
    data_dir = current_app.config.get("DATA_DIR", os.environ.get("DATA_DIR", "/app/data"))
    uploads_dir = os.path.join(data_dir, "uploads")
    os.makedirs(uploads_dir, exist_ok=True)
    
    if request.method == "POST":
        site_name = request.form.get("site_name", "").strip()
        _set_setting("site_name", site_name)
        _set_setting("public_show_author", "1" if request.form.get("public_show_author") else "0")
        require_mfa = bool(request.form.get("require_admin_mfa"))
        mfa_ok = not (require_mfa and not current_user.mfa_enabled)
        if not mfa_ok:
            flash("Turn on two-step sign-in for your own account first (on your profile page), "
                  "then require it for admins.", "error")
        else:
            _set_setting("require_admin_mfa", "1" if require_mfa else "0")

        # Shopping: store label and search link ({q} = item name)
        store_name = request.form.get("store_name", "").strip()[:60]
        store_url = request.form.get("store_search_url", "").strip()
        if not store_name:
            store_name = "Woolworths" if store_url else ""
        store_ok = True
        if store_url and not (store_url.lower().startswith(("http://", "https://"))
                              and "{q}" in store_url and len(store_url) <= 500):
            flash("The store search link needs to start with http:// or https:// and include {q} where the item name goes. "
                  "Your previous link was kept.", "error")
            store_ok = False
        else:
            _set_setting("store_search_url", store_url)
            _set_setting("store_name", store_name)

        # Handle logo upload (content-verified, re-encoded, EXIF stripped)
        if "logo_file" in request.files:
            file = request.files["logo_file"]
            if file and file.filename and _allowed_file(file.filename):
                filename = save_uploaded_image(file, uploads_dir, prefix="logo",
                                               max_dim=600, make_thumb=False)
                if filename:
                    # Delete old logo if exists
                    old_logo = SiteSetting.query.filter_by(key="logo_file").first()
                    if old_logo and old_logo.value:
                        delete_image(uploads_dir, old_logo.value)
                    _set_setting("logo_file", filename)
                else:
                    flash("That file doesn't appear to be a valid image.", "error")

        # Handle logo removal
        if request.form.get("remove_logo") == "1":
            logo_setting = SiteSetting.query.filter_by(key="logo_file").first()
            if logo_setting and logo_setting.value:
                delete_image(uploads_dir, logo_setting.value)
                logo_setting.value = ""
                db.session.commit()
        
        if store_ok and mfa_ok:
            flash("Settings saved.", "success")
        else:
            flash("Your other settings were saved.", "success")
        return redirect(url_for("admin.settings"))
    
    logo_file = SiteSetting.query.filter_by(key="logo_file").first()
    site_name = SiteSetting.query.filter_by(key="site_name").first()
    from routes.shopping import _store_settings
    store_name, store_url = _store_settings()
    show_author = SiteSetting.query.filter_by(key="public_show_author").first()
    from routes.auth import admin_mfa_required
    return render_template("admin/settings.html", require_admin_mfa=admin_mfa_required(),
                           store_name=store_name, store_search_url=store_url,
                           public_show_author=bool(show_author and show_author.value == "1"),
                           logo_file=logo_file.value if logo_file else "",
                           site_name=site_name.value if site_name else "")


# Uploaded files are same-origin, so they must never render as a page: images only, no MIME
# sniffing, and a CSP that sandboxes anything opened directly.
UPLOAD_CSP = "default-src 'none'; img-src 'self'; sandbox"


def _may_see_upload(filename):
    """Signed in (browser session or API token), or a file that public pages show. With
    UPLOADS_REQUIRE_LOGIN=0 every file is public, as before (for iPhone app versions before 1.2.1,
    which fetch pictures without the token)."""
    from images import is_public_upload
    from routes.api_v1 import bearer_user
    if not current_app.config.get("UPLOADS_REQUIRE_LOGIN", True):
        return "public"
    if is_public_upload(filename):
        return "public"
    if current_user.is_authenticated or bearer_user() is not None:
        return "private"
    return None


@admin_bp.route("/uploads/<filename>")
def uploaded_file(filename):
    """Serve uploaded images (nothing else: an .html or .svg here would be stored XSS) to someone
    signed in, or to anyone when a shared page shows them. Others get 404 (not 401), so the
    response doesn't say whether a name exists."""
    from flask import send_from_directory, abort
    from images import IMAGE_EXTENSIONS
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in IMAGE_EXTENSIONS or filename.startswith("."):
        abort(404)
    access = _may_see_upload(filename)
    if access is None:
        abort(404)
    data_dir = current_app.config.get("DATA_DIR", os.environ.get("DATA_DIR", "/app/data"))
    uploads_dir = os.path.join(data_dir, "uploads")
    # Filenames are random per upload (never reused), so they are safe to cache long-term
    resp = send_from_directory(uploads_dir, filename, max_age=60 * 60 * 24 * 30)
    if access == "private":
        # Only the signed-in browser may keep it, never a shared cache such as a proxy
        resp.cache_control.public = False
        resp.cache_control.private = True
        resp.vary.update(("Cookie", "Authorization"))
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Content-Security-Policy"] = UPLOAD_CSP
    return resp


# ── Backup / Export / Import ──

import io
import json
import sqlite3
import zipfile
from datetime import datetime, timezone
from flask import send_file, current_app


def _export_payload():
    """Build the JSON-serialisable export of all recipes."""
    recipes = []
    for r in Recipe.query.order_by(Recipe.id).all():
        recipes.append({
            "title": r.title,
            "description": r.description or "",
            "ingredients": r.ingredients or "",
            "instructions": r.instructions or "",
            "prep_time": r.prep_time or "",
            "cook_time": r.cook_time or "",
            "servings": r.servings or "",
            "source_url": r.source_url or "",
            "image_url": r.image_url or "",
            "notes": r.notes or "",
            "source_nutrition": parse_source_nutrition(r.source_nutrition) if r.source_nutrition else None,
            "calories_per_serving": r.calories_per_serving,
            "categories": [c.name for c in r.categories],
            "author": r.author.username if r.author else "",
            "created_at": r.created_at.isoformat() if r.created_at else "",
        })
    return {
        "app": "RecipeManager",
        "version": 1,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "recipes": recipes,
    }


@admin_bp.route("/backup/export.json")
@admin_required
def export_json():
    """Download all recipes as JSON."""
    payload = json.dumps(_export_payload(), indent=2, ensure_ascii=False)
    buf = io.BytesIO(payload.encode("utf-8"))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return send_file(buf, mimetype="application/json", as_attachment=True,
                     download_name=f"recipes-export-{stamp}.json")


@admin_bp.route("/backup/export.zip")
@admin_required
def export_zip():
    """Download all recipes + uploaded images as a zip."""
    data_dir = current_app.config.get("DATA_DIR", os.environ.get("DATA_DIR", "/app/data"))
    uploads_dir = os.path.join(data_dir, "uploads")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("recipes.json",
                    json.dumps(_export_payload(), indent=2, ensure_ascii=False))
        if os.path.isdir(uploads_dir):
            for name in os.listdir(uploads_dir):
                path = os.path.join(uploads_dir, name)
                if os.path.isfile(path):
                    zf.write(path, f"uploads/{name}")
    buf.seek(0)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return send_file(buf, mimetype="application/zip", as_attachment=True,
                     download_name=f"recipemanager-backup-{stamp}.zip")


@admin_bp.route("/backup/db")
@admin_required
def export_db():
    """Download a consistent SQLite snapshot (VACUUM INTO)."""
    data_dir = current_app.config.get("DATA_DIR", os.environ.get("DATA_DIR", "/app/data"))
    db_path = os.path.join(data_dir, "recipes.db")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    snap_path = os.path.join(data_dir, f"snapshot-{stamp}.db")
    try:
        conn = sqlite3.connect(db_path)
        conn.execute("VACUUM INTO ?", (snap_path,))
        conn.close()
        with open(snap_path, "rb") as f:
            buf = io.BytesIO(f.read())
        return send_file(buf, mimetype="application/x-sqlite3", as_attachment=True,
                         download_name=f"recipes-{stamp}.db")
    finally:
        if os.path.exists(snap_path):
            try:
                os.remove(snap_path)
            except OSError:
                pass


@admin_bp.route("/backup/import", methods=["POST"])
@admin_required
def import_backup():
    """Import recipes from a JSON or zip export. Recipes are assigned to the
    importing admin. Images are restored if they don't already exist."""
    file = request.files.get("backup_file")
    if not file or not file.filename:
        flash("Please choose a backup file.", "error")
        return redirect(url_for("admin.dashboard"))

    data_dir = current_app.config.get("DATA_DIR", os.environ.get("DATA_DIR", "/app/data"))
    uploads_dir = os.path.join(data_dir, "uploads")
    os.makedirs(uploads_dir, exist_ok=True)

    payload = None
    restored_images = rejected_images = 0
    try:
        if file.filename.lower().endswith(".zip"):
            zf = zipfile.ZipFile(file.stream)
            with zf.open("recipes.json") as jf:
                payload = json.load(jf)
            for info in zf.infolist():
                if info.is_dir() or not info.filename.startswith("uploads/"):
                    continue
                name = info.filename[len("uploads/"):]
                # Only names this app generates (no subfolders, dots or other extensions), and only
                # real images: a crafted backup can't plant pages or scripts in the public uploads.
                if not UPLOAD_NAME_RE.match(name) or info.file_size > 20 * 1024 * 1024:
                    rejected_images += 1
                    continue
                dest = os.path.join(uploads_dir, name)
                if os.path.exists(dest):
                    continue
                with zf.open(info) as src:
                    data = src.read(20 * 1024 * 1024 + 1)
                if len(data) > 20 * 1024 * 1024 or not is_valid_image_bytes(data, name.rsplit(".", 1)[1]):
                    rejected_images += 1
                    continue
                with open(dest, "wb") as out:
                    out.write(data)
                restored_images += 1
        else:
            payload = json.load(file.stream)
    except (zipfile.BadZipFile, json.JSONDecodeError, KeyError, UnicodeDecodeError):
        flash("That doesn't look like a valid backup file.", "error")
        return redirect(url_for("admin.dashboard"))

    if not isinstance(payload, dict) or not isinstance(payload.get("recipes"), list):
        flash("That backup file isn't in a format we recognise. Use one exported from this app.", "error")
        return redirect(url_for("admin.dashboard"))

    # Skip exact-title duplicates to make re-imports safe
    existing_titles = {r.title for r in Recipe.query.with_entities(Recipe.title).all()}
    imported = skipped = 0
    for entry in payload["recipes"]:
        if not isinstance(entry, dict):
            continue
        title = str(entry.get("title", "")).strip()
        if not title:
            continue
        if title in existing_titles:
            skipped += 1
            continue
        recipe = Recipe(
            title=title[:200],
            description=str(entry.get("description", "")),
            ingredients=str(entry.get("ingredients", "")),
            instructions=str(entry.get("instructions", "")),
            prep_time=str(entry.get("prep_time", ""))[:50],
            cook_time=str(entry.get("cook_time", ""))[:50],
            servings=str(entry.get("servings", ""))[:50],
            # Only http(s) links and plain uploads filenames: a crafted backup can't plant javascript: links
            source_url=clean_http_url(str(entry.get("source_url", "")))[:500],
            image_url=clean_image_ref(str(entry.get("image_url", "")))[:500],
            notes=str(entry.get("notes", "")),
            source_nutrition=source_nutrition_json(entry.get("source_nutrition")),
            calories_per_serving=parse_calories(entry.get("calories_per_serving"))[1],
            user_id=current_user.id,
        )
        for cat_name in entry.get("categories", []) or []:
            cat_name = str(cat_name).strip()[:100]
            if not cat_name:
                continue
            cat = Category.query.filter_by(name=cat_name).first()
            if not cat:
                cat = Category(name=cat_name)
                db.session.add(cat)
                db.session.flush()
            recipe.categories.append(cat)
        db.session.add(recipe)
        existing_titles.add(title)
        imported += 1

    db.session.commit()
    msg = f"Imported {imported} recipe(s)."
    if skipped:
        msg += f" Skipped {skipped} duplicate(s)."
    if restored_images:
        msg += f" Restored {restored_images} image(s)."
    if rejected_images:
        msg += f" Skipped {rejected_images} file(s) that weren't valid images."
    flash(msg, "success")
    return redirect(url_for("admin.dashboard"))
