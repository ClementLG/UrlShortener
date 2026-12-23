import logging
from logging.handlers import TimedRotatingFileHandler
import os
import sys

from flask import Flask, abort, request
from werkzeug.middleware.proxy_fix import ProxyFix

from . import db as db_module
from .config import DEFAULT_BLOCK_LISTS, DEFAULT_SENSITIVE_LISTS, config_by_name
from .errors import errors_bp
from .extensions import limiter
from .lists_loader import ExternalListManager, register_cli as register_lists_cli
from .routes import main_bp

_DEFAULT_CSP = (
    "default-src 'self'; "
    "script-src 'self' https://cdn.jsdelivr.net; "
    "style-src 'self' https://cdn.jsdelivr.net; "
    "img-src 'self' data:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)

_APIDOCS_CSP = (
    "default-src 'self'; "
    "script-src 'self' https://cdn.jsdelivr.net; "
    "style-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; "
    "img-src 'self' data:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'"
)


def _merge_unique(defaults, extra) -> tuple[str, ...]:
    """Combine default and user-annexed list sources without duplicates, preserving order."""
    seen: set[str] = set()
    merged: list[str] = []
    for item in (*defaults, *(extra or ())):
        cleaned = str(item).strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            merged.append(cleaned)
    return tuple(merged)


def _resolve_external_list_sources(cfg: dict) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Resolve effective (sensitive, block, allow) list sources from config flags."""
    if not cfg.get('ABUSE_PROTECTION_ENABLED', True) or not cfg.get('ABUSE_EXTERNAL_LISTS_ENABLED', True):
        return (), (), ()

    use_defaults = bool(cfg.get('ABUSE_USE_DEFAULT_LISTS', True))
    sensitive = _merge_unique(
        DEFAULT_SENSITIVE_LISTS if use_defaults else (),
        cfg.get('ABUSE_SENSITIVE_LISTS'),
    )
    block = _merge_unique(
        DEFAULT_BLOCK_LISTS if use_defaults else (),
        cfg.get('ABUSE_BLOCK_LISTS'),
    )
    allow = _merge_unique((), cfg.get('ABUSE_ALLOW_LISTS'))
    return sensitive, block, allow


def _configure_logging(app: Flask) -> None:
    """Configure console logging (for Docker/stdout) and optional weekly file rotation."""
    log_level_name = app.config.get('LOG_LEVEL', 'INFO')
    log_level = getattr(logging, log_level_name, logging.INFO)

    app_logger = logging.getLogger('app')
    app_logger.setLevel(log_level)
    app_logger.propagate = False
    app_logger.handlers.clear()

    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(name)s - %(message)s')

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setLevel(log_level)
    stream_handler.setFormatter(formatter)
    app_logger.addHandler(stream_handler)

    log_file = app.config.get('LOG_FILE')
    if log_file:
        log_dir = os.path.dirname(os.path.abspath(log_file))
        os.makedirs(log_dir, exist_ok=True)
        file_handler = TimedRotatingFileHandler(
            log_file, when='W0', backupCount=4, encoding='utf-8'
        )
        file_handler.setLevel(log_level)
        file_handler.setFormatter(formatter)
        app_logger.addHandler(file_handler)


def create_app(config_name: str | None = None, config_overrides: dict | None = None) -> Flask:
    """Application factory for the URL Shortener Flask app."""
    env_name = config_name or os.getenv('FLASK_ENV', 'production')
    config_cls = config_by_name.get(env_name, config_by_name['production'])

    app = Flask(__name__)
    app.config.from_object(config_cls)
    if config_overrides:
        app.config.update(config_overrides)

    _configure_logging(app)

    # Trust reverse-proxy headers only when configured (e.g. Traefik/Nginx)
    trust_proxy = int(app.config.get('TRUST_PROXY_COUNT', 0))
    if trust_proxy > 0:
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=trust_proxy,
            x_proto=trust_proxy,
            x_host=trust_proxy,
            x_port=trust_proxy,
            x_prefix=0,
        )

    limiter.init_app(app)
    db_module.init_app(app)

    # Configure external open-source / local anti-abuse domain lists
    cache_dir = app.config.get('ABUSE_LISTS_CACHE_DIR') or ''
    if not cache_dir:
        db_path = db_module.get_db_path(app.config['DATABASE_URI'])
        if db_path != ':memory:':
            cache_dir = os.path.join(os.path.dirname(os.path.abspath(db_path)), 'lists_cache')

    sensitive_sources, block_sources, allow_sources = _resolve_external_list_sources(app.config)
    list_manager = ExternalListManager(
        sensitive_sources=sensitive_sources,
        block_sources=block_sources,
        allow_sources=allow_sources,
        cache_dir=cache_dir,
        refresh_hours=app.config.get('ABUSE_LISTS_REFRESH_HOURS', 24),
        auto_update=app.config.get('ABUSE_LISTS_AUTO_UPDATE', True),
        max_bytes=app.config.get('ABUSE_LIST_MAX_BYTES', 15 * 1024 * 1024),
    )
    app.extensions['abuse_lists'] = list_manager
    register_lists_cli(app)
    if list_manager.has_sources():
        list_manager.load_local_and_cached()
        list_manager.start_scheduler()

    app.register_blueprint(errors_bp)
    app.register_blueprint(main_bp)

    # Security headers on all responses
    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('X-Frame-Options', 'DENY')
        response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        response.headers.setdefault('Cross-Origin-Opener-Policy', 'same-origin')
        response.headers.setdefault('X-Permitted-Cross-Domain-Policies', 'none')
        response.headers.setdefault(
            'Permissions-Policy',
            'accelerometer=(), camera=(), geolocation=(), gyroscope=(), '
            'magnetometer=(), microphone=(), payment=(), usb=()',
        )
        csp = _APIDOCS_CSP if request.path.startswith('/apidocs') else _DEFAULT_CSP
        response.headers.setdefault('Content-Security-Policy', csp)

        if request.path.startswith('/api/') or request.path.startswith('/stats/'):
            response.headers.setdefault('Cache-Control', 'no-store')
        return response

    # Ensure database schema exists on startup (idempotent, never wipes existing data)
    with app.app_context():
        db_module.init_db(reset=False)

    # Register error testing route only in debug or testing environments
    if app.debug or app.testing:
        @app.route('/test/error/<int:error_code>')
        def test_error(error_code):
            if error_code == 400:
                abort(400, description='Test 400 (Bad Request).')
            elif error_code == 404:
                abort(404, description='Test 404 (Not Found).')
            elif error_code == 429:
                abort(429, description='100 per minute')
            elif error_code == 500:
                raise RuntimeError('Simulated 500 internal error')
            abort(400, description='Unsupported test error code.')

    return app
