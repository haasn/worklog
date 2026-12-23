import json
import traceback
import webbrowser
from collections.abc import Callable
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from mimetypes import guess_type
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qsl, unquote

_STATIC = Path(__file__).with_name('static').resolve()
_CONTENT_TYPES = {
    '.html': 'text/html; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.js': 'text/javascript; charset=utf-8',
}
_MAX_BODY = 1024 * 1024
Dispatch = Callable[[str, str, dict[str, str], dict], dict]


class GuiServer(ThreadingHTTPServer):
    def __init__(self, port: int = 0, dispatch: Dispatch | None = None):
        super().__init__(('127.0.0.1', port), _Handler)
        self.host = f'{self.server_address[0]}:{self.server_address[1]}'
        self.url = f'http://{self.host}'
        self._dispatch = dispatch

    def dispatch(self, method, path, query, body):
        if self._dispatch is None:
            from .api import dispatch

            self._dispatch = dispatch
        return self._dispatch(method, path, query, body)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Request targets can contain private report selectors.
        pass

    def _respond(self, status, content_type, payload):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        # The dashboard cancels requests which are no longer needed.
        with suppress(ConnectionError):
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(payload)

    def _json(self, status, record):
        self._respond(status, 'application/json', json.dumps(record, allow_nan=False).encode())

    def _read_json(self):
        if (len(self.headers.get_all('Content-Type', [])) != 1
                or self.headers.get_content_type() != 'application/json'):
            raise ValueError('expected application/json')
        lengths = self.headers.get_all('Content-Length', [])
        if len(lengths) != 1 or 'Transfer-Encoding' in self.headers or not lengths[0].isdecimal():
            raise ValueError('expected one Content-Length for the JSON body')
        length = int(lengths[0])
        if not 0 < length <= _MAX_BODY:
            raise ValueError('invalid JSON body size')
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise ValueError('incomplete JSON body')
        try:
            body = json.loads(raw.decode(), parse_constant=_reject_constant)
        except (UnicodeError, json.JSONDecodeError, RecursionError):
            raise ValueError('expected a JSON object') from None
        if not isinstance(body, dict):
            raise ValueError('expected a JSON object')
        return body

    def _handle_request(self):
        safe = self.command in ('GET', 'HEAD')
        origins = self.headers.get_all('Origin', [])
        if (self.headers.get_all('Host') != [self.server.host]
                or (origins or not safe) and origins != [self.server.url]):
            self._json(403, {'error': 'expected a local Host and same-origin request'})
            return
        path, _, query = self.path.partition('?')
        if path.startswith('/api/'):
            try:
                body = {} if safe else self._read_json()
                record = self.server.dispatch(self.command, path, dict(parse_qsl(query, keep_blank_values=True)), body)
            except ValueError as exc:
                self._json(400, {'error': str(exc)})
            except Exception:
                traceback.print_exc()
                self._json(500, {'error': 'internal error; see the output of the server'})
            else:
                self._json(200, record)
            return
        if safe:
            asset = _read_asset('/index.html' if path == '/' else path)
            if asset is not None:
                self._respond(200, *asset)
                return
        self._json(404, {'error': 'not found'})

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = _handle_request


def _read_asset(path):
    name = unquote(path).removeprefix('/')
    if ('\\' in name or '\0' in name
            or any(not part or part.startswith('.') for part in name.split('/'))):
        return None
    try:
        asset = (_STATIC / name).resolve()
        if asset.is_relative_to(_STATIC) and asset.is_file():
            mime = _CONTENT_TYPES.get(asset.suffix) or guess_type(asset.name)[0]
            return mime or 'application/octet-stream', asset.read_bytes()
    except (OSError, RuntimeError):
        return None
    return None


def _reject_constant(value):
    raise ValueError(f'{value} is not valid JSON')


def launch(port: int = 0, *, open_browser: bool = True):
    try:
        with GuiServer(port) as server:
            print(server.url, flush=True)
            if open_browser:
                # Some browser controllers wait for the browser to exit.
                Thread(target=webbrowser.open, args=(server.url,), daemon=True).start()
            server.serve_forever()
    except KeyboardInterrupt:
        pass
