/* Claude Artifacts 风格安全隔离作品预览（HTML / SVG）
 * 安全铁律：
 * - 无 JS 模式：sandbox="" + script-src 'none'
 * - 交互模式：sandbox="allow-scripts"（严禁 allow-same-origin！）+ connect-src 'none'
 * - SVG 一律进沙箱 iframe，绝不裸插父页面 DOM
 * - 支持一键停止/重载（杀掉死循环脚本）、源码切换、全屏与导出下载
 */
'use strict';
(() => {
  let modalEl = null;
  let current = { code: '', lang: 'html', title: '作品预览', mode: 'safe', fullscreen: false };

  function escHtml(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
  }

  function buildSrcdoc(code, lang, allowJs) {
    const csp = allowJs
      ? "default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval'; connect-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:; frame-src 'none'; worker-src 'none'; object-src 'none'; form-action 'none'; base-uri 'none'"
      : "default-src 'none'; script-src 'none'; connect-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:; frame-src 'none'; worker-src 'none'; object-src 'none'; form-action 'none'; base-uri 'none'";
    const headInject = '<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">' +
      '<meta http-equiv="Content-Security-Policy" content="' + csp + '">';

    if (lang === 'svg') {
      return '<!doctype html><html><head>' + headInject +
        '<style>html,body{margin:0;padding:12px;min-height:100%;display:flex;align-items:center;justify-content:center;background:#fff;box-sizing:border-box}svg{max-width:100%;height:auto}</style>' +
        '</head><body>' + String(code || '') + '</body></html>';
    }
    const raw = String(code || '');
    // 剥离原文档可能自带的 <base> 或 http-equiv CSP，并确保我们的沙箱 CSP 永远位于文档最前（防前置 <script> 或注释内假 <head> 绕过）
    const cleaned = raw
      .replace(/<base\b[^>]*>/gi, '')
      .replace(/<meta\b[^>]*http-equiv\s*=\s*["']?content-security-policy["']?[^>]*>/gi, '');
    const mHead = /^\s*(?:<!doctype\b[^>]*>\s*)?<html\b[^>]*>\s*<head\b[^>]*>/i.exec(cleaned);
    if (mHead) {
      return cleaned.slice(0, mHead[0].length) + headInject + cleaned.slice(mHead[0].length);
    }
    const strippedDoctype = cleaned.replace(/^\s*<!doctype\b[^>]*>/i, '');
    return '<!doctype html><html><head>' + headInject + '</head><body>' + strippedDoctype + '</body></html>';
  }

  function ensureModal() {
    if (modalEl) return modalEl;
    modalEl = document.createElement('div');
    modalEl.id = 'agArtifactModal';
    modalEl.style.cssText = 'position:fixed;inset:0;z-index:95;background:rgba(4,8,14,.82);' +
      'display:none;align-items:center;justify-content:center;padding:calc(10px + env(safe-area-inset-top)) 10px calc(10px + env(safe-area-inset-bottom));backdrop-filter:blur(4px)';
    modalEl.innerHTML =
      '<div id="agArtBox" style="background:var(--bg2,#111721);border:1px solid var(--line2,#2c3d50);' +
      'border-radius:14px;width:min(980px,100%);height:min(86dvh,820px);display:flex;flex-direction:column;overflow:hidden;box-shadow:0 18px 50px rgba(0,0,0,.55)">' +
        '<div style="display:flex;align-items:center;gap:6px;padding:9px 12px;border-bottom:1px solid var(--line,#22303f);flex-wrap:wrap">' +
          '<b id="agArtTitle" style="font-size:13.5px;margin-right:4px">作品隔离预览</b>' +
          '<div style="display:flex;gap:4px;flex-wrap:wrap">' +
            '<button type="button" class="btn ghost sm" data-amode="safe" style="width:auto;padding:4px 9px;font-size:12px">🛡️ 无脚本预览</button>' +
            '<button type="button" class="btn ghost sm" data-amode="js" style="width:auto;padding:4px 9px;font-size:12px">▶ 交互预览(沙箱JS)</button>' +
            '<button type="button" class="btn ghost sm" data-amode="code" style="width:auto;padding:4px 9px;font-size:12px">📄 源码</button>' +
          '</div>' +
          '<span style="flex:1"></span>' +
          '<button type="button" class="btn ghost sm" id="agArtReload" style="width:auto;padding:4px 8px;font-size:12px" title="销毁并重建沙箱（可立即终止死循环脚本）">⏹ 停止/重载</button>' +
          '<button type="button" class="btn ghost sm" id="agArtDown" style="width:auto;padding:4px 8px;font-size:12px">⬇ 下载</button>' +
          '<button type="button" class="btn ghost sm" id="agArtFull" style="width:auto;padding:4px 8px;font-size:12px">⛶</button>' +
          '<button type="button" class="iconbtn" id="agArtClose" style="width:30px;height:30px">✕</button>' +
        '</div>' +
        '<div id="agArtNotice" style="padding:5px 12px;font-size:11.5px;color:var(--dim,#8497ac);background:var(--bg3,#161e2b);border-bottom:1px solid var(--line,#22303f)"></div>' +
        '<div id="agArtStage" style="flex:1;min-height:0;position:relative;background:#fff;overflow:hidden"></div>' +
      '</div>';
    document.body.appendChild(modalEl);

    modalEl.addEventListener('click', e => {
      if (e.target === modalEl) close();
    });
    document.addEventListener('keydown', e => {
      if (e.key === 'Escape' && modalEl && modalEl.style.display === 'flex') close();
    });
    modalEl.querySelector('#agArtClose').onclick = close;
    modalEl.querySelector('#agArtReload').onclick = () => renderStage();
    modalEl.querySelector('#agArtFull').onclick = () => {
      current.fullscreen = !current.fullscreen;
      const box = modalEl.querySelector('#agArtBox');
      box.style.width = current.fullscreen ? '100%' : 'min(980px,100%)';
      box.style.height = current.fullscreen ? 'calc(100dvh - 20px)' : 'min(86dvh,820px)';
    };
    modalEl.querySelector('#agArtDown').onclick = () => {
      const ext = current.lang === 'svg' ? 'svg' : 'html';
      const mime = current.lang === 'svg' ? 'image/svg+xml;charset=utf-8' : 'text/html;charset=utf-8';
      const blob = new Blob([current.code], { type: mime });
      const u = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = u;
      a.download = 'artifact-' + Date.now() + '.' + ext;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(u), 8000);
    };
    modalEl.querySelectorAll('[data-amode]').forEach(btn => {
      btn.onclick = () => {
        current.mode = btn.dataset.amode;
        renderStage();
      };
    });
    return modalEl;
  }

  function renderStage() {
    if (!modalEl) return;
    modalEl.querySelectorAll('[data-amode]').forEach(btn => {
      const on = btn.dataset.amode === current.mode;
      btn.style.background = on ? 'var(--acc,#4c9aff)' : '';
      btn.style.color = on ? '#04121f' : '';
      btn.style.borderColor = on ? 'var(--acc,#4c9aff)' : '';
    });
    const jsBtn = modalEl.querySelector('[data-amode="js"]');
    jsBtn.style.display = current.lang === 'svg' ? 'none' : '';

    const notice = modalEl.querySelector('#agArtNotice');
    const stage = modalEl.querySelector('#agArtStage');
    // 先彻底销毁旧 iframe（可立刻终止任何死循环脚本）
    stage.innerHTML = '';

    if (current.mode === 'code') {
      stage.style.background = 'var(--bg,#0a0d12)';
      notice.textContent = '源码视图 · 共 ' + current.code.length + ' 字符';
      const pre = document.createElement('pre');
      pre.style.cssText = 'margin:0;padding:12px;height:100%;overflow:auto;font-size:12.5px;line-height:1.55;color:var(--txt,#e7eef7);font-family:ui-monospace,Menlo,monospace;white-space:pre-wrap;word-break:break-word';
      pre.textContent = current.code;
      stage.appendChild(pre);
      return;
    }

    const allowJs = (current.mode === 'js' && current.lang !== 'svg');
    stage.style.background = '#ffffff';
    notice.textContent = allowJs
      ? '⚠️ 沙箱交互模式：已允许内联脚本运行，但严格隔离同源权限（无 allow-same-origin）且彻底阻断外网请求（connect-src none）。卡死点右上「停止/重载」。'
      : '🛡️ 安全隔离模式：已关闭 JavaScript、外网请求与父页面权限。如需交互效果可切换「交互预览」。';

    const frame = document.createElement('iframe');
    frame.style.cssText = 'width:100%;height:100%;border:0;display:block;background:#fff';
    frame.setAttribute('sandbox', allowJs ? 'allow-scripts' : '');
    frame.setAttribute('referrerpolicy', 'no-referrer');
    frame.srcdoc = buildSrcdoc(current.code, current.lang, allowJs);
    stage.appendChild(frame);
  }

  function open(code, lang, title) {
    ensureModal();
    current = {
      code: String(code || ''),
      lang: (lang === 'svg' ? 'svg' : 'html'),
      title: title || (lang === 'svg' ? 'SVG 图形预览' : 'HTML 作品隔离预览'),
      mode: 'safe',
      fullscreen: false,
    };
    modalEl.querySelector('#agArtTitle').textContent = current.title;
    modalEl.style.display = 'flex';
    renderStage();
  }

  function close() {
    if (!modalEl) return;
    const stage = modalEl.querySelector('#agArtStage');
    if (stage) stage.innerHTML = '';
    modalEl.style.display = 'none';
  }

  window.AgArtifact = { open, close, buildSrcdoc };
})();
