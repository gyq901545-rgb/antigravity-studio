/**
 * Tree-shaken Lucide SVG icon helpers (Phase 5a).
 * Strictly uses named imports from `lucide` (NEVER `import * as lucide`)
 * so esbuild bundles only the icons actually referenced by the UI.
 */
import {
  Activity,
  AlertCircle,
  ArrowDown,
  ArrowLeftRight,
  BarChart3,
  Bot,
  Brain,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Code2,
  Copy,
  Cpu,
  Download,
  Edit3,
  ExternalLink,
  FileCode,
  FileDiff,
  Folder,
  FolderOpen,
  GitBranch,
  Globe,
  Image as ImageIcon,
  Layers,
  Loader2,
  Lock,
  Maximize2,
  Menu,
  Minimize2,
  Monitor,
  Moon,
  MoreHorizontal,
  Palette,
  PanelRight,
  PanelRightOpen,
  Pin,
  Plus,
  RefreshCw,
  RotateCcw,
  Scale,
  Search,
  Send,
  Shield,
  SlidersHorizontal,
  Sparkles,
  Square,
  Sun,
  Tag,
  Terminal,
  Trash2,
  Upload,
  Wrench,
  X,
  Zap,
  ZoomIn,
  ZoomOut,
} from 'lucide';

export const ICONS = {
  activity: Activity,
  alertCircle: AlertCircle,
  arrowDown: ArrowDown,
  arrowLeftRight: ArrowLeftRight,
  barChart: BarChart3,
  bot: Bot,
  brain: Brain,
  check: Check,
  checkCircle: CheckCircle2,
  chevronDown: ChevronDown,
  chevronRight: ChevronRight,
  clock: Clock,
  code: Code2,
  copy: Copy,
  cpu: Cpu,
  download: Download,
  edit: Edit3,
  externalLink: ExternalLink,
  fileCode: FileCode,
  fileDiff: FileDiff,
  folder: Folder,
  folderOpen: FolderOpen,
  gitBranch: GitBranch,
  globe: Globe,
  image: ImageIcon,
  layers: Layers,
  loader: Loader2,
  lock: Lock,
  maximize: Maximize2,
  menu: Menu,
  minimize: Minimize2,
  monitor: Monitor,
  moon: Moon,
  more: MoreHorizontal,
  palette: Palette,
  panelRight: PanelRight,
  panelRightOpen: PanelRightOpen,
  pin: Pin,
  plus: Plus,
  refresh: RefreshCw,
  rotateCcw: RotateCcw,
  scale: Scale,
  search: Search,
  send: Send,
  shield: Shield,
  sliders: SlidersHorizontal,
  sparkles: Sparkles,
  square: Square,
  sun: Sun,
  tag: Tag,
  terminal: Terminal,
  trash: Trash2,
  upload: Upload,
  wrench: Wrench,
  x: X,
  zap: Zap,
  zoomIn: ZoomIn,
  zoomOut: ZoomOut,
};

function escAttr(v) {
  return String(v == null ? '' : v)
    .replace(/&/g, '&amp;')
    .replace(/"/g, '&quot;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

/**
 * Render a tree-shaken Lucide IconNode (array of [tag, attrs]) into an inline SVG string.
 */
export function iconSvg(nameOrNode, opts) {
  const node = typeof nameOrNode === 'string' ? ICONS[nameOrNode] : nameOrNode;
  if (!Array.isArray(node)) return '';
  const o = opts || {};
  const size = Number(o.size) || 15;
  const strokeWidth = Number(o.strokeWidth) || 1.8;
  const cls = o.cls ? ('st-ico ' + o.cls) : 'st-ico';
  const body = node.map(([tag, attrs]) => {
    const a = Object.entries(attrs || {})
      .map(([k, v]) => k + '="' + escAttr(v) + '"')
      .join(' ');
    return '<' + tag + (a ? ' ' + a : '') + '/>';
  }).join('');
  return '<svg class="' + escAttr(cls) + '" viewBox="0 0 24 24" width="' + size +
    '" height="' + size + '" stroke="currentColor" stroke-width="' + strokeWidth +
    '" stroke-linecap="round" stroke-linejoin="round" fill="none" aria-hidden="true">' +
    body + '</svg>';
}

export const THINK_ICON_PRESETS = [
  { id: 'orbit', name: '反重力星轨', desc: '星轨流光公转' },
  { id: 'star', name: '灵感四芒星', desc: '双星轻柔微闪' },
  { id: 'bubbles', name: '思绪云泡', desc: '轻盈气泡浮起' },
];

export function normalizeThinkIconStyle(raw) {
  const s = String(raw || 'orbit').trim().toLowerCase();
  return (s === 'star' || s === 'bubbles' || s === 'orbit') ? s : 'orbit';
}

/**
 * Render custom crisp 20x20 SVG icon for the Thinking Capsule (orbit / star / bubbles).
 * Pure CSS GPU-composited transforms animate smoothly at native display refresh rate (60/90/120/144Hz).
 */
export function thinkIconSvg(style, opts) {
  const st = normalizeThinkIconStyle(style);
  const o = opts || {};
  const size = Number(o.size) || 15;
  const cls = 'tk-svg tk-svg-' + st + (o.cls ? (' ' + o.cls) : '');
  if (st === 'star') {
    return '<svg class="' + escAttr(cls) + '" viewBox="0 0 20 20" width="' + size + '" height="' + size + '" fill="none" aria-hidden="true">' +
      '<path class="tk-star-main" d="M8.8 3.6 Q9.5 10.1 16.0 10.8 Q9.5 11.5 8.8 18.0 Q8.1 11.5 1.6 10.8 Q8.1 10.1 8.8 3.6 Z" fill="currentColor"/>' +
      '<path class="tk-star-sub" d="M15.6 1.8 Q15.9 4.1 18.2 4.4 Q15.9 4.7 15.6 7.0 Q15.3 4.7 13.0 4.4 Q15.3 4.1 15.6 1.8 Z" fill="currentColor"/>' +
    '</svg>';
  }
  if (st === 'bubbles') {
    return '<svg class="' + escAttr(cls) + '" viewBox="0 0 20 20" width="' + size + '" height="' + size + '" fill="none" aria-hidden="true">' +
      '<circle class="tk-bub-1" cx="4.0" cy="15.8" r="1.45" fill="currentColor" fill-opacity="0.72"/>' +
      '<circle class="tk-bub-2" cx="7.9" cy="12.2" r="2.25" fill="currentColor" fill-opacity="0.88"/>' +
      '<g class="tk-bub-3">' +
        '<circle cx="13.4" cy="7.3" r="4.15" fill="currentColor" fill-opacity="0.18" stroke="currentColor" stroke-width="1.45"/>' +
        '<circle cx="12.0" cy="6.0" r="0.95" fill="currentColor" fill-opacity="0.88"/>' +
      '</g>' +
    '</svg>';
  }
  // default: 'orbit' (Antigravity Orbit)
  return '<svg class="' + escAttr(cls) + '" viewBox="0 0 20 20" width="' + size + '" height="' + size + '" fill="none" aria-hidden="true">' +
    '<ellipse class="tk-orb-ring" cx="10" cy="10" rx="7.6" ry="3.3" transform="rotate(-28 10 10)" stroke="currentColor" stroke-width="1.3" stroke-opacity="0.32"/>' +
    '<ellipse class="tk-orb-comet" cx="10" cy="10" rx="7.6" ry="3.3" transform="rotate(-28 10 10)" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-dasharray="10 26" stroke-dashoffset="0"/>' +
    '<circle class="tk-orb-core" cx="10" cy="10" r="2.25" fill="currentColor"/>' +
  '</svg>';
}

/**
 * Normalize topbar, sidebar, quota and utility chrome controls to crisp Lucide SVGs.
 * Preserves existing element IDs and user-visible Chinese labels for test compatibility.
 */
export function applyChromeIcons() {
  const replacements = [
    ['menuBtn', iconSvg('menu', { size: 16 })],
    ['settingsBtn', iconSvg('sliders', { size: 14 })],
    ['newBtn', iconSvg('plus', { size: 15 }) + '<span>新建对话</span>'],
    ['newWtBtn', iconSvg('gitBranch', { size: 14 }) + '<span>隔离</span>'],
    ['wbBtn', iconSvg('bot', { size: 14 }) + '<span>智体</span>'],
    ['cmdBtn', iconSvg('terminal', { size: 14 }) + '<span>命令</span>'],
    ['treeBtn', iconSvg('folderOpen', { size: 14 }) + '<span>文件</span>'],
    ['usageBtn', iconSvg('barChart', { size: 14 }) + '<span>用量</span>'],
    ['jobBtn', iconSvg('cpu', { size: 14 }) + '<span>任务</span><span id="jobDot"></span>'],
    ['taskBtn', iconSvg('clock', { size: 14 }) + '<span>定时</span>'],
    ['accountQuotaBtn', iconSvg('activity', { size: 15 }) + '<span>账号额度总览</span>'],
    ['tpsBtn', iconSvg('zap', { size: 15 }) + '<span>TPS 看板</span>'],
    ['relayBtn', iconSvg('arrowLeftRight', { size: 14 }) + '<span>中转站网关</span>'],
    ['wbTopBtn', iconSvg('bot', { size: 16 })],
    ['tpsTopBtn', iconSvg('zap', { size: 16 })],
    ['paletteTopBtn', iconSvg('palette', { size: 16 })],
    ['attachBtn', iconSvg('plus', { size: 16 })],
    ['send', iconSvg('send', { size: 14 }) + '<span>发送</span>'],
    ['stop', iconSvg('square', { size: 13 }) + '<span>停</span>'],
    ['toBot', iconSvg('arrowDown', { size: 16 })],
  ];
  for (const [id, html] of replacements) {
    const el = document.getElementById(id);
    if (el) el.innerHTML = html;
  }
  const sIc = document.querySelector('#searchBox .ic');
  if (sIc) sIc.innerHTML = iconSvg('search', { size: 14 });
}
