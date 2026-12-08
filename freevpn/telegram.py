"""Telegram screens use the same free issuance service as the Mini App."""
from datetime import datetime
import json

from .errors import VPNError
from .messages import text as tr
from .panels import safe_url


def button(label, data=None, style=None, url=None, web=False):
    result = {'text': label}
    if url:
        result['web_app' if web else 'url'] = {'url': url} if web else url
    else:
        result['callback_data'] = data
    if style:
        result['style'] = style
    return result


class VPNMixin:
    def vpn_main_keyboard(self, lang, admin=False):
        rows = [[button('🔑 ' + tr(lang, 'subscriptions'), 'vpn_subscriptions', 'primary')],
                [button('🎁 ' + tr(lang, 'get_free'), 'vpn_free', 'success')]]
        url = self.vpn.store.settings().get('vpn_public_url')
        if url:
            rows.insert(0, [button('🌐 ' + tr(lang, 'personal'), style='primary', url=url, web=True)])
        rows.append([button('📖 ' + tr(lang, 'help'), 'vpn_help')])
        language = button('🌐 ' + tr(lang, 'language'), 'language')
        if any(self.db.get(f'button{n}_enabled') == '1' and self.db.get(f'button{n}_url') not in ('', 'https://example.com') for n in range(1, 6)):
            rows.append([button('🔗 ' + tr(lang, 'links'), 'vpn_links'), language])
        else:
            rows.append([language])
        if admin:
            rows.append([button('⚙️ ' + tr(lang, 'admin'), 'admin')])
        return {'inline_keyboard': rows}

    def vpn_admin_keyboard(self, lang):
        base = self.admin_keyboard(lang)['inline_keyboard']
        return {'inline_keyboard': [[button('🖥 ' + tr(lang, 'panels'), 'vpn_admin')],
                [button('🎁 ' + tr(lang, 'limits'), 'vpn_limits'), button('🌐 ' + tr(lang, 'miniapp'), 'vpn_web')], *base]}

    def vpn_send(self, uid, value, rows, message=None):
        if message and message.get('message_id'):
            try:
                self.api.call('editMessageText', chat_id=uid, message_id=message['message_id'],
                              text=value, reply_markup={'inline_keyboard': rows})
                return
            except Exception:
                pass
        self.send(uid, value, {'inline_keyboard': rows})

    def vpn_subscriptions(self, uid):
        lang = self.db.language(uid)
        grant = self.vpn.summary(uid)
        if grant is None:
            self.vpn_offers(uid)
            return
        expiry = datetime.fromtimestamp(grant['expires_at']).strftime('%d.%m.%Y %H:%M') if grant['expires_at'] else tr(lang, 'unlimited')
        limit = f"{grant['traffic_limit'] / 1024**3:g} GB" if grant['traffic_limit'] else tr(lang, 'unlimited')
        content = (f"🔑 {grant['name']}\n🟢 {tr(lang, grant['state'] if grant['state'] != 'traffic' else 'traffic_state')}"
                   f"\n\n{tr(lang, 'server')}: {grant['server_name']}\n{tr(lang, 'expires')}: {expiry}"
                   f"\n{tr(lang, 'traffic')}: {grant['traffic_used'] / 1024**3:.2f} / {limit}"
                   f"\n{tr(lang, 'device_limit')}: {grant['device_limit'] or tr(lang, 'unlimited')}")
        rows = []
        if grant['can_connect']:
            rows.append([button('📋 ' + tr(lang, 'open'), url=self.vpn.subscription_url(uid), style='success')])
        if grant['can_renew']:
            rows.append([button('🎁 ' + tr(lang, 'renew'), 'vpn_renew', 'success')])
        if grant['state'] == 'pending':
            content += '\n\n' + tr(lang, 'pending_caption')
        elif grant['state'] == 'traffic':
            content += '\n\n' + tr(lang, 'traffic_caption')
        rows.extend([[button('📱 ' + tr(lang, 'devices'), 'vpn_devices', 'primary')],
                     [button('🔄 ' + tr(lang, 'refresh'), 'vpn_refresh'), button(tr(lang, 'back'), 'home')]])
        url = self.vpn.store.settings().get('vpn_public_url')
        if url:
            rows.insert(0, [button('🌐 ' + tr(lang, 'personal'), url=url, web=True, style='primary')])
        self.send(uid, content, {'inline_keyboard': rows})

    def vpn_offers(self, uid):
        lang = self.db.language(uid)
        grant = self.vpn.summary(uid)
        if grant:
            self.vpn_subscriptions(uid)
            return
        settings = self.vpn.settings_public()
        servers = self.vpn.store.servers()
        lines = [tr(lang, 'empty'), tr(lang, 'empty_caption'), '', tr(lang, 'one_subscription'), '',
                 f"{tr(lang, 'days')}: {settings['days']}", f"{tr(lang, 'traffic_gb')}: {settings['traffic_gb']}",
                 f"{tr(lang, 'max_devices')}: {settings['devices']}", '', tr(lang, 'choose_server') if servers else tr(lang, 'no_servers')]
        rows = [[button('🎁 ' + server['name'], f"vpn_issue_{server['id']}", 'success')] for server in servers]
        rows.append([button(tr(lang, 'back'), 'home')])
        self.send(uid, '\n'.join(lines), {'inline_keyboard': rows})

    def vpn_panels(self, uid):
        lang = self.db.language(uid)
        data = self.vpn.admin(uid)
        rows = [[button(('🟢 ' if server['active'] else '🔴 ') + server['name'], f"vpn_panel_{server['id']}")] for server in data['servers']]
        rows.extend([[button('➕ ' + tr(lang, 'add_panel'), 'vpn_add')], [button(tr(lang, 'back'), 'admin')]])
        stats = data['stats']
        self.send(uid, f"{tr(lang, 'panels')}\n\n{tr(lang, 'stats')}: {stats['issued']} / {stats['active']} / {stats['pending']}", {'inline_keyboard': rows})

    def vpn_show_panel(self, uid, sid):
        self.vpn.require_admin(uid)
        lang = self.db.language(uid)
        server = self.vpn.store.server(sid)
        rows = [[button('☑️ ' + tr(lang, 'inbounds'), f'vpn_inbounds_{sid}')],
                [button(tr(lang, 'api_token'), f'vpn_token_{sid}')],
                [button(('🔴 ' if server['active'] else '🟢 ') + tr(lang, 'enabled'), f'vpn_toggle_{sid}')],
                [button(tr(lang, 'back'), 'vpn_admin')]]
        self.send(uid, f"{server['name']}\n{server['url']}\n\n{tr(lang, 'selected')}: {len(server['inbound_ids'])}", {'inline_keyboard': rows})

    def vpn_inbound_screen(self, uid, draft, page=0, message=None):
        lang = self.db.language(uid)
        rows = list(draft['items'])
        existing = {row['id'] for row in rows}
        rows.extend({'id': value, 'remark': '—', 'protocol': '', 'port': '', 'missing': True}
                    for value in draft['selected'] if value not in existing)
        page = max(0, min(page, max(0, (len(rows) - 1) // 12)))
        prefix = f"vpni:{draft['sid']}:{draft['revision']}:"
        markup = []
        for item in rows[page * 12:(page + 1) * 12]:
            label = f"{'✅' if item['id'] in draft['selected'] else '⬜'} ID {item['id']} · {item.get('protocol', '')} · {item.get('port') or '—'} · {item['remark']}"
            markup.append([button(label[:110], prefix + f"t:{item['id']}")])
        nav = []
        if page:
            nav.append(button('◀️', prefix + f'p:{page - 1}'))
        if (page + 1) * 12 < len(rows):
            nav.append(button('▶️', prefix + f'p:{page + 1}'))
        if nav:
            markup.append(nav)
        markup.extend([[button(tr(lang, 'select_all'), prefix + 'all'), button(tr(lang, 'clear_all'), prefix + 'none')],
                       [button('💾 ' + tr(lang, 'save'), prefix + 'save', 'success')],
                       [button(tr(lang, 'cancel'), f"vpn_panel_{draft['sid']}")]])
        self.db.set_state(uid, 'vpn:inbounds:' + json.dumps(draft))
        self.vpn_send(uid, tr(lang, 'inbounds') + '\n\n' + tr(lang, 'inbounds_hint') + f"\n\n{tr(lang, 'selected')}: {len(draft['selected'])}", markup, message)

    def vpn_limits_screen(self, uid):
        lang = self.db.language(uid)
        values = self.vpn.settings_public()
        rows = [[button(f"{tr(lang, label)}: {values[key]}", 'vpn_limit_' + key)]
                for key, label in (('days', 'days'), ('traffic_gb', 'traffic_gb'), ('devices', 'max_devices'))]
        rows.extend([[button(tr(lang, 'ip'), 'vpn_mode_ip'), button(tr(lang, 'hwid'), 'vpn_mode_hwid')],
                     [button(tr(lang, 'back'), 'admin')]])
        self.send(uid, tr(lang, 'limits') + '\n' + tr(lang, values['device_mode']) + '\n\n' + tr(lang, 'limits_hint'), {'inline_keyboard': rows})

    def vpn_callback(self, query):
        uid, data = query['from']['id'], query['data']
        lang = self.db.language(uid)
        self.api.call('answerCallbackQuery', callback_query_id=query['id'])
        if not self.has_access(uid):
            return
        try:
            public = {'vpn_subscriptions', 'vpn_free', 'vpn_renew', 'vpn_refresh', 'vpn_devices', 'vpn_help', 'vpn_links'}
            if data not in public and not data.startswith(('vpn_issue_', 'vpn_device_')):
                self.vpn.require_admin(uid)
            if data == 'vpn_subscriptions':
                self.vpn_subscriptions(uid)
            elif data == 'vpn_free':
                self.vpn_offers(uid)
            elif data == 'vpn_links':
                self.send(uid, tr(lang, 'links'), self.main_keyboard(lang, uid == self.admin_id, links=True))
            elif data.startswith('vpn_issue_') or data == 'vpn_renew':
                self.send(uid, tr(lang, 'working'))
                self.vpn.issue(uid, int(data[10:]) if data.startswith('vpn_issue_') else None)
                self.vpn_subscriptions(uid)
            elif data == 'vpn_refresh':
                self.vpn.refresh(uid)
                self.vpn_subscriptions(uid)
            elif data == 'vpn_devices' or data.startswith('vpn_device_'):
                devices = self.vpn.devices(uid, delete=data[11:] if data.startswith('vpn_device_') else None)
                rows = [[button(f"{item.get('deviceModel') or item.get('deviceOs') or item['id']} · {tr(lang, 'delete')}", f"vpn_device_{item['id']}")]
                        for item in devices[:20]]
                rows.append([button(tr(lang, 'back'), 'vpn_subscriptions')])
                self.send(uid, tr(lang, 'devices') + ('\n\n' + tr(lang, 'no_devices') if not devices else ''), {'inline_keyboard': rows})
            elif data == 'vpn_help':
                self.send(uid, '\n\n'.join(tr(lang, key) for key in ('install', 'import', 'connect', 'connect_caption')),
                          {'inline_keyboard': [[button('Hiddify', url='https://hiddify.com/')], [button(tr(lang, 'subscriptions'), 'vpn_subscriptions', 'primary')]]})
            elif data == 'vpn_admin':
                self.db.set_state(uid)
                self.vpn_panels(uid)
            elif data == 'vpn_add':
                self.db.set_state(uid, 'vpn:panel:0:{}')
                self.send(uid, tr(lang, 'add_panel') + '\n\n' + tr(lang, 'name') + '\n' + tr(lang, 'send_value'))
            elif data.startswith('vpn_panel_'):
                self.db.set_state(uid)
                self.vpn_show_panel(uid, int(data[10:]))
            elif data.startswith('vpn_token_'):
                self.db.set_state(uid, 'vpn:token:' + data[10:])
                self.send(uid, tr(lang, 'api_token') + '\n' + tr(lang, 'send_value'))
            elif data.startswith('vpn_toggle_'):
                sid = int(data[11:])
                server = self.vpn.store.server(sid)
                self.vpn.store.save_server(dict(server, active=not server['active']), sid)
                self.vpn_show_panel(uid, sid)
            elif data.startswith('vpn_inbounds_'):
                sid = int(data[13:])
                draft = self.vpn.inbounds(uid, sid)
                draft.update(sid=sid)
                self.vpn_inbound_screen(uid, draft)
            elif data.startswith('vpni:'):
                parts = data.split(':')
                state = self.db.state(uid)
                if not state.startswith('vpn:inbounds:') or len(parts) not in (4, 5):
                    raise VPNError('settings_changed')
                draft = json.loads(state[len('vpn:inbounds:'):])
                if int(parts[1]) != draft['sid'] or int(parts[2]) != draft['revision']:
                    raise VPNError('settings_changed')
                action = parts[3]
                page = 0
                if action == 'save':
                    self.vpn.inbounds(uid, draft['sid'], draft['selected'], draft['revision'])
                    self.db.set_state(uid)
                    self.vpn_show_panel(uid, draft['sid'])
                    return
                elif action == 'p':
                    page = int(parts[4])
                elif action == 'all':
                    draft['selected'] = [item['id'] for item in draft['items'] if not item['ignored']]
                elif action == 'none':
                    draft['selected'] = []
                elif action == 't':
                    value = int(parts[4])
                    selected = set(draft['selected'])
                    item = next((item for item in draft['items'] if item['id'] == value), None)
                    if value not in selected and (not item or item['ignored']):
                        raise VPNError('inbounds_changed')
                    selected.symmetric_difference_update({value})
                    draft['selected'] = sorted(selected)
                self.vpn_inbound_screen(uid, draft, page, query.get('message'))
            elif data == 'vpn_limits':
                self.db.set_state(uid)
                self.vpn_limits_screen(uid)
            elif data.startswith('vpn_limit_'):
                self.db.set_state(uid, 'vpn:limit:' + data[10:])
                self.send(uid, tr(lang, {'days': 'days', 'traffic_gb': 'traffic_gb', 'devices': 'max_devices'}[data[10:]]) + '\n' + tr(lang, 'send_value'))
            elif data.startswith('vpn_mode_'):
                values = self.vpn.settings_public()
                self.vpn.limits(uid, {**{key: int(values[key]) for key in ('days', 'traffic_gb', 'devices')}, 'device_mode': data[9:]})
                self.vpn_limits_screen(uid)
            elif data == 'vpn_web':
                self.db.set_state(uid, 'vpn:web')
                self.send(uid, tr(lang, 'public_url') + '\n\n' + tr(lang, 'public_hint') + '\n\n' + tr(lang, 'send_value'))
        except (ValueError, KeyError, IndexError):
            self.send(uid, tr(lang, 'invalid_request'))
        except VPNError as error:
            self.send(uid, tr(lang, error.code))

    def vpn_message(self, message, command, action):
        uid, value = message['from']['id'], message.get('text', '').strip()
        lang = self.db.language(uid)
        if command in ('/subscriptions', '/mykeys', '/free'):
            if self.has_access(uid):
                self.vpn_subscriptions(uid)
            return True
        if not action.startswith('vpn:') or uid != self.admin_id:
            return False
        if command == '/cancel':
            self.db.set_state(uid)
            self.send(uid, tr(lang, 'cancel'), self.vpn_admin_keyboard(lang))
            return True
        if command.startswith('/'):
            return False
        try:
            if action.startswith('vpn:panel:'):
                _, _, step, raw = action.split(':', 3)
                data, step = json.loads(raw), int(step)
                fields = ('name', 'url', 'api_token', 'sub_base')
                data[fields[step]] = '' if step == 3 and value == '-' else value
                if step == 0 and not 1 <= len(value) <= 80:
                    raise VPNError('invalid_request')
                if step == 1:
                    data['url'] = safe_url(value)
                if step == 2:
                    if not 8 <= len(value) <= 2048 or any(char.isspace() for char in value):
                        raise VPNError('invalid_request')
                    try:
                        self.api.call('deleteMessage', chat_id=uid, message_id=message['message_id'])
                    except Exception:
                        pass
                if step < 3:
                    self.db.set_state(uid, f'vpn:panel:{step + 1}:' + json.dumps(data))
                    self.send(uid, tr(lang, {'url': 'panel_url', 'api_token': 'api_token', 'sub_base': 'sub_base'}[fields[step + 1]])
                              + ('\n' + tr(lang, 'sub_hint') + '\n—: -' if step == 2 else '') + '\n' + tr(lang, 'send_value'))
                else:
                    self.send(uid, tr(lang, 'working'))
                    sid = self.vpn.save_panel(uid, data)
                    self.db.set_state(uid)
                    self.vpn_show_panel(uid, sid)
            elif action.startswith('vpn:limit:'):
                key = action[len('vpn:limit:'):]
                if key not in ('days', 'traffic_gb', 'devices') or not value.isascii() or not value.isdecimal():
                    raise VPNError('invalid_request')
                values = self.vpn.settings_public()
                data = {field: int(values[field]) for field in ('days', 'traffic_gb', 'devices')}
                data[key] = int(value)
                self.vpn.limits(uid, dict(data, device_mode=values['device_mode']))
                self.db.set_state(uid)
                self.vpn_limits_screen(uid)
            elif action.startswith('vpn:token:'):
                sid = int(action[len('vpn:token:'):])
                server = self.vpn.store.server(sid)
                self.vpn.save_panel(uid, {key: (value if key == 'api_token' else server[key]) for key in ('name', 'url', 'api_token', 'sub_base')}, sid)
                try:
                    self.api.call('deleteMessage', chat_id=uid, message_id=message['message_id'])
                except Exception:
                    pass
                self.db.set_state(uid)
                self.vpn_show_panel(uid, sid)
            elif action == 'vpn:web':
                url = self.vpn.public_url(uid, value)
                self.db.set_state(uid)
                self.send(uid, tr(lang, 'saved') + '\n' + url, self.vpn_admin_keyboard(lang))
            else:
                return False
        except (ValueError, KeyError):
            self.send(uid, tr(lang, 'invalid_request'))
        except VPNError as error:
            self.send(uid, tr(lang, error.code))
        return True
