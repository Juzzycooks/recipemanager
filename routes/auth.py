import hashlib
import hmac
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from flask import Blueprint, render_template, redirect, url_for, flash, request, session, current_app, make_response
from flask_login import login_user, logout_user, login_required, current_user
from werkzeug.security import check_password_hash, generate_password_hash
from models import db, User, LoginAttempt, KnownLogin, PasswordResetToken, SiteSetting, revoke_all_access
import households
import mfa
from links import external_url

auth_bp = Blueprint("auth", __name__)

# Login throttling (failed passwords and codes, DB-backed so it holds across workers):
# - per IP, and per (username, IP): _MAX_ATTEMPTS in _WINDOW. Keying the username limit on the IP
#   means someone guessing elsewhere can't lock a real user out of their own network.
# - per username from every IP: _USER_MAX_ATTEMPTS in _USER_WINDOW, to slow guessing spread over
#   many addresses. An IP that has signed in to that account before (KnownLogin, _KNOWN_FOR) is
#   exempt from this one, so guessing elsewhere can't lock the owner out at home.
#   No sleeping: gunicorn workers are synchronous.
_MAX_ATTEMPTS = 5
_WINDOW = timedelta(minutes=5)
_USER_MAX_ATTEMPTS = 20
_USER_WINDOW = timedelta(minutes=15)
_KNOWN_FOR = timedelta(days=90)
_RESET_TOKEN_TTL = timedelta(hours=1)
_MFA_PENDING_TTL = 5 * 60   # seconds between a correct password and the code
_MFA_SETUP_TTL = 15 * 60    # seconds to scan the QR code and confirm it

# Checked against when a sign-in names no account, so it costs the same scrypt run as a real
# password check and the response time doesn't reveal which usernames exist.
_DUMMY_PASSWORD_HASH = generate_password_hash(secrets.token_hex(16), method="scrypt")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def is_valid_email(addr: str) -> bool:
    """Basic format check — also blocks header-injection via CR/LF."""
    return bool(addr) and len(addr) <= 200 and bool(EMAIL_RE.match(addr))


def _now():
    return datetime.now(timezone.utc)


def _prune_attempts():
    cutoff = _now() - max(_WINDOW, _USER_WINDOW)
    LoginAttempt.query.filter(LoginAttempt.created_at < cutoff).delete()


def _attempt_name(username: str) -> str:
    return (username or "").strip().lower()[:80]


def find_user(username: str):
    """Look a user up by username, ignoring case (an exact-case match wins if two accounts differ only by case)."""
    username = (username or "").strip()
    if not username:
        return None
    return (User.query.filter_by(username=username).first()
            or User.query.filter(db.func.lower(User.username) == username.lower()).first())


def _is_rate_limited(ip: str, username: str = "") -> bool:
    """True while this IP, this (username, IP) pair, or this username overall has too many recent failures."""
    _prune_attempts()
    db.session.commit()
    now = _now()
    recent = LoginAttempt.query.filter(LoginAttempt.created_at >= now - _WINDOW)
    if recent.filter(LoginAttempt.ip == ip).count() >= _MAX_ATTEMPTS:
        return True
    name = _attempt_name(username)
    if name:
        if recent.filter(LoginAttempt.ip == ip, LoginAttempt.username == name).count() >= _MAX_ATTEMPTS:
            return True
        overall = LoginAttempt.query.filter(LoginAttempt.username == name,
                                            LoginAttempt.created_at >= now - _USER_WINDOW).count()
        if overall >= _USER_MAX_ATTEMPTS and not _is_known_login(ip, name):
            return True
    return False


def _is_known_login(ip: str, name: str) -> bool:
    return KnownLogin.query.filter(KnownLogin.username == name, KnownLogin.ip == ip,
                                   KnownLogin.last_at >= _now() - _KNOWN_FOR).first() is not None


def _remember_login(ip: str, name: str):
    KnownLogin.query.filter(KnownLogin.last_at < _now() - _KNOWN_FOR).delete(synchronize_session=False)
    row = KnownLogin.query.filter_by(username=name, ip=ip).first()
    if row is None:
        db.session.add(KnownLogin(username=name, ip=ip))
    else:
        row.last_at = _now()


def _record_attempt(ip: str, username: str = ""):
    db.session.add(LoginAttempt(ip=ip, username=_attempt_name(username)))
    db.session.commit()


def _clear_attempts(ip: str, username: str = ""):
    """After a successful sign-in, forget that (username, IP) pair's failures, and nothing else, and
    remember the IP as one this account signs in from.
    Clearing the whole IP would let someone with any account reset their counter between guesses at
    another account; clearing the username everywhere would wipe the evidence of guessing elsewhere."""
    name = _attempt_name(username)
    if not name:
        return
    LoginAttempt.query.filter(LoginAttempt.ip == ip, LoginAttempt.username == name).delete()
    _remember_login(ip, name)
    db.session.commit()


def check_login_password(user, password: str) -> bool:
    """user.check_password(password), doing the same work when user is None (and returning False)."""
    if user is None:
        check_password_hash(_DUMMY_PASSWORD_HASH, password or "")
        return False
    return user.check_password(password or "")


def recheck_password(user, password: str, ip: str) -> str:
    """Confirm a signed-in user's password (changing it, deleting the account, two-step settings).
    Goes through the login limiter: returns "ok", "wrong" (counted) or "limited"."""
    if _is_rate_limited(ip, user.username):
        return "limited"
    if user.check_password(password or ""):
        return "ok"
    _record_attempt(ip, user.username)
    return "wrong"


def _is_safe_redirect(target: str) -> bool:
    """Only allow redirects to a path on this site: "/something", never "//host" or "/\\host".
    Browsers treat a backslash as a slash and drop tabs and newlines, so any of those, or other
    control characters, are refused outright."""
    if not target or not target.startswith("/") or target.startswith("//"):
        return False
    if "\\" in target or any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in target):
        return False
    parsed = urlparse(target)
    return parsed.scheme == "" and parsed.netloc == ""


def _validate_password(password: str) -> str | None:
    """Return an error message if password is too weak, else None."""
    if len(password) < 8:
        return "Password must be at least 8 characters."
    if password.isdigit() or password.isalpha():
        return "Password must contain both letters and numbers."
    return None


_SETUP_CODE_FILE = "setup-code.txt"


def _setup_code_path() -> str:
    data_dir = current_app.config.get("DATA_DIR", os.environ.get("DATA_DIR", "/app/data"))
    return os.path.join(data_dir, _SETUP_CODE_FILE)


def setup_code() -> str:
    """The one-time code first-run setup asks for, so a stranger who finds a fresh install can't
    claim it. SETUP_CODE if that's set, else a random code kept in DATA_DIR/setup-code.txt (made
    on first use and shared by every worker) and written to the log at startup."""
    configured = (current_app.config.get("SETUP_CODE") or "").strip()
    if configured:
        return configured
    path = _setup_code_path()
    try:
        with open(path, encoding="utf-8") as f:
            code = f.read().strip()
        if code:
            return code
    except OSError:
        pass
    code = "-".join(secrets.token_hex(3) for _ in range(4))
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(code + "\n")
    except FileExistsError:  # another worker made it first: use theirs
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    return code


def check_setup_code(given) -> bool:
    expected = setup_code()
    return bool(expected) and hmac.compare_digest((given or "").strip().lower().encode(),
                                                  expected.lower().encode())


def forget_setup_code():
    """Setup is done: the code is no use to anyone now."""
    try:
        os.remove(_setup_code_path())
    except OSError:
        pass


@auth_bp.route("/setup", methods=["GET", "POST"])
def setup():
    """Initial admin setup — only works when no users exist, and needs the setup code."""
    if User.query.count() > 0:
        return redirect(url_for("auth.login"))
    if request.method == "POST":
        if not check_setup_code(request.form.get("setup_code")):
            flash("That setup code isn't right. Find it in the server log, or in setup-code.txt "
                  "in the data folder.", "error")
            return redirect(url_for("auth.setup"))
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        email = request.form.get("email", "").strip()
        if not username or not password:
            flash("Enter a username and a password to continue.", "error")
            return redirect(url_for("auth.setup"))
        if password != confirm:
            flash("Those passwords don't match. Type them again to confirm.", "error")
            return redirect(url_for("auth.setup"))
        pw_error = _validate_password(password)
        if pw_error:
            flash(pw_error, "error")
            return redirect(url_for("auth.setup"))
        if email and not is_valid_email(email):
            flash("That email address doesn't look right. Check it for typos.", "error")
            return redirect(url_for("auth.setup"))
        user = User(username=username, email=email, is_admin=True)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        forget_setup_code()
        login_user(user)
        session.permanent = True
        flash("Admin account created. Welcome!", "success")
        return redirect(url_for("recipes.index"))
    return render_template("auth/setup.html")


def admin_mfa_required() -> bool:
    """Site setting "Require two-step sign-in for admins" (Admin -> Site settings)."""
    row = SiteSetting.query.filter_by(key="require_admin_mfa").first()
    return bool(row and row.value == "1")


def needs_mfa_enrolment(user) -> bool:
    """True for an admin without two-step sign-in while the site requires it: no admin pages until enrolled."""
    return bool(user.is_admin and not user.mfa_enabled and admin_mfa_required())


def _finish_login(user, next_page=None):
    login_user(user)
    session.permanent = True
    if user.must_change_password:
        flash(_MUST_CHANGE_MSG, "error")
        return redirect(url_for("auth.profile", _anchor="password"))
    if needs_mfa_enrolment(user):
        flash("This site needs admins to use two-step sign-in. Set it up below to reach the admin pages.", "error")
        return redirect(url_for("auth.profile", _anchor="mfa"))
    if next_page and _is_safe_redirect(next_page):
        return redirect(next_page)
    return redirect(url_for("recipes.index"))


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if User.query.count() == 0:
        return redirect(url_for("auth.setup"))
    if request.method == "POST":
        ip = request.remote_addr or "unknown"
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if _is_rate_limited(ip, username):
            flash("Too many tries. Wait a few minutes, then try again.", "error")
            return redirect(url_for("auth.login"))

        user = find_user(username)
        if check_login_password(user, password):
            next_page = request.args.get("next")
            if not (next_page and _is_safe_redirect(next_page)):
                next_page = None
            if user.mfa_enabled:
                # Not signed in yet: the code comes next. Failed tries still count, so the limiter
                # isn't cleared until the second step succeeds.
                session["mfa_pending"] = {"uid": user.id, "sv": user.session_version or 1,
                                          "issued_at": int(time.time()), "next": next_page}
                return redirect(url_for("auth.login_mfa"))
            _clear_attempts(ip, username)
            return _finish_login(user, next_page)
        _record_attempt(ip, username)
        flash("Invalid username or password.", "error")
        return redirect(url_for("auth.login"))
    return render_template("auth/login.html")


_MUST_CHANGE_MSG = "Your password was set by an admin. Choose a new one to keep going."
# Reachable while a password change is owed: the profile page (it also has two-step sign-in),
# signing out and the second sign-in step. The APIs report the flag but don't block.
_MUST_CHANGE_OK = {"auth.profile", "auth.logout", "auth.login_mfa", "static", "service_worker"}


@auth_bp.before_app_request
def _require_password_change():
    if not current_user.is_authenticated or not current_user.must_change_password:
        return None
    endpoint = request.endpoint or ""
    if endpoint in _MUST_CHANGE_OK or request.blueprint in ("api_v1", "api"):
        return None
    flash(_MUST_CHANGE_MSG, "error")
    return redirect(url_for("auth.profile", _anchor="password"))


def _pending_mfa_user():
    """The user who got their password right in the last few minutes and still owes a code, or None."""
    pending = session.get("mfa_pending")
    if not isinstance(pending, dict):
        return None
    try:
        if time.time() - int(pending.get("issued_at", 0)) > _MFA_PENDING_TTL:
            return None
        user = db.session.get(User, int(pending.get("uid")))
    except (TypeError, ValueError):
        return None
    if user is None or not user.mfa_enabled or (user.session_version or 1) != pending.get("sv"):
        return None
    return user


@auth_bp.route("/login/mfa", methods=["GET", "POST"])
def login_mfa():
    user = _pending_mfa_user()
    if user is None:
        session.pop("mfa_pending", None)
        flash("Your sign-in timed out. Enter your password again.", "error")
        return redirect(url_for("auth.login"))
    if request.method == "POST":
        ip = request.remote_addr or "unknown"
        if _is_rate_limited(ip, user.username):
            flash("Too many tries. Wait a few minutes, then try again.", "error")
            return redirect(url_for("auth.login_mfa"))
        code = request.form.get("code", "")
        if mfa.check_second_factor(user, code):
            next_page = session.pop("mfa_pending", {}).get("next")
            _clear_attempts(ip, user.username)
            if not mfa.looks_like_otp(code):
                left = mfa.recovery_codes_left(user)
                flash(f"You used a recovery code, so {left} {'is' if left == 1 else 'are'} left. "
                      "Make new ones on your profile page before you run out.", "success")
            return _finish_login(user, next_page)
        _record_attempt(ip, user.username)
        flash("That code didn't work. Enter the newest code from your authenticator app, or a recovery code.", "error")
        return redirect(url_for("auth.login_mfa"))
    return render_template("auth/login_mfa.html")


@auth_bp.route("/logout", methods=["GET", "POST"])
def logout():
    # POST only (the menu's form carries the CSRF token), so another site can't sign you out
    # with a link or an <img>. An old bookmark's GET just goes home, still signed in.
    if request.method != "POST":
        return redirect(url_for("recipes.index"))
    if current_user.is_authenticated:
        logout_user()
        flash("You're signed out. See you next time.", "success")
    return redirect(url_for("auth.login"))


# ── Profile / change password ──

@auth_bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "POST":
        action = request.form.get("action", "")

        if action == "email":
            email = request.form.get("email", "").strip()
            if email and not is_valid_email(email):
                flash("That email address doesn't look right. Check it for typos.", "error")
                return redirect(url_for("auth.profile"))
            current_user.email = email
            db.session.commit()
            flash("Email updated.", "success")
            return redirect(url_for("auth.profile"))

        if action == "password":
            current_pw = request.form.get("current_password", "")
            new_pw = request.form.get("new_password", "")
            confirm = request.form.get("confirm_password", "")
            check = recheck_password(current_user, current_pw, request.remote_addr or "unknown")
            if check == "limited":
                flash("Too many tries. Wait a few minutes, then try again.", "error")
                return redirect(url_for("auth.profile"))
            if check == "wrong":
                flash("That isn't your current password. Try again.", "error")
                return redirect(url_for("auth.profile"))
            if new_pw != confirm:
                flash("The new passwords don't match. Type them again to confirm.", "error")
                return redirect(url_for("auth.profile"))
            pw_error = _validate_password(new_pw)
            if pw_error:
                flash(pw_error, "error")
                return redirect(url_for("auth.profile"))
            user = current_user._get_current_object()
            user.set_password(new_pw)
            user.must_change_password = False
            revoke_all_access(user)  # other browsers and every app sign-in end here
            db.session.commit()
            login_user(user)         # ...but this browser stays signed in
            session.permanent = True
            flash("Password changed. You've been signed out everywhere else.", "success")
            return redirect(url_for("auth.profile"))

        if action.startswith("household_"):
            return _household_action(action)

        if action.startswith("mfa_"):
            return _mfa_action(action)

    return _render_profile()


def _render_profile(**extra):
    setup = _mfa_setup()
    resp = make_response(render_template(
        "auth/profile.html", household=households.summary(current_user),
        mfa_setup_secret=setup["secret"] if setup else None,
        mfa_setup_uri=mfa.otpauth_uri(setup["secret"], current_user.username) if setup else None,
        mfa_codes_left=mfa.recovery_codes_left(current_user) if current_user.mfa_enabled else 0,
        **extra))
    if setup or extra.get("recovery_codes"):
        resp.headers["Cache-Control"] = "no-store"  # a secret or recovery codes are on the page
    return resp


def _mfa_setup():
    """The secret waiting to be confirmed on this browser (kept in the session until then), or None."""
    setup = session.get("mfa_setup")
    if not isinstance(setup, dict) or current_user.mfa_enabled:
        return None
    try:
        if time.time() - int(setup.get("issued_at", 0)) > _MFA_SETUP_TTL or setup.get("uid") != current_user.id:
            return None
    except (TypeError, ValueError):
        return None
    return setup if setup.get("secret") else None


def _keep_signed_in(user):
    """After revoke_all_access + commit: sign this browser back in with the new session version."""
    login_user(user)
    session.permanent = True


def _mfa_action(action):
    """Set up, confirm, cancel or turn off two-step sign-in, or make new recovery codes."""
    user = current_user._get_current_object()
    back = redirect(url_for("auth.profile", _anchor="mfa"))
    ip = request.remote_addr or "unknown"

    if action == "mfa_start":
        if not user.mfa_enabled:
            session["mfa_setup"] = {"uid": user.id, "secret": mfa.new_secret(), "issued_at": int(time.time())}
        return back

    if action == "mfa_cancel":
        session.pop("mfa_setup", None)
        flash("Two-step sign-in setup cancelled.", "success")
        return back

    if _is_rate_limited(ip, user.username):
        flash("Too many tries. Wait a few minutes, then try again.", "error")
        return back

    if action == "mfa_confirm":
        setup = _mfa_setup()
        if setup is None:
            session.pop("mfa_setup", None)
            flash("That setup timed out. Start again to get a new QR code.", "error")
            return back
        step = mfa.verify_totp(setup["secret"], request.form.get("code", ""))
        if step is None:
            _record_attempt(ip, user.username)
            flash("That code didn't match. Check your phone's clock is set automatically, then enter the newest code.", "error")
            return back
        codes = mfa.enable(user, setup["secret"], step)
        revoke_all_access(user)  # sessions and app sign-ins from before can't skip the new step
        db.session.commit()
        session.pop("mfa_setup", None)
        _keep_signed_in(user)
        flash("Two-step sign-in is on. You've been signed out everywhere else.", "success")
        return _render_profile(recovery_codes=codes)

    if action not in ("mfa_disable", "mfa_codes") or not user.mfa_enabled:
        return back
    if recheck_password(user, request.form.get("current_password", ""), ip) != "ok":
        flash("That isn't your current password. Try again.", "error")
        return back
    # Turning it off accepts a recovery code (a lost phone); new codes need the authenticator itself.
    if not mfa.check_second_factor(user, request.form.get("code", ""), allow_recovery=action == "mfa_disable"):
        _record_attempt(ip, user.username)
        flash("That code didn't work. Enter the newest code from your authenticator app.", "error")
        return back

    if action == "mfa_disable":
        mfa.disable(user)
        revoke_all_access(user)
        db.session.commit()
        session.pop("mfa_setup", None)
        _keep_signed_in(user)
        flash("Two-step sign-in is off. You've been signed out everywhere else.", "success")
        return back

    codes = mfa.replace_recovery_codes(user)
    db.session.commit()
    flash("New recovery codes made. The old ones no longer work.", "success")
    return _render_profile(recovery_codes=codes)


_HOUSEHOLD_DONE = {
    "household_create": "Household created. Share the invite code so others can join.",
    "household_join": "You've joined the household. Your shopping list is now shared.",
    "household_leave": "You've left the household. Your own items came with you.",
    "household_code": "New invite code made. The old one no longer works.",
}


def _household_action(action):
    """Create, join, leave or re-code a household from the profile page."""
    try:
        if action == "household_create":
            households.create(current_user, request.form.get("name", ""))
        elif action == "household_join":
            households.join(current_user, request.form.get("code", ""))
        elif action == "household_leave":
            households.leave(current_user)
        elif action == "household_code":
            households.regenerate_code(current_user)
        else:
            return redirect(url_for("auth.profile"))
    except households.HouseholdError as e:
        db.session.rollback()
        flash(e.message, "error")
        return redirect(url_for("auth.profile"))
    db.session.commit()
    flash(_HOUSEHOLD_DONE[action], "success")
    return redirect(url_for("auth.profile"))


# ── Password reset via email ──

def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def request_password_reset(email: str):
    """Make a reset token and email the link if `email` belongs to an account (web and API forgot-password).
    Both outcomes take about the same time, so the response doesn't reveal whether the address is registered:
    the same hashing, a lookup and one write (pruning expired tokens) either way, and the email goes out on a
    background thread instead of making the request wait on the SMTP server."""
    if not (current_app.config.get("SMTP_HOST") and is_valid_email(email)):
        return
    token = secrets.token_urlsafe(32)
    token_hash = _hash_token(token)
    PasswordResetToken.query.filter(PasswordResetToken.created_at < _now() - _RESET_TOKEN_TTL) \
        .delete(synchronize_session=False)
    user = User.query.filter_by(email=email).first()
    if user:
        db.session.add(PasswordResetToken(user_id=user.id, token_hash=token_hash))
        reset_url = external_url("auth.reset_password", token=token)
    else:
        PasswordResetToken.query.filter_by(token_hash=token_hash).first()  # the same lookup work as a match
    db.session.commit()
    if user:
        import mailer
        mailer.run_in_background(mailer.send_password_reset_email, user.email, user.username, reset_url)


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if current_user.is_authenticated:
        return redirect(url_for("recipes.index"))
    smtp_enabled = bool(current_app.config.get("SMTP_HOST"))
    if request.method == "POST":
        ip = request.remote_addr or "unknown"
        if _is_rate_limited(ip):
            flash("Too many tries. Wait a few minutes, then try again.", "error")
            return redirect(url_for("auth.forgot_password"))
        _record_attempt(ip)  # count reset requests against the limiter

        request_password_reset(request.form.get("email", "").strip())
        # Same message whether or not the account exists (no enumeration)
        flash("If an account exists with that email, a reset link has been sent.", "success")
        return redirect(url_for("auth.login"))
    return render_template("auth/forgot.html", smtp_enabled=smtp_enabled)


@auth_bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    if current_user.is_authenticated:
        return redirect(url_for("recipes.index"))
    prt = PasswordResetToken.query.filter_by(
        token_hash=_hash_token(token), used=False).first()
    valid = False
    if prt:
        created = prt.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        valid = (_now() - created) <= _RESET_TOKEN_TTL
    if not valid:
        flash("That reset link is invalid or has expired.", "error")
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        new_pw = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")
        if new_pw != confirm:
            flash("Those passwords don't match. Type them again to confirm.", "error")
            return redirect(url_for("auth.reset_password", token=token))
        pw_error = _validate_password(new_pw)
        if pw_error:
            flash(pw_error, "error")
            return redirect(url_for("auth.reset_password", token=token))
        user = db.session.get(User, prt.user_id)
        user.set_password(new_pw)
        user.must_change_password = False  # they chose this one themselves
        revoke_all_access(user)  # a stolen session or app token doesn't survive a reset
        prt.used = True
        # Invalidate any other outstanding tokens for this user
        PasswordResetToken.query.filter_by(user_id=user.id, used=False)\
            .update({"used": True})
        db.session.commit()
        flash("Password reset. You can now log in.", "success")
        return redirect(url_for("auth.login"))
    return render_template("auth/reset.html", token=token)
