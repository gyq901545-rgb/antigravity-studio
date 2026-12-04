/**
 * Relay Providers Modal, Model Route Verification & 6-Slot Account Login Flow (Phase 4b ESM).
 */
import { hdrs } from '../core/api-auth.js';
import { $, sel, toast, esc } from '../core/dom-events.js';
import { RELAY, store } from '../core/store.js';
import { renderAcctCard } from './theme-studio.js';
import { loadQuota } from './status-bar.js';
import { makeVerifyBanner } from './rendering.js';
import { fillModels, refreshSessions, openSession, newSession } from './sessions.js';

let _vfPollTimer = null;
let _vfActiveRunId = '';

export function _vfPopulateModels(){
  const dst = $('vfModelSel');
  if (!dst) return;
  const prev = dst.value;
  dst.innerHTML = '';
  [...sel.options].forEach(o => {
    if (o.disabled || !o.value) return;
    const opt = document.createElement('option');
    opt.value = o.value;
    opt.textContent = o.textContent;
    dst.appendChild(opt);
  });
  if (!dst.options.length){
    const opt = document.createElement('option');
    opt.value = '';
    opt.textContent = '当前官方槽位默认模型';
    dst.appendChild(opt);
  }
  if (sel.value && [...dst.options].some(x => x.value === sel.value)){
    dst.value = sel.value;
  } else if (prev && [...dst.options].some(x => x.value === prev)){
    dst.value = prev;
  }
  _vfSyncSlotVis();
}

export function _vfSyncSlotVis(){
  const mv = ($('vfModelSel') && $('vfModelSel').value) || '';
  const isRelay = mv.startsWith('relay:');
  if ($('vfSlotWrap')) $('vfSlotWrap').style.display = isRelay ? 'none' : '';
  if ($('vfMetaHint')){
    $('vfMetaHint').textContent = isRelay
      ? '中转站模式：后端直连上游采样并本地评分，API 密钥不离开服务器。'
      : '官方模式：不传 --agent（1x 原价），严格按槽位国家硬锁代理，空目录纯文本不触发风控。';
  }
}

export function _vfRenderRun(run){
  const box = $('vfResultBox');
  if (!box || !run) return;
  const st = run.status || 'running';
  const an = run.analysis;
  const vd = run.verdict || {};
  let html = '<div class="vf-card">';
  html += '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">';
  html += '<div style="font-size:12.5px;color:var(--dim)">目标：<b style="color:var(--txt)">' + esc(run.targetLabel || run.requestedModel) + '</b>' +
    (run.slotLabel ? ' <span style="color:var(--dim2)">(' + esc(run.slotLabel) + ')</span>' : '') + '</div>';
  if (st === 'running'){
    html += '<span class="vf-badge info">⏳ 第 ' + (run.currentRound||1) + '/' + (run.rounds||1) + ' 轮采样中…</span>';
  } else if (st === 'error'){
    html += '<span class="vf-badge mismatch">✕ 检测失败</span>';
  } else if (vd.label){
    html += '<span class="vf-badge ' + esc(vd.status || 'info') + '">' + esc(vd.label) + '</span>';
  }
  html += '</div>';

  if (run.error && st === 'error'){
    html += '<div style="color:var(--err);font-size:12.5px;line-height:1.5">' + esc(run.error) + '</div>';
  }

  const smps = run.samples || [];
  if (smps.length){
    html += '<div class="vf-samples">';
    smps.forEach((s, idx) => {
      const ok = s.state === 'complete' || s.state === 'truncated';
      const err = s.state === 'failed';
      const cls = ok ? 'ok' : (err ? 'err' : '');
      const ic = ok ? '✓' : (err ? '✕' : '⏳');
      const sub = ok
        ? ((s.count||0) + '/' + (s.expectedCount||300) + ' 数字 · ' + (s.elapsedSec||0) + 's')
        : (err ? (s.error || '失败') : ('采样中 ' + (s.count ? s.count + ' 数字' : '…')));
      html += '<div class="vf-smp ' + cls + '">' +
        '<div style="font-weight:600;color:var(--txt)">' + ic + ' 样本 ' + (s.index || (idx+1)) + '</div>' +
        '<div style="color:var(--dim2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="' + esc(sub) + '">' + esc(sub) + '</div>' +
        (s.responseModel ? '<div style="font-size:10.5px;color:var(--acc)">返回: ' + esc(s.responseModel) + '</div>' : '') +
        '</div>';
    });
    html += '</div>';
  }

  if (an && (an.results || []).length){
    const topProb = typeof an.probability === 'number' ? (an.probability * 100).toFixed(1) + '%' : 'N/A';
    html += '<div class="vf-hero">' +
      '<div><div style="font-size:11px;color:var(--dim2)">最匹配模型指纹（库内相对概率）</div>' +
      '<div class="vf-model">' + esc(an.predictionName || an.prediction || '未知') +
      (an.family ? ' <span style="font-size:12px;font-weight:500;color:var(--dim2)">· ' + esc(an.family) + '</span>' : '') + '</div>' +
      (vd.detail ? '<div style="font-size:11.5px;color:var(--dim);margin-top:3px">' + esc(vd.detail) + '</div>' : '') +
      '</div>' +
      '<div class="vf-prob">' + topProb + '</div></div>';

    html += '<div class="vf-bars">';
    (an.results || []).slice(0, 6).forEach((r, i) => {
      const pct = typeof r.probability === 'number' ? Math.max(0, Math.min(100, r.probability * 100)) : 0;
      const pTxt = typeof r.probability === 'number' ? pct.toFixed(1) + '%' : 'N/A';
      html += '<div class="vf-row">' +
        '<div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:' + (i===0?'700':'500') + '" title="' + esc(r.model) + '">' +
        (i+1) + '. ' + esc(r.model) + '</div>' +
        '<div class="vf-track"><div class="vf-fill' + (i===0?' top':'') + '" style="width:' + pct.toFixed(1) + '%"></div></div>' +
        '<div style="text-align:right;font-variant-numeric:tabular-nums;color:' + (i===0?'var(--txt)':'var(--dim)') + '">' + pTxt + '</div>' +
        '</div>';
    });
    html += '</div>';
    html += '<div style="font-size:11px;color:var(--dim2);line-height:1.45">说明：置信度为 lmfpd 参考库内封闭集合的相对概率，同家族相邻模型（如 4-neon 与 4-hydrogen）建议开 2 轮交叉对比。</div>';
  }
  html += '</div>';
  box.innerHTML = html;
}

export function _vfRenderHistory(hist){
  const wrap = $('vfHistWrap'), list = $('vfHistList');
  if (!wrap || !list) return;
  if (!hist || !hist.length){
    wrap.style.display = 'none';
    return;
  }
  wrap.style.display = 'flex';
  list.innerHTML = '';
  hist.slice(0, 8).forEach(h => {
    const div = document.createElement('div');
    div.className = 'vf-hist-item';
    const pred = (h.analysis && (h.analysis.prediction || h.analysis.predictionName)) || (h.status === 'running' ? '检测中…' : '失败');
    const pct = (h.analysis && typeof h.analysis.probability === 'number') ? (' ' + (h.analysis.probability*100).toFixed(1) + '%') : '';
    const badge = (h.verdict && h.verdict.label) ? h.verdict.label : (h.status === 'running' ? '进行中' : h.status);
    div.innerHTML = '<div style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' +
      '<b>' + esc(h.targetLabel || h.requestedModel) + '</b> → <span style="color:var(--acc)">' + esc(pred + pct) + '</span></div>' +
      '<span class="vf-badge ' + esc((h.verdict && h.verdict.status) || 'info') + '">' + esc(badge) + '</span>';
    div.onclick = () => { _vfRenderRun(h); };
    list.appendChild(div);
  });
}

export async function _vfLoadMeta(){
  try{
    const r = await fetch('/api/verify-model/meta', {headers: hdrs()});
    const d = await r.json();
    if (d.builtAt && $('vfBankVer')){
      $('vfBankVer').textContent = 'lmfpd 指纹库 ' + String(d.builtAt).slice(0, 10);
    }
    const slSel = $('vfSlotSel');
    if (slSel && d.slots && Array.isArray(d.slots.slots)){
      const prev = slSel.value;
      slSel.innerHTML = '';
      d.slots.slots.forEach(s => {
        const o = document.createElement('option');
        o.value = s.id;
        o.textContent = (s.name || s.id) + ' · ' + (s.regionShort || s.lockedCountry || '');
        slSel.appendChild(o);
      });
      if (d.slots.activeSlot && [...slSel.options].some(x => x.value === d.slots.activeSlot)){
        slSel.value = d.slots.activeSlot;
      } else if (prev && [...slSel.options].some(x => x.value === prev)){
        slSel.value = prev;
      }
    }
    _vfRenderHistory(d.history || []);
    if (!_vfActiveRunId && d.history && d.history.length && !$('vfResultBox').innerHTML){
      _vfRenderRun(d.history[0]);
    }
  }catch(_e){}
}

export function _vfStopPoll(){
  if (_vfPollTimer){ clearInterval(_vfPollTimer); _vfPollTimer = null; }
}

export async function _vfPoll(rid){
  try{
    const r = await fetch('/api/verify-model/status?id=' + encodeURIComponent(rid), {headers: hdrs()});
    if (!r.ok){ _vfStopPoll(); return; }
    const d = await r.json();
    _vfRenderRun(d);
    if (d.status !== 'running'){
      _vfStopPoll();
      _vfActiveRunId = '';
      if ($('vfStartBtn')){ $('vfStartBtn').disabled = false; $('vfStartBtn').textContent = '🧬 重新验真'; }
      _vfLoadMeta();
    }
  }catch(_e){}
}

export async function openVerifyPanel(){
  $('verifyPanel').classList.add('on');
  _vfPopulateModels();
  await _vfLoadMeta();
}

const RELAY_FETCHED = {}; // index -> {models:[], q:''}

export function relayRender(){
  const box = $('relayBody');
  box.innerHTML = '';
  if (!RELAY.dirty || !RELAY.dirty.length){
    box.innerHTML = '<div style="color:var(--dim2);font-size:13px;' +
      'text-align:center;padding:20px">还没有上游，点下面添加。</div>';
    return;
  }
  RELAY.dirty.forEach((p, i) => {
    if (!Array.isArray(p.models)) p.models = [];
    const apiVal = p.api || (p.kind === 'anthropic' ? 'anthropic' : 'chat');
    const toolMode = p.toolMode || 'native';
    const visionOn = p.vision !== false;
    const shieldOn = p.trust !== 'trusted';
    const card = document.createElement('div');
    card.style.cssText = 'border:1px solid var(--line);border-radius:11px;' +
      'padding:11px 12px;background:var(--bg3);display:flex;' +
      'flex-direction:column;gap:8px';

    // 第 1 行：名称 + 协议选择 + 工具引擎选择（原生 / XML 零格式税引擎）+ 删除
    const r1 = document.createElement('div');
    r1.style.cssText = 'display:flex;gap:7px;align-items:center;flex-wrap:wrap';
    r1.innerHTML =
      '<input class="inp2" data-f="name" data-i="'+i+'" value="'+esc(p.name||'')+
      '" placeholder="上游名称" style="flex:1;min-width:110px">' +
      '<select class="inp2" data-f="api" data-i="'+i+'" style="width:auto">' +
      '<option value="chat"'+(apiVal==='chat'?' selected':'')+'>OpenAI · Chat (co)</option>' +
      '<option value="responses"'+(apiVal==='responses'?' selected':'')+'>OpenAI · Responses (re)</option>' +
      '<option value="anthropic"'+(apiVal==='anthropic'?' selected':'')+'>Anthropic · Messages</option>' +
      '</select>' +
      '<select class="inp2" data-f="toolMode" data-i="'+i+'" style="width:auto" title="纯文本/网页桥请选 XML 智能引擎">' +
      '<option value="native"'+(toolMode==='native'?' selected':'')+'>⚡ 原生工具</option>' +
      '<option value="xml"'+(toolMode==='xml'?' selected':'')+'>🧩 XML 智能引擎</option>' +
      '</select>' +
      '<span data-del="'+i+'" title="删除该上游" style="cursor:pointer;color:var(--err);' +
      'font-size:16px;padding:0 3px">✕</span>';
    card.appendChild(r1);
    if (p.health && p.health.reason){
      const healthLine = document.createElement('div');
      healthLine.style.cssText = 'font-size:12px;color:var(--dim);padding:2px 0';
      healthLine.textContent = (p.health.state === 'unavailable' ? '⚠ ' : 'ℹ ') +
        p.health.reason + '（不自动切换模型；可手动重新检测）';
      card.appendChild(healthLine);
    }

    // 第 2 行：Base URL & API Key
    [['base', p.base||'', 'API 地址（如 https://api.example.com）'],
     ['key', p._typedKey||'', p.keyHint ? ('已存 '+p.keyHint+'，留空不改') : 'API Key (sk-...)']].forEach(([f,v,ph]) => {
      const el = document.createElement('input');
      el.className = 'inp2'; el.dataset.f = f; el.dataset.i = i;
      el.value = v; el.placeholder = ph;
      card.appendChild(el);
    });

    // 第 3 行：图片模式开关 + 隐私护盾状态 + 上下文窗口 + 最大输出（DSHA 风格参数行）
    const r3 = document.createElement('div');
    r3.style.cssText = 'display:flex;gap:7px;align-items:center;flex-wrap:wrap;font-size:12px';
    r3.innerHTML =
      '<button type="button" data-vis="'+i+'" class="btn ghost sm" style="width:auto;padding:4px 9px;' +
      (visionOn ? 'border-color:var(--ok);color:var(--ok);background:rgba(61,220,151,.1)' : '') + '">' +
      (visionOn ? '🖼️ 图片模式：开' : '🖼️ 图片模式：关') + '</button>' +
      '<button type="button" data-trust="'+i+'" class="btn ghost sm" title="点击切换该上游是否经过本机可逆隐私替身与防偷钥匙安全闸" style="width:auto;padding:4px 9px;' +
      (shieldOn ? 'border-color:var(--ok);color:var(--ok);background:rgba(61,220,151,.1)' : 'border-color:var(--warn);color:var(--warn)') + '">' +
      (shieldOn ? '🛡️ 护盾：保护中' : '🔓 护盾：信任直通') + '</button>' +
      '<input class="inp2" type="number" min="0" step="1024" data-f="contextWindow" data-i="'+i+'" ' +
      'value="'+(p.contextWindow||'')+'" placeholder="上下文(如 200000)" style="flex:1;min-width:110px;font-size:12px">' +
      '<input class="inp2" type="number" min="0" step="1024" data-f="maxTokens" data-i="'+i+'" ' +
      'value="'+(p.maxTokens||'')+'" placeholder="最大输出(如 16384)" style="flex:1;min-width:110px;font-size:12px">';
    card.appendChild(r3);

    // 第 4 行：已选模型芯片（展示人类可读名称 + 描述提示，可逐个点 × 删除 + 手动添加）
    const mWrap = document.createElement('div');
    mWrap.style.cssText = 'display:flex;flex-direction:column;gap:6px;background:var(--bg);border:1px solid var(--line);border-radius:9px;padding:8px 9px';
    const fetched = RELAY_FETCHED[i];
    const metaOf = m => (p.modelMeta && p.modelMeta[m]) || (fetched && fetched.meta && fetched.meta[m]) || {};
    const labelOf = m => {
      const mm = metaOf(m);
      if (mm.name && mm.name !== m){
        return mm.description ? (mm.name + ' · ' + mm.description) : (mm.name + ' (' + m.slice(0, 6) + ')');
      }
      return m;
    };
    const chipsHtml = p.models.length
      ? p.models.map((m, mi) => {
          const mm = metaOf(m);
          const tip = mm.description ? (m + ' — ' + mm.description) : m;
          return '<span title="'+esc(tip)+'" style="display:inline-flex;align-items:center;gap:5px;background:var(--bg3);' +
            'border:1px solid var(--line2);border-radius:999px;padding:2px 8px;font-size:11.5px;font-family:ui-monospace,monospace">' +
            esc(labelOf(m)) + '<span data-rmm="'+i+':'+mi+'" style="cursor:pointer;color:var(--err);font-weight:700">×</span></span>';
        }).join('')
      : '<span style="font-size:11.5px;color:var(--dim2)">暂未选择模型，点下方「🔍 拉取模型」自动检测，或在右侧手动添加</span>';
    mWrap.innerHTML =
      '<div style="display:flex;flex-wrap:wrap;gap:5px;align-items:center">' + chipsHtml + '</div>' +
      '<div style="display:flex;gap:6px;align-items:center">' +
      '<input class="inp2" data-addinp="'+i+'" placeholder="手动加模型名（回车或点+，支持逗号批量）" style="flex:1;font-size:12px;padding:5px 8px">' +
      '<button type="button" class="btn ghost sm" data-addm="'+i+'" style="width:auto;padding:4px 9px">＋</button>' +
      '</div>';
    card.appendChild(mWrap);

    // 拉取到的候选模型勾选器
    if (fetched && Array.isArray(fetched.models) && fetched.models.length){
      const pick = document.createElement('div');
      pick.style.cssText = 'background:var(--bg2);border:1px solid var(--acc);border-radius:9px;padding:8px 9px;display:flex;flex-direction:column;gap:6px';
      const q = (fetched.q || '').trim().toLowerCase();
      const filtered = q ? fetched.models.filter(m => {
        const mm = metaOf(m);
        return (m + ' ' + (mm.name||'') + ' ' + (mm.description||'')).toLowerCase().includes(q);
      }) : fetched.models;
      const selectedSet = new Set(p.models);
      pick.innerHTML =
        '<div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">' +
        '<input class="inp2" data-fq="'+i+'" value="'+esc(fetched.q||'')+'" placeholder="🔍 搜索已检测到的 '+fetched.models.length+' 个模型（如 gemini / claude / gpt）" style="flex:1;min-width:140px;font-size:12px;padding:4px 8px">' +
        '<button type="button" class="btn ghost sm" data-fall="'+i+'" style="width:auto;padding:3px 8px">全选当前</button>' +
        '<button type="button" class="btn ghost sm" data-fclr="'+i+'" style="width:auto;padding:3px 8px">清空已选</button>' +
        '<button type="button" class="btn ghost sm" data-fclose="'+i+'" style="width:auto;padding:3px 8px">收起</button>' +
        '</div>' +
        '<div style="display:flex;flex-wrap:wrap;gap:5px;max-height:170px;overflow:auto">' +
        filtered.slice(0, 120).map(m => {
          const on = selectedSet.has(m);
          const mm = metaOf(m);
          const tip = mm.description ? (m + ' — ' + mm.description) : m;
          return '<button type="button" data-togm="'+i+'" data-m="'+esc(m)+'" title="'+esc(tip)+'" class="btn ghost sm" style="width:auto;padding:3px 8px;font-size:11.5px;font-family:ui-monospace,monospace;' +
            (on ? 'background:var(--acc);color:#fff;border-color:var(--acc)' : '') + '">' +
            (on ? '✓ ' : '+ ') + esc(labelOf(m)) + '</button>';
        }).join('') +
        (filtered.length > 120 ? ('<span style="font-size:11px;color:var(--dim2);padding:4px">还有 '+(filtered.length-120)+' 个，请输入关键词筛选…</span>') : '') +
        '</div>';
      card.appendChild(pick);
    }

    // 第 5 行：自动拉取模型 + 测通 + 通道保真探针 + 桥账号状态
    const act = document.createElement('div');
    act.style.cssText = 'display:flex;gap:7px;align-items:center;flex-wrap:wrap';
    act.innerHTML =
      '<button type="button" class="btn sm" data-fetch="'+i+'" style="width:auto;padding:5px 10px">🔍 拉取模型</button>' +
      '<button type="button" class="btn ghost sm" data-probe="'+i+'" style="width:auto;padding:5px 10px">测通</button>' +
      '<button type="button" class="btn ghost sm" data-fidelity="'+i+'" style="width:auto;padding:5px 10px" title="实测 XML 标签、尖括号与原始 URL 透传保真度">🧪 通道探针</button>' +
      ((toolMode === 'xml' || p.bridgeStats) ? '<button type="button" class="btn ghost sm" data-bstats="'+i+'" style="width:auto;padding:5px 10px">📊 桥状态</button>' : '') +
      '<span data-msg="'+i+'" style="font-size:12px;color:var(--dim2);word-break:break-all"></span>';
    card.appendChild(act);
    const diagBox = document.createElement('div');
    diagBox.dataset.diag = String(i);
    diagBox.style.cssText = 'display:none;background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px 10px;font-size:12px;line-height:1.55';
    card.appendChild(diagBox);
    box.appendChild(card);
  });

  box.querySelectorAll('[data-del]').forEach(el => {
    el.onclick = () => {
      relayCollect();
      const idx = +el.dataset.del;
      RELAY.dirty.splice(idx, 1);
      const nextF = {};
      Object.keys(RELAY_FETCHED).forEach(k => {
        const n = +k;
        if (n < idx) nextF[n] = RELAY_FETCHED[k];
        else if (n > idx) nextF[n - 1] = RELAY_FETCHED[k];
      });
      Object.keys(RELAY_FETCHED).forEach(k => delete RELAY_FETCHED[k]);
      Object.assign(RELAY_FETCHED, nextF);
      relayRender();
    };
  });
  box.querySelectorAll('[data-vis]').forEach(el => {
    el.onclick = () => {
      relayCollect();
      const i = +el.dataset.vis;
      RELAY.dirty[i].vision = (RELAY.dirty[i].vision === false);
      relayRender();
    };
  });
  box.querySelectorAll('[data-trust]').forEach(el => {
    el.onclick = () => {
      relayCollect();
      const i = +el.dataset.trust;
      RELAY.dirty[i].trust = (RELAY.dirty[i].trust === 'trusted') ? 'untrusted' : 'trusted';
      relayRender();
    };
  });
  box.querySelectorAll('[data-rmm]').forEach(el => {
    el.onclick = () => {
      relayCollect();
      const [i, mi] = el.dataset.rmm.split(':').map(Number);
      if (RELAY.dirty[i] && RELAY.dirty[i].models) RELAY.dirty[i].models.splice(mi, 1);
      relayRender();
    };
  });
  const addManualModel = (i) => {
    relayCollect();
    const inpEl = box.querySelector('[data-addinp="'+i+'"]');
    const raw = (inpEl && inpEl.value || '').trim();
    if (!raw) return;
    const p = RELAY.dirty[i];
    if (!Array.isArray(p.models)) p.models = [];
    raw.split(',').map(s => s.trim()).filter(Boolean).forEach(m => {
      if (!p.models.includes(m)) p.models.push(m);
    });
    relayRender();
  };
  box.querySelectorAll('[data-addm]').forEach(el => {
    el.onclick = () => addManualModel(+el.dataset.addm);
  });
  box.querySelectorAll('[data-addinp]').forEach(el => {
    el.onkeydown = e => { if (e.key === 'Enter'){ e.preventDefault(); addManualModel(+el.dataset.addinp); } };
  });
  box.querySelectorAll('[data-fq]').forEach(el => {
    el.oninput = () => {
      const i = +el.dataset.fq;
      const pos = el.selectionStart || el.value.length;
      if (RELAY_FETCHED[i]) RELAY_FETCHED[i].q = el.value;
      relayCollect();
      relayRender();
      const again = $('relayBody').querySelector('[data-fq="'+i+'"]');
      if (again){ again.focus(); again.setSelectionRange(pos, pos); }
    };
  });
  box.querySelectorAll('[data-togm]').forEach(el => {
    el.onclick = () => {
      relayCollect();
      const i = +el.dataset.togm, m = el.dataset.m;
      const p = RELAY.dirty[i];
      const idx = p.models.indexOf(m);
      if (idx >= 0) p.models.splice(idx, 1); else p.models.push(m);
      relayRender();
    };
  });
  box.querySelectorAll('[data-fall]').forEach(el => {
    el.onclick = () => {
      relayCollect();
      const i = +el.dataset.fall, f = RELAY_FETCHED[i], p = RELAY.dirty[i];
      if (!f || !p) return;
      const q = (f.q || '').trim().toLowerCase();
      const list = (q ? f.models.filter(m => m.toLowerCase().includes(q)) : f.models).slice(0, 60);
      list.forEach(m => { if (!p.models.includes(m)) p.models.push(m); });
      relayRender();
    };
  });
  box.querySelectorAll('[data-fclr]').forEach(el => {
    el.onclick = () => {
      relayCollect();
      const i = +el.dataset.fclr;
      if (RELAY.dirty[i]) RELAY.dirty[i].models = [];
      relayRender();
    };
  });
  box.querySelectorAll('[data-fclose]').forEach(el => {
    el.onclick = () => { delete RELAY_FETCHED[+el.dataset.fclose]; relayRender(); };
  });
  box.querySelectorAll('[data-fetch]').forEach(el => {
    el.onclick = async () => {
      relayCollect();
      const i = +el.dataset.fetch, p = RELAY.dirty[i];
      const msg = box.querySelector('[data-msg="'+i+'"]');
      if (!p.base){ msg.textContent = '请先填 API 地址'; msg.style.color = 'var(--err)'; return; }
      el.disabled = true; msg.textContent = '正在拉取模型列表…'; msg.style.color = 'var(--warn)';
      try{
        const r = await fetch('/api/providers/models', {method:'POST', headers:hdrs(),
          body: JSON.stringify({id: p.id, base: p.base, key: p.key || '', api: p.api || 'chat'})});
        const c = await r.json();
        if (c.ok && Array.isArray(c.models) && c.models.length){
          RELAY_FETCHED[i] = {models: c.models, q: '', meta: c.meta || {}};
          if (c.meta && Object.keys(c.meta).length){
            p.modelMeta = Object.assign({}, p.modelMeta || {}, c.meta);
          }
          if (c.isBridge){
            p.bridgeStats = true;
            if (!p.toolMode || p.toolMode === 'native') p.toolMode = 'xml';
          }
          let autoPicked = false;
          if ((!p.models || !p.models.length) && (c.isBridge || c.models.length <= 12)){
            p.models = c.models.slice();
            autoPicked = true;
          }
          relayRender();
          const msg2 = $('relayBody').querySelector('[data-msg="'+i+'"]');
          if (msg2){
            msg2.textContent = '✓ ' + c.message + (autoPicked
              ? (c.isBridge ? '（已自动勾选全部模型并启用 XML 智能引擎，点底部「保存」即生效）' : '（已自动勾选全部模型，点底部「保存」即生效）')
              : '（请点击勾选需要保留的模型，再点底部保存）');
            msg2.style.color = 'var(--ok)';
          }
        } else {
          msg.textContent = '✕ ' + (c.message || c.error || '拉取失败');
          msg.style.color = 'var(--err)';
        }
      }catch(e){ msg.textContent = '✕ ' + e.message; msg.style.color = 'var(--err)'; }
      finally{ el.disabled = false; }
    };
  });
  box.querySelectorAll('[data-probe]').forEach(el => {
    el.onclick = async () => {
      relayCollect();
      const i = +el.dataset.probe, p = RELAY.dirty[i];
      const msg = box.querySelector('[data-msg="'+i+'"]');
      if (!p.base){ msg.textContent = '请先填 API 地址'; msg.style.color = 'var(--err)'; return; }
      if (!p.models || !p.models.length){ msg.textContent = '请先拉取并勾选至少 1 个模型'; msg.style.color = 'var(--err)'; return; }
      msg.textContent = '测试中（' + p.models[0] + '）…'; msg.style.color = 'var(--warn)';
      try{
        const r = await fetch('/api/providers/probe', {method:'POST',
          headers:hdrs(), body:JSON.stringify({
            id: p.id, base: p.base, key: p.key || '', api: p.api || 'chat', model: p.models[0]
          })});
        const c = await r.json();
        msg.textContent = (c.ok?'✓ ':'✕ ') + (c.message||c.error||'');
        msg.style.color = c.ok ? 'var(--ok)' : 'var(--err)';
      }catch(e){ msg.textContent='✕ '+e.message; msg.style.color='var(--err)'; }
    };
  });
  box.querySelectorAll('[data-fidelity]').forEach(el => {
    el.onclick = async () => {
      relayCollect();
      const i = +el.dataset.fidelity, p = RELAY.dirty[i];
      const msg = box.querySelector('[data-msg="'+i+'"]');
      const diag = box.querySelector('[data-diag="'+i+'"]');
      if (!p.base || !(p.models && p.models.length)){
        msg.textContent = '请先填地址并选至少 1 个模型'; msg.style.color = 'var(--err)'; return;
      }
      el.disabled = true; msg.textContent = '正在执行 XML/URL 通道保真探针…'; msg.style.color = 'var(--warn)';
      try{
        const r = await fetch('/api/providers/fidelity', {method:'POST', headers:hdrs(),
          body: JSON.stringify({id: p.id, base: p.base, key: p.key || '', api: p.api || 'chat', model: p.models[0]})});
        const c = await r.json();
        msg.textContent = (c.ok ? '✓ 探针通过' : '⚠ 需留意') + ' (' + (c.latency_ms||0) + 'ms)';
        msg.style.color = c.ok ? 'var(--ok)' : 'var(--warn)';
        if (diag){
          diag.style.display = 'block';
          diag.innerHTML =
            '<div><b>通道保真报告</b> · XML调用: ' + (c.xml_ok?'✅':'❌') +
            ' · 尖括号保真: ' + (c.angle_ok?'✅':'❌') +
            ' · 原始URL: ' + (c.url_raw ? '✅' : (c.url_healed ? '🛡️已自动还原' : '❌')) + '</div>' +
            '<div style="color:var(--dim);margin-top:3px">' + esc(c.advice || c.error || '') + '</div>' +
            (c.sample ? '<pre style="margin:5px 0 0;padding:6px;background:var(--bg2);border-radius:6px;white-space:pre-wrap;font-size:11px">' + esc(c.sample) + '</pre>' : '');
        }
      }catch(e){ msg.textContent = '✕ ' + e.message; msg.style.color = 'var(--err)'; }
      finally{ el.disabled = false; }
    };
  });
  box.querySelectorAll('[data-bstats]').forEach(el => {
    el.onclick = async () => {
      relayCollect();
      const i = +el.dataset.bstats, p = RELAY.dirty[i];
      const msg = box.querySelector('[data-msg="'+i+'"]');
      const diag = box.querySelector('[data-diag="'+i+'"]');
      el.disabled = true; msg.textContent = '读取桥账号池状态…'; msg.style.color = 'var(--warn)';
      try{
        const r = await fetch('/api/providers/bridge-stats', {method:'POST', headers:hdrs(),
          body: JSON.stringify({id: p.id, base: p.base, key: p.key || ''})});
        const c = await r.json();
        if (!c.ok){
          msg.textContent = '✕ ' + (c.error || '无法读取'); msg.style.color = 'var(--err)';
        } else {
          msg.textContent = '✓ 可用 ' + c.ready_count + ' / ' + c.total_count + ' 个账号';
          msg.style.color = c.ready_count > 0 ? 'var(--ok)' : 'var(--err)';
          if (diag){
            diag.style.display = 'block';
            diag.innerHTML = '<div><b>桥账号池实时状态</b>（排队中: ' + (c.pending||0) + '）</div>' +
              '<div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:6px">' +
              (c.accounts||[]).map(a => {
                const col = a.ready ? 'var(--ok)' : (a.disabled ? 'var(--err)' : 'var(--warn)');
                const st = a.ready ? (a.busy ? '使用中' : '就绪') : (a.disabled ? '失效/需重登' : (a.cooldown_s > 0 ? ('冷却 ' + a.cooldown_s + 's') : '未就绪'));
                return '<div style="padding:5px 8px;border-radius:8px;border:1px solid var(--line2);background:var(--bg2)">' +
                  '<b>' + esc(a.name) + '</b> <span style="color:'+col+'">' + st + '</span>' +
                  '<div style="font-size:11px;color:var(--dim2)">今日请求: ' + (a.attempts_today||0) + (a.last_error ? (' · ' + esc(a.last_error)) : '') + '</div></div>';
              }).join('') + '</div>';
          }
        }
      }catch(e){ msg.textContent = '✕ ' + e.message; msg.style.color = 'var(--err)'; }
      finally{ el.disabled = false; }
    };
  });
}
export function relayCollect(){
  $('relayBody').querySelectorAll('[data-f]').forEach(el => {
    const i = +el.dataset.i, f = el.dataset.f, p = RELAY.dirty[i];
    if (!p) return;
    if (f === 'key'){
      const v = el.value.trim();
      p._typedKey = v;
      if (v) p.key = v;
    } else if (f === 'api'){
      p.api = el.value;
      p.kind = (el.value === 'anthropic') ? 'anthropic' : 'openai';
    } else if (f === 'contextWindow' || f === 'maxTokens'){
      p[f] = Math.max(0, parseInt(el.value, 10) || 0);
    } else {
      p[f] = el.value.trim();
    }
  });
}

/**
 * Mounts 6-slot country-locked account management & Google OAuth login controls
 * inside the Settings panel.
 */
export function mountAccountSlotsAndLogin(opts) {
  const openSettings = (opts && opts.onRefreshSettings) || (() => {});
  function stopOauthPoll(){
    if (window._oauthPollTimer){ clearInterval(window._oauthPollTimer); window._oauthPollTimer = null; }
  }
  function setAcctBtnsBusy(busy){
    ['acctSwitchBtn','acctAuthBtn','acctLogoutBtn','acctRetryBtn'].forEach(id => {
      const el = $(id); if (el) el.disabled = !!busy;
    });
  }
  function applyLoginResult(c, silent){
    if (c.tier) store.TIER = c.tier;
    if (c.projectId) store.ACCT_INFO.projectId = c.projectId;
    if (c.email !== undefined) store.ACCT_INFO.email = c.email || '';
    if (c.verifyUrl !== undefined) store.ACCT_INFO.verifyUrl = c.verifyUrl || '';
    if (c.slotsInfo && Array.isArray(c.slotsInfo.slots)){
      store.ACCT_INFO.slotsInfo = c.slotsInfo;
    } else if (c.done){
      store.ACCT_INFO.slotsInfo = null;
    }
    store.ACCT_INFO.loginActive = Boolean(c.active);
    store.ACCT_INFO.loginRunId = c.active ? (c.runId || 0) : 0;
    store.ACCT_INFO.authUrl = c.active ? (c.authUrl || '') : '';
    store.ACCT_INFO.loginError = c.done ? '' : (c.error || '');
    if (Array.isArray(c.models) && c.models.length) fillModels(c.models);
    renderAcctCard();
    if (c.done){
      stopOauthPoll();
      toast(c.verifyUrl
        ? '⚠️ 已切换账号，但 Google 要求先完成账号验证（见设置页黄色按钮）'
        : ('✅ 登录完成' + (c.email ? ('：' + c.email) : '')));
      try{ loadQuota(true); }catch(e){}
      openSettings();
      return true;
    }
    if (!c.active && c.error){
      stopOauthPoll();
      if (!silent) toast('登录未成功：' + c.error);
      openSettings();
      return true;
    }
    return false;
  }
  function startOauthPoll(){
    stopOauthPoll();
    window._oauthPollTimer = setInterval(async () => {
      if (!$('setPanel').classList.contains('on')){ stopOauthPoll(); return; }
      try{
        const r = await fetch('/api/account/login_status', {headers:hdrs()});
        const c = await r.json();
        const needReopen = (c.authUrl && c.authUrl !== store.ACCT_INFO.authUrl);
        if (applyLoginResult(c, true)) return;
        if (!c.active){
          stopOauthPoll();
        } else if (needReopen){
          stopOauthPoll();
          openSettings();
        }
      }catch(e){}
    }, 2500);
  }
  async function startAccountAuth(methodId, logoutFirst){
    if (window._acctBusy) return;
    window._acctBusy = true;
    setAcctBtnsBusy(true);
    toast(logoutFirst ? '正在退出旧账号并生成 Google 登录链接…' : ('正在发起认证（' + methodId + '）…'));
    try{
      const r = await fetch('/api/account/auth', {method:'POST', headers:hdrs(),
        body: JSON.stringify({methodId, logoutFirst: !!logoutFirst})});
      const c = await r.json();
      if (c.error && !c.active) throw new Error(c.error);
      if (logoutFirst){ store.TIER = {}; store.ACCT_INFO.email = ''; }
      store.ACCT_INFO.loginError = '';
      if (!applyLoginResult(c, false)){
        openSettings();
        if (c.active && !c.authUrl) startOauthPoll();
        toast(c.authUrl ? '已生成新链接（会话 #' + (c.runId||'') + '）：点①打开选号→复制授权码→贴回③' : '已启动官方登录，正在获取授权链接…');
      }
    }catch(e){
      store.ACCT_INFO.loginActive = false; store.ACCT_INFO.authUrl = ''; store.ACCT_INFO.loginRunId = 0;
      store.ACCT_INFO.loginError = e.message;
      toast('发起登录失败：' + e.message);
      openSettings();
    }finally{
      window._acctBusy = false;
      setAcctBtnsBusy(false);
    }
  }
  $('acctLogoutBtn').onclick = async () => {
    if (window._acctBusy) return;
    if (!confirm('确认退出当前 Antigravity 账号？退出后需重新登录才能继续使用 Gemini 通道。')) return;
    stopOauthPoll();
    window._acctBusy = true;
    setAcctBtnsBusy(true);
    toast('正在退出账号…');
    try{
      const r = await fetch('/api/account/logout', {method:'POST', headers:hdrs(), body:'{}'});
      const c = await r.json();
      if (c.error) throw new Error(c.error);
      store.TIER = {}; store.ACCT_INFO.email = ''; store.ACCT_INFO.authUrl = '';
      store.ACCT_INFO.slotsInfo = (c.slotsInfo && Array.isArray(c.slotsInfo.slots)) ? c.slotsInfo : null;
      store.ACCT_INFO.loginActive = false; store.ACCT_INFO.loginRunId = 0; store.ACCT_INFO.loginError = '';
      store._acpLoggedOut = true;
      fillModels([], {forceClear: true});
      renderAcctCard();
      toast('已退出当前账号，可点击「切换 Google 账号」登录新账号');
      openSettings();
    }catch(e){ toast('退出失败：' + e.message); }
    finally{ window._acctBusy = false; setAcctBtnsBusy(false); }
  };
  $('acctSwitchBtn').onclick = async () => {
    if (!confirm('确认退出当前账号并立即生成新的 Google 登录链接？')) return;
    await startAccountAuth('oauth-personal', true);
  };
  if ($('acctRetryBtn')){
    $('acctRetryBtn').onclick = async () => {
      await startAccountAuth('oauth-personal', true);
    };
  }
  $('acctAuthBtn').onclick = async () => {
    const methodId = $('authMethSel').value || 'oauth-personal';
    await startAccountAuth(methodId, false);
  };
  function showSlotDangerSignal(msg, title){
    const banner = $('slotDangerBanner');
    if (banner){
      banner.style.display = 'block';
      banner.innerHTML = '<div>' + esc(msg) + '</div>';
      banner.animate([
        {transform:'translateX(0)'},{transform:'translateX(-6px)'},{transform:'translateX(6px)'},
        {transform:'translateX(-4px)'},{transform:'translateX(4px)'},{transform:'translateX(0)'}
      ], {duration: 360});
    }
    // 同步拉起页面顶部全局红条，防止关闭设置后忽略风险
    let gbar = document.getElementById('globalCountryAlertBar');
    if (!gbar){
      gbar = document.createElement('div');
      gbar.id = 'globalCountryAlertBar';
      gbar.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:99999;background:#b91c1c;color:#fff;padding:10px 14px;font-size:13px;font-weight:700;display:flex;align-items:center;justify-content:space-between;gap:10px;box-shadow:0 4px 16px rgba(185,28,28,.55);border-bottom:2px solid #fca5a5';
      document.body.appendChild(gbar);
    }
    gbar.innerHTML = '<span style="line-height:1.4">' + esc(msg) + '</span>' +
      '<button type="button" style="background:rgba(255,255,255,.2);border:1px solid #fff;color:#fff;border-radius:6px;padding:3px 10px;cursor:pointer;white-space:nowrap;font-weight:700" onclick="this.parentElement.remove()">我已知晓</button>';
    // 强弹窗提醒（无法忽略）
    alert((title || '🚨 高危跨国 IP 拦截警报') + '\n\n' + msg);
  }
  function syncGlobalCountryAlert(activeAlert){
    const banner = $('slotDangerBanner');
    const existing = document.getElementById('globalCountryAlertBar');
    if (activeAlert && activeAlert.message){
      if (banner){
        banner.style.display = 'block';
        banner.innerHTML = '<div>' + esc(activeAlert.message) + '</div>';
      }
      if (!existing){
        const gbar = document.createElement('div');
        gbar.id = 'globalCountryAlertBar';
        gbar.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:99999;background:#b91c1c;color:#fff;padding:10px 14px;font-size:13px;font-weight:700;display:flex;align-items:center;justify-content:space-between;gap:10px;box-shadow:0 4px 16px rgba(185,28,28,.55);border-bottom:2px solid #fca5a5';
        gbar.innerHTML = '<span style="line-height:1.4">' + esc(activeAlert.message) + '</span>' +
          '<button type="button" style="background:rgba(255,255,255,.2);border:1px solid #fff;color:#fff;border-radius:6px;padding:3px 10px;cursor:pointer;white-space:nowrap;font-weight:700" onclick="this.parentElement.remove()">知道了</button>';
        document.body.appendChild(gbar);
      }
    } else {
      if (banner) banner.style.display = 'none';
      if (existing) existing.remove();
    }
  }
  async function renderAgySlots(info){
    const list = $('agySlotsList');
    if (!list) return;
    if (!info){
      try{
        const sr = await fetch('/api/account/slots', {headers: hdrs()});
        info = await sr.json();
        if (info && Array.isArray(info.slots)) store.ACCT_INFO.slotsInfo = info;
      }catch(e){
        list.innerHTML = '<div style="font-size:11.5px;color:var(--dim2)">加载槽位失败</div>';
        return;
      }
    }
    const slots = (info && info.slots) || [];
    const regions = (info && info.regions) || [
      {id:'direct', country:'US', countryLabel:'🇺🇸 美国', label:'🇺🇸 盐湖城本机 (144.225.45.5)'},
      {id:'jp', country:'JP', countryLabel:'🇯🇵 日本', label:'🇯🇵 日本东京 (104.233.167.148)'}
    ];
    syncGlobalCountryAlert(info && info.activeAlert);
    const activeObj = slots.find(x => x.active) || slots[0];
    if ($('slotMetaBadge') && activeObj){
      $('slotMetaBadge').textContent = '🔒 ' + (activeObj.lockedCountryLabel || '') + ' · ' + activeObj.regionLabel + (activeObj.installationIdShort ? (' · 指纹 ' + activeObj.installationIdShort) : '') + (info.cooldownLeft > 0 ? (' · 切号冷却 ' + info.cooldownLeft + 's') : '');
    }
    list.innerHTML = slots.map(s => {
      const lockedC = s.lockedCountry || 'US';
      const lockedLbl = s.lockedCountryLabel || (lockedC === 'JP' ? '🇯🇵 日本' : '🇺🇸 美国');
      const hasAlert = !!(s.countryAlert && s.countryAlert.message);
      const regOpts = regions.map(r => {
        const mismatch = r.country && r.country !== lockedC;
        const lbl = mismatch ? ('⛔ [跨国禁止] ' + r.label) : r.label;
        return '<option value="'+esc(r.id)+'" data-country="'+esc(r.country || '')+'"'+(s.region===r.id?' selected':'')+'>'+esc(lbl)+'</option>';
      }).join('');
      const stTxt = s.loggedIn ? ('📧 ' + (s.email || '已登录')) : '⚪ 未登录（切换后点「绑定账号」登录）';
      const lockBg = lockedC === 'JP' ? 'background:rgba(244,63,94,.14);color:#fda4af;border:1px solid rgba(244,63,94,.38)' : 'background:rgba(59,130,246,.16);color:#93c5fd;border:1px solid rgba(59,130,246,.42)';
      const actBorder = hasAlert
        ? 'border:2px solid #ef4444;background:rgba(239,68,68,.12)'
        : (s.active ? 'border:1px solid var(--acc);background:rgba(99,102,241,.07)' : 'border:1px solid var(--line);background:var(--bg)');
      return '<div style="'+actBorder+';border-radius:10px;padding:8px 10px;display:flex;flex-direction:column;gap:6px">' +
        '<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap">' +
        '<div style="min-width:0;flex:1">' +
        '<div style="font-size:12.5px;font-weight:600;display:flex;align-items:center;gap:5px;flex-wrap:wrap">' +
        '<span>' + esc(s.name) + '</span>' +
        '<span style="font-size:10px;padding:1px 6px;border-radius:999px;font-weight:700;'+lockBg+'">🔒 仅限 ' + esc(lockedLbl) + '</span>' +
        (s.active ? '<span style="font-size:10.5px;color:var(--ok);font-weight:600">● 使用中</span>' : '') +
        '<span style="font-size:10.5px;color:var(--dim2);font-family:monospace">ID:' + esc(s.installationIdShort || '----') + '</span></div>' +
        '<div style="font-size:11.5px;color:'+(s.loggedIn?'var(--acc)':'var(--dim2)')+';word-break:break-all;margin-top:2px">' + esc(stTxt) + '</div>' +
        (hasAlert ? '<div style="margin-top:4px;font-size:11.5px;color:#fca5a5;font-weight:700">' + esc(s.countryAlert.message) + '</div>' : '') +
        '</div>' +
        '<div style="display:flex;gap:5px;align-items:center;flex-wrap:wrap">' +
        (s.active
          ? (!s.loggedIn ? '<button class="btn sm slot-bind-btn" data-id="'+esc(s.id)+'" style="width:auto">🔑 绑定账号</button>' : '')
          : '<button class="btn sm slot-sw-btn" data-id="'+esc(s.id)+'" style="width:auto">切换</button>') +
        (!s.active && s.id !== 'slot-1' ? '<button class="btn ghost sm slot-del-btn" data-id="'+esc(s.id)+'" style="width:auto;padding:4px 7px;color:var(--dim2)">删</button>' : '') +
        '</div></div>' +
        '<div style="display:flex;align-items:center;gap:6px">' +
        '<span style="font-size:11px;color:var(--dim2);white-space:nowrap">固定出口：</span>' +
        '<select class="inp2 slot-reg-sel" data-id="'+esc(s.id)+'" data-prev="'+esc(s.region)+'" data-locked="'+esc(lockedC)+'" data-locked-label="'+esc(lockedLbl)+'" data-name="'+esc(s.name)+'" style="flex:1;padding:4px 8px;font-size:11.5px">' + regOpts + '</select>' +
        '</div></div>';
    }).join('');
    list.querySelectorAll('.slot-reg-sel').forEach(sel => {
      sel.onchange = async () => {
        const sid = sel.dataset.id, reg = sel.value, prev = sel.dataset.prev;
        const lockedC = sel.dataset.locked, lockedLbl = sel.dataset.lockedLabel, sname = sel.dataset.name;
        const opt = sel.options[sel.selectedIndex];
        const targetC = opt && opt.dataset ? opt.dataset.country : '';
        if (targetC && lockedC && targetC !== lockedC){
          sel.value = prev;
          const warnMsg = '🚨 跨国 IP 冲突拦截！「' + sname + '」已硬锁定仅限【' + lockedLbl + '】IP，严禁切换到其他国家出口！请换用对应国家的槽位，防止 Google 封号。';
          showSlotDangerSignal(warnMsg, '🚨 严禁跨国混用 IP！');
          return;
        }
        sel.disabled = true;
        toast('正在更新槽位出口地区…');
        try{
          const r = await fetch('/api/account/slots/config', {method:'POST', headers:hdrs(), body: JSON.stringify({slotId: sid, region: reg})});
          const c = await r.json();
          if (r.status === 409){
            sel.value = prev;
            showSlotDangerSignal(c.error || '🚨 跨国 IP 冲突拦截！', '🚨 严禁跨国混用 IP！');
            if (c.slotsInfo) renderAgySlots(c.slotsInfo);
            return;
          }
          if (!r.ok || c.error) throw new Error(c.error || ('HTTP ' + r.status));
          if (c.slotsInfo){
            store.ACCT_INFO.slotsInfo = c.slotsInfo;
            const cur = (c.slotsInfo.slots || []).find(x => x.active);
            if (cur){ store.ACCT_INFO.region = cur.region; store.ACCT_INFO.regionLabel = cur.regionLabel; store.ACCT_INFO.regionShort = cur.regionShort; }
          }
          renderAcctCard();
          renderAgySlots(c.slotsInfo);
          toast(c.restarted ? '✅ 同国出口已切换并平滑重启 ACP 生效' : '✅ 已保存该槽位出口');
        }catch(e){
          sel.value = prev;
          toast('修改地区失败：' + e.message);
          renderAgySlots();
        }finally{ sel.disabled = false; }
      };
    });
    list.querySelectorAll('.slot-sw-btn').forEach(btn => {
      btn.onclick = async () => {
        const sid = btn.dataset.id;
        const doSwitch = async (force) => {
          btn.disabled = true;
          toast('正在切换独立指纹槽位并重启 ACP…');
          try{
            const r = await fetch('/api/account/slots/switch', {method:'POST', headers:hdrs(), body: JSON.stringify({slotId: sid, force: !!force})});
            const c = await r.json();
            if (r.status === 409){
              showSlotDangerSignal(c.error || '🚨 目标槽位存在国家/代理异常，已阻止切换防封号！', '🚨 槽位异常拦截');
              if (c.slotsInfo) renderAgySlots(c.slotsInfo);
              return;
            }
            if (r.status === 429 && c.cooldownLeft){
              if (confirm((c.error || '切号冷却中') + '\n\n强烈建议等待冷却结束以防风控。确定要强制立即切换吗？')){
                return await doSwitch(true);
              }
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
            store.ACCT_INFO.slotsInfo = c.slotsInfo;
            store.TIER = c.tier || {};
            if (Array.isArray(c.models)) fillModels(c.models);
            renderAcctCard();
            try{ loadQuota(true); }catch(e){}
            toast('✅ 已切换到 ' + (c.slotName || sid) + '（' + (c.regionShort || '') + '）');
            openSettings();
          }catch(e){
            toast('切换槽位失败：' + e.message);
          }finally{ btn.disabled = false; }
        };
        await doSwitch(false);
      };
    });
    list.querySelectorAll('.slot-bind-btn').forEach(btn => {
      btn.onclick = async () => {
        await startAccountAuth('oauth-personal', false);
      };
    });
    list.querySelectorAll('.slot-del-btn').forEach(btn => {
      btn.onclick = async () => {
        const sid = btn.dataset.id;
        if (!confirm('确认删除槽位 ' + sid + '？（仅从列表移除，不会动默认主力号）')) return;
        try{
          const r = await fetch('/api/account/slots/delete', {method:'POST', headers:hdrs(), body: JSON.stringify({slotId: sid})});
          const c = await r.json();
          if (!r.ok || c.error) throw new Error(c.error || ('HTTP ' + r.status));
          store.ACCT_INFO.slotsInfo = c.slotsInfo;
          renderAgySlots(c.slotsInfo);
          toast('已删除槽位 ' + sid);
        }catch(e){ toast('删除失败：' + e.message); }
      };
    });
  }
  if ($('slotAddBtn')){
    $('slotAddBtn').onclick = async () => {
      const cIn = prompt('该新槽位要永久锁定哪个国家 IP？\n输入 US（仅限🇺🇸美国 IP）或 JP（仅限🇯🇵日本 IP）：', 'US');
      if (cIn === null) return;
      const cc = cIn.trim().toUpperCase();
      if (cc !== 'US' && cc !== 'JP'){
        showSlotDangerSignal('国家代码无效（仅支持 US 或 JP），已取消创建，防止未锁国家的槽位混用 IP！', '⚠️ 请指定锁定国家');
        return;
      }
      const defNm = '槽位 ' + (((store.ACCT_INFO && store.ACCT_INFO.slotsInfo && store.ACCT_INFO.slotsInfo.slots) || []).length + 1) + ' · ' + (cc === 'JP' ? '日本备用' : '美国备用');
      const nm = prompt('给新独立指纹槽位起个名字：', defNm);
      if (nm === null) return;
      try{
        const r = await fetch('/api/account/slots/create', {method:'POST', headers:hdrs(), body: JSON.stringify({name: nm.trim() || defNm, lockedCountry: cc})});
        const c = await r.json();
        if (!r.ok || c.error) throw new Error(c.error || ('HTTP ' + r.status));
        store.ACCT_INFO.slotsInfo = c.slotsInfo;
        renderAgySlots(c.slotsInfo);
        toast('✅ 已新建独立指纹槽位（永久锁定 ' + (cc === 'JP' ? '🇯🇵 日本' : '🇺🇸 美国') + '）');
      }catch(e){ toast('新建失败：' + e.message); }
    };
  }
  renderAgySlots(store.ACCT_INFO && store.ACCT_INFO.slotsInfo);
  if (store.ACCT_INFO && store.ACCT_INFO.slotsInfo){
    fetch('/api/account/slots', {headers: hdrs()}).then(r => r.json()).then(fresh => {
      if (fresh && Array.isArray(fresh.slots) && $('setPanel').classList.contains('on')){
        store.ACCT_INFO.slotsInfo = fresh;
        const cur = fresh.slots.find(x => x.active);
        if (cur){
          store.ACCT_INFO.slotId = cur.id;
          store.ACCT_INFO.slotName = cur.name;
          store.ACCT_INFO.region = cur.region;
          store.ACCT_INFO.regionLabel = cur.regionLabel;
          store.ACCT_INFO.regionShort = cur.regionShort;
          store.ACCT_INFO.installationIdShort = cur.installationIdShort || '';
          if (cur.loggedIn && cur.email && !store.ACCT_INFO.email) store.ACCT_INFO.email = cur.email;
        }
        renderAgySlots(fresh);
      }
    }).catch(() => {});
  }
  if ($('oauthCopyBtn')){
    $('oauthCopyBtn').onclick = async () => {
      try{
        await navigator.clipboard.writeText(store.ACCT_INFO.authUrl || '');
        toast('已复制 Google 登录链接');
      }catch(e){
        prompt('请手动复制 Google 登录链接：', store.ACCT_INFO.authUrl || '');
      }
    };
  }
  if ($('oauthCancelBtn')){
    $('oauthCancelBtn').onclick = async () => {
      stopOauthPoll();
      try{ await fetch('/api/account/login_cancel', {method:'POST', headers:hdrs(), body:'{}'}); }catch(e){}
      store.ACCT_INFO.authUrl = ''; store.ACCT_INFO.loginActive = false; store.ACCT_INFO.loginRunId = 0; store.ACCT_INFO.loginError = '';
      toast('已取消登录流程');
      openSettings();
    };
  }
  async function submitOauthCode(rawCode){
    const codeVal = (rawCode !== undefined ? rawCode : (($('oauthCbInp') && $('oauthCbInp').value) || '')).trim();
    if (!codeVal){ toast('请先粘贴 Google 页面显示的 4/0A... 授权码'); return; }
    const st = $('oauthPollStat');
    const btn = $('oauthCbBtn');
    const pbtn = $('oauthPasteBtn');
    if (btn) btn.disabled = true;
    if (pbtn) pbtn.disabled = true;
    if (st) st.textContent = '⏳ 正在向 Google 验证授权码并重启 ACP（约 3~10 秒）…';
    toast('正在提交授权码完成登录…');
    try{
      const r = await fetch('/api/account/callback', {method:'POST', headers:hdrs(),
        body: JSON.stringify({input: codeVal, runId: store.ACCT_INFO.loginRunId || 0})});
      const c = await r.json();
      if (!r.ok){
        if (c.login) applyLoginResult(c.login, true);
        throw new Error(c.error || ('请求失败 HTTP ' + r.status));
      }
      if (!applyLoginResult(c, false)){
        if (c.active){
          if (st) st.textContent = '⏳ ' + (c.detail || '已提交，正在等待 ACP 重启完成…');
          startOauthPoll();
        } else {
          store.ACCT_INFO.loginActive = false; store.ACCT_INFO.authUrl = ''; store.ACCT_INFO.loginRunId = 0;
          store.ACCT_INFO.loginError = c.error || '登录未完成，请重新生成链接';
          openSettings();
        }
      }
    }catch(e){
      if (!store.ACCT_INFO.loginActive){
        store.ACCT_INFO.authUrl = ''; store.ACCT_INFO.loginRunId = 0;
        store.ACCT_INFO.loginError = e.message;
        toast('登录失败：' + e.message);
        openSettings();
      } else {
        if (st) st.textContent = '⚠️ ' + e.message;
        toast('提交失败：' + e.message);
      }
    }finally{
      if (btn) btn.disabled = false;
      if (pbtn) pbtn.disabled = false;
    }
  }
  if ($('oauthCbBtn')){
    $('oauthCbBtn').onclick = () => submitOauthCode();
  }
  if ($('oauthCbInp')){
    $('oauthCbInp').onkeydown = e => { if (e.key === 'Enter'){ e.preventDefault(); submitOauthCode(); } };
  }
  if ($('oauthPasteBtn')){
    $('oauthPasteBtn').onclick = async () => {
      try{
        const txt = (await navigator.clipboard.readText() || '').trim();
        if (!txt){ toast('剪贴板为空，请先在 Google 页面点「复制到剪贴板」'); return; }
        if ($('oauthCbInp')) $('oauthCbInp').value = txt;
        await submitOauthCode(txt);
      }catch(e){
        toast('浏览器限制自动读取剪贴板，请在输入框长按粘贴后点「确认登录」');
        if ($('oauthCbInp')) $('oauthCbInp').focus();
      }
    };
  }
  if (store.ACCT_INFO && store.ACCT_INFO.verifyUrl && $('setVfySlot')){
    $('setVfySlot').appendChild(makeVerifyBanner(store.ACCT_INFO.verifyUrl));
  }
  // 仅在尚未拿到登录链接时自动轮询，拿到链接后静待用户粘贴提交，避免干扰输入
  if (store.ACCT_INFO && store.ACCT_INFO.loginActive && !store.ACCT_INFO.authUrl) startOauthPoll();
}

let _providersInit = false;
export function initProvidersModal() {
  if (_providersInit) return;
  _providersInit = true;
if ($('verifyModelBtn')) $('verifyModelBtn').onclick = openVerifyPanel;
if ($('vfModelSel')) $('vfModelSel').onchange = _vfSyncSlotVis;
if ($('vfStartBtn')) $('vfStartBtn').onclick = async () => {
  const btn = $('vfStartBtn');
  const ms = $('vfModelSel');
  const mv = (ms && ms.value) || '';
  const ml = (ms && ms.selectedOptions && ms.selectedOptions[0]) ? ms.selectedOptions[0].textContent : '';
  const slot = ($('vfSlotSel') && $('vfSlotSel').value) || '';
  const rounds = parseInt(($('vfRoundsSel') && $('vfRoundsSel').value) || '1', 10) || 1;
  btn.disabled = true;
  btn.textContent = '⏳ 采样验真中…';
  _vfStopPoll();
  try{
    const r = await fetch('/api/verify-model/start', {
      method: 'POST',
      headers: hdrs(),
      body: JSON.stringify({model: mv, modelLabel: ml, slot, rounds}),
    });
    const d = await r.json();
    if (!r.ok){
      $('vfResultBox').innerHTML = '<div class="vf-card" style="color:var(--err);font-size:12.5px">' + esc(d.error || '启动验真失败') + '</div>';
      btn.disabled = false;
      btn.textContent = '🧬 开始一键验真';
      return;
    }
    _vfActiveRunId = d.id;
    _vfRenderRun(d);
    _vfPollTimer = setInterval(() => _vfPoll(d.id), 1000);
  }catch(e){
    $('vfResultBox').innerHTML = '<div class="vf-card" style="color:var(--err);font-size:12.5px">请求失败: ' + esc(e && e.message || e) + '</div>';
    btn.disabled = false;
    btn.textContent = '🧬 开始一键验真';
  }
};

$('relayBtn').onclick = () => { $('relayPanel').classList.add('on'); relayRender(); };
$('relayAdd').onclick = () => {
  relayCollect();
  RELAY.dirty.push({id:'p'+Date.now().toString(36), name:'新上游',
    kind:'openai', api:'chat', toolMode:'native', base:'', key:'', models:[], modelMeta:{}, vision:true, contextWindow:0, maxTokens:0});
  relayRender();
};
$('relayAddBridge').onclick = () => {
  relayCollect();
  RELAY.dirty.push({
    id: 'gemini-bridge-' + Date.now().toString(36).slice(-4),
    name: 'Gemini Bridge (XML)',
    kind: 'openai',
    api: 'chat',
    toolMode: 'xml',
    bridgeStats: true,
    base: 'https://bridge.example.com/v1',
    key: '',
    models: [],
    modelMeta: {},
    vision: true,
    contextWindow: 1000000,
    maxTokens: 0,
  });
  relayRender();
  toast('已添加 Gemini Bridge 预设：请填入你的 API Key 后点「🔍 拉取模型」并保存');
};
$('relaySave').onclick = () => {
  relayCollect();
  fetch('/api/providers', {method:'POST', headers:hdrs(),
    body:JSON.stringify({providers: RELAY.dirty})})
    .then(r=>r.json()).then(c => {
      if (c.ok){
        RELAY.list = c.providers;
        RELAY.dirty = JSON.parse(JSON.stringify(c.providers));
        Object.keys(RELAY_FETCHED).forEach(k => delete RELAY_FETCHED[k]);
        fillModels(null); relayRender(); toast('已保存');
      } else toast(c.error || '保存失败');
    }).catch(e=>toast(e.message));
};

}
