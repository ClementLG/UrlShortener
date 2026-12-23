from dataclasses import dataclass
import ipaddress
import json
import logging
import re
import unicodedata
from urllib.parse import unquote, urlparse
import urllib.error
import urllib.request

from .lists_loader import domain_in_set
from .utils import redact_url_for_log

logger = logging.getLogger(__name__)

# Official government / regulated banking TLDs treated as sensitive portals
SENSITIVE_OFFICIAL_SUFFIXES = (
    '.gouv.fr', '.gov', '.gov.uk', '.gov.be', '.gov.ca', '.gov.au',
    '.admin.ch', '.europa.eu', '.bank', '.insurance',
)

# Known public URL shorteners blocked to prevent redirect-chaining obfuscation
CHAINED_SHORTENERS = frozenset({
    'bit.ly', 'tinyurl.com', 't.co', 'goo.gl', 'ow.ly', 'is.gd', 'v.gd',
    'buff.ly', 'rb.gy', 'cutt.ly', 'shorturl.at', 'tiny.cc', 'rebrand.ly',
    'bl.ink', 's.id', 'lnkd.in', 'clck.ru', 'adf.ly', 'short.io', 't.ly',
    'snip.ly', 'su.pr', 'mcaf.ee', 'q.gs', 'u.to', 'x.co', 'tr.im',
})

# Direct executable / script extensions frequently abused for malware delivery
DANGEROUS_EXTENSIONS = frozenset({
    '.exe', '.msi', '.scr', '.bat', '.cmd', '.ps1', '.psm1', '.vbs',
    '.vbe', '.hta', '.jar', '.apk', '.dmg', '.iso', '.com', '.pif', '.lnk',
})

# Local / internal / IP-reflection suffixes
INTERNAL_SUFFIXES = (
    '.local', '.internal', '.lan', '.home.arpa', '.localhost',
    'nip.io', 'sslip.io', 'xip.io', 'localtest.me',
)

# TLDs disproportionately abused in phishing campaigns (adds moderate risk only; never blocks alone)
HIGH_ABUSE_TLDS = frozenset({
    'zip', 'mov', 'top', 'xyz', 'tk', 'ml', 'ga', 'cf', 'gq',
    'click', 'icu', 'loan', 'buzz', 'cam', 'rest', 'cfd', 'sbs', 'work',
})

# Social-engineering tokens checked ONLY inside the hostname (never the path)
PHISHING_DOMAIN_TOKENS = frozenset({
    'login', 'signin', 'logon', 'verify', 'verif', 'verification',
    'secure', 'securite', 'security', 'account', 'compte', 'auth',
    'authentification', 'update', 'remboursement', 'support', 'wallet',
    'banking', 'banque', 'password', 'motdepasse', 'espaceclient',
    'recovery', 'suspend', 'alerte', 'alert', 'validation', 'billing',
})

# Sensitive brands mapped to their legitimate official domains.
# Short tokens (<= 4 chars) are matched ONLY as exact dot/hyphen-delimited tokens
# to prevent false positives inside ordinary words (e.g. 'local' vs 'lcl').
SENSITIVE_BRANDS: dict[str, tuple[str, ...]] = {
    # Banks & payments (FR / EU / Global)
    'paypal': ('paypal.com', 'paypal.me'),
    'creditagricole': ('credit-agricole.fr', 'ca-assurances.com'),
    'bnpparibas': ('bnpparibas.com', 'bnpparibas.fr', 'mabanque.bnpparibas'),
    'mabanque': ('mabanque.bnpparibas',),
    'societegenerale': ('societegenerale.fr', 'societegenerale.com', 'sg.fr'),
    'boursorama': ('boursorama.com', 'boursobank.com'),
    'boursobank': ('boursobank.com', 'boursorama.com'),
    'caisseepargne': ('caisse-epargne.fr',),
    'creditmutuel': ('creditmutuel.fr',),
    'banquepostale': ('labanquepostale.fr', 'banquepostale.fr'),
    'hellobank': ('hellobank.fr',),
    'fortuneo': ('fortuneo.fr',),
    'bforbank': ('bforbank.com',),
    'monabanq': ('monabanq.com',),
    'revolut': ('revolut.com',),
    'qonto': ('qonto.com',),
    'lydia': ('lydia-app.com', 'sumeria.eu'),
    'sumeria': ('sumeria.eu',),
    'lcl': ('lcl.fr',),
    'cic': ('cic.fr',),
    'bnp': ('bnpparibas.com', 'bnpparibas.fr', 'mabanque.bnpparibas'),
    'stripe': ('stripe.com',),
    'binance': ('binance.com',),
    'coinbase': ('coinbase.com',),
    'ledger': ('ledger.com',),
    'metamask': ('metamask.io',),
    # Government, healthcare & parcel delivery (FR)
    'impots': ('impots.gouv.fr',),
    'ameli': ('ameli.fr',),
    'urssaf': ('urssaf.fr',),
    'ants': ('ants.gouv.fr',),
    'caf': ('caf.fr',),
    'servicepublic': ('service-public.fr',),
    'franceconnect': ('franceconnect.gouv.fr',),
    'francetravail': ('francetravail.fr',),
    'laposte': ('laposte.fr', 'laposte.net'),
    'chronopost': ('chronopost.fr',),
    'colissimo': ('laposte.fr', 'colissimo.fr'),
    'mondialrelay': ('mondialrelay.fr',),
    'doctolib': ('doctolib.fr',),
    # High-value consumer accounts
    'microsoft': ('microsoft.com', 'live.com', 'office.com', 'outlook.com', 'microsoftonline.com'),
    'icloud': ('icloud.com', 'apple.com'),
    'netflix': ('netflix.com',),
    'amazon': ('amazon.com', 'amazon.fr', 'amazon.co.uk', 'amazon.de', 'amazon.es', 'amazon.it', 'amazon.ca'),
}

_ALL_OFFICIAL_SENSITIVE_DOMAINS: frozenset[str] = frozenset(
    domain for domains in SENSITIVE_BRANDS.values() for domain in domains
)

_TOKEN_SPLIT_RE = re.compile(r'[.-]+')

# Common Cyrillic / Greek visual homoglyphs mapped to ASCII Latin lookalikes for brand matching
_CONFUSABLE_MAP = str.maketrans({
    '\u0430': 'a',  # Cyrillic a
    '\u0435': 'e',  # Cyrillic ie
    '\u043e': 'o',  # Cyrillic o
    '\u0440': 'p',  # Cyrillic er
    '\u0441': 'c',  # Cyrillic es
    '\u0443': 'y',  # Cyrillic u
    '\u0445': 'x',  # Cyrillic ha
    '\u0455': 's',  # Cyrillic dze
    '\u0456': 'i',  # Cyrillic byelorussian-ukrainian i
    '\u0458': 'j',  # Cyrillic je
    '\u04bb': 'h',  # Cyrillic shha
    '\u03b1': 'a',  # Greek alpha
    '\u03b5': 'e',  # Greek epsilon
    '\u03b9': 'i',  # Greek iota
    '\u03bf': 'o',  # Greek omicron
    '\u03c1': 'p',  # Greek rho
    '\u03c5': 'u',  # Greek upsilon
    '\u03bd': 'v',  # Greek nu
    '\u03c7': 'x',  # Greek chi
})


def _confusable_skeleton(unicode_host: str) -> str:
    """Return a lowercase Latin-skeleton representation of a Unicode hostname."""
    return unicodedata.normalize('NFKC', unicode_host).lower().translate(_CONFUSABLE_MAP)


@dataclass(frozen=True)
class AbuseVerdict:
    action: str  # 'allow' | 'warn' | 'block'
    score: int
    reasons: tuple[str, ...]
    is_sensitive_official: bool = False


def _domain_matches(hostname: str, domain: str) -> bool:
    """Return True if hostname equals domain or is a subdomain of domain."""
    domain = domain.lower().lstrip('.')
    return hostname == domain or hostname.endswith('.' + domain)


def _domain_matches_any(hostname: str, domains) -> bool:
    return any(_domain_matches(hostname, d) for d in domains)


def _is_ip_literal(hostname: str) -> bool:
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        return False


def _check_google_safe_browsing(url: str, api_key: str, timeout: float = 2.0) -> bool:
    """Query Google Safe Browsing API v4 using header auth. Fail-open on network/API errors."""
    endpoint = 'https://safebrowsing.googleapis.com/v4/threatMatches:find'
    payload = json.dumps({
        'client': {'clientId': 'urlshortener', 'clientVersion': '2.3.0'},
        'threatInfo': {
            'threatTypes': [
                'MALWARE',
                'SOCIAL_ENGINEERING',
                'UNWANTED_SOFTWARE',
                'POTENTIALLY_HARMFUL_APPLICATION',
            ],
            'platformTypes': ['ANY_PLATFORM'],
            'threatEntryTypes': ['URL'],
            'threatEntries': [{'url': url}],
        },
    }).encode('utf-8')
    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={
            'Content-Type': 'application/json',
            'X-Goog-Api-Key': api_key,
        },
        method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode('utf-8'))
            return bool(body.get('matches'))
    except urllib.error.HTTPError as exc:
        logger.warning('Safe Browsing lookup failed with HTTP %s (fail-open)', exc.code)
        return False
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        logger.warning('Safe Browsing lookup failed (%s, fail-open)', type(exc).__name__)
        return False


def _detect_idn_homograph_risk(ascii_labels: list[str]) -> tuple[int, str | None]:
    """Differentiate benign Latin accented IDNs (e.g. münchen.de) from mixed-script homographs."""
    has_punycode = False
    for lbl in ascii_labels:
        if not lbl.startswith('xn--'):
            continue
        has_punycode = True
        try:
            decoded = lbl.encode('ascii').decode('idna')
        except UnicodeError:
            return 75, 'invalid_punycode'

        scripts: set[str] = set()
        for ch in decoded:
            if not ch.isalpha():
                continue
            name = unicodedata.name(ch, '')
            script = name.split(' ', 1)[0] if name else 'UNKNOWN'
            scripts.add(script)

        # Mixing Latin with Cyrillic/Greek/other scripts in one label is a classic homograph attack
        if len(scripts) > 1:
            return 75, 'mixed_script_homograph'
        if scripts and scripts != {'LATIN'}:
            return 45, 'non_latin_idn'

    if has_punycode:
        return 15, 'latin_idn'
    return 0, None


def _has_dangerous_extension(path: str) -> bool:
    """Check percent-decoded path (handling trailing slashes and ';' path params) for executables."""
    decoded = unquote(path or '').strip().lower()
    # Decode twice to catch double-encoded extensions (e.g. %2565xe)
    decoded = unquote(decoded)
    cleaned = decoded.split(';', 1)[0].rstrip('/')
    return any(cleaned.endswith(ext) for ext in DANGEROUS_EXTENSIONS)


def evaluate_url_abuse(url: str, config: dict, list_manager=None) -> AbuseVerdict:
    """Evaluate a validated URL for phishing, malware, and hidden-redirect abuse."""
    if not config.get('ABUSE_PROTECTION_ENABLED', True):
        return AbuseVerdict(action='allow', score=0, reasons=())

    mode = str(config.get('ABUSE_MODE', 'balanced')).strip().lower()
    if mode == 'off':
        return AbuseVerdict(action='allow', score=0, reasons=())

    parsed = urlparse(url)
    raw_host = (parsed.hostname or '').rstrip('.').lower()
    try:
        hostname = raw_host.encode('idna').decode('ascii').lower()
    except UnicodeError:
        hostname = raw_host

    # 1. Explicit allowlist (inline config or annexed allow lists) always wins
    allowed_domains = config.get('ABUSE_ALLOWED_DOMAINS') or ()
    if allowed_domains and _domain_matches_any(hostname, allowed_domains):
        return AbuseVerdict(action='allow', score=0, reasons=('allowlisted',))
    if list_manager is not None and domain_in_set(hostname, list_manager.get_domains('allow')):
        return AbuseVerdict(action='allow', score=0, reasons=('allowlisted_external',))

    # 2. Hard block rules (very low false positives)
    hard_reasons: list[str] = []

    blocked_domains = config.get('ABUSE_BLOCKED_DOMAINS') or ()
    if blocked_domains and _domain_matches_any(hostname, blocked_domains):
        hard_reasons.append('blocked_domain')

    if list_manager is not None and domain_in_set(hostname, list_manager.get_domains('block')):
        hard_reasons.append('external_blocklist')

    if _is_ip_literal(hostname) or any(
        hostname == s.lstrip('.') or hostname.endswith(s) for s in INTERNAL_SUFFIXES
    ):
        hard_reasons.append('local_or_internal_host')

    if _domain_matches_any(hostname, CHAINED_SHORTENERS):
        hard_reasons.append('chained_shortener')

    if _has_dangerous_extension(parsed.path or ''):
        hard_reasons.append('dangerous_file_extension')

    if hard_reasons:
        return _apply_mode(
            raw_action='block',
            score=100,
            reasons=tuple(hard_reasons),
            is_sensitive_official=False,
            mode=mode,
            url=url,
        )

    # 3. Contextual risk scoring (domain-focused to avoid path false positives)
    score = 0
    reasons: list[str] = []

    is_sensitive_official = (
        _domain_matches_any(hostname, _ALL_OFFICIAL_SENSITIVE_DOMAINS)
        or any(hostname.endswith(suffix) for suffix in SENSITIVE_OFFICIAL_SUFFIXES)
        or (list_manager is not None and domain_in_set(hostname, list_manager.get_domains('sensitive')))
    )

    labels = [lbl for lbl in hostname.split('.') if lbl]
    tld = labels[-1] if labels else ''
    host_without_tld = '.'.join(labels[:-1]) if len(labels) > 1 else hostname
    tokens = [tok for tok in _TOKEN_SPLIT_RE.split(host_without_tld) if tok]
    compact_body = ''.join(tokens)

    # Also build confusable skeleton from decoded Unicode labels to catch 100%-Cyrillic/Greek lookalikes
    decoded_labels = []
    for lbl in labels[:-1]:
        if lbl.startswith('xn--'):
            try:
                decoded_labels.append(lbl.encode('ascii').decode('idna'))
                continue
            except UnicodeError:
                pass
        decoded_labels.append(lbl)
    skeleton_host = _confusable_skeleton('.'.join(decoded_labels))
    skeleton_tokens = [tok for tok in _TOKEN_SPLIT_RE.split(skeleton_host) if tok]
    skeleton_compact = ''.join(skeleton_tokens)

    # 3a. Brand / bank impersonation (only when NOT an official domain of that brand)
    if not is_sensitive_official:
        all_tokens = set(tokens) | set(skeleton_tokens)
        for brand, official_domains in SENSITIVE_BRANDS.items():
            if _domain_matches_any(hostname, official_domains):
                continue
            if len(brand) <= 4:
                matched = brand in all_tokens
            else:
                matched = (brand in compact_body) or (brand in skeleton_compact)
            if matched:
                score += 60
                reasons.append(f'brand_impersonation:{brand}')
                break

    # 3b. Punycode / IDN homograph risk (distinguishing benign Latin IDN vs mixed-script spoofing)
    idn_score, idn_reason = _detect_idn_homograph_risk(labels)
    if idn_score and idn_reason:
        score += idn_score
        reasons.append(idn_reason)

    # 3c. High-abuse TLD
    if tld in HIGH_ABUSE_TLDS:
        score += 20
        reasons.append(f'high_risk_tld:.{tld}')

    # 3d. Social-engineering keywords inside the domain (never the path)
    matched_kw = [tok for tok in tokens if tok in PHISHING_DOMAIN_TOKENS]
    if matched_kw and not is_sensitive_official:
        score += 30 if len(set(matched_kw)) >= 2 else 20
        reasons.append('phishing_domain_keywords')

    # 3e. Deep subdomain nesting (ignoring leading 'www')
    effective_labels = labels[1:] if labels and labels[0] == 'www' else labels
    if len(effective_labels) >= 4 and not is_sensitive_official:
        score += 20
        reasons.append('deep_subdomains')

    # 3f. Excessive hyphens in hostname (checked on decoded host so Punycode 'xn--' isn't double-counted)
    raw_labels = [lbl for lbl in raw_host.split('.') if lbl]
    raw_body = '.'.join(raw_labels[:-1]) if len(raw_labels) > 1 else raw_host
    if raw_body.count('-') >= 3 and not is_sensitive_official:
        score += 15
        reasons.append('excessive_hyphens')

    # 3g. Non-standard HTTP port
    if parsed.port is not None and parsed.port not in (80, 443):
        score += 15
        reasons.append('non_standard_port')

    score = min(score, 100)

    # 4. Optional external check (Google Safe Browsing API v4)
    block_threshold = int(config.get('ABUSE_BLOCK_THRESHOLD', 70))
    warn_threshold = int(config.get('ABUSE_WARN_THRESHOLD', 40))
    warn_sensitive = bool(config.get('ABUSE_WARN_SENSITIVE_SITES', True))

    safe_browsing_key = (config.get('SAFE_BROWSING_API_KEY') or '').strip()
    if safe_browsing_key and score < block_threshold:
        if _check_google_safe_browsing(url, safe_browsing_key):
            score = 100
            reasons.append('safe_browsing_match')

    if score >= block_threshold:
        raw_action = 'block'
    elif mode == 'strict' and score >= warn_threshold:
        raw_action = 'block'
    elif score >= warn_threshold:
        raw_action = 'warn'
    elif is_sensitive_official and warn_sensitive:
        raw_action = 'warn'
        reasons.append('sensitive_official_site')
    else:
        raw_action = 'allow'

    return _apply_mode(
        raw_action=raw_action,
        score=score,
        reasons=tuple(reasons),
        is_sensitive_official=is_sensitive_official,
        mode=mode,
        url=url,
    )


def _apply_mode(
    raw_action: str,
    score: int,
    reasons: tuple[str, ...],
    is_sensitive_official: bool,
    mode: str,
    url: str,
) -> AbuseVerdict:
    if mode == 'log_only':
        if raw_action != 'allow':
            logger.info(
                'Abuse check [log_only] would %s (score=%d, reasons=%s) - Target: %s',
                raw_action,
                score,
                ','.join(reasons),
                redact_url_for_log(url),
            )
        return AbuseVerdict(
            action='allow',
            score=score,
            reasons=reasons,
            is_sensitive_official=is_sensitive_official,
        )

    return AbuseVerdict(
        action=raw_action,
        score=score,
        reasons=reasons,
        is_sensitive_official=is_sensitive_official,
    )


def check_redirect_time_abuse(url: str, config: dict, list_manager=None) -> str:
    """Fast O(1) redirect-time re-check against live block and sensitive lists."""
    if not config.get('ABUSE_PROTECTION_ENABLED', True):
        return 'allow'
    mode = str(config.get('ABUSE_MODE', 'balanced')).strip().lower()
    if mode in ('off', 'log_only'):
        return 'allow'

    parsed = urlparse(url)
    raw_host = (parsed.hostname or '').rstrip('.').lower()
    try:
        hostname = raw_host.encode('idna').decode('ascii').lower()
    except UnicodeError:
        hostname = raw_host
    if not hostname:
        return 'block'

    allowed_domains = config.get('ABUSE_ALLOWED_DOMAINS') or ()
    if allowed_domains and _domain_matches_any(hostname, allowed_domains):
        return 'allow'
    if list_manager is not None and domain_in_set(hostname, list_manager.get_domains('allow')):
        return 'allow'

    blocked_domains = config.get('ABUSE_BLOCKED_DOMAINS') or ()
    if blocked_domains and _domain_matches_any(hostname, blocked_domains):
        return 'block'
    if list_manager is not None and domain_in_set(hostname, list_manager.get_domains('block')):
        return 'block'

    if config.get('ABUSE_WARN_SENSITIVE_SITES', True):
        if list_manager is not None and domain_in_set(hostname, list_manager.get_domains('sensitive')):
            return 'warn'

    return 'allow'
