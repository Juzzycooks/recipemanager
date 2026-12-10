from datetime import datetime, timezone
from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash

db = SQLAlchemy()

recipe_categories = db.Table(
    "recipe_categories",
    db.Column("recipe_id", db.Integer, db.ForeignKey("recipe.id"), primary_key=True),
    db.Column("category_id", db.Integer, db.ForeignKey("category.id"), primary_key=True),
)

recipe_collections = db.Table(
    "recipe_collections",
    db.Column("recipe_id", db.Integer, db.ForeignKey("recipe.id"), primary_key=True),
    db.Column("collection_id", db.Integer, db.ForeignKey("collection.id"), primary_key=True),
)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(200), default="")
    password_hash = db.Column(db.String(256), nullable=False)
    is_admin = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    # The household whose shopping list this user shares (see households.py); None = their own list.
    household_id = db.Column(db.Integer, db.ForeignKey("household.id"), nullable=True)
    # Part of the login session id (see get_id). Bumping it signs the account out of every browser.
    session_version = db.Column(db.Integer, nullable=False, default=1)
    # Two-step sign-in (mfa.py). On when mfa_enabled_at is set. totp_last_step is the last time step
    # used, so a code can't be replayed. The pending secret is an API enrolment awaiting its first code.
    totp_secret = db.Column(db.String(64), nullable=True)
    totp_last_step = db.Column(db.Integer, nullable=True)
    mfa_enabled_at = db.Column(db.DateTime, nullable=True)
    totp_pending_secret = db.Column(db.String(64), nullable=True)
    totp_pending_at = db.Column(db.DateTime, nullable=True)
    # Set when an admin creates the account or sets its password; the web app sends the user to
    # change it before anything else. Cleared when they choose their own.
    must_change_password = db.Column(db.Boolean, nullable=False, default=False)
    recipes = db.relationship("Recipe", backref="author", lazy=True,
                              cascade="all, delete-orphan")

    def set_password(self, password):
        self.password_hash = generate_password_hash(password, method="scrypt")

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def mfa_enabled(self):
        return bool(self.mfa_enabled_at and self.totp_secret)

    def get_id(self):
        """Flask-Login session id: "<id>:<session_version>", so a bumped version ends old sessions."""
        return f"{self.id}:{self.session_version or 1}"


class Household(db.Model):
    """People who share one shopping list. Members join with the invite code."""
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    invite_code = db.Column(db.String(16), unique=True, nullable=False)  # 8 chars, stored without the dash
    owner_id = db.Column(db.Integer, nullable=True)  # a user id (no FK: user.household_id already points here)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    members = db.relationship("User", backref="household", lazy=True,
                              foreign_keys="User.household_id", order_by="User.id")


class Category(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), unique=True, nullable=False)


class Recipe(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, default="")
    ingredients = db.Column(db.Text, nullable=False)
    instructions = db.Column(db.Text, nullable=False)
    prep_time = db.Column(db.String(50), default="")
    cook_time = db.Column(db.String(50), default="")
    servings = db.Column(db.String(50), default="")
    source_url = db.Column(db.String(500), default="")
    image_url = db.Column(db.String(500), default="")
    notes = db.Column(db.Text, default="")  # Personal notes
    share_token = db.Column(db.String(32), unique=True, nullable=True)  # Public sharing
    # Nutrition the recipe site published (JSON from nutrition.parse_source_nutrition) and the
    # calories per serving the cook typed in. Both optional; see nutrition.nutrition_facts.
    source_nutrition = db.Column(db.Text, nullable=True)
    calories_per_serving = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc),
                           onupdate=lambda: datetime.now(timezone.utc))
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    categories = db.relationship("Category", secondary=recipe_categories, backref="recipes", lazy=True)
    
    def avg_rating(self):
        if not self.ratings:
            return None
        return sum(r.score for r in self.ratings) / len(self.ratings)


class ShoppingListItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(300), nullable=False)
    checked = db.Column(db.Boolean, default=False)
    recipe_id = db.Column(db.Integer, db.ForeignKey("recipe.id"), nullable=True)
    recipe = db.relationship("Recipe", backref="shopping_items")
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)  # who added it
    user = db.relationship("User", foreign_keys=[user_id])
    # Woolworths price cache
    ww_product_name = db.Column(db.String(300), default="")
    ww_price = db.Column(db.Float, nullable=True)
    ww_image = db.Column(db.String(500), default="")
    ww_url = db.Column(db.String(500), default="")
    ww_cup_string = db.Column(db.String(100), default="")
    ww_is_on_special = db.Column(db.Boolean, default=False)
    ww_was_price = db.Column(db.Float, nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    # Bumped on every change so household members can tell the list moved (see households.list_version).
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc),
                           onupdate=lambda: datetime.now(timezone.utc))


class Calculator(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, default="")
    url = db.Column(db.String(500), nullable=False)
    icon = db.Column(db.String(10), default="🧮")
    sort_order = db.Column(db.Integer, default=0)


class SiteSetting(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(100), unique=True, nullable=False)
    value = db.Column(db.Text, default="")


class ExtraShare(db.Model):
    """Public share token for a bundled 'Extras' page (keyed by its slug)."""
    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(100), unique=True, nullable=False)
    token = db.Column(db.String(32), unique=True, nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))


class Favorite(db.Model):
    """User's favorite/bookmarked recipes."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    recipe_id = db.Column(db.Integer, db.ForeignKey("recipe.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    user = db.relationship("User", backref=db.backref("favorites", cascade="all, delete-orphan"))
    recipe = db.relationship("Recipe", backref=db.backref("favorited_by", cascade="all, delete-orphan"))
    __table_args__ = (db.UniqueConstraint('user_id', 'recipe_id'),)


class Rating(db.Model):
    """User ratings for recipes (1-5 stars)."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    recipe_id = db.Column(db.Integer, db.ForeignKey("recipe.id"), nullable=False)
    score = db.Column(db.Integer, nullable=False)  # 1-5
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    user = db.relationship("User", backref=db.backref("ratings", cascade="all, delete-orphan"))
    recipe = db.relationship("Recipe", backref=db.backref("ratings", cascade="all, delete-orphan"))
    __table_args__ = (db.UniqueConstraint('user_id', 'recipe_id'),)


class Comment(db.Model):
    """Comments on recipes."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    recipe_id = db.Column(db.Integer, db.ForeignKey("recipe.id"), nullable=False)
    text = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    user = db.relationship("User", backref=db.backref("comments", cascade="all, delete-orphan"))
    recipe = db.relationship("Recipe", backref=db.backref("comments", cascade="all, delete-orphan"))


class MealPlan(db.Model):
    """Meal planning entries."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    recipe_id = db.Column(db.Integer, db.ForeignKey("recipe.id"), nullable=False)
    date = db.Column(db.Date, nullable=False)
    meal_type = db.Column(db.String(20), default="dinner")  # breakfast, lunch, dinner, snack
    sort_order = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    user = db.relationship("User", backref=db.backref("meal_plans", cascade="all, delete-orphan"))
    recipe = db.relationship("Recipe", backref=db.backref("meal_plans", cascade="all, delete-orphan"))


class CookLog(db.Model):
    """Track when a user makes a recipe."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    recipe_id = db.Column(db.Integer, db.ForeignKey("recipe.id"), nullable=False)
    cooked_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    note = db.Column(db.Text, default="")
    photo = db.Column(db.String(200), default="")  # uploads filename (images.save_uploaded_image, prefix "cook")
    user = db.relationship("User", backref=db.backref("cook_logs", cascade="all, delete-orphan"))
    recipe = db.relationship("Recipe", backref=db.backref("cook_logs", cascade="all, delete-orphan"))


class Collection(db.Model):
    """Recipe collections/cookbooks (themed sets)."""
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, default="")
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    share_token = db.Column(db.String(32), unique=True, nullable=True)
    slug = db.Column(db.String(200), unique=True, nullable=True)
    cover_image = db.Column(db.String(500), default="")
    category_id = db.Column(db.Integer, db.ForeignKey("category.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    # Soft delete: set when deleted, cleared by restore, purged after COLLECTION_RESTORE_DAYS.
    deleted_at = db.Column(db.DateTime, nullable=True)
    user = db.relationship("User", backref=db.backref("collections", cascade="all, delete-orphan"))
    category = db.relationship("Category", backref="linked_collections")
    recipes = db.relationship("Recipe", secondary=recipe_collections, backref="collections", lazy=True)

    def get_all_recipes(self):
        """Get recipes: manual (preserving drag-drop order) + category-linked ones appended."""
        manual = list(self.recipes)  # preserves join-table insertion order
        manual_ids = {r.id for r in manual}
        if self.category_id and self.category:
            extras = sorted(
                [r for r in self.category.recipes if r.id not in manual_ids],
                key=lambda r: r.title,
            )
            manual.extend(extras)
        return manual

    @property
    def public_url_token(self):
        """Return slug if set, otherwise share_token."""
        return self.slug or self.share_token

    @classmethod
    def live(cls):
        """Query of collections that are not soft-deleted. Use this everywhere a collection is shown."""
        return cls.query.filter(cls.deleted_at.is_(None))


class LoginAttempt(db.Model):
    """Failed login attempts — DB-backed so rate limiting works across
    gunicorn workers and survives restarts."""
    id = db.Column(db.Integer, primary_key=True)
    ip = db.Column(db.String(64), index=True, nullable=False)
    username = db.Column(db.String(80), index=True, default="")
    created_at = db.Column(db.DateTime, index=True,
                           default=lambda: datetime.now(timezone.utc))


class KnownLogin(db.Model):
    """A network (IP) that has signed in to an account successfully. Failures spread across the
    internet can lock an account for a while, but not for someone at a place they've used before."""
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), index=True, nullable=False)  # as LoginAttempt: lower-case
    ip = db.Column(db.String(64), nullable=False)
    last_at = db.Column(db.DateTime, index=True, default=lambda: datetime.now(timezone.utc))
    __table_args__ = (db.UniqueConstraint("username", "ip", name="uq_known_login"),)


class EmailSend(db.Model):
    """A recipe emailed by a user, kept for an hour for the per-user send limit (shared across workers)."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    created_at = db.Column(db.DateTime, index=True, default=lambda: datetime.now(timezone.utc))
    user = db.relationship("User", backref=db.backref("email_sends", cascade="all, delete-orphan"))


class PasswordResetToken(db.Model):
    """Single-use, expiring password reset tokens (stores a hash, not the token)."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    token_hash = db.Column(db.String(64), unique=True, nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    used = db.Column(db.Boolean, default=False)
    user = db.relationship("User", backref=db.backref("reset_tokens", cascade="all, delete-orphan"))


class ApiToken(db.Model):
    """Bearer token for the /api/v1 JSON API (stores a hash, never the token)."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    token_hash = db.Column(db.String(64), unique=True, nullable=False)
    name = db.Column(db.String(100), default="")
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    last_used_at = db.Column(db.DateTime, nullable=True)
    user = db.relationship("User", backref=db.backref("api_tokens", cascade="all, delete-orphan"))


class RecoveryCode(db.Model):
    """Single-use two-step sign-in recovery code (SHA-256 of the normalised code, never the code)."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    code_hash = db.Column(db.String(64), nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    used_at = db.Column(db.DateTime, nullable=True)
    user = db.relationship("User", backref=db.backref("recovery_codes", cascade="all, delete-orphan"))


def revoke_all_access(user, keep_token_id=None):
    """Sign the user out everywhere: bump session_version (ends every browser session) and delete
    their API tokens, except keep_token_id (the device making the change). The caller commits;
    to keep the current browser signed in, call login_user(user) again after the commit."""
    user.session_version = (user.session_version or 1) + 1
    q = ApiToken.query.filter(ApiToken.user_id == user.id)
    if keep_token_id is not None:
        q = q.filter(ApiToken.id != keep_token_id)
    q.delete(synchronize_session="fetch")


# ── Cook photo files follow their CookLog row ──
# A CookLog can go with its recipe or its user (ORM cascades), or on its own. Remember its photo
# when the row is deleted and remove the file once the delete is committed (never on a rollback).

from sqlalchemy import event
from sqlalchemy.orm import Session as _OrmSession

_PENDING_PHOTOS = "_cook_photos_to_delete"


@event.listens_for(CookLog, "after_delete")
def _remember_cook_photo(mapper, connection, target):
    if target.photo:
        from sqlalchemy.orm import object_session
        sess = object_session(target)
        if sess is not None:
            sess.info.setdefault(_PENDING_PHOTOS, []).append(target.photo)


@event.listens_for(_OrmSession, "after_commit")
def _delete_cook_photos(session):
    names = session.info.pop(_PENDING_PHOTOS, None)
    if not names:
        return
    import os
    from flask import current_app
    from images import delete_image
    try:
        uploads = os.path.join(current_app.config["DATA_DIR"], "uploads")
    except RuntimeError:  # no app context
        return
    for name in names:
        delete_image(uploads, name)


@event.listens_for(_OrmSession, "after_rollback")
def _forget_cook_photos(session):
    session.info.pop(_PENDING_PHOTOS, None)
