import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from app import create_app
from app.abuse import evaluate_url_abuse
from app.db import get_db
from app.lists_loader import (
    ExternalListManager,
    _SafeHTTPSRedirectHandler,
    _assert_safe_remote_https_url,
    domain_in_set,
    parse_domain_list,
    source_display_name,
    validate_list_content,
)
from app.utils import is_valid_url


def _base_cfg(**overrides):
    cfg = {
        'ABUSE_PROTECTION_ENABLED': True,
        'ABUSE_MODE': 'balanced',
        'ABUSE_WARN_SENSITIVE_SITES': True,
        'ABUSE_WARN_THRESHOLD': 40,
        'ABUSE_BLOCK_THRESHOLD': 70,
        'ABUSE_ALLOWED_DOMAINS': [],
        'ABUSE_BLOCKED_DOMAINS': [],
        'SAFE_BROWSING_API_KEY': '',
    }
    cfg.update(overrides)
    return cfg


class AbuseEngineTests(unittest.TestCase):
    def test_legitimate_urls_avoid_false_positives(self):
        legit_urls = [
            'https://fr.wikipedia.org/wiki/PayPal',
            'https://github.com/user/credit-agricole-parser',
            'https://local.example.com/app',
            'https://specific.example.org/docs',
            'https://mon-blog.xyz/article',
            'https://münchen.de/tourisme',
            'https://auth.myapp.com/callback',
        ]
        cfg = _base_cfg()
        for url in legit_urls:
            verdict = evaluate_url_abuse(url, cfg)
            self.assertEqual(verdict.action, 'allow', msg=f'False positive on {url}: {verdict}')

    def test_hard_blocks(self):
        cfg = _base_cfg(ABUSE_BLOCKED_DOMAINS=['custom-bad.example.net'])
        blocked_cases = [
            ('https://bit.ly/3abcXYZ', 'chained_shortener'),
            ('https://tinyurl.com/hidden', 'chained_shortener'),
            ('https://example.com/files/facture.exe', 'dangerous_file_extension'),
            ('https://cdn.example.com/update.apk', 'dangerous_file_extension'),
            ('https://127.0.0.1.nip.io/admin', 'local_or_internal_host'),
            ('https://sub.custom-bad.example.net/page', 'blocked_domain'),
        ]
        for url, expected_reason in blocked_cases:
            verdict = evaluate_url_abuse(url, cfg)
            self.assertEqual(verdict.action, 'block', msg=f'Expected block for {url}')
            self.assertIn(expected_reason, verdict.reasons)

    def test_phishing_and_brand_impersonation_blocked(self):
        cfg = _base_cfg()
        phishing_urls = [
            'https://impots-gouv-remboursement.xyz/claim',
            'https://credit-agricole-securite.com/login',
            'https://lcl-verif.top/espace',
            'https://www.bnp.fr.secure.auth.evil.com/login',
            'https://paypal-verification-client.com/',
        ]
        for url in phishing_urls:
            verdict = evaluate_url_abuse(url, cfg)
            self.assertEqual(verdict.action, 'block', msg=f'Expected block for {url}: {verdict}')
            self.assertGreaterEqual(verdict.score, 70)

    def test_gray_zone_warns_in_balanced_and_blocks_in_strict(self):
        url = 'https://login-mon-compte-client.xyz/home'
        v_balanced = evaluate_url_abuse(url, _base_cfg(ABUSE_MODE='balanced'))
        self.assertEqual(v_balanced.action, 'warn')

        v_strict = evaluate_url_abuse(url, _base_cfg(ABUSE_MODE='strict'))
        self.assertEqual(v_strict.action, 'block')

    def test_official_sensitive_sites_warn_when_enabled(self):
        for url in (
            'https://www.impots.gouv.fr/accueil',
            'https://www.credit-agricole.fr/connexion',
            'https://www.paypal.com/fr/home',
        ):
            v_warn = evaluate_url_abuse(url, _base_cfg(ABUSE_WARN_SENSITIVE_SITES=True))
            self.assertEqual(v_warn.action, 'warn')
            self.assertTrue(v_warn.is_sensitive_official)
            self.assertIn('sensitive_official_site', v_warn.reasons)

            v_allow = evaluate_url_abuse(url, _base_cfg(ABUSE_WARN_SENSITIVE_SITES=False))
            self.assertEqual(v_allow.action, 'allow')

    def test_disable_log_only_and_allowlist_precedence(self):
        bad_url = 'https://impots-gouv-remboursement.xyz/claim'

        self.assertEqual(
            evaluate_url_abuse(bad_url, _base_cfg(ABUSE_PROTECTION_ENABLED=False)).action,
            'allow',
        )
        self.assertEqual(
            evaluate_url_abuse(bad_url, _base_cfg(ABUSE_MODE='log_only')).action,
            'allow',
        )
        self.assertEqual(
            evaluate_url_abuse(
                'https://bit.ly/my-link',
                _base_cfg(ABUSE_ALLOWED_DOMAINS=['bit.ly']),
            ).action,
            'allow',
        )
        self.assertEqual(
            evaluate_url_abuse(
                'https://www.impots.gouv.fr/accueil',
                _base_cfg(ABUSE_ALLOWED_DOMAINS=['impots.gouv.fr']),
            ).action,
            'allow',
        )

    def test_safe_browsing_optional_hook(self):
        cfg = _base_cfg(SAFE_BROWSING_API_KEY='fake-key')
        with patch('app.abuse._check_google_safe_browsing', return_value=True):
            v = evaluate_url_abuse('https://clean-looking-site.com/page', cfg)
            self.assertEqual(v.action, 'block')
            self.assertIn('safe_browsing_match', v.reasons)

        with patch('app.abuse._check_google_safe_browsing', return_value=False):
            v = evaluate_url_abuse('https://clean-looking-site.com/page', cfg)
            self.assertEqual(v.action, 'allow')


class AbuseIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, 'abuse.db')
        self.app = create_app(
            'testing',
            config_overrides={
                'DATABASE_URI': f'sqlite:///{self.db_path}',
                'CLEANUP_PROBABILITY': 0.0,
            },
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_blocked_url_rejected_by_api(self):
        res = self.client.post('/api/urls', json={
            'long_url': 'https://credit-agricole-securite.xyz/verif',
        })
        self.assertEqual(res.status_code, 400)
        self.assertIn('anti-abuse', res.get_json()['error'].lower())

    def test_sensitive_url_serves_preview_interstitial_and_counts_clicks(self):
        res = self.client.post('/api/urls', json={
            'long_url': 'https://www.impots.gouv.fr/accueil',
            'uses_limit': 1,
        })
        self.assertEqual(res.status_code, 201)
        payload = res.get_json()
        self.assertTrue(payload['warning_page'])
        code = payload['short_code']

        # Visiting short link shows interstitial preview (200) instead of blind 302
        r1 = self.client.get(f'/{code}')
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.headers.get('X-Robots-Tag'), 'noindex, nofollow')
        self.assertEqual(r1.headers.get('Cache-Control'), 'no-store')
        self.assertIn(b'www.impots.gouv.fr', r1.data)
        self.assertIn(b'https://www.impots.gouv.fr/accueil', r1.data)

        # Second visit respects uses_limit
        self.assertEqual(self.client.get(f'/{code}').status_code, 404)

        stats = self.client.get(f'/api/urls/{code}').get_json()
        self.assertEqual(stats['clicks'], 1)
        self.assertTrue(stats['warning_page'])

    def test_non_destructive_migration_from_legacy_schema(self):
        legacy_db = os.path.join(self.tmpdir.name, 'legacy.db')
        conn = sqlite3.connect(legacy_db)
        conn.executescript("""
            CREATE TABLE urls (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              short_code TEXT UNIQUE NOT NULL,
              long_url TEXT NOT NULL,
              expiration_date DATETIME NOT NULL,
              clicks INTEGER NOT NULL DEFAULT 0,
              uses_limit INTEGER DEFAULT NULL
            );
            INSERT INTO urls (short_code, long_url, expiration_date)
            VALUES ('old1234', 'https://example.com/old', '2099-01-01 00:00:00');
        """)
        conn.commit()
        conn.close()

        migrated_app = create_app(
            'testing',
            config_overrides={'DATABASE_URI': f'sqlite:///{legacy_db}'},
        )
        client = migrated_app.test_client()
        resp = client.get('/old1234')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.headers['Location'], 'https://example.com/old')


class ExternalListsTests(unittest.TestCase):
    def test_parse_multiple_formats(self):
        misp_json = '{"name": "Banks", "list": [".mybank.fr", "https://portal.otherbank.eu/login"]}'
        self.assertEqual(parse_domain_list(misp_json), {'mybank.fr', 'portal.otherbank.eu'})

        mixed_text = """
        # Comment line
        ! Adblock comment
        0.0.0.0 malware.example.org
        127.0.0.1 scam.example.net # trailing comment
        ||adblock-phish.example.com^$all
        *.wildcard-bad.example.org
        plain-domain.example.fr
        """
        self.assertEqual(
            parse_domain_list(mixed_text),
            {
                'malware.example.org',
                'scam.example.net',
                'adblock-phish.example.com',
                'wildcard-bad.example.org',
                'plain-domain.example.fr',
            },
        )

    def test_domain_in_set_suffix_matching(self):
        domains = frozenset({'mybank.fr', 'evil.org'})
        self.assertTrue(domain_in_set('mybank.fr', domains))
        self.assertTrue(domain_in_set('espace.client.mybank.fr', domains))
        self.assertFalse(domain_in_set('notmybank.fr', domains))
        self.assertFalse(domain_in_set('example.com', domains))

    def test_sensitive_gov_and_bank_suffixes_built_in(self):
        for url in (
            'https://mon-service.gouv.fr/dossier',
            'https://portal.agency.gov/login',
            'https://secure.myregional.bank/',
        ):
            v = evaluate_url_abuse(url, _base_cfg())
            self.assertEqual(v.action, 'warn', msg=f'Expected warn for {url}')
            self.assertTrue(v.is_sensitive_official)

    def test_annexing_multiple_lists_and_cache_fallback(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            list1 = os.path.join(tmpdir, 'banks_misp.json')
            list2 = os.path.join(tmpdir, 'banks_extra.txt')
            block1 = os.path.join(tmpdir, 'urlhaus.hosts')
            allow1 = os.path.join(tmpdir, 'allow.txt')
            cache_dir = os.path.join(tmpdir, 'cache')

            with open(list1, 'w', encoding='utf-8') as f:
                f.write('{"list": [".banque-regionale.fr"]}')
            with open(list2, 'w', encoding='utf-8') as f:
                f.write('mutuelle-sante.fr\n')
            with open(block1, 'w', encoding='utf-8') as f:
                f.write('0.0.0.0 malicious-feed.example.net\n0.0.0.0 whitelisted-partner.example.com\n')
            with open(allow1, 'w', encoding='utf-8') as f:
                f.write('whitelisted-partner.example.com\n')

            remote_url = 'https://lists.example.org/phish.txt'
            mgr = ExternalListManager(
                sensitive_sources=[list1, list2],
                block_sources=[block1, remote_url],
                allow_sources=[allow1],
                cache_dir=cache_dir,
            )

            # First refresh fetches remote HTTPS feed and caches it on disk
            with patch.object(mgr, '_fetch_remote', return_value='remote-phish.example.org\n'):
                counts = mgr.refresh(force=True)
            self.assertEqual(counts, {'sensitive': 2, 'block': 3, 'allow': 1, 'banned_words': 0})

            # Subsequent offline refresh falls back to cached remote feed
            with patch.object(mgr, '_fetch_remote', return_value=None):
                counts_offline = mgr.refresh(force=True)
            self.assertEqual(counts_offline['block'], 3)

            # Non-HTTPS remote URLs are rejected
            self.assertIsNone(mgr._fetch_remote('http://insecure.example.org/list.txt'))

            cfg = _base_cfg()
            # Both annexed sensitive lists trigger preview warning
            self.assertEqual(evaluate_url_abuse('https://app.banque-regionale.fr/', cfg, mgr).action, 'warn')
            self.assertEqual(evaluate_url_abuse('https://mutuelle-sante.fr/espace', cfg, mgr).action, 'warn')
            # Both local and remote blocklists trigger block
            self.assertEqual(evaluate_url_abuse('https://malicious-feed.example.net/', cfg, mgr).action, 'block')
            self.assertEqual(evaluate_url_abuse('https://remote-phish.example.org/', cfg, mgr).action, 'block')
            # Allowlist overrides blocklist
            self.assertEqual(evaluate_url_abuse('https://whitelisted-partner.example.com/', cfg, mgr).action, 'allow')

    def test_flask_integration_with_annexed_local_lists(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            sens_file = os.path.join(tmpdir, 'banks.json')
            block_file = os.path.join(tmpdir, 'bad.txt')
            with open(sens_file, 'w', encoding='utf-8') as f:
                f.write('{"list": [".ma-banque-locale.fr"]}')
            with open(block_file, 'w', encoding='utf-8') as f:
                f.write('0.0.0.0 bad-site.example.org\n')

            app = create_app(
                'testing',
                config_overrides={
                    'DATABASE_URI': f'sqlite:///{tmpdir}/app.db',
                    'ABUSE_SENSITIVE_LISTS': [sens_file],
                    'ABUSE_BLOCK_LISTS': [block_file],
                },
            )
            client = app.test_client()

            # Domain from annexed sensitive list gets warning_page=True & preview HTML
            res = client.post('/api/urls', json={'long_url': 'https://espace.ma-banque-locale.fr/login'})
            self.assertEqual(res.status_code, 201)
            self.assertTrue(res.get_json()['warning_page'])
            code = res.get_json()['short_code']
            preview = client.get(f'/{code}')
            self.assertEqual(preview.status_code, 200)
            self.assertIn(b'espace.ma-banque-locale.fr', preview.data)

            # Domain from annexed block list is rejected
            blocked = client.post('/api/urls', json={'long_url': 'https://bad-site.example.org/payload'})
            self.assertEqual(blocked.status_code, 400)

            # /api/lists returns sanitized names (no internal server paths) and metadata
            lists_resp = client.get('/api/lists')
            self.assertEqual(lists_resp.status_code, 200)
            self.assertEqual(lists_resp.headers.get('Cache-Control'), 'no-store')
            payload = lists_resp.get_json()
            self.assertTrue(payload['enabled'])
            self.assertEqual(len(payload['lists']), 2)
            self.assertNotIn(tmpdir, lists_resp.get_data(as_text=True))
            names = {item['name'] for item in payload['lists']}
            self.assertEqual(names, {'Local: banks.json', 'Local: bad.txt'})
            for item in payload['lists']:
                self.assertEqual(item['status'], 'ok')
                self.assertEqual(item['domain_count'], 1)
                self.assertIsNotNone(item['last_updated'])

            # Home page renders discreet Protection lists button & modal
            home = client.get('/')
            self.assertIn(b'lists-modal-btn', home.data)
            self.assertIn(b'lists-modal', home.data)

    def test_staging_validation_and_fallback_on_corrupt_updates(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_dir = os.path.join(tmpdir, 'lists_cache')
            remote_json = 'https://lists.example.org/banks.json'
            mgr = ExternalListManager(
                sensitive_sources=[remote_json],
                cache_dir=cache_dir,
                auto_update=False,
            )

            # 1. Valid update promotes staging copy -> local cache and persists metadata
            with patch.object(mgr, '_fetch_remote', return_value='{"list": [".banque-ok.fr"]}'):
                counts = mgr.refresh(force=True)
            self.assertEqual(counts['sensitive'], 1)
            status_ok = mgr.get_status()['lists'][0]
            self.assertEqual(status_ok['status'], 'ok')
            first_updated = status_ok['last_updated']
            self.assertIsNotNone(first_updated)
            # Staging temp file must not be left behind
            self.assertFalse(any(f.endswith('.staging') for f in os.listdir(cache_dir)))

            # 2. Bad updates (HTML error page, broken JSON, empty body) fail staging and keep previous copy
            for bad_payload in (
                '<!DOCTYPE html><html><body>502 Bad Gateway</body></html>',
                '{"list": [invalid json',
                '# only comments\n\n',
            ):
                with patch.object(mgr, '_fetch_remote', return_value=bad_payload):
                    counts = mgr.refresh(force=True)
                self.assertEqual(counts['sensitive'], 1)
                self.assertTrue(domain_in_set('banque-ok.fr', mgr.get_domains('sensitive')))
                status_fb = mgr.get_status()['lists'][0]
                self.assertEqual(status_fb['status'], 'fallback')
                self.assertEqual(status_fb['last_updated'], first_updated)
                self.assertFalse(any(f.endswith('.staging') for f in os.listdir(cache_dir)))

            # 3. Fresh manager after restart restores local copy & last_updated without network
            mgr2 = ExternalListManager(
                sensitive_sources=[remote_json],
                cache_dir=cache_dir,
                auto_update=False,
            )
            mgr2.load_local_and_cached()
            self.assertTrue(domain_in_set('banque-ok.fr', mgr2.get_domains('sensitive')))
            self.assertEqual(mgr2.get_status()['lists'][0]['last_updated'], first_updated)

    def test_periodic_scheduler_runs_initial_update_and_stops_cleanly(self):
        import time as _time
        with tempfile.TemporaryDirectory() as tmpdir:
            remote_feed = 'https://urlhaus.abuse.ch/downloads/hostfile/'
            mgr = ExternalListManager(
                block_sources=[remote_feed],
                cache_dir=os.path.join(tmpdir, 'cache'),
                refresh_hours=24,
                auto_update=True,
            )
            with patch.object(mgr, '_fetch_remote', return_value='0.0.0.0 malware-test.example.org\n'):
                mgr.start_scheduler()
                deadline = _time.monotonic() + 3.0
                while _time.monotonic() < deadline and not mgr.get_domains('block'):
                    _time.sleep(0.05)
                mgr.stop_scheduler()

            self.assertTrue(domain_in_set('malware-test.example.org', mgr.get_domains('block')))
            self.assertEqual(mgr.get_status()['lists'][0]['name'], 'URLhaus Malware (abuse.ch)')
            self.assertEqual(mgr.get_status()['lists'][0]['status'], 'ok')

    def test_display_names_and_strict_validation(self):
        self.assertEqual(
            source_display_name('https://raw.githubusercontent.com/MISP/misp-warninglists/main/lists/bank-website/list.json'),
            'MISP Bank Websites',
        )
        self.assertEqual(
            source_display_name('https://raw.githubusercontent.com/hagezi/dns-blocklists/main/domains/tif.mini.txt'),
            'HaGeZi TIF Mini (Malware & Phishing)',
        )
        self.assertEqual(
            source_display_name('https://openphish.com/feed.txt'),
            'OpenPhish Community Feed',
        )
        with self.assertRaises(ValueError):
            validate_list_content('<html>error</html>', source='https://example.com/list.txt')

    def test_audit_regressions_homograph_encoding_ssrf_and_retroactive_block(self):
        cfg = _base_cfg()

        # 1. Mixed-script Cyrillic+Latin homograph ("рaypal.com" with Cyrillic 'р') is BLOCKED
        homograph = evaluate_url_abuse('https://\u0440aypal.com/login', cfg)
        self.assertEqual(homograph.action, 'block')
        self.assertIn('mixed_script_homograph', homograph.reasons)

        # Benign Latin accented IDN remains allowed
        self.assertEqual(evaluate_url_abuse('https://münchen.de/tourisme', cfg).action, 'allow')

        # 2. Percent-encoded, double-encoded, trailing-slash, and ';' param extensions blocked
        for obfuscated in (
            'https://example.com/doc.%65xe',
            'https://example.com/doc.%2565xe',
            'https://example.com/doc.exe/',
            'https://example.com/doc.exe;v=1',
        ):
            v = evaluate_url_abuse(obfuscated, cfg)
            self.assertEqual(v.action, 'block', msg=f'Bypass on {obfuscated}')
            self.assertIn('dangerous_file_extension', v.reasons)

        # Backslash parser-differential URLs rejected by is_valid_url
        self.assertFalse(is_valid_url('https://evil.com\\@bank.com'))
        self.assertFalse(is_valid_url('https://example.com\\path'))

        # 3. SSRF & HTTP downgrade blocked on remote list URLs & redirects
        for unsafe_url in (
            'http://example.com/list.txt',
            'file:///etc/passwd',
            'https://127.0.0.1/list.txt',
            'https://169.254.169.254/latest/meta-data/',
            'https://10.0.0.1/internal.txt',
        ):
            with self.assertRaises(ValueError, msg=f'Should reject {unsafe_url}'):
                _assert_safe_remote_https_url(unsafe_url)

        import urllib.error
        import urllib.request
        handler = _SafeHTTPSRedirectHandler()
        dummy_req = urllib.request.Request('https://trusted.example.org/list.txt')
        with self.assertRaises(urllib.error.URLError):
            handler.redirect_request(dummy_req, None, 302, 'Found', {}, 'http://downgrade.example.org/list.txt')
        with self.assertRaises(urllib.error.URLError):
            handler.redirect_request(dummy_req, None, 302, 'Found', {}, 'https://127.0.0.1/secret')

        # 4. Retroactive blocklist & sensitive-list enforcement at redirect time + tampered DB scheme + no-store
        with tempfile.TemporaryDirectory() as tmpdir:
            block_file = os.path.join(tmpdir, 'block.txt')
            sens_file = os.path.join(tmpdir, 'sens.txt')
            with open(block_file, 'w', encoding='utf-8') as f:
                f.write('already-bad.example.org\n')
            with open(sens_file, 'w', encoding='utf-8') as f:
                f.write('already-sens.example.org\n')

            app = create_app(
                'testing',
                config_overrides={
                    'DATABASE_URI': f'sqlite:///{tmpdir}/retro.db',
                    'ABUSE_BLOCK_LISTS': [block_file],
                    'ABUSE_SENSITIVE_LISTS': [sens_file],
                },
            )
            client = app.test_client()

            # Create two clean links initially
            r_b = client.post('/api/urls', json={'long_url': 'https://fresh-threat.example.org/p'})
            r_s = client.post('/api/urls', json={'long_url': 'https://new-bank.example.org/login'})
            code_b = r_b.get_json()['short_code']
            code_s = r_s.get_json()['short_code']

            first_redir = client.get(f'/{code_b}')
            self.assertEqual(first_redir.status_code, 302)
            self.assertEqual(first_redir.headers.get('Cache-Control'), 'no-store')
            self.assertEqual(first_redir.headers.get('Cross-Origin-Opener-Policy'), 'same-origin')

            # Now both domains get added to the live lists and refreshed
            with open(block_file, 'a', encoding='utf-8') as f:
                f.write('fresh-threat.example.org\n')
            with open(sens_file, 'a', encoding='utf-8') as f:
                f.write('new-bank.example.org\n')
            app.extensions['abuse_lists'].refresh(force=True)

            # Retroactive block kills existing short URL immediately
            self.assertEqual(client.get(f'/{code_b}').status_code, 404)
            # Retroactive sensitive listing switches existing short URL to preview warning
            preview = client.get(f'/{code_s}')
            self.assertEqual(preview.status_code, 200)
            self.assertIn(b'new-bank.example.org', preview.data)

            # Tampered DB row with javascript: scheme is refused at redirect AND stats endpoints
            with app.app_context():
                db = get_db()
                db.execute(
                    'INSERT INTO urls (short_code, long_url, expiration_date) VALUES (?, ?, ?)',
                    ('tamp001', 'javascript:alert(1)', '2099-01-01 00:00:00'),
                )
                db.commit()
            self.assertEqual(client.get('/tamp001').status_code, 404)
            self.assertEqual(client.get('/stats/tamp001').status_code, 404)
            self.assertEqual(client.get('/api/urls/tamp001').status_code, 404)

            # Retroactively blocked link is also blocked on /stats/ and /api/urls/
            self.assertEqual(client.get(f'/stats/{code_b}').status_code, 404)
            self.assertEqual(client.get(f'/api/urls/{code_b}').status_code, 404)

    def test_pass3_audit_regressions(self):
        cfg = _base_cfg()

        # 1. 100%-Cyrillic brand lookalike ("сіс.fr" using Cyrillic с, і, с) is BLOCKED
        cyrillic_cic = evaluate_url_abuse('https://\u0441\u0456\u0441.fr/login', cfg)
        self.assertEqual(cyrillic_cic.action, 'block')
        self.assertIn('brand_impersonation:cic', cyrillic_cic.reasons)
        self.assertIn('non_latin_idn', cyrillic_cic.reasons)

        # 2. BiDi override & zero-width invisible characters rejected
        self.assertFalse(is_valid_url('https://example.com/\u202emoc.knab'))
        self.assertFalse(is_valid_url('https://example.com/\u200bhidden'))

        # 3. IPv4-mapped IPv6 and CGNAT blocked in remote list SSRF guard
        for unsafe in (
            'https://[::ffff:127.0.0.1]/list.txt',
            'https://[::ffff:169.254.169.254]/latest/meta-data/',
            'https://100.64.0.1/internal.txt',
        ):
            with self.assertRaises(ValueError, msg=f'Should reject {unsafe}'):
                _assert_safe_remote_https_url(unsafe)

        # 4. Huge uses_limit does not crash SQLite with 500 OverflowError (returns 400)
        with tempfile.TemporaryDirectory() as tmpdir:
            app = create_app('testing', {'DATABASE_URI': f'sqlite:///{tmpdir}/p3.db'})
            client = app.test_client()
            res = client.post('/api/urls', json={
                'long_url': 'https://example.com/ok',
                'uses_limit': 10**30,
            })
            self.assertEqual(res.status_code, 400)

            # Scanner probes with non-alphanumeric short codes return 404 cleanly
            for probe in ('/.env', '/wp-login.php', '/stats/bad..code'):
                self.assertEqual(client.get(probe).status_code, 404)

            # IDN domain preview page displays explicit Punycode ASCII hostname
            res_idn = client.post('/api/urls', json={'long_url': 'https://пример.org/page'})
            self.assertEqual(res_idn.status_code, 201)
            self.assertTrue(res_idn.get_json()['warning_page'])
            preview = client.get('/' + res_idn.get_json()['short_code'])
            self.assertEqual(preview.status_code, 200)
            self.assertIn(b'xn--', preview.data)

    def test_external_lists_boolean_toggles_and_default_merging(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            extra_block = os.path.join(tmpdir, 'extra.txt')
            with open(extra_block, 'w', encoding='utf-8') as f:
                f.write('extra-bad.example.org\n')

            # 1. ABUSE_EXTERNAL_LISTS_ENABLED=False disables both defaults and annexed lists
            app_off = create_app(
                'testing',
                config_overrides={
                    'DATABASE_URI': f'sqlite:///{tmpdir}/off.db',
                    'ABUSE_EXTERNAL_LISTS_ENABLED': False,
                    'ABUSE_USE_DEFAULT_LISTS': True,
                    'ABUSE_BLOCK_LISTS': [extra_block],
                },
            )
            self.assertFalse(app_off.extensions['abuse_lists'].has_sources())
            self.assertFalse(app_off.test_client().get('/api/lists').get_json()['external_lists_enabled'])

            # 2. ABUSE_USE_DEFAULT_LISTS=True merges the 5 built-in defaults + annexed lists (deduplicated)
            app_merged = create_app(
                'testing',
                config_overrides={
                    'DATABASE_URI': f'sqlite:///{tmpdir}/merged.db',
                    'ABUSE_EXTERNAL_LISTS_ENABLED': True,
                    'ABUSE_USE_DEFAULT_LISTS': True,
                    'ABUSE_LISTS_AUTO_UPDATE': False,
                    'ABUSE_BLOCK_LISTS': [extra_block, extra_block],
                },
            )
            mgr = app_merged.extensions['abuse_lists']
            self.assertEqual(len(mgr.sources['sensitive']), 1)
            self.assertEqual(len(mgr.sources['block']), 5)  # 4 built-in defaults + 1 deduplicated extra
            self.assertTrue(domain_in_set('extra-bad.example.org', mgr.get_domains('block')))


if __name__ == '__main__':
    unittest.main()
