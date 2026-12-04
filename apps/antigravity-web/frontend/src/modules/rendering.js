/**
 * Rendering module (Phase 5b ESM).
 * Markdown / KaTeX / mhchem rendering, complete image lifecycle (11 browser tests),
 * print-grade code blocks, formula/diagram fullscreen lightbox, micro-timeline history,
 * checkpoint cards, verify banner, message DOM construction, and scroll-to-bottom control.
 */
import { getToken, hdrs } from '../core/api-auth.js';
import { $, log, inp, sel, toBot, esc, toast, normTextSig, repaintVisibleLog, warmMathFonts, fmtN, _fmtThinkSec } from '../core/dom-events.js';
import { iconSvg } from '../core/icons.js';
import { CFG, store } from '../core/store.js';
import { avatarHtml, renderAcctCard, resolveAiIdentity } from './theme-studio.js';
import { loadQuota } from './status-bar.js';
import { addCitation, autoGrow, renderChips, saveDraft } from './composer.js';
import { editMsg, regenerate, branchAt, openSession, fillModels, saveSessionScroll, applySessionScroll, _cancelPinScroll } from './sessions.js';
import { createToolTimelineEntry, createThinkCapsule, renderThinkLabelHtml } from './streaming.js';

export { repaintVisibleLog, warmMathFonts };

// Exact image-lifecycle slice preserved verbatim for tests/test_image_lifecycle.py:
let configuredImageRenderer = null, configuredImageBase = '';
function md(src){
  if (!CFG.markdown) return '<p>' + esc(src).replace(/\n/g,'<br>') + '</p>';
  if (window.AgMath && typeof window.AgMath.render === 'function'){
    const imageBase = window.__AGY_BASE__ || '';
    if (window.AgMath.configureImages && (configuredImageRenderer !== window.AgMath || configuredImageBase !== imageBase)){
      window.AgMath.configureImages({getHeaders: hdrs, base: imageBase});
      configuredImageRenderer = window.AgMath; configuredImageBase = imageBase;
    }
    return window.AgMath.render(src);
  }
  return '<p>' + esc(src).replace(/\n/g,'<br>') + '</p>';
}
log.addEventListener('click', e => {
  const localPrev = e.target.closest('[data-local-preview]');
  if (localPrev){
    const fp = localPrev.dataset.localPreview || '';
    if (!fp) return;
    const oldTxt = localPrev.textContent;
    localPrev.textContent = '加载中…';
    fetch('/api/artifact/file?path=' + encodeURIComponent(fp), {headers: hdrs()})
      .then(r => r.json())
      .then(c => {
        if (!c.ok) throw new Error(c.error || '无法读取文件');
        if (window.AgArtifact) window.AgArtifact.open(c.content || '', c.lang || 'html', c.name || fp);
      })
      .catch(err => toast('打开失败：' + err.message))
      .finally(() => { localPrev.textContent = oldTxt; });
    return;
  }
  const localDown = e.target.closest('[data-local-download]');
  if (localDown){
    const fp = localDown.dataset.localDownload || '';
    if (!fp) return;
    const u = (window.__AGY_BASE__ || '') + '/api/artifact/download?path=' + encodeURIComponent(fp) + '&t=' + encodeURIComponent(getToken());
    const a = document.createElement('a');
    a.href = u; a.download = fp.split('/').pop() || 'file.html';
    document.body.appendChild(a); a.click(); a.remove();
    return;
  }
  const artBtn = e.target.closest('[data-art-preview]');
  if (artBtn){
    const pre = artBtn.closest('pre');
    const codeEl = pre && pre.querySelector('code');
    if (codeEl && window.AgArtifact){
      window.AgArtifact.open(codeEl.textContent || '', artBtn.dataset.artPreview || 'html');
    }
    return;
  }
  const foldBtn = e.target.closest('[data-code-fold]');
  if (foldBtn){
    const pre = foldBtn.closest('pre.code-pre');
    if (pre){
      pre.dataset.userToggled = '1';
      const nowCollapsed = pre.classList.toggle('code-collapsed');
      const totalLines = Number(pre.dataset.lines || 0);
      foldBtn.setAttribute('aria-expanded', nowCollapsed ? 'false' : 'true');
      const lbl = foldBtn.querySelector('.fold-lbl');
      if (lbl) lbl.textContent = nowCollapsed ? ('展开全部 ' + totalLines + ' 行') : '收起代码';
    }
    return;
  }
  const btn = e.target.closest('[data-copy]');
  if (btn){
    const pre = btn.closest('pre');
    const codeEl = pre && pre.querySelector('code');
    const code = codeEl ? codeEl.textContent : '';
    const markCopied = () => {
      btn.classList.add('copied');
      clearTimeout(btn._copyTimer);
      btn._copyTimer = setTimeout(() => btn.classList.remove('copied'), 1500);
    };
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function'){
      navigator.clipboard.writeText(code).then(markCopied).catch(() => {
        try {
          const ta = document.createElement('textarea');
          ta.value = code;
          ta.style.cssText = 'position:fixed;opacity:0;pointer-events:none';
          document.body.appendChild(ta);
          ta.select();
          document.execCommand('copy');
          ta.remove();
          markCopied();
        } catch (_) {}
      });
    } else {
      try {
        const ta = document.createElement('textarea');
        ta.value = code;
        ta.style.cssText = 'position:fixed;opacity:0;pointer-events:none';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        ta.remove();
        markCopied();
      } catch (_) {}
    }
    return;
  }
  const th = e.target.closest('.think');
  if (th){
    if (th._lazyThink != null){
      let bodyEl = th.querySelector('.tl-think-body');
      if (!bodyEl){
        bodyEl = document.createElement('div');
        bodyEl.className = 'tl-think-body';
        th.appendChild(bodyEl);
      }
      bodyEl.textContent = th._lazyThink;
      th._lazyThink = null;
      const lbl = th.querySelector('.lbl');
      if (lbl && th.dataset.thinkTitle){
        lbl.innerHTML = renderThinkLabelHtml(th.dataset.thinkTitle, th.dataset.thinkMeta || '');
      }
    }
    th.classList.toggle('collapsed');
    return;
  }
  // Lightbox: display math equations (.math-block-wrap / .katex-display)
  const mathWrap = e.target.closest('.math-block-wrap');
  if (mathWrap && !e.target.closest('button, a')){
    const selTxt = (window.getSelection && window.getSelection().toString()) || '';
    if (!selTxt.trim() && mathWrap.querySelector('.katex-display, .katex')){
      openLightbox({ kind: 'math', sourceEl: mathWrap, title: '公式全屏预览' });
      return;
    }
  }
  // Lightbox: ready answer images & uploaded figures (never intercept error retry!)
  const errStatus = e.target.closest('.ag-image-error');
  if (!errStatus){
    const imgWrapLink = e.target.closest('.ag-image-wrap a');
    const clickedImg = e.target.closest('.bub img, .msg-files img') || (imgWrapLink && imgWrapLink.querySelector('img'));
    if (clickedImg && !clickedImg.classList.contains('av') && !clickedImg.classList.contains('st-ico')){
      const isLocal = clickedImg.hasAttribute('data-ag-local-image');
      const ready = !isLocal || clickedImg.dataset.agImageState === 'ready';
      const src = clickedImg.currentSrc || clickedImg.getAttribute('src') || '';
      if (ready && src){
        e.preventDefault();
        openLightbox({ kind: 'image', src, alt: clickedImg.alt || '配图全屏预览', title: clickedImg.alt || '配图全屏预览' });
        return;
      }
    }
    // Lightbox: inline diagram SVG (chemical/physics/mermaid) inside assistant bubble
    const clickedSvg = e.target.closest('.bub svg');
    if (clickedSvg && !clickedSvg.classList.contains('st-ico') && !clickedSvg.closest('.katex, button, a, .code-bar, .tl-diff-card')){
      const rect = clickedSvg.getBoundingClientRect();
      if (rect.width >= 36 || rect.height >= 36 || clickedSvg.hasAttribute('viewBox')){
        e.preventDefault();
        openLightbox({ kind: 'svg', sourceEl: clickedSvg, title: clickedSvg.getAttribute('aria-label') || '矢量图全屏预览' });
        return;
      }
    }
  }
});

export { md };

/* ==========================================================================
   Phase 5b: Print-Grade Code Blocks & Unified Fullscreen Lightbox
   ========================================================================== */

export const CODE_COLLAPSE_THRESHOLD = 28;

export function enhanceCodeBlock(pre) {
  if (!pre || !pre.classList || !pre.classList.contains('code-pre')) return false;
  const codeEl = pre.querySelector('code');
  if (!codeEl) return false;
  const raw = codeEl.textContent || '';
  const lines = raw.length ? raw.split('\n') : [''];
  const lineCount = lines.length;

  if (pre.dataset.codeEnhanced === '1' && pre._codeLineCount === lineCount && pre._codeLen === raw.length) {
    return false;
  }

  pre.classList.add('pg-code');
  pre.dataset.lines = String(lineCount);

  // 1. Header bar: language label + line count + silent green-check copy button
  let bar = pre.querySelector(':scope > .code-bar');
  if (!bar) {
    bar = document.createElement('div');
    bar.className = 'code-bar';
    pre.insertBefore(bar, pre.firstChild);
  }
  let langEl = bar.querySelector('.code-lang');
  if (!langEl) {
    langEl = document.createElement('span');
    langEl.className = 'code-lang';
    langEl.textContent = 'text';
    bar.insertBefore(langEl, bar.firstChild);
  }
  let linesBadge = bar.querySelector('.code-lines-badge');
  if (!linesBadge) {
    linesBadge = document.createElement('span');
    linesBadge.className = 'code-lines-badge';
    langEl.insertAdjacentElement('afterend', linesBadge);
  }
  linesBadge.textContent = lineCount + ' 行';

  const copyBtn = bar.querySelector('[data-copy]');
  if (copyBtn && !copyBtn.classList.contains('pg-copy')) {
    copyBtn.classList.add('pg-copy');
    copyBtn.setAttribute('aria-label', '复制代码');
    copyBtn.title = '复制代码';
    copyBtn.innerHTML =
      '<span class="copy-ic">' + iconSvg('copy', { size: 13 }) + '</span>' +
      '<span class="copy-ok" aria-hidden="true">' + iconSvg('check', { size: 13 }) + '</span>';
  }

  // 2. Two-column print-grade body: unselectable tabular-nums gutter + independent horizontal scroll code
  let body = pre.querySelector(':scope > .code-body');
  let gutter, scrollWrap;
  if (!body) {
    body = document.createElement('div');
    body.className = 'code-body';
    gutter = document.createElement('div');
    gutter.className = 'code-gutter';
    gutter.setAttribute('aria-hidden', 'true');
    scrollWrap = document.createElement('div');
    scrollWrap.className = 'code-scroll';
    codeEl.parentNode.insertBefore(body, codeEl);
    scrollWrap.appendChild(codeEl);
    body.appendChild(gutter);
    body.appendChild(scrollWrap);
  } else {
    gutter = body.querySelector(':scope > .code-gutter');
    scrollWrap = body.querySelector(':scope > .code-scroll');
  }
  if (gutter && pre._codeLineCount !== lineCount) {
    const frag = document.createDocumentFragment();
    for (let i = 1; i <= lineCount; i++) {
      const sp = document.createElement('span');
      sp.textContent = String(i);
      frag.appendChild(sp);
    }
    gutter.innerHTML = '';
    gutter.appendChild(frag);
  }

  // 3. Soft collapse for long code blocks (> 28 lines)
  let foldBar = pre.querySelector(':scope > .code-fold-bar');
  if (lineCount > CODE_COLLAPSE_THRESHOLD) {
    pre.classList.add('code-collapsible');
    const inLiveTail = Boolean(pre.closest('.md-tail'));
    if (pre.dataset.userToggled !== '1' && !inLiveTail) {
      pre.classList.add('code-collapsed');
    }
    const isCollapsed = pre.classList.contains('code-collapsed');
    if (!foldBar) {
      foldBar = document.createElement('div');
      foldBar.className = 'code-fold-bar';
      foldBar.innerHTML =
        '<button type="button" class="code-fold-btn" data-code-fold="1" aria-expanded="' + (isCollapsed ? 'false' : 'true') + '">' +
          iconSvg('chevronDown', { size: 13, cls: 'fold-ic' }) +
          '<span class="fold-lbl">' + (isCollapsed ? ('展开全部 ' + lineCount + ' 行') : '收起代码') + '</span>' +
        '</button>';
      pre.appendChild(foldBar);
    } else {
      const fb = foldBar.querySelector('[data-code-fold]');
      const lbl = foldBar.querySelector('.fold-lbl');
      if (fb) fb.setAttribute('aria-expanded', isCollapsed ? 'false' : 'true');
      if (lbl) lbl.textContent = isCollapsed ? ('展开全部 ' + lineCount + ' 行') : '收起代码';
    }
  } else {
    pre.classList.remove('code-collapsible', 'code-collapsed');
    if (foldBar) foldBar.remove();
  }

  pre.dataset.codeEnhanced = '1';
  pre._codeLineCount = lineCount;
  pre._codeLen = raw.length;
  return true;
}

export function enhanceRenderedContent(root) {
  const scope = root || log;
  if (!scope || !scope.querySelectorAll) return;
  scope.querySelectorAll('pre.code-pre').forEach(enhanceCodeBlock);
  scope.querySelectorAll('.bub .math-block-wrap').forEach(mw => {
    if (mw.dataset.lightbox === 'math') return;
    if (!mw.querySelector('.katex-display, .katex')) return;
    mw.dataset.lightbox = 'math';
    mw.setAttribute('tabindex', '0');
    mw.setAttribute('role', 'button');
    mw.setAttribute('aria-label', '点击全屏放大查看公式');
    mw.title = '点击全屏放大查看公式';
  });
  scope.querySelectorAll('.bub img:not(.av):not(.st-ico)').forEach(img => {
    if (img.hasAttribute('data-ag-local-image') && img.dataset.agImageState !== 'ready') return;
    if (!img.dataset.lightbox) img.dataset.lightbox = 'image';
  });
}

let _lbScale = 1;
let _lbPrevFocus = null;
let _lbKind = '';

function ensureLightbox() {
  let el = document.getElementById('agLightbox');
  if (el) return el;
  el = document.createElement('div');
  el.id = 'agLightbox';
  el.className = 'ag-lb';
  el.setAttribute('role', 'dialog');
  el.setAttribute('aria-modal', 'true');
  el.setAttribute('aria-label', '全屏预览');
  el.setAttribute('aria-hidden', 'true');
  el.innerHTML =
    '<div class="ag-lb-backdrop" data-lb-close="1"></div>' +
    '<div class="ag-lb-shell">' +
      '<div class="ag-lb-bar">' +
        '<span class="ag-lb-title" id="agLbTitle">全屏预览</span>' +
        '<div class="ag-lb-tools">' +
          '<button type="button" class="ag-lb-btn" id="agLbZoomOut" aria-label="缩小" title="缩小 (-)">' + iconSvg('zoomOut', { size: 15 }) + '</button>' +
          '<span class="ag-lb-pct" id="agLbPct">100%</span>' +
          '<button type="button" class="ag-lb-btn" id="agLbZoomIn" aria-label="放大" title="放大 (+)">' + iconSvg('zoomIn', { size: 15 }) + '</button>' +
          '<button type="button" class="ag-lb-btn" id="agLbReset" aria-label="重置缩放" title="重置缩放 (0)">' + iconSvg('rotateCcw', { size: 14 }) + '</button>' +
          '<a class="ag-lb-btn" id="agLbExt" target="_blank" rel="noopener noreferrer" aria-label="新标签页打开" title="新标签页打开" style="display:none">' + iconSvg('externalLink', { size: 14 }) + '</a>' +
          '<button type="button" class="ag-lb-btn close" id="agLbClose" aria-label="关闭全屏预览" title="关闭 (Esc)">' + iconSvg('x', { size: 16 }) + '</button>' +
        '</div>' +
      '</div>' +
      '<div class="ag-lb-stage" id="agLbStage"></div>' +
    '</div>';
  document.body.appendChild(el);

  const applyScale = (next) => {
    _lbScale = Math.max(0.5, Math.min(3.0, Math.round(next * 100) / 100));
    const pct = document.getElementById('agLbPct');
    if (pct) pct.textContent = Math.round(_lbScale * 100) + '%';
    const content = el.querySelector('.ag-lb-content');
    if (content) {
      if (_lbKind === 'math') {
        content.style.fontSize = (_lbScale * 1.15).toFixed(3) + 'rem';
      } else {
        content.style.transform = 'scale(' + _lbScale + ')';
      }
    }
  };
  el._applyScale = applyScale;

  el.addEventListener('click', (e) => {
    if (e.target.closest('[data-lb-close]') || e.target === document.getElementById('agLbStage')) {
      closeLightbox();
    }
  });
  document.getElementById('agLbClose').onclick = () => closeLightbox();
  document.getElementById('agLbZoomIn').onclick = () => applyScale(_lbScale + 0.25);
  document.getElementById('agLbZoomOut').onclick = () => applyScale(_lbScale - 0.25);
  document.getElementById('agLbReset').onclick = () => applyScale(_lbKind === 'math' ? 1.35 : 1);
  return el;
}

export function openLightbox(opts) {
  const o = opts || {};
  const el = ensureLightbox();
  const stage = document.getElementById('agLbStage');
  const titleEl = document.getElementById('agLbTitle');
  const extLink = document.getElementById('agLbExt');
  if (!stage) return false;

  _lbPrevFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  _lbKind = o.kind || 'image';
  stage.innerHTML = '';
  if (titleEl) titleEl.textContent = o.title || (_lbKind === 'math' ? '公式全屏预览' : '配图全屏预览');
  if (extLink) extLink.style.display = 'none';

  if (_lbKind === 'math' && o.sourceEl) {
    const mathSrc = o.sourceEl.querySelector('.katex-display') || o.sourceEl.querySelector('.katex') || o.sourceEl;
    const wrap = document.createElement('div');
    wrap.className = 'ag-lb-content ag-lb-math';
    wrap.appendChild(mathSrc.cloneNode(true));
    stage.appendChild(wrap);
    el._applyScale(1.35);
  } else if (_lbKind === 'svg' && o.sourceEl) {
    const wrap = document.createElement('div');
    wrap.className = 'ag-lb-content ag-lb-svg';
    const cloned = o.sourceEl.cloneNode(true);
    cloned.removeAttribute('style');
    wrap.appendChild(cloned);
    stage.appendChild(wrap);
    el._applyScale(1);
  } else if (o.src) {
    const wrap = document.createElement('div');
    wrap.className = 'ag-lb-content ag-lb-img-wrap';
    const img = document.createElement('img');
    img.className = 'ag-lb-img';
    img.src = o.src;
    img.alt = o.alt || '';
    wrap.appendChild(img);
    stage.appendChild(wrap);
    if (extLink) {
      extLink.href = o.src;
      extLink.style.display = 'inline-flex';
    }
    el._applyScale(1);
  } else {
    return false;
  }

  el.setAttribute('aria-hidden', 'false');
  el.classList.add('on');
  document.documentElement.classList.add('ag-lb-open');
  const closeBtn = document.getElementById('agLbClose');
  if (closeBtn) {
    try { closeBtn.focus({ preventScroll: true }); } catch (_) { closeBtn.focus(); }
  }
  return true;
}

export function closeLightbox() {
  const el = document.getElementById('agLightbox');
  if (!el || !el.classList.contains('on')) return false;
  el.classList.remove('on');
  el.setAttribute('aria-hidden', 'true');
  document.documentElement.classList.remove('ag-lb-open');
  const prev = _lbPrevFocus;
  _lbPrevFocus = null;
  if (prev && prev.isConnected) {
    try { prev.focus({ preventScroll: true }); } catch (_) {}
  }
  return true;
}

const checkpointStatusCache = new Map();
export function invalidateCheckpointStatus(id) { checkpointStatusCache.delete(id); }
export function getCheckpointStatus(id){
  const hit = checkpointStatusCache.get(id);
  if (hit && (hit.pending || Date.now() - hit.at < 12000)) return hit.promise;
  const entry = {pending:true, at:Date.now(), promise:null};
  entry.promise = fetch('/api/checkpoint/status?id=' + encodeURIComponent(id), {headers:hdrs()})
    .then(r => { if (!r.ok) throw new Error('checkpoint status unavailable'); return r.json(); })
    .then(data => {
      entry.pending=false; entry.at=Date.now();
      return data;
    }).catch(error => {
      if (checkpointStatusCache.get(id) === entry) checkpointStatusCache.delete(id);
      throw error;
    });
  checkpointStatusCache.set(id, entry);
  if (checkpointStatusCache.size > 128) checkpointStatusCache.delete(checkpointStatusCache.keys().next().value);
  return entry.promise;
}

export function renderCheckpointCard(ckpt){
  if (!ckpt || !Array.isArray(ckpt.files) || !ckpt.files.length) return null;
  const totAdd = ckpt.files.reduce((s, f) => s + (f.added || 0), 0);
  const totDel = ckpt.files.reduce((s, f) => s + (f.deleted || 0), 0);
  const card = document.createElement('div');
  card.style.cssText = 'margin-top:8px;background:var(--bg3);border:1px solid var(--line2);' +
    'border-radius:10px;padding:8px 10px;font-size:12px;display:flex;flex-direction:column;gap:7px';
  const head = document.createElement('div');
  head.style.cssText = 'display:flex;align-items:center;gap:8px;flex-wrap:wrap';
  head.innerHTML =
    '<span style="font-weight:600">📝 改动 ' + ckpt.files.length + ' 个文件</span>' +
    '<span style="color:var(--ok);font-family:ui-monospace,monospace">+' + totAdd + '</span>' +
    '<span style="color:var(--err);font-family:ui-monospace,monospace">-' + totDel + '</span>' +
    '<span style="flex:1"></span>' +
    '<button class="btn ghost sm ck-toggle" style="width:auto;padding:2px 8px">查看 Diff</button>' +
    '<button class="btn ghost sm ck-undo" style="width:auto;padding:2px 8px;color:var(--warn);border-color:var(--warn)">↩ 仅回滚文件</button>' +
    '<button class="btn ghost sm ck-rewind" style="width:auto;padding:2px 8px;color:var(--acc);border-color:var(--acc)" title="还原文件并将对话倒带到此轮之前（官方 ACP 自动无感重绑）">⏪ 回滚+倒带</button>';
  const body = document.createElement('div');
  body.style.cssText = 'display:none;flex-direction:column;gap:8px;max-height:360px;overflow:auto';
  const hunkBtns = [];
  ckpt.files.forEach(f => {
    const sec = document.createElement('div');
    sec.style.cssText = 'border:1px solid var(--line);border-radius:7px;overflow:hidden;background:var(--bg)';
    const title = document.createElement('div');
    title.style.cssText = 'padding:4px 8px;font-size:11.5px;background:var(--bg2);display:flex;gap:8px;font-family:ui-monospace,monospace';
    title.innerHTML = '<span>' + esc(f.rel || f.path) + '</span>' +
      '<span style="color:var(--ok)">+' + (f.added||0) + '</span>' +
      '<span style="color:var(--err)">-' + (f.deleted||0) + '</span>';
    const pre = document.createElement('pre');
    pre.style.cssText = 'margin:0;padding:6px 8px;font-size:11px;line-height:1.45;overflow-x:auto;font-family:ui-monospace,monospace';
    const rawDiff = f.diff || '';
    const rawLines = rawDiff.split('\n');
    const hunkStarts = [];
    rawLines.forEach((ln, idx) => { if (ln.startsWith('@@ ')) hunkStarts.push(idx); });
    if (hunkStarts.length > 0 && ckpt.id){
      sec.appendChild(title);
      hunkStarts.forEach((sIdx, hNum) => {
        const eIdx = (hNum + 1 < hunkStarts.length) ? hunkStarts[hNum + 1] : rawLines.length;
        const hLines = rawLines.slice(sIdx, eIdx);
        const hPatch = hLines.join('\n');
        const hb = document.createElement('div');
        hb.className = 'st-hunk-block';
        const hbar = document.createElement('div');
        hbar.className = 'st-hunk-bar';
        const hHdr = document.createElement('span');
        hHdr.textContent = hLines[0] || '@@ hunk @@';
        const hBtn = document.createElement('button');
        hBtn.type = 'button';
        hBtn.className = 'st-hunk-undo';
        hBtn.textContent = '↩ 撤回此块';
        hBtn.dataset.file = f.rel || f.path || '';
        hBtn.dataset.patch = hPatch;
        hunkBtns.push(hBtn);
        hBtn.onclick = async () => {
          if (!confirm('仅撤回 ' + (f.rel || f.path) + ' 中的这一处改动块？')) return;
          hBtn.disabled = true; hBtn.textContent = '撤回中…';
          try{
            const r = await fetch('/api/checkpoint/revert_hunk', {
              method:'POST', headers:hdrs(),
              body: JSON.stringify({id: ckpt.id, file: f.rel || f.path, patch: hPatch})
            });
            const c = await r.json();
            if (c.error) throw new Error(c.error);
            invalidateCheckpointStatus(ckpt.id);
            hBtn.textContent = '✓ 已撤回';
            if (c.hunkId) hBtn.dataset.hid = c.hunkId;
            toast('已精准撤回该代码块');
          }catch(e){
            hBtn.disabled = false; hBtn.textContent = '↩ 撤回此块';
            toast('单块撤回失败：' + (e.message || e));
          }
        };
        hbar.appendChild(hHdr); hbar.appendChild(hBtn);
        const hPre = document.createElement('pre');
        hPre.style.cssText = pre.style.cssText;
        hPre.innerHTML = hLines.slice(1).map(ln => {
          if (ln.startsWith('+') && !ln.startsWith('+++'))
            return '<span style="display:block;background:rgba(52,211,153,.14);color:var(--ok)">' + esc(ln) + '</span>';
          if (ln.startsWith('-') && !ln.startsWith('---'))
            return '<span style="display:block;background:rgba(248,113,113,.14);color:var(--err)">' + esc(ln) + '</span>';
          return '<span style="display:block;color:var(--dim)">' + esc(ln) + '</span>';
        }).join('');
        hb.appendChild(hbar); hb.appendChild(hPre);
        sec.appendChild(hb);
      });
    } else {
      const lines = rawLines.map(ln => {
        if (ln.startsWith('+') && !ln.startsWith('+++'))
          return '<span style="display:block;background:rgba(61,220,151,.14);color:var(--ok)">' + esc(ln) + '</span>';
        if (ln.startsWith('-') && !ln.startsWith('---'))
          return '<span style="display:block;background:rgba(255,95,109,.14);color:var(--err)">' + esc(ln) + '</span>';
        if (ln.startsWith('@@'))
          return '<span style="display:block;color:var(--acc)">' + esc(ln) + '</span>';
        return '<span style="display:block;color:var(--dim)">' + esc(ln) + '</span>';
      }).join('');
      pre.innerHTML = lines || '<span style="color:var(--dim2)">(无文本行差异)</span>';
      sec.appendChild(title); sec.appendChild(pre);
    }
    body.appendChild(sec);
  });
  const tog = head.querySelector('.ck-toggle');
  tog.onclick = () => {
    const open = body.style.display === 'none';
    body.style.display = open ? 'flex' : 'none';
    tog.textContent = open ? '收起 Diff' : '查看 Diff';
    if (open && ckpt.id && hunkBtns.length && window.crypto && window.crypto.subtle){
      getCheckpointStatus(ckpt.id).then(async st => {
        const rev = new Set((st && st.revertedHunks) || []);
        const enc = new TextEncoder();
        for (const btn of hunkBtns){
          const buf = await crypto.subtle.digest('SHA-1', enc.encode(btn.dataset.file + '\n' + btn.dataset.patch));
          const hex = Array.from(new Uint8Array(buf)).map(b => b.toString(16).padStart(2, '0')).join('').slice(0,12);
          if (rev.has(hex)){ btn.disabled=true; btn.textContent='✓ 已撤回'; }
        }
      }).catch(() => {}); // 状态查询失败不影响聊天，下一次展开可重试。
    }
  };
  const runRollbackReq = async (rewindFlag, forceFlag) => {
    const r = await fetch('/api/checkpoint/rollback', {method:'POST', headers:hdrs(),
      body: JSON.stringify({id: ckpt.id, session: store.session, rewind: Boolean(rewindFlag), force: Boolean(forceFlag), model: rewindFlag ? (sel.value || '') : ''})});
    const c = await r.json();
    if (r.status === 409 && c && Array.isArray(c.conflicts) && c.conflicts.length && !forceFlag){
      const okForce = confirm('⚠️ 以下文件在本轮快照之后又被修改过，默认已阻止覆盖以保护最新成果：\n\n• ' +
        c.conflicts.join('\n• ') + '\n\n是否仍要强制回滚覆盖这些后续改动？（强制前会自动备份当前版本）');
      if (!okForce) throw new Error('已取消回滚，保留后续最新修改');
      return runRollbackReq(rewindFlag, true);
    }
    if (c.error) throw new Error(c.error);
    invalidateCheckpointStatus(ckpt.id);
    return c;
  };
  const undo = head.querySelector('.ck-undo');
  undo.onclick = async () => {
    if (!confirm('确认把这 ' + ckpt.files.length + ' 个文件回滚到本轮修改前的状态？（保留对话记录）')) return;
    undo.disabled = true; undo.textContent = '回滚中…';
    try{
      const c = await runRollbackReq(false, false);
      undo.textContent = '✓ 已回滚';
      undo.style.color = 'var(--ok)'; undo.style.borderColor = 'var(--ok)';
      const msg = (c.restored || []).join('、') || '无变更';
      toast('✅ 已安全回滚：' + msg + (c.conflicts && c.conflicts.length ? ('（已保护跳过冲突：' + c.conflicts.join('、') + '）') : ''));
    }catch(e){
      undo.disabled = false; undo.textContent = '↩ 仅回滚文件';
      toast('回滚未执行：' + e.message);
    }
  };
  const rew = head.querySelector('.ck-rewind');
  if (rew){
    rew.onclick = async () => {
      if (!confirm('回滚这 ' + ckpt.files.length + ' 个文件，同时将对话倒带到此轮之前并自动重绑官方会话？')) return;
      rew.disabled = true; undo.disabled = true; rew.textContent = '回滚倒带中…';
      try{
        const c = await runRollbackReq(true, false);
        if (c.rewound){
          const msgEl = card.closest('.msg');
          if (msgEl){
            let cutEl = msgEl;
            if (msgEl.previousElementSibling && msgEl.previousElementSibling.classList.contains('u')){
              cutEl = msgEl.previousElementSibling;
            }
            while (cutEl){
              const nxt = cutEl.nextSibling;
              cutEl.remove();
              cutEl = nxt;
            }
          }
          if (c.rewoundPrompt && !inp.value.trim()){
            inp.value = c.rewoundPrompt;
            autoGrow();
            saveDraft(inp.value);
          }
          toast('✅ 已回滚文件并倒带对话' + (c.acpRebound ? '（官方会话已无感重绑）' : ''));
        } else {
          rew.textContent = '✓ 已回滚';
          toast('✅ 文件已回滚：' + (c.restored || []).join('、'));
        }
      }catch(e){
        rew.disabled = false; undo.disabled = false; rew.textContent = '⏪ 回滚+倒带';
        toast('回滚倒带未执行：' + e.message);
      }
    };
  }
  card.appendChild(head); card.appendChild(body);
  return card;
}


export function isDuplicateAssistantMsg(txt){
  const sig = normTextSig(txt);
  if (!sig) return true;
  const bubbles = log.querySelectorAll('.msg.a .bub');
  const start = Math.max(0, bubbles.length - 6);
  for (let i = start; i < bubbles.length; i++){
    const prev = bubbles[i].dataset.rawSig || normTextSig(bubbles[i].textContent || '');
    if (prev && prev === sig) return true;
  }
  return false;
}

export function makeVerifyBanner(url){
  const box = document.createElement('div');
  box.style.cssText = 'margin-top:9px;background:rgba(255,209,102,.1);border:1px solid var(--warn);' +
    'border-radius:10px;padding:10px 12px;font-size:12.5px;display:flex;flex-direction:column;gap:8px';
  const safeUrl = /^https?:\/\//i.test(String(url || '').trim()) ? String(url).trim() : '#';
  box.innerHTML =
    '<div style="color:var(--warn);font-weight:600">🔐 Google 要求先验证当前账号才能继续聊天</div>' +
    '<div style="font-size:11.5px;color:var(--dim2);line-height:1.55">' +
    '这是 Google 官方风控验证（新切入的账号常见）。请点下方按钮去 Google 完成一次账号验证，完成后点「验证好了，重启 ACP」即可正常对话。</div>' +
    '<div style="display:flex;gap:6px;flex-wrap:wrap">' +
    '<a href="' + esc(safeUrl) + '" target="_blank" rel="noopener noreferrer" class="btn sm" ' +
    'style="width:auto;text-decoration:none;background:var(--warn);border-color:var(--warn);color:#241700;font-weight:700">' +
    '🔐 前往 Google 验证账号 →</a>' +
    '<button class="btn ghost sm vfy-restart" style="width:auto">🔄 验证好了，重启 ACP</button>' +
    '</div>';
  const rb = box.querySelector('.vfy-restart');
  if (rb){
    rb.onclick = async () => {
      rb.disabled = true;
      toast('正在重启 ACP 并刷新账号状态…');
      try{
        const r = await fetch('/api/runtime', {method:'POST', headers:hdrs(),
          body: JSON.stringify({runtime: store.RT, restart: true})});
        const c = await r.json();
        if (c.ok && c.ready){
          const br = await fetch('/api/bootstrap', {headers:hdrs()});
          const bc = await br.json();
          store.TIER = bc.tier || store.TIER;
          store.ACCT_INFO = bc.account || store.ACCT_INFO;
          fillModels(bc.models);
          renderAcctCard();
          try{ loadQuota(true); }catch(e){}
          toast('✅ ACP 已重启，请重新发消息试试');
        } else {
          toast('ACP 重启失败，请稍后重试');
        }
      }catch(e){ toast('重启失败：' + e.message); }
      finally{ rb.disabled = false; }
    };
  }
  return box;
}

export function _fmtCharCount(n){
  n = Number(n) || 0;
  if (n >= 1000) return '约 ' + (n / 1000).toFixed(1) + 'k 字';
  return n + ' 字';
}

export function appendMsgFiles(w, b, filesList, isRecent){
  if (!Array.isArray(filesList) || !filesList.length) return;
  w._files = filesList.map(f => ({
    name: (f && f.name) || 'image.png',
    url: (f && f.url) || '',
    path: (f && f.path) || '',
    mime: (f && f.mime) || ''
  }));
  const row = document.createElement('div');
  row.style.cssText = 'display:flex;flex-wrap:wrap;gap:6px;margin-top:6px';
  for (const f of w._files){
    if ((f.mime || '').startsWith('image/') && f.url){
      const im = document.createElement('img');
      const fUrl = f.url.startsWith('/uploads/') ? ((window.__AGY_BASE__ || '') + f.url) : f.url;
      im.loading = isRecent ? 'eager' : 'lazy';
      im.decoding = 'async';
      im.src = fUrl + (fUrl.includes('?') ? '&' : '?') + 't=' + encodeURIComponent(getToken());
      im.alt = f.name || 'image';
      im.style.cssText = 'max-width:180px;max-height:140px;border-radius:8px;border:1px solid var(--line)';
      row.appendChild(im);
    }
  }
  if (row.children.length) b.appendChild(row);
}

export function appendUsageRecord(w, record){
  if (!w || !record || typeof record !== 'object') return;
  const old = w.querySelector('.usage-record');
  if (old) old.remove();
  const fmtCount = value => Number.isSafeInteger(value) && value >= 0
    ? value.toLocaleString() : '未上报';
  const bits = ['本轮用量', record.route === 'official' ? '官方ACP' : '中转站'];
  if (record.model) bits.push('模型标识 ' + String(record.model));
  bits.push('输入 ' + fmtCount(record.inputTokens));
  bits.push('输出 ' + fmtCount(record.outputTokens));
  if (Number.isSafeInteger(record.totalTokens) && record.totalTokens >= 0)
    bits.push('合计 ' + record.totalTokens.toLocaleString() + ' tokens');
  // Recompute legacy v1 records from stored whole-turn duration. Never show
  // their invalid chunk-gap TPS or label that interval as generation time.
  const elapsed = typeof record.elapsedSec === 'number' && Number.isFinite(record.elapsedSec) && record.elapsedSec > 0
    ? record.elapsedSec : null;
  const output = Number.isSafeInteger(record.outputTokens) && record.outputTokens > 0 ? record.outputTokens : null;
  const rate = output !== null && elapsed !== null ? output / elapsed : null;
  bits.push(rate === null ? '整轮平均TPS 未知' : '整轮平均TPS ≈ ' + rate.toFixed(1) + ' tok/s');
  if (typeof record.firstContentSec === 'number' && Number.isFinite(record.firstContentSec) &&
      record.firstContentSec >= 0 && elapsed !== null && record.firstContentSec <= elapsed)
    bits.push('首内容 ' + record.firstContentSec.toFixed(2) + 's');
  if (elapsed !== null) bits.push('整轮耗时 ' + elapsed.toFixed(1) + 's');
  if (record.schemaVersion !== 2) bits.push('旧记录口径已纠正');
  const row = document.createElement('div');
  row.className = 'meta usage-record';
  row.textContent = bits.join(' · ');
  row.title = '整轮平均TPS = 上游报告输出token ÷ 整轮耗时；包含等待、工具与续算，不是单请求解码速度。' +
    '模型标识是请求别名或ACP会话信息，不认证底层模型；输出token是否含推理由上游决定。' +
    (record.schemaVersion === 2 && record.speedBasis ? record.speedBasis : '');
  w.appendChild(row);
}

export function buildHistoryMsgNode(m, isRecent){
  const role = m.role === 'user' ? 'user' : 'assistant';
  const {w, b} = createMsgNode(role, role === 'user' ? (m.text || '') : '', m.model || '');
  if (role === 'user'){
    appendMsgFiles(w, b, m.files, isRecent);
  } else {
    if (m.think && CFG.showThinking){
      const parts = [];
      if (m.thinkSec && Number(m.thinkSec) > 0) parts.push(_fmtThinkSec(m.thinkSec));
      parts.push(_fmtCharCount(m.think.length));
      const infoTxt = parts.join(' · ');
      const tb = createThinkCapsule({
        title: '思考过程',
        meta: infoTxt,
        chars: m.think.length,
        lazyText: m.think,
      });
      w.insertBefore(tb, b);
    }
    if (Array.isArray(m.tools) && m.tools.length && CFG.showTools){
      const toolsBox = document.createElement('div');
      toolsBox.className = 'tools';
      for (const t of m.tools){
        const { item } = createToolTimelineEntry(t);
        toolsBox.appendChild(item);
      }
      w.insertBefore(toolsBox, b);
    }
    if (m.text && m.text.trim()){
      b.dataset.rawSig = normTextSig(m.text);
      b.innerHTML = md(m.text);
      enhanceRenderedContent(b);
    } else {
      b.style.color = 'var(--dim2)';
      b.style.fontSize = '12.5px';
      b.textContent = '（该轮仅执行了工具调用或被中断，无正文输出）';
    }
    if ((m.thinkSec && Number(m.thinkSec) > 0) || (m.elapsedSec && Number(m.elapsedSec) > 0)){
      const metaEl = document.createElement('div');
      metaEl.className = 'meta';
      const mp = [];
      if (m.thinkSec && Number(m.thinkSec) > 0) mp.push('思考 ' + Number(m.thinkSec).toFixed(1) + 's');
      if (m.elapsedSec && Number(m.elapsedSec) > 0) mp.push('总耗时 ' + Number(m.elapsedSec).toFixed(1) + 's');
      metaEl.innerHTML = '<span>' + esc(mp.join(' · ')) + '</span>';
      w.appendChild(metaEl);
    }
    if (m.usageRecord) appendUsageRecord(w, m.usageRecord);
    if (m.checkpoint){
      const ckEl = renderCheckpointCard(m.checkpoint);
      if (ckEl) w.appendChild(ckEl);
    }
  }
  return w;
}


export function appendModelSwitchNote(label){
  if (!log || log.querySelector('.tip')) return;
  const note = document.createElement('div');
  note.style.cssText = 'align-self:center;font-size:11.5px;color:var(--dim2);' +
    'background:var(--bg3);border:1px solid var(--line);border-radius:14px;' +
    'padding:3px 11px;margin:2px 0';
  note.textContent = '⇄ 已切换模型：' + label + '（保留当前对话，直接继续聊）';
  log.appendChild(note);
  log.scrollTop = log.scrollHeight;
}


export function createMsgNode(role, text, modelOverride){
  const w = document.createElement('div');
  w.className = 'msg ' + (role === 'user' ? 'u' : 'a');
  const who = document.createElement('div');
  who.className = 'who';
  const avSize = Math.max(20, Math.min(64, Math.round(Number(CFG.avatarSize ?? 28) || 28)));
  if (role === 'user'){
    who.innerHTML = avatarHtml(true, avSize) + '<span>' + esc((CFG.userName || '你').trim() || '你') + '</span>';
  } else {
    const modelLabel = modelOverride || (store.useRelay ? (store.useRelay.model||'中转') : (sel.value||'agy'));
    const aiIdn = resolveAiIdentity(modelLabel);
    who.innerHTML = avatarHtml(false, avSize, { model: modelLabel }) + '<span>' + esc(aiIdn.name) + '</span>';
    const bd = document.createElement('span');
    bd.className = 'badge';
    bd.textContent = modelLabel;
    who.appendChild(bd);
  }
  const b = document.createElement('div');
  b.className = 'bub';
  if (role === 'user') b.textContent = text || '';
  w.appendChild(who); w.appendChild(b);

  // 消息操作条
  const act = document.createElement('div');
  act.className = 'msgact';
  act.style.cssText = 'display:flex;gap:10px;margin-top:4px;font-size:11px;color:var(--dim2)';
  const mk = (label, fn, title) => {
    const s2 = document.createElement('span');
    s2.textContent = label;
    s2.style.cssText = 'cursor:pointer;opacity:.65';
    s2.title = title || '';
    s2.onmouseenter = () => s2.style.opacity = '1';
    s2.onmouseleave = () => s2.style.opacity = '.65';
    s2.onclick = fn;
    return s2;
  };
  act.appendChild(mk('复制', () => {
    const t = b.innerText || '';
    navigator.clipboard.writeText(t).then(()=>toast('已复制'));
  }));
  act.appendChild(mk('引用', () => {
    let picked = '';
    try{
      const s = window.getSelection();
      if (s && !s.isCollapsed && b.contains(s.anchorNode)) picked = s.toString().trim();
    }catch(_){}
    const full = (b.innerText || '').trim();
    const msgFiles = Array.isArray(w._files) ? w._files : [];
    let addedFiles = 0;
    if (!picked && msgFiles.length){
      for (const mf of msgFiles){
        if (!mf || (!mf.path && !mf.url)) continue;
        const dup = store.attached.some(a => (mf.url && a.url === mf.url) || (mf.path && a.path === mf.path));
        if (!dup){
          store.attached.push({
            path: mf.path || '',
            url: mf.url || '',
            name: mf.name || 'image.png',
            mime: mf.mime || 'image/png',
          });
          addedFiles++;
        }
      }
    }
    const quoteBody = picked || full.slice(0, 600);
    if (quoteBody) addCitation(quoteBody, w, role);
    else if (addedFiles){ renderChips(); inp.focus(); }
    if (addedFiles) toast('❝ 已连同 ' + addedFiles + ' 个原图/附件一起引用到输入框');
  }, '引用此消息（或已选中片段）到输入框'));
  if (role === 'user'){
    act.appendChild(mk('编辑', () => editMsg(w, b, text)));
  } else {
    act.appendChild(mk('重生成', () => regenerate()));
  }
  act.appendChild(mk('分支', () => branchAt(w), '从这里分出一个新会话'));
  w.appendChild(act);
  return {w, b};
}

export function addMsg(role, text, modelOverride){
  if (log.querySelector('.tip')) log.innerHTML = '';
  const {w, b} = createMsgNode(role, text, modelOverride);
  log.appendChild(w);
  log.scrollTop = log.scrollHeight;
  return {w, b};
}


export function syncToBot(){
  const gap = log.scrollHeight - log.scrollTop - log.clientHeight;
  toBot.classList.toggle('on', gap > 180);
}

let _renderingInit = false;
export function initRendering() {
  if (_renderingInit) return;
  _renderingInit = true;
  ensureLightbox();
  log.addEventListener('scroll', () => {
    syncToBot();
    if (store.session) saveSessionScroll(store.session);
  }, {passive: true});
  log.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    const mathWrap = e.target.closest && e.target.closest('.math-block-wrap[data-lightbox="math"]');
    if (mathWrap) {
      e.preventDefault();
      openLightbox({ kind: 'math', sourceEl: mathWrap, title: '公式全屏预览' });
    }
  });
  document.addEventListener('keydown', (e) => {
    const lb = document.getElementById('agLightbox');
    if (!lb || !lb.classList.contains('on')) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      closeLightbox();
    } else if (e.key === '+' || e.key === '=') {
      e.preventDefault();
      lb._applyScale && lb._applyScale(_lbScale + 0.25);
    } else if (e.key === '-') {
      e.preventDefault();
      lb._applyScale && lb._applyScale(_lbScale - 0.25);
    } else if (e.key === '0') {
      e.preventDefault();
      lb._applyScale && lb._applyScale(_lbKind === 'math' ? 1.35 : 1);
    }
  });
  let enhanceQueued = false;
  const scheduleEnhance = () => {
    if (enhanceQueued) return;
    enhanceQueued = true;
    requestAnimationFrame(() => {
      enhanceQueued = false;
      enhanceRenderedContent(log);
    });
  };
  if (typeof MutationObserver === 'function') {
    new MutationObserver((records) => {
      if (records.some(r => r.addedNodes && r.addedNodes.length)) scheduleEnhance();
    }).observe(log, { childList: true, subtree: true });
  }
  toBot.onclick = () => {
    _cancelPinScroll();
    log.scrollTo({top: log.scrollHeight, behavior: 'smooth'});
  };
}
