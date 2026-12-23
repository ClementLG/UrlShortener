import json
import os
import unittest
import urllib.error
import urllib.request


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirectHandler)


def _request(url: str, method: str = 'GET', payload: dict | None = None):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _OPENER.open(req, timeout=5) as resp:
            return resp.status, dict(resp.headers), resp.read().decode('utf-8')
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), err.read().decode('utf-8')


@unittest.skipUnless(os.environ.get('TEST_BASE_URL'), 'Set TEST_BASE_URL to run live container smoke tests')
class LiveContainerSmokeTests(unittest.TestCase):
    def setUp(self):
        self.base_url = os.environ['TEST_BASE_URL'].rstrip('/')

    def test_health_and_static_endpoints(self):
        status, _, body = _request(f'{self.base_url}/health')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {'status': 'ok'})

        for path in ('/', '/apidocs/', '/openapi.json', '/robots.txt'):
            status, _, _ = _request(f'{self.base_url}{path}')
            self.assertEqual(status, 200, msg=f'Unexpected status for {path}')

    def test_end_to_end_shorten_redirect_and_stats(self):
        status, _, body = _request(
            f'{self.base_url}/api/urls',
            method='POST',
            payload={
                'long_url': 'https://example.com/docker-smoke-test',
                'duration': '24h',
                'uses_limit': 1,
            },
        )
        self.assertEqual(status, 201)
        data = json.loads(body)
        code = data['short_code']

        # First redirect succeeds (302 without following external URL)
        status, headers, _ = _request(f'{self.base_url}/{code}')
        self.assertEqual(status, 302)
        self.assertEqual(headers.get('Location'), 'https://example.com/docker-smoke-test')

        # Second redirect hits usage limit
        status, _, _ = _request(f'{self.base_url}/{code}')
        self.assertEqual(status, 404)

        # Stats API reflects click count and depleted state
        status, _, body = _request(f'{self.base_url}/api/urls/{code}')
        self.assertEqual(status, 200)
        stats = json.loads(body)
        self.assertEqual(stats['clicks'], 1)
        self.assertEqual(stats['remaining_uses'], 0)
        self.assertFalse(stats['active'])


if __name__ == '__main__':
    unittest.main()
