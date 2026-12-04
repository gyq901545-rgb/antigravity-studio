import { useEffect, useRef, useState } from 'preact/hooks';
import type { ECharts, EChartsCoreOption } from './echarts-core';

type EChartsModule = typeof import('./echarts-core');

let echartsPromise: Promise<EChartsModule> | null = null;
function loadECharts(): Promise<EChartsModule> {
  if (!echartsPromise) echartsPromise = import('./echarts-core');
  return echartsPromise;
}

export interface EChartProps {
  option: EChartsCoreOption;
  height?: number | string;
  connectGroup?: string;
  onPointClick?: (params: unknown) => void;
  ariaLabel?: string;
  className?: string;
}

export function EChart({ option, height = 240, connectGroup, onPointClick, ariaLabel, className }: EChartProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const instRef = useRef<ECharts | null>(null);
  const clickRef = useRef(onPointClick);
  clickRef.current = onPointClick;
  const [ready, setReady] = useState(false);

  useEffect(() => {
    let alive = true;
    let ro: ResizeObserver | null = null;
    const el = hostRef.current;
    if (!el) return;

    void loadECharts().then(({ echarts }) => {
      if (!alive || !hostRef.current) return;
      const chart = echarts.init(hostRef.current, undefined, { renderer: 'canvas' });
      instRef.current = chart;
      if (connectGroup) {
        chart.group = connectGroup;
        echarts.connect(connectGroup);
      }
      chart.on('click', (params: unknown) => {
        clickRef.current?.(params);
      });
      setReady(true);

      if (typeof ResizeObserver !== 'undefined') {
        ro = new ResizeObserver(() => {
          if (instRef.current && hostRef.current && hostRef.current.clientWidth > 0) {
            instRef.current.resize();
          }
        });
        ro.observe(hostRef.current);
      }
    });

    return () => {
      alive = false;
      ro?.disconnect();
      if (instRef.current) {
        instRef.current.dispose();
        instRef.current = null;
      }
    };
  }, [connectGroup]);

  useEffect(() => {
    if (!ready || !instRef.current) return;
    instRef.current.setOption(option, { notMerge: true, lazyUpdate: true });
  }, [ready, option]);

  const styleHeight = typeof height === 'number' ? `${height}px` : height;

  return (
    <div
      ref={hostRef}
      role="img"
      aria-label={ariaLabel}
      class={className}
      style={{ width: '100%', height: styleHeight, position: 'relative' }}
    >
      {!ready && <div class="xg-skel" style={{ width: '100%', height: '100%' }} />}
    </div>
  );
}
