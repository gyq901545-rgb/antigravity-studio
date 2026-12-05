/**
 * Custom Mascot Beautifier Studio (Zero-Dependency Canvas 2D Engine + Live Dock Preview).
 * Transforms arbitrary user photos (including tall vertical phone screenshots/portraits)
 * into harmonious, transparent-PNG chatbox dock mascots:
 * - Circle Sticker (圆徽贴纸): 1:1 smart portrait crop + die-cut rim + specular highlight
 * - Acrylic Standee (亚克力立牌): squircle charm + glossy diagonal glass sheen + border
 * - Mini Polaroid (拍立得小卡): gently tilted matte photo card perched on composer edge
 * - Soft Blend (柔边融合): radial feathered vignette + bottom melt with zero hard edges
 * - Smart Cutout (智能去底): edge-connected flood-fill background removal + vinyl white outline
 * - Raw Transparent (原图透明): tight alpha trim anchored bottom-center for pre-cut PNGs
 */
import { $, esc, toast } from '../core/dom-events.js';
import { iconSvg } from '../core/icons.js';

export const MASCOT_BEAUTIFY_STYLES = [
  { id: 'circle', name: '圆徽贴纸', hint: '圆形徽章 + 贴纸描边，百搭所有照片' },
  { id: 'squircle', name: '亚克力立牌', hint: '圆角立牌 + 玻璃高光，适合人物/萌宠' },
  { id: 'polaroid', name: '拍立得小卡', hint: '微倾拍立得相纸，俏皮挂在输入框角' },
  { id: 'soft', name: '柔边融合', hint: '边缘羽化渐变，柔和融入背景无硬框' },
  { id: 'cutout', name: '智能去底', hint: '自动抠除纯色/浅色背景，可选贴纸白边' },
  { id: 'raw', name: '原图透明', hint: '保留透明 PNG 轮廓，自动裁去多余留白' },
];

/**
 * Decode a File, Blob, or image URL into an HTMLImageElement.
 */
export function loadImageElement(source) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = 'anonymous';
    let revokeUrl = '';
    img.onload = () => {
      if (revokeUrl) {
        try { URL.revokeObjectURL(revokeUrl); } catch (_) {}
      }
      resolve(img);
    };
    img.onerror = () => {
      if (revokeUrl) {
        try { URL.revokeObjectURL(revokeUrl); } catch (_) {}
      }
      reject(new Error('图片解码失败，请换一张常见格式图片'));
    };
    if (typeof source === 'string') {
      img.src = source;
    } else if (source instanceof Blob) {
      revokeUrl = URL.createObjectURL(source);
      img.src = revokeUrl;
    } else {
      reject(new Error('不支持的图片来源'));
    }
  });
}

/**
 * Analyze image dimensions, aspect ratio, and whether it already has meaningful transparency.
 */
export function analyzeImageMetrics(img) {
  const sw = img.naturalWidth || img.width || 1;
  const sh = img.naturalHeight || img.height || 1;
  const aspect = sw / sh;
  const SAMPLE = 96;
  let alphaRatio = 0;
  try {
    const c = document.createElement('canvas');
    c.width = SAMPLE;
    c.height = SAMPLE;
    const ctx = c.getContext('2d', { willReadFrequently: true });
    if (ctx) {
      ctx.clearRect(0, 0, SAMPLE, SAMPLE);
      ctx.drawImage(img, 0, 0, SAMPLE, SAMPLE);
      const data = ctx.getImageData(0, 0, SAMPLE, SAMPLE).data;
      let transparent = 0;
      const total = SAMPLE * SAMPLE;
      for (let i = 3; i < data.length; i += 4) {
        if (data[i] < 220) transparent++;
      }
      alphaRatio = transparent / total;
    }
  } catch (_) {
    alphaRatio = 0;
  }
  const hasAlpha = alphaRatio > 0.06;
  const isPortrait = sh > sw * 1.15;
  const isLandscape = sw > sh * 1.15;
  const isExtremeAspect = aspect < 0.72 || aspect > 1.45;
  return {
    width: sw,
    height: sh,
    aspect,
    alphaRatio,
    hasAlpha,
    isPortrait,
    isLandscape,
    isExtremeAspect,
  };
}

function drawRoundedRectPath(ctx, x, y, w, h, r) {
  const rr = Math.max(0, Math.min(r, w / 2, h / 2));
  ctx.beginPath();
  ctx.moveTo(x + rr, y);
  ctx.arcTo(x + w, y, x + w, y + h, rr);
  ctx.arcTo(x + w, y + h, x, y + h, rr);
  ctx.arcTo(x, y + h, x, y, rr);
  ctx.arcTo(x, y, x + w, y, rr);
  ctx.closePath();
}

/**
 * Compute square source-crop coordinates given panX/panY in [-1, 1] and zoom >= 1.
 */
export function computeSquareCrop(sw, sh, zoom, panX, panY) {
  const z = Math.max(1, Math.min(3.5, Number(zoom) || 1));
  const baseSide = Math.min(sw, sh);
  const cropSide = baseSide / z;
  const maxDx = Math.max(0, (sw - cropSide) / 2);
  const maxDy = Math.max(0, (sh - cropSide) / 2);
  const cx = sw / 2 + Math.max(-1, Math.min(1, Number(panX) || 0)) * maxDx;
  const cy = sh / 2 + Math.max(-1, Math.min(1, Number(panY) || 0)) * maxDy;
  return {
    sx: Math.max(0, Math.min(sw - cropSide, cx - cropSide / 2)),
    sy: Math.max(0, Math.min(sh - cropSide, cy - cropSide / 2)),
    sSize: cropSide,
  };
}

/**
 * Edge-connected flood-fill background removal with smooth anti-aliased boundary feather.
 */
function applyEdgeCutout(ctx, size, tolerance, pad) {
  const imgData = ctx.getImageData(0, 0, size, size);
  const d = imgData.data;
  const tol = Math.max(8, Math.min(110, Number(tolerance) || 34));
  const tolSq = tol * tol;
  const softTol = tol + 18;
  const softTolSq = softTol * softTol;
  const p = Math.max(0, Math.min(Math.floor(size / 4), Math.round(Number(pad) || 0)));
  const xMin = p;
  const xMax = size - 1 - p;
  const yMin = p;
  const yMax = size - 1 - p;

  // Sample perimeter pixels along the actual drawn photo border
  const samples = [];
  const span = Math.max(1, xMax - xMin);
  const step = Math.max(1, Math.floor(span / 24));
  const pushSample = (x, y) => {
    const idx = (y * size + x) * 4;
    if (d[idx + 3] > 200) {
      samples.push([d[idx], d[idx + 1], d[idx + 2]]);
    }
  };
  for (let x = xMin; x <= xMax; x += step) {
    pushSample(x, yMin);
    pushSample(x, yMax);
  }
  for (let y = yMin; y <= yMax; y += step) {
    pushSample(xMin, y);
    pushSample(xMax, y);
  }
  if (!samples.length) return;

  // Cluster perimeter samples into up to 4 representative border colors
  const centers = [samples[0]];
  for (const s of samples) {
    let near = false;
    for (const c of centers) {
      const dr = s[0] - c[0], dg = s[1] - c[1], db = s[2] - c[2];
      if (dr * dr + dg * dg + db * db < 1500) { near = true; break; }
    }
    if (!near && centers.length < 4) centers.push(s);
  }

  const distSqToBg = (r, g, b) => {
    let best = 1e9;
    for (let i = 0; i < centers.length; i++) {
      const c = centers[i];
      const dr = r - c[0], dg = g - c[1], db = b - c[2];
      const dist = dr * dr + dg * dg + db * db;
      if (dist < best) best = dist;
    }
    return best;
  };

  const visited = new Uint8Array(size * size);
  const bgMask = new Uint8Array(size * size);
  const queue = new Int32Array(size * size);
  let qHead = 0, qTail = 0;

  const trySeed = (x, y) => {
    const pos = y * size + x;
    if (visited[pos]) return;
    const idx = pos * 4;
    if (d[idx + 3] < 20 || distSqToBg(d[idx], d[idx + 1], d[idx + 2]) <= tolSq) {
      visited[pos] = 1;
      bgMask[pos] = 1;
      queue[qTail++] = pos;
    }
  };

  for (let x = xMin; x <= xMax; x++) {
    trySeed(x, yMin);
    trySeed(x, yMax);
  }
  for (let y = yMin + 1; y < yMax; y++) {
    trySeed(xMin, y);
    trySeed(xMax, y);
  }

  // BFS flood-fill from image border
  while (qHead < qTail) {
    const pos = queue[qHead++];
    const x = pos % size;
    const y = (pos - x) / size;
    const pIdx = pos * 4;
    const pr = d[pIdx], pg = d[pIdx + 1], pb = d[pIdx + 2];

    const neighbors = [];
    if (x > 0) neighbors.push(pos - 1);
    if (x < size - 1) neighbors.push(pos + 1);
    if (y > 0) neighbors.push(pos - size);
    if (y < size - 1) neighbors.push(pos + size);

    for (let i = 0; i < neighbors.length; i++) {
      const nPos = neighbors[i];
      if (visited[nPos]) continue;
      const nIdx = nPos * 4;
      const nr = d[nIdx], ng = d[nIdx + 1], nb = d[nIdx + 2];
      const dBg = distSqToBg(nr, ng, nb);
      const dr = nr - pr, dg = ng - pg, db = nb - pb;
      const dLocal = dr * dr + dg * dg + db * db;
      if (d[nIdx + 3] < 20 || dBg <= tolSq || (dBg <= softTolSq && dLocal <= tolSq * 0.45)) {
        visited[nPos] = 1;
        bgMask[nPos] = 1;
        queue[qTail++] = nPos;
      }
    }
  }

  // Apply transparent mask + 1px soft feather on boundary pixels
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const pos = y * size + x;
      const idx = pos * 4;
      if (bgMask[pos]) {
        d[idx + 3] = 0;
      } else {
        // Check if adjacent to background for anti-aliased feathering
        let bgAdj = 0;
        if (x > 0 && bgMask[pos - 1]) bgAdj++;
        if (x < size - 1 && bgMask[pos + 1]) bgAdj++;
        if (y > 0 && bgMask[pos - size]) bgAdj++;
        if (y < size - 1 && bgMask[pos + size]) bgAdj++;
        if (bgAdj > 0) {
          const dBg = Math.sqrt(distSqToBg(d[idx], d[idx + 1], d[idx + 2]));
          if (dBg < softTol) {
            const keep = Math.max(0.15, Math.min(1, (dBg - tol * 0.7) / Math.max(8, softTol - tol * 0.7)));
            d[idx + 3] = Math.round(d[idx + 3] * keep);
          } else if (bgAdj >= 3) {
            d[idx + 3] = Math.round(d[idx + 3] * 0.55);
          }
        }
      }
    }
  }
  ctx.putImageData(imgData, 0, 0);
}

/**
 * Draw a crisp white die-cut vinyl sticker outline behind a transparent foreground canvas.
 */
function compositeStickerOutline(targetCtx, fgCanvas, size, strokePx) {
  const maskCanvas = document.createElement('canvas');
  maskCanvas.width = size;
  maskCanvas.height = size;
  const mctx = maskCanvas.getContext('2d');
  if (!mctx) return;

  // Turn foreground into pure white silhouette
  mctx.drawImage(fgCanvas, 0, 0);
  mctx.globalCompositeOperation = 'source-in';
  mctx.fillStyle = '#ffffff';
  mctx.fillRect(0, 0, size, size);

  // Stamp silhouette around a ring of 16 angles to create smooth die-cut border
  const steps = 16;
  targetCtx.save();
  targetCtx.shadowColor = 'rgba(0, 0, 0, 0.22)';
  targetCtx.shadowBlur = Math.max(4, Math.round(size * 0.022));
  targetCtx.shadowOffsetY = Math.max(2, Math.round(size * 0.01));
  for (let i = 0; i < steps; i++) {
    const a = (i / steps) * Math.PI * 2;
    targetCtx.drawImage(maskCanvas, Math.cos(a) * strokePx, Math.sin(a) * strokePx);
  }
  targetCtx.shadowColor = 'transparent';
  targetCtx.drawImage(fgCanvas, 0, 0);
  targetCtx.restore();
}

/**
 * Find tight non-transparent bounding box of an image (used by 'raw' mode).
 */
function findAlphaBounds(img) {
  const sw = img.naturalWidth || img.width || 1;
  const sh = img.naturalHeight || img.height || 1;
  const MAX = 160;
  const scale = Math.min(1, MAX / Math.max(sw, sh));
  const w = Math.max(1, Math.round(sw * scale));
  const h = Math.max(1, Math.round(sh * scale));
  try {
    const c = document.createElement('canvas');
    c.width = w;
    c.height = h;
    const ctx = c.getContext('2d', { willReadFrequently: true });
    if (!ctx) return { x: 0, y: 0, w: sw, h: sh };
    ctx.drawImage(img, 0, 0, w, h);
    const data = ctx.getImageData(0, 0, w, h).data;
    let minX = w, minY = h, maxX = -1, maxY = -1;
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        if (data[(y * w + x) * 4 + 3] > 20) {
          if (x < minX) minX = x;
          if (x > maxX) maxX = x;
          if (y < minY) minY = y;
          if (y > maxY) maxY = y;
        }
      }
    }
    if (maxX < minX || maxY < minY) return { x: 0, y: 0, w: sw, h: sh };
    return {
      x: Math.max(0, Math.floor(minX / scale)),
      y: Math.max(0, Math.floor(minY / scale)),
      w: Math.min(sw, Math.ceil((maxX - minX + 1) / scale)),
      h: Math.min(sh, Math.ceil((maxY - minY + 1) / scale)),
    };
  } catch (_) {
    return { x: 0, y: 0, w: sw, h: sh };
  }
}

/**
 * Render the beautified mascot onto a target Canvas (transparent background, square outSize x outSize).
 */
export function renderBeautifiedMascot(img, opts, targetCanvas) {
  const o = opts || {};
  const style = String(o.style || 'circle');
  const zoom = Math.max(1, Math.min(3.5, Number(o.zoom) || 1));
  const panX = Math.max(-1, Math.min(1, Number(o.panX) || 0));
  const panY = Math.max(-1, Math.min(1, Number(o.panY) || 0));
  const stickerBorder = o.stickerBorder !== false;
  const enhance = o.enhance !== false;
  const cutoutTolerance = Math.max(8, Math.min(110, Number(o.cutoutTolerance) || 34));

  const size = targetCanvas.width || 512;
  targetCanvas.height = size;
  const ctx = targetCanvas.getContext('2d', { willReadFrequently: true });
  if (!ctx) return targetCanvas;
  ctx.clearRect(0, 0, size, size);

  const sw = img.naturalWidth || img.width || 1;
  const sh = img.naturalHeight || img.height || 1;
  const crop = computeSquareCrop(sw, sh, zoom, panX, panY);
  const filterStr = enhance ? 'contrast(1.05) saturate(1.09) brightness(1.02)' : 'none';

  if (style === 'circle') {
    const cx = size / 2;
    const cy = size / 2;
    const outerR = size * 0.44;
    const borderW = stickerBorder ? size * 0.044 : 0;
    const imgR = outerR - borderW;

    if (stickerBorder) {
      ctx.save();
      ctx.shadowColor = 'rgba(0, 0, 0, 0.26)';
      ctx.shadowBlur = size * 0.045;
      ctx.shadowOffsetY = size * 0.016;
      ctx.beginPath();
      ctx.arc(cx, cy, outerR, 0, Math.PI * 2);
      ctx.fillStyle = 'rgba(255, 255, 255, 0.96)';
      ctx.fill();
      ctx.restore();
    }

    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, imgR, 0, Math.PI * 2);
    ctx.closePath();
    ctx.clip();
    ctx.filter = filterStr;
    ctx.drawImage(img, crop.sx, crop.sy, crop.sSize, crop.sSize, cx - imgR, cy - imgR, imgR * 2, imgR * 2);
    ctx.filter = 'none';

    // Subtle specular sheen for enamel/acrylic badge feel
    const sheen = ctx.createLinearGradient(cx - imgR, cy - imgR, cx + imgR * 0.5, cy + imgR * 0.35);
    sheen.addColorStop(0, 'rgba(255, 255, 255, 0.24)');
    sheen.addColorStop(0.45, 'rgba(255, 255, 255, 0.03)');
    sheen.addColorStop(1, 'rgba(255, 255, 255, 0)');
    ctx.fillStyle = sheen;
    ctx.fillRect(cx - imgR, cy - imgR, imgR * 2, imgR * 2);

    // Delicate inner rim
    ctx.beginPath();
    ctx.arc(cx, cy, imgR - 0.5, 0, Math.PI * 2);
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.32)';
    ctx.lineWidth = Math.max(1.5, size * 0.006);
    ctx.stroke();
    ctx.restore();
    return targetCanvas;
  }

  if (style === 'squircle') {
    const padX = size * 0.09;
    const padTop = size * 0.10;
    const boxSize = size - padX * 2;
    const borderW = stickerBorder ? size * 0.038 : 0;
    const outerR = boxSize * 0.28;
    const innerR = Math.max(4, outerR - borderW * 0.85);

    if (stickerBorder) {
      ctx.save();
      ctx.shadowColor = 'rgba(0, 0, 0, 0.26)';
      ctx.shadowBlur = size * 0.045;
      ctx.shadowOffsetY = size * 0.018;
      drawRoundedRectPath(ctx, padX, padTop, boxSize, boxSize, outerR);
      ctx.fillStyle = 'rgba(255, 255, 255, 0.94)';
      ctx.fill();
      ctx.restore();
    }

    const ix = padX + borderW;
    const iy = padTop + borderW;
    const is = boxSize - borderW * 2;
    ctx.save();
    drawRoundedRectPath(ctx, ix, iy, is, is, innerR);
    ctx.clip();
    ctx.filter = filterStr;
    ctx.drawImage(img, crop.sx, crop.sy, crop.sSize, crop.sSize, ix, iy, is, is);
    ctx.filter = 'none';

    // Diagonal acrylic glass sheen
    const sheen = ctx.createLinearGradient(ix, iy, ix + is * 0.85, iy + is * 0.75);
    sheen.addColorStop(0, 'rgba(255, 255, 255, 0.28)');
    sheen.addColorStop(0.32, 'rgba(255, 255, 255, 0.06)');
    sheen.addColorStop(0.55, 'rgba(255, 255, 255, 0)');
    ctx.fillStyle = sheen;
    ctx.fillRect(ix, iy, is, is);

    drawRoundedRectPath(ctx, ix + 1, iy + 1, is - 2, is - 2, innerR);
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.35)';
    ctx.lineWidth = Math.max(1.5, size * 0.006);
    ctx.stroke();
    ctx.restore();
    return targetCanvas;
  }

  if (style === 'polaroid') {
    ctx.save();
    ctx.translate(size / 2, size * 0.51);
    ctx.rotate((-4.2 * Math.PI) / 180);

    const cardW = size * 0.78;
    const cardH = size * 0.86;
    const cardX = -cardW / 2;
    const cardY = -cardH / 2;
    const cardR = size * 0.035;

    ctx.shadowColor = 'rgba(0, 0, 0, 0.28)';
    ctx.shadowBlur = size * 0.045;
    ctx.shadowOffsetY = size * 0.02;
    drawRoundedRectPath(ctx, cardX, cardY, cardW, cardH, cardR);
    ctx.fillStyle = '#faf9f5';
    ctx.fill();
    ctx.shadowColor = 'transparent';

    // Subtle paper border
    ctx.strokeStyle = 'rgba(0, 0, 0, 0.07)';
    ctx.lineWidth = Math.max(1, size * 0.004);
    ctx.stroke();

    const margin = size * 0.052;
    const photoSize = cardW - margin * 2;
    const px = cardX + margin;
    const py = cardY + margin;
    const pr = size * 0.018;

    ctx.save();
    drawRoundedRectPath(ctx, px, py, photoSize, photoSize, pr);
    ctx.clip();
    ctx.filter = filterStr;
    ctx.drawImage(img, crop.sx, crop.sy, crop.sSize, crop.sSize, px, py, photoSize, photoSize);
    ctx.filter = 'none';
    ctx.restore();

    // Subtle inner photo stroke
    drawRoundedRectPath(ctx, px, py, photoSize, photoSize, pr);
    ctx.strokeStyle = 'rgba(0, 0, 0, 0.08)';
    ctx.lineWidth = Math.max(1, size * 0.003);
    ctx.stroke();

    // Tiny translucent tape accent on top edge
    ctx.fillStyle = 'rgba(255, 255, 255, 0.52)';
    drawRoundedRectPath(ctx, -size * 0.09, cardY - size * 0.018, size * 0.18, size * 0.044, size * 0.01);
    ctx.fill();
    ctx.restore();
    return targetCanvas;
  }

  if (style === 'soft') {
    const pad = size * 0.05;
    const drawS = size - pad * 2;
    const work = document.createElement('canvas');
    work.width = size;
    work.height = size;
    const wctx = work.getContext('2d');
    if (wctx) {
      wctx.filter = filterStr;
      wctx.drawImage(img, crop.sx, crop.sy, crop.sSize, crop.sSize, pad, pad, drawS, drawS);
      wctx.filter = 'none';

      // Radial soft edge feather
      wctx.globalCompositeOperation = 'destination-in';
      const grad = wctx.createRadialGradient(size / 2, size * 0.47, size * 0.24, size / 2, size * 0.49, size * 0.47);
      grad.addColorStop(0, 'rgba(0, 0, 0, 1)');
      grad.addColorStop(0.68, 'rgba(0, 0, 0, 0.96)');
      grad.addColorStop(0.88, 'rgba(0, 0, 0, 0.35)');
      grad.addColorStop(1, 'rgba(0, 0, 0, 0)');
      wctx.fillStyle = grad;
      wctx.fillRect(0, 0, size, size);

      // Gentle bottom melt so it blends into the composer border (must cover full canvas for destination-in)
      const bGrad = wctx.createLinearGradient(0, 0, 0, size);
      bGrad.addColorStop(0, 'rgba(0, 0, 0, 1)');
      bGrad.addColorStop(0.74, 'rgba(0, 0, 0, 1)');
      bGrad.addColorStop(0.96, 'rgba(0, 0, 0, 0)');
      wctx.fillStyle = bGrad;
      wctx.fillRect(0, 0, size, size);

      ctx.drawImage(work, 0, 0);
    }
    return targetCanvas;
  }

  if (style === 'cutout') {
    const pad = Math.round(size * 0.08);
    const inner = size - pad * 2;
    const work = document.createElement('canvas');
    work.width = size;
    work.height = size;
    const wctx = work.getContext('2d', { willReadFrequently: true });
    if (wctx) {
      wctx.filter = filterStr;
      wctx.drawImage(img, crop.sx, crop.sy, crop.sSize, crop.sSize, pad, pad, inner, inner);
      wctx.filter = 'none';
      applyEdgeCutout(wctx, size, cutoutTolerance, pad);
      if (stickerBorder) {
        compositeStickerOutline(ctx, work, size, Math.max(3, Math.round(size * 0.022)));
      } else {
        ctx.drawImage(work, 0, 0);
      }
    }
    return targetCanvas;
  }

  // 'raw': tight alpha trim, bottom-center anchored, optional die-cut white outline
  const bounds = findAlphaBounds(img);
  const pad = Math.round(size * 0.06);
  const avail = size - pad * 2;
  const scale = Math.min(avail / bounds.w, avail / bounds.h);
  const dw = Math.round(bounds.w * scale);
  const dh = Math.round(bounds.h * scale);
  const dx = Math.round((size - dw) / 2);
  const dy = Math.round(size - pad - dh);

  const work = document.createElement('canvas');
  work.width = size;
  work.height = size;
  const wctx = work.getContext('2d');
  if (wctx) {
    wctx.filter = filterStr;
    wctx.drawImage(img, bounds.x, bounds.y, bounds.w, bounds.h, dx, dy, dw, dh);
    wctx.filter = 'none';
    if (stickerBorder) {
      compositeStickerOutline(ctx, work, size, Math.max(3, Math.round(size * 0.02)));
    } else {
      ctx.drawImage(work, 0, 0);
    }
  }
  return targetCanvas;
}

/**
 * Open the interactive Mascot Beautifier Modal for an uploaded File/Blob or existing image URL.
 * Calls onApply(pngBlob, meta) when the user clicks "应用美化桌宠".
 */
export async function openMascotBeautifier(source, onApply) {
  let img;
  try {
    img = await loadImageElement(source);
  } catch (err) {
    toast(String((err && err.message) || err || '无法读取图片'));
    return;
  }

  const metrics = analyzeImageMetrics(img);
  const state = {
    style: metrics.hasAlpha ? 'raw' : 'circle',
    zoom: metrics.hasAlpha ? 1.0 : (metrics.isPortrait ? 1.12 : 1.04),
    panX: 0,
    panY: metrics.hasAlpha ? 0 : (metrics.isPortrait ? -0.32 : 0),
    stickerBorder: !metrics.hasAlpha,
    enhance: !metrics.hasAlpha,
    cutoutTolerance: 36,
  };

  // Remove any stale modal instance
  const prev = $('mascotStudioOverlay');
  if (prev) prev.remove();

  const aspectBadge = metrics.hasAlpha
    ? '已识别透明 PNG · 自动贴合边缘'
    : (metrics.isExtremeAspect
      ? '检测到' + (metrics.isPortrait ? '竖屏长图' : '宽幅长图') + ' · 已自动构图美化'
      : '已自动转为贴纸桌宠 · 可拖动微调');

  const overlay = document.createElement('div');
  overlay.id = 'mascotStudioOverlay';
  overlay.className = 'ms-overlay';
  overlay.setAttribute('role', 'dialog');
  overlay.setAttribute('aria-modal', 'true');
  overlay.setAttribute('aria-label', '自定义桌宠美化工作台');
  overlay.innerHTML =
    '<div class="ms-card">' +
      '<div class="ms-hd">' +
        '<div class="ms-title">' + iconSvg('sparkles', { size: 16 }) + '<span>桌宠美化工作台</span></div>' +
        '<button type="button" class="iconbtn ms-close" id="msCloseBtn" aria-label="关闭">' + iconSvg('x', { size: 16 }) + '</button>' +
      '</div>' +
      '<div class="ms-bd">' +
        '<div class="ms-stage" id="msStage" title="按住拖动调整照片位置">' +
          '<div class="ms-badge-hint">' + esc(aspectBadge) + '</div>' +
          '<div class="ms-mock-dock">' +
            '<div class="ms-mock-mascot" id="msDragTarget">' +
              '<canvas id="msPreviewCanvas" width="256" height="256"></canvas>' +
            '</div>' +
            '<div class="ms-mock-input">' +
              '<span class="ms-mock-ph">输入消息…（拖动上方桌宠可调整构图）</span>' +
              '<span class="ms-mock-send"></span>' +
            '</div>' +
          '</div>' +
        '</div>' +
        '<div class="ms-sec-lbl">美化样式</div>' +
        '<div class="ms-style-grid" id="msStyleGrid">' +
          MASCOT_BEAUTIFY_STYLES.map(st =>
            '<button type="button" class="ms-style-btn' + (state.style === st.id ? ' on' : '') + '" data-ms-style="' + st.id + '" title="' + esc(st.hint) + '">' +
              '<span>' + esc(st.name) + '</span>' +
            '</button>'
          ).join('') +
        '</div>' +
        '<div class="ms-style-hint" id="msStyleHint"></div>' +
        '<div class="ms-ctrl-row" id="msZoomRow">' +
          '<div class="ms-ctrl-hd"><span>画面缩放</span><span class="tsd-mono" id="msZoomVal"></span></div>' +
          '<div class="ms-zoom-line">' +
            '<input type="range" id="msZoomRng" min="100" max="300" step="2" value="' + Math.round(state.zoom * 100) + '">' +
            '<button type="button" class="btn ghost sm" id="msResetCropBtn" style="width:auto">复位</button>' +
          '</div>' +
        '</div>' +
        '<div class="ms-ctrl-row" id="msTolRow" style="display:none">' +
          '<div class="ms-ctrl-hd"><span>去底容差（越大抠得越干净）</span><span class="tsd-mono" id="msTolVal">' + state.cutoutTolerance + '</span></div>' +
          '<input type="range" id="msTolRng" min="12" max="90" step="2" value="' + state.cutoutTolerance + '">' +
        '</div>' +
        '<div class="ms-toggles">' +
          '<button type="button" class="btn ghost sm ms-tog' + (state.stickerBorder ? ' on' : '') + '" id="msBorderTog">贴纸白边</button>' +
          '<button type="button" class="btn ghost sm ms-tog' + (state.enhance ? ' on' : '') + '" id="msEnhanceTog">色彩润色</button>' +
        '</div>' +
      '</div>' +
      '<div class="ms-ft">' +
        '<button type="button" class="btn ghost sm" id="msCancelBtn" style="width:auto">取消</button>' +
        '<button type="button" class="btn primary sm" id="msApplyBtn" style="width:auto">应用美化桌宠</button>' +
      '</div>' +
    '</div>';

  document.body.appendChild(overlay);

  const canvas = $('msPreviewCanvas');
  const styleHintEl = $('msStyleHint');
  const zoomRow = $('msZoomRow');
  const zoomRng = $('msZoomRng');
  const zoomVal = $('msZoomVal');
  const tolRow = $('msTolRow');
  const tolRng = $('msTolRng');
  const tolVal = $('msTolVal');
  const borderTog = $('msBorderTog');
  const enhanceTog = $('msEnhanceTog');
  const applyBtn = $('msApplyBtn');
  const stage = $('msStage');

  let rafId = 0;
  const scheduleRender = () => {
    if (rafId) return;
    rafId = requestAnimationFrame(() => {
      rafId = 0;
      renderBeautifiedMascot(img, state, canvas);
    });
  };

  const syncUi = () => {
    overlay.querySelectorAll('[data-ms-style]').forEach(btn => {
      btn.classList.toggle('on', btn.dataset.msStyle === state.style);
    });
    const meta = MASCOT_BEAUTIFY_STYLES.find(s => s.id === state.style);
    if (styleHintEl) styleHintEl.textContent = meta ? meta.hint : '';
    if (zoomRow) zoomRow.style.display = state.style === 'raw' ? 'none' : '';
    if (zoomVal) zoomVal.textContent = state.zoom.toFixed(2) + '×';
    if (zoomRng) zoomRng.value = String(Math.round(state.zoom * 100));
    if (tolRow) tolRow.style.display = state.style === 'cutout' ? '' : 'none';
    if (tolVal) tolVal.textContent = String(state.cutoutTolerance);
    if (borderTog) {
      borderTog.style.display = (state.style === 'polaroid' || state.style === 'soft') ? 'none' : '';
      borderTog.classList.toggle('on', state.stickerBorder);
    }
    if (enhanceTog) enhanceTog.classList.toggle('on', state.enhance);
    scheduleRender();
  };

  const closeModal = () => {
    if (rafId) cancelAnimationFrame(rafId);
    document.removeEventListener('keydown', onKey);
    overlay.remove();
  };
  const onKey = (e) => {
    if (e.key === 'Escape') closeModal();
  };
  document.addEventListener('keydown', onKey);

  overlay.onclick = (e) => { if (e.target === overlay) closeModal(); };
  $('msCloseBtn').onclick = closeModal;
  $('msCancelBtn').onclick = closeModal;

  overlay.querySelectorAll('[data-ms-style]').forEach(btn => {
    btn.onclick = () => {
      state.style = btn.dataset.msStyle;
      if (state.style === 'raw') state.stickerBorder = false;
      else if (state.style === 'circle' || state.style === 'squircle' || state.style === 'cutout') state.stickerBorder = true;
      syncUi();
    };
  });

  if (zoomRng) {
    zoomRng.oninput = () => {
      state.zoom = Math.max(1, Math.min(3, Number(zoomRng.value) / 100));
      if (zoomVal) zoomVal.textContent = state.zoom.toFixed(2) + '×';
      scheduleRender();
    };
  }
  if ($('msResetCropBtn')) {
    $('msResetCropBtn').onclick = () => {
      state.zoom = metrics.isPortrait ? 1.12 : 1.04;
      state.panX = 0;
      state.panY = metrics.isPortrait ? -0.32 : 0;
      syncUi();
    };
  }
  if (tolRng) {
    tolRng.oninput = () => {
      state.cutoutTolerance = Number(tolRng.value);
      if (tolVal) tolVal.textContent = String(state.cutoutTolerance);
      scheduleRender();
    };
  }
  if (borderTog) {
    borderTog.onclick = () => {
      state.stickerBorder = !state.stickerBorder;
      syncUi();
    };
  }
  if (enhanceTog) {
    enhanceTog.onclick = () => {
      state.enhance = !state.enhance;
      syncUi();
    };
  }

  // Pointer drag-to-pan on the preview stage (mouse & touch)
  let dragging = false;
  let startX = 0, startY = 0, basePanX = 0, basePanY = 0;
  if (stage) {
    stage.onpointerdown = (e) => {
      if (state.style === 'raw') return;
      dragging = true;
      startX = e.clientX;
      startY = e.clientY;
      basePanX = state.panX;
      basePanY = state.panY;
      try { stage.setPointerCapture(e.pointerId); } catch (_) {}
    };
    stage.onpointermove = (e) => {
      if (!dragging) return;
      const dx = (e.clientX - startX) / 72;
      const dy = (e.clientY - startY) / 72;
      state.panX = Math.max(-1, Math.min(1, basePanX - dx));
      state.panY = Math.max(-1, Math.min(1, basePanY - dy));
      scheduleRender();
    };
    const endDrag = (e) => {
      if (!dragging) return;
      dragging = false;
      try { stage.releasePointerCapture(e.pointerId); } catch (_) {}
    };
    stage.onpointerup = endDrag;
    stage.onpointercancel = endDrag;
  }

  // Export crisp 512x512 transparent PNG and hand to onApply
  applyBtn.onclick = async () => {
    applyBtn.disabled = true;
    applyBtn.textContent = '生成中…';
    try {
      const exportCanvas = document.createElement('canvas');
      exportCanvas.width = 512;
      exportCanvas.height = 512;
      renderBeautifiedMascot(img, state, exportCanvas);
      const blob = await new Promise((resolve, reject) => {
        exportCanvas.toBlob(b => (b ? resolve(b) : reject(new Error('PNG 导出失败'))), 'image/png');
      });
      if (typeof onApply === 'function') {
        await onApply(blob, { ...state, metrics });
      }
      closeModal();
    } catch (err) {
      toast('桌宠生成失败：' + ((err && err.message) || err));
      applyBtn.disabled = false;
      applyBtn.textContent = '应用美化桌宠';
    }
  };

  syncUi();
}
