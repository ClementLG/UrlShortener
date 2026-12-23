import os
import secrets
from dotenv import load_dotenv

load_dotenv()


def _parse_bool(value, default=False):
    if value is None or str(value).strip() == '':
        return default
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def _parse_int(value, default):
    if value is None or str(value).strip() == '':
        return default
    try:
        return int(str(value).strip())
    except ValueError:
        return default


def _parse_float(value, default):
    if value is None or str(value).strip() == '':
        return default
    try:
        return float(str(value).strip())
    except ValueError:
        return default


def _parse_public_base_url(value):
    cleaned = (value or '').strip().rstrip('/')
    if not cleaned:
        return ''
    if cleaned.startswith(('http://', 'https://')):
        return cleaned
    if '://' in cleaned:
        return ''
    return 'https://' + cleaned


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


# Single source of truth for curated, maintained open-source anti-abuse lists.
# Enabled when ABUSE_EXTERNAL_LISTS_ENABLED=true and ABUSE_USE_DEFAULT_LISTS=true.
DEFAULT_SENSITIVE_LISTS = (
    'https://raw.githubusercontent.com/MISP/misp-warninglists/main/lists/bank-website/list.json',
)

DEFAULT_BLOCK_LISTS = (
    'https://raw.githubusercontent.com/MISP/misp-warninglists/main/lists/url-shortener/list.json',
    'https://malware-filter.gitlab.io/malware-filter/urlhaus-filter-domains-online.txt',
    'https://openphish.com/feed.txt',
    'https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/tif.mini-onlydomains.txt',
)

# Maintained open-source profanity/banned-word lists (EN + FR) for custom aliases.
# Enabled when ABUSE_EXTERNAL_LISTS_ENABLED=true, ABUSE_USE_DEFAULT_LISTS=true,
# and CUSTOM_SLUG_BANNED_WORDS_ENABLED=true.
DEFAULT_BANNED_WORD_LISTS = (
    'https://raw.githubusercontent.com/LDNOOBW/List-of-Dirty-Naughty-Obscene-and-Otherwise-Bad-Words/master/en',
    'https://raw.githubusercontent.com/LDNOOBW/List-of-Dirty-Naughty-Obscene-and-Otherwise-Bad-Words/master/fr',
)

# Built-in core banned words for custom slugs (reserved routes, phishing/brand impersonation, critical abuse).
# Always active offline when CUSTOM_SLUG_BANNED_WORDS_ENABLED=true; complemented by DEFAULT_BANNED_WORD_LISTS.
DEFAULT_BANNED_SLUG_WORDS = (
    # Reserved / system / impersonation paths
    'admin', 'administrator', 'root', 'system', 'sysadmin', 'support', 'helpdesk',
    'api', 'stats', 'apidocs', 'openapi', 'static', 'health', 'config', 'debug',
    'login', 'logout', 'signin', 'signup', 'register', 'auth', 'oauth', 'sso',
    'account', 'compte', 'dashboard', 'settings', 'billing', 'payment', 'paiement',
    'security', 'securite', 'verify', 'verif', 'validation', 'password', 'motdepasse',
    'recovery', 'reset', 'urgent', 'alerte', 'alert', 'remboursement', 'refund',
    'wp-admin', 'wp-login', 'phpmyadmin', 'robots', 'favicon', 'sitemap', 'lang',
    # Sensitive banks / gov / major brands (prevents deceptive custom slugs)
    'paypal', 'bank', 'banque', 'credit', 'credit-agricole', 'creditagricole',
    'bnp', 'bnpparibas', 'societegenerale', 'boursorama', 'boursobank', 'revolut',
    'lcl', 'cic', 'caisse-epargne', 'credit-mutuel', 'banque-postale', 'laposte',
    'chronopost', 'colissimo', 'mondialrelay', 'impots', 'ameli', 'caf', 'urssaf',
    'ants', 'gouv', 'franceconnect', 'doctolib', 'microsoft', 'apple', 'icloud',
    'google', 'amazon', 'netflix', 'binance', 'coinbase', 'ledger', 'metamask',
    # Core abuse/malware/profanity fallback (expanded online by LDNOOBW EN + FR lists)
    'scam', 'phish', 'malware', 'ransomware', 'trojan', 'virus', 'porn', 'xxx',
    'fuck', 'shit', 'bitch', 'cunt', 'nazi', 'hitler',
    'connard', 'salope', 'putain', 'merde', 'encule', 'batard', 'fdp', 'pute', 'nique',
)


class Config:
    """Base configuration."""
    SECRET_KEY = os.environ.get('SECRET_KEY') or secrets.token_hex(32)
    DEBUG = False
    TESTING = False

    # Reject oversized HTTP bodies early (16 KiB is ample for JSON URL payloads)
    MAX_CONTENT_LENGTH = _parse_int(os.environ.get('MAX_CONTENT_LENGTH'), 16 * 1024)
    # Cache static assets (CSS, JS, images) in browsers/proxies for 1 hour (with ETag revalidation)
    SEND_FILE_MAX_AGE_DEFAULT = _parse_int(os.environ.get('STATIC_CACHE_MAX_AGE'), 3600)

    DATABASE_URI = os.environ.get('DATABASE_URI') or 'sqlite:///data/urls.db'
    SHORT_CODE_LENGTH = _parse_int(os.environ.get('SHORT_CODE_LENGTH'), 7)
    LONG_CODE_LENGTH = _parse_int(os.environ.get('LONG_CODE_LENGTH'), 2000)
    MAX_URL_LENGTH = _parse_int(os.environ.get('MAX_URL_LENGTH'), 4096)
    MAX_URLS = _parse_int(os.environ.get('MAX_URLS'), 10000)
    CLEANUP_PROBABILITY = _parse_float(os.environ.get('CLEANUP_PROBABILITY'), 0.05)

    # --- Periodic SQLite Maintenance ---
    DB_CLEANUP_ENABLED = _parse_bool(os.environ.get('DB_CLEANUP_ENABLED'), default=True)
    DB_CLEANUP_INTERVAL_MINUTES = _parse_float(os.environ.get('DB_CLEANUP_INTERVAL_MINUTES'), 30)
    DB_CLEANUP_BATCH_SIZE = _parse_int(os.environ.get('DB_CLEANUP_BATCH_SIZE'), 500)

    # --- Custom Slug (Optional Alias) ---
    CUSTOM_SLUG_ENABLED = _parse_bool(os.environ.get('CUSTOM_SLUG_ENABLED'), default=True)
    CUSTOM_SLUG_MIN_LENGTH = _parse_int(os.environ.get('CUSTOM_SLUG_MIN_LENGTH'), 4)
    CUSTOM_SLUG_MAX_LENGTH = _parse_int(os.environ.get('CUSTOM_SLUG_MAX_LENGTH'), 32)
    CUSTOM_SLUG_BANNED_WORDS_ENABLED = _parse_bool(
        os.environ.get('CUSTOM_SLUG_BANNED_WORDS_ENABLED'), default=True
    )
    CUSTOM_SLUG_BANNED_WORDS = _parse_csv(os.environ.get('CUSTOM_SLUG_BANNED_WORDS')) or []
    # Extra external/local banned-word lists to annex (comma-separated HTTPS URLs or file paths)
    CUSTOM_SLUG_BANNED_WORD_LISTS = _parse_csv(os.environ.get('CUSTOM_SLUG_BANNED_WORD_LISTS')) or []

    # --- Preview Bot / HEAD Protection ---
    IGNORE_PREVIEW_BOTS = _parse_bool(os.environ.get('IGNORE_PREVIEW_BOTS'), default=True)

    # Public canonical base URL (e.g. https://s.example.com) to prevent Host header spoofing
    PUBLIC_BASE_URL = _parse_public_base_url(os.environ.get('PUBLIC_BASE_URL'))
    # Optional comma-separated list of allowed Host headers (e.g. s.example.com)
    TRUSTED_HOSTS = _parse_trusted_hosts(os.environ.get('TRUSTED_HOSTS'))
    # Toggle Swagger/OpenAPI endpoints (/apidocs/ and /openapi.json)
    ENABLE_APIDOCS = _parse_bool(os.environ.get('ENABLE_APIDOCS'), default=True)

    # Number of trusted reverse proxies in front of the app (e.g., Traefik/Nginx).
    # Set to 0 when exposed directly without a reverse proxy.
    TRUST_PROXY_COUNT = _parse_int(os.environ.get('TRUST_PROXY_COUNT'), 1)

    # --- Rate Limiting ---
    RATELIMIT_ENABLED = _parse_bool(os.environ.get('RATELIMIT_ENABLED'), default=True)
    RATELIMIT_DEFAULT = os.environ.get('RATELIMIT_DEFAULT') or '100 per day;20 per hour'
    RATELIMIT_APPLICATION = os.environ.get('RATELIMIT_APPLICATION') or '500 per hour'
    RATELIMIT_REDIRECT = os.environ.get('RATELIMIT_REDIRECT') or '10/minute'
    RATELIMIT_API = os.environ.get('RATELIMIT_API') or '5/minute'
    # fixed-window keeps O(1) memory per key when using memory:// storage
    RATELIMIT_STRATEGY = os.environ.get('RATELIMIT_STRATEGY') or 'fixed-window'
    RATELIMIT_STORAGE_URI = (
        os.environ.get('RATELIMIT_STORAGE_URI')
        or os.environ.get('RATELIMIT_STORAGE_URL')
        or 'memory://'
    )
    RATELIMIT_HEADERS_ENABLED = True

    # --- Anti-Abuse Protection ---
    ABUSE_PROTECTION_ENABLED = _parse_bool(os.environ.get('ABUSE_PROTECTION_ENABLED'), default=True)
    # Modes: balanced (block high-risk + warn medium/sensitive), strict (block >= warn), log_only, off
    ABUSE_MODE = (os.environ.get('ABUSE_MODE') or 'balanced').strip().lower()
    ABUSE_WARN_SENSITIVE_SITES = _parse_bool(os.environ.get('ABUSE_WARN_SENSITIVE_SITES'), default=True)
    ABUSE_WARN_THRESHOLD = _parse_int(os.environ.get('ABUSE_WARN_THRESHOLD'), 40)
    ABUSE_BLOCK_THRESHOLD = _parse_int(os.environ.get('ABUSE_BLOCK_THRESHOLD'), 70)
    ABUSE_ALLOWED_DOMAINS = _parse_csv(os.environ.get('ABUSE_ALLOWED_DOMAINS')) or []
    ABUSE_BLOCKED_DOMAINS = _parse_csv(os.environ.get('ABUSE_BLOCKED_DOMAINS')) or []
    # Master switch for all external/local domain lists (built-in defaults + annexed lists)
    ABUSE_EXTERNAL_LISTS_ENABLED = _parse_bool(os.environ.get('ABUSE_EXTERNAL_LISTS_ENABLED'), default=True)
    # Include the curated open-source lists (DEFAULT_SENSITIVE_LISTS / DEFAULT_BLOCK_LISTS)
    ABUSE_USE_DEFAULT_LISTS = _parse_bool(os.environ.get('ABUSE_USE_DEFAULT_LISTS'), default=True)
    # Extra lists to annex (comma-separated HTTPS URLs or local file paths)
    ABUSE_SENSITIVE_LISTS = _parse_csv(os.environ.get('ABUSE_SENSITIVE_LISTS')) or []
    ABUSE_BLOCK_LISTS = _parse_csv(os.environ.get('ABUSE_BLOCK_LISTS')) or []
    ABUSE_ALLOW_LISTS = _parse_csv(os.environ.get('ABUSE_ALLOW_LISTS')) or []
    ABUSE_LISTS_CACHE_DIR = os.environ.get('ABUSE_LISTS_CACHE_DIR', '').strip()
    ABUSE_LISTS_AUTO_UPDATE = _parse_bool(os.environ.get('ABUSE_LISTS_AUTO_UPDATE'), default=True)
    ABUSE_LISTS_REFRESH_HOURS = _parse_float(os.environ.get('ABUSE_LISTS_REFRESH_HOURS'), 24)
    ABUSE_LIST_MAX_BYTES = _parse_int(os.environ.get('ABUSE_LIST_MAX_BYTES'), 15 * 1024 * 1024)
    SAFE_BROWSING_API_KEY = os.environ.get('SAFE_BROWSING_API_KEY', '').strip()

    # --- Logging ---
    LOG_FILE = os.environ.get('LOG_FILE', 'logs/app.log')
    LOG_LEVEL = (os.environ.get('LOG_LEVEL') or 'INFO').upper()


class ProductionConfig(Config):
    """Production configuration."""
    DATABASE_URI = os.environ.get('DATABASE_URI') or 'sqlite:///data/urls.db'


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
    ABUSE_EXTERNAL_LISTS_ENABLED = True
    ABUSE_USE_DEFAULT_LISTS = False
    ABUSE_SENSITIVE_LISTS = []
    ABUSE_BLOCK_LISTS = []
    ABUSE_ALLOW_LISTS = []
    CUSTOM_SLUG_BANNED_WORD_LISTS = []
    ABUSE_LISTS_AUTO_UPDATE = False
    DB_CLEANUP_ENABLED = False
    LOG_FILE = ''
    DATABASE_URI = 'sqlite:///:memory:'


config_by_name = {
    'production': ProductionConfig,
    'development': DevelopmentConfig,
    'testing': TestingConfig,
}
