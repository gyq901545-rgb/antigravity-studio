/* 离线 KaTeX + markdown-it token 级数学公式引擎（无 XSS / 防货币误伤 / 保护代码块 / Artifacts 按钮） */
'use strict';
(() => {
  function escHtml(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
  }

  function renderTex(tex, displayMode) {
    if (window.katex && typeof window.katex.renderToString === 'function') {
      try {
        const html = window.katex.renderToString(tex, {
          displayMode: !!displayMode,
          output: 'htmlAndMathml',
          throwOnError: false,
          trust: false,
          maxSize: 20,
          maxExpand: 500,
          strict: 'ignore',
        });
        return displayMode ? '<div class="math-block-wrap">' + html + '</div>' : html;
      } catch (_) {}
    }
    return displayMode
      ? '<div class="math-block-wrap"><code class="math-fallback">' + escHtml(tex) + '</code></div>'
      : '<code class="math-fallback">' + escHtml(tex) + '</code>';
  }

  function isShellVar(content) {
    // 排除 $PATH / $HOME / $PATH/bin 等环境变量路径
    if (/[\\^_{}=+\-*()[\]<>]/.test(content)) return false;
    return /^[A-Z_][A-Z0-9_]{1,}(?:\/[A-Za-z0-9_.-]*)*\/?$/.test(content.trim());
  }

  function mathPlugin(md) {
    // 1. 块级公式：$$...$$ 与 \[...\]（位于 fence 之前）
    function mathBlock(state, startLine, endLine, silent) {
      const startPos = state.bMarks[startLine] + state.tShift[startLine];
      const maxPos = state.eMarks[startLine];
      if (state.sCount[startLine] - state.blkIndent >= 4) return false;
      const lineText = state.src.slice(startPos, maxPos);

      let openDelim = '', closeDelim = '';
      if (lineText.startsWith('$$')) {
        openDelim = '$$'; closeDelim = '$$';
      } else if (lineText.startsWith('\\[')) {
        openDelim = '\\['; closeDelim = '\\]';
      } else {
        return false;
      }

      // 单行闭合：$$ ... $$ 或 \[ ... \]
      const afterOpen = lineText.slice(openDelim.length);
      const sameLineClose = afterOpen.indexOf(closeDelim);
      if (sameLineClose >= 0) {
        const tail = afterOpen.slice(sameLineClose + closeDelim.length).trim();
        if (!tail) {
          if (silent) return true;
          const token = state.push('math_block', 'math', 0);
          token.block = true;
          token.content = afterOpen.slice(0, sameLineClose).trim();
          token.map = [startLine, startLine + 1];
          state.line = startLine + 1;
          return true;
        }
      }

      // 多行闭合（最多向后扫描 200 行，遇到代码围栏立刻中止以防未闭合 $$ 吞噬整篇文档）
      let nextLine = startLine;
      let found = false;
      let lastLineContent = '';
      const scanLimit = Math.min(endLine, startLine + 200);
      while (++nextLine < scanLimit) {
        const pos = state.bMarks[nextLine] + state.tShift[nextLine];
        const max = state.eMarks[nextLine];
        const ln = state.src.slice(pos, max);
        if (/^(?:```|~~~)/.test(ln)) break;
        const closeIdx = ln.indexOf(closeDelim);
        if (closeIdx >= 0 && ln.slice(closeIdx + closeDelim.length).trim() === '') {
          lastLineContent = ln.slice(0, closeIdx);
          found = true;
          break;
        }
      }
      if (!found) return false;
      if (silent) return true;

      const lines = [];
      if (afterOpen.trim()) lines.push(afterOpen);
      for (let i = startLine + 1; i < nextLine; i++) {
        lines.push(state.src.slice(state.bMarks[i], state.eMarks[i]));
      }
      if (lastLineContent.trim()) lines.push(lastLineContent);

      const token = state.push('math_block', 'math', 0);
      token.block = true;
      token.content = lines.join('\n').trim();
      token.map = [startLine, nextLine + 1];
      state.line = nextLine + 1;
      return true;
    }

    // 2. 行内公式：\(...\) 与 $...$（位于 escape 之前，严格边界防货币 $5~$10 误伤）
    function mathInline(state, silent) {
      const src = state.src;
      const pos = state.pos;
      const max = state.posMax;

      // 2a. \( ... \)
      if (src.charCodeAt(pos) === 0x5C /* \ */ && pos + 1 < max && src.charCodeAt(pos + 1) === 0x28 /* ( */) {
        let p = pos + 2;
        while (p + 1 < max) {
          if (src.charCodeAt(p) === 0x0A) return false;
          if (src.charCodeAt(p) === 0x5C && src.charCodeAt(p + 1) === 0x29 /* ) */) {
            const content = src.slice(pos + 2, p);
            if (!content.trim()) return false;
            if (!silent) {
              const token = state.push('math_inline', 'math', 0);
              token.content = content;
            }
            state.pos = p + 2;
            return true;
          }
          if (src.charCodeAt(p) === 0x5C) p += 2;
          else p += 1;
        }
        return false;
      }

      // 2b. 行内 $$ ... $$（兼容模型在中文句中直接写 $$公式$$ 的情况）
      if (src.charCodeAt(pos) === 0x24 && pos + 1 < max && src.charCodeAt(pos + 1) === 0x24) {
        if (pos > 0 && src.charCodeAt(pos - 1) === 0x5C) return false;
        let p = pos + 2;
        while (p + 1 < max) {
          if (src.charCodeAt(p) === 0x0A) return false;
          if (src.charCodeAt(p) === 0x5C) { p += 2; continue; }
          if (src.charCodeAt(p) === 0x24 && src.charCodeAt(p + 1) === 0x24) {
            const content = src.slice(pos + 2, p).trim();
            if (!content) return false;
            if (!silent) {
              const token = state.push('math_inline', 'math', 0);
              token.content = content;
            }
            state.pos = p + 2;
            return true;
          }
          p += 1;
        }
        return false;
      }

      // 2c. $ ... $
      if (src.charCodeAt(pos) !== 0x24 /* $ */) return false;
      // 前一字符不能是 \ 或 $
      if (pos > 0) {
        const prev = src.charCodeAt(pos - 1);
        if (prev === 0x5C || prev === 0x24) return false;
      }
      // 后一字符不能是 $ 或空白
      if (pos + 1 >= max) return false;
      const next = src.charCodeAt(pos + 1);
      if (next === 0x24 || next === 0x20 || next === 0x09 || next === 0x0A || next === 0x0D) return false;

      // 扫描闭 $：跳过 \$，无换行，闭 $ 前非空白、后非数字/字母/下划线（防 $5~$10 与 $PATH/$HOME）
      let p = pos + 1;
      let closePos = -1;
      while (p < max) {
        const c = src.charCodeAt(p);
        if (c === 0x0A || c === 0x0D) break;
        if (c === 0x5C) { p += 2; continue; }
        if (c === 0x24) {
          const prevC = src.charCodeAt(p - 1);
          const afterC = p + 1 < max ? src.charCodeAt(p + 1) : 0;
          const prevIsSpace = (prevC === 0x20 || prevC === 0x09);
          const afterIsWord = (afterC >= 0x30 && afterC <= 0x39) ||
            (afterC >= 0x41 && afterC <= 0x5A) ||
            (afterC >= 0x61 && afterC <= 0x7A) ||
            afterC === 0x5F;
          const afterIsDollar = (afterC === 0x24);
          if (!prevIsSpace && !afterIsWord && !afterIsDollar && p > pos + 1) {
            closePos = p;
            break;
          }
          // 遇到不合法的 $（如 "$5 to $10" 或 "$PATH/$HOME" 中的第二个 $），放弃整段
          return false;
        }
        p += 1;
      }
      if (closePos < 0) return false;
      const content = src.slice(pos + 1, closePos);
      if (!content.trim() || isShellVar(content)) return false;

      if (!silent) {
        const token = state.push('math_inline', 'math', 0);
        token.content = content;
      }
      state.pos = closePos + 1;
      return true;
    }

    md.block.ruler.before('fence', 'math_block', mathBlock, {
      alt: ['paragraph', 'reference', 'blockquote', 'list']
    });
    md.inline.ruler.before('escape', 'math_inline', mathInline);

    md.renderer.rules.math_block = (tokens, idx) => renderTex(tokens[idx].content, true);
    md.renderer.rules.math_inline = (tokens, idx) => renderTex(tokens[idx].content, false);
  }


  // Answer presentation v3: local resources stay behind the existing authenticated API.
  let imageContext = {getHeaders: () => ({}), base: ''};
  const imageCache = new Map();
  const imageJobs = new WeakMap();
  const imageNodeGeneration = new WeakMap();
  let imageGeneration = 0, headerKey = '', headerSnapshot = null;
  let reapTimer = null;
  const IMAGE_LIMIT = 20 * 1024 * 1024, CACHE_LIMIT = 96;
  const DETACH_GRACE = 60000;
  function clearImage(img) {
    imageJobs.delete(img);
    imageNodeGeneration.set(img, imageGeneration);
    img.removeAttribute('src');
    img.dataset.agImageState = 'pending';
    const wrap = img.closest('.ag-image-wrap');
    if (!wrap) return;
    wrap.classList.remove('ag-image-error');
    const link = wrap.querySelector('a');
    if (link) link.removeAttribute('href');
    const status = wrap.querySelector('.ag-image-status');
    if (status) status.textContent = '正在加载图片…';
  }
  function disposeImage(entry) {
    entry.cancel();
    if (entry.url) { URL.revokeObjectURL(entry.url); entry.url = ''; }
  }
  function resetImageContext() {
    imageGeneration++;
    for (const entry of imageCache.values()) disposeImage(entry);
    imageCache.clear();
    clearTimeout(reapTimer); reapTimer = null;
    document.querySelectorAll('img[data-ag-local-image]').forEach(clearImage);
  }
  function syncImageHeaders() {
    let headers = null, key;
    try {
      headers = new Headers(imageContext.getHeaders());
      key = JSON.stringify(Array.from(headers.entries()).sort((a, b) => a[0].localeCompare(b[0])));
    } catch (_) { key = 'invalid'; }
    if (key !== headerKey) {
      resetImageContext(); headerKey = key; headerSnapshot = headers;
    }
    return headerSnapshot;
  }
  function reapImages() {
    const visible = new Set(Array.from(document.querySelectorAll('img.ag-answer-image')).map(img => img.src));
    let needsTimer = false;
    for (const [path, entry] of imageCache) {
      if (!entry.url || entry.state !== 'ready') continue;
      if (visible.has(entry.url)) { entry.unusedSince = null; continue; }
      if (entry.unusedSince == null) entry.unusedSince = Date.now();
      if (Date.now() - entry.unusedSince >= DETACH_GRACE) {
        disposeImage(entry); imageCache.delete(path);
      } else needsTimer = true;
    }
    if (needsTimer && reapTimer == null) reapTimer = setTimeout(() => {
      reapTimer = null; reapImages();
    }, DETACH_GRACE);
  }
  function invalidateImagePath(path) {
    const entry = imageCache.get(path);
    if (entry) { disposeImage(entry); imageCache.delete(path); }
    document.querySelectorAll('img[data-ag-local-image]').forEach(img => {
      if (localImagePath(img.dataset.agLocalImage) === path) clearImage(img);
    });
  }
  let watchingImages = false;
  const LOCAL_ROOTS = ['/srv/antigravity-workspace/', '/root/.antigravity-web/uploads/'];
  function localImagePath(raw) {
    let path = String(raw || '');
    if (path.startsWith('file:///')) path = path.slice(7);
    try { path = decodeURIComponent(path); } catch (_) {}
    if (!LOCAL_ROOTS.some(root => path.startsWith(root))) return '';
    if (/[\x00-\x1f\\]/.test(path) || path.split('/').some(x => x === '..')) return '';
    return /\.(png|jpe?g|webp|gif|svg)$/i.test(path) ? path : '';
  }
  function unsafeSVGStyle(value) {
    if (/@import|expression\s*\(|\\/i.test(value)) return true;
    const urls = Array.from(value.matchAll(/url\(\s*(['"]?)(.*?)\1\s*\)/gi));
    return urls.some(match => !match[2].trim().startsWith('#')) || (/url\(/i.test(value) && !urls.length);
  }
  function checkedImageBlob(bytes, path) {
    const b = new Uint8Array(bytes);
    const ext = path.split('.').pop().toLowerCase();
    if (ext === 'svg') {
      let text = new TextDecoder().decode(b);
      if (/<\?xml-stylesheet|<!ENTITY/i.test(text)) throw new Error('不支持活动SVG');
      text = text.replace(/<!DOCTYPE svg PUBLIC\s+["'][^"']+["']\s+["']https?:\/\/www\.w3\.org\/Graphics\/SVG\/[^"']+["']\s*>/i, '');
      if (/<!DOCTYPE/i.test(text)) throw new Error('不支持此SVG文档声明');
      const doc = new DOMParser().parseFromString(text, 'image/svg+xml');
      if (doc.querySelector('parsererror') || doc.documentElement.localName !== 'svg' || doc.documentElement.namespaceURI !== 'http://www.w3.org/2000/svg') throw new Error('SVG格式错误');
      for (const el of doc.querySelectorAll('*')) {
        if (/^(script|foreignObject|iframe|object|embed|animate|set|animateTransform|animateMotion)$/i.test(el.localName)) throw new Error('不支持活动SVG');
        for (const a of el.attributes) {
          if (a.localName === 'base' && (a.namespaceURI === 'http://www.w3.org/XML/1998/namespace' || a.name.toLowerCase() === 'xml:base')) throw new Error('SVG不能改变资源基址');
          if (/^on/i.test(a.name)) throw new Error('不支持SVG事件');
          if (a.localName === 'href' && a.value && !a.value.startsWith('#') && !/^data:image\/(png|jpeg|webp);base64,[a-z0-9+/=\s]+$/i.test(a.value)) throw new Error('SVG不能引用外部资源');
          if (unsafeSVGStyle(a.value)) throw new Error('SVG不能引用外部样式');
        }
        if (el.localName === 'style' && unsafeSVGStyle(el.textContent)) throw new Error('SVG不能引用外部样式');
      }
      return new Blob([text], {type: 'image/svg+xml'});
    }
    let mime = '';
    if (b[0] === 137 && b[1] === 80 && b[2] === 78 && b[3] === 71) mime = 'image/png';
    else if (b[0] === 255 && b[1] === 216 && b[2] === 255) mime = 'image/jpeg';
    else if (new TextDecoder().decode(b.slice(0, 6)).startsWith('GIF8')) mime = 'image/gif';
    else if (new TextDecoder().decode(b.slice(0, 4)) === 'RIFF' && new TextDecoder().decode(b.slice(8, 12)) === 'WEBP') mime = 'image/webp';
    if (!mime) throw new Error('文件不是支持的图片');
    return new Blob([b], {type: mime});
  }
  function localImageURL(path, headers) {
    const prior = imageCache.get(path);
    if (prior) return prior;
    // Retain failures across streamed DOM replacement. Only explicit retry or
    // a new permission context retries them; never evict into an auto loop.
    if (imageCache.size >= CACHE_LIMIT) return {
      promise: Promise.reject(new Error('图片缓存已满，请刷新页面后重试'))
    };
    const generation = imageGeneration, base = imageContext.base;
    const controller = new AbortController();
    let rejectCancelled;
    const cancelled = new Promise((_, reject) => { rejectCancelled = reject; });
    cancelled.catch(() => {});
    const entry = {url: '', state: 'loading', unusedSince: null,
      cancel: () => { controller.abort(); rejectCancelled(new Error('图片任务已失效')); }};
    const current = () => imageGeneration === generation && imageCache.get(path) === entry && entry.state === 'loading';
    imageCache.set(path, entry);
    entry.promise = (async () => {
      let timer, reader;
      try {
        if (!headers) throw new Error('图片权限上下文无效');
        const timeout = new Promise((_, reject) => {
          timer = setTimeout(() => {
            controller.abort(); reject(new Error('图片读取超时'));
          }, 20000);
        });
        const read = async () => {
          const response = await fetch(base + '/api/artifact/download?path=' + encodeURIComponent(path),
            {headers, credentials: 'same-origin', cache: 'no-store', signal: controller.signal});
          if (!current() || !response.ok) {
            if (response.body) response.body.cancel().catch(() => {});
            if (!current()) throw new Error('图片任务已失效');
            throw new Error('图片读取失败（' + response.status + '）');
          }
          if (Number(response.headers.get('content-length')) > IMAGE_LIMIT) {
            // Cancel even before taking a reader, not just after an oversized chunk.
            if (response.body) response.body.cancel().catch(() => {});
            throw new Error('图片为空或过大（超过20 MiB）');
          }
          if (!response.body || !response.body.getReader) throw new Error('浏览器不支持有界图片读取');
          reader = response.body.getReader();
          const chunks = []; let size = 0;
          while (true) {
            const {done, value} = await reader.read();
            if (!current()) throw new Error('图片任务已失效');
            if (done) break;
            size += value.byteLength;
            if (size > IMAGE_LIMIT) throw new Error('图片为空或过大（超过20 MiB）');
            chunks.push(value);
          }
          if (!size) throw new Error('图片为空或过大');
          const bytes = new Uint8Array(size); let offset = 0;
          for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
          return bytes.buffer;
        };
        const bytes = await Promise.race([read(), timeout, cancelled]);
        clearTimeout(timer);
        if (!current()) throw new Error('图片任务已失效');
        entry.url = URL.createObjectURL(checkedImageBlob(bytes, path));
        const probe = new Image(); probe.src = entry.url;
        const decodeTimeout = new Promise((_, reject) => {
          timer = setTimeout(() => reject(new Error('图片解码超时')), 10000);
        });
        try {
          await Promise.race([probe.decode(), decodeTimeout, cancelled]);
          if (!current() || !probe.naturalWidth) throw new Error('图片解码失败或任务已失效');
        } finally { probe.removeAttribute('src'); }
        entry.state = 'ready';
        setTimeout(reapImages, 0);
        return entry.url;
      } catch (error) {
        entry.state = 'error';
        disposeImage(entry);
        throw error;
      } finally {
        clearTimeout(timer);
        // A broken transport must not keep the UI waiting for cancellation.
        if (reader) reader.cancel().catch(() => {});
        controller.abort();
      }
    })();
    return entry;
  }
  function hydrateImages(root = document) {
    const headers = syncImageHeaders();
    const images = Array.from(root.querySelectorAll('img[data-ag-local-image]'));
    if (root.matches && root.matches('img[data-ag-local-image]')) images.unshift(root);
    for (const img of images) {
      const path = localImagePath(img.dataset.agLocalImage);
      if (!path) continue;
      // Detached message DOM can be reinserted after its URL was reclaimed or
      // after a permission switch. A stale ready flag is not proof of ownership.
      const cached = imageCache.get(path);
      if (imageNodeGeneration.has(img) && imageNodeGeneration.get(img) !== imageGeneration) clearImage(img);
      if (img.dataset.agImageState === 'ready' &&
          (!cached || cached.state !== 'ready' || cached.url !== img.getAttribute('src'))) clearImage(img);
      if (imageJobs.has(img) || ['ready', 'error'].includes(img.dataset.agImageState)) continue;
      const entry = localImageURL(path, headers), generation = imageGeneration;
      const job = {entry, generation};
      imageJobs.set(img, job);
      imageNodeGeneration.set(img, generation);
      img.dataset.agImageState = 'loading';
      const canWrite = () => {
        syncImageHeaders();
        if (generation !== imageGeneration) {
          queueMicrotask(() => hydrateImages());
          return false;
        }
        return img.isConnected && imageJobs.get(img) === job &&
          (!imageCache.has(path) || imageCache.get(path) === entry);
      };
      entry.promise.then(url => {
        if (!canWrite()) return;
        img.src = url; img.dataset.agImageState = 'ready';
        entry.unusedSince = null;
        const wrap = img.closest('.ag-image-wrap');
        if (!wrap) return;
        wrap.classList.remove('ag-image-error');
        wrap.querySelector('.ag-image-status').textContent = '';
        wrap.querySelector('a').href = url;
      }).catch(error => {
        if (!canWrite()) return;
        img.removeAttribute('src'); img.dataset.agImageState = 'error';
        const wrap = img.closest('.ag-image-wrap');
        if (!wrap) return;
        wrap.querySelector('a').removeAttribute('href');
        wrap.classList.add('ag-image-error');
        wrap.querySelector('.ag-image-status').textContent = '图片尚未显示：' + error.message + '。点击此处重试';
      }).finally(() => {
        if (imageJobs.get(img) === job) imageJobs.delete(img);
      });
    }
  }
  function configureImages(context = {}) {
    imageContext = {getHeaders: context.getHeaders || (() => ({})), base: context.base || ''};
    resetImageContext();
    headerKey = ''; headerSnapshot = null;
    syncImageHeaders();
    if (watchingImages) { hydrateImages(); return; }
    watchingImages = true;
    const style = document.createElement('style');
    style.textContent = `
      #log .msg.a .bub{line-height:1.78!important;min-width:0}
      #log .msg.a .bub p{margin-bottom:.55em}
      .bub .ag-image-wrap{display:block;max-width:100%;margin:1em 0;overflow-x:auto}
      .bub .ag-image-wrap a{display:block;max-width:100%;width:fit-content;margin:auto}
      .bub img.ag-answer-image{display:block;max-width:100%;height:auto;background:#fff;border-radius:6px}
      .bub img.ag-answer-image:not([data-ag-image-state="ready"]){display:none}
      .bub .ag-image-status{display:block;font-size:.9em;color:var(--dim,#777);white-space:normal}
      .bub .ag-image-error .ag-image-status{color:var(--warn,#a85d16);cursor:pointer}
    `;
    document.head.appendChild(style);
    let scheduled = false;
    const queue = () => {
      if (scheduled) return; scheduled = true;
      requestAnimationFrame(() => {scheduled = false; hydrateImages();});
    };
    new MutationObserver(records => {
      if (records.some(r => r.addedNodes.length)) queue();
      if (records.some(r => r.addedNodes.length || r.removedNodes.length)) reapImages();
    }).observe(document.body, {childList: true, subtree: true});
    document.addEventListener('click', e => {
      const status = e.target.closest('.ag-image-error .ag-image-status');
      if (status) {
        const img = status.parentElement.querySelector('img[data-ag-local-image]');
        if (img) invalidateImagePath(localImagePath(img.dataset.agLocalImage));
        hydrateImages();
      }
    });
    queue();
  }
  function cjkStrong(state, silent) {
    const start = state.pos;
    if (state.src.slice(start, start + 2) !== '**' || state.src[start + 2] === '*') return false;
    const end = state.src.indexOf('**', start + 2);
    if (end < 0) return false;
    const inner = state.src.slice(start + 2, end);
    // Narrow compatibility repair for quoted CJK strong text; never cross code/math/newlines.
    if (!/^[“「『（【《]/.test(inner) || !/[\u3400-\u9fff]/.test(inner) || /[\n`$\\*]/.test(inner) || /\s$/.test(inner)) return false;
    if (!silent) {
      state.push('strong_open', 'strong', 1);
      const token = state.push('text', '', 0); token.content = inner;
      state.push('strong_close', 'strong', -1);
    }
    state.pos = end + 2;
    return true;
  }
  async function auditPresentation(root = document) {
    const images = Array.from(root.querySelectorAll('img'));
    const decodeFailures = new Set();
    await Promise.all(images.map(async img => {
      if (img.dataset.agImageState === 'loading') {
        for (let n = 0; n < 350 && img.dataset.agImageState === 'loading'; n++) await new Promise(r => setTimeout(r, 100));
      }
      if (img.dataset.agLocalImage && img.dataset.agImageState !== 'ready') return;
      let timer;
      try {
        await Promise.race([img.decode(), new Promise((_, reject) => {
          timer = setTimeout(() => reject(new Error('审计解码超时')), 2000);
        })]);
      } catch (_) { decodeFailures.add(img); }
      finally { clearTimeout(timer); }
    }));
    const broken = images.filter(img => decodeFailures.has(img) || !img.complete || !img.naturalWidth || (img.dataset.agLocalImage && img.dataset.agImageState !== 'ready')).length;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let node, markers = 0, leaks = 0;
    while ((node = walker.nextNode())) {
      if (node.parentElement.closest('code, pre, .katex, .math-fallback, .ag-image-status, script, style')) continue;
      if (node.textContent.includes('**')) markers++;
      if (/\\(?:frac|sqrt|mathrm|begin|ce|xrightarrow)\b/.test(node.textContent)) leaks++;
    }
    // Unknown commands under throwOnError:false are red .katex descendants,
    // not necessarily .katex-error nodes. Count each erroneous formula once.
    const mathErrors = new Set(root.querySelectorAll('.katex-error,.math-fallback'));
    root.querySelectorAll('.katex [style]').forEach(node => {
      const color = node.style.color.replace(/\s+/g, '').toLowerCase();
      if (color === '#cc0000' || color === 'rgb(204,0,0)'){
        mathErrors.add(node.closest('.katex-error') || node.closest('.katex'));
      }
    });
    return {images: images.length, brokenImages: broken,
      mathErrors: mathErrors.size,
      markerWarnings: markers, texWarnings: leaks,
      pageOverflow: root.scrollWidth > root.clientWidth + 2};
  }

  let mdInstance = null;

  function getMd() {
    if (mdInstance) return mdInstance;
    if (typeof window.markdownit !== 'function') return null;
    const m = window.markdownit({
      html: false,
      linkify: true,
      typographer: false,
      breaks: true,
    });
    m.validateLink = url => {
      try {
        const u = new URL(url, location.origin);
        return u.protocol === 'http:' || u.protocol === 'https:';
      } catch (_) {
        return false;
      }
    };
    const origLinkOpen = m.renderer.rules.link_open || ((tokens, idx, opts, env, self) => self.renderToken(tokens, idx, opts));
    m.renderer.rules.link_open = (tokens, idx, opts, env, self) => {
      tokens[idx].attrSet('target', '_blank');
      tokens[idx].attrSet('rel', 'noopener noreferrer');
      return origLinkOpen(tokens, idx, opts, env, self);
    };
    m.inline.ruler.before('emphasis', 'cjk_quoted_strong', cjkStrong);
    const origImage = m.renderer.rules.image || ((tokens, idx, opts, env, self) => self.renderToken(tokens, idx, opts));
    m.renderer.rules.image = (tokens, idx, opts, env, self) => {
      const token = tokens[idx];
      const src = token.attrGet('src') || '';
      const path = localImagePath(src);
      if (path) {
        const alt = self.renderInlineAsText(token.children || [], opts, env);
        return '<span class="ag-image-wrap"><a target="_blank" rel="noopener noreferrer" title="点按查看原图">' +
          '<img class="ag-answer-image" data-ag-local-image="' + escHtml(path) + '" data-ag-image-state="pending" alt="' + escHtml(alt) + '"></a>' +
          '<span class="ag-image-status" role="status">正在加载图片…</span></span>';
      }
      if (/^(?:file:|\/srv\/|\/root\/)/i.test(src)) return '<span class="ag-image-status">图片路径未获支持，请使用工作区图片。</span>';
      token.attrSet('style', 'max-width:100%;height:auto');
      token.attrSet('referrerpolicy', 'no-referrer');
      return origImage(tokens, idx, opts, env, self);
    };

    // 表格包一层可横向滚动容器
    const origTableOpen = m.renderer.rules.table_open || ((tokens, idx, opts, env, self) => self.renderToken(tokens, idx, opts));
    const origTableClose = m.renderer.rules.table_close || ((tokens, idx, opts, env, self) => self.renderToken(tokens, idx, opts));
    m.renderer.rules.table_open = (tokens, idx, opts, env, self) => '<div class="table-wrap">' + origTableOpen(tokens, idx, opts, env, self);
    m.renderer.rules.table_close = (tokens, idx, opts, env, self) => origTableClose(tokens, idx, opts, env, self) + '</div>';

    // 代码块：复制按钮 + HTML/SVG 一键 Artifacts 隔离预览按钮
    m.renderer.rules.fence = (tokens, idx) => {
      const token = tokens[idx];
      const info = (token.info || '').trim().split(/\s+/)[0].toLowerCase();
      const rawCode = (token.content || '').replace(/\n$/, '');
      const canPreview = (info === 'html' || info === 'htm' || info === 'svg') ||
        (!info && /^\s*(?:<!doctype html|<html|<svg)\b/i.test(rawCode));
      const previewLang = (info === 'svg' || /^\s*<svg\b/i.test(rawCode)) ? 'svg' : 'html';
      const langBadge = info ? '<span class="code-lang">' + escHtml(info) + '</span>' : '';
      const previewBtn = canPreview
        ? '<button type="button" class="art-btn" data-art-preview="' + previewLang + '" title="在安全隔离沙箱中实时预览">▶ 隔离预览</button>'
        : '';
      return '<pre class="code-pre">' +
        '<div class="code-bar">' + langBadge + '<span style="flex:1"></span>' +
        previewBtn + '<button type="button" class="copy" data-copy="1">复制</button></div>' +
        '<code>' + escHtml(rawCode) + '</code></pre>';
    };

    // 行内代码若是本地 .html/.htm/.svg 路径，自动附带一键「▶ 直接打开预览」「⬇ 下载」按钮
    const origCodeInline = m.renderer.rules.code_inline || ((tokens, idx, opts, env, self) => self.renderToken(tokens, idx, opts));
    m.renderer.rules.code_inline = (tokens, idx, opts, env, self) => {
      const raw = (tokens[idx].content || '').trim();
      const baseHtml = origCodeInline(tokens, idx, opts, env, self);
      if (/^\/[^\s<>'"]+\.(?:html|htm|svg)$/i.test(raw)) {
        const ep = escHtml(raw);
        return baseHtml +
          ' <button type="button" class="art-btn" data-local-preview="' + ep + '" title="在安全隔离沙箱中直接打开此文件">▶ 直接打开预览</button>' +
          ' <button type="button" class="art-btn" data-local-download="' + ep + '" title="下载此文件到本地">⬇ 下载</button>';
      }
      return baseHtml;
    };

    m.use(mathPlugin);
    mdInstance = m;
    return m;
  }

  // Freeze only complete top-level Markdown blocks. Token maps preserve lists,
  // tables, blockquotes, fences, and both supported display-math delimiters.
  // Incomplete display math can contain blank lines: keep it in the live tail
  // even when markdown-it currently sees several ordinary paragraphs there.
  function splitClosedBlocks(src) {
    const text = String(src == null ? '' : src);
    const m = getMd();
    if (!m || text.length < 320) return {closed: [], tail: text};
    try {
      const lines = text.split('\n');
      const roots = m.parse(text, {}).filter(t => t.level === 0 && t.map && t.type !== 'inline');
      if (roots.length < 2) return {closed: [], tail: text};
      let safeCount = roots.length - 1;
      for (let i = 0; i < safeCount; i++) {
        if (roots[i].type === 'paragraph_open' && /^\s*(?:\$\$|\\\[)/.test(lines[roots[i].map[0]])) {
          safeCount = i;
          break;
        }
      }
      const closed = [];
      let start = 0;
      for (let i = 0; i < safeCount; i++) {
        const end = roots[i + 1].map[0];
        closed.push(lines.slice(start, end).join('\n') + '\n');
        start = end;
      }
      return {closed, tail: lines.slice(start).join('\n')};
    } catch (_) {
      return {closed: [], tail: text};
    }
  }

  window.AgMath = {
    splitClosedBlocks,
    render(src) {
      let text = String(src == null ? '' : src);
      // 将 [name](file:///path) 优雅折叠为行内代码文件名（安全且避免原始长路径刷屏）
      text = text.replace(/(?<!!)\[([^\]]+)\]\(file:\/\/\/[^)\s]+\)/g, '`$1`');
      const m = getMd();
      if (!m) return '<p>' + escHtml(text).replace(/\n/g, '<br>') + '</p>';
      try {
        return m.render(text);
      } catch (_) {
        return '<p>' + escHtml(text).replace(/\n/g, '<br>') + '</p>';
      }
    },
    renderTex,
    configureImages, hydrateImages, auditPresentation,
  };
})();
