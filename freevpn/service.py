"""One free subscription per account, shared by Telegram and the Mini App."""
import logging
import hashlib
import threading
import time

from .auth import validate_init_data
from .errors import VPNError
from .panels import Panel, safe_url, traffic_used
from .store import Store

LOG = logging.getLogger('url_bot.vpn')


class FreeVPN:
    def __init__(self, path, api, admin_id, token):
        self.store, self.api, self.admin_id, self.token = Store(path), api, admin_id, token
        fingerprint = hashlib.sha256(token.encode()).hexdigest()
        if self.store.settings().get('vpn_auth_fingerprint') != fingerprint:
            with self.store.connect() as conn:
                conn.execute('DELETE FROM vpn_sessions')
            self.store.put({'vpn_auth_fingerprint': fingerprint})
        self._locks, self._panel_locks, self._lock = {}, {}, threading.Lock()
        self.wake, self.stop_event = threading.Event(), threading.Event()
        self.worker = None

    def lock(self, uid):
        with self._lock:
            return self._locks.setdefault(uid, threading.Lock())

    def panel_lock(self, sid):
        with self._lock:
            return self._panel_locks.setdefault(sid, threading.RLock())

    def login(self, raw):
        return self.store.login(validate_init_data(raw, self.token))

    def require_admin(self, uid):
        if uid != self.admin_id:
            raise VPNError('access_denied', 403)

    def access_allowed(self, uid):
        settings = self.store.settings()
        if uid == self.admin_id or settings.get('subscription_enabled') != '1':
            return True
        try:
            member = self.api.call('getChatMember', chat_id=settings['subscription_chat'], user_id=uid)
            return (isinstance(member, dict) and (member.get('status') in ('member', 'administrator', 'creator')
                    or member.get('status') == 'restricted' and member.get('is_member') is True))
        except Exception:
            LOG.warning('Membership verification unavailable')
            return False

    def require_access(self, uid):
        if not self.access_allowed(uid):
            raise VPNError('membership_required', 403)

    def settings_public(self):
        settings = self.store.settings()
        return {key.removeprefix('vpn_'): settings[key] for key in (
            'vpn_days', 'vpn_traffic_gb', 'vpn_devices', 'vpn_device_mode', 'vpn_title', 'vpn_support_url', 'vpn_public_url')}

    def summary(self, uid):
        grant = self.store.grant(uid)
        if not grant:
            return None
        expired = bool(grant['expires_at'] and grant['expires_at'] <= time.time())
        exhausted = bool(grant['traffic_limit'] and grant['traffic_used'] >= grant['traffic_limit'])
        server = self.store.server(grant['server_id'])
        state = ('pending' if grant['status'] == 'pending' or grant['needs_sync'] else 'expired' if expired
                 else 'paused' if not server['inbound_ids'] else 'traffic' if exhausted else 'active')
        return {key: grant[key] for key in ('id', 'name', 'server_id', 'server_name', 'expires_at', 'traffic_limit',
                                            'traffic_used', 'device_limit', 'device_mode', 'created_at', 'last_sync')} | {
            'state': state, 'free': True, 'can_renew': expired and grant['status'] != 'pending',
            'can_connect': state == 'active' and bool(grant['sub_url']), 'sync_pending': bool(grant['needs_sync'])}

    def bootstrap(self, profile):
        uid = profile['id']
        allowed = self.access_allowed(uid)
        result = {'profile': profile, 'lang': self.store.language(uid), 'admin': uid == self.admin_id,
                  'settings': self.settings_public(), 'access': allowed,
                  'join_url': self.store.settings().get('subscription_url') if not allowed else None,
                  'subscription': self.summary(uid) if allowed else None,
                  'servers': self.store.servers() if allowed else []}
        return result

    def sync(self, uid):
        grant = self.store.grant(uid)
        if not grant:
            raise VPNError('subscription_not_found', 404)
        with self.panel_lock(grant['server_id']):
            self._sync_locked(uid)

    def _sync_locked(self, uid):
        grant = self.store.grant(uid)
        server = self.store.server(grant['server_id'])
        panel = Panel(server)
        if grant['reset_traffic']:
            record = panel.record(grant['email'])
            if record and record[0].get('subId') != grant['sub_id']:
                raise VPNError('identity_changed', 409)
            baseline = traffic_used(record[0]) if record else 0
            self.store.set_baseline(grant, baseline)
            grant = self.store.grant(uid)
        url, used = panel.ensure(grant)
        self.store.complete(grant, url, used, server['revision'])

    def issue(self, uid, sid=None):
        self.require_access(uid)
        if sid is not None and (type(sid) is not int or sid <= 0):
            raise VPNError('invalid_request')
        with self.lock(uid):
            grant = self.store.reserve(uid, sid)
            if grant['status'] == 'pending' or grant['needs_sync']:
                try:
                    self.sync(uid)
                except VPNError as error:
                    self.store.defer(uid, error.code)
                    self.wake.set()
                    # Preserve the reservation for retries after an unknown panel response.
            return self.summary(uid)

    def refresh(self, uid):
        self.require_access(uid)
        with self.lock(uid):
            grant = self.store.grant(uid)
            if not grant:
                return None
            try:
                if grant['needs_sync'] or grant['last_reconciled'] < time.time() - 300:
                    self.sync(uid)
                else:
                    panel = Panel(self.store.server(grant['server_id']))
                    record = panel.record(grant['email'])
                    if not record or record[0].get('subId') != grant['sub_id']:
                        raise VPNError('identity_changed', 409)
                    used = max(0, traffic_used(record[0]) - grant['traffic_baseline'])
                    with self.store.connect() as conn:
                        conn.execute('UPDATE vpn_grants SET traffic_used=?,last_sync=? WHERE user_id=?', (used, time.time(), uid))
            except VPNError:
                raise
            return self.summary(uid)

    def subscription_url(self, uid):
        self.require_access(uid)
        summary = self.summary(uid)
        if not summary or not summary['can_connect']:
            raise VPNError('subscription_unavailable', 409)
        return self.store.grant(uid)['sub_url']

    def devices(self, uid, delete=None):
        self.require_access(uid)
        grant = self.store.grant(uid)
        if not grant or grant['status'] != 'ready':
            raise VPNError('subscription_not_found', 404)
        panel = Panel(self.store.server(grant['server_id']))
        record = panel.record(grant['email'])
        if not record or record[0].get('subId') != grant['sub_id']:
            raise VPNError('identity_changed', 409)
        if delete is not None:
            panel.delete_device(grant['email'], delete)
        return panel.devices(grant['email'])

    def limits(self, uid, data):
        self.require_admin(uid)
        if set(data) != {'days', 'traffic_gb', 'devices', 'device_mode'}:
            raise VPNError('invalid_request')
        for key, maximum in (('days', 3650), ('traffic_gb', 100000), ('devices', 1000)):
            if type(data[key]) is not int or not 0 <= data[key] <= maximum:
                raise VPNError('invalid_request')
        if data['device_mode'] not in ('ip', 'hwid'):
            raise VPNError('invalid_request')
        self.store.put({'vpn_' + key: value for key, value in data.items()})

    def save_panel(self, uid, data, sid=None):
        self.require_admin(uid)
        if not isinstance(data, dict) or set(data) - {'name', 'url', 'api_token', 'sub_base', 'active'}:
            raise VPNError('invalid_request')
        previous = self.store.server(sid) if sid is not None else None
        candidate = dict(previous or {}, **data)
        if 'active' in data and type(data['active']) is not bool:
            raise VPNError('invalid_request')
        if previous and not data.get('api_token'):
            candidate['api_token'] = previous['api_token']
        if not isinstance(candidate.get('name'), str) or not 1 <= len(candidate['name'].strip()) <= 80:
            raise VPNError('invalid_request')
        candidate['url'] = safe_url(candidate.get('url'))
        if previous and candidate['url'] != previous['url']:
            raise VPNError('panel_move_forbidden', 409)
        if not isinstance(candidate.get('api_token'), str) or not 8 <= len(candidate['api_token']) <= 2048 or any(char.isspace() for char in candidate['api_token']):
            raise VPNError('invalid_request')
        if candidate.get('sub_base'):
            candidate['sub_base'] = safe_url(candidate['sub_base'])
        panel = Panel(candidate)
        panel.inbounds()
        panel.subscription_base()
        saved = self.store.save_server(candidate, sid)
        self.wake.set()
        return saved

    def public_url(self, uid, value):
        self.require_admin(uid)
        url = safe_url(value, origin=True)
        self.store.put({'vpn_public_url': url})
        try:
            self.api.call('setChatMenuButton', menu_button={'type': 'web_app', 'text': 'VPN', 'web_app': {'url': url}})
        except Exception:
            LOG.warning('Telegram menu button was not updated; inline Mini App links remain available')
        return url

    def inbounds(self, uid, sid, ids=None, revision=None):
        self.require_admin(uid)
        server = self.store.server(sid)
        rows = Panel(server).inbounds()
        if ids is not None:
            if not isinstance(ids, list) or len(ids) > 1000 or any(type(value) is not int or value <= 0 for value in ids):
                raise VPNError('invalid_request')
            allowed = {row['id'] for row in rows if not row['ignored']}
            if set(ids) - allowed:
                raise VPNError('inbounds_changed', 409)
            if type(revision) is not int:
                raise VPNError('invalid_request')
            with self.panel_lock(sid):
                self.store.select_inbounds(sid, ids, revision)
            self.wake.set()
            server = self.store.server(sid)
        return {'items': [{key: value for key, value in row.items() if key != 'raw'} for row in rows],
                'selected': server['inbound_ids'], 'revision': server['revision']}

    def admin(self, uid):
        self.require_admin(uid)
        with self.store.connect() as conn:
            stats = dict(conn.execute("SELECT COUNT(*) AS issued,COALESCE(SUM(expires_at=0 OR expires_at>?),0) AS active,COALESCE(SUM(needs_sync),0) AS pending FROM vpn_grants", (time.time(),)).fetchone())
        return {'settings': self.settings_public(), 'servers': self.store.servers(admin=True), 'stats': stats}

    def start_worker(self):
        def run():
            while not self.stop_event.is_set():
                uid = self.store.due()
                if uid is not None and self.lock(uid).acquire(blocking=False):
                    try:
                        self.sync(uid)
                    except VPNError as error:
                        self.store.defer(uid, error.code)
                    except Exception:
                        LOG.error('Subscription synchronization failed')
                        self.store.defer(uid, 'panel_unavailable')
                    finally:
                        self.lock(uid).release()
                self.wake.wait(2)
                self.wake.clear()
        self.worker = threading.Thread(target=run, name='free-vpn-sync', daemon=True)
        self.worker.start()

    def close(self):
        self.stop_event.set()
        self.wake.set()
        if self.worker:
            self.worker.join(timeout=15)
