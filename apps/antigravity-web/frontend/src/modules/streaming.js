/**
 * Streaming SSE Consumer, Micro-Timeline Tool Cards, Diff View, Stop/Resume & iPad Recovery (Phase 5b ESM).
 */
import { qs, getToken, hasToken, hdrs, apiFetch, prefixUrl, ensureAuthCookie } from '../core/api-auth.js';
import { $, log, inp, hTitle, sendBtn, stopBtn, steerBtn, btwBtn, toast, esc, normTextSig, repaintVisibleLog, fmtN, _fmtElapsed, _fmtThinkSec } from '../core/dom-events.js';
import { iconSvg, thinkIconSvg } from '../core/icons.js';
import {
  CFG, LIVE_STREAMS, _BG_WATCHERS, _STOPPING_PROMISES,
  session, store, _composeBucketKey, _getComposeBucket, syncSessionComposeBucket, migrateNewComposeToSession,
} from '../core/store.js';
import {
  md, renderCheckpointCard, isDuplicateAssistantMsg, makeVerifyBanner,
  appendMsgFiles, appendUsageRecord, addMsg,
} from './rendering.js';
import {
  updateWorktreeBadge, saveSessionCtx, normalizeSessionCtx, updateUsageBar, loadSessionUsage, checkWebUpdate,
  refreshRuntimeStatus, renderRuntimePill, renderSlotCapsule,
} from './status-bar.js';
import {
  invalidateSessionCache, syncSessionFromServer, syncServerAfterRestart, fillModels,
  refreshSessions, newSession, openSession, saveSessionModel, applySavedSessionModel,
  modelSelection, dispatchCurrentRoute, dispatchBoard, dispatchDraftStamp, taskSpaces,
} from './sessions.js';
import { renderModeBar, openModePicker, formatCitationsPrefix, renderChips, autoGrow, saveDraft } from './composer.js';
import { refreshSubagentPill, scheduleSubagentPillRefresh, openFileInWorkbench, openGitDiffInWorkbench } from './workbench.js';

let _evSource = null;
const _SEEN_PENDING_CIDS = new Set();
const _SEEN_PENDING_QIDS = new Set();

/* ==========================================================================
   Phase 5b: Micro-Timeline Tool Cards, Thinking Capsules & Unified Diff View
   ========================================================================== */

export function formatDurationMs(ms) {
  if (ms === null || ms === undefined || ms === '') return '';
  const n = Number(ms);
  if (!Number.isFinite(n) || n < 0) return '';
  if (n < 1000) return Math.round(n) + 'ms';
  if (n < 60000) return (n / 1000).toFixed(n < 10000 ? 2 : 1) + 's';
  const mins = Math.floor(n / 60000);
  const secs = Math.round((n % 60000) / 1000);
  return mins + 'm ' + secs + 's';
}

function isDiffToolName(name) {
  return /\b(edit_file|write_file|patch_file|multi_edit|replace_file_content|apply_edits)\b/i.test(String(name || ''));
}

export function pickToolIconName(title, kind, hasDiff) {
  const hay = (String(title || '') + ' ' + String(kind || '')).toLowerCase();
  if (hasDiff || isDiffToolName(hay)) return 'fileDiff';
  if (/\b(bash|shell|exec|run_command|terminal|cmd|run_checks)\b/.test(hay)) return 'terminal';
  if (/\b(grep|rg|search|web_search|glob|find|fuzzy|batch_search)\b/.test(hay)) return 'search';
  if (/\b(read_file|view_file|read_slices|quick_outline|list_dir|tree)\b/.test(hay)) return 'fileCode';
  if (/\b(fetch_url|crawl_site|http|browser|navigate)\b/.test(hay)) return 'globe';
  if (/\b(subagent|swarm|council|invoke_subagent)\b/.test(hay)) return 'bot';
  return 'wrench';
}

function extractTargetFromTool(t) {
  if (!t || typeof t !== 'object') return '';
  if (t.diff && typeof t.diff.path === 'string' && t.diff.path.trim()) return t.diff.path.trim();
  if (typeof t.target === 'string' && t.target.trim()) return t.target.trim();
  const rawArgs = t.args;
  if (rawArgs && typeof rawArgs === 'object') {
    for (const k of ['path', 'file_path', 'command', 'cmd', 'pattern', 'query', 'url']) {
      if (rawArgs[k]) return String(rawArgs[k]).replace(/\s+/g, ' ').trim();
    }
  } else if (typeof rawArgs === 'string' && rawArgs.trim().startsWith('{')) {
    try {
      const parsed = JSON.parse(rawArgs);
      for (const k of ['path', 'file_path', 'command', 'cmd', 'pattern', 'query', 'url']) {
        if (parsed && parsed[k]) return String(parsed[k]).replace(/\s+/g, ' ').trim();
      }
    } catch (_) {}
  }
  return '';
}

export function summarizeToolAction(t) {
  const rawTitle = String((t && (t.title || t.tool || t.name || t.kind)) || '工具调用').trim();
  const target = extractTargetFromTool(t);
  if (!target) return rawTitle;
  const lowTitle = rawTitle.toLowerCase();
  if (lowTitle.includes(target.toLowerCase().slice(0, 24))) return rawTitle;
  const shortTarget = target.length > 72 ? (target.slice(0, 70) + '…') : target;
  return rawTitle + ' · ' + shortTarget;
}

export function parseUnifiedDiffLines(diffText) {
  const lines = String(diffText || '').replace(/\r\n/g, '\n').split('\n');
  if (lines.length && lines[lines.length - 1] === '') lines.pop();
  const rows = [];
  let oldLn = 0, newLn = 0, inHunk = false;
  for (const raw of lines) {
    if (raw.startsWith('--- ') || raw.startsWith('+++ ')) {
      rows.push({ type: 'meta', text: raw });
      continue;
    }
    const hm = raw.match(/^@@\s+-(\d+)(?:,\d+)?\s+\+(\d+)(?:,\d+)?\s+@@(.*)$/);
    if (hm) {
      oldLn = parseInt(hm[1], 10) || 1;
      newLn = parseInt(hm[2], 10) || 1;
      inHunk = true;
      rows.push({ type: 'hunk', text: raw, oldStart: oldLn, newStart: newLn });
      continue;
    }
    if (!inHunk) {
      if (raw.startsWith('+')) {
        rows.push({ type: 'add', oldLn: '', newLn: ++newLn, sign: '+', code: raw.slice(1) });
      } else if (raw.startsWith('-')) {
        rows.push({ type: 'del', oldLn: ++oldLn, newLn: '', sign: '-', code: raw.slice(1) });
      } else {
        rows.push({ type: 'meta', text: raw });
      }
      continue;
    }
    if (raw.startsWith('+')) {
      rows.push({ type: 'add', oldLn: '', newLn: newLn++, sign: '+', code: raw.slice(1) });
    } else if (raw.startsWith('-')) {
      rows.push({ type: 'del', oldLn: oldLn++, newLn: '', sign: '-', code: raw.slice(1) });
    } else if (raw.startsWith('\\')) {
      rows.push({ type: 'meta', text: raw });
    } else {
      const code = raw.startsWith(' ') ? raw.slice(1) : raw;
      rows.push({ type: 'ctx', oldLn: oldLn++, newLn: newLn++, sign: ' ', code });
    }
  }
  return rows;
}

const _DIFF_KW_RE = /\b(async|await|break|case|catch|class|const|continue|def|default|elif|else|export|extends|false|finally|for|from|function|if|import|in|let|new|None|null|pass|raise|return|self|switch|this|throw|true|True|False|try|typeof|undefined|var|while|with|yield)\b/g;

function highlightDiffCodeHtml(line) {
  const s = String(line || '');
  if (!s) return ' ';
  const trimmed = s.trimStart();
  if (trimmed.startsWith('//') || trimmed.startsWith('#') || trimmed.startsWith('/*') || trimmed.startsWith('*')) {
    return '<span class="dk-cm">' + esc(s) + '</span>';
  }
  // Safe single-pass tokenizer on raw text before escaping each slice
  const tokRe = /("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\b\d+(?:\.\d+)?\b|\/\/.*$)/g;
  let out = '', last = 0, m;
  while ((m = tokRe.exec(s)) !== null) {
    if (m.index > last) {
      out += esc(s.slice(last, m.index)).replace(_DIFF_KW_RE, '<span class="dk-kw">$1</span>');
    }
    const seg = m[0];
    if (seg.startsWith('//')) out += '<span class="dk-cm">' + esc(seg) + '</span>';
    else if (seg[0] === '"' || seg[0] === "'" || seg[0] === '`') out += '<span class="dk-str">' + esc(seg) + '</span>';
    else out += '<span class="dk-num">' + esc(seg) + '</span>';
    last = m.index + seg.length;
  }
  if (last < s.length) {
    out += esc(s.slice(last)).replace(_DIFF_KW_RE, '<span class="dk-kw">$1</span>');
  }
  return out || ' ';
}

function silentCopyText(text, btn) {
  const done = () => {
    if (!btn) return;
    btn.classList.add('copied');
    clearTimeout(btn._copyTimer);
    btn._copyTimer = setTimeout(() => btn.classList.remove('copied'), 1500);
  };
  if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
    navigator.clipboard.writeText(text || '').then(done).catch(() => {
      try {
        const ta = document.createElement('textarea');
        ta.value = text || '';
        ta.style.cssText = 'position:fixed;opacity:0;pointer-events:none';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        ta.remove();
        done();
      } catch (_) {}
    });
  } else {
    try {
      const ta = document.createElement('textarea');
      ta.value = text || '';
      ta.style.cssText = 'position:fixed;opacity:0;pointer-events:none';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
      done();
    } catch (_) {}
  }
}

export function renderUnifiedDiffCard(diffObj) {
  const card = document.createElement('div');
  card.className = 'tl-diff-card';
  const fp = String((diffObj && diffObj.path) || '').trim();
  const added = Number(diffObj && diffObj.added) || 0;
  const removed = Number(diffObj && diffObj.removed) || 0;
  const created = Boolean(diffObj && diffObj.created);
  const truncated = Boolean(diffObj && diffObj.truncated);

  const hd = document.createElement('div');
  hd.className = 'tl-diff-hd';
  hd.innerHTML =
    '<div class="tl-diff-title">' +
      iconSvg('fileDiff', { size: 13, cls: 'tl-diff-ico' }) +
      '<span class="tl-diff-path" title="' + esc(fp) + '">' + esc(fp || '文件改动') + '</span>' +
      (created ? '<span class="tl-diff-tag new">新建</span>' : '') +
      '<span class="tl-diff-stat"><span class="add">+' + added + '</span><span class="del">-' + removed + '</span></span>' +
      (truncated ? '<span class="tl-diff-tag trunc">已截断</span>' : '') +
    '</div>' +
    '<div class="tl-diff-acts">' +
      (fp ? '<button type="button" class="tl-wb-btn" data-wb-open-file="' + esc(fp) + '" title="在工作台打开并预览此文件">' +
        iconSvg('fileCode', { size: 12 }) + '<span>在工作台打开文件</span></button>' : '') +
      '<button type="button" class="tl-wb-btn" data-wb-open-git-diff="' + esc(fp) + '" title="打开右侧工作台 Git Diff 面板">' +
        iconSvg('gitBranch', { size: 12 }) + '<span>查看 Git Diff</span></button>' +
    '</div>';

  const openFileBtn = hd.querySelector('[data-wb-open-file]');
  if (openFileBtn) {
    openFileBtn.onclick = (e) => {
      e.stopPropagation();
      openFileInWorkbench(fp);
    };
  }
  const gitDiffBtn = hd.querySelector('[data-wb-open-git-diff]');
  if (gitDiffBtn) {
    gitDiffBtn.onclick = (e) => {
      e.stopPropagation();
      openGitDiffInWorkbench(fp);
    };
  }
  card.appendChild(hd);

  const scroll = document.createElement('div');
  scroll.className = 'tl-diff-scroll';
  const rows = parseUnifiedDiffLines(diffObj && diffObj.diff);
  const tbl = document.createElement('table');
  tbl.className = 'tl-diff-tbl';
  const tbody = document.createElement('tbody');
  for (const r of rows) {
    const tr = document.createElement('tr');
    if (r.type === 'hunk') {
      tr.className = 'diff-hunk';
      tr.innerHTML = '<td class="ln" colspan="2">@@</td><td class="sg"></td><td class="cd">' + esc(r.text) + '</td>';
    } else if (r.type === 'meta') {
      tr.className = 'diff-meta';
      tr.innerHTML = '<td class="ln" colspan="2"></td><td class="sg"></td><td class="cd">' + esc(r.text) + '</td>';
    } else {
      tr.className = r.type === 'add' ? 'diff-add' : (r.type === 'del' ? 'diff-del' : 'diff-ctx');
      tr.innerHTML =
        '<td class="ln old">' + esc(r.oldLn) + '</td>' +
        '<td class="ln new">' + esc(r.newLn) + '</td>' +
        '<td class="sg">' + esc(r.sign) + '</td>' +
        '<td class="cd">' + highlightDiffCodeHtml(r.code) + '</td>';
    }
    tbody.appendChild(tr);
  }
  tbl.appendChild(tbody);
  scroll.appendChild(tbl);
  card.appendChild(scroll);

  if (truncated) {
    const notice = document.createElement('div');
    notice.className = 'tl-diff-trunc';
    const shownB = Number(diffObj.shownBytes || 0);
    const totalB = Number(diffObj.totalBytes || 0);
    notice.innerHTML =
      '<span>单次调用 Diff 已按安全上限截断' +
      (totalB ? ('（已展示 ' + fmtN(shownB) + ' / ' + fmtN(totalB) + ' B）') : '') +
      '，可切换至工作台查看完整 Git Diff。</span>';
    const moreBtn = document.createElement('button');
    moreBtn.type = 'button';
    moreBtn.className = 'tl-wb-btn';
    moreBtn.textContent = '查看完整 Git Diff';
    moreBtn.onclick = (e) => {
      e.stopPropagation();
      openGitDiffInWorkbench(fp);
    };
    notice.appendChild(moreBtn);
    card.appendChild(notice);
  }
  return card;
}

async function fetchFullToolOutput(resEl, data, offset) {
  const baseUrl = data.output_url || (data.output_ref ? ('/api/tool-output?id=' + encodeURIComponent(data.output_ref)) : '');
  if (!baseUrl) return;
  const reqUrl = prefixUrl(baseUrl) + (offset ? ('&offset=' + encodeURIComponent(String(offset))) : '');
  const bar = resEl.querySelector('.tl-fetch-bar');
  const pre = resEl.querySelector('.tl-out-pre');
  if (resEl._fetchingOutput) return;
  resEl._fetchingOutput = true;
  if (bar) {
    bar.className = 'tl-fetch-bar loading';
    bar.innerHTML = iconSvg('loader', { size: 12, cls: 'tl-spin' }) + '<span>正在拉取完整工具输出…</span>';
  }
  try {
    const r = await apiFetch(reqUrl, { headers: hdrs(), cache: 'no-store' });
    const d = await r.json().catch(() => ({}));
    if (!r.ok || !d.ok) {
      throw new Error(d.error || ('HTTP ' + r.status));
    }
    const content = String(d.content || '');
    if (offset && pre) {
      pre.textContent = (pre.textContent || '') + content;
    } else if (pre) {
      pre.textContent = content || '(空输出)';
    }
    resEl._fullText = pre ? pre.textContent : content;
    resEl._fullLoaded = !d.hasMore;
    if (bar) {
      const shownLen = (resEl._fullText || '').length;
      const totalLen = Number(d.total || shownLen);
      bar.className = 'tl-fetch-bar ok';
      bar.innerHTML = '<span class="tl-fetch-meta">完整输出已加载 · ' + fmtN(shownLen) + (totalLen > shownLen ? (' / ' + fmtN(totalLen)) : '') + ' 字</span>';
      if (d.hasMore && d.nextOffset != null) {
        const moreBtn = document.createElement('button');
        moreBtn.type = 'button';
        moreBtn.className = 'tl-wb-btn';
        moreBtn.textContent = '继续加载更多';
        moreBtn.onclick = (e) => {
          e.stopPropagation();
          fetchFullToolOutput(resEl, data, d.nextOffset);
        };
        bar.appendChild(moreBtn);
      }
    }
  } catch (err) {
    if (bar) {
      bar.className = 'tl-fetch-bar err';
      bar.innerHTML = '<span>完整输出拉取失败（' + esc(err && err.message ? err.message : '网络异常') + '），已保留摘要</span>';
      const retryBtn = document.createElement('button');
      retryBtn.type = 'button';
      retryBtn.className = 'tl-wb-btn';
      retryBtn.textContent = '重试';
      retryBtn.onclick = (e) => {
        e.stopPropagation();
        fetchFullToolOutput(resEl, data, offset || 0);
      };
      bar.appendChild(retryBtn);
    }
  } finally {
    resEl._fetchingOutput = false;
  }
}

function renderToolDrawerContent(toolEl, resEl) {
  const data = toolEl._toolData || {};
  const hasDiff = Boolean(data.diff && typeof data.diff === 'object' && typeof data.diff.diff === 'string');
  const outputUrl = data.output_url || (data.output_ref ? ('/api/tool-output?id=' + encodeURIComponent(data.output_ref)) : '');
  const inlineText = (typeof data.output === 'string' && data.output.length)
    ? data.output
    : (typeof data.result === 'string' && data.result.length
      ? data.result
      : (typeof data.summary === 'string' ? data.summary : ''));
  const sig = JSON.stringify({
    d: hasDiff ? (data.diff.path + ':' + data.diff.added + ':' + data.diff.removed + ':' + (data.diff.diff || '').length) : '',
    u: outputUrl,
    l: inlineText.length,
    s: data.status || '',
    ec: data.exit_code,
  });
  if (resEl.dataset.renderedSig === sig && resEl._fullLoaded) return;
  resEl.dataset.renderedSig = sig;
  resEl.innerHTML = '';

  if (hasDiff) {
    resEl.appendChild(renderUnifiedDiffCard(data.diff));
  }

  // Output section (shown for non-diff tools, or if diff tool also carries extra output/url)
  const shouldShowOutput = !hasDiff || Boolean(outputUrl) || Boolean(inlineText && inlineText.trim());
  if (shouldShowOutput) {
    const outBox = document.createElement('div');
    outBox.className = 'tl-out-box';
    const bar = document.createElement('div');
    bar.className = 'tl-out-hd';
    const metaBits = [];
    if (data.tool_call_id) {
      const tidStr = String(data.tool_call_id);
      metaBits.push('#' + (tidStr.length > 16 ? tidStr.slice(0, 14) + '…' : tidStr));
    }
    if (data.duration_ms != null) {
      const ds = formatDurationMs(data.duration_ms);
      if (ds) metaBits.push(ds);
    }
    if (data.exit_code !== null && data.exit_code !== undefined) {
      metaBits.push('exit ' + data.exit_code);
    }
    bar.innerHTML =
      '<span class="tl-out-lbl">' + (hasDiff ? '执行回执' : '输出详情') +
      (metaBits.length ? (' · <span class="tl-mono">' + esc(metaBits.join(' · ')) + '</span>') : '') + '</span>' +
      '<span style="flex:1"></span>' +
      '<button type="button" class="tl-icon-act" data-open-inspector="1" title="在右侧执行检查器中打开">' +
        iconSvg('panelRightOpen', { size: 12 }) + '</button>' +
      '<button type="button" class="tl-icon-act pg-copy" data-tl-copy="1" aria-label="复制工具输出" title="复制输出">' +
        '<span class="copy-ic">' + iconSvg('copy', { size: 12 }) + '</span>' +
        '<span class="copy-ok" aria-hidden="true">' + iconSvg('check', { size: 12 }) + '</span>' +
      '</button>';
    const cpBtn = bar.querySelector('[data-tl-copy]');
    if (cpBtn) {
      cpBtn.onclick = (e) => {
        e.stopPropagation();
        const preEl = outBox.querySelector('.tl-out-pre');
        silentCopyText((preEl && preEl.textContent) || resEl._fullText || inlineText || '', cpBtn);
      };
    }
    outBox.appendChild(bar);

    const pre = document.createElement('pre');
    pre.className = 'tl-out-pre';
    pre.textContent = inlineText || (outputUrl ? '正在准备加载完整输出…' : (data.status && /run|progress|pending/i.test(data.status) ? '执行中…' : '(无输出)'));
    outBox.appendChild(pre);

    if (outputUrl) {
      const fetchBar = document.createElement('div');
      fetchBar.className = 'tl-fetch-bar';
      outBox.appendChild(fetchBar);
    }
    resEl.appendChild(outBox);

    if (outputUrl && !resEl._fullLoaded) {
      fetchFullToolOutput(resEl, data, 0);
    }
  }
}

export function updateToolTimelineEntry(el, resEl, rawTool) {
  const prev = el._toolData || {};
  const merged = Object.assign({}, prev, rawTool || {});
  if (rawTool && rawTool.id && !merged.tool_call_id) merged.tool_call_id = rawTool.id;
  if (rawTool && rawTool.tool_call_id && !merged.id) merged.id = rawTool.tool_call_id;
  el._toolData = merged;

  const s = String(merged.status || '').toLowerCase();
  const hasExitErr = merged.exit_code !== null && merged.exit_code !== undefined && Number(merged.exit_code) !== 0;
  const isErr = hasExitErr || s.includes('fail') || s.includes('error');
  const isDone = !isErr && (s.includes('complete') || s.includes('success') || s === 'ok' || s === 'done' || merged.exit_code === 0);
  const stateCls = isErr ? 'err' : (isDone ? 'done' : 'run');
  const expanded = el.classList.contains('expanded');
  el.className = 'tool tl-tool ' + stateCls + (expanded ? ' expanded' : '');
  el.dataset.toolState = stateCls;
  if (merged.tool_call_id) el.dataset.toolCallId = String(merged.tool_call_id);

  const hasDiff = Boolean(merged.diff && typeof merged.diff === 'object' && typeof merged.diff.diff === 'string');
  const iconName = stateCls === 'run' ? 'loader' : pickToolIconName(merged.title || merged.tool, merged.kind, hasDiff);
  const ic = el.querySelector('.ic');
  if (ic) {
    ic.innerHTML = iconSvg(iconName, { size: 13, cls: stateCls === 'run' ? 'tl-spin' : '' });
  }

  const nm = el.querySelector('.nm');
  if (nm) {
    nm.textContent = summarizeToolAction(merged);
    if (merged.args) nm.title = typeof merged.args === 'string' ? merged.args : JSON.stringify(merged.args);
  }

  const meta = el.querySelector('.tl-meta');
  if (meta) {
    const bits = [];
    if (hasDiff) {
      bits.push(
        '<span class="tl-diff-stat">' +
          '<span class="add">+' + (Number(merged.diff.added) || 0) + '</span>' +
          '<span class="del">-' + (Number(merged.diff.removed) || 0) + '</span>' +
        '</span>'
      );
    }
    const durStr = formatDurationMs(merged.duration_ms);
    if (durStr) {
      bits.push('<span class="tl-dur">' + esc(durStr) + '</span>');
    }
    if (merged.exit_code !== null && merged.exit_code !== undefined) {
      const ec = Number(merged.exit_code);
      if (ec === 0) {
        bits.push('<span class="tl-exit ok" title="退出码 0">' + iconSvg('checkCircle', { size: 11 }) + '<span>0</span></span>');
      } else {
        bits.push('<span class="tl-exit err" title="退出码 ' + esc(ec) + '">' + iconSvg('alertCircle', { size: 11 }) + '<span>exit ' + esc(ec) + '</span></span>');
      }
    } else if (stateCls === 'run') {
      bits.push('<span class="st">执行中</span>');
    }
    bits.push('<span class="tl-chev">' + iconSvg('chevronRight', { size: 13 }) + '</span>');
    meta.innerHTML = bits.join('');
  }

  // Keep raw text mirror for studio-ui inspector compatibility
  if (resEl) {
    if (resEl.classList.contains('on')) {
      renderToolDrawerContent(el, resEl);
    } else if (merged.result && !resEl.dataset.renderedSig) {
      resEl.textContent = merged.result;
    }
  }
}

export function createToolTimelineEntry(rawTool) {
  const item = document.createElement('div');
  item.className = 'tl-item';

  const el = document.createElement('div');
  el.className = 'tool tl-tool run';
  el.setAttribute('role', 'button');
  el.setAttribute('tabindex', '0');
  el.setAttribute('aria-expanded', 'false');
  el.innerHTML = '<span class="ic"></span><span class="nm"></span><span class="tl-meta"></span>';

  const res = document.createElement('div');
  res.className = 'toolres tl-drawer';

  const toggle = () => {
    const next = !res.classList.contains('on');
    el.classList.toggle('expanded', next);
    el.setAttribute('aria-expanded', next ? 'true' : 'false');
    res.classList.toggle('on', next);
    if (next) renderToolDrawerContent(el, res);
  };
  el.onclick = toggle;
  el.onkeydown = (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      toggle();
    }
  };

  item.appendChild(el);
  item.appendChild(res);
  updateToolTimelineEntry(el, res, rawTool || {});
  return { item, el, res };
}

export function renderThinkLabelHtml(titleText, metaText) {
  return '<span class="tl-think-ico">' + thinkIconSvg(CFG.thinkIcon, { size: 15 }) + '</span>' +
    '<span class="tl-think-title">' + esc(titleText || '思考过程') + '</span>' +
    (metaText ? '<span class="tl-think-meta">' + esc(metaText) + '</span>' : '<span class="tl-think-meta" style="display:none"></span>') +
    '<span class="tl-chev">' + iconSvg('chevronRight', { size: 13 }) + '</span>';
}

function updateThinkLabelInPlace(lblEl, titleText, metaText) {
  if (!lblEl) return;
  const tEl = lblEl.querySelector('.tl-think-title');
  const mEl = lblEl.querySelector('.tl-think-meta');
  if (!tEl || !mEl) {
    lblEl.innerHTML = renderThinkLabelHtml(titleText, metaText);
    return;
  }
  tEl.textContent = titleText || '思考过程';
  if (metaText) {
    mEl.textContent = metaText;
    mEl.style.display = '';
  } else {
    mEl.textContent = '';
    mEl.style.display = 'none';
  }
}

export function createThinkCapsule(opts) {
  const o = opts || {};
  const isLive = Boolean(o.thinking || o.title === '思考中');
  const tb = document.createElement('div');
  tb.className = 'think tl-think' + (o.expanded ? '' : ' collapsed') + (isLive ? ' is-thinking' : '');
  tb.dataset.chars = String(o.chars || 0);
  if (o.t0) tb._t0 = o.t0;
  const l = document.createElement('span');
  l.className = 'lbl';
  l.innerHTML = renderThinkLabelHtml(o.title || '思考过程', o.meta || '');
  tb.appendChild(l);
  if (o.lazyText != null) {
    tb._lazyThink = o.lazyText;
    tb.dataset.thinkTitle = o.title || '思考过程';
    tb.dataset.thinkMeta = o.meta || '';
  } else {
    const body = document.createElement('div');
    body.className = 'tl-think-body';
    body.textContent = o.text || '';
    tb.appendChild(body);
  }
  return tb;
}

export async function syncPendingInteractions(opts){
  if (!getToken()) return;
  opts = opts || {};
  try{
    const curQs = new URLSearchParams(location.search);
    const deepCid = curQs.get('approval') || '';
    const deepOtk = curQs.get('otk') || '';
    const q = new URLSearchParams();
    if (deepCid){ q.set('approval', deepCid); if (deepOtk) q.set('otk', deepOtk); }
    else if (store.session && !opts.all){ q.set('session', store.session); }
    const r = await fetch('/api/approval/pending?' + q.toString(), {headers: hdrs()});
    if (!r.ok) return;
    const d = await r.json().catch(() => ({}));
    const confirms = Array.isArray(d.confirms) ? d.confirms : [];
    const asks = Array.isArray(d.asks) ? d.asks : [];
    for (const c of confirms){
      if (!c || !c.cid || _SEEN_PENDING_CIDS.has(c.cid)) continue;
      _SEEN_PENDING_CIDS.add(c.cid);
      if (c.deepLinkMatched && c.sid && c.sid !== store.session){
        try{ await openSession(c.sid); }catch(_){}
      }
      askConfirm(c);
    }
    for (const a of asks){
      if (!a || !a.qid || _SEEN_PENDING_QIDS.has(a.qid)) continue;
      _SEEN_PENDING_QIDS.add(a.qid);
      askUserModal(a);
    }
    if (deepCid){
      try{
        const nu = new URL(location.href);
        nu.searchParams.delete('approval'); nu.searchParams.delete('otk');
        history.replaceState(null, '', nu.pathname + nu.search + nu.hash);
      }catch(_){}
    }
  }catch(_){}
}

export async function connectEvents(sid){
  if (!getToken()) return;
  // 服务端 /api/events 全局订阅（sid=""）会推送全部会话的实时事件，前端 onmessage 按当前 session 精确分流；
  // 切会话时直接复用已存活的 SSE 长连接，彻底避免每次切换销毁/重建连接和重复下发全量模型列表。
  if (_evSource && _evSource.readyState !== 2) return;
  if (_evSource){ try{ _evSource.close(); }catch(e){} _evSource = null; }
  const okCookie = await ensureAuthCookie();
  if (_evSource && _evSource.readyState !== 2) return;
  try{
    // 优先走 HttpOnly Cookie 鉴权，彻底避免把明文 TOKEN 拼进 EventSource URL 与服务端日志
    const url = okCookie
      ? '/api/events'
      : ('/api/events?t=' + encodeURIComponent(getToken()));
    const es = new EventSource(url);
    _evSource = es;
    es.onmessage = e => {
      let ev; try{ ev = JSON.parse(e.data); }catch(err){ return; }
      if (qs.has('taskSpace')){
        if (ev.hello || ev.modelsReady) return;
        if (ev.pendingApproval && ev.pendingApproval.sid !== session) return;
        if (ev.pendingAsk && ev.pendingAsk.sid !== session) return;
        if (ev.asyncReply && ev.asyncReply.session !== session) return;
      }
      if (ev.hello){
        if (ev.loggedOut){
          store._acpLoggedOut = true;
          fillModels([], {forceClear: true});
        } else if (Array.isArray(ev.models) && ev.models.length){
          store._acpLoggedOut = false;
          fillModels(ev.models);
          if (store.session && !LIVE_STREAMS[store.session]) applySavedSessionModel(store.session);
        }
        if (ev.bootId){
          if (store._serverBootId && ev.bootId !== store._serverBootId){
            store._serverBootId = ev.bootId;
            syncServerAfterRestart('sse-boot');
          } else {
            store._serverBootId = ev.bootId;
          }
        }
        return;
      }
      if (Array.isArray(ev.modelsReady) && ev.modelsReady.length){
        store._acpLoggedOut = false;
        fillModels(ev.modelsReady);
        if (store.session && !LIVE_STREAMS[store.session]) applySavedSessionModel(store.session);
        return;
      }
      if (ev.syncUpdated){
        invalidateSessionCache(ev.syncUpdated.session || '');
        refreshSessions();
        if (ev.syncUpdated.session && ev.syncUpdated.session === store.session && !LIVE_STREAMS[store.session]){
          syncSessionFromServer(store.session, {force: true, toastText: '🔄 已实时同步另一端新消息'});
        }
        return;
      }
      if (ev.needsReload || ev.uiUpdated){ checkWebUpdate(); return; }
      if (ev.pendingApproval && ev.pendingApproval.cid && !_SEEN_PENDING_CIDS.has(ev.pendingApproval.cid)){
        _SEEN_PENDING_CIDS.add(ev.pendingApproval.cid);
        askConfirm(ev.pendingApproval);
        return;
      }
      if (ev.pendingAsk && ev.pendingAsk.qid && !_SEEN_PENDING_QIDS.has(ev.pendingAsk.qid)){
        _SEEN_PENDING_QIDS.add(ev.pendingAsk.qid);
        askUserModal(ev.pendingAsk);
        return;
      }
      if (ev.asyncReply && ev.asyncReply.message){
        const ar = ev.asyncReply;
        invalidateSessionCache(ar.session || '');
        if (ar.session === store.session && !LIVE_STREAMS[store.session]){
          const m = ar.message;
          if (isDuplicateAssistantMsg(m.text || '')) return;
          const {w, b} = addMsg('assistant', '', m.model || '');
          b.dataset.rawSig = normTextSig(m.text || '');
          b.innerHTML = md(m.text || '');
          log.scrollTop = log.scrollHeight;
          toast('📩 收到一条后台主动回复');
          loadSessionUsage();
        } else {
          toast('📩 后台会话收到主动回复');
        }
      }
    };
  }catch(e){}
}

export function _renderBgLiveProgress(sid, d, bubbleEl){
  if (sid !== store.session) return;
  const tipEl = log.querySelector('.tip');
  if (tipEl) tipEl.remove();
  let wrap = log.querySelector('.msg.a[data-bg-live="1"]');
  let bEl = (bubbleEl && bubbleEl.isConnected) ? bubbleEl : null;
  if (!bEl){
    if (!wrap){
      // 双保险：若末尾存在原生轨迹刚落盘的无正文工具半截占位气泡，先移除再由唯一实时气泡接管
      const lastEl = log.lastElementChild;
      if (lastEl && lastEl.classList && lastEl.classList.contains('msg') && lastEl.classList.contains('a') && !lastEl.dataset.bgLive){
        const lb = lastEl.querySelector('.bub') || lastEl.querySelector('.b');
        const lt = lb ? (lb.textContent || '').trim() : '';
        if (!lt || lt.includes('该轮仅执行了工具调用或被中断')){
          lastEl.remove();
        }
      }
      const created = addMsg('assistant', '', (d.live && d.live.model) || '');
      wrap = created.w;
      wrap.dataset.bgLive = '1';
      bEl = created.b;
      bEl.classList.add('cur');
    } else {
      bEl = wrap.querySelector('.bub') || wrap.querySelector('.b');
    }
  } else {
    wrap = bEl.closest('.msg.a');
  }
  if (!wrap || !bEl) return;
  const live = d.live || null;
  const runItem = Array.isArray(d.running) ? d.running.find(r => (r.sid || r.session) === sid) : null;
  const elapsed = (live && live.elapsed != null) ? live.elapsed : (runItem ? runItem.elapsed : 0);
  const thinkSec = (live && live.thinkSec != null) ? live.thinkSec : 0;
  const thinkChars = (live && live.thinkChars) || 0;
  const stickLog = (log.scrollHeight - log.scrollTop - log.clientHeight) < 120;

  if (live && live.thinkTail && CFG.showThinking){
    let tb = wrap.querySelector('.think[data-bg-think="1"]');
    if (!tb){
      // 不再删除前台已流式显示的思考框：保留已有内容，后台接管只增量追加新思考
      let localHave = 0;
      wrap.querySelectorAll('.think:not([data-bg-think="1"])').forEach(el => {
        localHave += Number(el.dataset.chars || 0);
      });
      tb = createThinkCapsule({ title: '后台思考中', meta: '', text: '' });
      tb.dataset.bgThink = '1';
      tb._have = localHave;
      wrap.insertBefore(tb, bEl);
    }
    const stickThink = !tb.classList.contains('collapsed') &&
      (tb.scrollHeight - tb.scrollTop - tb.clientHeight) < 48;
    const l = tb.querySelector('.lbl');
    if (l){
      const tPart = thinkSec > 0 ? _fmtThinkSec(thinkSec) : _fmtElapsed(elapsed);
      const mParts = [tPart];
      if (thinkChars) mParts.push(fmtN(thinkChars) + ' 字');
      l.innerHTML = renderThinkLabelHtml('后台思考中', mParts.join(' · '));
    }
    const bodyEl = tb.querySelector('.tl-think-body') || tb;
    const tail = live.thinkTail;
    const have = Number(tb._have || 0);
    if (thinkChars > have){
      const gap = thinkChars - have;
      const add = gap <= tail.length
        ? tail.slice(tail.length - gap)
        : ('……（中间 ' + fmtN(gap - tail.length) + ' 字暂未加载，完成后在历史中校准完整思考）……\n\n' + tail);
      bodyEl.appendChild(document.createTextNode(add));
      tb._have = thinkChars;
    } else if (thinkChars < have && !tb._reset){
      tb._reset = true;
      if (bodyEl === tb) {
        while (tb.childNodes.length > 1) tb.removeChild(tb.lastChild);
        tb.appendChild(document.createTextNode(tail));
      } else {
        bodyEl.textContent = tail;
      }
      tb._have = thinkChars;
    }
    if (stickThink) tb.scrollTop = tb.scrollHeight;
  }

  if (live && Array.isArray(live.tools) && live.tools.length && CFG.showTools){
    let tbox = wrap.querySelector('.tools[data-bg-tools="1"]');
    if (!tbox){
      tbox = document.createElement('div');
      tbox.className = 'tools';
      tbox.dataset.bgTools = '1';
      wrap.insertBefore(tbox, bEl);
    }
    const sig = live.tools.map(t => (t.id||t.tool_call_id||'') + ':' + (t.title||'') + ':' + (t.status||'') + ':' + (t.duration_ms||'') + ':' + (t.exit_code ?? '')).join('|');
    if (tbox.dataset.sig !== sig){
      tbox.dataset.sig = sig;
      tbox.innerHTML = '';
      live.tools.forEach(t => {
        const { item } = createToolTimelineEntry(t);
        tbox.appendChild(item);
      });
    }
  }

  const bodyHtml = (live && live.text) ? md(live.text) : '';
  const statusText = '任务仍在服务器后台运行 · 已用 ' + _fmtElapsed(elapsed) +
    (thinkChars ? (' · 已思考 ' + fmtN(thinkChars) + ' 字') : '') +
    '（已恢复实时尾部进度快照，完成后自动校准完整历史）';
  bEl.innerHTML = bodyHtml +
    '<p class="bg-sync-note">' + iconSvg('loader', { size: 13, cls: 'tl-spin' }) + '<span>' +
    esc(statusText) + '</span></p>';
  bEl.classList.add('cur');
  if (stickLog) log.scrollTop = log.scrollHeight;
}

export function watchBackendSession(sid, bubbleEl){
  if (!sid) return;
  if (_BG_WATCHERS[sid]){
    clearInterval(_BG_WATCHERS[sid].timer);
    delete _BG_WATCHERS[sid];
  }
  const startedAt = Date.now();
  const state = {sid, timer: null, busy: false, active: true};
  const tick = async () => {
    if (state.busy) return;
    if (LIVE_STREAMS[sid] || Date.now() - startedAt > 3600000){
      clearInterval(state.timer);
      if (_BG_WATCHERS[sid] === state) delete _BG_WATCHERS[sid];
      syncStreamUI();
      return;
    }
    state.busy = true;
    try{
      const r = await fetch('/api/running?session=' + encodeURIComponent(sid), {headers: hdrs(), cache: 'no-store'});
      if (!r.ok) return;
      const d = await r.json().catch(() => null);
      if (_BG_WATCHERS[sid] !== state || LIVE_STREAMS[sid]) return;
      if (!d || typeof d.active !== 'boolean') return;
      if (d.active){
        _renderBgLiveProgress(sid, d, bubbleEl);
        syncStreamUI();
        renderRuntimePill();
        return;
      }
      state.active = false;
      clearInterval(state.timer);
      if (_BG_WATCHERS[sid] === state) delete _BG_WATCHERS[sid];
      if (sid === store.session){
        log.querySelectorAll('.msg.a[data-bg-live="1"]').forEach(el => el.remove());
        await syncSessionFromServer(sid, {force: true, toastText: '✅ 后台任务已完成，已自动校准完整历史'});
      } else {
        toast('✅ 后台会话已完成回复');
      }
      syncStreamUI();
      refreshSessions();
      refreshRuntimeStatus().catch(() => {});
    }catch(_){
    }finally{
      state.busy = false;
    }
  };
  state.timer = setInterval(tick, 2000);
  _BG_WATCHERS[sid] = state;
  tick();
}

let _resumeInflight = null;
let _lastResumeAt = 0;
let _wasOffline = false;
const RESUME_THROTTLE_MS = 1200;

export function resumeVisibleSession(reason, opts){
  const o = (typeof reason === 'object' && reason !== null) ? reason : (opts || {});
  const why = (typeof reason === 'string' && reason) ? reason : (o.reason || 'resume');
  if (!hasToken()) return Promise.resolve({ skipped: 'no-token' });
  if (document.visibilityState && document.visibilityState !== 'visible' && !o.force) {
    return Promise.resolve({ skipped: 'hidden' });
  }
  if (_resumeInflight) return _resumeInflight;
  const now = Date.now();
  const bypassThrottle = Boolean(o.force || why === 'online' || _wasOffline);
  if (!bypassThrottle && (now - _lastResumeAt) < RESUME_THROTTLE_MS) {
    return Promise.resolve({ skipped: 'throttled' });
  }
  _lastResumeAt = now;
  const cameFromOffline = _wasOffline || why === 'online';
  if (why === 'online') _wasOffline = false;

  _resumeInflight = (async () => {
    const result = { reason: why, statusRefreshed: false, mode: 'idle' };
    try {
      if (!_evSource || _evSource.readyState === 2){
        connectEvents(store.session);
      }
      // 同步刷新顶部状态带（6 槽位与本机/Colab 运行态）
      renderRuntimePill();
      renderSlotCapsule();
      const rtPromise = refreshRuntimeStatus()
        .then((d) => { result.statusRefreshed = Boolean(d); })
        .catch(() => {});
      const pendingPromise = syncPendingInteractions({all: true}).catch(() => {});

      if (!store.OFFICIAL_MODELS.length && !store._acpLoggedOut){
        syncServerAfterRestart('resume-empty-models');
      }
      const sid = store.session;
      const sk = curStreamKey();
      if (!sid && !sk) {
        await Promise.all([rtPromise, pendingPromise]);
        return result;
      }
      const st = (sid && LIVE_STREAMS[sid]) || (sk && LIVE_STREAMS[sk]);
      if (st){
        result.mode = 'live-stream';
        if (st.checkZombie && (cameFromOffline || Date.now() - (st.lastRxAt || 0) > 6000)){
          await st.checkZombie(true, cameFromOffline);
        }
        await Promise.all([rtPromise, pendingPromise]);
        return result;
      }
      try{
        const r = await fetch('/api/running?session=' + encodeURIComponent(sid), {headers: hdrs(), cache: 'no-store'});
        if (r.ok){
          const d = await r.json().catch(() => ({}));
          if (d.active){
            result.mode = 'bg-tail-snapshot';
            _renderBgLiveProgress(sid, d, null);
            if (!_BG_WATCHERS[sid]){
              toast('🔄 已接回后台实时尾部快照，完成后自动校准历史');
              watchBackendSession(sid, null);
            }
            syncStreamUI();
          } else {
            result.mode = 'history-calibrated';
            if (_BG_WATCHERS[sid]){
              clearInterval(_BG_WATCHERS[sid].timer);
              delete _BG_WATCHERS[sid];
            }
            const hadBgLive = Boolean(log.querySelector('.msg.a[data-bg-live="1"]'));
            if (hadBgLive){
              log.querySelectorAll('.msg.a[data-bg-live="1"]').forEach(el => el.remove());
            }
            await syncSessionFromServer(sid, {
              force: hadBgLive || cameFromOffline || Boolean(o.force),
              toastText: '✅ 已自动同步并校准后台完成的完整回复',
            });
            syncStreamUI();
          }
        }
      }catch(_){}
      await Promise.all([rtPromise, pendingPromise]);
      return result;
    } finally {
      _resumeInflight = null;
    }
  })();
  return _resumeInflight;
}


export function curStreamKey(){
  return store.session || (store.useRelay ? ('relay:' + (store.relaySid || store.useRelay.provider)) : '');
}
export function isCurrentStreaming(){
  const k = curStreamKey();
  return Boolean((k && LIVE_STREAMS[k]) || (store.session && _BG_WATCHERS[store.session] && _BG_WATCHERS[store.session].active));
}
export function syncStreamUI(){
  const on = isCurrentStreaming();
  if (sendBtn.disabled !== on) sendBtn.disabled = on;
  const footer = sendBtn.closest('footer');
  if (footer.hasAttribute('data-running') !== on) footer.toggleAttribute('data-running', on);
  const busyBar = $('busyBar');
  if (busyBar){
    const display = on && store.useRelay ? 'flex' : 'none';
    if (busyBar.style.display !== display) busyBar.style.display = display;
  }
  document.querySelectorAll('.sess').forEach(el => {
    const sid = el.dataset.sid;
    const run = Boolean(sid && (LIVE_STREAMS[sid] || (_BG_WATCHERS[sid] && _BG_WATCHERS[sid].active)));
    let dot = el.querySelector('.run-dot');
    if (run && !dot){
      dot = document.createElement('span');
      dot.className = 'run-dot';
      dot.textContent = '● 生成中';
      dot.style.cssText = 'font-size:10.5px;color:var(--ok);font-weight:600;margin-left:6px';
      const dEl = el.querySelector('.d');
      if (dEl) dEl.appendChild(dot);
    } else if (!run && dot){
      dot.remove();
    }
  });
}

// Core send() pipeline (preserves exact frozenBlocks..scheduleMd slice for tests/test_render_fixes_20261203.py)
export async function send(){
  if(qs.has('taskSpace') && document.body.dataset.taskSpaceReady!=='true'){toast('子空间尚未加载成功，未发送任何模型请求');return;}
  if ($('modePicker').open || $('executionModePicker').open || store.dispatchGateBusy || (taskSpaces && taskSpaces.isOpen()) || (dispatchBoard && dispatchBoard.isOpen())) return; // Never submit a message from the mode dialog.
  if (store._pendingNewSessionPromise){ try{ await store._pendingNewSessionPromise; }catch(_){} }
  const hadNoSession = !store.session;
  syncSessionComposeBucket(store.session);
  const rawInp = inp.value.trim();
  const quotesSnap = store.citedQuotes.slice();
  const text = (formatCitationsPrefix(quotesSnap) + rawInp).trim();
  if (store.attached.some(a => a && a._uploading)){
    toast('图片正在秒传中，请稍候 1 秒…');
    return;
  }
  if ((!text && !store.attached.length) || isCurrentStreaming()) return;
  if (!dispatchBoard){toast('模型调度组件未加载，请刷新页面后再发送');return;}
  const draftStamp=dispatchDraftStamp();
  const baseRoute=dispatchCurrentRoute();
  let dispatchChoice;
  store.dispatchGateBusy=true;
  try{dispatchChoice=await dispatchBoard.beforeSend(inp.value);}finally{store.dispatchGateBusy=false;}
  if(!dispatchChoice)return;
  if(!modelSelection.canSend(dispatchChoice.route,dispatchChoice.once))return;
  if(dispatchDraftStamp()!==draftStamp && dispatchChoice.once){toast('草稿、附件或会话已变化，请重新确认后发送');return;}
  // Session-scoped selection may update only the model. All other draft state must stay unchanged.
  const draftBefore=JSON.parse(draftStamp),draftAfter=JSON.parse(dispatchDraftStamp());
  draftBefore[2]=draftAfter[2];draftBefore[3]=draftAfter[3];
  if(JSON.stringify(draftBefore)!==JSON.stringify(draftAfter)){toast('草稿、附件或会话已变化，请重新确认后发送');return;}
  if (!store.useRelay && !store.session){
    await newSession();
    if (!store.useRelay && !store.session) return;
    if (hadNoSession && store.session) migrateNewComposeToSession(store.session);
  }

  const chosenRoute=dispatchChoice.route;
  if(!modelSelection.canSend(chosenRoute,dispatchChoice.once))return;
  const myRelay = chosenRoute.provider ? {provider:chosenRoute.provider,model:chosenRoute.model,name:chosenRoute.name,effort:chosenRoute.effort || null} : null;
  const myEffortVal=chosenRoute.effort || '';
  const dispatchModel=chosenRoute.model;
  if(dispatchChoice.once && store.session)saveSessionModel(store.session,baseRoute.provider?'relay:'+baseRoute.provider+':'+baseRoute.model:baseRoute.model,baseRoute.effort);
  if(dispatchChoice.once)toast('本条使用：'+chosenRoute.name+' · '+dispatchModel+'；会话默认模型不变');
  const mySid = myRelay ? (store.session || store.relaySid) : store.session;
  if (hadNoSession && mySid) migrateNewComposeToSession(mySid);
  const myBucket = _getComposeBucket(mySid || store.session || '__new__');
  const myKey = store.session || (myRelay ? ('relay:' + (mySid || myRelay.provider)) : '');
  const myModelVal = myRelay ? ('relay:' + myRelay.provider + ':' + myRelay.model) : dispatchModel;

  if (!myKey || LIVE_STREAMS[myKey]) return;
  if (mySid && _STOPPING_PROMISES[mySid]){
    try{ await _STOPPING_PROMISES[mySid]; }catch(_){}
  }
  if (!dispatchChoice.once && mySid && myModelVal) saveSessionModel(mySid, myModelVal, myEffortVal);
  invalidateSessionCache(store.session);
  const isViewingMine = () => (curStreamKey() === myKey);

  inp.value = ''; autoGrow();
  const files = myBucket.attached.filter(a => a && (a.path || a.url) && !a._uploading);
  myBucket.citedQuotes.length = 0;
  myBucket.attached.length = 0;
  saveDraft('', mySid || store.session);
  if (_composeBucketKey(store.session) === _composeBucketKey(mySid || store.session)) renderChips();
  const userDisplay = text + (files.length ? (text ? '\n' : '') + '📎 ' +
    files.map(a=>a.name).join(', ') : '');
  const {w: userW, b: userB} = addMsg('user', userDisplay);
  appendMsgFiles(userW, userB, files, true);
  const {w, b} = addMsg('assistant', '', myRelay ? ((myRelay.name || myRelay.provider) + ' · ' + myRelay.model) : '');
  b.classList.add('cur');
  let thinkBox = null, thinkBoxes = [], thinkLastLbl = 0, thinkTicker = null, thinkTotalMs = 0, serverThinkSec = 0, lastStreamKind = '', toolsBox = null, stageBox = null, stageTimer = null, stageStart = Date.now(), out = '';
  let mdDirty = false, mdRaf = 0, mdLastAt = 0, streamErrMsg = '', streamAborted = false;
  let frozenBlocks = [], frozenHtml = [], frozenWrap = null, liveTail = null;
  let liveTailHtml = '', mdRenderedHtml = '', mdFinalSource = null, mdTimer = 0, mdLastDur = 0;
  const nearBottom = () => (log.scrollHeight - log.scrollTop - log.clientHeight) < 120;
  // Shared token-aware splitter: never cut lists, fences or display math at
  // an internal blank line. If the engine is unavailable, render one live tail.
  const splitClosedBlocks = (src) => window.AgMath && window.AgMath.splitClosedBlocks
    ? window.AgMath.splitClosedBlocks(src) : {closed: [], tail: src || ''};
  const flushMd = (force) => {
    if (!force && !mdDirty) return;
    if (force && mdFinalSource === out) return;
    mdDirty = false;
    if (mdRaf){ cancelAnimationFrame(mdRaf); mdRaf = 0; }
    if (mdTimer){ clearTimeout(mdTimer); mdTimer = 0; }
    const _tFlush0 = performance.now();
    const stick = isViewingMine() && nearBottom();
    // Use the same incremental path on completion, preserving already-painted
    // KaTeX nodes. Only fall back to a full DOM replacement if whole-document
    // Markdown semantics differ (e.g. a reference definition added at the end).
    {
      const { closed, tail } = splitClosedBlocks(out);
      if (!closed.length){
        const html = md(out);
        if (frozenWrap || mdRenderedHtml !== html) b.innerHTML = html;
        frozenBlocks = []; frozenHtml = []; frozenWrap = null; liveTail = null;
        liveTailHtml = ''; mdRenderedHtml = html;
      } else {
        if (!frozenWrap || !b.contains(frozenWrap)){
          b.innerHTML = '';
          frozenWrap = document.createElement('div');
          frozenWrap.className = 'md-frozen';
          liveTail = document.createElement('div');
          liveTail.className = 'md-tail';
          b.appendChild(frozenWrap);
          b.appendChild(liveTail);
          frozenBlocks = []; frozenHtml = []; liveTailHtml = '';
        }
        // 若前序已闭合块发生回退变更则对齐截断，否则严格只追加新闭合块（已闭合块永不重排）
        let samePrefix = 0;
        while (samePrefix < frozenBlocks.length && samePrefix < closed.length && frozenBlocks[samePrefix] === closed[samePrefix]){
          samePrefix++;
        }
        while (frozenBlocks.length > samePrefix){
          frozenBlocks.pop(); frozenHtml.pop();
          if (frozenWrap.lastElementChild) frozenWrap.lastElementChild.remove();
        }
        for (let i = samePrefix; i < closed.length; i++){
          const seg = document.createElement('div');
          seg.className = 'md-seg';
          const html = md(closed[i]);
          seg.innerHTML = html;
          frozenWrap.appendChild(seg);
          frozenBlocks.push(closed[i]); frozenHtml.push(html);
        }
        const tailHtml = tail ? md(tail) : '';
        if (tailHtml !== liveTailHtml) liveTail.innerHTML = tailHtml;
        liveTailHtml = tailHtml;
        mdRenderedHtml = frozenHtml.join('') + liveTailHtml;
      }
    }
    if (force){
      const finalHtml = md(out);
      if (mdRenderedHtml !== finalHtml){
        frozenBlocks = []; frozenHtml = []; frozenWrap = null; liveTail = null;
        liveTailHtml = ''; b.innerHTML = finalHtml; mdRenderedHtml = finalHtml;
      }
    }
    mdFinalSource = force ? out : null;
    b.dataset.rawSig = normTextSig(out);
    if (stick) log.scrollTop = log.scrollHeight;
    if (force) repaintVisibleLog();
    mdLastDur = performance.now() - _tFlush0;
  };
  const scheduleMd = () => {
    mdDirty = true;
    if (mdRaf || mdTimer) return;
    // Native display VSync (60/90/120/144Hz): schedule directly on next animation frame
    // whenever incremental render stays fast (<= 5.5ms); softly pace only on heavy blocks.
    if (mdLastDur <= 5.5){
      mdRaf = requestAnimationFrame(() => { mdRaf = 0; flushMd(false); });
    } else {
      const paceMs = Math.min(34, Math.ceil(mdLastDur * 2));
      mdTimer = setTimeout(() => {
        mdTimer = 0;
        mdRaf = requestAnimationFrame(() => { mdRaf = 0; flushMd(false); });
      }, paceMs);
    }
  };
  let escShown = false;
  const ensureStageBox = () => {
    if (!stageBox){
      stageBox = document.createElement('div');
      stageBox.className = 'stage-bar';
      stageBox.innerHTML = '<span class="stage-dot"></span><span class="stage-lbl">正在处理…</span><span class="stage-prog"></span>' +
        (myRelay ? '<button type="button" class="conv-btn" title="不丢弃当前进度，进入强制收口直接给出当前最佳结论">⚡ 立刻收口</button>' : '') +
        '<span class="stage-sec">0s</span>';
      const cb = stageBox.querySelector('.conv-btn');
      if (cb){
        cb.onclick = async () => {
          cb.disabled = true;
          cb.textContent = '⏳ 正在收口…';
          try{
            await fetch('/api/converge', {method:'POST', headers:hdrs(), body:JSON.stringify({session:mySid})});
            toast('⚡ 已通知引擎基于当前推导立即收口出答案');
          }catch(_){}
        };
      }
      w.insertBefore(stageBox, b);
      stageStart = Date.now();
      stageTimer = setInterval(() => {
        if (stageBox){
          const sEl = stageBox.querySelector('.stage-sec');
          if (sEl) sEl.textContent = Math.floor((Date.now() - stageStart) / 1000) + 's';
        }
      }, 1000);
    }
    return stageBox;
  };
  const updateStage = (st) => {
    if (!st || st.phase === 'done' || !st.label){
      if (stageTimer){ clearInterval(stageTimer); stageTimer = null; }
      if (stageBox){ stageBox.remove(); stageBox = null; }
      return;
    }
    ensureStageBox();
    const lbl = stageBox.querySelector('.stage-lbl');
    if (lbl) lbl.textContent = st.label;
  };
  const toolEls = {}, toolRes = {};

  const myCtrl = new AbortController();
  const t0 = Date.now();
  let zombieHandedOff = false, zombieChecking = false, zombieTimer = null, localThinkChars = 0;
  const liveRec = {
    key: myKey, sid: mySid, isRelay: Boolean(myRelay), relay: myRelay, ctrl: myCtrl,
    userW, userText: text, w, b, t0, lastRxAt: Date.now(), checkZombie: null
  };
  liveRec.checkZombie = async (fromResume, forceNow) => {
    if (zombieHandedOff || zombieChecking || !mySid || LIVE_STREAMS[myKey] !== liveRec) return;
    const idleMs = Date.now() - (liveRec.lastRxAt || t0);
    if (!forceNow && idleMs < (fromResume ? 6000 : 60000)) return;
    zombieChecking = true;
    try{
      const rr = await fetch('/api/running?session=' + encodeURIComponent(mySid), {headers: hdrs(), cache: 'no-store'});
      if (!rr.ok || zombieHandedOff || LIVE_STREAMS[myKey] !== liveRec) return;
      const rd = await rr.json().catch(() => ({}));
      const stillIdle = Date.now() - (liveRec.lastRxAt || t0);
      if (!forceNow && stillIdle < (fromResume ? 5000 : 12000)) return;
      if (rd.active){
        const lv = rd.live || {};
        const ahead = ((lv.thinkChars || 0) > localThinkChars + 60) ||
          ((lv.text || '').length > out.length + 10) ||
          (Array.isArray(lv.tools) && lv.tools.length > Object.keys(toolEls).length);
        if (forceNow || ahead || stillIdle >= (fromResume ? 15000 : 45000)){
          zombieHandedOff = true;
          if (zombieTimer){ clearInterval(zombieTimer); zombieTimer = null; }
          delete LIVE_STREAMS[myKey];
          try{ updateStage(null); }catch(_){}
          try{ myCtrl.abort(); }catch(_){}
          _renderBgLiveProgress(mySid, rd, b);
          watchBackendSession(mySid, b);
          toast('🔄 切回前台已无缝接续后台实时进度');
        }
      } else if (forceNow || stillIdle >= (fromResume ? 8000 : 20000)){
        zombieHandedOff = true;
        if (zombieTimer){ clearInterval(zombieTimer); zombieTimer = null; }
        delete LIVE_STREAMS[myKey];
        try{ updateStage(null); }catch(_){}
        try{ myCtrl.abort(); }catch(_){}
        await syncSessionFromServer(mySid, {force: true, toastText: forceNow ? '🔄 服务已重启，已同步中断前抢救的进度' : '✅ 后台任务已完成，已自动同步完整回复'});
      }
    }catch(_){
    }finally{
      zombieChecking = false;
    }
  };
  LIVE_STREAMS[myKey] = liveRec;
  zombieTimer = setInterval(() => { liveRec.checkZombie(false); }, 8000);
  syncStreamUI();

  const myMode = store.CHAT_MODE || 'agent';
  const myCouncil = store.NEXT_COUNCIL;
  if (store.NEXT_COUNCIL){ store.NEXT_COUNCIL = false; renderModeBar(); }

  try{
    let r;
    if (myRelay){
      r = await fetch('/api/relay/prompt', {method:'POST', headers:hdrs(),
        signal: myCtrl.signal,
        body: JSON.stringify({provider:myRelay.provider,
          model:myRelay.model, session:mySid, text,
          mode: myMode, council: myCouncil,
          files: files.map(a => ({path:a.path, url:a.url, mime:a.mime, name:a.name})),
          effort: myEffortVal || null})});
    } else {
      r = await fetch('/api/prompt', {method:'POST', headers:hdrs(),
        signal: myCtrl.signal, body: JSON.stringify({session: mySid, text, files, mode: myMode, council: myCouncil, model: myModelVal || undefined})});
    }
    if (!r.ok){
      let errTxt = '';
      try {
        const rawErr = await r.text();
        try {
          const j = JSON.parse(rawErr);
          errTxt = j.error || rawErr.slice(0, 300);
        } catch(_) {
          const trimmed = rawErr.trim();
          if (/^<(?:!doctype|html)\b/i.test(trimmed)){
            const tm = trimmed.match(/<title[^>]*>([^<]{1,120})<\/title>/i);
            const title = tm ? tm[1].replace(/\s+/g, ' ').trim() : '';
            const isCf = /cloudflare|cf-ray|ie6 oldie/i.test(trimmed);
            const tag = isCf ? 'Cloudflare 网关异常' : '网关返回 HTML 错误页';
            errTxt = 'HTTP ' + r.status + ' (' + tag + (title ? ': ' + title : '') + ')，请刷新页面或稍后重试';
          } else {
            errTxt = trimmed ? ('HTTP ' + r.status + ': ' + trimmed.slice(0, 300)) : ('HTTP ' + r.status);
          }
        }
      } catch(_) {}
      b.classList.remove('cur');
      throw new Error(errTxt || ('HTTP ' + r.status));
    }
    if (!dispatchChoice.once && mySid && myModelVal) saveSessionModel(mySid, myModelVal, myEffortVal);
    if (mySid && !store.allSessions.some(x => x.sessionId === mySid)){
      setTimeout(() => refreshSessions(), 300);
    }
    const reader = r.body.getReader(), dec = new TextDecoder();
    let buf = '', meta = '', verifyShown = false, streamDone = false;
    while (!streamDone){
      const {done, value} = await reader.read();
      if (done) break;
      liveRec.lastRxAt = Date.now();
      buf += dec.decode(value, {stream:true});
      let i;
      while ((i = buf.indexOf('\n\n')) >= 0){
        const raw = buf.slice(0, i).trim(); buf = buf.slice(i+2);
        if (!raw.startsWith('data:')) continue;
        let ev; try{ ev = JSON.parse(raw.slice(5).trim()); }catch(e){ continue; }

        if (ev.error){
          streamErrMsg = String(ev.error);
          if (mdRaf){ clearTimeout(mdRaf); mdRaf = 0; }
          mdDirty = false;
          b.innerHTML = (out ? md(out) + '\n' : '') + '<p style="color:var(--err)">[错误] '
            + esc(streamErrMsg) + '</p>';
          continue;
        }
        if (ev.verifyUrl && !verifyShown){
          verifyShown = true;
          store.ACCT_INFO.verifyUrl = ev.verifyUrl;
          w.appendChild(makeVerifyBanner(ev.verifyUrl));
          continue;
        }
        if (ev.checkpoint){
          const ckEl = renderCheckpointCard(ev.checkpoint);
          if (ckEl) w.appendChild(ckEl);
          continue;
        }
        if (ev.confirm){ askConfirm(ev.confirm); continue; }
        if (ev.ask){ askUserModal(ev.ask); continue; }
        if (ev.stage){ updateStage(ev.stage); continue; }
        if (ev.progress){
          const pg = ev.progress;
          ensureStageBox();
          const pEl = stageBox && stageBox.querySelector('.stage-prog');
          if (pEl){
            const parts = [];
            if (pg.seg > 1) parts.push('续算 #' + pg.seg);
            if (pg.used && pg.budget) parts.push(fmtN(pg.used) + '/' + fmtN(pg.budget));
            if (pg.level >= 2) parts.push('⚠️ 疑似绕圈(L' + pg.level + ')');
            else if (pg.level === 1) parts.push('进展监测中');
            if (typeof pg.cache_hit === 'number') parts.push('缓存 ' + Math.round(pg.cache_hit * 100) + '%');
            pEl.textContent = parts.length ? ('· ' + parts.join(' · ')) : '';
          }
          if (pg.escalate_hint && !escShown){
            escShown = true;
            const ec = document.createElement('div');
            ec.className = 'esc-card';
            ec.innerHTML = '<span>💡 检测到模型正在纯对话中“脑内模拟运行代码”，切换为 Agent 模式可直接调用真实 Python 终端秒算精确值</span>' +
              '<button type="button" class="conv-btn">🛠️ 切到 Agent 模式</button>';
            ec.querySelector('button').textContent = '选择 Agent 模式…';
            ec.querySelector('button').onclick = () => openModePicker('agent');
            w.insertBefore(ec, b);
          }
          continue;
        }
        if (ev.ladder){
          ensureStageBox();
          const lbl = stageBox && stageBox.querySelector('.stage-lbl');
          if (lbl && ev.ladder.level) lbl.textContent = '收敛监测升至 ' + ev.ladder.level + '…';
          continue;
        }
        if (ev.seam){
          ensureStageBox();
          const pEl = stageBox && stageBox.querySelector('.stage-prog');
          if (pEl && ev.seam.overlap_chars) pEl.textContent = '· 无缝缝合（已削去重复 ' + ev.seam.overlap_chars + ' 字）';
          continue;
        }

        if (Array.isArray(ev.attachments)){
          const receipt=document.createElement('details');
          receipt.className='attachment-receipt';
          receipt.style.cssText='font-size:13px;color:var(--dim);padding:8px 0;line-height:1.6';
          const summary=document.createElement('summary');
          summary.textContent='附件装配回执 · '+ev.attachments.length+'项（不代表模型已理解）';
          summary.style.minHeight='44px';receipt.appendChild(summary);
          for (const item of ev.attachments){
            const line=document.createElement('div');
            const labels={visual:'已装配图像',text:'已装配正文',partial:'仅装配部分正文',unavailable:'未能装配正文',failed:'未能装配'};
            line.textContent=(item.history?'历史 · ':'')+item.name+'：'+(labels[item.status]||item.status)+
              (item.images?' · '+item.images+'张图':'')+
              (item.totalPages?' · 图像页 '+(item.pages||[]).join(',')+'/'+item.totalPages:'')+
              (item.reason?' · '+item.reason:'');
            receipt.appendChild(line);
          }
          w.insertBefore(receipt,b);continue;
        }
        if (ev.compress){
          const cd = document.createElement('div');
          cd.style.cssText = 'align-self:center;font-size:11.5px;color:var(--dim2);' +
            'background:var(--bg3);border:1px solid var(--line);border-radius:14px;' +
            'padding:4px 12px;margin:4px 0';
          const tag = ev.compress.mode === 'acp_auto' ? '（官方同窗口高保真接管）' : '';
          const arch = ev.compress.archive ? (' · 归档 ' + ev.compress.archive) : '';
          cd.textContent = ev.compress.deferred
            ? ('📦 暂缓自动压缩：' + (ev.compress.reason || '完整交接未通过，保持原会话'))
            : ('📦 早期对话已压缩为 ' + ev.compress.chars +
              ' 字摘要（归档 ' + ev.compress.dropped + ' 条' + arch + '）' + tag);
          cd.title = ev.compress.deferred ? '未截断历史，未切换模型或供应商' : ('最近 ' + ev.compress.kept + ' 条保留原文');
          if (isViewingMine()){ log.appendChild(cd); scroll(); }
          continue;
        }
        const closeCurrentThinkBox = () => {
          if (!thinkBox || thinkBox.dataset.closed === '1') return;
          thinkBox.dataset.closed = '1';
          thinkBox.classList.remove('is-thinking');
          const dtMs = Math.max(100, Date.now() - (thinkBox._t0 || Date.now()));
          thinkBox._sec = dtMs / 1000;
          thinkTotalMs += dtMs;
          const prevL = thinkBox.querySelector('.lbl');
          const prevN = Number(thinkBox.dataset.chars || 0);
          if (prevL){
            const metaBits = [_fmtThinkSec(thinkBox._sec)];
            if (prevN) metaBits.push(fmtN(prevN) + ' 字');
            updateThinkLabelInPlace(prevL, '思考过程', metaBits.join(' · '));
          }
        };
        const refreshThinkLiveLbl = (tb) => {
          if (!tb || tb.dataset.closed === '1') return;
          tb.classList.add('is-thinking');
          const l = tb.querySelector('.lbl');
          if (!l) return;
          const curSec = Math.max(0, (Date.now() - (tb._t0 || Date.now())) / 1000);
          const curChars = Number(tb.dataset.chars || 0);
          const metaBits = [_fmtThinkSec(curSec)];
          if (curChars) metaBits.push(fmtN(curChars) + ' 字');
          updateThinkLabelInPlace(l, '思考中', metaBits.join(' · '));
        };
        if (ev.think && CFG.showThinking){
          const needNewThink = !thinkBox || lastStreamKind === 'tool';
          if (needNewThink){
            if (thinkBox) closeCurrentThinkBox();
            const stickLog = isViewingMine() && nearBottom();
            thinkBox = createThinkCapsule({ title: '思考中', meta: '0.0秒', t0: Date.now(), chars: 0, text: '' });
            w.insertBefore(thinkBox, b);
            thinkBoxes.push(thinkBox);
            thinkLastLbl = 0;
            if (!thinkTicker){
              thinkTicker = setInterval(() => {
                if (thinkBox && lastStreamKind === 'think' && thinkBox.dataset.closed !== '1'){
                  refreshThinkLiveLbl(thinkBox);
                }
              }, 250);
            }
            if (stickLog) log.scrollTop = log.scrollHeight;
          }
          const stickThink = !thinkBox.classList.contains('collapsed') &&
            (thinkBox.scrollHeight - thinkBox.scrollTop - thinkBox.clientHeight) < 48;
          const tBody = thinkBox.querySelector('.tl-think-body') || thinkBox;
          const tn = tBody.lastChild;
          if (tn && tn.nodeType === 3) tn.appendData(ev.think);
          else tBody.appendChild(document.createTextNode(ev.think));
          const curChars = Number(thinkBox.dataset.chars || 0) + ev.think.length;
          thinkBox.dataset.chars = String(curChars);
          localThinkChars += ev.think.length;
          const nowMs = Date.now();
          if (nowMs - thinkLastLbl >= 220){
            thinkLastLbl = nowMs;
            refreshThinkLiveLbl(thinkBox);
          }
          if (stickThink) thinkBox.scrollTop = thinkBox.scrollHeight;
          lastStreamKind = 'think';
        }
        if (ev.tool && CFG.showTools){
          if (!toolsBox || lastStreamKind === 'think'){
            if (thinkBox && lastStreamKind === 'think') closeCurrentThinkBox();
            toolsBox = document.createElement('div');
            toolsBox.className = 'tools';
            w.insertBefore(toolsBox, b);
          }
          const id = ev.tool.tool_call_id || ev.tool.id || ('t'+Math.random());
          let el = toolEls[id];
          if (!el){
            const stickLog = isViewingMine() && nearBottom();
            const createdTool = createToolTimelineEntry(ev.tool);
            el = createdTool.el;
            toolsBox.appendChild(createdTool.item);
            toolEls[id] = el;
            toolRes[id] = createdTool.res;
            if (stickLog) log.scrollTop = log.scrollHeight;
          } else {
            updateToolTimelineEntry(el, toolRes[id], ev.tool);
          }
          window.__AGY_HOOKS__.emitTool(el, id, ev.tool);
          const tTitleLow = ((ev.tool.title || '') + ' ' + (ev.tool.args || '')).toLowerCase();
          if (/subagent|council|invoke_subagent|swarm/.test(tTitleLow)){
            scheduleSubagentPillRefresh(mySid);
          }
          lastStreamKind = 'tool';
        }
        if (ev.title){
          if (isViewingMine()) hTitle.textContent = ev.title;
          refreshSessions();
        }
        if (ev.x){
          if (thinkBox && lastStreamKind === 'think' && thinkBox.dataset.closed !== '1'){
            closeCurrentThinkBox();
          }
          lastStreamKind = 'text';
          out += ev.x; scheduleMd();
        }
        if (ev.ctx){
          const merged = normalizeSessionCtx(ev.ctx);
          if (merged){
            if (mySid) saveSessionCtx(mySid, merged);
            if (isViewingMine()){
              store.CTX = merged;
              updateUsageBar();
            }
          }
        }
        if (ev.thinkSec && Number(ev.thinkSec) > 0){
          serverThinkSec = Number(ev.thinkSec);
        }
        if (ev.u){
          const u = ev.u;
          if (u.thinkSec && Number(u.thinkSec) > 0) serverThinkSec = Number(u.thinkSec);
          if (isViewingMine()){
            if (u.rounds){          // 中转站：多轮累计，直接累加
              store.SESS_USAGE.in += u.in || 0;
              store.SESS_USAGE.out += u.out || 0;
              if (u.think) store.SESS_USAGE.think = (store.SESS_USAGE.think||0) + u.think;
              if (u.cacheRead) store.SESS_USAGE.cacheRead =
                (store.SESS_USAGE.cacheRead||0) + u.cacheRead;
              if (u.cacheWrite) store.SESS_USAGE.cacheWrite =
                (store.SESS_USAGE.cacheWrite||0) + u.cacheWrite;
              if (u.visionTokens) store.SESS_USAGE.visionTokens =
                (store.SESS_USAGE.visionTokens||0) + u.visionTokens;
              if (u.images) store.SESS_USAGE.images =
                (store.SESS_USAGE.images||0) + u.images;
            } else {                 // agy：单轮精确值
              store.SESS_USAGE.in += u.in || 0;
              store.SESS_USAGE.out += u.out || 0;
              store.SESS_USAGE.think = (store.SESS_USAGE.think||0) + (u.think || 0);
              store.SESS_USAGE.cacheRead = (store.SESS_USAGE.cacheRead||0) + (u.cacheRead || 0);
              store.SESS_USAGE.cacheWrite = (store.SESS_USAGE.cacheWrite||0) + (u.cacheWrite || 0);
            }
            if (u.cacheReported || u.cacheRead || u.cacheWrite){
              store.SESS_USAGE.cacheReported = true;
            }
            const den = store.SESS_USAGE.in + (store.SESS_USAGE.cacheRead||0);
            store.SESS_USAGE.cacheRate = store.SESS_USAGE.cacheReported
              ? (den ? (store.SESS_USAGE.cacheRead||0) / den * 100 : 0) : null;
            updateUsageBar();
          }
          const p = [];
          if (u.in) p.push('in ' + fmtN(u.in));
          if (u.out) p.push('out ' + fmtN(u.out));
          if (u.cacheRead) p.push('缓存 ' + fmtN(u.cacheRead));
          if (u.think) p.push('思考 ' + fmtN(u.think));
          if (u.contCount) p.push('续算 ' + u.contCount + '次');
          if (u.seamTrimmed) p.push('无缝裁重 ' + u.seamTrimmed + '字');
          if (u.requestedEffort && u.requestedEffort !== 'default'){
            const effShow = u.effectiveEffort || '未知';
            p.push('档位 ' + u.requestedEffort + (effShow !== u.requestedEffort ? ('→' + effShow) : ''));
          }
          if (u.degraded) p.push('⚠️ 降级/收口(' + u.degraded + ')');
          if (u.privacyMasked) p.push('🛡️ 本机已保护 ' + u.privacyMasked + ' 项');
          if (u.rounds) p.push(u.rounds + ' 轮');
          meta = p.join(' · ');
        }
        if (ev.usageRecord) appendUsageRecord(w, ev.usageRecord);
        if (ev.session && myRelay && isViewingMine()) store.relaySid = ev.session;
        if (ev.done){ if (!streamErrMsg) flushMd(true); streamDone = true; break; }
      }
    }
    // 切后台/网关提前截断 SSE 流时，reader.read() 可能不抛异常直接返回 done:true 且无 ev.done：绝不静默中断！
    if (!streamDone && !streamErrMsg && !zombieHandedOff && mySid){
      zombieHandedOff = true;
      if (zombieTimer){ clearInterval(zombieTimer); zombieTimer = null; }
      if (LIVE_STREAMS[myKey] === liveRec) delete LIVE_STREAMS[myKey];
      try{ updateStage(null); }catch(_){}
      b.innerHTML = (out ? md(out) + '\n' : '') +
        '<p class="bg-sync-note" style="color:var(--accent);font-size:12px;margin-top:8px">🔄 连接已由后台接管，任务继续在服务器执行，完成后自动同步完整回复…</p>';
      watchBackendSession(mySid, b);
      return;
    }
    if (!streamErrMsg) flushMd(true);
    if (thinkBox && thinkBox.dataset.closed !== '1'){
      thinkBox.dataset.closed = '1';
      const dtMs = Math.max(100, Date.now() - (thinkBox._t0 || Date.now()));
      thinkBox._sec = dtMs / 1000;
      thinkTotalMs += dtMs;
    }
    const effThinkSec = serverThinkSec > 0 ? serverThinkSec : (thinkTotalMs > 0 ? thinkTotalMs / 1000 : 0);
    if (thinkBoxes.length === 1 && effThinkSec > 0){
      thinkBoxes[0]._sec = effThinkSec;
    }
    const sec = ((Date.now()-t0)/1000).toFixed(1);
    const m = document.createElement('div');
    m.className = 'meta';
    const timeBits = [];
    if (effThinkSec > 0) timeBits.push('思考 ' + effThinkSec.toFixed(1) + 's');
    timeBits.push('总耗时 ' + sec + 's');
    m.innerHTML = (meta ? '<span>'+esc(meta)+'</span>' : '') +
      '<span>'+esc(timeBits.join(' · '))+'</span>';
    w.appendChild(m);
  }catch(e){
    if (mdRaf){ clearTimeout(mdRaf); mdRaf = 0; }
    mdDirty = false;
    if (zombieHandedOff){
      // 已无感交接给后台轮询 watcher，绝不覆盖气泡为 [已停止]
    } else if (e.name === 'AbortError'){
      streamAborted = true;
      b.innerHTML = (out ? md(out) + '\n' : '') + '<p style="color:var(--warn)">[已停止]</p>';
    } else {
      streamErrMsg = e.message || String(e);
      // 切后台/锁屏导致浏览器掐断 fetch 时：若当前在后台先等切回可见，再带退避重试探测服务器状态，绝不误报中断
      let handledByBg = false;
      if (mySid){
        if (document.visibilityState === 'hidden'){
          handledByBg = true;
          zombieHandedOff = true;
          streamErrMsg = '';
          if (LIVE_STREAMS[myKey] === liveRec) delete LIVE_STREAMS[myKey];
          b.innerHTML = (out ? md(out) + '\n' : '') +
            '<p class="bg-sync-note" style="color:var(--accent);font-size:12px;margin-top:8px">🔄 切后台期间任务继续在服务器执行，切回前台后将自动同步完整回复…</p>';
          watchBackendSession(mySid, b);
        } else {
          const waits = [0, 800, 2000, 3500];
          for (const ms of waits){
            if (ms) await new Promise(res => setTimeout(res, ms));
            try{
              const rr = await fetch('/api/running?session=' + encodeURIComponent(mySid), {headers: hdrs(), cache: 'no-store'});
              if (!rr.ok) continue;
              const rd = await rr.json().catch(() => ({}));
              if (rd.active){
                handledByBg = true;
                zombieHandedOff = true;
                streamErrMsg = '';
                if (LIVE_STREAMS[myKey] === liveRec) delete LIVE_STREAMS[myKey];
                _renderBgLiveProgress(mySid, rd, b);
                watchBackendSession(mySid, b);
                break;
              } else {
                const synced = await syncSessionFromServer(mySid, {force: true, toastText: '✅ 后台任务已完成，已自动同步完整回复'});
                if (synced){
                  handledByBg = true;
                  zombieHandedOff = true;
                  streamErrMsg = '';
                  break;
                }
              }
            }catch(_){}
          }
        }
      }
      if (!handledByBg){
        b.innerHTML = (out ? md(out) + '\n' : '') + '<p style="color:var(--err)">[请求失败] ' + esc(streamErrMsg) + '</p>';
        if (mySid) watchBackendSession(mySid, b);
      }
    }
  }finally{
    if (thinkTicker){ clearInterval(thinkTicker); thinkTicker = null; }
    if (zombieTimer){ clearInterval(zombieTimer); zombieTimer = null; }
    if (LIVE_STREAMS[myKey] === liveRec) delete LIVE_STREAMS[myKey];
    if (!zombieHandedOff){
      b.classList.remove('cur');
      try{ if (!streamErrMsg && !streamAborted && out) flushMd(true); }catch(_){}
      try{ updateStage(null); }catch(_){}
      try{ clearSessionConfirms(mySid); }catch(_){}
      for (const tb of thinkBoxes){
        if (tb.dataset.closed !== '1'){
          tb.dataset.closed = '1';
          tb._sec = Math.max(0.1, (Date.now() - (tb._t0 || Date.now())) / 1000);
        }
        tb.classList.remove('is-thinking');
        const l = tb.querySelector('.lbl');
        const n = Number(tb.dataset.chars || 0);
        const mBits = [];
        if (tb._sec) mBits.push(_fmtThinkSec(tb._sec));
        if (n) mBits.push(fmtN(n) + ' 字');
        if (l) updateThinkLabelInPlace(l, '思考过程', mBits.join(' · '));
      }
    }
    syncStreamUI();
    if (isViewingMine()){
      if (nearBottom()) log.scrollTop = log.scrollHeight;
      // 后台完成不抢焦点，避免在平板上意外弹出软键盘。
      if (!myRelay) loadSessionUsage();
    } else {
      const sObj = store.allSessions.find(x => x.sessionId === mySid);
      toast('✅ 后台会话「' + ((sObj && sObj.title) || '对话').slice(0, 18) + '」已回复完成');
    }
    refreshSessions();
    refreshSubagentPill(mySid);
  }
}


const CONFIRM_QUEUE = [];
let ACTIVE_CONFIRM = null;
export function clearSessionConfirms(sid){
  if (!sid) return;
  for (let i = CONFIRM_QUEUE.length - 1; i >= 0; i--){
    if (CONFIRM_QUEUE[i].sid === sid) CONFIRM_QUEUE.splice(i, 1);
  }
  if (ACTIVE_CONFIRM && ACTIVE_CONFIRM.c.sid === sid){
    clearInterval(ACTIVE_CONFIRM.timer);
    ACTIVE_CONFIRM.el.remove();
    ACTIVE_CONFIRM = null;
    pumpConfirmQueue();
  }
}

export function pumpConfirmQueue(){
  if (ACTIVE_CONFIRM || !CONFIRM_QUEUE.length) return;
  const c = CONFIRM_QUEUE.shift();
  const m = document.createElement('div');
  m.style.cssText = 'position:fixed;inset:0;background:rgba(3,6,10,.82);' +
    'z-index:90;display:flex;align-items:center;justify-content:center;padding:18px;backdrop-filter:blur(3px)';
  const box = document.createElement('div');
  box.style.cssText = 'background:var(--bg2);border:1px solid ' + (c.unallowable ? 'var(--err)' : 'var(--warn)') + ';' +
    'border-radius:14px;max-width:540px;width:100%;padding:16px;' +
    'display:flex;flex-direction:column;gap:10px;box-shadow:0 16px 40px rgba(0,0,0,.55)';
  let prettyArgs = c.args || '';
  try{ prettyArgs = JSON.stringify(JSON.parse(prettyArgs), null, 2); }catch(_){}
  const sObj = store.allSessions.find(x => x.sessionId === c.sid);
  const sessLbl = (sObj && sObj.title) ? sObj.title.slice(0, 20) : (c.sid ? c.sid.slice(0, 12) : '当前会话');
  const qNote = CONFIRM_QUEUE.length ? (' · 队列还有 ' + CONFIRM_QUEUE.length + ' 条') : '';
  box.innerHTML =
    '<div style="display:flex;align-items:center;gap:8px;font-weight:700;font-size:15px;color:' + (c.unallowable ? 'var(--err)' : 'var(--warn)') + '">' +
      '<span>🛡️ 高危操作审批确认</span>' +
      (c.unallowable ? '<span style="font-size:11px;padding:2px 7px;border-radius:999px;background:rgba(255,107,129,.18);color:var(--err)">不可豁免</span>' : '') +
      '<span style="flex:1"></span><span class="cfm-cd" style="font-size:11.5px;color:var(--dim2);font-weight:400">300s</span>' +
    '</div>' +
    '<div style="font-size:11.5px;color:var(--dim2)">来源会话：' + esc(sessLbl) + esc(qNote) + '</div>' +
    '<div style="font-size:12.5px;color:var(--dim)">原因：' + esc(c.reason || '高危命令或敏感路径操作') + '</div>' +
    '<div style="font-size:12px;color:var(--acc);font-family:ui-monospace,monospace">工具：' + esc(c.tool || '') + '</div>' +
    '<pre style="background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:10px;font-size:12px;' +
    'max-height:240px;overflow:auto;margin:0;white-space:pre-wrap;word-break:break-word;' +
    'font-family:ui-monospace,Menlo,monospace">' + esc(prettyArgs) + '</pre>';
  const row = document.createElement('div');
  row.style.cssText = 'display:flex;gap:8px;flex-wrap:wrap';
  const no = document.createElement('button');
  no.type = 'button'; no.className = 'btn'; no.textContent = '拒绝'; no.style.flex = '1';
  const yes = document.createElement('button');
  yes.type = 'button'; yes.className = 'btn'; yes.textContent = '仅本次允许';
  yes.style.cssText = 'flex:1;background:var(--warn);border-color:var(--warn);color:#241700;font-weight:700';
  row.appendChild(no); row.appendChild(yes);
  const openedAt = Date.now();
  let submitted = false;
  let remain = 300;
  const cdEl = box.querySelector('.cfm-cd');
  const timer = setInterval(() => {
    remain -= 1;
    if (cdEl) cdEl.textContent = Math.max(0, remain) + 's';
    if (remain <= 0){
      clearInterval(timer);
      if (ACTIVE_CONFIRM && ACTIVE_CONFIRM.el === m){
        m.remove(); ACTIVE_CONFIRM = null; pumpConfirmQueue();
      }
    }
  }, 1000);
  const ans = async decision => {
    if (submitted || Date.now() - openedAt < 280) return; // 防双击误批队列中下一条
    submitted = true;
    clearInterval(timer);
    try{
      const r = await fetch('/api/approval/respond', {method:'POST', headers:hdrs(),
        body: JSON.stringify({cid: c.cid, sid: c.sid || '', decision, allow: decision !== 'deny'})});
      if (!r.ok){
        const d = await r.json().catch(()=>({}));
        toast('审批状态：' + (d.error || ('HTTP ' + r.status)));
      }
    }catch(e){ toast('审批请求失败：' + e.message); }
    m.remove();
    if (ACTIVE_CONFIRM && ACTIVE_CONFIRM.el === m) ACTIVE_CONFIRM = null;
    pumpConfirmQueue();
  };
  if (!c.unallowable){
    const sessBtn = document.createElement('button');
    sessBtn.type = 'button'; sessBtn.className = 'btn ghost'; sessBtn.textContent = '本会话同类放行';
    sessBtn.style.cssText = 'flex:1;border-color:var(--ok);color:var(--ok)';
    sessBtn.onclick = () => ans('session_allow');
    row.appendChild(sessBtn);
  }
  no.onclick = () => ans('deny');
  yes.onclick = () => ans('once');
  box.appendChild(row); m.appendChild(box);
  document.body.appendChild(m);
  ACTIVE_CONFIRM = {c, el: m, timer};
}

export function askConfirm(c){
  CONFIRM_QUEUE.push(c);
  pumpConfirmQueue();
}

/* ---------- 结构化点选提问卡（ask_user） ---------- */

const ASK_QUEUE = [];
let ACTIVE_ASK = null;
export function clearSessionAsks(sid){
  for (let i = ASK_QUEUE.length - 1; i >= 0; i--){
    if (!sid || ASK_QUEUE[i].sid === sid) ASK_QUEUE.splice(i, 1);
  }
  if (ACTIVE_ASK && (!sid || ACTIVE_ASK.q.sid === sid)){
    clearInterval(ACTIVE_ASK.timer);
    ACTIVE_ASK.el.remove();
    ACTIVE_ASK = null;
    pumpAskQueue();
  }
}
export function pumpAskQueue(){
  if (ACTIVE_ASK || !ASK_QUEUE.length) return;
  const q = ASK_QUEUE.shift();
  const m = document.createElement('div');
  m.style.cssText = 'position:fixed;inset:0;background:rgba(3,6,10,.80);' +
    'z-index:92;display:flex;align-items:center;justify-content:center;padding:18px;backdrop-filter:blur(3px)';
  const box = document.createElement('div');
  box.style.cssText = 'background:var(--bg2);border:1px solid var(--acc);border-radius:14px;' +
    'max-width:540px;width:100%;padding:16px;display:flex;flex-direction:column;gap:10px;' +
    'box-shadow:0 16px 40px rgba(0,0,0,.55)';
  const opts = Array.isArray(q.options) ? q.options : [];
  const multi = Boolean(q.multiSelect);
  const chosen = new Set();
  box.innerHTML =
    '<div style="display:flex;align-items:center;gap:8px;font-weight:700;font-size:15px;color:var(--acc)">' +
      '<span>🎛️ 请你做个选择</span>' +
      (multi ? '<span style="font-size:11px;padding:2px 7px;border-radius:999px;background:rgba(122,162,247,.16);color:var(--acc)">可多选</span>' : '') +
      '<span style="flex:1"></span><span class="ask-cd" style="font-size:11.5px;color:var(--dim2);font-weight:400">300s</span>' +
    '</div>' +
    '<div style="font-size:14px;font-weight:600;color:var(--fg);line-height:1.5">' + esc(q.question || '') + '</div>' +
    (q.context ? '<div style="font-size:12px;color:var(--dim2);line-height:1.5">' + esc(q.context) + '</div>' : '');
  const list = document.createElement('div');
  list.style.cssText = 'display:flex;flex-direction:column;gap:7px;max-height:260px;overflow:auto';
  const openedAt = Date.now();
  let submitted = false;
  let remain = 300;
  const cdEl = box.querySelector('.ask-cd');
  const timer = setInterval(() => {
    remain -= 1;
    if (cdEl) cdEl.textContent = Math.max(0, remain) + 's';
    if (remain <= 0){
      clearInterval(timer);
      if (ACTIVE_ASK && ACTIVE_ASK.el === m){ m.remove(); ACTIVE_ASK = null; pumpAskQueue(); }
    }
  }, 1000);
  let customInp = null;
  const submitAsk = async (selArr, cancelled=false) => {
    if (submitted || Date.now() - openedAt < 220) return;
    submitted = true;
    clearInterval(timer);
    const custom = customInp ? customInp.value.trim() : '';
    try{
      const r = await fetch('/api/ask/respond', {method:'POST', headers:hdrs(),
        body: JSON.stringify({qid: q.qid, sid: q.sid || '', selected: selArr, custom, cancelled})});
      if (!r.ok){
        const d = await r.json().catch(()=>({}));
        toast('提问回传失败：' + (d.error || ('HTTP ' + r.status)));
      }
    }catch(e){ toast('提问回传失败：' + e.message); }
    m.remove();
    if (ACTIVE_ASK && ACTIVE_ASK.el === m) ACTIVE_ASK = null;
    pumpAskQueue();
  };
  opts.forEach((opt, idx) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn ghost';
    btn.style.cssText = 'text-align:left;padding:10px 12px;border-radius:10px;line-height:1.45;font-size:13px;justify-content:flex-start;white-space:normal;height:auto';
    btn.textContent = (idx + 1) + '. ' + opt;
    btn.onclick = () => {
      if (!multi){
        submitAsk([opt], false);
        return;
      }
      if (chosen.has(opt)){
        chosen.delete(opt);
        btn.style.borderColor = '';
        btn.style.background = '';
      } else {
        chosen.add(opt);
        btn.style.borderColor = 'var(--acc)';
        btn.style.background = 'rgba(122,162,247,.16)';
      }
    };
    list.appendChild(btn);
  });
  box.appendChild(list);
  if (q.allowCustom !== false){
    customInp = document.createElement('input');
    customInp.type = 'text';
    customInp.placeholder = '或者补充你的自定义想法…';
    customInp.style.cssText = 'width:100%;box-sizing:border-box;padding:9px 11px;border-radius:9px;border:1px solid var(--line2);background:var(--bg);color:var(--fg);font-size:13px';
    customInp.onkeydown = e => {
      if (e.key === 'Enter' && !e.isComposing){
        e.preventDefault();
        const arr = multi ? Array.from(chosen) : [];
        if (arr.length || customInp.value.trim()) submitAsk(arr, false);
      }
    };
    box.appendChild(customInp);
  }
  const row = document.createElement('div');
  row.style.cssText = 'display:flex;gap:8px;justify-content:flex-end;flex-wrap:wrap';
  const skipBtn = document.createElement('button');
  skipBtn.type = 'button'; skipBtn.className = 'btn ghost'; skipBtn.textContent = '跳过（按推荐继续）';
  skipBtn.style.width = 'auto';
  skipBtn.onclick = () => submitAsk([], true);
  row.appendChild(skipBtn);
  if (multi || q.allowCustom !== false){
    const okBtn = document.createElement('button');
    okBtn.type = 'button'; okBtn.className = 'btn'; okBtn.textContent = multi ? '确认提交选项' : '发送自定义补充';
    okBtn.style.cssText = 'width:auto;background:var(--acc);border-color:var(--acc);color:#0b1020;font-weight:700';
    okBtn.onclick = () => {
      const arr = multi ? Array.from(chosen) : [];
      if (!arr.length && !(customInp && customInp.value.trim())){
        toast('请先点选至少一项，或输入自定义补充');
        return;
      }
      submitAsk(arr, false);
    };
    row.appendChild(okBtn);
  }
  box.appendChild(row); m.appendChild(box);
  document.body.appendChild(m);
  ACTIVE_ASK = {q, el: m, timer};
}
export function askUserModal(q){
  ASK_QUEUE.push(q);
  pumpAskQueue();
}

/* ---------- 忙时插话：📌 下步纠偏（Steer）+ 💬 顺便问（BTW） ---------- */

export function appendSteerPill(text){
  const div = document.createElement('div');
  div.style.cssText = 'align-self:flex-end;max-width:86%;margin:4px 0;padding:6px 11px;border-radius:10px;' +
    'background:rgba(122,162,247,.14);border:1px solid rgba(122,162,247,.45);font-size:12px;color:var(--fg)';
  div.innerHTML = '<b style="color:var(--acc)">📌 已排入下步纠偏：</b>' + esc(text);
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
}
export function showBtwCard(question, answer){
  let old = document.getElementById('btwFloatCard');
  if (old) old.remove();
  const card = document.createElement('div');
  card.id = 'btwFloatCard';
  card.style.cssText = 'position:fixed;right:14px;bottom:118px;z-index:75;max-width:min(460px,92vw);' +
    'max-height:52vh;overflow:auto;background:var(--bg2);border:1px solid var(--ok);border-radius:12px;' +
    'padding:12px 14px;box-shadow:0 12px 32px rgba(0,0,0,.5);font-size:13px;line-height:1.55';
  card.innerHTML =
    '<div style="display:flex;align-items:center;gap:8px;margin-bottom:6px">' +
      '<b style="color:var(--ok)">💬 旁路快答 (BTW · 不干扰主任务)</b>' +
      '<span style="flex:1"></span>' +
      '<button type="button" class="iconbtn" style="padding:2px 6px" id="btwCloseBtn">✕</button>' +
    '</div>' +
    '<div style="font-size:11.5px;color:var(--dim2);margin-bottom:6px">问：' + esc(question) + '</div>' +
    '<div class="md-body">' + md(answer || '') + '</div>';
  document.body.appendChild(card);
  const cb = card.querySelector('#btwCloseBtn');
  if (cb) cb.onclick = () => card.remove();
}
export async function sendSteer(){
  const txt = (inp.value || '').trim();
  const sid = (store.useRelay && store.relaySid) || store.session;
  if (!txt){ toast('先在输入框写一句你想纠偏或补充的内容'); inp.focus(); return; }
  if (!sid){ toast('当前没有进行中的会话'); return; }
  inp.value = ''; autoGrow(); saveDraft('');
  try{
    const r = await fetch('/api/relay/steer', {method:'POST', headers:hdrs(),
      body: JSON.stringify({session: sid, text: txt})});
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || ('HTTP ' + r.status));
    appendSteerPill(txt);
    toast('📌 已排入下步纠偏（下轮工具返回时自动交给模型）');
  }catch(e){ toast('纠偏失败：' + e.message); }
}
export async function sendBtw(){
  const txt = (inp.value || '').trim();
  const sid = (store.useRelay && store.relaySid) || store.session;
  if (!txt){ toast('先在输入框写你想顺便问的问题（如“现在做到哪一步了？”）'); inp.focus(); return; }
  if (!store.useRelay || !relayProv){ toast('当前仅中转站运行中支持旁路快问'); return; }
  const btn = $('btwBtn');
  if (btn){ btn.disabled = true; btn.textContent = '💬 查询中…'; }
  inp.value = ''; autoGrow(); saveDraft('');
  try{
    const r = await fetch('/api/relay/btw', {method:'POST', headers:hdrs(),
      body: JSON.stringify({session: sid, text: txt, provider: relayProv, model: relayModel})});
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || ('HTTP ' + r.status));
    showBtwCard(txt, d.answer || '');
  }catch(e){ toast('旁路快问失败：' + e.message); }
  finally{
    if (btn){ btn.disabled = false; btn.textContent = '💬 顺便问 (BTW)'; }
  }
}

let _resumeListenersBound = false;
let _wasBackgrounded = false;
export function initResumeLifecycle() {
  if (_resumeListenersBound) return;
  _resumeListenersBound = true;
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') {
      _wasBackgrounded = true;
    } else if (document.visibilityState === 'visible') {
      _wasBackgrounded = false;
      resumeVisibleSession('visibilitychange');
    }
  });
  window.addEventListener('pageshow', (e) => {
    // Only recover on bfcache restore (e.persisted), never on initial page load!
    if (e && e.persisted) {
      _wasBackgrounded = false;
      resumeVisibleSession('pageshow', { force: true });
    }
  });
  window.addEventListener('offline', () => {
    _wasOffline = true;
  });
  window.addEventListener('online', () => {
    resumeVisibleSession('online', { force: true });
  });
  window.addEventListener('blur', () => {
    _wasBackgrounded = true;
  });
  window.addEventListener('focus', () => {
    if (_wasBackgrounded && document.visibilityState === 'visible') {
      _wasBackgrounded = false;
      resumeVisibleSession('focus');
    }
  });
}

let _streamingInit = false;
export function initStreaming() {
  if (_streamingInit) return;
  _streamingInit = true;
  initResumeLifecycle();
  if (steerBtn) steerBtn.onclick = sendSteer;
  if (btwBtn) btwBtn.onclick = sendBtw;
  if (sendBtn) sendBtn.onclick = send;
stopBtn.onclick = async () => {
  const k = curStreamKey();
  const st = LIVE_STREAMS[k];
  const sid = (store.useRelay && store.relaySid) || store.session;
  if (st && st.ctrl) try{ st.ctrl.abort(); }catch(_){}
  if (st && st.b){
    st.b.classList.remove('cur');
    if (!(st.b.textContent || '').trim()) st.b.textContent = '[已手动中断]';
  }
  if (k) delete LIVE_STREAMS[k];
  if (sid && _BG_WATCHERS[sid]){
    clearInterval(_BG_WATCHERS[sid].timer);
    delete _BG_WATCHERS[sid];
    const tmp = log.querySelector('.msg.a[data-bg-live="1"]');
    if (tmp) tmp.remove();
  }
  clearSessionConfirms(sid);
  clearSessionAsks(sid);
  syncStreamUI();
  const stopP = (async () => {
    try{
      await fetch('/api/stop', {method:'POST', headers:hdrs(),
        body: JSON.stringify({session: sid})});
    }catch(e){}
  })();
  if (sid){
    _STOPPING_PROMISES[sid] = stopP;
    stopP.finally(() => { if (_STOPPING_PROMISES[sid] === stopP) delete _STOPPING_PROMISES[sid]; });
  }
  await stopP;
  toast('已停止当前会话');
};
}
