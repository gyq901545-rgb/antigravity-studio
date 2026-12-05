/**
 * Idempotent Studio Boot Orchestrator (Phase 4b ESM).
 * Startup sequence:
 *   DOM ready -> core & controllers init -> explicit studio-ui mount ->
 *   taskSpace branch -> /api/bootstrap -> restore session & pending interactions.
 */
import { qs, hdrs, showTokenGate } from './core/api-auth.js';
import { log, dot, sendBtn, toast, initDomEvents } from './core/dom-events.js';
import { positionFloating } from './core/floating.js';
import { applyChromeIcons, iconSvg } from './core/icons.js';
import { initUiLangToggle, applyUiLang, getUiLang, applyStandaloneRelayMode } from './core/i18n.js';
import { CFG, RELAY, store } from './core/store.js';
import {
  applyCfg, renderAcctCard, getThemes, getAccents, initThemeStudio,
  openThemeStudio, closeThemeStudio, snapshotPersistedCfg, patchCfg,
  resolveDayNightTheme, resolveAssetUrl, normalizeCanonicalUploadPath,
  rgbToOklch, oklchToHex, quantizeRgbaPixels, deriveMaterialYouThemes,
  extractMaterialYouFromFile,
} from './modules/theme-studio.js';
import {
  initStatusBar, startStatusBarPollers, renderModeBadge, renderSlotCapsule, renderRuntimePill,
  renderWideToggle, toggleWideMode, updateHeaderCwdHint, refreshRuntimeStatus,
} from './modules/status-bar.js';
import {
  initRendering, md, enhanceRenderedContent, enhanceCodeBlock,
  openLightbox, closeLightbox, buildHistoryMsgNode,
} from './modules/rendering.js';
import {
  initSessions, fillModels, renderSessions, renderTagFilterBar, renderHeaderTagBadge,
  createTagOrGroup, updateTagOrGroup, deleteTagOrGroup, assignSessionTag,
  openSession, newSession, taskSpaces,
} from './modules/sessions.js';
import { initComposer } from './modules/composer.js';
import {
  initStreaming, initResumeLifecycle, syncPendingInteractions, resumeVisibleSession,
  createToolTimelineEntry, updateToolTimelineEntry, renderUnifiedDiffCard,
  parseUnifiedDiffLines, formatDurationMs, _renderBgLiveProgress, watchBackendSession,
} from './modules/streaming.js';
import { initWorkbench, openFileInWorkbench, openGitDiffInWorkbench } from './modules/workbench.js';
import { initCouncilRoom, openCouncilRoom, closeCouncilRoom, refreshCouncilList } from './modules/council-room.js';
import { initProvidersModal } from './modules/providers-modal.js';
import { initSettings } from './modules/settings.js';
import { initAccountCenter } from './modules/account-center.js';

let _controllersReady = false;
let _bootPromise = null;

export function mountStudioUI() {
  window.__AGY_STUDIO_UI_PENDING_MOUNT__ = true;
  if (window.__AGY_STUDIO_UI__ && typeof window.__AGY_STUDIO_UI__.mount === 'function') {
    return window.__AGY_STUDIO_UI__.mount();
  }
  return false;
}

function registerServiceWorker() {
if ('serviceWorker' in navigator){
  window.addEventListener('load', () => {
    const b = window.__AGY_BASE__ || '';
    navigator.serviceWorker.register(b + '/static/sw.js', {scope: b + '/'}).catch(()=>{});
  });
}

/* ---------- 定时任务 ---------- */
}

export function initControllers() {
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

  // Structured non-sensitive test inspection hooks (auth secret is strictly private to api-auth.js)
  window.__AGY_TEST_HOOKS__ = Object.freeze({
    version: '5b-studio-ui',
    modules: Object.freeze([
      'boot',
      'core/api-auth',
      'core/store',
      'core/dom-events',
      'core/icons',
      'core/floating',
      'modules/status-bar',
      'modules/theme-studio',
      'modules/sessions',
      'modules/composer',
      'modules/streaming',
      'modules/rendering',
      'modules/workbench',
      'modules/providers-modal',
      'modules/settings',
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
    getCfg: () => CFG,
  });
}

async function boot() {
  if (_bootPromise) return _bootPromise;
  _bootPromise = (async () => {
    initControllers();
    mountStudioUI();
  if(qs.has('taskSpace') || new URLSearchParams(location.search).has('taskSpace')){
    if(taskSpaces){
      try { await taskSpaces.bootChild(); } catch(_e) { sendBtn.disabled=true; }
    } else { sendBtn.disabled=true; toast('子空间组件未加载，未恢复父会话'); }
    if(document.body.dataset.taskSpaceReady !== 'true') sendBtn.disabled = true;
    return;
  }
  try{
    const r = await fetch('/api/bootstrap', {headers: hdrs()});
    if (r.status === 401) throw new Error('token');
    const c = await r.json();
    dot.classList.remove('off');
    RELAY.list = c.providers || [];
    RELAY.dirty = JSON.parse(JSON.stringify(RELAY.list));
    if (c.settings && typeof c.settings === 'object'){
      Object.assign(CFG, c.settings);
    } else {
      try{
        const sr = await fetch('/api/settings', {headers: hdrs()});
        const sj = await sr.json();
        if (sj.settings) { Object.assign(CFG, sj.settings); }
      }catch(e){}
    }
    snapshotPersistedCfg();
    applyCfg();
    renderWideToggle();
    if (Array.isArray(c.slashCommands)){
      store.CMDS = c.slashCommands;
    } else {
      try{
        const cr = await fetch('/api/commands', {headers: hdrs()});
        store.CMDS = (await cr.json()).commands || [];
      }catch(e){}
    }
    store.CONFIG = c.config || [];
    store.MODES = (c.modes || {}).availableModes || [];
    store.TIER = c.tier || {};
    store.AUTH_METHODS = c.authMethods || [];
    store.ACCT_INFO = c.account || {};
    store.MCP = c.mcp || [];
    store.PLUGINS = c.plugins || [];
    renderAcctCard();
    if (c.runtime && typeof c.runtime === 'object'){
      store.RT = c.runtime;
    } else {
      try{
        const rr = await fetch('/api/runtime', {headers:hdrs()});
        const rj = await rr.json();
        store.RT = rj.runtime || store.RT;
        if (rj.workdir) store.WORKDIR = rj.workdir;
        if (rj.colab) store.COLAB_STATUS = rj.colab;
      }catch(e){}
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
    fillModels(c.models, {forceClear: store._acpLoggedOut});
    renderModeBadge();
    store.allSessions = c.sessions || [];
    renderTagFilterBar();
    renderSessions();
    renderHeaderTagBadge();
    // ACP 挂了也不能拖垮整个界面：中转站照样能用
    try{
      if (store.allSessions.length){
        const lastSid = localStorage.getItem('agy_last_sid') || '';
        const pick = (lastSid && store.allSessions.find(x => x.sessionId === lastSid)) || store.allSessions[0];
        await openSession(pick.sessionId);
      }
      else await newSession();
      syncPendingInteractions({all: true});
    }catch(e2){
      const msg = String(e2.message || e2);
      if (msg === 'token') throw e2;   // 真是 token 问题才走认证门
      store.acpDead = true;
      // Preserve the selected identity; an ACP failure never authorizes replacement.
      log.innerHTML = '<div class="tip">Gemini 通道当前离线' +
        '（登录过期或被墙）。<br>未自动切换模型，请确认原模型可用，或手动选择并确认其他模型。' +
        '<br><span style="color:var(--dim2);font-size:11.5px">' +
        '需要 Gemini 就在手机上开 VPN，然后跟我说“修 ACP”。</span></div>';
    }
  }catch(e){
    dot.classList.add('off');
    showTokenGate(log);
    sendBtn.disabled = true;
  }
  })();
  return _bootPromise;
}

initControllers();
boot();
