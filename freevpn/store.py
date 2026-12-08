"""Thread-local SQLite connections; old link/broadcast tables remain intact."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import secrets
import sqlite3
import time
import uuid

from .errors import VPNError

DEFAULTS = {'vpn_days': '30', 'vpn_traffic_gb': '10', 'vpn_devices': '2',
            'vpn_device_mode': 'ip', 'vpn_public_url': '', 'vpn_support_url': '', 'vpn_title': 'Free VPN'}


class Store:
    def __init__(self, path):
        self.path = str(Path(path).resolve())
        with self.connect() as conn:
            conn.executescript('''
                CREATE TABLE IF NOT EXISTS vpn_servers (
                    id INTEGER PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL,
                    api_token TEXT NOT NULL, sub_base TEXT NOT NULL DEFAULT '',
                    inbound_ids TEXT NOT NULL DEFAULT '[]', active INTEGER NOT NULL DEFAULT 1,
                    revision INTEGER NOT NULL DEFAULT 1);
                CREATE TABLE IF NOT EXISTS vpn_grants (
                    user_id INTEGER PRIMARY KEY REFERENCES users(telegram_id),
                    id TEXT NOT NULL UNIQUE, server_id INTEGER NOT NULL REFERENCES vpn_servers(id),
                    name TEXT NOT NULL, email TEXT NOT NULL UNIQUE, sub_id TEXT NOT NULL UNIQUE,
                    credentials TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                    generation INTEGER NOT NULL DEFAULT 1, expires_at INTEGER NOT NULL,
                    traffic_limit INTEGER NOT NULL, device_limit INTEGER NOT NULL,
                    device_mode TEXT NOT NULL DEFAULT 'ip', traffic_used INTEGER NOT NULL DEFAULT 0,
                    traffic_baseline INTEGER NOT NULL DEFAULT 0,
                    sub_url TEXT NOT NULL DEFAULT '', needs_sync INTEGER NOT NULL DEFAULT 1,
                    reset_traffic INTEGER NOT NULL DEFAULT 0, last_sync REAL NOT NULL DEFAULT 0,
                    last_reconciled REAL NOT NULL DEFAULT 0,
                    next_retry REAL NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '', created_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS vpn_sessions (
                    token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(telegram_id),
                    profile TEXT NOT NULL, expires_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS vpn_grants_retry ON vpn_grants(needs_sync,next_retry);
            ''')
            conn.executemany('INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)', DEFAULTS.items())
            if not conn.execute("SELECT 1 FROM settings WHERE key='vpn_ui_version'").fetchone():
                from .messages import text
                neutral = {'ru': 'Добро пожаловать! Выберите нужную ссылку.', 'en': 'Welcome! Choose a link.',
                           'zh': '欢迎！请选择链接。', 'fa': 'خوش آمدید! یک پیوند را انتخاب کنید.'}
                for lang, old in neutral.items():
                    conn.execute('UPDATE settings SET value=? WHERE key=? AND value=?',
                                 (text(lang, 'title') + '\n\n' + text(lang, 'tagline'), 'description_' + lang, old))
                conn.execute("INSERT INTO settings(key,value) VALUES('vpn_ui_version','1')")

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys=ON')
        conn.execute('PRAGMA busy_timeout=15000')
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def settings(self):
        with self.connect() as conn:
            return {row['key']: row['value'] for row in conn.execute('SELECT key,value FROM settings')}

    def put(self, values):
        with self.connect() as conn:
            conn.executemany('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                             [(key, str(value)) for key, value in values.items()])

    def login(self, profile):
        uid, token = profile['id'], secrets.token_urlsafe(32)
        lang = str(profile.get('language_code', 'ru')).lower().split('-')[0]
        lang = lang if lang in ('ru', 'en', 'zh', 'fa') else 'en'
        with self.connect() as conn:
            conn.execute('INSERT INTO users(telegram_id,lang,counted) VALUES(?,?,1) ON CONFLICT(telegram_id) DO UPDATE SET counted=1', (uid, lang))
            conn.execute('DELETE FROM vpn_sessions WHERE expires_at < ?', (time.time(),))
            conn.execute('INSERT INTO vpn_sessions VALUES(?,?,?,?)',
                         (hashlib.sha256(token.encode()).hexdigest(), uid, json.dumps(profile), time.time() + 86400))
        return token

    def session(self, token):
        if not isinstance(token, str) or not 20 <= len(token) <= 128:
            raise VPNError('authentication_required', 401)
        with self.connect() as conn:
            row = conn.execute('SELECT profile FROM vpn_sessions WHERE token_hash=? AND expires_at>?',
                               (hashlib.sha256(token.encode()).hexdigest(), time.time())).fetchone()
        if row is None:
            raise VPNError('authentication_required', 401)
        return json.loads(row['profile'])

    def language(self, uid, value=None):
        with self.connect() as conn:
            if value is not None:
                if value not in ('ru', 'en', 'zh', 'fa'):
                    raise VPNError('invalid_request')
                conn.execute('UPDATE users SET lang=? WHERE telegram_id=?', (value, uid))
            row = conn.execute('SELECT lang FROM users WHERE telegram_id=?', (uid,)).fetchone()
            return row['lang'] if row and row['lang'] in ('ru', 'en', 'zh', 'fa') else 'ru'

    def servers(self, admin=False):
        with self.connect() as conn:
            rows = conn.execute('SELECT * FROM vpn_servers ORDER BY id').fetchall()
        result = []
        for row in rows:
            data = dict(row)
            data['inbound_ids'] = json.loads(data['inbound_ids'])
            data['configured'] = bool(data['inbound_ids'])
            if not admin:
                if not data['active'] or not data['configured']:
                    continue
                data = {key: data[key] for key in ('id', 'name', 'configured')}
            else:
                data['token_set'] = bool(data.pop('api_token'))
            result.append(data)
        return result

    def server(self, sid):
        with self.connect() as conn:
            row = conn.execute('SELECT * FROM vpn_servers WHERE id=?', (sid,)).fetchone()
        if row is None:
            raise VPNError('server_unavailable', 404)
        result = dict(row)
        result['inbound_ids'] = json.loads(result['inbound_ids'])
        return result

    def save_server(self, data, sid=None):
        with self.connect() as conn:
            if sid is None:
                return conn.execute('INSERT INTO vpn_servers(name,url,api_token,sub_base,active) VALUES(?,?,?,?,?)',
                                    (data['name'], data['url'], data['api_token'], data.get('sub_base', ''), int(data.get('active', True)))).lastrowid
            # Existing grants identify a physical panel. Moving them silently would
            # create access on a second panel, so only names/tokens/base URL are edited.
            conn.execute('UPDATE vpn_servers SET name=?,api_token=?,sub_base=?,active=?,revision=revision+1 WHERE id=?',
                         (data['name'], data['api_token'], data.get('sub_base', ''), int(data.get('active', True)), sid))
            conn.execute('UPDATE vpn_grants SET needs_sync=1,next_retry=0 WHERE server_id=?', (sid,))
        return sid

    def select_inbounds(self, sid, ids, revision):
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            changed = conn.execute('UPDATE vpn_servers SET inbound_ids=?,revision=revision+1 WHERE id=? AND revision=?',
                                   (json.dumps(sorted(set(ids))), sid, revision)).rowcount
            if not changed:
                raise VPNError('settings_changed', 409)
            conn.execute('UPDATE vpn_grants SET needs_sync=1,next_retry=0 WHERE server_id=?', (sid,))

    def grant(self, uid):
        with self.connect() as conn:
            row = conn.execute('SELECT g.*,s.name AS server_name FROM vpn_grants g JOIN vpn_servers s ON s.id=g.server_id WHERE user_id=?', (uid,)).fetchone()
        return dict(row) if row else None

    def reserve(self, uid, sid):
        now = int(time.time())
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            old = conn.execute('SELECT * FROM vpn_grants WHERE user_id=?', (uid,)).fetchone()
            if old and (old['status'] == 'pending' or not old['expires_at'] or old['expires_at'] > now):
                return dict(old)
            if old:
                sid = old['server_id']
            server = conn.execute('SELECT * FROM vpn_servers WHERE id=?', (sid,)).fetchone()
            if not server or not server['active'] or not json.loads(server['inbound_ids']):
                raise VPNError('server_unavailable', 409)
            settings = {row['key']: row['value'] for row in conn.execute("SELECT key,value FROM settings WHERE key LIKE 'vpn_%'")}
            days, traffic, devices = int(settings['vpn_days']), int(settings['vpn_traffic_gb']), int(settings['vpn_devices'])
            expires = now + days * 86400 if days else 0
            if old:
                conn.execute("UPDATE vpn_grants SET status='pending',generation=generation+1,expires_at=?,traffic_limit=?,device_limit=?,device_mode=?,needs_sync=1,reset_traffic=1,next_retry=0,attempts=0 WHERE user_id=?",
                             (expires, traffic * 1024**3, devices, settings['vpn_device_mode'], uid))
            else:
                identity = uuid.uuid4().hex
                credentials = json.dumps({'uuid': str(uuid.uuid4()), 'password': secrets.token_urlsafe(24), 'auth': secrets.token_urlsafe(24)})
                conn.execute('''INSERT INTO vpn_grants(user_id,id,server_id,name,email,sub_id,credentials,expires_at,
                    traffic_limit,device_limit,device_mode,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (uid, identity, sid, server['name'], f'urlbot_{uid}_{identity[:8]}', secrets.token_hex(16), credentials,
                     expires, traffic * 1024**3, devices, settings['vpn_device_mode'], now))
            return dict(conn.execute('SELECT * FROM vpn_grants WHERE user_id=?', (uid,)).fetchone())

    def complete(self, grant, url, used, revision):
        with self.connect() as conn:
            conn.execute("""UPDATE vpn_grants SET status='ready',sub_url=?,traffic_used=?,last_sync=?,attempts=0,
                last_error='',reset_traffic=0,last_reconciled=?,needs_sync=CASE WHEN (SELECT revision FROM vpn_servers WHERE id=server_id)=? THEN 0 ELSE 1 END
                WHERE user_id=? AND generation=?""", (url, used, time.time(), time.time(), revision, grant['user_id'], grant['generation']))

    def set_baseline(self, grant, used):
        with self.connect() as conn:
            conn.execute('UPDATE vpn_grants SET traffic_baseline=?,reset_traffic=0 WHERE user_id=? AND generation=? AND reset_traffic=1',
                         (used, grant['user_id'], grant['generation']))

    def defer(self, uid, code):
        with self.connect() as conn:
            conn.execute('UPDATE vpn_grants SET last_error=?,attempts=attempts+1,next_retry=?+MIN(300,5*(1<<MIN(attempts,6))) WHERE user_id=?',
                         (code, time.time(), uid))

    def rename(self, uid, name):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
            raise VPNError('invalid_request')
        with self.connect() as conn:
            conn.execute('UPDATE vpn_grants SET name=? WHERE user_id=?', (name.strip(), uid))

    def due(self):
        with self.connect() as conn:
            row = conn.execute("SELECT user_id FROM vpn_grants WHERE (needs_sync=1 OR status='ready' AND last_reconciled<?) AND next_retry<=? ORDER BY needs_sync DESC,last_reconciled,user_id LIMIT 1", (time.time() - 300, time.time())).fetchone()
        return row['user_id'] if row else None
