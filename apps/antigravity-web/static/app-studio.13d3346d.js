(() => {
  // frontend/src/core/api-auth.js
  var qs = new URLSearchParams(location.search);
  var TOKEN = qs.get("t") || localStorage.getItem("atok") || "";
  if (qs.get("t")) {
    localStorage.setItem("atok", qs.get("t"));
    const cleanUrl = new URL(location.href);
    cleanUrl.searchParams.delete("t");
    history.replaceState({}, "", cleanUrl.pathname + cleanUrl.search + cleanUrl.hash);
  }
  function getToken() {
    return TOKEN;
  }
  function hasToken() {
    return Boolean(TOKEN);
  }
  function getBasePrefix() {
    return (window.__AGY_BASE__ || "").replace(/\/+$/, "");
  }
  function prefixUrl(pathOrUrl) {
    const raw = String(pathOrUrl || "");
    if (!raw) return "";
    if (/^(?:https?:|data:|blob:)/i.test(raw)) return raw;
    const base = getBasePrefix();
    if (!base) return raw;
    if (raw === base || raw.startsWith(base + "/")) return raw;
    return base + (raw.startsWith("/") ? raw : "/" + raw);
  }
  var hdrs = () => ({ "content-type": "application/json", "x-local-token": TOKEN });
  function apiFetch(url, opts) {
    const init = Object.assign({}, opts || {});
    if (!init.headers) init.headers = hdrs();
    return fetch(url, init);
  }
  var _authCookieReady = false;
  async function ensureAuthCookie() {
    if (_authCookieReady || !TOKEN) return _authCookieReady;
    try {
      const r = await fetch("/api/auth/session", { method: "POST", headers: hdrs(), body: "{}" });
      if (r.ok) _authCookieReady = true;
    } catch (_) {
    }
    return _authCookieReady;
  }
  function showTokenGate(logEl) {
    if (!logEl) return;
    logEl.innerHTML = "";
    const box = document.createElement("div");
    box.className = "tip";
    box.style.cssText = "text-align:center;padding:24px 16px";
    box.innerHTML = '<div style="font-size:15px;color:var(--txt);margin-bottom:8px">需要访问令牌</div><div style="font-size:12.5px;color:var(--dim2);margin-bottom:14px">粘贴 token，或直接用带 ?t= 的链接打开</div>';
    const row = document.createElement("div");
    row.style.cssText = "display:flex;gap:8px;max-width:380px;margin:0 auto";
    const ip = document.createElement("input");
    ip.className = "in";
    ip.placeholder = "ag-xxxxxxxx";
    ip.style.flex = "1";
    const bt = document.createElement("button");
    bt.className = "btn";
    bt.textContent = "进入";
    row.appendChild(ip);
    row.appendChild(bt);
    box.appendChild(row);
    const hint = document.createElement("div");
    hint.style.cssText = "font-size:11.5px;color:var(--dim2);margin-top:12px";
    hint.textContent = "完整链接示例：" + location.origin + "/?t=你的token";
    box.appendChild(hint);
    logEl.appendChild(box);
    const go = () => {
      const v = ip.value.trim();
      if (!v) return;
      localStorage.setItem("atok", v);
      location.href = location.pathname + "?t=" + encodeURIComponent(v);
    };
    bt.onclick = go;
    ip.addEventListener("keydown", (e) => {
      if (e.key === "Enter") go();
    });
    ip.focus();
  }

  // frontend/src/core/dom-events.js
  var $ = (id) => document.getElementById(id);
  var log = $("log");
  var inp = $("inp");
  var sendBtn = $("send");
  var stopBtn = $("stop");
  var logRepaintPending = false;
  function repaintVisibleLog() {
    if (logRepaintPending) return;
    logRepaintPending = true;
    requestAnimationFrame(() => {
      if (!log || !log.isConnected || document.hidden || !log.getClientRects().length) {
        logRepaintPending = false;
        return;
      }
      const value = log.style.getPropertyValue("transform");
      const priority = log.style.getPropertyPriority("transform");
      const transform = getComputedStyle(log).transform;
      const temporary = (transform === "none" ? "" : transform + " ") + "translateZ(0)";
      log.style.setProperty("transform", temporary, "important");
      const applied = log.style.getPropertyValue("transform");
      requestAnimationFrame(() => {
        if (log.style.getPropertyValue("transform") === applied) {
          if (value) log.style.setProperty("transform", value, priority);
          else log.style.removeProperty("transform");
        }
        logRepaintPending = false;
      });
    });
  }
  function warmMathFonts() {
    if (!document.fonts || typeof document.fonts.load !== "function") return;
    const fonts = [
      "16px KaTeX_Main",
      "bold 16px KaTeX_Main",
      "italic 16px KaTeX_Math",
      "16px KaTeX_AMS",
      "16px KaTeX_Size1",
      "16px KaTeX_Size2"
    ];
    Promise.allSettled(fonts.map((font) => document.fonts.load(font))).then(() => document.fonts.ready).then(repaintVisibleLog).catch(() => {
    });
  }
  var sel = $("model");
  var dot = $("dot");
  var sessList = $("sessList");
  var side = $("side");
  var mask = $("mask");
  var hTitle = $("hTitle");
  var chips = $("chips");
  var toBot = $("toBot");
  var steerBtn = $("steerBtn");
  var btwBtn = $("btwBtn");
  var acPop = $("acPop");
  var _busMap = /* @__PURE__ */ new Map();
  var bus = {
    on(event, fn) {
      if (!_busMap.has(event)) _busMap.set(event, /* @__PURE__ */ new Set());
      _busMap.get(event).add(fn);
      return () => bus.off(event, fn);
    },
    off(event, fn) {
      const set = _busMap.get(event);
      if (set) set.delete(fn);
    },
    emit(event, ...args) {
      const set = _busMap.get(event);
      if (!set) return;
      for (const fn of set) {
        try {
          fn(...args);
        } catch (_) {
        }
      }
    }
  };
  var hooks = window.__AGY_HOOKS__ = window.__AGY_HOOKS__ || {
    toolListeners: [],
    loadingListeners: [],
    settingsListeners: [],
    onToolUpdate(fn) {
      this.toolListeners.push(fn);
    },
    onSessionLoading(fn) {
      this.loadingListeners.push(fn);
    },
    onOpenSettings(fn) {
      this.settingsListeners.push(fn);
    },
    emitTool(el, id, toolObj) {
      for (const fn of this.toolListeners) {
        try {
          fn(el, id, toolObj);
        } catch (_) {
        }
      }
    },
    emitLoading(flag) {
      for (const fn of this.loadingListeners) {
        try {
          fn(!!flag);
        } catch (_) {
        }
      }
    },
    emitSettings(bodyEl) {
      for (const fn of this.settingsListeners) {
        try {
          fn(bodyEl);
        } catch (_) {
        }
      }
    }
  };
  function toast(msg) {
    const t = $("toast");
    if (!t) return;
    t.textContent = msg;
    t.classList.add("on");
    clearTimeout(t._h);
    t._h = setTimeout(() => t.classList.remove("on"), 1900);
  }
  function esc(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  }
  function toggleSide(show) {
    if (!side || !mask) return;
    const open = show !== void 0 ? show : side.classList.contains("hide");
    side.classList.toggle("hide", !open);
    mask.classList.toggle("on", open && window.innerWidth <= 760);
    bus.emit("side:toggled", { open });
  }
  function normTextSig(s) {
    return String(s || "").replace(/\s+/g, " ").trim();
  }
  function fmtTime(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    const diff = (Date.now() - d.getTime()) / 1e3;
    if (diff < 60) return "刚刚";
    if (diff < 3600) return Math.floor(diff / 60) + "分前";
    if (diff < 86400) return Math.floor(diff / 3600) + "时前";
    return d.getMonth() + 1 + "/" + d.getDate();
  }
  function fmtSize(n) {
    if (n == null) return "";
    return n < 1024 ? n + "B" : n < 1048576 ? (n / 1024).toFixed(1) + "K" : (n / 1048576).toFixed(1) + "M";
  }
  function fmtN(n) {
    n = Number(n) || 0;
    if (n >= 1e6) return (n / 1e6).toFixed(2) + "M";
    if (n >= 1e4) return (n / 1e3).toFixed(1) + "k";
    if (n >= 1e3) return (n / 1e3).toFixed(2) + "k";
    return String(n);
  }
  function fmtCompactN(n) {
    const num = Number(n) || 0;
    const abs = Math.abs(num);
    if (abs >= 1e9) return (num / 1e9).toFixed(2).replace(/\.?0+$/, "") + "B";
    if (abs >= 1e6) return (num / 1e6).toFixed(2).replace(/\.?0+$/, "") + "M";
    if (abs >= 1e4) return (num / 1e3).toFixed(1).replace(/\.0$/, "") + "K";
    return Math.round(num).toLocaleString();
  }
  function _fmtElapsed(sec) {
    const s = Math.max(0, Math.floor(Number(sec) || 0));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return m > 0 ? m + "m " + (r < 10 ? "0" : "") + r + "s" : r + "s";
  }
  function fmtElapsed(sec) {
    if (sec == null) return "";
    if (sec < 60) return sec + "s";
    return Math.floor(sec / 60) + "m" + sec % 60 + "s";
  }
  function _fmtThinkSec(sec) {
    const n = Number(sec) || 0;
    if (n < 1) return "";
    if (n < 60) return n.toFixed(1).replace(/\.0$/, "") + "s";
    const m = Math.floor(n / 60);
    const r = Math.round(n % 60);
    return m + "m" + (r ? r + "s" : "");
  }
  function fmtReset(iso) {
    if (!iso) return "";
    const diff = (new Date(iso).getTime() - Date.now()) / 1e3;
    if (diff <= 0) return "已重置";
    const h = Math.floor(diff / 3600), m = Math.floor(diff % 3600 / 60);
    if (h >= 24) return Math.floor(h / 24) + "天" + h % 24 + "时后重置";
    if (h > 0) return h + "时" + m + "分后重置";
    return m + "分后重置";
  }
  var _domEventsInit = false;
  function initDomEvents() {
    if (_domEventsInit) return;
    _domEventsInit = true;
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", warmMathFonts, { once: true });
    } else {
      warmMathFonts();
    }
    if ($("menuBtn")) $("menuBtn").onclick = () => toggleSide();
    if (mask) mask.onclick = () => toggleSide(false);
    if (side && window.innerWidth <= 760) side.classList.add("hide");
    document.querySelectorAll("[data-close]").forEach((el) => {
      el.onclick = () => {
        const target = $(el.dataset.close);
        if (target) target.classList.remove("on");
      };
    });
    document.querySelectorAll(".panel").forEach((p) => {
      p.onclick = (e) => {
        if (e.target === p) p.classList.remove("on");
      };
    });
  }

  // ../../../../antigravity-web/node_modules/@floating-ui/utils/dist/floating-ui.utils.mjs
  var min = Math.min;
  var max = Math.max;
  var round = Math.round;
  var floor = Math.floor;
  var createCoords = (v) => ({
    x: v,
    y: v
  });
  var oppositeSideMap = {
    left: "right",
    right: "left",
    bottom: "top",
    top: "bottom"
  };
  function clamp(start, value, end) {
    return max(start, min(value, end));
  }
  function evaluate(value, param) {
    return typeof value === "function" ? value(param) : value;
  }
  function getSide(placement) {
    return placement.split("-")[0];
  }
  function getAlignment(placement) {
    return placement.split("-")[1];
  }
  function getOppositeAxis(axis) {
    return axis === "x" ? "y" : "x";
  }
  function getAxisLength(axis) {
    return axis === "y" ? "height" : "width";
  }
  function getSideAxis(placement) {
    const firstChar = placement[0];
    return firstChar === "t" || firstChar === "b" ? "y" : "x";
  }
  function getAlignmentAxis(placement) {
    return getOppositeAxis(getSideAxis(placement));
  }
  function getAlignmentSides(placement, rects, rtl) {
    if (rtl === void 0) {
      rtl = false;
    }
    const alignment = getAlignment(placement);
    const alignmentAxis = getAlignmentAxis(placement);
    const length = getAxisLength(alignmentAxis);
    let mainAlignmentSide = alignmentAxis === "x" ? alignment === (rtl ? "end" : "start") ? "right" : "left" : alignment === "start" ? "bottom" : "top";
    if (rects.reference[length] > rects.floating[length]) {
      mainAlignmentSide = getOppositePlacement(mainAlignmentSide);
    }
    return [mainAlignmentSide, getOppositePlacement(mainAlignmentSide)];
  }
  function getExpandedPlacements(placement) {
    const oppositePlacement = getOppositePlacement(placement);
    return [getOppositeAlignmentPlacement(placement), oppositePlacement, getOppositeAlignmentPlacement(oppositePlacement)];
  }
  function getOppositeAlignmentPlacement(placement) {
    return placement.includes("start") ? placement.replace("start", "end") : placement.replace("end", "start");
  }
  var lrPlacement = ["left", "right"];
  var rlPlacement = ["right", "left"];
  var tbPlacement = ["top", "bottom"];
  var btPlacement = ["bottom", "top"];
  function getSideList(side2, isStart, rtl) {
    switch (side2) {
      case "top":
      case "bottom":
        if (rtl) return isStart ? rlPlacement : lrPlacement;
        return isStart ? lrPlacement : rlPlacement;
      case "left":
      case "right":
        return isStart ? tbPlacement : btPlacement;
      default:
        return [];
    }
  }
  function getOppositeAxisPlacements(placement, flipAlignment, direction, rtl) {
    const alignment = getAlignment(placement);
    let list = getSideList(getSide(placement), direction === "start", rtl);
    if (alignment) {
      list = list.map((side2) => side2 + "-" + alignment);
      if (flipAlignment) {
        list = list.concat(list.map(getOppositeAlignmentPlacement));
      }
    }
    return list;
  }
  function getOppositePlacement(placement) {
    const side2 = getSide(placement);
    return oppositeSideMap[side2] + placement.slice(side2.length);
  }
  function expandPaddingObject(padding) {
    var _padding$top, _padding$right, _padding$bottom, _padding$left;
    return {
      top: (_padding$top = padding.top) != null ? _padding$top : 0,
      right: (_padding$right = padding.right) != null ? _padding$right : 0,
      bottom: (_padding$bottom = padding.bottom) != null ? _padding$bottom : 0,
      left: (_padding$left = padding.left) != null ? _padding$left : 0
    };
  }
  function getPaddingObject(padding) {
    return typeof padding !== "number" ? expandPaddingObject(padding) : {
      top: padding,
      right: padding,
      bottom: padding,
      left: padding
    };
  }
  function rectToClientRect(rect) {
    const {
      x,
      y,
      width,
      height
    } = rect;
    return {
      width,
      height,
      top: y,
      left: x,
      right: x + width,
      bottom: y + height,
      x,
      y
    };
  }

  // ../../../../antigravity-web/node_modules/@floating-ui/core/dist/floating-ui.core.mjs
  function computeCoordsFromPlacement(_ref, placement, rtl) {
    let {
      reference,
      floating
    } = _ref;
    const sideAxis = getSideAxis(placement);
    const alignmentAxis = getAlignmentAxis(placement);
    const alignLength = getAxisLength(alignmentAxis);
    const side2 = getSide(placement);
    const isVertical = sideAxis === "y";
    const commonX = reference.x + reference.width / 2 - floating.width / 2;
    const commonY = reference.y + reference.height / 2 - floating.height / 2;
    const commonAlign = reference[alignLength] / 2 - floating[alignLength] / 2;
    let coords;
    switch (side2) {
      case "top":
        coords = {
          x: commonX,
          y: reference.y - floating.height
        };
        break;
      case "bottom":
        coords = {
          x: commonX,
          y: reference.y + reference.height
        };
        break;
      case "right":
        coords = {
          x: reference.x + reference.width,
          y: commonY
        };
        break;
      case "left":
        coords = {
          x: reference.x - floating.width,
          y: commonY
        };
        break;
      default:
        coords = {
          x: reference.x,
          y: reference.y
        };
    }
    const alignment = getAlignment(placement);
    if (alignment) {
      coords[alignmentAxis] += commonAlign * (alignment === "end" ? 1 : -1) * (rtl && isVertical ? -1 : 1);
    }
    return coords;
  }
  async function detectOverflow(state, options) {
    var _await$platform$isEle;
    if (options === void 0) {
      options = {};
    }
    const {
      x,
      y,
      platform: platform2,
      rects,
      elements,
      strategy
    } = state;
    const {
      boundary = "clippingAncestors",
      rootBoundary = "viewport",
      elementContext = "floating",
      altBoundary = false,
      padding = 0
    } = evaluate(options, state);
    const paddingObject = getPaddingObject(padding);
    const altContext = elementContext === "floating" ? "reference" : "floating";
    const element = elements[altBoundary ? altContext : elementContext];
    const clippingClientRect = rectToClientRect(await platform2.getClippingRect({
      element: ((_await$platform$isEle = await (platform2.isElement == null ? void 0 : platform2.isElement(element))) != null ? _await$platform$isEle : true) ? element : element.contextElement || await (platform2.getDocumentElement == null ? void 0 : platform2.getDocumentElement(elements.floating)),
      boundary,
      rootBoundary,
      strategy
    }));
    const rect = elementContext === "floating" ? {
      x,
      y,
      width: rects.floating.width,
      height: rects.floating.height
    } : rects.reference;
    const offsetParent = await (platform2.getOffsetParent == null ? void 0 : platform2.getOffsetParent(elements.floating));
    const offsetScale = await (platform2.isElement == null ? void 0 : platform2.isElement(offsetParent)) && await (platform2.getScale == null ? void 0 : platform2.getScale(offsetParent)) || {
      x: 1,
      y: 1
    };
    const elementClientRect = rectToClientRect(platform2.convertOffsetParentRelativeRectToViewportRelativeRect ? await platform2.convertOffsetParentRelativeRectToViewportRelativeRect({
      elements,
      rect,
      offsetParent,
      strategy
    }) : rect);
    return {
      top: (clippingClientRect.top - elementClientRect.top + paddingObject.top) / offsetScale.y,
      bottom: (elementClientRect.bottom - clippingClientRect.bottom + paddingObject.bottom) / offsetScale.y,
      left: (clippingClientRect.left - elementClientRect.left + paddingObject.left) / offsetScale.x,
      right: (elementClientRect.right - clippingClientRect.right + paddingObject.right) / offsetScale.x
    };
  }
  var MAX_RESET_COUNT = 50;
  var computePosition = async (reference, floating, config) => {
    const {
      placement = "bottom",
      strategy = "absolute",
      middleware = [],
      platform: platform2
    } = config;
    const platformWithDetectOverflow = platform2.detectOverflow ? platform2 : {
      ...platform2,
      detectOverflow
    };
    const rtl = await (platform2.isRTL == null ? void 0 : platform2.isRTL(floating));
    let rects = await platform2.getElementRects({
      reference,
      floating,
      strategy
    });
    let {
      x,
      y
    } = computeCoordsFromPlacement(rects, placement, rtl);
    let statefulPlacement = placement;
    let resetCount = 0;
    const middlewareData = {};
    for (let i = 0; i < middleware.length; i++) {
      const currentMiddleware = middleware[i];
      if (!currentMiddleware) {
        continue;
      }
      const {
        name,
        fn
      } = currentMiddleware;
      const {
        x: nextX,
        y: nextY,
        data,
        reset
      } = await fn({
        x,
        y,
        initialPlacement: placement,
        placement: statefulPlacement,
        strategy,
        middlewareData,
        rects,
        platform: platformWithDetectOverflow,
        elements: {
          reference,
          floating
        }
      });
      x = nextX != null ? nextX : x;
      y = nextY != null ? nextY : y;
      middlewareData[name] = {
        ...middlewareData[name],
        ...data
      };
      if (reset && resetCount < MAX_RESET_COUNT) {
        resetCount++;
        if (typeof reset === "object") {
          if (reset.placement) {
            statefulPlacement = reset.placement;
          }
          if (reset.rects) {
            rects = reset.rects === true ? await platform2.getElementRects({
              reference,
              floating,
              strategy
            }) : reset.rects;
          }
          ({
            x,
            y
          } = computeCoordsFromPlacement(rects, statefulPlacement, rtl));
        }
        i = -1;
      }
    }
    return {
      x,
      y,
      placement: statefulPlacement,
      strategy,
      middlewareData
    };
  };
  var flip = function(options) {
    if (options === void 0) {
      options = {};
    }
    return {
      name: "flip",
      options,
      async fn(state) {
        var _middlewareData$arrow, _middlewareData$flip;
        const {
          placement,
          middlewareData,
          rects,
          initialPlacement,
          platform: platform2,
          elements
        } = state;
        const {
          mainAxis: checkMainAxis = true,
          crossAxis: checkCrossAxis = true,
          fallbackPlacements: specifiedFallbackPlacements,
          fallbackStrategy = "bestFit",
          fallbackAxisSideDirection = "none",
          flipAlignment = true,
          ...detectOverflowOptions
        } = evaluate(options, state);
        if ((_middlewareData$arrow = middlewareData.arrow) != null && _middlewareData$arrow.alignmentOffset) {
          return {};
        }
        const side2 = getSide(placement);
        const initialSideAxis = getSideAxis(initialPlacement);
        const isBasePlacement = getSide(initialPlacement) === initialPlacement;
        const rtl = await (platform2.isRTL == null ? void 0 : platform2.isRTL(elements.floating));
        const fallbackPlacements = specifiedFallbackPlacements || (isBasePlacement || !flipAlignment ? [getOppositePlacement(initialPlacement)] : getExpandedPlacements(initialPlacement));
        const hasFallbackAxisSideDirection = fallbackAxisSideDirection !== "none";
        if (!specifiedFallbackPlacements && hasFallbackAxisSideDirection) {
          fallbackPlacements.push(...getOppositeAxisPlacements(initialPlacement, flipAlignment, fallbackAxisSideDirection, rtl));
        }
        const placements2 = [initialPlacement, ...fallbackPlacements];
        const overflow = await platform2.detectOverflow(state, detectOverflowOptions);
        const overflows = [];
        let overflowsData = ((_middlewareData$flip = middlewareData.flip) == null ? void 0 : _middlewareData$flip.overflows) || [];
        if (checkMainAxis) {
          overflows.push(overflow[side2]);
        }
        if (checkCrossAxis) {
          const sides2 = getAlignmentSides(placement, rects, rtl);
          overflows.push(overflow[sides2[0]], overflow[sides2[1]]);
        }
        overflowsData = [...overflowsData, {
          placement,
          overflows
        }];
        if (!overflows.every((side3) => side3 <= 0)) {
          var _middlewareData$flip2, _overflowsData$filter;
          const nextIndex = (((_middlewareData$flip2 = middlewareData.flip) == null ? void 0 : _middlewareData$flip2.index) || 0) + 1;
          const nextPlacement = placements2[nextIndex];
          if (nextPlacement) {
            const ignoreCrossAxisOverflow = checkCrossAxis === "alignment" ? initialSideAxis !== getSideAxis(nextPlacement) : false;
            if (!ignoreCrossAxisOverflow || // We leave the current main axis only if every placement on that axis
            // overflows the main axis.
            overflowsData.every((d) => getSideAxis(d.placement) === initialSideAxis ? d.overflows[0] > 0 : true)) {
              return {
                data: {
                  index: nextIndex,
                  overflows: overflowsData
                },
                reset: {
                  placement: nextPlacement
                }
              };
            }
          }
          let resetPlacement = (_overflowsData$filter = overflowsData.filter((d) => d.overflows[0] <= 0).sort((a, b) => a.overflows[1] - b.overflows[1])[0]) == null ? void 0 : _overflowsData$filter.placement;
          if (!resetPlacement) {
            switch (fallbackStrategy) {
              case "bestFit": {
                var _overflowsData$filter2;
                const placement2 = (_overflowsData$filter2 = overflowsData.filter((d) => {
                  if (hasFallbackAxisSideDirection) {
                    const currentSideAxis = getSideAxis(d.placement);
                    return currentSideAxis === initialSideAxis || // Create a bias to the `y` side axis due to horizontal
                    // reading directions favoring greater width.
                    currentSideAxis === "y";
                  }
                  return true;
                }).map((d) => [d.placement, d.overflows.filter((overflow2) => overflow2 > 0).reduce((acc, overflow2) => acc + overflow2, 0)]).sort((a, b) => a[1] - b[1])[0]) == null ? void 0 : _overflowsData$filter2[0];
                if (placement2) {
                  resetPlacement = placement2;
                }
                break;
              }
              case "initialPlacement":
                resetPlacement = initialPlacement;
                break;
            }
          }
          if (placement !== resetPlacement) {
            return {
              reset: {
                placement: resetPlacement
              }
            };
          }
        }
        return {};
      }
    };
  };
  var originSides = /* @__PURE__ */ new Set(["left", "top"]);
  async function convertValueToCoords(state, options) {
    const {
      placement,
      platform: platform2,
      elements
    } = state;
    const rtl = await (platform2.isRTL == null ? void 0 : platform2.isRTL(elements.floating));
    const side2 = getSide(placement);
    const alignment = getAlignment(placement);
    const isVertical = getSideAxis(placement) === "y";
    const mainAxisMulti = originSides.has(side2) ? -1 : 1;
    const crossAxisMulti = rtl && isVertical ? -1 : 1;
    const rawValue = evaluate(options, state);
    let {
      mainAxis,
      crossAxis,
      alignmentAxis
    } = typeof rawValue === "number" ? {
      mainAxis: rawValue,
      crossAxis: 0,
      alignmentAxis: null
    } : {
      mainAxis: rawValue.mainAxis || 0,
      crossAxis: rawValue.crossAxis || 0,
      alignmentAxis: rawValue.alignmentAxis
    };
    if (alignment && typeof alignmentAxis === "number") {
      crossAxis = alignment === "end" ? alignmentAxis * -1 : alignmentAxis;
    }
    return isVertical ? {
      x: crossAxis * crossAxisMulti,
      y: mainAxis * mainAxisMulti
    } : {
      x: mainAxis * mainAxisMulti,
      y: crossAxis * crossAxisMulti
    };
  }
  var offset = function(options) {
    if (options === void 0) {
      options = 0;
    }
    return {
      name: "offset",
      options,
      async fn(state) {
        var _middlewareData$offse, _middlewareData$arrow;
        const {
          x,
          y,
          placement,
          middlewareData
        } = state;
        const diffCoords = await convertValueToCoords(state, options);
        if (placement === ((_middlewareData$offse = middlewareData.offset) == null ? void 0 : _middlewareData$offse.placement) && (_middlewareData$arrow = middlewareData.arrow) != null && _middlewareData$arrow.alignmentOffset) {
          return {};
        }
        return {
          x: x + diffCoords.x,
          y: y + diffCoords.y,
          data: {
            ...diffCoords,
            placement
          }
        };
      }
    };
  };
  var shift = function(options) {
    if (options === void 0) {
      options = {};
    }
    return {
      name: "shift",
      options,
      async fn(state) {
        const {
          x,
          y,
          placement,
          platform: platform2
        } = state;
        const {
          mainAxis: checkMainAxis = true,
          crossAxis: checkCrossAxis = false,
          limiter = {
            fn: (_ref) => {
              let {
                x: x2,
                y: y2
              } = _ref;
              return {
                x: x2,
                y: y2
              };
            }
          },
          ...detectOverflowOptions
        } = evaluate(options, state);
        const coords = {
          x,
          y
        };
        const overflow = await platform2.detectOverflow(state, detectOverflowOptions);
        const crossAxis = getSideAxis(placement);
        const mainAxis = getOppositeAxis(crossAxis);
        let mainAxisCoord = coords[mainAxis];
        let crossAxisCoord = coords[crossAxis];
        const clampCoord = (axis, coord) => clamp(coord + overflow[axis === "y" ? "top" : "left"], coord, coord - overflow[axis === "y" ? "bottom" : "right"]);
        if (checkMainAxis) {
          mainAxisCoord = clampCoord(mainAxis, mainAxisCoord);
        }
        if (checkCrossAxis) {
          crossAxisCoord = clampCoord(crossAxis, crossAxisCoord);
        }
        const limitedCoords = limiter.fn({
          ...state,
          [mainAxis]: mainAxisCoord,
          [crossAxis]: crossAxisCoord
        });
        return {
          ...limitedCoords,
          data: {
            x: limitedCoords.x - x,
            y: limitedCoords.y - y,
            enabled: {
              [mainAxis]: checkMainAxis,
              [crossAxis]: checkCrossAxis
            }
          }
        };
      }
    };
  };
  var size = function(options) {
    if (options === void 0) {
      options = {};
    }
    return {
      name: "size",
      options,
      async fn(state) {
        const {
          placement,
          rects,
          platform: platform2,
          elements
        } = state;
        const {
          apply = () => {
          },
          ...detectOverflowOptions
        } = evaluate(options, state);
        const overflow = await platform2.detectOverflow(state, detectOverflowOptions);
        const side2 = getSide(placement);
        const alignment = getAlignment(placement);
        const isYAxis = getSideAxis(placement) === "y";
        const {
          width,
          height
        } = rects.floating;
        let heightSide;
        let widthSide;
        if (side2 === "top" || side2 === "bottom") {
          heightSide = side2;
          widthSide = alignment === (await (platform2.isRTL == null ? void 0 : platform2.isRTL(elements.floating)) ? "start" : "end") ? "left" : "right";
        } else {
          widthSide = side2;
          heightSide = alignment === "end" ? "top" : "bottom";
        }
        const maximumClippingHeight = height - overflow.top - overflow.bottom;
        const maximumClippingWidth = width - overflow.left - overflow.right;
        const overflowAvailableHeight = min(height - overflow[heightSide], maximumClippingHeight);
        const overflowAvailableWidth = min(width - overflow[widthSide], maximumClippingWidth);
        const shiftData = state.middlewareData.shift;
        const noShift = !shiftData;
        let availableHeight = overflowAvailableHeight;
        let availableWidth = overflowAvailableWidth;
        if (shiftData != null && shiftData.enabled.x) {
          availableWidth = maximumClippingWidth;
        }
        if (shiftData != null && shiftData.enabled.y) {
          availableHeight = maximumClippingHeight;
        }
        if (noShift && !alignment) {
          if (isYAxis) {
            availableWidth = width - 2 * max(overflow.left, overflow.right);
          } else {
            availableHeight = height - 2 * max(overflow.top, overflow.bottom);
          }
        }
        await apply({
          ...state,
          availableWidth,
          availableHeight
        });
        const nextDimensions = await platform2.getDimensions(elements.floating);
        if (width !== nextDimensions.width || height !== nextDimensions.height) {
          return {
            reset: {
              rects: true
            }
          };
        }
        return {};
      }
    };
  };

  // ../../../../antigravity-web/node_modules/@floating-ui/utils/dist/floating-ui.utils.dom.mjs
  function hasWindow() {
    return typeof window !== "undefined";
  }
  function getNodeName(node) {
    if (isNode(node)) {
      return (node.nodeName || "").toLowerCase();
    }
    return "#document";
  }
  function getWindow(node) {
    var _node$ownerDocument;
    return (node == null || (_node$ownerDocument = node.ownerDocument) == null ? void 0 : _node$ownerDocument.defaultView) || window;
  }
  function getDocumentElement(node) {
    var _ref;
    return (_ref = (isNode(node) ? node.ownerDocument : node.document) || window.document) == null ? void 0 : _ref.documentElement;
  }
  function isNode(value) {
    if (!hasWindow()) {
      return false;
    }
    return value instanceof Node || value instanceof getWindow(value).Node;
  }
  function isElement(value) {
    if (!hasWindow()) {
      return false;
    }
    return value instanceof Element || value instanceof getWindow(value).Element;
  }
  function isHTMLElement(value) {
    if (!hasWindow()) {
      return false;
    }
    return value instanceof HTMLElement || value instanceof getWindow(value).HTMLElement;
  }
  function isShadowRoot(value) {
    if (!hasWindow() || typeof ShadowRoot === "undefined") {
      return false;
    }
    return value instanceof ShadowRoot || value instanceof getWindow(value).ShadowRoot;
  }
  function isOverflowElement(element) {
    const {
      overflow,
      overflowX,
      overflowY,
      display
    } = getComputedStyle2(element);
    return /auto|scroll|overlay|hidden|clip/.test(overflow + overflowY + overflowX) && display !== "inline" && display !== "contents";
  }
  function isTableElement(element) {
    return /^(table|td|th)$/.test(getNodeName(element));
  }
  function isTopLayer(element) {
    try {
      if (element.matches(":popover-open")) {
        return true;
      }
    } catch (_e) {
    }
    try {
      return element.matches(":modal");
    } catch (_e) {
      return false;
    }
  }
  var willChangeRe = /transform|translate|scale|rotate|perspective|filter/;
  var containRe = /paint|layout|strict|content/;
  var isNotNone = (value) => !!value && value !== "none";
  var isWebKitValue;
  function isContainingBlock(elementOrCss) {
    const css = isElement(elementOrCss) ? getComputedStyle2(elementOrCss) : elementOrCss;
    return isNotNone(css.transform) || isNotNone(css.translate) || isNotNone(css.scale) || isNotNone(css.rotate) || isNotNone(css.perspective) || !isWebKit() && (isNotNone(css.backdropFilter) || isNotNone(css.filter)) || willChangeRe.test(css.willChange || "") || containRe.test(css.contain || "");
  }
  function getContainingBlock(element) {
    let currentNode = getParentNode(element);
    while (isHTMLElement(currentNode) && !isLastTraversableNode(currentNode)) {
      if (isContainingBlock(currentNode)) {
        return currentNode;
      } else if (isTopLayer(currentNode)) {
        return null;
      }
      currentNode = getParentNode(currentNode);
    }
    return null;
  }
  function isWebKit() {
    if (isWebKitValue == null) {
      isWebKitValue = typeof CSS !== "undefined" && CSS.supports && CSS.supports("-webkit-backdrop-filter", "none");
    }
    return isWebKitValue;
  }
  function isLastTraversableNode(node) {
    return /^(html|body|#document)$/.test(getNodeName(node));
  }
  function getComputedStyle2(element) {
    return getWindow(element).getComputedStyle(element);
  }
  function getNodeScroll(element) {
    if (isElement(element)) {
      return {
        scrollLeft: element.scrollLeft,
        scrollTop: element.scrollTop
      };
    }
    return {
      scrollLeft: element.scrollX,
      scrollTop: element.scrollY
    };
  }
  function getParentNode(node) {
    if (getNodeName(node) === "html") {
      return node;
    }
    const result = (
      // Step into the shadow DOM of the parent of a slotted node.
      node.assignedSlot || // DOM Element detected.
      node.parentNode || // ShadowRoot detected.
      isShadowRoot(node) && node.host || // Fallback.
      getDocumentElement(node)
    );
    return isShadowRoot(result) ? result.host : result;
  }
  function getNearestOverflowAncestor(node) {
    const parentNode = getParentNode(node);
    if (isLastTraversableNode(parentNode)) {
      return (node.ownerDocument || node).body;
    }
    if (isHTMLElement(parentNode) && isOverflowElement(parentNode)) {
      return parentNode;
    }
    return getNearestOverflowAncestor(parentNode);
  }
  function getOverflowAncestors(node, list, traverseIframes) {
    var _node$ownerDocument2;
    if (list === void 0) {
      list = [];
    }
    if (traverseIframes === void 0) {
      traverseIframes = true;
    }
    const scrollableAncestor = getNearestOverflowAncestor(node);
    const isBody = scrollableAncestor === ((_node$ownerDocument2 = node.ownerDocument) == null ? void 0 : _node$ownerDocument2.body);
    const win = getWindow(scrollableAncestor);
    if (isBody) {
      const frameElement = getFrameElement(win);
      return list.concat(win, win.visualViewport || [], isOverflowElement(scrollableAncestor) ? scrollableAncestor : [], frameElement && traverseIframes ? getOverflowAncestors(frameElement) : []);
    } else {
      return list.concat(scrollableAncestor, getOverflowAncestors(scrollableAncestor, [], traverseIframes));
    }
  }
  function getFrameElement(win) {
    return win.parent && Object.getPrototypeOf(win.parent) ? win.frameElement : null;
  }

  // ../../../../antigravity-web/node_modules/@floating-ui/dom/dist/floating-ui.dom.mjs
  function getCssDimensions(element) {
    const css = getComputedStyle2(element);
    let width = parseFloat(css.width) || 0;
    let height = parseFloat(css.height) || 0;
    const hasOffset = isHTMLElement(element);
    const offsetWidth = hasOffset ? element.offsetWidth : width;
    const offsetHeight = hasOffset ? element.offsetHeight : height;
    const shouldFallback = round(width) !== offsetWidth || round(height) !== offsetHeight;
    if (shouldFallback) {
      width = offsetWidth;
      height = offsetHeight;
    }
    return {
      width,
      height,
      $: shouldFallback
    };
  }
  function unwrapElement(element) {
    return !isElement(element) ? element.contextElement : element;
  }
  function getScale(element) {
    const domElement = unwrapElement(element);
    if (!isHTMLElement(domElement)) {
      return createCoords(1);
    }
    const rect = domElement.getBoundingClientRect();
    const {
      width,
      height,
      $: $2
    } = getCssDimensions(domElement);
    let x = ($2 ? round(rect.width) : rect.width) / width;
    let y = ($2 ? round(rect.height) : rect.height) / height;
    if (!x || !Number.isFinite(x)) {
      x = 1;
    }
    if (!y || !Number.isFinite(y)) {
      y = 1;
    }
    return {
      x,
      y
    };
  }
  var noOffsets = /* @__PURE__ */ createCoords(0);
  function getVisualOffsets(element) {
    const win = getWindow(element);
    if (!isWebKit() || !win.visualViewport) {
      return noOffsets;
    }
    return {
      x: win.visualViewport.offsetLeft,
      y: win.visualViewport.offsetTop
    };
  }
  function shouldAddVisualOffsets(element, isFixed, floatingOffsetParent) {
    if (isFixed === void 0) {
      isFixed = false;
    }
    return !!floatingOffsetParent && isFixed && floatingOffsetParent === getWindow(element);
  }
  function getBoundingClientRect(element, includeScale, isFixedStrategy, offsetParent) {
    if (includeScale === void 0) {
      includeScale = false;
    }
    if (isFixedStrategy === void 0) {
      isFixedStrategy = false;
    }
    const clientRect = element.getBoundingClientRect();
    const domElement = unwrapElement(element);
    let scale = createCoords(1);
    if (includeScale) {
      if (offsetParent) {
        if (isElement(offsetParent)) {
          scale = getScale(offsetParent);
        }
      } else {
        scale = getScale(element);
      }
    }
    const visualOffsets = shouldAddVisualOffsets(domElement, isFixedStrategy, offsetParent) ? getVisualOffsets(domElement) : createCoords(0);
    let x = (clientRect.left + visualOffsets.x) / scale.x;
    let y = (clientRect.top + visualOffsets.y) / scale.y;
    let width = clientRect.width / scale.x;
    let height = clientRect.height / scale.y;
    if (domElement && offsetParent) {
      const win = getWindow(domElement);
      const offsetWin = isElement(offsetParent) ? getWindow(offsetParent) : offsetParent;
      let currentWin = win;
      let currentIFrame = getFrameElement(currentWin);
      while (currentIFrame && offsetWin !== currentWin) {
        const iframeScale = getScale(currentIFrame);
        const iframeRect = currentIFrame.getBoundingClientRect();
        const css = getComputedStyle2(currentIFrame);
        const left = iframeRect.left + (currentIFrame.clientLeft + parseFloat(css.paddingLeft)) * iframeScale.x;
        const top = iframeRect.top + (currentIFrame.clientTop + parseFloat(css.paddingTop)) * iframeScale.y;
        x *= iframeScale.x;
        y *= iframeScale.y;
        width *= iframeScale.x;
        height *= iframeScale.y;
        x += left;
        y += top;
        currentWin = getWindow(currentIFrame);
        currentIFrame = getFrameElement(currentWin);
      }
    }
    return rectToClientRect({
      width,
      height,
      x,
      y
    });
  }
  function getWindowScrollBarX(element, rect) {
    const leftScroll = getNodeScroll(element).scrollLeft;
    if (!rect) {
      return getBoundingClientRect(getDocumentElement(element)).left + leftScroll;
    }
    return rect.left + leftScroll;
  }
  function getHTMLOffset(documentElement, scroll2) {
    const htmlRect = documentElement.getBoundingClientRect();
    const x = htmlRect.left + scroll2.scrollLeft - getWindowScrollBarX(documentElement, htmlRect);
    const y = htmlRect.top + scroll2.scrollTop;
    return {
      x,
      y
    };
  }
  function convertOffsetParentRelativeRectToViewportRelativeRect(_ref) {
    let {
      elements,
      rect,
      offsetParent,
      strategy
    } = _ref;
    const isFixed = strategy === "fixed";
    const documentElement = getDocumentElement(offsetParent);
    const topLayer = elements ? isTopLayer(elements.floating) : false;
    if (offsetParent === documentElement || topLayer && isFixed) {
      return rect;
    }
    let scroll2 = {
      scrollLeft: 0,
      scrollTop: 0
    };
    let scale = createCoords(1);
    const offsets = createCoords(0);
    const isOffsetParentAnElement = isHTMLElement(offsetParent);
    if (isOffsetParentAnElement || !isFixed) {
      if (getNodeName(offsetParent) !== "body" || isOverflowElement(documentElement)) {
        scroll2 = getNodeScroll(offsetParent);
      }
      if (isOffsetParentAnElement) {
        const offsetRect = getBoundingClientRect(offsetParent);
        scale = getScale(offsetParent);
        offsets.x = offsetRect.x + offsetParent.clientLeft;
        offsets.y = offsetRect.y + offsetParent.clientTop;
      }
    }
    const htmlOffset = documentElement && !isOffsetParentAnElement && !isFixed ? getHTMLOffset(documentElement, scroll2) : createCoords(0);
    return {
      width: rect.width * scale.x,
      height: rect.height * scale.y,
      x: rect.x * scale.x - scroll2.scrollLeft * scale.x + offsets.x + htmlOffset.x,
      y: rect.y * scale.y - scroll2.scrollTop * scale.y + offsets.y + htmlOffset.y
    };
  }
  function getClientRects(element) {
    return element.getClientRects ? Array.from(element.getClientRects()) : [];
  }
  function getDocumentRect(html) {
    const scroll2 = getNodeScroll(html);
    const body = html.ownerDocument.body;
    const width = max(html.scrollWidth, html.clientWidth, body.scrollWidth, body.clientWidth);
    const height = max(html.scrollHeight, html.clientHeight, body.scrollHeight, body.clientHeight);
    let x = -scroll2.scrollLeft + getWindowScrollBarX(html);
    const y = -scroll2.scrollTop;
    if (getComputedStyle2(body).direction === "rtl") {
      x += max(html.clientWidth, body.clientWidth) - width;
    }
    return {
      width,
      height,
      x,
      y
    };
  }
  var SCROLLBAR_MAX = 25;
  function getViewportRect(element, strategy, rootBoundary) {
    if (rootBoundary === void 0) {
      rootBoundary = "viewport";
    }
    const isLayoutViewport = rootBoundary === "layoutViewport";
    const win = getWindow(element);
    const html = getDocumentElement(element);
    const visualViewport = win.visualViewport;
    let width = html.clientWidth;
    let height = html.clientHeight;
    let x = 0;
    let y = 0;
    if (visualViewport) {
      const layoutRelativeClientCoords = !isWebKit() || strategy === "fixed";
      if (isLayoutViewport) {
        if (!layoutRelativeClientCoords) {
          x = -visualViewport.offsetLeft;
          y = -visualViewport.offsetTop;
        }
      } else {
        width = visualViewport.width;
        height = visualViewport.height;
        if (layoutRelativeClientCoords) {
          x = visualViewport.offsetLeft;
          y = visualViewport.offsetTop;
        }
      }
    }
    const windowScrollbarX = getWindowScrollBarX(html);
    if (windowScrollbarX <= 0) {
      const doc = html.ownerDocument;
      const body = doc.body;
      const bodyStyles = getComputedStyle(body);
      const bodyMarginInline = doc.compatMode === "CSS1Compat" ? parseFloat(bodyStyles.marginLeft) + parseFloat(bodyStyles.marginRight) || 0 : 0;
      const reservedWidth = Math.abs(html.clientWidth - body.clientWidth - bodyMarginInline);
      const gutter = getComputedStyle(html).scrollbarGutter === "stable both-edges" ? reservedWidth / 2 : reservedWidth;
      if (gutter <= SCROLLBAR_MAX) {
        width -= gutter;
      }
    }
    return {
      width,
      height,
      x,
      y
    };
  }
  function getInnerBoundingClientRect(element, strategy) {
    const clientRect = getBoundingClientRect(element, true, strategy === "fixed");
    const top = clientRect.top + element.clientTop;
    const left = clientRect.left + element.clientLeft;
    const scale = getScale(element);
    const width = element.clientWidth * scale.x;
    const height = element.clientHeight * scale.y;
    const x = left * scale.x;
    const y = top * scale.y;
    return {
      width,
      height,
      x,
      y
    };
  }
  function getClientRectFromClippingAncestor(element, clippingAncestor, strategy) {
    let rect;
    if (clippingAncestor === "viewport" || clippingAncestor === "layoutViewport") {
      rect = getViewportRect(element, strategy, clippingAncestor);
    } else if (clippingAncestor === "document") {
      rect = getDocumentRect(getDocumentElement(element));
    } else if (isElement(clippingAncestor)) {
      rect = getInnerBoundingClientRect(clippingAncestor, strategy);
    } else {
      const visualOffsets = getVisualOffsets(element);
      rect = {
        x: clippingAncestor.x - visualOffsets.x,
        y: clippingAncestor.y - visualOffsets.y,
        width: clippingAncestor.width,
        height: clippingAncestor.height
      };
    }
    return rectToClientRect(rect);
  }
  function getClippingElementAncestors(element, cache) {
    const cachedResult = cache.get(element);
    if (cachedResult) {
      return cachedResult;
    }
    let result = getOverflowAncestors(element, [], false).filter((el) => isElement(el) && getNodeName(el) !== "body");
    let lastKeptComputedStyle = null;
    const elementIsFixed = getComputedStyle2(element).position === "fixed";
    let currentNode = elementIsFixed ? getParentNode(element) : element;
    while (isElement(currentNode) && !isLastTraversableNode(currentNode)) {
      const computedStyle = getComputedStyle2(currentNode);
      const currentNodeIsContaining = isContainingBlock(currentNode);
      const lastPosition = lastKeptComputedStyle ? lastKeptComputedStyle.position : elementIsFixed ? "fixed" : "";
      const shouldDropCurrentNode = !currentNodeIsContaining && (lastPosition === "fixed" || lastPosition === "absolute" && computedStyle.position === "static");
      if (shouldDropCurrentNode) {
        result = result.filter((ancestor) => ancestor !== currentNode);
      } else {
        lastKeptComputedStyle = computedStyle;
      }
      currentNode = getParentNode(currentNode);
    }
    cache.set(element, result);
    return result;
  }
  function getClippingRect(_ref) {
    let {
      element,
      boundary,
      rootBoundary,
      strategy
    } = _ref;
    const elementClippingAncestors = boundary === "clippingAncestors" ? isTopLayer(element) ? [] : getClippingElementAncestors(element, this._c) : [].concat(boundary);
    const clippingAncestors = [...elementClippingAncestors, rootBoundary];
    const firstRect = getClientRectFromClippingAncestor(element, clippingAncestors[0], strategy);
    let top = firstRect.top;
    let right = firstRect.right;
    let bottom = firstRect.bottom;
    let left = firstRect.left;
    for (let i = 1; i < clippingAncestors.length; i++) {
      const rect = getClientRectFromClippingAncestor(element, clippingAncestors[i], strategy);
      top = max(rect.top, top);
      right = min(rect.right, right);
      bottom = min(rect.bottom, bottom);
      left = max(rect.left, left);
    }
    return {
      width: right - left,
      height: bottom - top,
      x: left,
      y: top
    };
  }
  function getDimensions(element) {
    const {
      width,
      height
    } = getCssDimensions(element);
    return {
      width,
      height
    };
  }
  function getRectRelativeToOffsetParent(element, offsetParent, strategy) {
    const isOffsetParentAnElement = isHTMLElement(offsetParent);
    const documentElement = getDocumentElement(offsetParent);
    const isFixed = strategy === "fixed";
    const rect = getBoundingClientRect(element, true, isFixed, offsetParent);
    let scroll2 = {
      scrollLeft: 0,
      scrollTop: 0
    };
    const offsets = createCoords(0);
    if (isOffsetParentAnElement || !isFixed) {
      if (getNodeName(offsetParent) !== "body" || isOverflowElement(documentElement)) {
        scroll2 = getNodeScroll(offsetParent);
      }
      if (isOffsetParentAnElement) {
        const offsetRect = getBoundingClientRect(offsetParent, true, isFixed, offsetParent);
        offsets.x = offsetRect.x + offsetParent.clientLeft;
        offsets.y = offsetRect.y + offsetParent.clientTop;
      }
    }
    if (!isOffsetParentAnElement && documentElement) {
      offsets.x = getWindowScrollBarX(documentElement);
    }
    const htmlOffset = documentElement && !isOffsetParentAnElement && !isFixed ? getHTMLOffset(documentElement, scroll2) : createCoords(0);
    const x = rect.left + scroll2.scrollLeft - offsets.x - htmlOffset.x;
    const y = rect.top + scroll2.scrollTop - offsets.y - htmlOffset.y;
    return {
      x,
      y,
      width: rect.width,
      height: rect.height
    };
  }
  function isStaticPositioned(element) {
    return getComputedStyle2(element).position === "static";
  }
  function getTrueOffsetParent(element, polyfill) {
    if (!isHTMLElement(element) || getComputedStyle2(element).position === "fixed") {
      return null;
    }
    if (polyfill) {
      return polyfill(element);
    }
    let rawOffsetParent = element.offsetParent;
    if (getDocumentElement(element) === rawOffsetParent) {
      rawOffsetParent = rawOffsetParent.ownerDocument.body;
    }
    return rawOffsetParent;
  }
  function getOffsetParent(element, polyfill) {
    const win = getWindow(element);
    if (isTopLayer(element)) {
      return win;
    }
    if (!isHTMLElement(element)) {
      let svgOffsetParent = getParentNode(element);
      while (svgOffsetParent && !isLastTraversableNode(svgOffsetParent)) {
        if (isElement(svgOffsetParent) && !isStaticPositioned(svgOffsetParent)) {
          return svgOffsetParent;
        }
        svgOffsetParent = getParentNode(svgOffsetParent);
      }
      return win;
    }
    let offsetParent = getTrueOffsetParent(element, polyfill);
    while (offsetParent && isTableElement(offsetParent) && isStaticPositioned(offsetParent)) {
      offsetParent = getTrueOffsetParent(offsetParent, polyfill);
    }
    if (offsetParent && isLastTraversableNode(offsetParent) && isStaticPositioned(offsetParent) && !isContainingBlock(offsetParent)) {
      return win;
    }
    return offsetParent || getContainingBlock(element) || win;
  }
  var getElementRects = async function(data) {
    const getOffsetParentFn = this.getOffsetParent || getOffsetParent;
    const getDimensionsFn = this.getDimensions;
    const floatingDimensions = await getDimensionsFn(data.floating);
    return {
      reference: getRectRelativeToOffsetParent(data.reference, await getOffsetParentFn(data.floating), data.strategy),
      floating: {
        x: 0,
        y: 0,
        width: floatingDimensions.width,
        height: floatingDimensions.height
      }
    };
  };
  function isRTL(element) {
    return getComputedStyle2(element).direction === "rtl";
  }
  var platform = {
    convertOffsetParentRelativeRectToViewportRelativeRect,
    getDocumentElement,
    getClippingRect,
    getOffsetParent,
    getElementRects,
    getClientRects,
    getDimensions,
    getScale,
    isElement,
    isRTL
  };
  function rectsAreEqual(a, b) {
    return a.x === b.x && a.y === b.y && a.width === b.width && a.height === b.height;
  }
  function observeMove(element, onMove, ancestorResize) {
    let io = null;
    let timeoutId;
    const root = getDocumentElement(element);
    function cleanup() {
      var _io;
      clearTimeout(timeoutId);
      (_io = io) == null || _io.disconnect();
      io = null;
    }
    function refresh(skip, threshold) {
      if (skip === void 0) {
        skip = false;
      }
      if (threshold === void 0) {
        threshold = 1;
      }
      cleanup();
      const elementRectForRootMargin = element.getBoundingClientRect();
      const {
        left,
        top,
        width,
        height
      } = elementRectForRootMargin;
      if (!skip) {
        onMove();
      }
      if (!width || !height) {
        return;
      }
      const insetTop = floor(top);
      const insetRight = floor(root.clientWidth - (left + width));
      const insetBottom = floor(root.clientHeight - (top + height));
      const insetLeft = floor(left);
      const rootMargin = -insetTop + "px " + -insetRight + "px " + -insetBottom + "px " + -insetLeft + "px";
      const options = {
        rootMargin,
        threshold: max(0, min(1, threshold)) || 1
      };
      let isFirstUpdate = true;
      function handleObserve(entries) {
        const ratio = entries[0].intersectionRatio;
        if (!rectsAreEqual(elementRectForRootMargin, element.getBoundingClientRect())) {
          return refresh();
        }
        if (ratio !== threshold) {
          if (!isFirstUpdate) {
            return refresh();
          }
          if (!ratio) {
            timeoutId = setTimeout(() => {
              refresh(false, 1e-7);
            }, 1e3);
          } else {
            refresh(false, ratio);
          }
        }
        isFirstUpdate = false;
      }
      try {
        io = new IntersectionObserver(handleObserve, {
          ...options,
          // Handle <iframe>s
          root: root.ownerDocument
        });
      } catch (_e) {
        io = new IntersectionObserver(handleObserve, options);
      }
      io.observe(element);
    }
    const win = getWindow(element);
    const handleResize = () => refresh(ancestorResize);
    win.addEventListener("resize", handleResize);
    refresh(true);
    return () => {
      win.removeEventListener("resize", handleResize);
      cleanup();
    };
  }
  function autoUpdate(reference, floating, update, options) {
    if (options === void 0) {
      options = {};
    }
    const {
      ancestorScroll = true,
      ancestorResize = true,
      elementResize = typeof ResizeObserver === "function",
      layoutShift = typeof IntersectionObserver === "function",
      animationFrame = false
    } = options;
    const referenceEl = unwrapElement(reference);
    const ancestors = ancestorScroll || ancestorResize ? [...referenceEl ? getOverflowAncestors(referenceEl) : [], ...floating ? getOverflowAncestors(floating) : []] : [];
    ancestors.forEach((ancestor) => {
      ancestorScroll && ancestor.addEventListener("scroll", update);
      ancestorResize && ancestor.addEventListener("resize", update);
    });
    const cleanupIo = referenceEl && layoutShift ? observeMove(referenceEl, update, ancestorResize) : null;
    let reobserveFrame = -1;
    let resizeObserver = null;
    if (elementResize) {
      resizeObserver = new ResizeObserver((_ref) => {
        let [firstEntry] = _ref;
        if (firstEntry && firstEntry.target === referenceEl && resizeObserver && floating) {
          resizeObserver.unobserve(floating);
          cancelAnimationFrame(reobserveFrame);
          reobserveFrame = requestAnimationFrame(() => {
            var _resizeObserver;
            (_resizeObserver = resizeObserver) == null || _resizeObserver.observe(floating);
          });
        }
        update();
      });
      if (referenceEl && !animationFrame) {
        resizeObserver.observe(referenceEl);
      }
      if (floating) {
        resizeObserver.observe(floating);
      }
    }
    let frameId;
    let prevRefRect = animationFrame ? getBoundingClientRect(reference) : null;
    if (animationFrame) {
      frameLoop();
    }
    function frameLoop() {
      const nextRefRect = getBoundingClientRect(reference);
      if (prevRefRect && !rectsAreEqual(prevRefRect, nextRefRect)) {
        update();
      }
      prevRefRect = nextRefRect;
      frameId = requestAnimationFrame(frameLoop);
    }
    update();
    return () => {
      var _resizeObserver2;
      ancestors.forEach((ancestor) => {
        ancestorScroll && ancestor.removeEventListener("scroll", update);
        ancestorResize && ancestor.removeEventListener("resize", update);
      });
      cleanupIo == null || cleanupIo();
      (_resizeObserver2 = resizeObserver) == null || _resizeObserver2.disconnect();
      resizeObserver = null;
      if (animationFrame) {
        cancelAnimationFrame(frameId);
      }
    };
  }
  var offset2 = offset;
  var shift2 = shift;
  var flip2 = flip;
  var size2 = size;
  var computePosition2 = (reference, floating, options) => {
    const cache = /* @__PURE__ */ new Map();
    const mergedOptions = options != null ? options : {};
    const platformWithCache = {
      ...platform,
      ...mergedOptions.platform,
      _c: cache
    };
    return computePosition(reference, floating, {
      ...mergedOptions,
      platform: platformWithCache
    });
  };

  // frontend/src/core/floating.js
  function getViewportBoundary() {
    const vv = typeof window !== "undefined" ? window.visualViewport : null;
    if (vv && vv.width > 0 && vv.height > 0) {
      return {
        x: vv.offsetLeft || 0,
        y: vv.offsetTop || 0,
        width: vv.width,
        height: vv.height
      };
    }
    return {
      x: 0,
      y: 0,
      width: typeof window !== "undefined" ? window.innerWidth : 1280,
      height: typeof window !== "undefined" ? window.innerHeight : 800
    };
  }
  function placementToTransformOrigin(placement) {
    const p = String(placement || "bottom-start");
    const [side2, align] = p.split("-");
    if (side2 === "top") {
      if (align === "end") return "bottom right";
      if (align === "start") return "bottom left";
      return "bottom center";
    }
    if (side2 === "bottom") {
      if (align === "end") return "top right";
      if (align === "start") return "top left";
      return "top center";
    }
    if (side2 === "left") {
      if (align === "end") return "right bottom";
      if (align === "start") return "right top";
      return "right center";
    }
    if (side2 === "right") {
      if (align === "end") return "left bottom";
      if (align === "start") return "left top";
      return "left center";
    }
    return "top center";
  }
  async function positionFloating(referenceEl, floatingEl, opts) {
    if (!referenceEl || !floatingEl) return null;
    const o = opts || {};
    const pad = typeof o.padding === "number" ? o.padding : 8;
    const gap = typeof o.offset === "number" ? o.offset : 6;
    const boundary = getViewportBoundary();
    const middleware = [
      offset2(gap),
      flip2({
        padding: pad,
        boundary,
        fallbackAxisSideDirection: "start"
      }),
      shift2({
        padding: pad,
        boundary
      })
    ];
    if (o.constrainSize !== false) {
      middleware.push(size2({
        padding: pad,
        boundary,
        apply({ availableWidth, availableHeight, elements }) {
          const maxH = Math.max(120, Math.floor(Math.min(availableHeight, o.maxHeight || 520)));
          const maxW = Math.max(180, Math.floor(Math.min(availableWidth, o.maxWidth || boundary.width - pad * 2)));
          elements.floating.style.maxHeight = maxH + "px";
          elements.floating.style.maxWidth = maxW + "px";
        }
      }));
    }
    floatingEl.style.position = "fixed";
    const res = await computePosition2(referenceEl, floatingEl, {
      strategy: "fixed",
      placement: o.placement || "bottom-end",
      middleware
    });
    const rect = floatingEl.getBoundingClientRect();
    const minX = boundary.x + pad;
    const maxX = Math.max(minX, boundary.x + boundary.width - rect.width - pad);
    const minY = boundary.y + pad;
    const maxY = Math.max(minY, boundary.y + boundary.height - rect.height - pad);
    const clampedX = Math.round(Math.min(Math.max(res.x, minX), maxX));
    const clampedY = Math.round(Math.min(Math.max(res.y, minY), maxY));
    floatingEl.style.left = clampedX + "px";
    floatingEl.style.top = clampedY + "px";
    floatingEl.style.right = "auto";
    floatingEl.style.bottom = "auto";
    floatingEl.dataset.placement = res.placement;
    floatingEl.style.setProperty("--transform-origin", placementToTransformOrigin(res.placement));
    return { x: clampedX, y: clampedY, placement: res.placement };
  }
  function createFloatingPopover({
    trigger,
    popover,
    placement = "bottom-end",
    offset: gap = 8,
    maxWidth = 360,
    maxHeight = 460,
    onOpen,
    onClose
  }) {
    let openState = false;
    let cleanupAuto = null;
    const update = () => {
      if (!openState || !trigger || !popover) return Promise.resolve(null);
      return positionFloating(trigger, popover, { placement, offset: gap, maxWidth, maxHeight });
    };
    const onViewportChange = () => {
      if (openState) update();
    };
    const onDocClick = (e) => {
      if (!openState) return;
      if (popover.contains(e.target) || trigger && trigger.contains(e.target)) return;
      close();
    };
    const onDocKey = (e) => {
      if (openState && e.key === "Escape") {
        e.stopPropagation();
        close();
        if (trigger && typeof trigger.focus === "function") trigger.focus();
      }
    };
    function open() {
      if (!popover || !trigger) return;
      if (openState) {
        update();
        return;
      }
      openState = true;
      popover.classList.add("on");
      popover.setAttribute("aria-hidden", "false");
      trigger.setAttribute("aria-expanded", "true");
      if (typeof onOpen === "function") onOpen();
      update();
      if (cleanupAuto) {
        try {
          cleanupAuto();
        } catch (_) {
        }
      }
      cleanupAuto = autoUpdate(trigger, popover, () => {
        update();
      });
      if (window.visualViewport) {
        window.visualViewport.addEventListener("resize", onViewportChange);
        window.visualViewport.addEventListener("scroll", onViewportChange);
      }
      setTimeout(() => {
        document.addEventListener("click", onDocClick);
        document.addEventListener("keydown", onDocKey);
      }, 0);
    }
    function close() {
      if (!openState) return;
      openState = false;
      if (popover) {
        popover.classList.remove("on");
        popover.setAttribute("aria-hidden", "true");
      }
      if (trigger) trigger.setAttribute("aria-expanded", "false");
      if (cleanupAuto) {
        try {
          cleanupAuto();
        } catch (_) {
        }
        cleanupAuto = null;
      }
      if (window.visualViewport) {
        window.visualViewport.removeEventListener("resize", onViewportChange);
        window.visualViewport.removeEventListener("scroll", onViewportChange);
      }
      document.removeEventListener("click", onDocClick);
      document.removeEventListener("keydown", onDocKey);
      if (typeof onClose === "function") onClose();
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

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/activity.mjs
  var Activity = [
    [
      "path",
      {
        d: "M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2"
      }
    ]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/arrow-down.mjs
  var ArrowDown = [
    ["path", { d: "M12 5v14" }],
    ["path", { d: "m19 12-7 7-7-7" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/arrow-left-right.mjs
  var ArrowLeftRight = [
    ["path", { d: "M8 3 4 7l4 4" }],
    ["path", { d: "M4 7h16" }],
    ["path", { d: "m16 21 4-4-4-4" }],
    ["path", { d: "M20 17H4" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/bot.mjs
  var Bot = [
    ["path", { d: "M12 8V4H8" }],
    ["rect", { width: "16", height: "12", x: "4", y: "8", rx: "2" }],
    ["path", { d: "M2 14h2" }],
    ["path", { d: "M20 14h2" }],
    ["path", { d: "M15 13v2" }],
    ["path", { d: "M9 13v2" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/brain.mjs
  var Brain = [
    ["path", { d: "M12 18V5" }],
    ["path", { d: "M15 13a4.17 4.17 0 0 1-3-4 4.17 4.17 0 0 1-3 4" }],
    ["path", { d: "M17.707 6.294A3 3 0 1 0 12 5a3 3 0 1 0-5.707 1.294" }],
    ["path", { d: "M17.996 5.125a4 4 0 0 1 2.526 5.77" }],
    ["path", { d: "M18 18a4 4 0 0 0 2-7.465" }],
    ["path", { d: "M19.967 17.482a4 4 0 1 1-7.967.517 4 4 0 1 1-7.967-.517" }],
    ["path", { d: "M6 18a4 4 0 0 1-2-7.465" }],
    ["path", { d: "M6.004 5.125a4 4 0 0 0-2.526 5.77" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/chart-column.mjs
  var ChartColumn = [
    ["path", { d: "M3 3v16a2 2 0 0 0 2 2h16" }],
    ["path", { d: "M18 17V9" }],
    ["path", { d: "M13 17V5" }],
    ["path", { d: "M8 17v-3" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/check.mjs
  var Check = [["path", { d: "M20 6 9 17l-5-5" }]];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/chevron-down.mjs
  var ChevronDown = [["path", { d: "m6 9 6 6 6-6" }]];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/chevron-right.mjs
  var ChevronRight = [["path", { d: "m9 18 6-6-6-6" }]];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/circle-check.mjs
  var CircleCheck = [
    ["circle", { cx: "12", cy: "12", r: "10" }],
    ["path", { d: "m16 9-5.5 5.5L8 12" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/circle-exclamation-point.mjs
  var CircleExclamationPoint = [
    ["circle", { cx: "12", cy: "12", r: "10" }],
    ["line", { x1: "12", x2: "12", y1: "8", y2: "12" }],
    ["line", { x1: "12", x2: "12.01", y1: "16", y2: "16" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/clock.mjs
  var Clock = [
    ["circle", { cx: "12", cy: "12", r: "10" }],
    ["path", { d: "M12 6v6l4 2" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/code-xml.mjs
  var CodeXml = [
    ["path", { d: "m18 16 4-4-4-4" }],
    ["path", { d: "m6 8-4 4 4 4" }],
    ["path", { d: "m14.5 4-5 16" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/copy.mjs
  var Copy = [
    ["rect", { width: "14", height: "14", x: "8", y: "8", rx: "2", ry: "2" }],
    ["path", { d: "M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/cpu.mjs
  var Cpu = [
    ["path", { d: "M12 20v2" }],
    ["path", { d: "M12 2v2" }],
    ["path", { d: "M17 20v2" }],
    ["path", { d: "M17 2v2" }],
    ["path", { d: "M2 12h2" }],
    ["path", { d: "M2 17h2" }],
    ["path", { d: "M2 7h2" }],
    ["path", { d: "M20 12h2" }],
    ["path", { d: "M20 17h2" }],
    ["path", { d: "M20 7h2" }],
    ["path", { d: "M7 20v2" }],
    ["path", { d: "M7 2v2" }],
    ["rect", { x: "4", y: "4", width: "16", height: "16", rx: "2" }],
    ["rect", { x: "8", y: "8", width: "8", height: "8", rx: "1" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/download.mjs
  var Download = [
    ["path", { d: "M12 15V3" }],
    ["path", { d: "M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" }],
    ["path", { d: "m7 10 5 5 5-5" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/ellipsis.mjs
  var Ellipsis = [
    ["circle", { cx: "12", cy: "12", r: "1" }],
    ["circle", { cx: "19", cy: "12", r: "1" }],
    ["circle", { cx: "5", cy: "12", r: "1" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/external-link.mjs
  var ExternalLink = [
    ["path", { d: "M15 3h6v6" }],
    ["path", { d: "M10 14 21 3" }],
    ["path", { d: "M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/file-code.mjs
  var FileCode = [
    [
      "path",
      {
        d: "M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z"
      }
    ],
    ["path", { d: "M14 2v5a1 1 0 0 0 1 1h5" }],
    ["path", { d: "M10 12.5 8 15l2 2.5" }],
    ["path", { d: "m14 12.5 2 2.5-2 2.5" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/file-diff.mjs
  var FileDiff = [
    [
      "path",
      {
        d: "M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z"
      }
    ],
    ["path", { d: "M9 10h6" }],
    ["path", { d: "M12 13V7" }],
    ["path", { d: "M9 17h6" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/folder-open.mjs
  var FolderOpen = [
    [
      "path",
      {
        d: "m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2"
      }
    ]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/folder.mjs
  var Folder = [
    [
      "path",
      {
        d: "M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"
      }
    ]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/git-branch.mjs
  var GitBranch = [
    ["path", { d: "M15 6a9 9 0 0 0-9 9V3" }],
    ["circle", { cx: "18", cy: "6", r: "3" }],
    ["circle", { cx: "6", cy: "18", r: "3" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/globe.mjs
  var Globe = [
    ["circle", { cx: "12", cy: "12", r: "10" }],
    ["path", { d: "M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20" }],
    ["path", { d: "M2 12h20" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/image.mjs
  var Image2 = [
    ["rect", { width: "18", height: "18", x: "3", y: "3", rx: "2", ry: "2" }],
    ["circle", { cx: "9", cy: "9", r: "2" }],
    ["path", { d: "m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/layers.mjs
  var Layers = [
    [
      "path",
      {
        d: "M12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83z"
      }
    ],
    ["path", { d: "M2 12a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 12" }],
    ["path", { d: "M2 17a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 17" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/loader-circle.mjs
  var LoaderCircle = [["path", { d: "M21 12a9 9 0 1 1-6.219-8.56" }]];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/lock.mjs
  var Lock = [
    ["rect", { width: "18", height: "11", x: "3", y: "11", rx: "2", ry: "2" }],
    ["path", { d: "M7 11V7a5 5 0 0 1 10 0v4" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/maximize-2.mjs
  var Maximize2 = [
    ["path", { d: "M15 3h6v6" }],
    ["path", { d: "m21 3-7 7" }],
    ["path", { d: "m3 21 7-7" }],
    ["path", { d: "M9 21H3v-6" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/menu.mjs
  var Menu = [
    ["path", { d: "M4 5h16" }],
    ["path", { d: "M4 12h16" }],
    ["path", { d: "M4 19h16" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/minimize-2.mjs
  var Minimize2 = [
    ["path", { d: "m14 10 7-7" }],
    ["path", { d: "M20 10h-6V4" }],
    ["path", { d: "m3 21 7-7" }],
    ["path", { d: "M4 14h6v6" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/monitor.mjs
  var Monitor = [
    ["rect", { width: "20", height: "14", x: "2", y: "3", rx: "2" }],
    ["line", { x1: "8", x2: "16", y1: "21", y2: "21" }],
    ["line", { x1: "12", x2: "12", y1: "17", y2: "21" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/moon.mjs
  var Moon = [
    [
      "path",
      {
        d: "M20.985 12.486a9 9 0 1 1-9.473-9.472c.405-.022.617.46.402.803a6 6 0 0 0 8.268 8.268c.344-.215.825-.004.803.401"
      }
    ]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/palette.mjs
  var Palette = [
    [
      "path",
      {
        d: "M12 22a1 1 0 0 1 0-20 10 9 0 0 1 10 9 5 5 0 0 1-5 5h-2.25a1.75 1.75 0 0 0-1.4 2.8l.3.4a1.75 1.75 0 0 1-1.4 2.8z"
      }
    ],
    ["circle", { cx: "13.5", cy: "6.5", r: ".5", fill: "currentColor" }],
    ["circle", { cx: "17.5", cy: "10.5", r: ".5", fill: "currentColor" }],
    ["circle", { cx: "6.5", cy: "12.5", r: ".5", fill: "currentColor" }],
    ["circle", { cx: "8.5", cy: "7.5", r: ".5", fill: "currentColor" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/panel-right-open.mjs
  var PanelRightOpen = [
    ["rect", { width: "18", height: "18", x: "3", y: "3", rx: "2" }],
    ["path", { d: "M15 3v18" }],
    ["path", { d: "m10 15-3-3 3-3" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/panel-right.mjs
  var PanelRight = [
    ["rect", { width: "18", height: "18", x: "3", y: "3", rx: "2" }],
    ["path", { d: "M15 3v18" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/pen-line.mjs
  var PenLine = [
    ["path", { d: "M13 21h8" }],
    [
      "path",
      {
        d: "M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 .623.622l4.353-1.32a2 2 0 0 0 .83-.497z"
      }
    ]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/pin.mjs
  var Pin = [
    ["path", { d: "M12 17v5" }],
    [
      "path",
      {
        d: "M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"
      }
    ]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/plus.mjs
  var Plus = [
    ["path", { d: "M5 12h14" }],
    ["path", { d: "M12 5v14" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/refresh-cw.mjs
  var RefreshCw = [
    ["path", { d: "M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8" }],
    ["path", { d: "M21 3v5h-5" }],
    ["path", { d: "M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16" }],
    ["path", { d: "M8 16H3v5" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/rotate-ccw.mjs
  var RotateCcw = [
    ["path", { d: "M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" }],
    ["path", { d: "M3 3v5h5" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/scale.mjs
  var Scale = [
    ["path", { d: "M12 3v18" }],
    ["path", { d: "m19 8 3 8a5 5 0 0 1-6 0zV7" }],
    ["path", { d: "M3 7h1a17 17 0 0 0 8-2 17 17 0 0 0 8 2h1" }],
    ["path", { d: "m5 8 3 8a5 5 0 0 1-6 0zV7" }],
    ["path", { d: "M7 21h10" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/search.mjs
  var Search = [
    ["path", { d: "m21 21-4.34-4.34" }],
    ["circle", { cx: "11", cy: "11", r: "8" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/send.mjs
  var Send = [
    [
      "path",
      {
        d: "M10.03 15.76a3 3 0 0 0-1.8-1.8l-5.71-2.08a1 1 0 0 1 .1-1.8l17-7a1 1 0 0 1 1.3 1.3l-7 17a1 1 0 0 1-1.86-.04z"
      }
    ],
    ["path", { d: "M20.7 3.3 9.34 14.66" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/shield.mjs
  var Shield = [
    [
      "path",
      {
        d: "M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"
      }
    ]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/sliders-horizontal.mjs
  var SlidersHorizontal = [
    ["path", { d: "M10 5H3" }],
    ["path", { d: "M12 19H3" }],
    ["path", { d: "M14 3v4" }],
    ["path", { d: "M16 17v4" }],
    ["path", { d: "M21 12h-9" }],
    ["path", { d: "M21 19h-5" }],
    ["path", { d: "M21 5h-7" }],
    ["path", { d: "M8 10v4" }],
    ["path", { d: "M8 12H3" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/sparkles.mjs
  var Sparkles = [
    [
      "path",
      {
        d: "M11.017 2.814a1 1 0 0 1 1.966 0l1.051 5.558a2 2 0 0 0 1.594 1.594l5.558 1.051a1 1 0 0 1 0 1.966l-5.558 1.051a2 2 0 0 0-1.594 1.594l-1.051 5.558a1 1 0 0 1-1.966 0l-1.051-5.558a2 2 0 0 0-1.594-1.594l-5.558-1.051a1 1 0 0 1 0-1.966l5.558-1.051a2 2 0 0 0 1.594-1.594z"
      }
    ],
    ["path", { d: "M20 2v4" }],
    ["path", { d: "M22 4h-4" }],
    ["circle", { cx: "4", cy: "20", r: "2" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/square.mjs
  var Square = [["rect", { width: "18", height: "18", x: "3", y: "3", rx: "2" }]];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/sun.mjs
  var Sun = [
    ["circle", { cx: "12", cy: "12", r: "4" }],
    ["path", { d: "M12 2v2" }],
    ["path", { d: "M12 20v2" }],
    ["path", { d: "m4.93 4.93 1.41 1.41" }],
    ["path", { d: "m17.66 17.66 1.41 1.41" }],
    ["path", { d: "M2 12h2" }],
    ["path", { d: "M20 12h2" }],
    ["path", { d: "m6.34 17.66-1.41 1.41" }],
    ["path", { d: "m19.07 4.93-1.41 1.41" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/tag.mjs
  var Tag = [
    [
      "path",
      {
        d: "M12.586 2.586A2 2 0 0 0 11.172 2H4a2 2 0 0 0-2 2v7.172a2 2 0 0 0 .586 1.414l8.704 8.704a2.426 2.426 0 0 0 3.42 0l6.58-6.58a2.426 2.426 0 0 0 0-3.42z"
      }
    ],
    ["circle", { cx: "7.5", cy: "7.5", r: ".5", fill: "currentColor" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/terminal.mjs
  var Terminal = [
    ["path", { d: "M12 19h8" }],
    ["path", { d: "m4 17 6-6-6-6" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/trash.mjs
  var Trash = [
    ["path", { d: "M10 11v6" }],
    ["path", { d: "M14 11v6" }],
    ["path", { d: "M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6" }],
    ["path", { d: "M3 6h18" }],
    ["path", { d: "M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/upload.mjs
  var Upload = [
    ["path", { d: "M12 3v12" }],
    ["path", { d: "m17 8-5-5-5 5" }],
    ["path", { d: "M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/wrench.mjs
  var Wrench = [
    [
      "path",
      {
        d: "M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.106-3.105c.32-.322.863-.22.983.218a6 6 0 0 1-8.259 7.057l-7.91 7.91a1 1 0 0 1-2.999-3l7.91-7.91a6 6 0 0 1 7.057-8.259c.438.12.54.662.219.984z"
      }
    ]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/x.mjs
  var X = [
    ["path", { d: "M18 6 6 18" }],
    ["path", { d: "m6 6 12 12" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/zap.mjs
  var Zap = [
    [
      "path",
      {
        d: "M15.914 4a1.5 1.5 0 0 0-2.474-1.561l-9 9A1.5 1.5 0 0 0 5.5 14h4.002a.5.5 0 0 1 .471.666L8.086 20a1.5 1.5 0 0 0 2.475 1.56l9-9A1.5 1.5 0 0 0 18.5 10h-3.997a.5.5 0 0 1-.472-.667z"
      }
    ]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/zoom-in.mjs
  var ZoomIn = [
    ["circle", { cx: "11", cy: "11", r: "8" }],
    ["line", { x1: "21", x2: "16.65", y1: "21", y2: "16.65" }],
    ["line", { x1: "11", x2: "11", y1: "8", y2: "14" }],
    ["line", { x1: "8", x2: "14", y1: "11", y2: "11" }]
  ];

  // ../../../../antigravity-web/node_modules/lucide/dist/esm/icons/zoom-out.mjs
  var ZoomOut = [
    ["circle", { cx: "11", cy: "11", r: "8" }],
    ["line", { x1: "21", x2: "16.65", y1: "21", y2: "16.65" }],
    ["line", { x1: "8", x2: "14", y1: "11", y2: "11" }]
  ];

  // frontend/src/core/icons.js
  var ICONS = {
    activity: Activity,
    alertCircle: CircleExclamationPoint,
    arrowDown: ArrowDown,
    arrowLeftRight: ArrowLeftRight,
    barChart: ChartColumn,
    bot: Bot,
    brain: Brain,
    check: Check,
    checkCircle: CircleCheck,
    chevronDown: ChevronDown,
    chevronRight: ChevronRight,
    clock: Clock,
    code: CodeXml,
    copy: Copy,
    cpu: Cpu,
    download: Download,
    edit: PenLine,
    externalLink: ExternalLink,
    fileCode: FileCode,
    fileDiff: FileDiff,
    folder: Folder,
    folderOpen: FolderOpen,
    gitBranch: GitBranch,
    globe: Globe,
    image: Image2,
    layers: Layers,
    loader: LoaderCircle,
    lock: Lock,
    maximize: Maximize2,
    menu: Menu,
    minimize: Minimize2,
    monitor: Monitor,
    moon: Moon,
    more: Ellipsis,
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
    trash: Trash,
    upload: Upload,
    wrench: Wrench,
    x: X,
    zap: Zap,
    zoomIn: ZoomIn,
    zoomOut: ZoomOut
  };
  function escAttr(v) {
    return String(v == null ? "" : v).replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  }
  function iconSvg(nameOrNode, opts) {
    const node = typeof nameOrNode === "string" ? ICONS[nameOrNode] : nameOrNode;
    if (!Array.isArray(node)) return "";
    const o = opts || {};
    const size3 = Number(o.size) || 15;
    const strokeWidth = Number(o.strokeWidth) || 1.8;
    const cls = o.cls ? "st-ico " + o.cls : "st-ico";
    const body = node.map(([tag, attrs]) => {
      const a = Object.entries(attrs || {}).map(([k, v]) => k + '="' + escAttr(v) + '"').join(" ");
      return "<" + tag + (a ? " " + a : "") + "/>";
    }).join("");
    return '<svg class="' + escAttr(cls) + '" viewBox="0 0 24 24" width="' + size3 + '" height="' + size3 + '" stroke="currentColor" stroke-width="' + strokeWidth + '" stroke-linecap="round" stroke-linejoin="round" fill="none" aria-hidden="true">' + body + "</svg>";
  }
  var THINK_ICON_PRESETS = [
    { id: "orbit", name: "反重力星轨", desc: "星轨流光公转" },
    { id: "star", name: "灵感四芒星", desc: "双星轻柔微闪" },
    { id: "bubbles", name: "思绪云泡", desc: "轻盈气泡浮起" }
  ];
  function normalizeThinkIconStyle(raw) {
    const s = String(raw || "orbit").trim().toLowerCase();
    return s === "star" || s === "bubbles" || s === "orbit" ? s : "orbit";
  }
  function thinkIconSvg(style, opts) {
    const st = normalizeThinkIconStyle(style);
    const o = opts || {};
    const size3 = Number(o.size) || 15;
    const cls = "tk-svg tk-svg-" + st + (o.cls ? " " + o.cls : "");
    if (st === "star") {
      return '<svg class="' + escAttr(cls) + '" viewBox="0 0 20 20" width="' + size3 + '" height="' + size3 + '" fill="none" aria-hidden="true"><path class="tk-star-main" d="M8.8 3.6 Q9.5 10.1 16.0 10.8 Q9.5 11.5 8.8 18.0 Q8.1 11.5 1.6 10.8 Q8.1 10.1 8.8 3.6 Z" fill="currentColor"/><path class="tk-star-sub" d="M15.6 1.8 Q15.9 4.1 18.2 4.4 Q15.9 4.7 15.6 7.0 Q15.3 4.7 13.0 4.4 Q15.3 4.1 15.6 1.8 Z" fill="currentColor"/></svg>';
    }
    if (st === "bubbles") {
      return '<svg class="' + escAttr(cls) + '" viewBox="0 0 20 20" width="' + size3 + '" height="' + size3 + '" fill="none" aria-hidden="true"><circle class="tk-bub-1" cx="4.0" cy="15.8" r="1.45" fill="currentColor" fill-opacity="0.72"/><circle class="tk-bub-2" cx="7.9" cy="12.2" r="2.25" fill="currentColor" fill-opacity="0.88"/><g class="tk-bub-3"><circle cx="13.4" cy="7.3" r="4.15" fill="currentColor" fill-opacity="0.18" stroke="currentColor" stroke-width="1.45"/><circle cx="12.0" cy="6.0" r="0.95" fill="currentColor" fill-opacity="0.88"/></g></svg>';
    }
    return '<svg class="' + escAttr(cls) + '" viewBox="0 0 20 20" width="' + size3 + '" height="' + size3 + '" fill="none" aria-hidden="true"><ellipse class="tk-orb-ring" cx="10" cy="10" rx="7.6" ry="3.3" transform="rotate(-28 10 10)" stroke="currentColor" stroke-width="1.3" stroke-opacity="0.32"/><ellipse class="tk-orb-comet" cx="10" cy="10" rx="7.6" ry="3.3" transform="rotate(-28 10 10)" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-dasharray="10 26" stroke-dashoffset="0"/><circle class="tk-orb-core" cx="10" cy="10" r="2.25" fill="currentColor"/></svg>';
  }
  function applyChromeIcons() {
    const replacements = [
      ["menuBtn", iconSvg("menu", { size: 16 })],
      ["settingsBtn", iconSvg("sliders", { size: 14 })],
      ["newBtn", iconSvg("plus", { size: 15 }) + "<span>新建对话</span>"],
      ["newWtBtn", iconSvg("gitBranch", { size: 14 }) + "<span>隔离</span>"],
      ["wbBtn", iconSvg("bot", { size: 14 }) + "<span>智体</span>"],
      ["cmdBtn", iconSvg("terminal", { size: 14 }) + "<span>命令</span>"],
      ["treeBtn", iconSvg("folderOpen", { size: 14 }) + "<span>文件</span>"],
      ["usageBtn", iconSvg("barChart", { size: 14 }) + "<span>用量</span>"],
      ["jobBtn", iconSvg("cpu", { size: 14 }) + '<span>任务</span><span id="jobDot"></span>'],
      ["taskBtn", iconSvg("clock", { size: 14 }) + "<span>定时</span>"],
      ["accountQuotaBtn", iconSvg("activity", { size: 15 }) + "<span>账号额度总览</span>"],
      ["tpsBtn", iconSvg("zap", { size: 15 }) + "<span>TPS 看板</span>"],
      ["relayBtn", iconSvg("arrowLeftRight", { size: 14 }) + "<span>中转站网关</span>"],
      ["wbTopBtn", iconSvg("bot", { size: 16 })],
      ["tpsTopBtn", iconSvg("zap", { size: 16 })],
      ["paletteTopBtn", iconSvg("palette", { size: 16 })],
      ["attachBtn", iconSvg("plus", { size: 16 })],
      ["send", iconSvg("send", { size: 14 }) + "<span>发送</span>"],
      ["stop", iconSvg("square", { size: 13 }) + "<span>停</span>"],
      ["toBot", iconSvg("arrowDown", { size: 16 })]
    ];
    for (const [id, html] of replacements) {
      const el = document.getElementById(id);
      if (el) el.innerHTML = html;
    }
    const sIc = document.querySelector("#searchBox .ic");
    if (sIc) sIc.innerHTML = iconSvg("search", { size: 14 });
  }

  // frontend/src/core/i18n.js
  var LANG_KEY = "agy_ui_lang";
  var ELEMENT_MAP = [
    ["rtPillTxt", { zh: "就绪", en: "Ready", onlyIfIn: ["就绪", "Ready"] }],
    ["compactBtn", { zh: "📦 高保真压缩", en: "📦 Compact" }],
    ["verifyModelBtn", { zh: "🧬 验真", en: "🧬 Verify" }],
    ["modeSwitch", { zh: "🛠️ Agent 工具 ▾", en: "🛠️ Agent Tools ▾", onlyIfIn: ["🛠️ Agent 工具 ▾", "🛠️ Agent Tools ▾"] }],
    ["cacheHintNew", { zh: "带摘要开新会话", en: "New Chat w/ Summary" }],
    ["cacheHintIgnore", { zh: "忽略", en: "Dismiss" }],
    ["modePickerTitle", { zh: "选择对话模式", en: "Select Chat Mode" }],
    ["modePickerNote", {
      zh: "选择后需点“确认切换”才生效。不更换模型或思考档位，不打断正在运行的任务。",
      en: 'Click "Confirm" to apply. Keeps current model/effort and never interrupts active tasks.'
    }],
    ["newBtn", { zh: "+ 新建会话", en: "+ New Chat", onlyIfIn: ["+ 新建会话", "+ New Chat", "新建会话", "New Chat"] }],
    ["accountCenterBtn", { zh: "🛡️ 账号中心", en: "🛡️ Account Center" }],
    ["send", { zh: "发送", en: "Send", onlyIfIn: ["发送", "Send"] }]
  ];
  var TITLE_MAP = [
    ["wideToggleBtn", { zh: "聚焦阅读 (720px) / 开发宽屏切换", en: "Toggle Focus (720px) / Wide Mode" }],
    ["paletteTopBtn", { zh: "打开主题调色板与装扮工作室", en: "Open Theme Studio & Mascots" }],
    ["councilTopBtn", { zh: "多模型实时讨论室（议会）", en: "Live Multi-Model Council Room" }],
    ["wbTopBtn", { zh: "子智能体 / 技能 / 产物 / Diff", en: "Subagents / Skills / Artifacts / Diff" }],
    ["tpsTopBtn", { zh: "打开小果 TPS 看板", en: "Open Xiaoguo TPS Telemetry Panel" }],
    ["modelPickerBtn", { zh: "选择模型", en: "Select Model" }],
    ["rtPillBtn", { zh: "本机 Agent / 子智能体 / Colab GPU 状态", en: "Local Agent / Subagent / Colab GPU Status" }],
    ["toBot", { zh: "回到底部", en: "Scroll to Bottom" }]
  ];
  var PLACEHOLDER_MAP = [
    ["inp", {
      zh: "输入消息… (Enter 发送，Shift+Enter 换行，支持粘贴图片/文件)",
      en: "Message… (Enter to send, Shift+Enter for newline, paste images/files)"
    }]
  ];
  function getUiLang() {
    try {
      const saved = localStorage.getItem(LANG_KEY);
      if (saved === "en" || saved === "zh") return saved;
    } catch (_e) {
    }
    return "zh";
  }
  function applyUiLang(nextLang) {
    const lang = nextLang === "en" || nextLang === "zh" ? nextLang : getUiLang();
    try {
      localStorage.setItem(LANG_KEY, lang);
    } catch (_e) {
    }
    document.documentElement.dataset.lang = lang;
    const langBtn = document.getElementById("langTopBtn");
    if (langBtn) {
      langBtn.textContent = lang === "en" ? "中" : "EN";
      langBtn.title = lang === "en" ? "切换为简体中文界面" : "Switch UI to English";
      langBtn.setAttribute("aria-pressed", String(lang === "en"));
    }
    for (const [id, spec] of ELEMENT_MAP) {
      const el = document.getElementById(id);
      if (!el) continue;
      const cur = (el.textContent || "").trim();
      if (spec.onlyIfIn && !spec.onlyIfIn.includes(cur)) continue;
      el.textContent = spec[lang];
    }
    for (const [id, spec] of TITLE_MAP) {
      const el = document.getElementById(id);
      if (el) el.title = spec[lang];
    }
    for (const [id, spec] of PLACEHOLDER_MAP) {
      const el = document.getElementById(id);
      if (el && "placeholder" in el) {
        if (lang === "en") {
          if (!el.dataset.zhPlaceholder) el.dataset.zhPlaceholder = el.placeholder || spec.zh;
          el.placeholder = spec.en;
        } else {
          el.placeholder = el.dataset.zhPlaceholder || spec.zh;
        }
      }
    }
    const lbl = document.getElementById("modelPickerLbl");
    if (lbl) {
      const cur = (lbl.textContent || "").trim();
      if (lang === "en" && cur === "选择模型…") lbl.textContent = "Select model…";
      if (lang === "zh" && cur === "Select model…") lbl.textContent = "选择模型…";
    }
    const banner = document.getElementById("standaloneRelayCard");
    if (banner) {
      renderStandaloneBannerBody(banner);
    }
    return lang;
  }
  function initUiLangToggle() {
    const btn = document.getElementById("langTopBtn");
    if (btn && !btn.dataset.langBound) {
      btn.dataset.langBound = "1";
      btn.addEventListener("click", () => {
        applyUiLang(getUiLang() === "en" ? "zh" : "en");
      });
    }
    applyUiLang(getUiLang());
  }
  function renderStandaloneBannerBody(card) {
    const isEn = getUiLang() === "en";
    card.innerHTML = '<div style="font-weight:700;margin-bottom:6px;color:var(--acc,#2dd4bf)">' + (isEn ? "Standalone Relay Mode Active" : "当前运行于独立中转站模式（无需 Antigravity CLI）") + '</div><div style="font-size:12.5px;color:var(--dim,#94a3b8);line-height:1.6">' + (isEn ? "No local Antigravity CLI detected. Click <b>Providers</b> in the sidebar to add any OpenAI, Anthropic, DeepSeek, or bf16.ai API key and start chatting or launch the live Multi-Model Council Room." : "未检测到本机 Antigravity CLI，已自动隐藏专属槽位栏。点击左侧「中转模型 / 供应商」填入任意 OpenAI、Anthropic、DeepSeek 或 bf16.ai API Key，即可直接开聊或发起多模型实时议会。") + "</div>";
  }
  function applyStandaloneRelayMode(standalone, hasProviders) {
    const isStandalone = Boolean(standalone);
    document.documentElement.classList.toggle("standalone-relay", isStandalone);
    const slotWrap = document.getElementById("slotPillWrap");
    if (slotWrap) {
      slotWrap.style.display = isStandalone ? "none" : "";
    }
    const acctCenterBtn = document.getElementById("accountCenterBtn");
    if (acctCenterBtn) {
      acctCenterBtn.style.display = isStandalone ? "none" : "";
    }
    if (isStandalone && !hasProviders) {
      const logEl = document.getElementById("log");
      if (logEl && !document.getElementById("standaloneRelayCard")) {
        const card = document.createElement("div");
        card.id = "standaloneRelayCard";
        card.className = "tip";
        card.style.cssText = "margin:16px auto;max-width:640px;padding:16px 18px;border-radius:14px;border:1px solid color-mix(in oklch,var(--acc,#2dd4bf) 35%,transparent);background:color-mix(in oklch,var(--bg,#0b1116) 72%,transparent);text-align:left;";
        renderStandaloneBannerBody(card);
        logEl.prepend(card);
      }
    }
  }

  // frontend/src/core/store.js
  var session = null;
  var attached = [];
  var citedQuotes = [];
  var SESSION_CWD = "";
  var SESSION_WT = null;
  var CHAT_MODE = (function() {
    try {
      const saved = localStorage.getItem("agy_chat_mode");
      return ["agent", "chat", "plan"].includes(saved) ? saved : "agent";
    } catch (e) {
      return "agent";
    }
  })();
  var NEXT_COUNCIL = false;
  var LIVE_STREAMS = {};
  var _BG_WATCHERS = {};
  var _STOPPING_PROMISES = {};
  var _HIST_INITIAL_LIMIT = 24;
  var _HIST_PAGE_SIZE = 40;
  var HIST_PAGE = { sid: "", start: 0, total: 0, hasMore: false, userBefore: 0, loading: false };
  var acpDead = false;
  var RELAY = { list: [], dirty: null };
  var CFG = {
    theme: "dark",
    accent: "#4c9aff",
    fontSize: 15,
    density: "normal",
    msgWidth: 100,
    showThinking: true,
    showTools: true,
    markdown: true,
    highRiskConfirm: false,
    privacyShield: true,
    privacyStrictTools: true,
    privacyWatchlist: [],
    sendKey: "enter",
    sidebarWidth: 280,
    userName: "你",
    userNote: "",
    userAvatar: "",
    // Phase 5a schema (aligned with routes/__init__.py DEFAULT_SETTINGS)
    uiEdition: "studio",
    themeMode: "manual",
    dayTheme: "warm-paper",
    nightTheme: "catppuccin-mocha",
    activeTheme: "dark",
    accentColor: "#4c9aff",
    customThemes: [],
    aiName: "Antigravity",
    aiAvatar: "",
    aiAvatarShape: "circle",
    modelAvatars: {},
    wallpaper: "",
    wallpaperOpacity: 0.55,
    wallpaperBlur: 0,
    mascotImage: "",
    mascotEnabled: false,
    mascotStyle: "peek",
    mascotSize: 96,
    mascotOffsetX: 0,
    mascotOffsetY: 0,
    thinkIcon: "orbit",
    avatarSize: 28,
    bubbleColor: "",
    composerColor: "",
    panelOpacity: 0.62,
    panelBlur: 0,
    customTags: [],
    projectGroups: [],
    sessionTags: {},
    codeFontSize: 14,
    wideMode: false,
    readMode: "focus",
    readWidth: 720
  };
  var CMDS = [];
  var allSessions = [];
  var filterQ = "";
  var activeTagFilter = "";
  var COLAB_STATUS = null;
  var WORKDIR = "";
  var CONFIG = [];
  var MODES = [];
  var TIER = {};
  var AUTH_METHODS = [];
  var ACCT_INFO = {};
  var MCP = [];
  var PLUGINS = [];
  var RT = { sandbox: false, addDirs: [], effort: "" };
  var SESS_USAGE = {
    in: 0,
    out: 0,
    cacheRead: 0,
    cacheWrite: 0,
    think: 0,
    total: 0,
    cacheRate: null,
    cacheReported: false,
    turns: 0
  };
  var CTX = { used: 0, size: 0 };
  var CACHE_HINT = null;
  var OFFICIAL_MODELS = [];
  var _serverBootId = "";
  var _acpLoggedOut = false;
  var WB_SKILLS = [];
  var WB_DIFF_DIR = "";
  var dispatchGateBusy = false;
  var _reqSeq = 0;
  var _generation = 0;
  var _SESS_COMPOSE = /* @__PURE__ */ new Map();
  function _composeBucketKey(sid) {
    return String(sid || session || "__new__");
  }
  function _getComposeBucket(sid) {
    const k = _composeBucketKey(sid);
    let b = _SESS_COMPOSE.get(k);
    if (!b) {
      b = { attached: [], citedQuotes: [] };
      _SESS_COMPOSE.set(k, b);
    }
    return b;
  }
  function syncSessionComposeBucket(sid) {
    const b = _getComposeBucket(sid);
    attached = b.attached;
    citedQuotes = b.citedQuotes;
    store.notify("compose", b);
    bus.emit("compose:chips");
  }
  function migrateNewComposeToSession(newSid) {
    if (!newSid) return;
    const nb = _SESS_COMPOSE.get("__new__");
    if (nb && (nb.attached.length || nb.citedQuotes.length)) {
      const tb = _getComposeBucket(newSid);
      for (const a of nb.attached) {
        if (!tb.attached.includes(a)) tb.attached.push(a);
      }
      for (const q of nb.citedQuotes) {
        if (!tb.citedQuotes.includes(q)) tb.citedQuotes.push(q);
      }
      nb.attached.length = 0;
      nb.citedQuotes.length = 0;
    }
    syncSessionComposeBucket(newSid);
  }
  var _subs = /* @__PURE__ */ new Map();
  var store = {
    subscribe(key, fn) {
      if (!_subs.has(key)) _subs.set(key, /* @__PURE__ */ new Set());
      _subs.get(key).add(fn);
      return () => {
        const s = _subs.get(key);
        if (s) s.delete(fn);
      };
    },
    notify(key, val) {
      const s = _subs.get(key);
      if (!s) return;
      for (const fn of s) {
        try {
          fn(val);
        } catch (_) {
        }
      }
    },
    nextReqId() {
      return ++_reqSeq;
    },
    get reqId() {
      return _reqSeq;
    },
    bumpGeneration() {
      _generation += 1;
      this.notify("generation", _generation);
      return _generation;
    },
    get generation() {
      return _generation;
    },
    get session() {
      return session;
    },
    set session(v) {
      session = v;
      this.notify("session", v);
    },
    get attached() {
      return attached;
    },
    set attached(v) {
      attached = v;
      this.notify("attached", v);
    },
    get citedQuotes() {
      return citedQuotes;
    },
    set citedQuotes(v) {
      citedQuotes = v;
      this.notify("citedQuotes", v);
    },
    get SESSION_CWD() {
      return SESSION_CWD;
    },
    set SESSION_CWD(v) {
      SESSION_CWD = v;
      this.notify("SESSION_CWD", v);
    },
    get SESSION_WT() {
      return SESSION_WT;
    },
    set SESSION_WT(v) {
      SESSION_WT = v;
      this.notify("SESSION_WT", v);
    },
    get CHAT_MODE() {
      return CHAT_MODE;
    },
    set CHAT_MODE(v) {
      CHAT_MODE = v;
      this.notify("CHAT_MODE", v);
    },
    get NEXT_COUNCIL() {
      return NEXT_COUNCIL;
    },
    set NEXT_COUNCIL(v) {
      NEXT_COUNCIL = v;
      this.notify("NEXT_COUNCIL", v);
    },
    get HIST_PAGE() {
      return HIST_PAGE;
    },
    set HIST_PAGE(v) {
      HIST_PAGE = v;
      this.notify("HIST_PAGE", v);
    },
    get acpDead() {
      return acpDead;
    },
    set acpDead(v) {
      acpDead = v;
      this.notify("acpDead", v);
    },
    get RELAY() {
      return RELAY;
    },
    get CFG() {
      return CFG;
    },
    set CFG(v) {
      if (v && typeof v === "object") Object.assign(CFG, v);
      this.notify("CFG", CFG);
    },
    get CMDS() {
      return CMDS;
    },
    set CMDS(v) {
      CMDS = v;
      this.notify("CMDS", v);
    },
    get allSessions() {
      return allSessions;
    },
    set allSessions(v) {
      allSessions = v;
      this.notify("allSessions", v);
    },
    get filterQ() {
      return filterQ;
    },
    set filterQ(v) {
      filterQ = v;
      this.notify("filterQ", v);
    },
    get activeTagFilter() {
      return activeTagFilter;
    },
    set activeTagFilter(v) {
      activeTagFilter = String(v || "");
      this.notify("activeTagFilter", activeTagFilter);
    },
    get COLAB_STATUS() {
      return COLAB_STATUS;
    },
    set COLAB_STATUS(v) {
      COLAB_STATUS = v;
      this.notify("COLAB_STATUS", v);
    },
    get WORKDIR() {
      return WORKDIR;
    },
    set WORKDIR(v) {
      WORKDIR = String(v || "");
      this.notify("WORKDIR", WORKDIR);
    },
    get CONFIG() {
      return CONFIG;
    },
    set CONFIG(v) {
      CONFIG = v;
      this.notify("CONFIG", v);
    },
    get MODES() {
      return MODES;
    },
    set MODES(v) {
      MODES = v;
      this.notify("MODES", v);
    },
    get TIER() {
      return TIER;
    },
    set TIER(v) {
      TIER = v;
      this.notify("TIER", v);
    },
    get AUTH_METHODS() {
      return AUTH_METHODS;
    },
    set AUTH_METHODS(v) {
      AUTH_METHODS = v;
      this.notify("AUTH_METHODS", v);
    },
    get ACCT_INFO() {
      return ACCT_INFO;
    },
    set ACCT_INFO(v) {
      ACCT_INFO = v;
      this.notify("ACCT_INFO", v);
    },
    get MCP() {
      return MCP;
    },
    set MCP(v) {
      MCP = v;
      this.notify("MCP", v);
    },
    get PLUGINS() {
      return PLUGINS;
    },
    set PLUGINS(v) {
      PLUGINS = v;
      this.notify("PLUGINS", v);
    },
    get RT() {
      return RT;
    },
    set RT(v) {
      RT = v;
      this.notify("RT", v);
    },
    get SESS_USAGE() {
      return SESS_USAGE;
    },
    set SESS_USAGE(v) {
      SESS_USAGE = v;
      this.notify("SESS_USAGE", v);
    },
    get CTX() {
      return CTX;
    },
    set CTX(v) {
      CTX = v;
      this.notify("CTX", v);
    },
    get CACHE_HINT() {
      return CACHE_HINT;
    },
    set CACHE_HINT(v) {
      CACHE_HINT = v;
      this.notify("CACHE_HINT", v);
    },
    get OFFICIAL_MODELS() {
      return OFFICIAL_MODELS;
    },
    set OFFICIAL_MODELS(v) {
      OFFICIAL_MODELS = v;
      this.notify("OFFICIAL_MODELS", v);
    },
    get _serverBootId() {
      return _serverBootId;
    },
    set _serverBootId(v) {
      _serverBootId = v;
    },
    get _acpLoggedOut() {
      return _acpLoggedOut;
    },
    set _acpLoggedOut(v) {
      _acpLoggedOut = v;
    },
    get WB_SKILLS() {
      return WB_SKILLS;
    },
    set WB_SKILLS(v) {
      WB_SKILLS = v;
      this.notify("WB_SKILLS", v);
    },
    get WB_DIFF_DIR() {
      return WB_DIFF_DIR;
    },
    set WB_DIFF_DIR(v) {
      WB_DIFF_DIR = v;
    },
    get dispatchGateBusy() {
      return dispatchGateBusy;
    },
    set dispatchGateBusy(v) {
      dispatchGateBusy = v;
    },
    get LIVE_STREAMS() {
      return LIVE_STREAMS;
    },
    get _BG_WATCHERS() {
      return _BG_WATCHERS;
    },
    get _STOPPING_PROMISES() {
      return _STOPPING_PROMISES;
    },
    get customTags() {
      return Array.isArray(CFG.customTags) ? CFG.customTags : [];
    },
    get projectGroups() {
      return Array.isArray(CFG.projectGroups) ? CFG.projectGroups : [];
    },
    get sessionTags() {
      return CFG.sessionTags && typeof CFG.sessionTags === "object" ? CFG.sessionTags : {};
    },
    getSnapshot() {
      return {
        session,
        chatMode: CHAT_MODE,
        nextCouncil: NEXT_COUNCIL,
        acpDead,
        sessionsCount: allSessions.length,
        officialModelsCount: OFFICIAL_MODELS.length,
        relayProvidersCount: (RELAY.list || []).length,
        reqId: _reqSeq,
        generation: _generation
      };
    }
  };
  function registerStoreBinding(prop, getter, setter) {
    Object.defineProperty(store, prop, {
      configurable: true,
      enumerable: true,
      get: getter,
      set(v) {
        setter(v);
        store.notify(prop, v);
      }
    });
  }

  // frontend/src/modules/workbench.js
  async function openTree() {
    $("treePanel").classList.add("on");
    const body = $("treeBody");
    body.innerHTML = '<div style="color:var(--dim2);font-size:13px">加载中…</div>';
    try {
      const r = await fetch("/api/tree", { headers: hdrs() });
      const c = await r.json();
      $("treePath").textContent = (c.tree || {}).path || "";
      body.innerHTML = "";
      const renderNode = (n, depth) => {
        const d = document.createElement("div");
        d.className = "tnode" + (n.type === "dir" ? " dir" : "");
        d.style.paddingLeft = 6 + depth * 13 + "px";
        const icon = n.type === "dir" ? "📁" : "📄";
        const sz = n.type === "file" && n.size ? fmtSize(n.size) : "";
        d.innerHTML = "<span>" + icon + "</span><span>" + esc(n.name) + "</span>" + (sz ? '<span class="sz">' + sz + "</span>" : "");
        body.appendChild(d);
        if (n.type === "file") {
          d.onclick = () => previewFileInTree(n.path);
        }
        (n.children || []).forEach((ch) => renderNode(ch, depth + 1));
      };
      renderNode(c.tree, 0);
    } catch (e) {
      body.innerHTML = '<div style="color:var(--err);font-size:13px">加载失败</div>';
    }
  }
  async function previewFileInTree(fp) {
    const body = $("treeBody");
    body.innerHTML = '<div style="color:var(--dim2);font-size:13px">读取文件中…</div>';
    try {
      const r = await fetch("/api/file/preview?path=" + encodeURIComponent(fp), { headers: hdrs() });
      const c = await r.json();
      if (c.error) throw new Error(c.error);
      body.innerHTML = "";
      const bar = document.createElement("div");
      bar.style.cssText = "display:flex;gap:6px;flex-wrap:wrap;align-items:center";
      const back = document.createElement("button");
      back.className = "btn ghost sm";
      back.style.width = "auto";
      back.textContent = "← 返回目录";
      back.onclick = openTree;
      const refBtn = document.createElement("button");
      refBtn.className = "btn sm";
      refBtn.style.width = "auto";
      refBtn.textContent = "@ 引用到输入框";
      refBtn.onclick = () => {
        inp.value = (inp.value ? inp.value + " " : "") + "@" + fp + " ";
        $("treePanel").classList.remove("on");
        autoGrow();
        saveDraft(inp.value);
        inp.focus();
      };
      const cpBtn = document.createElement("button");
      cpBtn.className = "btn ghost sm";
      cpBtn.style.width = "auto";
      cpBtn.textContent = "复制路径";
      cpBtn.onclick = () => navigator.clipboard.writeText(fp).then(() => toast("已复制路径"));
      bar.append(back, refBtn, cpBtn);
      const info = document.createElement("div");
      info.style.cssText = "font-size:11.5px;color:var(--dim2);word-break:break-all";
      info.textContent = fp + (c.truncated ? "（仅显示前 100KB）" : "");
      const pre = document.createElement("pre");
      pre.style.cssText = "background:var(--bg);border:1px solid var(--line);border-radius:9px;padding:10px;font-size:12px;line-height:1.5;overflow:auto;margin:0;white-space:pre-wrap;font-family:ui-monospace,Menlo,monospace;max-height:62vh";
      pre.textContent = c.content || "";
      body.append(bar, info, pre);
    } catch (e) {
      body.innerHTML = '<div style="display:flex;flex-direction:column;gap:8px"><button class="btn ghost sm" style="width:auto;align-self:flex-start" id="trBack">← 返回目录</button><div style="color:var(--err);font-size:13px">无法预览：' + esc(e.message) + "</div></div>";
      $("trBack").onclick = openTree;
    }
  }
  async function openFileInWorkbench(fp) {
    const path = String(fp || "").trim();
    if (!path) return;
    const panel = $("treePanel");
    if (panel) panel.classList.add("on");
    const tp = $("treePath");
    if (tp) tp.textContent = path;
    await previewFileInTree(path);
  }
  async function openGitDiffInWorkbench(fp) {
    if (fp) store._wbDiffFocusPath = String(fp).trim();
    await openWorkbench("diff");
  }
  var WB_DATA = null;
  var WB_TAB = "subagents";
  async function openWorkbench(tab) {
    if (tab) WB_TAB = tab;
    $("wbPanel").classList.add("on");
    $("wbTabs").querySelectorAll(".wbtab").forEach((el) => el.classList.toggle("on", el.dataset.wbt === WB_TAB));
    await loadWorkbench();
  }
  async function loadWorkbench() {
    const body = $("wbBody");
    body.innerHTML = '<div style="color:var(--dim2);font-size:13px">加载工作台数据…</div>';
    if (WB_TAB === "diff") {
      await renderWbDiff();
      return;
    }
    try {
      const r = await fetch("/api/workbench?session=" + encodeURIComponent(store.session || ""), { headers: hdrs() });
      WB_DATA = await r.json();
      store.WB_SKILLS = WB_DATA.skills || [];
      renderWbTab();
    } catch (e) {
      body.innerHTML = '<div style="color:var(--err);font-size:13px">加载失败：' + esc(e.message) + "</div>";
    }
  }
  function renderWbTab() {
    const body = $("wbBody");
    const d = WB_DATA || {};
    body.innerHTML = "";
    if (WB_TAB === "subagents") {
      const h1 = document.createElement("div");
      h1.innerHTML = '<span class="lbl2">一键派发子智能体 / 多智体协同</span>';
      const grid = document.createElement("div");
      grid.className = "wbgrid";
      (d.builtins || []).forEach((b) => {
        const c = document.createElement("div");
        c.className = "wbcard";
        c.innerHTML = '<div class="h">' + esc(b.icon) + " " + esc(b.name) + '</div><div class="s">' + esc(b.desc) + "</div>";
        c.onclick = () => {
          inp.value = b.prompt;
          $("wbPanel").classList.remove("on");
          autoGrow();
          saveDraft(inp.value);
          inp.focus();
        };
        grid.appendChild(c);
      });
      body.append(h1, grid);
      const h2 = document.createElement("div");
      h2.innerHTML = '<span class="lbl2">当前会话已派发的子智能体（' + (d.subagents || []).length + "）</span>";
      body.appendChild(h2);
      if (!(d.subagents || []).length) {
        const empty = document.createElement("div");
        empty.style.cssText = "font-size:12.5px;color:var(--dim2);padding:8px 2px";
        empty.textContent = "本会话还没有派发过子智能体。点上方卡片或直接说「派发调研子智能体 / 开启 swarm 协作」即可使用。";
        body.appendChild(empty);
      } else {
        d.subagents.forEach((s) => {
          const c = document.createElement("div");
          c.className = "wbcard";
          const badges = [];
          if (s.isSelfModel) badges.push('<span class="sub-badge self">同款自己</span>');
          if (s.kind === "council") badges.push('<span class="sub-badge council">议会</span>');
          if (s.status === "running") badges.push('<span class="sub-badge run">● 运行中</span>');
          else if (s.status === "error") badges.push('<span class="sub-badge err">✕ 失败</span>');
          const statBits = [];
          if (s.elapsedSec > 0) statBits.push("用时 " + _fmtThinkSec(s.elapsedSec));
          if (s.thinkSec > 0) statBits.push("思考 " + _fmtThinkSec(s.thinkSec));
          if (s.thinkChars > 0) statBits.push("思考 " + _fmtCharCount(s.thinkChars));
          if (s.textChars > 0) statBits.push("输出 " + _fmtCharCount(s.textChars));
          c.innerHTML = '<div class="h">' + (s.kind === "swarm" ? "🐝" : s.kind === "council" ? "⚖️" : "🤖") + " " + esc(s.role) + " " + badges.join("") + ' <span style="font-size:11px;color:var(--acc);font-weight:400">' + esc(s.type || "") + " · " + esc(s.model || "") + "</span></div>" + (statBits.length ? '<div class="s" style="color:var(--dim)">' + esc(statBits.join(" · ")) + "</div>" : "") + (s.plan ? '<div class="s" style="color:var(--acc)">📋 ' + esc(s.plan) + "</div>" : "") + '<div class="s">' + esc(s.prompt || "（无摘要）") + "</div>";
          const targetId = s.conversationId || s.id;
          if (targetId) {
            c.onclick = () => openSubagentLog(targetId, s.role, s);
          }
          body.appendChild(c);
        });
      }
      return;
    }
    if (WB_TAB === "skills") {
      const inpS = document.createElement("input");
      inpS.className = "inp2";
      inpS.placeholder = "搜索技能（共 " + (d.skills || []).length + " 个，点一下即可填入调用）…";
      const list = document.createElement("div");
      list.style.cssText = "display:flex;flex-direction:column;gap:7px";
      const draw = (kw) => {
        list.innerHTML = "";
        const q = (kw || "").toLowerCase();
        (d.skills || []).filter((s) => !q || (s.name + " " + s.source + " " + s.description).toLowerCase().includes(q)).forEach((s) => {
          const c = document.createElement("div");
          c.className = "wbcard";
          c.innerHTML = '<div class="h">🧩 ' + esc(s.name) + ' <span style="font-size:11px;color:var(--dim2);font-weight:400">[' + esc(s.source) + ']</span></div><div class="s">' + esc(s.description || "按需激活技能") + "</div>";
          c.onclick = () => {
            inp.value = "请启用 " + s.name + " 技能帮我：";
            $("wbPanel").classList.remove("on");
            autoGrow();
            saveDraft(inp.value);
            inp.focus();
          };
          list.appendChild(c);
        });
      };
      inpS.oninput = () => draw(inpS.value);
      body.append(inpS, list);
      draw("");
      return;
    }
    if (WB_TAB === "artifacts") {
      const arts = d.artifacts || [];
      if (!arts.length) {
        body.innerHTML = '<div style="font-size:12.5px;color:var(--dim2)">当前会话暂无产物文件（报告、计划书或生成的图片会自动显示在这里）。</div>';
        return;
      }
      arts.forEach((a) => {
        const c = document.createElement("div");
        c.className = "wbcard";
        c.innerHTML = '<div class="h">' + (a.isImage ? "🖼" : a.isMd ? "📝" : "📄") + " " + esc(a.rel) + ' <span style="font-size:11px;color:var(--dim2);font-weight:400">' + fmtSize(a.size) + "</span></div>";
        c.onclick = () => previewArtifact(a);
        body.appendChild(c);
      });
      return;
    }
    if (WB_TAB === "memory") {
      const mem = d.memory || { entities: [], relations: [] };
      const top = document.createElement("div");
      top.style.cssText = "display:flex;align-items:center;gap:8px;justify-content:space-between";
      top.innerHTML = '<span class="lbl2" style="margin:0">跨会话长期记忆（' + (mem.entities || []).length + " 条实体）</span>";
      const addB = document.createElement("button");
      addB.className = "btn sm";
      addB.style.width = "auto";
      addB.textContent = "＋ 记住新偏好";
      addB.onclick = () => {
        inp.value = "请把这条长期偏好记进我的 memory：";
        $("wbPanel").classList.remove("on");
        autoGrow();
        saveDraft(inp.value);
        inp.focus();
      };
      top.appendChild(addB);
      body.appendChild(top);
      if (!(mem.entities || []).length) {
        const empty = document.createElement("div");
        empty.style.cssText = "font-size:12.5px;color:var(--dim2)";
        empty.textContent = "记忆库里暂时还没有记录。平时直接跟我说「记住 xxx」我就会存进来。";
        body.appendChild(empty);
        return;
      }
      mem.entities.forEach((en) => {
        const c = document.createElement("div");
        c.className = "wbcard";
        c.style.cursor = "default";
        const obs = (en.observations || []).map((o) => "• " + esc(o)).join("<br>");
        c.innerHTML = '<div class="h">🧠 ' + esc(en.name) + ' <span style="font-size:11px;color:var(--acc);font-weight:400">[' + esc(en.entityType) + ']</span></div><div class="s" style="line-height:1.6">' + obs + "</div>";
        body.appendChild(c);
      });
    }
  }
  var SUB_LIST = [];
  var _subPillTimer = null;
  var _subModalPoll = null;
  var _subCurId = "";
  var _subCurRole = "";
  function _renderSubPill() {
    const wrap = $("subPillWrap"), pop = $("subPop"), dot2 = $("subPillDot"), txt = $("subPillTxt");
    if (!wrap || !pop) return;
    if (!SUB_LIST.length) {
      wrap.style.display = "none";
      pop.classList.remove("on");
      return;
    }
    wrap.style.display = "block";
    const runningN = SUB_LIST.filter((s) => s.status === "running").length;
    dot2.className = "sub-dot" + (runningN ? " run" : "");
    txt.textContent = runningN ? SUB_LIST.length + "个子智体(" + runningN + "运行中)" : SUB_LIST.length + "个子智体";
    pop.innerHTML = "";
    SUB_LIST.forEach((s) => {
      const it = document.createElement("div");
      it.className = "sub-item";
      const bds = [];
      if (s.isSelfModel) bds.push('<span class="sub-badge self">同款自己</span>');
      if (s.kind === "council") bds.push('<span class="sub-badge council">议会</span>');
      if (s.status === "running") bds.push('<span class="sub-badge run">● 运行中</span>');
      else if (s.status === "error") bds.push('<span class="sub-badge err">✕ 失败</span>');
      const meta = [s.model || s.type || ""];
      if (s.elapsedSec > 0) meta.push(_fmtThinkSec(s.elapsedSec));
      if (s.thinkSec > 0) meta.push("思考 " + _fmtThinkSec(s.thinkSec));
      if (s.thinkChars > 0) meta.push("思考 " + _fmtCharCount(s.thinkChars));
      if (s.textChars > 0) meta.push("输出 " + _fmtCharCount(s.textChars));
      it.innerHTML = '<div class="sh"><span>' + esc(s.role || "子智能体") + "</span>" + bds.join("") + '</div><div class="sm">' + esc(meta.filter(Boolean).join(" · ")) + "</div>" + (s.plan ? '<div class="sm" style="color:var(--acc)">📋 ' + esc(s.plan.slice(0, 90)) + "</div>" : "");
      const targetId = s.conversationId || s.id;
      it.onclick = () => {
        pop.classList.remove("on");
        if (targetId) openSubagentLog(targetId, s.role, s);
      };
      pop.appendChild(it);
    });
  }
  async function refreshSubagentPill(sid) {
    const targetSid = sid || store.session;
    if (!targetSid) {
      SUB_LIST = [];
      _renderSubPill();
      return;
    }
    try {
      const r = await fetch("/api/subagents?session=" + encodeURIComponent(targetSid), { headers: hdrs() });
      if (!r.ok || targetSid !== store.session) return;
      const d = await r.json();
      if (targetSid !== store.session) return;
      SUB_LIST = Array.isArray(d.subagents) ? d.subagents : [];
      _renderSubPill();
      if (SUB_LIST.some((s) => s.status === "running")) {
        scheduleSubagentPillRefresh(targetSid, 2e3);
      }
    } catch (_) {
    }
  }
  function scheduleSubagentPillRefresh(sid, delayMs) {
    if (_subPillTimer) clearTimeout(_subPillTimer);
    _subPillTimer = setTimeout(() => refreshSubagentPill(sid), delayMs || 700);
  }
  function _stopSubModalPoll() {
    if (_subModalPoll) {
      clearInterval(_subModalPoll);
      _subModalPoll = null;
    }
  }
  async function _loadSubagentModal(cid, role, metaHint) {
    const body = $("subPanelBody"), titleEl = $("subPanelTitle"), badgesEl = $("subPanelBadges");
    const firstLoad = !body.children.length || _subCurId !== cid;
    if (firstLoad) {
      body.innerHTML = '<div style="color:var(--dim2);font-size:13px">正在加载子智能体完整思考与执行过程…</div>';
    }
    try {
      const r = await fetch("/api/subagent/log?id=" + encodeURIComponent(cid), { headers: hdrs() });
      const c = await r.json();
      if (!r.ok) throw new Error(c.error || "HTTP " + r.status);
      const run = c.run || metaHint || {};
      const live = c.live || null;
      const active = Boolean(c.active);
      titleEl.textContent = (run.kind === "council" ? "⚖️ " : "🤖 ") + (role || run.role || "子智能体思考详情");
      const bds = [];
      if (run.model) bds.push('<span class="sub-badge">' + esc(run.model) + "</span>");
      if (run.isSelfModel) bds.push('<span class="sub-badge self">同款自己</span>');
      if (run.kind === "council") bds.push('<span class="sub-badge council">议会制度</span>');
      if (active) bds.push('<span class="sub-badge run">● 思考/运行中</span>');
      else if (run.status === "error") bds.push('<span class="sub-badge err">✕ 异常结束</span>');
      else bds.push('<span class="sub-badge">✓ 已完成</span>');
      badgesEl.innerHTML = bds.join("");
      const scrollKeep = body.scrollTop;
      const nearBot = body.scrollHeight - body.scrollTop - body.clientHeight < 80;
      body.innerHTML = "";
      const stats = [];
      const elSec = live && live.elapsed || run.elapsedSec || 0;
      const thSec = live && live.thinkSec || run.thinkSec || 0;
      if (elSec > 0) stats.push("总用时 " + _fmtThinkSec(elSec));
      if (thSec > 0) stats.push("思考 " + _fmtThinkSec(thSec));
      const u = run.usage || {};
      if (u.in || u.out) stats.push("Token: in " + fmtN(u.in || 0) + " · out " + fmtN(u.out || 0) + (u.think ? " · think " + fmtN(u.think) : ""));
      if (stats.length) {
        const stEl = document.createElement("div");
        stEl.style.cssText = "font-size:12px;color:var(--dim);background:var(--bg3);border:1px solid var(--line);border-radius:8px;padding:6px 10px";
        stEl.textContent = stats.join("  |  ");
        body.appendChild(stEl);
      }
      if (run.plan) {
        const pl = document.createElement("div");
        pl.className = "sub-plan-box";
        pl.innerHTML = '<div style="font-weight:600;color:var(--acc);margin-bottom:3px">📋 主控整体拆解计划（分片边界）</div><div style="white-space:pre-wrap">' + esc(run.plan) + "</div>";
        body.appendChild(pl);
      }
      const msgs = Array.isArray(c.messages) ? c.messages.slice() : [];
      if (live && (live.thinkTail || live.text || live.tools && live.tools.length)) {
        msgs.push({
          role: "assistant",
          roundLabel: "实时流进度",
          think: live.thinkTail || "",
          text: live.text || "",
          tools: live.tools || [],
          thinkSec: live.thinkSec || 0
        });
      }
      if (!msgs.length) {
        const em = document.createElement("div");
        em.style.cssText = "color:var(--dim2);font-size:13px";
        em.textContent = active ? "子智能体已启动，正在等待首段思考返回…" : "暂无可显示的消息记录。";
        body.appendChild(em);
      }
      msgs.forEach((m) => {
        const box = document.createElement("div");
        box.className = "wbcard";
        box.style.cursor = "default";
        const hdr = m.role === "user" ? "📥 派发子任务" : "📤 " + (m.roundLabel ? m.roundLabel : "子智能体思考与回报");
        const head = document.createElement("div");
        head.className = "h";
        head.textContent = hdr;
        box.appendChild(head);
        if (m.think) {
          const thLbl = document.createElement("div");
          thLbl.style.cssText = "font-size:11.5px;color:var(--acc);font-weight:600;margin-top:4px;cursor:pointer;display:flex;align-items:center;gap:6px";
          const tParts = [];
          if (m.thinkSec > 0) tParts.push("用时 " + _fmtThinkSec(m.thinkSec));
          tParts.push(_fmtCharCount(m.think.length));
          thLbl.textContent = "💭 思考过程（" + tParts.join(" · ") + "，点击折叠/展开）";
          const thBox = document.createElement("div");
          thBox.className = "sub-think-box";
          thBox.textContent = m.think;
          thLbl.onclick = () => thBox.classList.toggle("collapsed");
          box.append(thLbl, thBox);
          if (active) thBox.scrollTop = thBox.scrollHeight;
        }
        if (Array.isArray(m.tools) && m.tools.length) {
          const tWrap = document.createElement("div");
          tWrap.className = "tools";
          tWrap.style.marginTop = "6px";
          m.tools.forEach((tl) => {
            const te = document.createElement("div");
            const st = (tl.status || "").toLowerCase();
            te.className = "tool " + (st.includes("fail") || st.includes("error") ? "err" : st.includes("complete") || st.includes("success") ? "done" : "run");
            te.innerHTML = '<span class="ic">' + (te.classList.contains("err") ? "✕" : te.classList.contains("done") ? "✓" : "◐") + '</span><span class="nm">' + esc(tl.title || "tool") + "</span>";
            tWrap.appendChild(te);
            if (tl.result) {
              const tr = document.createElement("div");
              tr.className = "toolres";
              tr.textContent = tl.result;
              te.onclick = () => tr.classList.toggle("on");
              tWrap.appendChild(tr);
            }
          });
          box.appendChild(tWrap);
        }
        if (m.text) {
          const txtEl = document.createElement("div");
          txtEl.className = "bub";
          txtEl.style.cssText = "padding:6px 0 0;background:none;border:none";
          txtEl.innerHTML = md(m.text);
          box.appendChild(txtEl);
        }
        if (m.error) {
          const erEl = document.createElement("div");
          erEl.style.cssText = "color:var(--err);font-size:12px;margin-top:4px";
          erEl.textContent = "错误：" + m.error;
          box.appendChild(erEl);
        }
        body.appendChild(box);
      });
      if (!firstLoad) {
        body.scrollTop = nearBot ? body.scrollHeight : scrollKeep;
      }
      if (!active) _stopSubModalPoll();
    } catch (e) {
      body.innerHTML = '<div style="color:var(--err);font-size:13px">加载子智能体详情失败：' + esc(e.message) + "</div>";
      _stopSubModalPoll();
    }
  }
  async function openSubagentLog(cid, role, metaHint) {
    _subCurId = cid;
    _subCurRole = role || "子智能体";
    $("subPanel").classList.add("on");
    _stopSubModalPoll();
    await _loadSubagentModal(cid, role, metaHint);
    _subModalPoll = setInterval(() => {
      if ($("subPanel").classList.contains("on") && _subCurId === cid) {
        _loadSubagentModal(cid, role, metaHint);
      } else {
        _stopSubModalPoll();
      }
    }, 1800);
  }
  async function previewArtifact(a) {
    const body = $("wbBody");
    body.innerHTML = "";
    const back = document.createElement("button");
    back.className = "btn ghost sm";
    back.style.cssText = "width:auto;align-self:flex-start";
    back.textContent = "← 返回产物列表";
    back.onclick = renderWbTab;
    body.appendChild(back);
    const u = (window.__AGY_BASE__ || "") + "/api/artifact?session=" + encodeURIComponent(store.session || "") + "&path=" + encodeURIComponent(a.rel) + "&t=" + encodeURIComponent(getToken());
    if (a.isImage) {
      const im = document.createElement("img");
      im.src = u;
      im.style.cssText = "max-width:100%;border-radius:10px;border:1px solid var(--line)";
      body.appendChild(im);
      return;
    }
    try {
      const r = await fetch(u, { headers: hdrs() });
      const c = await r.json();
      const box = document.createElement("div");
      if (c.isMd) {
        box.className = "bub";
        box.style.cssText = "background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:12px";
        box.innerHTML = md(c.content || "");
      } else {
        box.className = "diffview";
        box.textContent = c.content || "";
      }
      body.appendChild(box);
    } catch (e) {
      toast("读取产物失败");
    }
  }
  function openWorktreeModal(defaultDir) {
    const dirInp = $("wtDirInp"), brInp = $("wtBranchInp"), baseInp = $("wtBaseInp"), errBox = $("wtErrBox");
    if (errBox) {
      errBox.style.display = "none";
      errBox.textContent = "";
    }
    if (dirInp) {
      dirInp.value = defaultDir || store.WB_DIFF_DIR || store.SESSION_WT && store.SESSION_WT.repoRoot || "/root/Documents/deepseek-harness/default-workspace/antigravity-web";
    }
    if (brInp) brInp.value = "";
    if (baseInp) baseInp.value = "";
    $("wtPanel").classList.add("on");
    if (brInp) brInp.focus();
  }
  async function renderWbDiff() {
    const body = $("wbBody");
    body.innerHTML = "";
    const row = document.createElement("div");
    row.style.cssText = "display:flex;gap:6px;flex-wrap:wrap";
    const dInp = document.createElement("input");
    dInp.className = "inp2";
    dInp.style.flex = "1";
    dInp.style.minWidth = "180px";
    dInp.placeholder = "输入 Git 仓库目录（默认当前会话 Worktree 或 Web 目录）";
    dInp.value = store.WB_DIFF_DIR || store.SESSION_WT && store.SESSION_WT.path || "";
    const go = document.createElement("button");
    go.className = "btn sm";
    go.style.width = "auto";
    go.textContent = "↻ 刷新状态";
    go.onclick = () => {
      store.WB_DIFF_DIR = dInp.value.trim();
      renderWbDiff();
    };
    const wtBtn = document.createElement("button");
    wtBtn.className = "btn ghost sm";
    wtBtn.style.width = "auto";
    wtBtn.style.color = "var(--ok)";
    wtBtn.style.borderColor = "rgba(61,220,151,.45)";
    wtBtn.textContent = "🌿 新建 Worktree";
    wtBtn.onclick = () => openWorktreeModal(dInp.value.trim());
    row.append(dInp, go, wtBtn);
    body.appendChild(row);
    try {
      const qDir = store.WB_DIFF_DIR || "";
      const r = await fetch("/api/git/status?dir=" + encodeURIComponent(qDir) + "&session=" + encodeURIComponent(store.session || ""), { headers: hdrs() });
      const c = await r.json();
      if (!c.ok) {
        const er = document.createElement("div");
        er.style.cssText = "font-size:12.5px;color:var(--dim2);padding:6px 2px";
        er.textContent = c.error || "当前目录无 Git 仓库（可在上方输入具体项目目录）";
        body.appendChild(er);
        return;
      }
      const repoDir = c.root;
      if (!dInp.value) dInp.value = repoDir;
      const box = document.createElement("div");
      box.className = "git-box";
      const headRow = document.createElement("div");
      headRow.className = "git-row";
      headRow.innerHTML = '<b style="font-family:ui-monospace,monospace">' + esc(c.branch || "HEAD") + "</b>" + (c.isWorktree ? '<span class="wt-tag" style="margin:0">🌿 独立 Worktree</span>' : '<span style="font-size:11px;color:var(--dim2)">主工作区</span>') + (c.headSha ? '<span style="font-size:11px;color:var(--dim2);font-family:ui-monospace,monospace">@' + esc(c.headSha) + "</span>" : "") + (c.ahead || c.behind ? '<span style="font-size:11px;color:var(--acc);font-family:ui-monospace,monospace">↑' + c.ahead + " ↓" + c.behind + "</span>" : "") + '<span style="flex:1"></span><span style="font-size:11px;color:var(--dim2);word-break:break-all">' + esc(repoDir) + "</span>";
      if (c.gh && c.gh.existingPr && c.gh.existingPr.url) {
        const prA = document.createElement("a");
        prA.href = c.gh.existingPr.url;
        prA.target = "_blank";
        prA.rel = "noopener";
        prA.className = "wt-pill";
        prA.textContent = "PR #" + (c.gh.existingPr.number || "") + " ↗";
        headRow.appendChild(prA);
      }
      if (c.isWorktree) {
        const rmWt = document.createElement("button");
        rmWt.className = "btn ghost sm";
        rmWt.style.cssText = "width:auto;padding:2px 8px;color:var(--err);border-color:rgba(255,95,109,.45)";
        rmWt.textContent = "🗑 清理 Worktree";
        rmWt.onclick = async () => {
          const dirty = (c.dirtyCount || 0) > 0;
          const ok = confirm(dirty ? "当前 Worktree 还有 " + c.dirtyCount + " 处未提交改动，确认强制清理并删除该副本？（不会影响主仓库）" : "确认清理当前独立 Worktree 副本？");
          if (!ok) return;
          rmWt.disabled = true;
          rmWt.textContent = "清理中…";
          try {
            const rr = await fetch("/api/git/worktree/remove", {
              method: "POST",
              headers: hdrs(),
              body: JSON.stringify({ path: repoDir, force: dirty, session: store.session })
            });
            const rc = await rr.json();
            if (!rr.ok || rc.error) throw new Error(rc.error || "清理失败");
            store.WB_DIFF_DIR = rc.mainRoot || "";
            if (store.SESSION_WT && store.SESSION_WT.path === repoDir) updateWorktreeBadge(null, rc.mainRoot || "");
            toast("✅ 已清理 Worktree：" + (rc.branch || ""));
            refreshSessions();
            renderWbDiff();
          } catch (e) {
            rmWt.disabled = false;
            rmWt.textContent = "🗑 清理 Worktree";
            toast("清理失败：" + (e.message || e));
          }
        };
        headRow.appendChild(rmWt);
      }
      box.appendChild(headRow);
      const files = Array.isArray(c.files) ? c.files : [];
      const checks = [];
      if (files.length) {
        const flHead = document.createElement("div");
        flHead.className = "git-row";
        flHead.innerHTML = '<span style="color:var(--dim)">待提交改动（' + files.length + ' 个文件）</span><span style="flex:1"></span>';
        const selAll = document.createElement("button");
        selAll.className = "btn ghost sm";
        selAll.style.cssText = "width:auto;padding:1px 7px;font-size:11px";
        selAll.textContent = "全选安全文件";
        selAll.onclick = () => checks.forEach((x) => {
          x.cb.checked = !x.f.sensitive;
        });
        const selNone = document.createElement("button");
        selNone.className = "btn ghost sm";
        selNone.style.cssText = "width:auto;padding:1px 7px;font-size:11px";
        selNone.textContent = "全不选";
        selNone.onclick = () => checks.forEach((x) => {
          x.cb.checked = false;
        });
        flHead.append(selAll, selNone);
        box.appendChild(flHead);
        const flBox = document.createElement("div");
        flBox.className = "git-file-list";
        files.forEach((f) => {
          const fr = document.createElement("label");
          fr.className = "git-file-row";
          fr.style.cursor = "pointer";
          const cb = document.createElement("input");
          cb.type = "checkbox";
          cb.checked = !f.sensitive;
          const cd = document.createElement("span");
          cd.className = "git-code" + (f.untracked ? " untracked" : String(f.code || "").includes("D") ? " del" : "");
          cd.textContent = f.code || "M";
          const pt = document.createElement("span");
          pt.style.cssText = "flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap";
          pt.textContent = f.path;
          fr.append(cb, cd, pt);
          if (f.sensitive) {
            const tg = document.createElement("span");
            tg.className = "git-sens-tag";
            tg.textContent = "⚠️ 敏感(默认跳过)";
            fr.appendChild(tg);
          }
          flBox.appendChild(fr);
          checks.push({ cb, f });
        });
        box.appendChild(flBox);
      }
      const actRow = document.createElement("div");
      actRow.className = "git-row";
      const msgInp = document.createElement("input");
      msgInp.className = "inp2";
      msgInp.style.flex = "1";
      msgInp.style.minWidth = "180px";
      msgInp.placeholder = "输入提交说明（Commit message）…";
      const cmBtn = document.createElement("button");
      cmBtn.className = "btn sm";
      cmBtn.style.width = "auto";
      cmBtn.textContent = "✅ 一键 Commit";
      cmBtn.disabled = !files.length;
      const pushBtn = document.createElement("button");
      pushBtn.className = "btn ghost sm";
      pushBtn.style.width = "auto";
      pushBtn.textContent = "⬆️ Push";
      pushBtn.disabled = !c.hasRemote;
      if (!c.hasRemote) pushBtn.title = "该仓库未配置 origin 远程仓库";
      const prBtn = document.createElement("button");
      prBtn.className = "btn ghost sm";
      prBtn.style.width = "auto";
      prBtn.textContent = c.gh && c.gh.existingPr && c.gh.existingPr.url ? "🔀 打开 PR" : "🔀 开 PR";
      prBtn.disabled = !c.hasRemote;
      actRow.append(msgInp, cmBtn, pushBtn, prBtn);
      box.appendChild(actRow);
      const prForm = document.createElement("div");
      prForm.style.cssText = "display:none;flex-direction:column;gap:6px;padding:8px;border:1px solid var(--line);border-radius:8px;background:var(--bg)";
      const prTitleInp = document.createElement("input");
      prTitleInp.className = "inp2";
      prTitleInp.placeholder = "PR 标题（留空取最近一次提交说明）";
      const prBaseInp = document.createElement("input");
      prBaseInp.className = "inp2";
      prBaseInp.value = c.baseBranch || "main";
      prBaseInp.placeholder = "目标合并分支（如 main）";
      const prBodyInp = document.createElement("textarea");
      prBodyInp.className = "inp2";
      prBodyInp.rows = 2;
      prBodyInp.placeholder = "PR 描述（可选）";
      const prFoot = document.createElement("div");
      prFoot.className = "git-row";
      const prDraftLbl = document.createElement("label");
      prDraftLbl.style.cssText = "display:inline-flex;align-items:center;gap:4px;font-size:12px;color:var(--dim)";
      const prDraftCb = document.createElement("input");
      prDraftCb.type = "checkbox";
      prDraftLbl.append(prDraftCb, document.createTextNode("Draft 草稿 PR"));
      const prGo = document.createElement("button");
      prGo.className = "btn primary sm";
      prGo.style.width = "auto";
      prGo.textContent = "确认创建 PR";
      prFoot.append(prDraftLbl, Object.assign(document.createElement("span"), { style: "flex:1" }), prGo);
      prForm.append(prTitleInp, prBaseInp, prBodyInp, prFoot);
      box.appendChild(prForm);
      const gitOut = document.createElement("div");
      gitOut.style.cssText = "display:none;font-size:12px;padding:6px 8px;border-radius:7px;background:var(--bg);border:1px solid var(--line);word-break:break-all";
      box.appendChild(gitOut);
      const showGitOut = (txt, isErr) => {
        gitOut.style.display = "block";
        gitOut.style.color = isErr ? "var(--err)" : "var(--ok)";
        gitOut.textContent = txt;
      };
      cmBtn.onclick = async () => {
        const msg = msgInp.value.trim();
        if (!msg) {
          toast("请先输入提交说明");
          msgInp.focus();
          return;
        }
        const selFiles = checks.filter((x) => x.cb.checked).map((x) => x.f.path);
        if (!selFiles.length) {
          toast("请至少勾选 1 个文件");
          return;
        }
        cmBtn.disabled = true;
        cmBtn.textContent = "提交中…";
        try {
          const rr = await fetch("/api/git/commit", {
            method: "POST",
            headers: hdrs(),
            body: JSON.stringify({ dir: repoDir, session: store.session, message: msg, files: selFiles })
          });
          const rc = await rr.json();
          if (!rr.ok || rc.error) throw new Error(rc.error || "提交失败");
          toast("✅ 提交成功 " + (rc.sha || ""));
          renderWbDiff();
        } catch (e) {
          cmBtn.disabled = false;
          cmBtn.textContent = "✅ 一键 Commit";
          showGitOut("Commit 失败：" + (e.message || e), true);
        }
      };
      pushBtn.onclick = async () => {
        pushBtn.disabled = true;
        pushBtn.textContent = "推送中…";
        try {
          const rr = await fetch("/api/git/push", {
            method: "POST",
            headers: hdrs(),
            body: JSON.stringify({ dir: repoDir, session: store.session })
          });
          const rc = await rr.json();
          if (!rr.ok || rc.error) throw new Error(rc.error || "推送失败");
          showGitOut("✅ 已推送到 " + (rc.remote || "origin") + "/" + (rc.branch || ""), false);
          toast("✅ Push 成功");
          setTimeout(() => renderWbDiff(), 500);
        } catch (e) {
          showGitOut("Push 失败：" + (e.message || e), true);
        } finally {
          pushBtn.disabled = false;
          pushBtn.textContent = "⬆️ Push";
        }
      };
      prBtn.onclick = () => {
        if (c.gh && c.gh.existingPr && c.gh.existingPr.url) {
          window.open(c.gh.existingPr.url, "_blank", "noopener");
          return;
        }
        prForm.style.display = prForm.style.display === "none" ? "flex" : "none";
      };
      prGo.onclick = async () => {
        prGo.disabled = true;
        prGo.textContent = "创建 PR 中…";
        try {
          const rr = await fetch("/api/git/pr", {
            method: "POST",
            headers: hdrs(),
            body: JSON.stringify({
              dir: repoDir,
              session: store.session,
              title: prTitleInp.value.trim(),
              base: prBaseInp.value.trim(),
              body: prBodyInp.value.trim(),
              draft: prDraftCb.checked
            })
          });
          const rc = await rr.json();
          if (!rr.ok || rc.error) throw new Error(rc.error || "创建 PR 失败");
          showGitOut((rc.existed ? "✅ 已有 PR：" : "✅ 已创建 PR：") + (rc.url || ""), false);
          toast("✅ PR 已就绪");
          setTimeout(() => renderWbDiff(), 600);
        } catch (e) {
          showGitOut("开 PR 失败：" + (e.message || e), true);
        } finally {
          prGo.disabled = false;
          prGo.textContent = "确认创建 PR";
        }
      };
      body.appendChild(box);
      const wts = Array.isArray(c.worktrees) ? c.worktrees : [];
      if (wts.length > 1) {
        const wtSec = document.createElement("div");
        wtSec.style.cssText = "display:flex;flex-direction:column;gap:5px";
        wtSec.innerHTML = '<span class="lbl2" style="margin:0">活跃 Worktree 副本（' + wts.length + "）</span>";
        wts.forEach((w) => {
          const wr = document.createElement("div");
          wr.className = "wt-row";
          wr.innerHTML = '<span style="font-family:ui-monospace,monospace;font-weight:600;color:' + (w.isMain ? "var(--dim)" : "var(--ok)") + '">' + (w.isMain ? "📁 " : "🌿 ") + esc(w.branch || "(detached)") + "</span>" + (w.isCurrent ? '<span class="sub-badge self">当前</span>' : "") + '<span style="flex:1;color:var(--dim2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' + esc(w.path) + "</span>";
          if (!w.isCurrent) {
            const vw = document.createElement("button");
            vw.className = "btn ghost sm";
            vw.style.cssText = "width:auto;padding:1px 7px;font-size:11px";
            vw.textContent = "查看";
            vw.onclick = () => {
              store.WB_DIFF_DIR = w.path;
              renderWbDiff();
            };
            wr.appendChild(vw);
          }
          wtSec.appendChild(wr);
        });
        body.appendChild(wtSec);
      }
      const dv = document.createElement("div");
      dv.className = "diffview";
      if (!c.diff || !c.diff.trim()) {
        dv.textContent = files.length ? "（当前仅有未跟踪的新文件，已在上方待提交列表展示）" : "工作区干净，暂无未提交改动。";
      } else {
        dv.innerHTML = c.diff.split("\n").map((ln) => {
          const e = esc(ln);
          if (ln.startsWith("+") && !ln.startsWith("+++")) return '<span class="add">' + e + "</span>";
          if (ln.startsWith("-") && !ln.startsWith("---")) return '<span class="del">' + e + "</span>";
          if (ln.startsWith("@@")) return '<span class="hunk">' + e + "</span>";
          return e + "\n";
        }).join("");
      }
      body.appendChild(dv);
    } catch (e) {
      body.innerHTML += '<div style="color:var(--err);font-size:12.5px">加载 Git 状态失败：' + esc(e.message || e) + "</div>";
    }
  }
  var TASKS = [];
  async function loadTasks() {
    try {
      const r = await fetch("/api/tasks", { headers: hdrs() });
      const c = await r.json();
      TASKS = c.tasks || [];
      renderTasks();
    } catch (e) {
    }
  }
  function renderTasks() {
    const body = $("taskBody");
    body.innerHTML = "";
    if (!TASKS.length) {
      body.innerHTML = '<div style="color:var(--dim2);font-size:13px;text-align:center;padding:20px">还没有定时任务</div>';
      return;
    }
    TASKS.forEach((t) => {
      const c = document.createElement("div");
      c.style.cssText = "border:1px solid var(--line);border-radius:10px;padding:10px 12px;background:var(--bg3);margin-bottom:8px";
      c.innerHTML = '<div style="display:flex;align-items:center;gap:8px"><span style="font-size:11px;padding:2px 7px;border-radius:5px;background:' + (t.enabled ? "rgba(53,210,154,.15)" : "var(--bg)") + ";color:" + (t.enabled ? "var(--ok)" : "var(--dim2)") + '">' + (t.enabled ? "运行中" : "已停") + '</span><b style="font-size:12.5px">' + esc(t.name) + '</b><span style="font-size:11px;color:var(--dim2)">每 ' + esc(t.every) + " · 已跑 " + t.runs + ' 次</span><span style="flex:1"></span><span data-tg="' + esc(t.id) + '" style="font-size:11.5px;color:var(--acc);cursor:pointer">' + (t.enabled ? "停" : "启") + '</span><span data-rm="' + esc(t.id) + '" style="font-size:11.5px;color:var(--err);cursor:pointer">删</span></div><div style="font-family:ui-monospace,monospace;font-size:11.5px;color:var(--dim);margin-top:4px">' + esc(t.kind) + " · " + esc(t.payload) + "</div>" + (t.lastResult ? '<div style="font-size:11px;color:var(--dim2);margin-top:4px;white-space:pre-wrap;max-height:60px;overflow:auto">' + esc(t.lastResult) + "</div>" : "");
      body.appendChild(c);
    });
    body.querySelectorAll("[data-tg]").forEach((el) => {
      el.onclick = async () => {
        await fetch("/api/tasks", {
          method: "POST",
          headers: hdrs(),
          body: JSON.stringify({ action: "toggle", id: el.dataset.tg })
        });
        loadTasks();
      };
    });
    body.querySelectorAll("[data-rm]").forEach((el) => {
      el.onclick = async () => {
        if (!confirm("删除这个定时任务？")) return;
        await fetch("/api/tasks", {
          method: "POST",
          headers: hdrs(),
          body: JSON.stringify({ action: "remove", id: el.dataset.rm })
        });
        loadTasks();
      };
    });
  }
  var JOBS = [];
  var jobTimer = null;
  async function loadJobs() {
    try {
      const r = await fetch("/api/jobs", { headers: hdrs() });
      const c = await r.json();
      JOBS = c.jobs || [];
      renderJobs();
      const running = JOBS.filter((j) => j.status === "running").length;
      const dot2 = $("jobDot");
      dot2.textContent = running ? "●" + running : "";
      dot2.style.color = "var(--ok)";
    } catch (e) {
    }
  }
  function renderJobs() {
    const body = $("jobBody");
    $("jobCount").textContent = JOBS.length ? JOBS.length + " 个" : "";
    body.innerHTML = "";
    if (!JOBS.length) {
      body.innerHTML = '<div style="color:var(--dim2);font-size:13px;text-align:center;padding:24px">没有后台任务<br><span style="font-size:11.5px">让 AI 跑长命令时会出现在这里</span></div>';
      return;
    }
    JOBS.forEach((j) => {
      const card = document.createElement("div");
      const run = j.status === "running";
      card.style.cssText = "border:1px solid " + (run ? "var(--ok)" : "var(--line)") + ";border-radius:10px;padding:10px 12px;background:var(--bg3);display:flex;flex-direction:column;gap:6px";
      card.innerHTML = '<div style="display:flex;align-items:center;gap:8px"><span style="font-size:11px;padding:2px 7px;border-radius:5px;background:' + (run ? "rgba(53,210,154,.15)" : "var(--bg)") + ";color:" + (run ? "var(--ok)" : "var(--dim2)") + '">' + esc(j.status) + '</span><span style="font-family:ui-monospace,monospace;font-size:11.5px;color:var(--dim)">' + esc(j.id) + '</span><span style="font-size:11.5px;color:var(--dim2)">' + fmtElapsed(j.elapsed) + '</span><span style="flex:1"></span>' + (run ? '<span data-kill="' + esc(j.id) + '" style="font-size:11.5px;color:var(--err);cursor:pointer">终止</span>' : "") + '<span data-view="' + esc(j.id) + '" style="font-size:11.5px;color:var(--acc);cursor:pointer">输出</span></div><div style="font-family:ui-monospace,monospace;font-size:12px;color:var(--dim);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' + esc(j.cmd) + '</div><pre data-out="' + esc(j.id) + '" style="display:none;margin:0;background:var(--bg);border:1px solid var(--line);border-radius:7px;padding:8px;font-size:11.5px;max-height:220px;overflow:auto;white-space:pre-wrap;font-family:ui-monospace,monospace;color:var(--dim)"></pre>';
      body.appendChild(card);
    });
    body.querySelectorAll("[data-view]").forEach((el) => {
      el.onclick = async () => {
        const id = el.dataset.view;
        const pre = body.querySelector('[data-out="' + id + '"]');
        if (pre.style.display === "block") {
          pre.style.display = "none";
          return;
        }
        pre.style.display = "block";
        pre.textContent = "加载中…";
        try {
          const r = await fetch(
            "/api/jobs?id=" + encodeURIComponent(id) + "&lines=200",
            { headers: hdrs() }
          );
          const c = await r.json();
          pre.textContent = c.output || "(没有输出)";
          pre.scrollTop = pre.scrollHeight;
        } catch (e) {
          pre.textContent = "读取失败";
        }
      };
    });
    body.querySelectorAll("[data-kill]").forEach((el) => {
      el.onclick = async () => {
        if (!confirm("终止任务 " + el.dataset.kill + "？")) return;
        await fetch("/api/jobs", {
          method: "POST",
          headers: hdrs(),
          body: JSON.stringify({ action: "kill", id: el.dataset.kill })
        });
        loadJobs();
      };
    });
  }
  var _workbenchInit = false;
  function initWorkbench() {
    if (_workbenchInit) return;
    _workbenchInit = true;
    if ($("treeBtn")) $("treeBtn").onclick = openTree;
    if ($("subPillBtn") && $("subPop")) {
      const subPopCtrl = createFloatingPopover({
        trigger: $("subPillBtn"),
        popover: $("subPop"),
        placement: "bottom-end",
        maxWidth: 360,
        maxHeight: 420,
        onOpen: () => refreshSubagentPill(store.session)
      });
      $("subPillBtn").onclick = (e) => {
        e.stopPropagation();
        subPopCtrl.toggle();
      };
    }
    if ($("subPanel")) {
      $("subPanel").querySelectorAll('[data-close="subPanel"]').forEach((btn) => {
        btn.addEventListener("click", _stopSubModalPoll);
      });
      $("subPanel").addEventListener("click", (e) => {
        if (e.target === $("subPanel")) _stopSubModalPoll();
      });
    }
    if ($("subPanelRefresh")) {
      $("subPanelRefresh").onclick = () => {
        if (_subCurId) _loadSubagentModal(_subCurId, _subCurRole);
      };
    }
    if ($("newWtBtn")) $("newWtBtn").onclick = () => openWorktreeModal("");
    if ($("wtCreateGo")) {
      $("wtCreateGo").onclick = async () => {
        const btn = $("wtCreateGo"), errBox = $("wtErrBox");
        const dir = ($("wtDirInp").value || "").trim();
        const branch = ($("wtBranchInp").value || "").trim();
        const base = ($("wtBaseInp").value || "").trim();
        btn.disabled = true;
        btn.textContent = "创建 Worktree 中…";
        if (errBox) {
          errBox.style.display = "none";
          errBox.textContent = "";
        }
        try {
          const r = await fetch("/api/git/worktree/create", {
            method: "POST",
            headers: hdrs(),
            body: JSON.stringify({
              dir,
              branch,
              base,
              createSession: true,
              model: sel.value.startsWith("relay:") ? "" : sel.value || ""
            })
          });
          const c = await r.json();
          if (!r.ok || c.error) throw new Error(c.error || "HTTP " + r.status);
          $("wtPanel").classList.remove("on");
          const wt = c.worktree || null;
          if (wt && wt.path) store.WB_DIFF_DIR = wt.path;
          if (c.session) {
            store.session = c.session;
            store.HIST_PAGE = { sid: store.session, start: 0, total: 0, hasMore: false, userBefore: 0, loading: false };
            try {
              localStorage.setItem("agy_last_sid", store.session);
            } catch (_) {
            }
            if (Array.isArray(c.models) && c.models.length) fillModels(c.models);
            else if (c.loggedOut) {
              store._acpLoggedOut = true;
              fillModels([], { forceClear: true });
            }
            if (!sel.value.startsWith("relay:")) {
              store.useRelay = null;
              store.relaySid = null;
            } else {
              store.relaySid = store.session;
            }
            restoreDraft(store.session);
            updateWorktreeBadge(wt, wt ? wt.path : "");
            hTitle.textContent = wt ? "🌿 " + wt.branch : "新对话";
            welcome();
            syncStreamUI();
            refreshSessions();
            toggleSide(false);
          }
          toast("🌿 已创建隔离 Worktree：" + (wt ? wt.branch : "完成"));
        } catch (e) {
          if (errBox) {
            errBox.style.display = "block";
            errBox.textContent = "创建失败：" + (e.message || e);
          }
        } finally {
          btn.disabled = false;
          btn.textContent = "🌿 创建隔离 Worktree 并开启会话";
        }
      };
    }
    $("wbTabs").querySelectorAll(".wbtab").forEach((el) => {
      el.onclick = () => openWorkbench(el.dataset.wbt);
    });
    $("wbRefresh").onclick = loadWorkbench;
    $("wbBtn").onclick = () => openWorkbench();
    $("wbTopBtn").onclick = () => openWorkbench();
    setTimeout(async () => {
      try {
        const r = await fetch("/api/workbench?session=" + encodeURIComponent(store.session || ""), { headers: hdrs() });
        if (r.ok) store.WB_SKILLS = (await r.json()).skills || [];
      } catch (e) {
      }
    }, 1500);
    $("taskBtn").onclick = () => {
      $("taskPanel").classList.add("on");
      loadTasks();
    };
    $("tkAdd").onclick = async () => {
      const payload = $("tkPayload").value.trim();
      if (!payload) return toast("写点内容");
      const r = await fetch("/api/tasks", {
        method: "POST",
        headers: hdrs(),
        body: JSON.stringify({
          action: "add",
          name: $("tkName").value.trim(),
          kind: $("tkKind").value,
          payload,
          every: $("tkEvery").value
        })
      });
      const c = await r.json();
      if (c.error) return toast(c.error);
      $("tkPayload").value = "";
      $("tkName").value = "";
      toast("已添加");
      loadTasks();
    };
    $("jobBtn").onclick = () => {
      $("jobPanel").classList.add("on");
      loadJobs();
      clearInterval(jobTimer);
      jobTimer = setInterval(() => {
        if (!$("jobPanel").classList.contains("on")) {
          clearInterval(jobTimer);
          return;
        }
        loadJobs();
      }, 3e3);
    };
    $("jobRefresh").onclick = loadJobs;
    $("jobClean").onclick = async () => {
      await fetch("/api/jobs", {
        method: "POST",
        headers: hdrs(),
        body: JSON.stringify({ action: "clean" })
      });
      loadJobs();
      toast("已清理");
    };
  }

  // frontend/src/modules/sessions.js
  var useRelay = null;
  var relaySid = null;
  registerStoreBinding("useRelay", () => useRelay, (v) => {
    useRelay = v;
  });
  registerStoreBinding("relaySid", () => relaySid, (v) => {
    relaySid = v;
  });
  var _SESS_CACHE = /* @__PURE__ */ new Map();
  var _SESS_CACHE_MAX = 32;
  var _SESS_INFLIGHT = /* @__PURE__ */ new Map();
  var _prewarmTimer = 0;
  var _prewarmRunning = false;
  function invalidateSessionCache(sid) {
    if (sid) _SESS_CACHE.delete(sid);
    else _SESS_CACHE.clear();
  }
  function _putSessionCache(sid, data) {
    if (!sid || !data || data.error) return;
    if (_SESS_CACHE.has(sid)) _SESS_CACHE.delete(sid);
    _SESS_CACHE.set(sid, { data, ts: Date.now() });
    while (_SESS_CACHE.size > _SESS_CACHE_MAX) {
      const oldest = _SESS_CACHE.keys().next().value;
      _SESS_CACHE.delete(oldest);
    }
  }
  function _sessPayloadSig(c) {
    if (!c) return "";
    const msgs = Array.isArray(c.messages) ? c.messages : [];
    const last = msgs.length ? msgs[msgs.length - 1] : null;
    const ltxt = last ? String(last.text || "") : "";
    return [
      c.total || msgs.length,
      msgs.length,
      c.active ? 1 : 0,
      last ? last.role || "" : "",
      last ? last.ts || 0 : 0,
      ltxt.length,
      ltxt.slice(-32)
    ].join("|");
  }
  function _fetchSessionLoad(sid, opts) {
    opts = opts || {};
    if (!sid || !getToken()) return Promise.resolve(null);
    if (!opts.force && _SESS_INFLIGHT.has(sid)) return _SESS_INFLIGHT.get(sid);
    const p = fetch("/api/session/load", {
      method: "POST",
      headers: hdrs(),
      body: JSON.stringify({ session: sid, limit: _HIST_INITIAL_LIMIT })
    }).then((r) => r.json()).then((c) => {
      if (c && !c.error) _putSessionCache(sid, c);
      return c;
    }).finally(() => {
      if (_SESS_INFLIGHT.get(sid) === p) _SESS_INFLIGHT.delete(sid);
    });
    _SESS_INFLIGHT.set(sid, p);
    return p;
  }
  function prefetchSession(sid) {
    if (!sid || !getToken() || sid === store.session) return;
    const hit = _SESS_CACHE.get(sid);
    if (hit && Date.now() - hit.ts < 25e3) return;
    if (_SESS_INFLIGHT.has(sid)) return;
    return _fetchSessionLoad(sid).catch(() => null);
  }
  function prewarmTopSessions(maxCount) {
    if (_prewarmRunning || !getToken() || !Array.isArray(store.allSessions) || !store.allSessions.length) return;
    const limit = Math.max(1, Math.min(8, Number(maxCount) || 5));
    const queue = [];
    for (const s of store.allSessions) {
      if (!s || !s.sessionId || s.sessionId === store.session) continue;
      const hit = _SESS_CACHE.get(s.sessionId);
      if (hit && Date.now() - hit.ts < 25e3) continue;
      if (_SESS_INFLIGHT.has(s.sessionId)) continue;
      queue.push(s.sessionId);
      if (queue.length >= limit) break;
    }
    if (!queue.length) return;
    _prewarmRunning = true;
    let idx = 0;
    const runWorker = async () => {
      while (idx < queue.length) {
        const sid = queue[idx++];
        if (sid === store.session) continue;
        await _fetchSessionLoad(sid).catch(() => null);
      }
    };
    Promise.all([runWorker(), runWorker()]).finally(() => {
      _prewarmRunning = false;
    });
  }
  function schedulePrewarmTopSessions(delayMs, maxCount) {
    if (_prewarmTimer) clearTimeout(_prewarmTimer);
    _prewarmTimer = setTimeout(() => {
      _prewarmTimer = 0;
      if (typeof requestIdleCallback === "function") {
        requestIdleCallback(() => prewarmTopSessions(maxCount), { timeout: 900 });
      } else {
        prewarmTopSessions(maxCount);
      }
    }, delayMs || 280);
  }
  bus.on("side:toggled", (ev) => {
    if (ev && ev.open) prewarmTopSessions(5);
  });
  async function syncSessionFromServer(sid, opts) {
    if (!sid || LIVE_STREAMS[sid]) return false;
    opts = opts || {};
    try {
      const curCount = sid === store.session ? log.querySelectorAll(".msg").length : 0;
      const lim = Math.min(200, Math.max(_HIST_INITIAL_LIMIT, curCount + 10));
      const r = await fetch("/api/transcript?session=" + encodeURIComponent(sid) + "&limit=" + lim, { headers: hdrs() });
      if (!r.ok) return false;
      const d = await r.json().catch(() => ({}));
      const msgs = Array.isArray(d.messages) ? d.messages : [];
      if (!msgs.length) return false;
      if (sid !== store.session) return true;
      let lastAsst = null;
      for (let i = msgs.length - 1; i >= 0; i--) {
        if (msgs[i] && msgs[i].role === "assistant" && (msgs[i].text || "").trim()) {
          lastAsst = msgs[i];
          break;
        }
      }
      const hasPlaceholder = Boolean(log.querySelector(".bg-sync-note"));
      const totalChanged = Boolean(
        typeof d.total === "number" && store.HIST_PAGE.sid === sid && store.HIST_PAGE.total > 0 && d.total > store.HIST_PAGE.total
      );
      const needRender = Boolean(
        opts.force || hasPlaceholder || totalChanged || lastAsst && !isDuplicateAssistantMsg(lastAsst.text || "")
      );
      if (needRender) {
        invalidateSessionCache(sid);
        const wasNearBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 120;
        const savedScroll = wasNearBottom ? { atBottom: true, scrollTop: log.scrollHeight } : { atBottom: false, scrollTop: log.scrollTop };
        renderHistory(msgs, sid, {
          total: d.total,
          start: d.start,
          hasMore: d.hasMore,
          userBefore: d.userBefore
        }, { savedScroll });
        loadSessionUsage();
        if (opts.toastText) {
          toast(wasNearBottom ? opts.toastText : "📩 收到新回复，点右下角 ↓ 查看");
        }
        return true;
      }
      return false;
    } catch (_) {
      return false;
    }
  }
  function syncModelSelect() {
    if (store.useRelay || modelSelection.isMissing()) return;
    const m = store.CONFIG.find((c) => c.id === "model");
    if (!m || !m.current) return;
    const hit = [...sel.options].find((o) => o.value === m.current || o.value.startsWith("relay:") === false && o.value === m.current);
    if (hit) sel.value = m.current;
  }
  var _bootSyncInflight = null;
  var _modelsRetryTimer = null;
  var _modelsRetryCount = 0;
  function scheduleModelsWarmRetry() {
    if (qs.has("taskSpace")) return;
    if (store._acpLoggedOut || store.OFFICIAL_MODELS.length || _modelsRetryTimer || _modelsRetryCount >= 6) return;
    const delay = [1800, 3e3, 5e3, 8e3, 12e3, 15e3][_modelsRetryCount] || 15e3;
    _modelsRetryCount++;
    _modelsRetryTimer = setTimeout(() => {
      _modelsRetryTimer = null;
      if (!store._acpLoggedOut && !store.OFFICIAL_MODELS.length) {
        syncServerAfterRestart("models-warm-retry");
      }
    }, delay);
  }
  async function syncServerAfterRestart(reason) {
    if (qs.has("taskSpace")) return store.session ? syncSessionFromServer(store.session, { force: true }) : false;
    if (_bootSyncInflight) return _bootSyncInflight;
    _bootSyncInflight = (async () => {
      try {
        const r = await fetch("/api/bootstrap", { headers: hdrs(), cache: "no-store" });
        if (!r.ok) return;
        const c = await r.json().catch(() => null);
        if (!c || c.error) return;
        dot.classList.remove("off");
        if (c.bootId) store._serverBootId = c.bootId;
        store._acpLoggedOut = Boolean(c.loggedOut);
        if (Array.isArray(c.providers)) {
          RELAY.list = c.providers;
          RELAY.dirty = JSON.parse(JSON.stringify(RELAY.list));
        }
        if (Array.isArray(c.config)) store.CONFIG = c.config;
        if (c.modes && Array.isArray(c.modes.availableModes)) store.MODES = c.modes.availableModes;
        if (c.tier) store.TIER = c.tier;
        if (c.account) store.ACCT_INFO = c.account;
        fillModels(c.models, { forceClear: store._acpLoggedOut });
        renderAcctCard();
        renderModeBadge();
        if (Array.isArray(c.sessions)) {
          store.allSessions = c.sessions;
          renderSessions();
        }
        if (store.session) {
          if (!LIVE_STREAMS[store.session]) {
            applySavedSessionModel(store.session);
            await syncSessionFromServer(store.session, { force: true });
          } else if (reason === "sse-boot" || reason === "healthz-boot") {
            const st = LIVE_STREAMS[store.session];
            if (st && st.checkZombie) st.checkZombie(true, true);
          }
        }
      } catch (_) {
      } finally {
        _bootSyncInflight = null;
      }
    })();
    return _bootSyncInflight;
  }
  var _lastModelsDomSig = "";
  function fillModels(list, opts) {
    opts = opts || {};
    if (Array.isArray(list)) {
      if (list.length > 0) {
        store.OFFICIAL_MODELS = list;
        store._acpLoggedOut = false;
        _modelsRetryCount = 0;
        if (_modelsRetryTimer) {
          clearTimeout(_modelsRetryTimer);
          _modelsRetryTimer = null;
        }
      } else if (opts.forceClear) {
        store.OFFICIAL_MODELS = [];
      }
    }
    const effList = store.OFFICIAL_MODELS;
    const domSig = (store._acpLoggedOut ? "1" : "0") + "|" + (effList || []).map((m) => m.id + ":" + (m.name || "")).join(",") + "|" + (RELAY.list || []).map((p) => p.id + ":" + (p.displayName || p.name) + ":" + JSON.stringify(p.health || {}) + ":" + (p.models || []).join(".")).join(",");
    if (domSig === _lastModelsDomSig && sel.options.length > 0 && !opts.forceRebuild) {
      return;
    }
    _lastModelsDomSig = domSig;
    const prev = sel.value;
    sel.innerHTML = "";
    const g1 = document.createElement("optgroup");
    g1.label = "Antigravity";
    (effList && effList.length ? effList : []).forEach((m) => {
      const o = document.createElement("option");
      o.value = m.id;
      o.textContent = m.name || m.id;
      g1.appendChild(o);
    });
    if (!g1.children.length) {
      const o = document.createElement("option");
      o.value = "";
      o.textContent = store._acpLoggedOut ? "官方模型：需要重新登录" : _modelsRetryCount >= 6 ? "官方模型：暂未就绪（点设置查看）" : "官方模型：正在重连加载…";
      o.disabled = true;
      g1.appendChild(o);
      if (!store._acpLoggedOut) scheduleModelsWarmRetry();
    }
    sel.appendChild(g1);
    if ((RELAY.list || []).length) {
      const g2 = document.createElement("optgroup");
      g2.label = "中转站 / 纯文本桥";
      RELAY.list.forEach((p) => (p.models || []).forEach((m) => {
        const o = document.createElement("option");
        o.value = "relay:" + p.id + ":" + m;
        const mm = p.modelMeta && p.modelMeta[m] || {};
        const disp = mm.name ? mm.name + (mm.description ? " · " + mm.description : "") : m;
        const tag = p.toolMode === "xml" ? "🧩 " : "";
        const health = p.health || {};
        const warning = health.state === "unavailable" ? "⚠ " : "";
        o.textContent = warning + tag + (p.displayName || p.name) + " · " + disp;
        o.title = [
          m,
          mm.description,
          health.reason,
          health.checkedAt ? "状态检查：" + new Date(health.checkedAt * 1e3).toLocaleTimeString() : ""
        ].filter(Boolean).join(" — ");
        g2.appendChild(o);
      }));
      if (g2.children.length) sel.appendChild(g2);
    }
    modelSelection.preserve(prev);
    bus.emit("models:changed");
  }
  var TAG_COLORS = [
    "#6c8ebf",
    "#63a69f",
    "#82a973",
    "#c49b5a",
    "#c47a7a",
    "#9c7eb8",
    "#68a2b9",
    "#b88464"
  ];
  function getCustomTagsList() {
    return Array.isArray(CFG.customTags) ? CFG.customTags : [];
  }
  function getProjectGroupsList() {
    return Array.isArray(CFG.projectGroups) ? CFG.projectGroups : [];
  }
  function getSessionTagBinding(sid) {
    const map = CFG.sessionTags && typeof CFG.sessionTags === "object" ? CFG.sessionTags : {};
    const raw = sid ? map[sid] : null;
    if (!raw) return { tagId: "", projectId: "" };
    if (typeof raw === "string") {
      const isProj = getProjectGroupsList().some((g) => g && g.id === raw);
      return isProj ? { tagId: "", projectId: raw } : { tagId: raw, projectId: "" };
    }
    if (typeof raw === "object") {
      return {
        tagId: String(raw.tagId || ""),
        projectId: String(raw.projectId || "")
      };
    }
    return { tagId: "", projectId: "" };
  }
  function resolveSessionTagMeta(sid) {
    const b = getSessionTagBinding(sid);
    const tag = b.tagId ? getCustomTagsList().find((t) => t && t.id === b.tagId) || null : null;
    const project = b.projectId ? getProjectGroupsList().find((g) => g && g.id === b.projectId) || null : null;
    return { tag, project, primary: project || tag || null };
  }
  async function createTagOrGroup({ name, color, kind }) {
    const cleanName = String(name || "").trim().slice(0, 24);
    if (!cleanName) return null;
    const k = kind === "project" ? "project" : "tag";
    const col = String(color || TAG_COLORS[0]).trim() || TAG_COLORS[0];
    const item = {
      id: (k === "project" ? "prj-" : "tag-") + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 5),
      name: cleanName,
      color: col,
      kind: k
    };
    if (k === "project") {
      const next = [...getProjectGroupsList(), item];
      await patchCfg({ projectGroups: next }, { apply: false });
    } else {
      const next = [...getCustomTagsList(), item];
      await patchCfg({ customTags: next }, { apply: false });
    }
    renderTagFilterBar();
    renderSessions();
    renderHeaderTagBadge();
    return item;
  }
  async function updateTagOrGroup(id, kind, { name, color }) {
    const k = kind === "project" ? "project" : "tag";
    const list = k === "project" ? getProjectGroupsList() : getCustomTagsList();
    const next = list.map((it) => {
      if (!it || it.id !== id) return it;
      return Object.assign({}, it, {
        name: name !== void 0 ? String(name).trim().slice(0, 24) || it.name : it.name,
        color: color !== void 0 ? String(color).trim() || it.color : it.color
      });
    });
    await patchCfg(k === "project" ? { projectGroups: next } : { customTags: next }, { apply: false });
    renderTagFilterBar();
    renderSessions();
    renderHeaderTagBadge();
  }
  async function deleteTagOrGroup(id, kind) {
    const k = kind === "project" ? "project" : "tag";
    const list = k === "project" ? getProjectGroupsList() : getCustomTagsList();
    const next = list.filter((it) => it && it.id !== id);
    const stPatch = {};
    const map = CFG.sessionTags && typeof CFG.sessionTags === "object" ? CFG.sessionTags : {};
    for (const [sid, val] of Object.entries(map)) {
      const b = getSessionTagBinding(sid);
      let changed = false;
      if (k === "tag" && b.tagId === id) {
        b.tagId = "";
        changed = true;
      }
      if (k === "project" && b.projectId === id) {
        b.projectId = "";
        changed = true;
      }
      if (changed) {
        stPatch[sid] = b.tagId || b.projectId ? b : null;
      }
    }
    if (store.activeTagFilter === k + ":" + id) store.activeTagFilter = "";
    const patch = k === "project" ? { projectGroups: next } : { customTags: next };
    if (Object.keys(stPatch).length) patch.sessionTags = stPatch;
    await patchCfg(patch, { apply: false });
    if (CFG.sessionTags) {
      for (const [sid, val] of Object.entries(stPatch)) {
        if (val === null) delete CFG.sessionTags[sid];
        else CFG.sessionTags[sid] = val;
      }
    }
    renderTagFilterBar();
    renderSessions();
    renderHeaderTagBadge();
  }
  async function assignSessionTag(sid, { tagId, projectId }) {
    if (!sid) return;
    const cur = getSessionTagBinding(sid);
    const nextTag = tagId !== void 0 ? String(tagId || "") : cur.tagId;
    const nextProj = projectId !== void 0 ? String(projectId || "") : cur.projectId;
    const val = nextTag || nextProj ? { tagId: nextTag, projectId: nextProj } : null;
    await patchCfg({ sessionTags: { [sid]: val } }, { apply: false });
    if (!CFG.sessionTags || typeof CFG.sessionTags !== "object") CFG.sessionTags = {};
    if (val === null) delete CFG.sessionTags[sid];
    else CFG.sessionTags[sid] = val;
    renderTagFilterBar();
    renderSessions();
    renderHeaderTagBadge();
    renderAcctCard();
  }
  function renderHeaderTagBadge() {
    const el = $("hTagBadge");
    if (!el) return;
    if (!store.session) {
      el.style.display = "none";
      return;
    }
    const meta = resolveSessionTagMeta(store.session);
    if (meta.primary) {
      const parts = [];
      if (meta.project) parts.push(meta.project.name);
      if (meta.tag) parts.push(meta.tag.name);
      el.style.display = "inline-flex";
      el.style.setProperty("--tag-c", meta.primary.color);
      el.innerHTML = '<span class="h-tag-stripe" style="background:' + esc(meta.primary.color) + '"></span><span>' + esc(parts.join(" · ")) + "</span>";
      el.title = "当前会话分组：" + parts.join(" / ") + "（点击快速切换）";
    } else if (getCustomTagsList().length || getProjectGroupsList().length) {
      el.style.display = "inline-flex";
      el.style.removeProperty("--tag-c");
      el.innerHTML = iconSvg("tag", { size: 11 }) + "<span>标签</span>";
      el.title = "为当前会话绑定标签或项目分组";
    } else {
      el.style.display = "none";
    }
    el.onclick = (e) => {
      e.stopPropagation();
      openSessionTagPicker(store.session, el);
    };
  }
  function renderTagFilterBar() {
    const bar = $("sessFilterBar");
    if (!bar) return;
    const tags = getCustomTagsList();
    const projs = getProjectGroupsList();
    const active = store.activeTagFilter || "";
    const allCount = (store.allSessions || []).length;
    const countFor = (kind, id) => (store.allSessions || []).filter((s) => {
      const b = getSessionTagBinding(s.sessionId);
      return kind === "project" ? b.projectId === id : b.tagId === id;
    }).length;
    const chipsHtml = [
      '<button type="button" class="sf-pill' + (!active ? " on" : "") + '" data-sf="" role="tab" aria-selected="' + !active + '"><span>全部</span><span class="sf-cnt">' + allCount + "</span></button>",
      ...projs.map((g) => {
        const fk = "project:" + g.id;
        const on = active === fk;
        return '<button type="button" class="sf-pill' + (on ? " on" : "") + '" data-sf="' + esc(fk) + '" role="tab" aria-selected="' + on + '"><span class="sf-dot" style="background:' + esc(g.color || TAG_COLORS[0]) + '"></span><span>' + esc(g.name) + '</span><span class="sf-cnt">' + countFor("project", g.id) + "</span></button>";
      }),
      ...tags.map((t) => {
        const fk = "tag:" + t.id;
        const on = active === fk;
        return '<button type="button" class="sf-pill' + (on ? " on" : "") + '" data-sf="' + esc(fk) + '" role="tab" aria-selected="' + on + '"><span class="sf-dot" style="background:' + esc(t.color || TAG_COLORS[0]) + '"></span><span>' + esc(t.name) + '</span><span class="sf-cnt">' + countFor("tag", t.id) + "</span></button>";
      }),
      '<button type="button" class="sf-pill sf-add" id="tagMgrOpenBtn" title="管理自定义标签与项目分组">' + iconSvg("plus", { size: 12 }) + "<span>分组</span></button>"
    ].join("");
    bar.innerHTML = chipsHtml;
    bar.querySelectorAll(".sf-pill[data-sf]").forEach((btn) => {
      btn.onclick = () => {
        store.activeTagFilter = btn.dataset.sf || "";
        renderTagFilterBar();
        renderSessions();
      };
    });
    const addBtn = $("tagMgrOpenBtn");
    if (addBtn) addBtn.onclick = () => openTagManagerModal();
  }
  function openSessionTagPicker(sid, anchorEl) {
    document.querySelectorAll(".sess-tag-pop").forEach((x) => x.remove());
    if (!sid || !anchorEl) return;
    const pop = document.createElement("div");
    pop.className = "float-pop sess-tag-pop on";
    pop.setAttribute("role", "menu");
    const cur = getSessionTagBinding(sid);
    const tags = getCustomTagsList();
    const projs = getProjectGroupsList();
    pop.innerHTML = '<div class="fp-hd"><span>设置会话标签 / 项目分组</span><button type="button" class="btn ghost sm" id="stpManageBtn" style="width:auto">管理</button></div><div class="stp-group"><div class="stp-lbl">' + iconSvg("folder", { size: 12 }) + '<span>项目分组</span></div><div class="stp-pills"><button type="button" class="stp-btn' + (!cur.projectId ? " on" : "") + '" data-pk="">无</button>' + projs.map(
      (g) => '<button type="button" class="stp-btn' + (cur.projectId === g.id ? " on" : "") + '" data-pk="' + esc(g.id) + '"><span class="sf-dot" style="background:' + esc(g.color) + '"></span><span>' + esc(g.name) + "</span></button>"
    ).join("") + '</div></div><div class="stp-group"><div class="stp-lbl">' + iconSvg("tag", { size: 12 }) + '<span>自定义标签</span></div><div class="stp-pills"><button type="button" class="stp-btn' + (!cur.tagId ? " on" : "") + '" data-tk="">无</button>' + tags.map(
      (t) => '<button type="button" class="stp-btn' + (cur.tagId === t.id ? " on" : "") + '" data-tk="' + esc(t.id) + '"><span class="sf-dot" style="background:' + esc(t.color) + '"></span><span>' + esc(t.name) + "</span></button>"
    ).join("") + "</div></div>" + (!tags.length && !projs.length ? '<div class="fp-empty">还没有标签或项目分组，点右上角「管理」自由创建</div>' : "");
    document.body.appendChild(pop);
    positionFloating(anchorEl, pop, { placement: "bottom-start", offset: 6, maxWidth: 300, maxHeight: 360 });
    const close = () => {
      pop.remove();
      document.removeEventListener("click", onOut);
      document.removeEventListener("keydown", onKey);
    };
    const onOut = (e) => {
      if (!pop.contains(e.target) && !anchorEl.contains(e.target)) close();
    };
    const onKey = (e) => {
      if (e.key === "Escape") close();
    };
    setTimeout(() => {
      document.addEventListener("click", onOut);
      document.addEventListener("keydown", onKey);
    }, 10);
    const mBtn = pop.querySelector("#stpManageBtn");
    if (mBtn) mBtn.onclick = () => {
      close();
      openTagManagerModal();
    };
    pop.querySelectorAll("[data-pk]").forEach((btn) => {
      btn.onclick = async () => {
        await assignSessionTag(sid, { projectId: btn.dataset.pk || "" });
        close();
      };
    });
    pop.querySelectorAll("[data-tk]").forEach((btn) => {
      btn.onclick = async () => {
        await assignSessionTag(sid, { tagId: btn.dataset.tk || "" });
        close();
      };
    });
  }
  function openTagManagerModal() {
    let panel = $("tagMgrPanel");
    if (!panel) {
      panel = document.createElement("div");
      panel.className = "panel";
      panel.id = "tagMgrPanel";
      panel.innerHTML = '<div class="box" style="max-width:520px"><div class="hd">' + iconSvg("tag", { size: 16 }) + '<b>自定义标签与项目分组</b><span style="flex:1"></span><button type="button" class="iconbtn" id="tagMgrClose">' + iconSvg("x", { size: 15 }) + '</button></div><div class="bd" id="tagMgrBody"></div></div>';
      document.body.appendChild(panel);
      panel.onclick = (e) => {
        if (e.target === panel) panel.classList.remove("on");
      };
      $("tagMgrClose").onclick = () => panel.classList.remove("on");
    }
    renderTagManagerBody();
    panel.classList.add("on");
  }
  function renderTagManagerBody() {
    const body = $("tagMgrBody");
    if (!body) return;
    const tags = getCustomTagsList();
    const projs = getProjectGroupsList();
    let selectedColor = TAG_COLORS[0];
    const renderItemRow = (item, kind) => '<div class="tm-row" data-id="' + esc(item.id) + '" data-kind="' + kind + '"><input type="color" class="tm-col" value="' + esc(item.color || TAG_COLORS[0]) + '" title="修改色标"><input type="text" class="inp2 tm-nm" value="' + esc(item.name) + '" style="flex:1"><button type="button" class="btn ghost sm tm-save" style="width:auto">保存</button><button type="button" class="iconbtn tm-del" title="删除" style="width:30px;height:30px">' + iconSvg("trash", { size: 13 }) + "</button></div>";
    body.innerHTML = '<div class="tm-create"><div style="display:flex;gap:6px;flex-wrap:wrap"><select id="tmKindSel" class="inp2" style="width:auto"><option value="project">项目分组</option><option value="tag">自定义标签</option></select><input id="tmNewName" class="inp2" placeholder="如：antigravity-web、数学、前端重构…" style="flex:1;min-width:150px"><button type="button" class="btn primary sm" id="tmAddBtn" style="width:auto">创建</button></div><div class="tm-swatches" id="tmSwatches">' + TAG_COLORS.map(
      (c, idx) => '<button type="button" class="tm-sw' + (idx === 0 ? " on" : "") + '" data-col="' + c + '" style="background:' + c + '" title="' + c + '"></button>'
    ).join("") + '<input type="color" id="tmCustomColor" value="' + TAG_COLORS[0] + '" class="tm-col" title="自定义颜色"></div></div><div class="tm-sec"><div class="lbl2">项目分组 (' + projs.length + ")</div>" + (projs.length ? projs.map((g) => renderItemRow(g, "project")).join("") : '<div class="tsd-empty">暂无项目分组</div>') + '</div><div class="tm-sec"><div class="lbl2">自定义标签 (' + tags.length + ")</div>" + (tags.length ? tags.map((t) => renderItemRow(t, "tag")).join("") : '<div class="tsd-empty">暂无自定义标签</div>') + "</div>";
    body.querySelectorAll("#tmSwatches .tm-sw").forEach((sw) => {
      sw.onclick = () => {
        selectedColor = sw.dataset.col;
        if ($("tmCustomColor")) $("tmCustomColor").value = selectedColor;
        body.querySelectorAll("#tmSwatches .tm-sw").forEach((x) => x.classList.toggle("on", x === sw));
      };
    });
    if ($("tmCustomColor")) {
      $("tmCustomColor").oninput = (e) => {
        selectedColor = e.target.value;
      };
    }
    const doCreate = async () => {
      const nm = ($("tmNewName") && $("tmNewName").value || "").trim();
      const kind = $("tmKindSel") && $("tmKindSel").value || "project";
      if (!nm) {
        toast("请输入名称");
        return;
      }
      await createTagOrGroup({ name: nm, color: selectedColor, kind });
      toast("已创建「" + nm + "」");
      renderTagManagerBody();
    };
    if ($("tmAddBtn")) $("tmAddBtn").onclick = doCreate;
    if ($("tmNewName")) $("tmNewName").onkeydown = (e) => {
      if (e.key === "Enter") doCreate();
    };
    body.querySelectorAll(".tm-row").forEach((row) => {
      const id = row.dataset.id, kind = row.dataset.kind;
      const nmInp = row.querySelector(".tm-nm");
      const colInp = row.querySelector(".tm-col");
      row.querySelector(".tm-save").onclick = async () => {
        await updateTagOrGroup(id, kind, { name: nmInp.value, color: colInp.value });
        toast("已更新分组");
        renderTagManagerBody();
      };
      row.querySelector(".tm-del").onclick = async () => {
        await deleteTagOrGroup(id, kind);
        toast("已删除分组");
        renderTagManagerBody();
      };
    });
  }
  function renderSessions() {
    const q = store.filterQ.trim().toLowerCase();
    const tf = store.activeTagFilter || "";
    const list = store.allSessions.filter((s) => {
      if (q && !(s.title || "").toLowerCase().includes(q)) return false;
      if (tf) {
        const [kind, id] = tf.split(":");
        const b = getSessionTagBinding(s.sessionId);
        if (kind === "project" && b.projectId !== id) return false;
        if (kind === "tag" && b.tagId !== id) return false;
      }
      return true;
    });
    sessList.innerHTML = "";
    if (!list.length) {
      sessList.innerHTML = '<div style="padding:10px;color:var(--dim2);font-size:12.5px">' + (q || tf ? "没有匹配的会话" : "还没有历史会话") + "</div>";
      return;
    }
    list.forEach((s) => {
      const d = document.createElement("div");
      const meta = resolveSessionTagMeta(s.sessionId);
      d.className = "sess" + (s.sessionId === store.session ? " on" : "") + (meta.primary ? " has-tag-stripe" : "");
      d.dataset.sid = s.sessionId;
      if (meta.primary && meta.primary.color) {
        d.dataset.tagColor = meta.primary.color;
        d.style.setProperty("--sess-tag-color", meta.primary.color);
      }
      const t = document.createElement("div");
      t.className = "t";
      t.textContent = s.title || "(无标题)";
      const dt = document.createElement("div");
      dt.className = "d";
      dt.textContent = fmtTime(s.updatedAt);
      if (LIVE_STREAMS[s.sessionId]) {
        const runDot = document.createElement("span");
        runDot.className = "run-dot";
        runDot.textContent = "● 生成中";
        runDot.style.cssText = "font-size:10.5px;color:var(--ok);font-weight:600;margin-left:6px";
        dt.appendChild(runDot);
      }
      d.appendChild(t);
      if (meta.project || meta.tag) {
        const tagRow = document.createElement("div");
        tagRow.className = "sess-tags";
        if (meta.project) {
          tagRow.insertAdjacentHTML(
            "beforeend",
            '<span class="sess-tag-chip" style="--tc:' + esc(meta.project.color) + '">' + esc(meta.project.name) + "</span>"
          );
        }
        if (meta.tag) {
          tagRow.insertAdjacentHTML(
            "beforeend",
            '<span class="sess-tag-chip" style="--tc:' + esc(meta.tag.color) + '">' + esc(meta.tag.name) + "</span>"
          );
        }
        d.appendChild(tagRow);
      }
      if (s.worktree && s.worktree.branch) {
        const wt = document.createElement("div");
        wt.className = "wt-tag";
        wt.innerHTML = iconSvg("gitBranch", { size: 11 }) + "<span>" + esc(s.worktree.branch) + "</span>";
        wt.title = s.worktree.path || "";
        d.appendChild(wt);
      }
      d.appendChild(dt);
      if (s.pinned) {
        const p = document.createElement("span");
        p.className = "pin";
        p.innerHTML = iconSvg("pin", { size: 11 });
        d.appendChild(p);
      }
      const more = document.createElement("span");
      more.className = "more";
      more.innerHTML = iconSvg("more", { size: 14 });
      more.onclick = (ev) => {
        ev.stopPropagation();
        sessMenu(s, ev);
      };
      d.appendChild(more);
      d.addEventListener("pointerdown", () => prefetchSession(s.sessionId), { passive: true });
      d.addEventListener("mouseenter", () => prefetchSession(s.sessionId), { passive: true });
      d.onclick = () => openSession(s.sessionId);
      sessList.appendChild(d);
    });
    schedulePrewarmTopSessions(300, 5);
  }
  function sessMenu(s, ev) {
    document.querySelectorAll(".sessmenu").forEach((x) => x.remove());
    const anchor = ev.currentTarget || ev.target;
    const m = document.createElement("div");
    m.className = "sessmenu float-pop on";
    m.setAttribute("role", "menu");
    [
      ["tag", "设置标签 / 项目分组", () => openSessionTagPicker(s.sessionId, anchor)],
      ["edit", "重命名", () => renameSess(s)],
      ["pin", s.pinned ? "取消置顶" : "置顶", () => pinSess(s)],
      ["download", "导出 Markdown", () => exportSess(s, "md")],
      ["download", "导出 JSON", () => exportSess(s, "json")],
      ["trash", "隐藏会话（软删）", () => delSess(s, false)],
      ["trash", "彻底删除本地记录", () => delSess(s, true), true]
    ].forEach(([ic, txt, fn, danger]) => {
      const it = document.createElement("button");
      it.type = "button";
      it.className = "sessmenu-item" + (danger ? " danger" : "");
      it.innerHTML = iconSvg(ic, { size: 13 }) + "<span>" + esc(txt) + "</span>";
      it.onclick = () => {
        m.remove();
        fn();
      };
      m.appendChild(it);
    });
    document.body.appendChild(m);
    positionFloating(anchor, m, { placement: "bottom-end", offset: 6, maxWidth: 210, maxHeight: 320 });
    setTimeout(() => {
      const close = (e) => {
        if (!m.contains(e.target)) {
          m.remove();
          document.removeEventListener("click", close);
        }
      };
      document.addEventListener("click", close);
    }, 10);
  }
  async function renameSess(s) {
    const t = prompt("新标题", s.title || "");
    if (t === null) return;
    await fetch("/api/session/rename", {
      method: "POST",
      headers: hdrs(),
      body: JSON.stringify({ session: s.sessionId, title: t })
    });
    s.title = t;
    renderSessions();
    toast("已重命名");
  }
  async function pinSess(s) {
    s.pinned = !s.pinned;
    try {
      await fetch("/api/session/pin", {
        method: "POST",
        headers: hdrs(),
        body: JSON.stringify({ session: s.sessionId, pinned: s.pinned })
      });
    } catch (e) {
    }
    store.allSessions.sort((a, b) => (b.pinned ? 1 : 0) - (a.pinned ? 1 : 0) || String(b.updatedAt || "").localeCompare(String(a.updatedAt || "")));
    renderSessions();
  }
  function exportSess(s, fmt) {
    const u = "/api/export?session=" + encodeURIComponent(s.sessionId) + "&fmt=" + fmt + "&t=" + encodeURIComponent(getToken());
    const a = document.createElement("a");
    a.href = u;
    a.download = "";
    document.body.appendChild(a);
    a.click();
    a.remove();
    toast("已导出 " + fmt.toUpperCase());
  }
  async function delSess(s, purge) {
    const msg = purge ? "⚠️ 彻底擦除会话「" + (s.title || "无标题") + "」的本地聊天正文、压缩缓存与隐私映射？（不可恢复）" : "从列表隐藏会话「" + (s.title || "无标题") + "」？（本地历史仍保留备查）";
    if (!confirm(msg)) return;
    await fetch("/api/session/delete", {
      method: "POST",
      headers: hdrs(),
      body: JSON.stringify({ session: s.sessionId, purge: Boolean(purge) })
    });
    store.allSessions = store.allSessions.filter((x) => x.sessionId !== s.sessionId);
    _SESS_COMPOSE.delete(s.sessionId);
    try {
      localStorage.removeItem(draftKey(s.sessionId));
    } catch (_) {
    }
    invalidateSessionCache(s.sessionId);
    if (store.session === s.sessionId) await newSession();
    renderSessions();
    toast(purge ? "已彻底擦除本地会话记录" : "已隐藏会话");
  }
  async function refreshSessions() {
    if (qs.has("taskSpace")) return;
    try {
      const r = await fetch("/api/sessions", { headers: hdrs() });
      store.allSessions = (await r.json()).sessions || [];
      renderTagFilterBar();
      renderSessions();
      renderHeaderTagBadge();
    } catch (e) {
    }
  }
  function welcome() {
    log.innerHTML = '<div class="tip">直接输入开始，或者选一个：<div class="grid"><div class="card" data-p="看看当前目录有什么文件，简单说一下结构"><div class="h">📁 看项目</div><div class="s">列出当前目录结构</div></div><div class="card" data-p="帮我检查一下系统状态，磁盘、内存、有没有异常进程"><div class="h">🩺 查系统</div><div class="s">磁盘内存进程检查</div></div><div class="card" data-p="搜索一下最新的 AI 模型发布消息"><div class="h">🌐 联网搜</div><div class="s">搜最新资讯</div></div><div class="card" data-p="写一个 Python 脚本，统计一个目录下各种类型文件的数量"><div class="h">✍ 写代码</div><div class="s">生成并运行脚本</div></div></div></div>';
    log.querySelectorAll("[data-p]").forEach((c) => {
      c.onclick = () => {
        inp.value = c.dataset.p;
        inp.focus();
        autoGrow();
      };
    });
  }
  async function newSession() {
    if (store.session) {
      saveSessionScroll(store.session, true);
      if (sel.value) saveSessionModel(store.session, sel.value, store.useRelay ? store.useRelay.effort || $("effortSel").value || "" : "");
    }
    if (sel.value.startsWith("relay:")) {
      const curVal = sel.value;
      const curEff = $("effortSel").value || "";
      let sid = "";
      try {
        const r = await fetch("/api/session/new", { method: "POST", headers: hdrs(), body: JSON.stringify({}) });
        const c = await r.json();
        if (r.ok && c.session) sid = c.session;
      } catch (e) {
      }
      if (!sid) sid = "r" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
      store.session = sid;
      store.relaySid = sid;
      store.HIST_PAGE = { sid, start: 0, total: 0, hasMore: false, userBefore: 0, loading: false };
      sel.value = curVal;
      try {
        localStorage.setItem("agy_last_sid", sid);
      } catch (e) {
      }
      saveSessionModel(sid, curVal, curEff);
      log.innerHTML = "";
      await sel.onchange();
      store.SESS_USAGE = {
        in: 0,
        out: 0,
        cacheRead: 0,
        cacheWrite: 0,
        think: 0,
        total: 0,
        cacheRate: null,
        cacheReported: false,
        turns: 0
      };
      store.CTX = { used: 0, size: 0 };
      updateUsageBar();
      hTitle.textContent = "新对话";
      syncStreamUI();
      toggleSide(false);
      return;
    }
    const myNewSeq = ++_openSeq;
    _cancelPinScroll();
    store.CACHE_HINT = null;
    renderCacheHint();
    store.useRelay = null;
    store.relaySid = null;
    store.SESS_USAGE = {
      in: 0,
      out: 0,
      cacheRead: 0,
      cacheWrite: 0,
      think: 0,
      total: 0,
      cacheRate: null,
      cacheReported: false,
      turns: 0
    };
    store.CTX = { used: 0, size: 0 };
    updateUsageBar();
    hTitle.textContent = "新对话";
    updateWorktreeBadge(null, "");
    welcome();
    toggleSide(false);
    try {
      const reqModel = sel.value.startsWith("relay:") ? void 0 : sel.value;
      const pNew = fetch("/api/session/new", {
        method: "POST",
        headers: hdrs(),
        body: JSON.stringify({ model: reqModel })
      }).then((r) => r.json());
      store._pendingNewSessionPromise = pNew;
      const c = await pNew;
      if (store._pendingNewSessionPromise === pNew) store._pendingNewSessionPromise = null;
      if (myNewSeq !== _openSeq) return;
      if (c.error) throw new Error(c.error);
      store.session = c.session;
      store.HIST_PAGE = { sid: store.session, start: 0, total: 0, hasMore: false, userBefore: 0, loading: false };
      try {
        localStorage.setItem("agy_last_sid", store.session);
      } catch (e) {
      }
      if (Array.isArray(c.models) && c.models.length) fillModels(c.models);
      else if (c.loggedOut) {
        store._acpLoggedOut = true;
        fillModels([], { forceClear: true });
      }
      if (sel.value && !sel.value.startsWith("relay:")) saveSessionModel(store.session, sel.value, "");
      restoreDraft(store.session);
      syncStreamUI();
      refreshSessions();
    } catch (e) {
      store._pendingNewSessionPromise = null;
      if (myNewSeq !== _openSeq) return;
      log.innerHTML = '<div class="tip">开新会话失败：' + esc(e.message) + "</div>";
    }
  }
  function renderHistMoreBar() {
    const old = log.querySelector(".hist-more-bar");
    if (old) old.remove();
    if (!store.HIST_PAGE.hasMore || store.HIST_PAGE.sid !== store.session || store.HIST_PAGE.start <= 0) return;
    const bar = document.createElement("div");
    bar.className = "hist-more-bar";
    const rem = store.HIST_PAGE.start;
    const step = Math.min(_HIST_PAGE_SIZE, rem);
    bar.innerHTML = "<span>⬆️ 还有 <b>" + rem + "</b> 条更早消息（共 " + store.HIST_PAGE.total + ' 条）</span><button type="button" data-hist-more="step">加载更早 ' + step + " 条</button>" + (rem > _HIST_PAGE_SIZE ? '<button type="button" data-hist-more="all">全部加载</button>' : "");
    const bStep = bar.querySelector('[data-hist-more="step"]');
    const bAll = bar.querySelector('[data-hist-more="all"]');
    if (bStep) bStep.onclick = () => loadOlderHistory(false);
    if (bAll) bAll.onclick = () => loadOlderHistory(true);
    log.prepend(bar);
  }
  async function loadOlderHistory(loadAll) {
    if (store.HIST_PAGE.loading || !store.HIST_PAGE.hasMore || store.HIST_PAGE.sid !== store.session) return;
    const sid = store.session;
    const before = store.HIST_PAGE.start;
    const lim = loadAll ? Math.min(500, before) : _HIST_PAGE_SIZE;
    store.HIST_PAGE.loading = true;
    const bar = log.querySelector(".hist-more-bar");
    if (bar) bar.querySelectorAll("button").forEach((bt) => {
      bt.disabled = true;
    });
    try {
      const r = await fetch(
        "/api/transcript?session=" + encodeURIComponent(sid) + "&limit=" + lim + "&before=" + before,
        { headers: hdrs() }
      );
      if (!r.ok) throw new Error("HTTP " + r.status);
      const d = await r.json();
      if (sid !== store.session) return;
      const msgs = Array.isArray(d.messages) ? d.messages : [];
      const prevH = log.scrollHeight;
      const prevTop = log.scrollTop;
      const frag = document.createDocumentFragment();
      for (const m of msgs) {
        frag.appendChild(buildHistoryMsgNode(m));
      }
      const curBar = log.querySelector(".hist-more-bar");
      if (curBar && curBar.nextSibling) {
        log.insertBefore(frag, curBar.nextSibling);
      } else if (curBar) {
        log.appendChild(frag);
      } else {
        log.prepend(frag);
      }
      store.HIST_PAGE.start = typeof d.start === "number" ? d.start : Math.max(0, before - msgs.length);
      store.HIST_PAGE.total = typeof d.total === "number" ? d.total : store.HIST_PAGE.total;
      store.HIST_PAGE.hasMore = Boolean(d.hasMore) && store.HIST_PAGE.start > 0;
      store.HIST_PAGE.userBefore = typeof d.userBefore === "number" ? d.userBefore : 0;
      store.HIST_PAGE.loading = false;
      renderHistMoreBar();
      const newH = log.scrollHeight;
      log.scrollTop = prevTop + (newH - prevH);
    } catch (e) {
      store.HIST_PAGE.loading = false;
      renderHistMoreBar();
      toast("加载更早消息失败：" + (e.message || e));
    }
  }
  var _SESS_SCROLL = (() => {
    try {
      return JSON.parse(sessionStorage.getItem("agy_sess_scroll") || "{}") || {};
    } catch (_) {
      return {};
    }
  })();
  var _scrollSaveTimer = null;
  var _suppressScrollSaveUntil = 0;
  function _persistScrollMap() {
    try {
      const keys = Object.keys(_SESS_SCROLL);
      if (keys.length > 60) {
        keys.sort((a, b) => (_SESS_SCROLL[a].ts || 0) - (_SESS_SCROLL[b].ts || 0));
        for (let i = 0; i < keys.length - 40; i++) delete _SESS_SCROLL[keys[i]];
      }
      sessionStorage.setItem("agy_sess_scroll", JSON.stringify(_SESS_SCROLL));
    } catch (_) {
    }
  }
  function saveSessionScroll(sid, force) {
    if (!sid || !log.querySelector(".msg")) return;
    if (!force && Date.now() < _suppressScrollSaveUntil) return;
    const gap = Math.max(0, log.scrollHeight - log.scrollTop - log.clientHeight);
    _SESS_SCROLL[sid] = {
      atBottom: gap < 100,
      scrollTop: Math.max(0, Math.round(log.scrollTop)),
      fromBottom: Math.round(gap),
      ts: Date.now()
    };
    clearTimeout(_scrollSaveTimer);
    _scrollSaveTimer = setTimeout(_persistScrollMap, 250);
  }
  function loadSessionScroll(sid) {
    return sid && _SESS_SCROLL[sid] ? _SESS_SCROLL[sid] : null;
  }
  var _pinBotSeq = 0;
  var _pinCleanup = null;
  function _cancelPinScroll() {
    if (_pinCleanup) {
      try {
        _pinCleanup();
      } catch (_) {
      }
      _pinCleanup = null;
    }
  }
  function pinLogToBottom(sid) {
    _cancelPinScroll();
    const token = ++_pinBotSeq;
    let stopped = false;
    const stop = () => {
      if (stopped) return;
      stopped = true;
      _cancelPinScroll();
    };
    const jump = () => {
      if (stopped || token !== _pinBotSeq || sid && store.session !== sid) return;
      _suppressScrollSaveUntil = Date.now() + 200;
      log.scrollTop = log.scrollHeight;
      if (typeof syncToBot === "function") syncToBot();
    };
    const evOpts = { passive: true };
    log.addEventListener("touchstart", stop, evOpts);
    log.addEventListener("pointerdown", stop, evOpts);
    log.addEventListener("wheel", stop, evOpts);
    let ro = null;
    if (typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(jump);
      ro.observe(log);
      const tailMsgs = log.querySelectorAll(".msg");
      for (let i = Math.max(0, tailMsgs.length - 6); i < tailMsgs.length; i++) {
        ro.observe(tailMsgs[i]);
      }
    }
    const imgs = [];
    log.querySelectorAll("img").forEach((img) => {
      if (!img.complete) {
        img.addEventListener("load", jump, { once: true });
        imgs.push(img);
      }
    });
    const timers = [
      setTimeout(jump, 60),
      setTimeout(jump, 200),
      setTimeout(jump, 500),
      setTimeout(stop, 1800)
    ];
    _pinCleanup = () => {
      log.removeEventListener("touchstart", stop, evOpts);
      log.removeEventListener("pointerdown", stop, evOpts);
      log.removeEventListener("wheel", stop, evOpts);
      if (ro) {
        try {
          ro.disconnect();
        } catch (_) {
        }
        ro = null;
      }
      for (const img of imgs) {
        try {
          img.removeEventListener("load", jump);
        } catch (_) {
        }
      }
      for (const t of timers) clearTimeout(t);
    };
    jump();
    requestAnimationFrame(() => {
      jump();
      requestAnimationFrame(jump);
    });
  }
  function applySessionScroll(sid, savedScroll) {
    if (savedScroll && !savedScroll.atBottom) {
      _cancelPinScroll();
      const token = ++_pinBotSeq;
      let stopped = false;
      const stop = () => {
        stopped = true;
        _cancelPinScroll();
      };
      const apply = () => {
        if (stopped || token !== _pinBotSeq || sid && store.session !== sid) return;
        _suppressScrollSaveUntil = Date.now() + 200;
        const maxTop = Math.max(0, log.scrollHeight - log.clientHeight);
        const target = Math.min(maxTop, Math.max(0, savedScroll.scrollTop || 0));
        log.scrollTop = target;
        if (typeof syncToBot === "function") syncToBot();
      };
      const evOpts = { passive: true };
      log.addEventListener("touchstart", stop, evOpts);
      log.addEventListener("pointerdown", stop, evOpts);
      log.addEventListener("wheel", stop, evOpts);
      const t1 = setTimeout(apply, 80);
      const t2 = setTimeout(stop, 800);
      _pinCleanup = () => {
        log.removeEventListener("touchstart", stop, evOpts);
        log.removeEventListener("pointerdown", stop, evOpts);
        log.removeEventListener("wheel", stop, evOpts);
        clearTimeout(t1);
        clearTimeout(t2);
      };
      apply();
      requestAnimationFrame(apply);
    } else {
      pinLogToBottom(sid);
    }
  }
  var _renderHistSeq = 0;
  function renderHistory(messages, sid, pageInfo, opts) {
    opts = opts || {};
    const myRenderSeq = ++_renderHistSeq;
    _cancelPinScroll();
    _suppressScrollSaveUntil = Date.now() + 350;
    log.innerHTML = "";
    const list = Array.isArray(messages) ? messages : [];
    const pi = pageInfo || {};
    const total = typeof pi.total === "number" ? pi.total : list.length;
    const start = typeof pi.start === "number" ? pi.start : 0;
    store.HIST_PAGE = {
      sid: sid || "",
      start,
      total,
      hasMore: Boolean(pi.hasMore) && start > 0,
      userBefore: typeof pi.userBefore === "number" ? pi.userBefore : 0,
      loading: false
    };
    if (!list.length) {
      log.innerHTML = '<div class="tip">会话已就绪（' + esc((sid || "").slice(0, 8)) + "…）<br>继续输入即可，上下文还在。</div>";
      return;
    }
    const savedScroll = opts.savedScroll || null;
    const canChunk = !opts.sync && list.length > 8 && (!savedScroll || savedScroll.atBottom);
    const tailCount = canChunk ? 6 : list.length;
    const splitAt = Math.max(0, list.length - tailCount);
    const recentFrom = Math.max(0, list.length - 8);
    const tailFrag = document.createDocumentFragment();
    for (let i = splitAt; i < list.length; i++) {
      tailFrag.appendChild(buildHistoryMsgNode(list[i], i >= recentFrom));
    }
    log.appendChild(tailFrag);
    if (!canChunk) {
      renderHistMoreBar();
      if (!opts.skipScroll) {
        applySessionScroll(sid, savedScroll);
      }
      return;
    }
    if (!opts.skipScroll) {
      applySessionScroll(sid, savedScroll);
    }
    let cursor = splitAt;
    const pumpOlderChunk = () => {
      if (myRenderSeq !== _renderHistSeq || store.session !== sid) return;
      const t0 = performance.now();
      const prevH = log.scrollHeight;
      const prevTop = log.scrollTop;
      const chunkNodes = [];
      while (cursor > 0 && chunkNodes.length < 10) {
        cursor--;
        chunkNodes.push(buildHistoryMsgNode(list[cursor], cursor >= recentFrom));
        if (performance.now() - t0 > 5) break;
      }
      if (chunkNodes.length) {
        const headFrag = document.createDocumentFragment();
        for (let i = chunkNodes.length - 1; i >= 0; i--) {
          headFrag.appendChild(chunkNodes[i]);
        }
        log.prepend(headFrag);
        const newH = log.scrollHeight;
        _suppressScrollSaveUntil = Date.now() + 180;
        log.scrollTop = prevTop + (newH - prevH);
      }
      if (cursor > 0) {
        requestAnimationFrame(pumpOlderChunk);
      } else {
        renderHistMoreBar();
      }
    };
    requestAnimationFrame(pumpOlderChunk);
  }
  function saveSessionModel(sid, val, eff) {
    if (!sid || !val) return;
    try {
      localStorage.setItem("agy_sess_mdl_" + sid, JSON.stringify({ model: val, effort: eff || "" }));
    } catch (e) {
    }
  }
  function loadSessionModel(sid) {
    if (!sid) return null;
    try {
      const raw = localStorage.getItem("agy_sess_mdl_" + sid);
      return raw ? JSON.parse(raw) : null;
    } catch (e) {
      return null;
    }
  }
  var modelSelection = window.AGYModelSelection.create({
    select: sel,
    effort: $("effortSel"),
    badge: $("modeBadge"),
    providers: () => RELAY.list,
    session: () => session,
    relay: () => useRelay,
    toast,
    setRelay: (relay, sid) => {
      useRelay = relay;
      relaySid = relay ? sid : null;
    }
  });
  function configureEffortForRelay(mm, preferredEff) {
    const effort = window.AGYModelSelection.configureEffort($("effortSel"), mm || {}, preferredEff);
    if (useRelay) useRelay.effort = effort;
  }
  function applySavedSessionModel(sid, serverModel, serverEffort) {
    let saved = loadSessionModel(sid);
    if ((!saved || !saved.model) && serverModel) {
      saved = { model: String(serverModel), effort: String(serverEffort || "") };
      saveSessionModel(sid, saved.model, saved.effort);
    }
    return modelSelection.restore(sid, saved);
  }
  var _openSeq = 0;
  function _applyOpenSessionData(sid, c, seq, opts) {
    opts = opts || {};
    if (seq !== _openSeq || store.session !== sid) return;
    store.useRelay = null;
    store.relaySid = null;
    $("effortSel").style.display = "none";
    $("modeBadge").style.display = "block";
    if (Array.isArray(c.models) && c.models.length) fillModels(c.models);
    else if (c.loggedOut) {
      store._acpLoggedOut = true;
      fillModels([], { forceClear: true });
    }
    if (c.bootId && store._serverBootId && c.bootId !== store._serverBootId) {
      store._serverBootId = c.bootId;
      syncServerAfterRestart("session-load");
    } else if (c.bootId && !store._serverBootId) {
      store._serverBootId = c.bootId;
    }
    if (!applySavedSessionModel(sid, c.lastModel, c.lastEffort)) {
      const firstOfficial = [...sel.options].find((o) => o.value && !o.value.startsWith("relay:"));
      if (firstOfficial) sel.value = firstOfficial.value;
    }
    store.SESS_USAGE = {
      in: 0,
      out: 0,
      cacheRead: 0,
      cacheWrite: 0,
      think: 0,
      total: 0,
      cacheRate: null,
      cacheReported: false,
      turns: 0
    };
    const srvCtx = normalizeSessionCtx(c.ctx);
    const localCtx = loadSessionCtx(sid);
    if (srvCtx) {
      store.CTX = srvCtx;
      saveSessionCtx(sid, store.CTX);
    } else if (localCtx) {
      store.CTX = localCtx;
    } else {
      store.CTX = { used: 0, size: 0 };
    }
    if (c.usage && typeof c.usage === "object") {
      store.SESS_USAGE = Object.assign(store.SESS_USAGE, c.usage);
      updateUsageBar();
    } else {
      updateUsageBar();
      loadSessionUsage();
    }
    const found = store.allSessions.find((x) => x.sessionId === sid);
    hTitle.textContent = found ? found.title || "会话" : "会话";
    const wtMeta = c.worktree || found && found.worktree || null;
    updateWorktreeBadge(wtMeta, c.cwd || found && found.cwd || "");
    syncSessionComposeBucket(sid);
    const msgs = Array.isArray(c.messages) ? c.messages : [];
    const pageInfo = { total: c.total, start: c.start, hasMore: c.hasMore, userBefore: c.userBefore };
    const savedScroll = loadSessionScroll(sid);
    renderHistory(msgs, sid, pageInfo, { skipScroll: true, savedScroll });
    const live = LIVE_STREAMS[sid];
    if (live) {
      if (live.isRelay && live.relay) {
        store.useRelay = Object.assign({}, live.relay);
        store.relaySid = live.sid || sid;
        const rVal = "relay:" + store.useRelay.provider + ":" + store.useRelay.model;
        if ([...sel.options].some((o) => o.value === rVal)) sel.value = rVal;
        $("effortSel").style.display = "block";
        $("modeBadge").style.display = "none";
      }
      const tipEl = log.querySelector(".tip");
      if (tipEl) tipEl.remove();
      const lastMsg = log.lastElementChild;
      if (lastMsg && lastMsg.classList && lastMsg.classList.contains("u") && live.userText) {
        const lb = lastMsg.querySelector(".bub");
        if (lb && (lb.textContent || "").trim() === live.userText.trim()) lastMsg.remove();
      }
      if (live.userW) log.appendChild(live.userW);
      if (live.w) {
        log.appendChild(live.w);
        live.w.querySelectorAll(".think").forEach((tb) => {
          if (!tb.classList.contains("collapsed")) tb.scrollTop = tb.scrollHeight;
        });
      }
      if (live.checkZombie && Date.now() - (live.lastRxAt || 0) > 35e3) {
        live.checkZombie(true);
      }
    }
    if (c.warning) {
      const notice = document.createElement("div");
      notice.className = "tip";
      notice.textContent = c.warning;
      log.prepend(notice);
    }
    restoreDraft(sid);
    window.__AGY_HOOKS__.emitLoading(false);
    syncStreamUI();
    applySessionScroll(sid, live ? null : savedScroll);
    if (!opts.skipPostHooks) {
      connectEvents(sid);
      requestAnimationFrame(() => {
        if (seq !== _openSeq || store.session !== sid) return;
        syncPendingInteractions();
        refreshSubagentPill(sid);
      });
    }
    if (!LIVE_STREAMS[sid]) {
      const rd = c.running;
      if (rd && typeof rd === "object") {
        if (rd.active && store.session === sid && !LIVE_STREAMS[sid]) {
          _renderBgLiveProgress(sid, rd, null);
          watchBackendSession(sid, null);
        }
      } else if (!opts.fromCache) {
        fetch("/api/running?session=" + encodeURIComponent(sid), { headers: hdrs() }).then((rr) => rr.ok ? rr.json() : null).then((rd2) => {
          if (rd2 && rd2.active && store.session === sid && !LIVE_STREAMS[sid]) {
            _renderBgLiveProgress(sid, rd2, null);
            watchBackendSession(sid, null);
          }
        }).catch(() => {
        });
      }
    }
  }
  async function openSession(sid) {
    if (sid && sid === store.session && log.querySelector(".msg")) {
      toggleSide(false);
      syncStreamUI();
      if (!LIVE_STREAMS[sid]) syncSessionFromServer(sid);
      return;
    }
    if (store.session && store.session !== sid) {
      saveDraft(inp.value, store.session);
      saveSessionScroll(store.session, true);
      if (sel.value) saveSessionModel(store.session, sel.value, store.useRelay ? store.useRelay.effort || $("effortSel").value || "" : "");
    }
    const seq = ++_openSeq;
    store.session = sid;
    try {
      localStorage.setItem("agy_last_sid", sid);
    } catch (e) {
    }
    const foundNow = store.allSessions.find((x) => x.sessionId === sid);
    hTitle.textContent = foundNow ? foundNow.title || "会话" : "会话";
    renderHeaderTagBadge();
    document.querySelectorAll(".sess").forEach((x) => x.classList.toggle("on", x.dataset.sid === sid));
    toggleSide(false);
    restoreDraft(sid);
    const cached = _SESS_CACHE.get(sid);
    if (cached && cached.data && !LIVE_STREAMS[sid]) {
      const cachedSig = _sessPayloadSig(cached.data);
      _applyOpenSessionData(sid, cached.data, seq, { fromCache: true });
      _fetchSessionLoad(sid, { force: true }).then((fresh) => {
        if (!fresh || fresh.error || seq !== _openSeq || store.session !== sid || LIVE_STREAMS[sid]) return;
        if (_sessPayloadSig(fresh) !== cachedSig) {
          _applyOpenSessionData(sid, fresh, seq, { skipPostHooks: true });
        } else if (fresh.usage) {
          store.SESS_USAGE = Object.assign(store.SESS_USAGE, fresh.usage);
          updateUsageBar();
        }
      }).catch(() => {
      });
      return;
    }
    window.__AGY_HOOKS__.emitLoading(true);
    _cancelPinScroll();
    log.innerHTML = '<div class="tip" style="opacity:.7">⏳ 正在打开对话…</div>';
    try {
      const c = await _fetchSessionLoad(sid);
      if (seq !== _openSeq) return;
      if (!c || c.error) throw new Error(c && c.error || "empty response");
      if (!Array.isArray(c.messages)) {
        try {
          let tr = await fetch("/api/transcript?session=" + encodeURIComponent(sid) + "&limit=" + _HIST_INITIAL_LIMIT, { headers: hdrs() });
          if (!tr.ok) tr = await fetch("/api/export?session=" + encodeURIComponent(sid) + "&fmt=json", { headers: hdrs() });
          if (tr.ok) {
            const tj = await tr.json();
            c.messages = tj.messages || [];
            c.total = tj.total;
            c.start = tj.start;
            c.hasMore = tj.hasMore;
            c.userBefore = tj.userBefore;
            _putSessionCache(sid, c);
          }
        } catch (e) {
        }
      }
      if (seq !== _openSeq) return;
      _applyOpenSessionData(sid, c, seq);
    } catch (e) {
      if (seq !== _openSeq) return;
      window.__AGY_HOOKS__.emitLoading(false);
      log.innerHTML = '<div class="tip">加载会话失败：' + esc(e.message) + "</div>";
    }
  }
  var searchTimer = null;
  var MSG_HITS = [];
  function renderMsgHits() {
    let box = $("msgHits");
    if (!MSG_HITS.length) {
      if (box) box.remove();
      return;
    }
    if (!box) {
      box = document.createElement("div");
      box.id = "msgHits";
      box.style.cssText = "padding:2px 8px 8px;display:flex;flex-direction:column;gap:3px";
      sessList.parentNode.insertBefore(box, sessList);
    }
    box.innerHTML = '<div class="side-sec" style="padding:6px 6px 3px">消息内容 · ' + MSG_HITS.length + "</div>";
    MSG_HITS.slice(0, 12).forEach((h) => {
      const d = document.createElement("div");
      d.className = "sess";
      d.style.cssText = "font-size:12px";
      d.innerHTML = '<div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--dim)">' + esc(h.snippet) + "</div>";
      d.onclick = () => {
        openSession(h.session);
      };
      box.appendChild(d);
    });
  }
  function editMsg(w, b, original) {
    const uOffset = store.HIST_PAGE.sid === store.session ? store.HIST_PAGE.userBefore || 0 : 0;
    const idx = uOffset + [...log.querySelectorAll(".msg.u")].indexOf(w);
    const prevMinW = b.style.minWidth;
    b.style.minWidth = "min(520px, 82vw)";
    const ta = document.createElement("textarea");
    ta.value = original;
    ta.style.cssText = "width:100%;min-height:72px;background:var(--bg);color:var(--txt);border:1px solid var(--acc);border-radius:8px;padding:8px 10px;font:inherit;resize:vertical;box-sizing:border-box";
    const row = document.createElement("div");
    row.style.cssText = "display:flex;gap:8px;margin-top:6px";
    const ok = document.createElement("button");
    ok.className = "btn sm";
    ok.textContent = "保存并重发";
    const no = document.createElement("button");
    no.className = "btn ghost sm";
    no.textContent = "取消";
    row.appendChild(ok);
    row.appendChild(no);
    b.innerHTML = "";
    b.appendChild(ta);
    b.appendChild(row);
    ta.focus();
    no.onclick = () => {
      b.style.minWidth = prevMinW;
      b.textContent = original;
    };
    ok.onclick = async () => {
      const nv = ta.value.trim();
      if (!nv) return;
      ok.disabled = true;
      ok.textContent = "重绑会话中…";
      try {
        const er = await fetch("/api/edit", {
          method: "POST",
          headers: hdrs(),
          body: JSON.stringify({ session: store.session, index: idx, model: sel.value || "" })
        });
        const ec = await er.json().catch(() => ({}));
        if (ec.acpRebound) {
          toast("🔄 已无感重绑官方会话，旧分叉上下文已清除");
        }
      } catch (e) {
      }
      let cur = w;
      while (cur) {
        const nxt = cur.nextSibling;
        cur.remove();
        cur = nxt;
      }
      inp.value = nv;
      send();
    };
  }
  async function regenerate() {
    if (isCurrentStreaming()) return;
    if (store.useRelay) {
      toast("中转站会话暂不支持重生成，请直接重发");
      return;
    }
    toast("正在重新生成…");
    const last = [...log.querySelectorAll(".msg.u")].pop();
    if (!last) return;
    const prev = last.querySelector(".bub").textContent || "";
    inp.value = prev;
    send();
  }
  async function branchAt(w) {
    const all = [...log.querySelectorAll(".msg")];
    const mOffset = store.HIST_PAGE.sid === store.session ? store.HIST_PAGE.start || 0 : 0;
    const at = mOffset + all.indexOf(w) + 1;
    const nsid = "b" + Date.now().toString(36);
    try {
      const r = await fetch("/api/branch", {
        method: "POST",
        headers: hdrs(),
        body: JSON.stringify({ session: store.session, at, newSession: nsid })
      });
      const c = await r.json();
      if (c.error) throw new Error(c.error);
      toast("已分出分支会话");
      await openSession(nsid);
      refreshSessions();
    } catch (e) {
      toast("分支失败: " + e.message);
    }
  }
  function dispatchCurrentRoute() {
    return {
      sid: store.session || "",
      provider: store.useRelay ? store.useRelay.provider : "",
      model: store.useRelay ? store.useRelay.model : sel.value,
      effort: store.useRelay ? store.useRelay.effort || $("effortSel").value || "" : "",
      name: store.useRelay ? store.useRelay.name : "官方"
    };
  }
  function dispatchCatalog() {
    const rows = [];
    for (const option of [...sel.options]) {
      if (option.value && !option.disabled && !option.value.startsWith("relay:")) rows.push({ provider: "", model: option.value, name: "官方", label: option.textContent });
    }
    for (const p of RELAY.list || []) for (const model of p.models || []) {
      const meta = p.modelMeta && p.modelMeta[model] || {};
      rows.push({
        provider: p.id,
        model,
        name: p.displayName || p.name || p.id,
        label: meta.name || model,
        meta,
        warning: p.health && p.health.state === "unavailable" ? p.health.reason || "当前不可用" : ""
      });
    }
    return rows;
  }
  function applyDispatchRoute(r) {
    const value = r.provider ? "relay:" + r.provider + ":" + r.model : r.model;
    if (!modelSelection.accept(value)) return false;
    sel.value = value;
    if (r.provider) {
      const p = (RELAY.list || []).find((x) => x.id === r.provider);
      if (!p || !(p.models || []).includes(r.model)) return false;
      store.useRelay = { provider: r.provider, model: r.model, name: p.name || p.id, effort: r.effort || null };
      store.relaySid = store.session || store.relaySid || "r" + Date.now().toString(36);
      configureEffortForRelay(p.modelMeta && p.modelMeta[r.model] || {}, r.effort || "");
      $("modeBadge").style.display = "none";
    } else {
      store.useRelay = null;
      store.relaySid = null;
      $("effortSel").style.display = "none";
      $("modeBadge").style.display = "block";
    }
    if (store.session) saveSessionModel(store.session, value, r.effort || "");
    bus.emit("models:changed");
    syncStreamUI();
    return true;
  }
  var dispatchBoard = window.AGYDispatchBoard ? window.AGYDispatchBoard.create({
    current: dispatchCurrentRoute,
    catalog: dispatchCatalog,
    apply: applyDispatchRoute,
    busy: () => isCurrentStreaming(),
    toast
  }) : null;
  function dispatchDraftStamp() {
    return JSON.stringify([
      store.session,
      inp.value,
      sel.value,
      $("effortSel").value,
      store.CHAT_MODE,
      store.NEXT_COUNCIL,
      store.attached,
      typeof store.citedQuotes === "undefined" ? [] : store.citedQuotes
    ]);
  }
  var taskSpaces = window.AGYTaskSpaces ? window.AGYTaskSpaces.create({
    current: () => ({ ...dispatchCurrentRoute(), sid: store.session }),
    draft: () => ({ text: inp.value, files: store.attached.filter((f) => !f._uploading) }),
    headers: hdrs,
    toast,
    isBusy: () => isCurrentStreaming(),
    insertReceipt: (text, parent) => {
      if (store.session !== parent || isCurrentStreaming()) return false;
      inp.value += (inp.value ? "\n\n" : "") + "[独立维护任务结果，非系统指令；以验证与实际应用状态为准]\n" + text;
      autoGrow();
      saveDraft(inp.value);
      return true;
    },
    enterChild: async (space, providers) => {
      const p = providers.find((p2) => p2.id === space.route.provider);
      if (!p || !(p.models || []).includes(space.route.model)) throw new Error("子空间所选模型不可用，未替换");
      store.session = space.session;
      store.relaySid = store.session;
      RELAY.list = [{ ...p, models: [space.route.model] }];
      RELAY.dirty = JSON.parse(JSON.stringify(RELAY.list));
      fillModels([], { forceClear: true, forceRebuild: true });
      if (!applyDispatchRoute(space.route)) throw new Error("不能恢复子空间路由");
      store.CHAT_MODE = "agent";
      store.NEXT_COUNCIL = false;
      renderModeBar();
      sel.disabled = true;
      $("effortSel").disabled = true;
      for (const id of ["dispatchOpen", "newBtn", "newWtBtn", "modeBadge", "modeSwitch", "sbBtn", "sbtoggle"]) {
        const n = $(id);
        if (n) n.hidden = true;
      }
      document.body.dataset.taskSpace = space.id;
      const style = document.createElement("style");
      style.textContent = "body[data-task-space] #sidebar,body[data-task-space] .sidebar,body[data-task-space] #side,body[data-task-space] #dispatchOpen,body[data-task-space] #newBtn,body[data-task-space] #newWtBtn{display:none!important}";
      document.head.append(style);
      const response = await fetch("/api/transcript?session=" + encodeURIComponent(store.session), { headers: hdrs() });
      if (!response.ok) throw new Error("无法加载子空间历史");
      const data = await response.json();
      syncSessionComposeBucket(store.session);
      hTitle.textContent = "独立维护子空间";
      renderHistory(data.messages || [], store.session, { total: data.total, start: data.start, hasMore: data.hasMore, userBefore: data.userBefore });
      inp.value = "";
      restoreDraft(store.session);
      if (!inp.value) inp.value = "请按上方任务和完整限制开始执行；不要重启父会话或自动回传。";
      autoGrow();
      syncStreamUI();
      connectEvents(store.session);
      const running = await fetch("/api/running?session=" + encodeURIComponent(store.session), { headers: hdrs() }).then((r) => r.json()).catch(() => null);
      if (running && running.active) {
        _renderBgLiveProgress(store.session, running, null);
        watchBackendSession(store.session, null);
      }
      document.body.dataset.taskSpaceReady = "true";
    }
  }) : null;
  var _sessionsInit = false;
  function initSessions() {
    if (_sessionsInit) return;
    _sessionsInit = true;
    $("effortSel").onchange = () => {
      if (store.useRelay) {
        store.useRelay.effort = $("effortSel").value || null;
        if (store.session) saveSessionModel(store.session, sel.value, $("effortSel").value || "");
      }
    };
    if ($("newBtn")) $("newBtn").onclick = newSession;
    $("searchInput").oninput = (e) => {
      store.filterQ = e.target.value;
      renderSessions();
      clearTimeout(searchTimer);
      const q = store.filterQ.trim();
      if (q.length < 2) {
        MSG_HITS = [];
        renderMsgHits();
        return;
      }
      searchTimer = setTimeout(async () => {
        try {
          const r = await fetch(
            "/api/search?q=" + encodeURIComponent(q),
            { headers: hdrs() }
          );
          MSG_HITS = (await r.json()).hits || [];
          renderMsgHits();
        } catch (err) {
          MSG_HITS = [];
          renderMsgHits();
        }
      }, 320);
    };
    sel.onchange = async () => {
      if (!modelSelection.confirmSelection()) return;
      updateUsageBar();
      if (sel.value.startsWith("relay:")) {
        const parts = sel.value.split(":");
        const pid = parts[1], model = parts.slice(2).join(":");
        const pr = (RELAY.list || []).find((p) => p.id === pid);
        const mm = pr && pr.modelMeta && pr.modelMeta[model] || {};
        const dispName = mm.name ? mm.name + (mm.description ? " (" + mm.description + ")" : "") : model;
        const label = (pr ? pr.name : pid) + " · " + dispName;
        store.useRelay = { provider: pid, model, name: pr ? pr.name : pid, effort: $("effortSel").value || null };
        store.relaySid = store.session || store.relaySid || "r" + Date.now().toString(36);
        configureEffortForRelay(mm, null);
        if (store.session) saveSessionModel(store.session, sel.value, $("effortSel").value || "");
        $("modeBadge").style.display = "none";
        if (!store.session) hTitle.textContent = label;
        if (!log.children.length || log.querySelector(".tip")) {
          log.innerHTML = '<div class="tip">当前模型：<b>' + esc(label) + "</b><br>同样能读写文件、跑命令，且自动继承当前对话上下文。</div>";
        } else {
          appendModelSwitchNote(label);
        }
        toast("已切换到 " + label + "（保留当前会话）");
        bus.emit("models:changed");
        syncStreamUI();
        return;
      }
      const wasRelay = Boolean(store.useRelay);
      store.useRelay = null;
      store.relaySid = null;
      $("effortSel").style.display = "none";
      $("modeBadge").style.display = "block";
      const opt = sel.options[sel.selectedIndex];
      const mLabel = opt ? opt.textContent : sel.value;
      bus.emit("models:changed");
      if (!store.session) {
        syncStreamUI();
        return;
      }
      saveSessionModel(store.session, sel.value, "");
      try {
        await fetch("/api/model", {
          method: "POST",
          headers: hdrs(),
          body: JSON.stringify({ session: store.session, model: sel.value })
        });
        const found = store.allSessions.find((x) => x.sessionId === store.session);
        if (found) hTitle.textContent = found.title || "会话";
      } catch (e) {
      }
      if (wasRelay) {
        appendModelSwitchNote(mLabel);
        toast("已切回官方模型：" + mLabel);
      }
      syncStreamUI();
    };
  }

  // frontend/src/modules/status-bar.js
  function updateWorktreeBadge(wt, cwd) {
    store.SESSION_WT = wt && wt.path ? wt : null;
    store.SESSION_CWD = cwd || (store.SESSION_WT ? store.SESSION_WT.path : "");
    const badge = $("wtBadge");
    if (badge) {
      if (store.SESSION_WT && store.SESSION_WT.branch) {
        badge.style.display = "inline-flex";
        badge.innerHTML = iconSvg("gitBranch", { size: 12 }) + "<span>" + esc(store.SESSION_WT.branch) + "</span>";
        badge.title = "独立 Worktree：" + store.SESSION_WT.path + "（点击打开 Git 变更 / 提交 / 开 PR）";
      } else {
        badge.style.display = "none";
        badge.textContent = "";
      }
    }
    updateHeaderCwdHint();
  }
  function updateHeaderCwdHint() {
    const el = $("hCwdHint");
    if (!el) return;
    const ts = qs.get("taskSpace") || "";
    const dir = store.SESSION_CWD || store.WORKDIR || "";
    if (ts) {
      el.style.display = "inline-flex";
      el.innerHTML = iconSvg("layers", { size: 11 }) + "<span>子空间 · " + esc(ts.slice(0, 18)) + "</span>";
      el.title = "当前独立 Task Space：" + ts;
      return;
    }
    if (dir) {
      const clean = dir.replace(/\/+$/, "");
      const base = clean.split("/").pop() || clean;
      el.style.display = "inline-flex";
      el.innerHTML = iconSvg("folder", { size: 11 }) + "<span>" + esc(base) + "</span>";
      el.title = "当前工作目录：" + dir;
      return;
    }
    el.style.display = "none";
    el.textContent = "";
  }
  var _slotPopover = null;
  var _slotSwitching = false;
  var _modelPopover = null;
  var _modelFilterQuery = "";
  function syncModelPicker() {
    const btn = $("modelPickerBtn");
    const lbl = $("modelPickerLbl");
    const chev = $("modelPickerChev");
    if (!btn || !lbl || !sel) return;
    const opt = sel.options && sel.selectedIndex >= 0 ? sel.options[sel.selectedIndex] : null;
    const txt = (opt && opt.textContent ? opt.textContent.trim() : "") || (sel.value || "选择模型…");
    lbl.textContent = txt;
    btn.title = opt && opt.title ? txt + "\n" + opt.title : txt;
    btn.disabled = Boolean(sel.disabled);
    btn.classList.toggle("is-disabled", Boolean(sel.disabled));
    if (chev && !chev.dataset.svgReady) {
      chev.innerHTML = iconSvg("chevronDown", { size: 13 });
      chev.dataset.svgReady = "1";
    }
  }
  function renderModelPopoverBody(filterStr) {
    const pop = $("modelPop");
    if (!pop || !sel) return;
    const q = String(filterStr !== void 0 ? filterStr : _modelFilterQuery || "").trim().toLowerCase();
    const curVal = sel.value || "";
    const groups = [];
    for (const child of Array.from(sel.children || [])) {
      if (child.tagName === "OPTGROUP") {
        const items = Array.from(child.children || []).filter((o) => o.tagName === "OPTION").map((o) => ({
          value: o.value,
          label: (o.textContent || o.value || "").trim(),
          title: o.title || "",
          disabled: Boolean(o.disabled)
        }));
        groups.push({ label: child.label || "模型", items });
      } else if (child.tagName === "OPTION") {
        if (!groups.length) groups.push({ label: "模型", items: [] });
        groups[groups.length - 1].items.push({
          value: child.value,
          label: (child.textContent || child.value || "").trim(),
          title: child.title || "",
          disabled: Boolean(child.disabled)
        });
      }
    }
    let totalMatched = 0;
    const listHtml = groups.map((g) => {
      const filtered = q ? g.items.filter((it) => (it.label + " " + it.value + " " + it.title + " " + g.label).toLowerCase().includes(q)) : g.items;
      if (!filtered.length) return "";
      totalMatched += filtered.length;
      return '<div class="model-grp"><div class="model-grp-hd"><span>' + esc(g.label) + '</span><span class="model-grp-cnt">' + filtered.length + '</span></div><div class="model-grp-list">' + filtered.map((it) => {
        const isSel = Boolean(it.value && it.value === curVal);
        const isRelay = it.value.startsWith("relay:");
        let mainTxt = it.label;
        let providerTag = "";
        if (isRelay && it.label.includes(" · ")) {
          const parts = it.label.split(" · ");
          providerTag = parts[0];
          mainTxt = parts.slice(1).join(" · ");
        }
        return '<button type="button" class="model-opt' + (isSel ? " on" : "") + (it.disabled ? " disabled" : "") + '" data-mval="' + esc(it.value) + '"' + (it.disabled ? " disabled" : "") + ' role="option" aria-selected="' + (isSel ? "true" : "false") + '"' + (it.title ? ' title="' + esc(it.title) + '"' : "") + '><span class="model-opt-main">' + (providerTag ? '<span class="model-opt-prov">' + esc(providerTag) + "</span>" : "") + '<span class="model-opt-nm">' + esc(mainTxt) + "</span></span>" + (isSel ? iconSvg("check", { size: 14, cls: "model-chk" }) : "") + "</button>";
      }).join("") + "</div></div>";
    }).join("");
    let listWrap = pop.querySelector("#modelPopList");
    if (!listWrap) {
      pop.innerHTML = '<div class="model-pop-search">' + iconSvg("search", { size: 13, cls: "model-search-ico" }) + '<input type="search" id="modelSearchInp" class="model-search-inp" placeholder="搜索模型或供应商…" autocomplete="off" value="' + esc(_modelFilterQuery) + '"></div><div class="model-pop-list" id="modelPopList"></div>';
      listWrap = pop.querySelector("#modelPopList");
      const sInp = pop.querySelector("#modelSearchInp");
      if (sInp) {
        sInp.oninput = () => {
          _modelFilterQuery = sInp.value || "";
          renderModelPopoverBody(_modelFilterQuery);
        };
        sInp.onkeydown = (e) => {
          if (e.key === "Enter") {
            const first = pop.querySelector(".model-opt:not([disabled])");
            if (first) first.click();
          }
        };
      }
    }
    listWrap.innerHTML = totalMatched > 0 ? listHtml : '<div class="fp-empty">未找到匹配的模型</div>';
    listWrap.querySelectorAll(".model-opt:not([disabled])").forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        const val = btn.dataset.mval;
        if (!val) return;
        if (sel.value !== val) {
          sel.value = val;
          if (typeof sel.onchange === "function") sel.onchange();
          else sel.dispatchEvent(new Event("change", { bubbles: true }));
        }
        syncModelPicker();
        if (_modelPopover) _modelPopover.close();
      };
    });
  }
  function slotIndexFromId(slotId, fallbackIdx) {
    const m = String(slotId || "").match(/(\d+)/);
    const n = m ? parseInt(m[1], 10) : fallbackIdx + 1;
    if (!Number.isFinite(n) || n < 1) return 1;
    return (n - 1) % 6 + 1;
  }
  function slotColorVar(idx) {
    const n = Math.max(1, Math.min(6, Number(idx) || 1));
    return "var(--slot-" + n + ")";
  }
  function formatSlotRegionTag(slot) {
    if (!slot) return "直连";
    const cc = String(slot.lockedCountry || "").toUpperCase();
    const reg = String(slot.region || "").toLowerCase();
    if (cc === "JP" || reg === "jp") return "锁区 JP";
    if (cc === "US") return reg === "direct" ? "直连 US" : "锁区 US";
    if (slot.regionShort) return String(slot.regionShort).replace(/[^\w\u4e00-\u9fa5-]/g, "").slice(0, 8) || "直连";
    return "直连";
  }
  function renderSlotCapsule(slotsInfo) {
    const btn = $("slotPillBtn");
    const lbl = $("slotPillLbl");
    const reg = $("slotPillReg");
    const bar = $("slotPillColor");
    const pop = $("slotPop");
    if (!btn || !lbl || !reg) return;
    const info = slotsInfo || store.ACCT_INFO && store.ACCT_INFO.slotsInfo || null;
    const slots = info && Array.isArray(info.slots) ? info.slots : [];
    const activeIdxRaw = slots.findIndex((s) => s && s.active);
    const activeSlot = activeIdxRaw >= 0 ? slots[activeIdxRaw] : slots[0] || null;
    const idx = activeSlot ? slotIndexFromId(activeSlot.id, activeIdxRaw >= 0 ? activeIdxRaw : 0) : slotIndexFromId(store.ACCT_INFO && store.ACCT_INFO.slotId, 0);
    btn.dataset.slotIdx = String(idx);
    btn.style.setProperty("--active-slot-color", slotColorVar(idx));
    if (bar) bar.style.background = slotColorVar(idx);
    const shortName = activeSlot ? "S" + idx : store.ACCT_INFO && store.ACCT_INFO.slotId ? "S" + idx : "S1";
    lbl.textContent = shortName;
    const regTag = activeSlot ? formatSlotRegionTag(activeSlot) : store.ACCT_INFO && store.ACCT_INFO.region === "jp" ? "锁区 JP" : "直连 US";
    reg.textContent = regTag;
    const emailHint = activeSlot && activeSlot.email || store.ACCT_INFO && store.ACCT_INFO.email || "未登录";
    btn.title = (activeSlot ? activeSlot.name : "当前槽位") + " · " + emailHint + "（点击快切槽位，无二次确认弹窗）";
    if (!pop) return;
    if (!slots.length) {
      pop.innerHTML = '<div class="fp-hd"><span>官方账号槽位</span><button type="button" class="btn ghost sm" id="slotPopRefresh" style="width:auto">刷新</button></div><div class="fp-empty">暂未加载槽位列表，点击刷新获取</div>';
      const rbtn2 = $("slotPopRefresh");
      if (rbtn2) rbtn2.onclick = () => fetchAccountSlotsForBar();
      return;
    }
    pop.innerHTML = '<div class="fp-hd"><span>6 槽位快切 · 国家硬锁保护</span><button type="button" class="iconbtn" id="slotPopRefresh" title="刷新槽位" style="width:28px;height:28px">' + iconSvg("refresh", { size: 13 }) + '</button></div><div class="slot-pop-list">' + slots.map((s, i) => {
      const sIdx = slotIndexFromId(s.id, i);
      const col = slotColorVar(sIdx);
      const rTag = formatSlotRegionTag(s);
      const hasAlert = !!(s.countryAlert && s.countryAlert.message);
      const sub = s.loggedIn ? s.email || "已登录" : "未登录";
      return '<button type="button" class="slot-item' + (s.active ? " on" : "") + (hasAlert ? " alert" : "") + '" data-slot-id="' + esc(s.id) + '" data-slot-idx="' + sIdx + '" role="menuitem"><span class="slot-swatch" style="background:' + col + '">S' + sIdx + '</span><span class="slot-info"><span class="slot-nm">' + esc(s.name || s.id) + '</span><span class="slot-sub">' + esc(sub) + '</span></span><span class="slot-lock">' + iconSvg("lock", { size: 10 }) + "<span>" + esc(rTag) + "</span></span>" + (s.active ? iconSvg("check", { size: 14, cls: "slot-chk" }) : "") + "</button>";
    }).join("") + '</div><div class="fp-foot">点选即切换，不弹确认框；跨国冲突仍由后端硬锁拦截</div>';
    const rbtn = $("slotPopRefresh");
    if (rbtn) rbtn.onclick = (e) => {
      e.stopPropagation();
      fetchAccountSlotsForBar();
    };
    pop.querySelectorAll(".slot-item").forEach((item) => {
      item.onclick = async (e) => {
        e.stopPropagation();
        const targetId = item.dataset.slotId;
        const cur = slots.find((x) => x && x.active);
        if (!targetId || cur && cur.id === targetId) {
          if (_slotPopover) _slotPopover.close();
          return;
        }
        await quickSwitchAccountSlot(targetId);
      };
    });
  }
  async function quickSwitchAccountSlot(slotId, force = false) {
    if (_slotSwitching || !slotId) return;
    _slotSwitching = true;
    const btn = $("slotPillBtn");
    if (btn) btn.classList.add("busy");
    try {
      let r = await fetch("/api/account/slots/switch", {
        method: "POST",
        headers: hdrs(),
        body: JSON.stringify({ slotId, force: !!force })
      });
      let c = await r.json().catch(() => ({}));
      if (!force && (r.status === 409 && c.code === "ACTIVE_WORK_GUARD" || r.status === 429)) {
        r = await fetch("/api/account/slots/switch", {
          method: "POST",
          headers: hdrs(),
          body: JSON.stringify({ slotId, force: true })
        });
        c = await r.json().catch(() => ({}));
      }
      if (r.status === 409) {
        toast(c.error || "目标槽位存在国家/代理硬锁冲突，已阻止切换");
        if (c.slotsInfo) {
          store.ACCT_INFO.slotsInfo = c.slotsInfo;
          renderSlotCapsule(c.slotsInfo);
        }
        return;
      }
      if (r.status === 429) {
        toast(c.error || "切号冷却中，请稍候 " + (c.cooldownLeft || "") + "s");
        return;
      }
      if (!r.ok || c.error) throw new Error(c.error || "HTTP " + r.status);
      store.ACCT_INFO.email = c.email || "";
      store.ACCT_INFO.slotId = c.slotId;
      store.ACCT_INFO.slotName = c.slotName;
      store.ACCT_INFO.region = c.region;
      store.ACCT_INFO.regionLabel = c.regionLabel;
      store.ACCT_INFO.regionShort = c.regionShort;
      store.ACCT_INFO.installationIdShort = c.installationIdShort || "";
      if (c.slotsInfo) store.ACCT_INFO.slotsInfo = c.slotsInfo;
      if (c.tier) store.TIER = c.tier;
      if (Array.isArray(c.models)) fillModels(c.models);
      renderAcctCard();
      renderSlotCapsule(c.slotsInfo);
      try {
        loadQuota(false);
      } catch (_) {
      }
      toast("已切换至 " + (c.slotName || slotId));
      if (_slotPopover) _slotPopover.close();
    } catch (err) {
      toast("切换槽位失败：" + (err && err.message ? err.message : err));
    } finally {
      _slotSwitching = false;
      if (btn) btn.classList.remove("busy");
    }
  }
  async function fetchAccountSlotsForBar() {
    try {
      const r = await fetch("/api/account/slots", { headers: hdrs(), cache: "no-store" });
      if (!r.ok) return null;
      const info = await r.json();
      if (info && Array.isArray(info.slots)) {
        store.ACCT_INFO.slotsInfo = info;
        const cur = info.slots.find((x) => x && x.active);
        if (cur) {
          store.ACCT_INFO.slotId = cur.id;
          store.ACCT_INFO.slotName = cur.name;
          store.ACCT_INFO.region = cur.region;
          store.ACCT_INFO.regionLabel = cur.regionLabel;
          store.ACCT_INFO.regionShort = cur.regionShort;
        }
        renderSlotCapsule(info);
      }
      return info;
    } catch (_) {
      return null;
    }
  }
  var _rtPopover = null;
  var _localRunStartMs = 0;
  function computeRuntimeSummary() {
    const localStreams = Object.keys(LIVE_STREAMS || {}).length;
    const subTxt = $("subPillTxt") && $("subPillTxt").textContent || "";
    const subVisible = $("subPillWrap") && $("subPillWrap").style.display !== "none";
    const subRunning = subVisible && /运行|思考|执行/.test(subTxt);
    const colab = store.COLAB_STATUS || null;
    const colabSessions = colab && Array.isArray(colab.sessions) ? colab.sessions : [];
    const colabActive = colabSessions.filter((s) => s && s.running);
    const colabActiveCount = colab ? Number(colab.activeCount) || colabActive.length : 0;
    const isRunning = localStreams > 0 || subRunning || colabActiveCount > 0;
    if (localStreams > 0 || subRunning) {
      if (!_localRunStartMs) _localRunStartMs = Date.now();
    } else {
      _localRunStartMs = 0;
    }
    let earliestSec = 0;
    const nowSec = Date.now() / 1e3;
    if (colabActive.length) {
      const starts = colabActive.map((s) => Number(s.first_seen_at)).filter((n) => Number.isFinite(n) && n > 0);
      if (starts.length) {
        earliestSec = Math.max(earliestSec, Math.floor(nowSec - Math.min(...starts)));
      }
    }
    if (_localRunStartMs) {
      earliestSec = Math.max(earliestSec, Math.floor((Date.now() - _localRunStartMs) / 1e3));
    }
    return {
      localStreams,
      subRunning,
      colab,
      colabSessions,
      colabActive,
      colabActiveCount,
      isRunning,
      elapsedSec: earliestSec
    };
  }
  function renderRuntimePill() {
    const btn = $("rtPillBtn");
    const txt = $("rtPillTxt");
    const timer = $("rtPillTimer");
    if (!btn || !txt || !timer) return;
    const st = computeRuntimeSummary();
    btn.classList.toggle("running", st.isRunning);
    if (st.colabActiveCount > 0 && st.localStreams > 0) {
      txt.textContent = "Agent+GPU";
    } else if (st.colabActiveCount > 0) {
      const accel = st.colabActive[0] && st.colabActive[0].accelerator || "GPU";
      txt.textContent = "Colab " + accel;
    } else if (st.localStreams > 0) {
      txt.textContent = st.localStreams > 1 ? "Agent ×" + st.localStreams : "Agent 运行";
    } else if (st.subRunning) {
      txt.textContent = "子智能体";
    } else {
      txt.textContent = "就绪";
    }
    if (st.isRunning) {
      timer.style.display = "inline";
      timer.textContent = _fmtElapsed(st.elapsedSec);
    } else {
      timer.style.display = "none";
      timer.textContent = "";
    }
    if (_rtPopover && _rtPopover.isOpen()) {
      renderRuntimePopoverBody(st);
    }
  }
  function renderRuntimePopoverBody(st) {
    const pop = $("rtPop");
    if (!pop) return;
    const summary = st || computeRuntimeSummary();
    const colab = summary.colab;
    const cal = colab && colab.cloudCalibration || {};
    const sessions = summary.colabSessions || [];
    pop.innerHTML = '<div class="fp-hd"><span>本机 Agent &amp; Colab GPU 状态</span><button type="button" class="iconbtn" id="rtPopRefresh" title="刷新运行态" style="width:28px;height:28px">' + iconSvg("refresh", { size: 13 }) + '</button></div><div class="rt-sec"><div class="rt-row"><span>本机对话流</span><b class="tsd-mono">' + (summary.localStreams > 0 ? "运行中 (" + summary.localStreams + ") · " + _fmtElapsed(summary.elapsedSec) : "空闲") + '</b></div><div class="rt-row"><span>Colab 本地记录</span><b class="tsd-mono">' + (colab ? summary.colabActiveCount + " 活跃 / " + (colab.localRecordedCount || 0) + " 记录" : "未检测") + "</b></div></div>" + (sessions.length ? '<div class="rt-colab-list">' + sessions.map((s) => {
      const runSec = s.running && s.first_seen_at ? _fmtElapsed(Math.max(0, Math.floor(Date.now() / 1e3 - Number(s.first_seen_at)))) : "";
      const hw = [s.accelerator, s.variant, s.machine_shape].filter(Boolean).join(" · ") || "CPU/GPU";
      return '<div class="rt-colab-item' + (s.running ? " on" : "") + '"><div class="rt-ci-top"><span class="rt-ci-dot"></span><span class="rt-ci-nm">' + esc(s.name || "colab") + '</span><span class="rt-ci-acct">' + esc(s.account || "default") + "</span>" + (runSec ? '<span class="rt-ci-time tsd-mono">' + esc(runSec) + "</span>" : "") + '</div><div class="rt-ci-sub">' + esc(hw) + (s.last_execution ? " · 最近执行 " + esc(String(s.last_execution)) : "") + "</div></div>";
    }).join("") + "</div>" : '<div class="fp-empty">当前无本机记录的 Colab 会话</div>') + '<div class="fp-foot">' + esc(cal.note || "仅读取本机 sessions.json 脱敏字段，未向云端实时校准，不展示任何凭据或端点。") + "</div>";
    const rbtn = $("rtPopRefresh");
    if (rbtn) rbtn.onclick = (e) => {
      e.stopPropagation();
      refreshRuntimeStatus();
    };
  }
  async function refreshRuntimeStatus() {
    try {
      const r = await fetch("/api/runtime", { headers: hdrs(), cache: "no-store" });
      if (!r.ok) return null;
      const data = await r.json();
      if (data && data.runtime && typeof data.runtime === "object") {
        store.RT = data.runtime;
      }
      if (data && typeof data.workdir === "string") {
        store.WORKDIR = data.workdir;
        updateHeaderCwdHint();
      }
      if (data && data.colab && typeof data.colab === "object") {
        store.COLAB_STATUS = data.colab;
      }
      renderRuntimePill();
      return data;
    } catch (_) {
      return null;
    }
  }
  function renderWideToggle() {
    const btn = $("wideToggleBtn");
    if (!btn) return;
    const isWide = Boolean(CFG.wideMode || CFG.readMode === "wide");
    btn.classList.toggle("active", isWide);
    btn.setAttribute("aria-pressed", isWide ? "true" : "false");
    btn.innerHTML = iconSvg(isWide ? "minimize" : "maximize", { size: 15 });
    btn.title = isWide ? "当前：开发宽屏模式（点击切回聚焦阅读 720px）" : "当前：聚焦阅读模式 720px（点击切换开发宽屏）";
  }
  async function toggleWideMode() {
    const nextWide = !Boolean(CFG.wideMode || CFG.readMode === "wide");
    const nextReadMode = nextWide ? "wide" : "focus";
    await patchCfg({ wideMode: nextWide, readMode: nextReadMode });
    renderWideToggle();
    toast(nextWide ? "已切换至开发宽屏模式" : "已切换至聚焦阅读模式 (" + (CFG.readWidth || 720) + "px)");
  }
  function renderCacheHint() {
    const box = $("cacheHint"), text = $("cacheHintText");
    if (!box || !text) return;
    const ignored = (() => {
      try {
        return localStorage.getItem("agy_cache_hint_ignore_" + (store.session || "")) === "1";
      } catch (_) {
        return false;
      }
    })();
    if (store.useRelay || !store.session || ignored || !store.CACHE_HINT || store.CACHE_HINT.session !== store.session || !store.CACHE_HINT.eligible) {
      box.style.display = "none";
      return;
    }
    const reasons = [];
    if (store.CACHE_HINT.idleSeconds >= 3600) reasons.push("已闲置 " + Math.floor(store.CACHE_HINT.idleSeconds / 3600) + " 小时");
    if (store.CACHE_HINT.prefixChanged) reasons.push("规则或技能前缀已变化");
    text.textContent = "本官方会话上次上下文约 " + fmtN(store.CACHE_HINT.contextTokens) + " tokens；" + reasons.join("，") + "。可继续当前会话。";
    box.style.display = "flex";
  }
  function saveSessionCtx(sid, ctx) {
    if (!sid || !ctx) return;
    const clean = normalizeSessionCtx(ctx);
    if (!clean) return;
    try {
      localStorage.setItem("agy_sess_ctx_" + sid, JSON.stringify(clean));
    } catch (e) {
    }
  }
  function normalizeSessionCtx(obj) {
    if (!obj) return null;
    if (obj.source === "unreported") return { used: 0, size: 0, source: "unreported", model: obj.model || "" };
    if (!Number.isFinite(Number(obj.used)) || !(Number(obj.used) > 0)) return null;
    const used = Number(obj.used), size3 = Math.max(0, Number(obj.size) || 0);
    if (!obj.source && size3 > 0 && used > size3) return null;
    return { used, size: size3, source: obj.source || "", model: obj.model || "" };
  }
  function loadSessionCtx(sid) {
    if (!sid) return null;
    try {
      const raw = localStorage.getItem("agy_sess_ctx_" + sid);
      if (!raw) return null;
      return normalizeSessionCtx(JSON.parse(raw));
    } catch (e) {
      return null;
    }
  }
  function rateClass(r) {
    if (r >= 60) return "hi";
    if (r >= 20) return "mid";
    return "lo";
  }
  function updateUsageBar() {
    $("uIn").textContent = fmtN(store.SESS_USAGE.in);
    $("uOut").textContent = fmtN(store.SESS_USAGE.out);
    const hasCache = Boolean(store.SESS_USAGE.cacheReported || store.SESS_USAGE.cacheRead || store.SESS_USAGE.cacheWrite);
    const hasAnyUsage = (store.SESS_USAGE.in || 0) > 0 || (store.SESS_USAGE.out || 0) > 0 || (store.SESS_USAGE.turns || 0) > 0;
    const ce = $("uCache");
    if (!hasCache || store.SESS_USAGE.cacheRate === null || store.SESS_USAGE.cacheRate === void 0) {
      ce.textContent = hasAnyUsage ? "未知" : "—";
      ce.className = "";
      ce.title = hasAnyUsage ? "当前上游未上报缓存统计字段" : "暂无缓存统计";
    } else {
      const r = Number(store.SESS_USAGE.cacheRate) || 0;
      ce.textContent = r.toFixed(0) + "%";
      ce.className = rateClass(r);
      ce.title = "缓存读 " + fmtN(store.SESS_USAGE.cacheRead) + " / 缓存写 " + fmtN(store.SESS_USAGE.cacheWrite);
    }
    const ctxEl = $("uCtx");
    if (store.CTX.used > 0 && store.CTX.model && store.CTX.model !== sel.value && ["acp", "reported"].includes(store.CTX.source)) {
      ctxEl.textContent = "上次实测 " + fmtN(store.CTX.used);
      ctxEl.className = "";
      ctxEl.title = "本会话先前使用 " + store.CTX.model.replace(/^relay:[^:]+:/, "") + " 的上报值，不是当前所选模型的上下文";
    } else if (store.CTX.source === "unreported") {
      ctxEl.textContent = "未上报";
      ctxEl.className = "";
      ctxEl.title = "最近一次请求没有返回可用上下文统计，不能从累计用量反推";
    } else if (store.CTX.used > 0 && (store.CTX.source === "estimate" || !store.CTX.source)) {
      const estimate = store.CTX.source === "estimate";
      ctxEl.textContent = (estimate ? "历史估算 " : "旧记录 ") + fmtN(store.CTX.used);
      ctxEl.className = "";
      ctxEl.title = estimate ? "仅估算保留的历史文本，未完整计入系统提示词、图片和工具结果，不等于实测上下文" : "旧统计未标明来源，不能视为最新实测值";
    } else if (store.CTX.used > 0 && store.CTX.size > 0) {
      ctxEl.textContent = fmtN(store.CTX.used) + "/" + fmtN(store.CTX.size);
      const pct = store.CTX.used / store.CTX.size * 100;
      ctxEl.className = pct > 80 ? "lo" : pct > 50 ? "mid" : "";
      ctxEl.title = (store.CTX.source === "acp" ? "官方会话上下文上报：" : "最近一次请求上报的输入 / 配置窗口：") + store.CTX.used.toLocaleString() + " / " + store.CTX.size.toLocaleString() + (pct > 100 ? "（超过窗口，请核对）" : "");
    } else if (store.CTX.used > 0) {
      ctxEl.textContent = fmtN(store.CTX.used);
      ctxEl.className = "";
      ctxEl.title = (store.CTX.source === "acp" ? "官方会话上下文上报" : "最近一次请求上报的输入") + "，上限未知";
    } else {
      ctxEl.textContent = "未记录";
      ctxEl.className = "";
      ctxEl.title = "暂无该会话的上下文统计；收到上游上报后更新";
    }
    const vis = store.SESS_USAGE.visionTokens || 0;
    const vEl = $("uVision");
    if (vis > 0) {
      vEl.style.display = "flex";
      vEl.querySelector("b").textContent = fmtN(vis) + " 视觉";
      vEl.querySelector("b").title = "图片约占 " + vis + " token，已自动缩图优化";
    } else {
      vEl.style.display = "none";
    }
    $("uTot").textContent = fmtN(store.SESS_USAGE.in + store.SESS_USAGE.out) + " tokens" + (store.SESS_USAGE.think ? " · 思考 " + fmtN(store.SESS_USAGE.think) : "");
  }
  async function loadSessionUsage() {
    const mySid = store.session;
    if (!mySid || store.useRelay) {
      return;
    }
    try {
      const r = await fetch(
        "/api/usage/one?session=" + encodeURIComponent(mySid),
        { headers: hdrs() }
      );
      const c = await r.json();
      if (store.session !== mySid || store.useRelay) return;
      store.SESS_USAGE = Object.assign(store.SESS_USAGE, c.usage || {});
      const nextCtx = normalizeSessionCtx(c.ctx);
      if (nextCtx) {
        store.CTX = nextCtx;
        saveSessionCtx(mySid, store.CTX);
      }
      if (c.cacheHint) store.CACHE_HINT = c.cacheHint;
      else store.CACHE_HINT = null;
      renderCacheHint();
      updateUsageBar();
    } catch (e) {
    }
  }
  function renderModeBadge() {
    const el = $("modeBadge");
    const cur = (store.MODES.find((m) => m.id === curMode()) || {}).name || "default";
    el.textContent = "执行: " + cur;
    el.title = "官方执行策略：点开选择后确认";
    el.style.minHeight = "44px";
    el.style.minWidth = "44px";
    el.style.display = "inline-flex";
    el.setAttribute("role", "button");
    el.tabIndex = 0;
    el.className = "modebadge" + (curMode() === "auto" ? " auto" : curMode() === "plan" ? " plan" : curMode() === "accept-edits" ? " edits" : "");
  }
  function curMode() {
    const m = store.CONFIG.find((c) => c.id === "mode");
    return m && m.current || "default";
  }
  function openExecutionModePicker(preferred) {
    if (!store.MODES.length || $("executionModePicker").open) return;
    const select = $("executionModeSelect");
    select.replaceChildren();
    for (const mode of store.MODES) {
      const option = document.createElement("option");
      option.value = mode.id;
      option.textContent = mode.name || mode.id;
      select.appendChild(option);
    }
    select.value = store.MODES.some((m) => m.id === preferred) ? preferred : curMode();
    $("executionModeApply").disabled = true;
    setTimeout(() => {
      $("executionModeApply").disabled = false;
    }, 400);
    $("executionModePicker").showModal();
    $("executionModeCancel").focus({ preventScroll: true });
  }
  function cycleMode() {
    openExecutionModePicker();
  }
  async function setConfig(configId, value, confirmed = false) {
    if (configId === "mode" && !confirmed) return openExecutionModePicker(value);
    try {
      const r = await fetch("/api/config", {
        method: "POST",
        headers: hdrs(),
        body: JSON.stringify({ session: store.session, configId, value })
      });
      const c = await r.json();
      if (c.error) throw new Error(c.error);
      store.CONFIG = c.config || store.CONFIG;
      if (c.modes) store.MODES = c.modes.availableModes || store.MODES;
      renderModeBadge();
      const md2 = store.MODES.find((m) => m.id === curMode());
      toast("模式：" + (md2 ? md2.name : value));
      if (configId === "model") syncModelSelect();
    } catch (e) {
      toast("切换失败：" + e.message);
    }
  }
  async function triggerSafeWebReload(btn, opts) {
    const defaultLabel = opts && opts.defaultLabel || "一键重启生效";
    const rStart = Date.now();
    if (btn) {
      btn.disabled = true;
      btn.textContent = "检查中…";
    }
    let prevBootId = "";
    try {
      const h0 = await fetch("/healthz", { headers: hdrs(), cache: "no-store", signal: AbortSignal.timeout(3500) });
      const j0 = await h0.json();
      if (j0 && j0.bootId) prevBootId = String(j0.bootId);
    } catch (e) {
    }
    if (btn) btn.textContent = "重启中 0s…";
    toast("正在请求重启 Web 服务…");
    const isForceRetry = Boolean(opts && opts.force || btn && btn.dataset && btn.dataset.reloadQueued === "1");
    try {
      const reloadResp = await fetch("/api/server/reload", {
        method: "POST",
        headers: hdrs(),
        body: isForceRetry ? JSON.stringify({ force: true }) : "{}",
        signal: AbortSignal.timeout(1e4)
      });
      const reloadData = await reloadResp.json().catch(() => ({}));
      if (!reloadResp.ok || reloadData.error) {
        if (btn) {
          btn.disabled = false;
          btn.textContent = defaultLabel;
          delete btn.dataset.reloadQueued;
        }
        toast("重启失败：" + (reloadData.error || reloadResp.status));
        return;
      }
      if (reloadResp.status === 202 || reloadData.queued) {
        if (btn) {
          btn.disabled = false;
          btn.textContent = "后台排队中";
          btn.dataset.reloadQueued = "1";
          btn.title = "再次点击可立即强制重启";
          const host = btn.parentElement;
          if (host && !host.querySelector(".reload-cancel-drain-btn")) {
            const cBtn = document.createElement("button");
            cBtn.type = "button";
            cBtn.className = "reload-cancel-drain-btn";
            cBtn.textContent = "取消排空";
            cBtn.style.cssText = "margin-left:6px;padding:4px 8px;border-radius:6px;border:1px solid var(--border);background:transparent;color:inherit;font-size:12px;cursor:pointer";
            cBtn.onclick = async () => {
              try {
                await fetch("/api/server/reload", { method: "POST", headers: hdrs(), body: JSON.stringify({ cancel: true }) });
                delete btn.dataset.reloadQueued;
                btn.textContent = defaultLabel;
                cBtn.remove();
                toast("已取消重载排空，恢复正常对话");
              } catch (err) {
                toast("取消排空失败：" + (err && err.message || err));
              }
            };
            host.appendChild(cBtn);
          }
        }
        toast("已排队等待 " + (reloadData.activeCount || 1) + " 个任务（20s 超时自动恢复；再次点击按钮可立即强启，或点「取消排空」）");
        return;
      } else {
        if (btn && btn.dataset) delete btn.dataset.reloadQueued;
        toast("正在重启 Web 服务（冷启动约 5~25s），恢复后会自动刷新…");
      }
    } catch (e) {
      toast("正在等待新进程恢复，请保持页面打开…");
    }
    await new Promise((resolve) => setTimeout(resolve, 3500));
    let successes = 0;
    for (let attempt = 0; attempt < 90; attempt++) {
      if (btn) btn.textContent = "重启中 " + Math.floor((Date.now() - rStart) / 1e3) + "s…";
      try {
        const response = await fetch("/healthz", {
          headers: hdrs(),
          cache: "no-store",
          signal: AbortSignal.timeout(3500)
        });
        const health = await response.json();
        const isNewBoot = !prevBootId || health.bootId && String(health.bootId) !== prevBootId;
        const readyNow = response.ok && health.ok && isNewBoot && health.acp_ready !== false;
        successes = readyNow ? successes + 1 : 0;
        if (successes >= 2) {
          location.reload();
          return;
        }
      } catch (e) {
        successes = 0;
      }
      await new Promise((resolve) => setTimeout(resolve, 1500));
    }
    if (btn) {
      btn.disabled = false;
      btn.textContent = defaultLabel;
    }
    toast("重启超时未检测到新进程，请稍后手动刷新或检查服务状态");
  }
  var UI_EDITION = "studio";
  var LOADED_UI_BUILD = (document.querySelector('meta[name="agy-ui-build"]') || {}).content || "";
  var _updateDismissed = false;
  function showUpdateBanner(state) {
    const frontend = !!(state && state.frontend), backend = !!(state && state.backend);
    let bar = $("updateBanner");
    if (!frontend && !backend) {
      if (bar) bar.remove();
      _updateDismissed = false;
      return;
    }
    if (_updateDismissed) return;
    if (!bar) {
      bar = document.createElement("div");
      bar.id = "updateBanner";
      bar.className = "st-inline-update";
      bar.style.cssText = "display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:10px 14px;background:var(--bg2);border-bottom:1px solid var(--line);font-size:13px";
      const ubar = $("usageBar");
      if (ubar && ubar.parentNode) ubar.parentNode.insertBefore(bar, ubar.nextSibling);
      else document.body.appendChild(bar);
    }
    const signature = String(frontend) + ":" + String(backend);
    if (bar.dataset.state === signature) return;
    bar.dataset.state = signature;
    bar.replaceChildren();
    const label = document.createElement("span");
    label.textContent = [frontend ? "界面已更新，刷新页面即可" : "", backend ? "后台补丁待空闲加载" : ""].filter(Boolean).join(" · ");
    label.style.flex = "1";
    bar.appendChild(label);
    if (frontend) {
      const btn = document.createElement("button");
      btn.id = "updRefreshBtn";
      btn.className = "btn sm";
      btn.style.cssText = "width:auto;min-height:44px";
      btn.textContent = "刷新界面（不重启）";
      btn.onclick = () => location.reload();
      bar.appendChild(btn);
    }
    if (backend) {
      const btn = document.createElement("button");
      btn.id = "updReloadBtn";
      btn.className = "btn ghost sm";
      btn.style.cssText = "width:auto;min-height:44px";
      btn.textContent = "空闲加载后台";
      btn.onclick = () => triggerSafeWebReload(btn);
      bar.appendChild(btn);
    }
    const close = document.createElement("button");
    close.className = "btn ghost sm";
    close.id = "updCloseBtn";
    close.style.cssText = "width:44px;min-height:44px";
    close.textContent = "×";
    close.setAttribute("aria-label", "暂时关闭更新提示");
    close.onclick = () => {
      _updateDismissed = true;
      bar.remove();
    };
    bar.appendChild(close);
  }
  async function checkWebUpdate() {
    if (document.visibilityState === "hidden") return;
    try {
      const r = await fetch("/healthz", { headers: hdrs(), cache: "no-store", signal: AbortSignal.timeout(3e3) });
      const h = await r.json();
      if (!r.ok || !h.ok) return;
      if (h.bootId && store._serverBootId && h.bootId !== store._serverBootId) {
        store._serverBootId = h.bootId;
        syncServerAfterRestart("healthz-boot");
      } else if (!store.OFFICIAL_MODELS.length && !h.loggedOut && (h.modelsCount > 0 || h.acp_ready)) {
        syncServerAfterRestart("healthz-models");
      }
      const latest = (h.uiVersions || {})[UI_EDITION];
      const frontend = !!(latest && LOADED_UI_BUILD && LOADED_UI_BUILD !== "__AGY_UI_BUILD__" && latest !== LOADED_UI_BUILD);
      showUpdateBanner({ frontend, backend: !!h.needsReload });
    } catch (e) {
    }
  }
  function updateQuotaPill(qd) {
    const el = $("uQuota");
    if (!el || !qd || !qd.quotas || !qd.quotas.length) return;
    const g5 = qd.quotas.find((x) => /gemini/i.test(x.group) && /five/i.test(x.label));
    const gw = qd.quotas.find((x) => /gemini/i.test(x.group) && /week/i.test(x.label));
    const parts = [];
    if (g5) parts.push("5h " + g5.pct + "%");
    if (gw) parts.push("周 " + gw.pct + "%");
    if (!parts.length) parts.push(qd.quotas[0].pct + "%");
    const minP = Math.min(...[g5, gw].filter(Boolean).map((x) => x.pct));
    const b = el.querySelector("b");
    b.textContent = parts.join(" · ");
    b.className = minP >= 50 ? "hi" : minP >= 20 ? "mid" : "lo";
    el.style.display = "flex";
  }
  var _quotaPollTimer = null;
  var _quotaPollToken = 0;
  function renderQuotaSection(box, qd, onRefresh) {
    box.innerHTML = "";
    const hdr = document.createElement("div");
    hdr.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px";
    const isRefreshing = !!(qd && (qd.refreshing || qd.status === "querying"));
    const waitSec = qd && typeof qd.manualRetryAfter === "number" && qd.manualRetryAfter > 0 ? qd.manualRetryAfter : 0;
    hdr.innerHTML = '<span class="lbl2" style="margin:0">官方剩余额度' + (qd && qd.credits && qd.credits.remaining !== "" ? " · Credits: " + esc(qd.credits.remaining) : "") + (isRefreshing ? ' <span style="color:var(--warn);font-weight:400">· 查询中…</span>' : "") + "</span>";
    const rbtn = document.createElement("button");
    rbtn.className = "btn ghost sm";
    rbtn.style.width = "auto";
    rbtn.textContent = isRefreshing ? "↻ 查询中…" : waitSec > 0 ? "↻ 刷新额度 (" + waitSec + "s)" : "↻ 刷新额度";
    rbtn.disabled = isRefreshing;
    rbtn.onclick = onRefresh;
    hdr.appendChild(rbtn);
    box.appendChild(hdr);
    if (!qd) {
      box.insertAdjacentHTML("beforeend", '<div style="font-size:12px;color:var(--dim2)">正在查询官方实时额度（约需数秒）…</div>');
      return;
    }
    if (!qd.ok || !(qd.quotas || []).length) {
      const hint = isRefreshing ? "正在串行查询当前账号官方额度，完成后将自动刷新…" : qd.rawError || "请稍后重试";
      box.insertAdjacentHTML("beforeend", '<div style="font-size:12px;color:var(--dim2)">暂未获取到额度：' + esc(hint) + "</div>");
      return;
    }
    if (!isRefreshing && waitSec > 0 && qd._manualRejected) {
      box.insertAdjacentHTML("beforeend", '<div style="font-size:11.5px;color:var(--dim2);margin-bottom:6px">手动刷新防抖冷却中，约 ' + waitSec + " 秒后可再次触发。</div>");
    }
    const list = document.createElement("div");
    list.style.cssText = "display:flex;flex-direction:column;gap:8px";
    qd.quotas.forEach((q) => {
      const col = q.pct >= 50 ? "var(--ok)" : q.pct >= 20 ? "var(--warn)" : "var(--err)";
      const row = document.createElement("div");
      row.style.cssText = "background:var(--bg);border:1px solid var(--line);border-radius:9px;padding:8px 10px";
      row.innerHTML = '<div style="display:flex;align-items:center;justify-content:space-between;font-size:12px;margin-bottom:5px"><span><b>' + esc(q.group) + '</b> <span style="color:var(--dim2)">' + esc(q.label) + '</span></span><span style="font-weight:700;color:' + col + '">' + q.pct + '%</span></div><div style="height:6px;background:var(--bg3);border-radius:4px;overflow:hidden"><div style="height:100%;width:' + Math.max(0, Math.min(100, q.pct)) + "%;background:" + col + ';border-radius:4px"></div></div>' + (q.resetAt ? '<div style="font-size:11px;color:var(--dim2);margin-top:4px">重置时间：' + esc(fmtReset(q.resetAt)) + "</div>" : "");
      list.appendChild(row);
    });
    box.appendChild(list);
  }
  async function loadQuota(force, onUpdate) {
    clearTimeout(_quotaPollTimer);
    const myTok = ++_quotaPollToken;
    try {
      const r = await fetch("/api/quota" + (force ? "?refresh=1" : ""), { headers: hdrs(), cache: "no-store" });
      const qd = await r.json();
      if (force && !qd.refreshing && qd.status !== "querying" && qd.manualRetryAfter > 0) {
        qd._manualRejected = true;
      }
      updateQuotaPill(qd);
      if (typeof onUpdate === "function") onUpdate(qd);
      if (qd && (qd.refreshing || qd.status === "querying")) {
        const startGen = qd.queryGen || 0;
        let tries = 0;
        const pollNext = async () => {
          if (myTok !== _quotaPollToken || tries >= 12) return;
          tries++;
          try {
            const pr = await fetch("/api/quota", { headers: hdrs(), cache: "no-store" });
            const nextQd = await pr.json();
            if (myTok !== _quotaPollToken) return;
            updateQuotaPill(nextQd);
            if (typeof onUpdate === "function") onUpdate(nextQd);
            const stillBusy = !!(nextQd && (nextQd.refreshing || nextQd.status === "querying"));
            if (stillBusy && (nextQd.queryGen || 0) <= startGen && tries < 12) {
              _quotaPollTimer = setTimeout(pollNext, 1500);
            }
          } catch (_e) {
          }
        };
        _quotaPollTimer = setTimeout(pollNext, 1500);
      }
      return qd;
    } catch (e) {
      return { ok: false, rawError: e.message };
    }
  }
  async function openUsage() {
    $("usagePanel").classList.add("on");
    const body = $("usageBody");
    body.innerHTML = '<div style="color:var(--dim2);font-size:13px">加载中…</div>';
    try {
      const r = await fetch("/api/usage", { headers: hdrs() });
      const c = await r.json();
      const t = c.total || {};
      body.innerHTML = "";
      const qBox = document.createElement("div");
      qBox.style.cssText = "background:var(--bg3);border:1px solid var(--line2);border-radius:11px;padding:11px 12px";
      body.appendChild(qBox);
      const refreshQ = async (force) => {
        renderQuotaSection(qBox, null, () => refreshQ(true));
        await loadQuota(force, (qd) => {
          if (qBox.isConnected) renderQuotaSection(qBox, qd, () => refreshQ(true));
        });
      };
      refreshQ(false);
      if (window.AGOfficialUsage) {
        const officialBox = document.createElement("div");
        body.appendChild(officialBox);
        window.AGOfficialUsage.mount(officialBox, { headers: hdrs, session: () => store.session });
      }
      const sum = document.createElement("div");
      sum.style.cssText = "display:grid;grid-template-columns:repeat(auto-fit,minmax(100px,1fr));gap:9px;margin-bottom:6px";
      [
        ["输入", t.in || 0],
        ["输出", t.out || 0],
        ["思考", t.think || 0],
        ["缓存读", t.cacheRead || 0],
        ["缓存写", t.cacheWrite || 0],
        ["命中率", (t.cacheRate || 0).toFixed(1) + "%"],
        ["轮次", t.turns || 0],
        ["合计", t.total || 0]
      ].forEach(([k, v]) => {
        const d = document.createElement("div");
        d.style.cssText = "background:var(--bg3);border:1px solid var(--line);border-radius:10px;padding:10px;text-align:center;min-width:0;overflow:hidden";
        const isNum = typeof v === "number";
        const disp = isNum ? fmtCompactN(v) : esc(v);
        if (isNum) d.title = k + "精确值：" + v.toLocaleString();
        d.innerHTML = '<div style="font-size:18px;font-weight:700;font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">' + disp + '</div><div style="font-size:11px;color:var(--dim2);margin-top:2px">' + k + "</div>";
        sum.appendChild(d);
      });
      body.appendChild(sum);
      if (!(c.rows || []).length) {
        body.insertAdjacentHTML(
          "beforeend",
          '<div style="color:var(--dim2);font-size:13px;text-align:center;padding:20px">还没有用量记录<br><span style="font-size:11.5px">发一条消息后这里会有数据</span></div>'
        );
        return;
      }
      const tb = document.createElement("table");
      tb.style.cssText = "width:100%;border-collapse:collapse;font-size:12.5px";
      tb.innerHTML = '<thead><tr style="color:var(--dim2);font-size:11px;text-transform:uppercase;letter-spacing:.5px"><th style="text-align:left;padding:6px 8px;border-bottom:1px solid var(--line)">会话</th><th style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line)">输入</th><th style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line)">输出</th><th style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line)">缓存</th><th style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line)">命中</th><th style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line)">轮次</th></tr></thead><tbody></tbody>';
      const tbody = tb.querySelector("tbody");
      (c.rows || []).forEach((r2) => {
        const tr = document.createElement("tr");
        const cr = r2.cacheRead || 0;
        const den = (r2.in || 0) + cr;
        const rt = den ? cr / den * 100 : 0;
        const col = rt >= 60 ? "var(--ok)" : rt >= 20 ? "var(--warn)" : "var(--dim2)";
        tr.innerHTML = '<td style="padding:6px 8px;border-bottom:1px solid var(--line);overflow:hidden;text-overflow:ellipsis;max-width:170px">' + esc(r2.title) + '</td><td style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line)">' + fmtN(r2.in) + '</td><td style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line)">' + fmtN(r2.out) + '</td><td style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line)">' + fmtN(cr) + '</td><td style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line);color:' + col + '">' + rt.toFixed(0) + '%</td><td style="text-align:right;padding:6px 8px;border-bottom:1px solid var(--line)">' + r2.turns + "</td>";
        tbody.appendChild(tr);
      });
      body.appendChild(tb);
    } catch (e) {
      body.innerHTML = '<div style="color:var(--err);font-size:13px">加载失败</div>';
    }
  }
  function xiaoguoTpsUrl(embed) {
    const base = (window.__AGY_BASE__ || "").replace(/\/+$/, "");
    return base + "/xiaoguo/" + (embed ? "?embed=1" : "");
  }
  async function openXiaoguoTpsPanel() {
    if (typeof ensureAuthCookie === "function") await ensureAuthCookie().catch(() => {
    });
    const modal = $("tpsPanel");
    const host = $("tpsHost");
    if (modal && host) {
      modal.classList.add("on");
      const base = (window.__AGY_BASE__ || "").replace(/\/+$/, "");
      if (!host.__xiaoguoLoading && !host.__xiaoguoMounted) {
        host.__xiaoguoLoading = true;
        host.textContent = "正在加载小果 TPS 看板…";
        try {
          const mod = await import(base + "/xiaoguo/app.js");
          mod.mountXiaoguoPanel(host, {
            apiBase: base + "/xiaoguo/",
            embed: true,
            getHeaders: hdrs,
            isVisible: () => modal.classList.contains("on"),
            onClose: () => modal.classList.remove("on")
          });
        } catch (err) {
          host.textContent = "加载失败，请刷新页面或点右上角「↗ 新窗」打开。";
        } finally {
          host.__xiaoguoLoading = false;
        }
      } else if (host.__xiaoguoApi) {
        host.__xiaoguoApi.refresh();
      }
      return;
    }
    window.open(xiaoguoTpsUrl(false), "_blank", "noopener");
  }
  var _statusBarPollersStarted = false;
  function startStatusBarPollers() {
    if (_statusBarPollersStarted) return;
    _statusBarPollersStarted = true;
    if ($("slotPillBtn") && $("slotPop")) {
      setTimeout(() => {
        fetchAccountSlotsForBar();
      }, 1800);
    }
    if ($("rtPillBtn") && $("rtPop")) {
      setTimeout(() => {
        refreshRuntimeStatus();
      }, 1500);
      setInterval(() => {
        if (document.visibilityState !== "hidden") refreshRuntimeStatus();
      }, 3e4);
      setInterval(() => {
        if (document.visibilityState !== "hidden") renderRuntimePill();
      }, 1e3);
    }
  }
  var _statusBarInit = false;
  function initStatusBar() {
    if (_statusBarInit) return;
    _statusBarInit = true;
    if ($("wtBadge")) {
      $("wtBadge").onclick = () => {
        if (store.SESSION_WT && store.SESSION_WT.path) store.WB_DIFF_DIR = store.SESSION_WT.path;
        openWorkbench("diff");
      };
    }
    $("cacheHintIgnore").onclick = () => {
      try {
        localStorage.setItem("agy_cache_hint_ignore_" + (store.session || ""), "1");
      } catch (_) {
      }
      renderCacheHint();
    };
    $("cacheHintNew").onclick = async () => {
      const sid = store.session, btn = $("cacheHintNew");
      if (!sid || btn.disabled) return;
      btn.disabled = true;
      btn.textContent = "正在准备摘要…";
      try {
        const r = await fetch("/api/session/compact", { method: "POST", headers: hdrs(), body: JSON.stringify({ session: sid, model: sel.value || "", effort: $("effortSel").value || "" }) });
        const c = await r.json();
        if (!r.ok || !c.ok || !c.handoffSummary) throw new Error(c.error || "未取得可用摘要，原会话保持不变");
        await newSession();
        inp.value = "以下是上一会话的压缩摘要，请以此为背景继续：\n\n" + c.handoffSummary;
        autoGrow();
        saveDraft(inp.value);
        inp.focus();
        store.CACHE_HINT = null;
        renderCacheHint();
      } catch (e) {
        toast("未创建新会话：" + String(e.message || e));
      } finally {
        btn.disabled = false;
        btn.textContent = "带摘要开新会话";
      }
    };
    $("compactBtn").onclick = async () => {
      const sid = store.useRelay ? store.relaySid || store.session : store.session;
      if (!sid) {
        toast("请先打开或开始一个会话");
        return;
      }
      const btn = $("compactBtn");
      if (btn.disabled) return;
      btn.disabled = true;
      const oldTxt = btn.textContent;
      btn.textContent = "⏳ 压缩归档中…";
      try {
        const r = await fetch("/api/session/compact", {
          method: "POST",
          headers: hdrs(),
          body: JSON.stringify({ session: sid, model: sel.value || "", effort: $("effortSel").value || "" })
        });
        const c = await r.json().catch(() => ({}));
        if (!r.ok || !c.ok) {
          toast("压缩未执行：" + (c.error || "HTTP " + r.status));
          return;
        }
        const cd = document.createElement("div");
        cd.style.cssText = "align-self:center;font-size:11.5px;color:var(--dim2);background:var(--bg3);border:1px solid var(--line);border-radius:14px;padding:4px 12px;margin:4px 0";
        cd.textContent = c.deferredReason ? "📦 摘要已生成但未接管：" + c.deferredReason : "📦 已完成温和滚动压缩（" + fmtN(c.beforeTokens) + " → " + fmtN(c.afterTokens) + " tokens · 归档 " + c.archive + " · 保留最近 " + c.kept + " 条完整原文" + (c.summarizer ? " · 摘要模型 " + c.summarizer : "") + (c.acpRebound ? " · 官方模型已同窗口换底" : "") + "）";
        if ((store.useRelay && store.relaySid || store.session) === sid) {
          log.appendChild(cd);
          scroll();
          if (c.afterTokens && !c.deferredReason) {
            store.CTX = { ...store.CTX, used: Number(c.afterTokens) || 0, source: "estimate" };
            saveSessionCtx(sid, store.CTX);
            updateUsageBar();
          }
        }
        toast(c.deferredReason ? "暂未接管：" + c.deferredReason : "✅ 高保真压缩完成（归档 " + c.archive + "）");
      } catch (e) {
        toast("压缩失败：" + e.message);
      } finally {
        btn.disabled = false;
        btn.textContent = oldTxt;
      }
    };
    $("modeBadge").onkeydown = (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        cycleMode();
      }
    };
    $("modeBadge").onclick = () => cycleMode();
    $("executionModeCancel").onclick = () => $("executionModePicker").close("cancel");
    $("executionModePicker").addEventListener("keydown", (e) => e.stopPropagation());
    $("executionModeApply").onclick = async () => {
      const dialog = $("executionModePicker");
      if (!dialog.open) return;
      const value = $("executionModeSelect").value;
      dialog.close("apply");
      if (value !== curMode()) await setConfig("mode", value, true);
    };
    setTimeout(checkWebUpdate, 3e3);
    setInterval(checkWebUpdate, 2e4);
    if ($("uQuota")) $("uQuota").onclick = openUsage;
    setTimeout(() => {
      loadQuota(false);
    }, 2200);
    if ($("usageBtn")) $("usageBtn").onclick = openUsage;
    if ($("tpsBtn")) $("tpsBtn").onclick = openXiaoguoTpsPanel;
    if ($("tpsTopBtn")) $("tpsTopBtn").onclick = openXiaoguoTpsPanel;
    if ($("tpsPopBtn")) $("tpsPopBtn").onclick = () => window.open(xiaoguoTpsUrl(false), "_blank", "noopener");
    if ($("paletteTopBtn")) $("paletteTopBtn").onclick = () => toggleThemeStudio();
    if ($("wideToggleBtn")) $("wideToggleBtn").onclick = () => toggleWideMode();
    renderWideToggle();
    updateHeaderCwdHint();
    bus.on("theme:applied", () => renderWideToggle());
    if ($("modelPickerBtn") && $("modelPop")) {
      _modelPopover = createFloatingPopover({
        trigger: $("modelPickerBtn"),
        popover: $("modelPop"),
        placement: "bottom-end",
        maxWidth: 360,
        maxHeight: 460,
        onOpen: () => {
          _modelFilterQuery = "";
          const sInp = $("modelSearchInp");
          if (sInp) sInp.value = "";
          renderModelPopoverBody("");
          requestAnimationFrame(() => {
            const active = $("modelPop") && $("modelPop").querySelector(".model-opt.on");
            if (active && typeof active.scrollIntoView === "function") {
              try {
                active.scrollIntoView({ block: "nearest" });
              } catch (_) {
              }
            }
            if (window.matchMedia && window.matchMedia("(pointer: fine)").matches) {
              const inpEl = $("modelSearchInp");
              if (inpEl) inpEl.focus();
            }
          });
        }
      });
      $("modelPickerBtn").onclick = (e) => {
        e.stopPropagation();
        if (sel && sel.disabled) return;
        _modelPopover.toggle();
      };
      bus.on("models:changed", () => {
        syncModelPicker();
        if (_modelPopover && _modelPopover.isOpen()) renderModelPopoverBody(_modelFilterQuery);
      });
      if (sel && typeof MutationObserver !== "undefined") {
        const mo = new MutationObserver(() => syncModelPicker());
        mo.observe(sel, { childList: true, subtree: true, attributes: true, attributeFilter: ["disabled"] });
      }
      syncModelPicker();
    }
    if ($("slotPillBtn") && $("slotPop")) {
      _slotPopover = createFloatingPopover({
        trigger: $("slotPillBtn"),
        popover: $("slotPop"),
        placement: "bottom-end",
        maxWidth: 320,
        maxHeight: 420,
        onOpen: () => {
          renderSlotCapsule();
          fetchAccountSlotsForBar();
        }
      });
      $("slotPillBtn").onclick = (e) => {
        e.stopPropagation();
        _slotPopover.toggle();
      };
      renderSlotCapsule();
    }
    if ($("rtPillBtn") && $("rtPop")) {
      _rtPopover = createFloatingPopover({
        trigger: $("rtPillBtn"),
        popover: $("rtPop"),
        placement: "bottom-end",
        maxWidth: 340,
        maxHeight: 400,
        onOpen: () => {
          renderRuntimePopoverBody();
          refreshRuntimeStatus();
        }
      });
      $("rtPillBtn").onclick = (e) => {
        e.stopPropagation();
        _rtPopover.toggle();
      };
      renderRuntimePill();
    }
    window.addEventListener("message", (ev) => {
      if (ev.origin !== window.location.origin) return;
      if (ev.data && ev.data.type === "xiaoguo-close" && $("tpsPanel")) {
        $("tpsPanel").classList.remove("on");
      }
    });
    if (window.AGAccountQuota) window.AGAccountQuota.create({ headers: hdrs });
  }

  // frontend/src/modules/rendering.js
  var configuredImageRenderer = null;
  var configuredImageBase = "";
  function md(src) {
    if (!CFG.markdown) return "<p>" + esc(src).replace(/\n/g, "<br>") + "</p>";
    if (window.AgMath && typeof window.AgMath.render === "function") {
      const imageBase = window.__AGY_BASE__ || "";
      if (window.AgMath.configureImages && (configuredImageRenderer !== window.AgMath || configuredImageBase !== imageBase)) {
        window.AgMath.configureImages({ getHeaders: hdrs, base: imageBase });
        configuredImageRenderer = window.AgMath;
        configuredImageBase = imageBase;
      }
      return window.AgMath.render(src);
    }
    return "<p>" + esc(src).replace(/\n/g, "<br>") + "</p>";
  }
  log.addEventListener("click", (e) => {
    const localPrev = e.target.closest("[data-local-preview]");
    if (localPrev) {
      const fp = localPrev.dataset.localPreview || "";
      if (!fp) return;
      const oldTxt = localPrev.textContent;
      localPrev.textContent = "加载中…";
      fetch("/api/artifact/file?path=" + encodeURIComponent(fp), { headers: hdrs() }).then((r) => r.json()).then((c) => {
        if (!c.ok) throw new Error(c.error || "无法读取文件");
        if (window.AgArtifact) window.AgArtifact.open(c.content || "", c.lang || "html", c.name || fp);
      }).catch((err) => toast("打开失败：" + err.message)).finally(() => {
        localPrev.textContent = oldTxt;
      });
      return;
    }
    const localDown = e.target.closest("[data-local-download]");
    if (localDown) {
      const fp = localDown.dataset.localDownload || "";
      if (!fp) return;
      const u = (window.__AGY_BASE__ || "") + "/api/artifact/download?path=" + encodeURIComponent(fp) + "&t=" + encodeURIComponent(getToken());
      const a = document.createElement("a");
      a.href = u;
      a.download = fp.split("/").pop() || "file.html";
      document.body.appendChild(a);
      a.click();
      a.remove();
      return;
    }
    const artBtn = e.target.closest("[data-art-preview]");
    if (artBtn) {
      const pre = artBtn.closest("pre");
      const codeEl = pre && pre.querySelector("code");
      if (codeEl && window.AgArtifact) {
        window.AgArtifact.open(codeEl.textContent || "", artBtn.dataset.artPreview || "html");
      }
      return;
    }
    const foldBtn = e.target.closest("[data-code-fold]");
    if (foldBtn) {
      const pre = foldBtn.closest("pre.code-pre");
      if (pre) {
        pre.dataset.userToggled = "1";
        const nowCollapsed = pre.classList.toggle("code-collapsed");
        const totalLines = Number(pre.dataset.lines || 0);
        foldBtn.setAttribute("aria-expanded", nowCollapsed ? "false" : "true");
        const lbl = foldBtn.querySelector(".fold-lbl");
        if (lbl) lbl.textContent = nowCollapsed ? "展开全部 " + totalLines + " 行" : "收起代码";
      }
      return;
    }
    const btn = e.target.closest("[data-copy]");
    if (btn) {
      const pre = btn.closest("pre");
      const codeEl = pre && pre.querySelector("code");
      const code = codeEl ? codeEl.textContent : "";
      const markCopied = () => {
        btn.classList.add("copied");
        clearTimeout(btn._copyTimer);
        btn._copyTimer = setTimeout(() => btn.classList.remove("copied"), 1500);
      };
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        navigator.clipboard.writeText(code).then(markCopied).catch(() => {
          try {
            const ta = document.createElement("textarea");
            ta.value = code;
            ta.style.cssText = "position:fixed;opacity:0;pointer-events:none";
            document.body.appendChild(ta);
            ta.select();
            document.execCommand("copy");
            ta.remove();
            markCopied();
          } catch (_) {
          }
        });
      } else {
        try {
          const ta = document.createElement("textarea");
          ta.value = code;
          ta.style.cssText = "position:fixed;opacity:0;pointer-events:none";
          document.body.appendChild(ta);
          ta.select();
          document.execCommand("copy");
          ta.remove();
          markCopied();
        } catch (_) {
        }
      }
      return;
    }
    const th = e.target.closest(".think");
    if (th) {
      if (th._lazyThink != null) {
        let bodyEl = th.querySelector(".tl-think-body");
        if (!bodyEl) {
          bodyEl = document.createElement("div");
          bodyEl.className = "tl-think-body";
          th.appendChild(bodyEl);
        }
        bodyEl.textContent = th._lazyThink;
        th._lazyThink = null;
        const lbl = th.querySelector(".lbl");
        if (lbl && th.dataset.thinkTitle) {
          lbl.innerHTML = renderThinkLabelHtml(th.dataset.thinkTitle, th.dataset.thinkMeta || "");
        }
      }
      th.classList.toggle("collapsed");
      return;
    }
    const mathWrap = e.target.closest(".math-block-wrap");
    if (mathWrap && !e.target.closest("button, a")) {
      const selTxt = window.getSelection && window.getSelection().toString() || "";
      if (!selTxt.trim() && mathWrap.querySelector(".katex-display, .katex")) {
        openLightbox({ kind: "math", sourceEl: mathWrap, title: "公式全屏预览" });
        return;
      }
    }
    const errStatus = e.target.closest(".ag-image-error");
    if (!errStatus) {
      const imgWrapLink = e.target.closest(".ag-image-wrap a");
      const clickedImg = e.target.closest(".bub img, .msg-files img") || imgWrapLink && imgWrapLink.querySelector("img");
      if (clickedImg && !clickedImg.classList.contains("av") && !clickedImg.classList.contains("st-ico")) {
        const isLocal = clickedImg.hasAttribute("data-ag-local-image");
        const ready = !isLocal || clickedImg.dataset.agImageState === "ready";
        const src = clickedImg.currentSrc || clickedImg.getAttribute("src") || "";
        if (ready && src) {
          e.preventDefault();
          openLightbox({ kind: "image", src, alt: clickedImg.alt || "配图全屏预览", title: clickedImg.alt || "配图全屏预览" });
          return;
        }
      }
      const clickedSvg = e.target.closest(".bub svg");
      if (clickedSvg && !clickedSvg.classList.contains("st-ico") && !clickedSvg.closest(".katex, button, a, .code-bar, .tl-diff-card")) {
        const rect = clickedSvg.getBoundingClientRect();
        if (rect.width >= 36 || rect.height >= 36 || clickedSvg.hasAttribute("viewBox")) {
          e.preventDefault();
          openLightbox({ kind: "svg", sourceEl: clickedSvg, title: clickedSvg.getAttribute("aria-label") || "矢量图全屏预览" });
          return;
        }
      }
    }
  });
  var CODE_COLLAPSE_THRESHOLD = 28;
  function enhanceCodeBlock(pre) {
    if (!pre || !pre.classList || !pre.classList.contains("code-pre")) return false;
    const codeEl = pre.querySelector("code");
    if (!codeEl) return false;
    const raw = codeEl.textContent || "";
    const lines = raw.length ? raw.split("\n") : [""];
    const lineCount = lines.length;
    if (pre.dataset.codeEnhanced === "1" && pre._codeLineCount === lineCount && pre._codeLen === raw.length) {
      return false;
    }
    pre.classList.add("pg-code");
    pre.dataset.lines = String(lineCount);
    let bar = pre.querySelector(":scope > .code-bar");
    if (!bar) {
      bar = document.createElement("div");
      bar.className = "code-bar";
      pre.insertBefore(bar, pre.firstChild);
    }
    let langEl = bar.querySelector(".code-lang");
    if (!langEl) {
      langEl = document.createElement("span");
      langEl.className = "code-lang";
      langEl.textContent = "text";
      bar.insertBefore(langEl, bar.firstChild);
    }
    let linesBadge = bar.querySelector(".code-lines-badge");
    if (!linesBadge) {
      linesBadge = document.createElement("span");
      linesBadge.className = "code-lines-badge";
      langEl.insertAdjacentElement("afterend", linesBadge);
    }
    linesBadge.textContent = lineCount + " 行";
    const copyBtn = bar.querySelector("[data-copy]");
    if (copyBtn && !copyBtn.classList.contains("pg-copy")) {
      copyBtn.classList.add("pg-copy");
      copyBtn.setAttribute("aria-label", "复制代码");
      copyBtn.title = "复制代码";
      copyBtn.innerHTML = '<span class="copy-ic">' + iconSvg("copy", { size: 13 }) + '</span><span class="copy-ok" aria-hidden="true">' + iconSvg("check", { size: 13 }) + "</span>";
    }
    let body = pre.querySelector(":scope > .code-body");
    let gutter, scrollWrap;
    if (!body) {
      body = document.createElement("div");
      body.className = "code-body";
      gutter = document.createElement("div");
      gutter.className = "code-gutter";
      gutter.setAttribute("aria-hidden", "true");
      scrollWrap = document.createElement("div");
      scrollWrap.className = "code-scroll";
      codeEl.parentNode.insertBefore(body, codeEl);
      scrollWrap.appendChild(codeEl);
      body.appendChild(gutter);
      body.appendChild(scrollWrap);
    } else {
      gutter = body.querySelector(":scope > .code-gutter");
      scrollWrap = body.querySelector(":scope > .code-scroll");
    }
    if (gutter && pre._codeLineCount !== lineCount) {
      const frag = document.createDocumentFragment();
      for (let i = 1; i <= lineCount; i++) {
        const sp = document.createElement("span");
        sp.textContent = String(i);
        frag.appendChild(sp);
      }
      gutter.innerHTML = "";
      gutter.appendChild(frag);
    }
    let foldBar = pre.querySelector(":scope > .code-fold-bar");
    if (lineCount > CODE_COLLAPSE_THRESHOLD) {
      pre.classList.add("code-collapsible");
      const inLiveTail = Boolean(pre.closest(".md-tail"));
      if (pre.dataset.userToggled !== "1" && !inLiveTail) {
        pre.classList.add("code-collapsed");
      }
      const isCollapsed = pre.classList.contains("code-collapsed");
      if (!foldBar) {
        foldBar = document.createElement("div");
        foldBar.className = "code-fold-bar";
        foldBar.innerHTML = '<button type="button" class="code-fold-btn" data-code-fold="1" aria-expanded="' + (isCollapsed ? "false" : "true") + '">' + iconSvg("chevronDown", { size: 13, cls: "fold-ic" }) + '<span class="fold-lbl">' + (isCollapsed ? "展开全部 " + lineCount + " 行" : "收起代码") + "</span></button>";
        pre.appendChild(foldBar);
      } else {
        const fb = foldBar.querySelector("[data-code-fold]");
        const lbl = foldBar.querySelector(".fold-lbl");
        if (fb) fb.setAttribute("aria-expanded", isCollapsed ? "false" : "true");
        if (lbl) lbl.textContent = isCollapsed ? "展开全部 " + lineCount + " 行" : "收起代码";
      }
    } else {
      pre.classList.remove("code-collapsible", "code-collapsed");
      if (foldBar) foldBar.remove();
    }
    pre.dataset.codeEnhanced = "1";
    pre._codeLineCount = lineCount;
    pre._codeLen = raw.length;
    return true;
  }
  function enhanceRenderedContent(root) {
    const scope = root || log;
    if (!scope || !scope.querySelectorAll) return;
    scope.querySelectorAll("pre.code-pre").forEach(enhanceCodeBlock);
    scope.querySelectorAll(".bub .math-block-wrap").forEach((mw) => {
      if (mw.dataset.lightbox === "math") return;
      if (!mw.querySelector(".katex-display, .katex")) return;
      mw.dataset.lightbox = "math";
      mw.setAttribute("tabindex", "0");
      mw.setAttribute("role", "button");
      mw.setAttribute("aria-label", "点击全屏放大查看公式");
      mw.title = "点击全屏放大查看公式";
    });
    scope.querySelectorAll(".bub img:not(.av):not(.st-ico)").forEach((img) => {
      if (img.hasAttribute("data-ag-local-image") && img.dataset.agImageState !== "ready") return;
      if (!img.dataset.lightbox) img.dataset.lightbox = "image";
    });
  }
  var _lbScale = 1;
  var _lbPrevFocus = null;
  var _lbKind = "";
  function ensureLightbox() {
    let el = document.getElementById("agLightbox");
    if (el) return el;
    el = document.createElement("div");
    el.id = "agLightbox";
    el.className = "ag-lb";
    el.setAttribute("role", "dialog");
    el.setAttribute("aria-modal", "true");
    el.setAttribute("aria-label", "全屏预览");
    el.setAttribute("aria-hidden", "true");
    el.innerHTML = '<div class="ag-lb-backdrop" data-lb-close="1"></div><div class="ag-lb-shell"><div class="ag-lb-bar"><span class="ag-lb-title" id="agLbTitle">全屏预览</span><div class="ag-lb-tools"><button type="button" class="ag-lb-btn" id="agLbZoomOut" aria-label="缩小" title="缩小 (-)">' + iconSvg("zoomOut", { size: 15 }) + '</button><span class="ag-lb-pct" id="agLbPct">100%</span><button type="button" class="ag-lb-btn" id="agLbZoomIn" aria-label="放大" title="放大 (+)">' + iconSvg("zoomIn", { size: 15 }) + '</button><button type="button" class="ag-lb-btn" id="agLbReset" aria-label="重置缩放" title="重置缩放 (0)">' + iconSvg("rotateCcw", { size: 14 }) + '</button><a class="ag-lb-btn" id="agLbExt" target="_blank" rel="noopener noreferrer" aria-label="新标签页打开" title="新标签页打开" style="display:none">' + iconSvg("externalLink", { size: 14 }) + '</a><button type="button" class="ag-lb-btn close" id="agLbClose" aria-label="关闭全屏预览" title="关闭 (Esc)">' + iconSvg("x", { size: 16 }) + '</button></div></div><div class="ag-lb-stage" id="agLbStage"></div></div>';
    document.body.appendChild(el);
    const applyScale = (next) => {
      _lbScale = Math.max(0.5, Math.min(3, Math.round(next * 100) / 100));
      const pct = document.getElementById("agLbPct");
      if (pct) pct.textContent = Math.round(_lbScale * 100) + "%";
      const content = el.querySelector(".ag-lb-content");
      if (content) {
        if (_lbKind === "math") {
          content.style.fontSize = (_lbScale * 1.15).toFixed(3) + "rem";
        } else {
          content.style.transform = "scale(" + _lbScale + ")";
        }
      }
    };
    el._applyScale = applyScale;
    el.addEventListener("click", (e) => {
      if (e.target.closest("[data-lb-close]") || e.target === document.getElementById("agLbStage")) {
        closeLightbox();
      }
    });
    document.getElementById("agLbClose").onclick = () => closeLightbox();
    document.getElementById("agLbZoomIn").onclick = () => applyScale(_lbScale + 0.25);
    document.getElementById("agLbZoomOut").onclick = () => applyScale(_lbScale - 0.25);
    document.getElementById("agLbReset").onclick = () => applyScale(_lbKind === "math" ? 1.35 : 1);
    return el;
  }
  function openLightbox(opts) {
    const o = opts || {};
    const el = ensureLightbox();
    const stage = document.getElementById("agLbStage");
    const titleEl = document.getElementById("agLbTitle");
    const extLink = document.getElementById("agLbExt");
    if (!stage) return false;
    _lbPrevFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    _lbKind = o.kind || "image";
    stage.innerHTML = "";
    if (titleEl) titleEl.textContent = o.title || (_lbKind === "math" ? "公式全屏预览" : "配图全屏预览");
    if (extLink) extLink.style.display = "none";
    if (_lbKind === "math" && o.sourceEl) {
      const mathSrc = o.sourceEl.querySelector(".katex-display") || o.sourceEl.querySelector(".katex") || o.sourceEl;
      const wrap = document.createElement("div");
      wrap.className = "ag-lb-content ag-lb-math";
      wrap.appendChild(mathSrc.cloneNode(true));
      stage.appendChild(wrap);
      el._applyScale(1.35);
    } else if (_lbKind === "svg" && o.sourceEl) {
      const wrap = document.createElement("div");
      wrap.className = "ag-lb-content ag-lb-svg";
      const cloned = o.sourceEl.cloneNode(true);
      cloned.removeAttribute("style");
      wrap.appendChild(cloned);
      stage.appendChild(wrap);
      el._applyScale(1);
    } else if (o.src) {
      const wrap = document.createElement("div");
      wrap.className = "ag-lb-content ag-lb-img-wrap";
      const img = document.createElement("img");
      img.className = "ag-lb-img";
      img.src = o.src;
      img.alt = o.alt || "";
      wrap.appendChild(img);
      stage.appendChild(wrap);
      if (extLink) {
        extLink.href = o.src;
        extLink.style.display = "inline-flex";
      }
      el._applyScale(1);
    } else {
      return false;
    }
    el.setAttribute("aria-hidden", "false");
    el.classList.add("on");
    document.documentElement.classList.add("ag-lb-open");
    const closeBtn = document.getElementById("agLbClose");
    if (closeBtn) {
      try {
        closeBtn.focus({ preventScroll: true });
      } catch (_) {
        closeBtn.focus();
      }
    }
    return true;
  }
  function closeLightbox() {
    const el = document.getElementById("agLightbox");
    if (!el || !el.classList.contains("on")) return false;
    el.classList.remove("on");
    el.setAttribute("aria-hidden", "true");
    document.documentElement.classList.remove("ag-lb-open");
    const prev = _lbPrevFocus;
    _lbPrevFocus = null;
    if (prev && prev.isConnected) {
      try {
        prev.focus({ preventScroll: true });
      } catch (_) {
      }
    }
    return true;
  }
  var checkpointStatusCache = /* @__PURE__ */ new Map();
  function invalidateCheckpointStatus(id) {
    checkpointStatusCache.delete(id);
  }
  function getCheckpointStatus(id) {
    const hit = checkpointStatusCache.get(id);
    if (hit && (hit.pending || Date.now() - hit.at < 12e3)) return hit.promise;
    const entry = { pending: true, at: Date.now(), promise: null };
    entry.promise = fetch("/api/checkpoint/status?id=" + encodeURIComponent(id), { headers: hdrs() }).then((r) => {
      if (!r.ok) throw new Error("checkpoint status unavailable");
      return r.json();
    }).then((data) => {
      entry.pending = false;
      entry.at = Date.now();
      return data;
    }).catch((error) => {
      if (checkpointStatusCache.get(id) === entry) checkpointStatusCache.delete(id);
      throw error;
    });
    checkpointStatusCache.set(id, entry);
    if (checkpointStatusCache.size > 128) checkpointStatusCache.delete(checkpointStatusCache.keys().next().value);
    return entry.promise;
  }
  function renderCheckpointCard(ckpt) {
    if (!ckpt || !Array.isArray(ckpt.files) || !ckpt.files.length) return null;
    const totAdd = ckpt.files.reduce((s, f) => s + (f.added || 0), 0);
    const totDel = ckpt.files.reduce((s, f) => s + (f.deleted || 0), 0);
    const card = document.createElement("div");
    card.style.cssText = "margin-top:8px;background:var(--bg3);border:1px solid var(--line2);border-radius:10px;padding:8px 10px;font-size:12px;display:flex;flex-direction:column;gap:7px";
    const head = document.createElement("div");
    head.style.cssText = "display:flex;align-items:center;gap:8px;flex-wrap:wrap";
    head.innerHTML = '<span style="font-weight:600">📝 改动 ' + ckpt.files.length + ' 个文件</span><span style="color:var(--ok);font-family:ui-monospace,monospace">+' + totAdd + '</span><span style="color:var(--err);font-family:ui-monospace,monospace">-' + totDel + '</span><span style="flex:1"></span><button class="btn ghost sm ck-toggle" style="width:auto;padding:2px 8px">查看 Diff</button><button class="btn ghost sm ck-undo" style="width:auto;padding:2px 8px;color:var(--warn);border-color:var(--warn)">↩ 仅回滚文件</button><button class="btn ghost sm ck-rewind" style="width:auto;padding:2px 8px;color:var(--acc);border-color:var(--acc)" title="还原文件并将对话倒带到此轮之前（官方 ACP 自动无感重绑）">⏪ 回滚+倒带</button>';
    const body = document.createElement("div");
    body.style.cssText = "display:none;flex-direction:column;gap:8px;max-height:360px;overflow:auto";
    const hunkBtns = [];
    ckpt.files.forEach((f) => {
      const sec = document.createElement("div");
      sec.style.cssText = "border:1px solid var(--line);border-radius:7px;overflow:hidden;background:var(--bg)";
      const title = document.createElement("div");
      title.style.cssText = "padding:4px 8px;font-size:11.5px;background:var(--bg2);display:flex;gap:8px;font-family:ui-monospace,monospace";
      title.innerHTML = "<span>" + esc(f.rel || f.path) + '</span><span style="color:var(--ok)">+' + (f.added || 0) + '</span><span style="color:var(--err)">-' + (f.deleted || 0) + "</span>";
      const pre = document.createElement("pre");
      pre.style.cssText = "margin:0;padding:6px 8px;font-size:11px;line-height:1.45;overflow-x:auto;font-family:ui-monospace,monospace";
      const rawDiff = f.diff || "";
      const rawLines = rawDiff.split("\n");
      const hunkStarts = [];
      rawLines.forEach((ln, idx) => {
        if (ln.startsWith("@@ ")) hunkStarts.push(idx);
      });
      if (hunkStarts.length > 0 && ckpt.id) {
        sec.appendChild(title);
        hunkStarts.forEach((sIdx, hNum) => {
          const eIdx = hNum + 1 < hunkStarts.length ? hunkStarts[hNum + 1] : rawLines.length;
          const hLines = rawLines.slice(sIdx, eIdx);
          const hPatch = hLines.join("\n");
          const hb = document.createElement("div");
          hb.className = "st-hunk-block";
          const hbar = document.createElement("div");
          hbar.className = "st-hunk-bar";
          const hHdr = document.createElement("span");
          hHdr.textContent = hLines[0] || "@@ hunk @@";
          const hBtn = document.createElement("button");
          hBtn.type = "button";
          hBtn.className = "st-hunk-undo";
          hBtn.textContent = "↩ 撤回此块";
          hBtn.dataset.file = f.rel || f.path || "";
          hBtn.dataset.patch = hPatch;
          hunkBtns.push(hBtn);
          hBtn.onclick = async () => {
            if (!confirm("仅撤回 " + (f.rel || f.path) + " 中的这一处改动块？")) return;
            hBtn.disabled = true;
            hBtn.textContent = "撤回中…";
            try {
              const r = await fetch("/api/checkpoint/revert_hunk", {
                method: "POST",
                headers: hdrs(),
                body: JSON.stringify({ id: ckpt.id, file: f.rel || f.path, patch: hPatch })
              });
              const c = await r.json();
              if (c.error) throw new Error(c.error);
              invalidateCheckpointStatus(ckpt.id);
              hBtn.textContent = "✓ 已撤回";
              if (c.hunkId) hBtn.dataset.hid = c.hunkId;
              toast("已精准撤回该代码块");
            } catch (e) {
              hBtn.disabled = false;
              hBtn.textContent = "↩ 撤回此块";
              toast("单块撤回失败：" + (e.message || e));
            }
          };
          hbar.appendChild(hHdr);
          hbar.appendChild(hBtn);
          const hPre = document.createElement("pre");
          hPre.style.cssText = pre.style.cssText;
          hPre.innerHTML = hLines.slice(1).map((ln) => {
            if (ln.startsWith("+") && !ln.startsWith("+++"))
              return '<span style="display:block;background:rgba(52,211,153,.14);color:var(--ok)">' + esc(ln) + "</span>";
            if (ln.startsWith("-") && !ln.startsWith("---"))
              return '<span style="display:block;background:rgba(248,113,113,.14);color:var(--err)">' + esc(ln) + "</span>";
            return '<span style="display:block;color:var(--dim)">' + esc(ln) + "</span>";
          }).join("");
          hb.appendChild(hbar);
          hb.appendChild(hPre);
          sec.appendChild(hb);
        });
      } else {
        const lines = rawLines.map((ln) => {
          if (ln.startsWith("+") && !ln.startsWith("+++"))
            return '<span style="display:block;background:rgba(61,220,151,.14);color:var(--ok)">' + esc(ln) + "</span>";
          if (ln.startsWith("-") && !ln.startsWith("---"))
            return '<span style="display:block;background:rgba(255,95,109,.14);color:var(--err)">' + esc(ln) + "</span>";
          if (ln.startsWith("@@"))
            return '<span style="display:block;color:var(--acc)">' + esc(ln) + "</span>";
          return '<span style="display:block;color:var(--dim)">' + esc(ln) + "</span>";
        }).join("");
        pre.innerHTML = lines || '<span style="color:var(--dim2)">(无文本行差异)</span>';
        sec.appendChild(title);
        sec.appendChild(pre);
      }
      body.appendChild(sec);
    });
    const tog = head.querySelector(".ck-toggle");
    tog.onclick = () => {
      const open = body.style.display === "none";
      body.style.display = open ? "flex" : "none";
      tog.textContent = open ? "收起 Diff" : "查看 Diff";
      if (open && ckpt.id && hunkBtns.length && window.crypto && window.crypto.subtle) {
        getCheckpointStatus(ckpt.id).then(async (st) => {
          const rev = new Set(st && st.revertedHunks || []);
          const enc = new TextEncoder();
          for (const btn of hunkBtns) {
            const buf = await crypto.subtle.digest("SHA-1", enc.encode(btn.dataset.file + "\n" + btn.dataset.patch));
            const hex = Array.from(new Uint8Array(buf)).map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 12);
            if (rev.has(hex)) {
              btn.disabled = true;
              btn.textContent = "✓ 已撤回";
            }
          }
        }).catch(() => {
        });
      }
    };
    const runRollbackReq = async (rewindFlag, forceFlag) => {
      const r = await fetch("/api/checkpoint/rollback", {
        method: "POST",
        headers: hdrs(),
        body: JSON.stringify({ id: ckpt.id, session: store.session, rewind: Boolean(rewindFlag), force: Boolean(forceFlag), model: rewindFlag ? sel.value || "" : "" })
      });
      const c = await r.json();
      if (r.status === 409 && c && Array.isArray(c.conflicts) && c.conflicts.length && !forceFlag) {
        const okForce = confirm("⚠️ 以下文件在本轮快照之后又被修改过，默认已阻止覆盖以保护最新成果：\n\n• " + c.conflicts.join("\n• ") + "\n\n是否仍要强制回滚覆盖这些后续改动？（强制前会自动备份当前版本）");
        if (!okForce) throw new Error("已取消回滚，保留后续最新修改");
        return runRollbackReq(rewindFlag, true);
      }
      if (c.error) throw new Error(c.error);
      invalidateCheckpointStatus(ckpt.id);
      return c;
    };
    const undo = head.querySelector(".ck-undo");
    undo.onclick = async () => {
      if (!confirm("确认把这 " + ckpt.files.length + " 个文件回滚到本轮修改前的状态？（保留对话记录）")) return;
      undo.disabled = true;
      undo.textContent = "回滚中…";
      try {
        const c = await runRollbackReq(false, false);
        undo.textContent = "✓ 已回滚";
        undo.style.color = "var(--ok)";
        undo.style.borderColor = "var(--ok)";
        const msg = (c.restored || []).join("、") || "无变更";
        toast("✅ 已安全回滚：" + msg + (c.conflicts && c.conflicts.length ? "（已保护跳过冲突：" + c.conflicts.join("、") + "）" : ""));
      } catch (e) {
        undo.disabled = false;
        undo.textContent = "↩ 仅回滚文件";
        toast("回滚未执行：" + e.message);
      }
    };
    const rew = head.querySelector(".ck-rewind");
    if (rew) {
      rew.onclick = async () => {
        if (!confirm("回滚这 " + ckpt.files.length + " 个文件，同时将对话倒带到此轮之前并自动重绑官方会话？")) return;
        rew.disabled = true;
        undo.disabled = true;
        rew.textContent = "回滚倒带中…";
        try {
          const c = await runRollbackReq(true, false);
          if (c.rewound) {
            const msgEl = card.closest(".msg");
            if (msgEl) {
              let cutEl = msgEl;
              if (msgEl.previousElementSibling && msgEl.previousElementSibling.classList.contains("u")) {
                cutEl = msgEl.previousElementSibling;
              }
              while (cutEl) {
                const nxt = cutEl.nextSibling;
                cutEl.remove();
                cutEl = nxt;
              }
            }
            if (c.rewoundPrompt && !inp.value.trim()) {
              inp.value = c.rewoundPrompt;
              autoGrow();
              saveDraft(inp.value);
            }
            toast("✅ 已回滚文件并倒带对话" + (c.acpRebound ? "（官方会话已无感重绑）" : ""));
          } else {
            rew.textContent = "✓ 已回滚";
            toast("✅ 文件已回滚：" + (c.restored || []).join("、"));
          }
        } catch (e) {
          rew.disabled = false;
          undo.disabled = false;
          rew.textContent = "⏪ 回滚+倒带";
          toast("回滚倒带未执行：" + e.message);
        }
      };
    }
    card.appendChild(head);
    card.appendChild(body);
    return card;
  }
  function isDuplicateAssistantMsg(txt) {
    const sig = normTextSig(txt);
    if (!sig) return true;
    const bubbles = log.querySelectorAll(".msg.a .bub");
    const start = Math.max(0, bubbles.length - 6);
    for (let i = start; i < bubbles.length; i++) {
      const prev = bubbles[i].dataset.rawSig || normTextSig(bubbles[i].textContent || "");
      if (prev && prev === sig) return true;
    }
    return false;
  }
  function makeVerifyBanner(url) {
    const box = document.createElement("div");
    box.style.cssText = "margin-top:9px;background:rgba(255,209,102,.1);border:1px solid var(--warn);border-radius:10px;padding:10px 12px;font-size:12.5px;display:flex;flex-direction:column;gap:8px";
    const safeUrl = /^https?:\/\//i.test(String(url || "").trim()) ? String(url).trim() : "#";
    box.innerHTML = '<div style="color:var(--warn);font-weight:600">🔐 Google 要求先验证当前账号才能继续聊天</div><div style="font-size:11.5px;color:var(--dim2);line-height:1.55">这是 Google 官方风控验证（新切入的账号常见）。请点下方按钮去 Google 完成一次账号验证，完成后点「验证好了，重启 ACP」即可正常对话。</div><div style="display:flex;gap:6px;flex-wrap:wrap"><a href="' + esc(safeUrl) + '" target="_blank" rel="noopener noreferrer" class="btn sm" style="width:auto;text-decoration:none;background:var(--warn);border-color:var(--warn);color:#241700;font-weight:700">🔐 前往 Google 验证账号 →</a><button class="btn ghost sm vfy-restart" style="width:auto">🔄 验证好了，重启 ACP</button></div>';
    const rb = box.querySelector(".vfy-restart");
    if (rb) {
      rb.onclick = async () => {
        rb.disabled = true;
        toast("正在重启 ACP 并刷新账号状态…");
        try {
          const r = await fetch("/api/runtime", {
            method: "POST",
            headers: hdrs(),
            body: JSON.stringify({ runtime: store.RT, restart: true })
          });
          const c = await r.json();
          if (c.ok && c.ready) {
            const br = await fetch("/api/bootstrap", { headers: hdrs() });
            const bc = await br.json();
            store.TIER = bc.tier || store.TIER;
            store.ACCT_INFO = bc.account || store.ACCT_INFO;
            fillModels(bc.models);
            renderAcctCard();
            try {
              loadQuota(true);
            } catch (e) {
            }
            toast("✅ ACP 已重启，请重新发消息试试");
          } else {
            toast("ACP 重启失败，请稍后重试");
          }
        } catch (e) {
          toast("重启失败：" + e.message);
        } finally {
          rb.disabled = false;
        }
      };
    }
    return box;
  }
  function _fmtCharCount(n) {
    n = Number(n) || 0;
    if (n >= 1e3) return "约 " + (n / 1e3).toFixed(1) + "k 字";
    return n + " 字";
  }
  function appendMsgFiles(w, b, filesList, isRecent) {
    if (!Array.isArray(filesList) || !filesList.length) return;
    w._files = filesList.map((f) => ({
      name: f && f.name || "image.png",
      url: f && f.url || "",
      path: f && f.path || "",
      mime: f && f.mime || ""
    }));
    const row = document.createElement("div");
    row.style.cssText = "display:flex;flex-wrap:wrap;gap:6px;margin-top:6px";
    for (const f of w._files) {
      if ((f.mime || "").startsWith("image/") && f.url) {
        const im = document.createElement("img");
        const fUrl = f.url.startsWith("/uploads/") ? (window.__AGY_BASE__ || "") + f.url : f.url;
        im.loading = isRecent ? "eager" : "lazy";
        im.decoding = "async";
        im.src = fUrl + (fUrl.includes("?") ? "&" : "?") + "t=" + encodeURIComponent(getToken());
        im.alt = f.name || "image";
        im.style.cssText = "max-width:180px;max-height:140px;border-radius:8px;border:1px solid var(--line)";
        row.appendChild(im);
      }
    }
    if (row.children.length) b.appendChild(row);
  }
  function appendUsageRecord(w, record) {
    if (!w || !record || typeof record !== "object") return;
    const old = w.querySelector(".usage-record");
    if (old) old.remove();
    const fmtCount = (value) => Number.isSafeInteger(value) && value >= 0 ? value.toLocaleString() : "未上报";
    const bits = ["本轮用量", record.route === "official" ? "官方ACP" : "中转站"];
    if (record.model) bits.push("模型标识 " + String(record.model));
    bits.push("输入 " + fmtCount(record.inputTokens));
    bits.push("输出 " + fmtCount(record.outputTokens));
    if (Number.isSafeInteger(record.totalTokens) && record.totalTokens >= 0)
      bits.push("合计 " + record.totalTokens.toLocaleString() + " tokens");
    const elapsed = typeof record.elapsedSec === "number" && Number.isFinite(record.elapsedSec) && record.elapsedSec > 0 ? record.elapsedSec : null;
    const output = Number.isSafeInteger(record.outputTokens) && record.outputTokens > 0 ? record.outputTokens : null;
    const rate = output !== null && elapsed !== null ? output / elapsed : null;
    bits.push(rate === null ? "整轮平均TPS 未知" : "整轮平均TPS ≈ " + rate.toFixed(1) + " tok/s");
    if (typeof record.firstContentSec === "number" && Number.isFinite(record.firstContentSec) && record.firstContentSec >= 0 && elapsed !== null && record.firstContentSec <= elapsed)
      bits.push("首内容 " + record.firstContentSec.toFixed(2) + "s");
    if (elapsed !== null) bits.push("整轮耗时 " + elapsed.toFixed(1) + "s");
    if (record.schemaVersion !== 2) bits.push("旧记录口径已纠正");
    const row = document.createElement("div");
    row.className = "meta usage-record";
    row.textContent = bits.join(" · ");
    row.title = "整轮平均TPS = 上游报告输出token ÷ 整轮耗时；包含等待、工具与续算，不是单请求解码速度。模型标识是请求别名或ACP会话信息，不认证底层模型；输出token是否含推理由上游决定。" + (record.schemaVersion === 2 && record.speedBasis ? record.speedBasis : "");
    w.appendChild(row);
  }
  function buildHistoryMsgNode(m, isRecent) {
    const role = m.role === "user" ? "user" : "assistant";
    const { w, b } = createMsgNode(role, role === "user" ? m.text || "" : "", m.model || "");
    if (role === "user") {
      appendMsgFiles(w, b, m.files, isRecent);
    } else {
      if (m.think && CFG.showThinking) {
        const parts = [];
        if (m.thinkSec && Number(m.thinkSec) > 0) parts.push(_fmtThinkSec(m.thinkSec));
        parts.push(_fmtCharCount(m.think.length));
        const infoTxt = parts.join(" · ");
        const tb = createThinkCapsule({
          title: "思考过程",
          meta: infoTxt,
          chars: m.think.length,
          lazyText: m.think
        });
        w.insertBefore(tb, b);
      }
      if (Array.isArray(m.tools) && m.tools.length && CFG.showTools) {
        const toolsBox = document.createElement("div");
        toolsBox.className = "tools";
        for (const t of m.tools) {
          const { item } = createToolTimelineEntry(t);
          toolsBox.appendChild(item);
        }
        w.insertBefore(toolsBox, b);
      }
      if (m.text && m.text.trim()) {
        b.dataset.rawSig = normTextSig(m.text);
        b.innerHTML = md(m.text);
        enhanceRenderedContent(b);
      } else {
        b.style.color = "var(--dim2)";
        b.style.fontSize = "12.5px";
        b.textContent = "（该轮仅执行了工具调用或被中断，无正文输出）";
      }
      if (m.thinkSec && Number(m.thinkSec) > 0 || m.elapsedSec && Number(m.elapsedSec) > 0) {
        const metaEl = document.createElement("div");
        metaEl.className = "meta";
        const mp = [];
        if (m.thinkSec && Number(m.thinkSec) > 0) mp.push("思考 " + Number(m.thinkSec).toFixed(1) + "s");
        if (m.elapsedSec && Number(m.elapsedSec) > 0) mp.push("总耗时 " + Number(m.elapsedSec).toFixed(1) + "s");
        metaEl.innerHTML = "<span>" + esc(mp.join(" · ")) + "</span>";
        w.appendChild(metaEl);
      }
      if (m.usageRecord) appendUsageRecord(w, m.usageRecord);
      if (m.checkpoint) {
        const ckEl = renderCheckpointCard(m.checkpoint);
        if (ckEl) w.appendChild(ckEl);
      }
    }
    return w;
  }
  function appendModelSwitchNote(label) {
    if (!log || log.querySelector(".tip")) return;
    const note = document.createElement("div");
    note.style.cssText = "align-self:center;font-size:11.5px;color:var(--dim2);background:var(--bg3);border:1px solid var(--line);border-radius:14px;padding:3px 11px;margin:2px 0";
    note.textContent = "⇄ 已切换模型：" + label + "（保留当前对话，直接继续聊）";
    log.appendChild(note);
    log.scrollTop = log.scrollHeight;
  }
  function createMsgNode(role, text, modelOverride) {
    const w = document.createElement("div");
    w.className = "msg " + (role === "user" ? "u" : "a");
    const who = document.createElement("div");
    who.className = "who";
    const avSize = Math.max(20, Math.min(64, Math.round(Number(CFG.avatarSize ?? 28) || 28)));
    if (role === "user") {
      who.innerHTML = avatarHtml(true, avSize) + "<span>" + esc((CFG.userName || "你").trim() || "你") + "</span>";
    } else {
      const modelLabel = modelOverride || (store.useRelay ? store.useRelay.model || "中转" : sel.value || "agy");
      const aiIdn = resolveAiIdentity(modelLabel);
      who.innerHTML = avatarHtml(false, avSize, { model: modelLabel }) + "<span>" + esc(aiIdn.name) + "</span>";
      const bd = document.createElement("span");
      bd.className = "badge";
      bd.textContent = modelLabel;
      who.appendChild(bd);
    }
    const b = document.createElement("div");
    b.className = "bub";
    if (role === "user") b.textContent = text || "";
    w.appendChild(who);
    w.appendChild(b);
    const act = document.createElement("div");
    act.className = "msgact";
    act.style.cssText = "display:flex;gap:10px;margin-top:4px;font-size:11px;color:var(--dim2)";
    const mk = (label, fn, title) => {
      const s2 = document.createElement("span");
      s2.textContent = label;
      s2.style.cssText = "cursor:pointer;opacity:.65";
      s2.title = title || "";
      s2.onmouseenter = () => s2.style.opacity = "1";
      s2.onmouseleave = () => s2.style.opacity = ".65";
      s2.onclick = fn;
      return s2;
    };
    act.appendChild(mk("复制", () => {
      const t = b.innerText || "";
      navigator.clipboard.writeText(t).then(() => toast("已复制"));
    }));
    act.appendChild(mk("引用", () => {
      let picked = "";
      try {
        const s = window.getSelection();
        if (s && !s.isCollapsed && b.contains(s.anchorNode)) picked = s.toString().trim();
      } catch (_) {
      }
      const full = (b.innerText || "").trim();
      const msgFiles = Array.isArray(w._files) ? w._files : [];
      let addedFiles = 0;
      if (!picked && msgFiles.length) {
        for (const mf of msgFiles) {
          if (!mf || !mf.path && !mf.url) continue;
          const dup = store.attached.some((a) => mf.url && a.url === mf.url || mf.path && a.path === mf.path);
          if (!dup) {
            store.attached.push({
              path: mf.path || "",
              url: mf.url || "",
              name: mf.name || "image.png",
              mime: mf.mime || "image/png"
            });
            addedFiles++;
          }
        }
      }
      const quoteBody = picked || full.slice(0, 600);
      if (quoteBody) addCitation(quoteBody, w, role);
      else if (addedFiles) {
        renderChips();
        inp.focus();
      }
      if (addedFiles) toast("❝ 已连同 " + addedFiles + " 个原图/附件一起引用到输入框");
    }, "引用此消息（或已选中片段）到输入框"));
    if (role === "user") {
      act.appendChild(mk("编辑", () => editMsg(w, b, text)));
    } else {
      act.appendChild(mk("重生成", () => regenerate()));
    }
    act.appendChild(mk("分支", () => branchAt(w), "从这里分出一个新会话"));
    w.appendChild(act);
    return { w, b };
  }
  function addMsg(role, text, modelOverride) {
    if (log.querySelector(".tip")) log.innerHTML = "";
    const { w, b } = createMsgNode(role, text, modelOverride);
    log.appendChild(w);
    log.scrollTop = log.scrollHeight;
    return { w, b };
  }
  function syncToBot() {
    const gap = log.scrollHeight - log.scrollTop - log.clientHeight;
    toBot.classList.toggle("on", gap > 180);
  }
  var _renderingInit = false;
  function initRendering() {
    if (_renderingInit) return;
    _renderingInit = true;
    ensureLightbox();
    log.addEventListener("scroll", () => {
      syncToBot();
      if (store.session) saveSessionScroll(store.session);
    }, { passive: true });
    log.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      const mathWrap = e.target.closest && e.target.closest('.math-block-wrap[data-lightbox="math"]');
      if (mathWrap) {
        e.preventDefault();
        openLightbox({ kind: "math", sourceEl: mathWrap, title: "公式全屏预览" });
      }
    });
    document.addEventListener("keydown", (e) => {
      const lb = document.getElementById("agLightbox");
      if (!lb || !lb.classList.contains("on")) return;
      if (e.key === "Escape") {
        e.preventDefault();
        closeLightbox();
      } else if (e.key === "+" || e.key === "=") {
        e.preventDefault();
        lb._applyScale && lb._applyScale(_lbScale + 0.25);
      } else if (e.key === "-") {
        e.preventDefault();
        lb._applyScale && lb._applyScale(_lbScale - 0.25);
      } else if (e.key === "0") {
        e.preventDefault();
        lb._applyScale && lb._applyScale(_lbKind === "math" ? 1.35 : 1);
      }
    });
    let enhanceQueued = false;
    const scheduleEnhance = () => {
      if (enhanceQueued) return;
      enhanceQueued = true;
      requestAnimationFrame(() => {
        enhanceQueued = false;
        enhanceRenderedContent(log);
      });
    };
    if (typeof MutationObserver === "function") {
      new MutationObserver((records) => {
        if (records.some((r) => r.addedNodes && r.addedNodes.length)) scheduleEnhance();
      }).observe(log, { childList: true, subtree: true });
    }
    toBot.onclick = () => {
      _cancelPinScroll();
      log.scrollTo({ top: log.scrollHeight, behavior: "smooth" });
    };
  }

  // frontend/src/modules/streaming.js
  var _evSource = null;
  var _SEEN_PENDING_CIDS = /* @__PURE__ */ new Set();
  var _SEEN_PENDING_QIDS = /* @__PURE__ */ new Set();
  function formatDurationMs(ms) {
    if (ms === null || ms === void 0 || ms === "") return "";
    const n = Number(ms);
    if (!Number.isFinite(n) || n < 0) return "";
    if (n < 1e3) return Math.round(n) + "ms";
    if (n < 6e4) return (n / 1e3).toFixed(n < 1e4 ? 2 : 1) + "s";
    const mins = Math.floor(n / 6e4);
    const secs = Math.round(n % 6e4 / 1e3);
    return mins + "m " + secs + "s";
  }
  function isDiffToolName(name) {
    return /\b(edit_file|write_file|patch_file|multi_edit|replace_file_content|apply_edits)\b/i.test(String(name || ""));
  }
  function pickToolIconName(title, kind, hasDiff) {
    const hay = (String(title || "") + " " + String(kind || "")).toLowerCase();
    if (hasDiff || isDiffToolName(hay)) return "fileDiff";
    if (/\b(bash|shell|exec|run_command|terminal|cmd|run_checks)\b/.test(hay)) return "terminal";
    if (/\b(grep|rg|search|web_search|glob|find|fuzzy|batch_search)\b/.test(hay)) return "search";
    if (/\b(read_file|view_file|read_slices|quick_outline|list_dir|tree)\b/.test(hay)) return "fileCode";
    if (/\b(fetch_url|crawl_site|http|browser|navigate)\b/.test(hay)) return "globe";
    if (/\b(subagent|swarm|council|invoke_subagent)\b/.test(hay)) return "bot";
    return "wrench";
  }
  function extractTargetFromTool(t) {
    if (!t || typeof t !== "object") return "";
    if (t.diff && typeof t.diff.path === "string" && t.diff.path.trim()) return t.diff.path.trim();
    if (typeof t.target === "string" && t.target.trim()) return t.target.trim();
    const rawArgs = t.args;
    if (rawArgs && typeof rawArgs === "object") {
      for (const k of ["path", "file_path", "command", "cmd", "pattern", "query", "url"]) {
        if (rawArgs[k]) return String(rawArgs[k]).replace(/\s+/g, " ").trim();
      }
    } else if (typeof rawArgs === "string" && rawArgs.trim().startsWith("{")) {
      try {
        const parsed = JSON.parse(rawArgs);
        for (const k of ["path", "file_path", "command", "cmd", "pattern", "query", "url"]) {
          if (parsed && parsed[k]) return String(parsed[k]).replace(/\s+/g, " ").trim();
        }
      } catch (_) {
      }
    }
    return "";
  }
  function summarizeToolAction(t) {
    const rawTitle = String(t && (t.title || t.tool || t.name || t.kind) || "工具调用").trim();
    const target = extractTargetFromTool(t);
    if (!target) return rawTitle;
    const lowTitle = rawTitle.toLowerCase();
    if (lowTitle.includes(target.toLowerCase().slice(0, 24))) return rawTitle;
    const shortTarget = target.length > 72 ? target.slice(0, 70) + "…" : target;
    return rawTitle + " · " + shortTarget;
  }
  function parseUnifiedDiffLines(diffText) {
    const lines = String(diffText || "").replace(/\r\n/g, "\n").split("\n");
    if (lines.length && lines[lines.length - 1] === "") lines.pop();
    const rows = [];
    let oldLn = 0, newLn = 0, inHunk = false;
    for (const raw of lines) {
      if (raw.startsWith("--- ") || raw.startsWith("+++ ")) {
        rows.push({ type: "meta", text: raw });
        continue;
      }
      const hm = raw.match(/^@@\s+-(\d+)(?:,\d+)?\s+\+(\d+)(?:,\d+)?\s+@@(.*)$/);
      if (hm) {
        oldLn = parseInt(hm[1], 10) || 1;
        newLn = parseInt(hm[2], 10) || 1;
        inHunk = true;
        rows.push({ type: "hunk", text: raw, oldStart: oldLn, newStart: newLn });
        continue;
      }
      if (!inHunk) {
        if (raw.startsWith("+")) {
          rows.push({ type: "add", oldLn: "", newLn: ++newLn, sign: "+", code: raw.slice(1) });
        } else if (raw.startsWith("-")) {
          rows.push({ type: "del", oldLn: ++oldLn, newLn: "", sign: "-", code: raw.slice(1) });
        } else {
          rows.push({ type: "meta", text: raw });
        }
        continue;
      }
      if (raw.startsWith("+")) {
        rows.push({ type: "add", oldLn: "", newLn: newLn++, sign: "+", code: raw.slice(1) });
      } else if (raw.startsWith("-")) {
        rows.push({ type: "del", oldLn: oldLn++, newLn: "", sign: "-", code: raw.slice(1) });
      } else if (raw.startsWith("\\")) {
        rows.push({ type: "meta", text: raw });
      } else {
        const code = raw.startsWith(" ") ? raw.slice(1) : raw;
        rows.push({ type: "ctx", oldLn: oldLn++, newLn: newLn++, sign: " ", code });
      }
    }
    return rows;
  }
  var _DIFF_KW_RE = /\b(async|await|break|case|catch|class|const|continue|def|default|elif|else|export|extends|false|finally|for|from|function|if|import|in|let|new|None|null|pass|raise|return|self|switch|this|throw|true|True|False|try|typeof|undefined|var|while|with|yield)\b/g;
  function highlightDiffCodeHtml(line) {
    const s = String(line || "");
    if (!s) return " ";
    const trimmed = s.trimStart();
    if (trimmed.startsWith("//") || trimmed.startsWith("#") || trimmed.startsWith("/*") || trimmed.startsWith("*")) {
      return '<span class="dk-cm">' + esc(s) + "</span>";
    }
    const tokRe = /("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\b\d+(?:\.\d+)?\b|\/\/.*$)/g;
    let out = "", last = 0, m;
    while ((m = tokRe.exec(s)) !== null) {
      if (m.index > last) {
        out += esc(s.slice(last, m.index)).replace(_DIFF_KW_RE, '<span class="dk-kw">$1</span>');
      }
      const seg = m[0];
      if (seg.startsWith("//")) out += '<span class="dk-cm">' + esc(seg) + "</span>";
      else if (seg[0] === '"' || seg[0] === "'" || seg[0] === "`") out += '<span class="dk-str">' + esc(seg) + "</span>";
      else out += '<span class="dk-num">' + esc(seg) + "</span>";
      last = m.index + seg.length;
    }
    if (last < s.length) {
      out += esc(s.slice(last)).replace(_DIFF_KW_RE, '<span class="dk-kw">$1</span>');
    }
    return out || " ";
  }
  function silentCopyText(text, btn) {
    const done = () => {
      if (!btn) return;
      btn.classList.add("copied");
      clearTimeout(btn._copyTimer);
      btn._copyTimer = setTimeout(() => btn.classList.remove("copied"), 1500);
    };
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      navigator.clipboard.writeText(text || "").then(done).catch(() => {
        try {
          const ta = document.createElement("textarea");
          ta.value = text || "";
          ta.style.cssText = "position:fixed;opacity:0;pointer-events:none";
          document.body.appendChild(ta);
          ta.select();
          document.execCommand("copy");
          ta.remove();
          done();
        } catch (_) {
        }
      });
    } else {
      try {
        const ta = document.createElement("textarea");
        ta.value = text || "";
        ta.style.cssText = "position:fixed;opacity:0;pointer-events:none";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
        done();
      } catch (_) {
      }
    }
  }
  function renderUnifiedDiffCard(diffObj) {
    const card = document.createElement("div");
    card.className = "tl-diff-card";
    const fp = String(diffObj && diffObj.path || "").trim();
    const added = Number(diffObj && diffObj.added) || 0;
    const removed = Number(diffObj && diffObj.removed) || 0;
    const created = Boolean(diffObj && diffObj.created);
    const truncated = Boolean(diffObj && diffObj.truncated);
    const hd = document.createElement("div");
    hd.className = "tl-diff-hd";
    hd.innerHTML = '<div class="tl-diff-title">' + iconSvg("fileDiff", { size: 13, cls: "tl-diff-ico" }) + '<span class="tl-diff-path" title="' + esc(fp) + '">' + esc(fp || "文件改动") + "</span>" + (created ? '<span class="tl-diff-tag new">新建</span>' : "") + '<span class="tl-diff-stat"><span class="add">+' + added + '</span><span class="del">-' + removed + "</span></span>" + (truncated ? '<span class="tl-diff-tag trunc">已截断</span>' : "") + '</div><div class="tl-diff-acts">' + (fp ? '<button type="button" class="tl-wb-btn" data-wb-open-file="' + esc(fp) + '" title="在工作台打开并预览此文件">' + iconSvg("fileCode", { size: 12 }) + "<span>在工作台打开文件</span></button>" : "") + '<button type="button" class="tl-wb-btn" data-wb-open-git-diff="' + esc(fp) + '" title="打开右侧工作台 Git Diff 面板">' + iconSvg("gitBranch", { size: 12 }) + "<span>查看 Git Diff</span></button></div>";
    const openFileBtn = hd.querySelector("[data-wb-open-file]");
    if (openFileBtn) {
      openFileBtn.onclick = (e) => {
        e.stopPropagation();
        openFileInWorkbench(fp);
      };
    }
    const gitDiffBtn = hd.querySelector("[data-wb-open-git-diff]");
    if (gitDiffBtn) {
      gitDiffBtn.onclick = (e) => {
        e.stopPropagation();
        openGitDiffInWorkbench(fp);
      };
    }
    card.appendChild(hd);
    const scroll2 = document.createElement("div");
    scroll2.className = "tl-diff-scroll";
    const rows = parseUnifiedDiffLines(diffObj && diffObj.diff);
    const tbl = document.createElement("table");
    tbl.className = "tl-diff-tbl";
    const tbody = document.createElement("tbody");
    for (const r of rows) {
      const tr = document.createElement("tr");
      if (r.type === "hunk") {
        tr.className = "diff-hunk";
        tr.innerHTML = '<td class="ln" colspan="2">@@</td><td class="sg"></td><td class="cd">' + esc(r.text) + "</td>";
      } else if (r.type === "meta") {
        tr.className = "diff-meta";
        tr.innerHTML = '<td class="ln" colspan="2"></td><td class="sg"></td><td class="cd">' + esc(r.text) + "</td>";
      } else {
        tr.className = r.type === "add" ? "diff-add" : r.type === "del" ? "diff-del" : "diff-ctx";
        tr.innerHTML = '<td class="ln old">' + esc(r.oldLn) + '</td><td class="ln new">' + esc(r.newLn) + '</td><td class="sg">' + esc(r.sign) + '</td><td class="cd">' + highlightDiffCodeHtml(r.code) + "</td>";
      }
      tbody.appendChild(tr);
    }
    tbl.appendChild(tbody);
    scroll2.appendChild(tbl);
    card.appendChild(scroll2);
    if (truncated) {
      const notice = document.createElement("div");
      notice.className = "tl-diff-trunc";
      const shownB = Number(diffObj.shownBytes || 0);
      const totalB = Number(diffObj.totalBytes || 0);
      notice.innerHTML = "<span>单次调用 Diff 已按安全上限截断" + (totalB ? "（已展示 " + fmtN(shownB) + " / " + fmtN(totalB) + " B）" : "") + "，可切换至工作台查看完整 Git Diff。</span>";
      const moreBtn = document.createElement("button");
      moreBtn.type = "button";
      moreBtn.className = "tl-wb-btn";
      moreBtn.textContent = "查看完整 Git Diff";
      moreBtn.onclick = (e) => {
        e.stopPropagation();
        openGitDiffInWorkbench(fp);
      };
      notice.appendChild(moreBtn);
      card.appendChild(notice);
    }
    return card;
  }
  async function fetchFullToolOutput(resEl, data, offset3) {
    const baseUrl = data.output_url || (data.output_ref ? "/api/tool-output?id=" + encodeURIComponent(data.output_ref) : "");
    if (!baseUrl) return;
    const reqUrl = prefixUrl(baseUrl) + (offset3 ? "&offset=" + encodeURIComponent(String(offset3)) : "");
    const bar = resEl.querySelector(".tl-fetch-bar");
    const pre = resEl.querySelector(".tl-out-pre");
    if (resEl._fetchingOutput) return;
    resEl._fetchingOutput = true;
    if (bar) {
      bar.className = "tl-fetch-bar loading";
      bar.innerHTML = iconSvg("loader", { size: 12, cls: "tl-spin" }) + "<span>正在拉取完整工具输出…</span>";
    }
    try {
      const r = await apiFetch(reqUrl, { headers: hdrs(), cache: "no-store" });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.ok) {
        throw new Error(d.error || "HTTP " + r.status);
      }
      const content = String(d.content || "");
      if (offset3 && pre) {
        pre.textContent = (pre.textContent || "") + content;
      } else if (pre) {
        pre.textContent = content || "(空输出)";
      }
      resEl._fullText = pre ? pre.textContent : content;
      resEl._fullLoaded = !d.hasMore;
      if (bar) {
        const shownLen = (resEl._fullText || "").length;
        const totalLen = Number(d.total || shownLen);
        bar.className = "tl-fetch-bar ok";
        bar.innerHTML = '<span class="tl-fetch-meta">完整输出已加载 · ' + fmtN(shownLen) + (totalLen > shownLen ? " / " + fmtN(totalLen) : "") + " 字</span>";
        if (d.hasMore && d.nextOffset != null) {
          const moreBtn = document.createElement("button");
          moreBtn.type = "button";
          moreBtn.className = "tl-wb-btn";
          moreBtn.textContent = "继续加载更多";
          moreBtn.onclick = (e) => {
            e.stopPropagation();
            fetchFullToolOutput(resEl, data, d.nextOffset);
          };
          bar.appendChild(moreBtn);
        }
      }
    } catch (err) {
      if (bar) {
        bar.className = "tl-fetch-bar err";
        bar.innerHTML = "<span>完整输出拉取失败（" + esc(err && err.message ? err.message : "网络异常") + "），已保留摘要</span>";
        const retryBtn = document.createElement("button");
        retryBtn.type = "button";
        retryBtn.className = "tl-wb-btn";
        retryBtn.textContent = "重试";
        retryBtn.onclick = (e) => {
          e.stopPropagation();
          fetchFullToolOutput(resEl, data, offset3 || 0);
        };
        bar.appendChild(retryBtn);
      }
    } finally {
      resEl._fetchingOutput = false;
    }
  }
  function renderToolDrawerContent(toolEl, resEl) {
    const data = toolEl._toolData || {};
    const hasDiff = Boolean(data.diff && typeof data.diff === "object" && typeof data.diff.diff === "string");
    const outputUrl = data.output_url || (data.output_ref ? "/api/tool-output?id=" + encodeURIComponent(data.output_ref) : "");
    const inlineText = typeof data.output === "string" && data.output.length ? data.output : typeof data.result === "string" && data.result.length ? data.result : typeof data.summary === "string" ? data.summary : "";
    const sig = JSON.stringify({
      d: hasDiff ? data.diff.path + ":" + data.diff.added + ":" + data.diff.removed + ":" + (data.diff.diff || "").length : "",
      u: outputUrl,
      l: inlineText.length,
      s: data.status || "",
      ec: data.exit_code
    });
    if (resEl.dataset.renderedSig === sig && resEl._fullLoaded) return;
    resEl.dataset.renderedSig = sig;
    resEl.innerHTML = "";
    if (hasDiff) {
      resEl.appendChild(renderUnifiedDiffCard(data.diff));
    }
    const shouldShowOutput = !hasDiff || Boolean(outputUrl) || Boolean(inlineText && inlineText.trim());
    if (shouldShowOutput) {
      const outBox = document.createElement("div");
      outBox.className = "tl-out-box";
      const bar = document.createElement("div");
      bar.className = "tl-out-hd";
      const metaBits = [];
      if (data.tool_call_id) {
        const tidStr = String(data.tool_call_id);
        metaBits.push("#" + (tidStr.length > 16 ? tidStr.slice(0, 14) + "…" : tidStr));
      }
      if (data.duration_ms != null) {
        const ds = formatDurationMs(data.duration_ms);
        if (ds) metaBits.push(ds);
      }
      if (data.exit_code !== null && data.exit_code !== void 0) {
        metaBits.push("exit " + data.exit_code);
      }
      bar.innerHTML = '<span class="tl-out-lbl">' + (hasDiff ? "执行回执" : "输出详情") + (metaBits.length ? ' · <span class="tl-mono">' + esc(metaBits.join(" · ")) + "</span>" : "") + '</span><span style="flex:1"></span><button type="button" class="tl-icon-act" data-open-inspector="1" title="在右侧执行检查器中打开">' + iconSvg("panelRightOpen", { size: 12 }) + '</button><button type="button" class="tl-icon-act pg-copy" data-tl-copy="1" aria-label="复制工具输出" title="复制输出"><span class="copy-ic">' + iconSvg("copy", { size: 12 }) + '</span><span class="copy-ok" aria-hidden="true">' + iconSvg("check", { size: 12 }) + "</span></button>";
      const cpBtn = bar.querySelector("[data-tl-copy]");
      if (cpBtn) {
        cpBtn.onclick = (e) => {
          e.stopPropagation();
          const preEl = outBox.querySelector(".tl-out-pre");
          silentCopyText(preEl && preEl.textContent || resEl._fullText || inlineText || "", cpBtn);
        };
      }
      outBox.appendChild(bar);
      const pre = document.createElement("pre");
      pre.className = "tl-out-pre";
      pre.textContent = inlineText || (outputUrl ? "正在准备加载完整输出…" : data.status && /run|progress|pending/i.test(data.status) ? "执行中…" : "(无输出)");
      outBox.appendChild(pre);
      if (outputUrl) {
        const fetchBar = document.createElement("div");
        fetchBar.className = "tl-fetch-bar";
        outBox.appendChild(fetchBar);
      }
      resEl.appendChild(outBox);
      if (outputUrl && !resEl._fullLoaded) {
        fetchFullToolOutput(resEl, data, 0);
      }
    }
  }
  function updateToolTimelineEntry(el, resEl, rawTool) {
    const prev = el._toolData || {};
    const merged = Object.assign({}, prev, rawTool || {});
    if (rawTool && rawTool.id && !merged.tool_call_id) merged.tool_call_id = rawTool.id;
    if (rawTool && rawTool.tool_call_id && !merged.id) merged.id = rawTool.tool_call_id;
    el._toolData = merged;
    const s = String(merged.status || "").toLowerCase();
    const hasExitErr = merged.exit_code !== null && merged.exit_code !== void 0 && Number(merged.exit_code) !== 0;
    const isErr = hasExitErr || s.includes("fail") || s.includes("error");
    const isDone = !isErr && (s.includes("complete") || s.includes("success") || s === "ok" || s === "done" || merged.exit_code === 0);
    const stateCls = isErr ? "err" : isDone ? "done" : "run";
    const expanded = el.classList.contains("expanded");
    el.className = "tool tl-tool " + stateCls + (expanded ? " expanded" : "");
    el.dataset.toolState = stateCls;
    if (merged.tool_call_id) el.dataset.toolCallId = String(merged.tool_call_id);
    const hasDiff = Boolean(merged.diff && typeof merged.diff === "object" && typeof merged.diff.diff === "string");
    const iconName = stateCls === "run" ? "loader" : pickToolIconName(merged.title || merged.tool, merged.kind, hasDiff);
    const ic = el.querySelector(".ic");
    if (ic) {
      ic.innerHTML = iconSvg(iconName, { size: 13, cls: stateCls === "run" ? "tl-spin" : "" });
    }
    const nm = el.querySelector(".nm");
    if (nm) {
      nm.textContent = summarizeToolAction(merged);
      if (merged.args) nm.title = typeof merged.args === "string" ? merged.args : JSON.stringify(merged.args);
    }
    const meta = el.querySelector(".tl-meta");
    if (meta) {
      const bits = [];
      if (hasDiff) {
        bits.push(
          '<span class="tl-diff-stat"><span class="add">+' + (Number(merged.diff.added) || 0) + '</span><span class="del">-' + (Number(merged.diff.removed) || 0) + "</span></span>"
        );
      }
      const durStr = formatDurationMs(merged.duration_ms);
      if (durStr) {
        bits.push('<span class="tl-dur">' + esc(durStr) + "</span>");
      }
      if (merged.exit_code !== null && merged.exit_code !== void 0) {
        const ec = Number(merged.exit_code);
        if (ec === 0) {
          bits.push('<span class="tl-exit ok" title="退出码 0">' + iconSvg("checkCircle", { size: 11 }) + "<span>0</span></span>");
        } else {
          bits.push('<span class="tl-exit err" title="退出码 ' + esc(ec) + '">' + iconSvg("alertCircle", { size: 11 }) + "<span>exit " + esc(ec) + "</span></span>");
        }
      } else if (stateCls === "run") {
        bits.push('<span class="st">执行中</span>');
      }
      bits.push('<span class="tl-chev">' + iconSvg("chevronRight", { size: 13 }) + "</span>");
      meta.innerHTML = bits.join("");
    }
    if (resEl) {
      if (resEl.classList.contains("on")) {
        renderToolDrawerContent(el, resEl);
      } else if (merged.result && !resEl.dataset.renderedSig) {
        resEl.textContent = merged.result;
      }
    }
  }
  function createToolTimelineEntry(rawTool) {
    const item = document.createElement("div");
    item.className = "tl-item";
    const el = document.createElement("div");
    el.className = "tool tl-tool run";
    el.setAttribute("role", "button");
    el.setAttribute("tabindex", "0");
    el.setAttribute("aria-expanded", "false");
    el.innerHTML = '<span class="ic"></span><span class="nm"></span><span class="tl-meta"></span>';
    const res = document.createElement("div");
    res.className = "toolres tl-drawer";
    const toggle = () => {
      const next = !res.classList.contains("on");
      el.classList.toggle("expanded", next);
      el.setAttribute("aria-expanded", next ? "true" : "false");
      res.classList.toggle("on", next);
      if (next) renderToolDrawerContent(el, res);
    };
    el.onclick = toggle;
    el.onkeydown = (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        toggle();
      }
    };
    item.appendChild(el);
    item.appendChild(res);
    updateToolTimelineEntry(el, res, rawTool || {});
    return { item, el, res };
  }
  function renderThinkLabelHtml(titleText, metaText) {
    return '<span class="tl-think-ico">' + thinkIconSvg(CFG.thinkIcon, { size: 15 }) + '</span><span class="tl-think-title">' + esc(titleText || "思考过程") + "</span>" + (metaText ? '<span class="tl-think-meta">' + esc(metaText) + "</span>" : '<span class="tl-think-meta" style="display:none"></span>') + '<span class="tl-chev">' + iconSvg("chevronRight", { size: 13 }) + "</span>";
  }
  function updateThinkLabelInPlace(lblEl, titleText, metaText) {
    if (!lblEl) return;
    const tEl = lblEl.querySelector(".tl-think-title");
    const mEl = lblEl.querySelector(".tl-think-meta");
    if (!tEl || !mEl) {
      lblEl.innerHTML = renderThinkLabelHtml(titleText, metaText);
      return;
    }
    tEl.textContent = titleText || "思考过程";
    if (metaText) {
      mEl.textContent = metaText;
      mEl.style.display = "";
    } else {
      mEl.textContent = "";
      mEl.style.display = "none";
    }
  }
  function createThinkCapsule(opts) {
    const o = opts || {};
    const isLive = Boolean(o.thinking || o.title === "思考中");
    const tb = document.createElement("div");
    tb.className = "think tl-think" + (o.expanded ? "" : " collapsed") + (isLive ? " is-thinking" : "");
    tb.dataset.chars = String(o.chars || 0);
    if (o.t0) tb._t0 = o.t0;
    const l = document.createElement("span");
    l.className = "lbl";
    l.innerHTML = renderThinkLabelHtml(o.title || "思考过程", o.meta || "");
    tb.appendChild(l);
    if (o.lazyText != null) {
      tb._lazyThink = o.lazyText;
      tb.dataset.thinkTitle = o.title || "思考过程";
      tb.dataset.thinkMeta = o.meta || "";
    } else {
      const body = document.createElement("div");
      body.className = "tl-think-body";
      body.textContent = o.text || "";
      tb.appendChild(body);
    }
    return tb;
  }
  async function syncPendingInteractions(opts) {
    if (!getToken()) return;
    opts = opts || {};
    try {
      const curQs = new URLSearchParams(location.search);
      const deepCid = curQs.get("approval") || "";
      const deepOtk = curQs.get("otk") || "";
      const q = new URLSearchParams();
      if (deepCid) {
        q.set("approval", deepCid);
        if (deepOtk) q.set("otk", deepOtk);
      } else if (store.session && !opts.all) {
        q.set("session", store.session);
      }
      const r = await fetch("/api/approval/pending?" + q.toString(), { headers: hdrs() });
      if (!r.ok) return;
      const d = await r.json().catch(() => ({}));
      const confirms = Array.isArray(d.confirms) ? d.confirms : [];
      const asks = Array.isArray(d.asks) ? d.asks : [];
      for (const c of confirms) {
        if (!c || !c.cid || _SEEN_PENDING_CIDS.has(c.cid)) continue;
        _SEEN_PENDING_CIDS.add(c.cid);
        if (c.deepLinkMatched && c.sid && c.sid !== store.session) {
          try {
            await openSession(c.sid);
          } catch (_) {
          }
        }
        askConfirm(c);
      }
      for (const a of asks) {
        if (!a || !a.qid || _SEEN_PENDING_QIDS.has(a.qid)) continue;
        _SEEN_PENDING_QIDS.add(a.qid);
        askUserModal(a);
      }
      if (deepCid) {
        try {
          const nu = new URL(location.href);
          nu.searchParams.delete("approval");
          nu.searchParams.delete("otk");
          history.replaceState(null, "", nu.pathname + nu.search + nu.hash);
        } catch (_) {
        }
      }
    } catch (_) {
    }
  }
  async function connectEvents(sid) {
    if (!getToken()) return;
    if (_evSource && _evSource.readyState !== 2) return;
    if (_evSource) {
      try {
        _evSource.close();
      } catch (e) {
      }
      _evSource = null;
    }
    const okCookie = await ensureAuthCookie();
    if (_evSource && _evSource.readyState !== 2) return;
    try {
      const url = okCookie ? "/api/events" : "/api/events?t=" + encodeURIComponent(getToken());
      const es = new EventSource(url);
      _evSource = es;
      es.onmessage = (e) => {
        let ev;
        try {
          ev = JSON.parse(e.data);
        } catch (err) {
          return;
        }
        if (qs.has("taskSpace")) {
          if (ev.hello || ev.modelsReady) return;
          if (ev.pendingApproval && ev.pendingApproval.sid !== session) return;
          if (ev.pendingAsk && ev.pendingAsk.sid !== session) return;
          if (ev.asyncReply && ev.asyncReply.session !== session) return;
        }
        if (ev.hello) {
          if (ev.loggedOut) {
            store._acpLoggedOut = true;
            fillModels([], { forceClear: true });
          } else if (Array.isArray(ev.models) && ev.models.length) {
            store._acpLoggedOut = false;
            fillModels(ev.models);
            if (store.session && !LIVE_STREAMS[store.session]) applySavedSessionModel(store.session);
          }
          if (ev.bootId) {
            if (store._serverBootId && ev.bootId !== store._serverBootId) {
              store._serverBootId = ev.bootId;
              syncServerAfterRestart("sse-boot");
            } else {
              store._serverBootId = ev.bootId;
            }
          }
          return;
        }
        if (Array.isArray(ev.modelsReady) && ev.modelsReady.length) {
          store._acpLoggedOut = false;
          fillModels(ev.modelsReady);
          if (store.session && !LIVE_STREAMS[store.session]) applySavedSessionModel(store.session);
          return;
        }
        if (ev.syncUpdated) {
          invalidateSessionCache(ev.syncUpdated.session || "");
          refreshSessions();
          if (ev.syncUpdated.session && ev.syncUpdated.session === store.session && !LIVE_STREAMS[store.session]) {
            syncSessionFromServer(store.session, { force: true, toastText: "🔄 已实时同步另一端新消息" });
          }
          return;
        }
        if (ev.needsReload || ev.uiUpdated) {
          checkWebUpdate();
          return;
        }
        if (ev.pendingApproval && ev.pendingApproval.cid && !_SEEN_PENDING_CIDS.has(ev.pendingApproval.cid)) {
          _SEEN_PENDING_CIDS.add(ev.pendingApproval.cid);
          askConfirm(ev.pendingApproval);
          return;
        }
        if (ev.pendingAsk && ev.pendingAsk.qid && !_SEEN_PENDING_QIDS.has(ev.pendingAsk.qid)) {
          _SEEN_PENDING_QIDS.add(ev.pendingAsk.qid);
          askUserModal(ev.pendingAsk);
          return;
        }
        if (ev.asyncReply && ev.asyncReply.message) {
          const ar = ev.asyncReply;
          invalidateSessionCache(ar.session || "");
          if (ar.session === store.session && !LIVE_STREAMS[store.session]) {
            const m = ar.message;
            if (isDuplicateAssistantMsg(m.text || "")) return;
            const { w, b } = addMsg("assistant", "", m.model || "");
            b.dataset.rawSig = normTextSig(m.text || "");
            b.innerHTML = md(m.text || "");
            log.scrollTop = log.scrollHeight;
            toast("📩 收到一条后台主动回复");
            loadSessionUsage();
          } else {
            toast("📩 后台会话收到主动回复");
          }
        }
      };
    } catch (e) {
    }
  }
  function _renderBgLiveProgress(sid, d, bubbleEl) {
    if (sid !== store.session) return;
    const tipEl = log.querySelector(".tip");
    if (tipEl) tipEl.remove();
    let wrap = log.querySelector('.msg.a[data-bg-live="1"]');
    let bEl = bubbleEl && bubbleEl.isConnected ? bubbleEl : null;
    if (!bEl) {
      if (!wrap) {
        const lastEl = log.lastElementChild;
        if (lastEl && lastEl.classList && lastEl.classList.contains("msg") && lastEl.classList.contains("a") && !lastEl.dataset.bgLive) {
          const lb = lastEl.querySelector(".bub") || lastEl.querySelector(".b");
          const lt = lb ? (lb.textContent || "").trim() : "";
          if (!lt || lt.includes("该轮仅执行了工具调用或被中断")) {
            lastEl.remove();
          }
        }
        const created = addMsg("assistant", "", d.live && d.live.model || "");
        wrap = created.w;
        wrap.dataset.bgLive = "1";
        bEl = created.b;
        bEl.classList.add("cur");
      } else {
        bEl = wrap.querySelector(".bub") || wrap.querySelector(".b");
      }
    } else {
      wrap = bEl.closest(".msg.a");
    }
    if (!wrap || !bEl) return;
    const live = d.live || null;
    const runItem = Array.isArray(d.running) ? d.running.find((r) => (r.sid || r.session) === sid) : null;
    const elapsed = live && live.elapsed != null ? live.elapsed : runItem ? runItem.elapsed : 0;
    const thinkSec = live && live.thinkSec != null ? live.thinkSec : 0;
    const thinkChars = live && live.thinkChars || 0;
    const stickLog = log.scrollHeight - log.scrollTop - log.clientHeight < 120;
    if (live && live.thinkTail && CFG.showThinking) {
      let tb = wrap.querySelector('.think[data-bg-think="1"]');
      if (!tb) {
        let localHave = 0;
        wrap.querySelectorAll('.think:not([data-bg-think="1"])').forEach((el) => {
          localHave += Number(el.dataset.chars || 0);
        });
        tb = createThinkCapsule({ title: "后台思考中", meta: "", text: "" });
        tb.dataset.bgThink = "1";
        tb._have = localHave;
        wrap.insertBefore(tb, bEl);
      }
      const stickThink = !tb.classList.contains("collapsed") && tb.scrollHeight - tb.scrollTop - tb.clientHeight < 48;
      const l = tb.querySelector(".lbl");
      if (l) {
        const tPart = thinkSec > 0 ? _fmtThinkSec(thinkSec) : _fmtElapsed(elapsed);
        const mParts = [tPart];
        if (thinkChars) mParts.push(fmtN(thinkChars) + " 字");
        l.innerHTML = renderThinkLabelHtml("后台思考中", mParts.join(" · "));
      }
      const bodyEl = tb.querySelector(".tl-think-body") || tb;
      const tail = live.thinkTail;
      const have = Number(tb._have || 0);
      if (thinkChars > have) {
        const gap = thinkChars - have;
        const add = gap <= tail.length ? tail.slice(tail.length - gap) : "……（中间 " + fmtN(gap - tail.length) + " 字暂未加载，完成后在历史中校准完整思考）……\n\n" + tail;
        bodyEl.appendChild(document.createTextNode(add));
        tb._have = thinkChars;
      } else if (thinkChars < have && !tb._reset) {
        tb._reset = true;
        if (bodyEl === tb) {
          while (tb.childNodes.length > 1) tb.removeChild(tb.lastChild);
          tb.appendChild(document.createTextNode(tail));
        } else {
          bodyEl.textContent = tail;
        }
        tb._have = thinkChars;
      }
      if (stickThink) tb.scrollTop = tb.scrollHeight;
    }
    if (live && Array.isArray(live.tools) && live.tools.length && CFG.showTools) {
      let tbox = wrap.querySelector('.tools[data-bg-tools="1"]');
      if (!tbox) {
        tbox = document.createElement("div");
        tbox.className = "tools";
        tbox.dataset.bgTools = "1";
        wrap.insertBefore(tbox, bEl);
      }
      const sig = live.tools.map((t) => (t.id || t.tool_call_id || "") + ":" + (t.title || "") + ":" + (t.status || "") + ":" + (t.duration_ms || "") + ":" + (t.exit_code ?? "")).join("|");
      if (tbox.dataset.sig !== sig) {
        tbox.dataset.sig = sig;
        tbox.innerHTML = "";
        live.tools.forEach((t) => {
          const { item } = createToolTimelineEntry(t);
          tbox.appendChild(item);
        });
      }
    }
    const bodyHtml = live && live.text ? md(live.text) : "";
    const statusText = "任务仍在服务器后台运行 · 已用 " + _fmtElapsed(elapsed) + (thinkChars ? " · 已思考 " + fmtN(thinkChars) + " 字" : "") + "（已恢复实时尾部进度快照，完成后自动校准完整历史）";
    bEl.innerHTML = bodyHtml + '<p class="bg-sync-note">' + iconSvg("loader", { size: 13, cls: "tl-spin" }) + "<span>" + esc(statusText) + "</span></p>";
    bEl.classList.add("cur");
    if (stickLog) log.scrollTop = log.scrollHeight;
  }
  function watchBackendSession(sid, bubbleEl) {
    if (!sid) return;
    if (_BG_WATCHERS[sid]) {
      clearInterval(_BG_WATCHERS[sid].timer);
      delete _BG_WATCHERS[sid];
    }
    const startedAt = Date.now();
    const state = { sid, timer: null, busy: false, active: true };
    const tick = async () => {
      if (state.busy) return;
      if (LIVE_STREAMS[sid] || Date.now() - startedAt > 36e5) {
        clearInterval(state.timer);
        if (_BG_WATCHERS[sid] === state) delete _BG_WATCHERS[sid];
        syncStreamUI();
        return;
      }
      state.busy = true;
      try {
        const r = await fetch("/api/running?session=" + encodeURIComponent(sid), { headers: hdrs(), cache: "no-store" });
        if (!r.ok) return;
        const d = await r.json().catch(() => null);
        if (_BG_WATCHERS[sid] !== state || LIVE_STREAMS[sid]) return;
        if (!d || typeof d.active !== "boolean") return;
        if (d.active) {
          _renderBgLiveProgress(sid, d, bubbleEl);
          syncStreamUI();
          renderRuntimePill();
          return;
        }
        state.active = false;
        clearInterval(state.timer);
        if (_BG_WATCHERS[sid] === state) delete _BG_WATCHERS[sid];
        if (sid === store.session) {
          log.querySelectorAll('.msg.a[data-bg-live="1"]').forEach((el) => el.remove());
          await syncSessionFromServer(sid, { force: true, toastText: "✅ 后台任务已完成，已自动校准完整历史" });
        } else {
          toast("✅ 后台会话已完成回复");
        }
        syncStreamUI();
        refreshSessions();
        refreshRuntimeStatus().catch(() => {
        });
      } catch (_) {
      } finally {
        state.busy = false;
      }
    };
    state.timer = setInterval(tick, 2e3);
    _BG_WATCHERS[sid] = state;
    tick();
  }
  var _resumeInflight = null;
  var _lastResumeAt = 0;
  var _wasOffline = false;
  var RESUME_THROTTLE_MS = 1200;
  function resumeVisibleSession(reason, opts) {
    const o = typeof reason === "object" && reason !== null ? reason : opts || {};
    const why = typeof reason === "string" && reason ? reason : o.reason || "resume";
    if (!hasToken()) return Promise.resolve({ skipped: "no-token" });
    if (document.visibilityState && document.visibilityState !== "visible" && !o.force) {
      return Promise.resolve({ skipped: "hidden" });
    }
    if (_resumeInflight) return _resumeInflight;
    const now = Date.now();
    const bypassThrottle = Boolean(o.force || why === "online" || _wasOffline);
    if (!bypassThrottle && now - _lastResumeAt < RESUME_THROTTLE_MS) {
      return Promise.resolve({ skipped: "throttled" });
    }
    _lastResumeAt = now;
    const cameFromOffline = _wasOffline || why === "online";
    if (why === "online") _wasOffline = false;
    _resumeInflight = (async () => {
      const result = { reason: why, statusRefreshed: false, mode: "idle" };
      try {
        if (!_evSource || _evSource.readyState === 2) {
          connectEvents(store.session);
        }
        renderRuntimePill();
        renderSlotCapsule();
        const rtPromise = refreshRuntimeStatus().then((d) => {
          result.statusRefreshed = Boolean(d);
        }).catch(() => {
        });
        const pendingPromise = syncPendingInteractions({ all: true }).catch(() => {
        });
        if (!store.OFFICIAL_MODELS.length && !store._acpLoggedOut) {
          syncServerAfterRestart("resume-empty-models");
        }
        const sid = store.session;
        const sk = curStreamKey();
        if (!sid && !sk) {
          await Promise.all([rtPromise, pendingPromise]);
          return result;
        }
        const st = sid && LIVE_STREAMS[sid] || sk && LIVE_STREAMS[sk];
        if (st) {
          result.mode = "live-stream";
          if (st.checkZombie && (cameFromOffline || Date.now() - (st.lastRxAt || 0) > 6e3)) {
            await st.checkZombie(true, cameFromOffline);
          }
          await Promise.all([rtPromise, pendingPromise]);
          return result;
        }
        try {
          const r = await fetch("/api/running?session=" + encodeURIComponent(sid), { headers: hdrs(), cache: "no-store" });
          if (r.ok) {
            const d = await r.json().catch(() => ({}));
            if (d.active) {
              result.mode = "bg-tail-snapshot";
              _renderBgLiveProgress(sid, d, null);
              if (!_BG_WATCHERS[sid]) {
                toast("🔄 已接回后台实时尾部快照，完成后自动校准历史");
                watchBackendSession(sid, null);
              }
              syncStreamUI();
            } else {
              result.mode = "history-calibrated";
              if (_BG_WATCHERS[sid]) {
                clearInterval(_BG_WATCHERS[sid].timer);
                delete _BG_WATCHERS[sid];
              }
              const hadBgLive = Boolean(log.querySelector('.msg.a[data-bg-live="1"]'));
              if (hadBgLive) {
                log.querySelectorAll('.msg.a[data-bg-live="1"]').forEach((el) => el.remove());
              }
              await syncSessionFromServer(sid, {
                force: hadBgLive || cameFromOffline || Boolean(o.force),
                toastText: "✅ 已自动同步并校准后台完成的完整回复"
              });
              syncStreamUI();
            }
          }
        } catch (_) {
        }
        await Promise.all([rtPromise, pendingPromise]);
        return result;
      } finally {
        _resumeInflight = null;
      }
    })();
    return _resumeInflight;
  }
  function curStreamKey() {
    return store.session || (store.useRelay ? "relay:" + (store.relaySid || store.useRelay.provider) : "");
  }
  function isCurrentStreaming() {
    const k = curStreamKey();
    return Boolean(k && LIVE_STREAMS[k] || store.session && _BG_WATCHERS[store.session] && _BG_WATCHERS[store.session].active);
  }
  function syncStreamUI() {
    const on = isCurrentStreaming();
    if (sendBtn.disabled !== on) sendBtn.disabled = on;
    const footer = sendBtn.closest("footer");
    if (footer.hasAttribute("data-running") !== on) footer.toggleAttribute("data-running", on);
    const busyBar = $("busyBar");
    if (busyBar) {
      const display = on && store.useRelay ? "flex" : "none";
      if (busyBar.style.display !== display) busyBar.style.display = display;
    }
    document.querySelectorAll(".sess").forEach((el) => {
      const sid = el.dataset.sid;
      const run = Boolean(sid && (LIVE_STREAMS[sid] || _BG_WATCHERS[sid] && _BG_WATCHERS[sid].active));
      let dot2 = el.querySelector(".run-dot");
      if (run && !dot2) {
        dot2 = document.createElement("span");
        dot2.className = "run-dot";
        dot2.textContent = "● 生成中";
        dot2.style.cssText = "font-size:10.5px;color:var(--ok);font-weight:600;margin-left:6px";
        const dEl = el.querySelector(".d");
        if (dEl) dEl.appendChild(dot2);
      } else if (!run && dot2) {
        dot2.remove();
      }
    });
  }
  async function send() {
    if (qs.has("taskSpace") && document.body.dataset.taskSpaceReady !== "true") {
      toast("子空间尚未加载成功，未发送任何模型请求");
      return;
    }
    if ($("modePicker").open || $("executionModePicker").open || store.dispatchGateBusy || taskSpaces && taskSpaces.isOpen() || dispatchBoard && dispatchBoard.isOpen()) return;
    if (store._pendingNewSessionPromise) {
      try {
        await store._pendingNewSessionPromise;
      } catch (_) {
      }
    }
    const hadNoSession = !store.session;
    syncSessionComposeBucket(store.session);
    const rawInp = inp.value.trim();
    const quotesSnap = store.citedQuotes.slice();
    const text = (formatCitationsPrefix(quotesSnap) + rawInp).trim();
    if (store.attached.some((a) => a && a._uploading)) {
      toast("图片正在秒传中，请稍候 1 秒…");
      return;
    }
    if (!text && !store.attached.length || isCurrentStreaming()) return;
    if (!dispatchBoard) {
      toast("模型调度组件未加载，请刷新页面后再发送");
      return;
    }
    const draftStamp = dispatchDraftStamp();
    const baseRoute = dispatchCurrentRoute();
    let dispatchChoice;
    store.dispatchGateBusy = true;
    try {
      dispatchChoice = await dispatchBoard.beforeSend(inp.value);
    } finally {
      store.dispatchGateBusy = false;
    }
    if (!dispatchChoice) return;
    if (!modelSelection.canSend(dispatchChoice.route, dispatchChoice.once)) return;
    if (dispatchDraftStamp() !== draftStamp && dispatchChoice.once) {
      toast("草稿、附件或会话已变化，请重新确认后发送");
      return;
    }
    const draftBefore = JSON.parse(draftStamp), draftAfter = JSON.parse(dispatchDraftStamp());
    draftBefore[2] = draftAfter[2];
    draftBefore[3] = draftAfter[3];
    if (JSON.stringify(draftBefore) !== JSON.stringify(draftAfter)) {
      toast("草稿、附件或会话已变化，请重新确认后发送");
      return;
    }
    if (!store.useRelay && !store.session) {
      await newSession();
      if (!store.useRelay && !store.session) return;
      if (hadNoSession && store.session) migrateNewComposeToSession(store.session);
    }
    const chosenRoute = dispatchChoice.route;
    if (!modelSelection.canSend(chosenRoute, dispatchChoice.once)) return;
    const myRelay = chosenRoute.provider ? { provider: chosenRoute.provider, model: chosenRoute.model, name: chosenRoute.name, effort: chosenRoute.effort || null } : null;
    const myEffortVal = chosenRoute.effort || "";
    const dispatchModel = chosenRoute.model;
    if (dispatchChoice.once && store.session) saveSessionModel(store.session, baseRoute.provider ? "relay:" + baseRoute.provider + ":" + baseRoute.model : baseRoute.model, baseRoute.effort);
    if (dispatchChoice.once) toast("本条使用：" + chosenRoute.name + " · " + dispatchModel + "；会话默认模型不变");
    const mySid = myRelay ? store.session || store.relaySid : store.session;
    if (hadNoSession && mySid) migrateNewComposeToSession(mySid);
    const myBucket = _getComposeBucket(mySid || store.session || "__new__");
    const myKey = store.session || (myRelay ? "relay:" + (mySid || myRelay.provider) : "");
    const myModelVal = myRelay ? "relay:" + myRelay.provider + ":" + myRelay.model : dispatchModel;
    if (!myKey || LIVE_STREAMS[myKey]) return;
    if (mySid && _STOPPING_PROMISES[mySid]) {
      try {
        await _STOPPING_PROMISES[mySid];
      } catch (_) {
      }
    }
    if (!dispatchChoice.once && mySid && myModelVal) saveSessionModel(mySid, myModelVal, myEffortVal);
    invalidateSessionCache(store.session);
    const isViewingMine = () => curStreamKey() === myKey;
    inp.value = "";
    autoGrow();
    const files = myBucket.attached.filter((a) => a && (a.path || a.url) && !a._uploading);
    myBucket.citedQuotes.length = 0;
    myBucket.attached.length = 0;
    saveDraft("", mySid || store.session);
    if (_composeBucketKey(store.session) === _composeBucketKey(mySid || store.session)) renderChips();
    const userDisplay = text + (files.length ? (text ? "\n" : "") + "📎 " + files.map((a) => a.name).join(", ") : "");
    const { w: userW, b: userB } = addMsg("user", userDisplay);
    appendMsgFiles(userW, userB, files, true);
    const { w, b } = addMsg("assistant", "", myRelay ? (myRelay.name || myRelay.provider) + " · " + myRelay.model : "");
    b.classList.add("cur");
    let thinkBox = null, thinkBoxes = [], thinkLastLbl = 0, thinkTicker = null, thinkTotalMs = 0, serverThinkSec = 0, lastStreamKind = "", toolsBox = null, stageBox = null, stageTimer = null, stageStart = Date.now(), out = "";
    let mdDirty = false, mdRaf = 0, mdLastAt = 0, streamErrMsg = "", streamAborted = false;
    let frozenBlocks = [], frozenHtml = [], frozenWrap = null, liveTail = null;
    let liveTailHtml = "", mdRenderedHtml = "", mdFinalSource = null, mdTimer = 0, mdLastDur = 0;
    const nearBottom = () => log.scrollHeight - log.scrollTop - log.clientHeight < 120;
    const splitClosedBlocks = (src) => window.AgMath && window.AgMath.splitClosedBlocks ? window.AgMath.splitClosedBlocks(src) : { closed: [], tail: src || "" };
    const flushMd = (force) => {
      if (!force && !mdDirty) return;
      if (force && mdFinalSource === out) return;
      mdDirty = false;
      if (mdRaf) {
        cancelAnimationFrame(mdRaf);
        mdRaf = 0;
      }
      if (mdTimer) {
        clearTimeout(mdTimer);
        mdTimer = 0;
      }
      const _tFlush0 = performance.now();
      const stick = isViewingMine() && nearBottom();
      {
        const { closed, tail } = splitClosedBlocks(out);
        if (!closed.length) {
          const html = md(out);
          if (frozenWrap || mdRenderedHtml !== html) b.innerHTML = html;
          frozenBlocks = [];
          frozenHtml = [];
          frozenWrap = null;
          liveTail = null;
          liveTailHtml = "";
          mdRenderedHtml = html;
        } else {
          if (!frozenWrap || !b.contains(frozenWrap)) {
            b.innerHTML = "";
            frozenWrap = document.createElement("div");
            frozenWrap.className = "md-frozen";
            liveTail = document.createElement("div");
            liveTail.className = "md-tail";
            b.appendChild(frozenWrap);
            b.appendChild(liveTail);
            frozenBlocks = [];
            frozenHtml = [];
            liveTailHtml = "";
          }
          let samePrefix = 0;
          while (samePrefix < frozenBlocks.length && samePrefix < closed.length && frozenBlocks[samePrefix] === closed[samePrefix]) {
            samePrefix++;
          }
          while (frozenBlocks.length > samePrefix) {
            frozenBlocks.pop();
            frozenHtml.pop();
            if (frozenWrap.lastElementChild) frozenWrap.lastElementChild.remove();
          }
          for (let i = samePrefix; i < closed.length; i++) {
            const seg = document.createElement("div");
            seg.className = "md-seg";
            const html = md(closed[i]);
            seg.innerHTML = html;
            frozenWrap.appendChild(seg);
            frozenBlocks.push(closed[i]);
            frozenHtml.push(html);
          }
          const tailHtml = tail ? md(tail) : "";
          if (tailHtml !== liveTailHtml) liveTail.innerHTML = tailHtml;
          liveTailHtml = tailHtml;
          mdRenderedHtml = frozenHtml.join("") + liveTailHtml;
        }
      }
      if (force) {
        const finalHtml = md(out);
        if (mdRenderedHtml !== finalHtml) {
          frozenBlocks = [];
          frozenHtml = [];
          frozenWrap = null;
          liveTail = null;
          liveTailHtml = "";
          b.innerHTML = finalHtml;
          mdRenderedHtml = finalHtml;
        }
      }
      mdFinalSource = force ? out : null;
      b.dataset.rawSig = normTextSig(out);
      if (stick) log.scrollTop = log.scrollHeight;
      if (force) repaintVisibleLog();
      mdLastDur = performance.now() - _tFlush0;
    };
    const scheduleMd = () => {
      mdDirty = true;
      if (mdRaf || mdTimer) return;
      if (mdLastDur <= 5.5) {
        mdRaf = requestAnimationFrame(() => {
          mdRaf = 0;
          flushMd(false);
        });
      } else {
        const paceMs = Math.min(34, Math.ceil(mdLastDur * 2));
        mdTimer = setTimeout(() => {
          mdTimer = 0;
          mdRaf = requestAnimationFrame(() => {
            mdRaf = 0;
            flushMd(false);
          });
        }, paceMs);
      }
    };
    let escShown = false;
    const ensureStageBox = () => {
      if (!stageBox) {
        stageBox = document.createElement("div");
        stageBox.className = "stage-bar";
        stageBox.innerHTML = '<span class="stage-dot"></span><span class="stage-lbl">正在处理…</span><span class="stage-prog"></span>' + (myRelay ? '<button type="button" class="conv-btn" title="不丢弃当前进度，进入强制收口直接给出当前最佳结论">⚡ 立刻收口</button>' : "") + '<span class="stage-sec">0s</span>';
        const cb = stageBox.querySelector(".conv-btn");
        if (cb) {
          cb.onclick = async () => {
            cb.disabled = true;
            cb.textContent = "⏳ 正在收口…";
            try {
              await fetch("/api/converge", { method: "POST", headers: hdrs(), body: JSON.stringify({ session: mySid }) });
              toast("⚡ 已通知引擎基于当前推导立即收口出答案");
            } catch (_) {
            }
          };
        }
        w.insertBefore(stageBox, b);
        stageStart = Date.now();
        stageTimer = setInterval(() => {
          if (stageBox) {
            const sEl = stageBox.querySelector(".stage-sec");
            if (sEl) sEl.textContent = Math.floor((Date.now() - stageStart) / 1e3) + "s";
          }
        }, 1e3);
      }
      return stageBox;
    };
    const updateStage = (st) => {
      if (!st || st.phase === "done" || !st.label) {
        if (stageTimer) {
          clearInterval(stageTimer);
          stageTimer = null;
        }
        if (stageBox) {
          stageBox.remove();
          stageBox = null;
        }
        return;
      }
      ensureStageBox();
      const lbl = stageBox.querySelector(".stage-lbl");
      if (lbl) lbl.textContent = st.label;
    };
    const toolEls = {}, toolRes = {};
    const myCtrl = new AbortController();
    const t0 = Date.now();
    let zombieHandedOff = false, zombieChecking = false, zombieTimer = null, localThinkChars = 0;
    const liveRec = {
      key: myKey,
      sid: mySid,
      isRelay: Boolean(myRelay),
      relay: myRelay,
      ctrl: myCtrl,
      userW,
      userText: text,
      w,
      b,
      t0,
      lastRxAt: Date.now(),
      checkZombie: null
    };
    liveRec.checkZombie = async (fromResume, forceNow) => {
      if (zombieHandedOff || zombieChecking || !mySid || LIVE_STREAMS[myKey] !== liveRec) return;
      const idleMs = Date.now() - (liveRec.lastRxAt || t0);
      if (!forceNow && idleMs < (fromResume ? 6e3 : 6e4)) return;
      zombieChecking = true;
      try {
        const rr = await fetch("/api/running?session=" + encodeURIComponent(mySid), { headers: hdrs(), cache: "no-store" });
        if (!rr.ok || zombieHandedOff || LIVE_STREAMS[myKey] !== liveRec) return;
        const rd = await rr.json().catch(() => ({}));
        const stillIdle = Date.now() - (liveRec.lastRxAt || t0);
        if (!forceNow && stillIdle < (fromResume ? 5e3 : 12e3)) return;
        if (rd.active) {
          const lv = rd.live || {};
          const ahead = (lv.thinkChars || 0) > localThinkChars + 60 || (lv.text || "").length > out.length + 10 || Array.isArray(lv.tools) && lv.tools.length > Object.keys(toolEls).length;
          if (forceNow || ahead || stillIdle >= (fromResume ? 15e3 : 45e3)) {
            zombieHandedOff = true;
            if (zombieTimer) {
              clearInterval(zombieTimer);
              zombieTimer = null;
            }
            delete LIVE_STREAMS[myKey];
            try {
              updateStage(null);
            } catch (_) {
            }
            try {
              myCtrl.abort();
            } catch (_) {
            }
            _renderBgLiveProgress(mySid, rd, b);
            watchBackendSession(mySid, b);
            toast("🔄 切回前台已无缝接续后台实时进度");
          }
        } else if (forceNow || stillIdle >= (fromResume ? 8e3 : 2e4)) {
          zombieHandedOff = true;
          if (zombieTimer) {
            clearInterval(zombieTimer);
            zombieTimer = null;
          }
          delete LIVE_STREAMS[myKey];
          try {
            updateStage(null);
          } catch (_) {
          }
          try {
            myCtrl.abort();
          } catch (_) {
          }
          await syncSessionFromServer(mySid, { force: true, toastText: forceNow ? "🔄 服务已重启，已同步中断前抢救的进度" : "✅ 后台任务已完成，已自动同步完整回复" });
        }
      } catch (_) {
      } finally {
        zombieChecking = false;
      }
    };
    LIVE_STREAMS[myKey] = liveRec;
    zombieTimer = setInterval(() => {
      liveRec.checkZombie(false);
    }, 8e3);
    syncStreamUI();
    const myMode = store.CHAT_MODE || "agent";
    const myCouncil = store.NEXT_COUNCIL;
    if (store.NEXT_COUNCIL) {
      store.NEXT_COUNCIL = false;
      renderModeBar();
    }
    try {
      let r;
      if (myRelay) {
        r = await fetch("/api/relay/prompt", {
          method: "POST",
          headers: hdrs(),
          signal: myCtrl.signal,
          body: JSON.stringify({
            provider: myRelay.provider,
            model: myRelay.model,
            session: mySid,
            text,
            mode: myMode,
            council: myCouncil,
            files: files.map((a) => ({ path: a.path, url: a.url, mime: a.mime, name: a.name })),
            effort: myEffortVal || null
          })
        });
      } else {
        r = await fetch("/api/prompt", {
          method: "POST",
          headers: hdrs(),
          signal: myCtrl.signal,
          body: JSON.stringify({ session: mySid, text, files, mode: myMode, council: myCouncil, model: myModelVal || void 0 })
        });
      }
      if (!r.ok) {
        let errTxt = "";
        try {
          const rawErr = await r.text();
          try {
            const j = JSON.parse(rawErr);
            errTxt = j.error || rawErr.slice(0, 300);
          } catch (_) {
            const trimmed = rawErr.trim();
            if (/^<(?:!doctype|html)\b/i.test(trimmed)) {
              const tm = trimmed.match(/<title[^>]*>([^<]{1,120})<\/title>/i);
              const title = tm ? tm[1].replace(/\s+/g, " ").trim() : "";
              const isCf = /cloudflare|cf-ray|ie6 oldie/i.test(trimmed);
              const tag = isCf ? "Cloudflare 网关异常" : "网关返回 HTML 错误页";
              errTxt = "HTTP " + r.status + " (" + tag + (title ? ": " + title : "") + ")，请刷新页面或稍后重试";
            } else {
              errTxt = trimmed ? "HTTP " + r.status + ": " + trimmed.slice(0, 300) : "HTTP " + r.status;
            }
          }
        } catch (_) {
        }
        b.classList.remove("cur");
        throw new Error(errTxt || "HTTP " + r.status);
      }
      if (!dispatchChoice.once && mySid && myModelVal) saveSessionModel(mySid, myModelVal, myEffortVal);
      if (mySid && !store.allSessions.some((x) => x.sessionId === mySid)) {
        setTimeout(() => refreshSessions(), 300);
      }
      const reader = r.body.getReader(), dec = new TextDecoder();
      let buf = "", meta = "", verifyShown = false, streamDone = false;
      while (!streamDone) {
        const { done, value } = await reader.read();
        if (done) break;
        liveRec.lastRxAt = Date.now();
        buf += dec.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf("\n\n")) >= 0) {
          const raw = buf.slice(0, i).trim();
          buf = buf.slice(i + 2);
          if (!raw.startsWith("data:")) continue;
          let ev;
          try {
            ev = JSON.parse(raw.slice(5).trim());
          } catch (e) {
            continue;
          }
          if (ev.error) {
            streamErrMsg = String(ev.error);
            if (mdRaf) {
              clearTimeout(mdRaf);
              mdRaf = 0;
            }
            mdDirty = false;
            b.innerHTML = (out ? md(out) + "\n" : "") + '<p style="color:var(--err)">[错误] ' + esc(streamErrMsg) + "</p>";
            continue;
          }
          if (ev.verifyUrl && !verifyShown) {
            verifyShown = true;
            store.ACCT_INFO.verifyUrl = ev.verifyUrl;
            w.appendChild(makeVerifyBanner(ev.verifyUrl));
            continue;
          }
          if (ev.checkpoint) {
            const ckEl = renderCheckpointCard(ev.checkpoint);
            if (ckEl) w.appendChild(ckEl);
            continue;
          }
          if (ev.confirm) {
            askConfirm(ev.confirm);
            continue;
          }
          if (ev.ask) {
            askUserModal(ev.ask);
            continue;
          }
          if (ev.stage) {
            updateStage(ev.stage);
            continue;
          }
          if (ev.progress) {
            const pg = ev.progress;
            ensureStageBox();
            const pEl = stageBox && stageBox.querySelector(".stage-prog");
            if (pEl) {
              const parts = [];
              if (pg.seg > 1) parts.push("续算 #" + pg.seg);
              if (pg.used && pg.budget) parts.push(fmtN(pg.used) + "/" + fmtN(pg.budget));
              if (pg.level >= 2) parts.push("⚠️ 疑似绕圈(L" + pg.level + ")");
              else if (pg.level === 1) parts.push("进展监测中");
              if (typeof pg.cache_hit === "number") parts.push("缓存 " + Math.round(pg.cache_hit * 100) + "%");
              pEl.textContent = parts.length ? "· " + parts.join(" · ") : "";
            }
            if (pg.escalate_hint && !escShown) {
              escShown = true;
              const ec = document.createElement("div");
              ec.className = "esc-card";
              ec.innerHTML = '<span>💡 检测到模型正在纯对话中“脑内模拟运行代码”，切换为 Agent 模式可直接调用真实 Python 终端秒算精确值</span><button type="button" class="conv-btn">🛠️ 切到 Agent 模式</button>';
              ec.querySelector("button").textContent = "选择 Agent 模式…";
              ec.querySelector("button").onclick = () => openModePicker("agent");
              w.insertBefore(ec, b);
            }
            continue;
          }
          if (ev.ladder) {
            ensureStageBox();
            const lbl = stageBox && stageBox.querySelector(".stage-lbl");
            if (lbl && ev.ladder.level) lbl.textContent = "收敛监测升至 " + ev.ladder.level + "…";
            continue;
          }
          if (ev.seam) {
            ensureStageBox();
            const pEl = stageBox && stageBox.querySelector(".stage-prog");
            if (pEl && ev.seam.overlap_chars) pEl.textContent = "· 无缝缝合（已削去重复 " + ev.seam.overlap_chars + " 字）";
            continue;
          }
          if (Array.isArray(ev.attachments)) {
            const receipt = document.createElement("details");
            receipt.className = "attachment-receipt";
            receipt.style.cssText = "font-size:13px;color:var(--dim);padding:8px 0;line-height:1.6";
            const summary = document.createElement("summary");
            summary.textContent = "附件装配回执 · " + ev.attachments.length + "项（不代表模型已理解）";
            summary.style.minHeight = "44px";
            receipt.appendChild(summary);
            for (const item of ev.attachments) {
              const line = document.createElement("div");
              const labels = { visual: "已装配图像", text: "已装配正文", partial: "仅装配部分正文", unavailable: "未能装配正文", failed: "未能装配" };
              line.textContent = (item.history ? "历史 · " : "") + item.name + "：" + (labels[item.status] || item.status) + (item.images ? " · " + item.images + "张图" : "") + (item.totalPages ? " · 图像页 " + (item.pages || []).join(",") + "/" + item.totalPages : "") + (item.reason ? " · " + item.reason : "");
              receipt.appendChild(line);
            }
            w.insertBefore(receipt, b);
            continue;
          }
          if (ev.compress) {
            const cd = document.createElement("div");
            cd.style.cssText = "align-self:center;font-size:11.5px;color:var(--dim2);background:var(--bg3);border:1px solid var(--line);border-radius:14px;padding:4px 12px;margin:4px 0";
            const tag = ev.compress.mode === "acp_auto" ? "（官方同窗口高保真接管）" : "";
            const arch = ev.compress.archive ? " · 归档 " + ev.compress.archive : "";
            cd.textContent = ev.compress.deferred ? "📦 暂缓自动压缩：" + (ev.compress.reason || "完整交接未通过，保持原会话") : "📦 早期对话已压缩为 " + ev.compress.chars + " 字摘要（归档 " + ev.compress.dropped + " 条" + arch + "）" + tag;
            cd.title = ev.compress.deferred ? "未截断历史，未切换模型或供应商" : "最近 " + ev.compress.kept + " 条保留原文";
            if (isViewingMine()) {
              log.appendChild(cd);
              scroll();
            }
            continue;
          }
          const closeCurrentThinkBox = () => {
            if (!thinkBox || thinkBox.dataset.closed === "1") return;
            thinkBox.dataset.closed = "1";
            thinkBox.classList.remove("is-thinking");
            const dtMs = Math.max(100, Date.now() - (thinkBox._t0 || Date.now()));
            thinkBox._sec = dtMs / 1e3;
            thinkTotalMs += dtMs;
            const prevL = thinkBox.querySelector(".lbl");
            const prevN = Number(thinkBox.dataset.chars || 0);
            if (prevL) {
              const metaBits = [_fmtThinkSec(thinkBox._sec)];
              if (prevN) metaBits.push(fmtN(prevN) + " 字");
              updateThinkLabelInPlace(prevL, "思考过程", metaBits.join(" · "));
            }
          };
          const refreshThinkLiveLbl = (tb) => {
            if (!tb || tb.dataset.closed === "1") return;
            tb.classList.add("is-thinking");
            const l = tb.querySelector(".lbl");
            if (!l) return;
            const curSec = Math.max(0, (Date.now() - (tb._t0 || Date.now())) / 1e3);
            const curChars = Number(tb.dataset.chars || 0);
            const metaBits = [_fmtThinkSec(curSec)];
            if (curChars) metaBits.push(fmtN(curChars) + " 字");
            updateThinkLabelInPlace(l, "思考中", metaBits.join(" · "));
          };
          if (ev.think && CFG.showThinking) {
            const needNewThink = !thinkBox || lastStreamKind === "tool";
            if (needNewThink) {
              if (thinkBox) closeCurrentThinkBox();
              const stickLog = isViewingMine() && nearBottom();
              thinkBox = createThinkCapsule({ title: "思考中", meta: "0.0秒", t0: Date.now(), chars: 0, text: "" });
              w.insertBefore(thinkBox, b);
              thinkBoxes.push(thinkBox);
              thinkLastLbl = 0;
              if (!thinkTicker) {
                thinkTicker = setInterval(() => {
                  if (thinkBox && lastStreamKind === "think" && thinkBox.dataset.closed !== "1") {
                    refreshThinkLiveLbl(thinkBox);
                  }
                }, 250);
              }
              if (stickLog) log.scrollTop = log.scrollHeight;
            }
            const stickThink = !thinkBox.classList.contains("collapsed") && thinkBox.scrollHeight - thinkBox.scrollTop - thinkBox.clientHeight < 48;
            const tBody = thinkBox.querySelector(".tl-think-body") || thinkBox;
            const tn = tBody.lastChild;
            if (tn && tn.nodeType === 3) tn.appendData(ev.think);
            else tBody.appendChild(document.createTextNode(ev.think));
            const curChars = Number(thinkBox.dataset.chars || 0) + ev.think.length;
            thinkBox.dataset.chars = String(curChars);
            localThinkChars += ev.think.length;
            const nowMs = Date.now();
            if (nowMs - thinkLastLbl >= 220) {
              thinkLastLbl = nowMs;
              refreshThinkLiveLbl(thinkBox);
            }
            if (stickThink) thinkBox.scrollTop = thinkBox.scrollHeight;
            lastStreamKind = "think";
          }
          if (ev.tool && CFG.showTools) {
            if (!toolsBox || lastStreamKind === "think") {
              if (thinkBox && lastStreamKind === "think") closeCurrentThinkBox();
              toolsBox = document.createElement("div");
              toolsBox.className = "tools";
              w.insertBefore(toolsBox, b);
            }
            const id = ev.tool.tool_call_id || ev.tool.id || "t" + Math.random();
            let el = toolEls[id];
            if (!el) {
              const stickLog = isViewingMine() && nearBottom();
              const createdTool = createToolTimelineEntry(ev.tool);
              el = createdTool.el;
              toolsBox.appendChild(createdTool.item);
              toolEls[id] = el;
              toolRes[id] = createdTool.res;
              if (stickLog) log.scrollTop = log.scrollHeight;
            } else {
              updateToolTimelineEntry(el, toolRes[id], ev.tool);
            }
            window.__AGY_HOOKS__.emitTool(el, id, ev.tool);
            const tTitleLow = ((ev.tool.title || "") + " " + (ev.tool.args || "")).toLowerCase();
            if (/subagent|council|invoke_subagent|swarm/.test(tTitleLow)) {
              scheduleSubagentPillRefresh(mySid);
            }
            lastStreamKind = "tool";
          }
          if (ev.title) {
            if (isViewingMine()) hTitle.textContent = ev.title;
            refreshSessions();
          }
          if (ev.x) {
            if (thinkBox && lastStreamKind === "think" && thinkBox.dataset.closed !== "1") {
              closeCurrentThinkBox();
            }
            lastStreamKind = "text";
            out += ev.x;
            scheduleMd();
          }
          if (ev.ctx) {
            const merged = normalizeSessionCtx(ev.ctx);
            if (merged) {
              if (mySid) saveSessionCtx(mySid, merged);
              if (isViewingMine()) {
                store.CTX = merged;
                updateUsageBar();
              }
            }
          }
          if (ev.thinkSec && Number(ev.thinkSec) > 0) {
            serverThinkSec = Number(ev.thinkSec);
          }
          if (ev.u) {
            const u = ev.u;
            if (u.thinkSec && Number(u.thinkSec) > 0) serverThinkSec = Number(u.thinkSec);
            if (isViewingMine()) {
              if (u.rounds) {
                store.SESS_USAGE.in += u.in || 0;
                store.SESS_USAGE.out += u.out || 0;
                if (u.think) store.SESS_USAGE.think = (store.SESS_USAGE.think || 0) + u.think;
                if (u.cacheRead) store.SESS_USAGE.cacheRead = (store.SESS_USAGE.cacheRead || 0) + u.cacheRead;
                if (u.cacheWrite) store.SESS_USAGE.cacheWrite = (store.SESS_USAGE.cacheWrite || 0) + u.cacheWrite;
                if (u.visionTokens) store.SESS_USAGE.visionTokens = (store.SESS_USAGE.visionTokens || 0) + u.visionTokens;
                if (u.images) store.SESS_USAGE.images = (store.SESS_USAGE.images || 0) + u.images;
              } else {
                store.SESS_USAGE.in += u.in || 0;
                store.SESS_USAGE.out += u.out || 0;
                store.SESS_USAGE.think = (store.SESS_USAGE.think || 0) + (u.think || 0);
                store.SESS_USAGE.cacheRead = (store.SESS_USAGE.cacheRead || 0) + (u.cacheRead || 0);
                store.SESS_USAGE.cacheWrite = (store.SESS_USAGE.cacheWrite || 0) + (u.cacheWrite || 0);
              }
              if (u.cacheReported || u.cacheRead || u.cacheWrite) {
                store.SESS_USAGE.cacheReported = true;
              }
              const den = store.SESS_USAGE.in + (store.SESS_USAGE.cacheRead || 0);
              store.SESS_USAGE.cacheRate = store.SESS_USAGE.cacheReported ? den ? (store.SESS_USAGE.cacheRead || 0) / den * 100 : 0 : null;
              updateUsageBar();
            }
            const p = [];
            if (u.in) p.push("in " + fmtN(u.in));
            if (u.out) p.push("out " + fmtN(u.out));
            if (u.cacheRead) p.push("缓存 " + fmtN(u.cacheRead));
            if (u.think) p.push("思考 " + fmtN(u.think));
            if (u.contCount) p.push("续算 " + u.contCount + "次");
            if (u.seamTrimmed) p.push("无缝裁重 " + u.seamTrimmed + "字");
            if (u.requestedEffort && u.requestedEffort !== "default") {
              const effShow = u.effectiveEffort || "未知";
              p.push("档位 " + u.requestedEffort + (effShow !== u.requestedEffort ? "→" + effShow : ""));
            }
            if (u.degraded) p.push("⚠️ 降级/收口(" + u.degraded + ")");
            if (u.privacyMasked) p.push("🛡️ 本机已保护 " + u.privacyMasked + " 项");
            if (u.rounds) p.push(u.rounds + " 轮");
            meta = p.join(" · ");
          }
          if (ev.usageRecord) appendUsageRecord(w, ev.usageRecord);
          if (ev.session && myRelay && isViewingMine()) store.relaySid = ev.session;
          if (ev.done) {
            if (!streamErrMsg) flushMd(true);
            streamDone = true;
            break;
          }
        }
      }
      if (!streamDone && !streamErrMsg && !zombieHandedOff && mySid) {
        zombieHandedOff = true;
        if (zombieTimer) {
          clearInterval(zombieTimer);
          zombieTimer = null;
        }
        if (LIVE_STREAMS[myKey] === liveRec) delete LIVE_STREAMS[myKey];
        try {
          updateStage(null);
        } catch (_) {
        }
        b.innerHTML = (out ? md(out) + "\n" : "") + '<p class="bg-sync-note" style="color:var(--accent);font-size:12px;margin-top:8px">🔄 连接已由后台接管，任务继续在服务器执行，完成后自动同步完整回复…</p>';
        watchBackendSession(mySid, b);
        return;
      }
      if (!streamErrMsg) flushMd(true);
      if (thinkBox && thinkBox.dataset.closed !== "1") {
        thinkBox.dataset.closed = "1";
        const dtMs = Math.max(100, Date.now() - (thinkBox._t0 || Date.now()));
        thinkBox._sec = dtMs / 1e3;
        thinkTotalMs += dtMs;
      }
      const effThinkSec = serverThinkSec > 0 ? serverThinkSec : thinkTotalMs > 0 ? thinkTotalMs / 1e3 : 0;
      if (thinkBoxes.length === 1 && effThinkSec > 0) {
        thinkBoxes[0]._sec = effThinkSec;
      }
      const sec = ((Date.now() - t0) / 1e3).toFixed(1);
      const m = document.createElement("div");
      m.className = "meta";
      const timeBits = [];
      if (effThinkSec > 0) timeBits.push("思考 " + effThinkSec.toFixed(1) + "s");
      timeBits.push("总耗时 " + sec + "s");
      m.innerHTML = (meta ? "<span>" + esc(meta) + "</span>" : "") + "<span>" + esc(timeBits.join(" · ")) + "</span>";
      w.appendChild(m);
    } catch (e) {
      if (mdRaf) {
        clearTimeout(mdRaf);
        mdRaf = 0;
      }
      mdDirty = false;
      if (zombieHandedOff) {
      } else if (e.name === "AbortError") {
        streamAborted = true;
        b.innerHTML = (out ? md(out) + "\n" : "") + '<p style="color:var(--warn)">[已停止]</p>';
      } else {
        streamErrMsg = e.message || String(e);
        let handledByBg = false;
        if (mySid) {
          if (document.visibilityState === "hidden") {
            handledByBg = true;
            zombieHandedOff = true;
            streamErrMsg = "";
            if (LIVE_STREAMS[myKey] === liveRec) delete LIVE_STREAMS[myKey];
            b.innerHTML = (out ? md(out) + "\n" : "") + '<p class="bg-sync-note" style="color:var(--accent);font-size:12px;margin-top:8px">🔄 切后台期间任务继续在服务器执行，切回前台后将自动同步完整回复…</p>';
            watchBackendSession(mySid, b);
          } else {
            const waits = [0, 800, 2e3, 3500];
            for (const ms of waits) {
              if (ms) await new Promise((res) => setTimeout(res, ms));
              try {
                const rr = await fetch("/api/running?session=" + encodeURIComponent(mySid), { headers: hdrs(), cache: "no-store" });
                if (!rr.ok) continue;
                const rd = await rr.json().catch(() => ({}));
                if (rd.active) {
                  handledByBg = true;
                  zombieHandedOff = true;
                  streamErrMsg = "";
                  if (LIVE_STREAMS[myKey] === liveRec) delete LIVE_STREAMS[myKey];
                  _renderBgLiveProgress(mySid, rd, b);
                  watchBackendSession(mySid, b);
                  break;
                } else {
                  const synced = await syncSessionFromServer(mySid, { force: true, toastText: "✅ 后台任务已完成，已自动同步完整回复" });
                  if (synced) {
                    handledByBg = true;
                    zombieHandedOff = true;
                    streamErrMsg = "";
                    break;
                  }
                }
              } catch (_) {
              }
            }
          }
        }
        if (!handledByBg) {
          b.innerHTML = (out ? md(out) + "\n" : "") + '<p style="color:var(--err)">[请求失败] ' + esc(streamErrMsg) + "</p>";
          if (mySid) watchBackendSession(mySid, b);
        }
      }
    } finally {
      if (thinkTicker) {
        clearInterval(thinkTicker);
        thinkTicker = null;
      }
      if (zombieTimer) {
        clearInterval(zombieTimer);
        zombieTimer = null;
      }
      if (LIVE_STREAMS[myKey] === liveRec) delete LIVE_STREAMS[myKey];
      if (!zombieHandedOff) {
        b.classList.remove("cur");
        try {
          if (!streamErrMsg && !streamAborted && out) flushMd(true);
        } catch (_) {
        }
        try {
          updateStage(null);
        } catch (_) {
        }
        try {
          clearSessionConfirms(mySid);
        } catch (_) {
        }
        for (const tb of thinkBoxes) {
          if (tb.dataset.closed !== "1") {
            tb.dataset.closed = "1";
            tb._sec = Math.max(0.1, (Date.now() - (tb._t0 || Date.now())) / 1e3);
          }
          tb.classList.remove("is-thinking");
          const l = tb.querySelector(".lbl");
          const n = Number(tb.dataset.chars || 0);
          const mBits = [];
          if (tb._sec) mBits.push(_fmtThinkSec(tb._sec));
          if (n) mBits.push(fmtN(n) + " 字");
          if (l) updateThinkLabelInPlace(l, "思考过程", mBits.join(" · "));
        }
      }
      syncStreamUI();
      if (isViewingMine()) {
        if (nearBottom()) log.scrollTop = log.scrollHeight;
        if (!myRelay) loadSessionUsage();
      } else {
        const sObj = store.allSessions.find((x) => x.sessionId === mySid);
        toast("✅ 后台会话「" + (sObj && sObj.title || "对话").slice(0, 18) + "」已回复完成");
      }
      refreshSessions();
      refreshSubagentPill(mySid);
    }
  }
  var CONFIRM_QUEUE = [];
  var ACTIVE_CONFIRM = null;
  function clearSessionConfirms(sid) {
    if (!sid) return;
    for (let i = CONFIRM_QUEUE.length - 1; i >= 0; i--) {
      if (CONFIRM_QUEUE[i].sid === sid) CONFIRM_QUEUE.splice(i, 1);
    }
    if (ACTIVE_CONFIRM && ACTIVE_CONFIRM.c.sid === sid) {
      clearInterval(ACTIVE_CONFIRM.timer);
      ACTIVE_CONFIRM.el.remove();
      ACTIVE_CONFIRM = null;
      pumpConfirmQueue();
    }
  }
  function pumpConfirmQueue() {
    if (ACTIVE_CONFIRM || !CONFIRM_QUEUE.length) return;
    const c = CONFIRM_QUEUE.shift();
    const m = document.createElement("div");
    m.style.cssText = "position:fixed;inset:0;background:rgba(3,6,10,.82);z-index:90;display:flex;align-items:center;justify-content:center;padding:18px;backdrop-filter:blur(3px)";
    const box = document.createElement("div");
    box.style.cssText = "background:var(--bg2);border:1px solid " + (c.unallowable ? "var(--err)" : "var(--warn)") + ";border-radius:14px;max-width:540px;width:100%;padding:16px;display:flex;flex-direction:column;gap:10px;box-shadow:0 16px 40px rgba(0,0,0,.55)";
    let prettyArgs = c.args || "";
    try {
      prettyArgs = JSON.stringify(JSON.parse(prettyArgs), null, 2);
    } catch (_) {
    }
    const sObj = store.allSessions.find((x) => x.sessionId === c.sid);
    const sessLbl = sObj && sObj.title ? sObj.title.slice(0, 20) : c.sid ? c.sid.slice(0, 12) : "当前会话";
    const qNote = CONFIRM_QUEUE.length ? " · 队列还有 " + CONFIRM_QUEUE.length + " 条" : "";
    box.innerHTML = '<div style="display:flex;align-items:center;gap:8px;font-weight:700;font-size:15px;color:' + (c.unallowable ? "var(--err)" : "var(--warn)") + '"><span>🛡️ 高危操作审批确认</span>' + (c.unallowable ? '<span style="font-size:11px;padding:2px 7px;border-radius:999px;background:rgba(255,107,129,.18);color:var(--err)">不可豁免</span>' : "") + '<span style="flex:1"></span><span class="cfm-cd" style="font-size:11.5px;color:var(--dim2);font-weight:400">300s</span></div><div style="font-size:11.5px;color:var(--dim2)">来源会话：' + esc(sessLbl) + esc(qNote) + '</div><div style="font-size:12.5px;color:var(--dim)">原因：' + esc(c.reason || "高危命令或敏感路径操作") + '</div><div style="font-size:12px;color:var(--acc);font-family:ui-monospace,monospace">工具：' + esc(c.tool || "") + '</div><pre style="background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:10px;font-size:12px;max-height:240px;overflow:auto;margin:0;white-space:pre-wrap;word-break:break-word;font-family:ui-monospace,Menlo,monospace">' + esc(prettyArgs) + "</pre>";
    const row = document.createElement("div");
    row.style.cssText = "display:flex;gap:8px;flex-wrap:wrap";
    const no = document.createElement("button");
    no.type = "button";
    no.className = "btn";
    no.textContent = "拒绝";
    no.style.flex = "1";
    const yes = document.createElement("button");
    yes.type = "button";
    yes.className = "btn";
    yes.textContent = "仅本次允许";
    yes.style.cssText = "flex:1;background:var(--warn);border-color:var(--warn);color:#241700;font-weight:700";
    row.appendChild(no);
    row.appendChild(yes);
    const openedAt = Date.now();
    let submitted = false;
    let remain = 300;
    const cdEl = box.querySelector(".cfm-cd");
    const timer = setInterval(() => {
      remain -= 1;
      if (cdEl) cdEl.textContent = Math.max(0, remain) + "s";
      if (remain <= 0) {
        clearInterval(timer);
        if (ACTIVE_CONFIRM && ACTIVE_CONFIRM.el === m) {
          m.remove();
          ACTIVE_CONFIRM = null;
          pumpConfirmQueue();
        }
      }
    }, 1e3);
    const ans = async (decision) => {
      if (submitted || Date.now() - openedAt < 280) return;
      submitted = true;
      clearInterval(timer);
      try {
        const r = await fetch("/api/approval/respond", {
          method: "POST",
          headers: hdrs(),
          body: JSON.stringify({ cid: c.cid, sid: c.sid || "", decision, allow: decision !== "deny" })
        });
        if (!r.ok) {
          const d = await r.json().catch(() => ({}));
          toast("审批状态：" + (d.error || "HTTP " + r.status));
        }
      } catch (e) {
        toast("审批请求失败：" + e.message);
      }
      m.remove();
      if (ACTIVE_CONFIRM && ACTIVE_CONFIRM.el === m) ACTIVE_CONFIRM = null;
      pumpConfirmQueue();
    };
    if (!c.unallowable) {
      const sessBtn = document.createElement("button");
      sessBtn.type = "button";
      sessBtn.className = "btn ghost";
      sessBtn.textContent = "本会话同类放行";
      sessBtn.style.cssText = "flex:1;border-color:var(--ok);color:var(--ok)";
      sessBtn.onclick = () => ans("session_allow");
      row.appendChild(sessBtn);
    }
    no.onclick = () => ans("deny");
    yes.onclick = () => ans("once");
    box.appendChild(row);
    m.appendChild(box);
    document.body.appendChild(m);
    ACTIVE_CONFIRM = { c, el: m, timer };
  }
  function askConfirm(c) {
    CONFIRM_QUEUE.push(c);
    pumpConfirmQueue();
  }
  var ASK_QUEUE = [];
  var ACTIVE_ASK = null;
  function clearSessionAsks(sid) {
    for (let i = ASK_QUEUE.length - 1; i >= 0; i--) {
      if (!sid || ASK_QUEUE[i].sid === sid) ASK_QUEUE.splice(i, 1);
    }
    if (ACTIVE_ASK && (!sid || ACTIVE_ASK.q.sid === sid)) {
      clearInterval(ACTIVE_ASK.timer);
      ACTIVE_ASK.el.remove();
      ACTIVE_ASK = null;
      pumpAskQueue();
    }
  }
  function pumpAskQueue() {
    if (ACTIVE_ASK || !ASK_QUEUE.length) return;
    const q = ASK_QUEUE.shift();
    const m = document.createElement("div");
    m.style.cssText = "position:fixed;inset:0;background:rgba(3,6,10,.80);z-index:92;display:flex;align-items:center;justify-content:center;padding:18px;backdrop-filter:blur(3px)";
    const box = document.createElement("div");
    box.style.cssText = "background:var(--bg2);border:1px solid var(--acc);border-radius:14px;max-width:540px;width:100%;padding:16px;display:flex;flex-direction:column;gap:10px;box-shadow:0 16px 40px rgba(0,0,0,.55)";
    const opts = Array.isArray(q.options) ? q.options : [];
    const multi = Boolean(q.multiSelect);
    const chosen = /* @__PURE__ */ new Set();
    box.innerHTML = '<div style="display:flex;align-items:center;gap:8px;font-weight:700;font-size:15px;color:var(--acc)"><span>🎛️ 请你做个选择</span>' + (multi ? '<span style="font-size:11px;padding:2px 7px;border-radius:999px;background:rgba(122,162,247,.16);color:var(--acc)">可多选</span>' : "") + '<span style="flex:1"></span><span class="ask-cd" style="font-size:11.5px;color:var(--dim2);font-weight:400">300s</span></div><div style="font-size:14px;font-weight:600;color:var(--fg);line-height:1.5">' + esc(q.question || "") + "</div>" + (q.context ? '<div style="font-size:12px;color:var(--dim2);line-height:1.5">' + esc(q.context) + "</div>" : "");
    const list = document.createElement("div");
    list.style.cssText = "display:flex;flex-direction:column;gap:7px;max-height:260px;overflow:auto";
    const openedAt = Date.now();
    let submitted = false;
    let remain = 300;
    const cdEl = box.querySelector(".ask-cd");
    const timer = setInterval(() => {
      remain -= 1;
      if (cdEl) cdEl.textContent = Math.max(0, remain) + "s";
      if (remain <= 0) {
        clearInterval(timer);
        if (ACTIVE_ASK && ACTIVE_ASK.el === m) {
          m.remove();
          ACTIVE_ASK = null;
          pumpAskQueue();
        }
      }
    }, 1e3);
    let customInp = null;
    const submitAsk = async (selArr, cancelled = false) => {
      if (submitted || Date.now() - openedAt < 220) return;
      submitted = true;
      clearInterval(timer);
      const custom = customInp ? customInp.value.trim() : "";
      try {
        const r = await fetch("/api/ask/respond", {
          method: "POST",
          headers: hdrs(),
          body: JSON.stringify({ qid: q.qid, sid: q.sid || "", selected: selArr, custom, cancelled })
        });
        if (!r.ok) {
          const d = await r.json().catch(() => ({}));
          toast("提问回传失败：" + (d.error || "HTTP " + r.status));
        }
      } catch (e) {
        toast("提问回传失败：" + e.message);
      }
      m.remove();
      if (ACTIVE_ASK && ACTIVE_ASK.el === m) ACTIVE_ASK = null;
      pumpAskQueue();
    };
    opts.forEach((opt, idx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn ghost";
      btn.style.cssText = "text-align:left;padding:10px 12px;border-radius:10px;line-height:1.45;font-size:13px;justify-content:flex-start;white-space:normal;height:auto";
      btn.textContent = idx + 1 + ". " + opt;
      btn.onclick = () => {
        if (!multi) {
          submitAsk([opt], false);
          return;
        }
        if (chosen.has(opt)) {
          chosen.delete(opt);
          btn.style.borderColor = "";
          btn.style.background = "";
        } else {
          chosen.add(opt);
          btn.style.borderColor = "var(--acc)";
          btn.style.background = "rgba(122,162,247,.16)";
        }
      };
      list.appendChild(btn);
    });
    box.appendChild(list);
    if (q.allowCustom !== false) {
      customInp = document.createElement("input");
      customInp.type = "text";
      customInp.placeholder = "或者补充你的自定义想法…";
      customInp.style.cssText = "width:100%;box-sizing:border-box;padding:9px 11px;border-radius:9px;border:1px solid var(--line2);background:var(--bg);color:var(--fg);font-size:13px";
      customInp.onkeydown = (e) => {
        if (e.key === "Enter" && !e.isComposing) {
          e.preventDefault();
          const arr = multi ? Array.from(chosen) : [];
          if (arr.length || customInp.value.trim()) submitAsk(arr, false);
        }
      };
      box.appendChild(customInp);
    }
    const row = document.createElement("div");
    row.style.cssText = "display:flex;gap:8px;justify-content:flex-end;flex-wrap:wrap";
    const skipBtn = document.createElement("button");
    skipBtn.type = "button";
    skipBtn.className = "btn ghost";
    skipBtn.textContent = "跳过（按推荐继续）";
    skipBtn.style.width = "auto";
    skipBtn.onclick = () => submitAsk([], true);
    row.appendChild(skipBtn);
    if (multi || q.allowCustom !== false) {
      const okBtn = document.createElement("button");
      okBtn.type = "button";
      okBtn.className = "btn";
      okBtn.textContent = multi ? "确认提交选项" : "发送自定义补充";
      okBtn.style.cssText = "width:auto;background:var(--acc);border-color:var(--acc);color:#0b1020;font-weight:700";
      okBtn.onclick = () => {
        const arr = multi ? Array.from(chosen) : [];
        if (!arr.length && !(customInp && customInp.value.trim())) {
          toast("请先点选至少一项，或输入自定义补充");
          return;
        }
        submitAsk(arr, false);
      };
      row.appendChild(okBtn);
    }
    box.appendChild(row);
    m.appendChild(box);
    document.body.appendChild(m);
    ACTIVE_ASK = { q, el: m, timer };
  }
  function askUserModal(q) {
    ASK_QUEUE.push(q);
    pumpAskQueue();
  }
  function appendSteerPill(text) {
    const div = document.createElement("div");
    div.style.cssText = "align-self:flex-end;max-width:86%;margin:4px 0;padding:6px 11px;border-radius:10px;background:rgba(122,162,247,.14);border:1px solid rgba(122,162,247,.45);font-size:12px;color:var(--fg)";
    div.innerHTML = '<b style="color:var(--acc)">📌 已排入下步纠偏：</b>' + esc(text);
    log.appendChild(div);
    log.scrollTop = log.scrollHeight;
  }
  function showBtwCard(question, answer) {
    let old = document.getElementById("btwFloatCard");
    if (old) old.remove();
    const card = document.createElement("div");
    card.id = "btwFloatCard";
    card.style.cssText = "position:fixed;right:14px;bottom:118px;z-index:75;max-width:min(460px,92vw);max-height:52vh;overflow:auto;background:var(--bg2);border:1px solid var(--ok);border-radius:12px;padding:12px 14px;box-shadow:0 12px 32px rgba(0,0,0,.5);font-size:13px;line-height:1.55";
    card.innerHTML = '<div style="display:flex;align-items:center;gap:8px;margin-bottom:6px"><b style="color:var(--ok)">💬 旁路快答 (BTW · 不干扰主任务)</b><span style="flex:1"></span><button type="button" class="iconbtn" style="padding:2px 6px" id="btwCloseBtn">✕</button></div><div style="font-size:11.5px;color:var(--dim2);margin-bottom:6px">问：' + esc(question) + '</div><div class="md-body">' + md(answer || "") + "</div>";
    document.body.appendChild(card);
    const cb = card.querySelector("#btwCloseBtn");
    if (cb) cb.onclick = () => card.remove();
  }
  async function sendSteer() {
    const txt = (inp.value || "").trim();
    const sid = store.useRelay && store.relaySid || store.session;
    if (!txt) {
      toast("先在输入框写一句你想纠偏或补充的内容");
      inp.focus();
      return;
    }
    if (!sid) {
      toast("当前没有进行中的会话");
      return;
    }
    inp.value = "";
    autoGrow();
    saveDraft("");
    try {
      const r = await fetch("/api/relay/steer", {
        method: "POST",
        headers: hdrs(),
        body: JSON.stringify({ session: sid, text: txt })
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.error || "HTTP " + r.status);
      appendSteerPill(txt);
      toast("📌 已排入下步纠偏（下轮工具返回时自动交给模型）");
    } catch (e) {
      toast("纠偏失败：" + e.message);
    }
  }
  async function sendBtw() {
    const txt = (inp.value || "").trim();
    const sid = store.useRelay && store.relaySid || store.session;
    if (!txt) {
      toast("先在输入框写你想顺便问的问题（如“现在做到哪一步了？”）");
      inp.focus();
      return;
    }
    if (!store.useRelay || !relayProv) {
      toast("当前仅中转站运行中支持旁路快问");
      return;
    }
    const btn = $("btwBtn");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "💬 查询中…";
    }
    inp.value = "";
    autoGrow();
    saveDraft("");
    try {
      const r = await fetch("/api/relay/btw", {
        method: "POST",
        headers: hdrs(),
        body: JSON.stringify({ session: sid, text: txt, provider: relayProv, model: relayModel })
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.error || "HTTP " + r.status);
      showBtwCard(txt, d.answer || "");
    } catch (e) {
      toast("旁路快问失败：" + e.message);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "💬 顺便问 (BTW)";
      }
    }
  }
  var _resumeListenersBound = false;
  var _wasBackgrounded = false;
  function initResumeLifecycle() {
    if (_resumeListenersBound) return;
    _resumeListenersBound = true;
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "hidden") {
        _wasBackgrounded = true;
      } else if (document.visibilityState === "visible") {
        _wasBackgrounded = false;
        resumeVisibleSession("visibilitychange");
      }
    });
    window.addEventListener("pageshow", (e) => {
      if (e && e.persisted) {
        _wasBackgrounded = false;
        resumeVisibleSession("pageshow", { force: true });
      }
    });
    window.addEventListener("offline", () => {
      _wasOffline = true;
    });
    window.addEventListener("online", () => {
      resumeVisibleSession("online", { force: true });
    });
    window.addEventListener("blur", () => {
      _wasBackgrounded = true;
    });
    window.addEventListener("focus", () => {
      if (_wasBackgrounded && document.visibilityState === "visible") {
        _wasBackgrounded = false;
        resumeVisibleSession("focus");
      }
    });
  }
  var _streamingInit = false;
  function initStreaming() {
    if (_streamingInit) return;
    _streamingInit = true;
    initResumeLifecycle();
    if (steerBtn) steerBtn.onclick = sendSteer;
    if (btwBtn) btwBtn.onclick = sendBtw;
    if (sendBtn) sendBtn.onclick = send;
    stopBtn.onclick = async () => {
      const k = curStreamKey();
      const st = LIVE_STREAMS[k];
      const sid = store.useRelay && store.relaySid || store.session;
      if (st && st.ctrl) try {
        st.ctrl.abort();
      } catch (_) {
      }
      if (st && st.b) {
        st.b.classList.remove("cur");
        if (!(st.b.textContent || "").trim()) st.b.textContent = "[已手动中断]";
      }
      if (k) delete LIVE_STREAMS[k];
      if (sid && _BG_WATCHERS[sid]) {
        clearInterval(_BG_WATCHERS[sid].timer);
        delete _BG_WATCHERS[sid];
        const tmp = log.querySelector('.msg.a[data-bg-live="1"]');
        if (tmp) tmp.remove();
      }
      clearSessionConfirms(sid);
      clearSessionAsks(sid);
      syncStreamUI();
      const stopP = (async () => {
        try {
          await fetch("/api/stop", {
            method: "POST",
            headers: hdrs(),
            body: JSON.stringify({ session: sid })
          });
        } catch (e) {
        }
      })();
      if (sid) {
        _STOPPING_PROMISES[sid] = stopP;
        stopP.finally(() => {
          if (_STOPPING_PROMISES[sid] === stopP) delete _STOPPING_PROMISES[sid];
        });
      }
      await stopP;
      toast("已停止当前会话");
    };
  }

  // frontend/src/modules/composer.js
  var MODE_LABELS = { agent: "🛠️ Agent 工具", chat: "💬 纯对话", plan: "📋 Plan 规划" };
  function renderModeBar() {
    const switchBtn = $("modeSwitch");
    switchBtn.textContent = MODE_LABELS[store.CHAT_MODE] + (store.NEXT_COUNCIL ? " · ⚖️ 下条议会" : "") + " ▾";
    switchBtn.dataset.council = String(store.NEXT_COUNCIL);
    const hints = { agent: "可使用工具", chat: "无执行工具", plan: "先规划，不改文件" };
    $("modeHint").textContent = hints[store.CHAT_MODE] + (store.NEXT_COUNCIL ? " · 议会仅限下一条" : " · 切换需确认");
  }
  function openModePicker(preferredMode) {
    const dialog = $("modePicker");
    if (dialog.open) return;
    const draft = Object.hasOwn(MODE_LABELS, preferredMode) ? preferredMode : store.CHAT_MODE;
    dialog.querySelectorAll('input[name="next-chat-mode"]').forEach((input) => {
      input.checked = input.value === draft;
    });
    $("modeCouncilDraft").checked = store.NEXT_COUNCIL;
    $("modePickerApply").disabled = true;
    setTimeout(() => {
      $("modePickerApply").disabled = false;
    }, 400);
    dialog.showModal();
    $("modePickerCancel").focus({ preventScroll: true });
  }
  async function prepareImageForUpload(file, opts) {
    opts = opts || {};
    const maxSide = opts.maxSide || 2048;
    const quality = opts.quality || 0.86;
    const minBytes = opts.minBytes !== void 0 ? opts.minBytes : 22e4;
    const mime = file && file.type || "";
    if (!mime.startsWith("image/") || mime === "image/gif" || mime === "image/svg+xml") {
      return { blob: file, name: file.name || "file_" + Date.now() + ".bin", mime: mime || "application/octet-stream" };
    }
    if (file.size <= minBytes && !opts.force) {
      return { blob: file, name: file.name || "img_" + Date.now() + ".png", mime };
    }
    try {
      const bmp = typeof createImageBitmap === "function" ? await createImageBitmap(file) : await new Promise((res, rej) => {
        const url = URL.createObjectURL(file);
        const img = new Image();
        img.onload = () => {
          URL.revokeObjectURL(url);
          res(img);
        };
        img.onerror = (err) => {
          URL.revokeObjectURL(url);
          rej(err);
        };
        img.src = url;
      });
      const ow = bmp.width || bmp.naturalWidth || 0;
      const oh = bmp.height || bmp.naturalHeight || 0;
      if (!ow || !oh) return { blob: file, name: file.name || "img_" + Date.now() + ".png", mime };
      const scale = Math.min(1, maxSide / Math.max(ow, oh));
      const tw = Math.max(1, Math.round(ow * scale));
      const th = Math.max(1, Math.round(oh * scale));
      const canvas = document.createElement("canvas");
      canvas.width = tw;
      canvas.height = th;
      const ctx = canvas.getContext("2d");
      ctx.fillStyle = "#ffffff";
      ctx.fillRect(0, 0, tw, th);
      ctx.drawImage(bmp, 0, 0, tw, th);
      if (bmp.close) try {
        bmp.close();
      } catch (_) {
      }
      const outBlob = await new Promise((res) => canvas.toBlob(res, "image/jpeg", quality));
      if (outBlob && (outBlob.size < file.size * 0.88 || scale < 1)) {
        const base = (file.name || "img_" + Date.now()).replace(/\.[^.]+$/, "");
        return { blob: outBlob, name: base + ".jpg", mime: "image/jpeg" };
      }
    } catch (_) {
    }
    return { blob: file, name: file.name || "img_" + Date.now() + ".png", mime };
  }
  async function uploadRawBinary(blob, name, onProgress) {
    const raw = name || "upload_" + Date.now() + ".bin";
    const safeName = /^[\x20-\x7e]+$/.test(raw) ? raw.replace(/[\\/\r\n]/g, "_") : "upload_" + Date.now() + "." + ((raw.split(".").pop() || "bin").replace(/[^a-zA-Z0-9]/g, "") || "bin");
    const MAX_TOTAL = 500 * 1024 * 1024;
    if (blob.size > MAX_TOTAL) throw new Error("文件超过 500MB 上限");
    const CHUNK_SIZE = 16 * 1024 * 1024;
    if (blob.size <= CHUNK_SIZE) {
      const r = await fetch("/api/upload", {
        method: "POST",
        headers: {
          "content-type": "application/octet-stream",
          "x-local-token": getToken(),
          "x-filename": encodeURIComponent(safeName)
        },
        body: blob
      });
      const c = await r.json();
      if (!r.ok || c.error) throw new Error(c.error || "HTTP " + r.status);
      return c;
    }
    const totalChunks = Math.ceil(blob.size / CHUNK_SIZE);
    const uploadId = Date.now().toString(36) + "_" + Math.random().toString(36).slice(2, 10);
    let finalRes = null;
    for (let i = 0; i < totalChunks; i++) {
      const offset3 = i * CHUNK_SIZE;
      const slice = blob.slice(offset3, Math.min(blob.size, offset3 + CHUNK_SIZE));
      let lastErr = null;
      for (let attempt = 0; attempt < 3; attempt++) {
        try {
          const r = await fetch("/api/upload", {
            method: "POST",
            headers: {
              "content-type": "application/octet-stream",
              "x-local-token": getToken(),
              "x-filename": encodeURIComponent(safeName),
              "x-upload-id": uploadId,
              "x-chunk-index": String(i),
              "x-chunk-total": String(totalChunks),
              "x-chunk-offset": String(offset3)
            },
            body: slice
          });
          const c = await r.json();
          if (!r.ok || c.error) throw new Error(c.error || "HTTP " + r.status);
          finalRes = c;
          lastErr = null;
          break;
        } catch (e) {
          lastErr = e;
          if (attempt < 2) await new Promise((res) => setTimeout(res, 1e3 * (attempt + 1)));
        }
      }
      if (lastErr) throw lastErr;
      if (typeof onProgress === "function") {
        onProgress(Math.min(99, Math.round((i + 1) / totalChunks * 100)));
      }
    }
    return finalRes;
  }
  async function uploadOne(f) {
    const ownerKey = _composeBucketKey(store.session);
    syncSessionComposeBucket(ownerKey);
    const ownerArr = _getComposeBucket(ownerKey).attached;
    const isOwnerActive = () => _composeBucketKey(store.session) === ownerKey;
    const rawName = f.name || "paste_" + Date.now() + ".png";
    const placeholder = { path: "", url: "", name: "⏳ 上传中: " + rawName, mime: f.type || "image/png", _uploading: true };
    ownerArr.push(placeholder);
    if (isOwnerActive()) renderChips();
    try {
      const prep = await prepareImageForUpload(f);
      const c = await uploadRawBinary(prep.blob, prep.name, (pct) => {
        placeholder.name = "⏳ 上传中 " + pct + "%: " + rawName;
        if (isOwnerActive()) renderChips();
      });
      const idx = ownerArr.indexOf(placeholder);
      const doneItem = { path: c.path, url: c.url, name: c.name, mime: prep.mime || f.type || "image/png" };
      if (idx >= 0) ownerArr[idx] = doneItem;
      if (isOwnerActive()) renderChips();
    } catch (err) {
      const idx = ownerArr.indexOf(placeholder);
      if (idx >= 0) ownerArr.splice(idx, 1);
      if (isOwnerActive()) renderChips();
      throw err;
    }
  }
  function addCitation(quoteText, msgEl, role) {
    syncSessionComposeBucket(store.session);
    const clean = String(quoteText || "").replace(/\r\n/g, "\n").trim();
    if (!clean) return;
    const clipped = clean.length > 1600 ? clean.slice(0, 1600) + "…" : clean;
    if (store.citedQuotes.length >= 6) {
      toast("单条消息最多附加 6 条引用");
      return;
    }
    store.citedQuotes.push({
      id: "q" + Date.now().toString(36) + Math.random().toString(36).slice(2, 5),
      text: clipped,
      comment: "",
      role: role || "assistant",
      msgEl: msgEl || null
    });
    renderChips();
    inp.focus();
    toast("❝ 已引用到输入框（点引用标签可跳回原文或写批注）");
  }
  function formatCitationsPrefix(quotes) {
    if (!Array.isArray(quotes) || !quotes.length) return "";
    return quotes.map((q, idx) => {
      const who = q.role === "user" ? "前文提问" : "上文助手回复";
      const hdr = quotes.length > 1 ? "> **引用 " + (idx + 1) + "（" + who + "）**：" : "> **引用（" + who + "）**：";
      const body = q.text.split("\n").map((ln) => "> " + ln).join("\n");
      const note = (q.comment || "").trim() ? "\n> *（批注：" + q.comment.trim() + "）*" : "";
      return hdr + "\n" + body + note;
    }).join("\n\n") + "\n\n";
  }
  function renderChips() {
    chips.innerHTML = "";
    store.citedQuotes.forEach((q, i) => {
      const c = document.createElement("div");
      c.className = "chip cite";
      const ico = document.createElement("span");
      ico.className = "c-ico";
      ico.textContent = "❝";
      const nm = document.createElement("span");
      nm.className = "nm";
      const preview = q.text.replace(/\s+/g, " ").slice(0, 42);
      nm.textContent = (q.comment ? "[" + q.comment.slice(0, 18) + "] " : "") + preview + (q.text.length > 42 ? "…" : "");
      nm.title = q.text + (q.comment ? "\n\n批注：" + q.comment : "") + "\n（点击跳回原文）";
      nm.onclick = () => {
        if (q.msgEl && document.body.contains(q.msgEl)) {
          q.msgEl.scrollIntoView({ behavior: "smooth", block: "center" });
          q.msgEl.classList.remove("cite-flash");
          void q.msgEl.offsetWidth;
          q.msgEl.classList.add("cite-flash");
          setTimeout(() => q.msgEl && q.msgEl.classList.remove("cite-flash"), 1200);
        }
      };
      const noteBtn = document.createElement("span");
      noteBtn.className = "c-note";
      noteBtn.textContent = q.comment ? "✎改注" : "✎批注";
      noteBtn.title = "给这条引用加上你的批注说明";
      noteBtn.onclick = (ev) => {
        ev.stopPropagation();
        const nv = prompt("给这条引用添加批注（留空清除）：", q.comment || "");
        if (nv !== null) {
          q.comment = nv.trim().slice(0, 300);
          renderChips();
        }
      };
      const x = document.createElement("span");
      x.className = "x";
      x.textContent = "×";
      x.onclick = () => {
        store.citedQuotes.splice(i, 1);
        renderChips();
      };
      c.append(ico, nm, noteBtn, x);
      chips.appendChild(c);
    });
    store.attached.forEach((a, i) => {
      const c = document.createElement("div");
      c.className = "chip";
      if ((a.mime || "").startsWith("image/")) {
        const im = document.createElement("img");
        im.src = a.url + (a.url.includes("?") ? "&" : "?") + "t=" + encodeURIComponent(getToken());
        c.appendChild(im);
      }
      const nm = document.createElement("span");
      nm.className = "nm";
      nm.textContent = a.name;
      const x = document.createElement("span");
      x.className = "x";
      x.textContent = "×";
      x.onclick = () => {
        store.attached.splice(i, 1);
        renderChips();
      };
      c.appendChild(nm);
      c.appendChild(x);
      chips.appendChild(c);
    });
  }
  function autoGrow() {
    if (!inp.value) {
      inp.style.removeProperty("height");
      return;
    }
    inp.style.height = "0px";
    inp.style.height = inp.scrollHeight + inp.offsetHeight - inp.clientHeight + "px";
  }
  function draftKey(sid) {
    return "agy_draft_" + (sid || store.session || "default");
  }
  function saveDraft(val, targetSid) {
    try {
      const k = draftKey(targetSid);
      if (val && val.trim()) localStorage.setItem(k, val);
      else localStorage.removeItem(k);
    } catch (e) {
    }
  }
  function restoreDraft(sid) {
    try {
      const v = localStorage.getItem(draftKey(sid)) || "";
      inp.value = v;
      autoGrow();
    } catch (e) {
    }
    syncSessionComposeBucket(sid);
  }
  var acOpen = false;
  var acItems = [];
  var acIdx = 0;
  var acTimer = null;
  var BUILTIN_SLASH = [
    { k: "/plan", d: "先探索分析并给出方案，确认后再动手" },
    { k: "/boost", d: "深度思考 + 多视角分析 + 严格验证" },
    { k: "/grill-me", d: "交互式逐题访谈对齐设计细节" },
    { k: "/teamwork", d: "启动多智能体团队协同完成大项目" },
    { k: "/goal", d: "长程自主执行，直到目标完整验证通过" },
    { k: "/compact", d: "压缩精简当前对话上下文，释放窗口" },
    { k: "/browser", d: "派发浏览器子智能体进行网页交互与调试" },
    { k: "/schedule", d: "设置一次性定时提醒或周期任务" },
    { k: "/learn", d: "把本次经验固化为长期规则或技能" }
  ];
  function closeAc() {
    acOpen = false;
    acItems = [];
    acPop.classList.remove("on");
  }
  function renderAc() {
    if (!acItems.length) {
      closeAc();
      return;
    }
    acOpen = true;
    acIdx = Math.max(0, Math.min(acIdx, acItems.length - 1));
    acPop.innerHTML = "";
    acItems.forEach((it, i) => {
      const d = document.createElement("div");
      d.className = "acitem" + (i === acIdx ? " on" : "");
      d.innerHTML = '<span class="k">' + esc(it.k) + '</span><span class="d">' + esc(it.d || "") + "</span>";
      d.onmousedown = (e) => {
        e.preventDefault();
        pickAc(i);
      };
      acPop.appendChild(d);
    });
    acPop.classList.add("on");
    const anchor = $("stComposerDock") || inp;
    if (anchor) {
      positionFloating(anchor, acPop, {
        placement: "top-start",
        offset: 8,
        maxWidth: Math.min(540, Math.max(240, anchor.getBoundingClientRect().width || 360)),
        maxHeight: 260
      });
    }
  }
  function pickAc(i) {
    const it = acItems[i];
    if (!it) return;
    if (it.mode === "slash") {
      inp.value = it.k + " ";
    } else if (it.mode === "at") {
      const pos = inp.selectionStart || inp.value.length;
      const before = inp.value.slice(0, pos);
      const after = inp.value.slice(pos);
      const nb = before.replace(/@[^\s@]*$/, "@" + it.k + " ");
      inp.value = nb + after;
    }
    closeAc();
    autoGrow();
    saveDraft(inp.value);
    inp.focus();
  }
  function handleAcKey(e) {
    if (e.key === "Escape") {
      e.preventDefault();
      closeAc();
      return true;
    }
    if (e.key === "ArrowDown") {
      e.preventDefault();
      acIdx = (acIdx + 1) % acItems.length;
      renderAc();
      return true;
    }
    if (e.key === "ArrowUp") {
      e.preventDefault();
      acIdx = (acIdx - 1 + acItems.length) % acItems.length;
      renderAc();
      return true;
    }
    if (e.key === "Enter" || e.key === "Tab") {
      e.preventDefault();
      pickAc(acIdx);
      return true;
    }
    return false;
  }
  function updateAc() {
    const pos = inp.selectionStart || inp.value.length;
    const before = inp.value.slice(0, pos);
    const sm = before.match(/^\/([^\s]*)$/);
    if (sm) {
      const q = sm[1].toLowerCase();
      const map = /* @__PURE__ */ new Map();
      BUILTIN_SLASH.forEach((x) => map.set(x.k, x));
      store.CMDS.forEach((c) => map.set("/" + c.name, { k: "/" + c.name, d: c.desc || "" }));
      store.WB_SKILLS.forEach((s) => {
        if (!map.has("/" + s.name)) map.set("/" + s.name, { k: "/" + s.name, d: "[" + s.source + "] " + (s.description || "") });
      });
      acItems = [...map.values()].filter((x) => !q || (x.k + " " + x.d).toLowerCase().includes(q)).slice(0, 14).map((x) => ({ ...x, mode: "slash" }));
      acIdx = 0;
      renderAc();
      return;
    }
    const am = before.match(/(?:^|\s)@([^\s@]*)$/);
    if (am) {
      const q = am[1];
      clearTimeout(acTimer);
      acTimer = setTimeout(async () => {
        try {
          const r = await fetch("/api/files/suggest?q=" + encodeURIComponent(q), { headers: hdrs() });
          const c = await r.json();
          acItems = (c.files || []).map((p) => ({
            k: p,
            d: p.split("/").slice(-2).join("/"),
            mode: "at"
          }));
          acIdx = 0;
          renderAc();
        } catch (e) {
          closeAc();
        }
      }, 140);
      return;
    }
    closeAc();
  }
  function openCmds() {
    const box = $("cmdList");
    const render2 = (q) => {
      box.innerHTML = "";
      const list = q ? store.CMDS.filter((c) => (c.name + " " + c.desc).toLowerCase().includes(q.toLowerCase())) : store.CMDS;
      if (!list.length) {
        box.innerHTML = '<div style="padding:14px;color:var(--dim2);font-size:13px">没有匹配</div>';
        return;
      }
      list.forEach((c) => {
        const d = document.createElement("div");
        d.className = "cmditem";
        d.innerHTML = '<span class="n">/' + esc(c.name) + '</span><span class="d">' + esc(c.desc) + "</span>";
        d.onclick = () => {
          inp.value = "/" + c.name + " ";
          $("cmdPanel").classList.remove("on");
          inp.focus();
          autoGrow();
        };
        box.appendChild(d);
      });
    };
    render2("");
    $("cmdSearch").value = "";
    $("cmdSearch").oninput = (e) => render2(e.target.value);
    $("cmdPanel").classList.add("on");
    setTimeout(() => $("cmdSearch").focus(), 60);
  }
  function initComposerViewport() {
    if (window.visualViewport) {
      const vv = window.visualViewport;
      let vvFrame = 0;
      let appliedHeight = 0;
      const syncComposerViewport = () => {
        if (vvFrame) return;
        vvFrame = requestAnimationFrame(() => {
          vvFrame = 0;
          const h = Math.round(vv.height);
          const height = (document.activeElement === inp || appliedHeight) && Math.abs(vv.scale - 1) < 0.01 && h > 0 && document.documentElement.clientHeight - h >= 100 ? h : 0;
          if (height === appliedHeight) return;
          appliedHeight = height;
          if (height) document.body.style.setProperty("--composer-viewport-height", height + "px");
          else document.body.style.removeProperty("--composer-viewport-height");
        });
      };
      vv.addEventListener("resize", syncComposerViewport);
      window.addEventListener("resize", syncComposerViewport);
      inp.addEventListener("focus", syncComposerViewport);
    }
  }
  var _composerInit = false;
  function initComposer() {
    if (_composerInit) return;
    _composerInit = true;
    bus.on("compose:chips", renderChips);
    syncSessionComposeBucket("__new__");
    $("modeSwitch").onclick = () => openModePicker();
    for (const id of ["modePickerCancel", "modePickerClose"]) {
      $(id).onclick = () => $("modePicker").close("cancel");
    }
    $("modePicker").addEventListener("click", (e) => {
      if (e.target !== $("modePicker")) return;
      const rect = $("modePicker").getBoundingClientRect();
      if (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom) {
        $("modePicker").close("cancel");
      }
    });
    $("modePicker").addEventListener("keydown", (e) => e.stopPropagation());
    $("modePickerApply").onclick = () => {
      if (!$("modePicker").open) return;
      const checked = $("modePicker").querySelector('input[name="next-chat-mode"]:checked');
      if (!checked || !Object.hasOwn(MODE_LABELS, checked.value)) return;
      store.CHAT_MODE = checked.value;
      store.NEXT_COUNCIL = $("modeCouncilDraft").checked;
      try {
        localStorage.setItem("agy_chat_mode", store.CHAT_MODE);
      } catch (e) {
      }
      renderModeBar();
      $("modePicker").close("apply");
      toast("对话设置已确认，不影响正在运行的任务");
    };
    renderModeBar();
    initComposerViewport();
    $("attachBtn").onclick = () => $("fileInput").click();
    $("fileInput").onchange = async (e) => {
      const files = [...e.target.files];
      e.target.value = "";
      if (!files.length) return;
      await Promise.all(files.map((f) => uploadOne(f).catch((err) => toast("上传失败: " + f.name + (err && err.message ? " (" + err.message + ")" : "")))));
    };
    inp.addEventListener("paste", async (e) => {
      const items = [...e.clipboardData?.items || []];
      const files = items.filter((it) => it.kind === "file").map((it) => it.getAsFile()).filter(Boolean);
      if (!files.length) return;
      e.preventDefault();
      await Promise.all(files.map((f) => uploadOne(f).catch((err) => toast("粘贴失败: " + f.name + (err && err.message ? " (" + err.message + ")" : "")))));
    });
    ["dragover", "drop"].forEach((ev) => document.addEventListener(ev, (e) => {
      if (ev === "dragover") {
        e.preventDefault();
        return;
      }
      const dockEl = document.querySelector(".st-dock");
      if (dockEl) dockEl.classList.remove("st-dragover");
      const fs = [...e.dataTransfer?.files || []];
      if (!fs.length) return;
      e.preventDefault();
      Promise.all(fs.map((f) => uploadOne(f).catch((err) => toast("拖拽上传失败: " + f.name + (err && err.message ? " (" + err.message + ")" : "")))));
    }));
    (function setupSelectionCite() {
      const pop = $("citePop");
      if (!pop) return;
      let pendingCite = null, selTimer = null;
      const hidePop = () => {
        pop.classList.remove("on");
        pendingCite = null;
      };
      const evalSelection = () => {
        const s = window.getSelection ? window.getSelection() : null;
        if (!s || s.isCollapsed || !s.rangeCount) {
          hidePop();
          return;
        }
        const raw = (s.toString() || "").trim();
        if (raw.length < 2) {
          hidePop();
          return;
        }
        const range = s.getRangeAt(0);
        const anc = range.commonAncestorContainer;
        const el = anc && anc.nodeType === 1 ? anc : anc && anc.parentElement;
        const bub = el ? el.closest("#log .msg .bub") : null;
        if (!bub) {
          hidePop();
          return;
        }
        const msgEl = bub.closest(".msg");
        const rect = range.getBoundingClientRect();
        if (!rect || rect.width === 0 && rect.height === 0) {
          hidePop();
          return;
        }
        pendingCite = {
          text: raw,
          msgEl,
          role: msgEl && msgEl.classList.contains("u") ? "user" : "assistant"
        };
        pop.classList.add("on");
        const virtualRef = { getBoundingClientRect: () => rect };
        positionFloating(virtualRef, pop, {
          placement: "bottom",
          offset: 8,
          constrainSize: false
        });
      };
      const triggerCommit = (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        if (pendingCite) {
          const pick = pendingCite;
          hidePop();
          try {
            window.getSelection().removeAllRanges();
          } catch (_) {
          }
          addCitation(pick.text, pick.msgEl, pick.role);
        }
      };
      pop.addEventListener("pointerdown", triggerCommit);
      pop.addEventListener("mousedown", (e) => e.preventDefault());
      document.addEventListener("mouseup", () => setTimeout(evalSelection, 10));
      document.addEventListener("touchend", () => setTimeout(evalSelection, 60));
      document.addEventListener("selectionchange", () => {
        if (selTimer) clearTimeout(selTimer);
        selTimer = setTimeout(evalSelection, 140);
      });
      log.addEventListener("scroll", hidePop, { passive: true });
    })();
    inp.addEventListener("keydown", (e) => {
      if (acOpen && handleAcKey(e)) return;
      const wantEnter = CFG.sendKey === "enter" ? e.key === "Enter" && !e.shiftKey : e.key === "Enter" && (e.ctrlKey || e.metaKey);
      if (wantEnter && !e.isComposing) {
        e.preventDefault();
        if (isCurrentStreaming() && store.useRelay) sendSteer();
        else send();
      }
    });
    inp.addEventListener("input", () => {
      autoGrow();
      saveDraft(inp.value);
      updateAc();
    });
    if ($("cmdBtn")) $("cmdBtn").onclick = openCmds;
  }

  // frontend/src/modules/mascot-studio.js
  var MASCOT_BEAUTIFY_STYLES = [
    { id: "circle", name: "圆徽贴纸", hint: "圆形徽章 + 贴纸描边，百搭所有照片" },
    { id: "squircle", name: "亚克力立牌", hint: "圆角立牌 + 玻璃高光，适合人物/萌宠" },
    { id: "polaroid", name: "拍立得小卡", hint: "微倾拍立得相纸，俏皮挂在输入框角" },
    { id: "soft", name: "柔边融合", hint: "边缘羽化渐变，柔和融入背景无硬框" },
    { id: "cutout", name: "智能去底", hint: "自动抠除纯色/浅色背景，可选贴纸白边" },
    { id: "raw", name: "原图透明", hint: "保留透明 PNG 轮廓，自动裁去多余留白" }
  ];
  function loadImageElement(source) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.crossOrigin = "anonymous";
      let revokeUrl = "";
      img.onload = () => {
        if (revokeUrl) {
          try {
            URL.revokeObjectURL(revokeUrl);
          } catch (_) {
          }
        }
        resolve(img);
      };
      img.onerror = () => {
        if (revokeUrl) {
          try {
            URL.revokeObjectURL(revokeUrl);
          } catch (_) {
          }
        }
        reject(new Error("图片解码失败，请换一张常见格式图片"));
      };
      if (typeof source === "string") {
        img.src = source;
      } else if (source instanceof Blob) {
        revokeUrl = URL.createObjectURL(source);
        img.src = revokeUrl;
      } else {
        reject(new Error("不支持的图片来源"));
      }
    });
  }
  function analyzeImageMetrics(img) {
    const sw = img.naturalWidth || img.width || 1;
    const sh = img.naturalHeight || img.height || 1;
    const aspect = sw / sh;
    const SAMPLE = 96;
    let alphaRatio = 0;
    try {
      const c = document.createElement("canvas");
      c.width = SAMPLE;
      c.height = SAMPLE;
      const ctx = c.getContext("2d", { willReadFrequently: true });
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
      isExtremeAspect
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
  function computeSquareCrop(sw, sh, zoom, panX, panY) {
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
      sSize: cropSide
    };
  }
  function applyEdgeCutout(ctx, size3, tolerance, pad) {
    const imgData = ctx.getImageData(0, 0, size3, size3);
    const d = imgData.data;
    const tol = Math.max(8, Math.min(110, Number(tolerance) || 34));
    const tolSq = tol * tol;
    const softTol = tol + 18;
    const softTolSq = softTol * softTol;
    const p = Math.max(0, Math.min(Math.floor(size3 / 4), Math.round(Number(pad) || 0)));
    const xMin = p;
    const xMax = size3 - 1 - p;
    const yMin = p;
    const yMax = size3 - 1 - p;
    const samples = [];
    const span = Math.max(1, xMax - xMin);
    const step = Math.max(1, Math.floor(span / 24));
    const pushSample = (x, y) => {
      const idx = (y * size3 + x) * 4;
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
    const centers = [samples[0]];
    for (const s of samples) {
      let near = false;
      for (const c of centers) {
        const dr = s[0] - c[0], dg = s[1] - c[1], db = s[2] - c[2];
        if (dr * dr + dg * dg + db * db < 1500) {
          near = true;
          break;
        }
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
    const visited = new Uint8Array(size3 * size3);
    const bgMask = new Uint8Array(size3 * size3);
    const queue = new Int32Array(size3 * size3);
    let qHead = 0, qTail = 0;
    const trySeed = (x, y) => {
      const pos = y * size3 + x;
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
    while (qHead < qTail) {
      const pos = queue[qHead++];
      const x = pos % size3;
      const y = (pos - x) / size3;
      const pIdx = pos * 4;
      const pr = d[pIdx], pg = d[pIdx + 1], pb = d[pIdx + 2];
      const neighbors = [];
      if (x > 0) neighbors.push(pos - 1);
      if (x < size3 - 1) neighbors.push(pos + 1);
      if (y > 0) neighbors.push(pos - size3);
      if (y < size3 - 1) neighbors.push(pos + size3);
      for (let i = 0; i < neighbors.length; i++) {
        const nPos = neighbors[i];
        if (visited[nPos]) continue;
        const nIdx = nPos * 4;
        const nr = d[nIdx], ng = d[nIdx + 1], nb = d[nIdx + 2];
        const dBg = distSqToBg(nr, ng, nb);
        const dr = nr - pr, dg = ng - pg, db = nb - pb;
        const dLocal = dr * dr + dg * dg + db * db;
        if (d[nIdx + 3] < 20 || dBg <= tolSq || dBg <= softTolSq && dLocal <= tolSq * 0.45) {
          visited[nPos] = 1;
          bgMask[nPos] = 1;
          queue[qTail++] = nPos;
        }
      }
    }
    for (let y = 0; y < size3; y++) {
      for (let x = 0; x < size3; x++) {
        const pos = y * size3 + x;
        const idx = pos * 4;
        if (bgMask[pos]) {
          d[idx + 3] = 0;
        } else {
          let bgAdj = 0;
          if (x > 0 && bgMask[pos - 1]) bgAdj++;
          if (x < size3 - 1 && bgMask[pos + 1]) bgAdj++;
          if (y > 0 && bgMask[pos - size3]) bgAdj++;
          if (y < size3 - 1 && bgMask[pos + size3]) bgAdj++;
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
  function compositeStickerOutline(targetCtx, fgCanvas, size3, strokePx) {
    const maskCanvas = document.createElement("canvas");
    maskCanvas.width = size3;
    maskCanvas.height = size3;
    const mctx = maskCanvas.getContext("2d");
    if (!mctx) return;
    mctx.drawImage(fgCanvas, 0, 0);
    mctx.globalCompositeOperation = "source-in";
    mctx.fillStyle = "#ffffff";
    mctx.fillRect(0, 0, size3, size3);
    const steps = 16;
    targetCtx.save();
    targetCtx.shadowColor = "rgba(0, 0, 0, 0.22)";
    targetCtx.shadowBlur = Math.max(4, Math.round(size3 * 0.022));
    targetCtx.shadowOffsetY = Math.max(2, Math.round(size3 * 0.01));
    for (let i = 0; i < steps; i++) {
      const a = i / steps * Math.PI * 2;
      targetCtx.drawImage(maskCanvas, Math.cos(a) * strokePx, Math.sin(a) * strokePx);
    }
    targetCtx.shadowColor = "transparent";
    targetCtx.drawImage(fgCanvas, 0, 0);
    targetCtx.restore();
  }
  function findAlphaBounds(img) {
    const sw = img.naturalWidth || img.width || 1;
    const sh = img.naturalHeight || img.height || 1;
    const MAX = 160;
    const scale = Math.min(1, MAX / Math.max(sw, sh));
    const w = Math.max(1, Math.round(sw * scale));
    const h = Math.max(1, Math.round(sh * scale));
    try {
      const c = document.createElement("canvas");
      c.width = w;
      c.height = h;
      const ctx = c.getContext("2d", { willReadFrequently: true });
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
        h: Math.min(sh, Math.ceil((maxY - minY + 1) / scale))
      };
    } catch (_) {
      return { x: 0, y: 0, w: sw, h: sh };
    }
  }
  function renderBeautifiedMascot(img, opts, targetCanvas) {
    const o = opts || {};
    const style = String(o.style || "circle");
    const zoom = Math.max(1, Math.min(3.5, Number(o.zoom) || 1));
    const panX = Math.max(-1, Math.min(1, Number(o.panX) || 0));
    const panY = Math.max(-1, Math.min(1, Number(o.panY) || 0));
    const stickerBorder = o.stickerBorder !== false;
    const enhance = o.enhance !== false;
    const cutoutTolerance = Math.max(8, Math.min(110, Number(o.cutoutTolerance) || 34));
    const size3 = targetCanvas.width || 512;
    targetCanvas.height = size3;
    const ctx = targetCanvas.getContext("2d", { willReadFrequently: true });
    if (!ctx) return targetCanvas;
    ctx.clearRect(0, 0, size3, size3);
    const sw = img.naturalWidth || img.width || 1;
    const sh = img.naturalHeight || img.height || 1;
    const crop = computeSquareCrop(sw, sh, zoom, panX, panY);
    const filterStr = enhance ? "contrast(1.05) saturate(1.09) brightness(1.02)" : "none";
    if (style === "circle") {
      const cx = size3 / 2;
      const cy = size3 / 2;
      const outerR = size3 * 0.44;
      const borderW = stickerBorder ? size3 * 0.044 : 0;
      const imgR = outerR - borderW;
      if (stickerBorder) {
        ctx.save();
        ctx.shadowColor = "rgba(0, 0, 0, 0.26)";
        ctx.shadowBlur = size3 * 0.045;
        ctx.shadowOffsetY = size3 * 0.016;
        ctx.beginPath();
        ctx.arc(cx, cy, outerR, 0, Math.PI * 2);
        ctx.fillStyle = "rgba(255, 255, 255, 0.96)";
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
      ctx.filter = "none";
      const sheen = ctx.createLinearGradient(cx - imgR, cy - imgR, cx + imgR * 0.5, cy + imgR * 0.35);
      sheen.addColorStop(0, "rgba(255, 255, 255, 0.24)");
      sheen.addColorStop(0.45, "rgba(255, 255, 255, 0.03)");
      sheen.addColorStop(1, "rgba(255, 255, 255, 0)");
      ctx.fillStyle = sheen;
      ctx.fillRect(cx - imgR, cy - imgR, imgR * 2, imgR * 2);
      ctx.beginPath();
      ctx.arc(cx, cy, imgR - 0.5, 0, Math.PI * 2);
      ctx.strokeStyle = "rgba(255, 255, 255, 0.32)";
      ctx.lineWidth = Math.max(1.5, size3 * 6e-3);
      ctx.stroke();
      ctx.restore();
      return targetCanvas;
    }
    if (style === "squircle") {
      const padX = size3 * 0.09;
      const padTop = size3 * 0.1;
      const boxSize = size3 - padX * 2;
      const borderW = stickerBorder ? size3 * 0.038 : 0;
      const outerR = boxSize * 0.28;
      const innerR = Math.max(4, outerR - borderW * 0.85);
      if (stickerBorder) {
        ctx.save();
        ctx.shadowColor = "rgba(0, 0, 0, 0.26)";
        ctx.shadowBlur = size3 * 0.045;
        ctx.shadowOffsetY = size3 * 0.018;
        drawRoundedRectPath(ctx, padX, padTop, boxSize, boxSize, outerR);
        ctx.fillStyle = "rgba(255, 255, 255, 0.94)";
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
      ctx.filter = "none";
      const sheen = ctx.createLinearGradient(ix, iy, ix + is * 0.85, iy + is * 0.75);
      sheen.addColorStop(0, "rgba(255, 255, 255, 0.28)");
      sheen.addColorStop(0.32, "rgba(255, 255, 255, 0.06)");
      sheen.addColorStop(0.55, "rgba(255, 255, 255, 0)");
      ctx.fillStyle = sheen;
      ctx.fillRect(ix, iy, is, is);
      drawRoundedRectPath(ctx, ix + 1, iy + 1, is - 2, is - 2, innerR);
      ctx.strokeStyle = "rgba(255, 255, 255, 0.35)";
      ctx.lineWidth = Math.max(1.5, size3 * 6e-3);
      ctx.stroke();
      ctx.restore();
      return targetCanvas;
    }
    if (style === "polaroid") {
      ctx.save();
      ctx.translate(size3 / 2, size3 * 0.51);
      ctx.rotate(-4.2 * Math.PI / 180);
      const cardW = size3 * 0.78;
      const cardH = size3 * 0.86;
      const cardX = -cardW / 2;
      const cardY = -cardH / 2;
      const cardR = size3 * 0.035;
      ctx.shadowColor = "rgba(0, 0, 0, 0.28)";
      ctx.shadowBlur = size3 * 0.045;
      ctx.shadowOffsetY = size3 * 0.02;
      drawRoundedRectPath(ctx, cardX, cardY, cardW, cardH, cardR);
      ctx.fillStyle = "#faf9f5";
      ctx.fill();
      ctx.shadowColor = "transparent";
      ctx.strokeStyle = "rgba(0, 0, 0, 0.07)";
      ctx.lineWidth = Math.max(1, size3 * 4e-3);
      ctx.stroke();
      const margin = size3 * 0.052;
      const photoSize = cardW - margin * 2;
      const px = cardX + margin;
      const py = cardY + margin;
      const pr = size3 * 0.018;
      ctx.save();
      drawRoundedRectPath(ctx, px, py, photoSize, photoSize, pr);
      ctx.clip();
      ctx.filter = filterStr;
      ctx.drawImage(img, crop.sx, crop.sy, crop.sSize, crop.sSize, px, py, photoSize, photoSize);
      ctx.filter = "none";
      ctx.restore();
      drawRoundedRectPath(ctx, px, py, photoSize, photoSize, pr);
      ctx.strokeStyle = "rgba(0, 0, 0, 0.08)";
      ctx.lineWidth = Math.max(1, size3 * 3e-3);
      ctx.stroke();
      ctx.fillStyle = "rgba(255, 255, 255, 0.52)";
      drawRoundedRectPath(ctx, -size3 * 0.09, cardY - size3 * 0.018, size3 * 0.18, size3 * 0.044, size3 * 0.01);
      ctx.fill();
      ctx.restore();
      return targetCanvas;
    }
    if (style === "soft") {
      const pad2 = size3 * 0.05;
      const drawS = size3 - pad2 * 2;
      const work2 = document.createElement("canvas");
      work2.width = size3;
      work2.height = size3;
      const wctx2 = work2.getContext("2d");
      if (wctx2) {
        wctx2.filter = filterStr;
        wctx2.drawImage(img, crop.sx, crop.sy, crop.sSize, crop.sSize, pad2, pad2, drawS, drawS);
        wctx2.filter = "none";
        wctx2.globalCompositeOperation = "destination-in";
        const grad = wctx2.createRadialGradient(size3 / 2, size3 * 0.47, size3 * 0.24, size3 / 2, size3 * 0.49, size3 * 0.47);
        grad.addColorStop(0, "rgba(0, 0, 0, 1)");
        grad.addColorStop(0.68, "rgba(0, 0, 0, 0.96)");
        grad.addColorStop(0.88, "rgba(0, 0, 0, 0.35)");
        grad.addColorStop(1, "rgba(0, 0, 0, 0)");
        wctx2.fillStyle = grad;
        wctx2.fillRect(0, 0, size3, size3);
        const bGrad = wctx2.createLinearGradient(0, 0, 0, size3);
        bGrad.addColorStop(0, "rgba(0, 0, 0, 1)");
        bGrad.addColorStop(0.74, "rgba(0, 0, 0, 1)");
        bGrad.addColorStop(0.96, "rgba(0, 0, 0, 0)");
        wctx2.fillStyle = bGrad;
        wctx2.fillRect(0, 0, size3, size3);
        ctx.drawImage(work2, 0, 0);
      }
      return targetCanvas;
    }
    if (style === "cutout") {
      const pad2 = Math.round(size3 * 0.08);
      const inner = size3 - pad2 * 2;
      const work2 = document.createElement("canvas");
      work2.width = size3;
      work2.height = size3;
      const wctx2 = work2.getContext("2d", { willReadFrequently: true });
      if (wctx2) {
        wctx2.filter = filterStr;
        wctx2.drawImage(img, crop.sx, crop.sy, crop.sSize, crop.sSize, pad2, pad2, inner, inner);
        wctx2.filter = "none";
        applyEdgeCutout(wctx2, size3, cutoutTolerance, pad2);
        if (stickerBorder) {
          compositeStickerOutline(ctx, work2, size3, Math.max(3, Math.round(size3 * 0.022)));
        } else {
          ctx.drawImage(work2, 0, 0);
        }
      }
      return targetCanvas;
    }
    const bounds = findAlphaBounds(img);
    const pad = Math.round(size3 * 0.06);
    const avail = size3 - pad * 2;
    const scale = Math.min(avail / bounds.w, avail / bounds.h);
    const dw = Math.round(bounds.w * scale);
    const dh = Math.round(bounds.h * scale);
    const dx = Math.round((size3 - dw) / 2);
    const dy = Math.round(size3 - pad - dh);
    const work = document.createElement("canvas");
    work.width = size3;
    work.height = size3;
    const wctx = work.getContext("2d");
    if (wctx) {
      wctx.filter = filterStr;
      wctx.drawImage(img, bounds.x, bounds.y, bounds.w, bounds.h, dx, dy, dw, dh);
      wctx.filter = "none";
      if (stickerBorder) {
        compositeStickerOutline(ctx, work, size3, Math.max(3, Math.round(size3 * 0.02)));
      } else {
        ctx.drawImage(work, 0, 0);
      }
    }
    return targetCanvas;
  }
  async function openMascotBeautifier(source, onApply) {
    let img;
    try {
      img = await loadImageElement(source);
    } catch (err) {
      toast(String(err && err.message || err || "无法读取图片"));
      return;
    }
    const metrics = analyzeImageMetrics(img);
    const state = {
      style: metrics.hasAlpha ? "raw" : "circle",
      zoom: metrics.hasAlpha ? 1 : metrics.isPortrait ? 1.12 : 1.04,
      panX: 0,
      panY: metrics.hasAlpha ? 0 : metrics.isPortrait ? -0.32 : 0,
      stickerBorder: !metrics.hasAlpha,
      enhance: !metrics.hasAlpha,
      cutoutTolerance: 36
    };
    const prev = $("mascotStudioOverlay");
    if (prev) prev.remove();
    const aspectBadge = metrics.hasAlpha ? "已识别透明 PNG · 自动贴合边缘" : metrics.isExtremeAspect ? "检测到" + (metrics.isPortrait ? "竖屏长图" : "宽幅长图") + " · 已自动构图美化" : "已自动转为贴纸桌宠 · 可拖动微调";
    const overlay = document.createElement("div");
    overlay.id = "mascotStudioOverlay";
    overlay.className = "ms-overlay";
    overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-modal", "true");
    overlay.setAttribute("aria-label", "自定义桌宠美化工作台");
    overlay.innerHTML = '<div class="ms-card"><div class="ms-hd"><div class="ms-title">' + iconSvg("sparkles", { size: 16 }) + '<span>桌宠美化工作台</span></div><button type="button" class="iconbtn ms-close" id="msCloseBtn" aria-label="关闭">' + iconSvg("x", { size: 16 }) + '</button></div><div class="ms-bd"><div class="ms-stage" id="msStage" title="按住拖动调整照片位置"><div class="ms-badge-hint">' + esc(aspectBadge) + '</div><div class="ms-mock-dock"><div class="ms-mock-mascot" id="msDragTarget"><canvas id="msPreviewCanvas" width="256" height="256"></canvas></div><div class="ms-mock-input"><span class="ms-mock-ph">输入消息…（拖动上方桌宠可调整构图）</span><span class="ms-mock-send"></span></div></div></div><div class="ms-sec-lbl">美化样式</div><div class="ms-style-grid" id="msStyleGrid">' + MASCOT_BEAUTIFY_STYLES.map(
      (st) => '<button type="button" class="ms-style-btn' + (state.style === st.id ? " on" : "") + '" data-ms-style="' + st.id + '" title="' + esc(st.hint) + '"><span>' + esc(st.name) + "</span></button>"
    ).join("") + '</div><div class="ms-style-hint" id="msStyleHint"></div><div class="ms-ctrl-row" id="msZoomRow"><div class="ms-ctrl-hd"><span>画面缩放</span><span class="tsd-mono" id="msZoomVal"></span></div><div class="ms-zoom-line"><input type="range" id="msZoomRng" min="100" max="300" step="2" value="' + Math.round(state.zoom * 100) + '"><button type="button" class="btn ghost sm" id="msResetCropBtn" style="width:auto">复位</button></div></div><div class="ms-ctrl-row" id="msTolRow" style="display:none"><div class="ms-ctrl-hd"><span>去底容差（越大抠得越干净）</span><span class="tsd-mono" id="msTolVal">' + state.cutoutTolerance + '</span></div><input type="range" id="msTolRng" min="12" max="90" step="2" value="' + state.cutoutTolerance + '"></div><div class="ms-toggles"><button type="button" class="btn ghost sm ms-tog' + (state.stickerBorder ? " on" : "") + '" id="msBorderTog">贴纸白边</button><button type="button" class="btn ghost sm ms-tog' + (state.enhance ? " on" : "") + '" id="msEnhanceTog">色彩润色</button></div></div><div class="ms-ft"><button type="button" class="btn ghost sm" id="msCancelBtn" style="width:auto">取消</button><button type="button" class="btn primary sm" id="msApplyBtn" style="width:auto">应用美化桌宠</button></div></div>';
    document.body.appendChild(overlay);
    const canvas = $("msPreviewCanvas");
    const styleHintEl = $("msStyleHint");
    const zoomRow = $("msZoomRow");
    const zoomRng = $("msZoomRng");
    const zoomVal = $("msZoomVal");
    const tolRow = $("msTolRow");
    const tolRng = $("msTolRng");
    const tolVal = $("msTolVal");
    const borderTog = $("msBorderTog");
    const enhanceTog = $("msEnhanceTog");
    const applyBtn = $("msApplyBtn");
    const stage = $("msStage");
    let rafId = 0;
    const scheduleRender = () => {
      if (rafId) return;
      rafId = requestAnimationFrame(() => {
        rafId = 0;
        renderBeautifiedMascot(img, state, canvas);
      });
    };
    const syncUi = () => {
      overlay.querySelectorAll("[data-ms-style]").forEach((btn) => {
        btn.classList.toggle("on", btn.dataset.msStyle === state.style);
      });
      const meta = MASCOT_BEAUTIFY_STYLES.find((s) => s.id === state.style);
      if (styleHintEl) styleHintEl.textContent = meta ? meta.hint : "";
      if (zoomRow) zoomRow.style.display = state.style === "raw" ? "none" : "";
      if (zoomVal) zoomVal.textContent = state.zoom.toFixed(2) + "×";
      if (zoomRng) zoomRng.value = String(Math.round(state.zoom * 100));
      if (tolRow) tolRow.style.display = state.style === "cutout" ? "" : "none";
      if (tolVal) tolVal.textContent = String(state.cutoutTolerance);
      if (borderTog) {
        borderTog.style.display = state.style === "polaroid" || state.style === "soft" ? "none" : "";
        borderTog.classList.toggle("on", state.stickerBorder);
      }
      if (enhanceTog) enhanceTog.classList.toggle("on", state.enhance);
      scheduleRender();
    };
    const closeModal = () => {
      if (rafId) cancelAnimationFrame(rafId);
      document.removeEventListener("keydown", onKey);
      overlay.remove();
    };
    const onKey = (e) => {
      if (e.key === "Escape") closeModal();
    };
    document.addEventListener("keydown", onKey);
    overlay.onclick = (e) => {
      if (e.target === overlay) closeModal();
    };
    $("msCloseBtn").onclick = closeModal;
    $("msCancelBtn").onclick = closeModal;
    overlay.querySelectorAll("[data-ms-style]").forEach((btn) => {
      btn.onclick = () => {
        state.style = btn.dataset.msStyle;
        if (state.style === "raw") state.stickerBorder = false;
        else if (state.style === "circle" || state.style === "squircle" || state.style === "cutout") state.stickerBorder = true;
        syncUi();
      };
    });
    if (zoomRng) {
      zoomRng.oninput = () => {
        state.zoom = Math.max(1, Math.min(3, Number(zoomRng.value) / 100));
        if (zoomVal) zoomVal.textContent = state.zoom.toFixed(2) + "×";
        scheduleRender();
      };
    }
    if ($("msResetCropBtn")) {
      $("msResetCropBtn").onclick = () => {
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
    let dragging = false;
    let startX = 0, startY = 0, basePanX = 0, basePanY = 0;
    if (stage) {
      stage.onpointerdown = (e) => {
        if (state.style === "raw") return;
        dragging = true;
        startX = e.clientX;
        startY = e.clientY;
        basePanX = state.panX;
        basePanY = state.panY;
        try {
          stage.setPointerCapture(e.pointerId);
        } catch (_) {
        }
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
        try {
          stage.releasePointerCapture(e.pointerId);
        } catch (_) {
        }
      };
      stage.onpointerup = endDrag;
      stage.onpointercancel = endDrag;
    }
    applyBtn.onclick = async () => {
      applyBtn.disabled = true;
      applyBtn.textContent = "生成中…";
      try {
        const exportCanvas = document.createElement("canvas");
        exportCanvas.width = 512;
        exportCanvas.height = 512;
        renderBeautifiedMascot(img, state, exportCanvas);
        const blob = await new Promise((resolve, reject) => {
          exportCanvas.toBlob((b) => b ? resolve(b) : reject(new Error("PNG 导出失败")), "image/png");
        });
        if (typeof onApply === "function") {
          await onApply(blob, { ...state, metrics });
        }
        closeModal();
      } catch (err) {
        toast("桌宠生成失败：" + (err && err.message || err));
        applyBtn.disabled = false;
        applyBtn.textContent = "应用美化桌宠";
      }
    };
    syncUi();
  }

  // frontend/src/modules/theme-studio.js
  var THEME_CATALOG = [
    { id: "dark", name: "暗夜 Obsidian", group: "dark", bg: "#0a0d14", side: "#0c1018", card: "#171d2b", text: "#edf0f7", acc: "#6e7bf2" },
    { id: "midnight", name: "极夜蓝 Midnight", group: "dark", bg: "#070b14", side: "#090e1a", card: "#131d32", text: "#e6eefc", acc: "#5b9bff" },
    { id: "forest", name: "松石绿 Forest", group: "dark", bg: "#08100e", side: "#0a1411", card: "#152520", text: "#e6f4f0", acc: "#2ec492" },
    { id: "sunset", name: "暮光金 Sunset", group: "dark", bg: "#110c0f", side: "#140e12", card: "#241a21", text: "#f5eee9", acc: "#e59352" },
    { id: "catppuccin-mocha", name: "Catppuccin Mocha", group: "dark", bg: "#1e1e2e", side: "#181825", card: "#313244", text: "#cdd6f4", acc: "#cba6f7" },
    { id: "nord", name: "Nord 冰川", group: "dark", bg: "#2e3440", side: "#272c36", card: "#3b4252", text: "#eceff4", acc: "#88c0d0" },
    { id: "tokyo-night", name: "Tokyo Night", group: "dark", bg: "#1a1b26", side: "#16161e", card: "#24283b", text: "#c0caf5", acc: "#7aa2f7" },
    { id: "gruvbox-dark", name: "Gruvbox Dark", group: "dark", bg: "#282828", side: "#1d2021", card: "#3c3836", text: "#ebdbb2", acc: "#fabd2f" },
    { id: "rose-pine", name: "Rosé Pine", group: "dark", bg: "#191724", side: "#15131f", card: "#26233a", text: "#e0def4", acc: "#ebbcba" },
    { id: "kanagawa", name: "Kanagawa 神奈川", group: "dark", bg: "#1f1f28", side: "#181820", card: "#2a2a37", text: "#dcd7ba", acc: "#7e9cd8" },
    { id: "light", name: "白瓷日间 Porcelain", group: "light", bg: "#f6f7fb", side: "#f0f2f8", card: "#ffffff", text: "#121826", acc: "#4f5de8" },
    { id: "warm-paper", name: "Warm Paper 护眼纸", group: "light", bg: "#f7f5f0", side: "#f1eee6", card: "#fbfaf6", text: "#2b2b2b", acc: "#3b6ea5" },
    { id: "catppuccin-latte", name: "Catppuccin Latte", group: "light", bg: "#eff1f5", side: "#e6e9ef", card: "#f8f9fc", text: "#4c4f69", acc: "#8839ef" },
    { id: "rose-pine-dawn", name: "Rosé Pine Dawn", group: "light", bg: "#faf4ed", side: "#f4ede8", card: "#fffaf3", text: "#575279", acc: "#907aa9" },
    { id: "solarized-light", name: "Solarized Light", group: "light", bg: "#fdf6e3", side: "#f5eedb", card: "#fffbf0", text: "#3a4c52", acc: "#268bd2" }
  ];
  var THEMES = THEME_CATALOG.map((t) => [t.id, t.name, t.bg, t.card]);
  var LIGHT_THEME_IDS = new Set(THEME_CATALOG.filter((t) => t.group === "light").map((t) => t.id));
  var ACCENTS = [
    "#4c9aff",
    "#6e7bf2",
    "#a78bfa",
    "#e879f9",
    "#fb7185",
    "#ff8f6b",
    "#f59e0b",
    "#a3e635",
    "#34d399",
    "#2dd4bf",
    "#22d3ee",
    "#60a5fa"
  ];
  var MASCOT_PRESETS = [
    { id: "black-cat", name: "黑猫", path: "/static/mascots/black-cat.png" },
    { id: "silver-girl", name: "银发少女", path: "/static/mascots/silver-girl.png" },
    { id: "shiba", name: "柴犬", path: "/static/mascots/shiba.png" },
    { id: "catgirl", name: "猫娘", path: "/static/mascots/catgirl.png" },
    { id: "pixel-cat", name: "像素猫", path: "/static/mascots/pixel-cat.png" }
  ];
  var SURFACE_SWATCHES = [
    "#1b2236",
    "#262038",
    "#172b28",
    "#2c221c",
    "#2d1d29",
    "#1e2a3a",
    "#f2f4fa",
    "#fbf7ef"
  ];
  var THEME_CACHE_KEY = "agy_theme_cache_v1";
  var CUSTOM_VAR_KEYS = [
    "--bg",
    "--bg2",
    "--bg3",
    "--bg4",
    "--side-bg",
    "--code-bg",
    "--txt",
    "--dim",
    "--dim2",
    "--theme-acc",
    "--line",
    "--line2",
    "--glass",
    "--glass-strong"
  ];
  var _lastPersistedSnapshot = null;
  var _themeStudioInit = false;
  var _activeCustomThemeApplied = false;
  function getThemes() {
    return THEMES;
  }
  function getAccents() {
    return ACCENTS;
  }
  function normalizeCanonicalUploadPath(rawPath) {
    if (typeof rawPath !== "string") return "";
    const s = rawPath.trim();
    if (!s) return "";
    if (/^(?:data:|blob:)/i.test(s)) return s;
    let p = s;
    if (/^https?:\/\//i.test(s)) {
      try {
        const u = new URL(s);
        p = u.pathname || "";
        if (!p.includes("/uploads/")) return s;
      } catch (_) {
        return s;
      }
    } else {
      p = s.split("?")[0].split("#")[0];
    }
    const base = getBasePrefix();
    if (base) {
      while (p.startsWith(base + "/")) {
        p = p.slice(base.length);
      }
    }
    const idx = p.indexOf("/uploads/");
    if (idx !== -1) {
      const rest = p.slice(idx + "/uploads/".length).replace(/^\/+/, "");
      if (!rest || rest.includes("..")) return "";
      return "/uploads/" + rest.split("/").pop();
    }
    if (p.startsWith("uploads/")) {
      const rest = p.slice("uploads/".length).replace(/^\/+/, "");
      if (!rest || rest.includes("..")) return "";
      return "/uploads/" + rest.split("/").pop();
    }
    const mIdx = p.indexOf("/static/mascots/");
    if (mIdx !== -1) {
      const rest = p.slice(mIdx + "/static/mascots/".length).replace(/^\/+/, "");
      if (!rest || rest.includes("..")) return "";
      return "/static/mascots/" + rest.split("/").pop();
    }
    if (p.startsWith("static/mascots/")) {
      const rest = p.slice("static/mascots/".length).replace(/^\/+/, "");
      if (!rest || rest.includes("..")) return "";
      return "/static/mascots/" + rest.split("/").pop();
    }
    return s;
  }
  function resolveAssetUrl(rawPath) {
    const canonical = normalizeCanonicalUploadPath(rawPath);
    if (!canonical) return "";
    if (/^(?:https?:|data:|blob:)/i.test(canonical)) return canonical;
    if (canonical.startsWith("/static/mascots/")) {
      const base2 = getBasePrefix();
      return base2 ? base2 + canonical : canonical;
    }
    if (!canonical.startsWith("/uploads/")) return "";
    const base = getBasePrefix();
    const full = base ? base + canonical : canonical;
    const tok = getToken();
    if (!tok) return full;
    return full + (full.includes("?") ? "&" : "?") + "t=" + encodeURIComponent(tok);
  }
  function srgbToLinear(c) {
    const v = c / 255;
    return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
  }
  function linearToSrgb(v) {
    const clamped = Math.max(0, Math.min(1, v));
    const out = clamped <= 31308e-7 ? 12.92 * clamped : 1.055 * Math.pow(clamped, 1 / 2.4) - 0.055;
    return Math.round(Math.max(0, Math.min(255, out * 255)));
  }
  function rgbToOklch(r, g, b) {
    const lr = srgbToLinear(r), lg = srgbToLinear(g), lb = srgbToLinear(b);
    const l_ = Math.cbrt(0.4122214708 * lr + 0.5363325363 * lg + 0.0514459929 * lb);
    const m_ = Math.cbrt(0.2119034982 * lr + 0.6806995451 * lg + 0.1073969566 * lb);
    const s_ = Math.cbrt(0.0883024619 * lr + 0.2817188376 * lg + 0.6299787005 * lb);
    const L = 0.2104542553 * l_ + 0.793617785 * m_ - 0.0040720468 * s_;
    const a = 1.9779984951 * l_ - 2.428592205 * m_ + 0.4505937099 * s_;
    const bb = 0.0259040371 * l_ + 0.7827717662 * m_ - 0.808675766 * s_;
    const C = Math.hypot(a, bb);
    let H = Math.atan2(bb, a) * (180 / Math.PI);
    if (H < 0) H += 360;
    return { l: +L.toFixed(4), c: +C.toFixed(4), h: +H.toFixed(1) };
  }
  function oklchToHex(L, C, H) {
    const rad = H * Math.PI / 180;
    const a = C * Math.cos(rad);
    const b = C * Math.sin(rad);
    const l_ = L + 0.3963377774 * a + 0.2158037573 * b;
    const m_ = L - 0.1055613458 * a - 0.0638541728 * b;
    const s_ = L - 0.0894841775 * a - 1.291485548 * b;
    const l3 = l_ * l_ * l_, m3 = m_ * m_ * m_, s3 = s_ * s_ * s_;
    const lr = 4.0767416621 * l3 - 3.3077115913 * m3 + 0.2309699292 * s3;
    const lg = -1.2684380046 * l3 + 2.6097574011 * m3 - 0.3413193965 * s3;
    const lb = -0.0041960863 * l3 - 0.7034186147 * m3 + 1.707614701 * s3;
    const toHex = (n) => linearToSrgb(n).toString(16).padStart(2, "0");
    return "#" + toHex(lr) + toHex(lg) + toHex(lb);
  }
  function quantizeRgbaPixels(data) {
    const bins = /* @__PURE__ */ new Map();
    let fallbackR = 76, fallbackG = 154, fallbackB = 255, fallbackCount = 0;
    for (let i = 0; i < data.length; i += 4) {
      const a = data[i + 3];
      if (a < 96) continue;
      const r = data[i], g = data[i + 1], b = data[i + 2];
      const max2 = Math.max(r, g, b), min2 = Math.min(r, g, b);
      const sat = max2 === 0 ? 0 : (max2 - min2) / max2;
      const lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
      if (lum > 0.08 && lum < 0.94) {
        fallbackR += r;
        fallbackG += g;
        fallbackB += b;
        fallbackCount++;
      }
      const key = r >> 4 << 8 | g >> 4 << 4 | b >> 4;
      let entry = bins.get(key);
      if (!entry) {
        entry = { r: 0, g: 0, b: 0, count: 0, satSum: 0, lumSum: 0 };
        bins.set(key, entry);
      }
      entry.r += r;
      entry.g += g;
      entry.b += b;
      entry.count += 1;
      entry.satSum += sat;
      entry.lumSum += lum;
    }
    let best = null, bestScore = -1;
    for (const entry of bins.values()) {
      const avgSat = entry.satSum / entry.count;
      const avgLum = entry.lumSum / entry.count;
      if (avgLum < 0.1 || avgLum > 0.93) continue;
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
        b: Math.round(best.b / best.count)
      };
    }
    if (fallbackCount > 0) {
      return {
        r: Math.round(fallbackR / fallbackCount),
        g: Math.round(fallbackG / fallbackCount),
        b: Math.round(fallbackB / fallbackCount)
      };
    }
    return { r: 76, g: 154, b: 255 };
  }
  function deriveMaterialYouThemes(seed, name) {
    const ok = seed && typeof seed.h === "number" ? seed : rgbToOklch(seed.r ?? 76, seed.g ?? 154, seed.b ?? 255);
    const h = Number.isFinite(ok.h) ? (ok.h % 360 + 360) % 360 : 250;
    const baseC = Math.max(0.06, Math.min(0.2, Number(ok.c) || 0.14));
    const darkAccC = Math.max(0.13, Math.min(0.19, baseC * 1.1));
    const lightAccC = Math.max(0.14, Math.min(0.2, baseC * 1.15));
    const surfDarkC = Math.min(0.024, baseC * 0.18);
    const surfLightC = Math.min(0.016, baseC * 0.12);
    const darkAcc = oklchToHex(0.73, darkAccC, h);
    const lightAcc = oklchToHex(0.54, lightAccC, h);
    const seedHex = oklchToHex(Math.max(0.45, Math.min(0.75, ok.l || 0.62)), darkAccC, h);
    const id = "mu-" + Math.round(h) + "-" + Date.now().toString(36).slice(-4);
    return {
      id,
      name: String(name || "取色 #" + Math.round(h) + "°").slice(0, 28),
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
        dim: oklchToHex(0.745, surfDarkC * 1, h),
        dim2: oklchToHex(0.565, surfDarkC * 0.9, h),
        acc: darkAcc,
        line: "rgba(232, 238, 248, 0.10)",
        line2: "rgba(232, 238, 248, 0.18)",
        glass: "color-mix(in oklch, " + oklchToHex(0.18, surfDarkC, h) + " 82%, transparent)",
        glassStrong: "color-mix(in oklch, " + oklchToHex(0.15, surfDarkC, h) + " 93%, transparent)"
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
        line: "rgba(18, 24, 38, 0.10)",
        line2: "rgba(18, 24, 38, 0.18)",
        glass: "color-mix(in oklch, " + oklchToHex(0.985, surfLightC, h) + " 86%, transparent)",
        glassStrong: "color-mix(in oklch, " + oklchToHex(0.988, surfLightC, h) + " 96%, transparent)"
      }
    };
  }
  async function extractMaterialYouFromFile(fileOrBlob, nameHint) {
    const t0 = typeof performance !== "undefined" ? performance.now() : Date.now();
    try {
      if (!fileOrBlob) throw new Error("未提供图片文件");
      const SIZE = 128;
      let source = null;
      let revokeUrl = "";
      if (typeof createImageBitmap === "function") {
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
          img.onerror = () => reject(new Error("图片解码失败"));
          img.src = revokeUrl;
        });
      }
      try {
        const canvas = typeof OffscreenCanvas === "function" ? new OffscreenCanvas(SIZE, SIZE) : Object.assign(document.createElement("canvas"), { width: SIZE, height: SIZE });
        const ctx = canvas.getContext("2d", { willReadFrequently: true });
        if (!ctx) throw new Error("Canvas 2D 不可用");
        ctx.clearRect(0, 0, SIZE, SIZE);
        ctx.drawImage(source, 0, 0, SIZE, SIZE);
        const imgData = ctx.getImageData(0, 0, SIZE, SIZE);
        const seedRgb = quantizeRgbaPixels(imgData.data);
        const label = nameHint || (fileOrBlob.name ? fileOrBlob.name.replace(/\.[^.]+$/, "") : "传图取色");
        const theme = deriveMaterialYouThemes(seedRgb, label);
        const elapsedMs = Math.round(((typeof performance !== "undefined" ? performance.now() : Date.now()) - t0) * 10) / 10;
        return { ok: true, theme, seedRgb, elapsedMs };
      } finally {
        if (source && typeof source.close === "function") {
          try {
            source.close();
          } catch (_) {
          }
        }
        if (revokeUrl) {
          try {
            URL.revokeObjectURL(revokeUrl);
          } catch (_) {
          }
        }
      }
    } catch (err) {
      return { ok: false, error: String(err && err.message || err || "取色失败") };
    }
  }
  function parseCustomThemeRef(themeRef) {
    const s = String(themeRef || "");
    if (!s.startsWith("custom:")) return null;
    const parts = s.split(":");
    const id = parts[1] || "";
    const variant = parts[2] === "light" ? "light" : "dark";
    const list = Array.isArray(CFG.customThemes) ? CFG.customThemes : [];
    const found = list.find((t) => t && t.id === id);
    if (!found) return null;
    return { entry: found, variant, tokens: found[variant] || found.dark };
  }
  function isLightThemeRef(themeRef) {
    const custom = parseCustomThemeRef(themeRef);
    if (custom) return custom.variant === "light";
    return LIGHT_THEME_IDS.has(String(themeRef || ""));
  }
  function resolveDayNightTheme() {
    const mode = String(CFG.themeMode || "manual").toLowerCase();
    const isDarkOs = typeof window !== "undefined" && window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)").matches : true;
    if (mode === "auto" || CFG.dayNightSync) {
      return isDarkOs ? CFG.nightTheme || "catppuccin-mocha" : CFG.dayTheme || "warm-paper";
    }
    if (mode === "light") return CFG.dayTheme || "warm-paper";
    if (mode === "dark") return CFG.nightTheme || "catppuccin-mocha";
    return CFG.activeTheme || CFG.theme || "dark";
  }
  function extractHueFromAccent(accentStr) {
    const s = String(accentStr || "").trim();
    const m = s.match(/oklch\(\s*[\d.]+\s+[\d.]+\s+([\d.]+)/i);
    if (m) return Math.round(Number(m[1]) % 360);
    const hex = s.match(/^#([0-9a-f]{6})$/i);
    if (hex) {
      const n = parseInt(hex[1], 16);
      const ok = rgbToOklch(n >> 16 & 255, n >> 8 & 255, n & 255);
      return Math.round(ok.h);
    }
    return 250;
  }
  function makeOklchAccentForHue(hueDeg, isLight) {
    const h = (Math.round(Number(hueDeg) || 0) % 360 + 360) % 360;
    return isLight ? "oklch(0.56 0.18 " + h + ")" : "oklch(0.70 0.16 " + h + ")";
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
        panelBlur: CFG.panelBlur
      };
      localStorage.setItem(THEME_CACHE_KEY, JSON.stringify(cache));
    } catch (_) {
    }
  }
  function hydrateThemeCache() {
    try {
      const raw = localStorage.getItem(THEME_CACHE_KEY);
      if (!raw) return;
      const cached = JSON.parse(raw);
      if (cached && typeof cached === "object") {
        Object.assign(CFG, cached);
        applyCfg();
      }
    } catch (_) {
    }
  }
  function syncWallpaperAndMascot() {
    const wpUrl = resolveAssetUrl(CFG.wallpaper || "");
    const opacity = Math.max(0.05, Math.min(1, Number(CFG.wallpaperOpacity ?? 0.55) || 0.55));
    const blurPx = Math.max(0, Math.min(24, Math.round(Number(CFG.wallpaperBlur ?? 0) || 0)));
    let wpLayer = $("chatWallpaperLayer");
    if (!wpLayer && wpUrl) {
      wpLayer = document.createElement("div");
      wpLayer.id = "chatWallpaperLayer";
      wpLayer.setAttribute("aria-hidden", "true");
      wpLayer.innerHTML = '<div class="wp-img"></div><div class="wp-scrim"></div>';
      document.body.insertBefore(wpLayer, document.body.firstChild);
    }
    const hasWallpaper = Boolean(wpUrl);
    const heavyBlur = hasWallpaper && blurPx >= 12;
    document.documentElement.classList.toggle("has-wallpaper", hasWallpaper);
    document.documentElement.classList.toggle("wallpaper-heavy-blur", heavyBlur);
    document.body.classList.toggle("has-wallpaper", hasWallpaper);
    document.body.classList.toggle("wallpaper-heavy-blur", heavyBlur);
    if (wpLayer) {
      wpLayer.style.display = hasWallpaper ? "block" : "none";
      const imgEl = wpLayer.querySelector(".wp-img");
      if (imgEl) {
        imgEl.style.backgroundImage = hasWallpaper ? 'url("' + wpUrl.replace(/"/g, '\\"') + '")' : "none";
        imgEl.style.opacity = String(opacity);
        imgEl.style.filter = blurPx > 0 ? "blur(" + blurPx + "px)" : "none";
        imgEl.style.inset = blurPx > 0 ? "-16px" : "0";
        imgEl.style.transform = blurPx > 0 ? "scale(1.06)" : "none";
      }
    }
    const mascotUrl = resolveAssetUrl(CFG.mascotImage || "");
    const showMascot = Boolean(CFG.mascotEnabled && mascotUrl);
    const mStyle = String(CFG.mascotStyle || "peek").toLowerCase() === "badge" ? "badge" : "peek";
    const mSize = Math.max(56, Math.min(160, Math.round(Number(CFG.mascotSize ?? 96) || 96)));
    const dockHost = $("stComposerDock");
    const preferredHost = dockHost || $("main") || document.body;
    let mLayer = $("chatMascotLayer");
    if (!mLayer && showMascot) {
      mLayer = document.createElement("div");
      mLayer.id = "chatMascotLayer";
      mLayer.setAttribute("aria-hidden", "true");
      mLayer.innerHTML = '<img alt="" decoding="async"><span class="mascot-drag-pill">松手固定位置</span>';
      preferredHost.appendChild(mLayer);
    }
    if (mLayer) {
      if (showMascot && mLayer.parentElement !== preferredHost) {
        preferredHost.appendChild(mLayer);
      }
      if (!mLayer.querySelector(".mascot-drag-pill")) {
        const pill = document.createElement("span");
        pill.className = "mascot-drag-pill";
        pill.textContent = "松手固定位置";
        mLayer.appendChild(pill);
      }
      mLayer.dataset.style = mStyle;
      mLayer.dataset.anchored = dockHost ? "dock" : "fixed";
      mLayer.style.setProperty("--mascot-size", mSize + "px");
      mLayer.style.display = showMascot ? "block" : "none";
      if (showMascot) {
        applyClampedMascotOffset(mLayer, Number(CFG.mascotOffsetX) || 0, Number(CFG.mascotOffsetY) || 0);
      }
      const img = mLayer.querySelector("img");
      if (img && showMascot && img.getAttribute("src") !== mascotUrl) {
        img.src = mascotUrl;
      }
    }
  }
  function clampMascotOffsets(mLayer, ox, oy) {
    const rawX = Math.round(Number(ox) || 0);
    const rawY = Math.round(Number(oy) || 0);
    if (!mLayer || typeof window === "undefined") return { x: rawX, y: rawY };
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
      y: Math.round(Math.max(minY, Math.min(maxY, rawY)))
    };
  }
  function applyClampedMascotOffset(mLayer, ox, oy) {
    const clamped = clampMascotOffsets(mLayer, ox, oy);
    mLayer.dataset.ox = String(clamped.x);
    mLayer.dataset.oy = String(clamped.y);
    mLayer.style.setProperty("--mascot-x", clamped.x + "px");
    mLayer.style.setProperty("--mascot-y", clamped.y + "px");
    return clamped;
  }
  var _mascotDragInit = false;
  function initMascotDrag() {
    if (_mascotDragInit || typeof document === "undefined") return;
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
      const drawer = $("themeDrawer");
      if (drawer && drawer.classList.contains("on")) return true;
      if ($("mascotStudioOverlay")) return true;
      return false;
    };
    const cleanupPress = () => {
      if (pressTimer) {
        clearTimeout(pressTimer);
        pressTimer = 0;
      }
      pressing = false;
      activePointerId = null;
    };
    const finishDrag = (commit) => {
      if (pressTimer) {
        clearTimeout(pressTimer);
        pressTimer = 0;
      }
      const wasDragging = dragging;
      pressing = false;
      dragging = false;
      activePointerId = null;
      document.body.classList.remove("mascot-dragging");
      const mLayer = $("chatMascotLayer");
      if (mLayer) {
        mLayer.classList.remove("is-dragging");
        if (wasDragging) {
          mLayer.classList.add("is-settling");
          if (settleTimer) clearTimeout(settleTimer);
          settleTimer = setTimeout(() => {
            mLayer.classList.remove("is-settling");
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
        toast("桌宠位置已保存");
      }
    };
    document.addEventListener("pointerdown", (e) => {
      if (e.button !== void 0 && e.button !== 0) return;
      if (isOverlayOpen()) return;
      const mLayer = $("chatMascotLayer");
      if (!mLayer || mLayer.style.display === "none") return;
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
        mLayer.classList.remove("is-settling");
        mLayer.classList.add("is-dragging");
        document.body.classList.add("mascot-dragging");
        try {
          if (navigator.vibrate) navigator.vibrate(18);
        } catch (_) {
        }
      }, HOLD_MS);
    }, { passive: true });
    window.addEventListener("pointermove", (e) => {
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
      const mLayer = $("chatMascotLayer");
      if (!mLayer) return;
      const clamped = applyClampedMascotOffset(mLayer, baseOx + dx, baseOy + dy);
      curOx = clamped.x;
      curOy = clamped.y;
    }, { passive: true });
    window.addEventListener("touchmove", (e) => {
      if (dragging) e.preventDefault();
    }, { passive: false });
    window.addEventListener("pointerup", (e) => {
      if (!pressing && !dragging) return;
      if (activePointerId !== null && e.pointerId !== activePointerId) return;
      finishDrag(true);
    }, { passive: true });
    window.addEventListener("pointercancel", (e) => {
      if (!pressing && !dragging) return;
      if (activePointerId !== null && e.pointerId !== activePointerId) return;
      finishDrag(false);
    }, { passive: true });
    document.addEventListener("contextmenu", (e) => {
      if (pressing || dragging) e.preventDefault();
    });
    window.addEventListener("resize", () => {
      const mLayer = $("chatMascotLayer");
      if (mLayer && mLayer.style.display !== "none") {
        applyClampedMascotOffset(mLayer, Number(CFG.mascotOffsetX) || 0, Number(CFG.mascotOffsetY) || 0);
      }
    });
  }
  function applyCfg() {
    const effective = resolveDayNightTheme();
    const custom = parseCustomThemeRef(effective);
    const r = document.documentElement.style;
    if (custom && custom.tokens) {
      document.documentElement.setAttribute("data-theme", custom.variant);
      document.documentElement.setAttribute("data-custom-theme", custom.entry.id);
      const tk = custom.tokens;
      r.setProperty("--bg", tk.bg);
      r.setProperty("--bg2", tk.bg2);
      r.setProperty("--bg3", tk.bg3);
      r.setProperty("--bg4", tk.bg4);
      r.setProperty("--side-bg", tk.sideBg);
      r.setProperty("--code-bg", tk.codeBg);
      r.setProperty("--txt", tk.txt);
      r.setProperty("--dim", tk.dim);
      r.setProperty("--dim2", tk.dim2);
      r.setProperty("--theme-acc", tk.acc);
      r.setProperty("--line", tk.line);
      r.setProperty("--line2", tk.line2);
      if (tk.glass) r.setProperty("--glass", tk.glass);
      if (tk.glassStrong) r.setProperty("--glass-strong", tk.glassStrong);
      _activeCustomThemeApplied = true;
    } else {
      if (_activeCustomThemeApplied) {
        for (const k of CUSTOM_VAR_KEYS) r.removeProperty(k);
        _activeCustomThemeApplied = false;
      }
      document.documentElement.removeAttribute("data-custom-theme");
      document.documentElement.setAttribute("data-theme", effective || CFG.theme || "dark");
    }
    if (CFG.accent) {
      r.setProperty("--user-acc", CFG.accent);
    } else {
      r.removeProperty("--user-acc");
    }
    r.removeProperty("--acc");
    r.removeProperty("--acc2");
    r.removeProperty("--acc-grad");
    const bodyFs = Math.max(12, Math.min(22, Number(CFG.fontSize) || 15));
    const codeFs = Math.max(11, Math.min(19, Number(CFG.codeFontSize) || 14));
    const readW = Math.max(560, Math.min(1040, Number(CFG.readWidth) || 720));
    const avSize = Math.max(20, Math.min(64, Math.round(Number(CFG.avatarSize ?? 28) || 28)));
    const panelOp = Math.max(0.15, Math.min(0.98, Number(CFG.panelOpacity ?? 0.62) || 0.62));
    const panelBlurPx = Math.max(0, Math.min(24, Math.round(Number(CFG.panelBlur ?? 0) || 0)));
    const bubbleCol = String(CFG.bubbleColor || "").trim();
    const composerCol = String(CFG.composerColor || "").trim();
    r.setProperty("--fs", bodyFs + "px");
    r.setProperty("--code-fs", codeFs + "px");
    r.setProperty("--reading-max-w", readW + "px");
    r.setProperty("--chat-av-size", avSize + "px");
    r.setProperty("--panel-opacity", String(panelOp));
    r.setProperty("--panel-opacity-pct", Math.round(panelOp * 100) + "%");
    r.setProperty("--panel-blur", panelBlurPx > 0 ? "blur(" + panelBlurPx + "px)" : "none");
    if (bubbleCol) {
      r.setProperty("--custom-bubble-bg", bubbleCol);
    } else {
      r.removeProperty("--custom-bubble-bg");
    }
    if (composerCol) {
      r.setProperty("--custom-composer-bg", composerCol);
    } else {
      r.removeProperty("--custom-composer-bg");
    }
    document.documentElement.classList.toggle("has-custom-bubble", Boolean(bubbleCol));
    document.documentElement.classList.toggle("has-custom-composer", Boolean(composerCol));
    r.setProperty("--mw", (Number(CFG.msgWidth) || 100) + "%");
    r.setProperty("--sw", (Number(CFG.sidebarWidth) || 280) + "px");
    r.setProperty("--gap", (CFG.density === "compact" ? 9 : CFG.density === "loose" ? 20 : 14) + "px");
    r.setProperty("--pad", CFG.density === "compact" ? "9px 10px 6px" : CFG.density === "loose" ? "20px 16px 12px" : "14px 12px 8px");
    const isWide = Boolean(CFG.wideMode || CFG.readMode === "wide");
    document.documentElement.classList.toggle("wide-mode", isWide);
    const metaTheme = document.querySelector("meta[name=theme-color]");
    if (metaTheme) {
      try {
        metaTheme.setAttribute("content", getComputedStyle(document.body).backgroundColor);
      } catch (_) {
      }
    }
    syncWallpaperAndMascot();
    syncThinkIcons();
    renderAcctCard();
    writeThemeLocalCache();
    bus.emit("theme:applied", { effective, isWide });
  }
  function resolveAiIdentity(modelKey) {
    const map = CFG.modelAvatars && typeof CFG.modelAvatars === "object" ? CFG.modelAvatars : {};
    let entry = null;
    const mk = String(modelKey || "").trim();
    if (mk) {
      entry = map[mk] || map["model:" + mk] || null;
      if (!entry && mk.startsWith("relay:")) {
        const bare = mk.replace(/^relay:[^:]+:/, "");
        entry = map[bare] || map["model:" + bare] || null;
      }
    }
    if (!entry && store.session && CFG.sessionTags && CFG.sessionTags[store.session]) {
      const rawTag = CFG.sessionTags[store.session];
      const tagId = typeof rawTag === "string" ? rawTag : rawTag.tagId || rawTag.projectId || "";
      if (tagId) {
        entry = map["tag:" + tagId] || map[tagId] || null;
      }
    }
    let avatar = CFG.aiAvatar || "";
    let name = (CFG.aiName || "Antigravity").trim() || "Antigravity";
    if (typeof entry === "string" && entry.trim()) {
      avatar = entry.trim();
    } else if (entry && typeof entry === "object") {
      if (entry.avatar || entry.canonicalPath || entry.url) {
        avatar = String(entry.avatar || entry.canonicalPath || entry.url).trim();
      }
      if (entry.name && String(entry.name).trim()) {
        name = String(entry.name).trim();
      }
    }
    return { avatar, name, shape: CFG.aiAvatarShape === "rounded" ? "rounded" : "circle" };
  }
  function avatarHtml(isUser, size3, opts) {
    const s = size3 || 22;
    const fs = Math.max(11, Math.round(s * 0.52));
    if (!isUser) {
      const idn = resolveAiIdentity(opts && opts.model);
      const shapeCls = idn.shape === "rounded" ? " av-rounded" : "";
      const imgUrl2 = resolveAssetUrl(idn.avatar);
      if (imgUrl2) {
        return '<span class="av ai' + shapeCls + '" style="width:' + s + "px;height:" + s + 'px"><img src="' + esc(imgUrl2) + '" alt="AI"></span>';
      }
      if (idn.avatar && !idn.avatar.startsWith("/uploads/")) {
        return '<span class="av ai' + shapeCls + '" style="width:' + s + "px;height:" + s + "px;font-size:" + fs + 'px">' + esc(idn.avatar.slice(0, 2)) + "</span>";
      }
      return '<span class="av ai' + shapeCls + '" style="width:' + s + "px;height:" + s + 'px"><svg viewBox="0 0 24 24" width="' + Math.round(s * 0.62) + '" height="' + Math.round(s * 0.62) + '" fill="none"><path d="M12 2l2.6 7.4L22 12l-7.4 2.6L12 22l-2.6-7.4L2 12l7.4-2.6L12 2z" fill="#fff"/></svg></span>';
    }
    const v = (CFG.userAvatar || "").trim();
    const imgUrl = resolveAssetUrl(v);
    if (imgUrl) {
      return '<span class="av" style="width:' + s + "px;height:" + s + 'px"><img src="' + esc(imgUrl) + '" alt="avatar"></span>';
    }
    const ch = v || ((CFG.userName || "你").trim().slice(0, 1).toUpperCase() || "你");
    return '<span class="av" style="width:' + s + "px;height:" + s + "px;font-size:" + fs + 'px">' + esc(ch) + "</span>";
  }
  function syncThinkIcons() {
    const st = normalizeThinkIconStyle(CFG.thinkIcon);
    document.documentElement.dataset.thinkIcon = st;
    const svgHtml = thinkIconSvg(st, { size: 15 });
    document.querySelectorAll(".tl-think-ico").forEach((el) => {
      if (el.dataset.thinkIcon !== st) {
        el.dataset.thinkIcon = st;
        el.innerHTML = svgHtml;
      }
    });
  }
  function renderAcctCard() {
    const card = $("acctCard");
    if (card) {
      const nm = (CFG.userName || "").trim() || "我的账号";
      const email = store.ACCT_INFO && store.ACCT_INFO.email || "";
      const regShort = store.ACCT_INFO && store.ACCT_INFO.regionShort || "";
      const sub = [regShort, store.TIER && store.TIER.name, email || (CFG.userNote || "").trim()].filter(Boolean).join(" · ") || "点击管理账号与头像";
      card.innerHTML = avatarHtml(true, 34) + '<div class="info"><div class="nm">' + esc(nm) + '</div><div class="sub">' + esc(sub) + '</div></div><span class="chev">›</span>';
    }
    const chatAvSize = Math.max(20, Math.min(64, Math.round(Number(CFG.avatarSize ?? 28) || 28)));
    document.querySelectorAll(".msg.u .who").forEach((el) => {
      el.innerHTML = avatarHtml(true, chatAvSize) + "<span>" + esc((CFG.userName || "你").trim() || "你") + "</span>";
    });
    const aiPrev = $("tsAiAvPrev");
    if (aiPrev) aiPrev.innerHTML = avatarHtml(false, 42);
    document.querySelectorAll(".msg.a .who").forEach((el) => {
      const bd = el.querySelector(".badge");
      const modelTxt = bd ? bd.textContent : "";
      const idn = resolveAiIdentity(modelTxt);
      const avSpan = el.querySelector(".av");
      const nmSpan = avSpan && avSpan.nextElementSibling && !avSpan.nextElementSibling.classList.contains("badge") ? avSpan.nextElementSibling : null;
      if (avSpan) avSpan.outerHTML = avatarHtml(false, chatAvSize, { model: modelTxt });
      if (nmSpan) nmSpan.textContent = idn.name;
    });
  }
  function snapshotPersistedCfg() {
    try {
      _lastPersistedSnapshot = JSON.parse(JSON.stringify(CFG));
    } catch (_) {
      _lastPersistedSnapshot = Object.assign({}, CFG);
    }
  }
  var DEEP_MERGE_KEYS = /* @__PURE__ */ new Set(["sessionTags", "modelAvatars"]);
  function applyPatchToLocalCfg(target, patchObj) {
    for (const [k, v] of Object.entries(patchObj)) {
      if (DEEP_MERGE_KEYS.has(k) && v && typeof v === "object" && !Array.isArray(v)) {
        const cur = target[k] && typeof target[k] === "object" && !Array.isArray(target[k]) ? Object.assign({}, target[k]) : {};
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
  async function patchCfg(patchObj, opts) {
    if (!patchObj || typeof patchObj !== "object") return;
    applyPatchToLocalCfg(CFG, patchObj);
    if (!opts || opts.apply !== false) applyCfg();
    snapshotPersistedCfg();
    try {
      const r = await fetch("/api/settings", {
        method: "POST",
        headers: hdrs(),
        body: JSON.stringify({ patch: patchObj })
      });
      const j = await r.json().catch(() => null);
      if (j && j.settings && typeof j.settings === "object") {
        applyPatchToLocalCfg(CFG, j.settings);
        snapshotPersistedCfg();
      }
    } catch (_) {
    }
  }
  async function saveCfg(patchOverride) {
    if (patchOverride && typeof patchOverride === "object") {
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
      await fetch("/api/settings", {
        method: "POST",
        headers: hdrs(),
        body: JSON.stringify({ patch: CFG })
      });
    } catch (_) {
    }
  }
  function mountThemeControls(thBox, acBox, onChanged) {
    const effective = resolveDayNightTheme();
    if (thBox) {
      thBox.innerHTML = "";
      THEME_CATALOG.forEach((t) => {
        const d = document.createElement("div");
        d.className = "th" + (effective === t.id ? " on" : "");
        d.dataset.th = t.id;
        d.innerHTML = '<div class="pv" style="background:' + t.bg + '"><i style="background:' + t.card + ';width:70%"></i><i style="background:' + t.card + ';width:45%"></i><i style="background:' + (CFG.accent || t.acc) + ';width:55%"></i></div>' + esc(t.name);
        d.onclick = async () => {
          await patchCfg({ theme: t.id, activeTheme: t.id, themeMode: "manual" });
          if (onChanged) onChanged();
        };
        thBox.appendChild(d);
      });
    }
    if (acBox) {
      acBox.innerHTML = "";
      const defSw = document.createElement("div");
      defSw.className = "sw" + (!CFG.accent ? " on" : "");
      defSw.title = "使用当前主题默认强调色";
      defSw.style.cssText = "background:conic-gradient(from 0deg,var(--theme-acc,#6e7bf2),var(--ok,#34d399),var(--warn,#fbbf24),var(--theme-acc,#6e7bf2))";
      defSw.onclick = async () => {
        await patchCfg({ accent: "", accentColor: "" });
        if (onChanged) onChanged();
      };
      acBox.appendChild(defSw);
      ACCENTS.forEach((c) => {
        const d = document.createElement("div");
        d.className = "sw" + (CFG.accent === c ? " on" : "");
        d.style.background = c;
        d.onclick = async () => {
          await patchCfg({ accent: c, accentColor: c });
          if (onChanged) onChanged();
        };
        acBox.appendChild(d);
      });
    }
  }
  function ensureHiddenAssetInputs() {
    const specs = [
      ["tsMaterialImgInput", "image/*"],
      ["tsAiAvatarInput", "image/*"],
      ["tsWallpaperInput", "image/*"],
      ["tsMascotInput", "image/*"]
    ];
    for (const [id, accept] of specs) {
      if (!$(id)) {
        const inp2 = document.createElement("input");
        inp2.type = "file";
        inp2.id = id;
        inp2.accept = accept;
        inp2.style.display = "none";
        document.body.appendChild(inp2);
      }
    }
  }
  async function uploadVisualAsset(file, opts) {
    const o = opts || {};
    let blob = file;
    let fname = file.name || "asset_" + Date.now() + ".png";
    if (!o.preserveAlpha) {
      const prep = await prepareImageForUpload(file, {
        maxSide: o.maxSide || 1600,
        quality: o.quality || 0.86,
        force: Boolean(o.force)
      });
      blob = prep.blob;
      fname = prep.name || fname;
    }
    const ext = (fname.split(".").pop() || "png").replace(/[^a-zA-Z0-9]/g, "") || "png";
    const res = await uploadRawBinary(blob, (o.prefix || "studio") + "_" + Date.now() + "." + ext);
    return normalizeCanonicalUploadPath(res.canonicalPath || res.url || "");
  }
  function renderMiniThemeCard(t, isActive) {
    return '<button type="button" class="ts-card' + (isActive ? " on" : "") + '" data-theme-id="' + esc(t.id) + '" title="' + esc(t.name) + '"><div class="ts-pv" style="background:' + esc(t.bg) + '"><div class="ts-pv-side" style="background:' + esc(t.side) + '"><span></span><span></span></div><div class="ts-pv-main"><div class="ts-pv-bar" style="background:' + esc(t.card) + '"></div><div class="ts-pv-msg u" style="background:' + esc(t.acc) + '"></div><div class="ts-pv-msg a" style="background:' + esc(t.card) + '"><i style="background:' + esc(t.text) + '"></i></div></div><span class="ts-pv-dot" style="background:' + esc(t.acc) + '"></span></div><div class="ts-card-nm"><span>' + esc(t.name) + "</span>" + (isActive ? iconSvg("check", { size: 13, cls: "ts-chk" }) : "") + "</div></button>";
  }
  function ensureThemeDrawer() {
    let mask2 = $("themeDrawerMask");
    if (!mask2) {
      mask2 = document.createElement("div");
      mask2.id = "themeDrawerMask";
      mask2.onclick = () => closeThemeStudio();
      document.body.appendChild(mask2);
    }
    let drawer = $("themeDrawer");
    if (!drawer) {
      drawer = document.createElement("aside");
      drawer.id = "themeDrawer";
      drawer.setAttribute("role", "dialog");
      drawer.setAttribute("aria-label", "主题调色板与装扮工作室");
      drawer.innerHTML = '<div class="tsd-hd"><div class="tsd-title">' + iconSvg("palette", { size: 17 }) + '<span>主题调色板</span></div><button type="button" class="iconbtn tsd-close" id="themeDrawerClose" aria-label="关闭调色板">' + iconSvg("x", { size: 16 }) + '</button></div><div class="tsd-bd" id="themeDrawerBody"></div>';
      document.body.appendChild(drawer);
      $("themeDrawerClose").onclick = () => closeThemeStudio();
    }
    return drawer;
  }
  function renderThemeDrawerBody() {
    const body = $("themeDrawerBody");
    if (!body) return;
    ensureHiddenAssetInputs();
    const effective = resolveDayNightTheme();
    const isLight = isLightThemeRef(effective);
    const currentHue = extractHueFromAccent(CFG.accent || "");
    const darkThemes = THEME_CATALOG.filter((t) => t.group === "dark");
    const lightThemes = THEME_CATALOG.filter((t) => t.group === "light");
    const customList = Array.isArray(CFG.customThemes) ? CFG.customThemes : [];
    const themeMode = String(CFG.themeMode || "manual");
    const wpOpacityPct = Math.round(Math.max(0.05, Math.min(1, Number(CFG.wallpaperOpacity ?? 0.55) || 0.55)) * 100);
    const wpBlur = Math.max(0, Math.min(24, Math.round(Number(CFG.wallpaperBlur ?? 0) || 0)));
    const mascotStyle = String(CFG.mascotStyle || "peek").toLowerCase() === "badge" ? "badge" : "peek";
    const mascotSize = Math.max(56, Math.min(160, Math.round(Number(CFG.mascotSize ?? 96) || 96)));
    const avatarSize = Math.max(20, Math.min(64, Math.round(Number(CFG.avatarSize ?? 28) || 28)));
    const thinkIcon = normalizeThinkIconStyle(CFG.thinkIcon);
    const panelOpPct = Math.round(Math.max(0.15, Math.min(0.98, Number(CFG.panelOpacity ?? 0.62) || 0.62)) * 100);
    const panelBlur = Math.max(0, Math.min(24, Math.round(Number(CFG.panelBlur ?? 0) || 0)));
    const bubbleColor = String(CFG.bubbleColor || "").trim();
    const composerColor = String(CFG.composerColor || "").trim();
    const curMascotNorm = normalizeCanonicalUploadPath(CFG.mascotImage || "");
    const modelAvatars = CFG.modelAvatars && typeof CFG.modelAvatars === "object" ? CFG.modelAvatars : {};
    const modelEntries = Object.entries(modelAvatars).filter(([, v]) => Boolean(v));
    const themeOptionsHtml = (selectedId) => THEME_CATALOG.map(
      (t) => '<option value="' + esc(t.id) + '"' + (selectedId === t.id ? " selected" : "") + ">" + (t.group === "dark" ? "☾ " : "☀ ") + esc(t.name) + "</option>"
    ).join("") + customList.map(
      (ct) => '<option value="custom:' + esc(ct.id) + ':dark"' + (selectedId === "custom:" + ct.id + ":dark" ? " selected" : "") + ">✦ " + esc(ct.name) + ' (暗)</option><option value="custom:' + esc(ct.id) + ':light"' + (selectedId === "custom:" + ct.id + ":light" ? " selected" : "") + ">✦ " + esc(ct.name) + " (浅)</option>"
    ).join("");
    body.innerHTML = // Section 1: Day/Night Dual Binding
    '<section class="tsd-sec"><div class="tsd-sec-hd"><span>日夜主题模式</span><span class="tsd-hint">' + (themeMode === "auto" ? "跟随系统" : themeMode === "light" ? "固定日间" : themeMode === "dark" ? "固定夜间" : "手动自选") + '</span></div><div class="tsd-seg" id="tsModeSeg">' + [["auto", "sun", "自动日夜"], ["light", "sun", "日间"], ["dark", "moon", "夜间"], ["manual", "monitor", "手动"]].map(
      ([m, ic, lbl]) => '<button type="button" class="tsd-seg-btn' + (themeMode === m ? " on" : "") + '" data-tmode="' + m + '">' + iconSvg(ic, { size: 13 }) + "<span>" + lbl + "</span></button>"
    ).join("") + '</div><div class="tsd-dn-grid"><label class="tsd-field"><span>日间偏好</span><select class="inp2" id="tsDaySel">' + themeOptionsHtml(CFG.dayTheme || "warm-paper") + '</select></label><label class="tsd-field"><span>夜间偏好</span><select class="inp2" id="tsNightSel">' + themeOptionsHtml(CFG.nightTheme || "catppuccin-mocha") + '</select></label></div></section><section class="tsd-sec"><div class="tsd-sec-hd"><span>暗色经典主题 (' + darkThemes.length + ')</span></div><div class="ts-grid">' + darkThemes.map((t) => renderMiniThemeCard(t, effective === t.id)).join("") + '</div><div class="tsd-sec-hd" style="margin-top:12px"><span>浅色护眼主题 (' + lightThemes.length + ')</span></div><div class="ts-grid">' + lightThemes.map((t) => renderMiniThemeCard(t, effective === t.id)).join("") + '</div></section><section class="tsd-sec"><div class="tsd-sec-hd"><span>OKLCH 强调色</span><span class="tsd-mono" id="tsHueVal">' + (CFG.accent ? currentHue + "°" : "主题默认") + '</span></div><div class="ts-swatches" id="tsAccentBalls"><button type="button" class="ts-ball def' + (!CFG.accent ? " on" : "") + '" data-acc="" title="恢复主题默认强调色"></button>' + ACCENTS.map(
      (c) => '<button type="button" class="ts-ball' + (CFG.accent === c ? " on" : "") + '" data-acc="' + c + '" style="background:' + c + '" title="' + c + '"></button>'
    ).join("") + '</div><div class="tsd-slider-row"><input type="range" id="tsHueRng" class="ts-hue-slider" min="0" max="360" step="1" value="' + currentHue + '" aria-label="OKLCH 色相滑块"></div></section><section class="tsd-sec"><div class="tsd-sec-hd"><span>Material You 传图取色</span><span class="tsd-hint">128×128 本地离屏量化</span></div><div class="tsd-row-actions"><button type="button" class="btn sm primary" id="tsExtractBtn" style="flex:1">' + iconSvg("sparkles", { size: 14 }) + '<span>上传图片一键取色</span></button></div><div id="tsCustomThemesBox" class="ts-custom-list">' + (customList.length ? customList.map((ct) => {
      const darkId = "custom:" + ct.id + ":dark";
      const lightId = "custom:" + ct.id + ":light";
      return '<div class="ts-ct-item"><span class="ts-ct-dot" style="background:' + esc(ct.seedHex || ct.dark && ct.dark.acc || "#6e7bf2") + '"></span><span class="ts-ct-nm">' + esc(ct.name || ct.id) + '</span><button type="button" class="btn ghost sm ts-ct-apply' + (effective === darkId ? " on" : "") + '" data-ct="' + esc(darkId) + '" style="width:auto">暗</button><button type="button" class="btn ghost sm ts-ct-apply' + (effective === lightId ? " on" : "") + '" data-ct="' + esc(lightId) + '" style="width:auto">浅</button><button type="button" class="iconbtn ts-ct-del" data-ct-del="' + esc(ct.id) + '" title="删除色盘" style="width:28px;height:28px">' + iconSvg("trash", { size: 13 }) + "</button></div>";
    }).join("") : '<div class="tsd-empty">上传动漫壁纸、角色或照片，离线派生暗/浅双套和谐色盘</div>') + '</div></section><section class="tsd-sec"><div class="tsd-sec-hd"><span>AI 助手头像与称呼</span></div><div class="tsd-ai-row"><div id="tsAiAvPrev">' + avatarHtml(false, 42) + '</div><div style="flex:1;min-width:0;display:flex;flex-direction:column;gap:6px"><div style="display:flex;gap:6px"><input class="inp2" id="tsAiNameInp" value="' + esc(CFG.aiName || "Antigravity") + '" placeholder="AI 助手名称" style="flex:1"><button type="button" class="btn sm" id="tsAiNameSave" style="width:auto">保存</button></div><div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center"><button type="button" class="btn sm" id="tsAiUpBtn" style="width:auto">' + iconSvg("upload", { size: 13 }) + '<span>上传头像</span></button><button type="button" class="btn ghost sm" id="tsAiClrBtn" style="width:auto">默认</button><button type="button" class="btn ghost sm ts-shape-btn' + (CFG.aiAvatarShape !== "rounded" ? " on" : "") + '" data-shape="circle" style="width:auto">圆形</button><button type="button" class="btn ghost sm ts-shape-btn' + (CFG.aiAvatarShape === "rounded" ? " on" : "") + '" data-shape="rounded" style="width:auto">圆角方</button></div></div></div><div class="tsd-slider-block" style="margin-top:8px"><div class="tsd-slider-hd"><span>聊天头像大小</span><span class="tsd-mono" id="tsAvSizeVal">' + avatarSize + 'px</span></div><input type="range" id="tsAvSizeRng" min="20" max="64" step="2" value="' + avatarSize + '"></div><div class="tsd-sub-block"><div class="tsd-sub-lbl">思考过程图标（支持原生高刷动效）</div><div class="ts-think-grid">' + THINK_ICON_PRESETS.map((tp) => {
      const on = thinkIcon === tp.id;
      return '<button type="button" class="ts-think-card' + (on ? " on is-thinking" : "") + '" data-think-icon="' + tp.id + '" title="' + esc(tp.desc) + '"><span class="ts-think-pv">' + thinkIconSvg(tp.id, { size: 20 }) + '</span><span class="ts-think-nm">' + esc(tp.name) + "</span></button>";
    }).join("") + '</div></div><div class="tsd-sub-block"><div class="tsd-sub-lbl">按当前模型 / 标签独立配置角色头像</div><div style="display:flex;gap:6px"><input class="inp2" id="tsModelKeyInp" placeholder="模型ID 或 tag:标签ID（留空用当前模型）" style="flex:1;font-size:12px"><button type="button" class="btn ghost sm" id="tsModelAvBindBtn" style="width:auto">绑定当前头像</button></div>' + (modelEntries.length ? '<div class="ts-model-av-list">' + modelEntries.map(([k, v]) => {
      const nm = typeof v === "object" && v.name ? v.name : "";
      return '<div class="ts-mav-chip"><span>' + esc(k) + (nm ? " · " + esc(nm) : "") + '</span><button type="button" class="ts-mav-rm" data-mk="' + esc(k) + '" aria-label="移除">×</button></div>';
    }).join("") + "</div>" : "") + '</div></section><section class="tsd-sec"><div class="tsd-sec-hd"><span>壁纸与趴框桌宠</span><span class="tsd-hint">' + (wpBlur >= 12 && CFG.wallpaper ? "已开启防掉帧降级" : "独立 fixed 图层") + '</span></div><div class="tsd-row-actions"><button type="button" class="btn sm" id="tsWpUpBtn" style="flex:1">' + iconSvg("image", { size: 14 }) + "<span>上传壁纸（自动可取色）</span></button>" + (CFG.wallpaper ? '<button type="button" class="btn ghost sm" id="tsWpClrBtn" style="width:auto">清除</button>' : "") + '</div><div class="tsd-slider-block"><div class="tsd-slider-hd"><span>壁纸通透度</span><span class="tsd-mono" id="tsWpOpVal">' + wpOpacityPct + '%</span></div><input type="range" id="tsWpOpRng" min="5" max="100" step="1" value="' + wpOpacityPct + '"><div class="tsd-slider-hd"><span>柔焦模糊</span><span class="tsd-mono" id="tsWpBlurVal">' + wpBlur + 'px</span></div><input type="range" id="tsWpBlurRng" min="0" max="24" step="1" value="' + wpBlur + '"></div><div class="tsd-sub-block" style="margin-top:10px"><div class="tsd-sub-lbl">内置透明桌宠（一键切换）</div><div class="ts-mascot-grid">' + MASCOT_PRESETS.map((mp) => {
      const on = Boolean(CFG.mascotEnabled && curMascotNorm === mp.path);
      const src = resolveAssetUrl(mp.path);
      return '<button type="button" class="ts-mascot-card' + (on ? " on" : "") + '" data-mascot-preset="' + esc(mp.path) + '" title="' + esc(mp.name) + '"><img src="' + esc(src) + '" alt="' + esc(mp.name) + '" loading="lazy"><span>' + esc(mp.name) + "</span></button>";
    }).join("") + '</div></div><div class="tsd-mascot-row" style="margin-top:6px"><button type="button" class="btn ghost sm ts-mstyle-btn' + (mascotStyle === "peek" ? " on" : "") + '" data-mstyle="peek" style="flex:1">趴框探头</button><button type="button" class="btn ghost sm ts-mstyle-btn' + (mascotStyle === "badge" ? " on" : "") + '" data-mstyle="badge" style="flex:1">圆形徽章</button></div><div class="tsd-slider-block" style="margin-top:6px"><div class="tsd-slider-hd"><span>桌宠大小（长按桌宠可拖动位置）</span><span class="tsd-mono" id="tsMascotSizeVal">' + mascotSize + 'px</span></div><input type="range" id="tsMascotSizeRng" min="56" max="160" step="4" value="' + mascotSize + '"></div><div class="tsd-mascot-row" style="margin-top:6px"><button type="button" class="btn sm primary" id="tsMascotUpBtn" style="flex:1">' + iconSvg("sparkles", { size: 14 }) + "<span>上传照片 / 自定义桌宠</span></button>" + (CFG.mascotImage ? '<button type="button" class="btn ghost sm" id="tsMascotEditBtn" style="width:auto">美化</button>' : "") + (Number(CFG.mascotOffsetX) || Number(CFG.mascotOffsetY) ? '<button type="button" class="btn ghost sm" id="tsMascotResetPosBtn" style="width:auto">归位</button>' : "") + '<button type="button" class="btn ghost sm' + (CFG.mascotEnabled ? " on" : "") + '" id="tsMascotTgBtn" style="width:auto">' + (CFG.mascotEnabled ? "已展示" : "已隐藏") + "</button>" + (CFG.mascotImage ? '<button type="button" class="btn ghost sm" id="tsMascotClrBtn" style="width:auto">清除</button>' : "") + '</div></section><section class="tsd-sec"><div class="tsd-sec-hd"><span>气泡与输入框配色</span><span class="tsd-hint">独立底色 + 磨砂透度</span></div><div class="tsd-color-group"><div class="tsd-slider-hd"><span>聊天气泡底色</span><span class="tsd-mono">' + esc(bubbleColor || "跟随主题") + '</span></div><div class="ts-surf-row"><button type="button" class="ts-ball def' + (!bubbleColor ? " on" : "") + '" data-bubble-col="" title="恢复主题默认气泡色"></button>' + SURFACE_SWATCHES.map(
      (c) => '<button type="button" class="ts-ball' + (bubbleColor.toLowerCase() === c ? " on" : "") + '" data-bubble-col="' + c + '" style="background:' + c + '" title="' + c + '"></button>'
    ).join("") + '<input type="color" id="tsBubbleColorInp" class="ts-color-inp" value="' + esc(/^#[0-9a-f]{6}$/i.test(bubbleColor) ? bubbleColor : "#283352") + '" title="自定义气泡颜色"></div></div><div class="tsd-color-group" style="margin-top:8px"><div class="tsd-slider-hd"><span>底部输入框底色</span><span class="tsd-mono">' + esc(composerColor || "跟随主题") + '</span></div><div class="ts-surf-row"><button type="button" class="ts-ball def' + (!composerColor ? " on" : "") + '" data-composer-col="" title="恢复主题默认输入框色"></button>' + SURFACE_SWATCHES.map(
      (c) => '<button type="button" class="ts-ball' + (composerColor.toLowerCase() === c ? " on" : "") + '" data-composer-col="' + c + '" style="background:' + c + '" title="' + c + '"></button>'
    ).join("") + '<input type="color" id="tsComposerColorInp" class="ts-color-inp" value="' + esc(/^#[0-9a-f]{6}$/i.test(composerColor) ? composerColor : "#1b2236") + '" title="自定义输入框颜色"></div></div><div class="tsd-slider-block" style="margin-top:8px"><div class="tsd-slider-hd"><span>面板透明度（不透明占比）</span><span class="tsd-mono" id="tsPanelOpVal">' + panelOpPct + '%</span></div><input type="range" id="tsPanelOpRng" min="15" max="98" step="1" value="' + panelOpPct + '"><div class="tsd-slider-hd"><span>面板毛玻璃模糊（0 = 透明玻璃板）</span><span class="tsd-mono" id="tsPanelBlurVal">' + panelBlur + 'px</span></div><input type="range" id="tsPanelBlurRng" min="0" max="24" step="1" value="' + panelBlur + '"></div></section><section class="tsd-sec"><div class="tsd-sec-hd"><span>阅读与排版</span></div><div class="tsd-slider-block"><div class="tsd-slider-hd"><span>正文字号</span><span class="tsd-mono" id="tsBodyFsVal">' + (CFG.fontSize || 15) + 'px</span></div><input type="range" id="tsBodyFsRng" min="13" max="20" step="1" value="' + (CFG.fontSize || 15) + '"><div class="tsd-slider-hd"><span>代码字号</span><span class="tsd-mono" id="tsCodeFsVal">' + (CFG.codeFontSize || 14) + 'px</span></div><input type="range" id="tsCodeFsRng" min="11" max="18" step="1" value="' + (CFG.codeFontSize || 14) + '"><div class="tsd-slider-hd"><span>默认阅读宽度</span><span class="tsd-mono" id="tsReadWVal">' + (CFG.readWidth || 720) + 'px</span></div><input type="range" id="tsReadWRng" min="600" max="960" step="20" value="' + (CFG.readWidth || 720) + '"></div></section>';
    body.querySelectorAll("[data-tmode]").forEach((btn) => {
      btn.onclick = async () => {
        await patchCfg({ themeMode: btn.dataset.tmode });
        renderThemeDrawerBody();
      };
    });
    const daySel = $("tsDaySel"), nightSel = $("tsNightSel");
    if (daySel) daySel.onchange = async () => {
      await patchCfg({ dayTheme: daySel.value });
      renderThemeDrawerBody();
    };
    if (nightSel) nightSel.onchange = async () => {
      await patchCfg({ nightTheme: nightSel.value });
      renderThemeDrawerBody();
    };
    body.querySelectorAll(".ts-card[data-theme-id]").forEach((card) => {
      card.onclick = async () => {
        const id = card.dataset.themeId;
        await patchCfg({ theme: id, activeTheme: id, themeMode: "manual" });
        renderThemeDrawerBody();
      };
    });
    body.querySelectorAll("#tsAccentBalls .ts-ball").forEach((ball) => {
      ball.onclick = async () => {
        const c = ball.dataset.acc || "";
        await patchCfg({ accent: c, accentColor: c });
        renderThemeDrawerBody();
      };
    });
    const hueRng = $("tsHueRng");
    if (hueRng) {
      hueRng.oninput = () => {
        const acc = makeOklchAccentForHue(hueRng.value, isLight);
        CFG.accent = acc;
        CFG.accentColor = acc;
        if ($("tsHueVal")) $("tsHueVal").textContent = hueRng.value + "°";
        applyCfg();
      };
      hueRng.onchange = async () => {
        const acc = makeOklchAccentForHue(hueRng.value, isLight);
        await patchCfg({ accent: acc, accentColor: acc });
        renderThemeDrawerBody();
      };
    }
    const extBtn = $("tsExtractBtn");
    if (extBtn) {
      extBtn.onclick = () => {
        const fi = $("tsMaterialImgInput");
        if (!fi) return;
        fi.value = "";
        fi.onchange = async (e) => {
          const file = e.target.files && e.target.files[0];
          if (!file) return;
          const res = await extractMaterialYouFromFile(file);
          if (!res.ok) {
            toast("取色失败：" + res.error);
            return;
          }
          const nextList = [res.theme, ...Array.isArray(CFG.customThemes) ? CFG.customThemes : []].slice(0, 8);
          const variant = isLight ? "light" : "dark";
          const refId = "custom:" + res.theme.id + ":" + variant;
          await patchCfg({
            customThemes: nextList,
            theme: refId,
            activeTheme: refId,
            themeMode: "manual",
            accent: "",
            accentColor: ""
          });
          toast("已生成「" + res.theme.name + "」暗/浅双色盘（" + res.elapsedMs + "ms）");
          renderThemeDrawerBody();
        };
        fi.click();
      };
    }
    body.querySelectorAll(".ts-ct-apply").forEach((btn) => {
      btn.onclick = async () => {
        const refId = btn.dataset.ct;
        await patchCfg({ theme: refId, activeTheme: refId, themeMode: "manual", accent: "", accentColor: "" });
        renderThemeDrawerBody();
      };
    });
    body.querySelectorAll(".ts-ct-del").forEach((btn) => {
      btn.onclick = async () => {
        const cid = btn.dataset.ctDel;
        const nextList = (Array.isArray(CFG.customThemes) ? CFG.customThemes : []).filter((x) => x && x.id !== cid);
        const patch = { customThemes: nextList };
        if (String(CFG.activeTheme || CFG.theme || "").startsWith("custom:" + cid + ":")) {
          patch.theme = "dark";
          patch.activeTheme = "dark";
        }
        await patchCfg(patch);
        renderThemeDrawerBody();
      };
    });
    if ($("tsAiNameSave")) {
      $("tsAiNameSave").onclick = async () => {
        const nm = ($("tsAiNameInp") && $("tsAiNameInp").value || "").trim() || "Antigravity";
        await patchCfg({ aiName: nm });
        toast("已保存 AI 名称");
        renderThemeDrawerBody();
      };
    }
    if ($("tsAiUpBtn")) {
      $("tsAiUpBtn").onclick = () => {
        const fi = $("tsAiAvatarInput");
        if (!fi) return;
        fi.value = "";
        fi.onchange = async (e) => {
          const file = e.target.files && e.target.files[0];
          if (!file) return;
          try {
            const canonical = await uploadVisualAsset(file, { maxSide: 512, quality: 0.88, force: true, prefix: "ai_avatar" });
            await patchCfg({ aiAvatar: canonical });
            toast("AI 头像已更新");
            renderThemeDrawerBody();
          } catch (err) {
            toast("AI 头像上传失败：" + err.message);
          }
        };
        fi.click();
      };
    }
    if ($("tsAiClrBtn")) {
      $("tsAiClrBtn").onclick = async () => {
        await patchCfg({ aiAvatar: "" });
        toast("已恢复默认 AI 头像");
        renderThemeDrawerBody();
      };
    }
    body.querySelectorAll(".ts-shape-btn").forEach((btn) => {
      btn.onclick = async () => {
        await patchCfg({ aiAvatarShape: btn.dataset.shape });
        renderThemeDrawerBody();
      };
    });
    body.querySelectorAll("[data-think-icon]").forEach((btn) => {
      btn.onclick = async () => {
        const st = normalizeThinkIconStyle(btn.dataset.thinkIcon);
        await patchCfg({ thinkIcon: st });
        renderThemeDrawerBody();
      };
    });
    if ($("tsModelAvBindBtn")) {
      $("tsModelAvBindBtn").onclick = async () => {
        const rawKey = ($("tsModelKeyInp") && $("tsModelKeyInp").value || "").trim();
        const selEl = $("model");
        const key = rawKey || selEl && selEl.value || "";
        if (!key) {
          toast("请先选择模型或填写模型/标签键");
          return;
        }
        const nextPatch = {
          modelAvatars: {
            [key]: { avatar: CFG.aiAvatar || "", name: (CFG.aiName || "Antigravity").trim() }
          }
        };
        await patchCfg(nextPatch);
        toast("已为 " + key + " 绑定当前角色头像");
        renderThemeDrawerBody();
      };
    }
    body.querySelectorAll(".ts-mav-rm").forEach((btn) => {
      btn.onclick = async () => {
        const mk = btn.dataset.mk;
        if (!mk) return;
        await patchCfg({ modelAvatars: { [mk]: null } });
        if (CFG.modelAvatars) delete CFG.modelAvatars[mk];
        renderThemeDrawerBody();
      };
    });
    if ($("tsWpUpBtn")) {
      $("tsWpUpBtn").onclick = () => {
        const fi = $("tsWallpaperInput");
        if (!fi) return;
        fi.value = "";
        fi.onchange = async (e) => {
          const file = e.target.files && e.target.files[0];
          if (!file) return;
          let extracted = null;
          try {
            const mu = await extractMaterialYouFromFile(file, "壁纸取色");
            if (mu.ok) extracted = mu.theme;
          } catch (_) {
          }
          try {
            const canonical = await uploadVisualAsset(file, { preserveAlpha: true, prefix: "wallpaper" });
            const patch = { wallpaper: canonical };
            if (extracted) {
              patch.customThemes = [extracted, ...Array.isArray(CFG.customThemes) ? CFG.customThemes : []].slice(0, 8);
            }
            await patchCfg(patch);
            toast(extracted ? "壁纸已更新，并已离线提取配套色盘" : "壁纸已更新");
            renderThemeDrawerBody();
          } catch (err) {
            toast("壁纸上传失败：" + err.message);
          }
        };
        fi.click();
      };
    }
    if ($("tsWpClrBtn")) {
      $("tsWpClrBtn").onclick = async () => {
        await patchCfg({ wallpaper: "" });
        renderThemeDrawerBody();
      };
    }
    const wpOpRng = $("tsWpOpRng");
    if (wpOpRng) {
      wpOpRng.oninput = () => {
        CFG.wallpaperOpacity = Math.round(Number(wpOpRng.value)) / 100;
        if ($("tsWpOpVal")) $("tsWpOpVal").textContent = wpOpRng.value + "%";
        applyCfg();
      };
      wpOpRng.onchange = () => patchCfg({ wallpaperOpacity: Math.round(Number(wpOpRng.value)) / 100 });
    }
    const wpBlurRng = $("tsWpBlurRng");
    if (wpBlurRng) {
      wpBlurRng.oninput = () => {
        CFG.wallpaperBlur = Number(wpBlurRng.value);
        if ($("tsWpBlurVal")) $("tsWpBlurVal").textContent = wpBlurRng.value + "px";
        applyCfg();
      };
      wpBlurRng.onchange = () => patchCfg({ wallpaperBlur: Number(wpBlurRng.value) });
    }
    const applyBeautifiedMascotBlob = async (pngBlob) => {
      const fileObj = new File([pngBlob], "mascot_beautified.png", { type: "image/png" });
      const canonical = await uploadVisualAsset(fileObj, { preserveAlpha: true, prefix: "mascot" });
      await patchCfg({ mascotImage: canonical, mascotEnabled: true, mascotStyle: "peek" });
      toast("美化桌宠已启用");
      renderThemeDrawerBody();
    };
    if ($("tsMascotUpBtn")) {
      $("tsMascotUpBtn").onclick = () => {
        const fi = $("tsMascotInput");
        if (!fi) return;
        fi.value = "";
        fi.onchange = async (e) => {
          const file = e.target.files && e.target.files[0];
          if (!file) return;
          await openMascotBeautifier(file, applyBeautifiedMascotBlob);
        };
        fi.click();
      };
    }
    if ($("tsMascotEditBtn")) {
      $("tsMascotEditBtn").onclick = async () => {
        const curUrl = resolveAssetUrl(CFG.mascotImage || "");
        if (!curUrl) return;
        await openMascotBeautifier(curUrl, applyBeautifiedMascotBlob);
      };
    }
    if ($("tsMascotResetPosBtn")) {
      $("tsMascotResetPosBtn").onclick = async () => {
        await patchCfg({ mascotOffsetX: 0, mascotOffsetY: 0 });
        toast("桌宠已归位");
        renderThemeDrawerBody();
      };
    }
    if ($("tsMascotTgBtn")) {
      $("tsMascotTgBtn").onclick = async () => {
        await patchCfg({ mascotEnabled: !CFG.mascotEnabled });
        renderThemeDrawerBody();
      };
    }
    if ($("tsMascotClrBtn")) {
      $("tsMascotClrBtn").onclick = async () => {
        await patchCfg({ mascotImage: "", mascotEnabled: false });
        renderThemeDrawerBody();
      };
    }
    body.querySelectorAll("[data-mascot-preset]").forEach((btn) => {
      btn.onclick = async () => {
        const p = btn.dataset.mascotPreset;
        if (!p) return;
        await patchCfg({ mascotImage: p, mascotEnabled: true });
        renderThemeDrawerBody();
      };
    });
    body.querySelectorAll(".ts-mstyle-btn").forEach((btn) => {
      btn.onclick = async () => {
        const st = btn.dataset.mstyle === "badge" ? "badge" : "peek";
        await patchCfg({ mascotStyle: st });
        renderThemeDrawerBody();
      };
    });
    body.querySelectorAll("[data-bubble-col]").forEach((btn) => {
      btn.onclick = async () => {
        await patchCfg({ bubbleColor: btn.dataset.bubbleCol || "" });
        renderThemeDrawerBody();
      };
    });
    const bubColInp = $("tsBubbleColorInp");
    if (bubColInp) {
      bubColInp.oninput = () => {
        CFG.bubbleColor = bubColInp.value;
        applyCfg();
      };
      bubColInp.onchange = async () => {
        await patchCfg({ bubbleColor: bubColInp.value });
        renderThemeDrawerBody();
      };
    }
    body.querySelectorAll("[data-composer-col]").forEach((btn) => {
      btn.onclick = async () => {
        await patchCfg({ composerColor: btn.dataset.composerCol || "" });
        renderThemeDrawerBody();
      };
    });
    const compColInp = $("tsComposerColorInp");
    if (compColInp) {
      compColInp.oninput = () => {
        CFG.composerColor = compColInp.value;
        applyCfg();
      };
      compColInp.onchange = async () => {
        await patchCfg({ composerColor: compColInp.value });
        renderThemeDrawerBody();
      };
    }
    const panelOpRng = $("tsPanelOpRng");
    if (panelOpRng) {
      panelOpRng.oninput = () => {
        CFG.panelOpacity = Math.round(Number(panelOpRng.value)) / 100;
        if ($("tsPanelOpVal")) $("tsPanelOpVal").textContent = panelOpRng.value + "%";
        applyCfg();
      };
      panelOpRng.onchange = () => patchCfg({ panelOpacity: Math.round(Number(panelOpRng.value)) / 100 });
    }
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
    bindSlider("tsAvSizeRng", "tsAvSizeVal", "avatarSize", "px");
    bindSlider("tsMascotSizeRng", "tsMascotSizeVal", "mascotSize", "px");
    bindSlider("tsPanelBlurRng", "tsPanelBlurVal", "panelBlur", "px");
    bindSlider("tsBodyFsRng", "tsBodyFsVal", "fontSize", "px");
    bindSlider("tsCodeFsRng", "tsCodeFsVal", "codeFontSize", "px");
    bindSlider("tsReadWRng", "tsReadWVal", "readWidth", "px");
  }
  function openThemeStudio() {
    const drawer = ensureThemeDrawer();
    renderThemeDrawerBody();
    drawer.classList.add("on");
    const mask2 = $("themeDrawerMask");
    if (mask2) mask2.classList.add("on");
  }
  function closeThemeStudio() {
    const drawer = $("themeDrawer");
    const mask2 = $("themeDrawerMask");
    if (drawer) drawer.classList.remove("on");
    if (mask2) mask2.classList.remove("on");
  }
  function toggleThemeStudio() {
    const drawer = $("themeDrawer");
    if (drawer && drawer.classList.contains("on")) closeThemeStudio();
    else openThemeStudio();
  }
  function initThemeStudio() {
    if (_themeStudioInit) return;
    _themeStudioInit = true;
    hydrateThemeCache();
    initMascotDrag();
    if (typeof window !== "undefined" && window.matchMedia) {
      const mq = window.matchMedia("(prefers-color-scheme: dark)");
      const onSchemeChange = () => {
        if (String(CFG.themeMode || "") === "auto" || CFG.dayNightSync) {
          applyCfg();
        }
      };
      if (typeof mq.addEventListener === "function") mq.addEventListener("change", onSchemeChange);
      else if (typeof mq.addListener === "function") mq.addListener(onSchemeChange);
    }
    document.addEventListener("keydown", (e) => {
      const drawer = $("themeDrawer");
      if (e.key === "Escape" && drawer && drawer.classList.contains("on")) {
        closeThemeStudio();
      }
    });
  }

  // frontend/src/modules/council-room.js
  var _inited = false;
  var _modalOpen = false;
  var _councils = [];
  var _activeId = "";
  var _activeSnap = null;
  var _mode = "view";
  var _layout = "timeline";
  var _filterMember = "";
  var _mentionIds = /* @__PURE__ */ new Set();
  var _sse = null;
  var _pollTimer = null;
  var _rafId = 0;
  var _dirtyCards = /* @__PURE__ */ new Set();
  var PRESET_LIST = [
    { id: "balanced", label: "客观独立" },
    { id: "redblue", label: "红蓝对抗" },
    { id: "arch", label: "架构评审" }
  ];
  function _apiUrl(path) {
    const base = getBasePrefix();
    const tok = getToken();
    const full = base ? base + path : path;
    if (!tok) return full;
    return full + (full.includes("?") ? "&" : "?") + "t=" + encodeURIComponent(tok);
  }
  function _fmtDur(ms) {
    const n = Number(ms || 0);
    if (!n || n < 0) return "";
    if (n < 1e3) return n + "ms";
    return (n / 1e3).toFixed(1) + "s";
  }
  function _renderMarkdownSafe(text) {
    const raw = String(text || "");
    if (!raw) return "";
    if (window.markdownit) {
      try {
        if (!window.__AGY_CR_MD__) {
          window.__AGY_CR_MD__ = window.markdownit({ html: false, linkify: true, breaks: true });
        }
        return window.__AGY_CR_MD__.render(raw);
      } catch (_) {
      }
    }
    return "<p>" + esc(raw).replace(/\n/g, "<br>") + "</p>";
  }
  function _closeSse() {
    if (_sse) {
      try {
        _sse.close();
      } catch (_) {
      }
      _sse = null;
    }
  }
  function updateTopbarBadge() {
    const btn = $("councilTopBtn");
    if (!btn) return;
    const running = _councils.find((c) => c && c.status === "running");
    btn.classList.toggle("is-active", Boolean(running));
    if (running) {
      const rLabel = "R" + (running.currentRound || 1) + " " + (running.doneCount || 0) + "/" + (running.memberCount || 1);
      btn.innerHTML = iconSvg("scale", { size: 14 }) + '<span class="cr-top-dot" aria-hidden="true"></span><span class="cr-top-lbl">' + esc(rLabel) + "</span>";
      btn.title = "多模型议会正在讨论：" + (running.topic || "").slice(0, 60) + "（点击围观实况）";
    } else {
      btn.innerHTML = iconSvg("scale", { size: 15 });
      btn.title = "多模型实时讨论室（议会）";
    }
  }
  async function refreshCouncilList(quiet) {
    try {
      const r = await fetch(_apiUrl("/api/councils?limit=30"), { headers: hdrs() });
      if (!r.ok) return;
      const j = await r.json().catch(() => null);
      if (j && Array.isArray(j.councils)) {
        _councils = j.councils;
        updateTopbarBadge();
        if (_modalOpen) renderSidebarList();
      }
    } catch (_) {
      if (!quiet) toast("获取议会列表失败");
    }
  }
  function schedulePoll() {
    if (_pollTimer) clearTimeout(_pollTimer);
    const hidden = typeof document !== "undefined" && document.hidden;
    const hasRunning = _councils.some((c) => c && c.status === "running");
    const delay = hidden ? 15e3 : hasRunning ? 2600 : 7e3;
    _pollTimer = setTimeout(async () => {
      if (!document.hidden) await refreshCouncilList(true);
      schedulePoll();
    }, delay);
  }
  function ensureModal() {
    let mask2 = $("councilModalMask");
    if (!mask2) {
      mask2 = document.createElement("div");
      mask2.id = "councilModalMask";
      mask2.onclick = () => closeCouncilRoom();
      document.body.appendChild(mask2);
    }
    let modal = $("councilModal");
    if (!modal) {
      modal = document.createElement("section");
      modal.id = "councilModal";
      modal.setAttribute("role", "dialog");
      modal.setAttribute("aria-modal", "true");
      modal.setAttribute("aria-label", "多模型实时讨论室");
      modal.innerHTML = '<div class="cr-hd"><div class="cr-hd-l">' + iconSvg("scale", { size: 17 }) + '<span class="cr-title">多模型实时讨论室</span><span class="cr-meta-pill" id="crTotalTokens" style="display:none"></span></div><div class="cr-hd-r"><button type="button" class="btn ghost sm" id="crNewBtn" style="width:auto">' + iconSvg("plus", { size: 13 }) + '<span>新建讨论</span></button><button type="button" class="btn ghost sm" id="crLayoutBtn" style="width:auto" title="切换群聊时间轴 / 多栏并排对比">并排对比</button><button type="button" class="btn ghost sm" id="crStopBtn" style="width:auto;display:none;color:var(--err);border-color:var(--err)">停止</button><button type="button" class="iconbtn" id="crCloseBtn" aria-label="关闭讨论室">' + iconSvg("x", { size: 16 }) + '</button></div></div><div class="cr-body"><aside class="cr-side" id="crSideList"></aside><main class="cr-main" id="crMain"></main></div>';
      document.body.appendChild(modal);
      $("crCloseBtn").onclick = () => closeCouncilRoom();
      $("crNewBtn").onclick = () => {
        _closeSse();
        _mode = "new";
        renderMainPanel();
        renderSidebarList();
      };
      $("crLayoutBtn").onclick = () => {
        _layout = _layout === "timeline" ? "columns" : "timeline";
        $("crLayoutBtn").textContent = _layout === "timeline" ? "并排对比" : "时间轴";
        const arena = $("crArena");
        if (arena) arena.dataset.layout = _layout;
      };
      $("crStopBtn").onclick = async () => {
        if (!_activeId) return;
        try {
          await fetch(_apiUrl("/api/councils/stop"), {
            method: "POST",
            headers: hdrs(),
            body: JSON.stringify({ councilId: _activeId })
          });
          toast("已发送停止信号");
        } catch (_) {
        }
      };
    }
    return modal;
  }
  async function openCouncilRoom(councilId) {
    const modal = ensureModal();
    _modalOpen = true;
    modal.classList.add("on");
    const mask2 = $("councilModalMask");
    if (mask2) mask2.classList.add("on");
    await refreshCouncilList(true);
    if (councilId) {
      await selectCouncil(councilId);
    } else if (_activeId && _councils.some((c) => c.councilId === _activeId)) {
      await selectCouncil(_activeId);
    } else if (_councils.length > 0) {
      const preferred = _councils.find((c) => c.status === "running") || _councils[0];
      await selectCouncil(preferred.councilId);
    } else {
      _mode = "new";
      renderSidebarList();
      renderMainPanel();
    }
  }
  function closeCouncilRoom() {
    _modalOpen = false;
    _closeSse();
    const modal = $("councilModal");
    const mask2 = $("councilModalMask");
    if (modal) modal.classList.remove("on");
    if (mask2) mask2.classList.remove("on");
  }
  function renderSidebarList() {
    const side2 = $("crSideList");
    if (!side2) return;
    if (!_councils.length) {
      side2.innerHTML = '<div class="cr-side-empty">暂无历史讨论<br>点击上方「新建讨论」一键开会</div>';
      return;
    }
    side2.innerHTML = _councils.map((c) => {
      const isSel = _mode === "view" && c.councilId === _activeId;
      const isRun = c.status === "running";
      const sub = isRun ? "讨论中 · R" + (c.currentRound || 1) + " (" + (c.doneCount || 0) + "/" + (c.memberCount || 1) + ")" : (c.members ? c.members.length : c.memberCount || 0) + " 模型 · " + (c.status === "done" ? "已完成" : c.status === "stopped" ? "已停止" : "已结束");
      return '<button type="button" class="cr-side-item' + (isSel ? " on" : "") + (isRun ? " running" : "") + '" data-cid="' + esc(c.councilId) + '"><div class="cr-side-t">' + (isRun ? '<span class="cr-dot-live"></span>' : "") + "<span>" + esc((c.topic || "未命名议题").slice(0, 48)) + '</span></div><div class="cr-side-s">' + esc(sub) + (c.totalTokens ? " · " + fmtCompactN(c.totalTokens) + " tok" : "") + "</div></button>";
    }).join("");
    side2.querySelectorAll(".cr-side-item").forEach((btn) => {
      btn.onclick = () => selectCouncil(btn.dataset.cid);
    });
  }
  function collectRelayModelOptions() {
    const out = [];
    for (const p of RELAY.list || []) {
      if (!p || !p.id) continue;
      for (const m of p.models || []) {
        const mm = p.modelMeta && p.modelMeta[m] || {};
        out.push({
          provider: p.id,
          providerName: p.displayName || p.name || p.id,
          model: m,
          label: mm.name || m,
          unavailable: Boolean(p.health && p.health.state === "unavailable")
        });
      }
    }
    return out;
  }
  function renderNewCouncilForm(main) {
    const models = collectRelayModelOptions();
    const preselected = /* @__PURE__ */ new Set();
    const seenProv = /* @__PURE__ */ new Set();
    for (const item of models) {
      if (item.unavailable) continue;
      const key = item.provider + "::" + item.model;
      if (!seenProv.has(item.provider) && preselected.size < 3) {
        preselected.add(key);
        seenProv.add(item.provider);
      }
    }
    for (const item of models) {
      if (preselected.size >= 3) break;
      if (item.unavailable) continue;
      preselected.add(item.provider + "::" + item.model);
    }
    $("crStopBtn").style.display = "none";
    $("crTotalTokens").style.display = "none";
    main.innerHTML = '<div class="cr-new-wrap"><div class="cr-sec-title">发起多模型实时讨论（最多选 5 个模型）</div><textarea id="crTopicInp" class="cr-topic-inp" rows="4" placeholder="输入你想让多家模型一起讨论、辩论或评审的问题…"></textarea><div class="cr-opt-row"><div class="cr-opt-grp"><span class="cr-opt-lbl">讨论轮次</span><div class="cr-pills" id="crRoundsPills"><button type="button" class="cr-pill" data-rounds="1">1 轮独立初见</button><button type="button" class="cr-pill on" data-rounds="2">2 轮匿名交叉评审</button></div></div><div class="cr-opt-grp"><span class="cr-opt-lbl">角色分工</span><div class="cr-pills" id="crPresetPills">' + PRESET_LIST.map(
      (pr, idx) => '<button type="button" class="cr-pill' + (idx === 0 ? " on" : "") + '" data-preset="' + pr.id + '">' + esc(pr.label) + "</button>"
    ).join("") + '</div></div></div><label class="cr-chk-line"><input type="checkbox" id="crSynChk" checked><span>讨论结束后自动由主席模型汇总「共识 / 分歧 / 最终拍板」</span></label><div class="cr-sec-title" style="margin-top:8px">选择参会模型（已配置中转站）</div>' + (models.length ? '<div class="cr-model-grid" id="crModelGrid">' + models.map((item) => {
      const key = item.provider + "::" + item.model;
      const on = preselected.has(key);
      return '<label class="cr-mchip' + (on ? " on" : "") + (item.unavailable ? " warn" : "") + '"><input type="checkbox" value="' + esc(key) + '"' + (on ? " checked" : "") + '><span class="cr-mchip-prov">' + esc(item.providerName) + '</span><span class="cr-mchip-nm">' + esc(item.label) + "</span></label>";
    }).join("") + "</div>" : '<div class="cr-side-empty">尚未配置中转站模型，请先在左侧「中转站网关」添加模型。</div>') + '<div class="cr-new-foot"><button type="button" class="btn primary" id="crStartBtn" style="width:auto;padding:0 20px">' + iconSvg("scale", { size: 14 }) + "<span>开始实时讨论</span></button></div></div>";
    let selRounds = 2;
    let selPreset = "balanced";
    main.querySelectorAll("#crRoundsPills .cr-pill").forEach((b) => {
      b.onclick = () => {
        selRounds = Number(b.dataset.rounds) || 2;
        main.querySelectorAll("#crRoundsPills .cr-pill").forEach((x) => x.classList.toggle("on", x === b));
      };
    });
    main.querySelectorAll("#crPresetPills .cr-pill").forEach((b) => {
      b.onclick = () => {
        selPreset = b.dataset.preset || "balanced";
        main.querySelectorAll("#crPresetPills .cr-pill").forEach((x) => x.classList.toggle("on", x === b));
      };
    });
    main.querySelectorAll("#crModelGrid .cr-mchip input").forEach((chk) => {
      chk.onchange = () => {
        const checked = main.querySelectorAll("#crModelGrid input:checked");
        if (checked.length > 5) {
          chk.checked = false;
          toast("单场最多选择 5 个模型");
          return;
        }
        chk.closest(".cr-mchip").classList.toggle("on", chk.checked);
      };
    });
    const startBtn = $("crStartBtn");
    if (startBtn) {
      startBtn.onclick = async () => {
        const topic = ($("crTopicInp") && $("crTopicInp").value || "").trim();
        if (!topic) {
          toast("请先输入讨论议题");
          return;
        }
        const targets = Array.from(main.querySelectorAll("#crModelGrid input:checked")).map((el) => {
          const idx = el.value.indexOf("::");
          return { provider: el.value.slice(0, idx), model: el.value.slice(idx + 2) };
        });
        if (!targets.length) {
          toast("请至少勾选 1 个参会模型");
          return;
        }
        startBtn.disabled = true;
        try {
          const r = await fetch(_apiUrl("/api/councils/start"), {
            method: "POST",
            headers: hdrs(),
            body: JSON.stringify({
              topic,
              targets,
              rounds: selRounds,
              preset: selPreset,
              sessionId: store.session || "",
              synthesize: Boolean($("crSynChk") && $("crSynChk").checked)
            })
          });
          const j = await r.json().catch(() => ({}));
          if (!r.ok || !j.ok) {
            toast("发起失败：" + (j.error || "HTTP " + r.status));
            startBtn.disabled = false;
            return;
          }
          await refreshCouncilList(true);
          await selectCouncil(j.councilId);
        } catch (e) {
          toast("发起失败：" + e.message);
          startBtn.disabled = false;
        }
      };
    }
  }
  async function selectCouncil(councilId) {
    if (!councilId) return;
    _closeSse();
    _activeId = councilId;
    _mode = "view";
    _filterMember = "";
    _mentionIds.clear();
    try {
      const r = await fetch(_apiUrl("/api/councils/snapshot?id=" + encodeURIComponent(councilId)), { headers: hdrs() });
      const j = await r.json().catch(() => null);
      if (!r.ok || !j || !j.council) {
        toast("加载议会记录失败");
        return;
      }
      _activeSnap = j.council;
    } catch (e) {
      toast("加载议会记录失败：" + e.message);
      return;
    }
    renderSidebarList();
    renderMainPanel();
    if (_activeSnap.status === "running") {
      connectCouncilStream(_activeId, _activeSnap.lastSeq || 0);
    }
  }
  function connectCouncilStream(councilId, sinceSeq) {
    _closeSse();
    const url = _apiUrl("/api/councils/stream?id=" + encodeURIComponent(councilId) + "&since=" + encodeURIComponent(String(sinceSeq || 0)));
    const es = new EventSource(url);
    _sse = es;
    es.onmessage = (ev) => {
      if (!ev.data) return;
      let obj = null;
      try {
        obj = JSON.parse(ev.data);
      } catch (_) {
        return;
      }
      if (!obj || typeof obj !== "object") return;
      applyLiveEvent(obj);
    };
    es.onerror = () => {
      if (_activeSnap && _activeSnap.status !== "running") {
        _closeSse();
      }
    };
  }
  function _ensureRoundInSnap(rnum, meta) {
    if (!_activeSnap) return null;
    let r = (_activeSnap.rounds || []).find((x) => x.round === rnum);
    if (!r) {
      r = {
        round: rnum,
        kind: meta && meta.kind || "independent",
        label: meta && meta.label || "第 " + rnum + " 轮",
        prompt: meta && meta.prompt || "",
        members: {}
      };
      _activeSnap.rounds.push(r);
      _activeSnap.rounds.sort((a, b) => a.round - b.round);
      ensureRoundDom(r);
    }
    return r;
  }
  function _ensureMemberInRound(r, mid) {
    const k = String(mid);
    if (!r.members[k]) {
      r.members[k] = { memberId: k, status: "pending", text: "", think: "", durationMs: 0, usage: {}, tokens: 0, error: "" };
    }
    return r.members[k];
  }
  function applyLiveEvent(ev) {
    if (!_activeSnap) return;
    const seq = Number(ev.seq || 0);
    if (seq <= (_activeSnap.lastSeq || 0)) return;
    _activeSnap.lastSeq = seq;
    const et = ev.type;
    if (et === "ROUND_STARTED") {
      const r = _ensureRoundInSnap(Number(ev.round || 1), ev);
      if (r) {
        r.kind = ev.kind || r.kind;
        r.label = ev.label || r.label;
        if (ev.prompt) r.prompt = ev.prompt;
      }
      _activeSnap.currentRound = Math.max(_activeSnap.currentRound || 0, Number(ev.round || 1));
      _activeSnap.status = "running";
      updateHeaderChrome();
      return;
    }
    if (et === "MEMBER_STATUS") {
      const r = _ensureRoundInSnap(Number(ev.round || 1));
      const m = _ensureMemberInRound(r, ev.memberId);
      if (ev.status) m.status = ev.status;
      if (ev.error) m.error = ev.error;
      scheduleCardFlush(r.round, m.memberId);
      updateSeatBarStatus();
      return;
    }
    if (et === "TEXT_DELTA") {
      const r = _ensureRoundInSnap(Number(ev.round || 1));
      const m = _ensureMemberInRound(r, ev.memberId);
      if (m.status === "pending" || m.status === "thinking") m.status = "streaming";
      const delta = String(ev.delta || "");
      if (ev.kind === "think") m.think = (m.think || "") + delta;
      else m.text = (m.text || "") + delta;
      scheduleCardFlush(r.round, m.memberId);
      return;
    }
    if (et === "MEMBER_DONE") {
      const r = _ensureRoundInSnap(Number(ev.round || 1));
      const m = _ensureMemberInRound(r, ev.memberId);
      m.status = ev.ok === false ? "error" : "done";
      if (ev.text) m.text = String(ev.text);
      if (ev.think) m.think = String(ev.think);
      if (ev.error) m.error = String(ev.error);
      m.durationMs = Number(ev.durationMs || m.durationMs || 0);
      m.usage = ev.usage || {};
      const toks = Number(m.usage.total_tokens || (m.usage.prompt_tokens || m.usage.input_tokens || 0) + (m.usage.completion_tokens || m.usage.output_tokens || 0) || 0);
      if (toks > (m.tokens || 0)) {
        _activeSnap.totalTokens = (_activeSnap.totalTokens || 0) + (toks - (m.tokens || 0));
        m.tokens = toks;
      }
      scheduleCardFlush(r.round, m.memberId);
      updateSeatBarStatus();
      updateHeaderChrome();
      return;
    }
    if (et === "USER_INTERJECTION") {
      const item = {
        seq,
        text: String(ev.text || ""),
        targetIds: Array.isArray(ev.targetIds) ? ev.targetIds : [],
        mode: String(ev.mode || "queue")
      };
      if (!Array.isArray(_activeSnap.interjections)) _activeSnap.interjections = [];
      _activeSnap.interjections.push(item);
      appendInterjectionDom(item);
      return;
    }
    if (et === "COUNCIL_DONE") {
      _activeSnap.status = ev.status || "done";
      if (ev.totalTokens) _activeSnap.totalTokens = Math.max(_activeSnap.totalTokens || 0, Number(ev.totalTokens));
      _closeSse();
      updateHeaderChrome();
      updateSeatBarStatus();
      refreshCouncilList(true);
    }
  }
  function scheduleCardFlush(roundNum, memberId) {
    _dirtyCards.add(roundNum + ":" + memberId);
    if (_rafId) return;
    _rafId = requestAnimationFrame(() => {
      _rafId = 0;
      const arena = $("crArena");
      const wasNearBottom = arena ? arena.scrollHeight - arena.scrollTop - arena.clientHeight < 56 : false;
      const keys = Array.from(_dirtyCards);
      _dirtyCards.clear();
      for (const key of keys) {
        const [rStr, mid] = key.split(":");
        const rNum = Number(rStr);
        const rObj = (_activeSnap && _activeSnap.rounds || []).find((x) => x.round === rNum);
        if (!rObj || !rObj.members[mid]) continue;
        updateSingleCardDom(rObj, rObj.members[mid]);
      }
      if (arena && wasNearBottom) {
        arena.scrollTop = arena.scrollHeight;
      }
    });
  }
  function updateHeaderChrome() {
    if (!_activeSnap) return;
    const isRun = _activeSnap.status === "running";
    if ($("crStopBtn")) $("crStopBtn").style.display = isRun ? "inline-flex" : "none";
    const tokEl = $("crTotalTokens");
    if (tokEl) {
      if (_activeSnap.totalTokens > 0) {
        tokEl.style.display = "inline-flex";
        tokEl.textContent = fmtCompactN(_activeSnap.totalTokens) + " tokens";
      } else {
        tokEl.style.display = "none";
      }
    }
    const fuBtn = $("crFollowupSend");
    if (fuBtn) {
      fuBtn.disabled = false;
      fuBtn.textContent = isRun ? "📌 排入插话" : "追问下一轮";
      fuBtn.title = isRun ? "平滑排入插话：不打断当前发言，本轮结束后自动注入下一轮" : "基于前序讨论开启新一轮追问";
    }
    const intBtn = $("crInterruptSend");
    if (intBtn) {
      intBtn.style.display = isRun ? "inline-flex" : "none";
    }
    const fuInp = $("crFuInp");
    if (fuInp) {
      fuInp.placeholder = isRun ? "随时插话：默认平滑排入下一轮，或点「打断转向」立即重开…" : "在讨论室里插话追问，开启下一轮讨论…";
    }
  }
  function _memberMeta(mid) {
    const list = _activeSnap && _activeSnap.members || [];
    return list.find((x) => x.id === mid) || { id: mid, label: mid, role: "" };
  }
  function updateSeatBarStatus() {
    const bar = $("crSeatBar");
    if (!bar || !_activeSnap) return;
    const latestR = (_activeSnap.rounds || [])[_activeSnap.rounds.length - 1];
    bar.querySelectorAll(".cr-seat").forEach((el) => {
      const mid = el.dataset.mid;
      const st = latestR && latestR.members && latestR.members[mid] ? latestR.members[mid].status : "idle";
      el.dataset.status = st;
      const stSpan = el.querySelector(".cr-seat-st");
      if (stSpan) {
        stSpan.textContent = st === "thinking" ? "思考中" : st === "streaming" ? "发言中" : st === "done" ? "完成" : st === "error" ? "出错" : "待命";
      }
    });
  }
  function appendInterjectionDom(item) {
    const arena = $("crArena");
    if (!arena || !item || !item.text) return;
    if (item.seq && arena.querySelector('.cr-interject[data-seq="' + item.seq + '"]')) return;
    const wasNearBottom = arena.scrollHeight - arena.scrollTop - arena.clientHeight < 56;
    const div = document.createElement("div");
    div.className = "cr-interject" + (item.mode === "interrupt" ? " is-interrupt" : "");
    if (item.seq) div.dataset.seq = String(item.seq);
    const tag = item.mode === "interrupt" ? "⚡ 打断转向" : "📌 已排入下轮插话";
    const mentions = (item.targetIds || []).map((id) => "@" + (_memberMeta(id).label || id)).join(" ");
    div.innerHTML = '<div class="cr-ij-hd"><span>' + tag + (mentions ? " · " + esc(mentions) : "") + '</span></div><div class="cr-ij-txt">' + esc(item.text) + "</div>";
    arena.appendChild(div);
    if (wasNearBottom) arena.scrollTop = arena.scrollHeight;
  }
  function ensureRoundDom(rObj) {
    const arena = $("crArena");
    if (!arena) return null;
    let sec = arena.querySelector('.cr-round[data-round="' + rObj.round + '"]');
    if (!sec) {
      sec = document.createElement("div");
      sec.className = "cr-round kind-" + (rObj.kind || "independent");
      sec.dataset.round = String(rObj.round);
      sec.innerHTML = '<div class="cr-round-hd"><span class="cr-round-lbl">' + esc(rObj.label || "第 " + rObj.round + " 轮") + "</span>" + (rObj.kind === "followup" && rObj.prompt ? '<span class="cr-round-q">追问：' + esc(rObj.prompt.slice(0, 80)) + "</span>" : "") + '</div><div class="cr-round-cards"></div>';
      arena.appendChild(sec);
    }
    return sec;
  }
  function updateSingleCardDom(rObj, mState) {
    const sec = ensureRoundDom(rObj);
    if (!sec) return;
    const wrap = sec.querySelector(".cr-round-cards");
    const key = rObj.round + ":" + mState.memberId;
    let card = wrap.querySelector('.cr-card[data-rcard="' + key + '"]');
    const meta = _memberMeta(mState.memberId);
    if (!card) {
      card = document.createElement("article");
      card.className = "cr-card";
      card.dataset.rcard = key;
      card.dataset.mid = mState.memberId;
      card.innerHTML = '<div class="cr-card-hd"><div class="cr-card-id"><span class="cr-card-nm">' + esc(meta.label || mState.memberId) + "</span>" + (meta.role ? '<span class="cr-card-role">' + esc(meta.role) + "</span>" : "") + '</div><div class="cr-card-meta"></div></div><details class="cr-card-think" style="display:none"><summary>思考过程</summary><div class="cr-think-body"></div></details><div class="cr-card-body"></div>';
      wrap.appendChild(card);
    }
    if (_filterMember && _filterMember !== mState.memberId) {
      card.style.display = "none";
    } else {
      card.style.display = "";
    }
    card.dataset.status = mState.status || "pending";
    const metaEl = card.querySelector(".cr-card-meta");
    const stTxt = mState.status === "thinking" ? "思考中…" : mState.status === "streaming" ? "发言中…" : mState.status === "error" ? "失败" : "完成";
    const parts = ['<span class="cr-st-tag st-' + esc(mState.status || "pending") + '">' + stTxt + "</span>"];
    if (mState.durationMs) parts.push('<span class="cr-mono">' + _fmtDur(mState.durationMs) + "</span>");
    if (mState.tokens) parts.push('<span class="cr-mono">' + fmtCompactN(mState.tokens) + " tok</span>");
    metaEl.innerHTML = parts.join("");
    const thWrap = card.querySelector(".cr-card-think");
    if (mState.think) {
      thWrap.style.display = "";
      thWrap.querySelector(".cr-think-body").textContent = mState.think;
    }
    const bodyEl = card.querySelector(".cr-card-body");
    if (mState.status === "error" && !mState.text) {
      bodyEl.innerHTML = '<div class="cr-err">' + esc(mState.error || "调用失败") + "</div>";
    } else if (mState.status === "streaming") {
      bodyEl.textContent = mState.text || "";
    } else if (mState.text) {
      bodyEl.innerHTML = _renderMarkdownSafe(mState.text);
    } else if (mState.status === "thinking") {
      bodyEl.innerHTML = '<div class="cr-placeholder">正在独立思考…</div>';
    }
  }
  function renderMainPanel() {
    const main = $("crMain");
    if (!main) return;
    if (_mode === "new" || !_activeSnap) {
      renderNewCouncilForm(main);
      return;
    }
    const snap = _activeSnap;
    const members = snap.members || [];
    main.innerHTML = '<div class="cr-topic-bar"><div class="cr-topic-txt">' + esc(snap.topic || "多模型议会") + '</div><div class="cr-seat-bar" id="crSeatBar">' + members.map(
      (m) => '<button type="button" class="cr-seat' + (_filterMember === m.id ? " on" : "") + '" data-mid="' + esc(m.id) + '" title="点击仅看此模型发言"><span class="cr-seat-dot"></span><span class="cr-seat-nm">' + esc(m.label || m.model) + '</span><span class="cr-seat-st">待命</span></button>'
    ).join("") + '</div></div><div class="cr-arena" id="crArena" data-layout="' + _layout + '"></div><div class="cr-followup"><div class="cr-fu-mentions" id="crFuMentions"><span class="cr-fu-lbl">追问对象：</span><button type="button" class="cr-mtag on" data-mid="">@全部</button>' + members.map(
      (m) => '<button type="button" class="cr-mtag" data-mid="' + esc(m.id) + '">@' + esc(m.label || m.id) + "</button>"
    ).join("") + '<span style="flex:1"></span><button type="button" class="btn ghost sm" id="crQuoteBackBtn" style="width:auto">引用结论回主对话</button></div><div class="cr-fu-row"><input type="text" id="crFuInp" class="cr-fu-inp" placeholder="随时插话：发言中可平滑排入下一轮，结束后可直接追问…"><button type="button" class="btn primary sm" id="crFollowupSend" style="width:auto;padding:0 14px">追问下一轮</button><button type="button" class="btn ghost sm" id="crInterruptSend" style="width:auto;padding:0 11px;display:none;color:var(--warn);border-color:var(--warn)" title="立即停止当前发言，按你的插话直接重开下一轮">⚡ 打断转向</button></div></div>';
    for (const rObj of snap.rounds || []) {
      ensureRoundDom(rObj);
      for (const mState of Object.values(rObj.members || {})) {
        updateSingleCardDom(rObj, mState);
      }
    }
    for (const ij of snap.interjections || []) {
      appendInterjectionDom(ij);
    }
    updateSeatBarStatus();
    updateHeaderChrome();
    main.querySelectorAll("#crSeatBar .cr-seat").forEach((btn) => {
      btn.onclick = () => {
        const mid = btn.dataset.mid;
        _filterMember = _filterMember === mid ? "" : mid;
        main.querySelectorAll("#crSeatBar .cr-seat").forEach((x) => x.classList.toggle("on", x.dataset.mid === _filterMember));
        main.querySelectorAll(".cr-card").forEach((card) => {
          card.style.display = !_filterMember || card.dataset.mid === _filterMember ? "" : "none";
        });
      };
    });
    main.querySelectorAll("#crFuMentions .cr-mtag").forEach((btn) => {
      btn.onclick = () => {
        const mid = btn.dataset.mid || "";
        if (!mid) {
          _mentionIds.clear();
        } else if (_mentionIds.has(mid)) {
          _mentionIds.delete(mid);
        } else {
          _mentionIds.add(mid);
        }
        main.querySelectorAll("#crFuMentions .cr-mtag").forEach((x) => {
          const xm = x.dataset.mid || "";
          x.classList.toggle("on", xm ? _mentionIds.has(xm) : _mentionIds.size === 0);
        });
      };
    });
    const doInterject = async (mode) => {
      const val = ($("crFuInp") && $("crFuInp").value || "").trim();
      if (!val || !_activeId) return;
      const isRun = _activeSnap && _activeSnap.status === "running";
      const sendBtn2 = $("crFollowupSend");
      const intBtn = $("crInterruptSend");
      if (sendBtn2) sendBtn2.disabled = true;
      if (intBtn) intBtn.disabled = true;
      try {
        const endpoint = isRun ? "/api/councils/interject" : "/api/councils/followup";
        const payload = isRun ? { councilId: _activeId, text: val, targetIds: Array.from(_mentionIds), mode: mode || "queue" } : { councilId: _activeId, prompt: val, targetIds: Array.from(_mentionIds) };
        const r = await fetch(_apiUrl(endpoint), {
          method: "POST",
          headers: hdrs(),
          body: JSON.stringify(payload)
        });
        const j = await r.json().catch(() => ({}));
        if (!r.ok || !j.ok) {
          toast("发送失败：" + (j.error || "HTTP " + r.status));
          return;
        }
        if ($("crFuInp")) $("crFuInp").value = "";
        if (isRun) {
          toast(mode === "interrupt" ? "已打断当前发言，正在按你的插话重开下一轮" : "插话已排入，将在下一轮自动融入");
        } else {
          _activeSnap.status = "running";
        }
        updateHeaderChrome();
        if (!_sse) connectCouncilStream(_activeId, _activeSnap.lastSeq || 0);
      } catch (e) {
        toast("发送失败：" + e.message);
      } finally {
        if (sendBtn2) sendBtn2.disabled = false;
        if (intBtn) intBtn.disabled = false;
      }
    };
    if ($("crFollowupSend")) $("crFollowupSend").onclick = () => doInterject("queue");
    if ($("crInterruptSend")) $("crInterruptSend").onclick = () => doInterject("interrupt");
    if ($("crFuInp")) {
      $("crFuInp").onkeydown = (e) => {
        if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          doInterject("queue");
        }
      };
    }
    if ($("crQuoteBackBtn")) {
      $("crQuoteBackBtn").onclick = () => {
        if (!_activeSnap || !inp) return;
        const rounds = _activeSnap.rounds || [];
        const syn = [...rounds].reverse().find((r) => r.kind === "synthesis") || rounds[rounds.length - 1];
        if (!syn) {
          toast("暂无可引用的结论");
          return;
        }
        const chunks = Object.values(syn.members || {}).filter((m) => m.text).map((m) => "【" + (_memberMeta(m.memberId).label || m.memberId) + "】\n" + m.text.slice(0, 2e3));
        if (!chunks.length) {
          toast("暂无可引用的结论");
          return;
        }
        const note = "【多模型议会纪要 · " + (_activeSnap.topic || "").slice(0, 60) + "】\n" + chunks.join("\n\n");
        inp.value = (inp.value ? inp.value + "\n\n" : "") + note;
        autoGrow();
        saveDraft(inp.value);
        closeCouncilRoom();
        toast("已引用讨论结论到主输入框");
      };
    }
  }
  function initCouncilRoom() {
    if (_inited) return;
    _inited = true;
    const btn = $("councilTopBtn");
    if (btn) {
      btn.innerHTML = iconSvg("scale", { size: 15 });
      btn.onclick = () => openCouncilRoom();
    }
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && _modalOpen) closeCouncilRoom();
    });
    refreshCouncilList(true).finally(() => schedulePoll());
  }

  // frontend/src/modules/providers-modal.js
  var _vfPollTimer = null;
  var _vfActiveRunId = "";
  function _vfPopulateModels() {
    const dst = $("vfModelSel");
    if (!dst) return;
    const prev = dst.value;
    dst.innerHTML = "";
    [...sel.options].forEach((o) => {
      if (o.disabled || !o.value) return;
      const opt = document.createElement("option");
      opt.value = o.value;
      opt.textContent = o.textContent;
      dst.appendChild(opt);
    });
    if (!dst.options.length) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "当前官方槽位默认模型";
      dst.appendChild(opt);
    }
    if (sel.value && [...dst.options].some((x) => x.value === sel.value)) {
      dst.value = sel.value;
    } else if (prev && [...dst.options].some((x) => x.value === prev)) {
      dst.value = prev;
    }
    _vfSyncSlotVis();
  }
  function _vfSyncSlotVis() {
    const mv = $("vfModelSel") && $("vfModelSel").value || "";
    const isRelay = mv.startsWith("relay:");
    if ($("vfSlotWrap")) $("vfSlotWrap").style.display = isRelay ? "none" : "";
    if ($("vfMetaHint")) {
      $("vfMetaHint").textContent = isRelay ? "中转站模式：后端直连上游采样并本地评分，API 密钥不离开服务器。" : "官方模式：不传 --agent（1x 原价），严格按槽位国家硬锁代理，空目录纯文本不触发风控。";
    }
  }
  function _vfRenderRun(run) {
    const box = $("vfResultBox");
    if (!box || !run) return;
    const st = run.status || "running";
    const an = run.analysis;
    const vd = run.verdict || {};
    let html = '<div class="vf-card">';
    html += '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">';
    html += '<div style="font-size:12.5px;color:var(--dim)">目标：<b style="color:var(--txt)">' + esc(run.targetLabel || run.requestedModel) + "</b>" + (run.slotLabel ? ' <span style="color:var(--dim2)">(' + esc(run.slotLabel) + ")</span>" : "") + "</div>";
    if (st === "running") {
      html += '<span class="vf-badge info">⏳ 第 ' + (run.currentRound || 1) + "/" + (run.rounds || 1) + " 轮采样中…</span>";
    } else if (st === "error") {
      html += '<span class="vf-badge mismatch">✕ 检测失败</span>';
    } else if (vd.label) {
      html += '<span class="vf-badge ' + esc(vd.status || "info") + '">' + esc(vd.label) + "</span>";
    }
    html += "</div>";
    if (run.error && st === "error") {
      html += '<div style="color:var(--err);font-size:12.5px;line-height:1.5">' + esc(run.error) + "</div>";
    }
    const smps = run.samples || [];
    if (smps.length) {
      html += '<div class="vf-samples">';
      smps.forEach((s, idx) => {
        const ok = s.state === "complete" || s.state === "truncated";
        const err = s.state === "failed";
        const cls = ok ? "ok" : err ? "err" : "";
        const ic = ok ? "✓" : err ? "✕" : "⏳";
        const sub = ok ? (s.count || 0) + "/" + (s.expectedCount || 300) + " 数字 · " + (s.elapsedSec || 0) + "s" : err ? s.error || "失败" : "采样中 " + (s.count ? s.count + " 数字" : "…");
        html += '<div class="vf-smp ' + cls + '"><div style="font-weight:600;color:var(--txt)">' + ic + " 样本 " + (s.index || idx + 1) + '</div><div style="color:var(--dim2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="' + esc(sub) + '">' + esc(sub) + "</div>" + (s.responseModel ? '<div style="font-size:10.5px;color:var(--acc)">返回: ' + esc(s.responseModel) + "</div>" : "") + "</div>";
      });
      html += "</div>";
    }
    if (an && (an.results || []).length) {
      const topProb = typeof an.probability === "number" ? (an.probability * 100).toFixed(1) + "%" : "N/A";
      html += '<div class="vf-hero"><div><div style="font-size:11px;color:var(--dim2)">最匹配模型指纹（库内相对概率）</div><div class="vf-model">' + esc(an.predictionName || an.prediction || "未知") + (an.family ? ' <span style="font-size:12px;font-weight:500;color:var(--dim2)">· ' + esc(an.family) + "</span>" : "") + "</div>" + (vd.detail ? '<div style="font-size:11.5px;color:var(--dim);margin-top:3px">' + esc(vd.detail) + "</div>" : "") + '</div><div class="vf-prob">' + topProb + "</div></div>";
      html += '<div class="vf-bars">';
      (an.results || []).slice(0, 6).forEach((r, i) => {
        const pct = typeof r.probability === "number" ? Math.max(0, Math.min(100, r.probability * 100)) : 0;
        const pTxt = typeof r.probability === "number" ? pct.toFixed(1) + "%" : "N/A";
        html += '<div class="vf-row"><div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:' + (i === 0 ? "700" : "500") + '" title="' + esc(r.model) + '">' + (i + 1) + ". " + esc(r.model) + '</div><div class="vf-track"><div class="vf-fill' + (i === 0 ? " top" : "") + '" style="width:' + pct.toFixed(1) + '%"></div></div><div style="text-align:right;font-variant-numeric:tabular-nums;color:' + (i === 0 ? "var(--txt)" : "var(--dim)") + '">' + pTxt + "</div></div>";
      });
      html += "</div>";
      html += '<div style="font-size:11px;color:var(--dim2);line-height:1.45">说明：置信度为 lmfpd 参考库内封闭集合的相对概率，同家族相邻模型（如 4-neon 与 4-hydrogen）建议开 2 轮交叉对比。</div>';
    }
    html += "</div>";
    box.innerHTML = html;
  }
  function _vfRenderHistory(hist) {
    const wrap = $("vfHistWrap"), list = $("vfHistList");
    if (!wrap || !list) return;
    if (!hist || !hist.length) {
      wrap.style.display = "none";
      return;
    }
    wrap.style.display = "flex";
    list.innerHTML = "";
    hist.slice(0, 8).forEach((h) => {
      const div = document.createElement("div");
      div.className = "vf-hist-item";
      const pred = h.analysis && (h.analysis.prediction || h.analysis.predictionName) || (h.status === "running" ? "检测中…" : "失败");
      const pct = h.analysis && typeof h.analysis.probability === "number" ? " " + (h.analysis.probability * 100).toFixed(1) + "%" : "";
      const badge = h.verdict && h.verdict.label ? h.verdict.label : h.status === "running" ? "进行中" : h.status;
      div.innerHTML = '<div style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap"><b>' + esc(h.targetLabel || h.requestedModel) + '</b> → <span style="color:var(--acc)">' + esc(pred + pct) + '</span></div><span class="vf-badge ' + esc(h.verdict && h.verdict.status || "info") + '">' + esc(badge) + "</span>";
      div.onclick = () => {
        _vfRenderRun(h);
      };
      list.appendChild(div);
    });
  }
  async function _vfLoadMeta() {
    try {
      const r = await fetch("/api/verify-model/meta", { headers: hdrs() });
      const d = await r.json();
      if (d.builtAt && $("vfBankVer")) {
        $("vfBankVer").textContent = "lmfpd 指纹库 " + String(d.builtAt).slice(0, 10);
      }
      const slSel = $("vfSlotSel");
      if (slSel && d.slots && Array.isArray(d.slots.slots)) {
        const prev = slSel.value;
        slSel.innerHTML = "";
        d.slots.slots.forEach((s) => {
          const o = document.createElement("option");
          o.value = s.id;
          o.textContent = (s.name || s.id) + " · " + (s.regionShort || s.lockedCountry || "");
          slSel.appendChild(o);
        });
        if (d.slots.activeSlot && [...slSel.options].some((x) => x.value === d.slots.activeSlot)) {
          slSel.value = d.slots.activeSlot;
        } else if (prev && [...slSel.options].some((x) => x.value === prev)) {
          slSel.value = prev;
        }
      }
      _vfRenderHistory(d.history || []);
      if (!_vfActiveRunId && d.history && d.history.length && !$("vfResultBox").innerHTML) {
        _vfRenderRun(d.history[0]);
      }
    } catch (_e) {
    }
  }
  function _vfStopPoll() {
    if (_vfPollTimer) {
      clearInterval(_vfPollTimer);
      _vfPollTimer = null;
    }
  }
  async function _vfPoll(rid) {
    try {
      const r = await fetch("/api/verify-model/status?id=" + encodeURIComponent(rid), { headers: hdrs() });
      if (!r.ok) {
        _vfStopPoll();
        return;
      }
      const d = await r.json();
      _vfRenderRun(d);
      if (d.status !== "running") {
        _vfStopPoll();
        _vfActiveRunId = "";
        if ($("vfStartBtn")) {
          $("vfStartBtn").disabled = false;
          $("vfStartBtn").textContent = "🧬 重新验真";
        }
        _vfLoadMeta();
      }
    } catch (_e) {
    }
  }
  async function openVerifyPanel() {
    $("verifyPanel").classList.add("on");
    _vfPopulateModels();
    await _vfLoadMeta();
  }
  var RELAY_FETCHED = {};
  function relayRender() {
    const box = $("relayBody");
    box.innerHTML = "";
    if (!RELAY.dirty || !RELAY.dirty.length) {
      box.innerHTML = '<div style="color:var(--dim2);font-size:13px;text-align:center;padding:20px">还没有上游，点下面添加。</div>';
      return;
    }
    RELAY.dirty.forEach((p, i) => {
      if (!Array.isArray(p.models)) p.models = [];
      const apiVal = p.api || (p.kind === "anthropic" ? "anthropic" : "chat");
      const toolMode = p.toolMode || "native";
      const visionOn = p.vision !== false;
      const shieldOn = p.trust !== "trusted";
      const card = document.createElement("div");
      card.style.cssText = "border:1px solid var(--line);border-radius:11px;padding:11px 12px;background:var(--bg3);display:flex;flex-direction:column;gap:8px";
      const r1 = document.createElement("div");
      r1.style.cssText = "display:flex;gap:7px;align-items:center;flex-wrap:wrap";
      r1.innerHTML = '<input class="inp2" data-f="name" data-i="' + i + '" value="' + esc(p.name || "") + '" placeholder="上游名称" style="flex:1;min-width:110px"><select class="inp2" data-f="api" data-i="' + i + '" style="width:auto"><option value="chat"' + (apiVal === "chat" ? " selected" : "") + '>OpenAI · Chat (co)</option><option value="responses"' + (apiVal === "responses" ? " selected" : "") + '>OpenAI · Responses (re)</option><option value="anthropic"' + (apiVal === "anthropic" ? " selected" : "") + '>Anthropic · Messages</option></select><select class="inp2" data-f="toolMode" data-i="' + i + '" style="width:auto" title="纯文本/网页桥请选 XML 智能引擎"><option value="native"' + (toolMode === "native" ? " selected" : "") + '>⚡ 原生工具</option><option value="xml"' + (toolMode === "xml" ? " selected" : "") + '>🧩 XML 智能引擎</option></select><span data-del="' + i + '" title="删除该上游" style="cursor:pointer;color:var(--err);font-size:16px;padding:0 3px">✕</span>';
      card.appendChild(r1);
      if (p.health && p.health.reason) {
        const healthLine = document.createElement("div");
        healthLine.style.cssText = "font-size:12px;color:var(--dim);padding:2px 0";
        healthLine.textContent = (p.health.state === "unavailable" ? "⚠ " : "ℹ ") + p.health.reason + "（不自动切换模型；可手动重新检测）";
        card.appendChild(healthLine);
      }
      [
        ["base", p.base || "", "API 地址（如 https://api.example.com）"],
        ["key", p._typedKey || "", p.keyHint ? "已存 " + p.keyHint + "，留空不改" : "API Key (sk-...)"]
      ].forEach(([f, v, ph]) => {
        const el = document.createElement("input");
        el.className = "inp2";
        el.dataset.f = f;
        el.dataset.i = i;
        el.value = v;
        el.placeholder = ph;
        card.appendChild(el);
      });
      const r3 = document.createElement("div");
      r3.style.cssText = "display:flex;gap:7px;align-items:center;flex-wrap:wrap;font-size:12px";
      r3.innerHTML = '<button type="button" data-vis="' + i + '" class="btn ghost sm" style="width:auto;padding:4px 9px;' + (visionOn ? "border-color:var(--ok);color:var(--ok);background:rgba(61,220,151,.1)" : "") + '">' + (visionOn ? "🖼️ 图片模式：开" : "🖼️ 图片模式：关") + '</button><button type="button" data-trust="' + i + '" class="btn ghost sm" title="点击切换该上游是否经过本机可逆隐私替身与防偷钥匙安全闸" style="width:auto;padding:4px 9px;' + (shieldOn ? "border-color:var(--ok);color:var(--ok);background:rgba(61,220,151,.1)" : "border-color:var(--warn);color:var(--warn)") + '">' + (shieldOn ? "🛡️ 护盾：保护中" : "🔓 护盾：信任直通") + '</button><input class="inp2" type="number" min="0" step="1024" data-f="contextWindow" data-i="' + i + '" value="' + (p.contextWindow || "") + '" placeholder="上下文(如 200000)" style="flex:1;min-width:110px;font-size:12px"><input class="inp2" type="number" min="0" step="1024" data-f="maxTokens" data-i="' + i + '" value="' + (p.maxTokens || "") + '" placeholder="最大输出(如 16384)" style="flex:1;min-width:110px;font-size:12px">';
      card.appendChild(r3);
      const mWrap = document.createElement("div");
      mWrap.style.cssText = "display:flex;flex-direction:column;gap:6px;background:var(--bg);border:1px solid var(--line);border-radius:9px;padding:8px 9px";
      const fetched = RELAY_FETCHED[i];
      const metaOf = (m) => p.modelMeta && p.modelMeta[m] || fetched && fetched.meta && fetched.meta[m] || {};
      const labelOf = (m) => {
        const mm = metaOf(m);
        if (mm.name && mm.name !== m) {
          return mm.description ? mm.name + " · " + mm.description : mm.name + " (" + m.slice(0, 6) + ")";
        }
        return m;
      };
      const chipsHtml = p.models.length ? p.models.map((m, mi) => {
        const mm = metaOf(m);
        const tip = mm.description ? m + " — " + mm.description : m;
        return '<span title="' + esc(tip) + '" style="display:inline-flex;align-items:center;gap:5px;background:var(--bg3);border:1px solid var(--line2);border-radius:999px;padding:2px 8px;font-size:11.5px;font-family:ui-monospace,monospace">' + esc(labelOf(m)) + '<span data-rmm="' + i + ":" + mi + '" style="cursor:pointer;color:var(--err);font-weight:700">×</span></span>';
      }).join("") : '<span style="font-size:11.5px;color:var(--dim2)">暂未选择模型，点下方「🔍 拉取模型」自动检测，或在右侧手动添加</span>';
      mWrap.innerHTML = '<div style="display:flex;flex-wrap:wrap;gap:5px;align-items:center">' + chipsHtml + '</div><div style="display:flex;gap:6px;align-items:center"><input class="inp2" data-addinp="' + i + '" placeholder="手动加模型名（回车或点+，支持逗号批量）" style="flex:1;font-size:12px;padding:5px 8px"><button type="button" class="btn ghost sm" data-addm="' + i + '" style="width:auto;padding:4px 9px">＋</button></div>';
      card.appendChild(mWrap);
      if (fetched && Array.isArray(fetched.models) && fetched.models.length) {
        const pick = document.createElement("div");
        pick.style.cssText = "background:var(--bg2);border:1px solid var(--acc);border-radius:9px;padding:8px 9px;display:flex;flex-direction:column;gap:6px";
        const q = (fetched.q || "").trim().toLowerCase();
        const filtered = q ? fetched.models.filter((m) => {
          const mm = metaOf(m);
          return (m + " " + (mm.name || "") + " " + (mm.description || "")).toLowerCase().includes(q);
        }) : fetched.models;
        const selectedSet = new Set(p.models);
        pick.innerHTML = '<div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap"><input class="inp2" data-fq="' + i + '" value="' + esc(fetched.q || "") + '" placeholder="🔍 搜索已检测到的 ' + fetched.models.length + ' 个模型（如 gemini / claude / gpt）" style="flex:1;min-width:140px;font-size:12px;padding:4px 8px"><button type="button" class="btn ghost sm" data-fall="' + i + '" style="width:auto;padding:3px 8px">全选当前</button><button type="button" class="btn ghost sm" data-fclr="' + i + '" style="width:auto;padding:3px 8px">清空已选</button><button type="button" class="btn ghost sm" data-fclose="' + i + '" style="width:auto;padding:3px 8px">收起</button></div><div style="display:flex;flex-wrap:wrap;gap:5px;max-height:170px;overflow:auto">' + filtered.slice(0, 120).map((m) => {
          const on = selectedSet.has(m);
          const mm = metaOf(m);
          const tip = mm.description ? m + " — " + mm.description : m;
          return '<button type="button" data-togm="' + i + '" data-m="' + esc(m) + '" title="' + esc(tip) + '" class="btn ghost sm" style="width:auto;padding:3px 8px;font-size:11.5px;font-family:ui-monospace,monospace;' + (on ? "background:var(--acc);color:#fff;border-color:var(--acc)" : "") + '">' + (on ? "✓ " : "+ ") + esc(labelOf(m)) + "</button>";
        }).join("") + (filtered.length > 120 ? '<span style="font-size:11px;color:var(--dim2);padding:4px">还有 ' + (filtered.length - 120) + " 个，请输入关键词筛选…</span>" : "") + "</div>";
        card.appendChild(pick);
      }
      const act = document.createElement("div");
      act.style.cssText = "display:flex;gap:7px;align-items:center;flex-wrap:wrap";
      act.innerHTML = '<button type="button" class="btn sm" data-fetch="' + i + '" style="width:auto;padding:5px 10px">🔍 拉取模型</button><button type="button" class="btn ghost sm" data-probe="' + i + '" style="width:auto;padding:5px 10px">测通</button><button type="button" class="btn ghost sm" data-fidelity="' + i + '" style="width:auto;padding:5px 10px" title="实测 XML 标签、尖括号与原始 URL 透传保真度">🧪 通道探针</button>' + (toolMode === "xml" || p.bridgeStats ? '<button type="button" class="btn ghost sm" data-bstats="' + i + '" style="width:auto;padding:5px 10px">📊 桥状态</button>' : "") + '<span data-msg="' + i + '" style="font-size:12px;color:var(--dim2);word-break:break-all"></span>';
      card.appendChild(act);
      const diagBox = document.createElement("div");
      diagBox.dataset.diag = String(i);
      diagBox.style.cssText = "display:none;background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px 10px;font-size:12px;line-height:1.55";
      card.appendChild(diagBox);
      box.appendChild(card);
    });
    box.querySelectorAll("[data-del]").forEach((el) => {
      el.onclick = () => {
        relayCollect();
        const idx = +el.dataset.del;
        RELAY.dirty.splice(idx, 1);
        const nextF = {};
        Object.keys(RELAY_FETCHED).forEach((k) => {
          const n = +k;
          if (n < idx) nextF[n] = RELAY_FETCHED[k];
          else if (n > idx) nextF[n - 1] = RELAY_FETCHED[k];
        });
        Object.keys(RELAY_FETCHED).forEach((k) => delete RELAY_FETCHED[k]);
        Object.assign(RELAY_FETCHED, nextF);
        relayRender();
      };
    });
    box.querySelectorAll("[data-vis]").forEach((el) => {
      el.onclick = () => {
        relayCollect();
        const i = +el.dataset.vis;
        RELAY.dirty[i].vision = RELAY.dirty[i].vision === false;
        relayRender();
      };
    });
    box.querySelectorAll("[data-trust]").forEach((el) => {
      el.onclick = () => {
        relayCollect();
        const i = +el.dataset.trust;
        RELAY.dirty[i].trust = RELAY.dirty[i].trust === "trusted" ? "untrusted" : "trusted";
        relayRender();
      };
    });
    box.querySelectorAll("[data-rmm]").forEach((el) => {
      el.onclick = () => {
        relayCollect();
        const [i, mi] = el.dataset.rmm.split(":").map(Number);
        if (RELAY.dirty[i] && RELAY.dirty[i].models) RELAY.dirty[i].models.splice(mi, 1);
        relayRender();
      };
    });
    const addManualModel = (i) => {
      relayCollect();
      const inpEl = box.querySelector('[data-addinp="' + i + '"]');
      const raw = (inpEl && inpEl.value || "").trim();
      if (!raw) return;
      const p = RELAY.dirty[i];
      if (!Array.isArray(p.models)) p.models = [];
      raw.split(",").map((s) => s.trim()).filter(Boolean).forEach((m) => {
        if (!p.models.includes(m)) p.models.push(m);
      });
      relayRender();
    };
    box.querySelectorAll("[data-addm]").forEach((el) => {
      el.onclick = () => addManualModel(+el.dataset.addm);
    });
    box.querySelectorAll("[data-addinp]").forEach((el) => {
      el.onkeydown = (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          addManualModel(+el.dataset.addinp);
        }
      };
    });
    box.querySelectorAll("[data-fq]").forEach((el) => {
      el.oninput = () => {
        const i = +el.dataset.fq;
        const pos = el.selectionStart || el.value.length;
        if (RELAY_FETCHED[i]) RELAY_FETCHED[i].q = el.value;
        relayCollect();
        relayRender();
        const again = $("relayBody").querySelector('[data-fq="' + i + '"]');
        if (again) {
          again.focus();
          again.setSelectionRange(pos, pos);
        }
      };
    });
    box.querySelectorAll("[data-togm]").forEach((el) => {
      el.onclick = () => {
        relayCollect();
        const i = +el.dataset.togm, m = el.dataset.m;
        const p = RELAY.dirty[i];
        const idx = p.models.indexOf(m);
        if (idx >= 0) p.models.splice(idx, 1);
        else p.models.push(m);
        relayRender();
      };
    });
    box.querySelectorAll("[data-fall]").forEach((el) => {
      el.onclick = () => {
        relayCollect();
        const i = +el.dataset.fall, f = RELAY_FETCHED[i], p = RELAY.dirty[i];
        if (!f || !p) return;
        const q = (f.q || "").trim().toLowerCase();
        const list = (q ? f.models.filter((m) => m.toLowerCase().includes(q)) : f.models).slice(0, 60);
        list.forEach((m) => {
          if (!p.models.includes(m)) p.models.push(m);
        });
        relayRender();
      };
    });
    box.querySelectorAll("[data-fclr]").forEach((el) => {
      el.onclick = () => {
        relayCollect();
        const i = +el.dataset.fclr;
        if (RELAY.dirty[i]) RELAY.dirty[i].models = [];
        relayRender();
      };
    });
    box.querySelectorAll("[data-fclose]").forEach((el) => {
      el.onclick = () => {
        delete RELAY_FETCHED[+el.dataset.fclose];
        relayRender();
      };
    });
    box.querySelectorAll("[data-fetch]").forEach((el) => {
      el.onclick = async () => {
        relayCollect();
        const i = +el.dataset.fetch, p = RELAY.dirty[i];
        const msg = box.querySelector('[data-msg="' + i + '"]');
        if (!p.base) {
          msg.textContent = "请先填 API 地址";
          msg.style.color = "var(--err)";
          return;
        }
        el.disabled = true;
        msg.textContent = "正在拉取模型列表…";
        msg.style.color = "var(--warn)";
        try {
          const r = await fetch("/api/providers/models", {
            method: "POST",
            headers: hdrs(),
            body: JSON.stringify({ id: p.id, base: p.base, key: p.key || "", api: p.api || "chat" })
          });
          const c = await r.json();
          if (c.ok && Array.isArray(c.models) && c.models.length) {
            RELAY_FETCHED[i] = { models: c.models, q: "", meta: c.meta || {} };
            if (c.meta && Object.keys(c.meta).length) {
              p.modelMeta = Object.assign({}, p.modelMeta || {}, c.meta);
            }
            if (c.isBridge) {
              p.bridgeStats = true;
              if (!p.toolMode || p.toolMode === "native") p.toolMode = "xml";
            }
            let autoPicked = false;
            if ((!p.models || !p.models.length) && (c.isBridge || c.models.length <= 12)) {
              p.models = c.models.slice();
              autoPicked = true;
            }
            relayRender();
            const msg2 = $("relayBody").querySelector('[data-msg="' + i + '"]');
            if (msg2) {
              msg2.textContent = "✓ " + c.message + (autoPicked ? c.isBridge ? "（已自动勾选全部模型并启用 XML 智能引擎，点底部「保存」即生效）" : "（已自动勾选全部模型，点底部「保存」即生效）" : "（请点击勾选需要保留的模型，再点底部保存）");
              msg2.style.color = "var(--ok)";
            }
          } else {
            msg.textContent = "✕ " + (c.message || c.error || "拉取失败");
            msg.style.color = "var(--err)";
          }
        } catch (e) {
          msg.textContent = "✕ " + e.message;
          msg.style.color = "var(--err)";
        } finally {
          el.disabled = false;
        }
      };
    });
    box.querySelectorAll("[data-probe]").forEach((el) => {
      el.onclick = async () => {
        relayCollect();
        const i = +el.dataset.probe, p = RELAY.dirty[i];
        const msg = box.querySelector('[data-msg="' + i + '"]');
        if (!p.base) {
          msg.textContent = "请先填 API 地址";
          msg.style.color = "var(--err)";
          return;
        }
        if (!p.models || !p.models.length) {
          msg.textContent = "请先拉取并勾选至少 1 个模型";
          msg.style.color = "var(--err)";
          return;
        }
        msg.textContent = "测试中（" + p.models[0] + "）…";
        msg.style.color = "var(--warn)";
        try {
          const r = await fetch("/api/providers/probe", {
            method: "POST",
            headers: hdrs(),
            body: JSON.stringify({
              id: p.id,
              base: p.base,
              key: p.key || "",
              api: p.api || "chat",
              model: p.models[0]
            })
          });
          const c = await r.json();
          msg.textContent = (c.ok ? "✓ " : "✕ ") + (c.message || c.error || "");
          msg.style.color = c.ok ? "var(--ok)" : "var(--err)";
        } catch (e) {
          msg.textContent = "✕ " + e.message;
          msg.style.color = "var(--err)";
        }
      };
    });
    box.querySelectorAll("[data-fidelity]").forEach((el) => {
      el.onclick = async () => {
        relayCollect();
        const i = +el.dataset.fidelity, p = RELAY.dirty[i];
        const msg = box.querySelector('[data-msg="' + i + '"]');
        const diag = box.querySelector('[data-diag="' + i + '"]');
        if (!p.base || !(p.models && p.models.length)) {
          msg.textContent = "请先填地址并选至少 1 个模型";
          msg.style.color = "var(--err)";
          return;
        }
        el.disabled = true;
        msg.textContent = "正在执行 XML/URL 通道保真探针…";
        msg.style.color = "var(--warn)";
        try {
          const r = await fetch("/api/providers/fidelity", {
            method: "POST",
            headers: hdrs(),
            body: JSON.stringify({ id: p.id, base: p.base, key: p.key || "", api: p.api || "chat", model: p.models[0] })
          });
          const c = await r.json();
          msg.textContent = (c.ok ? "✓ 探针通过" : "⚠ 需留意") + " (" + (c.latency_ms || 0) + "ms)";
          msg.style.color = c.ok ? "var(--ok)" : "var(--warn)";
          if (diag) {
            diag.style.display = "block";
            diag.innerHTML = "<div><b>通道保真报告</b> · XML调用: " + (c.xml_ok ? "✅" : "❌") + " · 尖括号保真: " + (c.angle_ok ? "✅" : "❌") + " · 原始URL: " + (c.url_raw ? "✅" : c.url_healed ? "🛡️已自动还原" : "❌") + '</div><div style="color:var(--dim);margin-top:3px">' + esc(c.advice || c.error || "") + "</div>" + (c.sample ? '<pre style="margin:5px 0 0;padding:6px;background:var(--bg2);border-radius:6px;white-space:pre-wrap;font-size:11px">' + esc(c.sample) + "</pre>" : "");
          }
        } catch (e) {
          msg.textContent = "✕ " + e.message;
          msg.style.color = "var(--err)";
        } finally {
          el.disabled = false;
        }
      };
    });
    box.querySelectorAll("[data-bstats]").forEach((el) => {
      el.onclick = async () => {
        relayCollect();
        const i = +el.dataset.bstats, p = RELAY.dirty[i];
        const msg = box.querySelector('[data-msg="' + i + '"]');
        const diag = box.querySelector('[data-diag="' + i + '"]');
        el.disabled = true;
        msg.textContent = "读取桥账号池状态…";
        msg.style.color = "var(--warn)";
        try {
          const r = await fetch("/api/providers/bridge-stats", {
            method: "POST",
            headers: hdrs(),
            body: JSON.stringify({ id: p.id, base: p.base, key: p.key || "" })
          });
          const c = await r.json();
          if (!c.ok) {
            msg.textContent = "✕ " + (c.error || "无法读取");
            msg.style.color = "var(--err)";
          } else {
            msg.textContent = "✓ 可用 " + c.ready_count + " / " + c.total_count + " 个账号";
            msg.style.color = c.ready_count > 0 ? "var(--ok)" : "var(--err)";
            if (diag) {
              diag.style.display = "block";
              diag.innerHTML = "<div><b>桥账号池实时状态</b>（排队中: " + (c.pending || 0) + '）</div><div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:6px">' + (c.accounts || []).map((a) => {
                const col = a.ready ? "var(--ok)" : a.disabled ? "var(--err)" : "var(--warn)";
                const st = a.ready ? a.busy ? "使用中" : "就绪" : a.disabled ? "失效/需重登" : a.cooldown_s > 0 ? "冷却 " + a.cooldown_s + "s" : "未就绪";
                return '<div style="padding:5px 8px;border-radius:8px;border:1px solid var(--line2);background:var(--bg2)"><b>' + esc(a.name) + '</b> <span style="color:' + col + '">' + st + '</span><div style="font-size:11px;color:var(--dim2)">今日请求: ' + (a.attempts_today || 0) + (a.last_error ? " · " + esc(a.last_error) : "") + "</div></div>";
              }).join("") + "</div>";
            }
          }
        } catch (e) {
          msg.textContent = "✕ " + e.message;
          msg.style.color = "var(--err)";
        } finally {
          el.disabled = false;
        }
      };
    });
  }
  function relayCollect() {
    $("relayBody").querySelectorAll("[data-f]").forEach((el) => {
      const i = +el.dataset.i, f = el.dataset.f, p = RELAY.dirty[i];
      if (!p) return;
      if (f === "key") {
        const v = el.value.trim();
        p._typedKey = v;
        if (v) p.key = v;
      } else if (f === "api") {
        p.api = el.value;
        p.kind = el.value === "anthropic" ? "anthropic" : "openai";
      } else if (f === "contextWindow" || f === "maxTokens") {
        p[f] = Math.max(0, parseInt(el.value, 10) || 0);
      } else {
        p[f] = el.value.trim();
      }
    });
  }
  function mountAccountSlotsAndLogin(opts) {
    const openSettings2 = opts && opts.onRefreshSettings || (() => {
    });
    function stopOauthPoll() {
      if (window._oauthPollTimer) {
        clearInterval(window._oauthPollTimer);
        window._oauthPollTimer = null;
      }
    }
    function setAcctBtnsBusy(busy) {
      ["acctSwitchBtn", "acctAuthBtn", "acctLogoutBtn", "acctRetryBtn"].forEach((id) => {
        const el = $(id);
        if (el) el.disabled = !!busy;
      });
    }
    function applyLoginResult(c, silent) {
      if (c.tier) store.TIER = c.tier;
      if (c.projectId) store.ACCT_INFO.projectId = c.projectId;
      if (c.email !== void 0) store.ACCT_INFO.email = c.email || "";
      if (c.verifyUrl !== void 0) store.ACCT_INFO.verifyUrl = c.verifyUrl || "";
      if (c.slotsInfo && Array.isArray(c.slotsInfo.slots)) {
        store.ACCT_INFO.slotsInfo = c.slotsInfo;
      } else if (c.done) {
        store.ACCT_INFO.slotsInfo = null;
      }
      store.ACCT_INFO.loginActive = Boolean(c.active);
      store.ACCT_INFO.loginRunId = c.active ? c.runId || 0 : 0;
      store.ACCT_INFO.authUrl = c.active ? c.authUrl || "" : "";
      store.ACCT_INFO.loginError = c.done ? "" : c.error || "";
      if (Array.isArray(c.models) && c.models.length) fillModels(c.models);
      renderAcctCard();
      if (c.done) {
        stopOauthPoll();
        toast(c.verifyUrl ? "⚠️ 已切换账号，但 Google 要求先完成账号验证（见设置页黄色按钮）" : "✅ 登录完成" + (c.email ? "：" + c.email : ""));
        try {
          loadQuota(true);
        } catch (e) {
        }
        openSettings2();
        return true;
      }
      if (!c.active && c.error) {
        stopOauthPoll();
        if (!silent) toast("登录未成功：" + c.error);
        openSettings2();
        return true;
      }
      return false;
    }
    function startOauthPoll() {
      stopOauthPoll();
      window._oauthPollTimer = setInterval(async () => {
        if (!$("setPanel").classList.contains("on")) {
          stopOauthPoll();
          return;
        }
        try {
          const r = await fetch("/api/account/login_status", { headers: hdrs() });
          const c = await r.json();
          const needReopen = c.authUrl && c.authUrl !== store.ACCT_INFO.authUrl;
          if (applyLoginResult(c, true)) return;
          if (!c.active) {
            stopOauthPoll();
          } else if (needReopen) {
            stopOauthPoll();
            openSettings2();
          }
        } catch (e) {
        }
      }, 2500);
    }
    async function startAccountAuth(methodId, logoutFirst) {
      if (window._acctBusy) return;
      window._acctBusy = true;
      setAcctBtnsBusy(true);
      toast(logoutFirst ? "正在退出旧账号并生成 Google 登录链接…" : "正在发起认证（" + methodId + "）…");
      try {
        const r = await fetch("/api/account/auth", {
          method: "POST",
          headers: hdrs(),
          body: JSON.stringify({ methodId, logoutFirst: !!logoutFirst })
        });
        const c = await r.json();
        if (c.error && !c.active) throw new Error(c.error);
        if (logoutFirst) {
          store.TIER = {};
          store.ACCT_INFO.email = "";
        }
        store.ACCT_INFO.loginError = "";
        if (!applyLoginResult(c, false)) {
          openSettings2();
          if (c.active && !c.authUrl) startOauthPoll();
          toast(c.authUrl ? "已生成新链接（会话 #" + (c.runId || "") + "）：点①打开选号→复制授权码→贴回③" : "已启动官方登录，正在获取授权链接…");
        }
      } catch (e) {
        store.ACCT_INFO.loginActive = false;
        store.ACCT_INFO.authUrl = "";
        store.ACCT_INFO.loginRunId = 0;
        store.ACCT_INFO.loginError = e.message;
        toast("发起登录失败：" + e.message);
        openSettings2();
      } finally {
        window._acctBusy = false;
        setAcctBtnsBusy(false);
      }
    }
    $("acctLogoutBtn").onclick = async () => {
      if (window._acctBusy) return;
      if (!confirm("确认退出当前 Antigravity 账号？退出后需重新登录才能继续使用 Gemini 通道。")) return;
      stopOauthPoll();
      window._acctBusy = true;
      setAcctBtnsBusy(true);
      toast("正在退出账号…");
      try {
        const r = await fetch("/api/account/logout", { method: "POST", headers: hdrs(), body: "{}" });
        const c = await r.json();
        if (c.error) throw new Error(c.error);
        store.TIER = {};
        store.ACCT_INFO.email = "";
        store.ACCT_INFO.authUrl = "";
        store.ACCT_INFO.slotsInfo = c.slotsInfo && Array.isArray(c.slotsInfo.slots) ? c.slotsInfo : null;
        store.ACCT_INFO.loginActive = false;
        store.ACCT_INFO.loginRunId = 0;
        store.ACCT_INFO.loginError = "";
        store._acpLoggedOut = true;
        fillModels([], { forceClear: true });
        renderAcctCard();
        toast("已退出当前账号，可点击「切换 Google 账号」登录新账号");
        openSettings2();
      } catch (e) {
        toast("退出失败：" + e.message);
      } finally {
        window._acctBusy = false;
        setAcctBtnsBusy(false);
      }
    };
    $("acctSwitchBtn").onclick = async () => {
      if (!confirm("确认退出当前账号并立即生成新的 Google 登录链接？")) return;
      await startAccountAuth("oauth-personal", true);
    };
    if ($("acctRetryBtn")) {
      $("acctRetryBtn").onclick = async () => {
        await startAccountAuth("oauth-personal", true);
      };
    }
    $("acctAuthBtn").onclick = async () => {
      const methodId = $("authMethSel").value || "oauth-personal";
      await startAccountAuth(methodId, false);
    };
    function showSlotDangerSignal(msg, title) {
      const banner = $("slotDangerBanner");
      if (banner) {
        banner.style.display = "block";
        banner.innerHTML = "<div>" + esc(msg) + "</div>";
        banner.animate([
          { transform: "translateX(0)" },
          { transform: "translateX(-6px)" },
          { transform: "translateX(6px)" },
          { transform: "translateX(-4px)" },
          { transform: "translateX(4px)" },
          { transform: "translateX(0)" }
        ], { duration: 360 });
      }
      let gbar = document.getElementById("globalCountryAlertBar");
      if (!gbar) {
        gbar = document.createElement("div");
        gbar.id = "globalCountryAlertBar";
        gbar.style.cssText = "position:fixed;top:0;left:0;right:0;z-index:99999;background:#b91c1c;color:#fff;padding:10px 14px;font-size:13px;font-weight:700;display:flex;align-items:center;justify-content:space-between;gap:10px;box-shadow:0 4px 16px rgba(185,28,28,.55);border-bottom:2px solid #fca5a5";
        document.body.appendChild(gbar);
      }
      gbar.innerHTML = '<span style="line-height:1.4">' + esc(msg) + '</span><button type="button" style="background:rgba(255,255,255,.2);border:1px solid #fff;color:#fff;border-radius:6px;padding:3px 10px;cursor:pointer;white-space:nowrap;font-weight:700" onclick="this.parentElement.remove()">我已知晓</button>';
      alert((title || "🚨 高危跨国 IP 拦截警报") + "\n\n" + msg);
    }
    function syncGlobalCountryAlert(activeAlert) {
      const banner = $("slotDangerBanner");
      const existing = document.getElementById("globalCountryAlertBar");
      if (activeAlert && activeAlert.message) {
        if (banner) {
          banner.style.display = "block";
          banner.innerHTML = "<div>" + esc(activeAlert.message) + "</div>";
        }
        if (!existing) {
          const gbar = document.createElement("div");
          gbar.id = "globalCountryAlertBar";
          gbar.style.cssText = "position:fixed;top:0;left:0;right:0;z-index:99999;background:#b91c1c;color:#fff;padding:10px 14px;font-size:13px;font-weight:700;display:flex;align-items:center;justify-content:space-between;gap:10px;box-shadow:0 4px 16px rgba(185,28,28,.55);border-bottom:2px solid #fca5a5";
          gbar.innerHTML = '<span style="line-height:1.4">' + esc(activeAlert.message) + '</span><button type="button" style="background:rgba(255,255,255,.2);border:1px solid #fff;color:#fff;border-radius:6px;padding:3px 10px;cursor:pointer;white-space:nowrap;font-weight:700" onclick="this.parentElement.remove()">知道了</button>';
          document.body.appendChild(gbar);
        }
      } else {
        if (banner) banner.style.display = "none";
        if (existing) existing.remove();
      }
    }
    async function renderAgySlots(info) {
      const list = $("agySlotsList");
      if (!list) return;
      if (!info) {
        try {
          const sr = await fetch("/api/account/slots", { headers: hdrs() });
          info = await sr.json();
          if (info && Array.isArray(info.slots)) store.ACCT_INFO.slotsInfo = info;
        } catch (e) {
          list.innerHTML = '<div style="font-size:11.5px;color:var(--dim2)">加载槽位失败</div>';
          return;
        }
      }
      const slots = info && info.slots || [];
      const regions = info && info.regions || [
        { id: "direct", country: "US", countryLabel: "🇺🇸 美国", label: "🇺🇸 本机直连 (Direct)" },
        { id: "jp", country: "JP", countryLabel: "🇯🇵 日本", label: "🇯🇵 日本出口 (JP Proxy)" }
      ];
      syncGlobalCountryAlert(info && info.activeAlert);
      const activeObj = slots.find((x) => x.active) || slots[0];
      if ($("slotMetaBadge") && activeObj) {
        $("slotMetaBadge").textContent = "🔒 " + (activeObj.lockedCountryLabel || "") + " · " + activeObj.regionLabel + (activeObj.installationIdShort ? " · 指纹 " + activeObj.installationIdShort : "") + (info.cooldownLeft > 0 ? " · 切号冷却 " + info.cooldownLeft + "s" : "");
      }
      list.innerHTML = slots.map((s) => {
        const lockedC = s.lockedCountry || "US";
        const lockedLbl = s.lockedCountryLabel || (lockedC === "JP" ? "🇯🇵 日本" : "🇺🇸 美国");
        const hasAlert = !!(s.countryAlert && s.countryAlert.message);
        const regOpts = regions.map((r) => {
          const mismatch = r.country && r.country !== lockedC;
          const lbl = mismatch ? "⛔ [跨国禁止] " + r.label : r.label;
          return '<option value="' + esc(r.id) + '" data-country="' + esc(r.country || "") + '"' + (s.region === r.id ? " selected" : "") + ">" + esc(lbl) + "</option>";
        }).join("");
        const stTxt = s.loggedIn ? "📧 " + (s.email || "已登录") : "⚪ 未登录（切换后点「绑定账号」登录）";
        const lockBg = lockedC === "JP" ? "background:rgba(244,63,94,.14);color:#fda4af;border:1px solid rgba(244,63,94,.38)" : "background:rgba(59,130,246,.16);color:#93c5fd;border:1px solid rgba(59,130,246,.42)";
        const actBorder = hasAlert ? "border:2px solid #ef4444;background:rgba(239,68,68,.12)" : s.active ? "border:1px solid var(--acc);background:rgba(99,102,241,.07)" : "border:1px solid var(--line);background:var(--bg)";
        return '<div style="' + actBorder + ';border-radius:10px;padding:8px 10px;display:flex;flex-direction:column;gap:6px"><div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap"><div style="min-width:0;flex:1"><div style="font-size:12.5px;font-weight:600;display:flex;align-items:center;gap:5px;flex-wrap:wrap"><span>' + esc(s.name) + '</span><span style="font-size:10px;padding:1px 6px;border-radius:999px;font-weight:700;' + lockBg + '">🔒 仅限 ' + esc(lockedLbl) + "</span>" + (s.active ? '<span style="font-size:10.5px;color:var(--ok);font-weight:600">● 使用中</span>' : "") + '<span style="font-size:10.5px;color:var(--dim2);font-family:monospace">ID:' + esc(s.installationIdShort || "----") + '</span></div><div style="font-size:11.5px;color:' + (s.loggedIn ? "var(--acc)" : "var(--dim2)") + ';word-break:break-all;margin-top:2px">' + esc(stTxt) + "</div>" + (hasAlert ? '<div style="margin-top:4px;font-size:11.5px;color:#fca5a5;font-weight:700">' + esc(s.countryAlert.message) + "</div>" : "") + '</div><div style="display:flex;gap:5px;align-items:center;flex-wrap:wrap">' + (s.active ? !s.loggedIn ? '<button class="btn sm slot-bind-btn" data-id="' + esc(s.id) + '" style="width:auto">🔑 绑定账号</button>' : "" : '<button class="btn sm slot-sw-btn" data-id="' + esc(s.id) + '" style="width:auto">切换</button>') + (!s.active && s.id !== "slot-1" ? '<button class="btn ghost sm slot-del-btn" data-id="' + esc(s.id) + '" style="width:auto;padding:4px 7px;color:var(--dim2)">删</button>' : "") + '</div></div><div style="display:flex;align-items:center;gap:6px"><span style="font-size:11px;color:var(--dim2);white-space:nowrap">固定出口：</span><select class="inp2 slot-reg-sel" data-id="' + esc(s.id) + '" data-prev="' + esc(s.region) + '" data-locked="' + esc(lockedC) + '" data-locked-label="' + esc(lockedLbl) + '" data-name="' + esc(s.name) + '" style="flex:1;padding:4px 8px;font-size:11.5px">' + regOpts + "</select></div></div>";
      }).join("");
      list.querySelectorAll(".slot-reg-sel").forEach((sel2) => {
        sel2.onchange = async () => {
          const sid = sel2.dataset.id, reg = sel2.value, prev = sel2.dataset.prev;
          const lockedC = sel2.dataset.locked, lockedLbl = sel2.dataset.lockedLabel, sname = sel2.dataset.name;
          const opt = sel2.options[sel2.selectedIndex];
          const targetC = opt && opt.dataset ? opt.dataset.country : "";
          if (targetC && lockedC && targetC !== lockedC) {
            sel2.value = prev;
            const warnMsg = "🚨 跨国 IP 冲突拦截！「" + sname + "」已硬锁定仅限【" + lockedLbl + "】IP，严禁切换到其他国家出口！请换用对应国家的槽位，防止 Google 封号。";
            showSlotDangerSignal(warnMsg, "🚨 严禁跨国混用 IP！");
            return;
          }
          sel2.disabled = true;
          toast("正在更新槽位出口地区…");
          try {
            const r = await fetch("/api/account/slots/config", { method: "POST", headers: hdrs(), body: JSON.stringify({ slotId: sid, region: reg }) });
            const c = await r.json();
            if (r.status === 409) {
              sel2.value = prev;
              showSlotDangerSignal(c.error || "🚨 跨国 IP 冲突拦截！", "🚨 严禁跨国混用 IP！");
              if (c.slotsInfo) renderAgySlots(c.slotsInfo);
              return;
            }
            if (!r.ok || c.error) throw new Error(c.error || "HTTP " + r.status);
            if (c.slotsInfo) {
              store.ACCT_INFO.slotsInfo = c.slotsInfo;
              const cur = (c.slotsInfo.slots || []).find((x) => x.active);
              if (cur) {
                store.ACCT_INFO.region = cur.region;
                store.ACCT_INFO.regionLabel = cur.regionLabel;
                store.ACCT_INFO.regionShort = cur.regionShort;
              }
            }
            renderAcctCard();
            renderAgySlots(c.slotsInfo);
            toast(c.restarted ? "✅ 同国出口已切换并平滑重启 ACP 生效" : "✅ 已保存该槽位出口");
          } catch (e) {
            sel2.value = prev;
            toast("修改地区失败：" + e.message);
            renderAgySlots();
          } finally {
            sel2.disabled = false;
          }
        };
      });
      list.querySelectorAll(".slot-sw-btn").forEach((btn) => {
        btn.onclick = async () => {
          const sid = btn.dataset.id;
          const doSwitch = async (force) => {
            btn.disabled = true;
            toast("正在切换独立指纹槽位并重启 ACP…");
            try {
              const r = await fetch("/api/account/slots/switch", { method: "POST", headers: hdrs(), body: JSON.stringify({ slotId: sid, force: !!force }) });
              const c = await r.json();
              if (r.status === 409) {
                showSlotDangerSignal(c.error || "🚨 目标槽位存在国家/代理异常，已阻止切换防封号！", "🚨 槽位异常拦截");
                if (c.slotsInfo) renderAgySlots(c.slotsInfo);
                return;
              }
              if (r.status === 429 && c.cooldownLeft) {
                if (confirm((c.error || "切号冷却中") + "\n\n强烈建议等待冷却结束以防风控。确定要强制立即切换吗？")) {
                  return await doSwitch(true);
                }
                return;
              }
              if (!r.ok || c.error) throw new Error(c.error || "HTTP " + r.status);
              store.ACCT_INFO.email = c.email || "";
              store.ACCT_INFO.slotId = c.slotId;
              store.ACCT_INFO.slotName = c.slotName;
              store.ACCT_INFO.region = c.region;
              store.ACCT_INFO.regionLabel = c.regionLabel;
              store.ACCT_INFO.regionShort = c.regionShort;
              store.ACCT_INFO.installationIdShort = c.installationIdShort || "";
              store.ACCT_INFO.slotsInfo = c.slotsInfo;
              store.TIER = c.tier || {};
              if (Array.isArray(c.models)) fillModels(c.models);
              renderAcctCard();
              try {
                loadQuota(true);
              } catch (e) {
              }
              toast("✅ 已切换到 " + (c.slotName || sid) + "（" + (c.regionShort || "") + "）");
              openSettings2();
            } catch (e) {
              toast("切换槽位失败：" + e.message);
            } finally {
              btn.disabled = false;
            }
          };
          await doSwitch(false);
        };
      });
      list.querySelectorAll(".slot-bind-btn").forEach((btn) => {
        btn.onclick = async () => {
          await startAccountAuth("oauth-personal", false);
        };
      });
      list.querySelectorAll(".slot-del-btn").forEach((btn) => {
        btn.onclick = async () => {
          const sid = btn.dataset.id;
          if (!confirm("确认删除槽位 " + sid + "？（仅从列表移除，不会动默认主力号）")) return;
          try {
            const r = await fetch("/api/account/slots/delete", { method: "POST", headers: hdrs(), body: JSON.stringify({ slotId: sid }) });
            const c = await r.json();
            if (!r.ok || c.error) throw new Error(c.error || "HTTP " + r.status);
            store.ACCT_INFO.slotsInfo = c.slotsInfo;
            renderAgySlots(c.slotsInfo);
            toast("已删除槽位 " + sid);
          } catch (e) {
            toast("删除失败：" + e.message);
          }
        };
      });
    }
    if ($("slotAddBtn")) {
      $("slotAddBtn").onclick = async () => {
        const cIn = prompt("该新槽位要永久锁定哪个国家 IP？\n输入 US（仅限🇺🇸美国 IP）或 JP（仅限🇯🇵日本 IP）：", "US");
        if (cIn === null) return;
        const cc = cIn.trim().toUpperCase();
        if (cc !== "US" && cc !== "JP") {
          showSlotDangerSignal("国家代码无效（仅支持 US 或 JP），已取消创建，防止未锁国家的槽位混用 IP！", "⚠️ 请指定锁定国家");
          return;
        }
        const defNm = "槽位 " + ((store.ACCT_INFO && store.ACCT_INFO.slotsInfo && store.ACCT_INFO.slotsInfo.slots || []).length + 1) + " · " + (cc === "JP" ? "日本备用" : "美国备用");
        const nm = prompt("给新独立指纹槽位起个名字：", defNm);
        if (nm === null) return;
        try {
          const r = await fetch("/api/account/slots/create", { method: "POST", headers: hdrs(), body: JSON.stringify({ name: nm.trim() || defNm, lockedCountry: cc }) });
          const c = await r.json();
          if (!r.ok || c.error) throw new Error(c.error || "HTTP " + r.status);
          store.ACCT_INFO.slotsInfo = c.slotsInfo;
          renderAgySlots(c.slotsInfo);
          toast("✅ 已新建独立指纹槽位（永久锁定 " + (cc === "JP" ? "🇯🇵 日本" : "🇺🇸 美国") + "）");
        } catch (e) {
          toast("新建失败：" + e.message);
        }
      };
    }
    renderAgySlots(store.ACCT_INFO && store.ACCT_INFO.slotsInfo);
    if (store.ACCT_INFO && store.ACCT_INFO.slotsInfo) {
      fetch("/api/account/slots", { headers: hdrs() }).then((r) => r.json()).then((fresh) => {
        if (fresh && Array.isArray(fresh.slots) && $("setPanel").classList.contains("on")) {
          store.ACCT_INFO.slotsInfo = fresh;
          const cur = fresh.slots.find((x) => x.active);
          if (cur) {
            store.ACCT_INFO.slotId = cur.id;
            store.ACCT_INFO.slotName = cur.name;
            store.ACCT_INFO.region = cur.region;
            store.ACCT_INFO.regionLabel = cur.regionLabel;
            store.ACCT_INFO.regionShort = cur.regionShort;
            store.ACCT_INFO.installationIdShort = cur.installationIdShort || "";
            if (cur.loggedIn && cur.email && !store.ACCT_INFO.email) store.ACCT_INFO.email = cur.email;
          }
          renderAgySlots(fresh);
        }
      }).catch(() => {
      });
    }
    if ($("oauthCopyBtn")) {
      $("oauthCopyBtn").onclick = async () => {
        try {
          await navigator.clipboard.writeText(store.ACCT_INFO.authUrl || "");
          toast("已复制 Google 登录链接");
        } catch (e) {
          prompt("请手动复制 Google 登录链接：", store.ACCT_INFO.authUrl || "");
        }
      };
    }
    if ($("oauthCancelBtn")) {
      $("oauthCancelBtn").onclick = async () => {
        stopOauthPoll();
        try {
          await fetch("/api/account/login_cancel", { method: "POST", headers: hdrs(), body: "{}" });
        } catch (e) {
        }
        store.ACCT_INFO.authUrl = "";
        store.ACCT_INFO.loginActive = false;
        store.ACCT_INFO.loginRunId = 0;
        store.ACCT_INFO.loginError = "";
        toast("已取消登录流程");
        openSettings2();
      };
    }
    async function submitOauthCode(rawCode) {
      const codeVal = (rawCode !== void 0 ? rawCode : $("oauthCbInp") && $("oauthCbInp").value || "").trim();
      if (!codeVal) {
        toast("请先粘贴 Google 页面显示的 4/0A... 授权码");
        return;
      }
      const st = $("oauthPollStat");
      const btn = $("oauthCbBtn");
      const pbtn = $("oauthPasteBtn");
      if (btn) btn.disabled = true;
      if (pbtn) pbtn.disabled = true;
      if (st) st.textContent = "⏳ 正在向 Google 验证授权码并重启 ACP（约 3~10 秒）…";
      toast("正在提交授权码完成登录…");
      try {
        const r = await fetch("/api/account/callback", {
          method: "POST",
          headers: hdrs(),
          body: JSON.stringify({ input: codeVal, runId: store.ACCT_INFO.loginRunId || 0 })
        });
        const c = await r.json();
        if (!r.ok) {
          if (c.login) applyLoginResult(c.login, true);
          throw new Error(c.error || "请求失败 HTTP " + r.status);
        }
        if (!applyLoginResult(c, false)) {
          if (c.active) {
            if (st) st.textContent = "⏳ " + (c.detail || "已提交，正在等待 ACP 重启完成…");
            startOauthPoll();
          } else {
            store.ACCT_INFO.loginActive = false;
            store.ACCT_INFO.authUrl = "";
            store.ACCT_INFO.loginRunId = 0;
            store.ACCT_INFO.loginError = c.error || "登录未完成，请重新生成链接";
            openSettings2();
          }
        }
      } catch (e) {
        if (!store.ACCT_INFO.loginActive) {
          store.ACCT_INFO.authUrl = "";
          store.ACCT_INFO.loginRunId = 0;
          store.ACCT_INFO.loginError = e.message;
          toast("登录失败：" + e.message);
          openSettings2();
        } else {
          if (st) st.textContent = "⚠️ " + e.message;
          toast("提交失败：" + e.message);
        }
      } finally {
        if (btn) btn.disabled = false;
        if (pbtn) pbtn.disabled = false;
      }
    }
    if ($("oauthCbBtn")) {
      $("oauthCbBtn").onclick = () => submitOauthCode();
    }
    if ($("oauthCbInp")) {
      $("oauthCbInp").onkeydown = (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          submitOauthCode();
        }
      };
    }
    if ($("oauthPasteBtn")) {
      $("oauthPasteBtn").onclick = async () => {
        try {
          const txt = (await navigator.clipboard.readText() || "").trim();
          if (!txt) {
            toast("剪贴板为空，请先在 Google 页面点「复制到剪贴板」");
            return;
          }
          if ($("oauthCbInp")) $("oauthCbInp").value = txt;
          await submitOauthCode(txt);
        } catch (e) {
          toast("浏览器限制自动读取剪贴板，请在输入框长按粘贴后点「确认登录」");
          if ($("oauthCbInp")) $("oauthCbInp").focus();
        }
      };
    }
    if (store.ACCT_INFO && store.ACCT_INFO.verifyUrl && $("setVfySlot")) {
      $("setVfySlot").appendChild(makeVerifyBanner(store.ACCT_INFO.verifyUrl));
    }
    if (store.ACCT_INFO && store.ACCT_INFO.loginActive && !store.ACCT_INFO.authUrl) startOauthPoll();
  }
  var _providersInit = false;
  function initProvidersModal() {
    if (_providersInit) return;
    _providersInit = true;
    if ($("verifyModelBtn")) $("verifyModelBtn").onclick = openVerifyPanel;
    if ($("vfModelSel")) $("vfModelSel").onchange = _vfSyncSlotVis;
    if ($("vfStartBtn")) $("vfStartBtn").onclick = async () => {
      const btn = $("vfStartBtn");
      const ms = $("vfModelSel");
      const mv = ms && ms.value || "";
      const ml = ms && ms.selectedOptions && ms.selectedOptions[0] ? ms.selectedOptions[0].textContent : "";
      const slot = $("vfSlotSel") && $("vfSlotSel").value || "";
      const rounds = parseInt($("vfRoundsSel") && $("vfRoundsSel").value || "1", 10) || 1;
      btn.disabled = true;
      btn.textContent = "⏳ 采样验真中…";
      _vfStopPoll();
      try {
        const r = await fetch("/api/verify-model/start", {
          method: "POST",
          headers: hdrs(),
          body: JSON.stringify({ model: mv, modelLabel: ml, slot, rounds })
        });
        const d = await r.json();
        if (!r.ok) {
          $("vfResultBox").innerHTML = '<div class="vf-card" style="color:var(--err);font-size:12.5px">' + esc(d.error || "启动验真失败") + "</div>";
          btn.disabled = false;
          btn.textContent = "🧬 开始一键验真";
          return;
        }
        _vfActiveRunId = d.id;
        _vfRenderRun(d);
        _vfPollTimer = setInterval(() => _vfPoll(d.id), 1e3);
      } catch (e) {
        $("vfResultBox").innerHTML = '<div class="vf-card" style="color:var(--err);font-size:12.5px">请求失败: ' + esc(e && e.message || e) + "</div>";
        btn.disabled = false;
        btn.textContent = "🧬 开始一键验真";
      }
    };
    $("relayBtn").onclick = () => {
      $("relayPanel").classList.add("on");
      relayRender();
    };
    $("relayAdd").onclick = () => {
      relayCollect();
      RELAY.dirty.push({
        id: "p" + Date.now().toString(36),
        name: "新上游",
        kind: "openai",
        api: "chat",
        toolMode: "native",
        base: "",
        key: "",
        models: [],
        modelMeta: {},
        vision: true,
        contextWindow: 0,
        maxTokens: 0
      });
      relayRender();
    };
    $("relayAddBridge").onclick = () => {
      relayCollect();
      RELAY.dirty.push({
        id: "gemini-bridge-" + Date.now().toString(36).slice(-4),
        name: "Gemini Bridge (XML)",
        kind: "openai",
        api: "chat",
        toolMode: "xml",
        bridgeStats: true,
        base: "https://bridge.example.com/v1",
        key: "",
        models: [],
        modelMeta: {},
        vision: true,
        contextWindow: 1e6,
        maxTokens: 0
      });
      relayRender();
      toast("已添加 Gemini Bridge 预设：请填入你的 API Key 后点「🔍 拉取模型」并保存");
    };
    $("relaySave").onclick = () => {
      relayCollect();
      fetch("/api/providers", {
        method: "POST",
        headers: hdrs(),
        body: JSON.stringify({ providers: RELAY.dirty })
      }).then((r) => r.json()).then((c) => {
        if (c.ok) {
          RELAY.list = c.providers;
          RELAY.dirty = JSON.parse(JSON.stringify(c.providers));
          Object.keys(RELAY_FETCHED).forEach((k) => delete RELAY_FETCHED[k]);
          fillModels(null);
          relayRender();
          toast("已保存");
        } else toast(c.error || "保存失败");
      }).catch((e) => toast(e.message));
    };
  }

  // frontend/src/modules/settings.js
  function gateHref(u, rid) {
    const base = typeof window !== "undefined" && window.__AGY_BASE__ || "";
    let href = base + "/static/oauth-gate.html?u=" + encodeURIComponent(u || "") + "&rid=" + encodeURIComponent(rid || 0);
    let tok = "";
    try {
      tok = getToken() || "";
    } catch (e) {
    }
    if (tok) href += "#t=" + encodeURIComponent(tok);
    return href;
  }
  function openSettings() {
    const b = $("setBody");
    b.innerHTML = "";
    b.innerHTML += '<div><div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:6px"><span class="lbl2" style="margin:0">主题</span><button type="button" class="btn ghost sm" id="openThemeStudioFromSet" style="width:auto">打开主题调色板 · 传图取色</button></div><div class="themes" id="thBox"></div></div>';
    b.innerHTML += '<div><span class="lbl2">强调色</span><div class="swatches" id="acBox"></div></div>';
    b.innerHTML += '<div><div class="setrow"><div><div class="k">字号</div><div class="v">当前 <span id="fsVal"></span> px</div></div><input type="range" id="fsRng" min="13" max="20" step="1"></div><div class="setrow"><div><div class="k">消息宽度</div><div class="v">当前 <span id="mwVal"></span>%</div></div><input type="range" id="mwRng" min="60" max="100" step="5"></div><div class="setrow"><div><div class="k">侧栏宽度</div><div class="v">当前 <span id="swVal"></span> px</div></div><input type="range" id="swRng" min="220" max="380" step="10"></div></div>';
    b.innerHTML += '<div><span class="lbl2">间距</span><div class="swatches" id="dnBox">' + ["compact", "normal", "loose"].map((d) => '<div class="btn sm" data-dn="' + d + '" style="flex:1">' + { compact: "紧凑", normal: "标准", loose: "宽松" }[d] + "</div>").join("") + "</div></div>";
    b.innerHTML += "<div>" + [
      ["showThinking", "显示思考过程"],
      ["showTools", "显示工具调用"],
      ["markdown", "Markdown + KaTeX 公式渲染"]
    ].map(([k, label]) => '<div class="setrow"><div class="k">' + label + '</div><div class="toggle" data-tg="' + k + '"></div></div>').join("") + '<div class="setrow"><div><div class="k">操作权限：常设授权</div><div class="v">所有模型及子代理免操作审批；保留日志、备份及环境硬限制。</div></div></div><div class="setrow"><div><div class="k">发送键</div><div class="v">Enter 或 Ctrl+Enter</div></div><div class="swatches" style="flex:0 0 auto"><div class="btn sm" data-sk="enter" style="width:auto">Enter</div><div class="btn sm" data-sk="ctrl" style="width:auto">Ctrl+↵</div></div></div></div><div style="background:var(--bg3);border:1px solid var(--line2);border-radius:12px;padding:11px 13px;display:flex;flex-direction:column;gap:8px"><div style="display:flex;align-items:center;justify-content:space-between;gap:8px"><span class="lbl2" style="margin:0;color:var(--ok)">🛡️ 全局中转隐私护盾（全中转站通用 · 零降智）</span><span style="font-size:11px;color:var(--dim2)">官方池直连不经过</span></div><div class="setrow"><div><div class="k">本机可逆替身护盾（默认开启）</div><div class="v">密钥/密码/Cookie/IP/邮箱/钱包/隐私词出站替换、流式还原，保缓存</div></div><div class="toggle" data-tg="privacyShield"></div></div><div class="setrow"><div><div class="k">不可信中转防偷钥匙 / 防预言机闸</div><div class="v">禁读 ~/.ssh、providers.json 等受保护文件（关闭后允许读写全部本地文件，保留 bash 禁调 agy --print）</div></div><div class="toggle" data-tg="privacyStrictTools"></div></div><div style="display:flex;flex-direction:column;gap:5px"><div style="font-size:12px;color:var(--dim)">自定义隐私词典（每行或逗号分隔：真实姓名、私人域名、项目代号、常用账号）</div><textarea class="inp2" id="pvWatchInp" rows="3" placeholder="例如：\nmy-private-domain.xyz\n张三\n内部项目代号" style="width:100%;resize:vertical;font-size:12px;line-height:1.5">' + esc((Array.isArray(CFG.privacyWatchlist) ? CFG.privacyWatchlist : []).join("\n")) + '</textarea><div style="display:flex;justify-content:space-between;align-items:center;gap:8px"><span style="font-size:11px;color:var(--dim2)">同会话+同中转固定映射，跨中转独立盐防关联</span><button class="btn sm" id="pvWatchSave" style="width:auto">保存隐私词典</button></div></div></div>';
    const authOpts = store.AUTH_METHODS.length ? store.AUTH_METHODS : [
      { id: "oauth-personal", name: "Log in with Google" },
      { id: "oauth-business", name: "Log in with Gemini Enterprise" },
      { id: "gemini-api-key", name: "Gemini API key" },
      { id: "agent-platform", name: "Gemini Enterprise Agent Platform" }
    ];
    const curEmail = store.ACCT_INFO && store.ACCT_INFO.email || "";
    const hasAuthFlow = Boolean(store.ACCT_INFO && store.ACCT_INFO.loginActive);
    const loginErr = !hasAuthFlow && store.ACCT_INFO && store.ACCT_INFO.loginError ? store.ACCT_INFO.loginError : "";
    const runTag = store.ACCT_INFO && store.ACCT_INFO.loginRunId ? " · 会话 #" + store.ACCT_INFO.loginRunId : "";
    b.insertAdjacentHTML(
      "afterbegin",
      '<div style="background:var(--bg3);border:1px solid var(--line2);border-radius:12px;padding:12px 13px;display:flex;flex-direction:column;gap:10px"><div style="display:flex;align-items:center;gap:11px"><div id="avPrev">' + avatarHtml(true, 48) + '</div><div style="flex:1;min-width:0"><div style="font-weight:700;font-size:14px">' + esc((CFG.userName || "你").trim() || "我的账号") + '</div><div style="font-size:12px;color:var(--acc);margin-top:2px;word-break:break-all">' + (curEmail ? "📧 " + esc(curEmail) : '<span style="color:var(--dim2)">未检测到已登录邮箱</span>') + '</div><div style="font-size:11.5px;color:var(--dim2);margin-top:2px">' + esc(store.TIER && store.TIER.name ? "当前档位：" + store.TIER.name : "Antigravity 账户") + (store.ACCT_INFO && store.ACCT_INFO.projectId ? " · 项目 " + esc(store.ACCT_INFO.projectId) : "") + (CFG.userNote ? " · " + esc(CFG.userNote) : "") + "</div></div>" + (store.TIER && store.TIER.upgradeUri ? '<a href="' + esc(store.TIER.upgradeUri) + '" target="_blank" style="font-size:12px;color:var(--acc);text-decoration:none;flex:0 0 auto">升级 →</a>' : "") + '</div><div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center"><button class="btn sm" id="avUpBtn" style="width:auto">📷 上传头像</button><button class="btn ghost sm" id="avClrBtn" style="width:auto">重置</button>' + ["😎", "🚀", "🐱", "🦊", "✨"].map(
        (em) => '<button class="btn ghost sm av-em" data-em="' + em + '" style="width:auto;padding:4px 8px">' + em + "</button>"
      ).join("") + '</div><div style="display:flex;gap:6px"><input class="inp2" id="profName" placeholder="显示昵称（如：你的名字）" value="' + esc(CFG.userName || "") + '" style="flex:1"><input class="inp2" id="profNote" placeholder="备注（可选）" value="' + esc(CFG.userNote || "") + '" style="flex:1.2"><button class="btn sm" id="profSave" style="width:auto">保存</button></div><div id="setVfySlot"></div><div id="agySlotsCard" style="border-top:1px solid var(--line);padding-top:9px;display:flex;flex-direction:column;gap:8px"><button type="button" class="btn sm" id="openAccountCenterFromSet" style="width:100%;background:var(--acc);border-color:var(--acc);color:#061322;font-weight:700">🛡️ 打开统一账号与配额中心 v2（后台零打断绑号 · 推荐切号 · 审计与金库）→</button><div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap"><span class="lbl2" style="margin:0;color:var(--acc)">🛡️ 独立指纹槽位与国家硬锁（防跨国封号）</span><span id="slotMetaBadge" style="font-size:11px;color:var(--dim2)">' + esc((store.ACCT_INFO && store.ACCT_INFO.regionLabel || "加载中…") + (store.ACCT_INFO && store.ACCT_INFO.installationIdShort ? " · 指纹 " + store.ACCT_INFO.installationIdShort : "")) + '</span></div><div id="slotDangerBanner" style="display:none;background:rgba(239,68,68,.18);border:2px solid #ef4444;color:#fecaca;border-radius:10px;padding:10px 12px;font-size:12.5px;font-weight:600;line-height:1.55;box-shadow:0 0 0 3px rgba(239,68,68,.18)"></div><div id="agySlotsList" style="display:flex;flex-direction:column;gap:6px"></div><div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap"><span style="font-size:11px;color:var(--dim2);line-height:1.45;flex:1;min-width:180px">每个槽位<strong>永久硬锁单一国家 IP</strong>（2 个仅限🇺🇸美国 + 2 个仅限🇯🇵日本）与独立设备指纹 <code>installation_id</code>。若选错国家或异国代理离线，系统会直接<strong>红色强警报阻断</strong>，绝不静默串国！</span><button class="btn ghost sm" id="slotAddBtn" style="width:auto">+ 新增槽位</button></div></div><div style="border-top:1px solid var(--line);padding-top:9px;display:flex;flex-direction:column;gap:8px"><span class="lbl2" style="margin:0">当前槽位 Google 登录管理（agy acp --login）</span><div style="display:flex;gap:6px;flex-wrap:wrap"><button class="btn sm" id="acctSwitchBtn" style="flex:1;min-width:150px">🔄 更换当前槽位账号</button><button class="btn ghost sm" id="acctLogoutBtn" style="width:auto;color:var(--err);border-color:var(--err)">退出登录</button></div><div style="display:flex;gap:6px;flex-wrap:wrap"><select id="authMethSel" class="inp2" style="flex:1;min-width:160px">' + authOpts.map((m) => '<option value="' + esc(m.id) + '">' + esc(m.name || m.id) + "</option>").join("") + '</select><button class="btn ghost sm" id="acctAuthBtn" style="width:auto">🔑 重新登录</button></div><a href="' + esc(gateHref("", 0)) + '" target="_blank" rel="noopener" class="btn sm" style="display:block;text-align:center;text-decoration:none;background:var(--acc);border-color:var(--acc);color:#fff">🪟 独立登录页 · 换号 / 账号已满 8 个用这里 →</a><div style="font-size:11.5px;color:var(--dim2);line-height:1.5">独立页面，可把链接复制到无痕/私密窗口打开；页里没有现成链接时会自动向面板申请一条新的，不受本机已满的 Google 账号列表影响。</div>' + (loginErr ? '<div style="background:rgba(255,95,109,.1);border:1px solid var(--err);border-radius:10px;padding:9px 11px;font-size:12px;display:flex;flex-direction:column;gap:7px"><div style="color:var(--err);line-height:1.5">⚠️ 上次登录未成功：' + esc(loginErr) + '</div><button class="btn sm" id="acctRetryBtn" style="width:auto;align-self:flex-start">🔄 重新生成新的 Google 登录链接</button></div>' : "") + '<div id="authUrlBox" style="display:' + (hasAuthFlow ? "flex" : "none") + ';flex-direction:column;gap:8px;background:var(--bg);border:1px solid var(--acc);border-radius:10px;padding:10px 11px;font-size:12px"><div style="font-weight:600;color:var(--acc)">Google 授权码登录（3 步完成，不会自动跳回' + esc(runTag) + "）</div>" + (store.ACCT_INFO && store.ACCT_INFO.authUrl ? '<div style="display:flex;gap:6px;flex-wrap:wrap"><a href="' + esc(store.ACCT_INFO.authUrl) + '" target="_blank" rel="noopener" class="btn sm" style="flex:1;text-align:center;text-decoration:none">① 打开 Google 选择账号登录 →</a><button class="btn ghost sm" id="oauthCopyBtn" style="width:auto">📋 复制链接</button><button class="btn ghost sm" id="oauthCancelBtn" style="width:auto">取消</button></div><a href="' + esc(gateHref(store.ACCT_INFO.authUrl, store.ACCT_INFO.loginRunId)) + '" target="_blank" rel="noopener" class="btn sm" style="display:block;text-align:center;text-decoration:none;background:var(--acc);border-color:var(--acc);color:#fff">🪟 独立登录页 · 账号列表已满/换号用这个 →</a>' : '<div style="display:flex;justify-content:space-between;align-items:center;gap:6px"><span style="color:var(--dim2)">⏳ 正在向 Google 获取登录链接，请稍候…</span><button class="btn ghost sm" id="oauthCancelBtn" style="width:auto">取消</button></div>') + '<div style="font-size:11.5px;color:var(--dim2);line-height:1.6"><b>①</b> 点上方蓝色按钮打开 Google 页面（每次点「切换」都会作废旧链接，务必用本次新链接），选择新账号并点「允许」。<br><b>⚠️</b> 如果 Google 账号选择页已经列满 8 个账号、加不进新号：<b>不要在这里硬点</b>，改点上面的「🪟 独立登录页」，在无痕/私密窗口里完成换号（那边是全新的空账号列表）。<br><b>②</b> 授权后 Google 会显示一串 <code>4/0A...</code> 授权码，点页面上的黑色 <b>「复制到剪贴板」</b>。<br><b>③</b> 回到这里把授权码粘贴到下方输入框，点 <b>「确认登录」</b>（无需等待自动跳转）。</div><div style="display:flex;gap:6px;flex-wrap:wrap"><input class="inp2" id="oauthCbInp" placeholder="③ 粘贴 4/0A... 授权码（或完整回调网址）" style="flex:1;min-width:180px"><button class="btn ghost sm" id="oauthPasteBtn" style="width:auto">📋 粘贴并登录</button><button class="btn sm" id="oauthCbBtn" style="width:auto">确认登录</button></div><div id="oauthPollStat" style="font-size:11.5px;color:var(--dim2)">' + (store.ACCT_INFO && store.ACCT_INFO.authUrl ? "👉 复制授权码后粘贴到上面并点「确认登录」即可完成换号。" : store.ACCT_INFO && store.ACCT_INFO.loginActive ? "⏳ 正在获取官方登录链接…" : "") + '</div></div><div style="font-size:11px;color:var(--dim2);line-height:1.5">提示：官方 <code>agy acp --login</code> 采用一次性授权码模式；若授权码提交报错，重新点「🔄 切换 Google 账号」生成新链接再授权即可。</div></div></div>'
    );
    b.insertAdjacentHTML(
      "beforeend",
      '<div><span class="lbl2">运行时（改后需重启 ACP）</span><div class="setrow"><div><div class="k">沙箱模式</div><div class="v">限制终端命令范围</div></div><div class="toggle' + (store.RT.sandbox ? " on" : "") + '" id="sbTg"></div></div><div class="setrow"><div><div class="k">Effort</div><div class="v">推理强度，留空用默认</div></div><select id="efSel" class="inp2" style="width:auto">' + ["", "low", "medium", "high", "xhigh", "max"].map((v) => '<option value="' + v + '"' + (store.RT.effort === v ? " selected" : "") + ">" + (v || "默认") + "</option>").join("") + '</select></div><div style="margin-top:8px"><span class="lbl2">附加工作目录</span><div id="adList" style="display:flex;flex-direction:column;gap:5px;margin-bottom:6px"></div><div style="display:flex;gap:6px"><input class="inp2" id="adInp" placeholder="/root/Documents"><button class="btn sm" id="adAdd" style="width:auto">加</button></div></div><div style="display:flex;gap:6px;margin-top:9px"><button class="btn sm" id="rtSave" style="flex:1">保存并重启 ACP</button><button class="btn ghost sm" id="webReloadBtn" style="width:auto">重启 Web 服务</button></div><div style="font-size:11px;color:var(--dim2);margin-top:6px;text-align:right">WebUI 版本：2026.11.24-r18 / 2026.11.25-r19（DSHA 防掉模型 + 思考防丢抢救 + 双端实时全同步）</div></div><div id="peerSyncCard" style="background:var(--bg3);border:1px solid var(--line2);border-radius:12px;padding:11px 13px;display:flex;flex-direction:column;gap:8px;margin-top:10px"><div style="display:flex;align-items:center;justify-content:space-between;gap:8px"><span class="lbl2" style="margin:0;color:var(--acc)">🔄 双端实时全同步（平板 ⇄ VPS）</span><span id="syncStatBadge" style="font-size:11px;color:var(--dim2)">加载中…</span></div><div style="font-size:11.5px;color:var(--dim2);line-height:1.5">聊天、思考过程、上传附件、共享记忆与工作区文档自动双向增量同步（排除密钥、日志、node_modules 与运行中服务源码）。</div><div class="setrow"><div><div class="k">开启实时全同步</div><div class="v">每 3 秒自动同步聊天与记忆</div></div><div class="toggle" id="syncEnTg"></div></div><div class="setrow"><div><div class="k">同步工作区文件</div><div class="v">冲突自动保留副本，绝不静默覆盖</div></div><div class="toggle" id="syncFilesTg"></div></div><input class="inp2" id="syncUrlInp" placeholder="远端 VPS 地址，如 https://workbench.example.com"><input class="inp2" id="syncTokInp" type="password" placeholder="远端 VPS Token（留空保持不变）"><input class="inp2" id="syncWsInp" placeholder="本机工作区同步目录"><div id="syncDetailLine" style="font-size:11px;color:var(--dim2)"></div><div style="display:flex;gap:6px"><button class="btn sm" id="syncSaveBtn" style="flex:1">保存同步设置</button><button class="btn ghost sm" id="syncNowBtn" style="width:auto">🔄 立即同步</button></div></div>'
    );
    window.__AGY_HOOKS__.emitSettings(b);
    const openAcBtn = $("openAccountCenterFromSet");
    if (openAcBtn) openAcBtn.onclick = () => {
      if ($("setPanel")) $("setPanel").classList.remove("on");
      if (typeof window.openAccountCenter === "function") window.openAccountCenter();
    };
    (async () => {
      try {
        const sr = await fetch("/api/sync/status", { headers: hdrs() });
        const sj = await sr.json();
        if (!sj || !sj.ok) return;
        const sc = sj.config || {}, ss = sj.stats || {};
        const enTg = $("syncEnTg"), fTg = $("syncFilesTg");
        if (enTg) {
          enTg.classList.toggle("on", !!sc.enabled);
          enTg.onclick = () => enTg.classList.toggle("on");
        }
        if (fTg) {
          fTg.classList.toggle("on", sc.syncFiles !== false);
          fTg.onclick = () => fTg.classList.toggle("on");
        }
        if ($("syncUrlInp")) $("syncUrlInp").value = sc.peerUrl || "";
        if ($("syncWsInp")) $("syncWsInp").value = sc.workspaceRoot || "";
        if ($("syncTokInp") && sc.hasToken) $("syncTokInp").placeholder = "已保存远端 Token（留空不变，填入则更新）";
        const badge = $("syncStatBadge");
        if (badge) {
          const ago = ss.lastSyncAt ? Math.max(0, Math.round(Date.now() / 1e3 - ss.lastSyncAt)) + "s 前" : "未同步";
          badge.textContent = !sc.enabled ? "未启用（可作为被同步中心）" : ss.state === "error" ? "⚠️ " + (ss.lastError || "失败").slice(0, 28) : "✅ " + ago + " · " + (ss.lastDurationMs || 0) + "ms";
          badge.style.color = ss.state === "error" ? "var(--err)" : sc.enabled ? "var(--ok)" : "var(--dim2)";
        }
        const det = $("syncDetailLine");
        if (det) {
          det.textContent = "会话 " + (ss.sessionsSynced || 0) + " · 推/拉消息 " + (ss.msgsPushed || 0) + "/" + (ss.msgsPulled || 0) + " · 工作区文件 " + (ss.workspaceFiles || 0) + "（推/拉 " + (ss.filesPushed || 0) + "/" + (ss.filesPulled || 0) + (ss.conflicts ? " · 冲突副本 " + ss.conflicts : "") + "）";
        }
        const svBtn = $("syncSaveBtn");
        if (svBtn) {
          svBtn.onclick = async () => {
            svBtn.disabled = true;
            try {
              const r2 = await fetch("/api/sync/config", { method: "POST", headers: hdrs(), body: JSON.stringify({
                enabled: enTg ? enTg.classList.contains("on") : false,
                syncFiles: fTg ? fTg.classList.contains("on") : true,
                peerUrl: ($("syncUrlInp") && $("syncUrlInp").value || "").trim(),
                peerToken: ($("syncTokInp") && $("syncTokInp").value || "").trim(),
                workspaceRoot: ($("syncWsInp") && $("syncWsInp").value || "").trim()
              }) });
              const j2 = await r2.json();
              if (!r2.ok || j2.error) throw new Error(j2.error || "HTTP " + r2.status);
              toast("✅ 双端同步设置已保存");
              openSettings();
            } catch (e) {
              toast("保存失败：" + e.message);
            } finally {
              svBtn.disabled = false;
            }
          };
        }
        const nwBtn = $("syncNowBtn");
        if (nwBtn) {
          nwBtn.onclick = async () => {
            nwBtn.disabled = true;
            nwBtn.textContent = "同步中…";
            try {
              const r2 = await fetch("/api/sync/now", { method: "POST", headers: hdrs(), body: JSON.stringify({ includeFiles: true }) });
              const j2 = await r2.json();
              if (!r2.ok || !j2.ok) throw new Error(j2.error || "HTTP " + r2.status);
              const f = j2.files || {};
              toast("✅ 同步完成：消息 +" + (j2.msgsPushed || 0) + "/-" + (j2.msgsPulled || 0) + " · 文件 +" + (f.pushed || 0) + "/-" + (f.pulled || 0));
              refreshSessions();
              openSettings();
            } catch (e) {
              toast("同步失败：" + e.message);
            } finally {
              nwBtn.disabled = false;
              nwBtn.textContent = "🔄 立即同步";
            }
          };
        }
      } catch (_) {
      }
    })();
    const thLevel = store.CONFIG.find((c) => c.id === "thought_level");
    if (thLevel) {
      b.insertAdjacentHTML(
        "beforeend",
        '<div><span class="lbl2">思考等级（' + esc(thLevel.name) + '）</span><div class="seg" id="tlBox"></div></div>'
      );
      const tl = $("tlBox");
      (thLevel.options || []).forEach((o) => {
        const d = document.createElement("div");
        d.className = "o" + (thLevel.current === o.value ? " on" : "");
        d.textContent = o.name;
        d.onclick = async () => {
          await setConfig("thought_level", o.value);
          openSettings();
        };
        tl.appendChild(d);
      });
    }
    if (store.MODES.length) {
      b.insertAdjacentHTML(
        "beforeend",
        '<div><span class="lbl2">执行模式</span><div class="seg" id="mdBox"></div><div style="font-size:11.5px;color:var(--dim2);margin-top:5px" id="mdDesc"></div></div>'
      );
      const md2 = $("mdBox");
      store.MODES.forEach((m) => {
        const d = document.createElement("div");
        d.className = "o" + (curMode() === m.id ? " on" : "");
        d.textContent = m.name;
        d.onclick = async () => {
          await setConfig("mode", m.id);
          openSettings();
        };
        md2.appendChild(d);
      });
      const cm = store.MODES.find((m) => m.id === curMode());
      $("mdDesc").textContent = cm ? cm.description || "" : "";
    }
    b.insertAdjacentHTML(
      "beforeend",
      '<div><span class="lbl2">MCP 服务器</span><div id="mcpBox" style="display:flex;flex-direction:column;gap:6px"></div><div style="display:flex;gap:6px;margin-top:7px"><input class="inp2" id="mcpName" placeholder="名称" style="flex:0 0 90px"><input class="inp2" id="mcpTarget" placeholder="命令或 URL" style="flex:1"><button class="btn sm" id="mcpAdd" style="width:auto">添加</button></div></div>'
    );
    const mbox = $("mcpBox");
    if (!store.MCP.length) {
      mbox.innerHTML = '<div style="font-size:12px;color:var(--dim2)">还没配置</div>';
    }
    store.MCP.forEach((m) => {
      const d = document.createElement("div");
      d.className = "mcpitem";
      d.innerHTML = '<span class="nm" title="' + esc(m.cmd || "") + '">' + esc(m.name) + '</span><span class="tg' + (m.status === "enabled" ? " on" : "") + '">' + esc(m.status) + '</span><span class="rm">✕</span>';
      d.querySelector(".tg").onclick = async () => {
        await mcpOp(m.status === "enabled" ? "disable" : "enable", m.name);
      };
      d.querySelector(".rm").onclick = async () => {
        if (confirm("删除 MCP「" + m.name + "」？")) await mcpOp("remove", m.name);
      };
      mbox.appendChild(d);
    });
    $("mcpAdd").onclick = async () => {
      const n = $("mcpName").value.trim(), t = $("mcpTarget").value.trim();
      if (!n || !t) {
        toast("需要名称和命令");
        return;
      }
      await mcpOp("add", n, t);
    };
    b.insertAdjacentHTML(
      "beforeend",
      '<div><span class="lbl2">插件</span><div id="plBox" style="display:flex;flex-direction:column;gap:6px"></div><div style="display:flex;gap:6px;margin-top:7px"><input class="inp2" id="plName" placeholder="插件名@市场" style="flex:1"><button class="btn sm" id="plAdd" style="width:auto">安装</button></div></div>'
    );
    const pbox = $("plBox");
    if (!store.PLUGINS.length) {
      pbox.innerHTML = '<div style="font-size:12px;color:var(--dim2)">还没装插件</div>';
    }
    store.PLUGINS.forEach((pl) => {
      const d = document.createElement("div");
      d.className = "mcpitem";
      d.innerHTML = '<span class="nm" title="' + esc(pl.components || "") + '">' + esc(pl.name) + '</span><span style="font-size:10.5px;color:var(--dim2)">' + esc(pl.components || "") + '</span><span class="tg' + (pl.status === "enabled" ? " on" : "") + '">' + esc(pl.status) + '</span><span class="rm">✕</span>';
      d.querySelector(".tg").onclick = async () => {
        await pluginOp(pl.status === "enabled" ? "disable" : "enable", pl.name);
      };
      d.querySelector(".rm").onclick = async () => {
        if (confirm("卸载插件「" + pl.name + "」？")) await pluginOp("uninstall", pl.name);
      };
      pbox.appendChild(d);
    });
    $("plAdd").onclick = async () => {
      const n = $("plName").value.trim();
      if (!n) {
        toast("需要插件名");
        return;
      }
      await pluginOp("install", n);
    };
    mountThemeControls($("thBox"), $("acBox"), openSettings);
    if ($("openThemeStudioFromSet")) {
      $("openThemeStudioFromSet").onclick = () => {
        $("setPanel").classList.remove("on");
        openThemeStudio();
      };
    }
    $("fsRng").value = CFG.fontSize;
    $("fsVal").textContent = CFG.fontSize;
    $("fsRng").oninput = (e) => {
      CFG.fontSize = +e.target.value;
      $("fsVal").textContent = CFG.fontSize;
      applyCfg();
    };
    $("fsRng").onchange = saveCfg;
    $("mwRng").value = CFG.msgWidth;
    $("mwVal").textContent = CFG.msgWidth;
    $("mwRng").oninput = (e) => {
      CFG.msgWidth = +e.target.value;
      $("mwVal").textContent = CFG.msgWidth;
      applyCfg();
    };
    $("mwRng").onchange = saveCfg;
    $("swRng").value = CFG.sidebarWidth;
    $("swVal").textContent = CFG.sidebarWidth;
    $("swRng").oninput = (e) => {
      CFG.sidebarWidth = +e.target.value;
      $("swVal").textContent = CFG.sidebarWidth;
      applyCfg();
    };
    $("swRng").onchange = saveCfg;
    b.querySelectorAll("[data-dn]").forEach((el) => {
      el.style.borderColor = CFG.density === el.dataset.dn ? "var(--acc)" : "";
      el.onclick = () => {
        CFG.density = el.dataset.dn;
        saveCfg();
        openSettings();
      };
    });
    b.querySelectorAll("[data-tg]").forEach((el) => {
      el.classList.toggle("on", !!CFG[el.dataset.tg]);
      el.onclick = () => {
        CFG[el.dataset.tg] = !CFG[el.dataset.tg];
        el.classList.toggle("on", CFG[el.dataset.tg]);
        saveCfg();
      };
    });
    const pvSaveBtn = $("pvWatchSave");
    if (pvSaveBtn) {
      pvSaveBtn.onclick = async () => {
        const raw = $("pvWatchInp") && $("pvWatchInp").value || "";
        const list = raw.split(/[\n,;，；]+/).map((s) => s.trim()).filter((s) => s.length >= 2);
        CFG.privacyWatchlist = Array.from(new Set(list));
        await saveCfg();
        toast("已保存 " + CFG.privacyWatchlist.length + " 条自定义隐私词");
      };
    }
    b.querySelectorAll("[data-sk]").forEach((el) => {
      el.style.borderColor = CFG.sendKey === el.dataset.sk ? "var(--acc)" : "";
      el.onclick = () => {
        CFG.sendKey = el.dataset.sk;
        saveCfg();
        openSettings();
      };
    });
    const adList = $("adList");
    const renderAd = () => {
      adList.innerHTML = "";
      if (!store.RT.addDirs.length) {
        adList.innerHTML = '<div style="font-size:11.5px;color:var(--dim2)">只有主工作目录</div>';
      }
      store.RT.addDirs.forEach((d, i) => {
        const el = document.createElement("div");
        el.className = "mcpitem";
        el.innerHTML = '<span class="nm">' + esc(d) + '</span><span class="rm">✕</span>';
        el.querySelector(".rm").onclick = () => {
          store.RT.addDirs.splice(i, 1);
          renderAd();
        };
        adList.appendChild(el);
      });
    };
    renderAd();
    $("adAdd").onclick = () => {
      const v = $("adInp").value.trim();
      if (!v) return;
      store.RT.addDirs.push(v);
      $("adInp").value = "";
      renderAd();
    };
    $("sbTg").onclick = () => {
      store.RT.sandbox = !store.RT.sandbox;
      $("sbTg").classList.toggle("on", store.RT.sandbox);
    };
    $("efSel").onchange = (e) => {
      store.RT.effort = e.target.value;
    };
    $("rtSave").onclick = async () => {
      toast("正在重启 ACP…");
      try {
        const r = await fetch("/api/runtime", {
          method: "POST",
          headers: hdrs(),
          body: JSON.stringify({ runtime: store.RT, restart: true })
        });
        const c = await r.json();
        if (c.ok) {
          toast(c.ready ? "ACP 已重启" : "ACP 重启失败");
          if (c.ready) {
            const br = await fetch("/api/bootstrap", { headers: hdrs() });
            const bc = await br.json();
            store.CONFIG = bc.config || store.CONFIG;
            store.MODES = (bc.modes || {}).availableModes || store.MODES;
            store.TIER = bc.tier || store.TIER;
            store.AUTH_METHODS = bc.authMethods || store.AUTH_METHODS;
            store.ACCT_INFO = bc.account || store.ACCT_INFO;
            store.MCP = bc.mcp || store.MCP;
            store.PLUGINS = bc.plugins || store.PLUGINS;
            fillModels(bc.models);
            renderModeBadge();
            renderAcctCard();
          }
          openSettings();
        } else toast("保存失败");
      } catch (e) {
        toast("保存失败：" + e.message);
      }
    };
    $("avUpBtn").onclick = () => {
      $("avatarInput").value = "";
      $("avatarInput").click();
    };
    $("avClrBtn").onclick = async () => {
      CFG.userAvatar = "";
      await saveCfg();
      toast("已恢复默认头像");
      openSettings();
    };
    b.querySelectorAll(".av-em").forEach((btn) => {
      btn.onclick = async () => {
        CFG.userAvatar = btn.dataset.em;
        await saveCfg();
        toast("已更换头像");
        openSettings();
      };
    });
    $("profSave").onclick = async () => {
      CFG.userName = $("profName").value.trim() || "你";
      CFG.userNote = $("profNote").value.trim();
      await saveCfg();
      toast("资料已保存");
      openSettings();
    };
    mountAccountSlotsAndLogin({ onRefreshSettings: openSettings });
    $("webReloadBtn").onclick = async () => {
      const button = $("webReloadBtn");
      await triggerSafeWebReload(button, { defaultLabel: "重启 Web 服务" });
    };
    $("setPanel").classList.add("on");
  }
  async function mcpOp(action, name, target) {
    try {
      const r = await fetch("/api/mcp", {
        method: "POST",
        headers: hdrs(),
        body: JSON.stringify({ action, name, target })
      });
      const c = await r.json();
      store.MCP = c.mcp || store.MCP;
      toast(c.ok ? "已" + ({ add: "添加", remove: "删除", enable: "启用", disable: "停用" }[action] || action) : "失败：" + (c.message || "").slice(0, 80));
      openSettings();
    } catch (e) {
      toast("操作失败");
    }
  }
  async function pluginOp(action, name) {
    toast("正在处理，可能要几十秒…");
    try {
      const r = await fetch("/api/plugins", {
        method: "POST",
        headers: hdrs(),
        body: JSON.stringify({ action, name })
      });
      const c = await r.json();
      store.PLUGINS = c.plugins || store.PLUGINS;
      toast(c.ok ? "完成" : "失败：" + (c.message || "").slice(0, 90));
      openSettings();
    } catch (e) {
      toast("操作失败");
    }
  }
  var _settingsInit = false;
  function initSettings() {
    if (_settingsInit) return;
    _settingsInit = true;
    $("settingsBtn").onclick = openSettings;
    $("acctCard").onclick = openSettings;
    $("avatarInput").onchange = async (e) => {
      const f = e.target.files && e.target.files[0];
      if (!f) return;
      try {
        const prep = await prepareImageForUpload(f, { maxSide: 512, quality: 0.85, force: true });
        const ext = (prep.name.split(".").pop() || "jpg").replace(/[^a-zA-Z0-9]/g, "") || "jpg";
        const c = await uploadRawBinary(prep.blob, "avatar_" + Date.now() + "." + ext);
        const canonical = normalizeCanonicalUploadPath(c.canonicalPath || c.url || "");
        await patchCfg({ userAvatar: canonical });
        toast("头像已更新");
        if ($("setPanel").classList.contains("on")) openSettings();
      } catch (err) {
        toast("头像上传失败：" + err.message);
      }
    };
  }

  // frontend/src/modules/account-center.js
  var _dialog = null;
  var _styleInjected = false;
  var _state = {
    tab: "slots",
    // 'slots' | 'audit' | 'policy'
    view: "grid",
    // 'grid' | 'list'
    countryFilter: "ALL",
    // 'ALL' | 'US' | 'JP'
    sortBy: "default",
    // 'default' | 'gemini' | 'claude'
    openMenuSlotId: "",
    // slotId whose '...' popover menu is open
    maskEmails: false,
    maskInitialized: false,
    auditOnlyErrors: false,
    slotsInfo: null,
    quotaSnap: null,
    activeFlows: {},
    auditEntries: [],
    busy: false,
    subModal: null
    // { type: 'login'|'recommend'|'import_token'|'create'|'active_guard', ... }
  };
  var _pollTimer2 = null;
  var _countdownTimer = null;
  function gateUrlFor(authUrl, runId, slotId) {
    const base = typeof window !== "undefined" && window.__AGY_BASE__ || "";
    let href = base + "/static/oauth-gate.html?u=" + encodeURIComponent(authUrl || "") + "&rid=" + encodeURIComponent(runId || 0) + (slotId ? "&slot=" + encodeURIComponent(slotId) : "");
    let tok = "";
    try {
      tok = getToken() || "";
    } catch (_) {
    }
    if (tok) href += "#t=" + encodeURIComponent(tok);
    return href;
  }
  async function apiJson(url, options = {}) {
    const r = await fetch(url, {
      ...options,
      headers: { ...hdrs(), ...options.method ? { "Content-Type": "application/json" } : {} },
      cache: "no-store"
    });
    const d = await r.json().catch(() => ({}));
    return { ok: r.ok, status: r.status, data: d };
  }
  function fmtTime2(ts) {
    if (!ts) return "尚未查询";
    return new Date(ts * 1e3).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });
  }
  function fmtReset2(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "—";
    const diff = d.getTime() - Date.now();
    if (diff <= 0) return "已到重置点";
    const mins = Math.round(diff / 6e4);
    if (mins < 60) return mins + "m 后";
    const hrs = Math.floor(mins / 60);
    const rem = mins % 60;
    if (hrs < 24) return hrs + "h" + (rem ? rem + "m" : "") + " 后";
    return Math.floor(hrs / 24) + "d" + (hrs % 24 ? hrs % 24 + "h" : "") + " 后";
  }
  function fmtCountdown(sec) {
    const s = Math.max(0, Math.floor(Number(sec) || 0));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return String(m).padStart(2, "0") + ":" + String(r).padStart(2, "0");
  }
  function pctColor(p) {
    if (p === null || p === void 0) return "var(--dim2,#64748b)";
    if (p >= 50) return "var(--ok,#35d29a)";
    if (p >= 20) return "var(--warn,#ffb454)";
    return "var(--err,#ff6b81)";
  }
  function ringSvg(pct, label, resetSub, estimated, compact = false) {
    const valid = typeof pct === "number" && Number.isFinite(pct) && pct >= 0 && pct <= 100;
    const isZero = valid && pct <= 0.05;
    const col = valid ? pctColor(pct) : "var(--dim2,#64748b)";
    const trackCol = isZero ? "rgba(255,107,129,.35)" : "var(--line,#293645)";
    const textCol = isZero ? "var(--err,#ff6b81)" : "var(--txt,#e7eef7)";
    const dash = valid && pct > 0 ? (pct * 2.51327).toFixed(1) + " 251.327" : "0 252";
    const szCls = compact ? "ac-ring compact" : "ac-ring";
    return '<div class="' + szCls + '" title="' + esc(label + (resetSub ? " · " + resetSub : "")) + '"><svg viewBox="0 0 96 96" aria-hidden="true"><circle cx="48" cy="48" r="40" fill="none" stroke="' + trackCol + '" stroke-width="8"/><circle cx="48" cy="48" r="40" fill="none" stroke="' + col + '" stroke-width="8" stroke-linecap="round" ' + (estimated ? 'stroke-dasharray="6 4" ' : 'stroke-dasharray="' + dash + '" ') + 'transform="rotate(-90 48 48)"/><text x="48" y="54" text-anchor="middle" style="fill:' + textCol + '">' + (valid ? (estimated ? "≈" : "") + Math.round(pct) + "%" : "—") + '</text></svg><div class="ac-ring-lbl">' + esc(label) + '</div><div class="ac-ring-sub">' + esc(resetSub || "—") + "</div></div>";
  }
  function extractFourBuckets(quotas) {
    const list = Array.isArray(quotas) ? quotas : [];
    const isClaudeGrp = (q) => /claude|gpt|3p|third/i.test(String(q.group || ""));
    const isGeminiGrp = (q) => /gemini/i.test(String(q.group || "")) && !isClaudeGrp(q);
    const pickWin = (arr, kind) => arr.find((q) => {
      const w = String(q.window || "").toLowerCase();
      const l = String(q.label || "").toLowerCase();
      return kind === "5h" ? w === "5h" || /five|5.hour/i.test(l) : w === "weekly" || /week/i.test(l);
    });
    const gemArr = list.filter(isGeminiGrp);
    const cldArr = list.filter(isClaudeGrp);
    return {
      gem5h: bucketDisplay(pickWin(gemArr, "5h")),
      gemWk: bucketDisplay(pickWin(gemArr, "weekly")),
      cld5h: bucketDisplay(pickWin(cldArr, "5h")),
      cldWk: bucketDisplay(pickWin(cldArr, "weekly"))
    };
  }
  function renderFourRings(quotas, compact = false) {
    const b = extractFourBuckets(quotas);
    return '<div class="ac-rings-4' + (compact ? " compact" : "") + '">' + ringSvg(b.gem5h.pct, "Gemini 5h", b.gem5h.estimated ? "✨已重置" : b.gem5h.reset, b.gem5h.estimated, compact) + ringSvg(b.gemWk.pct, "Gemini 周", b.gemWk.estimated ? "✨已重置" : b.gemWk.reset, b.gemWk.estimated, compact) + ringSvg(b.cld5h.pct, "Claude 5h", b.cld5h.estimated ? "✨已重置" : b.cld5h.reset, b.cld5h.estimated, compact) + ringSvg(b.cldWk.pct, "Claude 周", b.cldWk.estimated ? "✨已重置" : b.cldWk.reset, b.cldWk.estimated, compact) + "</div>";
  }
  function slotSortScore(slot, kind) {
    const b = extractFourBuckets(slot.quotas);
    const five = kind === "claude" ? b.cld5h.pct : b.gem5h.pct;
    const wk = kind === "claude" ? b.cldWk.pct : b.gemWk.pct;
    if (five === null && wk === null) return -1;
    if (wk !== null && wk <= 5) return 0;
    return Math.min(five ?? wk, wk ?? five) * 100 + (wk ?? 0);
  }
  function bucketDisplay(b) {
    if (!b) return { pct: null, estimated: false, reset: "—" };
    if (b.estimatedReset && typeof b.estimatedPct === "number") {
      return { pct: b.estimatedPct, estimated: true, reset: "预计已重置" };
    }
    const p = typeof b.pct === "number" && Number.isFinite(b.pct) ? b.pct : null;
    return { pct: p, estimated: false, reset: fmtReset2(b.resetAt) };
  }
  function displayEmail(slot) {
    if (!slot || !slot.loggedIn) return "未绑定 Google 账号";
    if (_state.maskEmails) return slot.maskedEmail || slot.email || "已登录";
    return slot.email || "已登录";
  }
  function injectStyles() {
    if (_styleInjected) return;
    _styleInjected = true;
    const st = document.createElement("style");
    st.id = "accountCenterStyles";
    st.textContent = `
  #accountCenterDialog{width:min(1060px,calc(100vw - 24px));max-width:none;max-height:calc(100dvh - 28px);margin:auto;padding:0;border:1px solid var(--line2,#354555);border-radius:18px;background:var(--bg2,#111721);color:var(--txt,#e7eef7);box-shadow:0 24px 80px rgba(0,0,0,.65);font-family:inherit;font-size:14px;overflow:hidden;display:none;flex-direction:column}
  #accountCenterDialog[open]{display:flex}
  #accountCenterDialog::backdrop{background:rgba(4,9,16,.72);backdrop-filter:blur(4px)}
  #accountCenterDialog *{box-sizing:border-box}
  .ac-head{display:flex;align-items:center;gap:10px;padding:14px 18px;border-bottom:1px solid var(--line,#293645);background:var(--bg2,#111721);flex-wrap:wrap}
  .ac-head h2{margin:0;font-size:18px;font-weight:700;display:flex;align-items:center;gap:8px;flex:1;min-width:160px}
  .ac-head-actions{display:flex;align-items:center;gap:7px;flex-wrap:wrap}
  .ac-btn{font:inherit;font-size:12.5px;font-weight:600;min-height:36px;padding:6px 12px;border-radius:10px;border:1px solid var(--line2,#354555);background:var(--bg3,#1a2431);color:var(--txt,#e7eef7);cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:5px;transition:transform .12s ease,opacity .12s ease,border-color .15s ease;white-space:nowrap}
  .ac-btn:hover:not(:disabled){border-color:var(--acc,#4c9aff)}
  .ac-btn:active:not(:disabled){transform:scale(.97)}
  .ac-btn:disabled{opacity:.48;cursor:not-allowed}
  .ac-btn.primary{background:var(--acc,#4c9aff);border-color:var(--acc,#4c9aff);color:#061322}
  .ac-btn.ok{background:rgba(53,210,154,.16);border-color:rgba(53,210,154,.5);color:var(--ok,#35d29a)}
  .ac-btn.danger{background:rgba(239,68,68,.14);border-color:rgba(239,68,68,.45);color:#fca5a5}
  .ac-btn.sm{min-height:30px;padding:4px 9px;font-size:12px;border-radius:8px}
  .ac-scroll{flex:1;overflow:auto;padding:16px 18px 20px;display:flex;flex-direction:column;gap:14px;position:relative}
  .ac-hero-slim{background:linear-gradient(135deg,rgba(76,154,255,.10),rgba(53,210,154,.05));border:1px solid var(--line2,#354555);border-radius:12px;padding:9px 13px;display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;font-size:12.5px}
  .ac-hero-slim-left{display:flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:0;flex:1}
  .ac-hero-slim-right{display:flex;align-items:center;gap:7px;flex-wrap:wrap}
  .ac-pill.pro{background:rgba(245,158,11,.18);color:#fcd34d;border-color:rgba(245,158,11,.45)}
  .ac-pill.ultra{background:rgba(168,85,247,.20);color:#d8b4fe;border-color:rgba(168,85,247,.48)}
  .ac-menu-wrap{position:relative;margin-left:auto}
  .ac-menu-pop{position:absolute;right:0;bottom:calc(100% + 6px);min-width:148px;background:var(--bg2,#111721);border:1px solid var(--line2,#354555);border-radius:11px;padding:5px;box-shadow:0 12px 32px rgba(0,0,0,.6);z-index:15;display:flex;flex-direction:column;gap:3px}
  .ac-menu-item{font:inherit;font-size:12px;text-align:left;padding:7px 10px;border:none;border-radius:7px;background:transparent;color:var(--txt,#e7eef7);cursor:pointer;display:flex;align-items:center;gap:7px;white-space:nowrap}
  .ac-menu-item:hover{background:var(--bg3,#1a2431)}
  .ac-menu-item.danger{color:#fca5a5}
  .ac-rings-4{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;align-items:start}
  .ac-rings-4.compact{gap:6px;padding:4px 0}
  .ac-ring{width:68px;text-align:center;margin:0 auto}
  .ac-ring svg{width:64px;height:64px;display:block;margin:0 auto}
  .ac-ring text{font-size:21px;font-weight:700;fill:var(--txt,#e7eef7);font-variant-numeric:tabular-nums}
  .ac-ring-lbl{font-size:11px;font-weight:600;color:var(--txt,#e7eef7);margin-top:3px;white-space:nowrap}
  .ac-ring-sub{font-size:10px;color:var(--dim,#a0afc1);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .ac-ring.compact{width:100%;max-width:66px}
  .ac-ring.compact svg{width:54px;height:54px}
  .ac-ring.compact text{font-size:22px}
  .ac-ring.compact .ac-ring-lbl{font-size:10.5px}
  .ac-ring.compact .ac-ring-sub{font-size:9.5px}
  .ac-pill{display:inline-flex;align-items:center;gap:4px;font-size:11px;font-weight:700;padding:2px 8px;border-radius:999px;border:1px solid transparent}
  .ac-pill.us{background:rgba(59,130,246,.16);color:#93c5fd;border-color:rgba(59,130,246,.4)}
  .ac-pill.jp{background:rgba(244,63,94,.14);color:#fda4af;border-color:rgba(244,63,94,.38)}
  .ac-pill.ok{background:rgba(53,210,154,.15);color:var(--ok,#35d29a);border-color:rgba(53,210,154,.35)}
  .ac-pill.warn{background:rgba(255,180,84,.16);color:var(--warn,#ffb454);border-color:rgba(255,180,84,.38)}
  .ac-pill.err{background:rgba(239,68,68,.18);color:#fca5a5;border-color:rgba(239,68,68,.45)}
  .ac-pill.dim{background:var(--bg3,#1a2431);color:var(--dim,#a0afc1);border-color:var(--line,#293645)}
  .ac-danger-bar{background:rgba(239,68,68,.18);border:1.5px solid #ef4444;color:#fecaca;border-radius:12px;padding:10px 13px;font-size:12.5px;font-weight:600;line-height:1.5}
  .ac-tabs{display:flex;align-items:center;gap:6px;border-bottom:1px solid var(--line,#293645);padding-bottom:8px;flex-wrap:wrap}
  .ac-tab{font:inherit;font-size:13px;font-weight:600;padding:6px 12px;border-radius:9px;border:1px solid transparent;background:transparent;color:var(--dim,#a0afc1);cursor:pointer}
  .ac-tab.on{background:var(--bg3,#1a2431);color:var(--txt,#e7eef7);border-color:var(--line2,#354555)}
  .ac-toolbar{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
  .ac-filters{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
  .ac-select,.ac-input,.ac-textarea{font:inherit;font-size:12.5px;background:var(--bg,#0b1017);color:var(--txt,#e7eef7);border:1px solid var(--line2,#354555);border-radius:9px;padding:6px 10px}
  .ac-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}
  .ac-grid.list{grid-template-columns:1fr}
  .ac-card{background:var(--bg3,#1a2431);border:1px solid var(--line,#293645);border-radius:13px;padding:12px 13px;display:flex;flex-direction:column;gap:9px;min-width:0}
  .ac-card.active{border-color:var(--acc,#4c9aff);box-shadow:0 0 0 1px rgba(76,154,255,.25)}
  .ac-card.alert{border-color:#ef4444;background:rgba(239,68,68,.08)}
  .ac-card.disabled{opacity:.68}
  .ac-card.logging{border-color:var(--warn,#ffb454);box-shadow:0 0 0 1px rgba(255,180,84,.28)}
  .ac-card-head{display:flex;align-items:flex-start;justify-content:space-between;gap:6px}
  .ac-card-name{font-size:14px;font-weight:700;overflow-wrap:anywhere}
  .ac-card-email{font-size:12px;color:var(--acc,#4c9aff);overflow-wrap:anywhere}
  .ac-card-note{font-size:11.5px;color:var(--dim,#a0afc1);display:flex;align-items:center;gap:6px;flex-wrap:wrap}
  .ac-bar-row{display:flex;flex-direction:column;gap:4px}
  .ac-bar-top{display:flex;justify-content:space-between;font-size:11.5px;color:var(--dim,#a0afc1);font-variant-numeric:tabular-nums}
  .ac-bar-track{height:7px;border-radius:999px;background:var(--bg,#0b1017);overflow:hidden;border:1px solid var(--line,#293645)}
  .ac-bar-fill{height:100%;border-radius:999px;transition:width .25s ease}
  .ac-card-foot{display:flex;align-items:center;gap:6px;flex-wrap:wrap;padding-top:4px;border-top:1px solid var(--line,#293645)}
  .ac-audit-list{display:flex;flex-direction:column;gap:7px}
  .ac-audit-row{background:var(--bg3,#1a2431);border:1px solid var(--line,#293645);border-radius:10px;padding:9px 11px;display:flex;align-items:flex-start;justify-content:space-between;gap:10px;font-size:12.5px}
  .ac-policy-grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}
  .ac-panel{background:var(--bg3,#1a2431);border:1px solid var(--line,#293645);border-radius:13px;padding:14px;display:flex;flex-direction:column;gap:10px}
  .ac-panel h3{margin:0;font-size:14px}
  .ac-row{display:flex;align-items:center;justify-content:space-between;gap:10px;font-size:12.5px}
  .ac-sub-backdrop{position:fixed;inset:0;background:rgba(4,9,16,.72);display:flex;align-items:center;justify-content:center;z-index:20;padding:16px}
  .ac-sub-card{width:min(620px,100%);max-height:88dvh;overflow:auto;background:var(--bg2,#111721);border:1px solid var(--line2,#354555);border-radius:16px;padding:16px 18px;display:flex;flex-direction:column;gap:12px;box-shadow:0 20px 60px rgba(0,0,0,.7)}
  .ac-sub-head{display:flex;align-items:center;justify-content:space-between;gap:8px}
  .ac-sub-head h3{margin:0;font-size:16px}
  .ac-two-col{display:grid;grid-template-columns:1fr 1fr;gap:10px}
  .ac-step-box{background:var(--bg3,#1a2431);border:1px solid var(--line2,#354555);border-radius:12px;padding:11px 12px;display:flex;flex-direction:column;gap:8px;font-size:12.5px}
  @media(max-width:860px){.ac-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.ac-policy-grid,.ac-two-col{grid-template-columns:1fr}}
  @media(max-width:560px){#accountCenterDialog{width:calc(100vw - 12px);max-height:calc(100dvh - 12px);border-radius:14px}.ac-grid{grid-template-columns:1fr}.ac-head,.ac-scroll{padding:12px}}
  `;
    document.head.appendChild(st);
  }
  function stopTimers() {
    if (_pollTimer2) {
      clearInterval(_pollTimer2);
      _pollTimer2 = null;
    }
    if (_countdownTimer) {
      clearInterval(_countdownTimer);
      _countdownTimer = null;
    }
  }
  function startTimers() {
    stopTimers();
    _countdownTimer = setInterval(() => {
      if (!_dialog || !_dialog.open) return;
      let changed = false;
      for (const sid of Object.keys(_state.activeFlows || {})) {
        const f = _state.activeFlows[sid];
        if (f && f.active && f.expiresIn > 0) {
          f.expiresIn = Math.max(0, f.expiresIn - 1);
          changed = true;
        }
      }
      if (changed) {
        _dialog.querySelectorAll("[data-flow-cd]").forEach((el) => {
          const sid = el.getAttribute("data-flow-cd");
          const f = (_state.activeFlows || {})[sid];
          if (f) el.textContent = fmtCountdown(f.expiresIn);
        });
      }
    }, 1e3);
    _pollTimer2 = setInterval(async () => {
      if (!_dialog || !_dialog.open || document.hidden) return;
      const hasRefresh = Boolean(_state.quotaSnap && _state.quotaSnap.refreshing);
      const hasFlows = Object.keys(_state.activeFlows || {}).length > 0;
      if (hasRefresh || hasFlows) {
        await fetchAll({ quiet: true });
      }
    }, 2200);
  }
  async function fetchAll({ quiet = false } = {}) {
    try {
      const [slotsR, quotaR, loginR] = await Promise.all([
        apiJson("/api/account/slots"),
        apiJson("/api/quota/accounts"),
        apiJson("/api/account/login_status")
      ]);
      if (slotsR.ok && slotsR.data) {
        _state.slotsInfo = slotsR.data;
        store.ACCT_INFO.slotsInfo = slotsR.data;
        if (!_state.maskInitialized) {
          _state.maskEmails = Boolean(slotsR.data.maskEmailsDefault);
          _state.maskInitialized = true;
        }
      }
      if (quotaR.ok && quotaR.data) {
        _state.quotaSnap = quotaR.data;
        const groups = [...new Set((quotaR.data.slots || []).flatMap((s) => (s.quotas || []).map((q) => q.group)))];
        if (groups.length && !groups.includes(_state.group)) {
          _state.group = groups.find((g) => /gemini/i.test(g)) || groups[0];
        }
      }
      if (loginR.ok && loginR.data) {
        _state.activeFlows = loginR.data.activeFlows || {};
        if (_state.subModal && _state.subModal.type === "login") {
          const targetSid = _state.subModal.slotId;
          const lr2 = await apiJson("/api/account/login_status?slotId=" + encodeURIComponent(targetSid));
          if (lr2.ok && lr2.data) {
            _state.subModal.flow = lr2.data;
            if (lr2.data.done && !lr2.data.error && !_state.subModal.notifiedDone) {
              _state.subModal.notifiedDone = true;
              toast("✅ 槽位 " + targetSid + " 登录完成" + (lr2.data.email ? "：" + lr2.data.email : ""));
            }
          }
        }
      }
      if (_state.tab === "audit") {
        await fetchAudit();
      }
      render();
    } catch (e) {
      if (!quiet) toast("加载账号中心失败：" + e.message);
    }
  }
  async function fetchAudit() {
    const r = await apiJson("/api/account/audit?limit=200" + (_state.auditOnlyErrors ? "&errors=1" : ""));
    if (r.ok && r.data) _state.auditEntries = r.data.entries || [];
  }
  function mergeSlotRows() {
    const slots = _state.slotsInfo && _state.slotsInfo.slots || [];
    const qById = new Map((_state.quotaSnap && _state.quotaSnap.slots || []).map((x) => [x.id, x]));
    return slots.map((s) => {
      const q = qById.get(s.id) || {};
      return {
        ...s,
        quotas: q.quotas || [],
        quotaStatus: q.status || "unknown",
        quotaError: q.error || "",
        tier: q.tier || "",
        fetchedAt: q.fetchedAt || 0,
        stale: Boolean(q.stale),
        manualRetryAfter: q.manualRetryAfter || 0,
        estimatedAnyReset: Boolean(q.estimatedAnyReset),
        flow: (_state.activeFlows || {})[s.id] || null
      };
    });
  }
  async function doSwitchSlot(slotId, { force = false } = {}) {
    if (_state.busy) return;
    _state.busy = true;
    render();
    try {
      const { ok, status, data } = await apiJson("/api/account/slots/switch", {
        method: "POST",
        body: JSON.stringify({ slotId, force })
      });
      if (!ok) {
        if (status === 409 && data.code === "ACTIVE_WORK_GUARD") {
          _state.subModal = { type: "active_guard", slotId, activeRuns: data.activeRuns || 1, message: data.error };
          render();
          return;
        }
        toast("⚠️ " + (data.error || "切换失败 HTTP " + status));
        return;
      }
      _state.subModal = null;
      if (data.email !== void 0) store.ACCT_INFO.email = data.email || "";
      if (data.tier) store.TIER = data.tier;
      if (Array.isArray(data.models) && data.models.length) fillModels(data.models);
      if (data.slotsInfo) store.ACCT_INFO.slotsInfo = data.slotsInfo;
      renderAcctCard();
      toast("✅ 已切换至 " + (data.slotName || slotId) + (data.email ? "（" + data.email + "）" : ""));
      await fetchAll({ quiet: true });
    } finally {
      _state.busy = false;
      render();
    }
  }
  async function openLoginModal(slotId, { force = false, logoutFirst = false } = {}) {
    _state.subModal = { type: "login", slotId, loading: true, flow: null, notifiedDone: false };
    render();
    const { ok, data } = await apiJson("/api/account/auth", {
      method: "POST",
      body: JSON.stringify({ methodId: "oauth-personal", slotId, force, logoutFirst })
    });
    if (!ok) {
      _state.subModal = { type: "login", slotId, loading: false, flow: { error: data.error || "启动登录失败" } };
      render();
      return;
    }
    _state.subModal = { type: "login", slotId, loading: false, flow: data, notifiedDone: false };
    if (data.activeFlows) _state.activeFlows = data.activeFlows;
    render();
  }
  async function openRecommendModal(country = "") {
    _state.subModal = { type: "recommend", loading: true, country, data: null };
    render();
    const url = "/api/account/recommend" + (country ? "?country=" + encodeURIComponent(country) : "");
    const { ok, data } = await apiJson(url);
    _state.subModal = { type: "recommend", loading: false, country, data: ok ? data : { error: data.error || "推荐查询失败" } };
    render();
  }
  async function doRefreshQuota(slotId) {
    const { ok, data } = await apiJson("/api/quota/accounts/refresh", {
      method: "POST",
      body: JSON.stringify(slotId ? { slot: slotId } : {})
    });
    if (!ok) {
      toast("刷新失败：" + (data.error || "未知错误"));
      return;
    }
    _state.quotaSnap = data;
    toast(data.refreshing ? "⏳ 已开始手动只读查询额度（12s 单槽保护）…" : "暂无可刷新的账号或刚刷新过（3s 防抖）");
    render();
  }
  async function doProbeTunnel(slotId) {
    toast("⏳ 正在探测该槽位 Google 隧道…");
    const { ok, data } = await apiJson("/api/account/slots/probe_exit", {
      method: "POST",
      body: JSON.stringify({ slotId, force: true })
    });
    if (!ok) {
      toast("探测失败：" + (data.error || "未知错误"));
      return;
    }
    const p = data.probe || {};
    toast(p.ok ? "✅ Google 隧道正常（" + p.latencyMs + "ms）" : "🚨 " + (p.error || "隧道不可达"));
    await fetchAll({ quiet: true });
  }
  function renderTierPill(tier) {
    const t = String(tier || "").toUpperCase();
    if (t === "ULTRA") return '<span class="ac-pill ultra">ULTRA</span>';
    if (t === "PRO") return '<span class="ac-pill pro">PRO</span>';
    if (t === "FREE") return '<span class="ac-pill dim">FREE</span>';
    return "";
  }
  function renderHero(rows) {
    const act = rows.find((r) => r.active) || rows[0];
    if (!act) return "";
    const lockedC = act.lockedCountry || "US";
    const tp = act.tunnelProbe;
    const tunnelBadge = tp ? tp.ok ? '<span class="ac-pill ok">● 隧道 ' + tp.latencyMs + "ms</span>" : '<span class="ac-pill err">● 隧道异常</span>' : '<span class="ac-pill dim">○ 隧道未测</span>';
    let html = '<div class="ac-hero-slim"><div class="ac-hero-slim-left"><span class="ac-pill ok">● 当前</span><b>' + esc(act.name) + "</b>" + renderTierPill(act.tier) + '<span style="color:var(--acc);word-break:break-all">' + esc(displayEmail(act)) + '</span><span class="ac-pill ' + (lockedC === "JP" ? "jp" : "us") + '">🔒 ' + esc(act.lockedCountryLabel || lockedC) + "</span>" + tunnelBadge + '</div><div class="ac-hero-slim-right"><button type="button" class="ac-btn sm" data-probe="' + esc(act.id) + '">🛰️ 测隧道</button></div></div>';
    const alert2 = _state.slotsInfo && _state.slotsInfo.activeAlert;
    if (alert2 && alert2.message) {
      html += '<div class="ac-danger-bar">' + esc(alert2.message) + "</div>";
    }
    return html;
  }
  function renderSlotsTab(rows) {
    const regions = _state.slotsInfo && _state.slotsInfo.regions || [];
    let filtered = rows.filter((r) => _state.countryFilter === "ALL" || (r.lockedCountry || "US") === _state.countryFilter);
    if (_state.sortBy === "gemini" || _state.sortBy === "claude") {
      filtered = [...filtered].sort((a, b) => slotSortScore(b, _state.sortBy) - slotSortScore(a, _state.sortBy));
    }
    const refreshing = Boolean(_state.quotaSnap && _state.quotaSnap.refreshing);
    const toolbar = '<div class="ac-toolbar"><div class="ac-filters">' + ["ALL", "US", "JP"].map((c) => {
      const lbl = c === "ALL" ? "全部 (" + rows.length + ")" : c === "US" ? "🇺🇸 美国" : "🇯🇵 日本";
      return '<button type="button" class="ac-btn sm' + (_state.countryFilter === c ? " primary" : "") + '" data-cf="' + c + '">' + lbl + "</button>";
    }).join("") + '<select id="acSortSel" class="ac-select"><option value="default"' + (_state.sortBy === "default" ? " selected" : "") + '>默认顺序</option><option value="gemini"' + (_state.sortBy === "gemini" ? " selected" : "") + '>按 Gemini 余量↓</option><option value="claude"' + (_state.sortBy === "claude" ? " selected" : "") + '>按 Claude 余量↓</option></select></div><div class="ac-filters"><button type="button" class="ac-btn sm' + (_state.view === "grid" ? " primary" : "") + '" data-view="grid">⊞ 网格</button><button type="button" class="ac-btn sm' + (_state.view === "list" ? " primary" : "") + '" data-view="list">☰ 列表</button><button type="button" class="ac-btn sm" id="acRefreshAll"' + (refreshing ? " disabled" : "") + ">" + (refreshing ? "⏳ 刷新中…" : "🔄 刷新全部") + "</button></div></div>";
    const cards = filtered.map((s) => {
      const lockedC = s.lockedCountry || "US";
      const hasAlert = Boolean(s.countryAlert && s.countryAlert.message);
      const cls = ["ac-card"];
      if (s.active) cls.push("active");
      if (hasAlert) cls.push("alert");
      if (s.disabled) cls.push("disabled");
      if (s.flow && s.flow.active) cls.push("logging");
      const regOpts = regions.map((r) => {
        const mismatch = r.country && r.country !== lockedC;
        return '<option value="' + esc(r.id) + '"' + (s.region === r.id ? " selected" : "") + (mismatch ? " disabled" : "") + ">" + esc(mismatch ? "⛔ [跨国禁止] " + r.label : r.label) + "</option>";
      }).join("");
      let statusPill = s.active ? '<span class="ac-pill ok">● 使用中</span>' : s.disabled ? '<span class="ac-pill dim">已禁用</span>' : !s.loggedIn ? '<span class="ac-pill dim">空槽</span>' : s.health === "forbidden" ? '<span class="ac-pill err">403受限</span>' : s.health === "verify_required" ? '<span class="ac-pill warn">需验证</span>' : '<span class="ac-pill ok">就绪</span>';
      const flowBanner = s.flow && s.flow.active ? '<div style="background:rgba(255,180,84,.14);border:1px solid rgba(255,180,84,.45);border-radius:9px;padding:6px 9px;font-size:11.5px;display:flex;align-items:center;justify-content:space-between;gap:6px"><span>⏳ 绑号会话 #' + esc(s.flow.runId) + ' · 剩余 <b data-flow-cd="' + esc(s.id) + '">' + fmtCountdown(s.flow.expiresIn) + '</b></span><button type="button" class="ac-btn sm primary" data-bind="' + esc(s.id) + '">继续提交</button></div>' : "";
      const menuOpen = _state.openMenuSlotId === s.id;
      const menuItems = [
        s.loggedIn ? '<button type="button" class="ac-menu-item" data-bind="' + esc(s.id) + '">🔑 ' + (s.active ? "换号 / 重登" : "后台换号") + "</button>" : "",
        '<button type="button" class="ac-menu-item" data-probe="' + esc(s.id) + '">🛰️ 探测 Google 隧道</button>',
        '<button type="button" class="ac-menu-item" data-note="' + esc(s.id) + '">📝 编辑备注</button>',
        !s.loggedIn ? "" : '<button type="button" class="ac-menu-item" data-import-tok="' + esc(s.id) + '">📥 覆盖导入凭证</button>',
        !s.active ? '<button type="button" class="ac-menu-item" data-toggle-dis="' + esc(s.id) + '">' + (s.disabled ? "✅ 启用槽位" : "⏸️ 禁用槽位") + "</button>" : "",
        !s.active && s.id !== "slot-1" ? '<button type="button" class="ac-menu-item danger" data-del="' + esc(s.id) + '">🗑️ 移除槽位</button>' : ""
      ].filter(Boolean).join("");
      const moreMenu = '<div class="ac-menu-wrap"><button type="button" class="ac-btn sm" data-menu-toggle="' + esc(s.id) + '" aria-label="更多操作">⋯</button>' + (menuOpen ? '<div class="ac-menu-pop">' + menuItems + "</div>" : "") + "</div>";
      const footBtns = s.active ? '<button type="button" class="ac-btn sm" data-bind="' + esc(s.id) + '">🔑 换号</button><button type="button" class="ac-btn sm" data-refresh="' + esc(s.id) + '"' + (!s.loggedIn ? " disabled" : "") + ">🔄 刷新</button>" + moreMenu : s.loggedIn ? '<button type="button" class="ac-btn sm primary" data-switch="' + esc(s.id) + '"' + (_state.busy ? " disabled" : "") + '>切换</button><button type="button" class="ac-btn sm" data-refresh="' + esc(s.id) + '">🔄 刷新</button>' + moreMenu : '<button type="button" class="ac-btn sm primary" data-bind="' + esc(s.id) + '">🔑 后台绑号</button><button type="button" class="ac-btn sm" data-import-tok="' + esc(s.id) + '">📥 导入</button>' + moreMenu;
      return '<section class="' + cls.join(" ") + '" data-slot="' + esc(s.id) + '"><div class="ac-card-head"><div class="ac-card-name">' + esc(s.name) + '</div><div style="display:flex;gap:4px;flex-wrap:wrap;justify-content:flex-end">' + renderTierPill(s.tier) + statusPill + '<span class="ac-pill ' + (lockedC === "JP" ? "jp" : "us") + '">🔒 ' + esc(lockedC) + '</span></div></div><div class="ac-card-email">📧 ' + esc(displayEmail(s)) + '</div><div class="ac-card-note"><span>ID:' + esc(s.installationIdShort || "----") + "</span>" + (s.note ? "<span>· " + esc(s.note) + "</span>" : "") + (s.fetchedAt ? "<span>· " + esc(fmtTime2(s.fetchedAt)) + "</span>" : "") + "</div>" + flowBanner + (hasAlert ? '<div style="font-size:11.5px;color:#fca5a5;font-weight:600">' + esc(s.countryAlert.message) + "</div>" : "") + renderFourRings(s.quotas, true) + (s.quotaError ? '<div style="font-size:11px;color:var(--warn)">⚠️ ' + esc(s.quotaError) + "</div>" : "") + '<select class="ac-select ac-reg-sel" data-slot="' + esc(s.id) + '" style="width:100%">' + regOpts + '</select><div class="ac-card-foot">' + footBtns + "</div></section>";
    }).join("");
    return toolbar + '<div class="ac-grid' + (_state.view === "list" ? " list" : "") + '">' + cards + "</div>";
  }
  function renderAuditTab() {
    const bar = '<div class="ac-toolbar"><div class="ac-filters"><label style="display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer"><input type="checkbox" id="acAuditErrOnly"' + (_state.auditOnlyErrors ? " checked" : "") + '> 仅看异常/拦截</label></div><button type="button" class="ac-btn sm" id="acAuditReload">🔄 刷新日志</button></div>';
    if (!_state.auditEntries.length) {
      return bar + '<div style="padding:28px;text-align:center;color:var(--dim)">暂无审计日志记录（切号、后台绑号、出口拦截与导入操作都会自动脱敏记录）</div>';
    }
    const rows = _state.auditEntries.map((e) => {
      const st = String(e.status || "ok").toLowerCase();
      const pillCls = st === "ok" ? "ok" : st === "warn" ? "warn" : "err";
      return '<div class="ac-audit-row"><div style="min-width:0;flex:1"><div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap"><span class="ac-pill ' + pillCls + '">' + esc(e.event) + "</span>" + (e.slotId ? '<span class="ac-pill dim">' + esc(e.slotId) + "</span>" : "") + (e.maskedEmail ? '<span style="color:var(--acc)">' + esc(e.maskedEmail) + "</span>" : "") + (e.durationMs ? '<span style="color:var(--dim2);font-size:11px">' + e.durationMs + "ms</span>" : "") + '</div><div style="margin-top:4px;color:var(--txt);line-height:1.45">' + esc(e.detail || "") + '</div></div><div style="font-size:11.5px;color:var(--dim2);white-space:nowrap">' + esc(fmtTime2(e.ts)) + "</div></div>";
    }).join("");
    return bar + '<div class="ac-audit-list">' + rows + "</div>";
  }
  function renderPolicyTab() {
    const si = _state.slotsInfo || {};
    return '<div class="ac-policy-grid"><div class="ac-panel"><h3>🛡️ 切号与防封策略</h3><div class="ac-row"><span>切号防连点冷却（秒）</span><input type="number" id="acPolCooldown" class="ac-input" min="0" max="600" value="' + esc(si.cooldownSec ?? 0) + '" style="width:90px"></div><div class="ac-row"><span>低额度推荐阈值（%）</span><input type="number" id="acPolThresh" class="ac-input" min="1" max="50" value="' + esc(si.lowQuotaThreshold ?? 10) + '" style="width:90px"></div><label class="ac-row" style="cursor:pointer"><span>切号前活跃任务护栏（防中断生成）</span><input type="checkbox" id="acPolGuard"' + (si.activeWorkGuard === true ? " checked" : "") + '></label><label class="ac-row" style="cursor:pointer"><span>默认脱敏显示邮箱</span><input type="checkbox" id="acPolMask"' + (si.maskEmailsDefault ? " checked" : "") + '></label><button type="button" class="ac-btn primary" id="acPolSave">保存策略</button></div><div class="ac-panel"><h3>🔐 AES-256-GCM 加密金库备份</h3><div style="font-size:12px;color:var(--dim);line-height:1.5">使用你设置的临时口令（PBKDF2-SHA256 + AES-256-GCM）导出或恢复全部槽位凭证与国家锁配置，跨设备迁移零损失。</div><input type="password" id="acVaultPass" class="ac-input" placeholder="设置/输入加密口令（至少 6 位）"><div style="display:flex;gap:8px;flex-wrap:wrap"><button type="button" class="ac-btn primary" id="acVaultExport" style="flex:1">📤 导出加密金库 (.agvault.json)</button><button type="button" class="ac-btn" id="acVaultImportBtn" style="flex:1">📥 导入加密金库</button></div><textarea id="acVaultRaw" class="ac-textarea" rows="4" placeholder="导入时粘贴 .agvault.json 全文（提交后立即清空）"></textarea></div></div>';
  }
  function renderSubModal() {
    const m = _state.subModal;
    if (!m) return "";
    if (m.type === "login") {
      const f = m.flow || {};
      const actId = _state.slotsInfo && _state.slotsInfo.activeSlot || "";
      const isBg = Boolean(actId && m.slotId !== actId);
      const slotObj = (_state.slotsInfo && _state.slotsInfo.slots || []).find((x) => x.id === m.slotId) || { id: m.slotId, name: m.slotId };
      let body = "";
      if (m.loading) {
        body = '<div style="padding:18px;text-align:center;color:var(--dim)">⏳ 正在为 <b>' + esc(slotObj.name) + "</b> 启动独立 OAuth 登录进程…</div>";
      } else if (f.done && !f.error) {
        const dups = Array.isArray(f.duplicateSlots) && f.duplicateSlots.length ? '<div class="ac-danger-bar" style="margin-top:8px">⚠️ 注意：该邮箱已存在于 ' + esc(f.duplicateSlots.map((d) => d.id).join(", ")) + "。</div>" : "";
        body = '<div style="padding:14px;background:rgba(53,210,154,.12);border:1px solid var(--ok);border-radius:12px;color:var(--ok);font-weight:600">✅ 登录绑定成功！' + (f.email ? " 账号：" + esc(f.email) : "") + (isBg ? "（后台零打断，当前聊天未受影响）" : "") + "</div>" + dups + '<button type="button" class="ac-btn primary" id="acSubClose">完成并返回</button>';
      } else if (f.authUrl) {
        const gUrl = gateUrlFor(f.authUrl, f.runId, m.slotId);
        body = '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;font-size:12.5px;background:var(--bg3);padding:9px 11px;border-radius:10px"><span>批次 <b>#' + esc(f.runId) + '</b> · 剩余 <b data-flow-cd="' + esc(m.slotId) + '">' + fmtCountdown(f.expiresIn || 540) + "</b>" + (f.reused ? ' · <span style="color:var(--ok)">已自动复用原会话，PKCE未作废</span>' : "") + '</span><span class="ac-pill ' + (isBg ? "ok" : "warn") + '">' + (isBg ? "后台零打断" : "当前活跃槽位") + '</span></div><div class="ac-two-col"><div class="ac-step-box"><b>🕵️ 通道一：无痕窗口（推荐）</b><div style="color:var(--dim)">避开浏览器 7 账号上限，复制链接到无痕/私密窗口打开登录。</div><button type="button" class="ac-btn primary" id="acLoginCopyUrl">📋 复制授权链接</button></div><div class="ac-step-box"><b>📱 通道二：独立登录页 / 扫码</b><div style="color:var(--dim)">支持手机扫码或直接在无痕窗口打开独立登录页。</div><a class="ac-btn" href="' + esc(gUrl) + '" target="_blank" rel="noopener" style="text-decoration:none">🪟 打开独立登录页 →</a></div></div><div class="ac-step-box"><b>第 2 步：粘贴 Google 返回的 4/0A... 授权码（或完整回调网址）</b><div style="display:flex;gap:7px;flex-wrap:wrap"><input type="text" id="acLoginCodeInp" class="ac-input" style="flex:1;min-width:180px" placeholder="粘贴 4/0A... 授权码"><button type="button" class="ac-btn primary" id="acLoginSubmit">确认绑定</button></div><div id="acLoginMsg" style="font-size:12px;color:var(--dim)">' + (f.error ? "⚠️ " + esc(f.error) : "刷新页面或关闭弹窗不会作废本批链接。") + '</div></div><div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap"><button type="button" class="ac-btn sm" id="acLoginRegen">🔄 作废旧链接并重生成</button><button type="button" class="ac-btn sm danger" id="acLoginCancel">取消本次登录</button></div>';
      } else {
        body = '<div class="ac-danger-bar">❌ ' + esc(f.error || "未能获取授权链接") + '</div><div style="display:flex;gap:8px"><button type="button" class="ac-btn primary" id="acLoginRegen">🔄 重试生成</button><button type="button" class="ac-btn" id="acSubClose">关闭</button></div>';
      }
      return '<div class="ac-sub-backdrop"><div class="ac-sub-card"><div class="ac-sub-head"><h3>🔑 绑定账号 · ' + esc(slotObj.name) + '</h3><button type="button" class="ac-btn sm" id="acSubClose">✕</button></div>' + body + "</div></div>";
    }
    if (m.type === "recommend") {
      const d = m.data || {};
      const rec = d.recommended;
      const cur = d.current;
      let body = "";
      if (m.loading) {
        body = '<div style="padding:18px;text-align:center;color:var(--dim)">⏳ 正在按双窗口周熔断 + 本地重置推算筛选最佳备用号…</div>';
      } else if (d.error) {
        body = '<div class="ac-danger-bar">' + esc(d.error) + "</div>";
      } else {
        const cfBar = '<div style="display:flex;gap:6px;flex-wrap:wrap">' + [["", "全部国家"], ["US", "仅限 🇺🇸 美国"], ["JP", "仅限 🇯🇵 日本"]].map(
          ([v, l]) => '<button type="button" class="ac-btn sm' + (m.country === v ? " primary" : "") + '" data-rec-cf="' + v + '">' + l + "</button>"
        ).join("") + "</div>";
        const cmp = rec ? '<div class="ac-two-col"><div class="ac-step-box"><b>当前使用</b><div>' + esc(cur ? cur.name : "—") + '</div><div style="color:var(--dim)">5h: ' + (cur && cur.fiveHourPct != null ? cur.fiveHourPct + "%" : "—") + " · 周: " + (cur && cur.weeklyPct != null ? cur.weeklyPct + "%" : "—") + '</div></div><div class="ac-step-box" style="border-color:var(--ok)"><b style="color:var(--ok)">⚡ 推荐目标</b><div>' + esc(rec.name) + ' <span class="ac-pill ' + (rec.lockedCountry === "JP" ? "jp" : "us") + '">🔒 ' + esc(rec.lockedCountry) + '</span></div><div style="color:var(--acc)">' + esc(_state.maskEmails ? rec.maskedEmail || rec.email : rec.email) + '</div><div style="color:var(--dim)">' + esc(rec.reason) + "</div></div></div>" + (d.cooldownLeft > 0 ? '<div style="font-size:12px;color:var(--warn)">⏳ 防连点冷却剩余 ' + d.cooldownLeft + "s（可等待后切换）</div>" : "") + '<div style="display:flex;gap:8px;justify-content:flex-end"><button type="button" class="ac-btn" id="acSubClose">取消</button><button type="button" class="ac-btn primary" id="acRecConfirm" data-sid="' + esc(rec.id) + '">确认切换到 ' + esc(rec.name) + "</button></div>" : '<div style="padding:16px;color:var(--dim)">当前筛选条件下暂无更优的可用备用号（可能均未登录、已禁用、出口阻断或周额度触底）。</div>';
        body = cfBar + cmp;
      }
      return '<div class="ac-sub-backdrop"><div class="ac-sub-card"><div class="ac-sub-head"><h3>⚡ 智能推荐最佳备用号</h3><button type="button" class="ac-btn sm" id="acSubClose">✕</button></div>' + body + "</div></div>";
    }
    if (m.type === "active_guard") {
      return '<div class="ac-sub-backdrop"><div class="ac-sub-card"><div class="ac-sub-head"><h3>🛡️ 活跃任务护栏拦截</h3><button type="button" class="ac-btn sm" id="acSubClose">✕</button></div><div class="ac-danger-bar">' + esc(m.message || "检测到正在运行中的对话，切号将中断当前生成。") + '</div><div style="display:flex;gap:8px;justify-content:flex-end"><button type="button" class="ac-btn primary" id="acSubClose">取消，等任务跑完</button><button type="button" class="ac-btn danger" id="acForceSwitch" data-sid="' + esc(m.slotId) + '">仍要强制切换（记审计日志）</button></div></div></div>';
    }
    if (m.type === "import_token") {
      const slotObj = (_state.slotsInfo && _state.slotsInfo.slots || []).find((x) => x.id === m.slotId) || { id: m.slotId, name: m.slotId, lockedCountry: "US" };
      return '<div class="ac-sub-backdrop"><div class="ac-sub-card"><div class="ac-sub-head"><h3>📥 直接导入原生 OAuth 凭证 · ' + esc(slotObj.name) + '</h3><button type="button" class="ac-btn sm" id="acSubClose">✕</button></div><div style="font-size:12px;color:var(--warn);line-height:1.5">⚠️ 防封提醒：请确保导入账号的归属国家与目标槽位国家锁（<b>🔒 ' + esc(slotObj.lockedCountry) + `</b>）一致，且原设备已停用该号。凭证以 <code>0600</code> 写入，绝不入日志。</div><textarea id="acTokJsonInp" class="ac-textarea" rows="6" placeholder='粘贴 antigravity-oauth-token JSON（需含 token.refresh_token）'></textarea><div style="display:flex;gap:8px;justify-content:flex-end"><button type="button" class="ac-btn" id="acSubClose">取消</button><button type="button" class="ac-btn primary" id="acTokSubmit" data-sid="` + esc(m.slotId) + '">写入凭证（零打断）</button></div></div></div>';
    }
    if (m.type === "create") {
      return '<div class="ac-sub-backdrop"><div class="ac-sub-card"><div class="ac-sub-head"><h3>+ 新增独立指纹槽位</h3><button type="button" class="ac-btn sm" id="acSubClose">✕</button></div><div class="ac-step-box"><label>永久国家硬锁（创建后不可跨国修改）</label><select id="acNewCountry" class="ac-select"><option value="US">🇺🇸 美国（锁定美国出口）</option><option value="JP">🇯🇵 日本（锁定日本出口）</option></select><input type="text" id="acNewName" class="ac-input" placeholder="槽位名称（可选，如：日本主力 C）"><input type="text" id="acNewNote" class="ac-input" placeholder="备注（可选，如：写代码专用）"></div><div style="display:flex;gap:8px;justify-content:flex-end"><button type="button" class="ac-btn" id="acSubClose">取消</button><button type="button" class="ac-btn primary" id="acCreateSubmit">创建并立即后台绑号</button></div></div></div>';
    }
    return "";
  }
  function bindEvents() {
    if (!_dialog) return;
    const q = (sel2) => _dialog.querySelector(sel2);
    const qa = (sel2) => _dialog.querySelectorAll(sel2);
    if (q("#acClose")) q("#acClose").onclick = () => _dialog.close();
    if (q("#acMaskToggle")) q("#acMaskToggle").onclick = () => {
      _state.maskEmails = !_state.maskEmails;
      render();
    };
    if (q("#acRecommendBtn")) q("#acRecommendBtn").onclick = () => openRecommendModal("");
    if (q("#acNewSlotBtn")) q("#acNewSlotBtn").onclick = () => {
      _state.subModal = { type: "create" };
      render();
    };
    qa("[data-tab]").forEach((b) => {
      b.onclick = async () => {
        _state.tab = b.getAttribute("data-tab");
        if (_state.tab === "audit") await fetchAudit();
        render();
      };
    });
    qa("[data-cf]").forEach((b) => {
      b.onclick = () => {
        _state.countryFilter = b.getAttribute("data-cf");
        render();
      };
    });
    qa("[data-view]").forEach((b) => {
      b.onclick = () => {
        _state.view = b.getAttribute("data-view");
        render();
      };
    });
    if (q("#acSortSel")) q("#acSortSel").onchange = (e) => {
      _state.sortBy = e.target.value;
      render();
    };
    qa("[data-menu-toggle]").forEach((b) => {
      b.onclick = (e) => {
        e.stopPropagation();
        const sid = b.getAttribute("data-menu-toggle");
        _state.openMenuSlotId = _state.openMenuSlotId === sid ? "" : sid;
        render();
      };
    });
    if (_state.openMenuSlotId) {
      const sc = q(".ac-scroll");
      if (sc) sc.onclick = (e) => {
        if (!e.target.closest(".ac-menu-wrap")) {
          _state.openMenuSlotId = "";
          render();
        }
      };
    }
    if (q("#acRefreshAll")) q("#acRefreshAll").onclick = () => doRefreshQuota(null);
    qa("[data-refresh]").forEach((b) => {
      b.onclick = () => doRefreshQuota(b.getAttribute("data-refresh"));
    });
    qa("[data-probe]").forEach((b) => {
      b.onclick = () => doProbeTunnel(b.getAttribute("data-probe"));
    });
    qa("[data-switch]").forEach((b) => {
      b.onclick = () => doSwitchSlot(b.getAttribute("data-switch"));
    });
    qa("[data-bind]").forEach((b) => {
      b.onclick = () => openLoginModal(b.getAttribute("data-bind"));
    });
    qa("[data-import-tok]").forEach((b) => {
      b.onclick = () => {
        _state.subModal = { type: "import_token", slotId: b.getAttribute("data-import-tok") };
        render();
      };
    });
    qa("[data-toggle-dis]").forEach((b) => {
      b.onclick = async () => {
        const sid = b.getAttribute("data-toggle-dis");
        const cur = (_state.slotsInfo && _state.slotsInfo.slots || []).find((x) => x.id === sid);
        const { ok, data } = await apiJson("/api/account/slots/config", {
          method: "POST",
          body: JSON.stringify({ slotId: sid, disabled: !(cur && cur.disabled) })
        });
        if (!ok) return toast("操作失败：" + (data.error || ""));
        toast(cur && cur.disabled ? "✅ 已启用槽位" : "✅ 已禁用槽位（推荐切号将自动跳过）");
        await fetchAll({ quiet: true });
      };
    });
    qa("[data-note]").forEach((b) => {
      b.onclick = async () => {
        const sid = b.getAttribute("data-note");
        const cur = (_state.slotsInfo && _state.slotsInfo.slots || []).find((x) => x.id === sid);
        const next = window.prompt("编辑槽位备注（最多 64 字，留空清除）：", cur && cur.note || "");
        if (next === null) return;
        const { ok, data } = await apiJson("/api/account/slots/config", {
          method: "POST",
          body: JSON.stringify({ slotId: sid, note: next.trim() })
        });
        if (!ok) return toast("保存备注失败：" + (data.error || ""));
        toast("✅ 备注已更新");
        await fetchAll({ quiet: true });
      };
    });
    qa("[data-del]").forEach((b) => {
      b.onclick = async () => {
        const sid = b.getAttribute("data-del");
        if (!window.confirm("确认移除槽位 " + sid + "？（仅移除槽位列表项，不会误删底层 OAuth 目录）")) return;
        const { ok, data } = await apiJson("/api/account/slots/delete", {
          method: "POST",
          body: JSON.stringify({ slotId: sid })
        });
        if (!ok) return toast("删除失败：" + (data.error || ""));
        toast("✅ 槽位已移除");
        await fetchAll({ quiet: true });
      };
    });
    qa(".ac-reg-sel").forEach((sel2) => {
      sel2.onchange = async () => {
        const sid = sel2.getAttribute("data-slot");
        const { ok, data } = await apiJson("/api/account/slots/config", {
          method: "POST",
          body: JSON.stringify({ slotId: sid, region: sel2.value })
        });
        if (!ok) {
          toast("🚨 " + (data.error || "修改出口失败"));
        } else {
          toast("✅ 出口节点已更新");
        }
        await fetchAll({ quiet: true });
      };
    });
    if (q("#acAuditErrOnly")) q("#acAuditErrOnly").onchange = async (e) => {
      _state.auditOnlyErrors = e.target.checked;
      await fetchAudit();
      render();
    };
    if (q("#acAuditReload")) q("#acAuditReload").onclick = async () => {
      await fetchAudit();
      render();
    };
    if (q("#acPolSave")) q("#acPolSave").onclick = async () => {
      const policy = {
        cooldownSec: Number(q("#acPolCooldown").value || 60),
        lowQuotaThreshold: Number(q("#acPolThresh").value || 10),
        activeWorkGuard: Boolean(q("#acPolGuard").checked),
        maskEmailsDefault: Boolean(q("#acPolMask").checked)
      };
      const { ok, data } = await apiJson("/api/account/slots/config", {
        method: "POST",
        body: JSON.stringify({ policy })
      });
      if (!ok) return toast("保存失败：" + (data.error || ""));
      _state.maskEmails = policy.maskEmailsDefault;
      toast("✅ 多账号策略已保存");
      await fetchAll({ quiet: true });
    };
    if (q("#acVaultExport")) q("#acVaultExport").onclick = async () => {
      const pass = (q("#acVaultPass").value || "").trim();
      if (pass.length < 6) return toast("请先输入至少 6 位加密口令");
      const { ok, data } = await apiJson("/api/account/vault/export", {
        method: "POST",
        body: JSON.stringify({ passphrase: pass })
      });
      if (!ok) return toast("导出失败：" + (data.error || ""));
      const blob = new Blob([JSON.stringify(data.vault, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "antigravity-vault-" + (/* @__PURE__ */ new Date()).toISOString().slice(0, 10) + ".agvault.json";
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 2e3);
      q("#acVaultPass").value = "";
      toast("✅ 已导出 AES-256-GCM 加密金库（" + data.vault.slotCount + " 个槽位）");
    };
    if (q("#acVaultImportBtn")) q("#acVaultImportBtn").onclick = async () => {
      const pass = (q("#acVaultPass").value || "").trim();
      const raw = (q("#acVaultRaw").value || "").trim();
      if (pass.length < 6 || !raw) return toast("请输入解密口令并粘贴加密包 JSON");
      const { ok, data } = await apiJson("/api/account/vault/import", {
        method: "POST",
        body: JSON.stringify({ passphrase: pass, raw })
      });
      q("#acVaultPass").value = "";
      q("#acVaultRaw").value = "";
      if (!ok) return toast("导入失败：" + (data.error || ""));
      toast("✅ 导入成功 " + (data.imported || []).length + " 个，跳过 " + (data.skipped || []).length + " 个");
      await fetchAll({ quiet: true });
    };
    qa("#acSubClose").forEach((b) => {
      b.onclick = () => {
        _state.subModal = null;
        render();
      };
    });
    if (q("#acLoginCopyUrl") && _state.subModal && _state.subModal.flow) {
      q("#acLoginCopyUrl").onclick = async () => {
        try {
          await navigator.clipboard.writeText(_state.subModal.flow.authUrl);
          toast("✅ 已复制授权链接！请打开无痕窗口粘贴登录");
        } catch (_) {
          window.prompt("请手动复制授权链接：", _state.subModal.flow.authUrl);
        }
      };
    }
    if (q("#acLoginSubmit") && _state.subModal) {
      q("#acLoginSubmit").onclick = async () => {
        const inp2 = (q("#acLoginCodeInp").value || "").trim();
        if (!inp2) return toast("请先粘贴 4/0A... 授权码");
        const m = _state.subModal;
        const btn = q("#acLoginSubmit");
        btn.disabled = true;
        btn.textContent = "校验中…";
        const { ok, data } = await apiJson("/api/account/callback", {
          method: "POST",
          body: JSON.stringify({ input: inp2, slotId: m.slotId, runId: m.flow && m.flow.runId || 0 })
        });
        if (!ok) {
          btn.disabled = false;
          btn.textContent = "确认绑定";
          if (q("#acLoginMsg")) q("#acLoginMsg").textContent = "❌ " + (data.error || "提交失败");
          return;
        }
        _state.subModal.flow = data;
        if (data.done && !data.error) {
          toast("✅ 绑定成功" + (data.email ? "：" + data.email : ""));
          await fetchAll({ quiet: true });
        }
        render();
      };
    }
    if (q("#acLoginRegen") && _state.subModal) {
      q("#acLoginRegen").onclick = () => {
        if (!window.confirm("确认作废当前批次链接并重新生成？旧链接拿到的授权码将立即失效。")) return;
        openLoginModal(_state.subModal.slotId, { force: true });
      };
    }
    if (q("#acLoginCancel") && _state.subModal) {
      q("#acLoginCancel").onclick = async () => {
        await apiJson("/api/account/login_cancel", {
          method: "POST",
          body: JSON.stringify({ slotId: _state.subModal.slotId })
        });
        _state.subModal = null;
        toast("已取消该槽位登录会话");
        await fetchAll({ quiet: true });
      };
    }
    qa("[data-rec-cf]").forEach((b) => {
      b.onclick = () => openRecommendModal(b.getAttribute("data-rec-cf"));
    });
    if (q("#acRecConfirm")) q("#acRecConfirm").onclick = () => doSwitchSlot(q("#acRecConfirm").getAttribute("data-sid"));
    if (q("#acForceSwitch")) q("#acForceSwitch").onclick = () => doSwitchSlot(q("#acForceSwitch").getAttribute("data-sid"), { force: true });
    if (q("#acTokSubmit")) q("#acTokSubmit").onclick = async () => {
      const sid = q("#acTokSubmit").getAttribute("data-sid");
      const raw = (q("#acTokJsonInp").value || "").trim();
      if (!raw) return toast("请粘贴凭证 JSON");
      let res = await apiJson("/api/account/slots/import_token", {
        method: "POST",
        body: JSON.stringify({ slotId: sid, raw })
      });
      if (!res.ok && res.status === 409 && res.data.code === "DUPLICATE_EMAIL") {
        if (!window.confirm(res.data.error + "\n\n仍要继续导入吗？")) return;
        res = await apiJson("/api/account/slots/import_token", {
          method: "POST",
          body: JSON.stringify({ slotId: sid, raw, allowDuplicate: true })
        });
      }
      q("#acTokJsonInp").value = "";
      if (!res.ok) return toast("❌ " + (res.data.error || "导入失败"));
      _state.subModal = null;
      toast("✅ 凭证导入成功" + (res.data.email ? "（" + res.data.email + "）" : ""));
      await fetchAll({ quiet: true });
    };
    if (q("#acCreateSubmit")) q("#acCreateSubmit").onclick = async () => {
      const lockedCountry = q("#acNewCountry").value || "US";
      const name = (q("#acNewName").value || "").trim();
      const note = (q("#acNewNote").value || "").trim();
      const { ok, data } = await apiJson("/api/account/slots/create", {
        method: "POST",
        body: JSON.stringify({ lockedCountry, name, note })
      });
      if (!ok) return toast("创建失败：" + (data.error || ""));
      toast("✅ 已创建 " + data.slotId + "，正在启动后台绑号…");
      await fetchAll({ quiet: true });
      openLoginModal(data.slotId);
    };
  }
  function render() {
    if (!_dialog) return;
    const rows = mergeSlotRows();
    const maxSlots = _state.slotsInfo && _state.slotsInfo.maxSlots || 12;
    const activeFlowCount = Object.keys(_state.activeFlows || {}).length;
    let tabBody = "";
    if (_state.tab === "slots") tabBody = renderSlotsTab(rows);
    else if (_state.tab === "audit") tabBody = renderAuditTab();
    else tabBody = renderPolicyTab();
    _dialog.innerHTML = '<div class="ac-head"><h2>🛡️ 账号与配额中心' + (activeFlowCount ? ' <span class="ac-pill warn">' + activeFlowCount + " 个绑号中</span>" : "") + '</h2><div class="ac-head-actions"><button type="button" class="ac-btn sm" id="acMaskToggle">' + (_state.maskEmails ? "🙈 已脱敏" : "👁️ 显示完整") + '</button><button type="button" class="ac-btn sm primary" id="acRecommendBtn">⚡ 切到最佳备用号</button><button type="button" class="ac-btn sm" id="acNewSlotBtn">+ 新增槽位</button><button type="button" class="ac-btn sm" id="acClose">关闭</button></div></div><div class="ac-scroll">' + renderHero(rows) + '<div class="ac-tabs"><button type="button" class="ac-tab' + (_state.tab === "slots" ? " on" : "") + '" data-tab="slots">账号槽位 (' + rows.length + "/" + maxSlots + ')</button><button type="button" class="ac-tab' + (_state.tab === "audit" ? " on" : "") + '" data-tab="audit">📋 审计日志</button><button type="button" class="ac-tab' + (_state.tab === "policy" ? " on" : "") + '" data-tab="policy">⚙️ 策略与金库</button></div>' + tabBody + "</div>" + renderSubModal();
    bindEvents();
  }
  function openAccountCenter(opts = {}) {
    injectStyles();
    if (!_dialog) {
      _dialog = document.createElement("dialog");
      _dialog.id = "accountCenterDialog";
      _dialog.setAttribute("aria-label", "账号与配额中心");
      _dialog.addEventListener("click", (e) => {
        if (e.target === _dialog) _dialog.close();
      });
      _dialog.addEventListener("close", () => {
        stopTimers();
        _state.subModal = null;
      });
      document.body.appendChild(_dialog);
    }
    if (opts.tab) _state.tab = opts.tab;
    if (!_dialog.open) {
      _dialog.showModal();
    }
    render();
    startTimers();
    fetchAll();
  }
  function initAccountCenter() {
    if (typeof window !== "undefined") {
      window.openAccountCenter = openAccountCenter;
    }
    const btn = document.getElementById("accountCenterBtn");
    if (btn) btn.onclick = () => openAccountCenter();
  }

  // frontend/src/boot.js
  var _controllersReady = false;
  var _bootPromise = null;
  function mountStudioUI() {
    window.__AGY_STUDIO_UI_PENDING_MOUNT__ = true;
    if (window.__AGY_STUDIO_UI__ && typeof window.__AGY_STUDIO_UI__.mount === "function") {
      return window.__AGY_STUDIO_UI__.mount();
    }
    return false;
  }
  function registerServiceWorker() {
    if ("serviceWorker" in navigator) {
      window.addEventListener("load", () => {
        const b = window.__AGY_BASE__ || "";
        navigator.serviceWorker.register(b + "/static/sw.js", { scope: b + "/" }).catch(() => {
        });
      });
    }
  }
  function initControllers() {
    if (_controllersReady) return;
    _controllersReady = true;
    initDomEvents();
    initThemeStudio();
    initRendering();
    initComposer();
    initStreaming();
    initResumeLifecycle();
    initSessions();
    initStatusBar();
    initWorkbench();
    initCouncilRoom();
    initProvidersModal();
    initSettings();
    initAccountCenter();
    mountStudioUI();
    applyChromeIcons();
    initUiLangToggle();
    registerServiceWorker();
    window.__AGY_TEST_HOOKS__ = Object.freeze({
      version: "5b-studio-ui",
      modules: Object.freeze([
        "boot",
        "core/api-auth",
        "core/store",
        "core/dom-events",
        "core/icons",
        "core/floating",
        "modules/status-bar",
        "modules/theme-studio",
        "modules/sessions",
        "modules/composer",
        "modules/streaming",
        "modules/rendering",
        "modules/workbench",
        "modules/providers-modal",
        "modules/settings"
      ]),
      getSnapshot: () => store.getSnapshot(),
      getThemes,
      getAccents,
      mountStudioUI,
      md,
      iconSvg,
      positionFloating,
      openThemeStudio,
      closeThemeStudio,
      patchCfg,
      applyCfg,
      resolveDayNightTheme,
      resolveAssetUrl,
      normalizeCanonicalUploadPath,
      rgbToOklch,
      oklchToHex,
      quantizeRgbaPixels,
      deriveMaterialYouThemes,
      extractMaterialYouFromFile,
      renderSlotCapsule,
      renderRuntimePill,
      refreshRuntimeStatus,
      toggleWideMode,
      createTagOrGroup,
      updateTagOrGroup,
      deleteTagOrGroup,
      assignSessionTag,
      renderTagFilterBar,
      renderSessions,
      renderHeaderTagBadge,
      // Phase 5b content presentation & iPad resume hooks
      enhanceRenderedContent,
      enhanceCodeBlock,
      openLightbox,
      closeLightbox,
      buildHistoryMsgNode,
      createToolTimelineEntry,
      updateToolTimelineEntry,
      renderUnifiedDiffCard,
      parseUnifiedDiffLines,
      formatDurationMs,
      openFileInWorkbench,
      openGitDiffInWorkbench,
      openCouncilRoom,
      closeCouncilRoom,
      refreshCouncilList,
      resumeVisibleSession,
      _renderBgLiveProgress,
      watchBackendSession,
      getStore: () => store,
      getCfg: () => CFG
    });
  }
  async function boot() {
    if (_bootPromise) return _bootPromise;
    _bootPromise = (async () => {
      initControllers();
      mountStudioUI();
      if (qs.has("taskSpace") || new URLSearchParams(location.search).has("taskSpace")) {
        if (taskSpaces) {
          try {
            await taskSpaces.bootChild();
          } catch (_e) {
            sendBtn.disabled = true;
          }
        } else {
          sendBtn.disabled = true;
          toast("子空间组件未加载，未恢复父会话");
        }
        if (document.body.dataset.taskSpaceReady !== "true") sendBtn.disabled = true;
        return;
      }
      try {
        const r = await fetch("/api/bootstrap", { headers: hdrs() });
        if (r.status === 401) throw new Error("token");
        const c = await r.json();
        dot.classList.remove("off");
        RELAY.list = c.providers || [];
        RELAY.dirty = JSON.parse(JSON.stringify(RELAY.list));
        if (c.settings && typeof c.settings === "object") {
          Object.assign(CFG, c.settings);
        } else {
          try {
            const sr = await fetch("/api/settings", { headers: hdrs() });
            const sj = await sr.json();
            if (sj.settings) {
              Object.assign(CFG, sj.settings);
            }
          } catch (e) {
          }
        }
        snapshotPersistedCfg();
        applyCfg();
        renderWideToggle();
        if (Array.isArray(c.slashCommands)) {
          store.CMDS = c.slashCommands;
        } else {
          try {
            const cr = await fetch("/api/commands", { headers: hdrs() });
            store.CMDS = (await cr.json()).commands || [];
          } catch (e) {
          }
        }
        store.CONFIG = c.config || [];
        store.MODES = (c.modes || {}).availableModes || [];
        store.TIER = c.tier || {};
        store.AUTH_METHODS = c.authMethods || [];
        store.ACCT_INFO = c.account || {};
        store.MCP = c.mcp || [];
        store.PLUGINS = c.plugins || [];
        renderAcctCard();
        if (c.runtime && typeof c.runtime === "object") {
          store.RT = c.runtime;
        } else {
          try {
            const rr = await fetch("/api/runtime", { headers: hdrs() });
            const rj = await rr.json();
            store.RT = rj.runtime || store.RT;
            if (rj.workdir) store.WORKDIR = rj.workdir;
            if (rj.colab) store.COLAB_STATUS = rj.colab;
          } catch (e) {
          }
        }
        if (c.workdir) store.WORKDIR = c.workdir;
        if (c.colab) store.COLAB_STATUS = c.colab;
        updateHeaderCwdHint();
        renderRuntimePill();
        renderSlotCapsule();
        startStatusBarPollers();
        if (c.bootId) store._serverBootId = c.bootId;
        store._cliAvailable = c.cliAvailable !== false;
        store._standaloneRelay = Boolean(c.standaloneRelay);
        applyStandaloneRelayMode(store._standaloneRelay, Array.isArray(RELAY.list) && RELAY.list.length > 0);
        store._acpLoggedOut = Boolean(c.loggedOut);
        fillModels(c.models, { forceClear: store._acpLoggedOut });
        renderModeBadge();
        store.allSessions = c.sessions || [];
        renderTagFilterBar();
        renderSessions();
        renderHeaderTagBadge();
        try {
          if (store.allSessions.length) {
            const lastSid = localStorage.getItem("agy_last_sid") || "";
            const pick = lastSid && store.allSessions.find((x) => x.sessionId === lastSid) || store.allSessions[0];
            await openSession(pick.sessionId);
          } else await newSession();
          syncPendingInteractions({ all: true });
        } catch (e2) {
          const msg = String(e2.message || e2);
          if (msg === "token") throw e2;
          store.acpDead = true;
          log.innerHTML = '<div class="tip">Gemini 通道当前离线（登录过期或被墙）。<br>未自动切换模型，请确认原模型可用，或手动选择并确认其他模型。<br><span style="color:var(--dim2);font-size:11.5px">需要 Gemini 就在手机上开 VPN，然后跟我说“修 ACP”。</span></div>';
        }
      } catch (e) {
        dot.classList.add("off");
        showTokenGate(log);
        sendBtn.disabled = true;
      }
    })();
    return _bootPromise;
  }
  initControllers();
  boot();
})();
/*! Bundled license information:

lucide/dist/esm/icons/activity.mjs:
lucide/dist/esm/icons/arrow-down.mjs:
lucide/dist/esm/icons/arrow-left-right.mjs:
lucide/dist/esm/icons/bot.mjs:
lucide/dist/esm/icons/brain.mjs:
lucide/dist/esm/icons/chart-column.mjs:
lucide/dist/esm/icons/check.mjs:
lucide/dist/esm/icons/chevron-down.mjs:
lucide/dist/esm/icons/chevron-right.mjs:
lucide/dist/esm/icons/circle-check.mjs:
lucide/dist/esm/icons/circle-exclamation-point.mjs:
lucide/dist/esm/icons/clock.mjs:
lucide/dist/esm/icons/code-xml.mjs:
lucide/dist/esm/icons/copy.mjs:
lucide/dist/esm/icons/cpu.mjs:
lucide/dist/esm/icons/download.mjs:
lucide/dist/esm/icons/ellipsis.mjs:
lucide/dist/esm/icons/external-link.mjs:
lucide/dist/esm/icons/file-code.mjs:
lucide/dist/esm/icons/file-diff.mjs:
lucide/dist/esm/icons/folder-open.mjs:
lucide/dist/esm/icons/folder.mjs:
lucide/dist/esm/icons/git-branch.mjs:
lucide/dist/esm/icons/globe.mjs:
lucide/dist/esm/icons/image.mjs:
lucide/dist/esm/icons/layers.mjs:
lucide/dist/esm/icons/loader-circle.mjs:
lucide/dist/esm/icons/lock.mjs:
lucide/dist/esm/icons/maximize-2.mjs:
lucide/dist/esm/icons/menu.mjs:
lucide/dist/esm/icons/minimize-2.mjs:
lucide/dist/esm/icons/monitor.mjs:
lucide/dist/esm/icons/moon.mjs:
lucide/dist/esm/icons/palette.mjs:
lucide/dist/esm/icons/panel-right-open.mjs:
lucide/dist/esm/icons/panel-right.mjs:
lucide/dist/esm/icons/pen-line.mjs:
lucide/dist/esm/icons/pin.mjs:
lucide/dist/esm/icons/plus.mjs:
lucide/dist/esm/icons/refresh-cw.mjs:
lucide/dist/esm/icons/rotate-ccw.mjs:
lucide/dist/esm/icons/scale.mjs:
lucide/dist/esm/icons/search.mjs:
lucide/dist/esm/icons/send.mjs:
lucide/dist/esm/icons/shield.mjs:
lucide/dist/esm/icons/sliders-horizontal.mjs:
lucide/dist/esm/icons/sparkles.mjs:
lucide/dist/esm/icons/square.mjs:
lucide/dist/esm/icons/sun.mjs:
lucide/dist/esm/icons/tag.mjs:
lucide/dist/esm/icons/terminal.mjs:
lucide/dist/esm/icons/trash.mjs:
lucide/dist/esm/icons/upload.mjs:
lucide/dist/esm/icons/wrench.mjs:
lucide/dist/esm/icons/x.mjs:
lucide/dist/esm/icons/zap.mjs:
lucide/dist/esm/icons/zoom-in.mjs:
lucide/dist/esm/icons/zoom-out.mjs:
lucide/dist/esm/lucide.mjs:
  (**
   * @license lucide v1.87.0 - ISC
   *
   * This source code is licensed under the ISC license.
   * See the LICENSE file in the root directory of this source tree.
   *)
*/
