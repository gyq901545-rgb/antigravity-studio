import { render } from 'preact';
import type { FilterState, MountHandle, MountOptions } from './api/types';
import { App } from './app/App';
import { PanelStore } from './store/panel-store';
import compiledCss from './styles/app.css?inline';

type HostElement = HTMLElement & {
  __xiaoguoMounted?: boolean;
  __xiaoguoApi?: MountHandle;
};

const activeMounts = new WeakMap<HTMLElement, MountHandle>();

/**
 * Extract top-level `@property` rules from compiled Tailwind CSS v4.
 * Browsers only register `@property` descriptors on the document scope (not inside ShadowRoot),
 * so we hoist them into `document` with reference counting and clean up when the last mount unmounts.
 */
export function splitPropertyRules(css: string): { propertyCss: string; shadowCss: string } {
  const props: string[] = [];
  const rest: string[] = [];
  const re = /@property\s+[^{]+\{/g;
  let cursor = 0;
  let match: RegExpExecArray | null;

  while ((match = re.exec(css)) !== null) {
    const start = match.index;
    let braceIdx = css.indexOf('{', start);
    if (braceIdx === -1) break;
    let depth = 0;
    let end = braceIdx;
    for (; end < css.length; end++) {
      const ch = css[end];
      if (ch === '{') depth++;
      else if (ch === '}') {
        depth--;
        if (depth === 0) {
          end++;
          break;
        }
      }
    }
    if (start > cursor) rest.push(css.slice(cursor, start));
    props.push(css.slice(start, end));
    cursor = end;
    re.lastIndex = end;
  }

  if (cursor < css.length) rest.push(css.slice(cursor));
  return { propertyCss: props.join('\n'), shadowCss: rest.join('') };
}

const SPLIT_CSS = splitPropertyRules(compiledCss);

let sharedShadowSheet: CSSStyleSheet | null = null;
let globalPropRefCount = 0;
let globalPropSheet: CSSStyleSheet | null = null;
let globalPropStyleEl: HTMLStyleElement | null = null;

function supportsAdoptedStyleSheets(target: Document | ShadowRoot): boolean {
  return (
    typeof CSSStyleSheet !== 'undefined'
    && typeof CSSStyleSheet.prototype.replaceSync === 'function'
    && 'adoptedStyleSheets' in target
    && Array.isArray(target.adoptedStyleSheets)
  );
}

function acquireGlobalPropertySheet(doc: Document, propertyCss: string): () => void {
  if (!propertyCss.trim()) return () => {};

  if (globalPropRefCount === 0) {
    if (supportsAdoptedStyleSheets(doc)) {
      const sheet = new CSSStyleSheet();
      sheet.replaceSync(propertyCss);
      globalPropSheet = sheet;
      doc.adoptedStyleSheets = [...doc.adoptedStyleSheets, sheet];
    } else if (doc.head) {
      const style = doc.createElement('style');
      style.setAttribute('data-xiaoguo-props', '1');
      style.textContent = propertyCss;
      doc.head.appendChild(style);
      globalPropStyleEl = style;
    }
  }
  globalPropRefCount += 1;

  let released = false;
  return () => {
    if (released) return;
    released = true;
    globalPropRefCount = Math.max(0, globalPropRefCount - 1);
    if (globalPropRefCount > 0) return;

    if (globalPropSheet && supportsAdoptedStyleSheets(doc)) {
      doc.adoptedStyleSheets = doc.adoptedStyleSheets.filter((s) => s !== globalPropSheet);
      globalPropSheet = null;
    }
    if (globalPropStyleEl) {
      globalPropStyleEl.remove();
      globalPropStyleEl = null;
    }
  };
}

function applyStylesToShadow(shadow: ShadowRoot): void {
  if (supportsAdoptedStyleSheets(shadow)) {
    if (!sharedShadowSheet) {
      sharedShadowSheet = new CSSStyleSheet();
      sharedShadowSheet.replaceSync(SPLIT_CSS.shadowCss);
    }
    if (!shadow.adoptedStyleSheets.includes(sharedShadowSheet)) {
      shadow.adoptedStyleSheets = [...shadow.adoptedStyleSheets, sharedShadowSheet];
    }
    return;
  }
  if (!shadow.querySelector('style[data-xiaoguo-style]')) {
    const style = document.createElement('style');
    style.setAttribute('data-xiaoguo-style', '1');
    style.textContent = SPLIT_CSS.shadowCss;
    shadow.appendChild(style);
  }
}

/**
 * Unified Shadow DOM mount entrypoint shared by both standalone mode and antigravity-web modal embed mode.
 * Zero module-level instance singletons: concurrent mounts stay strictly isolated and clean up via WeakMap + refcount.
 */
export function mountXiaoguoPanel(hostEl: HTMLElement, opts: MountOptions = {}): MountHandle {
  const host = hostEl as HostElement;

  const existing = activeMounts.get(host) || host.__xiaoguoApi;
  if (existing) {
    try {
      existing.destroy();
    } catch {
      // ignore teardown errors
    }
  }

  host.textContent = '';
  const shadow = host.shadowRoot || host.attachShadow({ mode: 'open' });
  const releaseProps = acquireGlobalPropertySheet(host.ownerDocument || document, SPLIT_CSS.propertyCss);
  applyStylesToShadow(shadow);

  let mountNode = shadow.querySelector<HTMLDivElement>('div[data-xiaoguo-mount]');
  if (!mountNode) {
    mountNode = document.createElement('div');
    mountNode.setAttribute('data-xiaoguo-mount', '1');
    mountNode.style.width = '100%';
    mountNode.style.height = '100%';
    shadow.appendChild(mountNode);
  }

  const store = new PanelStore(shadow, opts);
  render(<App store={store} />, mountNode);
  store.start();

  let destroyed = false;
  const handle: MountHandle = {
    refresh() {
      if (!destroyed) void store.refreshSummary(false);
    },
    setFilters(patch: Partial<FilterState>) {
      if (!destroyed) store.setFilters(patch);
    },
    destroy() {
      if (destroyed) return;
      destroyed = true;
      store.destroy();
      if (mountNode) render(null, mountNode);
      releaseProps();
      activeMounts.delete(host);
      delete host.__xiaoguoMounted;
      delete host.__xiaoguoApi;
    },
  };

  activeMounts.set(host, handle);
  host.__xiaoguoMounted = true;
  host.__xiaoguoApi = handle;
  return handle;
}
