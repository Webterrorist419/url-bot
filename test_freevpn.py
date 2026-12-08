"""Free issuance, retries, quotas, Telegram ownership and Mini App HTTP checks."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import hmac
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import quote, unquote, urlencode
from urllib.request import Request, urlopen

from bot import Database, TelegramBot
from freevpn.auth import validate_init_data
from freevpn.errors import VPNError
from freevpn.messages import LANGUAGES, messages
from freevpn.panels import Panel, safe_url
from freevpn.service import FreeVPN
from freevpn.store import Store
from freevpn.web import start_server

TOKEN = '123456789:LOCAL_TEST_TOKEN_NOT_REAL'


def signed(uid=2, now=None, **extra):
    data = {'auth_date': str(int(time.time()) if now is None else now),
            'user': json.dumps({'id': uid, 'first_name': 'Test <User>', 'language_code': 'ru'}, ensure_ascii=False), **extra}
    secret = hmac.new(b'WebAppData', TOKEN.encode(), hashlib.sha256).digest()
    data['hash'] = hmac.new(secret, '\n'.join(f'{key}={value}' for key, value in sorted(data.items())).encode(), hashlib.sha256).hexdigest()
    return urlencode(data)


class AuthTests(unittest.TestCase):
    def test_signed_telegram_identity_and_signature_field(self):
        self.assertEqual(validate_init_data(signed(), TOKEN)['id'], 2)
        self.assertEqual(validate_init_data(signed(signature='signed-by-telegram'), TOKEN)['id'], 2)

    def test_tampering_expiry_future_duplicate_and_invalid_ids_are_rejected(self):
        for value in (signed().replace('Test', 'Fake'), signed(now=int(time.time()) - 90000),
                      signed(now=int(time.time()) + 600), signed() + '&auth_date=1',
                      signed(uid=True), signed(uid=-1), signed(uid=2**53), 'hash=x'):
            with self.subTest(value=value[:30]), self.assertRaises(VPNError):
                validate_init_data(value, TOKEN)
        with self.assertRaises(VPNError):
            validate_init_data(signed(), 'other-token')

    def test_url_secrets_and_unsafe_schemes_are_rejected(self):
        for value in ('javascript:alert(1)', 'https://user:pass@panel.example/x', 'https://panel.example/x?secret=1', 'https://panel.example/\nx', 'https://panel.example:bad'):
            with self.subTest(value=value), self.assertRaises(VPNError):
                safe_url(value)
        self.assertEqual(safe_url('https://panel.example/secret/'), 'https://panel.example/secret')
        with self.assertRaises(VPNError):
            safe_url('http://panel.example', origin=True)


class Remote:
    def __init__(self):
        self.records, self.calls = {}, []
        self.rows = [dict(id=1, protocol='vless', port=443, remark='One', tag='generated',
                         streamSettings=json.dumps({'security': 'reality', 'network': 'tcp'})),
                     dict(id=2, protocol='trojan', port=8443, remark='Two', tag='generated-two'),
                     dict(id=3, protocol='hysteria', port=2053, remark='Three')]
        self.fail_after_add = False
        self.offline = False
        self.version = 'v3.7.0'
        self.normalize_password = False
        self.ignore_limits = False

    def panel(self, server):
        remote = self
        class FakePanel(Panel):
            def __init__(self, value):
                self.server = value
            def request(self, method, path, body=None, *, missing=False):
                remote.calls.append((self.server.get('id'), method, path, deepcopy(body)))
                if remote.offline:
                    raise VPNError('panel_unavailable', 503)
                if path == '/panel/api/inbounds/list':
                    return deepcopy(remote.rows)
                if path == '/panel/api/setting/all':
                    return {'subEnable': True, 'subURI': 'https://sub.example/sub/'}
                if path == '/panel/api/server/getPanelUpdateInfo':
                    return {'currentVersion': remote.version}
                if '/clients/get/' in path:
                    record = deepcopy(remote.records.get(unquote(path.rsplit('/', 1)[1])))
                    if record:
                        client = record['client']
                        record['usedTraffic'] = client.pop('up', 0) + client.pop('down', 0)
                    return record
                if path == '/panel/api/clients/add':
                    email = body['client']['email']
                    if email in remote.records:
                        raise AssertionError('duplicate client creation')
                    assert isinstance(body['client']['id'], str) and type(body['client']['tgId']) is int
                    assert 'uuid' not in body['client']
                    client = dict(body['client'], id=len(remote.records) + 1, uuid=body['client']['id'], up=0, down=0)
                    if remote.normalize_password:
                        client['password'] = 'panel-normalized-secret'
                    if remote.ignore_limits:
                        client['totalGB'] = 0
                    remote.records[email] = {'client': client, 'inboundIds': list(body['inboundIds'])}
                    if remote.fail_after_add:
                        remote.fail_after_add = False
                        raise VPNError('panel_unavailable', 503)
                    return None
                if path.endswith(('/attach', '/detach')):
                    email = unquote(path.split('/')[-2])
                    ids = set(remote.records[email]['inboundIds'])
                    ids = ids | set(body['inboundIds']) if path.endswith('/attach') else ids - set(body['inboundIds'])
                    remote.records[email]['inboundIds'] = sorted(ids)
                    return None
                if '/clients/update/' in path:
                    assert isinstance(body['id'], str) and type(body['tgId']) is int
                    assert 'uuid' not in body and '_used_traffic' not in body
                    client = remote.records[body['email']]['client']
                    client.update({key: deepcopy(value) for key, value in body.items()
                                   if key != 'id' and not (remote.ignore_limits and key == 'totalGB')})
                    client['uuid'] = body['id']
                    return None
                if '/clients/hwids/' in path:
                    if remote.version == 'v3.3.0':
                        raise VPNError('devices_unavailable', 409)
                    return [{'id': 8, 'deviceModel': 'Test device', 'deviceOs': 'Android'}]
                raise AssertionError((method, path))
        return FakePanel(server)


class FreeVPNTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'bot.sqlite3'
        self.db = Database(self.path)
        self.addCleanup(self.db.close)
        for uid in range(1, 8):
            self.db.set_language(uid, 'ru')
        self.api = Mock()
        self.api.call.return_value = {'status': 'member'}
        self.service = FreeVPN(self.path, self.api, 1, TOKEN)
        self.addCleanup(self.service.close)
        self.remote = Remote()
        adapter = patch('freevpn.service.Panel', side_effect=self.remote.panel)
        adapter.start()
        self.addCleanup(adapter.stop)
        self.sid = self.service.save_panel(1, {'name': 'Free Germany', 'url': 'https://panel.example/secret', 'api_token': 'test-panel-token'})
        self.service.inbounds(1, self.sid, [1, 3], self.service.store.server(self.sid)['revision'])

    def test_personal_issue_is_free_idempotent_and_uses_selected_ids(self):
        first = self.service.issue(2, self.sid)
        second = self.service.issue(2, self.sid)
        self.assertEqual(first['id'], second['id'])
        self.assertTrue(first['free'])
        self.assertTrue(first['can_connect'])
        self.assertEqual(len(self.remote.records), 1)
        record = next(iter(self.remote.records.values()))
        self.assertEqual(record['inboundIds'], [1, 3])
        self.assertTrue(record['client']['uuid'])
        self.assertTrue(record['client']['password'])
        self.assertTrue(record['client']['auth'])
        self.assertEqual(record['client']['totalGB'], 10 * 1024**3)
        self.assertEqual(record['client']['limitIp'], 2)
        self.assertEqual(self.service.subscription_url(2).split('/')[-1], record['client']['subId'])

    def test_concurrent_requests_create_one_account(self):
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(lambda _: self.service.issue(2, self.sid), range(12)))
        self.assertEqual(len({result['id'] for result in results}), 1)
        self.assertEqual(sum(call[2] == '/panel/api/clients/add' for call in self.remote.calls), 1)

    def test_panel_normalized_protocol_secret_is_preserved(self):
        self.remote.normalize_password = True
        self.service.issue(2, self.sid)
        record = next(iter(self.remote.records.values()))['client']
        self.assertEqual(record['password'], 'panel-normalized-secret')
        self.service.inbounds(1, self.sid, [2], self.service.store.server(self.sid)['revision'])
        self.service.refresh(2)
        self.assertEqual(record['password'], 'panel-normalized-secret')

    def test_silently_ignored_panel_limit_is_not_reported_as_ready(self):
        self.remote.ignore_limits = True
        result = self.service.issue(2, self.sid)
        self.assertEqual(result['state'], 'pending')
        self.assertFalse(result['can_connect'])

    def test_reused_panel_email_cannot_expose_or_delete_another_clients_devices(self):
        self.service.issue(2, self.sid)
        record = next(iter(self.remote.records.values()))['client']
        record['subId'] = 'another-subscription'
        self.remote.calls.clear()
        for operation in (lambda: self.service.devices(2), lambda: self.service.devices(2, delete=8)):
            with self.assertRaises(VPNError) as error:
                operation()
            self.assertEqual(error.exception.code, 'identity_changed')
        self.assertFalse(any('/hwids/' in call[2] for call in self.remote.calls))

    def test_unknown_add_response_is_recovered_without_new_identity(self):
        self.remote.fail_after_add = True
        first = self.service.issue(2, self.sid)
        identity = deepcopy(next(iter(self.remote.records.values()))['client'])
        self.assertEqual(first['state'], 'pending')
        second = self.service.issue(2, self.sid)
        self.assertEqual(second['id'], first['id'])
        self.assertEqual(second['state'], 'active')
        record = next(iter(self.remote.records.values()))['client']
        for key in ('uuid', 'password', 'auth', 'email', 'subId', 'expiryTime'):
            self.assertEqual(record[key], identity[key])
        self.assertEqual(sum(call[2] == '/panel/api/clients/add' for call in self.remote.calls), 1)

    def test_free_renewal_only_after_expiry_and_no_repeated_traffic_reset(self):
        original = self.service.issue(2, self.sid)
        record = next(iter(self.remote.records.values()))['client']
        record['down'] = 15 * 1024**3
        self.assertEqual(self.service.refresh(2)['state'], 'traffic')
        early = self.service.issue(2, self.sid)
        self.assertEqual(early['expires_at'], original['expires_at'])
        self.assertEqual(record['totalGB'], 10 * 1024**3)
        with self.service.store.connect() as conn:
            conn.execute('UPDATE vpn_grants SET expires_at=? WHERE user_id=2', (int(time.time()) - 1,))
        renewed = self.service.issue(2)
        self.assertEqual(renewed['id'], original['id'])
        self.assertEqual(renewed['traffic_used'], 0)
        self.assertEqual(record['totalGB'], 25 * 1024**3)
        self.assertFalse(any('resetTraffic' in call[2] for call in self.remote.calls))
        self.service.issue(2)
        self.assertEqual(record['totalGB'], 25 * 1024**3)

    def test_new_limits_apply_on_renewal_and_unlimited_is_supported(self):
        first = self.service.issue(2, self.sid)
        self.service.limits(1, dict(days=0, traffic_gb=0, devices=0, device_mode='ip'))
        self.assertEqual(self.service.issue(2)['expires_at'], first['expires_at'])
        unlimited = self.service.issue(3, self.sid)
        self.assertEqual((unlimited['expires_at'], unlimited['traffic_limit'], unlimited['device_limit']), (0, 0, 0))

    def test_inbound_changes_detach_old_without_touching_other_servers_or_terms(self):
        original = self.service.issue(2, self.sid)
        other_sid = self.service.save_panel(1, {'name': 'Other', 'url': 'https://other.example/panel', 'api_token': 'other-token'})
        self.service.inbounds(1, other_sid, [3], self.service.store.server(other_sid)['revision'])
        self.service.issue(3, other_sid)
        other = self.service.store.grant(3)
        self.remote.rows.append(dict(id=9, protocol='vless', port=9000, remark='New inbound'))
        self.service.inbounds(1, self.sid, [2], self.service.store.server(self.sid)['revision'])
        self.service.refresh(2)
        own = self.service.store.grant(2)
        self.assertEqual(self.remote.records[own['email']]['inboundIds'], [2])
        self.assertEqual(self.remote.records[other['email']]['inboundIds'], [3])
        self.assertEqual(self.service.summary(2)['expires_at'], original['expires_at'])
        self.service.inbounds(1, self.sid, [], self.service.store.server(self.sid)['revision'])
        self.service.refresh(2)
        self.assertEqual(self.remote.records[own['email']]['inboundIds'], [])
        self.assertEqual(self.service.summary(2)['state'], 'paused')
        with self.assertRaises(VPNError):
            self.service.subscription_url(2)

    def test_membership_gate_covers_issue_access_devices_and_profile(self):
        self.service.issue(2, self.sid)
        self.db.put('subscription_enabled', '1')
        self.db.put('subscription_chat', '@required_chat')
        self.api.call.return_value = {'status': 'left'}
        for operation in (lambda: self.service.issue(2, self.sid), lambda: self.service.subscription_url(2), lambda: self.service.devices(2)):
            with self.assertRaises(VPNError):
                operation()
        result = self.service.bootstrap({'id': 2})
        self.assertFalse(result['access'])
        self.assertIsNone(result['subscription'])
        self.assertEqual(result['servers'], [])

    def test_non_admin_cannot_read_tokens_change_panels_or_limits(self):
        for operation in (lambda: self.service.admin(2), lambda: self.service.inbounds(2, self.sid),
                          lambda: self.service.limits(2, {}), lambda: self.service.public_url(2, 'https://evil.example')):
            with self.assertRaises(VPNError):
                operation()
        self.assertNotIn('api_token', json.dumps(self.service.admin(1)))
        self.assertNotIn('panel.example', json.dumps(self.service.bootstrap({'id': 2})))

    def test_stale_selection_invalid_ids_and_panel_moves_are_rejected(self):
        revision = self.service.store.server(self.sid)['revision']
        self.service.inbounds(1, self.sid, [2], revision)
        for ids, version in (([1], revision), ([999], revision + 1), ([True], revision + 1)):
            with self.assertRaises(VPNError):
                self.service.inbounds(1, self.sid, ids, version)
        with self.assertRaises(VPNError):
            self.service.save_panel(1, {'url': 'https://evil.example'}, self.sid)
        self.assertEqual(self.service.store.server(self.sid)['inbound_ids'], [2])

    def test_hwid_limits_require_supported_panel(self):
        self.service.limits(1, dict(days=30, traffic_gb=10, devices=2, device_mode='hwid'))
        self.remote.version = 'v3.3.0'
        result = self.service.issue(2, self.sid)
        self.assertEqual(result['state'], 'pending')
        self.assertEqual(self.remote.records, {})
        self.remote.version = 'v3.7.0'
        self.assertEqual(self.service.issue(2)['state'], 'active')
        self.assertEqual(next(iter(self.remote.records.values()))['client']['limitHwid'], 2)

    def test_worker_recovers_pending_and_reconciles_panel_prefix_changes(self):
        self.remote.fail_after_add = True
        self.service.issue(2, self.sid)
        with self.service.store.connect() as conn:
            conn.execute('UPDATE vpn_grants SET next_retry=0 WHERE user_id=2')
        self.service.start_worker()
        deadline = time.monotonic() + 4
        while self.service.summary(2)['state'] != 'active' and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertEqual(self.service.summary(2)['state'], 'active')
        self.service.close()
        self.remote.rows[0]['remark'] = '--! hidden'
        with self.service.store.connect() as conn:
            conn.execute('UPDATE vpn_grants SET last_reconciled=0 WHERE user_id=2')
        self.assertEqual(self.service.store.due(), 2)
        self.service.refresh(2)
        grant = self.service.store.grant(2)
        self.assertEqual(self.remote.records[grant['email']]['inboundIds'], [3])

    def test_rotated_bot_token_invalidates_old_sessions(self):
        token = self.service.store.login({'id': 2})
        rotated = FreeVPN(self.path, self.api, 1, '123456789:ROTATED_TEST_TOKEN')
        self.addCleanup(rotated.close)
        with self.assertRaises(VPNError):
            rotated.store.session(token)

    def test_existing_settings_users_and_broadcast_queue_are_preserved(self):
        self.db.put('button1_url', 'https://existing.example')
        with self.db.connection:
            self.db.connection.execute("INSERT INTO broadcasts(id,payload,status,lang) VALUES(99,'{}','running','ru')")
            self.db.connection.execute("INSERT INTO broadcast_recipients VALUES(99,2,'sending')")
        Store(self.path)
        self.assertEqual(self.db.get('button1_url'), 'https://existing.example')
        self.assertEqual(self.db.connection.execute('SELECT status FROM broadcast_recipients WHERE job_id=99').fetchone()[0], 'sending')
        self.assertEqual(self.db.language(2), 'ru')

    def test_telegram_free_flow_and_admin_wizard_use_the_shared_service(self):
        bot = TelegramBot(self.api, self.db, 1, self.service)
        bot.on_callback({'id': 'q', 'from': {'id': 2}, 'message': {'chat': {'id': 2, 'type': 'private'}}, 'data': f'vpn_issue_{self.sid}'})
        self.assertEqual(self.service.summary(2)['state'], 'active')
        self.db.set_state(1, 'vpn:limit:days')
        bot.on_message({'from': {'id': 1}, 'chat': {'id': 1, 'type': 'private'}, 'text': '45'})
        self.assertEqual(self.service.settings_public()['days'], '45')
        self.db.set_state(1, 'vpn:web')
        bot.on_message({'from': {'id': 1}, 'chat': {'id': 1, 'type': 'private'}, 'text': 'https://app.example'})
        self.assertEqual(self.service.settings_public()['public_url'], 'https://app.example')
        self.assertTrue(any('web_app' in button for row in bot.main_keyboard('ru')['inline_keyboard'] for button in row))

    def test_all_languages_cover_same_bot_and_miniapp_keys(self):
        keys = set(messages('ru'))
        for lang in LANGUAGES:
            self.assertEqual(set(messages(lang)), keys)
            self.assertTrue(all(isinstance(value, str) and value for value in messages(lang).values()))

    def test_http_authentication_origin_ownership_and_admin_boundaries(self):
        server = start_server(self.service, 0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = 'http://127.0.0.1:' + str(server.server_port)
        self.service.store.put({'vpn_public_url': base})  # Isolated fixture only; public configuration requires HTTPS.
        def request(path, body=None, token='', origin=base):
            headers = {'Origin': origin}
            if token:
                headers['Authorization'] = 'Bearer ' + token
            if body is not None:
                headers['Content-Type'] = 'application/json'
            req = Request(base + path, data=json.dumps(body).encode() if body is not None else None, headers=headers)
            try:
                with urlopen(req, timeout=5) as response:
                    return json.load(response)
            except HTTPError as error:
                error.close()
                raise
        token = request('/api/auth', {'init_data': signed()})['token']
        self.assertEqual(request('/api/me', token=token)['profile']['id'], 2)
        result = request('/api/subscription/issue', {'server_id': self.sid}, token)
        self.assertTrue(result['free'])
        stranger = request('/api/auth', {'init_data': signed(3)})['token']
        for path, body, who in (('/api/subscription/access', None, stranger), ('/api/admin', None, token),
                                ('/api/subscription/issue', {'server_id': self.sid, 'user_id': 2}, stranger)):
            with self.subTest(path=path), self.assertRaises(HTTPError):
                request(path, body, who)
        with self.assertRaises(HTTPError) as denied:
            request('/api/auth', {'init_data': signed()}, origin='https://evil.example')
        self.assertEqual(denied.exception.code, 403)
        self.assertEqual(request('/api/subscription/access', token=token)['url'], self.service.subscription_url(2))
        with self.assertRaises(HTTPError):
            request('/api/me', token='forged-session-token-1234567890')


if __name__ == '__main__':
    unittest.main()
