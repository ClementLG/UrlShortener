from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import logging
import os
import re
import socket
import threading
import time
import unicodedata
from urllib.parse import urlparse
import urllib.error
import urllib.request

import click

logger = logging.getLogger(__name__)

_MAX_FETCH_REDIRECTS = 3


def _assert_safe_remote_https_url(url: str) -> None:
    """Validate that url is HTTPS and resolves exclusively to public routable IPs."""
    parsed = urlparse(url)
    if parsed.scheme.lower() != 'https':
        raise ValueError(f'Non-HTTPS scheme rejected: {parsed.scheme}')
    if parsed.username is not None or parsed.password is not None:
        raise ValueError('Embedded credentials in list URL are not allowed')
    host = parsed.hostname
    if not host:
        raise ValueError('Missing hostname')
    port = parsed.port or 443
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f'DNS resolution failed for {host}') from exc
    if not infos:
        raise ValueError(f'No addresses resolved for {host}')
    for _, _, _, _, sockaddr in infos:
        ip = ipaddress.ip_address(sockaddr[0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast:
            raise ValueError(f'Blocked non-public destination IP for {host}')


class _SafeHTTPSRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Allow at most _MAX_FETCH_REDIRECTS redirects, enforcing HTTPS and public IPs on each hop."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        hops = getattr(req, '_redirect_hops', 0) + 1
        if hops > _MAX_FETCH_REDIRECTS:
            raise urllib.error.HTTPError(
                newurl, code, 'Too many redirects', headers, fp
            )
        try:
            _assert_safe_remote_https_url(newurl)
        except ValueError as exc:
            raise urllib.error.URLError(f'Unsafe redirect blocked: {exc}') from exc

        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None:
            new_req._redirect_hops = hops
        return new_req


_SAFE_HTTPS_OPENER = urllib.request.build_opener(_SafeHTTPSRedirectHandler)

_DOMAIN_RE = re.compile(
    r'^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9]{2,59})$'
)
_HOSTS_PREFIX_RE = re.compile(r'^(?:0\.0\.0\.0|127\.0\.0\.1|::1|::)\s+')
_NON_ALNUM_RE = re.compile(r'[^a-z0-9]+')
_ALL_CATEGORIES = ('sensitive', 'block', 'allow', 'banned_words')


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _source_id(source: str) -> str:
    return hashlib.sha256(source.encode('utf-8')).hexdigest()[:24]


def source_display_name(source: str) -> str:
    """Return a clean, human-friendly label for a list source without leaking server paths."""
    lower = source.lower()
    if 'misp-warninglists' in lower and 'bank-website' in lower:
        return 'MISP Bank Websites'
    if 'misp-warninglists' in lower and 'url-shortener' in lower:
        return 'MISP URL Shorteners'
    if 'urlhaus.abuse.ch' in lower or 'urlhaus-filter' in lower:
        return 'URLhaus Malware (abuse.ch)'
    if 'hagezi/dns-blocklists' in lower and 'tif.mini' in lower:
        return 'HaGeZi TIF Mini (Malware & Phishing)'
    if 'hagezi/dns-blocklists' in lower and 'tif' in lower:
        return 'HaGeZi TIF (Malware & Phishing)'
    if 'openphish' in lower:
        return 'OpenPhish Community Feed'
    if 'phishing.database' in lower:
        return 'Phishing.Database'
    if 'ldnoobw' in lower:
        lang_seg = os.path.basename((urlparse(source).path or '').rstrip('/')).upper()
        return f'LDNOOBW Banned Words ({lang_seg})' if lang_seg else 'LDNOOBW Banned Words'

    if lower.startswith(('http://', 'https://')):
        parsed = urlparse(source)
        filename = os.path.basename((parsed.path or '').rstrip('/'))
        host = parsed.hostname or 'remote'
        return f'{host}/{filename}' if filename else host

    return f'Local: {os.path.basename(source)}'


def _normalize_domain_entry(raw: str) -> str | None:
    """Extract and validate a normalized ASCII domain from plain/hosts/adblock/URL entries."""
    entry = raw.strip()
    if not entry:
        return None
    if entry.startswith(('#', '!', '//', ';', '[')):
        return None

    # Strip inline comments
    if '#' in entry:
        entry = entry.split('#', 1)[0].strip()
    if not entry:
        return None

    # Strip hosts-file IP prefix (e.g. "0.0.0.0 evil.com")
    entry = _HOSTS_PREFIX_RE.sub('', entry).strip()

    # Strip Adblock syntax (e.g. "||evil.com^$all")
    if entry.startswith('||'):
        entry = entry[2:]
    if '^' in entry:
        entry = entry.split('^', 1)[0]
    if '$' in entry:
        entry = entry.split('$', 1)[0]

    # Strip wildcard / leading dot (e.g. "*.bank.com" or ".bank.com" in MISP lists)
    entry = entry.lstrip('*.')

    # If entry looks like a full URL or has a path, parse hostname
    if '://' in entry or '/' in entry:
        parsed = urlparse(entry if '://' in entry else f'https://{entry}')
        entry = parsed.hostname or ''
    else:
        entry = entry.split()[0] if entry.split() else ''
        if ':' in entry:
            entry = entry.split(':', 1)[0]

    entry = entry.strip().strip('.').lower()
    if not entry or len(entry) > 253:
        return None

    # Fast path for pure ASCII domains (avoids expensive IDNA stringprep on 100k+ entries)
    if entry.isascii():
        return entry if _DOMAIN_RE.match(entry) else None

    try:
        ascii_host = entry.encode('idna').decode('ascii').lower()
    except UnicodeError:
        return None

    if _DOMAIN_RE.match(ascii_host):
        return ascii_host
    return None


def parse_domain_list(content: str, strict_json: bool = False) -> set[str]:
    """Parse domains from MISP JSON, JSON arrays, plain-text, hosts, or Adblock formats."""
    stripped = content.lstrip()
    domains: set[str] = set()

    if strict_json or stripped.startswith('{') or stripped.startswith('['):
        try:
            data = json.loads(content)
        except ValueError:
            if strict_json:
                raise ValueError('Invalid JSON payload')
        else:
            items = data.get('list') if isinstance(data, dict) else data
            if not isinstance(items, list):
                raise ValueError('JSON list structure missing array of entries')
            for item in items:
                if isinstance(item, str):
                    dom = _normalize_domain_entry(item)
                    if dom:
                        domains.add(dom)
            return domains

    for line in content.splitlines():
        dom = _normalize_domain_entry(line)
        if dom:
            domains.add(dom)
    return domains


def _normalize_word_entry(raw: str) -> str | None:
    """Normalize a profanity/banned-word entry to lowercase ASCII without accents."""
    entry = raw.strip()
    if not entry or entry.startswith(('#', '!', '//', ';')):
        return None
    if '#' in entry:
        entry = entry.split('#', 1)[0].strip()
    if not entry:
        return None
    # Strip diacritics (e.g. 'enculé' -> 'encule') so ASCII slugs match reliably
    decomposed = unicodedata.normalize('NFKD', entry)
    ascii_only = ''.join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()
    compact = _NON_ALNUM_RE.sub('', ascii_only)
    if len(compact) < 3 or len(compact) > 64:
        return None
    return compact


def parse_word_list(content: str, strict_json: bool = False) -> set[str]:
    """Parse banned words from JSON arrays, JSON dicts, or plain-text (1 word/phrase per line)."""
    stripped = content.lstrip()
    words: set[str] = set()

    if strict_json or stripped.startswith('{') or stripped.startswith('['):
        try:
            data = json.loads(content)
        except ValueError:
            if strict_json:
                raise ValueError('Invalid JSON payload')
        else:
            if isinstance(data, dict):
                items = data.get('list') if 'list' in data else data.get('words')
            else:
                items = data
            if not isinstance(items, list):
                raise ValueError('JSON word list structure missing array of entries')
            for item in items:
                if isinstance(item, str):
                    word = _normalize_word_entry(item)
                    if word:
                        words.add(word)
            return words

    for line in content.splitlines():
        word = _normalize_word_entry(line)
        if word:
            words.add(word)
    return words


def validate_list_content(content: str, source: str = '', category: str = 'block') -> set[str]:
    """Validate list content before promoting it to production; raises ValueError on bad data."""
    if not isinstance(content, str) or not content.strip():
        raise ValueError('Empty list content')

    head = content.lstrip()[:512].lower()
    if head.startswith('<!doctype html') or head.startswith('<html'):
        raise ValueError('Received HTML page instead of list data')

    strict_json = source.lower().split('?', 1)[0].endswith('.json')
    if category == 'banned_words':
        entries = parse_word_list(content, strict_json=strict_json)
        if not entries:
            raise ValueError('No valid words parsed from list')
        return entries

    domains = parse_domain_list(content, strict_json=strict_json)
    if not domains:
        raise ValueError('No valid domains parsed from list')
    return domains


def domain_in_set(hostname: str, domain_set: frozenset[str] | set[str]) -> bool:
    """O(1) suffix lookup checking hostname and each parent domain against domain_set."""
    if not domain_set or not hostname:
        return False
    host = hostname.rstrip('.').lower()
    if host in domain_set:
        return True
    idx = host.find('.')
    while idx != -1:
        parent = host[idx + 1:]
        if parent in domain_set:
            return True
        idx = host.find('.', idx + 1)
    return False


class ExternalListManager:
    """Loads, validates via staging files, caches locally, and periodically refreshes domain lists."""

    def __init__(
        self,
        sensitive_sources: list[str] | tuple[str, ...] = (),
        block_sources: list[str] | tuple[str, ...] = (),
        allow_sources: list[str] | tuple[str, ...] = (),
        banned_word_sources: list[str] | tuple[str, ...] = (),
        cache_dir: str = '',
        refresh_hours: float = 24.0,
        auto_update: bool = True,
        max_bytes: int = 15 * 1024 * 1024,
        timeout: float = 15.0,
    ):
        self.sources = {
            'sensitive': tuple(s.strip() for s in sensitive_sources if s and s.strip()),
            'block': tuple(s.strip() for s in block_sources if s and s.strip()),
            'allow': tuple(s.strip() for s in allow_sources if s and s.strip()),
            'banned_words': tuple(s.strip() for s in banned_word_sources if s and s.strip()),
        }
        self.cache_dir = cache_dir
        self.refresh_hours = float(refresh_hours)
        self.refresh_seconds = max(self.refresh_hours * 3600.0, 60.0)
        self.auto_update = bool(auto_update)
        self.max_bytes = int(max_bytes)
        self.timeout = float(timeout)

        self._lock = threading.Lock()
        self._refresh_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._scheduler_thread: threading.Thread | None = None

        # Per-source active entry sets and metadata
        self._source_domains: dict[tuple[str, str], frozenset[str]] = {}
        self._source_meta: dict[tuple[str, str], dict] = {}
        self._domains: dict[str, frozenset[str]] = {cat: frozenset() for cat in _ALL_CATEGORIES}

        for category, src_list in self.sources.items():
            for src in src_list:
                self._source_meta[(category, src)] = {
                    'name': source_display_name(src),
                    'category': category,
                    'domain_count': 0,
                    'last_updated': None,
                    'last_attempt': None,
                    'status': 'pending',
                    'last_error': None,
                }

    def has_sources(self) -> bool:
        return any(self.sources.values())

    def get_domains(self, category: str) -> frozenset[str]:
        """Return active domain frozenset for category."""
        return self._domains.get(category, frozenset())

    def get_status(self) -> dict:
        """Return a thread-safe public status summary of all configured lists."""
        with self._lock:
            items = []
            for category in _ALL_CATEGORIES:
                for src in self.sources[category]:
                    meta = self._source_meta[(category, src)]
                    items.append({
                        'name': meta['name'],
                        'category': meta['category'],
                        'domain_count': meta['domain_count'],
                        'last_updated': meta['last_updated'],
                        'status': meta['status'],
                    })
            return {
                'auto_update': self.auto_update,
                'refresh_hours': self.refresh_hours,
                'totals': {cat: len(self._domains[cat]) for cat in _ALL_CATEGORIES},
                'lists': items,
            }

    def load_local_and_cached(self) -> None:
        """Load persisted local copies and local files synchronously at startup (no network)."""
        if not self.has_sources():
            return

        persisted_meta = self._read_metadata_file()

        for category, src_list in self.sources.items():
            for src in src_list:
                key = (category, src)
                sid = _source_id(src)
                saved = persisted_meta.get(f'{category}:{sid}') or persisted_meta.get(sid, {})

                if self._is_remote(src):
                    cached = self._read_cache(src)
                    if cached is not None:
                        try:
                            doms = validate_list_content(cached, source=src, category=category)
                        except ValueError as exc:
                            logger.warning('Cached copy for %s failed validation: %s', src, exc)
                            continue
                        last_updated = saved.get('last_updated') or self._file_mtime_iso(self._cache_path(src))
                        with self._lock:
                            self._source_domains[key] = frozenset(doms)
                            self._source_meta[key].update({
                                'domain_count': len(doms),
                                'last_updated': last_updated,
                                'last_attempt': saved.get('last_attempt') or last_updated,
                                'status': saved.get('status') or 'ok',
                                'last_error': saved.get('last_error'),
                            })
                else:
                    content = self._read_local_file(src)
                    if content is not None:
                        try:
                            doms = validate_list_content(content, source=src, category=category)
                        except ValueError as exc:
                            logger.warning('Local list %s failed validation: %s', src, exc)
                            with self._lock:
                                self._source_meta[key].update({
                                    'status': 'error',
                                    'last_attempt': _utc_now_iso(),
                                    'last_error': str(exc),
                                })
                            continue
                        mtime_iso = self._file_mtime_iso(src)
                        with self._lock:
                            self._source_domains[key] = frozenset(doms)
                            self._source_meta[key].update({
                                'domain_count': len(doms),
                                'last_updated': mtime_iso,
                                'last_attempt': _utc_now_iso(),
                                'status': 'ok',
                                'last_error': None,
                            })

        self._rebuild_category_sets()

    def start_scheduler(self) -> None:
        """Start the periodic background updater thread when auto_update is enabled."""
        if not self.auto_update or not self.has_sources():
            return
        with self._lock:
            if self._scheduler_thread is not None and self._scheduler_thread.is_alive():
                return
            self._stop_event.clear()
            self._scheduler_thread = threading.Thread(
                target=self._scheduler_loop,
                name='abuse-lists-updater',
                daemon=True,
            )
            self._scheduler_thread.start()

    def stop_scheduler(self) -> None:
        """Signal the periodic updater thread to stop cleanly."""
        self._stop_event.set()
        thread = self._scheduler_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def _scheduler_loop(self) -> None:
        # Initial check right after startup (fetches only missing or stale remote lists)
        try:
            if self._any_source_needs_refresh():
                self.refresh(force=False)
        except Exception:
            logger.exception('Initial external list refresh failed')

        while not self._stop_event.wait(timeout=self.refresh_seconds):
            try:
                self.refresh(force=True)
            except Exception:
                logger.exception('Scheduled external list refresh failed')

    def _any_source_needs_refresh(self) -> bool:
        for src_list in self.sources.values():
            for src in src_list:
                if self._is_remote(src) and self._is_cache_stale(src):
                    return True
        return False

    def refresh(self, force: bool = True) -> dict[str, int]:
        """Transactionally refresh all configured lists using staging validation & fallback."""
        if not self.has_sources():
            return {cat: 0 for cat in _ALL_CATEGORIES}

        with self._refresh_lock:
            for category, src_list in self.sources.items():
                for src in src_list:
                    self._update_single_source(category, src, force=force)

            self._rebuild_category_sets()
            self._write_metadata_file()

            with self._lock:
                return {cat: len(self._domains[cat]) for cat in _ALL_CATEGORIES}

    def _update_single_source(self, category: str, source: str, force: bool) -> None:
        key = (category, source)
        now_iso = _utc_now_iso()

        if not self._is_remote(source):
            self._update_local_source(key, source, now_iso)
            return

        # Skip remote fetch if local cache is still fresh and force=False
        if not force and not self._is_cache_stale(source) and key in self._source_domains:
            return

        staging_path = self._staging_path(source)
        cache_path = self._cache_path(source)

        try:
            content = self._fetch_remote(source)
            if content is None:
                raise ValueError('Download failed')

            # Stage to temporary file first and validate by parsing before promoting to prod
            if staging_path and cache_path:
                os.makedirs(self.cache_dir, exist_ok=True)
                with open(staging_path, 'w', encoding='utf-8') as f:
                    f.write(content)
                with open(staging_path, 'r', encoding='utf-8', errors='replace') as f:
                    staged_content = f.read(self.max_bytes)
                domains = validate_list_content(staged_content, source=source, category=category)
                os.replace(staging_path, cache_path)
            else:
                domains = validate_list_content(content, source=source, category=category)

            with self._lock:
                self._source_domains[key] = frozenset(domains)
                self._source_meta[key].update({
                    'domain_count': len(domains),
                    'last_updated': now_iso,
                    'last_attempt': now_iso,
                    'status': 'ok',
                    'last_error': None,
                })
            logger.info(
                'Updated [%s] list "%s" (%d domains)',
                category,
                self._source_meta[key]['name'],
                len(domains),
            )
        except Exception as exc:
            # Clean up failed staging copy so active cache remains untouched
            if staging_path and os.path.exists(staging_path):
                try:
                    os.remove(staging_path)
                except OSError:
                    pass

            # Fallback to previous active copy (in memory or on disk)
            has_previous = key in self._source_domains and len(self._source_domains[key]) > 0
            if not has_previous:
                cached = self._read_cache(source)
                if cached is not None:
                    try:
                        prev_doms = validate_list_content(cached, source=source, category=category)
                        with self._lock:
                            self._source_domains[key] = frozenset(prev_doms)
                            self._source_meta[key]['domain_count'] = len(prev_doms)
                            if not self._source_meta[key]['last_updated']:
                                self._source_meta[key]['last_updated'] = self._file_mtime_iso(cache_path)
                        has_previous = True
                    except ValueError:
                        pass

            fallback_status = 'fallback' if has_previous else 'error'
            with self._lock:
                self._source_meta[key].update({
                    'last_attempt': now_iso,
                    'status': fallback_status,
                    'last_error': str(exc)[:200],
                })
            logger.warning(
                'Update failed for [%s] "%s" (%s) - %s',
                category,
                self._source_meta[key]['name'],
                exc,
                'falling back to previous local copy' if has_previous else 'no previous copy available',
            )

    def _update_local_source(self, key: tuple[str, str], source: str, now_iso: str) -> None:
        category = key[0]
        try:
            content = self._read_local_file(source)
            if content is None:
                raise ValueError('Could not read local file')
            domains = validate_list_content(content, source=source, category=category)
            mtime_iso = self._file_mtime_iso(source) or now_iso
            with self._lock:
                self._source_domains[key] = frozenset(domains)
                self._source_meta[key].update({
                    'domain_count': len(domains),
                    'last_updated': mtime_iso,
                    'last_attempt': now_iso,
                    'status': 'ok',
                    'last_error': None,
                })
        except Exception as exc:
            has_previous = key in self._source_domains and len(self._source_domains[key]) > 0
            with self._lock:
                self._source_meta[key].update({
                    'last_attempt': now_iso,
                    'status': 'fallback' if has_previous else 'error',
                    'last_error': str(exc)[:200],
                })
            logger.warning('Failed to reload local list %s (%s)', source, exc)

    def _rebuild_category_sets(self) -> None:
        with self._lock:
            for category in _ALL_CATEGORIES:
                non_empty = [
                    self._source_domains[(category, src)]
                    for src in self.sources[category]
                    if self._source_domains.get((category, src))
                ]
                if not non_empty:
                    self._domains[category] = frozenset()
                elif len(non_empty) == 1:
                    self._domains[category] = non_empty[0]
                else:
                    merged: set[str] = set()
                    for s in non_empty:
                        merged.update(s)
                    self._domains[category] = frozenset(merged)

    @staticmethod
    def _is_remote(source: str) -> bool:
        return source.lower().startswith(('http://', 'https://'))

    def _cache_path(self, source: str) -> str | None:
        if not self.cache_dir:
            return None
        return os.path.join(self.cache_dir, f'{_source_id(source)}.list')

    def _staging_path(self, source: str) -> str | None:
        path = self._cache_path(source)
        return f'{path}.staging' if path else None

    def _metadata_path(self) -> str | None:
        if not self.cache_dir:
            return None
        return os.path.join(self.cache_dir, 'metadata.json')

    @staticmethod
    def _file_mtime_iso(path: str | None) -> str | None:
        if not path or not os.path.exists(path):
            return None
        try:
            return datetime.fromtimestamp(os.path.getmtime(path), tz=timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        except OSError:
            return None

    def _is_cache_stale(self, source: str) -> bool:
        path = self._cache_path(source)
        if not path or not os.path.exists(path):
            return True
        age = time.time() - os.path.getmtime(path)
        return age >= self.refresh_seconds

    def _read_cache(self, source: str) -> str | None:
        path = self._cache_path(source)
        if not path or not os.path.exists(path):
            return None
        try:
            with open(path, 'r', encoding='utf-8', errors='replace') as f:
                return f.read(self.max_bytes)
        except OSError as exc:
            logger.warning('Could not read cached list %s: %s', path, exc)
            return None

    def _read_metadata_file(self) -> dict:
        path = self._metadata_path()
        if not path or not os.path.exists(path):
            return {}
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_metadata_file(self) -> None:
        path = self._metadata_path()
        if not path:
            return
        with self._lock:
            payload = {
                f'{cat}:{_source_id(src)}': dict(self._source_meta[(cat, src)])
                for cat, src_list in self.sources.items()
                for src in src_list
            }
        try:
            os.makedirs(self.cache_dir, exist_ok=True)
            tmp_path = path + '.tmp'
            with open(tmp_path, 'w', encoding='utf-8') as f:
                json.dump(payload, f, indent=2)
            os.replace(tmp_path, path)
        except OSError as exc:
            logger.warning('Could not write list metadata %s: %s', path, exc)

    def _read_local_file(self, path: str) -> str | None:
        try:
            with open(path, 'r', encoding='utf-8', errors='replace') as f:
                return f.read(self.max_bytes)
        except OSError as exc:
            logger.warning('Could not read local domain list %s: %s', path, exc)
            return None

    def _fetch_remote(self, url: str) -> str | None:
        try:
            _assert_safe_remote_https_url(url)
        except ValueError as exc:
            logger.warning('Skipping unsafe external list source %s: %s', url, exc)
            return None

        req = urllib.request.Request(
            url,
            headers={'User-Agent': 'UrlShortener-ListLoader/2.4'},
            method='GET',
        )
        max_duration = max(self.timeout * 2.0, 30.0)
        deadline = time.monotonic() + max_duration
        chunks: list[bytes] = []
        total_read = 0
        try:
            with _SAFE_HTTPS_OPENER.open(req, timeout=self.timeout) as resp:
                while True:
                    if time.monotonic() > deadline:
                        logger.warning('External list %s exceeded total download deadline (%.0fs)', url, max_duration)
                        return None
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    total_read += len(chunk)
                    if total_read > self.max_bytes:
                        logger.warning(
                            'External list %s exceeded max size (%d bytes); rejecting truncated download',
                            url,
                            self.max_bytes,
                        )
                        return None
                    chunks.append(chunk)
                return b''.join(chunks).decode('utf-8', errors='replace')
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            logger.warning('Failed to fetch external list %s: %s', url, exc)
            return None


def register_cli(app) -> None:
    """Register 'flask refresh-lists' CLI command."""
    @app.cli.command('refresh-lists')
    def refresh_lists_command():
        """Download, validate, and refresh all configured external anti-abuse lists."""
        manager: ExternalListManager = app.extensions['abuse_lists']
        counts = manager.refresh(force=True)
        click.echo(
            f"Refreshed external lists: sensitive={counts['sensitive']}, "
            f"block={counts['block']}, allow={counts['allow']}, "
            f"banned_words={counts['banned_words']}"
        )
