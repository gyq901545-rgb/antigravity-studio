/** Colorblind-safe 8-color chart palette consistent across dark & light themes. */
export const SERIES_PALETTE = [
  '#14b8a6', // signal teal (accent)
  '#38bdf8', // cool sky blue (official)
  '#f59e0b', // warm amber (relay)
  '#f43f5e', // coral red
  '#a78bfa', // soft violet
  '#84cc16', // lime green
  '#fb923c', // orange
  '#ec4899', // magenta
] as const;

export interface ChartThemeTokens {
  fg: string;
  fgMuted: string;
  grid: string;
  axis: string;
  tooltipBg: string;
  tooltipBorder: string;
  tooltipText: string;
  accent: string;
  official: string;
  relay: string;
  good: string;
  warn: string;
  danger: string;
  heatmapStops: string[];
}

export function getChartTheme(theme: 'dark' | 'light'): ChartThemeTokens {
  if (theme === 'light') {
    return {
      fg: '#0f172a',
      fgMuted: '#5b697c',
      grid: 'rgba(15, 23, 42, 0.08)',
      axis: 'rgba(15, 23, 42, 0.16)',
      tooltipBg: 'rgba(255, 255, 255, 0.96)',
      tooltipBorder: 'rgba(15, 23, 42, 0.14)',
      tooltipText: '#0f172a',
      accent: '#0d9488',
      official: '#0284c7',
      relay: '#d97706',
      good: '#16a34a',
      warn: '#d97706',
      danger: '#dc2626',
      heatmapStops: ['#edf2f7', '#99f6e4', '#2dd4bf', '#0d9488', '#115e59'],
    };
  }
  return {
    fg: '#eef2f7',
    fgMuted: '#8a99ad',
    grid: 'rgba(226, 232, 240, 0.07)',
    axis: 'rgba(226, 232, 240, 0.15)',
    tooltipBg: 'rgba(17, 22, 31, 0.96)',
    tooltipBorder: 'rgba(226, 232, 240, 0.16)',
    tooltipText: '#eef2f7',
    accent: '#14b8a6',
    official: '#38bdf8',
    relay: '#f59e0b',
    good: '#22c55e',
    warn: '#f59e0b',
    danger: '#ef4444',
    heatmapStops: ['#161d28', '#115e59', '#0f766e', '#14b8a6', '#5eead4'],
  };
}
