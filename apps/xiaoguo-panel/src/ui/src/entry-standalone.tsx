import { mountXiaoguoPanel } from './mount';

const rootEl = document.getElementById('app');
if (rootEl) {
  const sp = new URLSearchParams(window.location.search);
  const isEmbedIframe = sp.get('embed') === '1';
  mountXiaoguoPanel(rootEl, {
    apiBase: './',
    embed: isEmbedIframe,
    onClose: isEmbedIframe
      ? () => {
          try {
            window.parent?.postMessage({ type: 'xiaoguo-close' }, window.location.origin);
          } catch {
            // ignore cross-origin parent
          }
        }
      : undefined,
  });
}
