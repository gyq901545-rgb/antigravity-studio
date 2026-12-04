/**
 * Freeze-block + 15fps active-tail Markdown & KaTeX renderer.
 * Prevents iPad Safari frame drops and scroll jumps during long streaming outputs.
 */

const _frozenCache = new Map();
const MAX_CACHE = 400;

function renderRawHtml(text) {
  if (!text) return '';
  if (typeof window.renderMathMarkdown === 'function') {
    try {
      return window.renderMathMarkdown(text);
    } catch (_e) {}
  }
  if (typeof window.markdownit === 'function') {
    if (!window.__v2Md) {
      window.__v2Md = window.markdownit({ html: false, linkify: true, breaks: true });
    }
    return window.__v2Md.render(text);
  }
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/\n/g, '<br/>');
}

export function renderCachedBlock(blockText) {
  const hit = _frozenCache.get(blockText);
  if (hit !== undefined) return hit;
  const html = renderRawHtml(blockText);
  if (_frozenCache.size >= MAX_CACHE) {
    const firstKey = _frozenCache.keys().next().value;
    if (firstKey !== undefined) _frozenCache.delete(firstKey);
  }
  _frozenCache.set(blockText, html);
  return html;
}

/**
 * Split streaming markdown into closed frozen blocks (never re-parsed)
 * and a small active tail (<300 chars or last open fence).
 */
export function splitFrozenAndTail(fullText) {
  if (!fullText) return { frozen: [], tail: '' };
  const lines = fullText.split('\n');
  const frozen = [];
  let buf = [];
  let inFence = false;
  let fenceChar = '';
  let inMath = false;

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const trimmed = line.trim();
    if (!inFence && (trimmed.startsWith('```') || trimmed.startsWith('~~~'))) {
      inFence = true;
      fenceChar = trimmed.slice(0, 3);
      buf.push(line);
      continue;
    }
    if (inFence) {
      buf.push(line);
      if (trimmed.startsWith(fenceChar)) {
        inFence = false;
        fenceChar = '';
      }
      continue;
    }
    if (trimmed === '$$') {
      inMath = !inMath;
      buf.push(line);
      continue;
    }
    if (!inMath && trimmed === '' && buf.length > 0 && i < lines.length - 1) {
      frozen.push(buf.join('\n'));
      buf = [];
    } else {
      buf.push(line);
    }
  }
  return { frozen, tail: buf.join('\n') };
}

export function renderMarkdownFull(text) {
  return renderCachedBlock(text || '');
}
