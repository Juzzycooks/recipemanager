<p align="center">
  <img src="static/icon-192.png" alt="Spoonmate icon" width="112">
</p>

<h1 align="center">Spoonmate</h1>

<p align="center">
  <b>Your recipes, your way.</b><br>
  A self-hosted recipe manager with a web app and a native iPhone app.<br>
  Import from anywhere, plan the week, build the shopping list, and cook step by step, even offline.
</p>

<p align="center">
  <a href="https://hub.docker.com/r/juzzycooks/recipemanager"><img alt="Docker pulls" src="https://img.shields.io/docker/pulls/juzzycooks/recipemanager?logo=docker&label=pulls"></a>
  <img alt="Platforms" src="https://img.shields.io/badge/server-Docker%20%C2%B7%20Unraid-2b5d44">
  <img alt="iOS" src="https://img.shields.io/badge/iPhone-iOS%2018%2B-274e3b">
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-blue"></a>
</p>

---

## What it is

Spoonmate runs on your own server (a Docker container, at home or on Unraid) and keeps one shared library of recipes for your household. You use it from any browser, or from the iPhone app, which talks to the same server through a small JSON API.

Nothing leaves your machine except what you choose to share: public links for a recipe, a collection or a week's meal plan.

- **One container, one volume.** SQLite and your pictures live in `/app/data`. Back up the folder and you have everything.
- **Private by default.** Accounts, scrypt passwords, CSRF protection, login rate limiting, SSRF-guarded imports.
- **Works on a phone in the kitchen.** Big type, a screen that stays awake, step-by-step cooking and timers.

---

## Features

<table>
<tr>
<td width="50%" valign="top">

### Recipes
- Import from a **link** (single or bulk), **Instagram / TikTok** captions, **photos and screenshots** (OCR), **PDF** cookbooks, and **Mealie**
- Pictures are saved on your server, so dead links don't break your shelf
- Search titles and ingredients; filter by category, collection or favourites
- Favourites, 1-5 star ratings, comments, personal notes
- "I made this" history and a *Recently cooked* shelf
- Undo a delete for 24 hours; duplicate, edit, print, export, email
- Section headings (`# For the sauce`) in ingredients and method
- Rough nutrition estimate from the ingredient list

</td>
<td width="50%" valign="top">

### Plan and shop
- Weekly meal plan with breakfast, lunch, dinner and snack slots
- Auto-fill a week, drag meals around, share the plan read-only
- One tap turns the plan (or a recipe) into a shopping list
- Duplicates merge ("2 cups flour" + "1 cup flour" = "3 cups flour")
- Items grouped by **aisle** or by **recipe**
- Optional "find it at your store" link per item

</td>
</tr>
<tr>
<td width="50%" valign="top">

### Collections and sharing
- Group recipes into themed collections, or fill one from a category
- Custom covers, custom URL slugs, drag to reorder
- Public links for a recipe, a collection or a meal plan (no login)
- Public pages have cook mode, a print view, dark mode and social previews
- You decide what's public. A shared recipe shows the recipe and its notes; comments and ratings are never shown

</td>
<td width="50%" valign="top">

### Cook mode
- Full screen, one step at a time, screen kept awake
- Ingredient checklist and **½× / 1× / 2×** scaling (web)
- **Timers** found in the method text ("simmer for 20 minutes")
- On iPhone 26.1+, timers are real Clock-style alarms with a Lock Screen and Dynamic Island countdown

</td>
</tr>
<tr>
<td width="50%" valign="top">

### iPhone app
- Native SwiftUI for iOS 18+: home, search, collections, plan, shopping, settings
- **Offline**: your whole library and pictures are kept on the phone; favourites, ratings and shopping list edits made offline sync later
- **Share extension**: save a recipe from Safari with two taps
- Light, dark and five colour themes
- Admin tools for admins: site settings, users, categories

</td>
<td width="50%" valign="top">

### Admin and security
- Users with admin roles; first account becomes the admin
- SMTP email for welcome, password reset and sending recipes
- Custom site name, logo and shopping store link
- Backups: JSON or ZIP export, database download, import
- Two-step sign-in (authenticator app codes and recovery codes), on the web and in the iPhone app
- CSRF protection, login rate limiting, scrypt hashing
- Content-Security-Policy and security headers
- Uploads are re-encoded (metadata stripped) and size-capped
- Automatic database migrations on startup

</td>
</tr>
</table>

---

## Quick start

### Docker Compose

```yaml
services:
  spoonmate:
    image: juzzycooks/recipemanager:latest
    container_name: spoonmate
    ports:
      - "8114:5000"
    volumes:
      - ./data:/app/data          # recipes.db, uploads/ and the secret key live here
    environment:
      # Optional: email for welcome / password reset / "email this recipe"
      - SMTP_HOST=smtp.gmail.com
      - SMTP_PORT=465
      - SMTP_USER=you@gmail.com
      - SMTP_PASS=your-app-password
      - SMTP_FROM=you@gmail.com
      - SMTP_TLS=true
    restart: unless-stopped
```

```bash
docker compose up -d
```

> The image is published as `juzzycooks/recipemanager`. Spoonmate is the product name; the image and repo keep their original name so existing installs keep updating.

### Unraid

A Community Applications template is in this repo ([`spoonmate.xml`](spoonmate.xml)). Or add the container by hand: repository `juzzycooks/recipemanager`, port `5000` (e.g. host `8114`), and a path mapping from `/app/data` to `/mnt/user/appdata/RecipeManager` (the template's default).

### First run

1. Open `http://your-server:8114`.
2. Create your account. **The first user is the admin.**
3. Under **Admin → Site settings** set the site name, logo, and the store used for shopping-list search links.
4. Add recipes from **Add** (link, photo, PDF, Mealie or by hand), or import a backup.

### Putting it on the internet

The iPhone app works anywhere you can reach the server, but **iOS requires HTTPS** for anything that isn't on your local network, and the app's token is a password. Put Spoonmate behind a reverse proxy (Nginx Proxy Manager, Caddy, Traefik) with a certificate, then set:

| Variable | Why |
|:--|:--|
| `TRUSTED_PROXY_IPS=172.18.0.0/16` | the proxy's IP or subnet: real client IPs (`X-Forwarded-For`) for login rate limiting, trusted only from these peers |
| `PUBLIC_URL=https://recipes.example.com` | emailed and shared links always use this address, and requests for any other host name get a 400 |
| `ALLOWED_HOSTS=192.168.1.20` | optional: other names or IPs you use on the LAN (with `PUBLIC_URL` set) |
| `COOKIE_SECURE=1` | send session cookies over HTTPS only |

Keep the app off the host's ports so the only way in is through the proxy. With Nginx Proxy Manager:

```bash
docker network create proxynet
docker network connect proxynet <npm-container>   # or add the network to NPM's compose
```

Then put Spoonmate on the same network instead of publishing `8114` (see [`docker-compose.yml`](docker-compose.yml)), and forward the NPM proxy host to `http://recipemanager:5000` (the container name). Find the subnet for `TRUSTED_PROXY_IPS` with `docker network inspect proxynet`.

`TRUSTED_PROXY=1` still works but is deprecated: it trusts forwarded headers from any client, so anyone who can reach the port directly can pick their own IP.

### Two-step sign-in

Each person can turn on two-step sign-in under **My Profile → Two-step sign-in**: scan the QR code with an authenticator app (1Password, Google Authenticator, Authy and the like), enter a code to confirm, and save the 10 recovery codes it shows once. After that, signing in on the web or in the iPhone app asks for a code after the password. Each code and recovery code works once.

- Turning it on, turning it off, or changing or resetting a password signs that account out of every other browser and device.
- Turning it off or making new recovery codes needs the password and a current code. A password reset by email never turns it off.
- Lost phone and no recovery codes: an admin can reset it from **Admin → (user) → Edit**. That needs the admin's own code (or password, if the admin doesn't use two-step sign-in), and is logged.
- **Admin → Site settings → Require two-step sign-in for admins** sends any admin without it to their profile to set it up, and keeps them out of the admin pages (and admin API) until they do. It's off by default; **turn it on if the site is reachable from the internet**, after setting it up on your own account.

---

## The iPhone app

The app lives in [`IOS/`](IOS/). It is not on the App Store; build it yourself with Xcode and install it on your own phone.

```bash
brew install xcodegen
cd IOS
xcodegen generate        # creates RecipeManager.xcodeproj from project.yml
open RecipeManager.xcodeproj
```

1. In Xcode select the **RecipeManager** target and choose your **Team** under *Signing & Capabilities* (do the same for the two extensions). A free Apple ID works for installing on your own device (apps expire after 7 days); TestFlight needs the paid programme.
2. Run on your iPhone. Enter your server address and your normal username and password.

What it needs from the server: the JSON API described in [`API.md`](API.md), which ships in the same image. Keep the server and app reasonably up to date together.

Details, architecture, the offline design and the share extension are documented in [`IOS/README.md`](IOS/README.md). [`PRIVACY.md`](IOS/AppStore/PRIVACY.md) is the app's privacy policy.

**Good to know:** the ringing Clock-style timer and the Live Activity need iOS 26.1 or later and a real device (the simulator always denies AlarmKit); older iOS gets a repeating notification instead. Keychain Sharing is used so the Safari extension can see your sign-in.

---

## Configuration

| Variable | Description | Default |
|:--|:--|:--|
| `DATA_DIR` | Where the database and uploads are stored inside the container | `/app/data` |
| `FLASK_SECRET_KEY` | Session signing key | generated and saved to `DATA_DIR/.secret_key` |
| `SMTP_HOST` / `SMTP_PORT` | Mail server (`465` for Gmail SSL) | none / `587` |
| `SMTP_USER` / `SMTP_PASS` | Mail login (use an app password) | none |
| `SMTP_FROM` | Sender address | none |
| `SMTP_TLS` | Use TLS/SSL | `true` |
| `PUID` / `PGID` | Numeric user and group the app runs as (the container drops root; no account is created for them) | `99` / `100` |
| `TRUSTED_PROXY_IPS` | Comma-separated IPs/CIDRs of your reverse proxy; `X-Forwarded-For` and `-Proto` are honoured only from these | unset (headers ignored) |
| `TRUSTED_PROXY` | Deprecated: `1` trusts forwarded headers from any client. Ignored when `TRUSTED_PROXY_IPS` is set | unset |
| `PUBLIC_URL` | Public origin, e.g. `https://recipes.example.com`. Emailed and shared links use it; other `Host` headers get a 400 | unset (links follow the request) |
| `ALLOWED_HOSTS` | Extra host names/IPs accepted when `PUBLIC_URL` is set (`localhost` and `127.0.0.1` always are) | unset |
| `COOKIE_SECURE` | Set to `1` when served over HTTPS | unset |
| `PANTRY_API_KEY` | Key for the PantryTracker legacy API (`/api/recipes`) | generated in `DATA_DIR/.api_key`, shown to admins at `/api/key` |

### Data and backups

```
/app/data/
├── recipes.db        SQLite database
├── uploads/          recipe pictures, collection covers, logo
├── trash/            deleted recipes kept for 24 hours (undo)
└── .secret_key       generated session key
```

Back up this folder and you have everything. **Admin → Backup** also exports your recipes as JSON or ZIP and can download the database.

### Container hardening

The image runs with a read-only root filesystem and almost no Linux capabilities. [`docker-compose.yml`](docker-compose.yml) sets this up; with `docker run` (or Unraid's **Extra Parameters**) add:

```
--read-only --tmpfs /tmp --cap-drop=ALL --cap-add=CHOWN --cap-add=SETUID --cap-add=SETGID --cap-add=DAC_READ_SEARCH --security-opt=no-new-privileges:true
```

The entrypoint starts as root only to `chown -R PUID:PGID /app/data`, then switches to those IDs. The app writes only to `/app/data`, `/tmp` (uploads in progress, OCR) and `/dev/shm` (gunicorn).

---

## JSON API

Every part of the app is available over a token-authenticated JSON API at `/api/v1`: recipes, import, collections, meal plan, shopping list, search, sharing and admin. The iPhone app is built on it, and so can your own scripts.

```bash
TOKEN=$(curl -s https://your-server/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"me","password":"..."}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])')

curl -s 'https://your-server/api/v1/recipes?q=soup' -H "Authorization: Bearer $TOKEN"
```

The full reference is in [`API.md`](API.md).

---

## Development

Python 3.10 or newer.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# run the server on http://localhost:5000 (data goes in ./data)
DATA_DIR=./data python -c "from app import create_app; create_app().run(port=5000)"
```

The Docker image installs `requirements.lock` (every package, transitive ones included, pinned with hashes; pip refuses anything that doesn't match), not `requirements.txt`. After editing `requirements.txt`, regenerate the lock in the same base image the Dockerfile uses:

```bash
docker run --rm -v "$PWD":/w -w /w python:3.13-alpine sh -c \
  'pip install -q pip-tools && pip-compile --generate-hashes --strip-extras --allow-unsafe --no-emit-index-url -o requirements.lock requirements.txt'
```

Add `--upgrade` to move every package to the newest version the ranges allow.

iPhone tests: `xcodebuild test -project IOS/RecipeManager.xcodeproj -scheme RecipeManager -destination 'platform=iOS Simulator,name=iPhone 17'` (they decode real server responses saved in `IOS/RecipeManagerTests/Fixtures`).

### Build and publish the image

```bash
docker buildx build --platform linux/amd64,linux/arm64 \
  -t juzzycooks/recipemanager:latest -t juzzycooks/recipemanager:$(git rev-parse --short HEAD) --push .
```

Tag every push with the commit hash so a rollback is one `docker pull`.

### Project layout

```
app.py            app factory, security headers, template helpers
models.py         SQLAlchemy models
mfa.py            two-step sign-in (TOTP, recovery codes)
routes/           one blueprint per area (recipes, collections, mealplan, shopping, admin, auth, extras) and api_v1.py
scraper.py        link import (JSON-LD, microdata, common recipe plugins, Instagram/TikTok)
recipe_text.py    parses loose text (captions, PDFs, OCR) into a recipe
ocr.py            Tesseract wrapper for photo import
shopping_utils.py ingredient parsing, merging and aisle grouping
templates/        Jinja templates      static/  CSS, JS, fonts, icons, guides
IOS/              the iPhone app (SwiftUI, XcodeGen)
```

---

## Tech stack

| | |
|:--|:--|
| Server | Flask, Gunicorn, SQLAlchemy, SQLite |
| Auth | Flask-Login, scrypt, bearer tokens for the API |
| Import | BeautifulSoup, pypdf, Tesseract OCR, Pillow |
| Web | Jinja2, plain CSS and vanilla JS, self-hosted fonts |
| iPhone | SwiftUI, Observation, AlarmKit, ActivityKit, Keychain sharing, XcodeGen |
| Container | Multi-stage Alpine image for amd64 and arm64 |

---

## License

Spoonmate is released under the [MIT License](LICENSE). That covers the server and the iPhone app.

The Alegreya typeface bundled in `static/fonts/` is by The Alegreya Project Authors and is licensed separately under the SIL Open Font License 1.1 (see [`static/fonts/OFL.txt`](static/fonts/OFL.txt)).
