/**
 * Floating UI positioning primitive (Phase 5a).
 * Wraps `@floating-ui/dom` with flip/shift/offset/size middleware and iPad Safari
 * visualViewport soft-keyboard boundary protection plus origin-aware transform-origin.
 */
import { autoUpdate, computePosition, flip, offset, shift, size } from '@floating-ui/dom';

function getViewportBoundary() {
  const vv = typeof window !== 'undefined' ? window.visualViewport : null;
  if (vv && vv.width > 0 && vv.height > 0) {
    return {
      x: vv.offsetLeft || 0,
      y: vv.offsetTop || 0,
      width: vv.width,
      height: vv.height,
    };
  }
  return {
    x: 0,
    y: 0,
    width: typeof window !== 'undefined' ? window.innerWidth : 1280,
    height: typeof window !== 'undefined' ? window.innerHeight : 800,
  };
}

export function placementToTransformOrigin(placement) {
  const p = String(placement || 'bottom-start');
  const [side, align] = p.split('-');
  if (side === 'top') {
    if (align === 'end') return 'bottom right';
    if (align === 'start') return 'bottom left';
    return 'bottom center';
  }
  if (side === 'bottom') {
    if (align === 'end') return 'top right';
    if (align === 'start') return 'top left';
    return 'top center';
  }
  if (side === 'left') {
    if (align === 'end') return 'right bottom';
    if (align === 'start') return 'right top';
    return 'right center';
  }
  if (side === 'right') {
    if (align === 'end') return 'left bottom';
    if (align === 'start') return 'left top';
    return 'left center';
  }
  return 'top center';
}

/**
 * Compute and apply viewport-safe fixed coordinates for a floating popover/menu.
 */
export async function positionFloating(referenceEl, floatingEl, opts) {
  if (!referenceEl || !floatingEl) return null;
  const o = opts || {};
  const pad = typeof o.padding === 'number' ? o.padding : 8;
  const gap = typeof o.offset === 'number' ? o.offset : 6;
  const boundary = getViewportBoundary();
  const middleware = [
    offset(gap),
    flip({
      padding: pad,
      boundary,
      fallbackAxisSideDirection: 'start',
    }),
    shift({
      padding: pad,
      boundary,
    }),
  ];
  if (o.constrainSize !== false) {
    middleware.push(size({
      padding: pad,
      boundary,
      apply({ availableWidth, availableHeight, elements }) {
        const maxH = Math.max(120, Math.floor(Math.min(availableHeight, o.maxHeight || 520)));
        const maxW = Math.max(180, Math.floor(Math.min(availableWidth, o.maxWidth || (boundary.width - pad * 2))));
        elements.floating.style.maxHeight = maxH + 'px';
        elements.floating.style.maxWidth = maxW + 'px';
      },
    }));
  }

  floatingEl.style.position = 'fixed';
  const res = await computePosition(referenceEl, floatingEl, {
    strategy: 'fixed',
    placement: o.placement || 'bottom-end',
    middleware,
  });

  // Final defensive clamp inside visualViewport (guards iPad Safari keyboard resize edges)
  const rect = floatingEl.getBoundingClientRect();
  const minX = boundary.x + pad;
  const maxX = Math.max(minX, boundary.x + boundary.width - rect.width - pad);
  const minY = boundary.y + pad;
  const maxY = Math.max(minY, boundary.y + boundary.height - rect.height - pad);
  const clampedX = Math.round(Math.min(Math.max(res.x, minX), maxX));
  const clampedY = Math.round(Math.min(Math.max(res.y, minY), maxY));

  floatingEl.style.left = clampedX + 'px';
  floatingEl.style.top = clampedY + 'px';
  floatingEl.style.right = 'auto';
  floatingEl.style.bottom = 'auto';
  floatingEl.dataset.placement = res.placement;
  floatingEl.style.setProperty('--transform-origin', placementToTransformOrigin(res.placement));
  return { x: clampedX, y: clampedY, placement: res.placement };
}

/**
 * Bind an interactive popover with Floating UI autoUpdate, visualViewport listeners,
 * Escape key dismissal, and outside-click dismissal.
 */
export function createFloatingPopover({
  trigger,
  popover,
  placement = 'bottom-end',
  offset: gap = 8,
  maxWidth = 360,
  maxHeight = 460,
  onOpen,
  onClose,
}) {
  let openState = false;
  let cleanupAuto = null;

  const update = () => {
    if (!openState || !trigger || !popover) return Promise.resolve(null);
    return positionFloating(trigger, popover, { placement, offset: gap, maxWidth, maxHeight });
  };

  const onViewportChange = () => { if (openState) update(); };

  const onDocClick = (e) => {
    if (!openState) return;
    if (popover.contains(e.target) || (trigger && trigger.contains(e.target))) return;
    close();
  };

  const onDocKey = (e) => {
    if (openState && e.key === 'Escape') {
      e.stopPropagation();
      close();
      if (trigger && typeof trigger.focus === 'function') trigger.focus();
    }
  };

  function open() {
    if (!popover || !trigger) return;
    if (openState) { update(); return; }
    openState = true;
    popover.classList.add('on');
    popover.setAttribute('aria-hidden', 'false');
    trigger.setAttribute('aria-expanded', 'true');
    if (typeof onOpen === 'function') onOpen();
    update();
    if (cleanupAuto) { try { cleanupAuto(); } catch (_) {} }
    cleanupAuto = autoUpdate(trigger, popover, () => { update(); });
    if (window.visualViewport) {
      window.visualViewport.addEventListener('resize', onViewportChange);
      window.visualViewport.addEventListener('scroll', onViewportChange);
    }
    setTimeout(() => {
      document.addEventListener('click', onDocClick);
      document.addEventListener('keydown', onDocKey);
    }, 0);
  }

  function close() {
    if (!openState) return;
    openState = false;
    if (popover) {
      popover.classList.remove('on');
      popover.setAttribute('aria-hidden', 'true');
    }
    if (trigger) trigger.setAttribute('aria-expanded', 'false');
    if (cleanupAuto) { try { cleanupAuto(); } catch (_) {} cleanupAuto = null; }
    if (window.visualViewport) {
      window.visualViewport.removeEventListener('resize', onViewportChange);
      window.visualViewport.removeEventListener('scroll', onViewportChange);
    }
    document.removeEventListener('click', onDocClick);
    document.removeEventListener('keydown', onDocKey);
    if (typeof onClose === 'function') onClose();
  }

  function toggle() {
    if (openState) close();
    else open();
  }

  function destroy() {
    close();
  }

  return { open, close, toggle, update, isOpen: () => openState, destroy };
}
