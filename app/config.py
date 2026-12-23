import os
import secrets
from dotenv import load_dotenv

load_dotenv()


def _parse_bool(value, default=False):
    if value is None:
        return default
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def _parse_csv(value):
    if not value:
        return None
    items = [item.strip() for item in value.split(',') if item.strip()]
    return items or None


def _parse_trusted_hosts(value):
    items = _parse_csv(value)
    if not items:
        return None
    # Keep loopback allowed so container HEALTHCHECK (127.0.0.1) keeps working
    for local_host in ('127.0.0.1', 'localhost'):
        if local_host not in items:
            items.append(local_host)
    return items


class Config:
    """Base configuration."""
    SECRET_KEY = os.environ.get('SECRET_KEY') or secrets.token_hex(32)
    DEBUG = False
    TESTING = False

    # Reject oversized HTTP bodies early (16 KiB is ample for JSON URL payloads)
    MAX_CONTENT_LENGTH = int(os.environ.get('MAX_CONTENT_LENGTH', 16 * 1024))

    DATABASE_URI = os.environ.get('DATABASE_URI', 'sqlite:///data/urls.db')
    SHORT_CODE_LENGTH = int(os.environ.get('SHORT_CODE_LENGTH', 7))
    LONG_CODE_LENGTH = int(os.environ.get('LONG_CODE_LENGTH', 2000))
    MAX_URL_LENGTH = int(os.environ.get('MAX_URL_LENGTH', 4096))
    MAX_URLS = int(os.environ.get('MAX_URLS', 10000))
    CLEANUP_PROBABILITY = float(os.environ.get('CLEANUP_PROBABILITY', 0.1))

    # Public canonical base URL (e.g. https://s.example.com) to prevent Host header spoofing
    PUBLIC_BASE_URL = os.environ.get('PUBLIC_BASE_URL', '').strip().rstrip('/')
    # Optional comma-separated list of allowed Host headers (e.g. s.example.com)
    TRUSTED_HOSTS = _parse_trusted_hosts(os.environ.get('TRUSTED_HOSTS'))
    # Toggle Swagger/OpenAPI endpoints (/apidocs/ and /openapi.json)
    ENABLE_APIDOCS = _parse_bool(os.environ.get('ENABLE_APIDOCS'), default=True)

    # Number of trusted reverse proxies in front of the app (e.g., Traefik/Nginx).
    # Set to 0 when exposed directly without a reverse proxy.
    TRUST_PROXY_COUNT = int(os.environ.get('TRUST_PROXY_COUNT', 1))

    # --- Rate Limiting ---
    RATELIMIT_ENABLED = _parse_bool(os.environ.get('RATELIMIT_ENABLED'), default=True)
    RATELIMIT_DEFAULT = os.environ.get('RATELIMIT_DEFAULT', '100 per day;20 per hour')
    RATELIMIT_APPLICATION = os.environ.get('RATELIMIT_APPLICATION', '500 per hour')
    RATELIMIT_REDIRECT = os.environ.get('RATELIMIT_REDIRECT', '10/minute')
    RATELIMIT_API = os.environ.get('RATELIMIT_API', '5/minute')
    # fixed-window keeps O(1) memory per key when using memory:// storage
    RATELIMIT_STRATEGY = os.environ.get('RATELIMIT_STRATEGY', 'fixed-window')
    RATELIMIT_STORAGE_URI = (
        os.environ.get('RATELIMIT_STORAGE_URI')
        or os.environ.get('RATELIMIT_STORAGE_URL')
        or 'memory://'
    )
    RATELIMIT_HEADERS_ENABLED = True

    # --- Logging ---
    LOG_FILE = os.environ.get('LOG_FILE', 'logs/app.log')
    LOG_LEVEL = os.environ.get('LOG_LEVEL', 'INFO').upper()


class ProductionConfig(Config):
    """Production configuration."""
    DATABASE_URI = os.environ.get('DATABASE_URI', 'sqlite:///data/urls.db')


class DevelopmentConfig(Config):
    """Development configuration."""
    DEBUG = True


class TestingConfig(Config):
    """Testing configuration."""
    TESTING = True
    RATELIMIT_ENABLED = False
    TRUST_PROXY_COUNT = 0
    TRUSTED_HOSTS = None
    PUBLIC_BASE_URL = ''
    ENABLE_APIDOCS = True
    LOG_FILE = ''
    DATABASE_URI = 'sqlite:///:memory:'


config_by_name = {
    'production': ProductionConfig,
    'development': DevelopmentConfig,
    'testing': TestingConfig,
}
