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
