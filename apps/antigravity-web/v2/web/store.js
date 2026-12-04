/**
 * Fine-grained @preact/signals store + fetch ReadableStream self-healing SSE engine.
 * - Replaces native EventSource (immune to iOS Safari 30-60s half-open TCP freeze).
 * - Applies events via targeted signal mutation (no full-tree Redux cloning).
 */

import { signal } from '@preact/signals';

export const state = {
  boot: signal(null),
  sessions: signal([]),
  currentSid: signal(''),
  messages: signal([]),
  streamingTail: signal({ messageId: '', partIdx: 0, kind: 'text', text: '', charOffset: 0 }),
  pendingApprovals: signal([]),
  inFlight: signal(false),
  connState: signal('idle'), // idle | live | reconnecting
  lastSeq: signal(0),
  selectedRuntime: signal('acp'), // 'acp' or 'relay:<provider_id>'
  selectedModel: signal(''),
  chatMode: signal('agent'), // agent | chat | plan
  leftOpen: signal(window.innerWidth > 900),
  rightOpen: signal(false),
  inspectorTab: signal('receipt'), // receipt | context | system
  selectedReceipt: signal(null),
  contextInfo: signal(null),
  checkpoints: signal([]),
  searchHits: signal([]),
  focusedApprovalId: signal(''),
  focusedApprovalOtk: signal(''),
  needAuth: signal(false),
};

let _streamAbort = null;
let _reconnectTimer = null;
let _heartbeatTimer = null;
let _tailFlushRaf = 0;
let _pendingTail = null;

export function saveToken(tok) {
  const clean = String(tok || '').trim();
  try {
    if (clean) {
      localStorage.setItem('atok', clean);
      localStorage.setItem('agweb_v2_tok', clean);
    }
  } catch (_e) {}
  return clean;
}

function getToken() {
  const qs = new URLSearchParams(location.search);
  const t = qs.get('t');
  if (t) return saveToken(t);
  try {
    // Seamlessly inherit r15's already-saved `atok` so iPad users never re-enter anything!
    return localStorage.getItem('atok') || localStorage.getItem('agweb_v2_tok') || '';
  } catch (_e) {
    return '';
  }
}

export async function api(path, opts = {}) {
  const tok = getToken();
  const headers = Object.assign({ 'Content-Type': 'application/json' }, opts.headers || {});
  if (tok) headers['Authorization'] = `Bearer ${tok}`;
  const resp = await fetch(path, Object.assign({}, opts, { headers, credentials: 'same-origin' }));
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const err = new Error(data.detail || data.error || `HTTP ${resp.status}`);
    err.status = resp.status;
    err.data = data;
    throw err;
  }
  return data;
}

function clearStreamingTail(nextTail = { messageId: '', partIdx: 0, kind: 'text', text: '', charOffset: 0 }) {
  if (_tailFlushRaf) {
    clearTimeout(_tailFlushRaf);
    _tailFlushRaf = 0;
  }
  _pendingTail = null;
  state.streamingTail.value = nextTail;
}

function scheduleTailUpdate(nextTail) {
  _pendingTail = nextTail;
  if (_tailFlushRaf) return;
  // 15fps throttle (~66ms) to protect iPad Safari battery & frame pacing
  _tailFlushRaf = setTimeout(() => {
    _tailFlushRaf = 0;
    if (_pendingTail) {
      state.streamingTail.value = _pendingTail;
      _pendingTail = null;
    }
  }, 66);
}

function upsertMessage(mutator) {
  const cur = state.messages.value;
  const next = mutator(cur.slice());
  state.messages.value = next;
}

export function applyFrame(frame) {
  if (!frame || typeof frame !== 'object') return;
  if (frame.seq && frame.seq > state.lastSeq.value) {
    state.lastSeq.value = frame.seq;
  }

  if (frame.type === 'catchup_snapshot' && frame.snapshot) {
    const snap = frame.snapshot;
    state.inFlight.value = true;
    const ap = snap.active_part || { part_idx: 0, kind: 'text', text: '', char_offset: 0 };
    const flushedText = (snap.flushing_parts || []).map((p) => p.text || '').join('');
    state.streamingTail.value = {
      messageId: snap.message_id || '',
      partIdx: ap.part_idx || 0,
      kind: ap.kind || 'text',
      text: flushedText + (ap.text || ''),
      charOffset: ap.char_offset || 0,
    };
    return;
  }

  if (frame.type === 'delta') {
    const prev = _pendingTail || state.streamingTail.value;
    const sameMsg = prev.messageId === frame.message_id && prev.partIdx === frame.part_idx && prev.kind === (frame.part_kind || 'text');
    const nextText = sameMsg ? prev.text + (frame.delta || '') : (frame.delta || '');
    scheduleTailUpdate({
      messageId: frame.message_id || '',
      partIdx: frame.part_idx || 0,
      kind: frame.part_kind || 'text',
      text: nextText,
      charOffset: frame.char_offset || nextText.length,
    });
    return;
  }

  if (frame.type === 'approval.req') {
    const exists = state.pendingApprovals.value.some((a) => a.req_id === frame.req_id);
    if (!exists) {
      state.pendingApprovals.value = [...state.pendingApprovals.value, frame];
    }
    return;
  }

  if (frame.type !== 'event') return;
  const { kind, message_id: mid, turn_id: tid, payload = {} } = frame;

  if (kind === 'msg.user' && mid) {
    upsertMessage((list) => {
      if (list.some((m) => m.message_id === mid)) return list;
      list.push({
        message_id: mid,
        turn_id: tid,
        role: 'user',
        status: 'final',
        parts: [{ kind: 'text', text: payload.text || '' }],
        text_plain: payload.text || '',
        model: payload.model || '',
      });
      return list;
    });
    return;
  }

  if (kind === 'turn.start' && mid) {
    state.inFlight.value = true;
    state.streamingTail.value = { messageId: mid, partIdx: 0, kind: 'text', text: '', charOffset: 0 };
    upsertMessage((list) => {
      if (list.some((m) => m.message_id === mid)) return list;
      list.push({
        message_id: mid,
        turn_id: tid,
        role: 'assistant',
        status: 'running',
        parts: [],
        text_plain: '',
        model: payload.model || '',
      });
      return list;
    });
    return;
  }

  if ((kind === 'msg.part' || kind === 'tool.call' || kind === 'tool.result' || kind === 'error') && mid) {
    if (kind === 'msg.part') {
      // Clear tail if it was flushed to DB
      const curTail = _pendingTail || state.streamingTail.value;
      if (curTail.messageId === mid && curTail.partIdx === payload.part_idx) {
        clearStreamingTail({ messageId: mid, partIdx: (payload.part_idx || 0) + 1, kind: 'text', text: '', charOffset: 0 });
      }
    }
    upsertMessage((list) => {
      const idx = list.findIndex((m) => m.message_id === mid);
      const target = idx >= 0
        ? Object.assign({}, list[idx], { parts: (list[idx].parts || []).slice() })
        : { message_id: mid, turn_id: tid, role: 'assistant', status: 'running', parts: [], text_plain: '', model: '' };

      if (kind === 'msg.part') {
        const pIdx = target.parts.findIndex((p) => p.kind === (payload.part_kind || 'text') && p.part_idx === payload.part_idx);
        const item = { kind: payload.part_kind || 'text', part_idx: payload.part_idx, text: payload.text || '' };
        if (pIdx >= 0) target.parts[pIdx] = item;
        else target.parts.push(item);
      } else if (kind === 'tool.call') {
        target.parts.push({ kind: 'tool_call', call_id: payload.call_id, name: payload.name, args: payload.args || {} });
      } else if (kind === 'tool.result') {
        target.parts.push({ kind: 'tool_result', call_id: payload.call_id, name: payload.name, ok: payload.ok !== false, summary: payload.summary || '' });
      } else if (kind === 'error') {
        target.parts.push({ kind: 'error', message: payload.message || 'Unknown error' });
      }
      if (idx >= 0) list[idx] = target;
      else list.push(target);
      return list;
    });
    return;
  }

  if (kind === 'approval.res' && payload.req_id) {
    state.pendingApprovals.value = state.pendingApprovals.value.filter((a) => a.req_id !== payload.req_id);
    return;
  }

  if (kind === 'turn.end') {
    const curTail = _pendingTail || state.streamingTail.value;
    state.inFlight.value = false;
    clearStreamingTail();
    if (mid) {
      upsertMessage((list) => {
        const idx = list.findIndex((m) => m.message_id === mid);
        if (idx >= 0) {
          const target = Object.assign({}, list[idx], {
            status: payload.status || 'final',
            parts: (list[idx].parts || []).slice(),
          });
          // Defense-in-depth: never wipe uncommitted streaming tail on turn.end
          if (curTail && curTail.messageId === mid && curTail.text) {
            const exists = target.parts.some((p) => p.kind === curTail.kind && p.part_idx === curTail.partIdx);
            if (!exists) {
              target.parts.push({ kind: curTail.kind || 'text', part_idx: curTail.partIdx || 0, text: curTail.text });
            }
          }
          list[idx] = target;
        }
        return list;
      });
    }
    refreshContext(state.currentSid.value).catch(() => {});
  }
}

export function disconnectStream() {
  if (_reconnectTimer) { clearTimeout(_reconnectTimer); _reconnectTimer = null; }
  if (_heartbeatTimer) { clearTimeout(_heartbeatTimer); _heartbeatTimer = null; }
  if (_streamAbort) { _streamAbort.abort(); _streamAbort = null; }
  state.connState.value = 'idle';
}

export async function connectStream(sid) {
  disconnectStream();
  if (!sid) return;
  const ctrl = new AbortController();
  _streamAbort = ctrl;
  state.connState.value = 'reconnecting';

  const resetWatchdog = () => {
    if (_heartbeatTimer) clearTimeout(_heartbeatTimer);
    // 15s watchdog beats Safari 30-60s frozen TCP hang
    _heartbeatTimer = setTimeout(() => {
      if (_streamAbort === ctrl) {
        ctrl.abort();
      }
    }, 15000);
  };

  try {
    const tok = getToken();
    const headers = { Accept: 'text/event-stream', 'Last-Event-ID': String(state.lastSeq.value || 0) };
    if (tok) headers['Authorization'] = `Bearer ${tok}`;
    const resp = await fetch(`/api/sessions/${encodeURIComponent(sid)}/events?last_seq=${state.lastSeq.value || 0}`, {
      headers,
      credentials: 'same-origin',
      signal: ctrl.signal,
    });
    if (!resp.ok || !resp.body) throw new Error(`SSE HTTP ${resp.status}`);
    state.connState.value = 'live';
    resetWatchdog();

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      resetWatchdog();
      buf += decoder.decode(value, { stream: true });
      const chunks = buf.split('\n\n');
      buf = chunks.pop() || '';
      for (const raw of chunks) {
        const lines = raw.split('\n');
        for (const ln of lines) {
          if (ln.startsWith('data:')) {
            const txt = ln.slice(5).trim();
            if (!txt) continue;
            try { applyFrame(JSON.parse(txt)); } catch (_e) {}
          }
        }
      }
    }
  } catch (_e) {
    // Expected on abort or background sleep
  } finally {
    if (_heartbeatTimer) { clearTimeout(_heartbeatTimer); _heartbeatTimer = null; }
    if (_streamAbort === ctrl && state.currentSid.value === sid) {
      state.connState.value = 'reconnecting';
      _reconnectTimer = setTimeout(() => {
        if (state.currentSid.value === sid) connectStream(sid);
      }, 600);
    }
  }
}

export async function loadBootstrap() {
  let b;
  try {
    b = await api('/api/bootstrap');
    state.needAuth.value = false;
  } catch (e) {
    if (e && e.status === 401) {
      state.needAuth.value = true;
      return;
    }
    throw e;
  }
  state.boot.value = b;
  state.sessions.value = b.sessions || [];
  state.pendingApprovals.value = b.pending_approvals || [];

  // Default model selection: prefer official model, fallback to first relay provider
  if (!state.selectedModel.value) {
    if ((b.official_models || []).length > 0) {
      state.selectedRuntime.value = 'acp';
      state.selectedModel.value = b.official_models[0].id;
    } else if ((b.providers || []).length > 0) {
      const p = b.providers.find((x) => (x.models || []).length > 0);
      if (p) {
        state.selectedRuntime.value = `relay:${p.id}`;
        state.selectedModel.value = p.models[0];
      }
    }
  }

  const savedSid = (() => { try { return localStorage.getItem('agweb_v2_sid') || ''; } catch (_e) { return ''; } })();
  const pick = (b.sessions || []).find((s) => s.id === savedSid) || (b.sessions || [])[0];
  if (pick) {
    await openSession(pick.id);
  } else {
    await createNewSession();
  }
}

export async function openSession(sid) {
  if (!sid) return;
  disconnectStream();
  state.currentSid.value = sid;
  try { localStorage.setItem('agweb_v2_sid', sid); } catch (_e) {}
  state.messages.value = [];
  state.streamingTail.value = { messageId: '', partIdx: 0, kind: 'text', text: '', charOffset: 0 };
  const data = await api(`/api/sessions/${encodeURIComponent(sid)}/messages`);
  state.messages.value = data.messages || [];
  state.lastSeq.value = (data.session && data.session.head_seq) || 0;
  state.inFlight.value = Boolean(data.session && data.session.in_flight_turn_id);
  state.pendingApprovals.value = data.pending_approvals || [];
  if (data.catchup_snapshot) {
    applyFrame({ type: 'catchup_snapshot', snapshot: data.catchup_snapshot });
  }
  connectStream(sid);
  refreshContext(sid).catch(() => {});
  refreshCheckpoints(sid).catch(() => {});
}

export async function createNewSession() {
  const rt = state.selectedRuntime.value === 'acp' ? 'acp' : 'relay';
  const res = await api('/api/sessions', {
    method: 'POST',
    body: JSON.stringify({ runtime: rt, model: state.selectedModel.value }),
  });
  const sess = res.session;
  state.sessions.value = [sess, ...state.sessions.value.filter((x) => x.id !== sess.id)];
  await openSession(sess.id);
}

export async function refreshContext(sid) {
  if (!sid) return;
  const info = await api(`/api/context/${encodeURIComponent(sid)}`);
  state.contextInfo.value = info;
}

export async function refreshCheckpoints(sid) {
  if (!sid) return;
  const res = await api(`/api/sessions/${encodeURIComponent(sid)}/checkpoints`);
  state.checkpoints.value = res.checkpoints || [];
}

export async function revertHunk(sid, workspaceDir, patchText) {
  const res = await api(`/api/sessions/${encodeURIComponent(sid)}/revert/hunk`, {
    method: 'POST',
    body: JSON.stringify({ workspace_dir: workspaceDir, patch_text: patchText }),
  });
  await refreshCheckpoints(sid);
  return res;
}

export async function revertTurn(sid, turnId) {
  const res = await api(`/api/sessions/${encodeURIComponent(sid)}/revert/turn`, {
    method: 'POST',
    body: JSON.stringify({ turn_id: turnId }),
  });
  await refreshCheckpoints(sid);
  return res;
}

export async function sendTurn(text) {
  const sid = state.currentSid.value;
  if (!sid || !text.trim()) return;
  const rtVal = state.selectedRuntime.value;
  const isAcp = rtVal === 'acp';
  const providerId = isAcp ? '' : rtVal.replace(/^relay:/, '');
  const clientMsgId = `cm_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
  await api(`/api/sessions/${encodeURIComponent(sid)}/turns`, {
    method: 'POST',
    body: JSON.stringify({
      text: text.trim(),
      runtime: isAcp ? 'acp' : 'relay',
      provider_id: providerId,
      model: state.selectedModel.value,
      mode: state.chatMode.value,
      client_msg_id: clientMsgId,
    }),
  });
  const sList = await api('/api/sessions');
  state.sessions.value = sList.sessions || state.sessions.value;
}

export async function sendSteer(text) {
  const sid = state.currentSid.value;
  if (!sid || !text.trim()) return;
  await api(`/api/sessions/${encodeURIComponent(sid)}/steer`, {
    method: 'POST',
    body: JSON.stringify({ text: text.trim() }),
  });
}

export async function cancelCurrentTurn() {
  const sid = state.currentSid.value;
  if (!sid) return;
  await api(`/api/sessions/${encodeURIComponent(sid)}/cancel`, { method: 'POST', body: '{}' });
}

export async function respondApproval(reqId, approved, token = null) {
  await api(`/api/approvals/${encodeURIComponent(reqId)}`, {
    method: 'POST',
    body: JSON.stringify({ approved: Boolean(approved), token }),
  });
  state.pendingApprovals.value = state.pendingApprovals.value.filter((a) => a.req_id !== reqId);
}

// Safari visibilitychange instant self-heal (<200ms reconnect with Last-Event-ID)
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible' && state.currentSid.value) {
    setTimeout(() => {
      if (state.currentSid.value) connectStream(state.currentSid.value);
    }, 120);
  }
});
