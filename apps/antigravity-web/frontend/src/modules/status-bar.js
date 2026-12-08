/**
 * Top Status Bar, 6-Slot Capsule, Local/Colab GPU Live Timer, Focus/Wide Toggle,
 * Usage/Quota Bar, Execution Mode Picker, Update Banner & TPS Panel (Phase 5a ESM).
 */
import { hdrs, ensureAuthCookie, qs } from '../core/api-auth.js';
import { $, log, inp, sel, toast, esc, fmtN, fmtCompactN, fmtReset, _fmtElapsed, bus } from '../core/dom-events.js';
import { createFloatingPopover } from '../core/floating.js';
import { iconSvg } from '../core/icons.js';
import { CFG, LIVE_STREAMS, store } from '../core/store.js';
import { autoGrow, saveDraft } from './composer.js';
import { fillModels, newSession, syncModelSelect, syncServerAfterRestart } from './sessions.js';
import { patchCfg, renderAcctCard, toggleThemeStudio } from './theme-studio.js';
import { openWorkbench } from './workbench.js';

export function updateWorktreeBadge(wt, cwd){
  store.SESSION_WT = (wt && wt.path) ? wt : null;
  store.SESSION_CWD = cwd || (store.SESSION_WT ? store.SESSION_WT.path : '');
  const badge = $('wtBadge');
  if (badge){
    if (store.SESSION_WT && store.SESSION_WT.branch){
      badge.style.display = 'inline-flex';
      badge.innerHTML = iconSvg('gitBranch', { size: 12 }) + '<span>' + esc(store.SESSION_WT.branch) + '</span>';
      badge.title = '独立 Worktree：' + store.SESSION_WT.path + '（点击打开 Git 变更 / 提交 / 开 PR）';
    } else {
      badge.style.display = 'none';
      badge.textContent = '';
    }
  }
  updateHeaderCwdHint();
}

export function updateHeaderCwdHint(){
  const el = $('hCwdHint');
  if (!el) return;
  const ts = qs.get('taskSpace') || '';
  const dir = store.SESSION_CWD || store.WORKDIR || '';
  if (ts) {
    el.style.display = 'inline-flex';
    el.innerHTML = iconSvg('layers', { size: 11 }) + '<span>子空间 · ' + esc(ts.slice(0, 18)) + '</span>';
    el.title = '当前独立 Task Space：' + ts;
    return;
  }
  if (dir) {
    const clean = dir.replace(/\/+$/, '');
    const base = clean.split('/').pop() || clean;
    el.style.display = 'inline-flex';
    el.innerHTML = iconSvg('folder', { size: 11 }) + '<span>' + esc(base) + '</span>';
    el.title = '当前工作目录：' + dir;
    return;
  }
  el.style.display = 'none';
  el.textContent = '';
}

/* ==========================================================================
   6-Slot Exclusive Color Capsule (No Confirmation Popup on Switch)
   ========================================================================== */

let _slotPopover = null;
let _slotSwitching = false;
let _modelPopover = null;
let _modelFilterQuery = '';

export function syncModelPicker() {
  const btn = $('modelPickerBtn');
  const lbl = $('modelPickerLbl');
  const chev = $('modelPickerChev');
  if (!btn || !lbl || !sel) return;
  const opt = sel.options && sel.selectedIndex >= 0 ? sel.options[sel.selectedIndex] : null;
  const txt = (opt && opt.textContent ? opt.textContent.trim() : '') || (sel.value || '选择模型…');
  lbl.textContent = txt;
  btn.title = (opt && opt.title) ? (txt + '\n' + opt.title) : txt;
  btn.disabled = Boolean(sel.disabled);
  btn.classList.toggle('is-disabled', Boolean(sel.disabled));
  if (chev && !chev.dataset.svgReady) {
    chev.innerHTML = iconSvg('chevronDown', { size: 13 });
    chev.dataset.svgReady = '1';
  }
}

function renderModelPopoverBody(filterStr) {
  const pop = $('modelPop');
  if (!pop || !sel) return;
  const q = String(filterStr !== undefined ? filterStr : _modelFilterQuery || '').trim().toLowerCase();
  const curVal = sel.value || '';

  const groups = [];
  for (const child of Array.from(sel.children || [])) {
    if (child.tagName === 'OPTGROUP') {
      const items = Array.from(child.children || []).filter(o => o.tagName === 'OPTION').map(o => ({
        value: o.value,
        label: (o.textContent || o.value || '').trim(),
        title: o.title || '',
        disabled: Boolean(o.disabled),
      }));
      groups.push({ label: child.label || '模型', items });
    } else if (child.tagName === 'OPTION') {
      if (!groups.length) groups.push({ label: '模型', items: [] });
      groups[groups.length - 1].items.push({
        value: child.value,
        label: (child.textContent || child.value || '').trim(),
        title: child.title || '',
        disabled: Boolean(child.disabled),
      });
    }
  }

  let totalMatched = 0;
  const listHtml = groups.map(g => {
    const filtered = q
      ? g.items.filter(it => (it.label + ' ' + it.value + ' ' + it.title + ' ' + g.label).toLowerCase().includes(q))
      : g.items;
    if (!filtered.length) return '';
    totalMatched += filtered.length;
    return '<div class="model-grp">' +
      '<div class="model-grp-hd"><span>' + esc(g.label) + '</span><span class="model-grp-cnt">' + filtered.length + '</span></div>' +
      '<div class="model-grp-list">' +
        filtered.map(it => {
          const isSel = Boolean(it.value && it.value === curVal);
          const isRelay = it.value.startsWith('relay:');
          let mainTxt = it.label;
          let providerTag = '';
          if (isRelay && it.label.includes(' · ')) {
            const parts = it.label.split(' · ');
            providerTag = parts[0];
            mainTxt = parts.slice(1).join(' · ');
          }
          return '<button type="button" class="model-opt' + (isSel ? ' on' : '') + (it.disabled ? ' disabled' : '') + '"' +
            ' data-mval="' + esc(it.value) + '"' +
            (it.disabled ? ' disabled' : '') +
            ' role="option" aria-selected="' + (isSel ? 'true' : 'false') + '"' +
            (it.title ? (' title="' + esc(it.title) + '"') : '') + '>' +
            '<span class="model-opt-main">' +
              (providerTag ? '<span class="model-opt-prov">' + esc(providerTag) + '</span>' : '') +
              '<span class="model-opt-nm">' + esc(mainTxt) + '</span>' +
            '</span>' +
            (isSel ? iconSvg('check', { size: 14, cls: 'model-chk' }) : '') +
          '</button>';
        }).join('') +
      '</div>' +
    '</div>';
  }).join('');

  let listWrap = pop.querySelector('#modelPopList');
  if (!listWrap) {
    pop.innerHTML =
      '<div class="model-pop-search">' +
        iconSvg('search', { size: 13, cls: 'model-search-ico' }) +
        '<input type="search" id="modelSearchInp" class="model-search-inp" placeholder="搜索模型或供应商…" autocomplete="off" value="' + esc(_modelFilterQuery) + '">' +
      '</div>' +
      '<div class="model-pop-list" id="modelPopList"></div>';
    listWrap = pop.querySelector('#modelPopList');
    const sInp = pop.querySelector('#modelSearchInp');
    if (sInp) {
      sInp.oninput = () => {
        _modelFilterQuery = sInp.value || '';
        renderModelPopoverBody(_modelFilterQuery);
      };
      sInp.onkeydown = (e) => {
        if (e.key === 'Enter') {
          const first = pop.querySelector('.model-opt:not([disabled])');
          if (first) first.click();
        }
      };
    }
  }

  listWrap.innerHTML = totalMatched > 0
    ? listHtml
    : '<div class="fp-empty">未找到匹配的模型</div>';

  listWrap.querySelectorAll('.model-opt:not([disabled])').forEach(btn => {
    btn.onclick = (e) => {
      e.stopPropagation();
      const val = btn.dataset.mval;
      if (!val) return;
      if (sel.value !== val) {
        sel.value = val;
        if (typeof sel.onchange === 'function') sel.onchange();
        else sel.dispatchEvent(new Event('change', { bubbles: true }));
      }
      syncModelPicker();
      if (_modelPopover) _modelPopover.close();
    };
  });
}

function slotIndexFromId(slotId, fallbackIdx) {
  const m = String(slotId || '').match(/(\d+)/);
  const n = m ? parseInt(m[1], 10) : (fallbackIdx + 1);
  if (!Number.isFinite(n) || n < 1) return 1;
  return ((n - 1) % 6) + 1;
}

function slotColorVar(idx) {
  const n = Math.max(1, Math.min(6, Number(idx) || 1));
  return 'var(--slot-' + n + ')';
}

function formatSlotRegionTag(slot) {
  if (!slot) return '直连';
  const cc = String(slot.lockedCountry || '').toUpperCase();
  const reg = String(slot.region || '').toLowerCase();
  if (cc === 'JP' || reg === 'jp') return '锁区 JP';
  if (cc === 'US') return reg === 'direct' ? '直连 US' : '锁区 US';
  if (slot.regionShort) return String(slot.regionShort).replace(/[^\w\u4e00-\u9fa5-]/g, '').slice(0, 8) || '直连';
  return '直连';
}

export function renderSlotCapsule(slotsInfo) {
  const btn = $('slotPillBtn');
  const lbl = $('slotPillLbl');
  const reg = $('slotPillReg');
  const bar = $('slotPillColor');
  const pop = $('slotPop');
  if (!btn || !lbl || !reg) return;

  const info = slotsInfo || (store.ACCT_INFO && store.ACCT_INFO.slotsInfo) || null;
  const slots = (info && Array.isArray(info.slots)) ? info.slots : [];
  const activeIdxRaw = slots.findIndex(s => s && s.active);
  const activeSlot = activeIdxRaw >= 0 ? slots[activeIdxRaw] : (slots[0] || null);
  const idx = activeSlot
    ? slotIndexFromId(activeSlot.id, activeIdxRaw >= 0 ? activeIdxRaw : 0)
    : slotIndexFromId(store.ACCT_INFO && store.ACCT_INFO.slotId, 0);

  btn.dataset.slotIdx = String(idx);
  btn.style.setProperty('--active-slot-color', slotColorVar(idx));
  if (bar) bar.style.background = slotColorVar(idx);

  const shortName = activeSlot
    ? ('S' + idx)
    : (store.ACCT_INFO && store.ACCT_INFO.slotId ? ('S' + idx) : 'S1');
  lbl.textContent = shortName;
  const regTag = activeSlot
    ? formatSlotRegionTag(activeSlot)
    : (store.ACCT_INFO && store.ACCT_INFO.region === 'jp' ? '锁区 JP' : '直连 US');
  reg.textContent = regTag;
  const emailHint = (activeSlot && activeSlot.email) || (store.ACCT_INFO && store.ACCT_INFO.email) || '未登录';
  btn.title = (activeSlot ? activeSlot.name : '当前槽位') + ' · ' + emailHint + '（点击快切槽位，无二次确认弹窗）';

  if (!pop) return;
  if (!slots.length) {
    pop.innerHTML =
      '<div class="fp-hd"><span>官方账号槽位</span><button type="button" class="btn ghost sm" id="slotPopRefresh" style="width:auto">刷新</button></div>' +
      '<div class="fp-empty">暂未加载槽位列表，点击刷新获取</div>';
    const rbtn = $('slotPopRefresh');
    if (rbtn) rbtn.onclick = () => fetchAccountSlotsForBar();
    return;
  }

  pop.innerHTML =
    '<div class="fp-hd"><span>6 槽位快切 · 国家硬锁保护</span>' +
      '<button type="button" class="iconbtn" id="slotPopRefresh" title="刷新槽位" style="width:28px;height:28px">' + iconSvg('refresh', { size: 13 }) + '</button>' +
    '</div>' +
    '<div class="slot-pop-list">' +
      slots.map((s, i) => {
        const sIdx = slotIndexFromId(s.id, i);
        const col = slotColorVar(sIdx);
        const rTag = formatSlotRegionTag(s);
        const hasAlert = !!(s.countryAlert && s.countryAlert.message);
        const sub = s.loggedIn ? (s.email || '已登录') : '未登录';
        return '<button type="button" class="slot-item' + (s.active ? ' on' : '') + (hasAlert ? ' alert' : '') + '" data-slot-id="' + esc(s.id) + '" data-slot-idx="' + sIdx + '" role="menuitem">' +
          '<span class="slot-swatch" style="background:' + col + '">S' + sIdx + '</span>' +
          '<span class="slot-info">' +
            '<span class="slot-nm">' + esc(s.name || s.id) + '</span>' +
            '<span class="slot-sub">' + esc(sub) + '</span>' +
          '</span>' +
          '<span class="slot-lock">' + iconSvg('lock', { size: 10 }) + '<span>' + esc(rTag) + '</span></span>' +
          (s.active ? iconSvg('check', { size: 14, cls: 'slot-chk' }) : '') +
        '</button>';
      }).join('') +
    '</div>' +
    '<div class="fp-foot">点选即切换，不弹确认框；跨国冲突仍由后端硬锁拦截</div>';

  const rbtn = $('slotPopRefresh');
  if (rbtn) rbtn.onclick = (e) => { e.stopPropagation(); fetchAccountSlotsForBar(); };

  pop.querySelectorAll('.slot-item').forEach(item => {
    item.onclick = async (e) => {
      e.stopPropagation();
      const targetId = item.dataset.slotId;
      const cur = slots.find(x => x && x.active);
      if (!targetId || (cur && cur.id === targetId)) {
        if (_slotPopover) _slotPopover.close();
        return;
      }
      await quickSwitchAccountSlot(targetId);
    };
  });
}

export async function quickSwitchAccountSlot(slotId, force = false) {
  if (_slotSwitching || !slotId) return;
  _slotSwitching = true;
  const btn = $('slotPillBtn');
  if (btn) btn.classList.add('busy');
  try {
    let r = await fetch('/api/account/slots/switch', {
      method: 'POST',
      headers: hdrs(),
      body: JSON.stringify({ slotId, force: !!force }),
    });
    let c = await r.json().catch(() => ({}));
    if (!force && ((r.status === 409 && c.code === 'ACTIVE_WORK_GUARD') || r.status === 429)) {
      r = await fetch('/api/account/slots/switch', {
        method: 'POST',
        headers: hdrs(),
        body: JSON.stringify({ slotId, force: true }),
      });
      c = await r.json().catch(() => ({}));
    }
    if (r.status === 409) {
      toast(c.error || '目标槽位存在国家/代理硬锁冲突，已阻止切换');
      if (c.slotsInfo) {
        store.ACCT_INFO.slotsInfo = c.slotsInfo;
        renderSlotCapsule(c.slotsInfo);
      }
      return;
    }
    if (r.status === 429) {
      toast(c.error || ('切号冷却中，请稍候 ' + (c.cooldownLeft || '') + 's'));
      return;
    }
    if (!r.ok || c.error) throw new Error(c.error || ('HTTP ' + r.status));
    store.ACCT_INFO.email = c.email || '';
    store.ACCT_INFO.slotId = c.slotId;
    store.ACCT_INFO.slotName = c.slotName;
    store.ACCT_INFO.region = c.region;
    store.ACCT_INFO.regionLabel = c.regionLabel;
    store.ACCT_INFO.regionShort = c.regionShort;
    store.ACCT_INFO.installationIdShort = c.installationIdShort || '';
    if (c.slotsInfo) store.ACCT_INFO.slotsInfo = c.slotsInfo;
    if (c.tier) store.TIER = c.tier;
    if (Array.isArray(c.models)) fillModels(c.models);
    renderAcctCard();
    renderSlotCapsule(c.slotsInfo);
    try { loadQuota(false); } catch (_) {}
    toast('已切换至 ' + (c.slotName || slotId));
    if (_slotPopover) _slotPopover.close();
  } catch (err) {
    toast('切换槽位失败：' + (err && err.message ? err.message : err));
  } finally {
    _slotSwitching = false;
    if (btn) btn.classList.remove('busy');
  }
}

export async function fetchAccountSlotsForBar() {
  try {
    const r = await fetch('/api/account/slots', { headers: hdrs(), cache: 'no-store' });
    if (!r.ok) return null;
    const info = await r.json();
    if (info && Array.isArray(info.slots)) {
      store.ACCT_INFO.slotsInfo = info;
      const cur = info.slots.find(x => x && x.active);
      if (cur) {
        store.ACCT_INFO.slotId = cur.id;
        store.ACCT_INFO.slotName = cur.name;
        store.ACCT_INFO.region = cur.region;
        store.ACCT_INFO.regionLabel = cur.regionLabel;
        store.ACCT_INFO.regionShort = cur.regionShort;
      }
      renderSlotCapsule(info);
    }
    return info;
  } catch (_) {
    return null;
  }
}

/* ==========================================================================
   Local Agent / Subagent / Colab GPU Live Timing Micro-Dot
   ========================================================================== */

let _rtPopover = null;
let _localRunStartMs = 0;

function computeRuntimeSummary() {
  const localStreams = Object.keys(LIVE_STREAMS || {}).length;
  const subTxt = ($('subPillTxt') && $('subPillTxt').textContent) || '';
  const subVisible = $('subPillWrap') && $('subPillWrap').style.display !== 'none';
  const subRunning = subVisible && /运行|思考|执行/.test(subTxt);
  const colab = store.COLAB_STATUS || null;
  const colabSessions = (colab && Array.isArray(colab.sessions)) ? colab.sessions : [];
  const colabActive = colabSessions.filter(s => s && s.running);
  const colabActiveCount = colab ? (Number(colab.activeCount) || colabActive.length) : 0;

  const isRunning = localStreams > 0 || subRunning || colabActiveCount > 0;
  if (localStreams > 0 || subRunning) {
    if (!_localRunStartMs) _localRunStartMs = Date.now();
  } else {
    _localRunStartMs = 0;
  }

  let earliestSec = 0;
  const nowSec = Date.now() / 1000;
  if (colabActive.length) {
    const starts = colabActive
      .map(s => Number(s.first_seen_at))
      .filter(n => Number.isFinite(n) && n > 0);
    if (starts.length) {
      earliestSec = Math.max(earliestSec, Math.floor(nowSec - Math.min(...starts)));
    }
  }
  if (_localRunStartMs) {
    earliestSec = Math.max(earliestSec, Math.floor((Date.now() - _localRunStartMs) / 1000));
  }

  return {
    localStreams,
    subRunning,
    colab,
    colabSessions,
    colabActive,
    colabActiveCount,
    isRunning,
    elapsedSec: earliestSec,
  };
}

export function renderRuntimePill() {
  const btn = $('rtPillBtn');
  const txt = $('rtPillTxt');
  const timer = $('rtPillTimer');
  if (!btn || !txt || !timer) return;

  const st = computeRuntimeSummary();
  btn.classList.toggle('running', st.isRunning);

  if (st.colabActiveCount > 0 && st.localStreams > 0) {
    txt.textContent = 'Agent+GPU';
  } else if (st.colabActiveCount > 0) {
    const accel = (st.colabActive[0] && st.colabActive[0].accelerator) || 'GPU';
    txt.textContent = 'Colab ' + accel;
  } else if (st.localStreams > 0) {
    txt.textContent = st.localStreams > 1 ? ('Agent ×' + st.localStreams) : 'Agent 运行';
  } else if (st.subRunning) {
    txt.textContent = '子智能体';
  } else {
    txt.textContent = '就绪';
  }

  if (st.isRunning) {
    timer.style.display = 'inline';
    timer.textContent = _fmtElapsed(st.elapsedSec);
  } else {
    timer.style.display = 'none';
    timer.textContent = '';
  }

  if (_rtPopover && _rtPopover.isOpen()) {
    renderRuntimePopoverBody(st);
  }
}

function renderRuntimePopoverBody(st) {
  const pop = $('rtPop');
  if (!pop) return;
  const summary = st || computeRuntimeSummary();
  const colab = summary.colab;
  const cal = (colab && colab.cloudCalibration) || {};
  const sessions = summary.colabSessions || [];

  pop.innerHTML =
    '<div class="fp-hd">' +
      '<span>本机 Agent &amp; Colab GPU 状态</span>' +
      '<button type="button" class="iconbtn" id="rtPopRefresh" title="刷新运行态" style="width:28px;height:28px">' + iconSvg('refresh', { size: 13 }) + '</button>' +
    '</div>' +
    '<div class="rt-sec">' +
      '<div class="rt-row"><span>本机对话流</span><b class="tsd-mono">' +
        (summary.localStreams > 0 ? ('运行中 (' + summary.localStreams + ') · ' + _fmtElapsed(summary.elapsedSec)) : '空闲') +
      '</b></div>' +
      '<div class="rt-row"><span>Colab 本地记录</span><b class="tsd-mono">' +
        (colab ? (summary.colabActiveCount + ' 活跃 / ' + (colab.localRecordedCount || 0) + ' 记录') : '未检测') +
      '</b></div>' +
    '</div>' +
    (sessions.length
      ? '<div class="rt-colab-list">' + sessions.map(s => {
          const runSec = s.running && s.first_seen_at
            ? _fmtElapsed(Math.max(0, Math.floor(Date.now() / 1000 - Number(s.first_seen_at))))
            : '';
          const hw = [s.accelerator, s.variant, s.machine_shape].filter(Boolean).join(' · ') || 'CPU/GPU';
          return '<div class="rt-colab-item' + (s.running ? ' on' : '') + '">' +
            '<div class="rt-ci-top">' +
              '<span class="rt-ci-dot"></span>' +
              '<span class="rt-ci-nm">' + esc(s.name || 'colab') + '</span>' +
              '<span class="rt-ci-acct">' + esc(s.account || 'default') + '</span>' +
              (runSec ? '<span class="rt-ci-time tsd-mono">' + esc(runSec) + '</span>' : '') +
            '</div>' +
            '<div class="rt-ci-sub">' + esc(hw) + (s.last_execution ? (' · 最近执行 ' + esc(String(s.last_execution))) : '') + '</div>' +
          '</div>';
        }).join('') + '</div>'
      : '<div class="fp-empty">当前无本机记录的 Colab 会话</div>') +
    '<div class="fp-foot">' + esc(cal.note || '仅读取本机 sessions.json 脱敏字段，未向云端实时校准，不展示任何凭据或端点。') + '</div>';

  const rbtn = $('rtPopRefresh');
  if (rbtn) rbtn.onclick = (e) => { e.stopPropagation(); refreshRuntimeStatus(); };
}

export async function refreshRuntimeStatus() {
  try {
    const r = await fetch('/api/runtime', { headers: hdrs(), cache: 'no-store' });
    if (!r.ok) return null;
    const data = await r.json();
    if (data && data.runtime && typeof data.runtime === 'object') {
      store.RT = data.runtime;
    }
    if (data && typeof data.workdir === 'string') {
      store.WORKDIR = data.workdir;
      updateHeaderCwdHint();
    }
    if (data && data.colab && typeof data.colab === 'object') {
      store.COLAB_STATUS = data.colab;
    }
    renderRuntimePill();
    return data;
  } catch (_) {
    return null;
  }
}

/* ==========================================================================
   Focused Reading (720px) <-> Wide Dev Mode Toggle
   ========================================================================== */

export function renderWideToggle() {
  const btn = $('wideToggleBtn');
  if (!btn) return;
  const isWide = Boolean(CFG.wideMode || CFG.readMode === 'wide');
  btn.classList.toggle('active', isWide);
  btn.setAttribute('aria-pressed', isWide ? 'true' : 'false');
  btn.innerHTML = iconSvg(isWide ? 'minimize' : 'maximize', { size: 15 });
  btn.title = isWide ? '当前：开发宽屏模式（点击切回聚焦阅读 720px）' : '当前：聚焦阅读模式 720px（点击切换开发宽屏）';
}

export async function toggleWideMode() {
  const nextWide = !Boolean(CFG.wideMode || CFG.readMode === 'wide');
  const nextReadMode = nextWide ? 'wide' : 'focus';
  await patchCfg({ wideMode: nextWide, readMode: nextReadMode });
  renderWideToggle();
  toast(nextWide ? '已切换至开发宽屏模式' : '已切换至聚焦阅读模式 (' + (CFG.readWidth || 720) + 'px)');
}

export function renderCacheHint(){
  const box=$('cacheHint'), text=$('cacheHintText');
  if(!box||!text)return;
  const ignored=(()=>{try{return localStorage.getItem('agy_cache_hint_ignore_'+(store.session||''))==='1';}catch(_){return false;}})();
  if(store.useRelay||!store.session||ignored||!store.CACHE_HINT||store.CACHE_HINT.session!==store.session||!store.CACHE_HINT.eligible){box.style.display='none';return;}
  const reasons=[];
  if(store.CACHE_HINT.idleSeconds>=3600)reasons.push('已闲置 '+Math.floor(store.CACHE_HINT.idleSeconds/3600)+' 小时');
  if(store.CACHE_HINT.prefixChanged)reasons.push('规则或技能前缀已变化');
  text.textContent='本官方会话上次上下文约 '+fmtN(store.CACHE_HINT.contextTokens)+' tokens；'+reasons.join('，')+'。可继续当前会话。';
  box.style.display='flex';
}

export function saveSessionCtx(sid, ctx){
  if (!sid || !ctx) return;
  const clean = normalizeSessionCtx(ctx);
  if (!clean) return;
  try{ localStorage.setItem('agy_sess_ctx_' + sid, JSON.stringify(clean)); }catch(e){}
}
export function normalizeSessionCtx(obj){
  if (!obj) return null;
  if (obj.source === 'unreported') return {used:0, size:0, source:'unreported', model:obj.model || ''};
  if (!Number.isFinite(Number(obj.used)) || !(Number(obj.used) > 0)) return null;
  const used = Number(obj.used), size = Math.max(0, Number(obj.size) || 0);
  if (!obj.source && size > 0 && used > size) return null;
  return {used, size, source: obj.source || '', model: obj.model || ''};
}
export function loadSessionCtx(sid){
  if (!sid) return null;
  try{
    const raw = localStorage.getItem('agy_sess_ctx_' + sid);
    if (!raw) return null;
    return normalizeSessionCtx(JSON.parse(raw));
  }catch(e){ return null; }
}


export function rateClass(r){
  if (r >= 60) return 'hi';
  if (r >= 20) return 'mid';
  return 'lo';
}
export function updateUsageBar(){
  $('uIn').textContent = fmtN(store.SESS_USAGE.in);
  $('uOut').textContent = fmtN(store.SESS_USAGE.out);
  const hasCache = Boolean(store.SESS_USAGE.cacheReported || store.SESS_USAGE.cacheRead || store.SESS_USAGE.cacheWrite);
  const hasAnyUsage = (store.SESS_USAGE.in || 0) > 0 || (store.SESS_USAGE.out || 0) > 0 || (store.SESS_USAGE.turns || 0) > 0;
  const ce = $('uCache');
  if (!hasCache || store.SESS_USAGE.cacheRate === null || store.SESS_USAGE.cacheRate === undefined){
    ce.textContent = hasAnyUsage ? '未知' : '—';
    ce.className = '';
    ce.title = hasAnyUsage ? '当前上游未上报缓存统计字段' : '暂无缓存统计';
  } else {
    const r = Number(store.SESS_USAGE.cacheRate) || 0;
    ce.textContent = r.toFixed(0) + '%';
    ce.className = rateClass(r);
    ce.title = '缓存读 ' + fmtN(store.SESS_USAGE.cacheRead) +
      ' / 缓存写 ' + fmtN(store.SESS_USAGE.cacheWrite);
  }
  const ctxEl = $('uCtx');
  if (store.CTX.used > 0 && store.CTX.model && store.CTX.model !== sel.value && ['acp','reported'].includes(store.CTX.source)){
    ctxEl.textContent = '上次实测 ' + fmtN(store.CTX.used);
    ctxEl.className = '';
    ctxEl.title = '本会话先前使用 ' + store.CTX.model.replace(/^relay:[^:]+:/, '') + ' 的上报值，不是当前所选模型的上下文';
  } else if (store.CTX.source === 'unreported'){
    ctxEl.textContent = '未上报';
    ctxEl.className = '';
    ctxEl.title = '最近一次请求没有返回可用上下文统计，不能从累计用量反推';
  } else if (store.CTX.used > 0 && (store.CTX.source === 'estimate' || !store.CTX.source)){
    const estimate = store.CTX.source === 'estimate';
    ctxEl.textContent = (estimate ? '历史估算 ' : '旧记录 ') + fmtN(store.CTX.used);
    ctxEl.className = '';
    ctxEl.title = estimate
      ? '仅估算保留的历史文本，未完整计入系统提示词、图片和工具结果，不等于实测上下文'
      : '旧统计未标明来源，不能视为最新实测值';
  } else if (store.CTX.used > 0 && store.CTX.size > 0){
    ctxEl.textContent = fmtN(store.CTX.used) + '/' + fmtN(store.CTX.size);
    const pct = store.CTX.used / store.CTX.size * 100;
    ctxEl.className = pct > 80 ? 'lo' : pct > 50 ? 'mid' : '';
    ctxEl.title = (store.CTX.source === 'acp' ? '官方会话上下文上报：' : '最近一次请求上报的输入 / 配置窗口：') +
      store.CTX.used.toLocaleString() + ' / ' + store.CTX.size.toLocaleString() + (pct > 100 ? '（超过窗口，请核对）' : '');
  } else if (store.CTX.used > 0){
    ctxEl.textContent = fmtN(store.CTX.used);
    ctxEl.className = '';
    ctxEl.title = (store.CTX.source === 'acp' ? '官方会话上下文上报' : '最近一次请求上报的输入') + '，上限未知';
  } else {
    ctxEl.textContent = '未记录';
    ctxEl.className = '';
    ctxEl.title = '暂无该会话的上下文统计；收到上游上报后更新';
  }
  const vis = store.SESS_USAGE.visionTokens || 0;
  const vEl = $('uVision');
  if (vis > 0){
    vEl.style.display = 'flex';
    vEl.querySelector('b').textContent = fmtN(vis) + ' 视觉';
    vEl.querySelector('b').title = '图片约占 ' + vis + ' token，' +
      '已自动缩图优化';
  } else {
    vEl.style.display = 'none';
  }
  $('uTot').textContent = fmtN(store.SESS_USAGE.in + store.SESS_USAGE.out) + ' tokens' +
    (store.SESS_USAGE.think ? ' · 思考 ' + fmtN(store.SESS_USAGE.think) : '');
}

export async function loadSessionUsage(){
  const mySid = store.session;
  if (!mySid || store.useRelay){ return; }
  try{
    const r = await fetch('/api/usage/one?session=' + encodeURIComponent(mySid),
      {headers:hdrs()});
    const c = await r.json();
    if (store.session !== mySid || store.useRelay) return;
    store.SESS_USAGE = Object.assign(store.SESS_USAGE, c.usage || {});
    const nextCtx = normalizeSessionCtx(c.ctx);
    if (nextCtx){
      store.CTX = nextCtx;
      saveSessionCtx(mySid, store.CTX);
    }
    if (c.cacheHint) store.CACHE_HINT=c.cacheHint; else store.CACHE_HINT=null;
    renderCacheHint();
    updateUsageBar();
  }catch(e){}
}


export function renderModeBadge(){
  const el = $('modeBadge');
  const cur = (store.MODES.find(m=>m.id===curMode()) || {}).name || 'default';
  el.textContent = '执行: ' + cur;
  el.title = '官方执行策略：点开选择后确认';
  el.style.minHeight='44px'; el.style.minWidth='44px'; el.style.display='inline-flex';
  el.setAttribute('role','button'); el.tabIndex=0;
  el.className = 'modebadge' + (curMode()==='auto'?' auto'
    : curMode()==='plan'?' plan' : curMode()==='accept-edits'?' edits':'');
}
export function curMode(){
  const m = store.CONFIG.find(c=>c.id==='mode');
  return (m && m.current) || 'default';
}

export function openExecutionModePicker(preferred){
  if (!store.MODES.length || $('executionModePicker').open) return;
  const select = $('executionModeSelect');
  select.replaceChildren();
  for (const mode of store.MODES){
    const option = document.createElement('option');
    option.value=mode.id; option.textContent=mode.name || mode.id;
    select.appendChild(option);
  }
  select.value = store.MODES.some(m => m.id === preferred) ? preferred : curMode();
  $('executionModeApply').disabled=true;
  setTimeout(()=>{ $('executionModeApply').disabled=false; },400);
  $('executionModePicker').showModal();
  $('executionModeCancel').focus({preventScroll:true});
}
export function cycleMode(){ openExecutionModePicker(); }

export async function setConfig(configId, value, confirmed=false){
  if (configId === 'mode' && !confirmed) return openExecutionModePicker(value);
  try{
    const r = await fetch('/api/config', {method:'POST', headers:hdrs(),
      body: JSON.stringify({session: store.session, configId, value})});
    const c = await r.json();
    if (c.error) throw new Error(c.error);
    store.CONFIG = c.config || store.CONFIG;
    if (c.modes) store.MODES = c.modes.availableModes || store.MODES;
    renderModeBadge();
    const md = store.MODES.find(m=>m.id===curMode());
    toast('模式：' + (md ? md.name : value));
    if (configId === 'model') syncModelSelect();
  }catch(e){ toast('切换失败：' + e.message); }
}

export async function triggerSafeWebReload(btn, opts){
  const defaultLabel = (opts && opts.defaultLabel) || '一键重启生效';
  const rStart = Date.now();
  if (btn){ btn.disabled = true; btn.textContent = '检查中…'; }
  let prevBootId = '';
  try{
    const h0 = await fetch('/healthz', { headers:hdrs(), cache:'no-store', signal:AbortSignal.timeout(3500) });
    const j0 = await h0.json();
    if (j0 && j0.bootId) prevBootId = String(j0.bootId);
  }catch(e){}
  if (btn) btn.textContent = '重启中 0s…';
  toast('正在请求重启 Web 服务…');
  const isForceRetry = Boolean((opts && opts.force) || (btn && btn.dataset && btn.dataset.reloadQueued === '1'));
  try{
    const reloadResp = await fetch('/api/server/reload', {
      method:'POST', headers:hdrs(), body: isForceRetry ? JSON.stringify({force: true}) : '{}',
      signal:AbortSignal.timeout(10000)
    });
    const reloadData = await reloadResp.json().catch(() => ({}));
    if (!reloadResp.ok || reloadData.error){
      if (btn){ btn.disabled = false; btn.textContent = defaultLabel; delete btn.dataset.reloadQueued; }
      toast('重启失败：' + (reloadData.error || reloadResp.status));
      return;
    }
    if (reloadResp.status === 202 || reloadData.queued){
      if (btn){
        btn.disabled = false;
        btn.textContent = '后台排队中';
        btn.dataset.reloadQueued = '1';
        btn.title = '再次点击可立即强制重启';
        const host = btn.parentElement;
        if (host && !host.querySelector('.reload-cancel-drain-btn')) {
          const cBtn = document.createElement('button');
          cBtn.type = 'button';
          cBtn.className = 'reload-cancel-drain-btn';
          cBtn.textContent = '取消排空';
          cBtn.style.cssText = 'margin-left:6px;padding:4px 8px;border-radius:6px;border:1px solid var(--border);background:transparent;color:inherit;font-size:12px;cursor:pointer';
          cBtn.onclick = async () => {
            try {
              await fetch('/api/server/reload', { method:'POST', headers:hdrs(), body: JSON.stringify({cancel: true}) });
              delete btn.dataset.reloadQueued;
              btn.textContent = defaultLabel;
              cBtn.remove();
              toast('已取消重载排空，恢复正常对话');
            } catch (err) { toast('取消排空失败：' + (err && err.message || err)); }
          };
          host.appendChild(cBtn);
        }
      }
      toast('已排队等待 '+(reloadData.activeCount||1)+' 个任务（20s 超时自动恢复；再次点击按钮可立即强启，或点「取消排空」）');
      return;
    } else {
      if (btn && btn.dataset) delete btn.dataset.reloadQueued;
      toast('正在重启 Web 服务（冷启动约 5~25s），恢复后会自动刷新…');
    }
  }catch(e){
    toast('正在等待新进程恢复，请保持页面打开…');
  }
  await new Promise(resolve => setTimeout(resolve, 3500));
  let successes = 0;
  for (let attempt = 0; attempt < 90; attempt++){
    if (btn) btn.textContent = '重启中 ' + Math.floor((Date.now() - rStart) / 1000) + 's…';
    try{
      const response = await fetch('/healthz', {
        headers:hdrs(), cache:'no-store', signal:AbortSignal.timeout(3500)
      });
      const health = await response.json();
      const isNewBoot = !prevBootId || (health.bootId && String(health.bootId) !== prevBootId);
      const readyNow = response.ok && health.ok && isNewBoot && (health.acp_ready !== false);
      successes = readyNow ? successes + 1 : 0;
      if (successes >= 2){ location.reload(); return; }
    }catch(e){ successes = 0; }
    await new Promise(resolve => setTimeout(resolve, 1500));
  }
  if (btn){ btn.disabled = false; btn.textContent = defaultLabel; }
  toast('重启超时未检测到新进程，请稍后手动刷新或检查服务状态');
}

const UI_EDITION = 'studio';
const LOADED_UI_BUILD = (document.querySelector('meta[name="agy-ui-build"]') || {}).content || '';
let _updateDismissed = false;

export function showUpdateBanner(state){
  const frontend=!!(state && state.frontend), backend=!!(state && state.backend);
  let bar=$('updateBanner');
  if (!frontend && !backend){ if(bar)bar.remove(); _updateDismissed=false; return; }
  if (_updateDismissed) return;
  if (!bar){
    bar=document.createElement('div');bar.id='updateBanner';
    bar.className='st-inline-update';
    bar.style.cssText='display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:10px 14px;background:var(--bg2);border-bottom:1px solid var(--line);font-size:13px';
    const ubar=$('usageBar');
    if (ubar && ubar.parentNode) ubar.parentNode.insertBefore(bar,ubar.nextSibling);
    else document.body.appendChild(bar);
  }
  const signature=String(frontend)+':'+String(backend);
  if (bar.dataset.state === signature) return;
  bar.dataset.state=signature;
  bar.replaceChildren();
  const label=document.createElement('span');
  label.textContent=[frontend?'界面已更新，刷新页面即可':'',backend?'后台补丁待空闲加载':''].filter(Boolean).join(' · ');
  label.style.flex='1';bar.appendChild(label);
  if (frontend){
    const btn=document.createElement('button');btn.id='updRefreshBtn';btn.className='btn sm';
    btn.style.cssText='width:auto;min-height:44px';btn.textContent='刷新界面（不重启）';
    btn.onclick=()=>location.reload();bar.appendChild(btn);
  }
  if (backend){
    const btn=document.createElement('button');btn.id='updReloadBtn';btn.className='btn ghost sm';
    btn.style.cssText='width:auto;min-height:44px';btn.textContent='空闲加载后台';
    btn.onclick=()=>triggerSafeWebReload(btn);bar.appendChild(btn);
  }
  const close=document.createElement('button');close.className='btn ghost sm';
  close.id='updCloseBtn';close.style.cssText='width:44px;min-height:44px';close.textContent='×';
  close.setAttribute('aria-label','暂时关闭更新提示');
  close.onclick=()=>{_updateDismissed=true;bar.remove();};bar.appendChild(close);
}

export async function checkWebUpdate(){
  if (document.visibilityState === 'hidden') return;
  try{
    const r = await fetch('/healthz', {headers:hdrs(), cache:'no-store', signal:AbortSignal.timeout(3000)});
    const h = await r.json();
    if (!r.ok || !h.ok) return;
    if (h.bootId && store._serverBootId && h.bootId !== store._serverBootId){
      store._serverBootId = h.bootId;
      syncServerAfterRestart('healthz-boot');
    } else if (!store.OFFICIAL_MODELS.length && !h.loggedOut && (h.modelsCount > 0 || h.acp_ready)){
      syncServerAfterRestart('healthz-models');
    }
    const latest=(h.uiVersions||{})[UI_EDITION];
    const frontend=!!(latest && LOADED_UI_BUILD && LOADED_UI_BUILD!=='__AGY_UI_BUILD__' && latest!==LOADED_UI_BUILD);
    showUpdateBanner({frontend, backend:!!h.needsReload});
  }catch(e){}
}

export function updateQuotaPill(qd){
  const el = $('uQuota');
  if (!el || !qd || !qd.quotas || !qd.quotas.length) return;
  const g5 = qd.quotas.find(x => /gemini/i.test(x.group) && /five/i.test(x.label));
  const gw = qd.quotas.find(x => /gemini/i.test(x.group) && /week/i.test(x.label));
  const parts = [];
  if (g5) parts.push('5h ' + g5.pct + '%');
  if (gw) parts.push('周 ' + gw.pct + '%');
  if (!parts.length) parts.push(qd.quotas[0].pct + '%');
  const minP = Math.min(...[g5, gw].filter(Boolean).map(x => x.pct));
  const b = el.querySelector('b');
  b.textContent = parts.join(' · ');
  b.className = minP >= 50 ? 'hi' : minP >= 20 ? 'mid' : 'lo';
  el.style.display = 'flex';
}

let _quotaPollTimer = null;
let _quotaPollToken = 0;

export function renderQuotaSection(box, qd, onRefresh){
  box.innerHTML = '';
  const hdr = document.createElement('div');
  hdr.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px';
  const isRefreshing = !!(qd && (qd.refreshing || qd.status === 'querying'));
  const waitSec = (qd && typeof qd.manualRetryAfter === 'number' && qd.manualRetryAfter > 0) ? qd.manualRetryAfter : 0;
  hdr.innerHTML = '<span class="lbl2" style="margin:0">官方剩余额度' +
    (qd && qd.credits && qd.credits.remaining !== '' ? ' · Credits: ' + esc(qd.credits.remaining) : '') +
    (isRefreshing ? ' <span style="color:var(--warn);font-weight:400">· 查询中…</span>' : '') +
    '</span>';
  const rbtn = document.createElement('button');
  rbtn.className = 'btn ghost sm'; rbtn.style.width = 'auto';
  rbtn.textContent = isRefreshing ? '↻ 查询中…' : (waitSec > 0 ? ('↻ 刷新额度 (' + waitSec + 's)') : '↻ 刷新额度');
  rbtn.disabled = isRefreshing;
  rbtn.onclick = onRefresh;
  hdr.appendChild(rbtn);
  box.appendChild(hdr);
  if (!qd){
    box.insertAdjacentHTML('beforeend', '<div style="font-size:12px;color:var(--dim2)">正在查询官方实时额度（约需数秒）…</div>');
    return;
  }
  if (!qd.ok || !(qd.quotas || []).length){
    const hint = isRefreshing ? '正在串行查询当前账号官方额度，完成后将自动刷新…' : (qd.rawError || '请稍后重试');
    box.insertAdjacentHTML('beforeend', '<div style="font-size:12px;color:var(--dim2)">暂未获取到额度：' + esc(hint) + '</div>');
    return;
  }
  if (!isRefreshing && waitSec > 0 && qd._manualRejected){
    box.insertAdjacentHTML('beforeend', '<div style="font-size:11.5px;color:var(--dim2);margin-bottom:6px">手动刷新防抖冷却中，约 ' + waitSec + ' 秒后可再次触发。</div>');
  }
  const list = document.createElement('div');
  list.style.cssText = 'display:flex;flex-direction:column;gap:8px';
  qd.quotas.forEach(q => {
    const col = q.pct >= 50 ? 'var(--ok)' : q.pct >= 20 ? 'var(--warn)' : 'var(--err)';
    const row = document.createElement('div');
    row.style.cssText = 'background:var(--bg);border:1px solid var(--line);border-radius:9px;padding:8px 10px';
    row.innerHTML = '<div style="display:flex;align-items:center;justify-content:space-between;font-size:12px;margin-bottom:5px">' +
      '<span><b>' + esc(q.group) + '</b> <span style="color:var(--dim2)">' + esc(q.label) + '</span></span>' +
      '<span style="font-weight:700;color:' + col + '">' + q.pct + '%</span></div>' +
      '<div style="height:6px;background:var(--bg3);border-radius:4px;overflow:hidden">' +
      '<div style="height:100%;width:' + Math.max(0, Math.min(100, q.pct)) + '%;background:' + col + ';border-radius:4px"></div></div>' +
      (q.resetAt ? '<div style="font-size:11px;color:var(--dim2);margin-top:4px">重置时间：' + esc(fmtReset(q.resetAt)) + '</div>' : '');
    list.appendChild(row);
  });
  box.appendChild(list);
}

export async function loadQuota(force, onUpdate){
  clearTimeout(_quotaPollTimer);
  const myTok = ++_quotaPollToken;
  try{
    const r = await fetch('/api/quota' + (force ? '?refresh=1' : ''), {headers:hdrs(), cache:'no-store'});
    const qd = await r.json();
    if (force && !qd.refreshing && qd.status !== 'querying' && qd.manualRetryAfter > 0) {
      qd._manualRejected = true;
    }
    updateQuotaPill(qd);
    if (typeof onUpdate === 'function') onUpdate(qd);
    if (qd && (qd.refreshing || qd.status === 'querying')){
      const startGen = qd.queryGen || 0;
      let tries = 0;
      const pollNext = async () => {
        if (myTok !== _quotaPollToken || tries >= 12) return;
        tries++;
        try{
          const pr = await fetch('/api/quota', {headers:hdrs(), cache:'no-store'});
          const nextQd = await pr.json();
          if (myTok !== _quotaPollToken) return;
          updateQuotaPill(nextQd);
          if (typeof onUpdate === 'function') onUpdate(nextQd);
          const stillBusy = !!(nextQd && (nextQd.refreshing || nextQd.status === 'querying'));
          if (stillBusy && (nextQd.queryGen || 0) <= startGen && tries < 12){
            _quotaPollTimer = setTimeout(pollNext, 1500);
          }
        }catch(_e){}
      };
      _quotaPollTimer = setTimeout(pollNext, 1500);
    }
    return qd;
  }catch(e){ return {ok:false, rawError: e.message}; }
}

export async function openUsage(){
  $('usagePanel').classList.add('on');
  const body = $('usageBody');
  body.innerHTML = '<div style="color:var(--dim2);font-size:13px">加载中…</div>';
  try{
    const r = await fetch('/api/usage', {headers:hdrs()});
    const c = await r.json();
    const t = c.total || {};
    body.innerHTML = '';
    const qBox = document.createElement('div');
    qBox.style.cssText = 'background:var(--bg3);border:1px solid var(--line2);border-radius:11px;padding:11px 12px';
    body.appendChild(qBox);
    const refreshQ = async (force) => {
      renderQuotaSection(qBox, null, () => refreshQ(true));
      await loadQuota(force, (qd) => {
        if (qBox.isConnected) renderQuotaSection(qBox, qd, () => refreshQ(true));
      });
    };
    refreshQ(false);
    if (window.AGOfficialUsage){
      const officialBox = document.createElement('div');
      body.appendChild(officialBox);
      window.AGOfficialUsage.mount(officialBox, {headers: hdrs, session: () => store.session});
    }

    const sum = document.createElement('div');
    sum.style.cssText = 'display:grid;grid-template-columns:repeat(auto-fit,' +
      'minmax(100px,1fr));gap:9px;margin-bottom:6px';
    [['输入', t.in||0],['输出', t.out||0],['思考', t.think||0],
     ['缓存读', t.cacheRead||0],['缓存写', t.cacheWrite||0],
     ['命中率', (t.cacheRate||0).toFixed(1)+'%'],
     ['轮次', t.turns||0],['合计', t.total||0]].forEach(([k,v])=>{
      const d = document.createElement('div');
      d.style.cssText = 'background:var(--bg3);border:1px solid var(--line);' +
        'border-radius:10px;padding:10px;text-align:center;min-width:0;overflow:hidden';
      const isNum = typeof v === 'number';
      const disp = isNum ? fmtCompactN(v) : esc(v);
      if (isNum) d.title = k + '精确值：' + v.toLocaleString();
      d.innerHTML = '<div style="font-size:18px;font-weight:700;font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">' +
        disp + '</div>' +
        '<div style="font-size:11px;color:var(--dim2);margin-top:2px">' + k + '</div>';
      sum.appendChild(d);
    });
    body.appendChild(sum);
    if (!(c.rows||[]).length){
      body.insertAdjacentHTML('beforeend',
        '<div style="color:var(--dim2);font-size:13px;text-align:center;' +
        'padding:20px">还没有用量记录<br>' +
        '<span style="font-size:11.5px">发一条消息后这里会有数据</span></div>');
      return;
    }
    const tb = document.createElement('table');
    tb.style.cssText = 'width:100%;border-collapse:collapse;font-size:12.5px';
    tb.innerHTML = '<thead><tr style="color:var(--dim2);font-size:11px;' +
      'text-transform:uppercase;letter-spacing:.5px">' +
      '<th style="text-align:left;padding:6px 8px;border-bottom:1px solid var(--line)">会话</th>' +
      '<th style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line)">输入</th>' +
      '<th style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line)">输出</th>' +
      '<th style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line)">缓存</th>' +
      '<th style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line)">命中</th>' +
      '<th style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line)">轮次</th>' +
      '</tr></thead><tbody></tbody>';
    const tbody = tb.querySelector('tbody');
    (c.rows||[]).forEach(r => {
      const tr = document.createElement('tr');
      const cr = r.cacheRead || 0;
      const den = (r.in||0) + cr;
      const rt = den ? (cr/den*100) : 0;
      const col = rt>=60?'var(--ok)':rt>=20?'var(--warn)':'var(--dim2)';
      tr.innerHTML = '<td style="padding:6px 8px;border-bottom:1px solid var(--line);' +
        'overflow:hidden;text-overflow:ellipsis;max-width:170px">' + esc(r.title) + '</td>' +
        '<td style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line)">' +
        fmtN(r.in) + '</td>' +
        '<td style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line)">' +
        fmtN(r.out) + '</td>' +
        '<td style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line)">' +
        fmtN(cr) + '</td>' +
        '<td style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line);' +
        'color:'+col+'">' + rt.toFixed(0) + '%</td>' +
        '<td style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line)">' +
        r.turns + '</td>';
      tbody.appendChild(tr);
    });
    body.appendChild(tb);
  }catch(e){
    body.innerHTML = '<div style="color:var(--err);font-size:13px">加载失败</div>';
  }
}

export function xiaoguoTpsUrl(embed){
  const base = (window.__AGY_BASE__ || '').replace(/\/+$/, '');
  return base + '/xiaoguo/' + (embed ? '?embed=1' : '');
}
export async function openXiaoguoTpsPanel(){
  if (typeof ensureAuthCookie === 'function') await ensureAuthCookie().catch(()=>{});
  const modal = $('tpsPanel');
  const host = $('tpsHost');
  if (modal && host) {
    modal.classList.add('on');
    const base = (window.__AGY_BASE__ || '').replace(/\/+$/, '');
    if (!host.__xiaoguoLoading && !host.__xiaoguoMounted) {
      host.__xiaoguoLoading = true;
      host.textContent = '正在加载小果 TPS 看板…';
      try {
        const mod = await import(base + '/xiaoguo/app.js');
        mod.mountXiaoguoPanel(host, {
          apiBase: base + '/xiaoguo/',
          embed: true,
          getHeaders: hdrs,
          isVisible: () => modal.classList.contains('on'),
          onClose: () => modal.classList.remove('on'),
        });
      } catch (err) {
        host.textContent = '加载失败，请刷新页面或点右上角「↗ 新窗」打开。';
      } finally {
        host.__xiaoguoLoading = false;
      }
    } else if (host.__xiaoguoApi) {
      host.__xiaoguoApi.refresh();
    }
    return;
  }
  window.open(xiaoguoTpsUrl(false), '_blank', 'noopener');
}

let _statusBarPollersStarted = false;
export function startStatusBarPollers() {
  if (_statusBarPollersStarted) return;
  _statusBarPollersStarted = true;
  if ($('slotPillBtn') && $('slotPop')) {
    setTimeout(() => { fetchAccountSlotsForBar(); }, 1800);
  }
  if ($('rtPillBtn') && $('rtPop')) {
    setTimeout(() => { refreshRuntimeStatus(); }, 1500);
    setInterval(() => {
      if (document.visibilityState !== 'hidden') refreshRuntimeStatus();
    }, 30000);
    setInterval(() => {
      if (document.visibilityState !== 'hidden') renderRuntimePill();
    }, 1000);
  }
}

let _statusBarInit = false;
export function initStatusBar() {
  if (_statusBarInit) return;
  _statusBarInit = true;
if ($('wtBadge')){
  $('wtBadge').onclick = () => {
    if (store.SESSION_WT && store.SESSION_WT.path) store.WB_DIFF_DIR = store.SESSION_WT.path;
    openWorkbench('diff');
  };
}
$('cacheHintIgnore').onclick=()=>{try{localStorage.setItem('agy_cache_hint_ignore_'+(store.session||''),'1');}catch(_){}renderCacheHint();};
$('cacheHintNew').onclick=async()=>{
  const sid=store.session, btn=$('cacheHintNew');
  if(!sid||btn.disabled)return;
  btn.disabled=true;btn.textContent='正在准备摘要…';
  try{
    const r=await fetch('/api/session/compact',{method:'POST',headers:hdrs(),body:JSON.stringify({session:sid,model:sel.value||'',effort:$('effortSel').value||''})});
    const c=await r.json();
    if(!r.ok||!c.ok||!c.handoffSummary)throw new Error(c.error||'未取得可用摘要，原会话保持不变');
    await newSession();
    inp.value='以下是上一会话的压缩摘要，请以此为背景继续：\n\n'+c.handoffSummary;
    autoGrow();saveDraft(inp.value);inp.focus();
    store.CACHE_HINT=null;renderCacheHint();
  }catch(e){toast('未创建新会话：'+String(e.message||e));}
  finally{btn.disabled=false;btn.textContent='带摘要开新会话';}
};
$('compactBtn').onclick = async () => {
  const sid = store.useRelay ? (store.relaySid || store.session) : store.session;
  if (!sid){ toast('请先打开或开始一个会话'); return; }
  const btn = $('compactBtn');
  if (btn.disabled) return;
  btn.disabled = true;
  const oldTxt = btn.textContent;
  btn.textContent = '⏳ 压缩归档中…';
  try{
    const r = await fetch('/api/session/compact', {
      method: 'POST',
      headers: hdrs(),
      body: JSON.stringify({session: sid, model: sel.value || '', effort: $('effortSel').value || ''}),
    });
    const c = await r.json().catch(() => ({}));
    if (!r.ok || !c.ok){
      toast('压缩未执行：' + (c.error || ('HTTP ' + r.status)));
      return;
    }
    const cd = document.createElement('div');
    cd.style.cssText = 'align-self:center;font-size:11.5px;color:var(--dim2);' +
      'background:var(--bg3);border:1px solid var(--line);border-radius:14px;' +
      'padding:4px 12px;margin:4px 0';
    cd.textContent = c.deferredReason ? ('📦 摘要已生成但未接管：' + c.deferredReason) :
      ('📦 已完成温和滚动压缩（' + fmtN(c.beforeTokens) + ' → ' + fmtN(c.afterTokens) +
      ' tokens · 归档 ' + c.archive + ' · 保留最近 ' + c.kept + ' 条完整原文' +
      (c.summarizer ? ' · 摘要模型 ' + c.summarizer : '') +
      (c.acpRebound ? ' · 官方模型已同窗口换底' : '') + '）');
    if (((store.useRelay && store.relaySid) || store.session) === sid){
      log.appendChild(cd);
      scroll();
      if (c.afterTokens && !c.deferredReason){
        store.CTX = {...store.CTX, used: Number(c.afterTokens) || 0, source: 'estimate'};
        saveSessionCtx(sid, store.CTX);
        updateUsageBar();
      }
    }
    toast(c.deferredReason ? ('暂未接管：' + c.deferredReason) : ('✅ 高保真压缩完成（归档 ' + c.archive + '）'));
  }catch(e){
    toast('压缩失败：' + e.message);
  }finally{
    btn.disabled = false;
    btn.textContent = oldTxt;
  }
};

$('modeBadge').onkeydown = e => { if (e.key === 'Enter' || e.key === ' '){ e.preventDefault(); cycleMode(); } };
$('modeBadge').onclick = () => cycleMode();
$('executionModeCancel').onclick = () => $('executionModePicker').close('cancel');
$('executionModePicker').addEventListener('keydown', e => e.stopPropagation());
$('executionModeApply').onclick = async () => {
  const dialog=$('executionModePicker');
  if (!dialog.open) return;
  const value=$('executionModeSelect').value;
  dialog.close('apply');
  if (value !== curMode()) await setConfig('mode',value,true);
};
  setTimeout(checkWebUpdate, 3000);
  setInterval(checkWebUpdate, 20000);
  if ($('uQuota')) $('uQuota').onclick = openUsage;
  setTimeout(() => { loadQuota(false); }, 2200);
  if ($('usageBtn')) $('usageBtn').onclick = openUsage;
  if ($('tpsBtn')) $('tpsBtn').onclick = openXiaoguoTpsPanel;
  if ($('tpsTopBtn')) $('tpsTopBtn').onclick = openXiaoguoTpsPanel;
  if ($('tpsPopBtn')) $('tpsPopBtn').onclick = () => window.open(xiaoguoTpsUrl(false), '_blank', 'noopener');
  if ($('paletteTopBtn')) $('paletteTopBtn').onclick = () => toggleThemeStudio();
  if ($('wideToggleBtn')) $('wideToggleBtn').onclick = () => toggleWideMode();
  renderWideToggle();
  updateHeaderCwdHint();
  bus.on('theme:applied', () => renderWideToggle());

  if ($('modelPickerBtn') && $('modelPop')) {
    _modelPopover = createFloatingPopover({
      trigger: $('modelPickerBtn'),
      popover: $('modelPop'),
      placement: 'bottom-end',
      maxWidth: 360,
      maxHeight: 460,
      onOpen: () => {
        _modelFilterQuery = '';
        const sInp = $('modelSearchInp');
        if (sInp) sInp.value = '';
        renderModelPopoverBody('');
        requestAnimationFrame(() => {
          const active = $('modelPop') && $('modelPop').querySelector('.model-opt.on');
          if (active && typeof active.scrollIntoView === 'function') {
            try { active.scrollIntoView({ block: 'nearest' }); } catch (_) {}
          }
          if (window.matchMedia && window.matchMedia('(pointer: fine)').matches) {
            const inpEl = $('modelSearchInp');
            if (inpEl) inpEl.focus();
          }
        });
      },
    });
    $('modelPickerBtn').onclick = (e) => {
      e.stopPropagation();
      if (sel && sel.disabled) return;
      _modelPopover.toggle();
    };
    bus.on('models:changed', () => {
      syncModelPicker();
      if (_modelPopover && _modelPopover.isOpen()) renderModelPopoverBody(_modelFilterQuery);
    });
    if (sel && typeof MutationObserver !== 'undefined') {
      const mo = new MutationObserver(() => syncModelPicker());
      mo.observe(sel, { childList: true, subtree: true, attributes: true, attributeFilter: ['disabled'] });
    }
    syncModelPicker();
  }

  if ($('slotPillBtn') && $('slotPop')) {
    _slotPopover = createFloatingPopover({
      trigger: $('slotPillBtn'),
      popover: $('slotPop'),
      placement: 'bottom-end',
      maxWidth: 320,
      maxHeight: 420,
      onOpen: () => {
        renderSlotCapsule();
        fetchAccountSlotsForBar();
      },
    });
    $('slotPillBtn').onclick = (e) => {
      e.stopPropagation();
      _slotPopover.toggle();
    };
    renderSlotCapsule();
  }

  if ($('rtPillBtn') && $('rtPop')) {
    _rtPopover = createFloatingPopover({
      trigger: $('rtPillBtn'),
      popover: $('rtPop'),
      placement: 'bottom-end',
      maxWidth: 340,
      maxHeight: 400,
      onOpen: () => {
        renderRuntimePopoverBody();
        refreshRuntimeStatus();
      },
    });
    $('rtPillBtn').onclick = (e) => {
      e.stopPropagation();
      _rtPopover.toggle();
    };
    renderRuntimePill();
  }

  window.addEventListener('message', (ev) => {
    if (ev.origin !== window.location.origin) return;
    if (ev.data && ev.data.type === 'xiaoguo-close' && $('tpsPanel')) {
      $('tpsPanel').classList.remove('on');
    }
  });
  if (window.AGAccountQuota) window.AGAccountQuota.create({ headers: hdrs });
}
