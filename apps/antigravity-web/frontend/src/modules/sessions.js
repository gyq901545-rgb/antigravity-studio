/**
 * Sessions, History, Model Selection, Dispatch Board & Task Spaces module (Phase 4b ESM).
 */
import { qs, getToken, hdrs } from '../core/api-auth.js';
import { $, log, inp, sel, dot, hTitle, sessList, toast, esc, toggleSide, fmtTime, bus } from '../core/dom-events.js';
import { positionFloating } from '../core/floating.js';
import { iconSvg } from '../core/icons.js';
import {
  CFG, RELAY, LIVE_STREAMS, _BG_WATCHERS, _HIST_INITIAL_LIMIT, _HIST_PAGE_SIZE,
  _SESS_COMPOSE, session, store, registerStoreBinding, syncSessionComposeBucket,
} from '../core/store.js';
import { patchCfg, renderAcctCard } from './theme-studio.js';
import {
  renderCheckpointCard, appendMsgFiles, appendUsageRecord, buildHistoryMsgNode,
  appendModelSwitchNote, syncToBot, isDuplicateAssistantMsg,
} from './rendering.js';
import {
  updateWorktreeBadge, renderCacheHint, saveSessionCtx, normalizeSessionCtx,
  loadSessionCtx, updateUsageBar, loadSessionUsage, renderModeBadge,
} from './status-bar.js';
import { renderModeBar, autoGrow, draftKey, saveDraft, restoreDraft } from './composer.js';
import {
  connectEvents, syncPendingInteractions, _renderBgLiveProgress, watchBackendSession, syncStreamUI,
  isCurrentStreaming, send, clearSessionConfirms, clearSessionAsks,
} from './streaming.js';
import { refreshSubagentPill, scheduleSubagentPillRefresh } from './workbench.js';

export let useRelay = null;
export let relaySid = null;
registerStoreBinding('useRelay', () => useRelay, (v) => { useRelay = v; });
registerStoreBinding('relaySid', () => relaySid, (v) => { relaySid = v; });

const _SESS_CACHE = new Map();
const _SESS_CACHE_MAX = 32;
const _SESS_INFLIGHT = new Map();
let _prewarmTimer = 0;
let _prewarmRunning = false;

export function invalidateSessionCache(sid){
  if (sid) _SESS_CACHE.delete(sid);
  else _SESS_CACHE.clear();
}
export function _putSessionCache(sid, data){
  if (!sid || !data || data.error) return;
  if (_SESS_CACHE.has(sid)) _SESS_CACHE.delete(sid);
  _SESS_CACHE.set(sid, {data, ts: Date.now()});
  while (_SESS_CACHE.size > _SESS_CACHE_MAX){
    const oldest = _SESS_CACHE.keys().next().value;
    _SESS_CACHE.delete(oldest);
  }
}
export function _sessPayloadSig(c){
  if (!c) return '';
  const msgs = Array.isArray(c.messages) ? c.messages : [];
  const last = msgs.length ? msgs[msgs.length - 1] : null;
  const ltxt = last ? String(last.text || '') : '';
  return [
    c.total || msgs.length,
    msgs.length,
    c.active ? 1 : 0,
    last ? (last.role || '') : '',
    last ? (last.ts || 0) : 0,
    ltxt.length,
    ltxt.slice(-32),
  ].join('|');
}
export function _fetchSessionLoad(sid, opts){
  opts = opts || {};
  if (!sid || !getToken()) return Promise.resolve(null);
  if (!opts.force && _SESS_INFLIGHT.has(sid)) return _SESS_INFLIGHT.get(sid);
  const p = fetch('/api/session/load', {
    method: 'POST',
    headers: hdrs(),
    body: JSON.stringify({session: sid, limit: _HIST_INITIAL_LIMIT}),
  }).then(r => r.json()).then(c => {
    if (c && !c.error) _putSessionCache(sid, c);
    return c;
  }).finally(() => {
    if (_SESS_INFLIGHT.get(sid) === p) _SESS_INFLIGHT.delete(sid);
  });
  _SESS_INFLIGHT.set(sid, p);
  return p;
}
export function prefetchSession(sid){
  if (!sid || !getToken() || sid === store.session) return;
  const hit = _SESS_CACHE.get(sid);
  if (hit && (Date.now() - hit.ts) < 25000) return;
  if (_SESS_INFLIGHT.has(sid)) return;
  return _fetchSessionLoad(sid).catch(() => null);
}

/**
 * Silently prewarm the top recent sessions so tapping any session on tablets/phones
 * (where hover prefetch does not exist) switches in 0ms from in-memory cache.
 */
export function prewarmTopSessions(maxCount){
  if (_prewarmRunning || !getToken() || !Array.isArray(store.allSessions) || !store.allSessions.length) return;
  const limit = Math.max(1, Math.min(8, Number(maxCount) || 5));
  const queue = [];
  for (const s of store.allSessions){
    if (!s || !s.sessionId || s.sessionId === store.session) continue;
    const hit = _SESS_CACHE.get(s.sessionId);
    if (hit && (Date.now() - hit.ts) < 25000) continue;
    if (_SESS_INFLIGHT.has(s.sessionId)) continue;
    queue.push(s.sessionId);
    if (queue.length >= limit) break;
  }
  if (!queue.length) return;
  _prewarmRunning = true;
  let idx = 0;
  const runWorker = async () => {
    while (idx < queue.length){
      const sid = queue[idx++];
      if (sid === store.session) continue;
      await _fetchSessionLoad(sid).catch(() => null);
    }
  };
  Promise.all([runWorker(), runWorker()]).finally(() => { _prewarmRunning = false; });
}

function schedulePrewarmTopSessions(delayMs, maxCount){
  if (_prewarmTimer) clearTimeout(_prewarmTimer);
  _prewarmTimer = setTimeout(() => {
    _prewarmTimer = 0;
    if (typeof requestIdleCallback === 'function'){
      requestIdleCallback(() => prewarmTopSessions(maxCount), { timeout: 900 });
    } else {
      prewarmTopSessions(maxCount);
    }
  }, delayMs || 280);
}

bus.on('side:toggled', (ev) => {
  if (ev && ev.open) prewarmTopSessions(5);
});

export async function syncSessionFromServer(sid, opts){
  if (!sid || LIVE_STREAMS[sid]) return false;
  opts = opts || {};
  try{
    const curCount = (sid === store.session) ? log.querySelectorAll('.msg').length : 0;
    const lim = Math.min(200, Math.max(_HIST_INITIAL_LIMIT, curCount + 10));
    const r = await fetch('/api/transcript?session=' + encodeURIComponent(sid) + '&limit=' + lim, {headers: hdrs()});
    if (!r.ok) return false;
    const d = await r.json().catch(() => ({}));
    const msgs = Array.isArray(d.messages) ? d.messages : [];
    if (!msgs.length) return false;
    if (sid !== store.session) return true;
    let lastAsst = null;
    for (let i = msgs.length - 1; i >= 0; i--){
      if (msgs[i] && msgs[i].role === 'assistant' && (msgs[i].text || '').trim()){
        lastAsst = msgs[i];
        break;
      }
    }
    const hasPlaceholder = Boolean(log.querySelector('.bg-sync-note'));
    const totalChanged = Boolean(
      typeof d.total === 'number'
      && store.HIST_PAGE.sid === sid
      && store.HIST_PAGE.total > 0
      && d.total > store.HIST_PAGE.total
    );
    const needRender = Boolean(
      opts.force
      || hasPlaceholder
      || totalChanged
      || (lastAsst && !isDuplicateAssistantMsg(lastAsst.text || ''))
    );
    if (needRender){
      invalidateSessionCache(sid);
      const wasNearBottom = (log.scrollHeight - log.scrollTop - log.clientHeight) < 120;
      const savedScroll = wasNearBottom
        ? {atBottom: true, scrollTop: log.scrollHeight}
        : {atBottom: false, scrollTop: log.scrollTop};
      renderHistory(msgs, sid, {
        total: d.total, start: d.start, hasMore: d.hasMore, userBefore: d.userBefore
      }, {savedScroll});
      loadSessionUsage();
      if (opts.toastText){
        toast(wasNearBottom ? opts.toastText : '📩 收到新回复，点右下角 ↓ 查看');
      }
      return true;
    }
    return false;
  }catch(_){
    return false;
  }
}


export function syncModelSelect(){
  if (store.useRelay || modelSelection.isMissing()) return;
  const m = store.CONFIG.find(c=>c.id==='model');
  if (!m || !m.current) return;
  const hit = [...sel.options].find(o=>o.value === m.current ||
    o.value.startsWith('relay:') === false && o.value === m.current);
  if (hit) sel.value = m.current;
}


let _bootSyncInflight = null;
let _modelsRetryTimer = null;
let _modelsRetryCount = 0;

export function scheduleModelsWarmRetry(){
  if (qs.has('taskSpace')) return;
  if (store._acpLoggedOut || store.OFFICIAL_MODELS.length || _modelsRetryTimer || _modelsRetryCount >= 6) return;
  const delay = [1800, 3000, 5000, 8000, 12000, 15000][_modelsRetryCount] || 15000;
  _modelsRetryCount++;
  _modelsRetryTimer = setTimeout(() => {
    _modelsRetryTimer = null;
    if (!store._acpLoggedOut && !store.OFFICIAL_MODELS.length){
      syncServerAfterRestart('models-warm-retry');
    }
  }, delay);
}

export async function syncServerAfterRestart(reason){
  if (qs.has('taskSpace')) return store.session ? syncSessionFromServer(store.session, {force:true}) : false;
  if (_bootSyncInflight) return _bootSyncInflight;
  _bootSyncInflight = (async () => {
    try{
      const r = await fetch('/api/bootstrap', {headers: hdrs(), cache: 'no-store'});
      if (!r.ok) return;
      const c = await r.json().catch(() => null);
      if (!c || c.error) return;
      dot.classList.remove('off');
      if (c.bootId) store._serverBootId = c.bootId;
      store._acpLoggedOut = Boolean(c.loggedOut);
      if (Array.isArray(c.providers)){
        RELAY.list = c.providers;
        RELAY.dirty = JSON.parse(JSON.stringify(RELAY.list));
      }
      if (Array.isArray(c.config)) store.CONFIG = c.config;
      if (c.modes && Array.isArray(c.modes.availableModes)) store.MODES = c.modes.availableModes;
      if (c.tier) store.TIER = c.tier;
      if (c.account) store.ACCT_INFO = c.account;
      fillModels(c.models, {forceClear: store._acpLoggedOut});
      renderAcctCard();
      renderModeBadge();
      if (Array.isArray(c.sessions)){
        store.allSessions = c.sessions;
        renderSessions();
      }
      if (store.session){
        if (!LIVE_STREAMS[store.session]){
          applySavedSessionModel(store.session);
          await syncSessionFromServer(store.session, {force: true});
        } else if (reason === 'sse-boot' || reason === 'healthz-boot'){
          // 服务端已重启：旧前台 fetch 已断，立即强制接回抢救进度（不等待 35s 空闲阈值）
          const st = LIVE_STREAMS[store.session];
          if (st && st.checkZombie) st.checkZombie(true, true);
        }
      }
    }catch(_){}
    finally{
      _bootSyncInflight = null;
    }
  })();
  return _bootSyncInflight;
}


let _lastModelsDomSig = '';
export function fillModels(list, opts){
  opts = opts || {};
  if (Array.isArray(list)){
    if (list.length > 0){
      store.OFFICIAL_MODELS = list;
      store._acpLoggedOut = false;
      _modelsRetryCount = 0;
      if (_modelsRetryTimer){ clearTimeout(_modelsRetryTimer); _modelsRetryTimer = null; }
    } else if (opts.forceClear){
      store.OFFICIAL_MODELS = [];
    }
  }
  const effList = store.OFFICIAL_MODELS;
  const domSig = (store._acpLoggedOut ? '1' : '0') + '|' +
    (effList || []).map(m => m.id + ':' + (m.name || '')).join(',') + '|' +
    (RELAY.list || []).map(p => p.id + ':' + (p.displayName || p.name) + ':' + JSON.stringify(p.health || {}) + ':' + (p.models || []).join('.')).join(',');
  if (domSig === _lastModelsDomSig && sel.options.length > 0 && !opts.forceRebuild){
    return;
  }
  _lastModelsDomSig = domSig;
  const prev = sel.value;
  sel.innerHTML = '';
  const g1 = document.createElement('optgroup');
  g1.label = 'Antigravity';
  (effList && effList.length ? effList : []).forEach(m => {
    const o = document.createElement('option');
    o.value = m.id; o.textContent = m.name || m.id; g1.appendChild(o);
  });
  if (!g1.children.length){
    const o = document.createElement('option');
    o.value = '';
    o.textContent = store._acpLoggedOut
      ? '官方模型：需要重新登录'
      : (_modelsRetryCount >= 6 ? '官方模型：暂未就绪（点设置查看）' : '官方模型：正在重连加载…');
    o.disabled = true;
    g1.appendChild(o);
    if (!store._acpLoggedOut) scheduleModelsWarmRetry();
  }
  sel.appendChild(g1);
  if ((RELAY.list||[]).length){
    const g2 = document.createElement('optgroup');
    g2.label = '中转站 / 纯文本桥';
    RELAY.list.forEach(p => (p.models||[]).forEach(m => {
      const o = document.createElement('option');
      o.value = 'relay:' + p.id + ':' + m;
      const mm = (p.modelMeta && p.modelMeta[m]) || {};
      const disp = mm.name ? (mm.name + (mm.description ? ' · ' + mm.description : '')) : m;
      const tag = (p.toolMode === 'xml') ? '🧩 ' : '';
      const health = p.health || {};
      const warning = health.state === 'unavailable' ? '⚠ ' : '';
      o.textContent = warning + tag + (p.displayName || p.name) + ' · ' + disp;
      o.title = [m, mm.description, health.reason,
        health.checkedAt ? ('状态检查：' + new Date(health.checkedAt*1000).toLocaleTimeString()) : ''].filter(Boolean).join(' — ');
      g2.appendChild(o);
    }));
    if (g2.children.length) sel.appendChild(g2);
  }
  modelSelection.preserve(prev);
  bus.emit('models:changed');
}


/* ==========================================================================
   Custom Tags & Project Groups (Free CRUD, 3px Sidebar Stripe & Filter Bar)
   ========================================================================== */

export const TAG_COLORS = [
  '#6c8ebf', '#63a69f', '#82a973', '#c49b5a',
  '#c47a7a', '#9c7eb8', '#68a2b9', '#b88464',
];

function getCustomTagsList() {
  return Array.isArray(CFG.customTags) ? CFG.customTags : [];
}
function getProjectGroupsList() {
  return Array.isArray(CFG.projectGroups) ? CFG.projectGroups : [];
}

export function getSessionTagBinding(sid) {
  const map = (CFG.sessionTags && typeof CFG.sessionTags === 'object') ? CFG.sessionTags : {};
  const raw = sid ? map[sid] : null;
  if (!raw) return { tagId: '', projectId: '' };
  if (typeof raw === 'string') {
    const isProj = getProjectGroupsList().some(g => g && g.id === raw);
    return isProj ? { tagId: '', projectId: raw } : { tagId: raw, projectId: '' };
  }
  if (typeof raw === 'object') {
    return {
      tagId: String(raw.tagId || ''),
      projectId: String(raw.projectId || ''),
    };
  }
  return { tagId: '', projectId: '' };
}

export function resolveSessionTagMeta(sid) {
  const b = getSessionTagBinding(sid);
  const tag = b.tagId ? (getCustomTagsList().find(t => t && t.id === b.tagId) || null) : null;
  const project = b.projectId ? (getProjectGroupsList().find(g => g && g.id === b.projectId) || null) : null;
  return { tag, project, primary: project || tag || null };
}

export async function createTagOrGroup({ name, color, kind }) {
  const cleanName = String(name || '').trim().slice(0, 24);
  if (!cleanName) return null;
  const k = kind === 'project' ? 'project' : 'tag';
  const col = String(color || TAG_COLORS[0]).trim() || TAG_COLORS[0];
  const item = {
    id: (k === 'project' ? 'prj-' : 'tag-') + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 5),
    name: cleanName,
    color: col,
    kind: k,
  };
  if (k === 'project') {
    const next = [...getProjectGroupsList(), item];
    await patchCfg({ projectGroups: next }, { apply: false });
  } else {
    const next = [...getCustomTagsList(), item];
    await patchCfg({ customTags: next }, { apply: false });
  }
  renderTagFilterBar();
  renderSessions();
  renderHeaderTagBadge();
  return item;
}

export async function updateTagOrGroup(id, kind, { name, color }) {
  const k = kind === 'project' ? 'project' : 'tag';
  const list = k === 'project' ? getProjectGroupsList() : getCustomTagsList();
  const next = list.map(it => {
    if (!it || it.id !== id) return it;
    return Object.assign({}, it, {
      name: name !== undefined ? (String(name).trim().slice(0, 24) || it.name) : it.name,
      color: color !== undefined ? (String(color).trim() || it.color) : it.color,
    });
  });
  await patchCfg(k === 'project' ? { projectGroups: next } : { customTags: next }, { apply: false });
  renderTagFilterBar();
  renderSessions();
  renderHeaderTagBadge();
}

export async function deleteTagOrGroup(id, kind) {
  const k = kind === 'project' ? 'project' : 'tag';
  const list = k === 'project' ? getProjectGroupsList() : getCustomTagsList();
  const next = list.filter(it => it && it.id !== id);
  const stPatch = {};
  const map = (CFG.sessionTags && typeof CFG.sessionTags === 'object') ? CFG.sessionTags : {};
  for (const [sid, val] of Object.entries(map)) {
    const b = getSessionTagBinding(sid);
    let changed = false;
    if (k === 'tag' && b.tagId === id) { b.tagId = ''; changed = true; }
    if (k === 'project' && b.projectId === id) { b.projectId = ''; changed = true; }
    if (changed) {
      stPatch[sid] = (b.tagId || b.projectId) ? b : null;
    }
  }
  if (store.activeTagFilter === (k + ':' + id)) store.activeTagFilter = '';
  const patch = k === 'project' ? { projectGroups: next } : { customTags: next };
  if (Object.keys(stPatch).length) patch.sessionTags = stPatch;
  await patchCfg(patch, { apply: false });
  if (CFG.sessionTags) {
    for (const [sid, val] of Object.entries(stPatch)) {
      if (val === null) delete CFG.sessionTags[sid];
      else CFG.sessionTags[sid] = val;
    }
  }
  renderTagFilterBar();
  renderSessions();
  renderHeaderTagBadge();
}

export async function assignSessionTag(sid, { tagId, projectId }) {
  if (!sid) return;
  const cur = getSessionTagBinding(sid);
  const nextTag = tagId !== undefined ? String(tagId || '') : cur.tagId;
  const nextProj = projectId !== undefined ? String(projectId || '') : cur.projectId;
  const val = (nextTag || nextProj) ? { tagId: nextTag, projectId: nextProj } : null;
  await patchCfg({ sessionTags: { [sid]: val } }, { apply: false });
  if (!CFG.sessionTags || typeof CFG.sessionTags !== 'object') CFG.sessionTags = {};
  if (val === null) delete CFG.sessionTags[sid];
  else CFG.sessionTags[sid] = val;
  renderTagFilterBar();
  renderSessions();
  renderHeaderTagBadge();
  renderAcctCard();
}

export function renderHeaderTagBadge() {
  const el = $('hTagBadge');
  if (!el) return;
  if (!store.session) {
    el.style.display = 'none';
    return;
  }
  const meta = resolveSessionTagMeta(store.session);
  if (meta.primary) {
    const parts = [];
    if (meta.project) parts.push(meta.project.name);
    if (meta.tag) parts.push(meta.tag.name);
    el.style.display = 'inline-flex';
    el.style.setProperty('--tag-c', meta.primary.color);
    el.innerHTML = '<span class="h-tag-stripe" style="background:' + esc(meta.primary.color) + '"></span>' +
      '<span>' + esc(parts.join(' · ')) + '</span>';
    el.title = '当前会话分组：' + parts.join(' / ') + '（点击快速切换）';
  } else if (getCustomTagsList().length || getProjectGroupsList().length) {
    el.style.display = 'inline-flex';
    el.style.removeProperty('--tag-c');
    el.innerHTML = iconSvg('tag', { size: 11 }) + '<span>标签</span>';
    el.title = '为当前会话绑定标签或项目分组';
  } else {
    el.style.display = 'none';
  }
  el.onclick = (e) => {
    e.stopPropagation();
    openSessionTagPicker(store.session, el);
  };
}

export function renderTagFilterBar() {
  const bar = $('sessFilterBar');
  if (!bar) return;
  const tags = getCustomTagsList();
  const projs = getProjectGroupsList();
  const active = store.activeTagFilter || '';
  const allCount = (store.allSessions || []).length;

  const countFor = (kind, id) => (store.allSessions || []).filter(s => {
    const b = getSessionTagBinding(s.sessionId);
    return kind === 'project' ? b.projectId === id : b.tagId === id;
  }).length;

  const chipsHtml = [
    '<button type="button" class="sf-pill' + (!active ? ' on' : '') + '" data-sf="" role="tab" aria-selected="' + (!active) + '">' +
      '<span>全部</span><span class="sf-cnt">' + allCount + '</span></button>',
    ...projs.map(g => {
      const fk = 'project:' + g.id;
      const on = active === fk;
      return '<button type="button" class="sf-pill' + (on ? ' on' : '') + '" data-sf="' + esc(fk) + '" role="tab" aria-selected="' + on + '">' +
        '<span class="sf-dot" style="background:' + esc(g.color || TAG_COLORS[0]) + '"></span>' +
        '<span>' + esc(g.name) + '</span><span class="sf-cnt">' + countFor('project', g.id) + '</span></button>';
    }),
    ...tags.map(t => {
      const fk = 'tag:' + t.id;
      const on = active === fk;
      return '<button type="button" class="sf-pill' + (on ? ' on' : '') + '" data-sf="' + esc(fk) + '" role="tab" aria-selected="' + on + '">' +
        '<span class="sf-dot" style="background:' + esc(t.color || TAG_COLORS[0]) + '"></span>' +
        '<span>' + esc(t.name) + '</span><span class="sf-cnt">' + countFor('tag', t.id) + '</span></button>';
    }),
    '<button type="button" class="sf-pill sf-add" id="tagMgrOpenBtn" title="管理自定义标签与项目分组">' +
      iconSvg('plus', { size: 12 }) + '<span>分组</span></button>',
  ].join('');

  bar.innerHTML = chipsHtml;
  bar.querySelectorAll('.sf-pill[data-sf]').forEach(btn => {
    btn.onclick = () => {
      store.activeTagFilter = btn.dataset.sf || '';
      renderTagFilterBar();
      renderSessions();
    };
  });
  const addBtn = $('tagMgrOpenBtn');
  if (addBtn) addBtn.onclick = () => openTagManagerModal();
}

export function openSessionTagPicker(sid, anchorEl) {
  document.querySelectorAll('.sess-tag-pop').forEach(x => x.remove());
  if (!sid || !anchorEl) return;
  const pop = document.createElement('div');
  pop.className = 'float-pop sess-tag-pop on';
  pop.setAttribute('role', 'menu');

  const cur = getSessionTagBinding(sid);
  const tags = getCustomTagsList();
  const projs = getProjectGroupsList();

  pop.innerHTML =
    '<div class="fp-hd"><span>设置会话标签 / 项目分组</span>' +
      '<button type="button" class="btn ghost sm" id="stpManageBtn" style="width:auto">管理</button>' +
    '</div>' +
    '<div class="stp-group">' +
      '<div class="stp-lbl">' + iconSvg('folder', { size: 12 }) + '<span>项目分组</span></div>' +
      '<div class="stp-pills">' +
        '<button type="button" class="stp-btn' + (!cur.projectId ? ' on' : '') + '" data-pk="">无</button>' +
        projs.map(g =>
          '<button type="button" class="stp-btn' + (cur.projectId === g.id ? ' on' : '') + '" data-pk="' + esc(g.id) + '">' +
          '<span class="sf-dot" style="background:' + esc(g.color) + '"></span><span>' + esc(g.name) + '</span></button>'
        ).join('') +
      '</div>' +
    '</div>' +
    '<div class="stp-group">' +
      '<div class="stp-lbl">' + iconSvg('tag', { size: 12 }) + '<span>自定义标签</span></div>' +
      '<div class="stp-pills">' +
        '<button type="button" class="stp-btn' + (!cur.tagId ? ' on' : '') + '" data-tk="">无</button>' +
        tags.map(t =>
          '<button type="button" class="stp-btn' + (cur.tagId === t.id ? ' on' : '') + '" data-tk="' + esc(t.id) + '">' +
          '<span class="sf-dot" style="background:' + esc(t.color) + '"></span><span>' + esc(t.name) + '</span></button>'
        ).join('') +
      '</div>' +
    '</div>' +
    (!tags.length && !projs.length
      ? '<div class="fp-empty">还没有标签或项目分组，点右上角「管理」自由创建</div>'
      : '');

  document.body.appendChild(pop);
  positionFloating(anchorEl, pop, { placement: 'bottom-start', offset: 6, maxWidth: 300, maxHeight: 360 });

  const close = () => {
    pop.remove();
    document.removeEventListener('click', onOut);
    document.removeEventListener('keydown', onKey);
  };
  const onOut = (e) => { if (!pop.contains(e.target) && !anchorEl.contains(e.target)) close(); };
  const onKey = (e) => { if (e.key === 'Escape') close(); };
  setTimeout(() => {
    document.addEventListener('click', onOut);
    document.addEventListener('keydown', onKey);
  }, 10);

  const mBtn = pop.querySelector('#stpManageBtn');
  if (mBtn) mBtn.onclick = () => { close(); openTagManagerModal(); };
  pop.querySelectorAll('[data-pk]').forEach(btn => {
    btn.onclick = async () => {
      await assignSessionTag(sid, { projectId: btn.dataset.pk || '' });
      close();
    };
  });
  pop.querySelectorAll('[data-tk]').forEach(btn => {
    btn.onclick = async () => {
      await assignSessionTag(sid, { tagId: btn.dataset.tk || '' });
      close();
    };
  });
}

export function openTagManagerModal() {
  let panel = $('tagMgrPanel');
  if (!panel) {
    panel = document.createElement('div');
    panel.className = 'panel';
    panel.id = 'tagMgrPanel';
    panel.innerHTML =
      '<div class="box" style="max-width:520px">' +
        '<div class="hd">' + iconSvg('tag', { size: 16 }) + '<b>自定义标签与项目分组</b><span style="flex:1"></span>' +
          '<button type="button" class="iconbtn" id="tagMgrClose">' + iconSvg('x', { size: 15 }) + '</button></div>' +
        '<div class="bd" id="tagMgrBody"></div>' +
      '</div>';
    document.body.appendChild(panel);
    panel.onclick = (e) => { if (e.target === panel) panel.classList.remove('on'); };
    $('tagMgrClose').onclick = () => panel.classList.remove('on');
  }
  renderTagManagerBody();
  panel.classList.add('on');
}

function renderTagManagerBody() {
  const body = $('tagMgrBody');
  if (!body) return;
  const tags = getCustomTagsList();
  const projs = getProjectGroupsList();
  let selectedColor = TAG_COLORS[0];

  const renderItemRow = (item, kind) =>
    '<div class="tm-row" data-id="' + esc(item.id) + '" data-kind="' + kind + '">' +
      '<input type="color" class="tm-col" value="' + esc(item.color || TAG_COLORS[0]) + '" title="修改色标">' +
      '<input type="text" class="inp2 tm-nm" value="' + esc(item.name) + '" style="flex:1">' +
      '<button type="button" class="btn ghost sm tm-save" style="width:auto">保存</button>' +
      '<button type="button" class="iconbtn tm-del" title="删除" style="width:30px;height:30px">' + iconSvg('trash', { size: 13 }) + '</button>' +
    '</div>';

  body.innerHTML =
    '<div class="tm-create">' +
      '<div style="display:flex;gap:6px;flex-wrap:wrap">' +
        '<select id="tmKindSel" class="inp2" style="width:auto">' +
          '<option value="project">项目分组</option>' +
          '<option value="tag">自定义标签</option>' +
        '</select>' +
        '<input id="tmNewName" class="inp2" placeholder="如：antigravity-web、数学、前端重构…" style="flex:1;min-width:150px">' +
        '<button type="button" class="btn primary sm" id="tmAddBtn" style="width:auto">创建</button>' +
      '</div>' +
      '<div class="tm-swatches" id="tmSwatches">' +
        TAG_COLORS.map((c, idx) =>
          '<button type="button" class="tm-sw' + (idx === 0 ? ' on' : '') + '" data-col="' + c + '" style="background:' + c + '" title="' + c + '"></button>'
        ).join('') +
        '<input type="color" id="tmCustomColor" value="' + TAG_COLORS[0] + '" class="tm-col" title="自定义颜色">' +
      '</div>' +
    '</div>' +
    '<div class="tm-sec"><div class="lbl2">项目分组 (' + projs.length + ')</div>' +
      (projs.length ? projs.map(g => renderItemRow(g, 'project')).join('') : '<div class="tsd-empty">暂无项目分组</div>') +
    '</div>' +
    '<div class="tm-sec"><div class="lbl2">自定义标签 (' + tags.length + ')</div>' +
      (tags.length ? tags.map(t => renderItemRow(t, 'tag')).join('') : '<div class="tsd-empty">暂无自定义标签</div>') +
    '</div>';

  body.querySelectorAll('#tmSwatches .tm-sw').forEach(sw => {
    sw.onclick = () => {
      selectedColor = sw.dataset.col;
      if ($('tmCustomColor')) $('tmCustomColor').value = selectedColor;
      body.querySelectorAll('#tmSwatches .tm-sw').forEach(x => x.classList.toggle('on', x === sw));
    };
  });
  if ($('tmCustomColor')) {
    $('tmCustomColor').oninput = (e) => { selectedColor = e.target.value; };
  }
  const doCreate = async () => {
    const nm = ($('tmNewName') && $('tmNewName').value || '').trim();
    const kind = ($('tmKindSel') && $('tmKindSel').value) || 'project';
    if (!nm) { toast('请输入名称'); return; }
    await createTagOrGroup({ name: nm, color: selectedColor, kind });
    toast('已创建「' + nm + '」');
    renderTagManagerBody();
  };
  if ($('tmAddBtn')) $('tmAddBtn').onclick = doCreate;
  if ($('tmNewName')) $('tmNewName').onkeydown = (e) => { if (e.key === 'Enter') doCreate(); };

  body.querySelectorAll('.tm-row').forEach(row => {
    const id = row.dataset.id, kind = row.dataset.kind;
    const nmInp = row.querySelector('.tm-nm');
    const colInp = row.querySelector('.tm-col');
    row.querySelector('.tm-save').onclick = async () => {
      await updateTagOrGroup(id, kind, { name: nmInp.value, color: colInp.value });
      toast('已更新分组');
      renderTagManagerBody();
    };
    row.querySelector('.tm-del').onclick = async () => {
      await deleteTagOrGroup(id, kind);
      toast('已删除分组');
      renderTagManagerBody();
    };
  });
}

export function renderSessions(){
  const q = store.filterQ.trim().toLowerCase();
  const tf = store.activeTagFilter || '';
  const list = store.allSessions.filter(s => {
    if (q && !(s.title || '').toLowerCase().includes(q)) return false;
    if (tf) {
      const [kind, id] = tf.split(':');
      const b = getSessionTagBinding(s.sessionId);
      if (kind === 'project' && b.projectId !== id) return false;
      if (kind === 'tag' && b.tagId !== id) return false;
    }
    return true;
  });
  sessList.innerHTML = '';
  if (!list.length){
    sessList.innerHTML = '<div style="padding:10px;color:var(--dim2);' +
      'font-size:12.5px">' + (q || tf ? '没有匹配的会话' : '还没有历史会话') + '</div>';
    return;
  }
  list.forEach(s => {
    const d = document.createElement('div');
    const meta = resolveSessionTagMeta(s.sessionId);
    d.className = 'sess' + (s.sessionId === store.session ? ' on' : '') + (meta.primary ? ' has-tag-stripe' : '');
    d.dataset.sid = s.sessionId;
    if (meta.primary && meta.primary.color) {
      d.dataset.tagColor = meta.primary.color;
      d.style.setProperty('--sess-tag-color', meta.primary.color);
    }
    const t = document.createElement('div');
    t.className = 't'; t.textContent = s.title || '(无标题)';
    const dt = document.createElement('div');
    dt.className = 'd'; dt.textContent = fmtTime(s.updatedAt);
    if (LIVE_STREAMS[s.sessionId]){
      const runDot = document.createElement('span');
      runDot.className = 'run-dot';
      runDot.textContent = '● 生成中';
      runDot.style.cssText = 'font-size:10.5px;color:var(--ok);font-weight:600;margin-left:6px';
      dt.appendChild(runDot);
    }
    d.appendChild(t);
    if (meta.project || meta.tag) {
      const tagRow = document.createElement('div');
      tagRow.className = 'sess-tags';
      if (meta.project) {
        tagRow.insertAdjacentHTML('beforeend',
          '<span class="sess-tag-chip" style="--tc:' + esc(meta.project.color) + '">' + esc(meta.project.name) + '</span>');
      }
      if (meta.tag) {
        tagRow.insertAdjacentHTML('beforeend',
          '<span class="sess-tag-chip" style="--tc:' + esc(meta.tag.color) + '">' + esc(meta.tag.name) + '</span>');
      }
      d.appendChild(tagRow);
    }
    if (s.worktree && s.worktree.branch){
      const wt = document.createElement('div');
      wt.className = 'wt-tag';
      wt.innerHTML = iconSvg('gitBranch', { size: 11 }) + '<span>' + esc(s.worktree.branch) + '</span>';
      wt.title = s.worktree.path || '';
      d.appendChild(wt);
    }
    d.appendChild(dt);
    if (s.pinned){
      const p = document.createElement('span');
      p.className = 'pin'; p.innerHTML = iconSvg('pin', { size: 11 });
      d.appendChild(p);
    }
    const more = document.createElement('span');
    more.className = 'more'; more.innerHTML = iconSvg('more', { size: 14 });
    more.onclick = ev => { ev.stopPropagation(); sessMenu(s, ev); };
    d.appendChild(more);
    d.addEventListener('pointerdown', () => prefetchSession(s.sessionId), {passive: true});
    d.addEventListener('mouseenter', () => prefetchSession(s.sessionId), {passive: true});
    d.onclick = () => openSession(s.sessionId);
    sessList.appendChild(d);
  });
  schedulePrewarmTopSessions(300, 5);
}

export function sessMenu(s, ev){
  document.querySelectorAll('.sessmenu').forEach(x=>x.remove());
  const anchor = ev.currentTarget || ev.target;
  const m = document.createElement('div');
  m.className = 'sessmenu float-pop on';
  m.setAttribute('role', 'menu');
  [['tag', '设置标签 / 项目分组', ()=>openSessionTagPicker(s.sessionId, anchor)],
   ['edit', '重命名', ()=>renameSess(s)],
   ['pin', s.pinned?'取消置顶':'置顶', ()=>pinSess(s)],
   ['download', '导出 Markdown', ()=>exportSess(s,'md')],
   ['download', '导出 JSON', ()=>exportSess(s,'json')],
   ['trash', '隐藏会话（软删）', ()=>delSess(s, false)],
   ['trash', '彻底删除本地记录', ()=>delSess(s, true), true]].forEach(([ic, txt, fn, danger])=>{
    const it = document.createElement('button');
    it.type = 'button';
    it.className = 'sessmenu-item' + (danger ? ' danger' : '');
    it.innerHTML = iconSvg(ic, { size: 13 }) + '<span>' + esc(txt) + '</span>';
    it.onclick = () => { m.remove(); fn(); };
    m.appendChild(it);
  });
  document.body.appendChild(m);
  positionFloating(anchor, m, { placement: 'bottom-end', offset: 6, maxWidth: 210, maxHeight: 320 });
  setTimeout(()=>{
    const close = e => { if(!m.contains(e.target)){ m.remove();
      document.removeEventListener('click', close); } };
    document.addEventListener('click', close);
  }, 10);
}

export async function renameSess(s){
  const t = prompt('新标题', s.title || '');
  if (t === null) return;
  await fetch('/api/session/rename', {method:'POST', headers:hdrs(),
    body: JSON.stringify({session: s.sessionId, title: t})});
  s.title = t; renderSessions(); toast('已重命名');
}
export async function pinSess(s){
  s.pinned = !s.pinned;
  try{ await fetch('/api/session/pin', {method:'POST', headers:hdrs(),
    body: JSON.stringify({session: s.sessionId, pinned: s.pinned})}); }catch(e){}
  store.allSessions.sort((a,b)=> (b.pinned?1:0)-(a.pinned?1:0) ||
    String(b.updatedAt||'').localeCompare(String(a.updatedAt||'')));
  renderSessions();
}
export function exportSess(s, fmt){
  const u = '/api/export?session=' + encodeURIComponent(s.sessionId) +
    '&fmt=' + fmt + '&t=' + encodeURIComponent(getToken());
  const a = document.createElement('a');
  a.href = u; a.download = '';
  document.body.appendChild(a); a.click(); a.remove();
  toast('已导出 ' + fmt.toUpperCase());
}

export async function delSess(s, purge){
  const msg = purge
    ? ('⚠️ 彻底擦除会话「' + (s.title||'无标题') + '」的本地聊天正文、压缩缓存与隐私映射？（不可恢复）')
    : ('从列表隐藏会话「' + (s.title||'无标题') + '」？（本地历史仍保留备查）');
  if (!confirm(msg)) return;
  await fetch('/api/session/delete', {method:'POST', headers:hdrs(),
    body: JSON.stringify({session: s.sessionId, purge: Boolean(purge)})});
  store.allSessions = store.allSessions.filter(x=>x.sessionId!==s.sessionId);
  _SESS_COMPOSE.delete(s.sessionId);
  try{ localStorage.removeItem(draftKey(s.sessionId)); }catch(_){}
  invalidateSessionCache(s.sessionId);
  if (store.session === s.sessionId) await newSession();
  renderSessions(); toast(purge ? '已彻底擦除本地会话记录' : '已隐藏会话');
}

export async function refreshSessions(){
  if (qs.has('taskSpace')) return;
  try{
    const r = await fetch('/api/sessions', {headers: hdrs()});
    store.allSessions = (await r.json()).sessions || [];
    renderTagFilterBar();
    renderSessions();
    renderHeaderTagBadge();
  }catch(e){}
}

export function welcome(){
  log.innerHTML =
    '<div class="tip">直接输入开始，或者选一个：' +
    '<div class="grid">' +
    '<div class="card" data-p="看看当前目录有什么文件，简单说一下结构"><div class="h">📁 看项目</div><div class="s">列出当前目录结构</div></div>' +
    '<div class="card" data-p="帮我检查一下系统状态，磁盘、内存、有没有异常进程"><div class="h">🩺 查系统</div><div class="s">磁盘内存进程检查</div></div>' +
    '<div class="card" data-p="搜索一下最新的 AI 模型发布消息"><div class="h">🌐 联网搜</div><div class="s">搜最新资讯</div></div>' +
    '<div class="card" data-p="写一个 Python 脚本，统计一个目录下各种类型文件的数量"><div class="h">✍ 写代码</div><div class="s">生成并运行脚本</div></div>' +
    '</div></div>';
  log.querySelectorAll('[data-p]').forEach(c => {
    c.onclick = () => { inp.value = c.dataset.p; inp.focus(); autoGrow(); };
  });
}

export async function newSession(){
  if (store.session){
    saveSessionScroll(store.session, true);
    if (sel.value) saveSessionModel(store.session, sel.value, store.useRelay ? (store.useRelay.effort || $('effortSel').value || '') : '');
  }
  if (sel.value.startsWith('relay:')){
    const curVal = sel.value;
    const curEff = $('effortSel').value || '';
    let sid = '';
    try{
      const r = await fetch('/api/session/new', {method:'POST', headers: hdrs(), body: JSON.stringify({})});
      const c = await r.json();
      if (r.ok && c.session) sid = c.session;
    }catch(e){}
    if (!sid) sid = 'r' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
    store.session = sid;
    store.relaySid = sid;
    store.HIST_PAGE = {sid, start: 0, total: 0, hasMore: false, userBefore: 0, loading: false};
    sel.value = curVal;
    try{ localStorage.setItem('agy_last_sid', sid); }catch(e){}
    saveSessionModel(sid, curVal, curEff);
    log.innerHTML = '';
    await sel.onchange();
    store.SESS_USAGE = {in:0, out:0, cacheRead:0, cacheWrite:0, think:0,
                  total:0, cacheRate:null, cacheReported:false, turns:0};
    store.CTX = {used:0, size:0};
    updateUsageBar();
    hTitle.textContent = '新对话';
    syncStreamUI();
    toggleSide(false);
    return;
  }
  // 0ms 即时视觉响应：立刻切到新对话欢迎页并收起侧边栏，后端会话创建在后台无感完成
  const myNewSeq = ++_openSeq;
  _cancelPinScroll();
  store.CACHE_HINT = null; renderCacheHint();
  store.useRelay = null; store.relaySid = null;
  store.SESS_USAGE = {in:0, out:0, cacheRead:0, cacheWrite:0, think:0,
                total:0, cacheRate:null, cacheReported:false, turns:0};
  store.CTX = {used:0, size:0};
  updateUsageBar();
  hTitle.textContent = '新对话';
  updateWorktreeBadge(null, '');
  welcome();
  toggleSide(false);
  try{
    const reqModel = sel.value.startsWith('relay:') ? undefined : sel.value;
    const pNew = fetch('/api/session/new', {
      method:'POST', headers: hdrs(),
      body: JSON.stringify({model: reqModel})
    }).then(r => r.json());
    store._pendingNewSessionPromise = pNew;
    const c = await pNew;
    if (store._pendingNewSessionPromise === pNew) store._pendingNewSessionPromise = null;
    if (myNewSeq !== _openSeq) return;
    if (c.error) throw new Error(c.error);
    store.session = c.session;
    store.HIST_PAGE = {sid: store.session, start: 0, total: 0, hasMore: false, userBefore: 0, loading: false};
    try{ localStorage.setItem('agy_last_sid', store.session); }catch(e){}
    if (Array.isArray(c.models) && c.models.length) fillModels(c.models);
    else if (c.loggedOut){ store._acpLoggedOut = true; fillModels([], {forceClear: true}); }
    if (sel.value && !sel.value.startsWith('relay:')) saveSessionModel(store.session, sel.value, '');
    restoreDraft(store.session);
    syncStreamUI();
    refreshSessions();
  }catch(e){
    store._pendingNewSessionPromise = null;
    if (myNewSeq !== _openSeq) return;
    log.innerHTML = '<div class="tip">开新会话失败：' + esc(e.message) + '</div>';
  }
}


export function renderHistMoreBar(){
  const old = log.querySelector('.hist-more-bar');
  if (old) old.remove();
  if (!store.HIST_PAGE.hasMore || store.HIST_PAGE.sid !== store.session || store.HIST_PAGE.start <= 0) return;
  const bar = document.createElement('div');
  bar.className = 'hist-more-bar';
  const rem = store.HIST_PAGE.start;
  const step = Math.min(_HIST_PAGE_SIZE, rem);
  bar.innerHTML =
    '<span>⬆️ 还有 <b>' + rem + '</b> 条更早消息（共 ' + store.HIST_PAGE.total + ' 条）</span>' +
    '<button type="button" data-hist-more="step">加载更早 ' + step + ' 条</button>' +
    (rem > _HIST_PAGE_SIZE ? '<button type="button" data-hist-more="all">全部加载</button>' : '');
  const bStep = bar.querySelector('[data-hist-more="step"]');
  const bAll = bar.querySelector('[data-hist-more="all"]');
  if (bStep) bStep.onclick = () => loadOlderHistory(false);
  if (bAll) bAll.onclick = () => loadOlderHistory(true);
  log.prepend(bar);
}

export async function loadOlderHistory(loadAll){
  if (store.HIST_PAGE.loading || !store.HIST_PAGE.hasMore || store.HIST_PAGE.sid !== store.session) return;
  const sid = store.session;
  const before = store.HIST_PAGE.start;
  const lim = loadAll ? Math.min(500, before) : _HIST_PAGE_SIZE;
  store.HIST_PAGE.loading = true;
  const bar = log.querySelector('.hist-more-bar');
  if (bar) bar.querySelectorAll('button').forEach(bt => { bt.disabled = true; });
  try{
    const r = await fetch(
      '/api/transcript?session=' + encodeURIComponent(sid) + '&limit=' + lim + '&before=' + before,
      {headers: hdrs()}
    );
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const d = await r.json();
    if (sid !== store.session) return;
    const msgs = Array.isArray(d.messages) ? d.messages : [];
    const prevH = log.scrollHeight;
    const prevTop = log.scrollTop;
    const frag = document.createDocumentFragment();
    for (const m of msgs){
      frag.appendChild(buildHistoryMsgNode(m));
    }
    const curBar = log.querySelector('.hist-more-bar');
    if (curBar && curBar.nextSibling){
      log.insertBefore(frag, curBar.nextSibling);
    } else if (curBar){
      log.appendChild(frag);
    } else {
      log.prepend(frag);
    }
    store.HIST_PAGE.start = typeof d.start === 'number' ? d.start : Math.max(0, before - msgs.length);
    store.HIST_PAGE.total = typeof d.total === 'number' ? d.total : store.HIST_PAGE.total;
    store.HIST_PAGE.hasMore = Boolean(d.hasMore) && store.HIST_PAGE.start > 0;
    store.HIST_PAGE.userBefore = typeof d.userBefore === 'number' ? d.userBefore : 0;
    store.HIST_PAGE.loading = false;
    renderHistMoreBar();
    const newH = log.scrollHeight;
    log.scrollTop = prevTop + (newH - prevH);
  }catch(e){
    store.HIST_PAGE.loading = false;
    renderHistMoreBar();
    toast('加载更早消息失败：' + (e.message || e));
  }
}


const _SESS_SCROLL = (() => {
  try{ return JSON.parse(sessionStorage.getItem('agy_sess_scroll') || '{}') || {}; }catch(_){ return {}; }
})();
let _scrollSaveTimer = null;
let _suppressScrollSaveUntil = 0;
function _persistScrollMap(){
  try{
    const keys = Object.keys(_SESS_SCROLL);
    if (keys.length > 60){
      keys.sort((a, b) => (_SESS_SCROLL[a].ts || 0) - (_SESS_SCROLL[b].ts || 0));
      for (let i = 0; i < keys.length - 40; i++) delete _SESS_SCROLL[keys[i]];
    }
    sessionStorage.setItem('agy_sess_scroll', JSON.stringify(_SESS_SCROLL));
  }catch(_){}
}
function saveSessionScroll(sid, force){
  if (!sid || !log.querySelector('.msg')) return;
  if (!force && Date.now() < _suppressScrollSaveUntil) return;
  const gap = Math.max(0, log.scrollHeight - log.scrollTop - log.clientHeight);
  _SESS_SCROLL[sid] = {
    atBottom: gap < 100,
    scrollTop: Math.max(0, Math.round(log.scrollTop)),
    fromBottom: Math.round(gap),
    ts: Date.now(),
  };
  clearTimeout(_scrollSaveTimer);
  _scrollSaveTimer = setTimeout(_persistScrollMap, 250);
}
function loadSessionScroll(sid){
  return (sid && _SESS_SCROLL[sid]) ? _SESS_SCROLL[sid] : null;
}

let _pinBotSeq = 0;
let _pinCleanup = null;
function _cancelPinScroll(){
  if (_pinCleanup){ try{ _pinCleanup(); }catch(_){} _pinCleanup = null; }
}
function pinLogToBottom(sid){
  _cancelPinScroll();
  const token = ++_pinBotSeq;
  let stopped = false;
  const stop = () => {
    if (stopped) return;
    stopped = true;
    _cancelPinScroll();
  };
  const jump = () => {
    if (stopped || token !== _pinBotSeq || (sid && store.session !== sid)) return;
    _suppressScrollSaveUntil = Date.now() + 200;
    log.scrollTop = log.scrollHeight;
    if (typeof syncToBot === 'function') syncToBot();
  };
  const evOpts = {passive: true};
  log.addEventListener('touchstart', stop, evOpts);
  log.addEventListener('pointerdown', stop, evOpts);
  log.addEventListener('wheel', stop, evOpts);
  let ro = null;
  if (typeof ResizeObserver !== 'undefined'){
    ro = new ResizeObserver(jump);
    ro.observe(log);
    const tailMsgs = log.querySelectorAll('.msg');
    for (let i = Math.max(0, tailMsgs.length - 6); i < tailMsgs.length; i++){
      ro.observe(tailMsgs[i]);
    }
  }
  const imgs = [];
  log.querySelectorAll('img').forEach(img => {
    if (!img.complete){
      img.addEventListener('load', jump, {once: true});
      imgs.push(img);
    }
  });
  const timers = [
    setTimeout(jump, 60),
    setTimeout(jump, 200),
    setTimeout(jump, 500),
    setTimeout(stop, 1800),
  ];
  _pinCleanup = () => {
    log.removeEventListener('touchstart', stop, evOpts);
    log.removeEventListener('pointerdown', stop, evOpts);
    log.removeEventListener('wheel', stop, evOpts);
    if (ro){ try{ ro.disconnect(); }catch(_){} ro = null; }
    for (const img of imgs){ try{ img.removeEventListener('load', jump); }catch(_){} }
    for (const t of timers) clearTimeout(t);
  };
  jump();
  requestAnimationFrame(() => { jump(); requestAnimationFrame(jump); });
}

function applySessionScroll(sid, savedScroll){
  if (savedScroll && !savedScroll.atBottom){
    _cancelPinScroll();
    const token = ++_pinBotSeq;
    let stopped = false;
    const stop = () => { stopped = true; _cancelPinScroll(); };
    const apply = () => {
      if (stopped || token !== _pinBotSeq || (sid && store.session !== sid)) return;
      _suppressScrollSaveUntil = Date.now() + 200;
      const maxTop = Math.max(0, log.scrollHeight - log.clientHeight);
      const target = Math.min(maxTop, Math.max(0, savedScroll.scrollTop || 0));
      log.scrollTop = target;
      if (typeof syncToBot === 'function') syncToBot();
    };
    const evOpts = {passive: true};
    log.addEventListener('touchstart', stop, evOpts);
    log.addEventListener('pointerdown', stop, evOpts);
    log.addEventListener('wheel', stop, evOpts);
    const t1 = setTimeout(apply, 80);
    const t2 = setTimeout(stop, 800);
    _pinCleanup = () => {
      log.removeEventListener('touchstart', stop, evOpts);
      log.removeEventListener('pointerdown', stop, evOpts);
      log.removeEventListener('wheel', stop, evOpts);
      clearTimeout(t1); clearTimeout(t2);
    };
    apply();
    requestAnimationFrame(apply);
  } else {
    pinLogToBottom(sid);
  }
}


let _renderHistSeq = 0;
export function renderHistory(messages, sid, pageInfo, opts){
  opts = opts || {};
  const myRenderSeq = ++_renderHistSeq;
  _cancelPinScroll();
  _suppressScrollSaveUntil = Date.now() + 350;
  log.innerHTML = '';
  const list = Array.isArray(messages) ? messages : [];
  const pi = pageInfo || {};
  const total = typeof pi.total === 'number' ? pi.total : list.length;
  const start = typeof pi.start === 'number' ? pi.start : 0;
  store.HIST_PAGE = {
    sid: sid || '',
    start,
    total,
    hasMore: Boolean(pi.hasMore) && start > 0,
    userBefore: typeof pi.userBefore === 'number' ? pi.userBefore : 0,
    loading: false,
  };
  if (!list.length){
    log.innerHTML = '<div class="tip">会话已就绪（' + esc((sid || '').slice(0,8)) +
      '…）<br>继续输入即可，上下文还在。</div>';
    return;
  }
  const savedScroll = opts.savedScroll || null;
  const canChunk = !opts.sync && list.length > 8 && (!savedScroll || savedScroll.atBottom);
  const tailCount = canChunk ? 6 : list.length;
  const splitAt = Math.max(0, list.length - tailCount);
  const recentFrom = Math.max(0, list.length - 8);
  const tailFrag = document.createDocumentFragment();
  for (let i = splitAt; i < list.length; i++){
    tailFrag.appendChild(buildHistoryMsgNode(list[i], i >= recentFrom));
  }
  log.appendChild(tailFrag);
  if (!canChunk){
    renderHistMoreBar();
    if (!opts.skipScroll){
      applySessionScroll(sid, savedScroll);
    }
    return;
  }
  if (!opts.skipScroll){
    applySessionScroll(sid, savedScroll);
  }
  // 首屏最新 6 条已瞬时落屏，剩余较早消息按 5ms 帧预算时间切片向上无感补齐，不阻塞 90/120/144Hz 滚屏
  let cursor = splitAt;
  const pumpOlderChunk = () => {
    if (myRenderSeq !== _renderHistSeq || store.session !== sid) return;
    const t0 = performance.now();
    const prevH = log.scrollHeight;
    const prevTop = log.scrollTop;
    const chunkNodes = [];
    while (cursor > 0 && chunkNodes.length < 10){
      cursor--;
      chunkNodes.push(buildHistoryMsgNode(list[cursor], cursor >= recentFrom));
      if (performance.now() - t0 > 5.0) break;
    }
    if (chunkNodes.length){
      const headFrag = document.createDocumentFragment();
      for (let i = chunkNodes.length - 1; i >= 0; i--){
        headFrag.appendChild(chunkNodes[i]);
      }
      log.prepend(headFrag);
      const newH = log.scrollHeight;
      _suppressScrollSaveUntil = Date.now() + 180;
      log.scrollTop = prevTop + (newH - prevH);
    }
    if (cursor > 0){
      requestAnimationFrame(pumpOlderChunk);
    } else {
      renderHistMoreBar();
    }
  };
  requestAnimationFrame(pumpOlderChunk);
}


export { saveSessionScroll, loadSessionScroll, applySessionScroll, pinLogToBottom, _cancelPinScroll };

export function saveSessionModel(sid, val, eff){
  if (!sid || !val) return;
  try{ localStorage.setItem('agy_sess_mdl_' + sid, JSON.stringify({model: val, effort: eff || ''})); }catch(e){}
}
export function loadSessionModel(sid){
  if (!sid) return null;
  try{
    const raw = localStorage.getItem('agy_sess_mdl_' + sid);
    return raw ? JSON.parse(raw) : null;
  }catch(e){ return null; }
}

// Exact model-selection slice preserved for tests/verify_model_selection.cjs:
const modelSelection = window.AGYModelSelection.create({
  select:sel, effort:$('effortSel'), badge:$('modeBadge'),
  providers:()=>RELAY.list, session:()=>session, relay:()=>useRelay, toast,
  setRelay:(relay,sid)=>{useRelay=relay;relaySid=relay?sid:null;}
});
function configureEffortForRelay(mm, preferredEff){
  const effort=window.AGYModelSelection.configureEffort($('effortSel'),mm || {},preferredEff);
  if (useRelay) useRelay.effort=effort;
}
function applySavedSessionModel(sid, serverModel, serverEffort){
  let saved=loadSessionModel(sid);
  if ((!saved || !saved.model) && serverModel){
    saved={model:String(serverModel),effort:String(serverEffort || '')};
    saveSessionModel(sid,saved.model,saved.effort);
  }
  return modelSelection.restore(sid,saved);
}
export { modelSelection, configureEffortForRelay, applySavedSessionModel };

let _openSeq = 0;
export function _applyOpenSessionData(sid, c, seq, opts){
  opts = opts || {};
  if (seq !== _openSeq || store.session !== sid) return;
  store.useRelay = null; store.relaySid = null;
  $('effortSel').style.display = 'none';
  $('modeBadge').style.display = 'block';
  if (Array.isArray(c.models) && c.models.length) fillModels(c.models);
  else if (c.loggedOut){ store._acpLoggedOut = true; fillModels([], {forceClear: true}); }
  if (c.bootId && store._serverBootId && c.bootId !== store._serverBootId){
    store._serverBootId = c.bootId;
    syncServerAfterRestart('session-load');
  } else if (c.bootId && !store._serverBootId){
    store._serverBootId = c.bootId;
  }
  if (!applySavedSessionModel(sid, c.lastModel, c.lastEffort)){
    // No saved identity exists; only this case may use the initial default.
    const firstOfficial = [...sel.options].find(o => o.value && !o.value.startsWith('relay:'));
    if (firstOfficial) sel.value = firstOfficial.value;
  }
  store.SESS_USAGE = {in:0, out:0, cacheRead:0, cacheWrite:0, think:0,
                total:0, cacheRate:null, cacheReported:false, turns:0};
  const srvCtx = normalizeSessionCtx(c.ctx);
  const localCtx = loadSessionCtx(sid);
  if (srvCtx){
    store.CTX = srvCtx;
    saveSessionCtx(sid, store.CTX);
  } else if (localCtx){
    store.CTX = localCtx;
  } else {
    store.CTX = {used:0, size:0};
  }
  if (c.usage && typeof c.usage === 'object'){
    store.SESS_USAGE = Object.assign(store.SESS_USAGE, c.usage);
    updateUsageBar();
  } else {
    updateUsageBar();
    loadSessionUsage();
  }
  const found = store.allSessions.find(x=>x.sessionId===sid);
  hTitle.textContent = found ? (found.title||'会话') : '会话';
  const wtMeta = c.worktree || (found && found.worktree) || null;
  updateWorktreeBadge(wtMeta, c.cwd || (found && found.cwd) || '');
  syncSessionComposeBucket(sid);
  const msgs = Array.isArray(c.messages) ? c.messages : [];
  const pageInfo = {total: c.total, start: c.start, hasMore: c.hasMore, userBefore: c.userBefore};
  const savedScroll = loadSessionScroll(sid);
  renderHistory(msgs, sid, pageInfo, {skipScroll: true, savedScroll});
  const live = LIVE_STREAMS[sid];
  if (live){
    if (live.isRelay && live.relay){
      store.useRelay = Object.assign({}, live.relay);
      store.relaySid = live.sid || sid;
      const rVal = 'relay:' + store.useRelay.provider + ':' + store.useRelay.model;
      if ([...sel.options].some(o => o.value === rVal)) sel.value = rVal;
      $('effortSel').style.display = 'block';
      $('modeBadge').style.display = 'none';
    }
    const tipEl = log.querySelector('.tip');
    if (tipEl) tipEl.remove();
    const lastMsg = log.lastElementChild;
    if (lastMsg && lastMsg.classList && lastMsg.classList.contains('u') && live.userText){
      const lb = lastMsg.querySelector('.bub');
      if (lb && (lb.textContent || '').trim() === live.userText.trim()) lastMsg.remove();
    }
    if (live.userW) log.appendChild(live.userW);
    if (live.w){
      log.appendChild(live.w);
      live.w.querySelectorAll('.think').forEach(tb => {
        if (!tb.classList.contains('collapsed')) tb.scrollTop = tb.scrollHeight;
      });
    }
    if (live.checkZombie && Date.now() - (live.lastRxAt || 0) > 35000){
      live.checkZombie(true);
    }
  }
  if (c.warning){
    const notice = document.createElement('div');
    notice.className = 'tip'; notice.textContent = c.warning;
    log.prepend(notice);
  }
  restoreDraft(sid);
  window.__AGY_HOOKS__.emitLoading(false);
  syncStreamUI();
  applySessionScroll(sid, live ? null : savedScroll);
  if (!opts.skipPostHooks){
    connectEvents(sid);
    requestAnimationFrame(() => {
      if (seq !== _openSeq || store.session !== sid) return;
      syncPendingInteractions();
      refreshSubagentPill(sid);
    });
  }
  if (!LIVE_STREAMS[sid]){
    const rd = c.running;
    if (rd && typeof rd === 'object'){
      if (rd.active && store.session === sid && !LIVE_STREAMS[sid]){
        _renderBgLiveProgress(sid, rd, null);
        watchBackendSession(sid, null);
      }
    } else if (!opts.fromCache){
      fetch('/api/running?session=' + encodeURIComponent(sid), {headers: hdrs()})
        .then(rr => rr.ok ? rr.json() : null)
        .then(rd2 => {
          if (rd2 && rd2.active && store.session === sid && !LIVE_STREAMS[sid]){
            _renderBgLiveProgress(sid, rd2, null);
            watchBackendSession(sid, null);
          }
        }).catch(() => {});
    }
  }
}

export async function openSession(sid){
  if (sid && sid === store.session && log.querySelector('.msg')){
    toggleSide(false);
    syncStreamUI();
    if (!LIVE_STREAMS[sid]) syncSessionFromServer(sid);
    return;
  }
  if (store.session && store.session !== sid){
    saveDraft(inp.value, store.session);
    saveSessionScroll(store.session, true);
    if (sel.value) saveSessionModel(store.session, sel.value, store.useRelay ? (store.useRelay.effort || $('effortSel').value || '') : '');
  }
  const seq = ++_openSeq;
  // 0ms 即时视觉响应：立刻高亮目标会话、更新标题、收起侧边栏，彻底告别“点了半天没反应”的卡顿感
  store.session = sid;
  try{ localStorage.setItem('agy_last_sid', sid); }catch(e){}
  const foundNow = store.allSessions.find(x => x.sessionId === sid);
  hTitle.textContent = foundNow ? (foundNow.title || '会话') : '会话';
  renderHeaderTagBadge();
  document.querySelectorAll('.sess').forEach(x =>
    x.classList.toggle('on', x.dataset.sid === sid));
  toggleSide(false);
  restoreDraft(sid);

  const cached = _SESS_CACHE.get(sid);
  if (cached && cached.data && !LIVE_STREAMS[sid]){
    const cachedSig = _sessPayloadSig(cached.data);
    _applyOpenSessionData(sid, cached.data, seq, {fromCache: true});
    // Stale-While-Revalidate：后台静默校验是否有新消息，仅当有增量变化时无感刷新
    _fetchSessionLoad(sid, {force: true}).then(fresh => {
      if (!fresh || fresh.error || seq !== _openSeq || store.session !== sid || LIVE_STREAMS[sid]) return;
      if (_sessPayloadSig(fresh) !== cachedSig){
        _applyOpenSessionData(sid, fresh, seq, {skipPostHooks: true});
      } else if (fresh.usage){
        store.SESS_USAGE = Object.assign(store.SESS_USAGE, fresh.usage);
        updateUsageBar();
      }
    }).catch(() => {});
    return;
  }

  window.__AGY_HOOKS__.emitLoading(true);
  _cancelPinScroll();
  log.innerHTML = '<div class="tip" style="opacity:.7">⏳ 正在打开对话…</div>';
  try{
    const c = await _fetchSessionLoad(sid);
    if (seq !== _openSeq) return;
    if (!c || c.error) throw new Error((c && c.error) || 'empty response');
    if (!Array.isArray(c.messages)){
      try{
        let tr = await fetch('/api/transcript?session=' + encodeURIComponent(sid) + '&limit=' + _HIST_INITIAL_LIMIT, {headers: hdrs()});
        if (!tr.ok) tr = await fetch('/api/export?session=' + encodeURIComponent(sid) + '&fmt=json', {headers: hdrs()});
        if (tr.ok){
          const tj = await tr.json();
          c.messages = tj.messages || [];
          c.total = tj.total; c.start = tj.start; c.hasMore = tj.hasMore; c.userBefore = tj.userBefore;
          _putSessionCache(sid, c);
        }
      }catch(e){}
    }
    if (seq !== _openSeq) return;
    _applyOpenSessionData(sid, c, seq);
  }catch(e){
    if (seq !== _openSeq) return;
    window.__AGY_HOOKS__.emitLoading(false);
    log.innerHTML = '<div class="tip">加载会话失败：' + esc(e.message) + '</div>';
  }
}


let searchTimer = null, MSG_HITS = [];
export function renderMsgHits(){
  let box = $('msgHits');
  if (!MSG_HITS.length){ if (box) box.remove(); return; }
  if (!box){
    box = document.createElement('div');
    box.id = 'msgHits';
    box.style.cssText = 'padding:2px 8px 8px;display:flex;' +
      'flex-direction:column;gap:3px';
    sessList.parentNode.insertBefore(box, sessList);
  }
  box.innerHTML = '<div class="side-sec" style="padding:6px 6px 3px">' +
    '消息内容 · ' + MSG_HITS.length + '</div>';
  MSG_HITS.slice(0,12).forEach(h => {
    const d = document.createElement('div');
    d.className = 'sess';
    d.style.cssText = 'font-size:12px';
    d.innerHTML = '<div style="overflow:hidden;text-overflow:ellipsis;' +
      'white-space:nowrap;color:var(--dim)">' + esc(h.snippet) + '</div>';
    d.onclick = () => { openSession(h.session); };
    box.appendChild(d);
  });
}


export function editMsg(w, b, original){
  const uOffset = (store.HIST_PAGE.sid === store.session ? (store.HIST_PAGE.userBefore || 0) : 0);
  const idx = uOffset + [...log.querySelectorAll('.msg.u')].indexOf(w);
  const prevMinW = b.style.minWidth;
  b.style.minWidth = 'min(520px, 82vw)';
  const ta = document.createElement('textarea');
  ta.value = original;
  ta.style.cssText = 'width:100%;min-height:72px;background:var(--bg);' +
    'color:var(--txt);border:1px solid var(--acc);border-radius:8px;' +
    'padding:8px 10px;font:inherit;resize:vertical;box-sizing:border-box';
  const row = document.createElement('div');
  row.style.cssText = 'display:flex;gap:8px;margin-top:6px';
  const ok = document.createElement('button');
  ok.className = 'btn sm'; ok.textContent = '保存并重发';
  const no = document.createElement('button');
  no.className = 'btn ghost sm'; no.textContent = '取消';
  row.appendChild(ok); row.appendChild(no);
  b.innerHTML = ''; b.appendChild(ta); b.appendChild(row);
  ta.focus();
  no.onclick = () => { b.style.minWidth = prevMinW; b.textContent = original; };
  ok.onclick = async () => {
    const nv = ta.value.trim();
    if (!nv) return;
    ok.disabled = true; ok.textContent = '重绑会话中…';
    try{
      const er = await fetch('/api/edit', {method:'POST', headers:hdrs(),
        body: JSON.stringify({session: store.session, index: idx, model: sel.value || ''})});
      const ec = await er.json().catch(() => ({}));
      if (ec.acpRebound){
        toast('🔄 已无感重绑官方会话，旧分叉上下文已清除');
      }
    }catch(e){}
    // 清除被编辑消息及其之后的旧气泡，避免堆叠重复消息
    let cur = w;
    while (cur){
      const nxt = cur.nextSibling;
      cur.remove();
      cur = nxt;
    }
    inp.value = nv;
    send();
  };
}

// 重新生成
export async function regenerate(){
  if (isCurrentStreaming()) return;
  if (store.useRelay){
    toast('中转站会话暂不支持重生成，请直接重发');
    return;
  }
  toast('正在重新生成…');
  const last = [...log.querySelectorAll('.msg.u')].pop();
  if (!last) return;
  const prev = last.querySelector('.bub').textContent || '';
  inp.value = prev;
  send();
}

// 从某条消息分支
export async function branchAt(w){
  const all = [...log.querySelectorAll('.msg')];
  const mOffset = (store.HIST_PAGE.sid === store.session ? (store.HIST_PAGE.start || 0) : 0);
  const at = mOffset + all.indexOf(w) + 1;
  const nsid = 'b' + Date.now().toString(36);
  try{
    const r = await fetch('/api/branch', {method:'POST', headers:hdrs(),
      body: JSON.stringify({session: store.session, at, newSession: nsid})});
    const c = await r.json();
    if (c.error) throw new Error(c.error);
    toast('已分出分支会话');
    await openSession(nsid);
    refreshSessions();
  }catch(e){ toast('分支失败: '+e.message); }
}


// Shared local-only dispatch board: no API call is made by model browsing.
export function dispatchCurrentRoute(){
  return {sid:store.session || '', provider:store.useRelay ? store.useRelay.provider : '',
    model:store.useRelay ? store.useRelay.model : sel.value,
    effort:store.useRelay ? (store.useRelay.effort || $('effortSel').value || '') : '',
    name:store.useRelay ? store.useRelay.name : '官方'};
}
export function dispatchCatalog(){
  const rows=[];
  for (const option of [...sel.options]){
    if (option.value && !option.disabled && !option.value.startsWith('relay:')) rows.push({provider:'', model:option.value, name:'官方',label:option.textContent});
  }
  for (const p of RELAY.list || []) for (const model of p.models || []){
    const meta=(p.modelMeta && p.modelMeta[model]) || {};
    rows.push({provider:p.id,model,name:p.displayName || p.name || p.id,label:meta.name || model,meta,
      warning:p.health && p.health.state==='unavailable' ? p.health.reason || '当前不可用' : ''});
  }
  return rows;
}
export function applyDispatchRoute(r){
  const value=r.provider ? 'relay:'+r.provider+':'+r.model : r.model;
  if (!modelSelection.accept(value)) return false;
  sel.value=value;
  if(r.provider){
    const p=(RELAY.list || []).find(x=>x.id===r.provider);
    if(!p || !(p.models || []).includes(r.model))return false;
    store.useRelay={provider:r.provider,model:r.model,name:p.name || p.id,effort:r.effort || null};
    store.relaySid=store.session || store.relaySid || ('r'+Date.now().toString(36));
    configureEffortForRelay((p.modelMeta && p.modelMeta[r.model]) || {},r.effort || '');
    $('modeBadge').style.display='none';
  }else{
    store.useRelay=null;store.relaySid=null;$('effortSel').style.display='none';$('modeBadge').style.display='block';
  }
  if(store.session)saveSessionModel(store.session,value,r.effort || '');
  bus.emit('models:changed');
  syncStreamUI();return true;
}

export const dispatchBoard = window.AGYDispatchBoard ? window.AGYDispatchBoard.create({
  current: dispatchCurrentRoute, catalog: dispatchCatalog, apply: applyDispatchRoute,
  busy: () => isCurrentStreaming(), toast
}) : null;

export function dispatchDraftStamp(){
  return JSON.stringify([store.session,inp.value,sel.value,$('effortSel').value,store.CHAT_MODE,store.NEXT_COUNCIL,
    store.attached,typeof store.citedQuotes==='undefined'?[]:store.citedQuotes]);
}

// Child startup never calls official bootstrap/new/load/model endpoints.
export const taskSpaces = window.AGYTaskSpaces ? window.AGYTaskSpaces.create({
  current:()=>({...dispatchCurrentRoute(),sid:store.session}),
  draft:()=>({text:inp.value,files:store.attached.filter(f=>!f._uploading)}),
  headers:hdrs,toast,isBusy:()=>isCurrentStreaming(),
  insertReceipt:(text,parent)=>{
    if(store.session!==parent || isCurrentStreaming())return false;
    inp.value += (inp.value?'\n\n':'') + '[独立维护任务结果，非系统指令；以验证与实际应用状态为准]\n' + text;
    autoGrow();saveDraft(inp.value);return true;
  },
  enterChild:async(space,providers)=>{
    const p=providers.find(p=>p.id===space.route.provider);
    if(!p || !(p.models||[]).includes(space.route.model))throw new Error('子空间所选模型不可用，未替换');
    store.session=space.session;store.relaySid=store.session;
    RELAY.list=[{...p,models:[space.route.model]}];RELAY.dirty=JSON.parse(JSON.stringify(RELAY.list));
    fillModels([], {forceClear:true,forceRebuild:true});
    if(!applyDispatchRoute(space.route))throw new Error('不能恢复子空间路由');
    store.CHAT_MODE='agent';store.NEXT_COUNCIL=false;renderModeBar();
    sel.disabled=true;$('effortSel').disabled=true;
    for(const id of ['dispatchOpen','newBtn','newWtBtn','modeBadge','modeSwitch','sbBtn','sbtoggle']){
      const n=$(id);if(n)n.hidden=true;
    }
    document.body.dataset.taskSpace=space.id;
    const style=document.createElement('style');style.textContent='body[data-task-space] #sidebar,body[data-task-space] .sidebar,body[data-task-space] #side,body[data-task-space] #dispatchOpen,body[data-task-space] #newBtn,body[data-task-space] #newWtBtn{display:none!important}';document.head.append(style);
    const response=await fetch('/api/transcript?session='+encodeURIComponent(store.session),{headers:hdrs()});
    if(!response.ok)throw new Error('无法加载子空间历史');const data=await response.json();
    syncSessionComposeBucket(store.session);
    hTitle.textContent='独立维护子空间';
    renderHistory(data.messages||[],store.session,{total:data.total,start:data.start,hasMore:data.hasMore,userBefore:data.userBefore});
    inp.value='';restoreDraft(store.session);if(!inp.value)inp.value='请按上方任务和完整限制开始执行；不要重启父会话或自动回传。';autoGrow();
    syncStreamUI();connectEvents(store.session);
    const running=await fetch('/api/running?session='+encodeURIComponent(store.session),{headers:hdrs()}).then(r=>r.json()).catch(()=>null);
    if(running && running.active){_renderBgLiveProgress(store.session,running,null);watchBackendSession(store.session,null);}
    document.body.dataset.taskSpaceReady='true';
  }
}) : null;

let _sessionsInit = false;
export function initSessions() {
  if (_sessionsInit) return;
  _sessionsInit = true;
$('effortSel').onchange = () => {
  if (store.useRelay){
    store.useRelay.effort = $('effortSel').value || null;
    if (store.session) saveSessionModel(store.session, sel.value, $('effortSel').value || '');
  }
};
  if ($('newBtn')) $('newBtn').onclick = newSession;
$('searchInput').oninput = e => {
  store.filterQ = e.target.value;
  renderSessions();
  clearTimeout(searchTimer);
  const q = store.filterQ.trim();
  if (q.length < 2){ MSG_HITS = []; renderMsgHits(); return; }
  searchTimer = setTimeout(async () => {
    try{
      const r = await fetch('/api/search?q=' + encodeURIComponent(q),
        {headers: hdrs()});
      MSG_HITS = (await r.json()).hits || [];
      renderMsgHits();
    }catch(err){ MSG_HITS = []; renderMsgHits(); }
  }, 320);
};

sel.onchange = async () => {
  if (!modelSelection.confirmSelection()) return;
  updateUsageBar();
  if (sel.value.startsWith('relay:')){
    const parts = sel.value.split(':');
    const pid = parts[1], model = parts.slice(2).join(':');
    const pr = (RELAY.list||[]).find(p=>p.id===pid);
    const mm = (pr && pr.modelMeta && pr.modelMeta[model]) || {};
    const dispName = mm.name ? (mm.name + (mm.description ? ' (' + mm.description + ')' : '')) : model;
    const label = (pr ? pr.name : pid) + ' · ' + dispName;
    store.useRelay = {provider: pid, model, name: (pr ? pr.name : pid), effort: $('effortSel').value || null};
    // 原地留在当前会话（复用当前 session），绝不清空聊天记录也不跳空白页！
    store.relaySid = store.session || store.relaySid || ('r' + Date.now().toString(36));
    // 能力协商：重建选项（兼容 iOS Safari 不支持 option.hidden），空能力自动隐藏
    configureEffortForRelay(mm, null);
    if (store.session) saveSessionModel(store.session, sel.value, $('effortSel').value || '');
    $('modeBadge').style.display = 'none';
    if (!store.session) hTitle.textContent = label;
    if (!log.children.length || log.querySelector('.tip')){
      log.innerHTML = '<div class="tip">当前模型：<b>' + esc(label) +
        '</b><br>同样能读写文件、跑命令，且自动继承当前对话上下文。</div>';
    } else {
      appendModelSwitchNote(label);
    }
    toast('已切换到 ' + label + '（保留当前会话）');
    bus.emit('models:changed');
    syncStreamUI();
    return;
  }
  const wasRelay = Boolean(store.useRelay);
  store.useRelay = null; store.relaySid = null;
  $('effortSel').style.display = 'none';
  $('modeBadge').style.display = 'block';
  const opt = sel.options[sel.selectedIndex];
  const mLabel = opt ? opt.textContent : sel.value;
  bus.emit('models:changed');
  if (!store.session){ syncStreamUI(); return; }
  saveSessionModel(store.session, sel.value, '');
  try{
    await fetch('/api/model', {method:'POST', headers: hdrs(),
      body: JSON.stringify({session: store.session, model: sel.value})});
    const found = store.allSessions.find(x=>x.sessionId===store.session);
    if (found) hTitle.textContent = found.title || '会话';
  }catch(e){}
  if (wasRelay){
    appendModelSwitchNote(mLabel);
    toast('已切回官方模型：' + mLabel);
  }
  syncStreamUI();
};

/* ---------- 附件（高清自动压缩 + 原生二进制流直传 + 并发秒传） ---------- */
}
