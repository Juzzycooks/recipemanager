"""Two-step sign-in: TOTP (RFC 6238: SHA-1, 6 digits, 30 s steps) and single-use recovery codes.

Standard library only. The pure functions (new_secret, totp, verify_totp, recovery code helpers)
don't touch the database; the ones taking a User change it and leave the commit to the caller.
"""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from datetime import datetime, timezone
from urllib.parse import quote

ISSUER = "Spoonmate"
STEP = 30
DIGITS = 6
DRIFT = 1  # accept the step before and after the current one (clock skew)
RECOVERY_CODE_COUNT = 10
# Lowercase letters and digits minus the easily confused ones (0/o, 1/l/i).
_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


# ── TOTP ──

def new_secret():
    """A fresh 160-bit secret as unpadded base32 (what authenticator apps expect)."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _key(secret):
    s = (secret or "").replace(" ", "").upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def hotp(key, counter, digits=DIGITS):
    """RFC 4226 HOTP over raw key bytes."""
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    value = struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % (10 ** digits)).zfill(digits)


def current_step(now=None):
    return int((time.time() if now is None else now) // STEP)


def totp(secret, now=None, digits=DIGITS):
    """The code for base32 `secret` at unix time `now`."""
    return hotp(_key(secret), current_step(now), digits)


def normalise_otp(code):
    return "".join(str(code or "").split()).replace("-", "")


def looks_like_otp(code):
    c = normalise_otp(code)
    return len(c) == DIGITS and c.isdigit()


def verify_totp(secret, code, last_step=None, now=None):
    """Return the time step `code` matches (within ±DRIFT steps), or None.
    Steps at or before `last_step` are refused, so a code can't be used twice."""
    code = normalise_otp(code)
    if not secret or not looks_like_otp(code):
        return None
    try:
        key = _key(secret)
    except (ValueError, TypeError):
        return None
    now_step = current_step(now)
    matched = None
    for step in range(now_step - DRIFT, now_step + DRIFT + 1):
        # Check every candidate (no early exit) and compare in constant time.
        if hmac.compare_digest(hotp(key, step), code) and (last_step is None or step > last_step):
            matched = step
    return matched


def otpauth_uri(secret, username, issuer=ISSUER):
    label = quote(f"{issuer}:{username}", safe=":@")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}"


# ── Recovery codes ──

def new_recovery_code():
    raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(12))
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"


def normalise_recovery_code(code):
    return "".join(str(code or "").lower().split()).replace("-", "")


def hash_recovery_code(code):
    return hashlib.sha256(normalise_recovery_code(code).encode()).hexdigest()


# ── Account state (caller commits) ──

def _now():
    return datetime.now(timezone.utc)


def replace_recovery_codes(user):
    """Delete the user's recovery codes and make RECOVERY_CODE_COUNT new ones. Returns them (shown once)."""
    from models import RecoveryCode, db
    RecoveryCode.query.filter_by(user_id=user.id).delete()
    codes = [new_recovery_code() for _ in range(RECOVERY_CODE_COUNT)]
    db.session.add_all(RecoveryCode(user_id=user.id, code_hash=hash_recovery_code(c)) for c in codes)
    return codes


def recovery_codes_left(user):
    from models import RecoveryCode
    return RecoveryCode.query.filter_by(user_id=user.id, used_at=None).count()


def enable(user, secret, step):
    """Turn two-step sign-in on with a confirmed secret (`step` is the code just used). Returns recovery codes."""
    user.totp_secret = secret
    user.totp_last_step = step
    user.mfa_enabled_at = _now()
    user.totp_pending_secret = None
    user.totp_pending_at = None
    return replace_recovery_codes(user)


def disable(user):
    from models import RecoveryCode
    user.totp_secret = None
    user.totp_last_step = None
    user.mfa_enabled_at = None
    user.totp_pending_secret = None
    user.totp_pending_at = None
    RecoveryCode.query.filter_by(user_id=user.id).delete()


def use_totp(user, code):
    """Check a TOTP for the user and burn its step. Safe across workers: the step only moves forward."""
    from models import User, db
    step = verify_totp(user.totp_secret, code, user.totp_last_step)
    if step is None:
        return False
    moved = User.query.filter(
        User.id == user.id,
        db.or_(User.totp_last_step.is_(None), User.totp_last_step < step),
    ).update({"totp_last_step": step}, synchronize_session=False)
    db.session.commit()
    db.session.refresh(user)
    return moved == 1


def use_recovery_code(user, code):
    """Spend one unused recovery code. Returns True if it was valid."""
    from models import RecoveryCode, db
    if not normalise_recovery_code(code):
        return False
    row = RecoveryCode.query.filter_by(user_id=user.id, code_hash=hash_recovery_code(code), used_at=None).first()
    if row is None:
        return False
    spent = RecoveryCode.query.filter(RecoveryCode.id == row.id, RecoveryCode.used_at.is_(None)) \
        .update({"used_at": _now()}, synchronize_session=False)
    db.session.commit()
    return spent == 1


def check_second_factor(user, code=None, recovery_code=None, allow_recovery=True):
    """A TOTP (`code` of 6 digits) or a recovery code (`recovery_code`, or a longer `code`).
    Both kinds are single use. Commits when a code is spent."""
    if not user.mfa_enabled:
        return False
    if recovery_code:
        return allow_recovery and use_recovery_code(user, recovery_code)
    if not code:
        return False
    if looks_like_otp(code):
        return use_totp(user, code)
    return allow_recovery and use_recovery_code(user, code)
