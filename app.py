import ipaddress
import os
import secrets
from contextlib import contextmanager
from datetime import timedelta
from flask import Flask, url_for, g, request
from flask_login import LoginManager
from flask_wtf.csrf import CSRFProtect
from models import db, User, SiteSetting

csrf = CSRFProtect()

# The name shown wherever the admin has not set one (Admin → Site settings).
APP_NAME = "Spoonmate"


@contextmanager
def _startup_lock(data_dir):
    """Let one process at a time do first-run setup. Gunicorn starts several workers at once,
    and on an empty data folder they would race to write the secret key and create tables."""
    try:
        import fcntl
    except ImportError:  # not on Unix: nothing to coordinate with
        yield
        return
    with open(os.path.join(data_dir, ".startup.lock"), "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


class TrustedProxyFix:
    """Apply ProxyFix (X-Forwarded-For and -Proto, one hop) only to requests whose peer address
    is in `networks`; any other request keeps its real peer address and scheme.
    `networks=None` trusts every peer (the deprecated TRUSTED_PROXY=1 behaviour)."""

    def __init__(self, wsgi_app, networks):
        from werkzeug.middleware.proxy_fix import ProxyFix
        self.wsgi_app = wsgi_app
        self.networks = networks
        self.proxied = ProxyFix(wsgi_app, x_for=1, x_proto=1, x_host=0)

    def is_trusted(self, remote_addr):
        if self.networks is None:
            return True
        try:
            ip = ipaddress.ip_address((remote_addr or "").split("%", 1)[0])
        except ValueError:
            return False
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return any(ip in net for net in self.networks)

    def __call__(self, environ, start_response):
        if self.is_trusted(environ.get("REMOTE_ADDR")):
            return self.proxied(environ, start_response)
        return self.wsgi_app(environ, start_response)


def _trusted_proxy_networks(logger):
    """Proxy trust from the env as (enabled, networks); networks None means any peer."""
    raw = os.environ.get("TRUSTED_PROXY_IPS", "").strip()
    legacy = os.environ.get("TRUSTED_PROXY", "").lower() in ("1", "true", "yes")
    if raw:
        networks = []
        for item in raw.split(","):
            item = item.strip()
            if not item:
                continue
            try:
                networks.append(ipaddress.ip_network(item, strict=False))
            except ValueError:
                logger.warning("TRUSTED_PROXY_IPS: ignoring %r (not an IP address or CIDR)", item)
        if not networks:
            logger.warning("TRUSTED_PROXY_IPS has no valid entries; forwarded headers will be ignored")
            return False, []
        if legacy:
            logger.warning("TRUSTED_PROXY is ignored because TRUSTED_PROXY_IPS is set")
        return True, networks
    if legacy:
        logger.warning("TRUSTED_PROXY=1 trusts X-Forwarded-For from any client and is deprecated. "
                       "Set TRUSTED_PROXY_IPS to your reverse proxy's IP or subnet instead.")
        return True, None
    return False, []


def create_app():
    app = Flask(__name__)

    # ── Data directory ──
    data_dir = os.environ.get("DATA_DIR", "/app/data")
    os.makedirs(data_dir, exist_ok=True)

    # ── Secret key: env > persisted file > auto-generate ──
    secret_file = os.path.join(data_dir, ".secret_key")
    secret_key = os.environ.get("FLASK_SECRET_KEY", "")
    if not secret_key or secret_key == "change-me-in-production":
        with _startup_lock(data_dir):
            if os.path.exists(secret_file):
                with open(secret_file) as f:
                    secret_key = f.read().strip()
            if not secret_key:
                secret_key = secrets.token_hex(32)
                with open(secret_file, "w") as f:
                    f.write(secret_key)
                os.chmod(secret_file, 0o600)

    app.config["SECRET_KEY"] = secret_key
    app.config["DATA_DIR"] = data_dir
    app.config["SETUP_CODE"] = os.environ.get("SETUP_CODE", "").strip()
    # Pictures in /admin/uploads need a sign-in unless a shared page shows them. Set 0 to serve every
    # picture to anyone (iPhone app versions before 1.2.1 don't send their token with pictures).
    app.config["UPLOADS_REQUIRE_LOGIN"] = os.environ.get("UPLOADS_REQUIRE_LOGIN", "1").strip().lower() \
        not in ("0", "false", "no")
    app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{data_dir}/recipes.db"
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    # ── Request limits ──
    # Caps uploads (images/PDFs/backup zips); prevents disk/memory DoS
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024  # 64 MB (backup imports)

    # ── Reverse proxy support (opt-in) ──
    # TRUSTED_PROXY_IPS: comma-separated IPs/CIDRs of the reverse proxy (e.g. NPM on the shared
    # Docker network). X-Forwarded-For/-Proto are honoured only from those peers, so a client that
    # reaches the app directly can't pick its own IP. X-Forwarded-Host is never trusted.
    trust_proxy, proxy_networks = _trusted_proxy_networks(app.logger)
    if trust_proxy:
        app.wsgi_app = TrustedProxyFix(app.wsgi_app, proxy_networks)

    # ── Public URL (recommended when exposed) ──
    # PUBLIC_URL=https://recipes.example.com pins emailed and shared links to that origin and
    # makes Flask reject any other Host header with 400. ALLOWED_HOSTS adds extra names
    # (comma-separated, e.g. a LAN hostname or IP). localhost and 127.0.0.1 stay allowed so the
    # container healthcheck keeps working. Unset: links follow the request's Host as before.
    public_url = os.environ.get("PUBLIC_URL", "").strip()
    if public_url:
        from links import parse_public_url
        scheme, public_host, public_origin = parse_public_url(public_url)
        app.config["PUBLIC_URL"] = public_origin
        app.config["PREFERRED_URL_SCHEME"] = scheme
        extra_hosts = [h.strip().lower() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()]
        app.config["TRUSTED_HOSTS"] = list(dict.fromkeys([public_host, "localhost", "127.0.0.1", *extra_hosts]))
    else:
        app.config["PUBLIC_URL"] = ""
        app.logger.warning("PUBLIC_URL is not set: password-reset and share links are built from the "
                           "request's Host header. Set PUBLIC_URL=https://your.domain when the site is public.")
    if not trust_proxy:
        app.logger.warning("TRUSTED_PROXY_IPS is not set: behind a reverse proxy every visitor shares the "
                           "proxy's address, so the sign-in limit for one blocks everyone. Set it to the proxy's IP.")

    # ── Session security ──
    # COOKIE_SECURE=1 sends cookies over HTTPS only. Unset, it follows PUBLIC_URL: on for an
    # https:// address, off otherwise. COOKIE_SECURE=0 turns it off (e.g. also used over plain LAN http).
    cookie_env = os.environ.get("COOKIE_SECURE", "").strip().lower()
    if cookie_env:
        cookie_secure = cookie_env in ("1", "true", "yes")
    else:
        cookie_secure = app.config["PUBLIC_URL"].startswith("https://")
    app.config["SESSION_COOKIE_SECURE"] = cookie_secure
    app.config["REMEMBER_COOKIE_SECURE"] = cookie_secure
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["REMEMBER_COOKIE_HTTPONLY"] = True
    app.config["REMEMBER_COOKIE_DURATION"] = timedelta(days=14)
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=7)

    # ── SMTP config (all optional) ──
    app.config["SMTP_HOST"] = os.environ.get("SMTP_HOST", "")
    app.config["SMTP_PORT"] = int(os.environ.get("SMTP_PORT", "587"))
    app.config["SMTP_USER"] = os.environ.get("SMTP_USER", "")
    app.config["SMTP_PASS"] = os.environ.get("SMTP_PASS", "")
    app.config["SMTP_FROM"] = os.environ.get("SMTP_FROM", "")
    app.config["SMTP_TLS"] = os.environ.get("SMTP_TLS", "true").lower() == "true"

    # Static files: cache for an hour (tokens.css is version-stamped, sw.js is served no-cache below)
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = timedelta(hours=1)

    db.init_app(app)
    csrf.init_app(app)

    login_manager = LoginManager()
    login_manager.login_view = "auth.login"
    login_manager.session_protection = "strong"
    login_manager.init_app(app)

    @login_manager.user_loader
    def load_user(user_id):
        # Session ids are "<id>:<session_version>" (User.get_id). A bare id is from before
        # session revocation and is refused, so those browsers sign in once more.
        uid, sep, version = (user_id or "").partition(":")
        if not sep or not uid.isdigit() or not version.isdigit():
            return None
        user = db.session.get(User, int(uid))
        if user is None or (user.session_version or 1) != int(version):
            return None
        return user

    from routes.auth import auth_bp
    from routes.recipes import recipes_bp
    from routes.admin import admin_bp
    from routes.calculators import calc_bp
    from routes.shopping import shopping_bp
    from routes.mealplan import mealplan_bp
    from routes.collections import collections_bp
    from routes.api import api_bp
    from routes.extras import extras_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(recipes_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(calc_bp)
    app.register_blueprint(shopping_bp)
    app.register_blueprint(mealplan_bp)
    app.register_blueprint(collections_bp)
    app.register_blueprint(api_bp)
    app.register_blueprint(extras_bp)

    from routes import api_v1
    api_v1.init_app(app, csrf)

    @app.after_request
    def set_security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        # No page uses the camera, mic, location, payments or USB (photo import is a plain file input)
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
        # CSP: fonts and scripts are all self-hosted. Inline scripts and styles are still needed
        # (templates and the Extras pages use them). frame-ancestors is 'self', not 'none',
        # because Extras and calculators frame the app's own pages.
        csp = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; "
            "font-src 'self'; "
            "img-src 'self' https: data:; "
            "frame-src 'self' https:; "
            "connect-src 'self'; "
            "base-uri 'self'; "
            "form-action 'self'; "
            "frame-ancestors 'self'; "
            "object-src 'none'"
        )
        # A view may set a stricter policy of its own (uploads do); keep it
        response.headers.setdefault("Content-Security-Policy", csp)
        # HSTS: browsers only honour it on an HTTPS response, so it is harmless on LAN http.
        # No includeSubDomains: other names under the same domain may not have certificates.
        if request.is_secure or app.config["PUBLIC_URL"].startswith("https://"):
            response.headers.setdefault("Strict-Transport-Security", "max-age=15552000")
        return response

    _COMPRESSIBLE = ("text/html", "text/css", "text/plain", "application/javascript",
                     "application/json", "text/javascript", "image/svg+xml")

    @app.after_request
    def gzip_response(response):
        """Gzip text responses (HTML carries ~10KB of inline CSS per page).
        Skips streamed/file responses, small bodies and clients without gzip."""
        import gzip
        if (response.direct_passthrough or response.status_code < 200 or response.status_code in (204, 304)
                or "Content-Encoding" in response.headers
                or "gzip" not in request.headers.get("Accept-Encoding", "")
                or (response.mimetype or "") not in _COMPRESSIBLE):
            return response
        data = response.get_data()
        if len(data) < 1024:
            return response
        response.set_data(gzip.compress(data, compresslevel=6))
        response.headers["Content-Encoding"] = "gzip"
        response.headers["Content-Length"] = str(len(response.get_data()))
        response.headers.add("Vary", "Accept-Encoding")
        if response.headers.get("ETag") and not response.headers["ETag"].endswith('-gzip"'):
            response.headers["ETag"] = response.headers["ETag"].rstrip('"') + '-gzip"'
        return response

    with app.app_context(), _startup_lock(data_dir):
        # Run migrations first (adds missing columns/tables to existing DB)
        from migrate import migrate
        migrate(f"{data_dir}/recipes.db")
        # Then create any remaining new tables
        db.create_all()
        if User.query.count() == 0:
            from routes.auth import setup_code
            app.logger.warning("No accounts yet. Open /setup and enter this setup code to create the "
                               "admin: %s (also in setup-code.txt in the data folder)", setup_code())

    @app.context_processor
    def inject_settings():
        def get_setting(key, default=""):
            # Load all settings once per request instead of one query per call
            if not hasattr(g, "_site_settings"):
                g._site_settings = {row.key: row.value for row in SiteSetting.query.all()}
            return g._site_settings.get(key, default)

        try:
            asset_v = int(max(
                os.path.getmtime(os.path.join(app.static_folder, d, n))
                for d in ("", "css", "js") if os.path.isdir(os.path.join(app.static_folder, d))
                for n in os.listdir(os.path.join(app.static_folder, d)) if n.endswith((".css", ".js"))))
        except (OSError, ValueError):
            asset_v = 0
        def app_name():
            return (get_setting("site_name", "") or "").strip() or APP_NAME

        from units import unit_ingredients
        return dict(get_setting=get_setting, app_name=app_name, asset_v=asset_v, unit_ingredients=unit_ingredients)

    from links import external_url, safe_href, site_root
    app.jinja_env.globals.update(external_url=external_url, site_root=site_root)
    app.jinja_env.filters["safe_href"] = safe_href

    @app.template_filter('recipe_image')
    def recipe_image_filter(image_url):
        """Convert image_url to proper URL - local file or external URL."""
        if not image_url:
            return ""
        # If it's already a full URL, return as-is (unless it's a broken Mealie URL)
        if image_url.startswith(('http://', 'https://', '//')):
            # Skip broken Mealie API URLs - they require auth and won't work
            if '/api/media/recipes/' in image_url:
                return ""
            return image_url
        # If it starts with /, it's already an absolute path
        if image_url.startswith('/'):
            return image_url
        # Otherwise it's a local filename in uploads
        return f"/admin/uploads/{image_url}"

    @app.route("/sw.js")
    def service_worker():
        """Serve the service worker from the root so its scope covers '/'
        (a SW under /static/ could only control /static/)."""
        from flask import send_from_directory
        resp = send_from_directory(app.static_folder, "sw.js",
                                   mimetype="application/javascript")
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.template_filter('recipe_thumb')
    def recipe_thumb_filter(image_url):
        """Like recipe_image, but prefers a local thumbnail when one exists."""
        if not image_url:
            return ""
        if image_url.startswith(('http://', 'https://', '//', '/')):
            return recipe_image_filter(image_url)
        thumb_name = f"thumb_{image_url}"
        thumb_path = os.path.join(data_dir, "uploads", thumb_name)
        if os.path.exists(thumb_path):
            return f"/admin/uploads/{thumb_name}"
        return f"/admin/uploads/{image_url}"

    return app


if __name__ == "__main__":
    create_app().run(host="0.0.0.0")