# Spoonmate JSON API (v1)

Base path `/api/v1`. For native apps and scripts; the web UI does not use it.
Code: `routes/api_v1.py`.

## Conventions

- **Auth:** `Authorization: Bearer <token>`. Get a token from `POST /auth/login` (or `/auth/setup` on a fresh server). Tokens are stored hashed and expire after 90 days without use (each use extends them; a request with an expired token gets `401` `token_expired`). They are revoked by `POST /auth/logout` or `DELETE /auth/tokens/{id}`. Any password change or reset (yours, or an admin setting it) signs out every other device and browser session; the device that changed it stays signed in. Cookie sessions are ignored, so CSRF does not apply.
- **Bodies:** JSON (`Content-Type: application/json`). Endpoints that take files use `multipart/form-data`; recipe and collection create/update accept multipart too.
- **Errors:** `{"error": {"code": "...", "message": "..."}}`. Codes: `unauthorized` 401, `token_expired` 401, `invalid_credentials` 401/403, `mfa_required` 401, `invalid_mfa_code` 401/403, `mfa_enrolment_required` 403, `forbidden` 403, `not_found` 404, `validation` 422, `conflict` 409, `rate_limited` 429, plus `import_failed`, `no_caption`, `ocr_unavailable`, `restore_failed`, `setup_required`.
- **Lists:** `{"items": [...]}`. Recipes add `page`, `per_page` (max 100), `total`, `pages`.
- **Dates:** ISO 8601 UTC (`2026-10-01T09:30:00+00:00`); plan days are `YYYY-MM-DD`.
- **Images:** `image_url` / `thumb_url` are a path on this server (`/admin/uploads/...`; send the same `Authorization: Bearer` header, except for pictures a shared page shows (the logo, shared recipes and shared collections), which load for anyone. Without it a private picture is `404`. Only send the token to this server, never to an absolute link) or an absolute `https://` link. Empty string means no picture (show a letter tile).
- **Ingredients / instructions** are plain text with `# Heading` lines as section markers. Every recipe also carries `ingredient_sections` / `instruction_sections`: `[{heading|null, lines[]}]`.
- **Deletes and unshares** return `204` with no body, except `DELETE /collections/{id}` (`200` with `{ok, restorable_until}`, see [Collections](#collections-your-own)) and `DELETE /recipes/{id}` (a restore token).
- One shared recipe library; ratings are per user, favourites, cook history, collections and meal plan are per user. The shopping list is per user, or shared by a [household](#households). Only a recipe's owner or an admin can edit or delete it.

## Signing in and two-step sign-in

`POST /auth/login` with `{username, password, device_name}`:

| Answer | Meaning | Client should |
|---|---|---|
| `200 {token, user}` | signed in; `user.mfa_enabled` says whether the account uses two-step sign-in, `user.must_change_password` whether an admin set the password (see below) | store the token |
| `401 invalid_credentials` | wrong username or password | stay on the sign-in screen |
| `401 mfa_required` | the password is right and the account uses two-step sign-in; no token was issued | ask for the 6-digit code (or a recovery code) and send the same request again with `otp` (or `recovery_code`) |
| `401 invalid_mfa_code` | the code is wrong, too old or already used (each code works once) | ask again |
| `429 rate_limited` | too many failures | wait a few minutes |

`mfa_required` is only ever sent after a correct password, so it doesn't reveal who uses two-step sign-in. Codes are TOTP (RFC 6238: SHA-1, 6 digits, 30 seconds, one step of clock drift either way). Recovery codes look like `abcd-efgh-jkmn`; case, spaces and dashes are ignored. Each works once.

`must_change_password` is true after an admin creates the account or sets its password, and false once the user changes it (`POST /me/password`, or the web profile or a reset link). The website sends such a user to their profile until they do; the API doesn't block anything, so a client should offer to change the password.

Any other `401` on an authenticated request (`unauthorized`: missing, invalid or revoked token; `token_expired`: unused for 90 days) means the token is no longer valid: sign out locally and show the sign-in screen. Password resets never turn two-step sign-in off, and a token can't turn it off without the password and a code.

## Endpoints

### Public (no token)
| | |
|---|---|
| `GET /site` | `{api_version, name, logo_url, setup_required, ocr_available, store}` |
| `GET /units` | `{version, liquids[], solids[{name, grams_per_cup, us_cups}]}`, the ingredient table for converting cups and ounces (`static/unit-ingredients.json`) |
| `POST /auth/setup` | `{setup_code, username, password, email?, device_name?}` first admin only (409 after). `setup_code` is printed in the server log at startup and kept in `setup-code.txt` in the data folder (or set with the `SETUP_CODE` env var); wrong or missing: 403 `invalid_setup_code`. Returns `{token, user}` |
| `POST /auth/login` | `{username, password, device_name?, otp?, recovery_code?}` returns `{token, user}`. See [Signing in](#signing-in-and-two-step-sign-in) for the error codes. Failed passwords and codes count toward the limiter shared with the web sign-in: 5 failures in 5 minutes from one IP (or for one username from one IP), or 20 for one username from all IPs in 15 minutes, then 429 `rate_limited` |
| `POST /auth/forgot-password` | `{email}` always answers the same |
| `GET /shared/recipes/{token}` | public recipe (no notes, ratings or comments; author only if the admin setting allows) |
| `GET /shared/collections/{token-or-slug}` and `/recipes/{id}` | public collection / a recipe in it |
| `GET /shared/mealplan/{token}?from&to&week` | public plan |

### Account
| | |
|---|---|
| `POST /auth/logout` | revoke this token |
| `GET /auth/tokens`, `DELETE /auth/tokens/{id}` | list (`id, name, created_at, last_used_at, expires_at, current`) / revoke devices |
| `GET /me`, `PATCH /me` | `{email}`. Both return the user object `{id, username, email, is_admin, mfa_enabled, must_change_password, created_at}` |
| `POST /me/password` | `{current_password, new_password}`. Wrong passwords here, on `DELETE /me` and on the `/me/mfa` endpoints count toward the sign-in limiter (429 when locked out) |
| `DELETE /me` | `{password}` deletes your account and everything you added; 422 for the last admin |
| `GET /me/mfa` | `{enabled, enabled_at, recovery_codes_left}` |
| `POST /me/mfa/setup` | starts two-step sign-in: `{secret, otpauth_uri}` (base32 secret; show the URI as a QR code). Nothing changes until `enable`; the setup lasts 15 minutes. 409 if it's already on |
| `POST /me/mfa/enable` | `{code}` (6 digits from the app) turns it on and returns `{recovery_codes: [10], user}`, shown once. Every other token and browser session is signed out; this token stays. 403 `invalid_mfa_code`, 422 if the setup expired |
| `DELETE /me/mfa` | `{password, code}` turns it off; `code` is a TOTP or a recovery code (or send `recovery_code`). Signs out other devices. 403 `invalid_credentials` / `invalid_mfa_code` |
| `POST /me/mfa/recovery-codes` | `{password, code}` (a TOTP, not a recovery code) replaces the recovery codes: `{recovery_codes}` |

### Recipes
| | |
|---|---|
| `GET /recipes` | `q`, `ingredient`, `cat` (repeatable), `collection`, `favorites=1`, `sort` = `newest\|oldest\|title_az\|title_za`, `page`, `per_page` |
| `GET /recipes/recent` | recently cooked, each with `cooked` ("3 days ago"); `limit` |
| `GET /recipes/random` | `cat`, `favorites` |
| `POST /recipes` | `title` (required), `description`, `ingredients`, `instructions`, `prep_time`, `cook_time`, `servings`, `source_url`, `notes`, `image_url` (an http(s) link, or a `recipe_…` name from this server), `calories_per_serving` (whole number 0-20000; `null` or `""` clears it), `category_ids[]`, `image_file` (multipart) |
| `GET /recipes/{id}` | full detail: sections, `nutrition` (estimate), `calories_per_serving`, `nutrition_facts` (see [Nutrition](#nutrition)), `my_rating`, `made_count`, `last_made`, `collections`, `comments`, `share_url`, `can_edit` |
| `PATCH /recipes/{id}` | any subset of the create fields |
| `DELETE /recipes/{id}` | returns `{restore_token, expires_in}` |
| `POST /recipes/restore/{token}` | undo within 24 h |
| `POST /recipes/{id}/duplicate` | |
| `PUT /recipes/{id}/image` (multipart `image_file`), `DELETE`, `POST .../image/localise` | |
| `PUT` / `DELETE /recipes/{id}/favorite` | idempotent; returns `{favorited}` |
| `PUT /recipes/{id}/rating` `{score: 1-5}`, `DELETE` | returns `{my_rating, avg_rating, rating_count}` |
| `GET` / `POST /recipes/{id}/comments` `{text}`, `DELETE /comments/{id}` | |
| `PUT /recipes/{id}/notes` | `{notes}` |
| `POST` / `DELETE /recipes/{id}/share` | returns `{share_url}` |
| `POST /recipes/{id}/made` | log a cook. No body, JSON `{note?}`, or multipart `note` + `photo`. `201` with a [cook-log entry](#cook-history) plus `made_count`; `422` if `photo` isn't an image |
| `GET /recipes/{id}/cook-history` | `{items: [entry]}`, your cooks of this recipe, newest first |
| `POST /recipes/{id}/email` | `{email}`. 10 per user per hour (shared with the website), then 429 `rate_limited` |
| `GET /categories`, `POST` (admin) `{name}`, `DELETE /categories/{id}` (admin) | |

### Import (nothing saves until `/import/save`, except the bulk forms)
| | |
|---|---|
| `POST /import/url` | `{url}` returns `{kind, draft, source_url, image_name, image_url, raw_text, source_nutrition, warning}`. `source_nutrition` is what the site published per serving, `{kcal, protein, fat, carbs, serving_size}` (each may be null), or null. The other previews return it as null |
| `POST /import/caption` | `{caption, title?}` pasted text or social caption |
| `POST /import/photo` | multipart `photos` (in order), `photo_title?`, `use_as_cover?` (OCR) |
| `POST /import/pdf` | one file in `pdf_files` returns a draft; several are saved directly |
| `POST /import/urls` | `{urls: []}` (max 20) saved directly; `{imported[], failed[]}`. Links not started within 25 seconds come back in `failed` with code `not_tried` |
| `POST /import/save` | the (edited) `draft` fields plus `source_url`, `image_name`, `use_image`, `source_nutrition` (pass back the preview's object, or null) and optional `calories_per_serving`; returns the recipe (201) |

### Nutrition

Recipe detail carries three related keys:

- `calories_per_serving`: int or null, the figure the cook typed in.
- `nutrition`: the ingredient estimate in the original shape, kept for older clients: `{kcal, protein, fat, carbs, matched, total_lines, servings, per_serving: {kcal, protein, fat, carbs} | null}`, or null when under half the countable lines are recognised. Numbers are never null. `matched` counts recognised lines including salt, spices and garnishes; `per_serving` is present whenever `servings` is 1 or more.
- `nutrition_facts`: what to show, or null when there is no figure at all:

```json
{
  "source": "manual" | "recipe" | "estimate",
  "servings": 4,
  "yield_unit": "serving",
  "per_serving": {"kcal": 512, "protein": 31.2, "fat": 18.4, "carbs": 52.0},
  "total": {"kcal": 2048, "protein": 124.8, "fat": 73.6, "carbs": 208.0},
  "estimate": {
    "kcal": 2010, "protein": 120.3, "fat": 70.1, "carbs": 205.6,
    "confidence": "high" | "medium" | "low",
    "matched": 9, "counted_lines": 10, "total_lines": 13,
    "lines": [{"text": "2 cups plain flour", "food": "plain flour", "grams": 240, "kcal": 874, "status": "matched"}]
  }
}
```

- **Precedence:** `manual` (`calories_per_serving` is set) beats `recipe` (the source site published calories, kept from import) beats `estimate`.
- **servings / yield_unit:** parsed from the recipe's servings text. "Serves 4-6" is 4; "Makes 12 cookies" is 12 with `yield_unit` "cookies" (show "per cookie"); anything about people or servings is "serving". `servings` is null when there is no number.
- **per_serving:** for `manual`, `kcal` is the typed figure and protein, fat and carbs come from the recipe source when it has them, else from the estimate divided by servings, else null. For `recipe`, all four come from the source (any may be null). For `estimate`, it is the estimate divided by servings, or null when servings is unknown.
- **total:** for `manual` and `recipe`, `per_serving` times `servings`, or null when servings is unknown. For `estimate`, the estimate's totals.
- **estimate:** present whenever the ingredients can be estimated, whatever the source, so a client can show "our estimate" beside a typed or published figure. Totals are for the whole recipe. `lines` lists every ingredient line (headings left out) with `status`: `matched` (counted), `negligible` (salt, pepper, spices, small herbs, water, raising agents, stock cubes, plus optional, garnish and to-taste lines: shown, not counted) or `unmatched` (not recognised). `food`, `grams` and `kcal` may be null. `matched` and `counted_lines` leave the negligible lines out. `confidence` is the share of counted lines matched with a stated quantity: high at 85% or more, medium at 60% or more, else low. There is no estimate when under half the counted lines match.
- **Rounding:** kcal are integers, protein, fat and carbs one decimal.
- Food values per 100 g come from USDA FoodData Central (`static/nutrition-foods.json`); cups of solids use `grams_per_cup` from `GET /units`.

### Collections (your own)
`GET/POST /collections` (`name`, `description`, `slug`, `category_id`, `cover_image`), `GET/PATCH/DELETE /collections/{id}` (`remove_cover`), `POST/DELETE /collections/{id}/share`, `POST /collections/{id}/recipes` `{recipe_id}`, `DELETE /collections/{id}/recipes/{rid}`, `PUT /collections/{id}/order` `{order: [recipe ids]}`. Detail has `recipes` (manual first, then category-linked) and `manual_recipe_ids` (the removable ones).

Deleting is a soft delete: `DELETE /collections/{id}` returns `200` `{"ok": true, "restorable_until": "<ISO time>"}` and the collection disappears everywhere at once (lists, detail, a recipe's `collections`, the shelf, public links by token or slug). `POST /collections/{id}/restore` (owner) brings it back within 30 days and returns the detail; `404` if it isn't deleted or the 30 days are up. After that it is purged for good (on the next list call).

### Meal plan
`GET /mealplan?from&to` (or `?week=offset`; default this Monday to Sunday; max 92 days), `POST /mealplan` `{recipe_id, date, meal_type}`, `PATCH /mealplan/{id}` `{date?, meal_type?, recipe_id?}`, `DELETE /mealplan/{id}`, `POST /mealplan/shopping` `{from, to}` or `{week}`, `POST /mealplan/auto-generate` `{week?, meal_types?}`, `POST/DELETE /mealplan/share`. `meal_type` is `breakfast|lunch|dinner|snack`.

`GET /mealplan/export.ics?week=offset` or `?from&to` returns the plan as an RFC 5545 calendar (`text/calendar`, an attachment): one all-day event per entry, `SUMMARY` `Dinner: <title>`, a link to the recipe in `DESCRIPTION` and `URL`, and `UID` `mealplan-<id>@spoonmate`, so importing again updates rather than duplicates. The web app has the same at `/mealplan/export.ics?week=offset` (the "Download for Calendar" button).

### Cook history
Every entry (from `/made`, `/cook-history` and `/cook-log`) has this shape:

```json
{"id": 7, "cooked_at": "2026-11-04T08:15:00+00:00", "note": "More garlic next time",
 "photo_url": "/admin/uploads/cook_ab12cd34.jpg",
 "recipe": {"id": 3, "title": "Risotto", "image_url": "/admin/uploads/recipe_x.jpg"}}
```

`photo_url` is `null` when there's no photo. All of these are yours only; anyone else's entry is `404`.

| | |
|---|---|
| `GET /cook-log?limit=30&before={id}` | `{entries, next_before}`, newest first across every recipe. `limit` max 100. Pass `next_before` back as `before` for the next page; `null` means no more |
| `PATCH /cook-log/{id}` | `{note}`; returns the entry |
| `POST /cook-log/{id}/photo` | multipart `photo`; adds or replaces it (the old file is deleted); returns the entry |
| `DELETE /cook-log/{id}/photo` | returns the entry with `photo_url: null` |
| `DELETE /cook-log/{id}` | `204`. Deleting a recipe deletes its cook history and photos too |

### Shopping list
`GET /shopping` returns `{store, aisle_order, version, items[]}` (each item has `aisle`, `store_url` and `recipe_title` when it came from a recipe; group by `aisle` in `aisle_order`). Every item also has `added_by` `{id, username}` and `mine` (you added it). `version` is an opaque string that changes on any add, edit, tick or delete by anyone sharing the list; poll `GET /shopping/version` (`{version}`) and refetch when it changes. `POST /shopping/items` `{name}` or `{names: []}` (same item + compatible unit combines quantities; returns `{added, merged}`). `POST /shopping/recipe/{id}` optional `{items: [lines]}`. `PATCH /shopping/items/{id}` `{checked?, name?}`. `DELETE /shopping/items/{id}`. `DELETE /shopping/items` clears all, or only ticked with `?checked=1`.

In a [household](#households) all of this acts on the shared list: you see every member's items, can tick, rename or delete any of them, clear-all and clear-ticked clear for everyone, and adding an item combines with a matching one whoever added it. An item outside your list is `403`.

### Households
People who share one shopping list. Every call returns the same shape:

```json
{"household": {"id": 1, "name": "Home", "invite_code": "K7QM-W3XD", "is_owner": true,
               "members": [{"id": 1, "username": "sam"}, {"id": 4, "username": "alex"}]}}
```

or `{"household": null}` when you're not in one.

| | |
|---|---|
| `GET /household` | yours |
| `POST /household` | `{name}`; `201`. `409` if you're already in one |
| `POST /household/join` | `{code}`, any case, with or without the dash or spaces. `404` for an unknown code, `409` if you're already in one. Items already on your list join the shared one |
| `POST /household/leave` | your own items leave with you; if you were the owner, the member who joined first takes over; the last one out deletes the household |
| `POST /household/code` | owner only (`403` otherwise): a new invite code; the old one stops working |

Invite codes are 8 characters without 0, O, 1, I or L, shown as `ABCD-EFGH`.

### Guides and calculators
`GET /extras`, `POST/DELETE /extras/{slug}/share`. `GET /calculators`, `GET /calculators/{id}`; admin: `POST`, `PATCH`, `DELETE`.

### Admin (admin tokens only)
When the site setting **Require two-step sign-in for admins** is on, an admin without it gets `403 mfa_enrolment_required` here until they enrol (`/me/mfa/setup`).

`GET/POST /admin/users` (create returns `temp_password` unless it was emailed), `PATCH/DELETE /admin/users/{id}` (`username`, `email`, `is_admin`, `new_password`). Each user is the full user object, including `mfa_enabled` and `must_change_password`. New users, and users whose password an admin sets (not your own), get `must_change_password: true`.

`POST /admin/users/{id}/mfa/reset` turns off another user's two-step sign-in (a lost phone and no recovery codes) and signs them out everywhere; returns the updated user. Send `{code}` (your own 6-digit authenticator code, not a recovery code) if you use two-step sign-in, otherwise `{password}` (your own password). Failures count toward the sign-in limiter: 403 `invalid_mfa_code` (wrong code), 403 `invalid_credentials` (wrong password), 429 `rate_limited`, 404 unknown user, 422 `validation` if that user doesn't use two-step sign-in or it's your own account (use `DELETE /me/mfa`).

`GET/PATCH /admin/settings` (`site_name`, `public_show_author`, `require_admin_mfa` (422 unless you use two-step sign-in yourself), `store_name`, `store_search_url` with `{q}`, `logo_file` multipart, `remove_logo`).

## Not in the API (yet)

Backup export/import and the Mealie importer stay web-only (large files, admin-only). Print, export-as-text and cook mode are presentation: a client builds them from `ingredient_sections` / `instruction_sections`. The unit converter is client-side in the web app too.

## Trying it

```bash
TOKEN=$(curl -s localhost:5000/api/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"me","password":"..."}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])')
curl -s localhost:5000/api/v1/recipes?q=soup -H "Authorization: Bearer $TOKEN"
```

Over the internet, serve it behind HTTPS (set `COOKIE_SECURE=1`, `TRUSTED_PROXY=1` behind a proxy): iOS refuses plain HTTP by default and the bearer token is a password.
