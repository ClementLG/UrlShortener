import datetime
import os
import tempfile
import unittest
from unittest.mock import patch

from app import create_app
from app.db import DatabaseMaintenanceManager, get_db
from app.lists_loader import ExternalListManager, parse_word_list, source_display_name
from app.utils import format_utc_db, is_preview_bot, strip_tracking_params, utc_now


class NewFeaturesTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, 'features.db')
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

    def test_self_hosted_bootstrap_qr_and_strict_self_csp(self):
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        # Zero external CDN references on main UI
        self.assertNotIn(b'cdn.jsdelivr.net', resp.data)
        self.assertIn(b'/static/vendor/bootstrap.min.css', resp.data)
        self.assertIn(b'/static/vendor/bootstrap.bundle.min.js', resp.data)
        self.assertIn(b'/static/vendor/qrcode.min.js', resp.data)
        self.assertIn(b'id="qr-modal"', resp.data)

        csp = resp.headers.get('Content-Security-Policy', '')
        self.assertIn("script-src 'self';", csp)
        self.assertIn("style-src 'self';", csp)
        self.assertNotIn('cdn.jsdelivr.net', csp)
        self.assertNotIn("'unsafe-inline'", csp)

        for asset in (
            '/static/vendor/bootstrap.min.css',
            '/static/vendor/bootstrap.bundle.min.js',
            '/static/vendor/qrcode.min.js',
            '/static/qr.js',
        ):
            with self.client.get(asset) as asset_resp:
                self.assertEqual(asset_resp.status_code, 200, msg=f'Missing asset {asset}')

    def test_head_and_preview_bots_do_not_consume_uses_limit(self):
        self.assertTrue(is_preview_bot('Slackbot-LinkExpanding 1.0 (+https://api.slack.com/robots)'))
        self.assertTrue(is_preview_bot('Mozilla/5.0 (compatible; Discordbot/2.0; +https://discordapp.com)'))
        self.assertTrue(is_preview_bot('WhatsApp/2.23.20.0 A'))
        self.assertTrue(is_preview_bot('TelegramBot (like TwitterBot)'))
        self.assertFalse(is_preview_bot('Mozilla/5.0 (Windows NT 10.0; Win64; x64) Firefox/130.0'))

        res = self.client.post('/api/urls', json={
            'long_url': 'https://example.com/one-time-secret',
            'uses_limit': 1,
        })
        self.assertEqual(res.status_code, 201)
        code = res.get_json()['short_code']

        # HEAD probe returns 302 with Location but does NOT increment clicks
        head_resp = self.client.head(f'/{code}')
        self.assertEqual(head_resp.status_code, 302)
        self.assertEqual(head_resp.headers.get('Location'), 'https://example.com/one-time-secret')
        self.assertEqual(self.client.get(f'/api/urls/{code}').get_json()['clicks'], 0)

        # Messaging preview bots receive neutral 200 without leaking target URL or consuming uses_limit
        for bot_ua in (
            'Slackbot-LinkExpanding 1.0',
            'Mozilla/5.0 (compatible; Discordbot/2.0)',
            'WhatsApp/2.24.1',
            'TelegramBot (like TwitterBot)',
        ):
            bot_resp = self.client.get(f'/{code}', headers={'User-Agent': bot_ua})
            self.assertEqual(bot_resp.status_code, 200)
            self.assertNotIn(b'one-time-secret', bot_resp.data)
            self.assertEqual(self.client.get(f'/api/urls/{code}').get_json()['clicks'], 0)

        # Real human click succeeds and consumes the single use
        human = self.client.get(f'/{code}', headers={'User-Agent': 'Mozilla/5.0 Chrome/130.0'})
        self.assertEqual(human.status_code, 302)
        self.assertEqual(human.headers['Location'], 'https://example.com/one-time-secret')
        self.assertEqual(self.client.get(f'/api/urls/{code}').get_json()['clicks'], 1)

        # Now depleted for both GET and HEAD
        self.assertEqual(self.client.get(f'/{code}').status_code, 404)
        self.assertEqual(self.client.head(f'/{code}').status_code, 404)

    def test_custom_slug_and_banned_words(self):
        # Valid custom slug works (including hyphens & underscores, and stats + QR button)
        res = self.client.post('/api/urls', json={
            'long_url': 'https://example.com/meetup',
            'custom_slug': 'cafe-meetup_2026',
        })
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.get_json()['short_code'], 'cafe-meetup_2026')
        self.assertEqual(self.client.get('/cafe-meetup_2026').status_code, 302)

        stats_html = self.client.get('/stats/cafe-meetup_2026')
        self.assertEqual(stats_html.status_code, 200)
        self.assertIn(b'id="qr-short-url"', stats_html.data)
        self.assertIn(b'id="qr-modal"', stats_html.data)

        # No Scunthorpe false positive on 'specific' (contains 'cic')
        res_ok = self.client.post('/api/urls', json={
            'long_url': 'https://example.com/talk',
            'custom_slug': 'specific-talk',
        })
        self.assertEqual(res_ok.status_code, 201)

        # Duplicate active custom slug returns 409 Conflict
        dup = self.client.post('/api/urls', json={
            'long_url': 'https://example.com/other',
            'custom_slug': 'cafe-meetup_2026',
        })
        self.assertEqual(dup.status_code, 409)

        # Invalid syntax or banned words rejected with 400
        for bad_slug in (
            'abc',            # too short (< 4)
            '-leading',       # leading hyphen
            'bad--double',    # consecutive hyphens
            'bad!chars',      # invalid chars
            'paypal-verif',   # banned brand
            'admin-panel',    # banned reserved/admin
            'impots-2026',    # banned gov
            'bnp-espace',     # banned short bank token
            'my-scam-link',   # banned abuse term
            'health',         # reserved route
        ):
            r = self.client.post('/api/urls', json={
                'long_url': 'https://example.com/x',
                'custom_slug': bad_slug,
            })
            self.assertEqual(r.status_code, 400, msg=f'Expected 400 for slug {bad_slug!r}')

        # Combining custom_slug + long_url_option rejected
        combo = self.client.post('/api/urls', json={
            'long_url': 'https://example.com/x',
            'custom_slug': 'valid-slug',
            'long_url_option': True,
        })
        self.assertEqual(combo.status_code, 400)

        # Reclaiming an expired custom slug succeeds
        past = format_utc_db(utc_now() - datetime.timedelta(hours=1))
        with self.app.app_context():
            db = get_db()
            db.execute(
                'INSERT INTO urls (short_code, long_url, expiration_date) VALUES (?, ?, ?)',
                ('old-alias', 'https://example.com/old', past),
            )
            db.commit()
        reclaim = self.client.post('/api/urls', json={
            'long_url': 'https://example.com/new',
            'custom_slug': 'old-alias',
        })
        self.assertEqual(reclaim.status_code, 201)

    def test_custom_slug_config_toggles(self):
        # Extra banned words work when enabled
        app_extra = create_app('testing', {
            'DATABASE_URI': f'sqlite:///{self.tmpdir.name}/extra.db',
            'CUSTOM_SLUG_BANNED_WORDS': ['secretcorp'],
        })
        c_extra = app_extra.test_client()
        self.assertEqual(
            c_extra.post('/api/urls', json={'long_url': 'https://example.com', 'custom_slug': 'my-secretcorp'}).status_code,
            400,
        )

        # Disabling banned words allows non-reserved words while still blocking reserved routes
        app_noban = create_app('testing', {
            'DATABASE_URI': f'sqlite:///{self.tmpdir.name}/noban.db',
            'CUSTOM_SLUG_BANNED_WORDS_ENABLED': False,
        })
        c_noban = app_noban.test_client()
        self.assertEqual(
            c_noban.post('/api/urls', json={'long_url': 'https://example.com', 'custom_slug': 'paypal-promo'}).status_code,
            201,
        )
        self.assertEqual(
            c_noban.post('/api/urls', json={'long_url': 'https://example.com', 'custom_slug': 'health'}).status_code,
            400,
        )

        # Disabling custom slugs hides input and rejects API requests
        app_off = create_app('testing', {
            'DATABASE_URI': f'sqlite:///{self.tmpdir.name}/off.db',
            'CUSTOM_SLUG_ENABLED': False,
        })
        c_off = app_off.test_client()
        self.assertNotIn(b'id="custom_slug"', c_off.get('/').data)
        self.assertEqual(
            c_off.post('/api/urls', json={'long_url': 'https://example.com', 'custom_slug': 'my-event'}).status_code,
            400,
        )

    def test_bilingual_fr_en_and_safe_lang_switch(self):
        # Accept-Language auto-detection
        fr_home = self.client.get('/', headers={'Accept-Language': 'fr-FR,fr;q=0.9'})
        self.assertIn(b'lang="fr"', fr_home.data)
        self.assertIn('Options avancées'.encode('utf-8'), fr_home.data)

        en_home = self.client.get('/', headers={'Accept-Language': 'en-US,en;q=0.9'})
        self.assertIn(b'lang="en"', en_home.data)
        self.assertIn(b'Advanced options', en_home.data)

        # Explicit /lang/fr sets HttpOnly SameSite=Lax cookie and ignores external Referer (no Open Redirect)
        sw = self.client.get('/lang/fr', headers={'Referer': 'https://evil.tld/phish'})
        self.assertEqual(sw.status_code, 302)
        self.assertEqual(sw.headers['Location'], '/')
        set_cookie = sw.headers.get('Set-Cookie', '')
        self.assertIn('lang=fr', set_cookie)
        self.assertIn('SameSite=Lax', set_cookie)

        # Cookie overrides Accept-Language
        after_cookie = self.client.get('/', headers={'Accept-Language': 'en-US,en;q=0.9'})
        self.assertIn(b'lang="fr"', after_cookie.data)

        # Invalid language rejected
        self.assertEqual(self.client.get('/lang/de').status_code, 404)

    def test_smart_batched_sqlite_maintenance_scheduler(self):
        past = format_utc_db(utc_now() - datetime.timedelta(hours=2))
        future = format_utc_db(utc_now() + datetime.timedelta(hours=2))
        with self.app.app_context():
            db = get_db()
            for i in range(12):
                db.execute(
                    'INSERT INTO urls (short_code, long_url, expiration_date) VALUES (?, ?, ?)',
                    (f'expired{i:02d}', f'https://example.com/old/{i}', past),
                )
            for i in range(2):
                db.execute(
                    'INSERT INTO urls (short_code, long_url, expiration_date) VALUES (?, ?, ?)',
                    (f'active{i:02d}', f'https://example.com/live/{i}', future),
                )
            db.commit()

        mgr = DatabaseMaintenanceManager(
            db_uri=f'sqlite:///{self.db_path}',
            enabled=True,
            interval_minutes=30,
            batch_size=5,
            optimize_threshold=10,
        )
        res = mgr.run_once(force_optimize=False)
        self.assertEqual(res['deleted'], 12)
        # 12 >= optimize_threshold (10), so WAL truncate + PRAGMA optimize ran automatically
        self.assertTrue(res['optimized'])
        st = mgr.get_status()
        self.assertEqual(st['total_deleted'], 12)
        self.assertIsNotNone(st['last_run'])
        self.assertIsNotNone(st['last_optimized'])

        # Active links remain intact
        self.assertEqual(self.client.get('/active00').status_code, 302)
        self.assertEqual(self.client.get('/active01').status_code, 302)
        self.assertEqual(self.client.get('/expired00').status_code, 404)

        # Start and stop background thread cleanly
        mgr.start()
        mgr.stop()

    def test_external_banned_word_lists_staging_fallback_and_integration(self):
        # 1. Word list parser normalizes accents, phrases, comments, and JSON
        self.assertEqual(
            parse_word_list('# comment\nbâtard\nenculé\nab\nson of a gun\n'),
            {'batard', 'encule', 'sonofagun'},
        )
        self.assertEqual(parse_word_list('["méchant", "vilain"]'), {'mechant', 'vilain'})
        self.assertEqual(
            source_display_name(
                'https://raw.githubusercontent.com/LDNOOBW/List-of-Dirty-Naughty-Obscene-and-Otherwise-Bad-Words/master/fr'
            ),
            'LDNOOBW Banned Words (FR)',
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            # 2. Staging validation + fallback works identically for banned_words feeds
            cache_dir = os.path.join(tmpdir, 'cache')
            remote = 'https://raw.githubusercontent.com/LDNOOBW/List-of-Dirty-Naughty-Obscene-and-Otherwise-Bad-Words/master/fr'
            mgr = ExternalListManager(
                banned_word_sources=[remote],
                cache_dir=cache_dir,
                auto_update=False,
            )
            with patch.object(mgr, '_fetch_remote', return_value='bâtard\ninsulte\n'):
                counts = mgr.refresh(force=True)
            self.assertEqual(counts['banned_words'], 2)
            self.assertIn('batard', mgr.get_domains('banned_words'))

            # Bad HTML update falls back cleanly to previous valid local copy
            with patch.object(mgr, '_fetch_remote', return_value='<html>502 error</html>'):
                counts = mgr.refresh(force=True)
            self.assertEqual(counts['banned_words'], 2)
            self.assertEqual(mgr.get_status()['lists'][0]['status'], 'fallback')

            # 3. Flask integration: annexed local word list blocks custom slugs & shows in /api/lists
            local_words = os.path.join(tmpdir, 'custom_bad_words.txt')
            with open(local_words, 'w', encoding='utf-8') as f:
                f.write('bâtard\nmotinterdit\n')

            app = create_app(
                'testing',
                config_overrides={
                    'DATABASE_URI': f'sqlite:///{tmpdir}/bw.db',
                    'CUSTOM_SLUG_BANNED_WORD_LISTS': [local_words],
                },
            )
            client = app.test_client()
            self.assertEqual(
                client.post('/api/urls', json={'long_url': 'https://example.com', 'custom_slug': 'mon-batard'}).status_code,
                400,
            )
            self.assertEqual(
                client.post('/api/urls', json={'long_url': 'https://example.com', 'custom_slug': 'mon-lien-ok'}).status_code,
                201,
            )

            api_lists = client.get('/api/lists').get_json()
            bw_items = [item for item in api_lists['lists'] if item['category'] == 'banned_words']
            self.assertEqual(len(bw_items), 1)
            self.assertEqual(bw_items[0]['domain_count'], 2)
            self.assertEqual(bw_items[0]['status'], 'ok')

            # 4. Default LDNOOBW EN+FR included only when USE_DEFAULT_LISTS and BANNED_WORDS_ENABLED are True
            app_defaults = create_app(
                'testing',
                config_overrides={
                    'DATABASE_URI': f'sqlite:///{tmpdir}/def.db',
                    'ABUSE_USE_DEFAULT_LISTS': True,
                    'ABUSE_LISTS_AUTO_UPDATE': False,
                },
            )
            self.assertEqual(len(app_defaults.extensions['abuse_lists'].sources['banned_words']), 2)

            app_disabled = create_app(
                'testing',
                config_overrides={
                    'DATABASE_URI': f'sqlite:///{tmpdir}/dis.db',
                    'ABUSE_USE_DEFAULT_LISTS': True,
                    'CUSTOM_SLUG_BANNED_WORDS_ENABLED': False,
                    'ABUSE_LISTS_AUTO_UPDATE': False,
                },
            )
            self.assertEqual(len(app_disabled.extensions['abuse_lists'].sources['banned_words']), 0)

    def test_password_protection_and_stats_masking(self):
        res = self.client.post('/api/urls', json={
            'long_url': 'https://example.com/private-doc',
            'password': 'mySecret!42',
            'duration': '1h',
        })
        self.assertEqual(res.status_code, 201)
        payload = res.get_json()
        self.assertTrue(payload['password_protected'])
        code = payload['short_code']

        # Public stats API & HTML MUST NOT leak destination URL
        stats_api = self.client.get(f'/api/urls/{code}').get_json()
        self.assertTrue(stats_api['password_protected'])
        self.assertIsNone(stats_api['long_url'])

        stats_html = self.client.get(f'/stats/{code}')
        self.assertEqual(stats_html.status_code, 200)
        self.assertNotIn(b'private-doc', stats_html.data)
        self.assertIn(b'id="share-short-url"', stats_html.data)

        # HEAD returns 200 without Location header
        head = self.client.head(f'/{code}')
        self.assertEqual(head.status_code, 200)
        self.assertNotIn('Location', head.headers)

        # GET serves password prompt without leaking destination and allows http(s) form redirect in CSP
        prompt = self.client.get(f'/{code}')
        self.assertEqual(prompt.status_code, 200)
        self.assertNotIn(b'private-doc', prompt.data)
        self.assertIn(b'unlock-password', prompt.data)
        self.assertIn("form-action 'self' https: http:", prompt.headers.get('Content-Security-Policy', ''))

        # Wrong password returns 403, keeps redirect-compatible CSP, and does not count clicks
        wrong = self.client.post(f'/{code}', data={'password': 'wrong'})
        self.assertEqual(wrong.status_code, 403)
        self.assertIn("form-action 'self' https: http:", wrong.headers.get('Content-Security-Policy', ''))
        self.assertEqual(self.client.get(f'/api/urls/{code}').get_json()['clicks'], 0)

        # Correct password unlocks and redirects 302
        ok = self.client.post(f'/{code}', data={'password': 'mySecret!42'})
        self.assertEqual(ok.status_code, 302)
        self.assertEqual(ok.headers['Location'], 'https://example.com/private-doc')
        self.assertEqual(self.client.get(f'/api/urls/{code}').get_json()['clicks'], 1)

        # Password over 128 chars rejected
        too_long = self.client.post('/api/urls', json={
            'long_url': 'https://example.com/x',
            'password': 'a' * 200,
        })
        self.assertEqual(too_long.status_code, 400)

    def test_burn_after_read_with_bot_and_password_safety(self):
        # 1. Plain burn-after-read link
        res = self.client.post('/api/urls', json={
            'long_url': 'https://example.com/burn-secret',
            'burn_after_read': True,
            'duration': '30d',
        })
        self.assertEqual(res.status_code, 201)
        payload = res.get_json()
        self.assertTrue(payload['burn_after_read'])
        self.assertEqual(payload['uses_limit'], 1)
        code = payload['short_code']

        # HEAD & preview bots do NOT burn the link
        self.assertEqual(self.client.head(f'/{code}').status_code, 302)
        self.assertEqual(
            self.client.get(f'/{code}', headers={'User-Agent': 'Slackbot-LinkExpanding 1.0'}).status_code,
            200,
        )

        # Real visit redirects AND deletes the row from DB immediately
        visit = self.client.get(f'/{code}', headers={'User-Agent': 'Mozilla/5.0 Chrome/130'})
        self.assertEqual(visit.status_code, 302)
        self.assertEqual(visit.headers['Location'], 'https://example.com/burn-secret')
        self.assertEqual(self.client.get(f'/{code}').status_code, 404)
        self.assertEqual(self.client.get(f'/api/urls/{code}').status_code, 404)

        # 2. Password + burn-after-read: wrong password does NOT burn; right password burns
        res2 = self.client.post('/api/urls', json={
            'long_url': 'https://example.com/pw-burn',
            'password': 'open',
            'burn_after_read': True,
        })
        code2 = res2.get_json()['short_code']
        self.assertEqual(self.client.post(f'/{code2}', data={'password': 'nope'}).status_code, 403)
        ok2 = self.client.post(f'/{code2}', data={'password': 'open'})
        self.assertEqual(ok2.status_code, 302)
        self.assertEqual(self.client.get(f'/{code2}').status_code, 404)

    def test_creator_revocation_token(self):
        res = self.client.post('/api/urls', json={'long_url': 'https://example.com/revokable'})
        self.assertEqual(res.status_code, 201)
        data = res.get_json()
        code = data['short_code']
        token = data['delete_token']
        self.assertTrue(token)

        # Missing or wrong token returns 403 and preserves link
        self.assertEqual(self.client.delete(f'/api/urls/{code}').status_code, 403)
        self.assertEqual(
            self.client.delete(f'/api/urls/{code}', headers={'X-Delete-Token': 'wrong-token'}).status_code,
            403,
        )
        self.assertEqual(self.client.get(f'/{code}').status_code, 302)

        # Valid token deletes immediately
        revoked = self.client.delete(f'/api/urls/{code}', headers={'X-Delete-Token': token})
        self.assertEqual(revoked.status_code, 200)
        self.assertTrue(revoked.get_json()['deleted'])
        self.assertEqual(self.client.get(f'/{code}').status_code, 404)

    def test_strip_tracking_params_and_extended_durations_ui(self):
        dirty = 'https://example.com/watch?v=abc123&utm_source=x&utm_campaign=launch&fbclid=123&si=zzz#t=42'
        self.assertEqual(strip_tracking_params(dirty), 'https://example.com/watch?v=abc123#t=42')

        res = self.client.post('/api/urls', json={
            'long_url': dirty,
            'strip_tracking': True,
            'duration': '1h',
        })
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.get_json()['long_url'], 'https://example.com/watch?v=abc123#t=42')

        # Home page includes Paste button, keyboard legend, extended durations (1h, 30d), password, burn, strip_tracking
        home = self.client.get('/').data
        for expected in (
            b'paste-url-btn',
            b'kbd-paste-mod',
            b'value="1h"',
            b'value="30d"',
            b'id="password"',
            b'id="burn_after_read"',
            b'id="strip_tracking"',
        ):
            self.assertIn(expected, home)

    def test_bugfix_regressions_inapp_ua_memory_db_lang_redirect_punycode_and_405(self):
        # 1. In-app mobile/desktop browsers must NOT be treated as preview bots
        for real_browser_ua in (
            'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Pinterest/iOS',
            'Mozilla/5.0 (Linux; Android 14) Snapchat/12.80.0',
            'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Line/14.1.0',
            'Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Teams/2.0',
        ):
            self.assertFalse(is_preview_bot(real_browser_ua), msg=f'False positive bot UA: {real_browser_ua}')
        self.assertTrue(is_preview_bot('Pinterestbot/1.0'))
        self.assertTrue(is_preview_bot('Snap URL Preview Service; bot; snapchat; https://developers.snap.com/robots'))

        # 2. /lang/<lang> rejects backslash open-redirect Referer
        sw = self.client.get('/lang/fr', headers={'Referer': 'http://localhost/\\evil.com'})
        self.assertEqual(sw.status_code, 302)
        self.assertEqual(sw.headers['Location'], '/')

        # 3. Default TestingConfig (sqlite:///:memory:) persists across requests per app
        mem_app = create_app('testing')
        mem_client = mem_app.test_client()
        created = mem_client.post('/api/urls', json={'long_url': 'https://example.com/in-mem'})
        self.assertEqual(created.status_code, 201)
        code = created.get_json()['short_code']
        self.assertEqual(mem_client.get(f'/{code}').status_code, 302)

        # 4. Punycode benign Latin IDN submitted directly does not trigger excessive_hyphens
        from app.abuse import evaluate_url_abuse
        verdict = evaluate_url_abuse('https://xn--mnchen-3ya.de/info', self.app.config)
        self.assertNotIn('excessive_hyphens', verdict.reasons)
        self.assertEqual(verdict.action, 'allow')

        # 5. HTML 405 renders '405' instead of '400'
        res_405 = mem_client.post(f'/{code}', headers={'Accept': 'text/html'})
        self.assertEqual(res_405.status_code, 405)
        self.assertIn(b'>405<', res_405.data)

        # 6. 302 redirects emit Referrer-Policy: no-referrer
        redir = mem_client.get(f'/{code}')
        self.assertEqual(redir.status_code, 302)
        self.assertEqual(redir.headers.get('Referrer-Policy'), 'no-referrer')

        # 7. Cross-origin CSRF POST on password-protected burn link is blocked without burning
        pw_res = mem_client.post('/api/urls', json={
            'long_url': 'https://example.com/csrf-protected',
            'password': 'secret',
            'burn_after_read': True,
        })
        pw_code = pw_res.get_json()['short_code']
        csrf_attempt = mem_client.post(
            f'/{pw_code}',
            data={'password': 'secret'},
            headers={'Origin': 'https://evil.attacker.tld'},
        )
        self.assertEqual(csrf_attempt.status_code, 403)
        # Oversized password rejected cleanly without burning
        oversized = mem_client.post(f'/{pw_code}', data={'password': 'x' * 300})
        self.assertEqual(oversized.status_code, 403)
        # Legitimate same-origin unlock still succeeds and burns the link
        legit = mem_client.post(
            f'/{pw_code}',
            data={'password': 'secret'},
            headers={'Origin': 'http://localhost'},
        )
        self.assertEqual(legit.status_code, 302)
        self.assertEqual(legit.headers.get('Referrer-Policy'), 'no-referrer')
        self.assertEqual(mem_client.get(f'/{pw_code}').status_code, 404)


if __name__ == '__main__':
    unittest.main()
