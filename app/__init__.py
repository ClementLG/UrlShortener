import logging
from logging.handlers import TimedRotatingFileHandler
import os
import sys

from flask import Flask, abort, request
from werkzeug.middleware.proxy_fix import ProxyFix

from . import db as db_module
from .config import config_by_name
from .errors import errors_bp
from .extensions import limiter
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
            x_prefix=trust_proxy,
        )

    limiter.init_app(app)
    db_module.init_app(app)

    app.register_blueprint(errors_bp)
    app.register_blueprint(main_bp)

    # Security headers on all responses
    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('X-Frame-Options', 'DENY')
        response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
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
