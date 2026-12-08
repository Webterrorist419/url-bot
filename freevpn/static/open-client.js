'use strict';
(async () => {
  const values = new URLSearchParams(location.hash.slice(1));
  history.replaceState(null, '', location.pathname);
  const lang = ['ru', 'en', 'zh', 'fa'].includes(values.get('lang')) ? values.get('lang') : 'ru';
  const messages = await (await fetch('/api/messages/' + lang)).json();
  document.documentElement.lang = lang; document.documentElement.dir = lang === 'fa' ? 'rtl' : 'ltr';
  const root = document.getElementById('handoff'); root.replaceChildren();
  const title = document.createElement('h1'); title.textContent = messages.add_client; root.append(title);
  const caption = document.createElement('p'); caption.className = 'caption'; caption.textContent = messages.connect_caption; root.append(caption);
  const clients = { hiddify: ['Hiddify', 'hiddify://import/', 'https://hiddify.com/'], happ: ['Happ', 'happ://add/', 'https://www.happ.su/main'], v2rayng: ['v2rayNG', 'v2rayng://install-config?url=', 'https://github.com/2dust/v2rayNG/releases'] };
  let url; try { url = new URL(values.get('url')); } catch {}
  if (!url || !['https:', 'http:'].includes(url.protocol) || url.username || url.password || !clients[values.get('client')]) { caption.textContent = messages.invalid_url; return; }
  const [name, scheme, install] = clients[values.get('client')];
  const panel = document.createElement('section'); panel.className = 'panel padded'; root.append(panel);
  const open = document.createElement('a'); open.className = 'btn green wide'; open.textContent = name; open.href = scheme + (values.get('client') === 'v2rayng' ? encodeURIComponent(url.href) : url.href); panel.append(open);
  const get = document.createElement('a'); get.className = 'btn secondary wide'; get.textContent = messages.install_app; get.href = install; get.rel = 'noopener noreferrer'; panel.append(get);
  const field = document.createElement('input'); field.className = 'link-input'; field.value = url.href; field.readOnly = true; field.setAttribute('aria-label', messages.copy); const label = document.createElement('label'); label.className = 'field spaced'; label.append(field); panel.append(label);
  const copy = document.createElement('button'); copy.className = 'btn quiet wide'; copy.textContent = messages.copy; copy.addEventListener('click', async () => { try { await navigator.clipboard.writeText(url.href); copy.textContent = messages.copied; } catch { field.select(); copy.textContent = messages.copy_failed; } }); panel.append(copy);
})();
