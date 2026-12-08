"""3x-ui 3.3+ unified Clients API with durable caller-owned credentials."""
import json
import re
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener
from http.client import HTTPException

from .errors import VPNError


def safe_url(value, *, origin=False):
    if not isinstance(value, str) or not value or len(value) > 8192 or '\\' in value or any(ord(char) <= 32 for char in value):
        raise VPNError('invalid_url')
    try:
        parts = urlsplit(value)
        if (parts.scheme not in ('http', 'https') or not parts.hostname or parts.username is not None
                or parts.password is not None or parts.fragment or parts.query or parts.port == 0
                or origin and (parts.scheme != 'https' or parts.path not in ('', '/'))):
            raise ValueError()
    except ValueError:
        raise VPNError('invalid_url') from None
    return value.rstrip('/')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise VPNError('panel_unavailable', 503)


def traffic_used(client):
    try:
        value = client.get('_used_traffic')
        if value is not None:
            return max(0, int(value))
        traffic = client.get('traffic') or client
        return max(0, int(traffic.get('up') or 0) + int(traffic.get('down') or 0))
    except (TypeError, ValueError, OverflowError):
        raise VPNError('panel_unavailable', 503) from None


class Panel:
    def __init__(self, server):
        self.server = server
        self.base = safe_url(server['url'])
        self.opener = build_opener(NoRedirect(), HTTPSHandler(context=ssl.create_default_context()))

    def request(self, method, path, body=None, *, missing=False):
        data = json.dumps(body).encode() if body is not None else (b'{}' if method == 'POST' else None)
        request = Request(self.base + path, data=data, method=method, headers={
            'Authorization': 'Bearer ' + self.server['api_token'], 'Content-Type': 'application/json', 'User-Agent': 'URLBot/2.0.0'})
        try:
            with self.opener.open(request, timeout=12) as response:
                raw = response.read(4 * 1024 * 1024 + 1)
            if len(raw) > 4 * 1024 * 1024:
                raise ValueError()
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError()
            if payload.get('success') is False:
                if missing and any(word in str(payload.get('msg', '')).lower() for word in ('not found', 'does not exist', 'no client')):
                    return None
                raise VPNError('panel_rejected', 503)
            return payload.get('obj')
        except HTTPError as error:
            if missing and error.code == 404:
                return None
            raise VPNError('devices_unavailable' if error.code == 404 and '/hwids/' in path else 'panel_unavailable', 503) from None
        except (URLError, OSError, ValueError, TimeoutError, HTTPException):
            raise VPNError('panel_unavailable', 503) from None

    def inbounds(self):
        rows = self.request('GET', '/panel/api/inbounds/list')
        if not isinstance(rows, list):
            raise VPNError('panel_unavailable', 503)
        nodes = {}
        if any(isinstance(row, dict) and row.get('nodeId') for row in rows):
            try:
                nodes = {int(row['id']): row.get('enable', True) for row in self.request('GET', '/panel/api/nodes/list') or []}
            except VPNError:
                raise VPNError('panel_unavailable', 503) from None
        result = []
        for row in rows:
            if not isinstance(row, dict) or type(row.get('id')) is not int or row['id'] <= 0:
                continue
            result.append({'id': row['id'], 'remark': str(row.get('remark') or ''), 'port': row.get('port'),
                           'protocol': str(row.get('protocol') or ''), 'node_id': row.get('nodeId'),
                           'enabled': bool(row.get('enable', True)) and nodes.get(row.get('nodeId'), True) is not False,
                           'ignored': str(row.get('remark') or '').lstrip().startswith('--!'), 'raw': row})
        return result

    def subscription_base(self):
        if self.server.get('sub_base'):
            return safe_url(self.server['sub_base']) + '/'
        settings = self.request('POST', '/panel/api/setting/all')
        if not isinstance(settings, dict) or not settings.get('subEnable'):
            raise VPNError('subscription_disabled', 503)
        if settings.get('subURI'):
            return safe_url(settings['subURI']) + '/'
        host = str(settings.get('subDomain') or urlsplit(self.base).hostname)
        if ':' in host and not host.startswith('['):
            host = '[' + host + ']'
        tls = bool(settings.get('subCertFile') and settings.get('subKeyFile'))
        port = int(settings.get('subPort') or (443 if tls else 80))
        return safe_url(f"{'https' if tls else 'http'}://{host}:{port}/" + str(settings.get('subPath') or '').strip('/')) + '/'

    def record(self, email):
        value = self.request('GET', '/panel/api/clients/get/' + quote(email, safe=''), missing=True)
        if value is None:
            return None
        if not isinstance(value, dict):
            raise VPNError('panel_unavailable', 503)
        client = value.get('client', value)
        ids = value.get('inboundIds', client.get('inboundIds', []) if isinstance(client, dict) else [])
        if not isinstance(client, dict) or not isinstance(ids, list):
            raise VPNError('panel_unavailable', 503)
        client = dict(client)
        if value.get('usedTraffic') is not None:
            client['_used_traffic'] = value['usedTraffic']
        elif not any(key in (client.get('traffic') or client) for key in ('up', 'down')):
            traffic = self.request('GET', '/panel/api/clients/traffic/' + quote(email, safe=''))
            if not isinstance(traffic, dict):
                raise VPNError('panel_unavailable', 503)
            client['_used_traffic'] = traffic_used(traffic)
        return client, {int(value) for value in ids if type(value) is int}

    def client_payload(self, grant, current):
        """ClientRecord is a read DTO: numeric id / uuid differ from write id."""
        source = current or {}
        fields = ('security', 'comment', 'group', 'secret', 'adTag', 'reverse', 'privateKey',
                  'publicKey', 'preSharedKey', 'allowedIPs', 'allowedIPsByInbound', 'wireguardDevices',
                  'wgDeviceLimit', 'keepAlive', 'forwardedPorts', 'clientHostRuleIds')
        payload = {key: source[key] for key in fields if source.get(key) not in (None, '')}
        payload.setdefault('security', 'auto')
        payload.setdefault('comment', '')
        for key in ('allowedIPs', 'allowedIPsByInbound', 'wireguardDevices', 'reverse'):
            if isinstance(payload.get(key), str):
                try:
                    payload[key] = json.loads(payload[key])
                except ValueError:
                    raise VPNError('panel_unavailable', 503) from None
        credentials = json.loads(grant['credentials'])
        payload['id'] = source.get('uuid') or (source.get('id') if isinstance(source.get('id'), str) else None) or credentials['uuid']
        for key in ('password', 'auth'):
            payload[key] = source.get(key) or credentials[key]
        payload.update(email=grant['email'], subId=grant['sub_id'], expiryTime=grant['expires_at'] * 1000,
                       totalGB=grant['traffic_limit'] + grant['traffic_baseline'] if grant['traffic_limit'] else 0,
                       enable=True, tgId=grant['user_id'], reset=0, flow='',
                       limitIp=grant['device_limit'] if grant['device_mode'] == 'ip' else 0)
        if grant['device_mode'] == 'hwid' or 'limitHwid' in source:
            payload['limitHwid'] = grant['device_limit'] if grant['device_mode'] == 'hwid' else 0
        return payload

    def ensure(self, grant):
        topology = self.inbounds()
        selected = set(self.server['inbound_ids'])
        present = {item['id'] for item in topology}
        allowed = {item['id'] for item in topology if not item['ignored']}
        desired = selected & allowed
        targets = {item['id'] for item in topology if item['id'] in selected and not item['ignored'] and item['enabled']}
        if selected - present:
            raise VPNError('inbounds_changed', 503)
        # Resolve the subscription service before the first panel mutation.
        url = self.subscription_base() + quote(grant['sub_id'], safe='')
        current = self.record(grant['email'])
        if current and (current[0].get('subId') != grant['sub_id'] or current[0].get('email') != grant['email']):
            raise VPNError('identity_changed', 409)
        if current is None and grant['status'] == 'ready':
            raise VPNError('identity_changed', 409)
        if not targets and selected:
            if current and current[1] - desired:
                self.request('POST', '/panel/api/clients/' + quote(grant['email'], safe='') + '/detach', {'inboundIds': sorted(current[1] - desired)})
            raise VPNError('inbounds_unavailable', 503)
        if grant['device_mode'] == 'hwid':
            info = self.request('GET', '/panel/api/server/getPanelUpdateInfo')
            def version(value):
                if isinstance(value, dict):
                    for key in ('currentVersion', 'panelVersion', 'version'):
                        match = re.fullmatch(r'v?(3)\.(\d+)\.(\d+)(?:[-+].*)?', str(value.get(key, '')))
                        if match:
                            return tuple(map(int, match.groups()))
                    for child in value.values():
                        found = version(child)
                        if found:
                            return found
                return None
            detected = version(info)
            if detected is None or detected < (3, 7, 0):
                raise VPNError('devices_unavailable', 409)
        if not selected:
            if current and current[1]:
                self.request('POST', '/panel/api/clients/' + quote(grant['email'], safe='') + '/detach', {'inboundIds': sorted(current[1])})
            return url, max(0, traffic_used(current[0]) - grant['traffic_baseline']) if current else 0
        payload = self.client_payload(grant, current[0] if current else None)
        for item in topology:
            if item['id'] not in targets or item['protocol'] != 'vless':
                continue
            stream = item['raw'].get('streamSettings') or '{}'
            try:
                stream = json.loads(stream) if isinstance(stream, str) else stream
            except ValueError:
                stream = {}
            if stream.get('security') in ('reality', 'tls') and stream.get('network', 'tcp') in ('tcp', 'raw'):
                payload['flow'] = 'xtls-rprx-vision'
        encoded = quote(grant['email'], safe='')
        if current is None:
            self.request('POST', '/panel/api/clients/add', {'client': payload, 'inboundIds': [min(targets)]})
            current = self.record(grant['email'])
            if not current or current[0].get('subId') != grant['sub_id']:
                raise VPNError('panel_unavailable', 503)
            # Protocol-specific normalization (e.g. Shadowsocks passwords) belongs
            # to 3x-ui. Preserve the canonical credentials returned by the panel.
            flow = payload['flow']
            payload = self.client_payload(grant, current[0])
            payload['flow'] = flow
        missing = targets - current[1]
        if missing:
            self.request('POST', '/panel/api/clients/' + encoded + '/attach', {'inboundIds': sorted(missing)})
        # Selected disabled inbounds retain membership; deselected ones are detached.
        extra = current[1] - desired
        if extra:
            self.request('POST', '/panel/api/clients/' + encoded + '/detach', {'inboundIds': sorted(extra)})
        self.request('POST', '/panel/api/clients/update/' + encoded, payload)
        verified = self.record(grant['email'])
        if not verified or verified[0].get('subId') != grant['sub_id'] or verified[0].get('email') != grant['email'] or not targets <= verified[1] or verified[1] - desired:
            raise VPNError('panel_unavailable', 503)
        if verified[0].get('enable') is not True:
            raise VPNError('panel_unavailable', 503)
        for key in ('totalGB', 'expiryTime', 'limitIp', 'reset', 'limitHwid'):
            if key in payload and verified[0].get(key) != payload[key]:
                raise VPNError('panel_unavailable', 503)
        if ((verified[0].get('uuid') or verified[0].get('id')) != payload['id']
                or any(verified[0].get(key) != payload[key] for key in ('password', 'auth') if verified[0].get(key))):
            raise VPNError('identity_changed', 409)
        if grant['device_mode'] == 'hwid':
            self.devices(grant['email'])
        return url, max(0, traffic_used(verified[0]) - grant['traffic_baseline'])

    def devices(self, email):
        rows = self.request('POST', '/panel/api/clients/hwids/' + quote(email, safe=''))
        if not isinstance(rows, list):
            raise VPNError('devices_unavailable', 409)
        return [{key: row.get(key) for key in ('id', 'deviceModel', 'deviceOs', 'osVersion', 'firstSeen', 'lastSeen', 'userAgent')}
                for row in rows if isinstance(row, dict) and row.get('id') is not None]

    def delete_device(self, email, device_id):
        if not str(device_id).isascii() or not str(device_id).isdigit() or int(device_id) <= 0:
            raise VPNError('invalid_request')
        self.request('DELETE', '/panel/api/clients/hwids/' + quote(email, safe='') + '/' + str(int(device_id)))
