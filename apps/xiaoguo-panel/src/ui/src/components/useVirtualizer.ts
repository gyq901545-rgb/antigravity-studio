import {
  Virtualizer,
  elementScroll,
  observeElementOffset,
  observeElementRect,
  type VirtualItem,
} from '@tanstack/virtual-core';
import { useEffect, useRef, useState } from 'preact/hooks';

export interface UseVirtualRowsOptions {
  count: number;
  getScrollElement: () => HTMLElement | null;
  estimateSize: () => number;
  overscan?: number;
}

/** Lightweight native Preact wrapper around `@tanstack/virtual-core`. */
export function useVirtualRows(opts: UseVirtualRowsOptions): {
  virtualItems: VirtualItem[];
  totalSize: number;
} {
  const [, setTick] = useState(0);
  const optsRef = useRef(opts);
  optsRef.current = opts;

  const instanceRef = useRef<Virtualizer<HTMLElement, Element> | null>(null);
  if (!instanceRef.current) {
    instanceRef.current = new Virtualizer<HTMLElement, Element>({
      count: opts.count,
      getScrollElement: () => optsRef.current.getScrollElement(),
      estimateSize: () => optsRef.current.estimateSize(),
      overscan: opts.overscan ?? 8,
      observeElementRect,
      observeElementOffset,
      scrollToFn: elementScroll,
      onChange: () => setTick((t) => (t + 1) & 0x7fffffff),
    });
  }

  const inst = instanceRef.current;
  inst.setOptions({
    ...inst.options,
    count: opts.count,
    estimateSize: () => optsRef.current.estimateSize(),
    overscan: opts.overscan ?? 8,
  });

  useEffect(() => {
    const cleanup = inst._didMount();
    inst._willUpdate();
    return cleanup;
  }, [inst]);

  inst._willUpdate();

  return {
    virtualItems: inst.getVirtualItems(),
    totalSize: inst.getTotalSize(),
  };
}
