/**
 * Lightweight UI language toggle (ZH / EN) & Standalone Relay mode helper.
 * Default language remains 'zh' unless user toggles to 'en', preserving all existing test contracts.
 */

const LANG_KEY = 'agy_ui_lang';

const ELEMENT_MAP = [
  ['rtPillTxt', { zh: '就绪', en: 'Ready', onlyIfIn: ['就绪', 'Ready'] }],
  ['compactBtn', { zh: '📦 高保真压缩', en: '📦 Compact' }],
  ['verifyModelBtn', { zh: '🧬 验真', en: '🧬 Verify' }],
  ['modeSwitch', { zh: '🛠️ Agent 工具 ▾', en: '🛠️ Agent Tools ▾', onlyIfIn: ['🛠️ Agent 工具 ▾', '🛠️ Agent Tools ▾'] }],
  ['cacheHintNew', { zh: '带摘要开新会话', en: 'New Chat w/ Summary' }],
  ['cacheHintIgnore', { zh: '忽略', en: 'Dismiss' }],
  ['modePickerTitle', { zh: '选择对话模式', en: 'Select Chat Mode' }],
  ['modePickerNote', {
    zh: '选择后需点“确认切换”才生效。不更换模型或思考档位，不打断正在运行的任务。',
    en: 'Click "Confirm" to apply. Keeps current model/effort and never interrupts active tasks.',
  }],
  ['newBtn', { zh: '+ 新建会话', en: '+ New Chat', onlyIfIn: ['+ 新建会话', '+ New Chat', '新建会话', 'New Chat'] }],
  ['accountCenterBtn', { zh: '🛡️ 账号中心', en: '🛡️ Account Center' }],
  ['send', { zh: '发送', en: 'Send', onlyIfIn: ['发送', 'Send'] }],
];

const TITLE_MAP = [
  ['wideToggleBtn', { zh: '聚焦阅读 (720px) / 开发宽屏切换', en: 'Toggle Focus (720px) / Wide Mode' }],
  ['paletteTopBtn', { zh: '打开主题调色板与装扮工作室', en: 'Open Theme Studio & Mascots' }],
  ['councilTopBtn', { zh: '多模型实时讨论室（议会）', en: 'Live Multi-Model Council Room' }],
  ['wbTopBtn', { zh: '子智能体 / 技能 / 产物 / Diff', en: 'Subagents / Skills / Artifacts / Diff' }],
  ['tpsTopBtn', { zh: '打开小果 TPS 看板', en: 'Open Xiaoguo TPS Telemetry Panel' }],
  ['modelPickerBtn', { zh: '选择模型', en: 'Select Model' }],
  ['rtPillBtn', { zh: '本机 Agent / 子智能体 / Colab GPU 状态', en: 'Local Agent / Subagent / Colab GPU Status' }],
  ['toBot', { zh: '回到底部', en: 'Scroll to Bottom' }],
];

const PLACEHOLDER_MAP = [
  ['inp', {
    zh: '输入消息… (Enter 发送，Shift+Enter 换行，支持粘贴图片/文件)',
    en: 'Message… (Enter to send, Shift+Enter for newline, paste images/files)',
  }],
];

export function getUiLang() {
  try {
    const saved = localStorage.getItem(LANG_KEY);
    if (saved === 'en' || saved === 'zh') return saved;
  } catch (_e) {}
  return 'zh';
}

export function t(zh, en) {
  return getUiLang() === 'en' ? en : zh;
}

export function applyUiLang(nextLang) {
  const lang = (nextLang === 'en' || nextLang === 'zh') ? nextLang : getUiLang();
  try { localStorage.setItem(LANG_KEY, lang); } catch (_e) {}
  document.documentElement.dataset.lang = lang;

  const langBtn = document.getElementById('langTopBtn');
  if (langBtn) {
    langBtn.textContent = lang === 'en' ? '中' : 'EN';
    langBtn.title = lang === 'en' ? '切换为简体中文界面' : 'Switch UI to English';
    langBtn.setAttribute('aria-pressed', String(lang === 'en'));
  }

  for (const [id, spec] of ELEMENT_MAP) {
    const el = document.getElementById(id);
    if (!el) continue;
    const cur = (el.textContent || '').trim();
    if (spec.onlyIfIn && !spec.onlyIfIn.includes(cur)) continue;
    el.textContent = spec[lang];
  }

  for (const [id, spec] of TITLE_MAP) {
    const el = document.getElementById(id);
    if (el) el.title = spec[lang];
  }

  for (const [id, spec] of PLACEHOLDER_MAP) {
    const el = document.getElementById(id);
    if (el && 'placeholder' in el) {
      if (lang === 'en') {
        if (!el.dataset.zhPlaceholder) el.dataset.zhPlaceholder = el.placeholder || spec.zh;
        el.placeholder = spec.en;
      } else {
        el.placeholder = el.dataset.zhPlaceholder || spec.zh;
      }
    }
  }

  const lbl = document.getElementById('modelPickerLbl');
  if (lbl) {
    const cur = (lbl.textContent || '').trim();
    if (lang === 'en' && cur === '选择模型…') lbl.textContent = 'Select model…';
    if (lang === 'zh' && cur === 'Select model…') lbl.textContent = '选择模型…';
  }

  const banner = document.getElementById('standaloneRelayCard');
  if (banner) {
    renderStandaloneBannerBody(banner);
  }
  return lang;
}

export function initUiLangToggle() {
  const btn = document.getElementById('langTopBtn');
  if (btn && !btn.dataset.langBound) {
    btn.dataset.langBound = '1';
    btn.addEventListener('click', () => {
      applyUiLang(getUiLang() === 'en' ? 'zh' : 'en');
    });
  }
  applyUiLang(getUiLang());
}

function renderStandaloneBannerBody(card) {
  const isEn = getUiLang() === 'en';
  card.innerHTML =
    '<div style="font-weight:700;margin-bottom:6px;color:var(--acc,#2dd4bf)">' +
    (isEn ? 'Standalone Relay Mode Active' : '当前运行于独立中转站模式（无需 Antigravity CLI）') +
    '</div>' +
    '<div style="font-size:12.5px;color:var(--dim,#94a3b8);line-height:1.6">' +
    (isEn
      ? 'No local Antigravity CLI detected. Click <b>Providers</b> in the sidebar to add any OpenAI, Anthropic, DeepSeek, or bf16.ai API key and start chatting or launch the live Multi-Model Council Room.'
      : '未检测到本机 Antigravity CLI，已自动隐藏专属槽位栏。点击左侧「中转模型 / 供应商」填入任意 OpenAI、Anthropic、DeepSeek 或 bf16.ai API Key，即可直接开聊或发起多模型实时议会。') +
    '</div>';
}

export function applyStandaloneRelayMode(standalone, hasProviders) {
  const isStandalone = Boolean(standalone);
  document.documentElement.classList.toggle('standalone-relay', isStandalone);

  const slotWrap = document.getElementById('slotPillWrap');
  if (slotWrap) {
    slotWrap.style.display = isStandalone ? 'none' : '';
  }
  const acctCenterBtn = document.getElementById('accountCenterBtn');
  if (acctCenterBtn) {
    acctCenterBtn.style.display = isStandalone ? 'none' : '';
  }

  if (isStandalone && !hasProviders) {
    const logEl = document.getElementById('log');
    if (logEl && !document.getElementById('standaloneRelayCard')) {
      const card = document.createElement('div');
      card.id = 'standaloneRelayCard';
      card.className = 'tip';
      card.style.cssText =
        'margin:16px auto;max-width:640px;padding:16px 18px;border-radius:14px;' +
        'border:1px solid color-mix(in oklch,var(--acc,#2dd4bf) 35%,transparent);' +
        'background:color-mix(in oklch,var(--bg,#0b1116) 72%,transparent);text-align:left;';
      renderStandaloneBannerBody(card);
      logEl.prepend(card);
    }
  }
}
