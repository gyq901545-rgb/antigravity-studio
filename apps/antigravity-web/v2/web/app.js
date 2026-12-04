/**
 * Antigravity Web v2 — iPad & Mobile Workbench (Preact + htm + signals, zero build).
 * Layout: 1 clean conversation thread + 2 explicit-button drawers (no horizontal swipe conflicts).
 */

import { h, render } from 'preact';
import { useEffect, useRef, useState } from 'preact/hooks';
import htm from 'htm';
import {
  api,
  cancelCurrentTurn,
  createNewSession,
  loadBootstrap,
  openSession,
  refreshCheckpoints,
  refreshContext,
  respondApproval,
  revertHunk,
  revertTurn,
  saveToken,
  sendSteer,
  sendTurn,
  state,
} from './store.js';
import { renderCachedBlock, renderMarkdownFull, splitFrozenAndTail } from './markdown.js';

const html = htm.bind(h);

// Bind iOS visualViewport height so soft keyboard never pushes topbar off-screen
function syncVisualViewport() {
  const vh = window.visualViewport ? window.visualViewport.height : window.innerHeight;
  document.documentElement.style.setProperty('--vvh', `${Math.round(vh)}px`);
}
if (window.visualViewport) {
  window.visualViewport.addEventListener('resize', syncVisualViewport);
}
window.addEventListener('resize', syncVisualViewport);
syncVisualViewport();

function StreamingMarkdown({ text, active }) {
  if (!active) {
    return html`<div class="md" dangerouslySetInnerHTML=${{ __html: renderMarkdownFull(text) }} />`;
  }
  const { frozen, tail } = splitFrozenAndTail(text);
  return html`
    <div class="md">
      ${frozen.map((blk, i) => html`<div key=${i} dangerouslySetInnerHTML=${{ __html: renderCachedBlock(blk) }} />`)}
      ${tail ? html`<div dangerouslySetInnerHTML=${{ __html: renderMarkdownFull(tail) }} />` : null}
    </div>
  `;
}

function MessageRow({ msg }) {
  const tail = state.streamingTail.value;
  const isTailTarget = tail.messageId === msg.message_id && tail.text;
  const selRec = state.selectedReceipt.value;

  const openReceipt = (item) => {
    state.selectedReceipt.value = item;
    state.inspectorTab.value = 'receipt';
    state.rightOpen.value = true;
  };

  if (msg.role === 'user') {
    const text = (msg.parts || []).filter((p) => p.kind === 'text').map((p) => p.text).join('\n') || msg.text_plain || '';
    return html`
      <div class="msg user">
        <div class="bubble">${text}</div>
      </div>
    `;
  }

  return html`
    <div class="msg assistant">
      <div class="msg-meta">
        <span>${msg.model || 'Assistant'}</span>
        ${msg.status === 'running' ? html`<span class="dot" />` : html`<span>${msg.status}</span>`}
      </div>
      <div class="bubble">
        ${(msg.parts || []).map((p, idx) => {
          if (p.kind === 'text') {
            return html`<${StreamingMarkdown} key=${`t-${idx}`} text=${p.text} active=${false} />`;
          }
          if (p.kind === 'think') {
            return html`
              <div key=${`th-${idx}`} class="think-line" onClick=${() => openReceipt({ type: 'think', name: '思考过程', content: p.text })}>
                ▸ 思考过程（${(p.text || '').length} 字 · 点开查看）
              </div>
            `;
          }
          if (p.kind === 'tool_call') {
            const active = selRec && selRec.call_id === p.call_id && selRec.type === 'tool_call';
            return html`
              <button key=${`tc-${idx}`} class=${`receipt-row ${active ? 'selected' : ''}`} onClick=${() => openReceipt({ type: 'tool_call', call_id: p.call_id, name: p.name, args: p.args })}>
                <span>▸</span>
                <span class="r-name">${p.name}</span>
                <span class="r-sum">${JSON.stringify(p.args || {}).slice(0, 90)}</span>
              </button>
            `;
          }
          if (p.kind === 'tool_result') {
            const active = selRec && selRec.call_id === p.call_id && selRec.type === 'tool_result';
            return html`
              <button key=${`tr-${idx}`} class=${`receipt-row ${active ? 'selected' : ''}`} onClick=${() => openReceipt({ type: 'tool_result', call_id: p.call_id, name: p.name, ok: p.ok, summary: p.summary })}>
                <span class=${p.ok ? 'r-ok' : 'r-err'}>${p.ok ? '✓' : '✗'}</span>
                <span class="r-name">${p.name}</span>
                <span class="r-sum">${(p.summary || '').slice(0, 100)}</span>
              </button>
            `;
          }
          if (p.kind === 'error') {
            return html`<div key=${`e-${idx}`} class="err-banner">⚠ ${p.message}</div>`;
          }
          return null;
        })}
        ${isTailTarget
          ? (tail.kind === 'think'
              ? html`<div class="think-line">⏳ 思考中（${tail.text.length} 字）…</div>`
              : html`<${StreamingMarkdown} text=${tail.text} active=${true} />`)
          : null}
      </div>
    </div>
  `;
}

function LeftDrawer() {
  const [q, setQ] = useState('');
  const [importing, setImporting] = useState(false);

  const onSearch = async (val) => {
    setQ(val);
    if (!val.trim()) {
      state.searchHits.value = [];
      return;
    }
    try {
      const r = await api(`/api/search?q=${encodeURIComponent(val.trim())}`);
      state.searchHits.value = r.hits || [];
    } catch (_e) {}
  };

  const onImport = async () => {
    setImporting(true);
    try {
      await api('/api/import/r15', { method: 'POST', body: JSON.stringify({ limit: 50 }) });
      const r = await api('/api/sessions');
      state.sessions.value = r.sessions || [];
    } finally {
      setImporting(false);
    }
  };

  return html`
    <aside class=${`drawer-left ${state.leftOpen.value ? '' : 'collapsed'}`}>
      <div class="side-head">
        <button class="btn primary" style="flex:1" onClick=${() => createNewSession()}>＋ 新会话</button>
        <button class="btn" disabled=${importing} onClick=${onImport} title="幂等导入 r15 历史">${importing ? '导入中…' : '导入r15'}</button>
      </div>
      <div class="search-box">
        <input value=${q} onInput=${(e) => onSearch(e.target.value)} placeholder="FTS5 秒搜全部历史…" />
      </div>
      <div class="sess-list">
        ${q.trim() && state.searchHits.value.length > 0
          ? state.searchHits.value.map((h, i) => html`
              <button key=${i} class="sess-item" onClick=${() => { openSession(h.session_id); if (window.innerWidth <= 900) state.leftOpen.value = false; }}>
                <div class="st">${h.snippet}</div>
                <div class="sm"><span>${h.role}</span><span>${h.session_id.slice(0, 8)}</span></div>
              </button>
            `)
          : state.sessions.value.map((s) => html`
              <button
                key=${s.id}
                class=${`sess-item ${s.id === state.currentSid.value ? 'active' : ''}`}
                onClick=${() => { openSession(s.id); if (window.innerWidth <= 900) state.leftOpen.value = false; }}
              >
                <div class="st">${s.title || '未命名会话'}</div>
                <div class="sm">
                  ${s.in_flight_turn_id ? html`<span class="dot" />` : null}
                  <span>${s.runtime}</span>
                  <span>${s.model ? s.model.slice(0, 20) : ''}</span>
                </div>
              </button>
            `)}
      </div>
    </aside>
  `;
}

function RightInspector() {
  const tab = state.inspectorTab.value;
  const rec = state.selectedReceipt.value;
  const ctx = state.contextInfo.value;
  const cps = state.checkpoints.value || [];
  const boot = state.boot.value;
  const [notice, setNotice] = useState('');

  const onRevertHunk = async (ws, patchText) => {
    setNotice('');
    try {
      await revertHunk(state.currentSid.value, ws, patchText);
      setNotice('已精确撤回该代码块 (Hunk) ✓');
    } catch (e) {
      setNotice(`撤回失败: ${e.message}`);
    }
  };

  const onRevertTurn = async (turnId) => {
    setNotice('');
    try {
      const r = await revertTurn(state.currentSid.value, turnId);
      setNotice(`已回退本轮改动 (${(r.reverted_files || []).length} 个文件) ✓`);
    } catch (e) {
      setNotice(`回退失败: ${e.message}`);
    }
  };

  const onTestNotify = async () => {
    setNotice('');
    try {
      const r = await api('/api/notify/test', { method: 'POST', body: '{}' });
      setNotice(r.sent && r.sent.length ? `推送成功: ${r.sent.join(', ')}` : '当前尚未配置 Bark/Telegram 通道');
    } catch (e) {
      setNotice(`测试推送失败: ${e.message}`);
    }
  };

  const onSwitchR15 = async () => {
    if (!window.confirm('确认 2 秒切回老版 r15？（你的历史数据与配置全部保留）')) return;
    setNotice('正在切回老版 r15，3 秒后自动刷新页面…');
    try {
      await api('/api/system/switch-r15', { method: 'POST', body: '{}' });
      setTimeout(() => location.reload(), 3200);
    } catch (e) {
      setNotice(`切换失败: ${e.message}`);
    }
  };

  return html`
    <aside class=${`drawer-right ${state.rightOpen.value ? '' : 'collapsed'}`}>
      <div class="insp-tabs">
        <button class=${`insp-tab ${tab === 'receipt' ? 'active' : ''}`} onClick=${() => { state.inspectorTab.value = 'receipt'; }}>回执</button>
        <button class=${`insp-tab ${tab === 'timetravel' ? 'active' : ''}`} onClick=${() => { state.inspectorTab.value = 'timetravel'; refreshCheckpoints(state.currentSid.value); }}>时间旅行</button>
        <button class=${`insp-tab ${tab === 'context' ? 'active' : ''}`} onClick=${() => { state.inspectorTab.value = 'context'; refreshContext(state.currentSid.value); }}>上下文</button>
        <button class=${`insp-tab ${tab === 'system' ? 'active' : ''}`} onClick=${() => { state.inspectorTab.value = 'system'; }}>系统</button>
        <button class="icon-btn" style="min-width:36px;min-height:36px" onClick=${() => { state.rightOpen.value = false; }}>✕</button>
      </div>
      <div class="insp-body">
        ${notice ? html`<div class="kv-card" style="border-color:var(--accent)">${notice}</div>` : null}
        ${tab === 'receipt' ? (
          rec
            ? html`
                <div class="kv-card">
                  <strong>${rec.name}</strong> (${rec.type})
                  <pre>${rec.content || rec.summary || JSON.stringify(rec.args || rec, null, 2)}</pre>
                </div>
              `
            : html`<div style="color:var(--muted)">点击对话中的任意一行工具回执或思考折叠条，在此查看完整详情。</div>`
        ) : null}

        ${tab === 'timetravel' ? (
          cps.length > 0
            ? cps.map((cp) => html`
                <div key=${cp.turn_id} class="kv-card">
                  <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px">
                    <strong>轮次 ${cp.turn_id.slice(-6)} · ${cp.mode}</strong>
                    <button class="btn danger" style="min-height:32px;font-size:12px" onClick=${() => onRevertTurn(cp.turn_id)}>⏪ 回退整轮</button>
                  </div>
                  <div style="font-size:11px;color:var(--muted);margin-bottom:6px">文件: ${(cp.files || []).join(', ') || '无改动'}</div>
                  ${(cp.hunks || []).map((hk) => html`
                    <div key=${hk.id} class="hunk-box">
                      <div class="hunk-head">
                        <span>${hk.file} (+${hk.added}/-${hk.removed})</span>
                        <button class="btn" style="min-height:28px;font-size:11px" onClick=${() => onRevertHunk(cp.workspace_dir, hk.patch_text)}>↩ 撤回此块</button>
                      </div>
                      <pre>${hk.patch_text.slice(0, 1200)}</pre>
                    </div>
                  `)}
                </div>
              `)
            : html`<div style="color:var(--muted)">当前会话暂无代码检查点（在 Git 仓库下执行任务会自动生成零拷贝 Shadow Git 快照）。</div>`
        ) : null}

        ${tab === 'context' ? (
          ctx
            ? html`
                <div class="kv-card">
                  <div><strong>当前会话</strong>：${(ctx.session && ctx.session.id || '').slice(0, 14)}</div>
                  <div><strong>运行时</strong>：${ctx.session && ctx.session.runtime} · ${ctx.session && ctx.session.model}</div>
                  <div><strong>消息数 / 工具调用</strong>：${ctx.message_count} / ${ctx.tool_call_count}</div>
                  <div><strong>估算 Token</strong>：~${ctx.est_tokens} (${ctx.total_chars} chars)</div>
                </div>
              `
            : html`<div style="color:var(--muted)">加载上下文构成中…</div>`
        ) : null}

        ${tab === 'system' ? html`
          <div class="kv-card">
            <div><strong>版本</strong>：${boot && boot.version}</div>
            <div><strong>当前进程 RSS</strong>：${boot && boot.rss_mb} MB</div>
            <div><strong>网络策略</strong>：${boot && boot.policies && boot.policies.network}</div>
            <div><strong>后台授权策略</strong>：${boot && boot.policies && boot.policies.unattended}</div>
            <div><strong>官方 ACP 状态</strong>：${boot && boot.acp && boot.acp.ready ? '在线' : '按需懒启动'}</div>
          </div>
          <div class="kv-card">
            <div><strong>A1 锁屏推送通道</strong></div>
            <div style="font-size:12px;color:var(--muted);margin:4px 0">
              Bark: ${boot && boot.notify && boot.notify.bark_configured ? '已配置' : '未配置'} ·
              Telegram: ${boot && boot.notify && boot.notify.telegram_configured ? '已配置' : '未配置'}
            </div>
            <button class="btn" style="margin-top:6px" onClick=${onTestNotify}>🔔 发送测试推送</button>
          </div>
          <div class="kv-card">
            <div><strong>版本切换（2 秒冷备逃生）</strong></div>
            <div style="font-size:12px;color:var(--muted);margin:4px 0">老版 r15 原封未动，随时可一键切回，零数据丢失。</div>
            <button class="btn danger" style="margin-top:6px" onClick=${onSwitchR15}>⏪ 2秒切回老版 r15</button>
          </div>
        ` : null}
      </div>
    </aside>
  `;
}

function Workbench() {
  const [draft, setDraft] = useState('');
  const [errMsg, setErrMsg] = useState('');
  const [authInput, setAuthInput] = useState('');
  const threadRef = useRef(null);

  useEffect(() => {
    const qs = new URLSearchParams(location.search);
    const appId = qs.get('approval') || '';
    const otk = qs.get('otk') || '';
    if (appId) {
      state.focusedApprovalId.value = appId;
      state.focusedApprovalOtk.value = otk;
    }
    loadBootstrap().catch((e) => setErrMsg(e.message));
  }, []);

  if (state.needAuth.value) {
    const onUnlock = async () => {
      if (!authInput.trim()) return;
      saveToken(authInput.trim());
      setErrMsg('');
      try {
        await loadBootstrap();
      } catch (e) {
        setErrMsg(e.message);
      }
    };
    return html`
      <div style="display:flex;align-items:center;justify-content:center;height:var(--vvh);padding:20px;background:var(--bg)">
        <div class="kv-card" style="max-width:360px;width:100%;padding:20px;display:flex;flex-direction:column;gap:12px">
          <div style="font-weight:600;font-size:16px">🔑 解锁 Antigravity v2</div>
          <div style="font-size:12px;color:var(--muted)">新设备首次访问需输入一次访问密码（之后自动记住，老设备从 r15 切过来会自动免密继承）。</div>
          ${errMsg ? html`<div class="err-banner">⚠ ${errMsg}</div>` : null}
          <input
            type="password"
            value=${authInput}
            onInput=${(e) => setAuthInput(e.target.value)}
            onKeyDown=${(e) => { if (e.key === 'Enter') onUnlock(); }}
            placeholder="粘贴访问密码…"
            style="height:42px;padding:0 12px;border-radius:9px;border:1px solid var(--border);background:var(--surface);color:var(--text);font-size:14px"
          />
          <button class="btn primary" style="height:42px" onClick=${onUnlock}>进入工作台</button>
        </div>
      </div>
    `;
  }

  const lastPinnedSidRef = useRef('');

  // Always snap to bottom on session switch (rAF x2 + delayed settle for Safari/KaTeX);
  // during streaming inside the same session, stick only when user is already near bottom.
  useEffect(() => {
    const el = threadRef.current;
    if (!el) return;
    const curSid = state.currentSid.value;
    const msgCount = state.messages.value.length;
    if (curSid && msgCount > 0 && lastPinnedSidRef.current !== curSid) {
      lastPinnedSidRef.current = curSid;
      const snap = () => { if (threadRef.current) threadRef.current.scrollTop = threadRef.current.scrollHeight; };
      snap();
      requestAnimationFrame(() => { snap(); requestAnimationFrame(snap); });
      setTimeout(snap, 120);
      return;
    }
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 140;
    if (nearBottom) el.scrollTop = el.scrollHeight;
  }, [state.currentSid.value, state.messages.value.length, state.streamingTail.value.text]);

  const boot = state.boot.value || {};
  const modelOptions = [];
  for (const m of boot.official_models || []) {
    modelOptions.push({ key: `acp::${m.id}`, label: `⚡ 官方 · ${m.name || m.id}`, runtime: 'acp', model: m.id });
  }
  for (const p of boot.providers || []) {
    for (const mid of p.models || []) {
      const meta = (p.modelMeta && p.modelMeta[mid]) || {};
      const disp = meta.name ? `${meta.name}${meta.description ? ' · ' + meta.description : ''}` : mid;
      modelOptions.push({ key: `relay:${p.id}::${mid}`, label: `${p.name} · ${disp}`, runtime: `relay:${p.id}`, model: mid });
    }
  }

  const curOptionKey = `${state.selectedRuntime.value}::${state.selectedModel.value}`;
  const onSelectModel = (val) => {
    const sep = val.indexOf('::');
    if (sep < 0) return;
    state.selectedRuntime.value = val.slice(0, sep);
    state.selectedModel.value = val.slice(sep + 2);
  };

  const onSubmit = async () => {
    const t = draft.trim();
    if (!t) return;
    setErrMsg('');
    setDraft('');
    try {
      if (state.inFlight.value) {
        await sendSteer(t);
      } else {
        await sendTurn(t);
      }
    } catch (e) {
      setErrMsg(e.message);
      setDraft(t);
    }
  };

  const curSess = state.sessions.value.find((s) => s.id === state.currentSid.value);
  const conn = state.connState.value;

  return html`
    <div class="wb">
      <${LeftDrawer} />
      <main class="main-col">
        <header class="topbar">
          <button class=${`icon-btn ${state.leftOpen.value ? 'active' : ''}`} onClick=${() => { state.leftOpen.value = !state.leftOpen.value; }} title="会话侧栏">☰</button>
          <div class="top-title">${(curSess && curSess.title) || 'Antigravity v2'}</div>
          <span class=${`status-pill ${conn === 'live' ? 'live' : conn === 'reconnecting' ? 'reconn' : ''}`}>
            ${conn === 'live' ? '● 在线' : conn === 'reconnecting' ? '↻ 续传中' : '空闲'}
          </span>
          <button class=${`icon-btn ${state.rightOpen.value ? 'active' : ''}`} onClick=${() => { state.rightOpen.value = !state.rightOpen.value; }} title="检查器">⊞</button>
        </header>

        <section class="thread" ref=${threadRef}>
          ${errMsg ? html`<div class="err-banner">⚠ ${errMsg}</div>` : null}
          ${state.messages.value.map((m) => html`<${MessageRow} key=${m.message_id} msg=${m} />`)}
        </section>

        ${state.pendingApprovals.value.map((a) => {
          const isFocus = state.focusedApprovalId.value === a.req_id;
          const tokUse = a.one_time_token || (isFocus ? state.focusedApprovalOtk.value : null);
          return html`
            <div key=${a.req_id} class="approval-dock" style=${isFocus ? 'box-shadow:0 0 0 2px var(--warn)' : ''}>
              <div class="atitle">🛡️ B2 高危操作审批 · ${a.risk_level}</div>
              <div class="asum">${a.summary}</div>
              <div class="aacts">
                <button class="btn ok" onClick=${() => respondApproval(a.req_id, true, tokUse)}>批准执行 (POST)</button>
                <button class="btn danger" onClick=${() => respondApproval(a.req_id, false, tokUse)}>拒绝</button>
              </div>
            </div>
          `;
        })}

        <footer class="composer-wrap">
          <div class="composer-inner">
            <div class="chip-bar">
              <select class="chip-select" value=${curOptionKey} onChange=${(e) => onSelectModel(e.target.value)}>
                ${modelOptions.map((o) => html`<option key=${o.key} value=${o.key}>${o.label}</option>`)}
              </select>
              ${['agent', 'chat', 'plan'].map((md) => html`
                <button
                  key=${md}
                  class=${`mode-pill ${state.chatMode.value === md ? 'active' : ''}`}
                  onClick=${() => { state.chatMode.value = md; }}
                >${md === 'agent' ? 'Agent' : md === 'chat' ? '纯对话' : 'Plan'}</button>
              `)}
            </div>
            <div class="input-row">
              <textarea
                rows="1"
                value=${draft}
                onInput=${(e) => setDraft(e.target.value)}
                onKeyDown=${(e) => {
                  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
                    e.preventDefault();
                    onSubmit();
                  }
                }}
                placeholder=${state.inFlight.value ? '任务进行中：输入内容将作为 📌 下步纠偏注入…' : '输入指令（同会话可随时切换上方模型接力）…'}
              />
              ${state.inFlight.value
                ? html`
                    <button class="btn" onClick=${onSubmit}>📌 纠偏</button>
                    <button class="btn danger" onClick=${() => cancelCurrentTurn()}>停</button>
                  `
                : html`<button class="btn primary" onClick=${onSubmit}>发送</button>`}
            </div>
          </div>
        </footer>
      </main>
      <${RightInspector} />
    </div>
  `;
}

render(html`<${Workbench} />`, document.getElementById('root'));
