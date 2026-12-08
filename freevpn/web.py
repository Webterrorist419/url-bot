"""Bounded local HTTP adapter, served behind the installation's HTTPS proxy."""
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from pathlib import Path
import re
import threading
import time
from urllib.parse import urlsplit

from .errors import VPNError
from .messages import messages
from .panels import safe_url

LOG = logging.getLogger('url_bot.web')
STATIC = Path(__file__).with_name('static')
ASSETS = {'/': ('index.html', 'text/html'), '/app.js': ('app.js', 'text/javascript'),
          '/app.css': ('app.css', 'text/css'), '/open-client': ('open-client.html', 'text/html'),
          '/open-client.js': ('open-client.js', 'text/javascript')}


class WebServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, service):
        self.service = service
        self.slots = threading.BoundedSemaphore(24)
        self.rate = defaultdict(deque)
        self.rate_lock = threading.Lock()
        super().__init__(address, Handler)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            request.close()
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def check_rate(self, key, limit):
        with self.rate_lock:
            now = time.time()
            if len(self.rate) > 2000:
                self.rate = defaultdict(deque, {key: values for key, values in self.rate.items() if values and values[-1] > now - 60})
            values = self.rate[key]
            while values and values[0] < now - 60:
                values.popleft()
            if len(values) >= limit:
                raise VPNError('rate_limited', 429)
            values.append(now)


class Handler(BaseHTTPRequestHandler):
    server_version = 'URLBot'

    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def log_message(self, format, *args):
        pass  # URLs, initData and access tokens never enter the HTTP access log.

    def respond(self, status, value, content_type='application/json'):
        raw = json.dumps(value, ensure_ascii=False).encode() if content_type == 'application/json' else value
        self.send_response(status)
        self.send_header('Content-Type', content_type + '; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self' https://telegram.org; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; object-src 'none'")
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(raw)
        self.close_connection = True

    def body(self):
        raw_length = self.headers.get('Content-Length', '')
        if not raw_length.isascii() or not raw_length.isdecimal() or int(raw_length) > 65536:
            raise VPNError('invalid_request', 413)
        if self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
            raise VPNError('invalid_request', 415)
        try:
            data = json.loads(self.rfile.read(int(raw_length)))
        except (ValueError, UnicodeError):
            raise VPNError('invalid_request') from None
        if not isinstance(data, dict):
            raise VPNError('invalid_request')
        return data

    def do_GET(self):
        self.handle_app('GET')

    def do_POST(self):
        self.handle_app('POST')

    def handle_app(self, method):
        try:
            service = self.server.service
            path = urlsplit(self.path).path
            if method == 'GET' and path in ASSETS:
                name, kind = ASSETS[path]
                self.respond(200, (STATIC / name).read_bytes(), kind)
                return
            if method == 'GET' and path == '/health':
                self.respond(200, {'ready': True})
                return
            if method == 'GET' and path.startswith('/api/messages/'):
                self.respond(200, messages(path.rsplit('/', 1)[1]))
                return
            body = None
            if method == 'POST':
                origin = service.store.settings().get('vpn_public_url', '')
                if not origin or self.headers.get('Origin') != origin:
                    raise VPNError('access_denied', 403)
                self.server.check_rate(('write', self.client_address[0]), 3600)
                body = self.body()
            if method == 'POST' and path == '/api/auth':
                self.server.check_rate(('auth', self.client_address[0]), 600)
                if set(body) != {'init_data'}:
                    raise VPNError('invalid_request')
                self.respond(200, {'token': service.login(body['init_data'])})
                return
            auth = self.headers.get('Authorization', '')
            profile = service.store.session(auth[7:] if auth.startswith('Bearer ') else '')
            uid = profile['id']
            self.server.check_rate(('account', uid), 180)
            if method == 'GET' and path == '/api/me':
                result = service.bootstrap(profile)
            elif method == 'POST' and path == '/api/language' and set(body) == {'lang'}:
                service.store.language(uid, body['lang'])
                result = {'ok': True}
            elif method == 'POST' and path == '/api/subscription/issue' and not set(body) - {'server_id'}:
                result = service.issue(uid, body.get('server_id'))
            elif method == 'POST' and path == '/api/subscription/refresh' and not body:
                result = service.refresh(uid)
            elif method == 'GET' and path == '/api/subscription/access':
                result = {'url': service.subscription_url(uid)}
            elif method == 'POST' and path == '/api/subscription/rename' and set(body) == {'name'}:
                service.require_access(uid)
                service.store.rename(uid, body['name'])
                result = service.summary(uid)
            elif method == 'GET' and path == '/api/subscription/devices':
                result = {'items': service.devices(uid)}
            elif method == 'POST' and path == '/api/subscription/devices/remove' and set(body) == {'id'}:
                result = {'items': service.devices(uid, delete=body['id'])}
            elif method == 'GET' and path == '/api/admin':
                result = service.admin(uid)
            elif method == 'POST' and path == '/api/admin/limits':
                service.limits(uid, body)
                result = {'ok': True}
            elif method == 'POST' and path == '/api/admin/panels':
                result = {'id': service.save_panel(uid, body)}
            elif re.fullmatch(r'/api/admin/panels/[1-9][0-9]*(?:/inbounds)?', path):
                parts = path.split('/')
                sid = int(parts[4])
                if len(parts) == 6 and method == 'GET':
                    result = service.inbounds(uid, sid)
                elif len(parts) == 6 and method == 'POST' and set(body) == {'ids', 'revision'}:
                    result = service.inbounds(uid, sid, body['ids'], body['revision'])
                elif len(parts) == 5 and method == 'POST':
                    result = {'id': service.save_panel(uid, body, sid)}
                else:
                    raise VPNError('invalid_request', 404)
            elif method == 'POST' and path == '/api/admin/web' and set(body) == {'url'}:
                service.require_admin(uid)
                service.public_url(uid, body['url'])
                result = {'ok': True}
            else:
                raise VPNError('invalid_request', 404)
            self.respond(200, result)
        except VPNError as error:
            self.respond(error.status, {'error': error.code})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except Exception:
            LOG.error('Mini App request failed')
            self.respond(500, {'error': 'internal_error'})


def start_server(service, port=18935):
    server = WebServer(('127.0.0.1', port), service)
    thread = threading.Thread(target=server.serve_forever, name='url-bot-miniapp', daemon=True)
    thread.start()
    return server
