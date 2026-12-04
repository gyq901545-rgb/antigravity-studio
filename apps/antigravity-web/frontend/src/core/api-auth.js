/**
 * Core Auth & API transport (Phase 4b ESM).
 * - Maintains private TOKEN inside module scope (NEVER attached to window).
 * - Provides unified reverse-proxy prefix URL helpers, fetch & EventSource wrappers.
 */

export const qs = new URLSearchParams(location.search);

let TOKEN = qs.get('t') || localStorage.getItem('atok') || '';
if (qs.get('t')) {
  localStorage.setItem('atok', qs.get('t'));
  const cleanUrl = new URL(location.href);
  cleanUrl.searchParams.delete('t');
  history.replaceState({}, '', cleanUrl.pathname + cleanUrl.search + cleanUrl.hash);
}

export function getToken() {
  return TOKEN;
}

export function hasToken() {
  return Boolean(TOKEN);
}

export function setToken(nextToken) {
  TOKEN = String(nextToken || '').trim();
  if (TOKEN) {
    try { localStorage.setItem('atok', TOKEN); } catch (_) {}
  }
}

export function getBasePrefix() {
  return (window.__AGY_BASE__ || '').replace(/\/+$/, '');
}

export function prefixUrl(pathOrUrl) {
  const raw = String(pathOrUrl || '');
  if (!raw) return '';
  if (/^(?:https?:|data:|blob:)/i.test(raw)) return raw;
  const base = getBasePrefix();
  if (!base) return raw;
  if (raw === base || raw.startsWith(base + '/')) return raw;
  return base + (raw.startsWith('/') ? raw : '/' + raw);
}

export function withTokenQuery(url) {
  const raw = String(url || '');
  if (!raw) return '';
  return raw + (raw.includes('?') ? '&' : '?') + 't=' + encodeURIComponent(TOKEN);
}

export const hdrs = () => ({ 'content-type': 'application/json', 'x-local-token': TOKEN });

export function authHeaders(extra) {
  return Object.assign({ 'x-local-token': TOKEN }, extra || {});
}

export function apiFetch(url, opts) {
  const init = Object.assign({}, opts || {});
  if (!init.headers) init.headers = hdrs();
  return fetch(url, init);
}

let _authCookieReady = false;

export async function ensureAuthCookie() {
  if (_authCookieReady || !TOKEN) return _authCookieReady;
  try {
    const r = await fetch('/api/auth/session', { method: 'POST', headers: hdrs(), body: '{}' });
    if (r.ok) _authCookieReady = true;
  } catch (_) {}
  return _authCookieReady;
}

export async function createEventSource(path) {
  const okCookie = await ensureAuthCookie();
  // 优先走 HttpOnly Cookie 鉴权，彻底避免把明文 TOKEN 拼进 EventSource URL 与服务端日志
  const url = okCookie
    ? path
    : (path + (path.includes('?') ? '&' : '?') + 't=' + encodeURIComponent(TOKEN));
  return new EventSource(url);
}

// token 无效时给出可输入的界面，而不是干巴巴报错
export function showTokenGate(logEl) {
  if (!logEl) return;
  logEl.innerHTML = '';
  const box = document.createElement('div');
  box.className = 'tip';
  box.style.cssText = 'text-align:center;padding:24px 16px';
  box.innerHTML = '<div style="font-size:15px;color:var(--txt);margin-bottom:8px">' +
    '需要访问令牌</div>' +
    '<div style="font-size:12.5px;color:var(--dim2);margin-bottom:14px">' +
    '粘贴 token，或直接用带 ?t= 的链接打开</div>';
  const row = document.createElement('div');
  row.style.cssText = 'display:flex;gap:8px;max-width:380px;margin:0 auto';
  const ip = document.createElement('input');
  ip.className = 'in'; ip.placeholder = 'ag-xxxxxxxx';
  ip.style.flex = '1';
  const bt = document.createElement('button');
  bt.className = 'btn'; bt.textContent = '进入';
  row.appendChild(ip); row.appendChild(bt);
  box.appendChild(row);
  const hint = document.createElement('div');
  hint.style.cssText = 'font-size:11.5px;color:var(--dim2);margin-top:12px';
  hint.textContent = '完整链接示例：' + location.origin + '/?t=你的token';
  box.appendChild(hint);
  logEl.appendChild(box);
  const go = () => {
    const v = ip.value.trim();
    if (!v) return;
    localStorage.setItem('atok', v);
    location.href = location.pathname + '?t=' + encodeURIComponent(v);
  };
  bt.onclick = go;
  ip.addEventListener('keydown', e => { if (e.key === 'Enter') go(); });
  ip.focus();
}
