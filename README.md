# URL Shortener

A simple, fast, self-hosted URL shortener built with Python, Flask, and SQLite. It provides a clean web UI, a JSON REST API with OpenAPI/Swagger documentation, link expiration, usage limits, and click statistics.

## Features

- **URL Shortening & Custom Aliases**: Shorten long URLs, optionally pick a custom alias (with configurable banned-words filtering backed by LDNOOBW EN+FR), clean marketing trackers (`utm_*`, `fbclid`, `gclid`, `si`…), or generate intentionally very long URLs.
- **Privacy & Control**: Optional password protection (`scrypt`), 1-click *Burn after reading* self-destruct links, and instant creator revocation (`DELETE /api/urls/<code>` with `X-Delete-Token`, no account needed).
- **1-Click QR Code & Native Mobile Share**: Client-side SVG/PNG QR Code generation and Web Share API on mobile, plus instant Paste button and global `Ctrl+V` shortcut.
- **Expiration & Smart SQLite Maintenance**: Lifetimes of `1h`, `24h`, `48h`, `1w`, or `30d` (UTC) with deterministic batched background purging, WAL checkpointing, and `PRAGMA optimize`.
- **Usage Limits & Preview-Bot Protection**: Atomic click caps (`uses_limit`) protected against `HEAD` probes and messaging link-preview bots (Slack, Discord, WhatsApp, Telegram, Teams, etc.).
- **Bilingual UI (FR / EN) & Light/Dark Mode**: Auto-detected language and theme with instant toggles, zero FOUC, and 100 % locally vendored Bootstrap (zero external CDN calls, pure `'self'` CSP).
- **Statistics**: HTML stats page (`/stats/<short_code>`) and JSON API (`/api/urls/<short_code>`).
- **OpenAPI / Swagger UI**: Interactive API docs at `/apidocs/` backed by `/openapi.json` (disabled by default in prod).
- **Rate Limiting**: Configurable per-endpoint rate limiting via Flask-Limiter (IPv6 `/64` grouping).
- **Configurable Anti-Abuse Protection**: Contextual phishing/impersonation risk scoring, chained-shortener and executable download blocking, optional destination preview page for sensitive/ambiguous links, allowlist/blocklist overrides, external open-source lists with local staging & fallback, and optional Google Safe Browsing v4 check.
- **Production-Ready Docker Setup**: Python 3.13 slim image, non-root user, Gunicorn WSGI server, healthcheck (`/health`), persistent SQLite volume, `read_only` rootfs, and Docker log rotation.

## Quick Start with Docker

1. **Clone the repository:**
   ```bash
   git clone https://github.com/ClementLG/UrlShortener.git
   cd UrlShortener
   ```

2. **(Optional) Configure environment variables:**
   ```bash
   cp .env.example .env
   ```

3. **Build and start:**
   ```bash
   docker compose up -d --build
   ```

4. **Access the app:**
   - Web UI: `http://localhost:5000`
   - API Docs (Swagger UI): `http://localhost:5000/apidocs/`
   - Healthcheck: `http://localhost:5000/health`

SQLite data is persisted automatically in the `urlshortener_data` Docker volume (`/app/data/urls.db`) and is **not** wiped on container restarts.

## Running Locally (Without Docker)

```bash
python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows PowerShell:
.venv\Scripts\Activate.ps1

pip install -r requirements.txt
flask --app app run --debug
```

To run the test suite locally:
```bash
python -m unittest discover -s tests -v
```

To run the full test suite + live container smoke tests via Docker Compose:
```bash
docker compose -f docker-compose.dev.yml up --build --abort-on-container-exit --exit-code-from tests
```

To spin up an isolated dev/test instance (ephemeral in-memory DB on `http://127.0.0.1:5001`, rate limiting disabled):
```bash
docker compose -f docker-compose.dev.yml up --build web
```

To explicitly reset the database schema:
```bash
flask --app app init-db --reset
```

To manually refresh configured external anti-abuse lists:
```bash
flask --app app refresh-lists
```

## External Anti-Abuse Lists

Curated open-source lists are declared in a single place (`app/config.py`) and toggled with simple booleans:
- `ABUSE_EXTERNAL_LISTS_ENABLED=true|false` — master toggle for all external/local lists.
- `ABUSE_USE_DEFAULT_LISTS=true|false` — includes the 7 built-in maintained feeds automatically:
  - **Sensitive (preview page)**: [MISP `bank-website`](https://github.com/MISP/misp-warninglists) (+ native `.gouv.fr`, `.gov`, `.bank`, etc.)
  - **Block**: [MISP `url-shortener`](https://github.com/MISP/misp-warninglists), [URLhaus Malware (abuse.ch)](https://urlhaus.abuse.ch/), [OpenPhish](https://openphish.com/), and [HaGeZi TIF Mini](https://github.com/hagezi/dns-blocklists).
  - **Banned words (custom aliases)**: [LDNOOBW](https://github.com/LDNOOBW/List-of-Dirty-Naughty-Obscene-and-Otherwise-Bad-Words) (`en` + `fr`), complemented by built-in reserved/brand/phishing terms.
- **Annex extra lists** via comma-separated HTTPS URLs or local file paths in `ABUSE_SENSITIVE_LISTS`, `ABUSE_BLOCK_LISTS`, `ABUSE_ALLOW_LISTS`, or `CUSTOM_SLUG_BANNED_WORD_LISTS` (automatically merged with defaults without duplicates).

Supported formats are auto-detected: MISP warninglist JSON, JSON arrays, plain-text (1 domain/line), `hosts` files (`0.0.0.0 domain`), and Adblock syntax (`||domain^`). Each update downloads to a temporary staging file, validates parsing before atomically replacing the local copy in `/app/data/lists_cache`, and automatically falls back to the previous local copy on error. Automatic periodic updates are controlled via `ABUSE_LISTS_AUTO_UPDATE` and `ABUSE_LISTS_REFRESH_HOURS` (default `24h`), and list status/last-update dates are visible via the **Protection lists** button in the web UI (`GET /api/lists`).

## API Usage

### Create a Short URL

`POST /api/urls` (`Content-Type: application/json`)

```json
{
  "long_url": "https://example.com/some/long/path",
  "duration": "24h",
  "uses_limit": 100,
  "long_url_option": false
}
```

**Response (`201 Created`):**

```json
{
  "short_url": "http://localhost:5000/aBc123",
  "short_code": "aBc123",
  "long_url": "https://example.com/some/long/path",
  "expires_at": "2026-12-24T10:00:00Z",
  "uses_limit": 100
}
```

### Get Link Statistics

`GET /api/urls/<short_code>`

## Project Structure

```text
UrlShortener/
├── app/
│   ├── __init__.py       # Flask application factory, logging, security headers
│   ├── config.py         # Environment-based configuration
│   ├── db.py             # SQLite connection (WAL mode), schema init & cleanup
│   ├── errors.py         # JSON & HTML error handlers
│   ├── extensions.py     # Flask-Limiter instance
│   ├── routes.py         # Web, redirect, stats, health & OpenAPI routes
│   ├── schema.sql        # Idempotent SQLite schema + expiration index
│   ├── utils.py          # URL validation, UTC helpers, secure code generation
│   ├── static/           # CSS & optimized images
│   └── templates/        # Jinja2 templates (base layout, pages, errors)
├── tests/
│   └── test_app.py       # Automated test suite
├── wsgi.py               # Gunicorn WSGI entry point
├── requirements.txt      # Python dependencies
├── Dockerfile            # Production container image
├── docker-compose.yml    # Compose stack with persistent volume & hardening
├── .dockerignore
└── .env.example
```

## Logs

In Docker, application and Gunicorn access/error logs stream directly to `stdout`/`stderr` with automatic `json-file` rotation (`10m` × 3):

```bash
docker compose logs -f
```
