/**
 * Composer, Single Paste/Drop Upload (B1), Citations, Drafts, Slash/File Autocomplete
 * and Virtual Keyboard Viewport Adaptation (Phase 4b ESM).
 */
import { getToken, hdrs } from '../core/api-auth.js';
import { $, log, inp, chips, acPop, toast, esc, bus } from '../core/dom-events.js';
import { positionFloating } from '../core/floating.js';
import { CFG, store, _composeBucketKey, _getComposeBucket, syncSessionComposeBucket } from '../core/store.js';
import { send, sendSteer, isCurrentStreaming } from './streaming.js';

export const MODE_LABELS = { agent: '🛠️ Agent 工具', chat: '💬 纯对话', plan: '📋 Plan 规划' };

export function renderModeBar(){
  const switchBtn = $('modeSwitch');
  switchBtn.textContent = MODE_LABELS[store.CHAT_MODE] + (store.NEXT_COUNCIL ? ' · ⚖️ 下条议会' : '') + ' ▾';
  switchBtn.dataset.council = String(store.NEXT_COUNCIL);
  const hints = {agent:'可使用工具', chat:'无执行工具', plan:'先规划，不改文件'};
  $('modeHint').textContent = hints[store.CHAT_MODE] + (store.NEXT_COUNCIL ? ' · 议会仅限下一条' : ' · 切换需确认');
}
export function openModePicker(preferredMode){
  const dialog = $('modePicker');
  if (dialog.open) return;
  const draft = Object.hasOwn(MODE_LABELS, preferredMode) ? preferredMode : store.CHAT_MODE;
  dialog.querySelectorAll('input[name="next-chat-mode"]').forEach(input => { input.checked = input.value === draft; });
  $('modeCouncilDraft').checked = store.NEXT_COUNCIL;
  $('modePickerApply').disabled=true;
  setTimeout(()=>{ $('modePickerApply').disabled=false; },400);
  dialog.showModal();
  $('modePickerCancel').focus({preventScroll:true});
}

export async function prepareImageForUpload(file, opts){
  opts = opts || {};
  const maxSide = opts.maxSide || 2048;
  const quality = opts.quality || 0.86;
  const minBytes = opts.minBytes !== undefined ? opts.minBytes : 220000;
  const mime = (file && file.type) || '';
  if (!mime.startsWith('image/') || mime === 'image/gif' || mime === 'image/svg+xml'){
    return {blob: file, name: file.name || ('file_' + Date.now() + '.bin'), mime: mime || 'application/octet-stream'};
  }
  if (file.size <= minBytes && !opts.force){
    return {blob: file, name: file.name || ('img_' + Date.now() + '.png'), mime};
  }
  try{
    const bmp = (typeof createImageBitmap === 'function')
      ? await createImageBitmap(file)
      : await new Promise((res, rej) => {
          const url = URL.createObjectURL(file);
          const img = new Image();
          img.onload = () => { URL.revokeObjectURL(url); res(img); };
          img.onerror = (err) => { URL.revokeObjectURL(url); rej(err); };
          img.src = url;
        });
    const ow = bmp.width || bmp.naturalWidth || 0;
    const oh = bmp.height || bmp.naturalHeight || 0;
    if (!ow || !oh) return {blob: file, name: file.name || ('img_' + Date.now() + '.png'), mime};
    const scale = Math.min(1, maxSide / Math.max(ow, oh));
    const tw = Math.max(1, Math.round(ow * scale));
    const th = Math.max(1, Math.round(oh * scale));
    const canvas = document.createElement('canvas');
    canvas.width = tw; canvas.height = th;
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, tw, th);
    ctx.drawImage(bmp, 0, 0, tw, th);
    if (bmp.close) try{ bmp.close(); }catch(_){}
    const outBlob = await new Promise(res => canvas.toBlob(res, 'image/jpeg', quality));
    if (outBlob && (outBlob.size < file.size * 0.88 || scale < 1)){
      const base = (file.name || ('img_' + Date.now())).replace(/\.[^.]+$/, '');
      return {blob: outBlob, name: base + '.jpg', mime: 'image/jpeg'};
    }
  }catch(_){}
  return {blob: file, name: file.name || ('img_' + Date.now() + '.png'), mime};
}
export async function uploadRawBinary(blob, name, onProgress){
  const raw = name || ('upload_' + Date.now() + '.bin');
  const safeName = /^[\x20-\x7e]+$/.test(raw)
    ? raw.replace(/[\\/\r\n]/g, '_')
    : ('upload_' + Date.now() + '.' + ((raw.split('.').pop() || 'bin').replace(/[^a-zA-Z0-9]/g, '') || 'bin'));
  const MAX_TOTAL = 500 * 1024 * 1024;
  if (blob.size > MAX_TOTAL) throw new Error('文件超过 500MB 上限');
  const CHUNK_SIZE = 16 * 1024 * 1024;
  if (blob.size <= CHUNK_SIZE){
    const r = await fetch('/api/upload', {
      method: 'POST',
      headers: {
        'content-type': 'application/octet-stream',
        'x-local-token': getToken(),
        'x-filename': encodeURIComponent(safeName)
      },
      body: blob
    });
    const c = await r.json();
    if (!r.ok || c.error) throw new Error(c.error || ('HTTP ' + r.status));
    return c;
  }
  const totalChunks = Math.ceil(blob.size / CHUNK_SIZE);
  const uploadId = Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 10);
  let finalRes = null;
  for (let i = 0; i < totalChunks; i++){
    const offset = i * CHUNK_SIZE;
    const slice = blob.slice(offset, Math.min(blob.size, offset + CHUNK_SIZE));
    let lastErr = null;
    for (let attempt = 0; attempt < 3; attempt++){
      try{
        const r = await fetch('/api/upload', {
          method: 'POST',
          headers: {
            'content-type': 'application/octet-stream',
            'x-local-token': getToken(),
            'x-filename': encodeURIComponent(safeName),
            'x-upload-id': uploadId,
            'x-chunk-index': String(i),
            'x-chunk-total': String(totalChunks),
            'x-chunk-offset': String(offset)
          },
          body: slice
        });
        const c = await r.json();
        if (!r.ok || c.error) throw new Error(c.error || ('HTTP ' + r.status));
        finalRes = c;
        lastErr = null;
        break;
      }catch(e){
        lastErr = e;
        if (attempt < 2) await new Promise(res => setTimeout(res, 1000 * (attempt + 1)));
      }
    }
    if (lastErr) throw lastErr;
    if (typeof onProgress === 'function'){
      onProgress(Math.min(99, Math.round(((i + 1) / totalChunks) * 100)));
    }
  }
  return finalRes;
}
export async function uploadOne(f){
  const ownerKey = _composeBucketKey(store.session);
  syncSessionComposeBucket(ownerKey);
  const ownerArr = _getComposeBucket(ownerKey).attached;
  const isOwnerActive = () => (_composeBucketKey(store.session) === ownerKey);
  const rawName = f.name || ('paste_' + Date.now() + '.png');
  const placeholder = {path:'', url:'', name:'⏳ 上传中: ' + rawName, mime:f.type||'image/png', _uploading:true};
  ownerArr.push(placeholder);
  if (isOwnerActive()) renderChips();
  try{
    const prep = await prepareImageForUpload(f);
    const c = await uploadRawBinary(prep.blob, prep.name, pct => {
      placeholder.name = '⏳ 上传中 ' + pct + '%: ' + rawName;
      if (isOwnerActive()) renderChips();
    });
    const idx = ownerArr.indexOf(placeholder);
    const doneItem = {path:c.path, url:c.url, name:c.name, mime:prep.mime || f.type || 'image/png'};
    if (idx >= 0) ownerArr[idx] = doneItem;
    if (isOwnerActive()) renderChips();
  }catch(err){
    const idx = ownerArr.indexOf(placeholder);
    if (idx >= 0) ownerArr.splice(idx, 1);
    if (isOwnerActive()) renderChips();
    throw err;
  }
}

export function addCitation(quoteText, msgEl, role){
  syncSessionComposeBucket(store.session);
  const clean = String(quoteText || '').replace(/\r\n/g, '\n').trim();
  if (!clean) return;
  const clipped = clean.length > 1600 ? (clean.slice(0, 1600) + '…') : clean;
  if (store.citedQuotes.length >= 6){
    toast('单条消息最多附加 6 条引用');
    return;
  }
  store.citedQuotes.push({
    id: 'q' + Date.now().toString(36) + Math.random().toString(36).slice(2, 5),
    text: clipped,
    comment: '',
    role: role || 'assistant',
    msgEl: msgEl || null,
  });
  renderChips();
  inp.focus();
  toast('❝ 已引用到输入框（点引用标签可跳回原文或写批注）');
}
export function formatCitationsPrefix(quotes){
  if (!Array.isArray(quotes) || !quotes.length) return '';
  return quotes.map((q, idx) => {
    const who = q.role === 'user' ? '前文提问' : '上文助手回复';
    const hdr = quotes.length > 1 ? ('> **引用 ' + (idx + 1) + '（' + who + '）**：') : ('> **引用（' + who + '）**：');
    const body = q.text.split('\n').map(ln => '> ' + ln).join('\n');
    const note = (q.comment || '').trim() ? ('\n> *（批注：' + q.comment.trim() + '）*') : '';
    return hdr + '\n' + body + note;
  }).join('\n\n') + '\n\n';
}
export function renderChips(){
  chips.innerHTML = '';
  store.citedQuotes.forEach((q, i) => {
    const c = document.createElement('div');
    c.className = 'chip cite';
    const ico = document.createElement('span');
    ico.className = 'c-ico'; ico.textContent = '❝';
    const nm = document.createElement('span');
    nm.className = 'nm';
    const preview = q.text.replace(/\s+/g, ' ').slice(0, 42);
    nm.textContent = (q.comment ? ('[' + q.comment.slice(0, 18) + '] ') : '') + preview + (q.text.length > 42 ? '…' : '');
    nm.title = q.text + (q.comment ? ('\n\n批注：' + q.comment) : '') + '\n（点击跳回原文）';
    nm.onclick = () => {
      if (q.msgEl && document.body.contains(q.msgEl)){
        q.msgEl.scrollIntoView({behavior:'smooth', block:'center'});
        q.msgEl.classList.remove('cite-flash');
        void q.msgEl.offsetWidth;
        q.msgEl.classList.add('cite-flash');
        setTimeout(() => q.msgEl && q.msgEl.classList.remove('cite-flash'), 1200);
      }
    };
    const noteBtn = document.createElement('span');
    noteBtn.className = 'c-note';
    noteBtn.textContent = q.comment ? '✎改注' : '✎批注';
    noteBtn.title = '给这条引用加上你的批注说明';
    noteBtn.onclick = (ev) => {
      ev.stopPropagation();
      const nv = prompt('给这条引用添加批注（留空清除）：', q.comment || '');
      if (nv !== null){
        q.comment = nv.trim().slice(0, 300);
        renderChips();
      }
    };
    const x = document.createElement('span');
    x.className = 'x'; x.textContent = '×';
    x.onclick = () => { store.citedQuotes.splice(i, 1); renderChips(); };
    c.append(ico, nm, noteBtn, x);
    chips.appendChild(c);
  });
  store.attached.forEach((a,i) => {
    const c = document.createElement('div');
    c.className = 'chip';
    if ((a.mime||'').startsWith('image/')){
      const im = document.createElement('img');
      im.src = a.url + (a.url.includes('?') ? '&' : '?') + 't=' + encodeURIComponent(getToken());
      c.appendChild(im);
    }
    const nm = document.createElement('span');
    nm.className = 'nm'; nm.textContent = a.name;
    const x = document.createElement('span');
    x.className = 'x'; x.textContent = '×';
    x.onclick = () => { store.attached.splice(i,1); renderChips(); };
    c.appendChild(nm); c.appendChild(x); chips.appendChild(c);
  });
}


export function autoGrow(){
  if (!inp.value){
    inp.style.removeProperty('height');
    return;
  }
  inp.style.height = '0px';
  inp.style.height = (inp.scrollHeight + inp.offsetHeight - inp.clientHeight) + 'px';
}

export function draftKey(sid){ return 'agy_draft_' + (sid || store.session || 'default'); }
export function saveDraft(val, targetSid){
  try{
    const k = draftKey(targetSid);
    if (val && val.trim()) localStorage.setItem(k, val);
    else localStorage.removeItem(k);
  }catch(e){}
}
export function restoreDraft(sid){
  try{
    const v = localStorage.getItem(draftKey(sid)) || '';
    inp.value = v;
    autoGrow();
  }catch(e){}
  syncSessionComposeBucket(sid);
}

let acOpen = false, acItems = [], acIdx = 0, acTimer = null;
const BUILTIN_SLASH = [
  {k:'/plan', d:'先探索分析并给出方案，确认后再动手'},
  {k:'/boost', d:'深度思考 + 多视角分析 + 严格验证'},
  {k:'/grill-me', d:'交互式逐题访谈对齐设计细节'},
  {k:'/teamwork', d:'启动多智能体团队协同完成大项目'},
  {k:'/goal', d:'长程自主执行，直到目标完整验证通过'},
  {k:'/compact', d:'压缩精简当前对话上下文，释放窗口'},
  {k:'/browser', d:'派发浏览器子智能体进行网页交互与调试'},
  {k:'/schedule', d:'设置一次性定时提醒或周期任务'},
  {k:'/learn', d:'把本次经验固化为长期规则或技能'},
];

export function closeAc(){ acOpen = false; acItems = []; acPop.classList.remove('on'); }
export function renderAc(){
  if (!acItems.length){ closeAc(); return; }
  acOpen = true;
  acIdx = Math.max(0, Math.min(acIdx, acItems.length - 1));
  acPop.innerHTML = '';
  acItems.forEach((it, i) => {
    const d = document.createElement('div');
    d.className = 'acitem' + (i === acIdx ? ' on' : '');
    d.innerHTML = '<span class="k">' + esc(it.k) + '</span><span class="d">' + esc(it.d || '') + '</span>';
    d.onmousedown = e => { e.preventDefault(); pickAc(i); };
    acPop.appendChild(d);
  });
  acPop.classList.add('on');
  const anchor = $('stComposerDock') || inp;
  if (anchor) {
    positionFloating(anchor, acPop, {
      placement: 'top-start',
      offset: 8,
      maxWidth: Math.min(540, Math.max(240, anchor.getBoundingClientRect().width || 360)),
      maxHeight: 260,
    });
  }
}
export function pickAc(i){
  const it = acItems[i];
  if (!it) return;
  if (it.mode === 'slash'){
    inp.value = it.k + ' ';
  } else if (it.mode === 'at'){
    const pos = inp.selectionStart || inp.value.length;
    const before = inp.value.slice(0, pos);
    const after = inp.value.slice(pos);
    const nb = before.replace(/@[^\s@]*$/, '@' + it.k + ' ');
    inp.value = nb + after;
  }
  closeAc(); autoGrow(); saveDraft(inp.value); inp.focus();
}
export function handleAcKey(e){
  if (e.key === 'Escape'){ e.preventDefault(); closeAc(); return true; }
  if (e.key === 'ArrowDown'){ e.preventDefault(); acIdx = (acIdx + 1) % acItems.length; renderAc(); return true; }
  if (e.key === 'ArrowUp'){ e.preventDefault(); acIdx = (acIdx - 1 + acItems.length) % acItems.length; renderAc(); return true; }
  if (e.key === 'Enter' || e.key === 'Tab'){ e.preventDefault(); pickAc(acIdx); return true; }
  return false;
}
export function updateAc(){
  const pos = inp.selectionStart || inp.value.length;
  const before = inp.value.slice(0, pos);
  const sm = before.match(/^\/([^\s]*)$/);
  if (sm){
    const q = sm[1].toLowerCase();
    const map = new Map();
    BUILTIN_SLASH.forEach(x => map.set(x.k, x));
    store.CMDS.forEach(c => map.set('/' + c.name, {k:'/' + c.name, d:c.desc || ''}));
    store.WB_SKILLS.forEach(s => { if (!map.has('/' + s.name)) map.set('/' + s.name, {k:'/' + s.name, d:'['+s.source+'] '+(s.description||'')}); });
    acItems = [...map.values()]
      .filter(x => !q || (x.k + ' ' + x.d).toLowerCase().includes(q))
      .slice(0, 14)
      .map(x => ({...x, mode:'slash'}));
    acIdx = 0; renderAc(); return;
  }
  const am = before.match(/(?:^|\s)@([^\s@]*)$/);
  if (am){
    const q = am[1];
    clearTimeout(acTimer);
    acTimer = setTimeout(async () => {
      try{
        const r = await fetch('/api/files/suggest?q=' + encodeURIComponent(q), {headers: hdrs()});
        const c = await r.json();
        acItems = (c.files || []).map(p => ({
          k: p,
          d: p.split('/').slice(-2).join('/'),
          mode: 'at'
        }));
        acIdx = 0; renderAc();
      }catch(e){ closeAc(); }
    }, 140);
    return;
  }
  closeAc();
}

export function openCmds(){
  const box = $('cmdList');
  const render = (q) => {
    box.innerHTML = '';
    const list = q ? store.CMDS.filter(c => (c.name+' '+c.desc).toLowerCase()
      .includes(q.toLowerCase())) : store.CMDS;
    if (!list.length){
      box.innerHTML = '<div style="padding:14px;color:var(--dim2);font-size:13px">没有匹配</div>';
      return;
    }
    list.forEach(c => {
      const d = document.createElement('div');
      d.className = 'cmditem';
      d.innerHTML = '<span class="n">/'+esc(c.name)+'</span>' +
        '<span class="d">'+esc(c.desc)+'</span>';
      d.onclick = () => {
        inp.value = '/' + c.name + ' ';
        $('cmdPanel').classList.remove('on');
        inp.focus(); autoGrow();
      };
      box.appendChild(d);
    });
  };
  render('');
  $('cmdSearch').value = '';
  $('cmdSearch').oninput = e => render(e.target.value);
  $('cmdPanel').classList.add('on');
  setTimeout(()=>$('cmdSearch').focus(), 60);
}

function initComposerViewport() {
if (window.visualViewport){
  const vv = window.visualViewport;
  let vvFrame = 0;
  let appliedHeight = 0;
  const syncComposerViewport = () => {
    if (vvFrame) return;
    vvFrame = requestAnimationFrame(() => {
      vvFrame = 0;
      const h = Math.round(vv.height);
      const height = (document.activeElement === inp || appliedHeight) &&
        Math.abs(vv.scale - 1) < 0.01 && h > 0 &&
        document.documentElement.clientHeight - h >= 100 ? h : 0;
      if (height === appliedHeight) return;
      appliedHeight = height;
      if (height) document.body.style.setProperty('--composer-viewport-height', height + 'px');
      else document.body.style.removeProperty('--composer-viewport-height');
    });
  };
  vv.addEventListener('resize', syncComposerViewport);
  window.addEventListener('resize', syncComposerViewport);
  inp.addEventListener('focus', syncComposerViewport);
}
}

let _composerInit = false;
export function initComposer() {
  if (_composerInit) return;
  _composerInit = true;

  bus.on('compose:chips', renderChips);
  syncSessionComposeBucket('__new__');

$('modeSwitch').onclick = () => openModePicker();
for (const id of ['modePickerCancel','modePickerClose']){
  $(id).onclick = () => $('modePicker').close('cancel');
}
$('modePicker').addEventListener('click', e => {
  if (e.target !== $('modePicker')) return;
  const rect = $('modePicker').getBoundingClientRect();
  if (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom){
    $('modePicker').close('cancel');
  }
});
$('modePicker').addEventListener('keydown', e => e.stopPropagation());
$('modePickerApply').onclick = () => {
  if (!$('modePicker').open) return;
  const checked = $('modePicker').querySelector('input[name="next-chat-mode"]:checked');
  if (!checked || !Object.hasOwn(MODE_LABELS, checked.value)) return;
  store.CHAT_MODE = checked.value;
  store.NEXT_COUNCIL = $('modeCouncilDraft').checked;
  try{ localStorage.setItem('agy_chat_mode', store.CHAT_MODE); }catch(e){}
  renderModeBar();
  $('modePicker').close('apply');
  toast('对话设置已确认，不影响正在运行的任务');
};
renderModeBar();
  initComposerViewport();
$('attachBtn').onclick = () => $('fileInput').click();
$('fileInput').onchange = async (e) => {
  const files = [...e.target.files];
  e.target.value = '';
  if (!files.length) return;
  await Promise.all(files.map(f => uploadOne(f).catch((err) => toast('上传失败: ' + f.name + (err && err.message ? ' (' + err.message + ')' : '')))));
};
inp.addEventListener('paste', async e => {
  const items = [...(e.clipboardData?.items || [])];
  const files = items.filter(it => it.kind === 'file').map(it => it.getAsFile()).filter(Boolean);
  if (!files.length) return;
  e.preventDefault();
  await Promise.all(files.map(f => uploadOne(f).catch((err) => toast('粘贴失败: ' + f.name + (err && err.message ? ' (' + err.message + ')' : '')))));
});
// 唯一拖拽上传入口（同时支持图片与普通文件，保留 Studio 拖拽高亮）
['dragover','drop'].forEach(ev => document.addEventListener(ev, e => {
  if (ev === 'dragover'){ e.preventDefault(); return; }
  const dockEl = document.querySelector('.st-dock');
  if (dockEl) dockEl.classList.remove('st-dragover');
  const fs = [...(e.dataTransfer?.files || [])];
  if (!fs.length) return;
  e.preventDefault();
  Promise.all(fs.map(f => uploadOne(f).catch((err) => toast('拖拽上传失败: ' + f.name + (err && err.message ? ' (' + err.message + ')' : '')))));
}));
(function setupSelectionCite(){
  const pop = $('citePop');
  if (!pop) return;
  let pendingCite = null, selTimer = null;
  const hidePop = () => { pop.classList.remove('on'); pendingCite = null; };
  const evalSelection = () => {
    const s = window.getSelection ? window.getSelection() : null;
    if (!s || s.isCollapsed || !s.rangeCount){ hidePop(); return; }
    const raw = (s.toString() || '').trim();
    if (raw.length < 2){ hidePop(); return; }
    const range = s.getRangeAt(0);
    const anc = range.commonAncestorContainer;
    const el = anc && anc.nodeType === 1 ? anc : (anc && anc.parentElement);
    const bub = el ? el.closest('#log .msg .bub') : null;
    if (!bub){ hidePop(); return; }
    const msgEl = bub.closest('.msg');
    const rect = range.getBoundingClientRect();
    if (!rect || (rect.width === 0 && rect.height === 0)){ hidePop(); return; }
    pendingCite = {
      text: raw,
      msgEl,
      role: (msgEl && msgEl.classList.contains('u')) ? 'user' : 'assistant',
    };
    pop.classList.add('on');
    const virtualRef = { getBoundingClientRect: () => rect };
    positionFloating(virtualRef, pop, {
      placement: 'bottom',
      offset: 8,
      constrainSize: false,
    });
  };
  const triggerCommit = (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    if (pendingCite){
      const pick = pendingCite;
      hidePop();
      try{ window.getSelection().removeAllRanges(); }catch(_){}
      addCitation(pick.text, pick.msgEl, pick.role);
    }
  };
  pop.addEventListener('pointerdown', triggerCommit);
  pop.addEventListener('mousedown', (e) => e.preventDefault());
  document.addEventListener('mouseup', () => setTimeout(evalSelection, 10));
  document.addEventListener('touchend', () => setTimeout(evalSelection, 60));
  document.addEventListener('selectionchange', () => {
    if (selTimer) clearTimeout(selTimer);
    selTimer = setTimeout(evalSelection, 140);
  });
  log.addEventListener('scroll', hidePop, {passive: true});
})();

/* ---------- 发消息 ---------- */
inp.addEventListener('keydown', e => {
  if (acOpen && handleAcKey(e)) return;
  const wantEnter = CFG.sendKey === 'enter'
    ? (e.key === 'Enter' && !e.shiftKey)
    : (e.key === 'Enter' && (e.ctrlKey || e.metaKey));
  if (wantEnter && !e.isComposing){
    e.preventDefault();
    if (isCurrentStreaming() && store.useRelay) sendSteer();
    else send();
  }
});
inp.addEventListener('input', () => {
  autoGrow();
  saveDraft(inp.value);
  updateAc();
});

/* ---------- 草稿保护 & 回到底部 ---------- */
  if ($('cmdBtn')) $('cmdBtn').onclick = openCmds;
}
