/**
 * Core private reactive Store (Phase 4b ESM).
 * Centralizes cross-module state (session, drafts, attachments, models, slots,
 * custom tags/projects, req_id/generation) with subscriber notifications.
 */
import { bus } from './dom-events.js';

export let session = null;
let attached = [], citedQuotes = [];
let SESSION_CWD = '', SESSION_WT = null;
let CHAT_MODE = (function () {
  try {
    const saved = localStorage.getItem('agy_chat_mode');
    return ['agent', 'chat', 'plan'].includes(saved) ? saved : 'agent';
  } catch (e) { return 'agent'; }
})();
let NEXT_COUNCIL = false;

export const LIVE_STREAMS = {};
export const _BG_WATCHERS = {};
export const _STOPPING_PROMISES = {};
export const _HIST_INITIAL_LIMIT = 24;
export const _HIST_PAGE_SIZE = 40;
let HIST_PAGE = { sid: '', start: 0, total: 0, hasMore: false, userBefore: 0, loading: false };

let acpDead = false;
export const RELAY = { list: [], dirty: null };
export const CFG = {
  theme: 'dark', accent: '#4c9aff', fontSize: 15, density: 'normal',
  msgWidth: 100, showThinking: true, showTools: true, markdown: true,
  highRiskConfirm: false,
  privacyShield: true, privacyStrictTools: true, privacyWatchlist: [],
  sendKey: 'enter', sidebarWidth: 280, userName: '你', userNote: '', userAvatar: '',
  // Phase 5a schema (aligned with routes/__init__.py DEFAULT_SETTINGS)
  uiEdition: 'studio',
  themeMode: 'manual',
  dayTheme: 'warm-paper',
  nightTheme: 'catppuccin-mocha',
  activeTheme: 'dark',
  accentColor: '#4c9aff',
  customThemes: [],
  aiName: 'Antigravity',
  aiAvatar: '',
  aiAvatarShape: 'circle',
  modelAvatars: {},
  wallpaper: '',
  wallpaperOpacity: 0.55,
  wallpaperBlur: 0,
  mascotImage: '',
  mascotEnabled: false,
  mascotStyle: 'peek',
  mascotSize: 96,
  mascotOffsetX: 0,
  mascotOffsetY: 0,
  thinkIcon: 'orbit',
  avatarSize: 28,
  bubbleColor: '',
  composerColor: '',
  panelOpacity: 0.62,
  panelBlur: 0,
  customTags: [],
  projectGroups: [],
  sessionTags: {},
  codeFontSize: 14,
  wideMode: false,
  readMode: 'focus',
  readWidth: 720,
};
let CMDS = [], allSessions = [], filterQ = '', activeTagFilter = '';
let COLAB_STATUS = null;
let WORKDIR = '';
let CONFIG = [], MODES = [], TIER = {}, AUTH_METHODS = [], ACCT_INFO = {}, MCP = [], PLUGINS = [];
let RT = { sandbox: false, addDirs: [], effort: '' };

let SESS_USAGE = {
  in: 0, out: 0, cacheRead: 0, cacheWrite: 0, think: 0, total: 0,
  cacheRate: null, cacheReported: false, turns: 0,
};
let CTX = { used: 0, size: 0 };
let CACHE_HINT = null;

let OFFICIAL_MODELS = [];
let _serverBootId = '';
let _acpLoggedOut = false;

let WB_SKILLS = [];
let WB_DIFF_DIR = '';
let dispatchGateBusy = false;

let _reqSeq = 0;
let _generation = 0;

// Per-session compose buckets (attachments + cited quotes)
export const _SESS_COMPOSE = new Map();

export function _composeBucketKey(sid) {
  return String(sid || session || '__new__');
}

export function _getComposeBucket(sid) {
  const k = _composeBucketKey(sid);
  let b = _SESS_COMPOSE.get(k);
  if (!b) {
    b = { attached: [], citedQuotes: [] };
    _SESS_COMPOSE.set(k, b);
  }
  return b;
}

export function syncSessionComposeBucket(sid) {
  const b = _getComposeBucket(sid);
  attached = b.attached;
  citedQuotes = b.citedQuotes;
  store.notify('compose', b);
  bus.emit('compose:chips');
}

export function migrateNewComposeToSession(newSid) {
  if (!newSid) return;
  const nb = _SESS_COMPOSE.get('__new__');
  if (nb && (nb.attached.length || nb.citedQuotes.length)) {
    const tb = _getComposeBucket(newSid);
    for (const a of nb.attached) { if (!tb.attached.includes(a)) tb.attached.push(a); }
    for (const q of nb.citedQuotes) { if (!tb.citedQuotes.includes(q)) tb.citedQuotes.push(q); }
    nb.attached.length = 0;
    nb.citedQuotes.length = 0;
  }
  syncSessionComposeBucket(newSid);
}

const _subs = new Map();

export const store = {
  subscribe(key, fn) {
    if (!_subs.has(key)) _subs.set(key, new Set());
    _subs.get(key).add(fn);
    return () => { const s = _subs.get(key); if (s) s.delete(fn); };
  },
  notify(key, val) {
    const s = _subs.get(key);
    if (!s) return;
    for (const fn of s) { try { fn(val); } catch (_) {} }
  },
  nextReqId() { return ++_reqSeq; },
  get reqId() { return _reqSeq; },
  bumpGeneration() { _generation += 1; this.notify('generation', _generation); return _generation; },
  get generation() { return _generation; },

  get session() { return session; },
  set session(v) { session = v; this.notify('session', v); },

  get attached() { return attached; },
  set attached(v) { attached = v; this.notify('attached', v); },

  get citedQuotes() { return citedQuotes; },
  set citedQuotes(v) { citedQuotes = v; this.notify('citedQuotes', v); },

  get SESSION_CWD() { return SESSION_CWD; },
  set SESSION_CWD(v) { SESSION_CWD = v; this.notify('SESSION_CWD', v); },

  get SESSION_WT() { return SESSION_WT; },
  set SESSION_WT(v) { SESSION_WT = v; this.notify('SESSION_WT', v); },

  get CHAT_MODE() { return CHAT_MODE; },
  set CHAT_MODE(v) { CHAT_MODE = v; this.notify('CHAT_MODE', v); },

  get NEXT_COUNCIL() { return NEXT_COUNCIL; },
  set NEXT_COUNCIL(v) { NEXT_COUNCIL = v; this.notify('NEXT_COUNCIL', v); },

  get HIST_PAGE() { return HIST_PAGE; },
  set HIST_PAGE(v) { HIST_PAGE = v; this.notify('HIST_PAGE', v); },

  get acpDead() { return acpDead; },
  set acpDead(v) { acpDead = v; this.notify('acpDead', v); },

  get RELAY() { return RELAY; },
  get CFG() { return CFG; },
  set CFG(v) { if (v && typeof v === 'object') Object.assign(CFG, v); this.notify('CFG', CFG); },

  get CMDS() { return CMDS; },
  set CMDS(v) { CMDS = v; this.notify('CMDS', v); },

  get allSessions() { return allSessions; },
  set allSessions(v) { allSessions = v; this.notify('allSessions', v); },

  get filterQ() { return filterQ; },
  set filterQ(v) { filterQ = v; this.notify('filterQ', v); },

  get activeTagFilter() { return activeTagFilter; },
  set activeTagFilter(v) { activeTagFilter = String(v || ''); this.notify('activeTagFilter', activeTagFilter); },

  get COLAB_STATUS() { return COLAB_STATUS; },
  set COLAB_STATUS(v) { COLAB_STATUS = v; this.notify('COLAB_STATUS', v); },

  get WORKDIR() { return WORKDIR; },
  set WORKDIR(v) { WORKDIR = String(v || ''); this.notify('WORKDIR', WORKDIR); },

  get CONFIG() { return CONFIG; },
  set CONFIG(v) { CONFIG = v; this.notify('CONFIG', v); },

  get MODES() { return MODES; },
  set MODES(v) { MODES = v; this.notify('MODES', v); },

  get TIER() { return TIER; },
  set TIER(v) { TIER = v; this.notify('TIER', v); },

  get AUTH_METHODS() { return AUTH_METHODS; },
  set AUTH_METHODS(v) { AUTH_METHODS = v; this.notify('AUTH_METHODS', v); },

  get ACCT_INFO() { return ACCT_INFO; },
  set ACCT_INFO(v) { ACCT_INFO = v; this.notify('ACCT_INFO', v); },

  get MCP() { return MCP; },
  set MCP(v) { MCP = v; this.notify('MCP', v); },

  get PLUGINS() { return PLUGINS; },
  set PLUGINS(v) { PLUGINS = v; this.notify('PLUGINS', v); },

  get RT() { return RT; },
  set RT(v) { RT = v; this.notify('RT', v); },

  get SESS_USAGE() { return SESS_USAGE; },
  set SESS_USAGE(v) { SESS_USAGE = v; this.notify('SESS_USAGE', v); },

  get CTX() { return CTX; },
  set CTX(v) { CTX = v; this.notify('CTX', v); },

  get CACHE_HINT() { return CACHE_HINT; },
  set CACHE_HINT(v) { CACHE_HINT = v; this.notify('CACHE_HINT', v); },

  get OFFICIAL_MODELS() { return OFFICIAL_MODELS; },
  set OFFICIAL_MODELS(v) { OFFICIAL_MODELS = v; this.notify('OFFICIAL_MODELS', v); },

  get _serverBootId() { return _serverBootId; },
  set _serverBootId(v) { _serverBootId = v; },

  get _acpLoggedOut() { return _acpLoggedOut; },
  set _acpLoggedOut(v) { _acpLoggedOut = v; },

  get WB_SKILLS() { return WB_SKILLS; },
  set WB_SKILLS(v) { WB_SKILLS = v; this.notify('WB_SKILLS', v); },

  get WB_DIFF_DIR() { return WB_DIFF_DIR; },
  set WB_DIFF_DIR(v) { WB_DIFF_DIR = v; },

  get dispatchGateBusy() { return dispatchGateBusy; },
  set dispatchGateBusy(v) { dispatchGateBusy = v; },

  get LIVE_STREAMS() { return LIVE_STREAMS; },
  get _BG_WATCHERS() { return _BG_WATCHERS; },
  get _STOPPING_PROMISES() { return _STOPPING_PROMISES; },

  get customTags() { return Array.isArray(CFG.customTags) ? CFG.customTags : []; },
  get projectGroups() { return Array.isArray(CFG.projectGroups) ? CFG.projectGroups : []; },
  get sessionTags() { return (CFG.sessionTags && typeof CFG.sessionTags === 'object') ? CFG.sessionTags : {}; },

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
      generation: _generation,
    };
  },
};

export function registerStoreBinding(prop, getter, setter) {
  Object.defineProperty(store, prop, {
    configurable: true,
    enumerable: true,
    get: getter,
    set(v) {
      setter(v);
      store.notify(prop, v);
    },
  });
}
