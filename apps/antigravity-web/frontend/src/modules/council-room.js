/**
 * Live Multi-Model Council Room (AG-UI-aligned SSE streaming, zero-flicker incremental DOM).
 * - Quiet topbar entry button (#councilTopBtn) with calm non-flashing live badge when active
 * - Large clear-glass modal (#councilModal) matching active theme & glass transparency
 * - One-click council launcher (2-5 relay models, 1/2 rounds, role presets, chairman synthesis)
 * - Word-by-word live streaming via SSE with rAF coalescing (never re-renders sibling cards)
 * - Timeline vs Side-by-Side comparison view, per-card duration/token telemetry
 * - User follow-up interjection round (@all or @specific models) + quote back to main chat
 */
import { getBasePrefix, getToken, hdrs } from '../core/api-auth.js';
import { $, esc, fmtCompactN, inp, toast } from '../core/dom-events.js';
import { iconSvg } from '../core/icons.js';
import { RELAY, store } from '../core/store.js';
import { autoGrow, saveDraft } from './composer.js';

let _inited = false;
let _modalOpen = false;
let _councils = [];
let _activeId = '';
let _activeSnap = null;
let _mode = 'view'; // 'view' | 'new'
let _layout = 'timeline'; // 'timeline' | 'columns'
let _filterMember = '';
let _mentionIds = new Set();
let _sse = null;
let _pollTimer = null;
let _rafId = 0;
let _dirtyCards = new Set(); // "round:memberId"

const PRESET_LIST = [
  { id: 'balanced', label: '客观独立' },
  { id: 'redblue', label: '红蓝对抗' },
  { id: 'arch', label: '架构评审' },
];

function _apiUrl(path) {
  const base = getBasePrefix();
  const tok = getToken();
  const full = base ? (base + path) : path;
  if (!tok) return full;
  return full + (full.includes('?') ? '&' : '?') + 't=' + encodeURIComponent(tok);
}

function _fmtDur(ms) {
  const n = Number(ms || 0);
  if (!n || n < 0) return '';
  if (n < 1000) return n + 'ms';
  return (n / 1000).toFixed(1) + 's';
}

function _renderMarkdownSafe(text) {
  const raw = String(text || '');
  if (!raw) return '';
  if (window.markdownit) {
    try {
      if (!window.__AGY_CR_MD__) {
        window.__AGY_CR_MD__ = window.markdownit({ html: false, linkify: true, breaks: true });
      }
      return window.__AGY_CR_MD__.render(raw);
    } catch (_) {}
  }
  return '<p>' + esc(raw).replace(/\n/g, '<br>') + '</p>';
}

function _closeSse() {
  if (_sse) {
    try { _sse.close(); } catch (_) {}
    _sse = null;
  }
}

/* ==========================================================================
   Quiet Topbar Button Badge (Zero Flashing)
   ========================================================================== */

function updateTopbarBadge() {
  const btn = $('councilTopBtn');
  if (!btn) return;
  const running = _councils.find(c => c && c.status === 'running');
  btn.classList.toggle('is-active', Boolean(running));
  if (running) {
    const rLabel = 'R' + (running.currentRound || 1) + ' ' + (running.doneCount || 0) + '/' + (running.memberCount || 1);
    btn.innerHTML = iconSvg('scale', { size: 14 }) +
      '<span class="cr-top-dot" aria-hidden="true"></span>' +
      '<span class="cr-top-lbl">' + esc(rLabel) + '</span>';
    btn.title = '多模型议会正在讨论：' + (running.topic || '').slice(0, 60) + '（点击围观实况）';
  } else {
    btn.innerHTML = iconSvg('scale', { size: 15 });
    btn.title = '多模型实时讨论室（议会）';
  }
}

export async function refreshCouncilList(quiet) {
  try {
    const r = await fetch(_apiUrl('/api/councils?limit=30'), { headers: hdrs() });
    if (!r.ok) return;
    const j = await r.json().catch(() => null);
    if (j && Array.isArray(j.councils)) {
      _councils = j.councils;
      updateTopbarBadge();
      if (_modalOpen) renderSidebarList();
    }
  } catch (_) {
    if (!quiet) toast('获取议会列表失败');
  }
}

function schedulePoll() {
  if (_pollTimer) clearTimeout(_pollTimer);
  const hidden = typeof document !== 'undefined' && document.hidden;
  const hasRunning = _councils.some(c => c && c.status === 'running');
  const delay = hidden ? 15000 : (hasRunning ? 2600 : 7000);
  _pollTimer = setTimeout(async () => {
    if (!document.hidden) await refreshCouncilList(true);
    schedulePoll();
  }, delay);
}

/* ==========================================================================
   Modal Shell Creation & Open / Close
   ========================================================================== */

function ensureModal() {
  let mask = $('councilModalMask');
  if (!mask) {
    mask = document.createElement('div');
    mask.id = 'councilModalMask';
    mask.onclick = () => closeCouncilRoom();
    document.body.appendChild(mask);
  }
  let modal = $('councilModal');
  if (!modal) {
    modal = document.createElement('section');
    modal.id = 'councilModal';
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');
    modal.setAttribute('aria-label', '多模型实时讨论室');
    modal.innerHTML =
      '<div class="cr-hd">' +
        '<div class="cr-hd-l">' +
          iconSvg('scale', { size: 17 }) +
          '<span class="cr-title">多模型实时讨论室</span>' +
          '<span class="cr-meta-pill" id="crTotalTokens" style="display:none"></span>' +
        '</div>' +
        '<div class="cr-hd-r">' +
          '<button type="button" class="btn ghost sm" id="crNewBtn" style="width:auto">' + iconSvg('plus', { size: 13 }) + '<span>新建讨论</span></button>' +
          '<button type="button" class="btn ghost sm" id="crLayoutBtn" style="width:auto" title="切换群聊时间轴 / 多栏并排对比">并排对比</button>' +
          '<button type="button" class="btn ghost sm" id="crStopBtn" style="width:auto;display:none;color:var(--err);border-color:var(--err)">停止</button>' +
          '<button type="button" class="iconbtn" id="crCloseBtn" aria-label="关闭讨论室">' + iconSvg('x', { size: 16 }) + '</button>' +
        '</div>' +
      '</div>' +
      '<div class="cr-body">' +
        '<aside class="cr-side" id="crSideList"></aside>' +
        '<main class="cr-main" id="crMain"></main>' +
      '</div>';
    document.body.appendChild(modal);

    $('crCloseBtn').onclick = () => closeCouncilRoom();
    $('crNewBtn').onclick = () => {
      _closeSse();
      _mode = 'new';
      renderMainPanel();
      renderSidebarList();
    };
    $('crLayoutBtn').onclick = () => {
      _layout = (_layout === 'timeline') ? 'columns' : 'timeline';
      $('crLayoutBtn').textContent = _layout === 'timeline' ? '并排对比' : '时间轴';
      const arena = $('crArena');
      if (arena) arena.dataset.layout = _layout;
    };
    $('crStopBtn').onclick = async () => {
      if (!_activeId) return;
      try {
        await fetch(_apiUrl('/api/councils/stop'), {
          method: 'POST',
          headers: hdrs(),
          body: JSON.stringify({ councilId: _activeId }),
        });
        toast('已发送停止信号');
      } catch (_) {}
    };
  }
  return modal;
}

export async function openCouncilRoom(councilId) {
  const modal = ensureModal();
  _modalOpen = true;
  modal.classList.add('on');
  const mask = $('councilModalMask');
  if (mask) mask.classList.add('on');

  await refreshCouncilList(true);
  if (councilId) {
    await selectCouncil(councilId);
  } else if (_activeId && _councils.some(c => c.councilId === _activeId)) {
    await selectCouncil(_activeId);
  } else if (_councils.length > 0) {
    const preferred = _councils.find(c => c.status === 'running') || _councils[0];
    await selectCouncil(preferred.councilId);
  } else {
    _mode = 'new';
    renderSidebarList();
    renderMainPanel();
  }
}

export function closeCouncilRoom() {
  _modalOpen = false;
  _closeSse();
  const modal = $('councilModal');
  const mask = $('councilModalMask');
  if (modal) modal.classList.remove('on');
  if (mask) mask.classList.remove('on');
}

/* ==========================================================================
   Sidebar History List
   ========================================================================== */

function renderSidebarList() {
  const side = $('crSideList');
  if (!side) return;
  if (!_councils.length) {
    side.innerHTML = '<div class="cr-side-empty">暂无历史讨论<br>点击上方「新建讨论」一键开会</div>';
    return;
  }
  side.innerHTML = _councils.map(c => {
    const isSel = _mode === 'view' && c.councilId === _activeId;
    const isRun = c.status === 'running';
    const sub = isRun
      ? ('讨论中 · R' + (c.currentRound || 1) + ' (' + (c.doneCount || 0) + '/' + (c.memberCount || 1) + ')')
      : ((c.members ? c.members.length : c.memberCount || 0) + ' 模型 · ' + (c.status === 'done' ? '已完成' : c.status === 'stopped' ? '已停止' : '已结束'));
    return '<button type="button" class="cr-side-item' + (isSel ? ' on' : '') + (isRun ? ' running' : '') + '" data-cid="' + esc(c.councilId) + '">' +
      '<div class="cr-side-t">' + (isRun ? '<span class="cr-dot-live"></span>' : '') + '<span>' + esc((c.topic || '未命名议题').slice(0, 48)) + '</span></div>' +
      '<div class="cr-side-s">' + esc(sub) + (c.totalTokens ? (' · ' + fmtCompactN(c.totalTokens) + ' tok') : '') + '</div>' +
    '</button>';
  }).join('');

  side.querySelectorAll('.cr-side-item').forEach(btn => {
    btn.onclick = () => selectCouncil(btn.dataset.cid);
  });
}

/* ==========================================================================
   One-Click New Council Launcher (Option 3B)
   ========================================================================== */

function collectRelayModelOptions() {
  const out = [];
  for (const p of (RELAY.list || [])) {
    if (!p || !p.id) continue;
    for (const m of (p.models || [])) {
      const mm = (p.modelMeta && p.modelMeta[m]) || {};
      out.push({
        provider: p.id,
        providerName: p.displayName || p.name || p.id,
        model: m,
        label: mm.name || m,
        unavailable: Boolean(p.health && p.health.state === 'unavailable'),
      });
    }
  }
  return out;
}

function renderNewCouncilForm(main) {
  const models = collectRelayModelOptions();
  // Auto-preselect up to 3 diverse available models
  const preselected = new Set();
  const seenProv = new Set();
  for (const item of models) {
    if (item.unavailable) continue;
    const key = item.provider + '::' + item.model;
    if (!seenProv.has(item.provider) && preselected.size < 3) {
      preselected.add(key);
      seenProv.add(item.provider);
    }
  }
  for (const item of models) {
    if (preselected.size >= 3) break;
    if (item.unavailable) continue;
    preselected.add(item.provider + '::' + item.model);
  }

  $('crStopBtn').style.display = 'none';
  $('crTotalTokens').style.display = 'none';

  main.innerHTML =
    '<div class="cr-new-wrap">' +
      '<div class="cr-sec-title">发起多模型实时讨论（最多选 5 个模型）</div>' +
      '<textarea id="crTopicInp" class="cr-topic-inp" rows="4" placeholder="输入你想让多家模型一起讨论、辩论或评审的问题…"></textarea>' +
      '<div class="cr-opt-row">' +
        '<div class="cr-opt-grp">' +
          '<span class="cr-opt-lbl">讨论轮次</span>' +
          '<div class="cr-pills" id="crRoundsPills">' +
            '<button type="button" class="cr-pill" data-rounds="1">1 轮独立初见</button>' +
            '<button type="button" class="cr-pill on" data-rounds="2">2 轮匿名交叉评审</button>' +
          '</div>' +
        '</div>' +
        '<div class="cr-opt-grp">' +
          '<span class="cr-opt-lbl">角色分工</span>' +
          '<div class="cr-pills" id="crPresetPills">' +
            PRESET_LIST.map((pr, idx) =>
              '<button type="button" class="cr-pill' + (idx === 0 ? ' on' : '') + '" data-preset="' + pr.id + '">' + esc(pr.label) + '</button>'
            ).join('') +
          '</div>' +
        '</div>' +
      '</div>' +
      '<label class="cr-chk-line"><input type="checkbox" id="crSynChk" checked><span>讨论结束后自动由主席模型汇总「共识 / 分歧 / 最终拍板」</span></label>' +
      '<div class="cr-sec-title" style="margin-top:8px">选择参会模型（已配置中转站）</div>' +
      (models.length
        ? '<div class="cr-model-grid" id="crModelGrid">' +
            models.map(item => {
              const key = item.provider + '::' + item.model;
              const on = preselected.has(key);
              return '<label class="cr-mchip' + (on ? ' on' : '') + (item.unavailable ? ' warn' : '') + '">' +
                '<input type="checkbox" value="' + esc(key) + '"' + (on ? ' checked' : '') + '>' +
                '<span class="cr-mchip-prov">' + esc(item.providerName) + '</span>' +
                '<span class="cr-mchip-nm">' + esc(item.label) + '</span>' +
              '</label>';
            }).join('') +
          '</div>'
        : '<div class="cr-side-empty">尚未配置中转站模型，请先在左侧「中转站网关」添加模型。</div>') +
      '<div class="cr-new-foot">' +
        '<button type="button" class="btn primary" id="crStartBtn" style="width:auto;padding:0 20px">' +
          iconSvg('scale', { size: 14 }) + '<span>开始实时讨论</span>' +
        '</button>' +
      '</div>' +
    '</div>';

  let selRounds = 2;
  let selPreset = 'balanced';
  main.querySelectorAll('#crRoundsPills .cr-pill').forEach(b => {
    b.onclick = () => {
      selRounds = Number(b.dataset.rounds) || 2;
      main.querySelectorAll('#crRoundsPills .cr-pill').forEach(x => x.classList.toggle('on', x === b));
    };
  });
  main.querySelectorAll('#crPresetPills .cr-pill').forEach(b => {
    b.onclick = () => {
      selPreset = b.dataset.preset || 'balanced';
      main.querySelectorAll('#crPresetPills .cr-pill').forEach(x => x.classList.toggle('on', x === b));
    };
  });
  main.querySelectorAll('#crModelGrid .cr-mchip input').forEach(chk => {
    chk.onchange = () => {
      const checked = main.querySelectorAll('#crModelGrid input:checked');
      if (checked.length > 5) {
        chk.checked = false;
        toast('单场最多选择 5 个模型');
        return;
      }
      chk.closest('.cr-mchip').classList.toggle('on', chk.checked);
    };
  });

  const startBtn = $('crStartBtn');
  if (startBtn) {
    startBtn.onclick = async () => {
      const topic = ($('crTopicInp') && $('crTopicInp').value || '').trim();
      if (!topic) { toast('请先输入讨论议题'); return; }
      const targets = Array.from(main.querySelectorAll('#crModelGrid input:checked')).map(el => {
        const idx = el.value.indexOf('::');
        return { provider: el.value.slice(0, idx), model: el.value.slice(idx + 2) };
      });
      if (!targets.length) { toast('请至少勾选 1 个参会模型'); return; }
      startBtn.disabled = true;
      try {
        const r = await fetch(_apiUrl('/api/councils/start'), {
          method: 'POST',
          headers: hdrs(),
          body: JSON.stringify({
            topic,
            targets,
            rounds: selRounds,
            preset: selPreset,
            sessionId: store.session || '',
            synthesize: Boolean($('crSynChk') && $('crSynChk').checked),
          }),
        });
        const j = await r.json().catch(() => ({}));
        if (!r.ok || !j.ok) {
          toast('发起失败：' + (j.error || ('HTTP ' + r.status)));
          startBtn.disabled = false;
          return;
        }
        await refreshCouncilList(true);
        await selectCouncil(j.councilId);
      } catch (e) {
        toast('发起失败：' + e.message);
        startBtn.disabled = false;
      }
    };
  }
}

/* ==========================================================================
   Live Arena Selection, Zero-Flicker SSE & Incremental DOM Updates
   ========================================================================== */

export async function selectCouncil(councilId) {
  if (!councilId) return;
  _closeSse();
  _activeId = councilId;
  _mode = 'view';
  _filterMember = '';
  _mentionIds.clear();
  try {
    const r = await fetch(_apiUrl('/api/councils/snapshot?id=' + encodeURIComponent(councilId)), { headers: hdrs() });
    const j = await r.json().catch(() => null);
    if (!r.ok || !j || !j.council) {
      toast('加载议会记录失败');
      return;
    }
    _activeSnap = j.council;
  } catch (e) {
    toast('加载议会记录失败：' + e.message);
    return;
  }
  renderSidebarList();
  renderMainPanel();
  if (_activeSnap.status === 'running') {
    connectCouncilStream(_activeId, _activeSnap.lastSeq || 0);
  }
}

function connectCouncilStream(councilId, sinceSeq) {
  _closeSse();
  const url = _apiUrl('/api/councils/stream?id=' + encodeURIComponent(councilId) + '&since=' + encodeURIComponent(String(sinceSeq || 0)));
  const es = new EventSource(url);
  _sse = es;
  es.onmessage = (ev) => {
    if (!ev.data) return;
    let obj = null;
    try { obj = JSON.parse(ev.data); } catch (_) { return; }
    if (!obj || typeof obj !== 'object') return;
    applyLiveEvent(obj);
  };
  es.onerror = () => {
    // EventSource auto-reconnects; if council already finished, close cleanly
    if (_activeSnap && _activeSnap.status !== 'running') {
      _closeSse();
    }
  };
}

function _ensureRoundInSnap(rnum, meta) {
  if (!_activeSnap) return null;
  let r = (_activeSnap.rounds || []).find(x => x.round === rnum);
  if (!r) {
    r = {
      round: rnum,
      kind: (meta && meta.kind) || 'independent',
      label: (meta && meta.label) || ('第 ' + rnum + ' 轮'),
      prompt: (meta && meta.prompt) || '',
      members: {},
    };
    _activeSnap.rounds.push(r);
    _activeSnap.rounds.sort((a, b) => a.round - b.round);
    ensureRoundDom(r);
  }
  return r;
}

function _ensureMemberInRound(r, mid) {
  const k = String(mid);
  if (!r.members[k]) {
    r.members[k] = { memberId: k, status: 'pending', text: '', think: '', durationMs: 0, usage: {}, tokens: 0, error: '' };
  }
  return r.members[k];
}

function applyLiveEvent(ev) {
  if (!_activeSnap) return;
  const seq = Number(ev.seq || 0);
  if (seq <= (_activeSnap.lastSeq || 0)) return;
  _activeSnap.lastSeq = seq;
  const et = ev.type;

  if (et === 'ROUND_STARTED') {
    const r = _ensureRoundInSnap(Number(ev.round || 1), ev);
    if (r) {
      r.kind = ev.kind || r.kind;
      r.label = ev.label || r.label;
      if (ev.prompt) r.prompt = ev.prompt;
    }
    _activeSnap.currentRound = Math.max(_activeSnap.currentRound || 0, Number(ev.round || 1));
    _activeSnap.status = 'running';
    updateHeaderChrome();
    return;
  }

  if (et === 'MEMBER_STATUS') {
    const r = _ensureRoundInSnap(Number(ev.round || 1));
    const m = _ensureMemberInRound(r, ev.memberId);
    if (ev.status) m.status = ev.status;
    if (ev.error) m.error = ev.error;
    scheduleCardFlush(r.round, m.memberId);
    updateSeatBarStatus();
    return;
  }

  if (et === 'TEXT_DELTA') {
    const r = _ensureRoundInSnap(Number(ev.round || 1));
    const m = _ensureMemberInRound(r, ev.memberId);
    if (m.status === 'pending' || m.status === 'thinking') m.status = 'streaming';
    const delta = String(ev.delta || '');
    if (ev.kind === 'think') m.think = (m.think || '') + delta;
    else m.text = (m.text || '') + delta;
    scheduleCardFlush(r.round, m.memberId);
    return;
  }

  if (et === 'MEMBER_DONE') {
    const r = _ensureRoundInSnap(Number(ev.round || 1));
    const m = _ensureMemberInRound(r, ev.memberId);
    m.status = ev.ok === false ? 'error' : 'done';
    if (ev.text) m.text = String(ev.text);
    if (ev.think) m.think = String(ev.think);
    if (ev.error) m.error = String(ev.error);
    m.durationMs = Number(ev.durationMs || m.durationMs || 0);
    m.usage = ev.usage || {};
    const toks = Number((m.usage.total_tokens) || ((m.usage.prompt_tokens || m.usage.input_tokens || 0) + (m.usage.completion_tokens || m.usage.output_tokens || 0)) || 0);
    if (toks > (m.tokens || 0)) {
      _activeSnap.totalTokens = (_activeSnap.totalTokens || 0) + (toks - (m.tokens || 0));
      m.tokens = toks;
    }
    scheduleCardFlush(r.round, m.memberId);
    updateSeatBarStatus();
    updateHeaderChrome();
    return;
  }

  if (et === 'USER_INTERJECTION') {
    const item = {
      seq,
      text: String(ev.text || ''),
      targetIds: Array.isArray(ev.targetIds) ? ev.targetIds : [],
      mode: String(ev.mode || 'queue'),
    };
    if (!Array.isArray(_activeSnap.interjections)) _activeSnap.interjections = [];
    _activeSnap.interjections.push(item);
    appendInterjectionDom(item);
    return;
  }

  if (et === 'COUNCIL_DONE') {
    _activeSnap.status = ev.status || 'done';
    if (ev.totalTokens) _activeSnap.totalTokens = Math.max(_activeSnap.totalTokens || 0, Number(ev.totalTokens));
    _closeSse();
    updateHeaderChrome();
    updateSeatBarStatus();
    refreshCouncilList(true);
  }
}

function scheduleCardFlush(roundNum, memberId) {
  _dirtyCards.add(roundNum + ':' + memberId);
  if (_rafId) return;
  _rafId = requestAnimationFrame(() => {
    _rafId = 0;
    const arena = $('crArena');
    const wasNearBottom = arena ? ((arena.scrollHeight - arena.scrollTop - arena.clientHeight) < 56) : false;
    const keys = Array.from(_dirtyCards);
    _dirtyCards.clear();
    for (const key of keys) {
      const [rStr, mid] = key.split(':');
      const rNum = Number(rStr);
      const rObj = (_activeSnap && _activeSnap.rounds || []).find(x => x.round === rNum);
      if (!rObj || !rObj.members[mid]) continue;
      updateSingleCardDom(rObj, rObj.members[mid]);
    }
    if (arena && wasNearBottom) {
      arena.scrollTop = arena.scrollHeight;
    }
  });
}

function updateHeaderChrome() {
  if (!_activeSnap) return;
  const isRun = _activeSnap.status === 'running';
  if ($('crStopBtn')) $('crStopBtn').style.display = isRun ? 'inline-flex' : 'none';
  const tokEl = $('crTotalTokens');
  if (tokEl) {
    if (_activeSnap.totalTokens > 0) {
      tokEl.style.display = 'inline-flex';
      tokEl.textContent = fmtCompactN(_activeSnap.totalTokens) + ' tokens';
    } else {
      tokEl.style.display = 'none';
    }
  }
  const fuBtn = $('crFollowupSend');
  if (fuBtn) {
    fuBtn.disabled = false;
    fuBtn.textContent = isRun ? '📌 排入插话' : '追问下一轮';
    fuBtn.title = isRun ? '平滑排入插话：不打断当前发言，本轮结束后自动注入下一轮' : '基于前序讨论开启新一轮追问';
  }
  const intBtn = $('crInterruptSend');
  if (intBtn) {
    intBtn.style.display = isRun ? 'inline-flex' : 'none';
  }
  const fuInp = $('crFuInp');
  if (fuInp) {
    fuInp.placeholder = isRun
      ? '随时插话：默认平滑排入下一轮，或点「打断转向」立即重开…'
      : '在讨论室里插话追问，开启下一轮讨论…';
  }
}

function _memberMeta(mid) {
  const list = (_activeSnap && _activeSnap.members) || [];
  return list.find(x => x.id === mid) || { id: mid, label: mid, role: '' };
}

function updateSeatBarStatus() {
  const bar = $('crSeatBar');
  if (!bar || !_activeSnap) return;
  const latestR = (_activeSnap.rounds || [])[_activeSnap.rounds.length - 1];
  bar.querySelectorAll('.cr-seat').forEach(el => {
    const mid = el.dataset.mid;
    const st = latestR && latestR.members && latestR.members[mid] ? latestR.members[mid].status : 'idle';
    el.dataset.status = st;
    const stSpan = el.querySelector('.cr-seat-st');
    if (stSpan) {
      stSpan.textContent = st === 'thinking' ? '思考中'
        : st === 'streaming' ? '发言中'
        : st === 'done' ? '完成'
        : st === 'error' ? '出错'
        : '待命';
    }
  });
}

function appendInterjectionDom(item) {
  const arena = $('crArena');
  if (!arena || !item || !item.text) return;
  if (item.seq && arena.querySelector('.cr-interject[data-seq="' + item.seq + '"]')) return;
  const wasNearBottom = (arena.scrollHeight - arena.scrollTop - arena.clientHeight) < 56;
  const div = document.createElement('div');
  div.className = 'cr-interject' + (item.mode === 'interrupt' ? ' is-interrupt' : '');
  if (item.seq) div.dataset.seq = String(item.seq);
  const tag = item.mode === 'interrupt' ? '⚡ 打断转向' : '📌 已排入下轮插话';
  const mentions = (item.targetIds || []).map(id => '@' + (_memberMeta(id).label || id)).join(' ');
  div.innerHTML =
    '<div class="cr-ij-hd"><span>' + tag + (mentions ? (' · ' + esc(mentions)) : '') + '</span></div>' +
    '<div class="cr-ij-txt">' + esc(item.text) + '</div>';
  arena.appendChild(div);
  if (wasNearBottom) arena.scrollTop = arena.scrollHeight;
}

function ensureRoundDom(rObj) {
  const arena = $('crArena');
  if (!arena) return null;
  let sec = arena.querySelector('.cr-round[data-round="' + rObj.round + '"]');
  if (!sec) {
    sec = document.createElement('div');
    sec.className = 'cr-round kind-' + (rObj.kind || 'independent');
    sec.dataset.round = String(rObj.round);
    sec.innerHTML =
      '<div class="cr-round-hd">' +
        '<span class="cr-round-lbl">' + esc(rObj.label || ('第 ' + rObj.round + ' 轮')) + '</span>' +
        (rObj.kind === 'followup' && rObj.prompt ? '<span class="cr-round-q">追问：' + esc(rObj.prompt.slice(0, 80)) + '</span>' : '') +
      '</div>' +
      '<div class="cr-round-cards"></div>';
    arena.appendChild(sec);
  }
  return sec;
}

function updateSingleCardDom(rObj, mState) {
  const sec = ensureRoundDom(rObj);
  if (!sec) return;
  const wrap = sec.querySelector('.cr-round-cards');
  const key = rObj.round + ':' + mState.memberId;
  let card = wrap.querySelector('.cr-card[data-rcard="' + key + '"]');
  const meta = _memberMeta(mState.memberId);
  if (!card) {
    card = document.createElement('article');
    card.className = 'cr-card';
    card.dataset.rcard = key;
    card.dataset.mid = mState.memberId;
    card.innerHTML =
      '<div class="cr-card-hd">' +
        '<div class="cr-card-id">' +
          '<span class="cr-card-nm">' + esc(meta.label || mState.memberId) + '</span>' +
          (meta.role ? '<span class="cr-card-role">' + esc(meta.role) + '</span>' : '') +
        '</div>' +
        '<div class="cr-card-meta"></div>' +
      '</div>' +
      '<details class="cr-card-think" style="display:none"><summary>思考过程</summary><div class="cr-think-body"></div></details>' +
      '<div class="cr-card-body"></div>';
    wrap.appendChild(card);
  }
  if (_filterMember && _filterMember !== mState.memberId) {
    card.style.display = 'none';
  } else {
    card.style.display = '';
  }
  card.dataset.status = mState.status || 'pending';

  const metaEl = card.querySelector('.cr-card-meta');
  const stTxt = mState.status === 'thinking' ? '思考中…'
    : mState.status === 'streaming' ? '发言中…'
    : mState.status === 'error' ? '失败'
    : '完成';
  const parts = ['<span class="cr-st-tag st-' + esc(mState.status || 'pending') + '">' + stTxt + '</span>'];
  if (mState.durationMs) parts.push('<span class="cr-mono">' + _fmtDur(mState.durationMs) + '</span>');
  if (mState.tokens) parts.push('<span class="cr-mono">' + fmtCompactN(mState.tokens) + ' tok</span>');
  metaEl.innerHTML = parts.join('');

  const thWrap = card.querySelector('.cr-card-think');
  if (mState.think) {
    thWrap.style.display = '';
    thWrap.querySelector('.cr-think-body').textContent = mState.think;
  }

  const bodyEl = card.querySelector('.cr-card-body');
  if (mState.status === 'error' && !mState.text) {
    bodyEl.innerHTML = '<div class="cr-err">' + esc(mState.error || '调用失败') + '</div>';
  } else if (mState.status === 'streaming') {
    // Plain text incremental update during live streaming -> ultra-fast, zero layout thrash
    bodyEl.textContent = mState.text || '';
  } else if (mState.text) {
    bodyEl.innerHTML = _renderMarkdownSafe(mState.text);
  } else if (mState.status === 'thinking') {
    bodyEl.innerHTML = '<div class="cr-placeholder">正在独立思考…</div>';
  }
}

function renderMainPanel() {
  const main = $('crMain');
  if (!main) return;
  if (_mode === 'new' || !_activeSnap) {
    renderNewCouncilForm(main);
    return;
  }

  const snap = _activeSnap;
  const members = snap.members || [];
  main.innerHTML =
    '<div class="cr-topic-bar">' +
      '<div class="cr-topic-txt">' + esc(snap.topic || '多模型议会') + '</div>' +
      '<div class="cr-seat-bar" id="crSeatBar">' +
        members.map(m =>
          '<button type="button" class="cr-seat' + (_filterMember === m.id ? ' on' : '') + '" data-mid="' + esc(m.id) + '" title="点击仅看此模型发言">' +
            '<span class="cr-seat-dot"></span>' +
            '<span class="cr-seat-nm">' + esc(m.label || m.model) + '</span>' +
            '<span class="cr-seat-st">待命</span>' +
          '</button>'
        ).join('') +
      '</div>' +
    '</div>' +
    '<div class="cr-arena" id="crArena" data-layout="' + _layout + '"></div>' +
    '<div class="cr-followup">' +
      '<div class="cr-fu-mentions" id="crFuMentions">' +
        '<span class="cr-fu-lbl">追问对象：</span>' +
        '<button type="button" class="cr-mtag on" data-mid="">@全部</button>' +
        members.map(m =>
          '<button type="button" class="cr-mtag" data-mid="' + esc(m.id) + '">@' + esc(m.label || m.id) + '</button>'
        ).join('') +
        '<span style="flex:1"></span>' +
        '<button type="button" class="btn ghost sm" id="crQuoteBackBtn" style="width:auto">引用结论回主对话</button>' +
      '</div>' +
      '<div class="cr-fu-row">' +
        '<input type="text" id="crFuInp" class="cr-fu-inp" placeholder="随时插话：发言中可平滑排入下一轮，结束后可直接追问…">' +
        '<button type="button" class="btn primary sm" id="crFollowupSend" style="width:auto;padding:0 14px">追问下一轮</button>' +
        '<button type="button" class="btn ghost sm" id="crInterruptSend" style="width:auto;padding:0 11px;display:none;color:var(--warn);border-color:var(--warn)" title="立即停止当前发言，按你的插话直接重开下一轮">⚡ 打断转向</button>' +
      '</div>' +
    '</div>';

  // Hydrate existing rounds & cards
  for (const rObj of (snap.rounds || [])) {
    ensureRoundDom(rObj);
    for (const mState of Object.values(rObj.members || {})) {
      updateSingleCardDom(rObj, mState);
    }
  }
  for (const ij of (snap.interjections || [])) {
    appendInterjectionDom(ij);
  }
  updateSeatBarStatus();
  updateHeaderChrome();

  // Seat filter toggle
  main.querySelectorAll('#crSeatBar .cr-seat').forEach(btn => {
    btn.onclick = () => {
      const mid = btn.dataset.mid;
      _filterMember = (_filterMember === mid) ? '' : mid;
      main.querySelectorAll('#crSeatBar .cr-seat').forEach(x => x.classList.toggle('on', x.dataset.mid === _filterMember));
      main.querySelectorAll('.cr-card').forEach(card => {
        card.style.display = (!_filterMember || card.dataset.mid === _filterMember) ? '' : 'none';
      });
    };
  });

  // Mention chips
  main.querySelectorAll('#crFuMentions .cr-mtag').forEach(btn => {
    btn.onclick = () => {
      const mid = btn.dataset.mid || '';
      if (!mid) {
        _mentionIds.clear();
      } else if (_mentionIds.has(mid)) {
        _mentionIds.delete(mid);
      } else {
        _mentionIds.add(mid);
      }
      main.querySelectorAll('#crFuMentions .cr-mtag').forEach(x => {
        const xm = x.dataset.mid || '';
        x.classList.toggle('on', xm ? _mentionIds.has(xm) : _mentionIds.size === 0);
      });
    };
  });

  // Interjection / Follow-up submit (works both mid-discussion and after completion)
  const doInterject = async (mode) => {
    const val = ($('crFuInp') && $('crFuInp').value || '').trim();
    if (!val || !_activeId) return;
    const isRun = _activeSnap && _activeSnap.status === 'running';
    const sendBtn = $('crFollowupSend');
    const intBtn = $('crInterruptSend');
    if (sendBtn) sendBtn.disabled = true;
    if (intBtn) intBtn.disabled = true;
    try {
      const endpoint = isRun ? '/api/councils/interject' : '/api/councils/followup';
      const payload = isRun
        ? { councilId: _activeId, text: val, targetIds: Array.from(_mentionIds), mode: mode || 'queue' }
        : { councilId: _activeId, prompt: val, targetIds: Array.from(_mentionIds) };
      const r = await fetch(_apiUrl(endpoint), {
        method: 'POST',
        headers: hdrs(),
        body: JSON.stringify(payload),
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok || !j.ok) {
        toast('发送失败：' + (j.error || ('HTTP ' + r.status)));
        return;
      }
      if ($('crFuInp')) $('crFuInp').value = '';
      if (isRun) {
        toast(mode === 'interrupt' ? '已打断当前发言，正在按你的插话重开下一轮' : '插话已排入，将在下一轮自动融入');
      } else {
        _activeSnap.status = 'running';
      }
      updateHeaderChrome();
      if (!_sse) connectCouncilStream(_activeId, _activeSnap.lastSeq || 0);
    } catch (e) {
      toast('发送失败：' + e.message);
    } finally {
      if (sendBtn) sendBtn.disabled = false;
      if (intBtn) intBtn.disabled = false;
    }
  };
  if ($('crFollowupSend')) $('crFollowupSend').onclick = () => doInterject('queue');
  if ($('crInterruptSend')) $('crInterruptSend').onclick = () => doInterject('interrupt');
  if ($('crFuInp')) {
    $('crFuInp').onkeydown = (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        doInterject('queue');
      }
    };
  }

  // Quote conclusion back to main chat composer
  if ($('crQuoteBackBtn')) {
    $('crQuoteBackBtn').onclick = () => {
      if (!_activeSnap || !inp) return;
      const rounds = _activeSnap.rounds || [];
      const syn = [...rounds].reverse().find(r => r.kind === 'synthesis') || rounds[rounds.length - 1];
      if (!syn) { toast('暂无可引用的结论'); return; }
      const chunks = Object.values(syn.members || {})
        .filter(m => m.text)
        .map(m => '【' + (_memberMeta(m.memberId).label || m.memberId) + '】\n' + m.text.slice(0, 2000));
      if (!chunks.length) { toast('暂无可引用的结论'); return; }
      const note = '【多模型议会纪要 · ' + (_activeSnap.topic || '').slice(0, 60) + '】\n' + chunks.join('\n\n');
      inp.value = (inp.value ? (inp.value + '\n\n') : '') + note;
      autoGrow();
      saveDraft(inp.value);
      closeCouncilRoom();
      toast('已引用讨论结论到主输入框');
    };
  }
}

/* ==========================================================================
   Init
   ========================================================================== */

export function initCouncilRoom() {
  if (_inited) return;
  _inited = true;
  const btn = $('councilTopBtn');
  if (btn) {
    btn.innerHTML = iconSvg('scale', { size: 15 });
    btn.onclick = () => openCouncilRoom();
  }
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && _modalOpen) closeCouncilRoom();
  });
  refreshCouncilList(true).finally(() => schedulePoll());
}
