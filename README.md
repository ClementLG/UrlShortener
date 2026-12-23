# URL Shortener

A simple, fast, self-hosted URL shortener built with Python, Flask, and SQLite. It provides a clean web UI, a JSON REST API with OpenAPI/Swagger documentation, link expiration, usage limits, and click statistics.

## Features

- **URL Shortening**: Shorten long URLs (or generate intentionally very long URLs via the advanced option).
- **Expiration**: Choose link lifetimes of `24h`, `48h`, or `1w` (stored in UTC with automatic cleanup).
- **Usage Limits**: Optionally cap the total number of clicks per link (enforced atomically).
- **Statistics**: HTML stats page (`/stats/<short_code>`) and JSON API (`/api/urls/<short_code>`).
- **OpenAPI / Swagger UI**: Interactive API docs at `/apidocs/` backed by `/openapi.json`.
- **Rate Limiting**: Configurable per-endpoint rate limiting via Flask-Limiter.
- **Production-Ready Docker Setup**: Python 3.13 slim image, non-root user, Gunicorn WSGI server, healthcheck (`/health`), persistent SQLite volume, and Docker log rotation.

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
