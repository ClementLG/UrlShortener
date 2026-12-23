import logging
import os
import random
import sqlite3
from urllib.parse import urlparse

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
)

from .abuse import check_redirect_time_abuse, evaluate_url_abuse
from .config import DEFAULT_BANNED_SLUG_WORDS
from .db import cleanup_expired_urls, get_db
from .extensions import limiter
from .i18n import SUPPORTED_LANGS
from .utils import (
    ALLOWED_DURATIONS,
    calculate_expiration_date,
    format_utc_db,
    format_utc_iso,
    generate_short_code,
    is_preview_bot,
    is_valid_short_code,
    is_valid_url,
    normalize_url,
    parse_utc_datetime,
    redact_url_for_log,
    sanitize_for_log,
    utc_now,
    validate_custom_slug,
)

MAX_USES_LIMIT = 1_000_000_000

main_bp = Blueprint('main', __name__)
logger = logging.getLogger(__name__)


def _api_limit():
    return current_app.config['RATELIMIT_API']


def _redirect_limit():
    return current_app.config['RATELIMIT_REDIRECT']


def _public_base_url() -> str:
    """Return canonical public base URL with trailing slash."""
    configured = current_app.config.get('PUBLIC_BASE_URL')
    if configured:
        return configured.rstrip('/') + '/'
    return request.host_url


def _short_code_for_log(short_code: str) -> str:
    if len(short_code) <= 32:
        return sanitize_for_log(short_code, max_len=32)
    return f'{sanitize_for_log(short_code[:16], max_len=16)}...({len(short_code)} chars)'


def _build_openapi_spec(server_url: str) -> dict:
    return {
        'openapi': '3.0.3',
        'info': {
            'title': 'URL Shortener API',
            'version': '2.1.0',
            'description': 'Simple, fast URL shortener with expiration, usage limits, and click statistics.',
        },
        'servers': [{'url': server_url.rstrip('/')}],
        'paths': {
            '/api/urls': {
                'post': {
                    'summary': 'Create a new short URL',
                    'requestBody': {
                        'required': True,
                        'content': {
                            'application/json': {
                                'schema': {
                                    'type': 'object',
                                    'required': ['long_url'],
                                    'properties': {
                                        'long_url': {
                                            'type': 'string',
                                            'example': 'https://example.com/some/long/path',
                                            'description': 'The original URL to shorten.',
                                        },
                                        'duration': {
                                            'type': 'string',
                                            'enum': list(ALLOWED_DURATIONS.keys()),
                                            'default': '24h',
                                            'description': 'Validity period for the shortened link.',
                                        },
                                        'uses_limit': {
                                            'type': 'integer',
                                            'minimum': 1,
                                            'nullable': True,
                                            'description': 'Maximum number of allowed clicks (optional).',
                                        },
                                        'long_url_option': {
                                            'type': 'boolean',
                                            'default': False,
                                            'description': 'Generate an intentionally very long code instead of a short one.',
                                        },
                                        'custom_slug': {
                                            'type': 'string',
                                            'nullable': True,
                                            'description': 'Optional custom alias (letters, numbers, hyphens, underscores).',
                                        },
                                    },
                                }
                            }
                        },
                    },
                    'responses': {
                        '201': {
                            'description': 'Short URL created successfully.',
                            'content': {
                                'application/json': {
                                    'schema': {
                                        'type': 'object',
                                        'properties': {
                                            'short_url': {'type': 'string'},
                                            'short_code': {'type': 'string'},
                                            'long_url': {'type': 'string'},
                                            'expires_at': {'type': 'string', 'format': 'date-time'},
                                            'uses_limit': {'type': 'integer', 'nullable': True},
                                            'warning_page': {'type': 'boolean'},
                                        },
                                    }
                                }
                            },
                        },
                        '400': {'description': 'Invalid request payload or URL.'},
                        '413': {'description': 'Request payload too large.'},
                        '429': {'description': 'Rate limit exceeded.'},
                        '503': {'description': 'Service capacity limit reached.'},
                    },
                }
            },
            '/api/urls/{short_code}': {
                'get': {
                    'summary': 'Get statistics for a short URL',
                    'parameters': [
                        {
                            'name': 'short_code',
                            'in': 'path',
                            'required': True,
                            'schema': {'type': 'string'},
                        }
                    ],
                    'responses': {
                        '200': {'description': 'Link statistics.'},
                        '404': {'description': 'Short URL not found or expired.'},
                    },
                }
            },
            '/{short_code}': {
                'get': {
                    'summary': 'Redirect to the original URL',
                    'parameters': [
                        {
                            'name': 'short_code',
                            'in': 'path',
                            'required': True,
                            'schema': {'type': 'string'},
                        }
                    ],
                    'responses': {
                        '302': {'description': 'Redirect to the target URL.'},
                        '404': {'description': 'Short URL not found, expired, or depleted.'},
                    },
                }
            },
            '/api/lists': {
                'get': {
                    'summary': 'Get status and last update timestamps of anti-abuse protection lists',
                    'responses': {
                        '200': {'description': 'Protection configuration and list metadata.'},
                    },
                }
            },
            '/health': {
                'get': {
                    'summary': 'Health check endpoint',
                    'responses': {
                        '200': {'description': 'Service is healthy.'},
                        '503': {'description': 'Database check failed.'},
                    },
                }
            },
        },
    }


@main_bp.route('/', methods=['GET'])
def index():
    """Main page to create short URLs."""
    return render_template('index.html')


@main_bp.route('/lang/<lang_code>', methods=['GET'])
def set_language(lang_code):
    """Persist user language preference (fr/en) in a SameSite=Lax cookie and redirect safely."""
    if lang_code not in SUPPORTED_LANGS:
        abort(404)

    next_path = '/'
    referrer = request.referrer or ''
    if referrer:
        parsed_ref = urlparse(referrer)
        ref_host = (parsed_ref.hostname or '').rstrip('.').lower()
        req_host = (urlparse(request.host_url).hostname or '').rstrip('.').lower()
        if ref_host == req_host and parsed_ref.path.startswith('/') and not parsed_ref.path.startswith('//'):
            next_path = parsed_ref.path

    resp = redirect(next_path, code=302)
    resp.set_cookie(
        'lang',
        lang_code,
        max_age=365 * 24 * 3600,
        httponly=True,
        samesite='Lax',
        secure=request.is_secure,
    )
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@main_bp.route('/health', methods=['GET'])
@limiter.exempt
def health():
    """Health check endpoint for container orchestration."""
    try:
        db = get_db()
        db.execute('SELECT 1').fetchone()
        return jsonify(status='ok'), 200
    except sqlite3.Error:
        logger.exception('Health check failed')
        return jsonify(status='error'), 503


@main_bp.route('/favicon.ico', methods=['GET'])
@limiter.exempt
def favicon():
    """Serve favicon directly so browser requests never hit the short-code route."""
    images_dir = os.path.join(current_app.static_folder, 'images')
    return send_from_directory(images_dir, 'favicon.ico', mimetype='image/vnd.microsoft.icon')


@main_bp.route('/robots.txt', methods=['GET'])
@limiter.exempt
def robots():
    """Serve basic robots.txt without hitting the short-code route."""
    return Response('User-agent: *\nDisallow: /api/\nDisallow: /stats/\n', mimetype='text/plain')


@main_bp.route('/openapi.json', methods=['GET'])
def openapi_spec():
    """Serve the OpenAPI 3.0 specification when API docs are enabled."""
    if not current_app.config.get('ENABLE_APIDOCS', True):
        abort(404)
    return jsonify(_build_openapi_spec(_public_base_url()))


@main_bp.route('/apidocs/', methods=['GET'])
def apidocs():
    """Render Swagger UI for the OpenAPI specification when enabled."""
    if not current_app.config.get('ENABLE_APIDOCS', True):
        abort(404)
    return render_template('apidocs.html')


@main_bp.route('/api/lists', methods=['GET'])
def get_protection_lists_status():
    """Return status and last update timestamps of configured anti-abuse lists."""
    manager = current_app.extensions.get('abuse_lists')
    status = manager.get_status() if manager is not None else {
        'auto_update': False,
        'refresh_hours': 0,
        'totals': {'sensitive': 0, 'block': 0, 'allow': 0},
        'lists': [],
    }
    return jsonify({
        'enabled': bool(current_app.config.get('ABUSE_PROTECTION_ENABLED', True)),
        'external_lists_enabled': bool(current_app.config.get('ABUSE_EXTERNAL_LISTS_ENABLED', True)),
        'mode': str(current_app.config.get('ABUSE_MODE', 'balanced')),
        'warn_sensitive_sites': bool(current_app.config.get('ABUSE_WARN_SENSITIVE_SITES', True)),
        **status,
    }), 200


@main_bp.route('/api/urls', methods=['POST'])
@limiter.limit(_api_limit)
def create_short_url():
    """Create a new short URL."""
    if not current_app.config.get('DB_CLEANUP_ENABLED', True) and random.random() < current_app.config['CLEANUP_PROBABILITY']:
        try:
            cleanup_expired_urls()
        except sqlite3.Error:
            logger.exception('Probabilistic cleanup failed')

    data = request.get_json(silent=True)
    if not isinstance(data, dict) or 'long_url' not in data:
        abort(400, description="A JSON body with the 'long_url' parameter is required.")

    raw_url = data.get('long_url')
    if not isinstance(raw_url, str) or not raw_url.strip():
        abort(400, description="The 'long_url' parameter must be a non-empty string.")

    duration = data.get('duration') or '24h'
    if not isinstance(duration, str) or duration not in ALLOWED_DURATIONS:
        allowed = ', '.join(ALLOWED_DURATIONS.keys())
        abort(400, description=f"Invalid 'duration'. Allowed values: {allowed}.")

    uses_limit = data.get('uses_limit')
    if uses_limit is not None and uses_limit != '':
        if isinstance(uses_limit, (bool, float)):
            abort(400, description="The 'uses_limit' must be a positive integer.")
        try:
            uses_limit = int(uses_limit)
        except (ValueError, TypeError):
            abort(400, description="The 'uses_limit' must be a valid integer.")
        if uses_limit <= 0 or uses_limit > MAX_USES_LIMIT:
            abort(400, description=f"The 'uses_limit' must be between 1 and {MAX_USES_LIMIT}.")
    else:
        uses_limit = None

    long_url_option = data.get('long_url_option', False)
    if not isinstance(long_url_option, bool):
        abort(400, description="The 'long_url_option' must be a boolean.")

    custom_slug = data.get('custom_slug')
    if custom_slug is not None and custom_slug != '':
        if not current_app.config.get('CUSTOM_SLUG_ENABLED', True):
            abort(400, description='Custom aliases are disabled.')
        if not isinstance(custom_slug, str):
            abort(400, description="The 'custom_slug' must be a string.")
        custom_slug = custom_slug.strip()
        if long_url_option:
            abort(400, description="Cannot combine 'custom_slug' with 'long_url_option'.")

        banned_words: tuple[str, ...] = ()
        external_banned_words: frozenset[str] = frozenset()
        if current_app.config.get('CUSTOM_SLUG_BANNED_WORDS_ENABLED', True):
            banned_words = (
                *DEFAULT_BANNED_SLUG_WORDS,
                *(current_app.config.get('CUSTOM_SLUG_BANNED_WORDS') or ()),
            )
            list_mgr = current_app.extensions.get('abuse_lists')
            if list_mgr is not None:
                external_banned_words = list_mgr.get_domains('banned_words')
        is_ok, slug_err = validate_custom_slug(
            custom_slug,
            min_length=int(current_app.config.get('CUSTOM_SLUG_MIN_LENGTH', 4)),
            max_length=int(current_app.config.get('CUSTOM_SLUG_MAX_LENGTH', 32)),
            banned_words=banned_words,
            external_banned_words=external_banned_words,
        )
        if not is_ok:
            abort(400, description=slug_err)
    else:
        custom_slug = None

    long_url = normalize_url(raw_url)
    if not is_valid_url(long_url, max_length=current_app.config['MAX_URL_LENGTH']):
        logger.warning(
            'Invalid URL creation attempt - IP: %s - URL: %s',
            request.remote_addr,
            sanitize_for_log(raw_url),
        )
        abort(400, description='The provided URL is not valid.')

    # Prevent shortening links pointing back to this shortener instance (including :443 or trailing dot)
    base_url = _public_base_url()
    parsed_target = urlparse(long_url)
    target_hostname = (parsed_target.hostname or '').rstrip('.').lower()
    own_hostnames = set()
    for candidate_url in (base_url, request.host_url):
        host = (urlparse(candidate_url).hostname or '').rstrip('.').lower()
        if host:
            own_hostnames.add(host)
    if target_hostname in own_hostnames:
        abort(400, description='Cannot shorten a URL pointing to this service.')

    # Anti-abuse evaluation (phishing, malware, chained shorteners, sensitive sites, external lists)
    verdict = evaluate_url_abuse(
        long_url,
        current_app.config,
        list_manager=current_app.extensions.get('abuse_lists'),
    )
    if verdict.action == 'block':
        logger.warning(
            'Blocked abusive URL - IP: %s - Score: %d - Reasons: %s - Target: %s',
            request.remote_addr,
            verdict.score,
            ','.join(verdict.reasons),
            redact_url_for_log(long_url),
        )
        abort(400, description='This URL cannot be shortened due to anti-abuse protection.')

    warn_redirect = 1 if verdict.action == 'warn' else 0
    if warn_redirect:
        logger.info(
            'Flagged URL for preview warning - IP: %s - Score: %d - Reasons: %s - Target: %s',
            request.remote_addr,
            verdict.score,
            ','.join(verdict.reasons),
            redact_url_for_log(long_url),
        )

    db = get_db()

    # Enforce global URL capacity limit (cleaning expired rows first)
    max_urls = int(current_app.config.get('MAX_URLS', 0))
    if max_urls > 0:
        count = db.execute('SELECT COUNT(*) FROM urls').fetchone()[0]
        if count >= max_urls:
            cleanup_expired_urls()
            count = db.execute('SELECT COUNT(*) FROM urls').fetchone()[0]
            if count >= max_urls:
                abort(503, description='Service capacity reached. Please try again later.')

    expiration_dt = calculate_expiration_date(duration)
    expiration_db = format_utc_db(expiration_dt)

    code_length = (
        current_app.config['LONG_CODE_LENGTH']
        if long_url_option
        else current_app.config['SHORT_CODE_LENGTH']
    )

    short_code = None
    if custom_slug is not None:
        # Allow reclaiming a custom slug if the previous owner has already expired
        existing = db.execute(
            'SELECT expiration_date FROM urls WHERE short_code = ?',
            (custom_slug,),
        ).fetchone()
        if existing is not None:
            if utc_now() >= parse_utc_datetime(existing['expiration_date']):
                db.execute('DELETE FROM urls WHERE short_code = ?', (custom_slug,))
                db.commit()
            else:
                return jsonify(error='This custom alias is already in use.'), 409

        try:
            db.execute(
                'INSERT INTO urls (short_code, long_url, expiration_date, uses_limit, warn_redirect) '
                'VALUES (?, ?, ?, ?, ?)',
                (custom_slug, long_url, expiration_db, uses_limit, warn_redirect),
            )
            db.commit()
            short_code = custom_slug
        except sqlite3.IntegrityError:
            return jsonify(error='This custom alias is already in use.'), 409
    else:
        for _ in range(10):
            candidate = generate_short_code(length=code_length)
            try:
                db.execute(
                    'INSERT INTO urls (short_code, long_url, expiration_date, uses_limit, warn_redirect) '
                    'VALUES (?, ?, ?, ?, ?)',
                    (candidate, long_url, expiration_db, uses_limit, warn_redirect),
                )
                db.commit()
                short_code = candidate
                break
            except sqlite3.IntegrityError:
                continue

        if short_code is None:
            logger.error('Failed to allocate unique short code after 10 attempts')
            abort(500)

    short_url = base_url + short_code
    logger.info(
        'URL created - IP: %s - Code: %s - Target: %s - Expires: %s - Limit: %s - Warn: %s',
        request.remote_addr,
        _short_code_for_log(short_code),
        redact_url_for_log(long_url),
        expiration_db,
        uses_limit or 'None',
        bool(warn_redirect),
    )
    return jsonify({
        'short_url': short_url,
        'short_code': short_code,
        'long_url': long_url,
        'expires_at': format_utc_iso(expiration_dt),
        'uses_limit': uses_limit,
        'warning_page': bool(warn_redirect),
    }), 201


def _max_short_code_length() -> int:
    return max(
        int(current_app.config.get('SHORT_CODE_LENGTH', 7)),
        int(current_app.config.get('LONG_CODE_LENGTH', 2000)),
        64,
    )


def _fetch_active_or_purge(short_code: str):
    """Fetch a row by short_code, rejecting invalid syntax, expired, unsafe, or blocked rows."""
    if not is_valid_short_code(short_code, max_length=_max_short_code_length()):
        return None, None, 'not_found'

    db = get_db()
    row = db.execute(
        'SELECT long_url, expiration_date, clicks, uses_limit, warn_redirect FROM urls WHERE short_code = ?',
        (short_code,),
    ).fetchone()
    if row is None:
        return None, None, 'not_found'

    expiration_dt = parse_utc_datetime(row['expiration_date'])
    if utc_now() >= expiration_dt:
        db.execute('DELETE FROM urls WHERE short_code = ?', (short_code,))
        db.commit()
        return None, expiration_dt, 'expired'

    parsed_target = urlparse(row['long_url'])
    if parsed_target.scheme.lower() not in ('http', 'https'):
        logger.warning('Refusing unsafe stored URL scheme for code: %s', _short_code_for_log(short_code))
        return None, expiration_dt, 'invalid'

    live_action = check_redirect_time_abuse(
        row['long_url'],
        current_app.config,
        list_manager=current_app.extensions.get('abuse_lists'),
    )
    if live_action == 'block':
        logger.warning(
            'Blocked link via live blocklist - IP: %s - Code: %s -> %s',
            request.remote_addr,
            _short_code_for_log(short_code),
            redact_url_for_log(row['long_url']),
        )
        return None, expiration_dt, 'blocked'

    return row, expiration_dt, live_action


@main_bp.route('/api/urls/<short_code>', methods=['GET'])
@limiter.limit(_redirect_limit)
def get_url_stats_api(short_code):
    """Return JSON statistics for an active (non-expired, non-blocked) shortened URL."""
    row, expiration_dt, status = _fetch_active_or_purge(short_code)
    if status == 'expired':
        abort(404, description='This link has expired.')
    if status == 'blocked':
        abort(404, description='This link has been disabled by anti-abuse protection.')
    if row is None:
        abort(404, description='Short URL not found.')

    uses_limit = row['uses_limit']
    clicks = row['clicks']
    is_depleted = uses_limit is not None and clicks >= uses_limit

    resp = jsonify({
        'short_code': short_code,
        'short_url': _public_base_url() + short_code,
        'long_url': row['long_url'],
        'clicks': clicks,
        'uses_limit': uses_limit,
        'remaining_uses': max(uses_limit - clicks, 0) if uses_limit is not None else None,
        'expires_at': format_utc_iso(expiration_dt),
        'active': not is_depleted,
        'warning_page': bool(row['warn_redirect']) or status == 'warn',
    })
    resp.headers['X-Robots-Tag'] = 'noindex, nofollow'
    return resp, 200


@main_bp.route('/stats/<short_code>', methods=['GET'])
@limiter.limit(_redirect_limit)
def url_stats(short_code):
    """Display statistics page for a short URL."""
    row, expiration_dt, status = _fetch_active_or_purge(short_code)
    if status == 'expired':
        abort(404, description='This link has expired.')
    if status == 'blocked':
        abort(404, description='This link has been disabled by anti-abuse protection.')
    if row is None:
        abort(404, description='The requested short URL was not found or has expired.')

    uses_limit = row['uses_limit']
    clicks = row['clicks']
    is_depleted = uses_limit is not None and clicks >= uses_limit

    url_data = {
        'short_code': short_code,
        'short_url': _public_base_url() + short_code,
        'long_url': row['long_url'],
        'expiration_display': expiration_dt.strftime('%Y-%m-%d %H:%M UTC'),
        'expiration_iso': format_utc_iso(expiration_dt),
        'clicks': clicks,
        'uses_limit': uses_limit,
        'remaining_uses': max(uses_limit - clicks, 0) if uses_limit is not None else 'Unlimited',
        'is_depleted': is_depleted,
    }
    resp = Response(render_template('stats.html', url_data=url_data))
    resp.headers['X-Robots-Tag'] = 'noindex, nofollow'
    return resp


@main_bp.route('/<short_code>', methods=['GET'])
@limiter.limit(_redirect_limit)
def redirect_to_long_url(short_code):
    """Redirect a short code to its corresponding long URL."""
    row, _, status = _fetch_active_or_purge(short_code)
    if status == 'expired':
        logger.warning(
            'Attempted access to expired short URL - IP: %s - Code: %s',
            request.remote_addr,
            _short_code_for_log(short_code),
        )
        abort(404, description='This link has expired.')
    if status == 'blocked':
        abort(404, description='This link has been disabled by anti-abuse protection.')
    if status == 'invalid':
        abort(404, description='This link is invalid.')
    if row is None:
        abort(404, description='This link does not exist.')

    target_url = row['long_url']
    parsed_target = urlparse(target_url)

    # Check if already depleted before serving HEAD / preview bots
    if row['uses_limit'] is not None and row['clicks'] >= row['uses_limit']:
        logger.warning(
            'Attempted access to depleted short URL - IP: %s - Code: %s',
            request.remote_addr,
            _short_code_for_log(short_code),
        )
        abort(404, description='This link has reached its usage limit.')

    # Protect uses_limit and click counters from HEAD probes and messaging link-preview bots
    if request.method == 'HEAD':
        resp = Response('', status=200 if (row['warn_redirect'] or status == 'warn') else 302)
        if not (row['warn_redirect'] or status == 'warn'):
            resp.headers['Location'] = target_url
        resp.headers['X-Robots-Tag'] = 'noindex, nofollow'
        resp.headers['Cache-Control'] = 'no-store'
        return resp

    if current_app.config.get('IGNORE_PREVIEW_BOTS', True) and is_preview_bot(
        request.headers.get('User-Agent')
    ):
        logger.info(
            'Preview bot ignored (click not counted) - IP: %s - Code: %s',
            request.remote_addr,
            _short_code_for_log(short_code),
        )
        resp = Response(
            '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="robots" content="noindex,nofollow">'
            '<title>Shortened Link</title></head><body></body></html>',
            status=200,
            mimetype='text/html',
        )
        resp.headers['X-Robots-Tag'] = 'noindex, nofollow'
        resp.headers['Cache-Control'] = 'no-store'
        return resp

    db = get_db()
    # Atomically enforce uses_limit and increment click count
    cur = db.execute(
        'UPDATE urls SET clicks = clicks + 1 '
        'WHERE short_code = ? AND (uses_limit IS NULL OR clicks < uses_limit)',
        (short_code,),
    )
    db.commit()

    if cur.rowcount == 0:
        logger.warning(
            'Attempted access to depleted short URL - IP: %s - Code: %s',
            request.remote_addr,
            _short_code_for_log(short_code),
        )
        abort(404, description='This link has reached its usage limit.')

    if row['warn_redirect'] or status == 'warn':
        logger.info(
            'Serving preview warning - IP: %s - Code: %s -> %s',
            request.remote_addr,
            _short_code_for_log(short_code),
            redact_url_for_log(target_url),
        )
        target_host = parsed_target.netloc
        target_host_ascii = ''
        raw_hostname = (parsed_target.hostname or '').lower()
        try:
            ascii_hostname = raw_hostname.encode('idna').decode('ascii').lower()
            if ascii_hostname != raw_hostname:
                target_host_ascii = ascii_hostname
        except UnicodeError:
            pass

        resp = Response(
            render_template(
                'redirect_warn.html',
                target_url=target_url,
                target_host=target_host,
                target_host_ascii=target_host_ascii,
            )
        )
        resp.headers['X-Robots-Tag'] = 'noindex, nofollow'
        resp.headers['Cache-Control'] = 'no-store'
        return resp

    logger.info(
        'Redirecting - IP: %s - Code: %s -> %s',
        request.remote_addr,
        _short_code_for_log(short_code),
        redact_url_for_log(target_url),
    )
    resp = redirect(target_url, code=302)
    resp.headers['X-Robots-Tag'] = 'noindex, nofollow'
    resp.headers['Cache-Control'] = 'no-store'
    return resp
