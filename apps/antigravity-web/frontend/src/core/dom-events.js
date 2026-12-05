/**
 * Core DOM references, lightweight EventBus, Toast/Modal primitives & formatting helpers.
 */

export const $ = id => document.getElementById(id);
export const log = $('log'), inp = $('inp'), sendBtn = $('send'), stopBtn = $('stop');
// Repaint only the visible log, without replacing text, blinking or moving scroll.
let logRepaintPending = false;
export function repaintVisibleLog() {
  if (logRepaintPending) return;
  logRepaintPending = true;
  requestAnimationFrame(() => {
    if (!log || !log.isConnected || document.hidden || !log.getClientRects().length) {
      logRepaintPending = false; return;
    }
    const value = log.style.getPropertyValue('transform');
    const priority = log.style.getPropertyPriority('transform');
    const transform = getComputedStyle(log).transform;
    const temporary = (transform === 'none' ? '' : transform + ' ') + 'translateZ(0)';
    log.style.setProperty('transform', temporary, 'important');
    const applied = log.style.getPropertyValue('transform');
    requestAnimationFrame(() => {
      if (log.style.getPropertyValue('transform') === applied) {
        if (value) log.style.setProperty('transform', value, priority);
        else log.style.removeProperty('transform');
      }
      logRepaintPending = false;
    });
  });
}
export function warmMathFonts() {
  if (!document.fonts || typeof document.fonts.load !== 'function') return;
  const fonts = ['16px KaTeX_Main', 'bold 16px KaTeX_Main', 'italic 16px KaTeX_Math',
    '16px KaTeX_AMS', '16px KaTeX_Size1', '16px KaTeX_Size2'];
  // Wait for the stylesheet, then load actual faces (Math has an italic face).
  Promise.allSettled(fonts.map(font => document.fonts.load(font)))
    .then(() => document.fonts.ready).then(repaintVisibleLog).catch(() => {});
}
export const sel = $('model'), dot = $('dot'), sessList = $('sessList');
export const side = $('side'), mask = $('mask'), hTitle = $('hTitle'), chips = $('chips');
export const toBot = $('toBot'), steerBtn = $('steerBtn'), btwBtn = $('btwBtn'), acPop = $('acPop');

// Lightweight Event Bus for decoupled cross-module messaging
const _busMap = new Map();
export const bus = {
  on(event, fn) {
    if (!_busMap.has(event)) _busMap.set(event, new Set());
    _busMap.get(event).add(fn);
    return () => bus.off(event, fn);
  },
  off(event, fn) {
    const set = _busMap.get(event);
    if (set) set.delete(fn);
  },
  emit(event, ...args) {
    const set = _busMap.get(event);
    if (!set) return;
    for (const fn of set) {
      try { fn(...args); } catch (_) {}
    }
  },
};

// Native Studio UI hooks (consumed by static/studio/studio-ui.js)
export const hooks = (window.__AGY_HOOKS__ = window.__AGY_HOOKS__ || {
  toolListeners: [],
  loadingListeners: [],
  settingsListeners: [],
  onToolUpdate(fn) { this.toolListeners.push(fn); },
  onSessionLoading(fn) { this.loadingListeners.push(fn); },
  onOpenSettings(fn) { this.settingsListeners.push(fn); },
  emitTool(el, id, toolObj) {
    for (const fn of this.toolListeners) { try { fn(el, id, toolObj); } catch (_) {} }
  },
  emitLoading(flag) {
    for (const fn of this.loadingListeners) { try { fn(!!flag); } catch (_) {} }
  },
  emitSettings(bodyEl) {
    for (const fn of this.settingsListeners) { try { fn(bodyEl); } catch (_) {} }
  },
});

export function toast(msg) {
  const t = $('toast');
  if (!t) return;
  t.textContent = msg;
  t.classList.add('on');
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.remove('on'), 1900);
}

export function esc(s) {
  return String(s).replace(/[&<>"']/g, c =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

export function toggleSide(show) {
  if (!side || !mask) return;
  const open = show !== undefined ? show : side.classList.contains('hide');
  side.classList.toggle('hide', !open);
  mask.classList.toggle('on', open && window.innerWidth <= 760);
  bus.emit('side:toggled', { open });
}

export function normTextSig(s) {
  return String(s || '').replace(/\s+/g, ' ').trim();
}

export function fmtTime(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  const diff = (Date.now() - d.getTime()) / 1000;
  if (diff < 60) return '刚刚';
  if (diff < 3600) return Math.floor(diff / 60) + '分前';
  if (diff < 86400) return Math.floor(diff / 3600) + '时前';
  return (d.getMonth() + 1) + '/' + d.getDate();
}

export function fmtSize(n) {
  if (n == null) return '';
  return n < 1024 ? n + 'B' : n < 1048576 ? (n / 1024).toFixed(1) + 'K' : (n / 1048576).toFixed(1) + 'M';
}

export function fmtN(n) {
  n = Number(n) || 0;
  if (n >= 1e6) return (n / 1e6).toFixed(2) + 'M';
  if (n >= 1e4) return (n / 1e3).toFixed(1) + 'k';
  if (n >= 1e3) return (n / 1e3).toFixed(2) + 'k';
  return String(n);
}

export function fmtCompactN(n) {
  const num = Number(n) || 0;
  const abs = Math.abs(num);
  if (abs >= 1e9) return (num / 1e9).toFixed(2).replace(/\.?0+$/, '') + 'B';
  if (abs >= 1e6) return (num / 1e6).toFixed(2).replace(/\.?0+$/, '') + 'M';
  if (abs >= 1e4) return (num / 1e3).toFixed(1).replace(/\.0$/, '') + 'K';
  return Math.round(num).toLocaleString();
}

export function _fmtElapsed(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return m > 0 ? (m + 'm ' + (r < 10 ? '0' : '') + r + 's') : (r + 's');
}

export function fmtElapsed(sec) {
  if (sec == null) return '';
  if (sec < 60) return sec + 's';
  return Math.floor(sec / 60) + 'm' + (sec % 60) + 's';
}

export function _fmtThinkSec(sec) {
  const n = Number(sec) || 0;
  if (n < 1) return '';
  if (n < 60) return n.toFixed(1).replace(/\.0$/, '') + 's';
  const m = Math.floor(n / 60);
  const r = Math.round(n % 60);
  return m + 'm' + (r ? r + 's' : '');
}

export function fmtReset(iso) {
  if (!iso) return '';
  const diff = (new Date(iso).getTime() - Date.now()) / 1000;
  if (diff <= 0) return '已重置';
  const h = Math.floor(diff / 3600), m = Math.floor((diff % 3600) / 60);
  if (h >= 24) return Math.floor(h / 24) + '天' + (h % 24) + '时后重置';
  if (h > 0) return h + '时' + m + '分后重置';
  return m + '分后重置';
}

export function closePanel(id) {
  const el = $(id);
  if (el) el.classList.remove('on');
}

export function openPanel(id) {
  const el = $(id);
  if (el) el.classList.add('on');
}

let _domEventsInit = false;
export function initDomEvents() {
  if (_domEventsInit) return;
  _domEventsInit = true;

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', warmMathFonts, { once: true });
  } else {
    warmMathFonts();
  }

  if ($('menuBtn')) $('menuBtn').onclick = () => toggleSide();
  if (mask) mask.onclick = () => toggleSide(false);
  if (side && window.innerWidth <= 760) side.classList.add('hide');

  document.querySelectorAll('[data-close]').forEach(el => {
    el.onclick = () => {
      const target = $(el.dataset.close);
      if (target) target.classList.remove('on');
    };
  });
  document.querySelectorAll('.panel').forEach(p => {
    p.onclick = e => { if (e.target === p) p.classList.remove('on'); };
  });
}
