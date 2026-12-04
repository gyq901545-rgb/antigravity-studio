/**
 * Right Developer Workbench: File Tree, Artifacts, Subagent Monitor, Git Worktree/Diff,
 * Scheduled Tasks & Background Jobs (Phase 4b ESM).
 */
import { getToken, hdrs } from '../core/api-auth.js';
import { $, inp, sel, hTitle, toast, esc, toggleSide, fmtN, fmtSize, fmtElapsed, _fmtThinkSec } from '../core/dom-events.js';
import { createFloatingPopover } from '../core/floating.js';
import { store, syncSessionComposeBucket } from '../core/store.js';
import { md, _fmtCharCount } from './rendering.js';
import { updateWorktreeBadge } from './status-bar.js';
import { refreshSessions, openSession, welcome, fillModels } from './sessions.js';
import { autoGrow, saveDraft, restoreDraft } from './composer.js';
import { syncStreamUI, connectEvents } from './streaming.js';

export async function openTree(){
  $('treePanel').classList.add('on');
  const body = $('treeBody');
  body.innerHTML = '<div style="color:var(--dim2);font-size:13px">加载中…</div>';
  try{
    const r = await fetch('/api/tree', {headers: hdrs()});
    const c = await r.json();
    $('treePath').textContent = (c.tree||{}).path || '';
    body.innerHTML = '';
    const renderNode = (n, depth) => {
      const d = document.createElement('div');
      d.className = 'tnode' + (n.type==='dir'?' dir':'');
      d.style.paddingLeft = (6 + depth*13) + 'px';
      const icon = n.type==='dir' ? '📁' : '📄';
      const sz = n.type==='file' && n.size ? fmtSize(n.size) : '';
      d.innerHTML = '<span>'+icon+'</span><span>'+esc(n.name)+'</span>' +
        (sz?'<span class="sz">'+sz+'</span>':'');
      body.appendChild(d);
      if (n.type === 'file'){
        d.onclick = () => previewFileInTree(n.path);
      }
      (n.children||[]).forEach(ch => renderNode(ch, depth+1));
    };
    renderNode(c.tree, 0);
  }catch(e){
    body.innerHTML = '<div style="color:var(--err);font-size:13px">加载失败</div>';
  }
}
export async function previewFileInTree(fp){
  const body = $('treeBody');
  body.innerHTML = '<div style="color:var(--dim2);font-size:13px">读取文件中…</div>';
  try{
    const r = await fetch('/api/file/preview?path=' + encodeURIComponent(fp), {headers: hdrs()});
    const c = await r.json();
    if (c.error) throw new Error(c.error);
    body.innerHTML = '';
    const bar = document.createElement('div');
    bar.style.cssText = 'display:flex;gap:6px;flex-wrap:wrap;align-items:center';
    const back = document.createElement('button');
    back.className = 'btn ghost sm'; back.style.width = 'auto'; back.textContent = '← 返回目录';
    back.onclick = openTree;
    const refBtn = document.createElement('button');
    refBtn.className = 'btn sm'; refBtn.style.width = 'auto'; refBtn.textContent = '@ 引用到输入框';
    refBtn.onclick = () => {
      inp.value = (inp.value ? inp.value + ' ' : '') + '@' + fp + ' ';
      $('treePanel').classList.remove('on');
      autoGrow(); saveDraft(inp.value); inp.focus();
    };
    const cpBtn = document.createElement('button');
    cpBtn.className = 'btn ghost sm'; cpBtn.style.width = 'auto'; cpBtn.textContent = '复制路径';
    cpBtn.onclick = () => navigator.clipboard.writeText(fp).then(()=>toast('已复制路径'));
    bar.append(back, refBtn, cpBtn);
    const info = document.createElement('div');
    info.style.cssText = 'font-size:11.5px;color:var(--dim2);word-break:break-all';
    info.textContent = fp + (c.truncated ? '（仅显示前 100KB）' : '');
    const pre = document.createElement('pre');
    pre.style.cssText = 'background:var(--bg);border:1px solid var(--line);border-radius:9px;' +
      'padding:10px;font-size:12px;line-height:1.5;overflow:auto;margin:0;white-space:pre-wrap;' +
      'font-family:ui-monospace,Menlo,monospace;max-height:62vh';
    pre.textContent = c.content || '';
    body.append(bar, info, pre);
  }catch(e){
    body.innerHTML = '<div style="display:flex;flex-direction:column;gap:8px">' +
      '<button class="btn ghost sm" style="width:auto;align-self:flex-start" id="trBack">← 返回目录</button>' +
      '<div style="color:var(--err);font-size:13px">无法预览：' + esc(e.message) + '</div></div>';
    $('trBack').onclick = openTree;
  }
}

export async function openFileInWorkbench(fp){
  const path = String(fp || '').trim();
  if (!path) return;
  const panel = $('treePanel');
  if (panel) panel.classList.add('on');
  const tp = $('treePath');
  if (tp) tp.textContent = path;
  await previewFileInTree(path);
}

export async function openGitDiffInWorkbench(fp){
  if (fp) store._wbDiffFocusPath = String(fp).trim();
  await openWorkbench('diff');
}

let WB_DATA = null, WB_TAB = 'subagents';
export async function openWorkbench(tab){
  if (tab) WB_TAB = tab;
  $('wbPanel').classList.add('on');
  $('wbTabs').querySelectorAll('.wbtab').forEach(el =>
    el.classList.toggle('on', el.dataset.wbt === WB_TAB));
  await loadWorkbench();
}
export async function loadWorkbench(){
  const body = $('wbBody');
  body.innerHTML = '<div style="color:var(--dim2);font-size:13px">加载工作台数据…</div>';
  if (WB_TAB === 'diff'){
    await renderWbDiff();
    return;
  }
  try{
    const r = await fetch('/api/workbench?session=' + encodeURIComponent(store.session || ''), {headers: hdrs()});
    WB_DATA = await r.json();
    store.WB_SKILLS = WB_DATA.skills || [];
    renderWbTab();
  }catch(e){
    body.innerHTML = '<div style="color:var(--err);font-size:13px">加载失败：' + esc(e.message) + '</div>';
  }
}
export function renderWbTab(){
  const body = $('wbBody');
  const d = WB_DATA || {};
  body.innerHTML = '';
  if (WB_TAB === 'subagents'){
    const h1 = document.createElement('div');
    h1.innerHTML = '<span class="lbl2">一键派发子智能体 / 多智体协同</span>';
    const grid = document.createElement('div');
    grid.className = 'wbgrid';
    (d.builtins || []).forEach(b => {
      const c = document.createElement('div');
      c.className = 'wbcard';
      c.innerHTML = '<div class="h">' + esc(b.icon) + ' ' + esc(b.name) + '</div>' +
        '<div class="s">' + esc(b.desc) + '</div>';
      c.onclick = () => {
        inp.value = b.prompt;
        $('wbPanel').classList.remove('on');
        autoGrow(); saveDraft(inp.value); inp.focus();
      };
      grid.appendChild(c);
    });
    body.append(h1, grid);

    const h2 = document.createElement('div');
    h2.innerHTML = '<span class="lbl2">当前会话已派发的子智能体（' + (d.subagents || []).length + '）</span>';
    body.appendChild(h2);
    if (!(d.subagents || []).length){
      const empty = document.createElement('div');
      empty.style.cssText = 'font-size:12.5px;color:var(--dim2);padding:8px 2px';
      empty.textContent = '本会话还没有派发过子智能体。点上方卡片或直接说「派发调研子智能体 / 开启 swarm 协作」即可使用。';
      body.appendChild(empty);
    } else {
      d.subagents.forEach(s => {
        const c = document.createElement('div');
        c.className = 'wbcard';
        const badges = [];
        if (s.isSelfModel) badges.push('<span class="sub-badge self">同款自己</span>');
        if (s.kind === 'council') badges.push('<span class="sub-badge council">议会</span>');
        if (s.status === 'running') badges.push('<span class="sub-badge run">● 运行中</span>');
        else if (s.status === 'error') badges.push('<span class="sub-badge err">✕ 失败</span>');
        const statBits = [];
        if (s.elapsedSec > 0) statBits.push('用时 ' + _fmtThinkSec(s.elapsedSec));
        if (s.thinkSec > 0) statBits.push('思考 ' + _fmtThinkSec(s.thinkSec));
        if (s.thinkChars > 0) statBits.push('思考 ' + _fmtCharCount(s.thinkChars));
        if (s.textChars > 0) statBits.push('输出 ' + _fmtCharCount(s.textChars));
        c.innerHTML = '<div class="h">' + (s.kind==='swarm'?'🐝':(s.kind==='council'?'⚖️':'🤖')) + ' ' + esc(s.role) +
          ' ' + badges.join('') +
          ' <span style="font-size:11px;color:var(--acc);font-weight:400">' + esc(s.type || '') + ' · ' + esc(s.model || '') + '</span></div>' +
          (statBits.length ? '<div class="s" style="color:var(--dim)">' + esc(statBits.join(' · ')) + '</div>' : '') +
          (s.plan ? '<div class="s" style="color:var(--acc)">📋 ' + esc(s.plan) + '</div>' : '') +
          '<div class="s">' + esc(s.prompt || '（无摘要）') + '</div>';
        const targetId = s.conversationId || s.id;
        if (targetId){
          c.onclick = () => openSubagentLog(targetId, s.role, s);
        }
        body.appendChild(c);
      });
    }
    return;
  }
  if (WB_TAB === 'skills'){
    const inpS = document.createElement('input');
    inpS.className = 'inp2'; inpS.placeholder = '搜索技能（共 ' + (d.skills || []).length + ' 个，点一下即可填入调用）…';
    const list = document.createElement('div');
    list.style.cssText = 'display:flex;flex-direction:column;gap:7px';
    const draw = (kw) => {
      list.innerHTML = '';
      const q = (kw || '').toLowerCase();
      (d.skills || []).filter(s => !q || (s.name + ' ' + s.source + ' ' + s.description).toLowerCase().includes(q))
        .forEach(s => {
          const c = document.createElement('div');
          c.className = 'wbcard';
          c.innerHTML = '<div class="h">🧩 ' + esc(s.name) +
            ' <span style="font-size:11px;color:var(--dim2);font-weight:400">[' + esc(s.source) + ']</span></div>' +
            '<div class="s">' + esc(s.description || '按需激活技能') + '</div>';
          c.onclick = () => {
            inp.value = '请启用 ' + s.name + ' 技能帮我：';
            $('wbPanel').classList.remove('on');
            autoGrow(); saveDraft(inp.value); inp.focus();
          };
          list.appendChild(c);
        });
    };
    inpS.oninput = () => draw(inpS.value);
    body.append(inpS, list);
    draw('');
    return;
  }
  if (WB_TAB === 'artifacts'){
    const arts = d.artifacts || [];
    if (!arts.length){
      body.innerHTML = '<div style="font-size:12.5px;color:var(--dim2)">当前会话暂无产物文件（报告、计划书或生成的图片会自动显示在这里）。</div>';
      return;
    }
    arts.forEach(a => {
      const c = document.createElement('div');
      c.className = 'wbcard';
      c.innerHTML = '<div class="h">' + (a.isImage ? '🖼' : (a.isMd ? '📝' : '📄')) + ' ' + esc(a.rel) +
        ' <span style="font-size:11px;color:var(--dim2);font-weight:400">' + fmtSize(a.size) + '</span></div>';
      c.onclick = () => previewArtifact(a);
      body.appendChild(c);
    });
    return;
  }
  if (WB_TAB === 'memory'){
    const mem = d.memory || {entities:[], relations:[]};
    const top = document.createElement('div');
    top.style.cssText = 'display:flex;align-items:center;gap:8px;justify-content:space-between';
    top.innerHTML = '<span class="lbl2" style="margin:0">跨会话长期记忆（' + (mem.entities || []).length + ' 条实体）</span>';
    const addB = document.createElement('button');
    addB.className = 'btn sm'; addB.style.width = 'auto'; addB.textContent = '＋ 记住新偏好';
    addB.onclick = () => {
      inp.value = '请把这条长期偏好记进我的 memory：';
      $('wbPanel').classList.remove('on');
      autoGrow(); saveDraft(inp.value); inp.focus();
    };
    top.appendChild(addB);
    body.appendChild(top);
    if (!(mem.entities || []).length){
      const empty = document.createElement('div');
      empty.style.cssText = 'font-size:12.5px;color:var(--dim2)';
      empty.textContent = '记忆库里暂时还没有记录。平时直接跟我说「记住 xxx」我就会存进来。';
      body.appendChild(empty);
      return;
    }
    mem.entities.forEach(en => {
      const c = document.createElement('div');
      c.className = 'wbcard'; c.style.cursor = 'default';
      const obs = (en.observations || []).map(o => '• ' + esc(o)).join('<br>');
      c.innerHTML = '<div class="h">🧠 ' + esc(en.name) +
        ' <span style="font-size:11px;color:var(--acc);font-weight:400">[' + esc(en.entityType) + ']</span></div>' +
        '<div class="s" style="line-height:1.6">' + obs + '</div>';
      body.appendChild(c);
    });
  }
}

let SUB_LIST = [], _subPillTimer = null, _subModalPoll = null, _subCurId = '', _subCurRole = '';
export function _renderSubPill(){
  const wrap = $('subPillWrap'), pop = $('subPop'), dot = $('subPillDot'), txt = $('subPillTxt');
  if (!wrap || !pop) return;
  if (!SUB_LIST.length){
    wrap.style.display = 'none';
    pop.classList.remove('on');
    return;
  }
  wrap.style.display = 'block';
  const runningN = SUB_LIST.filter(s => s.status === 'running').length;
  dot.className = 'sub-dot' + (runningN ? ' run' : '');
  txt.textContent = runningN
    ? (SUB_LIST.length + '个子智体(' + runningN + '运行中)')
    : (SUB_LIST.length + '个子智体');
  pop.innerHTML = '';
  SUB_LIST.forEach(s => {
    const it = document.createElement('div');
    it.className = 'sub-item';
    const bds = [];
    if (s.isSelfModel) bds.push('<span class="sub-badge self">同款自己</span>');
    if (s.kind === 'council') bds.push('<span class="sub-badge council">议会</span>');
    if (s.status === 'running') bds.push('<span class="sub-badge run">● 运行中</span>');
    else if (s.status === 'error') bds.push('<span class="sub-badge err">✕ 失败</span>');
    const meta = [s.model || s.type || ''];
    if (s.elapsedSec > 0) meta.push(_fmtThinkSec(s.elapsedSec));
    if (s.thinkSec > 0) meta.push('思考 ' + _fmtThinkSec(s.thinkSec));
    if (s.thinkChars > 0) meta.push('思考 ' + _fmtCharCount(s.thinkChars));
    if (s.textChars > 0) meta.push('输出 ' + _fmtCharCount(s.textChars));
    it.innerHTML =
      '<div class="sh"><span>' + esc(s.role || '子智能体') + '</span>' + bds.join('') + '</div>' +
      '<div class="sm">' + esc(meta.filter(Boolean).join(' · ')) + '</div>' +
      (s.plan ? '<div class="sm" style="color:var(--acc)">📋 ' + esc(s.plan.slice(0, 90)) + '</div>' : '');
    const targetId = s.conversationId || s.id;
    it.onclick = () => {
      pop.classList.remove('on');
      if (targetId) openSubagentLog(targetId, s.role, s);
    };
    pop.appendChild(it);
  });
}

export async function refreshSubagentPill(sid){
  const targetSid = sid || store.session;
  if (!targetSid){ SUB_LIST = []; _renderSubPill(); return; }
  try{
    const r = await fetch('/api/subagents?session=' + encodeURIComponent(targetSid), {headers: hdrs()});
    if (!r.ok || targetSid !== store.session) return;
    const d = await r.json();
    if (targetSid !== store.session) return;
    SUB_LIST = Array.isArray(d.subagents) ? d.subagents : [];
    _renderSubPill();
    if (SUB_LIST.some(s => s.status === 'running')){
      scheduleSubagentPillRefresh(targetSid, 2000);
    }
  }catch(_){}
}

export function scheduleSubagentPillRefresh(sid, delayMs){
  if (_subPillTimer) clearTimeout(_subPillTimer);
  _subPillTimer = setTimeout(() => refreshSubagentPill(sid), delayMs || 700);
}

export function _stopSubModalPoll(){
  if (_subModalPoll){ clearInterval(_subModalPoll); _subModalPoll = null; }
}
export async function _loadSubagentModal(cid, role, metaHint){
  const body = $('subPanelBody'), titleEl = $('subPanelTitle'), badgesEl = $('subPanelBadges');
  const firstLoad = !body.children.length || _subCurId !== cid;
  if (firstLoad){
    body.innerHTML = '<div style="color:var(--dim2);font-size:13px">正在加载子智能体完整思考与执行过程…</div>';
  }
  try{
    const r = await fetch('/api/subagent/log?id=' + encodeURIComponent(cid), {headers: hdrs()});
    const c = await r.json();
    if (!r.ok) throw new Error(c.error || ('HTTP ' + r.status));
    const run = c.run || metaHint || {};
    const live = c.live || null;
    const active = Boolean(c.active);
    titleEl.textContent = (run.kind === 'council' ? '⚖️ ' : '🤖 ') + (role || run.role || '子智能体思考详情');
    const bds = [];
    if (run.model) bds.push('<span class="sub-badge">' + esc(run.model) + '</span>');
    if (run.isSelfModel) bds.push('<span class="sub-badge self">同款自己</span>');
    if (run.kind === 'council') bds.push('<span class="sub-badge council">议会制度</span>');
    if (active) bds.push('<span class="sub-badge run">● 思考/运行中</span>');
    else if (run.status === 'error') bds.push('<span class="sub-badge err">✕ 异常结束</span>');
    else bds.push('<span class="sub-badge">✓ 已完成</span>');
    badgesEl.innerHTML = bds.join('');

    const scrollKeep = body.scrollTop;
    const nearBot = (body.scrollHeight - body.scrollTop - body.clientHeight) < 80;
    body.innerHTML = '';

    const stats = [];
    const elSec = (live && live.elapsed) || run.elapsedSec || 0;
    const thSec = (live && live.thinkSec) || run.thinkSec || 0;
    if (elSec > 0) stats.push('总用时 ' + _fmtThinkSec(elSec));
    if (thSec > 0) stats.push('思考 ' + _fmtThinkSec(thSec));
    const u = run.usage || {};
    if (u.in || u.out) stats.push('Token: in ' + fmtN(u.in || 0) + ' · out ' + fmtN(u.out || 0) + (u.think ? (' · think ' + fmtN(u.think)) : ''));
    if (stats.length){
      const stEl = document.createElement('div');
      stEl.style.cssText = 'font-size:12px;color:var(--dim);background:var(--bg3);border:1px solid var(--line);border-radius:8px;padding:6px 10px';
      stEl.textContent = stats.join('  |  ');
      body.appendChild(stEl);
    }
    if (run.plan){
      const pl = document.createElement('div');
      pl.className = 'sub-plan-box';
      pl.innerHTML = '<div style="font-weight:600;color:var(--acc);margin-bottom:3px">📋 主控整体拆解计划（分片边界）</div>' +
        '<div style="white-space:pre-wrap">' + esc(run.plan) + '</div>';
      body.appendChild(pl);
    }

    const msgs = Array.isArray(c.messages) ? c.messages.slice() : [];
    if (live && (live.thinkTail || live.text || (live.tools && live.tools.length))){
      msgs.push({
        role: 'assistant',
        roundLabel: '实时流进度',
        think: live.thinkTail || '',
        text: live.text || '',
        tools: live.tools || [],
        thinkSec: live.thinkSec || 0,
      });
    }
    if (!msgs.length){
      const em = document.createElement('div');
      em.style.cssText = 'color:var(--dim2);font-size:13px';
      em.textContent = active ? '子智能体已启动，正在等待首段思考返回…' : '暂无可显示的消息记录。';
      body.appendChild(em);
    }
    msgs.forEach(m => {
      const box = document.createElement('div');
      box.className = 'wbcard'; box.style.cursor = 'default';
      const hdr = m.role === 'user'
        ? '📥 派发子任务'
        : ('📤 ' + (m.roundLabel ? m.roundLabel : '子智能体思考与回报'));
      const head = document.createElement('div');
      head.className = 'h';
      head.textContent = hdr;
      box.appendChild(head);

      if (m.think){
        const thLbl = document.createElement('div');
        thLbl.style.cssText = 'font-size:11.5px;color:var(--acc);font-weight:600;margin-top:4px;cursor:pointer;display:flex;align-items:center;gap:6px';
        const tParts = [];
        if (m.thinkSec > 0) tParts.push('用时 ' + _fmtThinkSec(m.thinkSec));
        tParts.push(_fmtCharCount(m.think.length));
        thLbl.textContent = '💭 思考过程（' + tParts.join(' · ') + '，点击折叠/展开）';
        const thBox = document.createElement('div');
        thBox.className = 'sub-think-box';
        thBox.textContent = m.think;
        thLbl.onclick = () => thBox.classList.toggle('collapsed');
        box.append(thLbl, thBox);
        if (active) thBox.scrollTop = thBox.scrollHeight;
      }
      if (Array.isArray(m.tools) && m.tools.length){
        const tWrap = document.createElement('div');
        tWrap.className = 'tools';
        tWrap.style.marginTop = '6px';
        m.tools.forEach(tl => {
          const te = document.createElement('div');
          const st = (tl.status || '').toLowerCase();
          te.className = 'tool ' + (st.includes('fail') || st.includes('error') ? 'err' : (st.includes('complete') || st.includes('success') ? 'done' : 'run'));
          te.innerHTML = '<span class="ic">' + (te.classList.contains('err')?'✕':(te.classList.contains('done')?'✓':'◐')) + '</span>' +
            '<span class="nm">' + esc(tl.title || 'tool') + '</span>';
          tWrap.appendChild(te);
          if (tl.result){
            const tr = document.createElement('div');
            tr.className = 'toolres';
            tr.textContent = tl.result;
            te.onclick = () => tr.classList.toggle('on');
            tWrap.appendChild(tr);
          }
        });
        box.appendChild(tWrap);
      }
      if (m.text){
        const txtEl = document.createElement('div');
        txtEl.className = 'bub';
        txtEl.style.cssText = 'padding:6px 0 0;background:none;border:none';
        txtEl.innerHTML = md(m.text);
        box.appendChild(txtEl);
      }
      if (m.error){
        const erEl = document.createElement('div');
        erEl.style.cssText = 'color:var(--err);font-size:12px;margin-top:4px';
        erEl.textContent = '错误：' + m.error;
        box.appendChild(erEl);
      }
      body.appendChild(box);
    });
    if (!firstLoad){
      body.scrollTop = nearBot ? body.scrollHeight : scrollKeep;
    }
    if (!active) _stopSubModalPoll();
  }catch(e){
    body.innerHTML = '<div style="color:var(--err);font-size:13px">加载子智能体详情失败：' + esc(e.message) + '</div>';
    _stopSubModalPoll();
  }
}

export async function openSubagentLog(cid, role, metaHint){
  _subCurId = cid;
  _subCurRole = role || '子智能体';
  $('subPanel').classList.add('on');
  _stopSubModalPoll();
  await _loadSubagentModal(cid, role, metaHint);
  _subModalPoll = setInterval(() => {
    if ($('subPanel').classList.contains('on') && _subCurId === cid){
      _loadSubagentModal(cid, role, metaHint);
    } else {
      _stopSubModalPoll();
    }
  }, 1800);
}
export async function previewArtifact(a){
  const body = $('wbBody');
  body.innerHTML = '';
  const back = document.createElement('button');
  back.className = 'btn ghost sm'; back.style.cssText = 'width:auto;align-self:flex-start';
  back.textContent = '← 返回产物列表'; back.onclick = renderWbTab;
  body.appendChild(back);
  const u = (window.__AGY_BASE__ || '') + '/api/artifact?session=' + encodeURIComponent(store.session || '') +
    '&path=' + encodeURIComponent(a.rel) + '&t=' + encodeURIComponent(getToken());
  if (a.isImage){
    const im = document.createElement('img');
    im.src = u; im.style.cssText = 'max-width:100%;border-radius:10px;border:1px solid var(--line)';
    body.appendChild(im);
    return;
  }
  try{
    const r = await fetch(u, {headers: hdrs()});
    const c = await r.json();
    const box = document.createElement('div');
    if (c.isMd){
      box.className = 'bub';
      box.style.cssText = 'background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:12px';
      box.innerHTML = md(c.content || '');
    } else {
      box.className = 'diffview';
      box.textContent = c.content || '';
    }
    body.appendChild(box);
  }catch(e){ toast('读取产物失败'); }
}
export function openWorktreeModal(defaultDir){
  const dirInp = $('wtDirInp'), brInp = $('wtBranchInp'), baseInp = $('wtBaseInp'), errBox = $('wtErrBox');
  if (errBox){ errBox.style.display = 'none'; errBox.textContent = ''; }
  if (dirInp){
    dirInp.value = defaultDir || store.WB_DIFF_DIR || (store.SESSION_WT && store.SESSION_WT.repoRoot) || '/root/Documents/deepseek-harness/default-workspace/antigravity-web';
  }
  if (brInp) brInp.value = '';
  if (baseInp) baseInp.value = '';
  $('wtPanel').classList.add('on');
  if (brInp) brInp.focus();
}
export async function renderWbDiff(){
  const body = $('wbBody');
  body.innerHTML = '';
  const row = document.createElement('div');
  row.style.cssText = 'display:flex;gap:6px;flex-wrap:wrap';
  const dInp = document.createElement('input');
  dInp.className = 'inp2'; dInp.style.flex = '1'; dInp.style.minWidth = '180px';
  dInp.placeholder = '输入 Git 仓库目录（默认当前会话 Worktree 或 Web 目录）';
  dInp.value = store.WB_DIFF_DIR || (store.SESSION_WT && store.SESSION_WT.path) || '';
  const go = document.createElement('button');
  go.className = 'btn sm'; go.style.width = 'auto'; go.textContent = '↻ 刷新状态';
  go.onclick = () => { store.WB_DIFF_DIR = dInp.value.trim(); renderWbDiff(); };
  const wtBtn = document.createElement('button');
  wtBtn.className = 'btn ghost sm'; wtBtn.style.width = 'auto'; wtBtn.style.color = 'var(--ok)'; wtBtn.style.borderColor = 'rgba(61,220,151,.45)';
  wtBtn.textContent = '🌿 新建 Worktree';
  wtBtn.onclick = () => openWorktreeModal(dInp.value.trim());
  row.append(dInp, go, wtBtn);
  body.appendChild(row);
  try{
    const qDir = store.WB_DIFF_DIR || '';
    const r = await fetch('/api/git/status?dir=' + encodeURIComponent(qDir) + '&session=' + encodeURIComponent(store.session || ''), {headers: hdrs()});
    const c = await r.json();
    if (!c.ok){
      const er = document.createElement('div');
      er.style.cssText = 'font-size:12.5px;color:var(--dim2);padding:6px 2px';
      er.textContent = c.error || '当前目录无 Git 仓库（可在上方输入具体项目目录）';
      body.appendChild(er); return;
    }
    const repoDir = c.root;
    if (!dInp.value) dInp.value = repoDir;

    // 仓库状态与一键操作控制区
    const box = document.createElement('div');
    box.className = 'git-box';
    const headRow = document.createElement('div');
    headRow.className = 'git-row';
    headRow.innerHTML =
      '<b style="font-family:ui-monospace,monospace">' + esc(c.branch || 'HEAD') + '</b>' +
      (c.isWorktree ? '<span class="wt-tag" style="margin:0">🌿 独立 Worktree</span>' : '<span style="font-size:11px;color:var(--dim2)">主工作区</span>') +
      (c.headSha ? '<span style="font-size:11px;color:var(--dim2);font-family:ui-monospace,monospace">@' + esc(c.headSha) + '</span>' : '') +
      ((c.ahead || c.behind) ? '<span style="font-size:11px;color:var(--acc);font-family:ui-monospace,monospace">↑' + c.ahead + ' ↓' + c.behind + '</span>' : '') +
      '<span style="flex:1"></span>' +
      '<span style="font-size:11px;color:var(--dim2);word-break:break-all">' + esc(repoDir) + '</span>';
    if (c.gh && c.gh.existingPr && c.gh.existingPr.url){
      const prA = document.createElement('a');
      prA.href = c.gh.existingPr.url; prA.target = '_blank'; prA.rel = 'noopener';
      prA.className = 'wt-pill';
      prA.textContent = 'PR #' + (c.gh.existingPr.number || '') + ' ↗';
      headRow.appendChild(prA);
    }
    if (c.isWorktree){
      const rmWt = document.createElement('button');
      rmWt.className = 'btn ghost sm';
      rmWt.style.cssText = 'width:auto;padding:2px 8px;color:var(--err);border-color:rgba(255,95,109,.45)';
      rmWt.textContent = '🗑 清理 Worktree';
      rmWt.onclick = async () => {
        const dirty = (c.dirtyCount || 0) > 0;
        const ok = confirm(dirty
          ? '当前 Worktree 还有 ' + c.dirtyCount + ' 处未提交改动，确认强制清理并删除该副本？（不会影响主仓库）'
          : '确认清理当前独立 Worktree 副本？');
        if (!ok) return;
        rmWt.disabled = true; rmWt.textContent = '清理中…';
        try{
          const rr = await fetch('/api/git/worktree/remove', {
            method:'POST', headers:hdrs(),
            body: JSON.stringify({path: repoDir, force: dirty, session: store.session})
          });
          const rc = await rr.json();
          if (!rr.ok || rc.error) throw new Error(rc.error || '清理失败');
          store.WB_DIFF_DIR = rc.mainRoot || '';
          if (store.SESSION_WT && store.SESSION_WT.path === repoDir) updateWorktreeBadge(null, rc.mainRoot || '');
          toast('✅ 已清理 Worktree：' + (rc.branch || ''));
          refreshSessions();
          renderWbDiff();
        }catch(e){
          rmWt.disabled = false; rmWt.textContent = '🗑 清理 Worktree';
          toast('清理失败：' + (e.message || e));
        }
      };
      headRow.appendChild(rmWt);
    }
    box.appendChild(headRow);

    // 改动文件勾选清单（自动拦截敏感文件默认不勾）
    const files = Array.isArray(c.files) ? c.files : [];
    const checks = [];
    if (files.length){
      const flHead = document.createElement('div');
      flHead.className = 'git-row';
      flHead.innerHTML = '<span style="color:var(--dim)">待提交改动（' + files.length + ' 个文件）</span><span style="flex:1"></span>';
      const selAll = document.createElement('button');
      selAll.className = 'btn ghost sm'; selAll.style.cssText = 'width:auto;padding:1px 7px;font-size:11px';
      selAll.textContent = '全选安全文件';
      selAll.onclick = () => checks.forEach(x => { x.cb.checked = !x.f.sensitive; });
      const selNone = document.createElement('button');
      selNone.className = 'btn ghost sm'; selNone.style.cssText = 'width:auto;padding:1px 7px;font-size:11px';
      selNone.textContent = '全不选';
      selNone.onclick = () => checks.forEach(x => { x.cb.checked = false; });
      flHead.append(selAll, selNone);
      box.appendChild(flHead);

      const flBox = document.createElement('div');
      flBox.className = 'git-file-list';
      files.forEach(f => {
        const fr = document.createElement('label');
        fr.className = 'git-file-row';
        fr.style.cursor = 'pointer';
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.checked = !f.sensitive;
        const cd = document.createElement('span');
        cd.className = 'git-code' + (f.untracked ? ' untracked' : (String(f.code||'').includes('D') ? ' del' : ''));
        cd.textContent = f.code || 'M';
        const pt = document.createElement('span');
        pt.style.cssText = 'flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap';
        pt.textContent = f.path;
        fr.append(cb, cd, pt);
        if (f.sensitive){
          const tg = document.createElement('span');
          tg.className = 'git-sens-tag'; tg.textContent = '⚠️ 敏感(默认跳过)';
          fr.appendChild(tg);
        }
        flBox.appendChild(fr);
        checks.push({cb, f});
      });
      box.appendChild(flBox);
    }

    // 一键 Commit / Push / 开 PR 操作栏
    const actRow = document.createElement('div');
    actRow.className = 'git-row';
    const msgInp = document.createElement('input');
    msgInp.className = 'inp2'; msgInp.style.flex = '1'; msgInp.style.minWidth = '180px';
    msgInp.placeholder = '输入提交说明（Commit message）…';
    const cmBtn = document.createElement('button');
    cmBtn.className = 'btn sm'; cmBtn.style.width = 'auto';
    cmBtn.textContent = '✅ 一键 Commit';
    cmBtn.disabled = !files.length;
    const pushBtn = document.createElement('button');
    pushBtn.className = 'btn ghost sm'; pushBtn.style.width = 'auto';
    pushBtn.textContent = '⬆️ Push';
    pushBtn.disabled = !c.hasRemote;
    if (!c.hasRemote) pushBtn.title = '该仓库未配置 origin 远程仓库';
    const prBtn = document.createElement('button');
    prBtn.className = 'btn ghost sm'; prBtn.style.width = 'auto';
    prBtn.textContent = (c.gh && c.gh.existingPr && c.gh.existingPr.url) ? '🔀 打开 PR' : '🔀 开 PR';
    prBtn.disabled = !c.hasRemote;
    actRow.append(msgInp, cmBtn, pushBtn, prBtn);
    box.appendChild(actRow);

    // 内联开 PR 表单（按需展开）
    const prForm = document.createElement('div');
    prForm.style.cssText = 'display:none;flex-direction:column;gap:6px;padding:8px;border:1px solid var(--line);border-radius:8px;background:var(--bg)';
    const prTitleInp = document.createElement('input');
    prTitleInp.className = 'inp2'; prTitleInp.placeholder = 'PR 标题（留空取最近一次提交说明）';
    const prBaseInp = document.createElement('input');
    prBaseInp.className = 'inp2'; prBaseInp.value = c.baseBranch || 'main'; prBaseInp.placeholder = '目标合并分支（如 main）';
    const prBodyInp = document.createElement('textarea');
    prBodyInp.className = 'inp2'; prBodyInp.rows = 2; prBodyInp.placeholder = 'PR 描述（可选）';
    const prFoot = document.createElement('div');
    prFoot.className = 'git-row';
    const prDraftLbl = document.createElement('label');
    prDraftLbl.style.cssText = 'display:inline-flex;align-items:center;gap:4px;font-size:12px;color:var(--dim)';
    const prDraftCb = document.createElement('input'); prDraftCb.type = 'checkbox';
    prDraftLbl.append(prDraftCb, document.createTextNode('Draft 草稿 PR'));
    const prGo = document.createElement('button');
    prGo.className = 'btn primary sm'; prGo.style.width = 'auto'; prGo.textContent = '确认创建 PR';
    prFoot.append(prDraftLbl, Object.assign(document.createElement('span'), {style:'flex:1'}), prGo);
    prForm.append(prTitleInp, prBaseInp, prBodyInp, prFoot);
    box.appendChild(prForm);

    const gitOut = document.createElement('div');
    gitOut.style.cssText = 'display:none;font-size:12px;padding:6px 8px;border-radius:7px;background:var(--bg);border:1px solid var(--line);word-break:break-all';
    box.appendChild(gitOut);
    const showGitOut = (txt, isErr) => {
      gitOut.style.display = 'block';
      gitOut.style.color = isErr ? 'var(--err)' : 'var(--ok)';
      gitOut.textContent = txt;
    };

    cmBtn.onclick = async () => {
      const msg = msgInp.value.trim();
      if (!msg){ toast('请先输入提交说明'); msgInp.focus(); return; }
      const selFiles = checks.filter(x => x.cb.checked).map(x => x.f.path);
      if (!selFiles.length){ toast('请至少勾选 1 个文件'); return; }
      cmBtn.disabled = true; cmBtn.textContent = '提交中…';
      try{
        const rr = await fetch('/api/git/commit', {
          method:'POST', headers:hdrs(),
          body: JSON.stringify({dir: repoDir, session: store.session, message: msg, files: selFiles})
        });
        const rc = await rr.json();
        if (!rr.ok || rc.error) throw new Error(rc.error || '提交失败');
        toast('✅ 提交成功 ' + (rc.sha || ''));
        renderWbDiff();
      }catch(e){
        cmBtn.disabled = false; cmBtn.textContent = '✅ 一键 Commit';
        showGitOut('Commit 失败：' + (e.message || e), true);
      }
    };
    pushBtn.onclick = async () => {
      pushBtn.disabled = true; pushBtn.textContent = '推送中…';
      try{
        const rr = await fetch('/api/git/push', {
          method:'POST', headers:hdrs(),
          body: JSON.stringify({dir: repoDir, session: store.session})
        });
        const rc = await rr.json();
        if (!rr.ok || rc.error) throw new Error(rc.error || '推送失败');
        showGitOut('✅ 已推送到 ' + (rc.remote || 'origin') + '/' + (rc.branch || ''), false);
        toast('✅ Push 成功');
        setTimeout(() => renderWbDiff(), 500);
      }catch(e){
        showGitOut('Push 失败：' + (e.message || e), true);
      }finally{
        pushBtn.disabled = false; pushBtn.textContent = '⬆️ Push';
      }
    };
    prBtn.onclick = () => {
      if (c.gh && c.gh.existingPr && c.gh.existingPr.url){
        window.open(c.gh.existingPr.url, '_blank', 'noopener');
        return;
      }
      prForm.style.display = prForm.style.display === 'none' ? 'flex' : 'none';
    };
    prGo.onclick = async () => {
      prGo.disabled = true; prGo.textContent = '创建 PR 中…';
      try{
        const rr = await fetch('/api/git/pr', {
          method:'POST', headers:hdrs(),
          body: JSON.stringify({
            dir: repoDir, session: store.session,
            title: prTitleInp.value.trim(),
            base: prBaseInp.value.trim(),
            body: prBodyInp.value.trim(),
            draft: prDraftCb.checked,
          })
        });
        const rc = await rr.json();
        if (!rr.ok || rc.error) throw new Error(rc.error || '创建 PR 失败');
        showGitOut((rc.existed ? '✅ 已有 PR：' : '✅ 已创建 PR：') + (rc.url || ''), false);
        toast('✅ PR 已就绪');
        setTimeout(() => renderWbDiff(), 600);
      }catch(e){
        showGitOut('开 PR 失败：' + (e.message || e), true);
      }finally{
        prGo.disabled = false; prGo.textContent = '确认创建 PR';
      }
    };
    body.appendChild(box);

    // 活跃 Worktree 列表（存在多个时展示）
    const wts = Array.isArray(c.worktrees) ? c.worktrees : [];
    if (wts.length > 1){
      const wtSec = document.createElement('div');
      wtSec.style.cssText = 'display:flex;flex-direction:column;gap:5px';
      wtSec.innerHTML = '<span class="lbl2" style="margin:0">活跃 Worktree 副本（' + wts.length + '）</span>';
      wts.forEach(w => {
        const wr = document.createElement('div');
        wr.className = 'wt-row';
        wr.innerHTML =
          '<span style="font-family:ui-monospace,monospace;font-weight:600;color:' + (w.isMain ? 'var(--dim)' : 'var(--ok)') + '">' +
          (w.isMain ? '📁 ' : '🌿 ') + esc(w.branch || '(detached)') + '</span>' +
          (w.isCurrent ? '<span class="sub-badge self">当前</span>' : '') +
          '<span style="flex:1;color:var(--dim2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' + esc(w.path) + '</span>';
        if (!w.isCurrent){
          const vw = document.createElement('button');
          vw.className = 'btn ghost sm'; vw.style.cssText = 'width:auto;padding:1px 7px;font-size:11px';
          vw.textContent = '查看';
          vw.onclick = () => { store.WB_DIFF_DIR = w.path; renderWbDiff(); };
          wr.appendChild(vw);
        }
        wtSec.appendChild(wr);
      });
      body.appendChild(wtSec);
    }

    const dv = document.createElement('div');
    dv.className = 'diffview';
    if (!c.diff || !c.diff.trim()){
      dv.textContent = files.length ? '（当前仅有未跟踪的新文件，已在上方待提交列表展示）' : '工作区干净，暂无未提交改动。';
    } else {
      dv.innerHTML = c.diff.split('\n').map(ln => {
        const e = esc(ln);
        if (ln.startsWith('+') && !ln.startsWith('+++')) return '<span class="add">' + e + '</span>';
        if (ln.startsWith('-') && !ln.startsWith('---')) return '<span class="del">' + e + '</span>';
        if (ln.startsWith('@@')) return '<span class="hunk">' + e + '</span>';
        return e + '\n';
      }).join('');
    }
    body.appendChild(dv);
  }catch(e){
    body.innerHTML += '<div style="color:var(--err);font-size:12.5px">加载 Git 状态失败：' + esc(e.message || e) + '</div>';
  }
}

let TASKS = [];
export async function loadTasks(){
  try{
    const r = await fetch('/api/tasks', {headers:hdrs()});
    const c = await r.json();
    TASKS = c.tasks || [];
    renderTasks();
  }catch(e){}
}
export function renderTasks(){
  const body = $('taskBody');
  body.innerHTML = '';
  if (!TASKS.length){
    body.innerHTML = '<div style="color:var(--dim2);font-size:13px;text-align:center;' +
      'padding:20px">还没有定时任务</div>';
    return;
  }
  TASKS.forEach(t => {
    const c = document.createElement('div');
    c.style.cssText = 'border:1px solid var(--line);border-radius:10px;' +
      'padding:10px 12px;background:var(--bg3);margin-bottom:8px';
    c.innerHTML =
      '<div style="display:flex;align-items:center;gap:8px">' +
      '<span style="font-size:11px;padding:2px 7px;border-radius:5px;background:' +
      (t.enabled?'rgba(53,210,154,.15)':'var(--bg)') + ';color:' +
      (t.enabled?'var(--ok)':'var(--dim2)') + '">' +
      (t.enabled?'运行中':'已停') + '</span>' +
      '<b style="font-size:12.5px">' + esc(t.name) + '</b>' +
      '<span style="font-size:11px;color:var(--dim2)">每 ' + esc(t.every) +
      ' · 已跑 ' + t.runs + ' 次</span>' +
      '<span style="flex:1"></span>' +
      '<span data-tg="'+esc(t.id)+'" style="font-size:11.5px;color:var(--acc);' +
      'cursor:pointer">' + (t.enabled?'停':'启') + '</span>' +
      '<span data-rm="'+esc(t.id)+'" style="font-size:11.5px;color:var(--err);' +
      'cursor:pointer">删</span></div>' +
      '<div style="font-family:ui-monospace,monospace;font-size:11.5px;' +
      'color:var(--dim);margin-top:4px">' + esc(t.kind) + ' · ' +
      esc(t.payload) + '</div>' +
      (t.lastResult ? '<div style="font-size:11px;color:var(--dim2);' +
        'margin-top:4px;white-space:pre-wrap;max-height:60px;overflow:auto">' +
        esc(t.lastResult) + '</div>' : '');
    body.appendChild(c);
  });
  body.querySelectorAll('[data-tg]').forEach(el => {
    el.onclick = async () => {
      await fetch('/api/tasks', {method:'POST', headers:hdrs(),
        body: JSON.stringify({action:'toggle', id: el.dataset.tg})});
      loadTasks();
    };
  });
  body.querySelectorAll('[data-rm]').forEach(el => {
    el.onclick = async () => {
      if (!confirm('删除这个定时任务？')) return;
      await fetch('/api/tasks', {method:'POST', headers:hdrs(),
        body: JSON.stringify({action:'remove', id: el.dataset.rm})});
      loadTasks();
    };
  });
}

let JOBS = [], jobTimer = null, openJob = null;
export async function loadJobs(){
  try{
    const r = await fetch('/api/jobs', {headers:hdrs()});
    const c = await r.json();
    JOBS = c.jobs || [];
    renderJobs();
    const running = JOBS.filter(j=>j.status==='running').length;
    const dot = $('jobDot');
    dot.textContent = running ? '●' + running : '';
    dot.style.color = 'var(--ok)';
  }catch(e){}
}
export function renderJobs(){
  const body = $('jobBody');
  $('jobCount').textContent = JOBS.length ? JOBS.length + ' 个' : '';
  body.innerHTML = '';
  if (!JOBS.length){
    body.innerHTML = '<div style="color:var(--dim2);font-size:13px;' +
      'text-align:center;padding:24px">没有后台任务<br>' +
      '<span style="font-size:11.5px">让 AI 跑长命令时会出现在这里</span></div>';
    return;
  }
  JOBS.forEach(j => {
    const card = document.createElement('div');
    const run = j.status === 'running';
    card.style.cssText = 'border:1px solid ' + (run?'var(--ok)':'var(--line)') +
      ';border-radius:10px;padding:10px 12px;background:var(--bg3);' +
      'display:flex;flex-direction:column;gap:6px';
    card.innerHTML =
      '<div style="display:flex;align-items:center;gap:8px">' +
      '<span style="font-size:11px;padding:2px 7px;border-radius:5px;' +
      'background:' + (run?'rgba(53,210,154,.15)':'var(--bg)') + ';color:' +
      (run?'var(--ok)':'var(--dim2)') + '">' + esc(j.status) + '</span>' +
      '<span style="font-family:ui-monospace,monospace;font-size:11.5px;color:var(--dim)">' +
      esc(j.id) + '</span>' +
      '<span style="font-size:11.5px;color:var(--dim2)">' + fmtElapsed(j.elapsed) + '</span>' +
      '<span style="flex:1"></span>' +
      (run ? '<span data-kill="'+esc(j.id)+'" style="font-size:11.5px;' +
        'color:var(--err);cursor:pointer">终止</span>' : '') +
      '<span data-view="'+esc(j.id)+'" style="font-size:11.5px;' +
      'color:var(--acc);cursor:pointer">输出</span>' +
      '</div>' +
      '<div style="font-family:ui-monospace,monospace;font-size:12px;' +
      'color:var(--dim);overflow:hidden;text-overflow:ellipsis;' +
      'white-space:nowrap">' + esc(j.cmd) + '</div>' +
      '<pre data-out="'+esc(j.id)+'" style="display:none;margin:0;' +
      'background:var(--bg);border:1px solid var(--line);border-radius:7px;' +
      'padding:8px;font-size:11.5px;max-height:220px;overflow:auto;' +
      'white-space:pre-wrap;font-family:ui-monospace,monospace;color:var(--dim)"></pre>';
    body.appendChild(card);
  });
  body.querySelectorAll('[data-view]').forEach(el => {
    el.onclick = async () => {
      const id = el.dataset.view;
      const pre = body.querySelector('[data-out="'+id+'"]');
      if (pre.style.display === 'block'){ pre.style.display='none'; return; }
      pre.style.display = 'block';
      pre.textContent = '加载中…';
      try{
        const r = await fetch('/api/jobs?id='+encodeURIComponent(id)+'&lines=200',
          {headers:hdrs()});
        const c = await r.json();
        pre.textContent = c.output || '(没有输出)';
        pre.scrollTop = pre.scrollHeight;
      }catch(e){ pre.textContent = '读取失败'; }
    };
  });
  body.querySelectorAll('[data-kill]').forEach(el => {
    el.onclick = async () => {
      if (!confirm('终止任务 ' + el.dataset.kill + '？')) return;
      await fetch('/api/jobs', {method:'POST', headers:hdrs(),
        body: JSON.stringify({action:'kill', id: el.dataset.kill})});
      loadJobs();
    };
  });
}

let _workbenchInit = false;
export function initWorkbench() {
  if (_workbenchInit) return;
  _workbenchInit = true;
  if ($('treeBtn')) $('treeBtn').onclick = openTree;
if ($('subPillBtn') && $('subPop')){
  const subPopCtrl = createFloatingPopover({
    trigger: $('subPillBtn'),
    popover: $('subPop'),
    placement: 'bottom-end',
    maxWidth: 360,
    maxHeight: 420,
    onOpen: () => refreshSubagentPill(store.session),
  });
  $('subPillBtn').onclick = (e) => {
    e.stopPropagation();
    subPopCtrl.toggle();
  };
}

if ($('subPanel')){
  $('subPanel').querySelectorAll('[data-close="subPanel"]').forEach(btn => {
    btn.addEventListener('click', _stopSubModalPoll);
  });
  $('subPanel').addEventListener('click', (e) => {
    if (e.target === $('subPanel')) _stopSubModalPoll();
  });
}
if ($('subPanelRefresh')){
  $('subPanelRefresh').onclick = () => {
    if (_subCurId) _loadSubagentModal(_subCurId, _subCurRole);
  };
}

  if ($('newWtBtn')) $('newWtBtn').onclick = () => openWorktreeModal('');
if ($('wtCreateGo')){
  $('wtCreateGo').onclick = async () => {
    const btn = $('wtCreateGo'), errBox = $('wtErrBox');
    const dir = ($('wtDirInp').value || '').trim();
    const branch = ($('wtBranchInp').value || '').trim();
    const base = ($('wtBaseInp').value || '').trim();
    btn.disabled = true; btn.textContent = '创建 Worktree 中…';
    if (errBox){ errBox.style.display = 'none'; errBox.textContent = ''; }
    try{
      const r = await fetch('/api/git/worktree/create', {
        method:'POST', headers:hdrs(),
        body: JSON.stringify({
          dir, branch, base, createSession: true,
          model: sel.value.startsWith('relay:') ? '' : (sel.value || '')
        })
      });
      const c = await r.json();
      if (!r.ok || c.error) throw new Error(c.error || ('HTTP ' + r.status));
      $('wtPanel').classList.remove('on');
      const wt = c.worktree || null;
      if (wt && wt.path) store.WB_DIFF_DIR = wt.path;
      if (c.session){
        store.session = c.session;
        store.HIST_PAGE = {sid: store.session, start: 0, total: 0, hasMore: false, userBefore: 0, loading: false};
        try{ localStorage.setItem('agy_last_sid', store.session); }catch(_){}
        if (Array.isArray(c.models) && c.models.length) fillModels(c.models);
        else if (c.loggedOut){ store._acpLoggedOut = true; fillModels([], {forceClear: true}); }
        if (!sel.value.startsWith('relay:')){ store.useRelay = null; store.relaySid = null; }
        else { store.relaySid = store.session; }
        restoreDraft(store.session);
        updateWorktreeBadge(wt, wt ? wt.path : '');
        hTitle.textContent = wt ? ('🌿 ' + wt.branch) : '新对话';
        welcome();
        syncStreamUI();
        refreshSessions();
        toggleSide(false);
      }
      toast('🌿 已创建隔离 Worktree：' + (wt ? wt.branch : '完成'));
    }catch(e){
      if (errBox){ errBox.style.display = 'block'; errBox.textContent = '创建失败：' + (e.message || e); }
    }finally{
      btn.disabled = false; btn.textContent = '🌿 创建隔离 Worktree 并开启会话';
    }
  };
}

$('wbTabs').querySelectorAll('.wbtab').forEach(el => {
  el.onclick = () => openWorkbench(el.dataset.wbt);
});
$('wbRefresh').onclick = loadWorkbench;
$('wbBtn').onclick = () => openWorkbench();
$('wbTopBtn').onclick = () => openWorkbench();
// 启动后预拉一次技能列表，供 / 补全菜单直接使用
setTimeout(async () => {
  try{
    const r = await fetch('/api/workbench?session=' + encodeURIComponent(store.session || ''), {headers: hdrs()});
    if (r.ok) store.WB_SKILLS = (await r.json()).skills || [];
  }catch(e){}
}, 1500);

/* ---------- PWA ---------- */
$('taskBtn').onclick = () => { $('taskPanel').classList.add('on'); loadTasks(); };
$('tkAdd').onclick = async () => {
  const payload = $('tkPayload').value.trim();
  if (!payload) return toast('写点内容');
  const r = await fetch('/api/tasks', {method:'POST', headers:hdrs(),
    body: JSON.stringify({action:'add', name:$('tkName').value.trim(),
      kind:$('tkKind').value, payload, every:$('tkEvery').value})});
  const c = await r.json();
  if (c.error) return toast(c.error);
  $('tkPayload').value = ''; $('tkName').value = '';
  toast('已添加'); loadTasks();
};

/* ---------- 后台任务 ---------- */
$('jobBtn').onclick = () => {
  $('jobPanel').classList.add('on');
  loadJobs();
  clearInterval(jobTimer);
  jobTimer = setInterval(() => {
    if (!$('jobPanel').classList.contains('on')){ clearInterval(jobTimer); return; }
    loadJobs();
  }, 3000);
};
$('jobRefresh').onclick = loadJobs;
$('jobClean').onclick = async () => {
  await fetch('/api/jobs', {method:'POST', headers:hdrs(),
    body: JSON.stringify({action:'clean'})});
  loadJobs(); toast('已清理');
};

/* ---------- 用量与官方剩余额度 ---------- */
}
