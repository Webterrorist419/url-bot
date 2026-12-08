/* No access URLs or session credentials are stored in browser storage. */
'use strict';
const tg = window.Telegram?.WebApp;
const state = { token: '', lang: 'ru', messages: {}, me: null, view: 'home', client: 'hiddify', url: null, admin: null, panel: null, inbounds: null, busy: false, error: '', timer: null };
const root = document.getElementById('root');
const paths = {
  shield: '<path d="M12 3 4 6v6c0 5 8 9 8 9s8-4 8-9V6z"/><path d="m8.5 12 2.5 2.5 4.5-5"/>',
  home: '<path d="m3 10 9-7 9 7v10H3z"/><path d="M9 20v-7h6v7"/>',
  layers: '<path d="m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5"/>',
  connect: '<path d="M4 10a12 12 0 0 1 16 0M7 14a7 7 0 0 1 10 0M10 18a3 3 0 0 1 4 0"/><circle cx="12" cy="21" r=".5"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  arrow: '<path d="M5 12h14m-5-5 5 5-5 5"/>',
  external: '<path d="M7 17 17 7M7 7h10v10"/>',
  back: '<path d="m14 5-7 7 7 7"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  traffic: '<path d="M7 3v17m-4-4 4 4 4-4M17 21V4m-4 4 4-4 4 4"/>',
  phone: '<rect x="6" y="2" width="12" height="20" rx="3"/><path d="M10 18h4"/>',
  settings: '<path d="m12 3 2 3 4-.5.5 4 3 2-3 2-.5 4-4-.5-2 3-2-3-4 .5-.5-4-3-2 3-2 .5-4 4 .5z"/><circle cx="12" cy="12" r="3"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
};
const icon = name => `<svg viewBox="0 0 24 24" aria-hidden="true">${paths[name] || paths.layers}</svg>`;
const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
const t = key => state.messages[key] || key;
const bytes = value => Number(value) >= 1024 ** 3 ? (Number(value) / 1024 ** 3).toFixed(1) + ' GB' : (Number(value || 0) / 1024 ** 2).toFixed(0) + ' MB';
const date = value => value ? new Date(value * 1000).toLocaleDateString(state.lang === 'zh' ? 'zh-CN' : state.lang, { day: 'numeric', month: 'short', year: 'numeric' }) : t('unlimited');
const expiry = grant => date(grant.expires_at);
const btn = (label, action, tone = '', extra = '') => `<button type="button" class="btn ${tone}" data-action="${esc(action)}" ${extra}>${label}</button>`;
const navButton = (view, glyph, key) => `<button type="button" data-action="nav:${view}" class="${state.view === view ? 'active' : ''}">${icon(glyph)}<span>${esc(t(key))}</span></button>`;
const brand = () => `<div class="brand"><span class="brand-icon">${icon('shield')}</span><span>${esc(state.me?.settings.title || 'Free VPN')}</span></div>`;
const notice = () => state.error ? `<div class="notice error" role="alert">${esc(t(state.error))}</div>` : '';
const heading = (key, caption = '') => `<div class="page-heading"><div><h1>${esc(t(key))}</h1>${caption ? `<p class="caption">${esc(caption)}</p>` : ''}</div></div>`;
const back = target => `<button type="button" class="back-button" data-action="nav:${target}" aria-label="${esc(t('back'))}">${icon('back')}</button>`;
const field = (label, name, value = '', type = 'text', hint = '', attrs = '') => `<label class="field"><span>${esc(t(label))}</span><input name="${esc(name)}" type="${type}" value="${esc(value)}" ${attrs}>${hint ? `<small>${esc(t(hint))}</small>` : ''}</label>`;
function safeHTTP(value) { try { const url = new URL(value); return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password ? url.href : null; } catch { return null; } }
function toast(value) { const el = document.getElementById('toast'); el.textContent = value; el.classList.add('visible'); setTimeout(() => el.classList.remove('visible'), 3200); }
async function api(path, body) {
  const response = await fetch('/api' + path, { method: body === undefined ? 'GET' : 'POST', headers: { ...(state.token ? { Authorization: 'Bearer ' + state.token } : {}), ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) }, ...(body === undefined ? {} : { body: JSON.stringify(body) }), cache: 'no-store', credentials: 'omit' });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'internal_error');
  return data;
}
async function translations(lang) { state.lang = ['ru', 'en', 'zh', 'fa'].includes(lang) ? lang : 'en'; state.messages = await api('/messages/' + state.lang); document.documentElement.lang = state.lang; document.documentElement.dir = state.lang === 'fa' ? 'rtl' : 'ltr'; }
async function reload(renderNow = true) {
  state.me = await api('/me');
  if (state.lang !== state.me.lang) await translations(state.me.lang);
  if (renderNow) render();
  clearTimeout(state.timer);
  if (state.me.subscription?.state === 'pending' || state.me.subscription?.sync_pending) state.timer = setTimeout(() => reload(!['admin', 'panel', 'inbounds'].includes(state.view)).catch(() => {}), 4000);
}
async function run(action) {
  if (state.busy) return;
  state.busy = true; state.error = '';
  const bar = document.createElement('div'); bar.className = 'busybar'; document.body.append(bar);
  document.querySelectorAll('button[type=submit]').forEach(button => { button.disabled = true; });
  try { await action(); } catch (error) { state.error = error.message || 'internal_error'; render(); } finally { state.busy = false; bar.remove(); document.querySelectorAll('button[type=submit]').forEach(button => { button.disabled = false; }); }
}
function plan() {
  const values = state.me.settings;
  return `<section class="panel padded"><div class="plan-header"><div class="plan-icon">${icon('layers')}</div><span class="badge green">${esc(t('free'))}</span></div><h3>${esc(t('limits'))}</h3><div class="price">0 <span class="muted">₽</span></div><small>${esc(t('one_subscription'))}</small><div class="rule"></div><div class="metric-row"><span>${esc(t('expires'))}</span><strong>${Number(values.days) ? esc(values.days) + ' ' + esc(t('days_unit')) : esc(t('unlimited'))}</strong></div><div class="metric-row"><span>${esc(t('traffic'))}</span><strong>${Number(values.traffic_gb) ? esc(values.traffic_gb) + ' GB' : esc(t('unlimited'))}</strong></div><div class="metric-row"><span>${esc(t('device_limit'))}</span><strong>${Number(values.devices) || esc(t('unlimited'))}</strong></div></section>`;
}
function stateBadge(grant) { return `<span class="badge ${grant.state === 'active' ? 'green' : 'warning'}"><i class="dot"></i>${esc(t(grant.state === 'traffic' ? 'traffic_state' : grant.state))}</span>`; }
function metrics(grant) {
  const percent = grant.traffic_limit ? Math.min(100, grant.traffic_used / grant.traffic_limit * 100) : 0;
  return `<div class="stats-grid"><section class="panel stat"><span class="stat-icon">${icon('traffic')}</span><small>${esc(t('traffic'))}</small><strong class="stat-value">${bytes(grant.traffic_used)}</strong><small> / ${grant.traffic_limit ? bytes(grant.traffic_limit) : esc(t('unlimited'))}</small><div class="progress"><div class="progress-fill" data-percent="${percent}"></div></div></section><section class="panel stat"><span class="stat-icon">${icon('phone')}</span><small>${esc(t('device_limit'))}</small><strong class="stat-value">${grant.device_limit || '∞'}</strong><small>${esc(t(grant.device_mode === 'hwid' ? 'devices' : 'ip'))}</small></section></div>`;
}
function home() {
  const grant = state.me.subscription;
  if (!grant) return `${heading('home', t('tagline'))}<div class="grid"><section class="panel hero"><span class="badge green">${icon('shield')}${esc(t('free'))}</span><h2>${esc(t('empty'))}</h2><p class="caption">${esc(t('empty_caption'))}</p>${btn(esc(t('get_free')) + icon('arrow'), 'nav:offers', 'green')}<div class="hero-art"></div></section><div class="stack">${plan()}</div></div><section class="panel spaced">${rowLink('connect', t('help'), t('connect_caption'), 'nav:connect')}</section>`;
  const ready = grant.can_connect;
  return `${heading('home', t('tagline'))}${grant.state === 'pending' ? `<div class="notice">${esc(t('pending_caption'))}</div>` : grant.state === 'traffic' ? `<div class="notice">${esc(t('traffic_caption'))}</div>` : ''}<div class="grid"><section class="panel sub-card"><div class="plan-header"><div class="plan-icon">${icon('shield')}</div><span class="badge">${esc(t('free'))}</span></div>${stateBadge(grant)}<h2 class="sub-title">${esc(grant.name)}</h2><p class="sub-caption">${esc(t('expires'))}: ${expiry(grant)}</p>${btn(esc(t(grant.can_renew ? 'renew' : ready ? 'add_client' : 'refresh')) + icon(ready ? 'external' : 'arrow'), grant.can_renew ? 'issue' : ready ? 'nav:connect' : 'refresh', 'wide ' + (grant.can_renew ? 'green' : ''))}${btn(esc(t('details')), 'nav:subscriptions', 'secondary wide spaced')}</section><div class="stack">${metrics(grant)}<section class="panel">${rowLink('phone', t('devices'), t(grant.device_mode === 'hwid' ? 'devices' : 'ip'), 'nav:devices')}${rowLink('connect', t('help'), '', 'nav:connect')}</section></div></div>`;
}
function rowLink(glyph, title, caption, action) { return `<button type="button" class="row-link" data-action="${esc(action)}">${icon(glyph)}<span class="grow"><strong>${esc(title)}</strong>${caption ? `<small>${esc(caption)}</small>` : ''}</span>${icon('arrow')}</button>`; }
function offers() {
  if (state.me.subscription) return subscriptions();
  return `${back('home')}${heading('choose_server', t('one_subscription'))}${state.me.servers.length ? state.me.servers.map(server => `<button type="button" class="server-card" data-action="issue:${server.id}"><span class="plan-icon">${icon('layers')}</span><span class="grow"><strong>${esc(server.name)}</strong><small>${esc(t('free'))}</small></span>${icon('arrow')}</button>`).join('') : `<section class="panel empty-state"><div class="plan-icon">${icon('layers')}</div><p class="caption">${esc(t('no_servers'))}</p>${btn(esc(t('refresh')), 'reload', 'secondary')}</section>`}<div class="spaced">${plan()}</div>`;
}
function subscriptions() {
  const grant = state.me.subscription;
  if (!grant) return offers();
  return `${heading('subscriptions')}<div class="stack"><section class="panel padded"><div class="plan-header"><h2>${esc(grant.name)}</h2>${stateBadge(grant)}</div><div class="metric-row"><span>${esc(t('server'))}</span><strong>${esc(grant.server_name)}</strong></div><div class="metric-row"><span>${esc(t('expires'))}</span><strong>${expiry(grant)}</strong></div><div class="rule"></div><div class="row">${grant.can_connect ? btn(esc(t('open')) + icon('external'), 'nav:connect', 'green') : ''}${grant.can_renew ? btn(esc(t('renew')), 'issue', 'green') : ''}${btn(esc(t('refresh')), 'refresh', 'secondary')}</div></section>${metrics(grant)}<section class="panel">${rowLink('phone', t('devices'), '', 'nav:devices')}${rowLink('settings', t('rename'), '', 'rename')}</section></div>`;
}
const clients = {
  hiddify: { name: 'Hiddify', install: 'https://hiddify.com/', scheme: 'hiddify://import/' },
  happ: { name: 'Happ', install: 'https://www.happ.su/main', scheme: 'happ://add/' },
  v2rayng: { name: 'v2rayNG', install: 'https://github.com/2dust/v2rayNG/releases', scheme: 'v2rayng://install-config?url=' },
};
function connection() {
  const grant = state.me.subscription, client = clients[state.client];
  return `${heading('help', t('connect_caption'))}<div class="client-tabs">${Object.entries(clients).map(([id, value]) => `<button type="button" data-action="client:${id}" class="${state.client === id ? 'active' : ''}">${value.name}</button>`).join('')}</div><div class="stack"><section class="panel guide-step"><span class="step-no">01</span><div class="grow"><h3>${esc(t('install'))}</h3><p class="caption">${client.name}</p><a class="btn secondary small spaced" href="${client.install}" target="_blank" rel="noopener noreferrer">${esc(t('install_app'))}${icon('external')}</a></div></section><section class="panel guide-step"><span class="step-no">02</span><div class="grow"><h3>${esc(t('import'))}</h3>${grant?.can_connect ? `<p class="caption">${esc(grant.name)}</p>${btn(esc(t('add_client')) + icon('external'), 'import', 'green wide spaced', state.url ? '' : 'disabled')}<label class="field spaced"><input class="link-input" id="access-url" value="${esc(state.url || '')}" readonly aria-label="${esc(t('copy'))}" autocomplete="off" spellcheck="false"></label><div class="row">${btn(esc(t('copy')), 'copy', 'secondary small', state.url ? '' : 'disabled')}${btn(esc(t('open')), 'open', 'secondary small', state.url ? '' : 'disabled')}</div>` : `<p class="caption">${esc(t(grant?.state === 'pending' ? 'pending_caption' : 'subscription_not_found'))}</p>${btn(esc(t(grant?.can_renew ? 'renew' : 'get_free')), grant?.can_renew ? 'issue' : 'nav:offers', 'green spaced')}`}</div></section><section class="panel guide-step"><span class="step-no">03</span><div><h3>${esc(t('connect'))}</h3><p class="caption">${esc(t('connect_caption'))}</p></div></section></div>`;
}
function profile() {
  const user = state.me.profile;
  return `${heading('account')}<section class="panel padded"><div class="profile-header"><div class="profile-avatar">${esc((user.first_name || user.username || 'U')[0])}</div><div><h2>${esc(user.first_name || user.username || 'Telegram')}</h2><small>${user.username ? '@' + esc(user.username) + ' · ' : ''}ID ${esc(user.id)}</small></div></div><label class="field"><span>${esc(t('language'))}</span><select id="language">${[['ru', 'Русский'], ['en', 'English'], ['zh', '中文'], ['fa', 'فارسی']].map(([key, value]) => `<option value="${key}" ${state.lang === key ? 'selected' : ''}>${value}</option>`).join('')}</select></label><p class="caption">${esc(t('one_subscription'))}</p></section>${state.me.admin ? `<section class="panel spaced">${rowLink('settings', t('admin'), '', 'nav:admin')}</section>` : ''}${safeHTTP(state.me.settings.support_url) ? `<a class="btn secondary wide spaced" href="${esc(safeHTTP(state.me.settings.support_url))}" target="_blank" rel="noopener noreferrer">${esc(t('support'))}</a>` : ''}`;
}
function devices() {
  const items = state.deviceItems;
  return `${back('subscriptions')}${heading('devices')}${state.deviceError ? `<div class="notice">${esc(t(state.deviceError))}</div>` : !items ? '<span class="spinner"></span>' : !items.length ? `<section class="panel empty-state"><div class="plan-icon">${icon('phone')}</div><p class="caption">${esc(t('no_devices'))}</p></section>` : `<section class="panel">${items.map(item => `<div class="row-link">${icon('phone')}<div class="grow"><strong>${esc(item.deviceModel || item.deviceOs || item.id)}</strong><small>${esc([item.deviceOs, item.osVersion].filter(Boolean).join(' · '))}</small></div>${btn(esc(t('delete')), 'device:' + item.id, 'danger small no-grow')}</div>`).join('')}</section>`}`;
}
function administration() {
  const data = state.admin;
  if (!data) return '<span class="spinner"></span>';
  const stats = data.stats, settings = data.settings;
  return `${back('profile')}${heading('admin')}<div class="admin-stats">${[['issued', 'subscriptions'], ['active', 'active'], ['pending', 'pending']].map(([key, label]) => `<section class="panel stat"><small>${esc(t(label))}</small><strong class="stat-value">${stats[key]}</strong></section>`).join('')}</div><h2 class="section-title">${esc(t('panels'))}</h2><section class="panel">${data.servers.map(server => rowLink('layers', server.name, `${server.active ? '● ' : '○ '}${t('selected')}: ${server.inbound_ids.length}`, 'panel:' + server.id)).join('')}${rowLink('plus', t('add_panel'), '', 'panel:new')}</section><h2 class="section-title">${esc(t('limits'))}</h2><form class="panel padded" data-form="limits">${field('days', 'days', settings.days, 'number', '', 'min="0" max="3650" required')}${field('traffic_gb', 'traffic_gb', settings.traffic_gb, 'number', '', 'min="0" max="100000" required')}${field('max_devices', 'devices', settings.devices, 'number', '', 'min="0" max="1000" required')}<label class="field"><span>${esc(t('mode'))}</span><select name="device_mode"><option value="ip" ${settings.device_mode === 'ip' ? 'selected' : ''}>${esc(t('ip'))}</option><option value="hwid" ${settings.device_mode === 'hwid' ? 'selected' : ''}>${esc(t('hwid'))}</option></select><small>${esc(t('limits_hint'))}</small></label><button class="btn" type="submit">${esc(t('save'))}</button></form><h2 class="section-title">${esc(t('miniapp'))}</h2><form class="panel padded" data-form="web">${field('public_url', 'url', settings.public_url, 'url', 'public_hint', 'required')}<button class="btn" type="submit">${esc(t('save'))}</button></form>`;
}
function panelForm() {
  const panel = state.panel || {};
  return `${back('admin')}${heading(panel.id ? 'panels' : 'add_panel')}<form class="panel padded" data-form="panel">${field('name', 'name', panel.name, 'text', '', 'required maxlength="80"')}${field('panel_url', 'url', panel.url, 'url', '', 'required ' + (panel.id ? 'readonly' : ''))}${field('api_token', 'api_token', '', 'password', panel.id ? 'token_hint' : '', panel.id ? 'autocomplete="new-password"' : 'required autocomplete="new-password"')}${field('sub_base', 'sub_base', panel.sub_base || '', 'url', 'sub_hint')}${panel.id ? `<label class="checkbox"><input name="active" type="checkbox" ${panel.active ? 'checked' : ''}>${esc(t('enabled'))}</label>` : ''}<button class="btn green" type="submit">${esc(t('save'))}</button></form>${panel.id ? `<section class="panel spaced">${rowLink('settings', t('inbounds'), t('selected') + ': ' + panel.inbound_ids.length, 'inbounds:' + panel.id)}</section>` : ''}`;
}
function inboundView() {
  const data = state.inbounds;
  if (!data) return '<span class="spinner"></span>';
  const rows = [...data.items];
  for (const id of data.selected) if (!rows.some(row => row.id === id)) rows.push({ id, remark: '—', missing: true });
  return `${back('admin')}${heading('inbounds', t('inbounds_hint'))}<div class="row"><span class="badge no-grow" id="selected-count">${esc(t('selected'))}: ${data.selected.length}</span>${btn(esc(t('select_all')), 'inbounds-all', 'secondary small')}${btn(esc(t('clear_all')), 'inbounds-none', 'quiet small')}</div><form data-form="inbounds" class="spaced"><section class="panel">${rows.map(item => `<label class="inbound"><input type="checkbox" data-inbound="${item.id}" ${data.selected.includes(item.id) ? 'checked' : ''} ${(item.ignored || item.missing) && !data.selected.includes(item.id) ? 'disabled' : ''}><span><strong>ID ${item.id} · ${esc((item.protocol || '').toUpperCase())} · ${esc(item.port || '—')} ${item.ignored ? '🚫' : item.enabled === false || item.missing ? '⏸' : ''}</strong><small>${esc(item.remark)}${item.node_id ? ' · Node ' + esc(item.node_id) : ''}</small></span></label>`).join('')}</section><div class="row spaced"><button class="btn green" type="submit">${esc(t('save'))}</button>${btn(esc(t('refresh')), 'inbounds-refresh', 'secondary')}</div></form>`;
}
function render() {
  if (!state.me) { root.innerHTML = `<main class="handoff">${brand()}<section class="panel padded"><h1>${esc(t('open_telegram'))}</h1><p class="caption spaced">${esc(t('no_auth'))}</p>${notice()}</section></main>`; return; }
  const nav = () => navButton('home', 'home', 'home') + navButton('subscriptions', 'layers', 'subscriptions') + navButton('connect', 'connect', 'help') + navButton('profile', 'user', 'account');
  let content;
  if (!state.me.access) { content = `${heading('title')}<section class="panel empty-state"><div class="plan-icon">${icon('shield')}</div><p class="caption">${esc(t('membership_required'))}</p>${safeHTTP(state.me.join_url) ? `<a class="btn green" href="${esc(safeHTTP(state.me.join_url))}" target="_blank" rel="noopener noreferrer">${esc(t('join'))}</a>` : ''}${btn(esc(t('refresh')), 'reload', 'secondary spaced')}</section>`; }
  else content = ({ home, subscriptions, offers, connect: connection, profile, devices, admin: administration, panel: panelForm, inbounds: inboundView }[state.view] || home)();
  const username = state.me.profile.first_name || state.me.profile.username || 'U';
  root.innerHTML = `<div class="app"><aside class="sidebar">${brand()}<nav class="nav">${nav()}${state.me.admin ? navButton('admin', 'settings', 'admin') : ''}</nav><div class="sidebar-note">${icon('shield')}${esc(t('tagline'))}</div></aside><main class="main"><header class="topbar"><div class="page-title"><p class="eyebrow">Personal VPN</p><strong>${esc(t('personal'))}</strong></div><div class="mobile-brand">${brand()}</div><button type="button" class="avatar" data-action="nav:profile" aria-label="${esc(t('account'))}">${esc(username[0])}</button></header>${notice()}${content}</main><nav class="bottom-nav" aria-label="${esc(t('home'))}">${nav()}</nav></div>`;
  root.querySelectorAll('[data-percent]').forEach(el => { el.style.width = Number(el.dataset.percent) + '%'; });
  if (tg?.BackButton) { if (state.view === 'home') tg.BackButton.hide(); else tg.BackButton.show(); }
}
async function navigate(view) {
  if (!['home', 'subscriptions', 'offers', 'connect', 'profile', 'devices', 'admin', 'panel', 'inbounds'].includes(view)) return;
  if (['admin', 'panel', 'inbounds'].includes(view) && !state.me?.admin) return;
  if (view === 'admin') state.admin = null;
  state.view = view; state.error = ''; render(); window.scrollTo(0, 0);
  if (view === 'admin') { state.admin = await api('/admin'); render(); }
  if (view === 'connect' && state.me?.subscription?.can_connect) { state.url = (await api('/subscription/access')).url; render(); }
  if (view === 'devices') { state.deviceItems = null; state.deviceError = ''; render(); try { state.deviceItems = (await api('/subscription/devices')).items; } catch (error) { state.deviceError = error.message; } render(); }
}
async function loadInbounds(id, keep = false) {
  const selected = keep ? [...state.inbounds.selected] : null;
  state.inbounds = await api('/admin/panels/' + id + '/inbounds');
  state.inbounds.sid = id;
  if (selected) state.inbounds.selected = selected;
  state.view = 'inbounds'; render();
}
function openURL(value) { const url = safeHTTP(value); if (!url) return; if (tg?.openLink) tg.openLink(url); else window.open(url, '_blank', 'noopener,noreferrer'); }
root.addEventListener('click', event => {
  const target = event.target.closest('[data-action]'); if (!target || target.disabled) return;
  const action = target.dataset.action;
  if (action === 'copy') { if (state.url) { const failure = () => { document.getElementById('access-url')?.select(); toast(t('copy_failed')); }; if (navigator.clipboard?.writeText) navigator.clipboard.writeText(state.url).then(() => toast(t('copied')), failure); else failure(); } return; }
  if (action === 'open') { openURL(state.url); return; }
  if (action === 'import') { if (state.url) openURL(location.origin + '/open-client#' + new URLSearchParams({ client: state.client, url: state.url, lang: state.lang })); return; }
  run(async () => {
    if (action.startsWith('nav:')) await navigate(action.slice(4));
    else if (action.startsWith('client:') && clients[action.slice(7)]) { state.client = action.slice(7); render(); }
    else if (action === 'issue' || action.startsWith('issue:')) { await api('/subscription/issue', action === 'issue' ? {} : { server_id: Number(action.slice(6)) }); state.url = null; await reload(false); await navigate('home'); }
    else if (action === 'refresh') { await api('/subscription/refresh', {}); await reload(); }
    else if (action === 'reload') await reload();
    else if (action === 'rename') { const value = window.prompt(t('rename'), state.me.subscription?.name || ''); if (value) { await api('/subscription/rename', { name: value }); await reload(); } }
    else if (action.startsWith('device:')) { if (window.confirm(t('confirm_device'))) { state.deviceItems = (await api('/subscription/devices/remove', { id: action.slice(7) })).items; render(); } }
    else if (action.startsWith('panel:')) { const id = action.slice(6); state.panel = id === 'new' ? null : state.admin.servers.find(item => item.id === Number(id)); await navigate('panel'); }
    else if (action.startsWith('inbounds:')) await loadInbounds(Number(action.slice(9)));
    else if (action === 'inbounds-all' || action === 'inbounds-none') { state.inbounds.selected = action === 'inbounds-all' ? state.inbounds.items.filter(item => !item.ignored).map(item => item.id) : []; render(); }
    else if (action === 'inbounds-refresh') await loadInbounds(state.inbounds.sid, true);
  });
});
root.addEventListener('change', event => {
  if (event.target.id === 'language') run(async () => { await api('/language', { lang: event.target.value }); await reload(); });
  if (event.target.hasAttribute('data-inbound')) {
    const id = Number(event.target.dataset.inbound), values = new Set(state.inbounds.selected);
    if (event.target.checked) values.add(id); else values.delete(id);
    state.inbounds.selected = [...values];
    document.getElementById('selected-count').textContent = t('selected') + ': ' + values.size;
  }
});
root.addEventListener('submit', event => {
  const form = event.target.closest('[data-form]'); if (!form) return; event.preventDefault();
  const values = Object.fromEntries(new FormData(form).entries());
  run(async () => {
    if (form.dataset.form === 'limits') await api('/admin/limits', { days: Number(values.days), traffic_gb: Number(values.traffic_gb), devices: Number(values.devices), device_mode: values.device_mode });
    else if (form.dataset.form === 'web') await api('/admin/web', { url: values.url });
    else if (form.dataset.form === 'panel') {
      const body = { name: values.name, url: values.url, api_token: values.api_token, sub_base: values.sub_base };
      if (state.panel?.id) body.active = values.active === 'on';
      const result = await api('/admin/panels' + (state.panel?.id ? '/' + state.panel.id : ''), body);
      state.admin = await api('/admin'); await loadInbounds(result.id); toast(t('saved')); return;
    } else if (form.dataset.form === 'inbounds') { await api('/admin/panels/' + state.inbounds.sid + '/inbounds', { ids: state.inbounds.selected, revision: state.inbounds.revision }); await reload(false); await navigate('admin'); toast(t('saved')); return; }
    state.admin = await api('/admin'); await reload(false); render(); toast(t('saved'));
  });
});
function theme() { document.body.dataset.theme = tg?.colorScheme === 'dark' ? 'dark' : 'light'; }
(async () => {
  try {
    await translations((tg?.initDataUnsafe?.user?.language_code || 'ru').split('-')[0]);
    theme(); tg?.onEvent?.('themeChanged', theme); tg?.ready?.(); tg?.expand?.(); tg?.BackButton?.onClick(() => run(() => navigate('home')));
    if (!tg?.initData) { render(); return; }
    state.token = (await api('/auth', { init_data: tg.initData })).token;
    await reload();
  } catch (error) { state.error = error.message || 'internal_error'; render(); }
})();
