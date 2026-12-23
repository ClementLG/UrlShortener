import datetime
import os
import tempfile
import unittest

from app import create_app
from app.db import cleanup_expired_urls, get_db, init_db
from app.extensions import get_rate_limit_key
from app.utils import (
    format_utc_db,
    is_valid_url,
    normalize_url,
    parse_utc_datetime,
    redact_url_for_log,
    sanitize_for_log,
    utc_now,
)


class UrlUtilsTests(unittest.TestCase):
    def test_normalize_url(self):
        self.assertEqual(normalize_url('example.com'), 'https://example.com')
        self.assertEqual(normalize_url('  example.com/a?b=c  '), 'https://example.com/a?b=c')
        self.assertEqual(normalize_url('example.com:8080/test'), 'https://example.com:8080/test')
        self.assertEqual(normalize_url('http://example.com'), 'http://example.com')
        self.assertEqual(normalize_url('javascript:alert(1)'), 'javascript:alert(1)')

    def test_is_valid_url(self):
        self.assertTrue(is_valid_url('https://example.com'))
        self.assertTrue(is_valid_url('http://sub.example.co.uk:8080/path?x=1#frag'))
        self.assertTrue(is_valid_url('https://münchen.de/test'))
        self.assertFalse(is_valid_url('https://bank.com@evil.example.com/login'))
        self.assertFalse(is_valid_url('https://user:pass@example.com/'))
        self.assertFalse(is_valid_url('javascript:alert(1)'))
        self.assertFalse(is_valid_url('ftp://example.com/file'))
        self.assertFalse(is_valid_url('https://localhost/test'))
        self.assertFalse(is_valid_url('https://example.com/bad url'))
        self.assertFalse(is_valid_url('https://example.com/bad\nheader'))
        self.assertFalse(is_valid_url('https://example.com:99999/test'))
        self.assertFalse(is_valid_url(''))

    def test_log_sanitization_and_redaction(self):
        self.assertNotIn('\n', sanitize_for_log('foo\nFAKE LOG\rbar'))
        self.assertNotIn('\r', sanitize_for_log('foo\r\nbar'))
        redacted = redact_url_for_log('https://example.com/share?token=supersecret#frag')
        self.assertNotIn('supersecret', redacted)
        self.assertNotIn('frag', redacted)
        self.assertEqual(redacted, 'https://example.com/share?<redacted>')

    def test_parse_utc_datetime_legacy_and_iso(self):
        dt_micro = parse_utc_datetime('2026-12-24 10:30:00.123456')
        dt_plain = parse_utc_datetime('2026-12-24 10:30:00')
        dt_iso = parse_utc_datetime('2026-12-24T10:30:00Z')
        self.assertEqual(dt_plain, dt_iso)
        self.assertEqual(dt_micro.tzinfo, datetime.timezone.utc)
        self.assertEqual(dt_micro.microsecond, 123456)


class UrlShortenerAppTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, 'nested', 'test.db')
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

    def test_basic_pages_and_security_headers(self):
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(resp.headers.get('X-Frame-Options'), 'DENY')
        self.assertIn('Referrer-Policy', resp.headers)
        self.assertIn('Permissions-Policy', resp.headers)

        csp = resp.headers.get('Content-Security-Policy', '')
        self.assertIn("default-src 'self'", csp)
        self.assertNotIn("'unsafe-inline'", csp)
        self.assertIn("frame-ancestors 'none'", csp)

        self.assertEqual(self.client.get('/health').get_json(), {'status': 'ok'})
        with self.client.get('/favicon.ico') as fav:
            self.assertEqual(fav.status_code, 200)
        self.assertEqual(self.client.get('/robots.txt').status_code, 200)
        self.assertEqual(self.client.get('/apidocs/').status_code, 200)

        spec = self.client.get('/openapi.json').get_json()
        self.assertEqual(spec['openapi'], '3.0.3')
        self.assertIn('/api/urls', spec['paths'])

    def test_create_redirect_and_stats(self):
        res = self.client.post('/api/urls', json={
            'long_url': 'example.com/path?foo=bar',
            'duration': '48h',
            'uses_limit': 2,
        })
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.headers.get('Cache-Control'), 'no-store')
        payload = res.get_json()
        code = payload['short_code']
        self.assertEqual(payload['long_url'], 'https://example.com/path?foo=bar')
        self.assertEqual(len(code), self.app.config['SHORT_CODE_LENGTH'])

        # First and second redirects succeed with noindex header
        for expected_clicks in (1, 2):
            r = self.client.get(f'/{code}')
            self.assertEqual(r.status_code, 302)
            self.assertEqual(r.headers['Location'], 'https://example.com/path?foo=bar')
            self.assertEqual(r.headers.get('X-Robots-Tag'), 'noindex, nofollow')

            stats_resp = self.client.get(f'/api/urls/{code}')
            self.assertEqual(stats_resp.headers.get('X-Robots-Tag'), 'noindex, nofollow')
            self.assertEqual(stats_resp.headers.get('Cache-Control'), 'no-store')
            stats = stats_resp.get_json()
            self.assertEqual(stats['clicks'], expected_clicks)
            self.assertEqual(stats['remaining_uses'], 2 - expected_clicks)

        # Third redirect hits uses_limit
        r3 = self.client.get(f'/{code}')
        self.assertEqual(r3.status_code, 404)

        stats_html = self.client.get(f'/stats/{code}')
        self.assertEqual(stats_html.status_code, 200)
        self.assertEqual(stats_html.headers.get('X-Robots-Tag'), 'noindex, nofollow')
        self.assertIn(b'Usage Limit Reached', stats_html.data)

        # Clicks did not exceed uses_limit
        stats_api = self.client.get(f'/api/urls/{code}').get_json()
        self.assertEqual(stats_api['clicks'], 2)
        self.assertFalse(stats_api['active'])

    def test_long_url_option(self):
        res = self.client.post('/api/urls', json={
            'long_url': 'https://example.org',
            'long_url_option': True,
        })
        self.assertEqual(res.status_code, 201)
        code = res.get_json()['short_code']
        self.assertEqual(len(code), self.app.config['LONG_CODE_LENGTH'])

        r = self.client.get(f'/{code}')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.headers['Location'], 'https://example.org')

    def test_validation_errors_and_payload_size_limit(self):
        bad_payloads = [
            {},
            {'long_url': ''},
            {'long_url': 'javascript:alert(1)'},
            {'long_url': 'ftp://example.com'},
            {'long_url': 'https://bank.com@evil.example.com'},
            {'long_url': 'https://example.com', 'duration': '99y'},
            {'long_url': 'https://example.com', 'uses_limit': 0},
            {'long_url': 'https://example.com', 'uses_limit': -5},
            {'long_url': 'https://example.com', 'uses_limit': 'abc'},
            {'long_url': 'https://example.com', 'uses_limit': True},
            {'long_url': 'https://example.com', 'uses_limit': 1.5},
            {'long_url': 'https://example.com', 'long_url_option': 'yes'},
        ]
        for body in bad_payloads:
            res = self.client.post('/api/urls', json=body)
            self.assertEqual(res.status_code, 400, msg=f'Expected 400 for {body}')
            self.assertIn('error', res.get_json())

        # Non-JSON POST to /api/urls must still return JSON 400
        res_raw = self.client.post('/api/urls', data='not json', content_type='text/plain')
        self.assertEqual(res_raw.status_code, 400)
        self.assertIn('error', res_raw.get_json())

        # Oversized payload returns 413 JSON
        oversized = '{"long_url": "https://example.com/' + ('a' * 20000) + '"}'
        res_big = self.client.post('/api/urls', data=oversized, content_type='application/json')
        self.assertEqual(res_big.status_code, 413)
        self.assertIn('error', res_big.get_json())

    def test_prevent_self_shortening_and_public_base_url(self):
        app_with_base = create_app(
            'testing',
            config_overrides={
                'DATABASE_URI': f'sqlite:///{self.tmpdir.name}/base.db',
                'PUBLIC_BASE_URL': 'https://s.example.com',
            },
        )
        client = app_with_base.test_client()

        # Cannot shorten links pointing to PUBLIC_BASE_URL even via :443, trailing dot, or spoofed Host
        for self_url in (
            'https://s.example.com/abc',
            'https://s.example.com:443/abc',
            'https://s.example.com./abc',
        ):
            res_loop = client.post('/api/urls', json={'long_url': self_url})
            self.assertEqual(res_loop.status_code, 400, msg=f'Should block self-shortening for {self_url}')

        # Spoofed Host header does not pollute generated short_url or openapi.json
        res = client.post(
            '/api/urls',
            json={'long_url': 'https://example.org/test'},
            headers={'Host': 'evil.attacker.tld'},
        )
        self.assertEqual(res.status_code, 201)
        self.assertTrue(res.get_json()['short_url'].startswith('https://s.example.com/'))

        spec = client.get('/openapi.json', headers={'Host': 'evil.attacker.tld'}).get_json()
        self.assertEqual(spec['servers'][0]['url'], 'https://s.example.com')

    def test_trusted_hosts_blocks_untrusted_host_cleanly(self):
        trusted_app = create_app(
            'testing',
            config_overrides={
                'DATABASE_URI': f'sqlite:///{self.tmpdir.name}/trusted.db',
                'TRUSTED_HOSTS': ['s.example.com', '127.0.0.1'],
            },
        )
        client = trusted_app.test_client()
        self.assertEqual(client.get('/health', headers={'Host': 's.example.com'}).status_code, 200)
        self.assertEqual(client.get('/health', headers={'Host': '127.0.0.1:5000'}).status_code, 200)
        blocked = client.get('/health', headers={'Host': 'evil.attacker.tld'})
        self.assertEqual(blocked.status_code, 400)

    def test_expired_link_purged_on_redirect_and_stats(self):
        past = format_utc_db(utc_now() - datetime.timedelta(hours=1))
        future = format_utc_db(utc_now() + datetime.timedelta(hours=1))
        with self.app.app_context():
            db = get_db()
            db.execute(
                'INSERT INTO urls (short_code, long_url, expiration_date) VALUES (?, ?, ?)',
                ('exp001', 'https://example.com/secret1', past),
            )
            db.execute(
                'INSERT INTO urls (short_code, long_url, expiration_date) VALUES (?, ?, ?)',
                ('exp002', 'https://example.com/secret2', past),
            )
            db.execute(
                'INSERT INTO urls (short_code, long_url, expiration_date) VALUES (?, ?, ?)',
                ('exp003', 'https://example.com/secret3', past),
            )
            db.execute(
                'INSERT INTO urls (short_code, long_url, expiration_date) VALUES (?, ?, ?)',
                ('act001', 'https://example.com/live', future),
            )
            db.commit()

        # Expired link returns 404 on redirect, HTML stats, and JSON stats (no leak)
        self.assertEqual(self.client.get('/exp001').status_code, 404)
        self.assertEqual(self.client.get('/stats/exp002').status_code, 404)
        self.assertEqual(self.client.get('/api/urls/exp003').status_code, 404)

        # All expired links were purged; active link remains
        with self.app.app_context():
            self.assertEqual(cleanup_expired_urls(), 0)
        self.assertEqual(self.client.get('/act001').status_code, 302)

    def test_max_urls_capacity_limit(self):
        cap_app = create_app(
            'testing',
            config_overrides={
                'DATABASE_URI': f'sqlite:///{self.tmpdir.name}/cap.db',
                'MAX_URLS': 2,
                'CLEANUP_PROBABILITY': 0.0,
            },
        )
        client = cap_app.test_client()
        self.assertEqual(client.post('/api/urls', json={'long_url': 'https://example.com/1'}).status_code, 201)
        self.assertEqual(client.post('/api/urls', json={'long_url': 'https://example.com/2'}).status_code, 201)
        r3 = client.post('/api/urls', json={'long_url': 'https://example.com/3'})
        self.assertEqual(r3.status_code, 503)
        self.assertIn('capacity', r3.get_json()['error'].lower())

    def test_disable_apidocs(self):
        no_docs_app = create_app(
            'testing',
            config_overrides={
                'DATABASE_URI': f'sqlite:///{self.tmpdir.name}/nodocs.db',
                'ENABLE_APIDOCS': False,
            },
        )
        client = no_docs_app.test_client()
        self.assertEqual(client.get('/apidocs/').status_code, 404)
        self.assertEqual(client.get('/openapi.json').status_code, 404)
        self.assertNotIn(b'/apidocs/', client.get('/').data)

    def test_ipv6_subnet_rate_limit_key(self):
        with self.app.test_request_context('/', environ_base={'REMOTE_ADDR': '2001:db8:abcd:1234::1'}):
            k1 = get_rate_limit_key()
        with self.app.test_request_context('/', environ_base={'REMOTE_ADDR': '2001:db8:abcd:1234::ffff'}):
            k2 = get_rate_limit_key()
        self.assertEqual(k1, '2001:db8:abcd:1234::/64')
        self.assertEqual(k1, k2)

    def test_legacy_timestamp_without_microseconds(self):
        with self.app.app_context():
            db = get_db()
            db.execute(
                'INSERT INTO urls (short_code, long_url, expiration_date) VALUES (?, ?, ?)',
                ('leg001', 'https://example.com/legacy', '2099-01-01 00:00:00'),
            )
            db.execute(
                'INSERT INTO urls (short_code, long_url, expiration_date) VALUES (?, ?, ?)',
                ('leg002', 'https://example.com/legacy2', '2099-01-01 00:00:00.123456'),
            )
            db.commit()

        self.assertEqual(self.client.get('/leg001').status_code, 302)
        self.assertEqual(self.client.get('/leg002').status_code, 302)

    def test_init_db_is_idempotent(self):
        res = self.client.post('/api/urls', json={'long_url': 'https://example.com/persist'})
        code = res.get_json()['short_code']

        with self.app.app_context():
            init_db(reset=False)

        self.assertEqual(self.client.get(f'/{code}').status_code, 302)

        with self.app.app_context():
            init_db(reset=True)

        self.assertEqual(self.client.get(f'/{code}').status_code, 404)

    def test_rate_limiting_and_production_safety(self):
        log_path = os.path.join(self.tmpdir.name, 'new_logs_dir', 'app.log')
        prod_db = os.path.join(self.tmpdir.name, 'prod.db')
        prod_app = create_app(
            'production',
            config_overrides={
                'DATABASE_URI': f'sqlite:///{prod_db}',
                'LOG_FILE': log_path,
                'RATELIMIT_ENABLED': True,
                'RATELIMIT_API': '2/minute',
                'RATELIMIT_DEFAULT': '100/minute',
                'TRUST_PROXY_COUNT': 0,
                'ABUSE_EXTERNAL_LISTS_ENABLED': False,
            },
        )
        client = prod_app.test_client()

        # Log directory was created automatically before handler initialization
        self.assertTrue(os.path.isdir(os.path.dirname(log_path)))

        # Test error route must NOT be registered in production
        self.assertEqual(client.get('/test/error/500').status_code, 404)

        # Rate limit triggers 429 JSON on 3rd API call
        self.assertEqual(client.post('/api/urls', json={'long_url': 'https://example.com/1'}).status_code, 201)
        self.assertEqual(client.post('/api/urls', json={'long_url': 'https://example.com/2'}).status_code, 201)
        r3 = client.post('/api/urls', json={'long_url': 'https://example.com/3'})
        self.assertEqual(r3.status_code, 429)
        self.assertIn('Rate limit exceeded', r3.get_json()['error'])

        # Close file handlers cleanly so Windows TemporaryDirectory cleanup succeeds
        import logging
        for h in list(logging.getLogger('app').handlers):
            h.close()
            logging.getLogger('app').removeHandler(h)


if __name__ == '__main__':
    unittest.main()
