/**
 * Theme & Palette Studio module (Phase 5a ESM).
 * - Visual Theme Palette Drawer with 15 real-preview open-source themes (dark/light groups)
 * - Day/Night dual binding (themeMode: manual/auto/light/dark + dayTheme + nightTheme)
 * - OKLCH infinite accent engine (12 curated balls + 0-360 deg perceptually uniform hue slider)
 * - <3KB self-written 128x128 offscreen Canvas Material You quantizer -> OKLCH dark/light deriver
 * - Bilateral custom avatars/names (user + AI + per-model/per-tag avatars + circle/rounded shape)
 * - Anti-jank fixed wallpaper layer (5%-35% opacity, 0-24px blur, heavy-blur backdrop degradation)
 * - Non-blocking corner/welcome companion mascot (pointer-events: none)
 * - Canonical /uploads/... path resolution (anti-double-prefix) & incremental /api/settings patch sync
 */
import { getBasePrefix, getToken, hdrs } from '../core/api-auth.js';
import { $, bus, esc, toast } from '../core/dom-events.js';
import { iconSvg, THINK_ICON_PRESETS, normalizeThinkIconStyle, thinkIconSvg } from '../core/icons.js';
import { CFG, store } from '../core/store.js';
import { prepareImageForUpload, uploadRawBinary } from './composer.js';
import { openMascotBeautifier } from './mascot-studio.js';

export const THEME_CATALOG = [
  { id: 'dark', name: '暗夜 Obsidian', group: 'dark', bg: '#0a0d14', side: '#0c1018', card: '#171d2b', text: '#edf0f7', acc: '#6e7bf2' },
  { id: 'midnight', name: '极夜蓝 Midnight', group: 'dark', bg: '#070b14', side: '#090e1a', card: '#131d32', text: '#e6eefc', acc: '#5b9bff' },
  { id: 'forest', name: '松石绿 Forest', group: 'dark', bg: '#08100e', side: '#0a1411', card: '#152520', text: '#e6f4f0', acc: '#2ec492' },
  { id: 'sunset', name: '暮光金 Sunset', group: 'dark', bg: '#110c0f', side: '#140e12', card: '#241a21', text: '#f5eee9', acc: '#e59352' },
  { id: 'catppuccin-mocha', name: 'Catppuccin Mocha', group: 'dark', bg: '#1e1e2e', side: '#181825', card: '#313244', text: '#cdd6f4', acc: '#cba6f7' },
  { id: 'nord', name: 'Nord 冰川', group: 'dark', bg: '#2e3440', side: '#272c36', card: '#3b4252', text: '#eceff4', acc: '#88c0d0' },
  { id: 'tokyo-night', name: 'Tokyo Night', group: 'dark', bg: '#1a1b26', side: '#16161e', card: '#24283b', text: '#c0caf5', acc: '#7aa2f7' },
  { id: 'gruvbox-dark', name: 'Gruvbox Dark', group: 'dark', bg: '#282828', side: '#1d2021', card: '#3c3836', text: '#ebdbb2', acc: '#fabd2f' },
  { id: 'rose-pine', name: 'Rosé Pine', group: 'dark', bg: '#191724', side: '#15131f', card: '#26233a', text: '#e0def4', acc: '#ebbcba' },
  { id: 'kanagawa', name: 'Kanagawa 神奈川', group: 'dark', bg: '#1f1f28', side: '#181820', card: '#2a2a37', text: '#dcd7ba', acc: '#7e9cd8' },
  { id: 'light', name: '白瓷日间 Porcelain', group: 'light', bg: '#f6f7fb', side: '#f0f2f8', card: '#ffffff', text: '#121826', acc: '#4f5de8' },
  { id: 'warm-paper', name: 'Warm Paper 护眼纸', group: 'light', bg: '#f7f5f0', side: '#f1eee6', card: '#fbfaf6', text: '#2b2b2b', acc: '#3b6ea5' },
  { id: 'catppuccin-latte', name: 'Catppuccin Latte', group: 'light', bg: '#eff1f5', side: '#e6e9ef', card: '#f8f9fc', text: '#4c4f69', acc: '#8839ef' },
  { id: 'rose-pine-dawn', name: 'Rosé Pine Dawn', group: 'light', bg: '#faf4ed', side: '#f4ede8', card: '#fffaf3', text: '#575279', acc: '#907aa9' },
  { id: 'solarized-light', name: 'Solarized Light', group: 'light', bg: '#fdf6e3', side: '#f5eedb', card: '#fffbf0', text: '#3a4c52', acc: '#268bd2' },
];

export const THEMES = THEME_CATALOG.map(t => [t.id, t.name, t.bg, t.card]);

const LIGHT_THEME_IDS = new Set(THEME_CATALOG.filter(t => t.group === 'light').map(t => t.id));

// 12 curated perceptually balanced accent presets
export const ACCENTS = [
  '#4c9aff', '#6e7bf2', '#a78bfa', '#e879f9',
  '#fb7185', '#ff8f6b', '#f59e0b', '#a3e635',
  '#34d399', '#2dd4bf', '#22d3ee', '#60a5fa',
];

export const MASCOT_PRESETS = [
  { id: 'black-cat', name: '黑猫', path: '/static/mascots/black-cat.png' },
  { id: 'silver-girl', name: '银发少女', path: '/static/mascots/silver-girl.png' },
  { id: 'shiba', name: '柴犬', path: '/static/mascots/shiba.png' },
  { id: 'catgirl', name: '猫娘', path: '/static/mascots/catgirl.png' },
  { id: 'pixel-cat', name: '像素猫', path: '/static/mascots/pixel-cat.png' },
];

export const SURFACE_SWATCHES = [
  '#1b2236', '#262038', '#172b28', '#2c221c',
  '#2d1d29', '#1e2a3a', '#f2f4fa', '#fbf7ef',
];

const THEME_CACHE_KEY = 'agy_theme_cache_v1';
const CUSTOM_VAR_KEYS = [
  '--bg', '--bg2', '--bg3', '--bg4', '--side-bg', '--code-bg',
  '--txt', '--dim', '--dim2', '--theme-acc', '--line', '--line2',
  '--glass', '--glass-strong',
];

let _lastPersistedSnapshot = null;
let _themeStudioInit = false;
let _activeCustomThemeApplied = false;

export function getThemes() { return THEMES; }
export function getThemeCatalog() { return THEME_CATALOG; }
export function getAccents() { return ACCENTS; }

/* ==========================================================================
   Canonical Upload Path & Anti-Double-Prefix Asset URL Resolver
   ========================================================================== */

export function normalizeCanonicalUploadPath(rawPath) {
  if (typeof rawPath !== 'string') return '';
  const s = rawPath.trim();
  if (!s) return '';
  if (/^(?:data:|blob:)/i.test(s)) return s;
  let p = s;
  if (/^https?:\/\//i.test(s)) {
    try {
      const u = new URL(s);
      p = u.pathname || '';
      if (!p.includes('/uploads/')) return s;
    } catch (_) {
      return s;
    }
  } else {
    p = s.split('?')[0].split('#')[0];
  }
  const base = getBasePrefix();
  if (base) {
    while (p.startsWith(base + '/')) {
      p = p.slice(base.length);
    }
  }
  const idx = p.indexOf('/uploads/');
  if (idx !== -1) {
    const rest = p.slice(idx + '/uploads/'.length).replace(/^\/+/, '');
    if (!rest || rest.includes('..')) return '';
    return '/uploads/' + rest.split('/').pop();
  }
  if (p.startsWith('uploads/')) {
    const rest = p.slice('uploads/'.length).replace(/^\/+/, '');
    if (!rest || rest.includes('..')) return '';
    return '/uploads/' + rest.split('/').pop();
  }
  const mIdx = p.indexOf('/static/mascots/');
  if (mIdx !== -1) {
    const rest = p.slice(mIdx + '/static/mascots/'.length).replace(/^\/+/, '');
    if (!rest || rest.includes('..')) return '';
    return '/static/mascots/' + rest.split('/').pop();
  }
  if (p.startsWith('static/mascots/')) {
    const rest = p.slice('static/mascots/'.length).replace(/^\/+/, '');
    if (!rest || rest.includes('..')) return '';
    return '/static/mascots/' + rest.split('/').pop();
  }
  return s;
}

export function resolveAssetUrl(rawPath) {
  const canonical = normalizeCanonicalUploadPath(rawPath);
  if (!canonical) return '';
  if (/^(?:https?:|data:|blob:)/i.test(canonical)) return canonical;
  if (canonical.startsWith('/static/mascots/')) {
    const base = getBasePrefix();
    return base ? (base + canonical) : canonical;
  }
  if (!canonical.startsWith('/uploads/')) return '';
  const base = getBasePrefix();
  const full = base ? (base + canonical) : canonical;
  const tok = getToken();
  if (!tok) return full;
  return full + (full.includes('?') ? '&' : '?') + 't=' + encodeURIComponent(tok);
}

/* ==========================================================================
   <3KB Offscreen 128x128 Canvas Material You Quantizer -> OKLCH Theme Deriver
   ========================================================================== */

function srgbToLinear(c) {
  const v = c / 255;
  return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
}

function linearToSrgb(v) {
  const clamped = Math.max(0, Math.min(1, v));
  const out = clamped <= 0.0031308 ? 12.92 * clamped : 1.055 * Math.pow(clamped, 1 / 2.4) - 0.055;
  return Math.round(Math.max(0, Math.min(255, out * 255)));
}

export function rgbToOklch(r, g, b) {
  const lr = srgbToLinear(r), lg = srgbToLinear(g), lb = srgbToLinear(b);
  const l_ = Math.cbrt(0.4122214708 * lr + 0.5363325363 * lg + 0.0514459929 * lb);
  const m_ = Math.cbrt(0.2119034982 * lr + 0.6806995451 * lg + 0.1073969566 * lb);
  const s_ = Math.cbrt(0.0883024619 * lr + 0.2817188376 * lg + 0.6299787005 * lb);
  const L = 0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_;
  const a = 1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_;
  const bb = 0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_;
  const C = Math.hypot(a, bb);
  let H = Math.atan2(bb, a) * (180 / Math.PI);
  if (H < 0) H += 360;
  return { l: +L.toFixed(4), c: +C.toFixed(4), h: +H.toFixed(1) };
}

export function oklchToHex(L, C, H) {
  const rad = (H * Math.PI) / 180;
  const a = C * Math.cos(rad);
  const b = C * Math.sin(rad);
  const l_ = L + 0.3963377774 * a + 0.2158037573 * b;
  const m_ = L - 0.1055613458 * a - 0.0638541728 * b;
  const s_ = L - 0.0894841775 * a - 1.2914855480 * b;
  const l3 = l_ * l_ * l_, m3 = m_ * m_ * m_, s3 = s_ * s_ * s_;
  const lr = +4.0767416621 * l3 - 3.3077115913 * m3 + 0.2309699292 * s3;
  const lg = -1.2684380046 * l3 + 2.6097574011 * m3 - 0.3413193965 * s3;
  const lb = -0.0041960863 * l3 - 0.7034186147 * m3 + 1.7076147010 * s3;
  const toHex = n => linearToSrgb(n).toString(16).padStart(2, '0');
  return '#' + toHex(lr) + toHex(lg) + toHex(lb);
}

/**
 * Quantize RGBA pixel buffer (from 128x128 offscreen canvas) into dominant vibrant RGB seed.
 */
export function quantizeRgbaPixels(data) {
  const bins = new Map();
  let fallbackR = 76, fallbackG = 154, fallbackB = 255, fallbackCount = 0;
  for (let i = 0; i < data.length; i += 4) {
    const a = data[i + 3];
    if (a < 96) continue;
    const r = data[i], g = data[i + 1], b = data[i + 2];
    const max = Math.max(r, g, b), min = Math.min(r, g, b);
    const sat = max === 0 ? 0 : (max - min) / max;
    const lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
    if (lum > 0.08 && lum < 0.94) {
      fallbackR += r; fallbackG += g; fallbackB += b; fallbackCount++;
    }
    const key = ((r >> 4) << 8) | ((g >> 4) << 4) | (b >> 4);
    let entry = bins.get(key);
    if (!entry) {
      entry = { r: 0, g: 0, b: 0, count: 0, satSum: 0, lumSum: 0 };
      bins.set(key, entry);
    }
    entry.r += r; entry.g += g; entry.b += b;
    entry.count += 1;
    entry.satSum += sat;
    entry.lumSum += lum;
  }
  let best = null, bestScore = -1;
  for (const entry of bins.values()) {
    const avgSat = entry.satSum / entry.count;
    const avgLum = entry.lumSum / entry.count;
    if (avgLum < 0.1 || avgLum > 0.93) continue;
    // Favor vivid subject tones while respecting area population
    const chromaBoost = Math.pow(avgSat + 0.08, 1.85);
    const midtoneBoost = 1 - Math.abs(avgLum - 0.54) * 0.9;
    const score = Math.sqrt(entry.count) * chromaBoost * Math.max(0.25, midtoneBoost);
    if (score > bestScore) {
      bestScore = score;
      best = entry;
    }
  }
  if (best && best.count > 0) {
    return {
      r: Math.round(best.r / best.count),
      g: Math.round(best.g / best.count),
      b: Math.round(best.b / best.count),
    };
  }
  if (fallbackCount > 0) {
    return {
      r: Math.round(fallbackR / fallbackCount),
      g: Math.round(fallbackG / fallbackCount),
      b: Math.round(fallbackB / fallbackCount),
    };
  }
  return { r: 76, g: 154, b: 255 };
}

/**
 * Derive a harmonious dark + light Material You theme pair from an RGB or OKLCH seed.
 */
export function deriveMaterialYouThemes(seed, name) {
  const ok = (seed && typeof seed.h === 'number')
    ? seed
    : rgbToOklch(seed.r ?? 76, seed.g ?? 154, seed.b ?? 255);
  const h = Number.isFinite(ok.h) ? ((ok.h % 360) + 360) % 360 : 250;
  const baseC = Math.max(0.06, Math.min(0.20, Number(ok.c) || 0.14));
  const darkAccC = Math.max(0.13, Math.min(0.19, baseC * 1.1));
  const lightAccC = Math.max(0.14, Math.min(0.20, baseC * 1.15));
  const surfDarkC = Math.min(0.024, baseC * 0.18);
  const surfLightC = Math.min(0.016, baseC * 0.12);

  const darkAcc = oklchToHex(0.73, darkAccC, h);
  const lightAcc = oklchToHex(0.54, lightAccC, h);
  const seedHex = oklchToHex(Math.max(0.45, Math.min(0.75, ok.l || 0.62)), darkAccC, h);
  const id = 'mu-' + Math.round(h) + '-' + Date.now().toString(36).slice(-4);

  return {
    id,
    name: String(name || ('取色 #' + Math.round(h) + '°')).slice(0, 28),
    seedHex,
    seedOklch: { l: ok.l, c: +baseC.toFixed(3), h: +h.toFixed(1) },
    createdAt: Date.now(),
    dark: {
      bg: oklchToHex(0.165, surfDarkC, h),
      bg2: oklchToHex(0.205, surfDarkC * 1.15, h),
      bg3: oklchToHex(0.245, surfDarkC * 1.25, h),
      bg4: oklchToHex(0.295, surfDarkC * 1.35, h),
      sideBg: oklchToHex(0.145, surfDarkC, h),
      codeBg: oklchToHex(0.135, surfDarkC * 0.9, h),
      txt: oklchToHex(0.945, surfDarkC * 0.55, h),
      dim: oklchToHex(0.745, surfDarkC * 1.0, h),
      dim2: oklchToHex(0.565, surfDarkC * 0.9, h),
      acc: darkAcc,
      line: 'rgba(232, 238, 248, 0.10)',
      line2: 'rgba(232, 238, 248, 0.18)',
      glass: 'color-mix(in oklch, ' + oklchToHex(0.18, surfDarkC, h) + ' 82%, transparent)',
      glassStrong: 'color-mix(in oklch, ' + oklchToHex(0.15, surfDarkC, h) + ' 93%, transparent)',
    },
    light: {
      bg: oklchToHex(0.972, surfLightC, h),
      bg2: oklchToHex(0.992, surfLightC * 0.6, h),
      bg3: oklchToHex(0.938, surfLightC * 1.25, h),
      bg4: oklchToHex(0.902, surfLightC * 1.4, h),
      sideBg: oklchToHex(0.952, surfLightC * 1.1, h),
      codeBg: oklchToHex(0.936, surfLightC * 1.15, h),
      txt: oklchToHex(0.215, surfLightC * 1.2, h),
      dim: oklchToHex(0.425, surfLightC * 1.1, h),
      dim2: oklchToHex(0.565, surfLightC * 0.95, h),
      acc: lightAcc,
      line: 'rgba(18, 24, 38, 0.10)',
      line2: 'rgba(18, 24, 38, 0.18)',
      glass: 'color-mix(in oklch, ' + oklchToHex(0.985, surfLightC, h) + ' 86%, transparent)',
      glassStrong: 'color-mix(in oklch, ' + oklchToHex(0.988, surfLightC, h) + ' 96%, transparent)',
    },
  };
}

/**
 * Extract a Material You dark/light theme pair from a local File/Blob using a 128x128 offscreen Canvas.
 * Zero CORS taint, target <20ms, gracefully returns { error } without throwing/blocking uploads.
 */
export async function extractMaterialYouFromFile(fileOrBlob, nameHint) {
  const t0 = typeof performance !== 'undefined' ? performance.now() : Date.now();
  try {
    if (!fileOrBlob) throw new Error('未提供图片文件');
    const SIZE = 128;
    let source = null;
    let revokeUrl = '';
    if (typeof createImageBitmap === 'function') {
      try {
        source = await createImageBitmap(fileOrBlob);
      } catch (_) {
        source = null;
      }
    }
    if (!source) {
      revokeUrl = URL.createObjectURL(fileOrBlob);
      source = await new Promise((resolve, reject) => {
        const img = new Image();
        img.onload = () => resolve(img);
        img.onerror = () => reject(new Error('图片解码失败'));
        img.src = revokeUrl;
      });
    }
    try {
      const canvas = (typeof OffscreenCanvas === 'function')
        ? new OffscreenCanvas(SIZE, SIZE)
        : Object.assign(document.createElement('canvas'), { width: SIZE, height: SIZE });
      const ctx = canvas.getContext('2d', { willReadFrequently: true });
      if (!ctx) throw new Error('Canvas 2D 不可用');
      ctx.clearRect(0, 0, SIZE, SIZE);
      ctx.drawImage(source, 0, 0, SIZE, SIZE);
      const imgData = ctx.getImageData(0, 0, SIZE, SIZE);
      const seedRgb = quantizeRgbaPixels(imgData.data);
      const label = nameHint || (fileOrBlob.name ? fileOrBlob.name.replace(/\.[^.]+$/, '') : '传图取色');
      const theme = deriveMaterialYouThemes(seedRgb, label);
      const elapsedMs = Math.round(((typeof performance !== 'undefined' ? performance.now() : Date.now()) - t0) * 10) / 10;
      return { ok: true, theme, seedRgb, elapsedMs };
    } finally {
      if (source && typeof source.close === 'function') { try { source.close(); } catch (_) {} }
      if (revokeUrl) { try { URL.revokeObjectURL(revokeUrl); } catch (_) {} }
    }
  } catch (err) {
    return { ok: false, error: String((err && err.message) || err || '取色失败') };
  }
}

/* ==========================================================================
   Theme Resolution, Day/Night Binding, OKLCH Hue & Custom Theme Application
   ========================================================================== */

export function parseCustomThemeRef(themeRef) {
  const s = String(themeRef || '');
  if (!s.startsWith('custom:')) return null;
  const parts = s.split(':');
  const id = parts[1] || '';
  const variant = parts[2] === 'light' ? 'light' : 'dark';
  const list = Array.isArray(CFG.customThemes) ? CFG.customThemes : [];
  const found = list.find(t => t && t.id === id);
  if (!found) return null;
  return { entry: found, variant, tokens: found[variant] || found.dark };
}

export function isLightThemeRef(themeRef) {
  const custom = parseCustomThemeRef(themeRef);
  if (custom) return custom.variant === 'light';
  return LIGHT_THEME_IDS.has(String(themeRef || ''));
}

export function resolveDayNightTheme() {
  const mode = String(CFG.themeMode || 'manual').toLowerCase();
  const isDarkOs = typeof window !== 'undefined' && window.matchMedia
    ? window.matchMedia('(prefers-color-scheme: dark)').matches
    : true;
  if (mode === 'auto' || CFG.dayNightSync) {
    return isDarkOs ? (CFG.nightTheme || 'catppuccin-mocha') : (CFG.dayTheme || 'warm-paper');
  }
  if (mode === 'light') return CFG.dayTheme || 'warm-paper';
  if (mode === 'dark') return CFG.nightTheme || 'catppuccin-mocha';
  return CFG.activeTheme || CFG.theme || 'dark';
}

export function extractHueFromAccent(accentStr) {
  const s = String(accentStr || '').trim();
  const m = s.match(/oklch\(\s*[\d.]+\s+[\d.]+\s+([\d.]+)/i);
  if (m) return Math.round(Number(m[1]) % 360);
  const hex = s.match(/^#([0-9a-f]{6})$/i);
  if (hex) {
    const n = parseInt(hex[1], 16);
    const ok = rgbToOklch((n >> 16) & 255, (n >> 8) & 255, n & 255);
    return Math.round(ok.h);
  }
  return 250;
}

export function makeOklchAccentForHue(hueDeg, isLight) {
  const h = ((Math.round(Number(hueDeg) || 0) % 360) + 360) % 360;
  return isLight ? ('oklch(0.56 0.18 ' + h + ')') : ('oklch(0.70 0.16 ' + h + ')');
}

function writeThemeLocalCache() {
  try {
    const cache = {
      theme: CFG.theme,
      activeTheme: CFG.activeTheme,
      themeMode: CFG.themeMode,
      dayTheme: CFG.dayTheme,
      nightTheme: CFG.nightTheme,
      accent: CFG.accent,
      accentColor: CFG.accentColor,
      fontSize: CFG.fontSize,
      codeFontSize: CFG.codeFontSize,
      readWidth: CFG.readWidth,
      wideMode: CFG.wideMode,
      readMode: CFG.readMode,
      density: CFG.density,
      aiAvatarShape: CFG.aiAvatarShape,
      wallpaperOpacity: CFG.wallpaperOpacity,
      wallpaperBlur: CFG.wallpaperBlur,
      mascotStyle: CFG.mascotStyle,
      mascotSize: CFG.mascotSize,
      mascotOffsetX: Math.round(Number(CFG.mascotOffsetX) || 0),
      mascotOffsetY: Math.round(Number(CFG.mascotOffsetY) || 0),
      thinkIcon: normalizeThinkIconStyle(CFG.thinkIcon),
      avatarSize: CFG.avatarSize,
      bubbleColor: CFG.bubbleColor,
      composerColor: CFG.composerColor,
      panelOpacity: CFG.panelOpacity,
      panelBlur: CFG.panelBlur,
    };
    localStorage.setItem(THEME_CACHE_KEY, JSON.stringify(cache));
  } catch (_) {}
}

export function hydrateThemeCache() {
  try {
    const raw = localStorage.getItem(THEME_CACHE_KEY);
    if (!raw) return;
    const cached = JSON.parse(raw);
    if (cached && typeof cached === 'object') {
      Object.assign(CFG, cached);
      applyCfg();
    }
  } catch (_) {}
}

export function syncWallpaperAndMascot() {
  const wpUrl = resolveAssetUrl(CFG.wallpaper || '');
  const opacity = Math.max(0.05, Math.min(1.0, Number(CFG.wallpaperOpacity ?? 0.55) || 0.55));
  const blurPx = Math.max(0, Math.min(24, Math.round(Number(CFG.wallpaperBlur ?? 0) || 0)));

  let wpLayer = $('chatWallpaperLayer');
  if (!wpLayer && wpUrl) {
    wpLayer = document.createElement('div');
    wpLayer.id = 'chatWallpaperLayer';
    wpLayer.setAttribute('aria-hidden', 'true');
    wpLayer.innerHTML = '<div class="wp-img"></div><div class="wp-scrim"></div>';
    document.body.insertBefore(wpLayer, document.body.firstChild);
  }
  const hasWallpaper = Boolean(wpUrl);
  const heavyBlur = hasWallpaper && blurPx >= 12;
  document.documentElement.classList.toggle('has-wallpaper', hasWallpaper);
  document.documentElement.classList.toggle('wallpaper-heavy-blur', heavyBlur);
  document.body.classList.toggle('has-wallpaper', hasWallpaper);
  document.body.classList.toggle('wallpaper-heavy-blur', heavyBlur);

  if (wpLayer) {
    wpLayer.style.display = hasWallpaper ? 'block' : 'none';
    const imgEl = wpLayer.querySelector('.wp-img');
    if (imgEl) {
      imgEl.style.backgroundImage = hasWallpaper ? ('url("' + wpUrl.replace(/"/g, '\\"') + '")') : 'none';
      imgEl.style.opacity = String(opacity);
      imgEl.style.filter = blurPx > 0 ? ('blur(' + blurPx + 'px)') : 'none';
      imgEl.style.inset = blurPx > 0 ? '-16px' : '0';
      imgEl.style.transform = blurPx > 0 ? 'scale(1.06)' : 'none';
    }
  }

  // Companion Mascot (strictly pointer-events: none, anchored on top edge of composer dock)
  const mascotUrl = resolveAssetUrl(CFG.mascotImage || '');
  const showMascot = Boolean(CFG.mascotEnabled && mascotUrl);
  const mStyle = String(CFG.mascotStyle || 'peek').toLowerCase() === 'badge' ? 'badge' : 'peek';
  const mSize = Math.max(56, Math.min(160, Math.round(Number(CFG.mascotSize ?? 96) || 96)));
  const dockHost = $('stComposerDock');
  const preferredHost = dockHost || $('main') || document.body;
  let mLayer = $('chatMascotLayer');
  if (!mLayer && showMascot) {
    mLayer = document.createElement('div');
    mLayer.id = 'chatMascotLayer';
    mLayer.setAttribute('aria-hidden', 'true');
    mLayer.innerHTML = '<img alt="" decoding="async"><span class="mascot-drag-pill">松手固定位置</span>';
    preferredHost.appendChild(mLayer);
  }
  if (mLayer) {
    if (showMascot && mLayer.parentElement !== preferredHost) {
      preferredHost.appendChild(mLayer);
    }
    if (!mLayer.querySelector('.mascot-drag-pill')) {
      const pill = document.createElement('span');
      pill.className = 'mascot-drag-pill';
      pill.textContent = '松手固定位置';
      mLayer.appendChild(pill);
    }
    mLayer.dataset.style = mStyle;
    mLayer.dataset.anchored = dockHost ? 'dock' : 'fixed';
    mLayer.style.setProperty('--mascot-size', mSize + 'px');
    mLayer.style.display = showMascot ? 'block' : 'none';
    if (showMascot) {
      applyClampedMascotOffset(mLayer, Number(CFG.mascotOffsetX) || 0, Number(CFG.mascotOffsetY) || 0);
    }
    const img = mLayer.querySelector('img');
    if (img && showMascot && img.getAttribute('src') !== mascotUrl) {
      img.src = mascotUrl;
    }
  }
}

function clampMascotOffsets(mLayer, ox, oy) {
  const rawX = Math.round(Number(ox) || 0);
  const rawY = Math.round(Number(oy) || 0);
  if (!mLayer || typeof window === 'undefined') return { x: rawX, y: rawY };
  const curX = Number(mLayer.dataset.ox || 0);
  const curY = Number(mLayer.dataset.oy || 0);
  const rect = mLayer.getBoundingClientRect();
  if (!rect || rect.width < 4 || rect.height < 4) return { x: rawX, y: rawY };
  const baseLeft = rect.left - curX;
  const baseTop = rect.top - curY;
  const vw = window.innerWidth || 1024;
  const vh = window.innerHeight || 768;
  const margin = 6;
  const minX = margin - baseLeft;
  const maxX = Math.max(minX, vw - margin - rect.width - baseLeft);
  const minY = margin - baseTop;
  const maxY = Math.max(minY, vh - margin - rect.height - baseTop);
  return {
    x: Math.round(Math.max(minX, Math.min(maxX, rawX))),
    y: Math.round(Math.max(minY, Math.min(maxY, rawY))),
  };
}

function applyClampedMascotOffset(mLayer, ox, oy) {
  const clamped = clampMascotOffsets(mLayer, ox, oy);
  mLayer.dataset.ox = String(clamped.x);
  mLayer.dataset.oy = String(clamped.y);
  mLayer.style.setProperty('--mascot-x', clamped.x + 'px');
  mLayer.style.setProperty('--mascot-y', clamped.y + 'px');
  return clamped;
}

let _mascotDragInit = false;
function initMascotDrag() {
  if (_mascotDragInit || typeof document === 'undefined') return;
  _mascotDragInit = true;

  const HOLD_MS = 380;
  const MOVE_CANCEL_PX = 10;

  let pressTimer = 0;
  let activePointerId = null;
  let pressing = false;
  let dragging = false;
  let startClientX = 0;
  let startClientY = 0;
  let baseOx = 0;
  let baseOy = 0;
  let curOx = 0;
  let curOy = 0;
  let settleTimer = 0;

  const isOverlayOpen = () => {
    const drawer = $('themeDrawer');
    if (drawer && drawer.classList.contains('on')) return true;
    if ($('mascotStudioOverlay')) return true;
    return false;
  };

  const cleanupPress = () => {
    if (pressTimer) { clearTimeout(pressTimer); pressTimer = 0; }
    pressing = false;
    activePointerId = null;
  };

  const finishDrag = (commit) => {
    if (pressTimer) { clearTimeout(pressTimer); pressTimer = 0; }
    const wasDragging = dragging;
    pressing = false;
    dragging = false;
    activePointerId = null;
    document.body.classList.remove('mascot-dragging');
    const mLayer = $('chatMascotLayer');
    if (mLayer) {
      mLayer.classList.remove('is-dragging');
      if (wasDragging) {
        mLayer.classList.add('is-settling');
        if (settleTimer) clearTimeout(settleTimer);
        settleTimer = setTimeout(() => {
          mLayer.classList.remove('is-settling');
          settleTimer = 0;
        }, 240);
      }
    }
    if (wasDragging && commit) {
      const fx = Math.round(curOx);
      const fy = Math.round(curOy);
      CFG.mascotOffsetX = fx;
      CFG.mascotOffsetY = fy;
      writeThemeLocalCache();
      patchCfg({ mascotOffsetX: fx, mascotOffsetY: fy }, { apply: false });
      toast('桌宠位置已保存');
    }
  };

  document.addEventListener('pointerdown', (e) => {
    if (e.button !== undefined && e.button !== 0) return;
    if (isOverlayOpen()) return;
    const mLayer = $('chatMascotLayer');
    if (!mLayer || mLayer.style.display === 'none') return;
    const rect = mLayer.getBoundingClientRect();
    if (!rect || rect.width < 8 || rect.height < 8) return;
    if (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom) {
      return;
    }

    cleanupPress();
    pressing = true;
    dragging = false;
    activePointerId = e.pointerId;
    startClientX = e.clientX;
    startClientY = e.clientY;
    baseOx = Number(mLayer.dataset.ox ?? CFG.mascotOffsetX ?? 0) || 0;
    baseOy = Number(mLayer.dataset.oy ?? CFG.mascotOffsetY ?? 0) || 0;
    curOx = baseOx;
    curOy = baseOy;

    pressTimer = setTimeout(() => {
      pressTimer = 0;
      if (!pressing) return;
      dragging = true;
      mLayer.classList.remove('is-settling');
      mLayer.classList.add('is-dragging');
      document.body.classList.add('mascot-dragging');
      try { if (navigator.vibrate) navigator.vibrate(18); } catch (_) {}
    }, HOLD_MS);
  }, { passive: true });

  window.addEventListener('pointermove', (e) => {
    if (!pressing && !dragging) return;
    if (activePointerId !== null && e.pointerId !== activePointerId) return;
    const dx = e.clientX - startClientX;
    const dy = e.clientY - startClientY;
    if (!dragging) {
      if (Math.hypot(dx, dy) > MOVE_CANCEL_PX) {
        cleanupPress();
      }
      return;
    }
    const mLayer = $('chatMascotLayer');
    if (!mLayer) return;
    const clamped = applyClampedMascotOffset(mLayer, baseOx + dx, baseOy + dy);
    curOx = clamped.x;
    curOy = clamped.y;
  }, { passive: true });

  window.addEventListener('touchmove', (e) => {
    if (dragging) e.preventDefault();
  }, { passive: false });

  window.addEventListener('pointerup', (e) => {
    if (!pressing && !dragging) return;
    if (activePointerId !== null && e.pointerId !== activePointerId) return;
    finishDrag(true);
  }, { passive: true });

  window.addEventListener('pointercancel', (e) => {
    if (!pressing && !dragging) return;
    if (activePointerId !== null && e.pointerId !== activePointerId) return;
    finishDrag(false);
  }, { passive: true });

  document.addEventListener('contextmenu', (e) => {
    if (pressing || dragging) e.preventDefault();
  });

  window.addEventListener('resize', () => {
    const mLayer = $('chatMascotLayer');
    if (mLayer && mLayer.style.display !== 'none') {
      applyClampedMascotOffset(mLayer, Number(CFG.mascotOffsetX) || 0, Number(CFG.mascotOffsetY) || 0);
    }
  });
}

export function applyCfg() {
  const effective = resolveDayNightTheme();
  const custom = parseCustomThemeRef(effective);
  const r = document.documentElement.style;

  if (custom && custom.tokens) {
    document.documentElement.setAttribute('data-theme', custom.variant);
    document.documentElement.setAttribute('data-custom-theme', custom.entry.id);
    const tk = custom.tokens;
    r.setProperty('--bg', tk.bg);
    r.setProperty('--bg2', tk.bg2);
    r.setProperty('--bg3', tk.bg3);
    r.setProperty('--bg4', tk.bg4);
    r.setProperty('--side-bg', tk.sideBg);
    r.setProperty('--code-bg', tk.codeBg);
    r.setProperty('--txt', tk.txt);
    r.setProperty('--dim', tk.dim);
    r.setProperty('--dim2', tk.dim2);
    r.setProperty('--theme-acc', tk.acc);
    r.setProperty('--line', tk.line);
    r.setProperty('--line2', tk.line2);
    if (tk.glass) r.setProperty('--glass', tk.glass);
    if (tk.glassStrong) r.setProperty('--glass-strong', tk.glassStrong);
    _activeCustomThemeApplied = true;
  } else {
    if (_activeCustomThemeApplied) {
      for (const k of CUSTOM_VAR_KEYS) r.removeProperty(k);
      _activeCustomThemeApplied = false;
    }
    document.documentElement.removeAttribute('data-custom-theme');
    document.documentElement.setAttribute('data-theme', effective || CFG.theme || 'dark');
  }

  // Phase 1.5 contract: JS only writes input token --user-acc; all OKLCH derived stops live in static/themes.css.
  if (CFG.accent) {
    r.setProperty('--user-acc', CFG.accent);
  } else {
    r.removeProperty('--user-acc');
  }
  r.removeProperty('--acc');
  r.removeProperty('--acc2');
  r.removeProperty('--acc-grad');

  const bodyFs = Math.max(12, Math.min(22, Number(CFG.fontSize) || 15));
  const codeFs = Math.max(11, Math.min(19, Number(CFG.codeFontSize) || 14));
  const readW = Math.max(560, Math.min(1040, Number(CFG.readWidth) || 720));
  const avSize = Math.max(20, Math.min(64, Math.round(Number(CFG.avatarSize ?? 28) || 28)));
  const panelOp = Math.max(0.15, Math.min(0.98, Number(CFG.panelOpacity ?? 0.62) || 0.62));
  const panelBlurPx = Math.max(0, Math.min(24, Math.round(Number(CFG.panelBlur ?? 0) || 0)));
  const bubbleCol = String(CFG.bubbleColor || '').trim();
  const composerCol = String(CFG.composerColor || '').trim();

  r.setProperty('--fs', bodyFs + 'px');
  r.setProperty('--code-fs', codeFs + 'px');
  r.setProperty('--reading-max-w', readW + 'px');
  r.setProperty('--chat-av-size', avSize + 'px');
  r.setProperty('--panel-opacity', String(panelOp));
  r.setProperty('--panel-opacity-pct', Math.round(panelOp * 100) + '%');
  r.setProperty('--panel-blur', panelBlurPx > 0 ? ('blur(' + panelBlurPx + 'px)') : 'none');
  if (bubbleCol) {
    r.setProperty('--custom-bubble-bg', bubbleCol);
  } else {
    r.removeProperty('--custom-bubble-bg');
  }
  if (composerCol) {
    r.setProperty('--custom-composer-bg', composerCol);
  } else {
    r.removeProperty('--custom-composer-bg');
  }
  document.documentElement.classList.toggle('has-custom-bubble', Boolean(bubbleCol));
  document.documentElement.classList.toggle('has-custom-composer', Boolean(composerCol));
  r.setProperty('--mw', (Number(CFG.msgWidth) || 100) + '%');
  r.setProperty('--sw', (Number(CFG.sidebarWidth) || 280) + 'px');
  r.setProperty('--gap', (CFG.density === 'compact' ? 9 : CFG.density === 'loose' ? 20 : 14) + 'px');
  r.setProperty('--pad', CFG.density === 'compact' ? '9px 10px 6px'
    : CFG.density === 'loose' ? '20px 16px 12px' : '14px 12px 8px');

  const isWide = Boolean(CFG.wideMode || CFG.readMode === 'wide');
  document.documentElement.classList.toggle('wide-mode', isWide);

  const metaTheme = document.querySelector('meta[name=theme-color]');
  if (metaTheme) {
    try {
      metaTheme.setAttribute('content', getComputedStyle(document.body).backgroundColor);
    } catch (_) {}
  }

  syncWallpaperAndMascot();
  syncThinkIcons();
  renderAcctCard();
  writeThemeLocalCache();
  bus.emit('theme:applied', { effective, isWide });
}

/* ==========================================================================
   Bilateral Avatars & Custom AI Identity (Per-Model / Per-Tag Support)
   ========================================================================== */

export function resolveAiIdentity(modelKey) {
  const map = (CFG.modelAvatars && typeof CFG.modelAvatars === 'object') ? CFG.modelAvatars : {};
  let entry = null;
  const mk = String(modelKey || '').trim();
  if (mk) {
    entry = map[mk] || map['model:' + mk] || null;
    if (!entry && mk.startsWith('relay:')) {
      const bare = mk.replace(/^relay:[^:]+:/, '');
      entry = map[bare] || map['model:' + bare] || null;
    }
  }
  if (!entry && store.session && CFG.sessionTags && CFG.sessionTags[store.session]) {
    const rawTag = CFG.sessionTags[store.session];
    const tagId = typeof rawTag === 'string' ? rawTag : (rawTag.tagId || rawTag.projectId || '');
    if (tagId) {
      entry = map['tag:' + tagId] || map[tagId] || null;
    }
  }
  let avatar = CFG.aiAvatar || '';
  let name = (CFG.aiName || 'Antigravity').trim() || 'Antigravity';
  if (typeof entry === 'string' && entry.trim()) {
    avatar = entry.trim();
  } else if (entry && typeof entry === 'object') {
    if (entry.avatar || entry.canonicalPath || entry.url) {
      avatar = String(entry.avatar || entry.canonicalPath || entry.url).trim();
    }
    if (entry.name && String(entry.name).trim()) {
      name = String(entry.name).trim();
    }
  }
  return { avatar, name, shape: CFG.aiAvatarShape === 'rounded' ? 'rounded' : 'circle' };
}

export function avatarHtml(isUser, size, opts) {
  const s = size || 22;
  const fs = Math.max(11, Math.round(s * 0.52));
  if (!isUser) {
    const idn = resolveAiIdentity(opts && opts.model);
    const shapeCls = idn.shape === 'rounded' ? ' av-rounded' : '';
    const imgUrl = resolveAssetUrl(idn.avatar);
    if (imgUrl) {
      return '<span class="av ai' + shapeCls + '" style="width:' + s + 'px;height:' + s + 'px">' +
        '<img src="' + esc(imgUrl) + '" alt="AI"></span>';
    }
    if (idn.avatar && !idn.avatar.startsWith('/uploads/')) {
      return '<span class="av ai' + shapeCls + '" style="width:' + s + 'px;height:' + s + 'px;font-size:' + fs + 'px">' +
        esc(idn.avatar.slice(0, 2)) + '</span>';
    }
    return '<span class="av ai' + shapeCls + '" style="width:' + s + 'px;height:' + s + 'px">' +
      '<svg viewBox="0 0 24 24" width="' + Math.round(s * 0.62) + '" height="' + Math.round(s * 0.62) + '" fill="none">' +
      '<path d="M12 2l2.6 7.4L22 12l-7.4 2.6L12 22l-2.6-7.4L2 12l7.4-2.6L12 2z" fill="#fff"/></svg></span>';
  }
  const v = (CFG.userAvatar || '').trim();
  const imgUrl = resolveAssetUrl(v);
  if (imgUrl) {
    return '<span class="av" style="width:' + s + 'px;height:' + s + 'px"><img src="' + esc(imgUrl) + '" alt="avatar"></span>';
  }
  const ch = v || ((CFG.userName || '你').trim().slice(0, 1).toUpperCase() || '你');
  return '<span class="av" style="width:' + s + 'px;height:' + s + 'px;font-size:' + fs + 'px">' + esc(ch) + '</span>';
}

function syncThinkIcons() {
  const st = normalizeThinkIconStyle(CFG.thinkIcon);
  document.documentElement.dataset.thinkIcon = st;
  const svgHtml = thinkIconSvg(st, { size: 15 });
  document.querySelectorAll('.tl-think-ico').forEach(el => {
    if (el.dataset.thinkIcon !== st) {
      el.dataset.thinkIcon = st;
      el.innerHTML = svgHtml;
    }
  });
}

export function renderAcctCard() {
  const card = $('acctCard');
  if (card) {
    const nm = (CFG.userName || '').trim() || '我的账号';
    const email = (store.ACCT_INFO && store.ACCT_INFO.email) || '';
    const regShort = (store.ACCT_INFO && store.ACCT_INFO.regionShort) || '';
    const sub = [regShort, store.TIER && store.TIER.name, email || (CFG.userNote || '').trim()].filter(Boolean).join(' · ') || '点击管理账号与头像';
    card.innerHTML = avatarHtml(true, 34) +
      '<div class="info"><div class="nm">' + esc(nm) + '</div>' +
      '<div class="sub">' + esc(sub) + '</div></div>' +
      '<span class="chev">›</span>';
  }
  const chatAvSize = Math.max(20, Math.min(64, Math.round(Number(CFG.avatarSize ?? 28) || 28)));
  document.querySelectorAll('.msg.u .who').forEach(el => {
    el.innerHTML = avatarHtml(true, chatAvSize) + '<span>' + esc((CFG.userName || '你').trim() || '你') + '</span>';
  });
  const aiPrev = $('tsAiAvPrev');
  if (aiPrev) aiPrev.innerHTML = avatarHtml(false, 42);
  document.querySelectorAll('.msg.a .who').forEach(el => {
    const bd = el.querySelector('.badge');
    const modelTxt = bd ? bd.textContent : '';
    const idn = resolveAiIdentity(modelTxt);
    const avSpan = el.querySelector('.av');
    const nmSpan = avSpan && avSpan.nextElementSibling && !avSpan.nextElementSibling.classList.contains('badge')
      ? avSpan.nextElementSibling
      : null;
    if (avSpan) avSpan.outerHTML = avatarHtml(false, chatAvSize, { model: modelTxt });
    if (nmSpan) nmSpan.textContent = idn.name;
  });
}

/* ==========================================================================
   Incremental /api/settings Patch Persistence
   ========================================================================== */

export function snapshotPersistedCfg() {
  try {
    _lastPersistedSnapshot = JSON.parse(JSON.stringify(CFG));
  } catch (_) {
    _lastPersistedSnapshot = Object.assign({}, CFG);
  }
}

const DEEP_MERGE_KEYS = new Set(['sessionTags', 'modelAvatars']);

function applyPatchToLocalCfg(target, patchObj) {
  for (const [k, v] of Object.entries(patchObj)) {
    if (DEEP_MERGE_KEYS.has(k) && v && typeof v === 'object' && !Array.isArray(v)) {
      const cur = (target[k] && typeof target[k] === 'object' && !Array.isArray(target[k]))
        ? Object.assign({}, target[k])
        : {};
      for (const [dk, dv] of Object.entries(v)) {
        if (dv === null) delete cur[dk];
        else cur[dk] = dv;
      }
      target[k] = cur;
    } else {
      target[k] = v;
    }
  }
}

export async function patchCfg(patchObj, opts) {
  if (!patchObj || typeof patchObj !== 'object') return;
  applyPatchToLocalCfg(CFG, patchObj);
  if (!opts || opts.apply !== false) applyCfg();
  snapshotPersistedCfg();
  try {
    const r = await fetch('/api/settings', {
      method: 'POST',
      headers: hdrs(),
      body: JSON.stringify({ patch: patchObj }),
    });
    const j = await r.json().catch(() => null);
    if (j && j.settings && typeof j.settings === 'object') {
      applyPatchToLocalCfg(CFG, j.settings);
      snapshotPersistedCfg();
    }
  } catch (_) {}
}

export async function saveCfg(patchOverride) {
  if (patchOverride && typeof patchOverride === 'object') {
    return patchCfg(patchOverride);
  }
  const diff = {};
  if (_lastPersistedSnapshot) {
    for (const k of Object.keys(CFG)) {
      const prev = _lastPersistedSnapshot[k];
      const cur = CFG[k];
      if (JSON.stringify(prev) !== JSON.stringify(cur)) {
        diff[k] = cur;
      }
    }
  }
  if (Object.keys(diff).length > 0) {
    return patchCfg(diff);
  }
  applyCfg();
  snapshotPersistedCfg();
  try {
    await fetch('/api/settings', {
      method: 'POST',
      headers: hdrs(),
      body: JSON.stringify({ patch: CFG }),
    });
  } catch (_) {}
}

export function setTheme(themeId) {
  const tid = String(themeId || 'dark');
  return patchCfg({ theme: tid, activeTheme: tid, themeMode: 'manual' });
}

export function setAccent(color) {
  const c = String(color || '');
  return patchCfg({ accent: c, accentColor: c });
}

/* ==========================================================================
   Inline Settings Controls (Synced with Theme Studio Drawer)
   ========================================================================== */

export function mountThemeControls(thBox, acBox, onChanged) {
  const effective = resolveDayNightTheme();
  if (thBox) {
    thBox.innerHTML = '';
    THEME_CATALOG.forEach(t => {
      const d = document.createElement('div');
      d.className = 'th' + (effective === t.id ? ' on' : '');
      d.dataset.th = t.id;
      d.innerHTML = '<div class="pv" style="background:' + t.bg + '">' +
        '<i style="background:' + t.card + ';width:70%"></i>' +
        '<i style="background:' + t.card + ';width:45%"></i>' +
        '<i style="background:' + (CFG.accent || t.acc) + ';width:55%"></i></div>' + esc(t.name);
      d.onclick = async () => {
        await patchCfg({ theme: t.id, activeTheme: t.id, themeMode: 'manual' });
        if (onChanged) onChanged();
      };
      thBox.appendChild(d);
    });
  }
  if (acBox) {
    acBox.innerHTML = '';
    const defSw = document.createElement('div');
    defSw.className = 'sw' + (!CFG.accent ? ' on' : '');
    defSw.title = '使用当前主题默认强调色';
    defSw.style.cssText = 'background:conic-gradient(from 0deg,var(--theme-acc,#6e7bf2),var(--ok,#34d399),var(--warn,#fbbf24),var(--theme-acc,#6e7bf2))';
    defSw.onclick = async () => { await patchCfg({ accent: '', accentColor: '' }); if (onChanged) onChanged(); };
    acBox.appendChild(defSw);
    ACCENTS.forEach(c => {
      const d = document.createElement('div');
      d.className = 'sw' + (CFG.accent === c ? ' on' : '');
      d.style.background = c;
      d.onclick = async () => { await patchCfg({ accent: c, accentColor: c }); if (onChanged) onChanged(); };
      acBox.appendChild(d);
    });
  }
}

/* ==========================================================================
   Visual Theme Palette Studio Drawer (#themeDrawer)
   ========================================================================== */

function ensureHiddenAssetInputs() {
  const specs = [
    ['tsMaterialImgInput', 'image/*'],
    ['tsAiAvatarInput', 'image/*'],
    ['tsWallpaperInput', 'image/*'],
    ['tsMascotInput', 'image/*'],
  ];
  for (const [id, accept] of specs) {
    if (!$(id)) {
      const inp = document.createElement('input');
      inp.type = 'file';
      inp.id = id;
      inp.accept = accept;
      inp.style.display = 'none';
      document.body.appendChild(inp);
    }
  }
}

async function uploadVisualAsset(file, opts) {
  const o = opts || {};
  let blob = file;
  let fname = file.name || ('asset_' + Date.now() + '.png');
  if (!o.preserveAlpha) {
    const prep = await prepareImageForUpload(file, {
      maxSide: o.maxSide || 1600,
      quality: o.quality || 0.86,
      force: Boolean(o.force),
    });
    blob = prep.blob;
    fname = prep.name || fname;
  }
  const ext = (fname.split('.').pop() || 'png').replace(/[^a-zA-Z0-9]/g, '') || 'png';
  const res = await uploadRawBinary(blob, (o.prefix || 'studio') + '_' + Date.now() + '.' + ext);
  return normalizeCanonicalUploadPath(res.canonicalPath || res.url || '');
}

function renderMiniThemeCard(t, isActive) {
  return '<button type="button" class="ts-card' + (isActive ? ' on' : '') + '" data-theme-id="' + esc(t.id) + '" title="' + esc(t.name) + '">' +
    '<div class="ts-pv" style="background:' + esc(t.bg) + '">' +
      '<div class="ts-pv-side" style="background:' + esc(t.side) + '"><span></span><span></span></div>' +
      '<div class="ts-pv-main">' +
        '<div class="ts-pv-bar" style="background:' + esc(t.card) + '"></div>' +
        '<div class="ts-pv-msg u" style="background:' + esc(t.acc) + '"></div>' +
        '<div class="ts-pv-msg a" style="background:' + esc(t.card) + '"><i style="background:' + esc(t.text) + '"></i></div>' +
      '</div>' +
      '<span class="ts-pv-dot" style="background:' + esc(t.acc) + '"></span>' +
    '</div>' +
    '<div class="ts-card-nm"><span>' + esc(t.name) + '</span>' +
      (isActive ? iconSvg('check', { size: 13, cls: 'ts-chk' }) : '') +
    '</div>' +
  '</button>';
}

function ensureThemeDrawer() {
  let mask = $('themeDrawerMask');
  if (!mask) {
    mask = document.createElement('div');
    mask.id = 'themeDrawerMask';
    mask.onclick = () => closeThemeStudio();
    document.body.appendChild(mask);
  }
  let drawer = $('themeDrawer');
  if (!drawer) {
    drawer = document.createElement('aside');
    drawer.id = 'themeDrawer';
    drawer.setAttribute('role', 'dialog');
    drawer.setAttribute('aria-label', '主题调色板与装扮工作室');
    drawer.innerHTML =
      '<div class="tsd-hd">' +
        '<div class="tsd-title">' + iconSvg('palette', { size: 17 }) + '<span>主题调色板</span></div>' +
        '<button type="button" class="iconbtn tsd-close" id="themeDrawerClose" aria-label="关闭调色板">' + iconSvg('x', { size: 16 }) + '</button>' +
      '</div>' +
      '<div class="tsd-bd" id="themeDrawerBody"></div>';
    document.body.appendChild(drawer);
    $('themeDrawerClose').onclick = () => closeThemeStudio();
  }
  return drawer;
}

export function renderThemeDrawerBody() {
  const body = $('themeDrawerBody');
  if (!body) return;
  ensureHiddenAssetInputs();

  const effective = resolveDayNightTheme();
  const isLight = isLightThemeRef(effective);
  const currentHue = extractHueFromAccent(CFG.accent || '');
  const darkThemes = THEME_CATALOG.filter(t => t.group === 'dark');
  const lightThemes = THEME_CATALOG.filter(t => t.group === 'light');
  const customList = Array.isArray(CFG.customThemes) ? CFG.customThemes : [];
  const themeMode = String(CFG.themeMode || 'manual');
  const wpOpacityPct = Math.round(Math.max(0.05, Math.min(1.0, Number(CFG.wallpaperOpacity ?? 0.55) || 0.55)) * 100);
  const wpBlur = Math.max(0, Math.min(24, Math.round(Number(CFG.wallpaperBlur ?? 0) || 0)));
  const mascotStyle = String(CFG.mascotStyle || 'peek').toLowerCase() === 'badge' ? 'badge' : 'peek';
  const mascotSize = Math.max(56, Math.min(160, Math.round(Number(CFG.mascotSize ?? 96) || 96)));
  const avatarSize = Math.max(20, Math.min(64, Math.round(Number(CFG.avatarSize ?? 28) || 28)));
  const thinkIcon = normalizeThinkIconStyle(CFG.thinkIcon);
  const panelOpPct = Math.round(Math.max(0.15, Math.min(0.98, Number(CFG.panelOpacity ?? 0.62) || 0.62)) * 100);
  const panelBlur = Math.max(0, Math.min(24, Math.round(Number(CFG.panelBlur ?? 0) || 0)));
  const bubbleColor = String(CFG.bubbleColor || '').trim();
  const composerColor = String(CFG.composerColor || '').trim();
  const curMascotNorm = normalizeCanonicalUploadPath(CFG.mascotImage || '');
  const modelAvatars = (CFG.modelAvatars && typeof CFG.modelAvatars === 'object') ? CFG.modelAvatars : {};
  const modelEntries = Object.entries(modelAvatars).filter(([, v]) => Boolean(v));

  const themeOptionsHtml = (selectedId) => THEME_CATALOG.map(t =>
    '<option value="' + esc(t.id) + '"' + (selectedId === t.id ? ' selected' : '') + '>' +
    (t.group === 'dark' ? '☾ ' : '☀ ') + esc(t.name) + '</option>'
  ).join('') + customList.map(ct =>
    '<option value="custom:' + esc(ct.id) + ':dark"' + (selectedId === ('custom:' + ct.id + ':dark') ? ' selected' : '') + '>✦ ' + esc(ct.name) + ' (暗)</option>' +
    '<option value="custom:' + esc(ct.id) + ':light"' + (selectedId === ('custom:' + ct.id + ':light') ? ' selected' : '') + '>✦ ' + esc(ct.name) + ' (浅)</option>'
  ).join('');

  body.innerHTML =
    // Section 1: Day/Night Dual Binding
    '<section class="tsd-sec">' +
      '<div class="tsd-sec-hd"><span>日夜主题模式</span><span class="tsd-hint">' + (themeMode === 'auto' ? '跟随系统' : themeMode === 'light' ? '固定日间' : themeMode === 'dark' ? '固定夜间' : '手动自选') + '</span></div>' +
      '<div class="tsd-seg" id="tsModeSeg">' +
        [['auto', 'sun', '自动日夜'], ['light', 'sun', '日间'], ['dark', 'moon', '夜间'], ['manual', 'monitor', '手动']].map(([m, ic, lbl]) =>
          '<button type="button" class="tsd-seg-btn' + (themeMode === m ? ' on' : '') + '" data-tmode="' + m + '">' +
          iconSvg(ic, { size: 13 }) + '<span>' + lbl + '</span></button>'
        ).join('') +
      '</div>' +
      '<div class="tsd-dn-grid">' +
        '<label class="tsd-field"><span>日间偏好</span><select class="inp2" id="tsDaySel">' + themeOptionsHtml(CFG.dayTheme || 'warm-paper') + '</select></label>' +
        '<label class="tsd-field"><span>夜间偏好</span><select class="inp2" id="tsNightSel">' + themeOptionsHtml(CFG.nightTheme || 'catppuccin-mocha') + '</select></label>' +
      '</div>' +
    '</section>' +

    // Section 2: 15 Open-Source Themes Grid
    '<section class="tsd-sec">' +
      '<div class="tsd-sec-hd"><span>暗色经典主题 (' + darkThemes.length + ')</span></div>' +
      '<div class="ts-grid">' + darkThemes.map(t => renderMiniThemeCard(t, effective === t.id)).join('') + '</div>' +
      '<div class="tsd-sec-hd" style="margin-top:12px"><span>浅色护眼主题 (' + lightThemes.length + ')</span></div>' +
      '<div class="ts-grid">' + lightThemes.map(t => renderMiniThemeCard(t, effective === t.id)).join('') + '</div>' +
    '</section>' +

    // Section 3: OKLCH Infinite Accent + 12 Balls + Hue Slider
    '<section class="tsd-sec">' +
      '<div class="tsd-sec-hd"><span>OKLCH 强调色</span><span class="tsd-mono" id="tsHueVal">' + (CFG.accent ? (currentHue + '°') : '主题默认') + '</span></div>' +
      '<div class="ts-swatches" id="tsAccentBalls">' +
        '<button type="button" class="ts-ball def' + (!CFG.accent ? ' on' : '') + '" data-acc="" title="恢复主题默认强调色"></button>' +
        ACCENTS.map(c =>
          '<button type="button" class="ts-ball' + (CFG.accent === c ? ' on' : '') + '" data-acc="' + c + '" style="background:' + c + '" title="' + c + '"></button>'
        ).join('') +
      '</div>' +
      '<div class="tsd-slider-row">' +
        '<input type="range" id="tsHueRng" class="ts-hue-slider" min="0" max="360" step="1" value="' + currentHue + '" aria-label="OKLCH 色相滑块">' +
      '</div>' +
    '</section>' +

    // Section 4: Material You Image Color Extraction
    '<section class="tsd-sec">' +
      '<div class="tsd-sec-hd"><span>Material You 传图取色</span><span class="tsd-hint">128×128 本地离屏量化</span></div>' +
      '<div class="tsd-row-actions">' +
        '<button type="button" class="btn sm primary" id="tsExtractBtn" style="flex:1">' + iconSvg('sparkles', { size: 14 }) + '<span>上传图片一键取色</span></button>' +
      '</div>' +
      '<div id="tsCustomThemesBox" class="ts-custom-list">' +
        (customList.length
          ? customList.map(ct => {
              const darkId = 'custom:' + ct.id + ':dark';
              const lightId = 'custom:' + ct.id + ':light';
              return '<div class="ts-ct-item">' +
                '<span class="ts-ct-dot" style="background:' + esc(ct.seedHex || (ct.dark && ct.dark.acc) || '#6e7bf2') + '"></span>' +
                '<span class="ts-ct-nm">' + esc(ct.name || ct.id) + '</span>' +
                '<button type="button" class="btn ghost sm ts-ct-apply' + (effective === darkId ? ' on' : '') + '" data-ct="' + esc(darkId) + '" style="width:auto">暗</button>' +
                '<button type="button" class="btn ghost sm ts-ct-apply' + (effective === lightId ? ' on' : '') + '" data-ct="' + esc(lightId) + '" style="width:auto">浅</button>' +
                '<button type="button" class="iconbtn ts-ct-del" data-ct-del="' + esc(ct.id) + '" title="删除色盘" style="width:28px;height:28px">' + iconSvg('trash', { size: 13 }) + '</button>' +
              '</div>';
            }).join('')
          : '<div class="tsd-empty">上传动漫壁纸、角色或照片，离线派生暗/浅双套和谐色盘</div>') +
      '</div>' +
    '</section>' +

    // Section 5: Bilateral Avatar & AI Character Persona
    '<section class="tsd-sec">' +
      '<div class="tsd-sec-hd"><span>AI 助手头像与称呼</span></div>' +
      '<div class="tsd-ai-row">' +
        '<div id="tsAiAvPrev">' + avatarHtml(false, 42) + '</div>' +
        '<div style="flex:1;min-width:0;display:flex;flex-direction:column;gap:6px">' +
          '<div style="display:flex;gap:6px">' +
            '<input class="inp2" id="tsAiNameInp" value="' + esc(CFG.aiName || 'Antigravity') + '" placeholder="AI 助手名称" style="flex:1">' +
            '<button type="button" class="btn sm" id="tsAiNameSave" style="width:auto">保存</button>' +
          '</div>' +
          '<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center">' +
            '<button type="button" class="btn sm" id="tsAiUpBtn" style="width:auto">' + iconSvg('upload', { size: 13 }) + '<span>上传头像</span></button>' +
            '<button type="button" class="btn ghost sm" id="tsAiClrBtn" style="width:auto">默认</button>' +
            '<button type="button" class="btn ghost sm ts-shape-btn' + (CFG.aiAvatarShape !== 'rounded' ? ' on' : '') + '" data-shape="circle" style="width:auto">圆形</button>' +
            '<button type="button" class="btn ghost sm ts-shape-btn' + (CFG.aiAvatarShape === 'rounded' ? ' on' : '') + '" data-shape="rounded" style="width:auto">圆角方</button>' +
          '</div>' +
        '</div>' +
      '</div>' +
      '<div class="tsd-slider-block" style="margin-top:8px">' +
        '<div class="tsd-slider-hd"><span>聊天头像大小</span><span class="tsd-mono" id="tsAvSizeVal">' + avatarSize + 'px</span></div>' +
        '<input type="range" id="tsAvSizeRng" min="20" max="64" step="2" value="' + avatarSize + '">' +
      '</div>' +
      '<div class="tsd-sub-block">' +
        '<div class="tsd-sub-lbl">思考过程图标（支持原生高刷动效）</div>' +
        '<div class="ts-think-grid">' +
          THINK_ICON_PRESETS.map(tp => {
            const on = thinkIcon === tp.id;
            return '<button type="button" class="ts-think-card' + (on ? ' on is-thinking' : '') + '" data-think-icon="' + tp.id + '" title="' + esc(tp.desc) + '">' +
              '<span class="ts-think-pv">' + thinkIconSvg(tp.id, { size: 20 }) + '</span>' +
              '<span class="ts-think-nm">' + esc(tp.name) + '</span>' +
            '</button>';
          }).join('') +
        '</div>' +
      '</div>' +
      '<div class="tsd-sub-block">' +
        '<div class="tsd-sub-lbl">按当前模型 / 标签独立配置角色头像</div>' +
        '<div style="display:flex;gap:6px">' +
          '<input class="inp2" id="tsModelKeyInp" placeholder="模型ID 或 tag:标签ID（留空用当前模型）" style="flex:1;font-size:12px">' +
          '<button type="button" class="btn ghost sm" id="tsModelAvBindBtn" style="width:auto">绑定当前头像</button>' +
        '</div>' +
        (modelEntries.length
          ? '<div class="ts-model-av-list">' + modelEntries.map(([k, v]) => {
              const nm = (typeof v === 'object' && v.name) ? v.name : '';
              return '<div class="ts-mav-chip"><span>' + esc(k) + (nm ? (' · ' + esc(nm)) : '') + '</span>' +
                '<button type="button" class="ts-mav-rm" data-mk="' + esc(k) + '" aria-label="移除">×</button></div>';
            }).join('') + '</div>'
          : '') +
      '</div>' +
    '</section>' +

    // Section 6: Wallpaper & Companion Mascot (5 Built-in Presets + Peek/Badge Dual Style)
    '<section class="tsd-sec">' +
      '<div class="tsd-sec-hd"><span>壁纸与趴框桌宠</span><span class="tsd-hint">' + (wpBlur >= 12 && CFG.wallpaper ? '已开启防掉帧降级' : '独立 fixed 图层') + '</span></div>' +
      '<div class="tsd-row-actions">' +
        '<button type="button" class="btn sm" id="tsWpUpBtn" style="flex:1">' + iconSvg('image', { size: 14 }) + '<span>上传壁纸（自动可取色）</span></button>' +
        (CFG.wallpaper ? '<button type="button" class="btn ghost sm" id="tsWpClrBtn" style="width:auto">清除</button>' : '') +
      '</div>' +
      '<div class="tsd-slider-block">' +
        '<div class="tsd-slider-hd"><span>壁纸通透度</span><span class="tsd-mono" id="tsWpOpVal">' + wpOpacityPct + '%</span></div>' +
        '<input type="range" id="tsWpOpRng" min="5" max="100" step="1" value="' + wpOpacityPct + '">' +
        '<div class="tsd-slider-hd"><span>柔焦模糊</span><span class="tsd-mono" id="tsWpBlurVal">' + wpBlur + 'px</span></div>' +
        '<input type="range" id="tsWpBlurRng" min="0" max="24" step="1" value="' + wpBlur + '">' +
      '</div>' +
      '<div class="tsd-sub-block" style="margin-top:10px">' +
        '<div class="tsd-sub-lbl">内置透明桌宠（一键切换）</div>' +
        '<div class="ts-mascot-grid">' +
          MASCOT_PRESETS.map(mp => {
            const on = Boolean(CFG.mascotEnabled && curMascotNorm === mp.path);
            const src = resolveAssetUrl(mp.path);
            return '<button type="button" class="ts-mascot-card' + (on ? ' on' : '') + '" data-mascot-preset="' + esc(mp.path) + '" title="' + esc(mp.name) + '">' +
              '<img src="' + esc(src) + '" alt="' + esc(mp.name) + '" loading="lazy">' +
              '<span>' + esc(mp.name) + '</span>' +
            '</button>';
          }).join('') +
        '</div>' +
      '</div>' +
      '<div class="tsd-mascot-row" style="margin-top:6px">' +
        '<button type="button" class="btn ghost sm ts-mstyle-btn' + (mascotStyle === 'peek' ? ' on' : '') + '" data-mstyle="peek" style="flex:1">趴框探头</button>' +
        '<button type="button" class="btn ghost sm ts-mstyle-btn' + (mascotStyle === 'badge' ? ' on' : '') + '" data-mstyle="badge" style="flex:1">圆形徽章</button>' +
      '</div>' +
      '<div class="tsd-slider-block" style="margin-top:6px">' +
        '<div class="tsd-slider-hd"><span>桌宠大小（长按桌宠可拖动位置）</span><span class="tsd-mono" id="tsMascotSizeVal">' + mascotSize + 'px</span></div>' +
        '<input type="range" id="tsMascotSizeRng" min="56" max="160" step="4" value="' + mascotSize + '">' +
      '</div>' +
      '<div class="tsd-mascot-row" style="margin-top:6px">' +
        '<button type="button" class="btn sm primary" id="tsMascotUpBtn" style="flex:1">' + iconSvg('sparkles', { size: 14 }) + '<span>上传照片 / 自定义桌宠</span></button>' +
        (CFG.mascotImage ? '<button type="button" class="btn ghost sm" id="tsMascotEditBtn" style="width:auto">美化</button>' : '') +
        ((Number(CFG.mascotOffsetX) || Number(CFG.mascotOffsetY)) ? '<button type="button" class="btn ghost sm" id="tsMascotResetPosBtn" style="width:auto">归位</button>' : '') +
        '<button type="button" class="btn ghost sm' + (CFG.mascotEnabled ? ' on' : '') + '" id="tsMascotTgBtn" style="width:auto">' + (CFG.mascotEnabled ? '已展示' : '已隐藏') + '</button>' +
        (CFG.mascotImage ? '<button type="button" class="btn ghost sm" id="tsMascotClrBtn" style="width:auto">清除</button>' : '') +
      '</div>' +
    '</section>' +

    // Section 6.5: Bubble & Composer Surface Colors + Frosted Opacity
    '<section class="tsd-sec">' +
      '<div class="tsd-sec-hd"><span>气泡与输入框配色</span><span class="tsd-hint">独立底色 + 磨砂透度</span></div>' +
      '<div class="tsd-color-group">' +
        '<div class="tsd-slider-hd"><span>聊天气泡底色</span><span class="tsd-mono">' + esc(bubbleColor || '跟随主题') + '</span></div>' +
        '<div class="ts-surf-row">' +
          '<button type="button" class="ts-ball def' + (!bubbleColor ? ' on' : '') + '" data-bubble-col="" title="恢复主题默认气泡色"></button>' +
          SURFACE_SWATCHES.map(c =>
            '<button type="button" class="ts-ball' + (bubbleColor.toLowerCase() === c ? ' on' : '') + '" data-bubble-col="' + c + '" style="background:' + c + '" title="' + c + '"></button>'
          ).join('') +
          '<input type="color" id="tsBubbleColorInp" class="ts-color-inp" value="' + esc(/^#[0-9a-f]{6}$/i.test(bubbleColor) ? bubbleColor : '#283352') + '" title="自定义气泡颜色">' +
        '</div>' +
      '</div>' +
      '<div class="tsd-color-group" style="margin-top:8px">' +
        '<div class="tsd-slider-hd"><span>底部输入框底色</span><span class="tsd-mono">' + esc(composerColor || '跟随主题') + '</span></div>' +
        '<div class="ts-surf-row">' +
          '<button type="button" class="ts-ball def' + (!composerColor ? ' on' : '') + '" data-composer-col="" title="恢复主题默认输入框色"></button>' +
          SURFACE_SWATCHES.map(c =>
            '<button type="button" class="ts-ball' + (composerColor.toLowerCase() === c ? ' on' : '') + '" data-composer-col="' + c + '" style="background:' + c + '" title="' + c + '"></button>'
          ).join('') +
          '<input type="color" id="tsComposerColorInp" class="ts-color-inp" value="' + esc(/^#[0-9a-f]{6}$/i.test(composerColor) ? composerColor : '#1b2236') + '" title="自定义输入框颜色">' +
        '</div>' +
      '</div>' +
      '<div class="tsd-slider-block" style="margin-top:8px">' +
        '<div class="tsd-slider-hd"><span>面板透明度（不透明占比）</span><span class="tsd-mono" id="tsPanelOpVal">' + panelOpPct + '%</span></div>' +
        '<input type="range" id="tsPanelOpRng" min="15" max="98" step="1" value="' + panelOpPct + '">' +
        '<div class="tsd-slider-hd"><span>面板毛玻璃模糊（0 = 透明玻璃板）</span><span class="tsd-mono" id="tsPanelBlurVal">' + panelBlur + 'px</span></div>' +
        '<input type="range" id="tsPanelBlurRng" min="0" max="24" step="1" value="' + panelBlur + '">' +
      '</div>' +
    '</section>' +

    // Section 7: Reading & Typography Sliders
    '<section class="tsd-sec">' +
      '<div class="tsd-sec-hd"><span>阅读与排版</span></div>' +
      '<div class="tsd-slider-block">' +
        '<div class="tsd-slider-hd"><span>正文字号</span><span class="tsd-mono" id="tsBodyFsVal">' + (CFG.fontSize || 15) + 'px</span></div>' +
        '<input type="range" id="tsBodyFsRng" min="13" max="20" step="1" value="' + (CFG.fontSize || 15) + '">' +
        '<div class="tsd-slider-hd"><span>代码字号</span><span class="tsd-mono" id="tsCodeFsVal">' + (CFG.codeFontSize || 14) + 'px</span></div>' +
        '<input type="range" id="tsCodeFsRng" min="11" max="18" step="1" value="' + (CFG.codeFontSize || 14) + '">' +
        '<div class="tsd-slider-hd"><span>默认阅读宽度</span><span class="tsd-mono" id="tsReadWVal">' + (CFG.readWidth || 720) + 'px</span></div>' +
        '<input type="range" id="tsReadWRng" min="600" max="960" step="20" value="' + (CFG.readWidth || 720) + '">' +
      '</div>' +
    '</section>';

  // Bind Day/Night mode buttons
  body.querySelectorAll('[data-tmode]').forEach(btn => {
    btn.onclick = async () => {
      await patchCfg({ themeMode: btn.dataset.tmode });
      renderThemeDrawerBody();
    };
  });
  const daySel = $('tsDaySel'), nightSel = $('tsNightSel');
  if (daySel) daySel.onchange = async () => { await patchCfg({ dayTheme: daySel.value }); renderThemeDrawerBody(); };
  if (nightSel) nightSel.onchange = async () => { await patchCfg({ nightTheme: nightSel.value }); renderThemeDrawerBody(); };

  // Bind 15 theme cards
  body.querySelectorAll('.ts-card[data-theme-id]').forEach(card => {
    card.onclick = async () => {
      const id = card.dataset.themeId;
      await patchCfg({ theme: id, activeTheme: id, themeMode: 'manual' });
      renderThemeDrawerBody();
    };
  });

  // Bind 12 accent balls + default
  body.querySelectorAll('#tsAccentBalls .ts-ball').forEach(ball => {
    ball.onclick = async () => {
      const c = ball.dataset.acc || '';
      await patchCfg({ accent: c, accentColor: c });
      renderThemeDrawerBody();
    };
  });

  // Bind OKLCH 0-360 hue slider
  const hueRng = $('tsHueRng');
  if (hueRng) {
    hueRng.oninput = () => {
      const acc = makeOklchAccentForHue(hueRng.value, isLight);
      CFG.accent = acc;
      CFG.accentColor = acc;
      if ($('tsHueVal')) $('tsHueVal').textContent = hueRng.value + '°';
      applyCfg();
    };
    hueRng.onchange = async () => {
      const acc = makeOklchAccentForHue(hueRng.value, isLight);
      await patchCfg({ accent: acc, accentColor: acc });
      renderThemeDrawerBody();
    };
  }

  // Bind Material You extract button & custom themes
  const extBtn = $('tsExtractBtn');
  if (extBtn) {
    extBtn.onclick = () => {
      const fi = $('tsMaterialImgInput');
      if (!fi) return;
      fi.value = '';
      fi.onchange = async (e) => {
        const file = e.target.files && e.target.files[0];
        if (!file) return;
        const res = await extractMaterialYouFromFile(file);
        if (!res.ok) {
          toast('取色失败：' + res.error);
          return;
        }
        const nextList = [res.theme, ...(Array.isArray(CFG.customThemes) ? CFG.customThemes : [])].slice(0, 8);
        const variant = isLight ? 'light' : 'dark';
        const refId = 'custom:' + res.theme.id + ':' + variant;
        await patchCfg({
          customThemes: nextList,
          theme: refId,
          activeTheme: refId,
          themeMode: 'manual',
          accent: '',
          accentColor: '',
        });
        toast('已生成「' + res.theme.name + '」暗/浅双色盘（' + res.elapsedMs + 'ms）');
        renderThemeDrawerBody();
      };
      fi.click();
    };
  }
  body.querySelectorAll('.ts-ct-apply').forEach(btn => {
    btn.onclick = async () => {
      const refId = btn.dataset.ct;
      await patchCfg({ theme: refId, activeTheme: refId, themeMode: 'manual', accent: '', accentColor: '' });
      renderThemeDrawerBody();
    };
  });
  body.querySelectorAll('.ts-ct-del').forEach(btn => {
    btn.onclick = async () => {
      const cid = btn.dataset.ctDel;
      const nextList = (Array.isArray(CFG.customThemes) ? CFG.customThemes : []).filter(x => x && x.id !== cid);
      const patch = { customThemes: nextList };
      if (String(CFG.activeTheme || CFG.theme || '').startsWith('custom:' + cid + ':')) {
        patch.theme = 'dark';
        patch.activeTheme = 'dark';
      }
      await patchCfg(patch);
      renderThemeDrawerBody();
    };
  });

  // Bind AI avatar & name
  if ($('tsAiNameSave')) {
    $('tsAiNameSave').onclick = async () => {
      const nm = ($('tsAiNameInp') && $('tsAiNameInp').value || '').trim() || 'Antigravity';
      await patchCfg({ aiName: nm });
      toast('已保存 AI 名称');
      renderThemeDrawerBody();
    };
  }
  if ($('tsAiUpBtn')) {
    $('tsAiUpBtn').onclick = () => {
      const fi = $('tsAiAvatarInput');
      if (!fi) return;
      fi.value = '';
      fi.onchange = async (e) => {
        const file = e.target.files && e.target.files[0];
        if (!file) return;
        try {
          const canonical = await uploadVisualAsset(file, { maxSide: 512, quality: 0.88, force: true, prefix: 'ai_avatar' });
          await patchCfg({ aiAvatar: canonical });
          toast('AI 头像已更新');
          renderThemeDrawerBody();
        } catch (err) {
          toast('AI 头像上传失败：' + err.message);
        }
      };
      fi.click();
    };
  }
  if ($('tsAiClrBtn')) {
    $('tsAiClrBtn').onclick = async () => {
      await patchCfg({ aiAvatar: '' });
      toast('已恢复默认 AI 头像');
      renderThemeDrawerBody();
    };
  }
  body.querySelectorAll('.ts-shape-btn').forEach(btn => {
    btn.onclick = async () => {
      await patchCfg({ aiAvatarShape: btn.dataset.shape });
      renderThemeDrawerBody();
    };
  });
  body.querySelectorAll('[data-think-icon]').forEach(btn => {
    btn.onclick = async () => {
      const st = normalizeThinkIconStyle(btn.dataset.thinkIcon);
      await patchCfg({ thinkIcon: st });
      renderThemeDrawerBody();
    };
  });
  if ($('tsModelAvBindBtn')) {
    $('tsModelAvBindBtn').onclick = async () => {
      const rawKey = ($('tsModelKeyInp') && $('tsModelKeyInp').value || '').trim();
      const selEl = $('model');
      const key = rawKey || (selEl && selEl.value) || '';
      if (!key) { toast('请先选择模型或填写模型/标签键'); return; }
      const nextPatch = {
        modelAvatars: {
          [key]: { avatar: CFG.aiAvatar || '', name: (CFG.aiName || 'Antigravity').trim() },
        },
      };
      await patchCfg(nextPatch);
      toast('已为 ' + key + ' 绑定当前角色头像');
      renderThemeDrawerBody();
    };
  }
  body.querySelectorAll('.ts-mav-rm').forEach(btn => {
    btn.onclick = async () => {
      const mk = btn.dataset.mk;
      if (!mk) return;
      await patchCfg({ modelAvatars: { [mk]: null } });
      if (CFG.modelAvatars) delete CFG.modelAvatars[mk];
      renderThemeDrawerBody();
    };
  });

  // Bind Wallpaper & Mascot
  if ($('tsWpUpBtn')) {
    $('tsWpUpBtn').onclick = () => {
      const fi = $('tsWallpaperInput');
      if (!fi) return;
      fi.value = '';
      fi.onchange = async (e) => {
        const file = e.target.files && e.target.files[0];
        if (!file) return;
        let extracted = null;
        try {
          const mu = await extractMaterialYouFromFile(file, '壁纸取色');
          if (mu.ok) extracted = mu.theme;
        } catch (_) {}
        try {
          const canonical = await uploadVisualAsset(file, { preserveAlpha: true, prefix: 'wallpaper' });
          const patch = { wallpaper: canonical };
          if (extracted) {
            patch.customThemes = [extracted, ...(Array.isArray(CFG.customThemes) ? CFG.customThemes : [])].slice(0, 8);
          }
          await patchCfg(patch);
          toast(extracted ? '壁纸已更新，并已离线提取配套色盘' : '壁纸已更新');
          renderThemeDrawerBody();
        } catch (err) {
          toast('壁纸上传失败：' + err.message);
        }
      };
      fi.click();
    };
  }
  if ($('tsWpClrBtn')) {
    $('tsWpClrBtn').onclick = async () => { await patchCfg({ wallpaper: '' }); renderThemeDrawerBody(); };
  }
  const wpOpRng = $('tsWpOpRng');
  if (wpOpRng) {
    wpOpRng.oninput = () => {
      CFG.wallpaperOpacity = Math.round(Number(wpOpRng.value)) / 100;
      if ($('tsWpOpVal')) $('tsWpOpVal').textContent = wpOpRng.value + '%';
      applyCfg();
    };
    wpOpRng.onchange = () => patchCfg({ wallpaperOpacity: Math.round(Number(wpOpRng.value)) / 100 });
  }
  const wpBlurRng = $('tsWpBlurRng');
  if (wpBlurRng) {
    wpBlurRng.oninput = () => {
      CFG.wallpaperBlur = Number(wpBlurRng.value);
      if ($('tsWpBlurVal')) $('tsWpBlurVal').textContent = wpBlurRng.value + 'px';
      applyCfg();
    };
    wpBlurRng.onchange = () => patchCfg({ wallpaperBlur: Number(wpBlurRng.value) });
  }
  const applyBeautifiedMascotBlob = async (pngBlob) => {
    const fileObj = new File([pngBlob], 'mascot_beautified.png', { type: 'image/png' });
    const canonical = await uploadVisualAsset(fileObj, { preserveAlpha: true, prefix: 'mascot' });
    await patchCfg({ mascotImage: canonical, mascotEnabled: true, mascotStyle: 'peek' });
    toast('美化桌宠已启用');
    renderThemeDrawerBody();
  };
  if ($('tsMascotUpBtn')) {
    $('tsMascotUpBtn').onclick = () => {
      const fi = $('tsMascotInput');
      if (!fi) return;
      fi.value = '';
      fi.onchange = async (e) => {
        const file = e.target.files && e.target.files[0];
        if (!file) return;
        await openMascotBeautifier(file, applyBeautifiedMascotBlob);
      };
      fi.click();
    };
  }
  if ($('tsMascotEditBtn')) {
    $('tsMascotEditBtn').onclick = async () => {
      const curUrl = resolveAssetUrl(CFG.mascotImage || '');
      if (!curUrl) return;
      await openMascotBeautifier(curUrl, applyBeautifiedMascotBlob);
    };
  }
  if ($('tsMascotResetPosBtn')) {
    $('tsMascotResetPosBtn').onclick = async () => {
      await patchCfg({ mascotOffsetX: 0, mascotOffsetY: 0 });
      toast('桌宠已归位');
      renderThemeDrawerBody();
    };
  }
  if ($('tsMascotTgBtn')) {
    $('tsMascotTgBtn').onclick = async () => {
      await patchCfg({ mascotEnabled: !CFG.mascotEnabled });
      renderThemeDrawerBody();
    };
  }
  if ($('tsMascotClrBtn')) {
    $('tsMascotClrBtn').onclick = async () => {
      await patchCfg({ mascotImage: '', mascotEnabled: false });
      renderThemeDrawerBody();
    };
  }
  body.querySelectorAll('[data-mascot-preset]').forEach(btn => {
    btn.onclick = async () => {
      const p = btn.dataset.mascotPreset;
      if (!p) return;
      await patchCfg({ mascotImage: p, mascotEnabled: true });
      renderThemeDrawerBody();
    };
  });
  body.querySelectorAll('.ts-mstyle-btn').forEach(btn => {
    btn.onclick = async () => {
      const st = btn.dataset.mstyle === 'badge' ? 'badge' : 'peek';
      await patchCfg({ mascotStyle: st });
      renderThemeDrawerBody();
    };
  });
  body.querySelectorAll('[data-bubble-col]').forEach(btn => {
    btn.onclick = async () => {
      await patchCfg({ bubbleColor: btn.dataset.bubbleCol || '' });
      renderThemeDrawerBody();
    };
  });
  const bubColInp = $('tsBubbleColorInp');
  if (bubColInp) {
    bubColInp.oninput = () => { CFG.bubbleColor = bubColInp.value; applyCfg(); };
    bubColInp.onchange = async () => { await patchCfg({ bubbleColor: bubColInp.value }); renderThemeDrawerBody(); };
  }
  body.querySelectorAll('[data-composer-col]').forEach(btn => {
    btn.onclick = async () => {
      await patchCfg({ composerColor: btn.dataset.composerCol || '' });
      renderThemeDrawerBody();
    };
  });
  const compColInp = $('tsComposerColorInp');
  if (compColInp) {
    compColInp.oninput = () => { CFG.composerColor = compColInp.value; applyCfg(); };
    compColInp.onchange = async () => { await patchCfg({ composerColor: compColInp.value }); renderThemeDrawerBody(); };
  }
  const panelOpRng = $('tsPanelOpRng');
  if (panelOpRng) {
    panelOpRng.oninput = () => {
      CFG.panelOpacity = Math.round(Number(panelOpRng.value)) / 100;
      if ($('tsPanelOpVal')) $('tsPanelOpVal').textContent = panelOpRng.value + '%';
      applyCfg();
    };
    panelOpRng.onchange = () => patchCfg({ panelOpacity: Math.round(Number(panelOpRng.value)) / 100 });
  }

  // Bind Reading, Avatar & Mascot size sliders
  const bindSlider = (rngId, valId, key, suffix) => {
    const el = $(rngId);
    if (!el) return;
    el.oninput = () => {
      CFG[key] = Number(el.value);
      if ($(valId)) $(valId).textContent = el.value + suffix;
      applyCfg();
    };
    el.onchange = () => patchCfg({ [key]: Number(el.value) });
  };
  bindSlider('tsAvSizeRng', 'tsAvSizeVal', 'avatarSize', 'px');
  bindSlider('tsMascotSizeRng', 'tsMascotSizeVal', 'mascotSize', 'px');
  bindSlider('tsPanelBlurRng', 'tsPanelBlurVal', 'panelBlur', 'px');
  bindSlider('tsBodyFsRng', 'tsBodyFsVal', 'fontSize', 'px');
  bindSlider('tsCodeFsRng', 'tsCodeFsVal', 'codeFontSize', 'px');
  bindSlider('tsReadWRng', 'tsReadWVal', 'readWidth', 'px');
}

export function openThemeStudio() {
  const drawer = ensureThemeDrawer();
  renderThemeDrawerBody();
  drawer.classList.add('on');
  const mask = $('themeDrawerMask');
  if (mask) mask.classList.add('on');
}

export function closeThemeStudio() {
  const drawer = $('themeDrawer');
  const mask = $('themeDrawerMask');
  if (drawer) drawer.classList.remove('on');
  if (mask) mask.classList.remove('on');
}

export function toggleThemeStudio() {
  const drawer = $('themeDrawer');
  if (drawer && drawer.classList.contains('on')) closeThemeStudio();
  else openThemeStudio();
}

export function initThemeStudio() {
  if (_themeStudioInit) return;
  _themeStudioInit = true;
  hydrateThemeCache();
  initMascotDrag();

  if (typeof window !== 'undefined' && window.matchMedia) {
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const onSchemeChange = () => {
      if (String(CFG.themeMode || '') === 'auto' || CFG.dayNightSync) {
        applyCfg();
      }
    };
    if (typeof mq.addEventListener === 'function') mq.addEventListener('change', onSchemeChange);
    else if (typeof mq.addListener === 'function') mq.addListener(onSchemeChange);
  }

  document.addEventListener('keydown', (e) => {
    const drawer = $('themeDrawer');
    if (e.key === 'Escape' && drawer && drawer.classList.contains('on')) {
      closeThemeStudio();
    }
  });
}
