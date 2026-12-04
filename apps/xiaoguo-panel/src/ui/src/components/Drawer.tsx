import type { ComponentChildren } from 'preact';
import { useEffect, useRef } from 'preact/hooks';
import { X } from 'lucide-preact';

export interface DrawerProps {
  open: boolean;
  title: string;
  subtitle?: string;
  onClose: () => void;
  headerExtra?: ComponentChildren;
  children: ComponentChildren;
}

/**
 * Contained slide-over drawer (`position: absolute` inside `.xg-root`), so it never escapes
 * an embedded host modal. Supports Escape close, backdrop click, and focus restoration.
 */
export function Drawer({ open, title, subtitle, onClose, headerExtra, children }: DrawerProps) {
  const panelRef = useRef<HTMLDivElement | null>(null);
  const prevFocusRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const root = panelRef.current?.getRootNode();
    const active = root && 'activeElement' in root ? (root as ShadowRoot | Document).activeElement : document.activeElement;
    prevFocusRef.current = active instanceof HTMLElement ? active : null;
    panelRef.current?.focus();

    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') {
        ev.stopPropagation();
        onClose();
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => {
      window.removeEventListener('keydown', onKey, true);
      prevFocusRef.current?.focus?.();
    };
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      style={{
        position: 'absolute',
        inset: 0,
        zIndex: 45,
        display: 'flex',
        justifyContent: 'flex-end',
        background: 'var(--xg-scrim)',
      }}
      onClick={(ev) => {
        if (ev.target === ev.currentTarget) onClose();
      }}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        tabIndex={-1}
        class="xg-drawer-panel flex flex-col"
        style={{
          width: 'min(760px, 94%)',
          height: '100%',
          background: 'var(--xg-surface)',
          borderLeft: '1px solid var(--xg-border-strong)',
          boxShadow: 'var(--xg-shadow-lg)',
          outline: 'none',
        }}
      >
        <div
          class="flex items-start justify-between gap-3 shrink-0"
          style={{
            padding: '14px 18px',
            borderBottom: '1px solid var(--xg-border)',
          }}
        >
          <div class="min-w-0 flex-1">
            <h2
              style={{
                margin: 0,
                fontSize: '16px',
                fontWeight: 650,
                color: 'var(--xg-fg)',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
              title={title}
            >
              {title}
            </h2>
            {subtitle && (
              <div
                class="xg-num"
                style={{
                  marginTop: '3px',
                  fontSize: 'var(--xg-text-meta)',
                  color: 'var(--xg-fg-muted)',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {subtitle}
              </div>
            )}
          </div>
          <div class="flex items-center gap-2 shrink-0">
            {headerExtra}
            <button type="button" class="xg-btn xg-btn-ghost" onClick={onClose} aria-label="关闭详情抽屉">
              <X size={16} />
              <span>关闭</span>
            </button>
          </div>
        </div>
        <div class="xg-scroll flex-1 overflow-y-auto" style={{ padding: '16px 18px' }}>
          {children}
        </div>
      </div>
    </div>
  );
}
