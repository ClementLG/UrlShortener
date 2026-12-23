import datetime
import hashlib
import re
import secrets
import string
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

ALPHABET = string.ascii_letters + string.digits

ALLOWED_DURATIONS = {
    '1h': datetime.timedelta(hours=1),
    '24h': datetime.timedelta(hours=24),
    '48h': datetime.timedelta(hours=48),
    '1w': datetime.timedelta(weeks=1),
    '30d': datetime.timedelta(days=30),
}

# Common marketing/analytics tracking query parameters removed when strip_tracking is enabled
_TRACKING_PARAM_NAMES = frozenset({
    'fbclid', 'gclid', 'gbraid', 'wbraid', 'dclid', 'msclkid', 'yclid',
    'twclid', 'ttclid', 'igshid', 'igsh', 'mc_cid', 'mc_eid',
    '_hsenc', '_hsmi', 'hsctatracking', 'si', 'spm', 'ref_src', 'ref_url',
    'mkt_tok', 'vero_id', 'oly_enc_id', 'oly_anon_id', 's_cid', 'icid',
})

RESERVED_CODES = frozenset({
    'api',
    'stats',
    'apidocs',
    'openapi.json',
    'static',
    'health',
    'favicon.ico',
    'robots.txt',
    'test',
    'lang',
})

# Messaging & social link-preview crawler user-agent substrings that should not consume uses_limit.
# Keep these specific to preview bots — avoid broad app tokens (e.g. 'pinterest', 'snapchat',
# 'line/', 'teams') that also appear in real in-app mobile/desktop browser User-Agents.
_PREVIEW_BOT_SIGNATURES = (
    'slackbot',
    'discordbot',
    'whatsapp',
    'telegrambot',
    'facebookexternalhit',
    'facebot',
    'twitterbot',
    'linkedinbot',
    'skypeuripreview',
    'applebot',
    'bingpreview',
    'embedly',
    'pinterestbot',
    'vkshare',
    'mattermost',
    'microsoftpreview',
    'snap url preview',
    'linespider',
    'google-read-aloud',
    'meta-externalagent',
)

_DOMAIN_PATTERN = re.compile(
    r'^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9]{2,59})$'
)
_SHORT_CODE_PATTERN = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]*$')
_CUSTOM_SLUG_PATTERN = re.compile(r'^[A-Za-z0-9](?:[A-Za-z0-9_-]*[A-Za-z0-9])?$')
_SLUG_TOKEN_SPLIT_RE = re.compile(r'[-_]+')
_HOST_PORT_PATTERN = re.compile(r'^[a-zA-Z0-9.-]+:\d+(?:/.*)?$')
_SCHEME_PATTERN = re.compile(r'^[a-zA-Z][a-zA-Z0-9+.-]*:')
_CONTROL_CHARS_RE = re.compile(r'[\x00-\x1f\x7f]+')
_FORBIDDEN_UNICODE_CATEGORIES = frozenset({'Cc', 'Cf', 'Cs', 'Co', 'Cn'})


def is_preview_bot(user_agent: str | None) -> bool:
    """Return True if User-Agent belongs to a known messaging/social link-preview fetcher."""
    if not user_agent:
        return False
    ua = user_agent.lower()
    return any(sig in ua for sig in _PREVIEW_BOT_SIGNATURES)


def is_valid_short_code(code: str, max_length: int = 2048) -> bool:
    """Return True if code is strictly ASCII alphanumeric (plus optional _/-) within max_length."""
    return isinstance(code, str) and 1 <= len(code) <= max_length and _SHORT_CODE_PATTERN.match(code) is not None


def validate_custom_slug(
    slug: str,
    min_length: int = 4,
    max_length: int = 32,
    banned_words: tuple[str, ...] | list[str] = (),
    external_banned_words: frozenset[str] = frozenset(),
) -> tuple[bool, str | None]:
    """Validate an optional user-supplied custom slug against syntax, reserved names, and banned words."""
    if not isinstance(slug, str):
        return False, "The 'custom_slug' must be a string."

    cleaned = slug.strip()
    if len(cleaned) < min_length or len(cleaned) > max_length:
        return False, f"Custom alias must be between {min_length} and {max_length} characters."

    if not _CUSTOM_SLUG_PATTERN.match(cleaned) or '--' in cleaned or '__' in cleaned:
        return False, 'Custom alias may only contain letters, numbers, single hyphens, or underscores.'

    lower = cleaned.lower()
    if lower in RESERVED_CODES:
        return False, 'This custom alias is reserved.'

    if banned_words or external_banned_words:
        tokens = set(tok for tok in _SLUG_TOKEN_SPLIT_RE.split(lower) if tok)
        compact = ''.join(_SLUG_TOKEN_SPLIT_RE.split(lower))

        for raw_word in banned_words:
            word = str(raw_word).strip().lower()
            if not word:
                continue
            word_compact = ''.join(_SLUG_TOKEN_SPLIT_RE.split(word))
            if not word_compact:
                continue
            if len(word_compact) <= 4:
                if lower == word or word in tokens or word_compact in tokens:
                    return False, 'This custom alias is not allowed.'
            else:
                if word_compact in compact:
                    return False, 'This custom alias is not allowed.'

        # External words are already normalized to lowercase ASCII without accents
        if external_banned_words:
            if tokens & external_banned_words or compact in external_banned_words:
                return False, 'This custom alias is not allowed.'
            for ext_word in external_banned_words:
                if len(ext_word) >= 5 and ext_word in compact:
                    return False, 'This custom alias is not allowed.'

    return True, None


def utc_now() -> datetime.datetime:
    """Return current timezone-aware UTC datetime."""
    return datetime.datetime.now(datetime.timezone.utc)


def format_utc_db(dt: datetime.datetime) -> str:
    """Format a datetime as UTC 'YYYY-MM-DD HH:MM:SS' for SQLite storage and comparison."""
    return dt.astimezone(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def format_utc_iso(dt: datetime.datetime) -> str:
    """Format a datetime as UTC ISO-8601 string with trailing 'Z'."""
    return dt.astimezone(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def parse_utc_datetime(value: str) -> datetime.datetime:
    """Parse stored UTC timestamp strings (including legacy microsecond formats)."""
    cleaned = value.strip()
    if cleaned.endswith('Z'):
        cleaned = cleaned[:-1] + '+00:00'
    dt = datetime.datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def calculate_expiration_date(duration: str) -> datetime.datetime:
    """Return UTC expiration datetime for a valid duration key."""
    if duration not in ALLOWED_DURATIONS:
        raise ValueError(f"Invalid duration '{duration}'. Allowed values: {', '.join(ALLOWED_DURATIONS)}.")
    return utc_now() + ALLOWED_DURATIONS[duration]


def generate_short_code(length: int) -> str:
    """Generate a cryptographically random URL-safe short code."""
    while True:
        code = ''.join(secrets.choice(ALPHABET) for _ in range(length))
        if code.lower() not in RESERVED_CODES:
            return code


def normalize_url(raw_url: str) -> str:
    """Trim whitespace and prepend https:// when no URL scheme is provided."""
    url = raw_url.strip()
    if not url:
        return url
    if '://' not in url:
        if _HOST_PORT_PATTERN.match(url) or not _SCHEME_PATTERN.match(url):
            url = 'https://' + url
    return url


def strip_tracking_params(url: str) -> str:
    """Remove common marketing/analytics tracking query params while keeping functional params."""
    try:
        parsed = urlparse(url)
        if not parsed.query:
            return url
        pairs = parse_qsl(parsed.query, keep_blank_values=True)
        filtered = [
            (k, v)
            for k, v in pairs
            if not (k.lower().startswith('utm_') or k.lower() in _TRACKING_PARAM_NAMES)
        ]
        if len(filtered) == len(pairs):
            return url
        new_query = urlencode(filtered, doseq=True)
        return urlunparse((
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            new_query,
            parsed.fragment,
        ))
    except ValueError:
        return url


def generate_delete_token() -> tuple[str, str]:
    """Generate a random revocation token and its SHA-256 hex digest for DB storage."""
    token = secrets.token_urlsafe(24)
    digest = hashlib.sha256(token.encode('utf-8')).hexdigest()
    return token, digest


def hash_delete_token(token: str) -> str:
    """Return SHA-256 hex digest of a revocation token."""
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def is_valid_url(url: str, max_length: int = 4096) -> bool:
    """Validate that url is a well-formed http/https URL without embedded credentials or BiDi chars."""
    if not isinstance(url, str) or not url or len(url) > max_length:
        return False
    if any(
        ch.isspace()
        or ord(ch) < 32
        or ord(ch) == 127
        or unicodedata.category(ch) in _FORBIDDEN_UNICODE_CATEGORIES
        for ch in url
    ):
        return False
    # Reject raw backslashes to eliminate RFC-3986 vs WHATWG browser parser differentials
    if '\\' in url:
        return False

    try:
        parsed = urlparse(url)
        if parsed.scheme.lower() not in ('http', 'https'):
            return False

        # Reject embedded credentials (userinfo phishing trick: https://bank.com@evil.tld)
        if parsed.username is not None or parsed.password is not None:
            return False

        # Accessing parsed.port validates that the port is numeric and in 0..65535
        port = parsed.port
        if port is not None and not (1 <= port <= 65535):
            return False

        hostname = parsed.hostname
        if not hostname:
            return False

        ascii_host = hostname.rstrip('.').encode('idna').decode('ascii').lower()
        if len(ascii_host) > 253:
            return False

        return _DOMAIN_PATTERN.match(ascii_host) is not None
    except (ValueError, UnicodeError):
        return False


def sanitize_for_log(value: str, max_len: int = 200) -> str:
    """Strip control characters (including CR/LF) to prevent log injection."""
    cleaned = _CONTROL_CHARS_RE.sub(' ', str(value))
    if len(cleaned) > max_len:
        return cleaned[:max_len] + '...'
    return cleaned


def redact_url_for_log(url: str) -> str:
    """Return scheme://netloc/path without query parameters or fragments for safe logging."""
    try:
        parsed = urlparse(url)
        base = f'{parsed.scheme}://{parsed.netloc}{parsed.path}'
        if parsed.query:
            base += '?<redacted>'
        return sanitize_for_log(base, max_len=200)
    except ValueError:
        return sanitize_for_log(url, max_len=200)
