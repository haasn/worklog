import json
import unittest
from contextlib import redirect_stderr
from http.client import HTTPConnection
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import Mock, patch

from worklog.gui.server import GuiServer


class GuiServerTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        static = root / 'static'
        static.mkdir()
        (static / 'index.html').write_bytes(b'<h1>Worklog</h1>')
        (static / 'app.js').write_bytes(b'export {};')
        (root / 'private.json').write_bytes(b'{"private": true}')
        (static / 'external.json').symlink_to(root / 'private.json')
        self.enterContext(patch('worklog.gui.server._STATIC', static))
        self.dispatch = Mock(return_value={'ok': True})
        self.server = self.enterContext(GuiServer(dispatch=self.dispatch))
        thread = Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, headers=None):
        connection = HTTPConnection(*self.server.server_address, timeout=5)
        try:
            connection.request(method, path, body, headers or {})
            response = connection.getresponse()
            return response.status, response.headers, response.read()
        finally:
            connection.close()

    def test_bundled_assets_only(self):
        self.assertEqual(self.server.server_address[0], '127.0.0.1')
        status, headers, body = self.request('GET', '/')
        self.assertEqual((status, body), (200, b'<h1>Worklog</h1>'))
        self.assertIn("style-src 'self' 'unsafe-inline'", headers['Content-Security-Policy'])
        status, headers, body = self.request('GET', '/app.js?version=1')
        self.assertEqual((status, headers['Content-Type'], body),
                         (200, 'text/javascript; charset=utf-8', b'export {};'))
        self.assertEqual(self.request('HEAD', '/app.js')[2], b'')
        for path in ('/missing', '/%2e%2e/private.json', '/external.json'):
            with self.subTest(path=path):
                self.assertEqual(self.request('GET', path)[0], 404)
        self.dispatch.assert_not_called()

    def test_api_dispatch_and_value_errors(self):
        status, headers, body = self.request('GET', '/api/report?task=blue+sky&empty=')
        self.assertEqual((status, headers['Content-Type'], json.loads(body)),
                         (200, 'application/json', {'ok': True}))
        self.dispatch.assert_called_once_with('GET', '/api/report', {'task': 'blue sky', 'empty': ''}, {})
        self.dispatch.reset_mock()
        headers = {'Origin': self.server.url, 'Content-Type': 'application/json; charset=utf-8'}
        self.assertEqual(self.request('POST', '/api/review', '{"task":"blue"}', headers)[0], 200)
        self.dispatch.assert_called_once_with('POST', '/api/review', {}, {'task': 'blue'})
        self.dispatch.side_effect = ValueError('unknown task')
        status, _, body = self.request('GET', '/api/report')
        self.assertEqual((status, json.loads(body)), (400, {'error': 'unknown task'}))
        self.dispatch.side_effect = TypeError('private')
        with redirect_stderr(StringIO()):
            status, _, body = self.request('GET', '/api/report')
        self.assertEqual(status, 500)
        self.assertNotIn(b'private', body)

    def test_rejects_foreign_requests_and_non_object_mutations(self):
        good = {'Origin': self.server.url, 'Content-Type': 'application/json'}
        for method, headers, body, status in (
                ('GET', {'Host': 'example.invalid'}, None, 403),
                ('GET', {'Origin': 'http://example.invalid'}, None, 403),
                ('POST', {'Content-Type': 'application/json'}, '{}', 403),
                ('POST', dict(good, Origin='http://example.invalid'), '{}', 403),
                ('POST', {'Origin': self.server.url, 'Content-Type': 'text/plain'}, '{}', 400),
                ('POST', good, '[]', 400),
                ('POST', good, '{', 400)):
            with self.subTest(method=method, headers=headers, body=body):
                result, response_headers, error = self.request(method, '/api/review', body, headers)
                self.assertEqual(result, status)
                self.assertIsInstance(json.loads(error)['error'], str)
                self.assertNotIn('Access-Control-Allow-Origin', response_headers)
        self.dispatch.assert_not_called()
