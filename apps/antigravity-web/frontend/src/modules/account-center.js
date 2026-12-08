/**
 * Unified Account & Quota Center v2 (Phase 4 ESM).
 * Combines: per-slot background OAuth binding (zero chat interruption, PKCE anti-clobber),
 * dual-window quota visualization with local reset inference, smart best-slot recommendation,
 * active-work guard, Google tunnel probe, AES-256-GCM vault export/import, and audit log.
 */
import { hdrs, getToken } from '../core/api-auth.js';
import { toast, esc } from '../core/dom-events.js';
import { store } from '../core/store.js';
import { renderAcctCard } from './theme-studio.js';
import { fillModels } from './sessions.js';

let _dialog = null;
let _styleInjected = false;
let _state = {
  tab: 'slots',           // 'slots' | 'audit' | 'policy'
  view: 'grid',           // 'grid' | 'list'
  countryFilter: 'ALL',   // 'ALL' | 'US' | 'JP'
  sortBy: 'default',      // 'default' | 'gemini' | 'claude'
  openMenuSlotId: '',     // slotId whose '...' popover menu is open
  maskEmails: false,
  maskInitialized: false,
  auditOnlyErrors: false,
  slotsInfo: null,
  quotaSnap: null,
  activeFlows: {},
  auditEntries: [],
  busy: false,
  subModal: null,         // { type: 'login'|'recommend'|'import_token'|'create'|'active_guard', ... }
};
let _pollTimer = null;
let _countdownTimer = null;

function gateUrlFor(authUrl, runId, slotId) {
  const base = (typeof window !== 'undefined' && window.__AGY_BASE__) || '';
  let href = base + '/static/oauth-gate.html?u=' + encodeURIComponent(authUrl || '') +
    '&rid=' + encodeURIComponent(runId || 0) +
    (slotId ? ('&slot=' + encodeURIComponent(slotId)) : '');
  let tok = '';
  try { tok = getToken() || ''; } catch (_) {}
  if (tok) href += '#t=' + encodeURIComponent(tok);
  return href;
}

async function apiJson(url, options = {}) {
  const r = await fetch(url, {
    ...options,
    headers: { ...hdrs(), ...(options.method ? { 'Content-Type': 'application/json' } : {}) },
    cache: 'no-store',
  });
  const d = await r.json().catch(() => ({}));
  return { ok: r.ok, status: r.status, data: d };
}

function fmtTime(ts) {
  if (!ts) return '尚未查询';
  return new Date(ts * 1000).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false });
}

function fmtReset(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  const diff = d.getTime() - Date.now();
  if (diff <= 0) return '已到重置点';
  const mins = Math.round(diff / 60000);
  if (mins < 60) return mins + 'm 后';
  const hrs = Math.floor(mins / 60);
  const rem = mins % 60;
  if (hrs < 24) return hrs + 'h' + (rem ? rem + 'm' : '') + ' 后';
  return Math.floor(hrs / 24) + 'd' + (hrs % 24 ? (hrs % 24) + 'h' : '') + ' 后';
}

function fmtCountdown(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return String(m).padStart(2, '0') + ':' + String(r).padStart(2, '0');
}

function pctColor(p) {
  if (p === null || p === undefined) return 'var(--dim2,#64748b)';
  if (p >= 50) return 'var(--ok,#35d29a)';
  if (p >= 20) return 'var(--warn,#ffb454)';
  return 'var(--err,#ff6b81)';
}

function ringSvg(pct, label, resetSub, estimated, compact = false) {
  const valid = typeof pct === 'number' && Number.isFinite(pct) && pct >= 0 && pct <= 100;
  const isZero = valid && pct <= 0.05;
  const col = valid ? pctColor(pct) : 'var(--dim2,#64748b)';
  const trackCol = isZero ? 'rgba(255,107,129,.35)' : 'var(--line,#293645)';
  const textCol = isZero ? 'var(--err,#ff6b81)' : 'var(--txt,#e7eef7)';
  const dash = valid && pct > 0 ? ((pct * 2.51327).toFixed(1) + ' 251.327') : '0 252';
  const szCls = compact ? 'ac-ring compact' : 'ac-ring';
  return '<div class="' + szCls + '" title="' + esc(label + (resetSub ? (' · ' + resetSub) : '')) + '">' +
    '<svg viewBox="0 0 96 96" aria-hidden="true">' +
    '<circle cx="48" cy="48" r="40" fill="none" stroke="' + trackCol + '" stroke-width="8"/>' +
    '<circle cx="48" cy="48" r="40" fill="none" stroke="' + col + '" stroke-width="8" stroke-linecap="round" ' +
    (estimated ? 'stroke-dasharray="6 4" ' : 'stroke-dasharray="' + dash + '" ') +
    'transform="rotate(-90 48 48)"/>' +
    '<text x="48" y="54" text-anchor="middle" style="fill:' + textCol + '">' + (valid ? (estimated ? '≈' : '') + Math.round(pct) + '%' : '—') + '</text>' +
    '</svg>' +
    '<div class="ac-ring-lbl">' + esc(label) + '</div>' +
    '<div class="ac-ring-sub">' + esc(resetSub || '—') + '</div></div>';
}

function extractFourBuckets(quotas) {
  const list = Array.isArray(quotas) ? quotas : [];
  const isClaudeGrp = q => /claude|gpt|3p|third/i.test(String(q.group || ''));
  const isGeminiGrp = q => /gemini/i.test(String(q.group || '')) && !isClaudeGrp(q);
  const pickWin = (arr, kind) => arr.find(q => {
    const w = String(q.window || '').toLowerCase();
    const l = String(q.label || '').toLowerCase();
    return kind === '5h' ? (w === '5h' || /five|5.hour/i.test(l)) : (w === 'weekly' || /week/i.test(l));
  });
  const gemArr = list.filter(isGeminiGrp);
  const cldArr = list.filter(isClaudeGrp);
  return {
    gem5h: bucketDisplay(pickWin(gemArr, '5h')),
    gemWk: bucketDisplay(pickWin(gemArr, 'weekly')),
    cld5h: bucketDisplay(pickWin(cldArr, '5h')),
    cldWk: bucketDisplay(pickWin(cldArr, 'weekly')),
  };
}

function renderFourRings(quotas, compact = false) {
  const b = extractFourBuckets(quotas);
  return '<div class="ac-rings-4' + (compact ? ' compact' : '') + '">' +
    ringSvg(b.gem5h.pct, 'Gemini 5h', b.gem5h.estimated ? '✨已重置' : b.gem5h.reset, b.gem5h.estimated, compact) +
    ringSvg(b.gemWk.pct, 'Gemini 周', b.gemWk.estimated ? '✨已重置' : b.gemWk.reset, b.gemWk.estimated, compact) +
    ringSvg(b.cld5h.pct, 'Claude 5h', b.cld5h.estimated ? '✨已重置' : b.cld5h.reset, b.cld5h.estimated, compact) +
    ringSvg(b.cldWk.pct, 'Claude 周', b.cldWk.estimated ? '✨已重置' : b.cldWk.reset, b.cldWk.estimated, compact) +
    '</div>';
}

function slotSortScore(slot, kind) {
  const b = extractFourBuckets(slot.quotas);
  const five = kind === 'claude' ? b.cld5h.pct : b.gem5h.pct;
  const wk = kind === 'claude' ? b.cldWk.pct : b.gemWk.pct;
  if (five === null && wk === null) return -1;
  if (wk !== null && wk <= 5) return 0;
  return Math.min(five ?? wk, wk ?? five) * 100 + (wk ?? 0);
}

function bucketDisplay(b) {
  if (!b) return { pct: null, estimated: false, reset: '—' };
  if (b.estimatedReset && typeof b.estimatedPct === 'number') {
    return { pct: b.estimatedPct, estimated: true, reset: '预计已重置' };
  }
  const p = typeof b.pct === 'number' && Number.isFinite(b.pct) ? b.pct : null;
  return { pct: p, estimated: false, reset: fmtReset(b.resetAt) };
}

function displayEmail(slot) {
  if (!slot || !slot.loggedIn) return '未绑定 Google 账号';
  if (_state.maskEmails) return slot.maskedEmail || slot.email || '已登录';
  return slot.email || '已登录';
}

function injectStyles() {
  if (_styleInjected) return;
  _styleInjected = true;
  const st = document.createElement('style');
  st.id = 'accountCenterStyles';
  st.textContent = `
  #accountCenterDialog{width:min(1060px,calc(100vw - 24px));max-width:none;max-height:calc(100dvh - 28px);margin:auto;padding:0;border:1px solid var(--line2,#354555);border-radius:18px;background:var(--bg2,#111721);color:var(--txt,#e7eef7);box-shadow:0 24px 80px rgba(0,0,0,.65);font-family:inherit;font-size:14px;overflow:hidden;display:none;flex-direction:column}
  #accountCenterDialog[open]{display:flex}
  #accountCenterDialog::backdrop{background:rgba(4,9,16,.72);backdrop-filter:blur(4px)}
  #accountCenterDialog *{box-sizing:border-box}
  .ac-head{display:flex;align-items:center;gap:10px;padding:14px 18px;border-bottom:1px solid var(--line,#293645);background:var(--bg2,#111721);flex-wrap:wrap}
  .ac-head h2{margin:0;font-size:18px;font-weight:700;display:flex;align-items:center;gap:8px;flex:1;min-width:160px}
  .ac-head-actions{display:flex;align-items:center;gap:7px;flex-wrap:wrap}
  .ac-btn{font:inherit;font-size:12.5px;font-weight:600;min-height:36px;padding:6px 12px;border-radius:10px;border:1px solid var(--line2,#354555);background:var(--bg3,#1a2431);color:var(--txt,#e7eef7);cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:5px;transition:transform .12s ease,opacity .12s ease,border-color .15s ease;white-space:nowrap}
  .ac-btn:hover:not(:disabled){border-color:var(--acc,#4c9aff)}
  .ac-btn:active:not(:disabled){transform:scale(.97)}
  .ac-btn:disabled{opacity:.48;cursor:not-allowed}
  .ac-btn.primary{background:var(--acc,#4c9aff);border-color:var(--acc,#4c9aff);color:#061322}
  .ac-btn.ok{background:rgba(53,210,154,.16);border-color:rgba(53,210,154,.5);color:var(--ok,#35d29a)}
  .ac-btn.danger{background:rgba(239,68,68,.14);border-color:rgba(239,68,68,.45);color:#fca5a5}
  .ac-btn.sm{min-height:30px;padding:4px 9px;font-size:12px;border-radius:8px}
  .ac-scroll{flex:1;overflow:auto;padding:16px 18px 20px;display:flex;flex-direction:column;gap:14px;position:relative}
  .ac-hero-slim{background:linear-gradient(135deg,rgba(76,154,255,.10),rgba(53,210,154,.05));border:1px solid var(--line2,#354555);border-radius:12px;padding:9px 13px;display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;font-size:12.5px}
  .ac-hero-slim-left{display:flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:0;flex:1}
  .ac-hero-slim-right{display:flex;align-items:center;gap:7px;flex-wrap:wrap}
  .ac-pill.pro{background:rgba(245,158,11,.18);color:#fcd34d;border-color:rgba(245,158,11,.45)}
  .ac-pill.ultra{background:rgba(168,85,247,.20);color:#d8b4fe;border-color:rgba(168,85,247,.48)}
  .ac-menu-wrap{position:relative;margin-left:auto}
  .ac-menu-pop{position:absolute;right:0;bottom:calc(100% + 6px);min-width:148px;background:var(--bg2,#111721);border:1px solid var(--line2,#354555);border-radius:11px;padding:5px;box-shadow:0 12px 32px rgba(0,0,0,.6);z-index:15;display:flex;flex-direction:column;gap:3px}
  .ac-menu-item{font:inherit;font-size:12px;text-align:left;padding:7px 10px;border:none;border-radius:7px;background:transparent;color:var(--txt,#e7eef7);cursor:pointer;display:flex;align-items:center;gap:7px;white-space:nowrap}
  .ac-menu-item:hover{background:var(--bg3,#1a2431)}
  .ac-menu-item.danger{color:#fca5a5}
  .ac-rings-4{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;align-items:start}
  .ac-rings-4.compact{gap:6px;padding:4px 0}
  .ac-ring{width:68px;text-align:center;margin:0 auto}
  .ac-ring svg{width:64px;height:64px;display:block;margin:0 auto}
  .ac-ring text{font-size:21px;font-weight:700;fill:var(--txt,#e7eef7);font-variant-numeric:tabular-nums}
  .ac-ring-lbl{font-size:11px;font-weight:600;color:var(--txt,#e7eef7);margin-top:3px;white-space:nowrap}
  .ac-ring-sub{font-size:10px;color:var(--dim,#a0afc1);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .ac-ring.compact{width:100%;max-width:66px}
  .ac-ring.compact svg{width:54px;height:54px}
  .ac-ring.compact text{font-size:22px}
  .ac-ring.compact .ac-ring-lbl{font-size:10.5px}
  .ac-ring.compact .ac-ring-sub{font-size:9.5px}
  .ac-pill{display:inline-flex;align-items:center;gap:4px;font-size:11px;font-weight:700;padding:2px 8px;border-radius:999px;border:1px solid transparent}
  .ac-pill.us{background:rgba(59,130,246,.16);color:#93c5fd;border-color:rgba(59,130,246,.4)}
  .ac-pill.jp{background:rgba(244,63,94,.14);color:#fda4af;border-color:rgba(244,63,94,.38)}
  .ac-pill.ok{background:rgba(53,210,154,.15);color:var(--ok,#35d29a);border-color:rgba(53,210,154,.35)}
  .ac-pill.warn{background:rgba(255,180,84,.16);color:var(--warn,#ffb454);border-color:rgba(255,180,84,.38)}
  .ac-pill.err{background:rgba(239,68,68,.18);color:#fca5a5;border-color:rgba(239,68,68,.45)}
  .ac-pill.dim{background:var(--bg3,#1a2431);color:var(--dim,#a0afc1);border-color:var(--line,#293645)}
  .ac-danger-bar{background:rgba(239,68,68,.18);border:1.5px solid #ef4444;color:#fecaca;border-radius:12px;padding:10px 13px;font-size:12.5px;font-weight:600;line-height:1.5}
  .ac-tabs{display:flex;align-items:center;gap:6px;border-bottom:1px solid var(--line,#293645);padding-bottom:8px;flex-wrap:wrap}
  .ac-tab{font:inherit;font-size:13px;font-weight:600;padding:6px 12px;border-radius:9px;border:1px solid transparent;background:transparent;color:var(--dim,#a0afc1);cursor:pointer}
  .ac-tab.on{background:var(--bg3,#1a2431);color:var(--txt,#e7eef7);border-color:var(--line2,#354555)}
  .ac-toolbar{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
  .ac-filters{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
  .ac-select,.ac-input,.ac-textarea{font:inherit;font-size:12.5px;background:var(--bg,#0b1017);color:var(--txt,#e7eef7);border:1px solid var(--line2,#354555);border-radius:9px;padding:6px 10px}
  .ac-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}
  .ac-grid.list{grid-template-columns:1fr}
  .ac-card{background:var(--bg3,#1a2431);border:1px solid var(--line,#293645);border-radius:13px;padding:12px 13px;display:flex;flex-direction:column;gap:9px;min-width:0}
  .ac-card.active{border-color:var(--acc,#4c9aff);box-shadow:0 0 0 1px rgba(76,154,255,.25)}
  .ac-card.alert{border-color:#ef4444;background:rgba(239,68,68,.08)}
  .ac-card.disabled{opacity:.68}
  .ac-card.logging{border-color:var(--warn,#ffb454);box-shadow:0 0 0 1px rgba(255,180,84,.28)}
  .ac-card-head{display:flex;align-items:flex-start;justify-content:space-between;gap:6px}
  .ac-card-name{font-size:14px;font-weight:700;overflow-wrap:anywhere}
  .ac-card-email{font-size:12px;color:var(--acc,#4c9aff);overflow-wrap:anywhere}
  .ac-card-note{font-size:11.5px;color:var(--dim,#a0afc1);display:flex;align-items:center;gap:6px;flex-wrap:wrap}
  .ac-bar-row{display:flex;flex-direction:column;gap:4px}
  .ac-bar-top{display:flex;justify-content:space-between;font-size:11.5px;color:var(--dim,#a0afc1);font-variant-numeric:tabular-nums}
  .ac-bar-track{height:7px;border-radius:999px;background:var(--bg,#0b1017);overflow:hidden;border:1px solid var(--line,#293645)}
  .ac-bar-fill{height:100%;border-radius:999px;transition:width .25s ease}
  .ac-card-foot{display:flex;align-items:center;gap:6px;flex-wrap:wrap;padding-top:4px;border-top:1px solid var(--line,#293645)}
  .ac-audit-list{display:flex;flex-direction:column;gap:7px}
  .ac-audit-row{background:var(--bg3,#1a2431);border:1px solid var(--line,#293645);border-radius:10px;padding:9px 11px;display:flex;align-items:flex-start;justify-content:space-between;gap:10px;font-size:12.5px}
  .ac-policy-grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}
  .ac-panel{background:var(--bg3,#1a2431);border:1px solid var(--line,#293645);border-radius:13px;padding:14px;display:flex;flex-direction:column;gap:10px}
  .ac-panel h3{margin:0;font-size:14px}
  .ac-row{display:flex;align-items:center;justify-content:space-between;gap:10px;font-size:12.5px}
  .ac-sub-backdrop{position:fixed;inset:0;background:rgba(4,9,16,.72);display:flex;align-items:center;justify-content:center;z-index:20;padding:16px}
  .ac-sub-card{width:min(620px,100%);max-height:88dvh;overflow:auto;background:var(--bg2,#111721);border:1px solid var(--line2,#354555);border-radius:16px;padding:16px 18px;display:flex;flex-direction:column;gap:12px;box-shadow:0 20px 60px rgba(0,0,0,.7)}
  .ac-sub-head{display:flex;align-items:center;justify-content:space-between;gap:8px}
  .ac-sub-head h3{margin:0;font-size:16px}
  .ac-two-col{display:grid;grid-template-columns:1fr 1fr;gap:10px}
  .ac-step-box{background:var(--bg3,#1a2431);border:1px solid var(--line2,#354555);border-radius:12px;padding:11px 12px;display:flex;flex-direction:column;gap:8px;font-size:12.5px}
  @media(max-width:860px){.ac-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.ac-policy-grid,.ac-two-col{grid-template-columns:1fr}}
  @media(max-width:560px){#accountCenterDialog{width:calc(100vw - 12px);max-height:calc(100dvh - 12px);border-radius:14px}.ac-grid{grid-template-columns:1fr}.ac-head,.ac-scroll{padding:12px}}
  `;
  document.head.appendChild(st);
}

function stopTimers() {
  if (_pollTimer) { clearInterval(_pollTimer); _pollTimer = null; }
  if (_countdownTimer) { clearInterval(_countdownTimer); _countdownTimer = null; }
}

function startTimers() {
  stopTimers();
  _countdownTimer = setInterval(() => {
    if (!_dialog || !_dialog.open) return;
    let changed = false;
    for (const sid of Object.keys(_state.activeFlows || {})) {
      const f = _state.activeFlows[sid];
      if (f && f.active && f.expiresIn > 0) {
        f.expiresIn = Math.max(0, f.expiresIn - 1);
        changed = true;
      }
    }
    if (changed) {
      _dialog.querySelectorAll('[data-flow-cd]').forEach(el => {
        const sid = el.getAttribute('data-flow-cd');
        const f = (_state.activeFlows || {})[sid];
        if (f) el.textContent = fmtCountdown(f.expiresIn);
      });
    }
  }, 1000);

  _pollTimer = setInterval(async () => {
    if (!_dialog || !_dialog.open || document.hidden) return;
    const hasRefresh = Boolean(_state.quotaSnap && _state.quotaSnap.refreshing);
    const hasFlows = Object.keys(_state.activeFlows || {}).length > 0;
    if (hasRefresh || hasFlows) {
      await fetchAll({ quiet: true });
    }
  }, 2200);
}

async function fetchAll({ quiet = false } = {}) {
  try {
    const [slotsR, quotaR, loginR] = await Promise.all([
      apiJson('/api/account/slots'),
      apiJson('/api/quota/accounts'),
      apiJson('/api/account/login_status'),
    ]);
    if (slotsR.ok && slotsR.data) {
      _state.slotsInfo = slotsR.data;
      store.ACCT_INFO.slotsInfo = slotsR.data;
      if (!_state.maskInitialized) {
        _state.maskEmails = Boolean(slotsR.data.maskEmailsDefault);
        _state.maskInitialized = true;
      }
    }
    if (quotaR.ok && quotaR.data) {
      _state.quotaSnap = quotaR.data;
      const groups = [...new Set((quotaR.data.slots || []).flatMap(s => (s.quotas || []).map(q => q.group)))];
      if (groups.length && !groups.includes(_state.group)) {
        _state.group = groups.find(g => /gemini/i.test(g)) || groups[0];
      }
    }
    if (loginR.ok && loginR.data) {
      _state.activeFlows = loginR.data.activeFlows || {};
      // If login subModal is open and target flow finished, update modal cleanly
      if (_state.subModal && _state.subModal.type === 'login') {
        const targetSid = _state.subModal.slotId;
        const lr2 = await apiJson('/api/account/login_status?slotId=' + encodeURIComponent(targetSid));
        if (lr2.ok && lr2.data) {
          _state.subModal.flow = lr2.data;
          if (lr2.data.done && !lr2.data.error && !_state.subModal.notifiedDone) {
            _state.subModal.notifiedDone = true;
            toast('✅ 槽位 ' + targetSid + ' 登录完成' + (lr2.data.email ? ('：' + lr2.data.email) : ''));
          }
        }
      }
    }
    if (_state.tab === 'audit') {
      await fetchAudit();
    }
    render();
  } catch (e) {
    if (!quiet) toast('加载账号中心失败：' + e.message);
  }
}

async function fetchAudit() {
  const r = await apiJson('/api/account/audit?limit=200' + (_state.auditOnlyErrors ? '&errors=1' : ''));
  if (r.ok && r.data) _state.auditEntries = r.data.entries || [];
}

function mergeSlotRows() {
  const slots = (_state.slotsInfo && _state.slotsInfo.slots) || [];
  const qById = new Map(((_state.quotaSnap && _state.quotaSnap.slots) || []).map(x => [x.id, x]));
  return slots.map(s => {
    const q = qById.get(s.id) || {};
    return {
      ...s,
      quotas: q.quotas || [],
      quotaStatus: q.status || 'unknown',
      quotaError: q.error || '',
      tier: q.tier || '',
      fetchedAt: q.fetchedAt || 0,
      stale: Boolean(q.stale),
      manualRetryAfter: q.manualRetryAfter || 0,
      estimatedAnyReset: Boolean(q.estimatedAnyReset),
      flow: (_state.activeFlows || {})[s.id] || null,
    };
  });
}

async function doSwitchSlot(slotId, { force = false } = {}) {
  if (_state.busy) return;
  _state.busy = true;
  render();
  try {
    const { ok, status, data } = await apiJson('/api/account/slots/switch', {
      method: 'POST',
      body: JSON.stringify({ slotId, force }),
    });
    if (!ok) {
      if (status === 409 && data.code === 'ACTIVE_WORK_GUARD') {
        _state.subModal = { type: 'active_guard', slotId, activeRuns: data.activeRuns || 1, message: data.error };
        render();
        return;
      }
      toast('⚠️ ' + (data.error || ('切换失败 HTTP ' + status)));
      return;
    }
    _state.subModal = null;
    if (data.email !== undefined) store.ACCT_INFO.email = data.email || '';
    if (data.tier) store.TIER = data.tier;
    if (Array.isArray(data.models) && data.models.length) fillModels(data.models);
    if (data.slotsInfo) store.ACCT_INFO.slotsInfo = data.slotsInfo;
    renderAcctCard();
    toast('✅ 已切换至 ' + (data.slotName || slotId) + (data.email ? ('（' + data.email + '）') : ''));
    await fetchAll({ quiet: true });
  } finally {
    _state.busy = false;
    render();
  }
}

async function openLoginModal(slotId, { force = false, logoutFirst = false } = {}) {
  _state.subModal = { type: 'login', slotId, loading: true, flow: null, notifiedDone: false };
  render();
  const { ok, data } = await apiJson('/api/account/auth', {
    method: 'POST',
    body: JSON.stringify({ methodId: 'oauth-personal', slotId, force, logoutFirst }),
  });
  if (!ok) {
    _state.subModal = { type: 'login', slotId, loading: false, flow: { error: data.error || '启动登录失败' } };
    render();
    return;
  }
  _state.subModal = { type: 'login', slotId, loading: false, flow: data, notifiedDone: false };
  if (data.activeFlows) _state.activeFlows = data.activeFlows;
  render();
}

async function openRecommendModal(country = '') {
  _state.subModal = { type: 'recommend', loading: true, country, data: null };
  render();
  const url = '/api/account/recommend' + (country ? ('?country=' + encodeURIComponent(country)) : '');
  const { ok, data } = await apiJson(url);
  _state.subModal = { type: 'recommend', loading: false, country, data: ok ? data : { error: data.error || '推荐查询失败' } };
  render();
}

async function doRefreshQuota(slotId) {
  const { ok, data } = await apiJson('/api/quota/accounts/refresh', {
    method: 'POST',
    body: JSON.stringify(slotId ? { slot: slotId } : {}),
  });
  if (!ok) {
    toast('刷新失败：' + (data.error || '未知错误'));
    return;
  }
  _state.quotaSnap = data;
  toast(data.refreshing ? '⏳ 已开始手动只读查询额度（12s 单槽保护）…' : '暂无可刷新的账号或刚刷新过（3s 防抖）');
  render();
}

async function doProbeTunnel(slotId) {
  toast('⏳ 正在探测该槽位 Google 隧道…');
  const { ok, data } = await apiJson('/api/account/slots/probe_exit', {
    method: 'POST',
    body: JSON.stringify({ slotId, force: true }),
  });
  if (!ok) {
    toast('探测失败：' + (data.error || '未知错误'));
    return;
  }
  const p = data.probe || {};
  toast(p.ok ? ('✅ Google 隧道正常（' + p.latencyMs + 'ms）') : ('🚨 ' + (p.error || '隧道不可达')));
  await fetchAll({ quiet: true });
}

function renderTierPill(tier) {
  const t = String(tier || '').toUpperCase();
  if (t === 'ULTRA') return '<span class="ac-pill ultra">ULTRA</span>';
  if (t === 'PRO') return '<span class="ac-pill pro">PRO</span>';
  if (t === 'FREE') return '<span class="ac-pill dim">FREE</span>';
  return '';
}

function renderHero(rows) {
  const act = rows.find(r => r.active) || rows[0];
  if (!act) return '';
  const lockedC = act.lockedCountry || 'US';
  const tp = act.tunnelProbe;
  const tunnelBadge = tp
    ? (tp.ok
      ? '<span class="ac-pill ok">● 隧道 ' + tp.latencyMs + 'ms</span>'
      : '<span class="ac-pill err">● 隧道异常</span>')
    : '<span class="ac-pill dim">○ 隧道未测</span>';

  let html = '<div class="ac-hero-slim">' +
    '<div class="ac-hero-slim-left">' +
    '<span class="ac-pill ok">● 当前</span>' +
    '<b>' + esc(act.name) + '</b>' +
    renderTierPill(act.tier) +
    '<span style="color:var(--acc);word-break:break-all">' + esc(displayEmail(act)) + '</span>' +
    '<span class="ac-pill ' + (lockedC === 'JP' ? 'jp' : 'us') + '">🔒 ' + esc(act.lockedCountryLabel || lockedC) + '</span>' +
    tunnelBadge +
    '</div>' +
    '<div class="ac-hero-slim-right">' +
    '<button type="button" class="ac-btn sm" data-probe="' + esc(act.id) + '">🛰️ 测隧道</button>' +
    '</div></div>';

  const alert = _state.slotsInfo && _state.slotsInfo.activeAlert;
  if (alert && alert.message) {
    html += '<div class="ac-danger-bar">' + esc(alert.message) + '</div>';
  }
  return html;
}

function renderSlotsTab(rows) {
  const regions = (_state.slotsInfo && _state.slotsInfo.regions) || [];
  let filtered = rows.filter(r => _state.countryFilter === 'ALL' || (r.lockedCountry || 'US') === _state.countryFilter);
  if (_state.sortBy === 'gemini' || _state.sortBy === 'claude') {
    filtered = [...filtered].sort((a, b) => slotSortScore(b, _state.sortBy) - slotSortScore(a, _state.sortBy));
  }
  const refreshing = Boolean(_state.quotaSnap && _state.quotaSnap.refreshing);

  const toolbar = '<div class="ac-toolbar">' +
    '<div class="ac-filters">' +
    ['ALL', 'US', 'JP'].map(c => {
      const lbl = c === 'ALL' ? ('全部 (' + rows.length + ')') : (c === 'US' ? '🇺🇸 美国' : '🇯🇵 日本');
      return '<button type="button" class="ac-btn sm' + (_state.countryFilter === c ? ' primary' : '') + '" data-cf="' + c + '">' + lbl + '</button>';
    }).join('') +
    '<select id="acSortSel" class="ac-select">' +
    '<option value="default"' + (_state.sortBy === 'default' ? ' selected' : '') + '>默认顺序</option>' +
    '<option value="gemini"' + (_state.sortBy === 'gemini' ? ' selected' : '') + '>按 Gemini 余量↓</option>' +
    '<option value="claude"' + (_state.sortBy === 'claude' ? ' selected' : '') + '>按 Claude 余量↓</option>' +
    '</select></div>' +
    '<div class="ac-filters">' +
    '<button type="button" class="ac-btn sm' + (_state.view === 'grid' ? ' primary' : '') + '" data-view="grid">⊞ 网格</button>' +
    '<button type="button" class="ac-btn sm' + (_state.view === 'list' ? ' primary' : '') + '" data-view="list">☰ 列表</button>' +
    '<button type="button" class="ac-btn sm" id="acRefreshAll"' + (refreshing ? ' disabled' : '') + '>' + (refreshing ? '⏳ 刷新中…' : '🔄 刷新全部') + '</button>' +
    '</div></div>';

  const cards = filtered.map(s => {
    const lockedC = s.lockedCountry || 'US';
    const hasAlert = Boolean(s.countryAlert && s.countryAlert.message);
    const cls = ['ac-card'];
    if (s.active) cls.push('active');
    if (hasAlert) cls.push('alert');
    if (s.disabled) cls.push('disabled');
    if (s.flow && s.flow.active) cls.push('logging');

    const regOpts = regions.map(r => {
      const mismatch = r.country && r.country !== lockedC;
      return '<option value="' + esc(r.id) + '"' + (s.region === r.id ? ' selected' : '') + (mismatch ? ' disabled' : '') + '>' +
        esc(mismatch ? ('⛔ [跨国禁止] ' + r.label) : r.label) + '</option>';
    }).join('');

    let statusPill = s.active ? '<span class="ac-pill ok">● 使用中</span>'
      : s.disabled ? '<span class="ac-pill dim">已禁用</span>'
      : !s.loggedIn ? '<span class="ac-pill dim">空槽</span>'
      : s.health === 'forbidden' ? '<span class="ac-pill err">403受限</span>'
      : s.health === 'verify_required' ? '<span class="ac-pill warn">需验证</span>'
      : '<span class="ac-pill ok">就绪</span>';

    const flowBanner = (s.flow && s.flow.active)
      ? '<div style="background:rgba(255,180,84,.14);border:1px solid rgba(255,180,84,.45);border-radius:9px;padding:6px 9px;font-size:11.5px;display:flex;align-items:center;justify-content:space-between;gap:6px">' +
        '<span>⏳ 绑号会话 #' + esc(s.flow.runId) + ' · 剩余 <b data-flow-cd="' + esc(s.id) + '">' + fmtCountdown(s.flow.expiresIn) + '</b></span>' +
        '<button type="button" class="ac-btn sm primary" data-bind="' + esc(s.id) + '">继续提交</button></div>'
      : '';

    const menuOpen = _state.openMenuSlotId === s.id;
    const menuItems = [
      s.loggedIn ? '<button type="button" class="ac-menu-item" data-bind="' + esc(s.id) + '">🔑 ' + (s.active ? '换号 / 重登' : '后台换号') + '</button>' : '',
      '<button type="button" class="ac-menu-item" data-probe="' + esc(s.id) + '">🛰️ 探测 Google 隧道</button>',
      '<button type="button" class="ac-menu-item" data-note="' + esc(s.id) + '">📝 编辑备注</button>',
      !s.loggedIn ? '' : '<button type="button" class="ac-menu-item" data-import-tok="' + esc(s.id) + '">📥 覆盖导入凭证</button>',
      !s.active ? '<button type="button" class="ac-menu-item" data-toggle-dis="' + esc(s.id) + '">' + (s.disabled ? '✅ 启用槽位' : '⏸️ 禁用槽位') + '</button>' : '',
      (!s.active && s.id !== 'slot-1') ? '<button type="button" class="ac-menu-item danger" data-del="' + esc(s.id) + '">🗑️ 移除槽位</button>' : '',
    ].filter(Boolean).join('');

    const moreMenu = '<div class="ac-menu-wrap">' +
      '<button type="button" class="ac-btn sm" data-menu-toggle="' + esc(s.id) + '" aria-label="更多操作">⋯</button>' +
      (menuOpen ? ('<div class="ac-menu-pop">' + menuItems + '</div>') : '') +
      '</div>';

    const footBtns = s.active
      ? '<button type="button" class="ac-btn sm" data-bind="' + esc(s.id) + '">🔑 换号</button>' +
        '<button type="button" class="ac-btn sm" data-refresh="' + esc(s.id) + '"' + (!s.loggedIn ? ' disabled' : '') + '>🔄 刷新</button>' +
        moreMenu
      : (s.loggedIn
        ? '<button type="button" class="ac-btn sm primary" data-switch="' + esc(s.id) + '"' + (_state.busy ? ' disabled' : '') + '>切换</button>' +
          '<button type="button" class="ac-btn sm" data-refresh="' + esc(s.id) + '">🔄 刷新</button>' +
          moreMenu
        : '<button type="button" class="ac-btn sm primary" data-bind="' + esc(s.id) + '">🔑 后台绑号</button>' +
          '<button type="button" class="ac-btn sm" data-import-tok="' + esc(s.id) + '">📥 导入</button>' +
          moreMenu);

    return '<section class="' + cls.join(' ') + '" data-slot="' + esc(s.id) + '">' +
      '<div class="ac-card-head">' +
      '<div class="ac-card-name">' + esc(s.name) + '</div>' +
      '<div style="display:flex;gap:4px;flex-wrap:wrap;justify-content:flex-end">' +
      renderTierPill(s.tier) + statusPill +
      '<span class="ac-pill ' + (lockedC === 'JP' ? 'jp' : 'us') + '">🔒 ' + esc(lockedC) + '</span></div></div>' +
      '<div class="ac-card-email">📧 ' + esc(displayEmail(s)) + '</div>' +
      '<div class="ac-card-note"><span>ID:' + esc(s.installationIdShort || '----') + '</span>' +
      (s.note ? ('<span>· ' + esc(s.note) + '</span>') : '') +
      (s.fetchedAt ? ('<span>· ' + esc(fmtTime(s.fetchedAt)) + '</span>') : '') + '</div>' +
      flowBanner +
      (hasAlert ? '<div style="font-size:11.5px;color:#fca5a5;font-weight:600">' + esc(s.countryAlert.message) + '</div>' : '') +
      renderFourRings(s.quotas, true) +
      (s.quotaError ? '<div style="font-size:11px;color:var(--warn)">⚠️ ' + esc(s.quotaError) + '</div>' : '') +
      '<select class="ac-select ac-reg-sel" data-slot="' + esc(s.id) + '" style="width:100%">' + regOpts + '</select>' +
      '<div class="ac-card-foot">' + footBtns + '</div></section>';
  }).join('');

  return toolbar + '<div class="ac-grid' + (_state.view === 'list' ? ' list' : '') + '">' + cards + '</div>';
}

function renderAuditTab() {
  const bar = '<div class="ac-toolbar">' +
    '<div class="ac-filters"><label style="display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer">' +
    '<input type="checkbox" id="acAuditErrOnly"' + (_state.auditOnlyErrors ? ' checked' : '') + '> 仅看异常/拦截</label></div>' +
    '<button type="button" class="ac-btn sm" id="acAuditReload">🔄 刷新日志</button></div>';
  if (!_state.auditEntries.length) {
    return bar + '<div style="padding:28px;text-align:center;color:var(--dim)">暂无审计日志记录（切号、后台绑号、出口拦截与导入操作都会自动脱敏记录）</div>';
  }
  const rows = _state.auditEntries.map(e => {
    const st = String(e.status || 'ok').toLowerCase();
    const pillCls = st === 'ok' ? 'ok' : (st === 'warn' ? 'warn' : 'err');
    return '<div class="ac-audit-row"><div style="min-width:0;flex:1">' +
      '<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">' +
      '<span class="ac-pill ' + pillCls + '">' + esc(e.event) + '</span>' +
      (e.slotId ? '<span class="ac-pill dim">' + esc(e.slotId) + '</span>' : '') +
      (e.maskedEmail ? '<span style="color:var(--acc)">' + esc(e.maskedEmail) + '</span>' : '') +
      (e.durationMs ? '<span style="color:var(--dim2);font-size:11px">' + e.durationMs + 'ms</span>' : '') +
      '</div><div style="margin-top:4px;color:var(--txt);line-height:1.45">' + esc(e.detail || '') + '</div></div>' +
      '<div style="font-size:11.5px;color:var(--dim2);white-space:nowrap">' + esc(fmtTime(e.ts)) + '</div></div>';
  }).join('');
  return bar + '<div class="ac-audit-list">' + rows + '</div>';
}

function renderPolicyTab() {
  const si = _state.slotsInfo || {};
  return '<div class="ac-policy-grid">' +
    '<div class="ac-panel"><h3>🛡️ 切号与防封策略</h3>' +
    '<div class="ac-row"><span>切号防连点冷却（秒）</span><input type="number" id="acPolCooldown" class="ac-input" min="0" max="600" value="' + esc(si.cooldownSec ?? 0) + '" style="width:90px"></div>' +
    '<div class="ac-row"><span>低额度推荐阈值（%）</span><input type="number" id="acPolThresh" class="ac-input" min="1" max="50" value="' + esc(si.lowQuotaThreshold ?? 10) + '" style="width:90px"></div>' +
    '<label class="ac-row" style="cursor:pointer"><span>切号前活跃任务护栏（防中断生成）</span><input type="checkbox" id="acPolGuard"' + (si.activeWorkGuard === true ? ' checked' : '') + '></label>' +
    '<label class="ac-row" style="cursor:pointer"><span>默认脱敏显示邮箱</span><input type="checkbox" id="acPolMask"' + (si.maskEmailsDefault ? ' checked' : '') + '></label>' +
    '<button type="button" class="ac-btn primary" id="acPolSave">保存策略</button></div>' +
    '<div class="ac-panel"><h3>🔐 AES-256-GCM 加密金库备份</h3>' +
    '<div style="font-size:12px;color:var(--dim);line-height:1.5">使用你设置的临时口令（PBKDF2-SHA256 + AES-256-GCM）导出或恢复全部槽位凭证与国家锁配置，跨设备迁移零损失。</div>' +
    '<input type="password" id="acVaultPass" class="ac-input" placeholder="设置/输入加密口令（至少 6 位）">' +
    '<div style="display:flex;gap:8px;flex-wrap:wrap">' +
    '<button type="button" class="ac-btn primary" id="acVaultExport" style="flex:1">📤 导出加密金库 (.agvault.json)</button>' +
    '<button type="button" class="ac-btn" id="acVaultImportBtn" style="flex:1">📥 导入加密金库</button></div>' +
    '<textarea id="acVaultRaw" class="ac-textarea" rows="4" placeholder="导入时粘贴 .agvault.json 全文（提交后立即清空）"></textarea></div></div>';
}

function renderSubModal() {
  const m = _state.subModal;
  if (!m) return '';
  if (m.type === 'login') {
    const f = m.flow || {};
    const actId = (_state.slotsInfo && _state.slotsInfo.activeSlot) || '';
    const isBg = Boolean(actId && m.slotId !== actId);
    const slotObj = ((_state.slotsInfo && _state.slotsInfo.slots) || []).find(x => x.id === m.slotId) || { id: m.slotId, name: m.slotId };
    let body = '';
    if (m.loading) {
      body = '<div style="padding:18px;text-align:center;color:var(--dim)">⏳ 正在为 <b>' + esc(slotObj.name) + '</b> 启动独立 OAuth 登录进程…</div>';
    } else if (f.done && !f.error) {
      const dups = Array.isArray(f.duplicateSlots) && f.duplicateSlots.length
        ? '<div class="ac-danger-bar" style="margin-top:8px">⚠️ 注意：该邮箱已存在于 ' + esc(f.duplicateSlots.map(d => d.id).join(', ')) + '。</div>' : '';
      body = '<div style="padding:14px;background:rgba(53,210,154,.12);border:1px solid var(--ok);border-radius:12px;color:var(--ok);font-weight:600">' +
        '✅ 登录绑定成功！' + (f.email ? (' 账号：' + esc(f.email)) : '') + (isBg ? '（后台零打断，当前聊天未受影响）' : '') + '</div>' + dups +
        '<button type="button" class="ac-btn primary" id="acSubClose">完成并返回</button>';
    } else if (f.authUrl) {
      const gUrl = gateUrlFor(f.authUrl, f.runId, m.slotId);
      body = '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;font-size:12.5px;background:var(--bg3);padding:9px 11px;border-radius:10px">' +
        '<span>批次 <b>#' + esc(f.runId) + '</b> · 剩余 <b data-flow-cd="' + esc(m.slotId) + '">' + fmtCountdown(f.expiresIn || 540) + '</b>' + (f.reused ? ' · <span style="color:var(--ok)">已自动复用原会话，PKCE未作废</span>' : '') + '</span>' +
        '<span class="ac-pill ' + (isBg ? 'ok' : 'warn') + '">' + (isBg ? '后台零打断' : '当前活跃槽位') + '</span></div>' +
        '<div class="ac-two-col">' +
        '<div class="ac-step-box"><b>🕵️ 通道一：无痕窗口（推荐）</b><div style="color:var(--dim)">避开浏览器 7 账号上限，复制链接到无痕/私密窗口打开登录。</div>' +
        '<button type="button" class="ac-btn primary" id="acLoginCopyUrl">📋 复制授权链接</button></div>' +
        '<div class="ac-step-box"><b>📱 通道二：独立登录页 / 扫码</b><div style="color:var(--dim)">支持手机扫码或直接在无痕窗口打开独立登录页。</div>' +
        '<a class="ac-btn" href="' + esc(gUrl) + '" target="_blank" rel="noopener" style="text-decoration:none">🪟 打开独立登录页 →</a></div></div>' +
        '<div class="ac-step-box"><b>第 2 步：粘贴 Google 返回的 4/0A... 授权码（或完整回调网址）</b>' +
        '<div style="display:flex;gap:7px;flex-wrap:wrap">' +
        '<input type="text" id="acLoginCodeInp" class="ac-input" style="flex:1;min-width:180px" placeholder="粘贴 4/0A... 授权码">' +
        '<button type="button" class="ac-btn primary" id="acLoginSubmit">确认绑定</button></div>' +
        '<div id="acLoginMsg" style="font-size:12px;color:var(--dim)">' + (f.error ? ('⚠️ ' + esc(f.error)) : '刷新页面或关闭弹窗不会作废本批链接。') + '</div></div>' +
        '<div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap">' +
        '<button type="button" class="ac-btn sm" id="acLoginRegen">🔄 作废旧链接并重生成</button>' +
        '<button type="button" class="ac-btn sm danger" id="acLoginCancel">取消本次登录</button></div>';
    } else {
      body = '<div class="ac-danger-bar">❌ ' + esc(f.error || '未能获取授权链接') + '</div>' +
        '<div style="display:flex;gap:8px"><button type="button" class="ac-btn primary" id="acLoginRegen">🔄 重试生成</button>' +
        '<button type="button" class="ac-btn" id="acSubClose">关闭</button></div>';
    }
    return '<div class="ac-sub-backdrop"><div class="ac-sub-card">' +
      '<div class="ac-sub-head"><h3>🔑 绑定账号 · ' + esc(slotObj.name) + '</h3><button type="button" class="ac-btn sm" id="acSubClose">✕</button></div>' +
      body + '</div></div>';
  }

  if (m.type === 'recommend') {
    const d = m.data || {};
    const rec = d.recommended;
    const cur = d.current;
    let body = '';
    if (m.loading) {
      body = '<div style="padding:18px;text-align:center;color:var(--dim)">⏳ 正在按双窗口周熔断 + 本地重置推算筛选最佳备用号…</div>';
    } else if (d.error) {
      body = '<div class="ac-danger-bar">' + esc(d.error) + '</div>';
    } else {
      const cfBar = '<div style="display:flex;gap:6px;flex-wrap:wrap">' +
        [['', '全部国家'], ['US', '仅限 🇺🇸 美国'], ['JP', '仅限 🇯🇵 日本']].map(([v, l]) =>
          '<button type="button" class="ac-btn sm' + (m.country === v ? ' primary' : '') + '" data-rec-cf="' + v + '">' + l + '</button>'
        ).join('') + '</div>';
      const cmp = rec
        ? '<div class="ac-two-col">' +
          '<div class="ac-step-box"><b>当前使用</b><div>' + esc(cur ? cur.name : '—') + '</div><div style="color:var(--dim)">5h: ' + (cur && cur.fiveHourPct != null ? cur.fiveHourPct + '%' : '—') + ' · 周: ' + (cur && cur.weeklyPct != null ? cur.weeklyPct + '%' : '—') + '</div></div>' +
          '<div class="ac-step-box" style="border-color:var(--ok)"><b style="color:var(--ok)">⚡ 推荐目标</b><div>' + esc(rec.name) + ' <span class="ac-pill ' + (rec.lockedCountry === 'JP' ? 'jp' : 'us') + '">🔒 ' + esc(rec.lockedCountry) + '</span></div>' +
          '<div style="color:var(--acc)">' + esc(_state.maskEmails ? (rec.maskedEmail || rec.email) : rec.email) + '</div>' +
          '<div style="color:var(--dim)">' + esc(rec.reason) + '</div></div></div>' +
          (d.cooldownLeft > 0 ? '<div style="font-size:12px;color:var(--warn)">⏳ 防连点冷却剩余 ' + d.cooldownLeft + 's（可等待后切换）</div>' : '') +
          '<div style="display:flex;gap:8px;justify-content:flex-end">' +
          '<button type="button" class="ac-btn" id="acSubClose">取消</button>' +
          '<button type="button" class="ac-btn primary" id="acRecConfirm" data-sid="' + esc(rec.id) + '">确认切换到 ' + esc(rec.name) + '</button></div>'
        : '<div style="padding:16px;color:var(--dim)">当前筛选条件下暂无更优的可用备用号（可能均未登录、已禁用、出口阻断或周额度触底）。</div>';
      body = cfBar + cmp;
    }
    return '<div class="ac-sub-backdrop"><div class="ac-sub-card">' +
      '<div class="ac-sub-head"><h3>⚡ 智能推荐最佳备用号</h3><button type="button" class="ac-btn sm" id="acSubClose">✕</button></div>' +
      body + '</div></div>';
  }

  if (m.type === 'active_guard') {
    return '<div class="ac-sub-backdrop"><div class="ac-sub-card">' +
      '<div class="ac-sub-head"><h3>🛡️ 活跃任务护栏拦截</h3><button type="button" class="ac-btn sm" id="acSubClose">✕</button></div>' +
      '<div class="ac-danger-bar">' + esc(m.message || '检测到正在运行中的对话，切号将中断当前生成。') + '</div>' +
      '<div style="display:flex;gap:8px;justify-content:flex-end">' +
      '<button type="button" class="ac-btn primary" id="acSubClose">取消，等任务跑完</button>' +
      '<button type="button" class="ac-btn danger" id="acForceSwitch" data-sid="' + esc(m.slotId) + '">仍要强制切换（记审计日志）</button></div></div></div>';
  }

  if (m.type === 'import_token') {
    const slotObj = ((_state.slotsInfo && _state.slotsInfo.slots) || []).find(x => x.id === m.slotId) || { id: m.slotId, name: m.slotId, lockedCountry: 'US' };
    return '<div class="ac-sub-backdrop"><div class="ac-sub-card">' +
      '<div class="ac-sub-head"><h3>📥 直接导入原生 OAuth 凭证 · ' + esc(slotObj.name) + '</h3><button type="button" class="ac-btn sm" id="acSubClose">✕</button></div>' +
      '<div style="font-size:12px;color:var(--warn);line-height:1.5">⚠️ 防封提醒：请确保导入账号的归属国家与目标槽位国家锁（<b>🔒 ' + esc(slotObj.lockedCountry) + '</b>）一致，且原设备已停用该号。凭证以 <code>0600</code> 写入，绝不入日志。</div>' +
      '<textarea id="acTokJsonInp" class="ac-textarea" rows="6" placeholder=\'粘贴 antigravity-oauth-token JSON（需含 token.refresh_token）\'></textarea>' +
      '<div style="display:flex;gap:8px;justify-content:flex-end">' +
      '<button type="button" class="ac-btn" id="acSubClose">取消</button>' +
      '<button type="button" class="ac-btn primary" id="acTokSubmit" data-sid="' + esc(m.slotId) + '">写入凭证（零打断）</button></div></div></div>';
  }

  if (m.type === 'create') {
    return '<div class="ac-sub-backdrop"><div class="ac-sub-card">' +
      '<div class="ac-sub-head"><h3>+ 新增独立指纹槽位</h3><button type="button" class="ac-btn sm" id="acSubClose">✕</button></div>' +
      '<div class="ac-step-box"><label>永久国家硬锁（创建后不可跨国修改）</label>' +
      '<select id="acNewCountry" class="ac-select"><option value="US">🇺🇸 美国（锁定美国出口）</option><option value="JP">🇯🇵 日本（锁定日本出口）</option></select>' +
      '<input type="text" id="acNewName" class="ac-input" placeholder="槽位名称（可选，如：日本主力 C）">' +
      '<input type="text" id="acNewNote" class="ac-input" placeholder="备注（可选，如：写代码专用）"></div>' +
      '<div style="display:flex;gap:8px;justify-content:flex-end">' +
      '<button type="button" class="ac-btn" id="acSubClose">取消</button>' +
      '<button type="button" class="ac-btn primary" id="acCreateSubmit">创建并立即后台绑号</button></div></div></div>';
  }
  return '';
}

function bindEvents() {
  if (!_dialog) return;
  const q = sel => _dialog.querySelector(sel);
  const qa = sel => _dialog.querySelectorAll(sel);

  if (q('#acClose')) q('#acClose').onclick = () => _dialog.close();
  if (q('#acMaskToggle')) q('#acMaskToggle').onclick = () => { _state.maskEmails = !_state.maskEmails; render(); };
  if (q('#acRecommendBtn')) q('#acRecommendBtn').onclick = () => openRecommendModal('');
  if (q('#acNewSlotBtn')) q('#acNewSlotBtn').onclick = () => { _state.subModal = { type: 'create' }; render(); };

  qa('[data-tab]').forEach(b => {
    b.onclick = async () => {
      _state.tab = b.getAttribute('data-tab');
      if (_state.tab === 'audit') await fetchAudit();
      render();
    };
  });
  qa('[data-cf]').forEach(b => { b.onclick = () => { _state.countryFilter = b.getAttribute('data-cf'); render(); }; });
  qa('[data-view]').forEach(b => { b.onclick = () => { _state.view = b.getAttribute('data-view'); render(); }; });
  if (q('#acSortSel')) q('#acSortSel').onchange = e => { _state.sortBy = e.target.value; render(); };
  qa('[data-menu-toggle]').forEach(b => {
    b.onclick = e => {
      e.stopPropagation();
      const sid = b.getAttribute('data-menu-toggle');
      _state.openMenuSlotId = (_state.openMenuSlotId === sid) ? '' : sid;
      render();
    };
  });
  if (_state.openMenuSlotId) {
    const sc = q('.ac-scroll');
    if (sc) sc.onclick = e => {
      if (!e.target.closest('.ac-menu-wrap')) { _state.openMenuSlotId = ''; render(); }
    };
  }
  if (q('#acRefreshAll')) q('#acRefreshAll').onclick = () => doRefreshQuota(null);

  qa('[data-refresh]').forEach(b => { b.onclick = () => doRefreshQuota(b.getAttribute('data-refresh')); });
  qa('[data-probe]').forEach(b => { b.onclick = () => doProbeTunnel(b.getAttribute('data-probe')); });
  qa('[data-switch]').forEach(b => { b.onclick = () => doSwitchSlot(b.getAttribute('data-switch')); });
  qa('[data-bind]').forEach(b => { b.onclick = () => openLoginModal(b.getAttribute('data-bind')); });
  qa('[data-import-tok]').forEach(b => { b.onclick = () => { _state.subModal = { type: 'import_token', slotId: b.getAttribute('data-import-tok') }; render(); }; });

  qa('[data-toggle-dis]').forEach(b => {
    b.onclick = async () => {
      const sid = b.getAttribute('data-toggle-dis');
      const cur = ((_state.slotsInfo && _state.slotsInfo.slots) || []).find(x => x.id === sid);
      const { ok, data } = await apiJson('/api/account/slots/config', {
        method: 'POST',
        body: JSON.stringify({ slotId: sid, disabled: !(cur && cur.disabled) }),
      });
      if (!ok) return toast('操作失败：' + (data.error || ''));
      toast(cur && cur.disabled ? '✅ 已启用槽位' : '✅ 已禁用槽位（推荐切号将自动跳过）');
      await fetchAll({ quiet: true });
    };
  });

  qa('[data-note]').forEach(b => {
    b.onclick = async () => {
      const sid = b.getAttribute('data-note');
      const cur = ((_state.slotsInfo && _state.slotsInfo.slots) || []).find(x => x.id === sid);
      const next = window.prompt('编辑槽位备注（最多 64 字，留空清除）：', (cur && cur.note) || '');
      if (next === null) return;
      const { ok, data } = await apiJson('/api/account/slots/config', {
        method: 'POST',
        body: JSON.stringify({ slotId: sid, note: next.trim() }),
      });
      if (!ok) return toast('保存备注失败：' + (data.error || ''));
      toast('✅ 备注已更新');
      await fetchAll({ quiet: true });
    };
  });

  qa('[data-del]').forEach(b => {
    b.onclick = async () => {
      const sid = b.getAttribute('data-del');
      if (!window.confirm('确认移除槽位 ' + sid + '？（仅移除槽位列表项，不会误删底层 OAuth 目录）')) return;
      const { ok, data } = await apiJson('/api/account/slots/delete', {
        method: 'POST',
        body: JSON.stringify({ slotId: sid }),
      });
      if (!ok) return toast('删除失败：' + (data.error || ''));
      toast('✅ 槽位已移除');
      await fetchAll({ quiet: true });
    };
  });

  qa('.ac-reg-sel').forEach(sel => {
    sel.onchange = async () => {
      const sid = sel.getAttribute('data-slot');
      const { ok, data } = await apiJson('/api/account/slots/config', {
        method: 'POST',
        body: JSON.stringify({ slotId: sid, region: sel.value }),
      });
      if (!ok) {
        toast('🚨 ' + (data.error || '修改出口失败'));
      } else {
        toast('✅ 出口节点已更新');
      }
      await fetchAll({ quiet: true });
    };
  });

  // Audit controls
  if (q('#acAuditErrOnly')) q('#acAuditErrOnly').onchange = async e => {
    _state.auditOnlyErrors = e.target.checked;
    await fetchAudit();
    render();
  };
  if (q('#acAuditReload')) q('#acAuditReload').onclick = async () => { await fetchAudit(); render(); };

  // Policy & Vault controls
  if (q('#acPolSave')) q('#acPolSave').onclick = async () => {
    const policy = {
      cooldownSec: Number(q('#acPolCooldown').value || 60),
      lowQuotaThreshold: Number(q('#acPolThresh').value || 10),
      activeWorkGuard: Boolean(q('#acPolGuard').checked),
      maskEmailsDefault: Boolean(q('#acPolMask').checked),
    };
    const { ok, data } = await apiJson('/api/account/slots/config', {
      method: 'POST',
      body: JSON.stringify({ policy }),
    });
    if (!ok) return toast('保存失败：' + (data.error || ''));
    _state.maskEmails = policy.maskEmailsDefault;
    toast('✅ 多账号策略已保存');
    await fetchAll({ quiet: true });
  };

  if (q('#acVaultExport')) q('#acVaultExport').onclick = async () => {
    const pass = (q('#acVaultPass').value || '').trim();
    if (pass.length < 6) return toast('请先输入至少 6 位加密口令');
    const { ok, data } = await apiJson('/api/account/vault/export', {
      method: 'POST',
      body: JSON.stringify({ passphrase: pass }),
    });
    if (!ok) return toast('导出失败：' + (data.error || ''));
    const blob = new Blob([JSON.stringify(data.vault, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'antigravity-vault-' + new Date().toISOString().slice(0, 10) + '.agvault.json';
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
    q('#acVaultPass').value = '';
    toast('✅ 已导出 AES-256-GCM 加密金库（' + data.vault.slotCount + ' 个槽位）');
  };

  if (q('#acVaultImportBtn')) q('#acVaultImportBtn').onclick = async () => {
    const pass = (q('#acVaultPass').value || '').trim();
    const raw = (q('#acVaultRaw').value || '').trim();
    if (pass.length < 6 || !raw) return toast('请输入解密口令并粘贴加密包 JSON');
    const { ok, data } = await apiJson('/api/account/vault/import', {
      method: 'POST',
      body: JSON.stringify({ passphrase: pass, raw }),
    });
    q('#acVaultPass').value = '';
    q('#acVaultRaw').value = '';
    if (!ok) return toast('导入失败：' + (data.error || ''));
    toast('✅ 导入成功 ' + (data.imported || []).length + ' 个，跳过 ' + (data.skipped || []).length + ' 个');
    await fetchAll({ quiet: true });
  };

  // Sub-modal controls
  qa('#acSubClose').forEach(b => { b.onclick = () => { _state.subModal = null; render(); }; });

  if (q('#acLoginCopyUrl') && _state.subModal && _state.subModal.flow) {
    q('#acLoginCopyUrl').onclick = async () => {
      try {
        await navigator.clipboard.writeText(_state.subModal.flow.authUrl);
        toast('✅ 已复制授权链接！请打开无痕窗口粘贴登录');
      } catch (_) {
        window.prompt('请手动复制授权链接：', _state.subModal.flow.authUrl);
      }
    };
  }
  if (q('#acLoginSubmit') && _state.subModal) {
    q('#acLoginSubmit').onclick = async () => {
      const inp = (q('#acLoginCodeInp').value || '').trim();
      if (!inp) return toast('请先粘贴 4/0A... 授权码');
      const m = _state.subModal;
      const btn = q('#acLoginSubmit');
      btn.disabled = true;
      btn.textContent = '校验中…';
      const { ok, data } = await apiJson('/api/account/callback', {
        method: 'POST',
        body: JSON.stringify({ input: inp, slotId: m.slotId, runId: (m.flow && m.flow.runId) || 0 }),
      });
      if (!ok) {
        btn.disabled = false;
        btn.textContent = '确认绑定';
        if (q('#acLoginMsg')) q('#acLoginMsg').textContent = '❌ ' + (data.error || '提交失败');
        return;
      }
      _state.subModal.flow = data;
      if (data.done && !data.error) {
        toast('✅ 绑定成功' + (data.email ? ('：' + data.email) : ''));
        await fetchAll({ quiet: true });
      }
      render();
    };
  }
  if (q('#acLoginRegen') && _state.subModal) {
    q('#acLoginRegen').onclick = () => {
      if (!window.confirm('确认作废当前批次链接并重新生成？旧链接拿到的授权码将立即失效。')) return;
      openLoginModal(_state.subModal.slotId, { force: true });
    };
  }
  if (q('#acLoginCancel') && _state.subModal) {
    q('#acLoginCancel').onclick = async () => {
      await apiJson('/api/account/login_cancel', {
        method: 'POST',
        body: JSON.stringify({ slotId: _state.subModal.slotId }),
      });
      _state.subModal = null;
      toast('已取消该槽位登录会话');
      await fetchAll({ quiet: true });
    };
  }

  qa('[data-rec-cf]').forEach(b => { b.onclick = () => openRecommendModal(b.getAttribute('data-rec-cf')); });
  if (q('#acRecConfirm')) q('#acRecConfirm').onclick = () => doSwitchSlot(q('#acRecConfirm').getAttribute('data-sid'));
  if (q('#acForceSwitch')) q('#acForceSwitch').onclick = () => doSwitchSlot(q('#acForceSwitch').getAttribute('data-sid'), { force: true });

  if (q('#acTokSubmit')) q('#acTokSubmit').onclick = async () => {
    const sid = q('#acTokSubmit').getAttribute('data-sid');
    const raw = (q('#acTokJsonInp').value || '').trim();
    if (!raw) return toast('请粘贴凭证 JSON');
    let res = await apiJson('/api/account/slots/import_token', {
      method: 'POST',
      body: JSON.stringify({ slotId: sid, raw }),
    });
    if (!res.ok && res.status === 409 && res.data.code === 'DUPLICATE_EMAIL') {
      if (!window.confirm(res.data.error + '\n\n仍要继续导入吗？')) return;
      res = await apiJson('/api/account/slots/import_token', {
        method: 'POST',
        body: JSON.stringify({ slotId: sid, raw, allowDuplicate: true }),
      });
    }
    q('#acTokJsonInp').value = '';
    if (!res.ok) return toast('❌ ' + (res.data.error || '导入失败'));
    _state.subModal = null;
    toast('✅ 凭证导入成功' + (res.data.email ? ('（' + res.data.email + '）') : ''));
    await fetchAll({ quiet: true });
  };

  if (q('#acCreateSubmit')) q('#acCreateSubmit').onclick = async () => {
    const lockedCountry = q('#acNewCountry').value || 'US';
    const name = (q('#acNewName').value || '').trim();
    const note = (q('#acNewNote').value || '').trim();
    const { ok, data } = await apiJson('/api/account/slots/create', {
      method: 'POST',
      body: JSON.stringify({ lockedCountry, name, note }),
    });
    if (!ok) return toast('创建失败：' + (data.error || ''));
    toast('✅ 已创建 ' + data.slotId + '，正在启动后台绑号…');
    await fetchAll({ quiet: true });
    openLoginModal(data.slotId);
  };
}

function render() {
  if (!_dialog) return;
  const rows = mergeSlotRows();
  const maxSlots = (_state.slotsInfo && _state.slotsInfo.maxSlots) || 12;
  const activeFlowCount = Object.keys(_state.activeFlows || {}).length;

  let tabBody = '';
  if (_state.tab === 'slots') tabBody = renderSlotsTab(rows);
  else if (_state.tab === 'audit') tabBody = renderAuditTab();
  else tabBody = renderPolicyTab();

  _dialog.innerHTML =
    '<div class="ac-head">' +
    '<h2>🛡️ 账号与配额中心' + (activeFlowCount ? (' <span class="ac-pill warn">' + activeFlowCount + ' 个绑号中</span>') : '') + '</h2>' +
    '<div class="ac-head-actions">' +
    '<button type="button" class="ac-btn sm" id="acMaskToggle">' + (_state.maskEmails ? '🙈 已脱敏' : '👁️ 显示完整') + '</button>' +
    '<button type="button" class="ac-btn sm primary" id="acRecommendBtn">⚡ 切到最佳备用号</button>' +
    '<button type="button" class="ac-btn sm" id="acNewSlotBtn">+ 新增槽位</button>' +
    '<button type="button" class="ac-btn sm" id="acClose">关闭</button>' +
    '</div></div>' +
    '<div class="ac-scroll">' +
    renderHero(rows) +
    '<div class="ac-tabs">' +
    '<button type="button" class="ac-tab' + (_state.tab === 'slots' ? ' on' : '') + '" data-tab="slots">账号槽位 (' + rows.length + '/' + maxSlots + ')</button>' +
    '<button type="button" class="ac-tab' + (_state.tab === 'audit' ? ' on' : '') + '" data-tab="audit">📋 审计日志</button>' +
    '<button type="button" class="ac-tab' + (_state.tab === 'policy' ? ' on' : '') + '" data-tab="policy">⚙️ 策略与金库</button>' +
    '</div>' +
    tabBody +
    '</div>' +
    renderSubModal();

  bindEvents();
}

export function openAccountCenter(opts = {}) {
  injectStyles();
  if (!_dialog) {
    _dialog = document.createElement('dialog');
    _dialog.id = 'accountCenterDialog';
    _dialog.setAttribute('aria-label', '账号与配额中心');
    _dialog.addEventListener('click', e => { if (e.target === _dialog) _dialog.close(); });
    _dialog.addEventListener('close', () => { stopTimers(); _state.subModal = null; });
    document.body.appendChild(_dialog);
  }
  if (opts.tab) _state.tab = opts.tab;
  if (!_dialog.open) {
    _dialog.showModal();
  }
  render();
  startTimers();
  fetchAll();
}

export function initAccountCenter() {
  if (typeof window !== 'undefined') {
    window.openAccountCenter = openAccountCenter;
  }
  const btn = document.getElementById('accountCenterBtn');
  if (btn) btn.onclick = () => openAccountCenter();
}
