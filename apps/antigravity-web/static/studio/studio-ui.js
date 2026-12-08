/* ==========================================================================
   Antigravity Studio UI Enhancer — Hook-Driven, Zero-Hijack, Live Inspector
   - Subscribes to native window.__AGY_HOOKS__ (no capture stopPropagation!)
   - Live-streaming 440px Execution Inspector Drawer + backdrop mask + 44px close
   - Flicker-free Hero screen (respects loading & error .tip states)
   - Complete A1 Lock-Screen Notify card (Public URL + Bark + Telegram + Clear)
   - Ctrl+V / iPad clipboard paste & drag-drop upload
   ========================================================================== */
(function () {
  'use strict';

  const SVG = {
    sparkles: '<svg class="st-ico" viewBox="0 0 24 24"><path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z"/><path d="M19 3v4M21 5h-4M5 17v4M7 19H3"/></svg>',
    plus: '<svg class="st-ico" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>',
    search: '<svg class="st-ico" viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/></svg>',
    bot: '<svg class="st-ico" viewBox="0 0 24 24"><rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 8V4M9 13h.01M15 13h.01M9 17h6"/></svg>',
    terminal: '<svg class="st-ico" viewBox="0 0 24 24"><path d="M4 17l6-6-6-6M12 19h8"/></svg>',
    folder: '<svg class="st-ico" viewBox="0 0 24 24"><path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z"/></svg>',
    chart: '<svg class="st-ico" viewBox="0 0 24 24"><path d="M4 19h16M7 16v-5M12 16V7M17 16v-8"/></svg>',
    cpu: '<svg class="st-ico" viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 1v5M15 1v5M9 18v5M15 18v5M1 9h5M1 15h5M18 9h5M18 15h5"/></svg>',
    clock: '<svg class="st-ico" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
    shuffle: '<svg class="st-ico" viewBox="0 0 24 24"><path d="M16 3h5v5M4 20L21 3M21 16v5h-5M15 15l6 6M4 4l5 5"/></svg>',
    sliders: '<svg class="st-ico" viewBox="0 0 24 24"><path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/></svg>',
    panelRight: '<svg class="st-ico" viewBox="0 0 24 24"><rect x="3" y="3" width="18" height="18" rx="2"/><path d="M15 3v18"/></svg>',
    history: '<svg class="st-ico" viewBox="0 0 24 24"><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5M12 7v5l3 2"/></svg>',
    wrench: '<svg class="st-ico" viewBox="0 0 24 24"><path d="M14.7 6.3a4 4 0 0 0-5.4 5.4l-5.6 5.6a2 2 0 1 0 2.8 2.8l5.6-5.6a4 4 0 0 0 5.4-5.4l-2.2 2.2-2.8-2.8 2.2-2.2z"/></svg>',
    msg: '<svg class="st-ico" viewBox="0 0 24 24"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>',
    list: '<svg class="st-ico" viewBox="0 0 24 24"><path d="M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01"/></svg>',
    scale: '<svg class="st-ico" viewBox="0 0 24 24"><path d="M12 3v18M5 7h14M6 7l-3 7h6l-3-7zM18 7l-3 7h6l-3-7zM8 21h8"/></svg>',
    send: '<svg class="st-ico" viewBox="0 0 24 24"><path d="M22 2L11 13M22 2l-7 20-4-9-9-4 20-7z"/></svg>',
    stop: '<svg class="st-ico" viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>',
    menu: '<svg class="st-ico" viewBox="0 0 24 24"><path d="M4 6h16M4 12h16M4 18h16"/></svg>',
    down: '<svg class="st-ico" viewBox="0 0 24 24"><path d="M12 5v14M5 12l7 7 7-7"/></svg>',
    globe: '<svg class="st-ico" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/></svg>',
    shield: '<svg class="st-ico" viewBox="0 0 24 24"><path d="M12 2l7 4v6c0 5-3.5 8.5-7 10-3.5-1.5-7-5-7-10V6l7-4z"/></svg>',
    code: '<svg class="st-ico" viewBox="0 0 24 24"><path d="M16 18l6-6-6-6M8 6l-6 6 6 6"/></svg>',
  };

  function $(id) { return document.getElementById(id); }

  function getAuthHeaders() {
    const h = { 'Content-Type': 'application/json' };
    try {
      const qs = new URLSearchParams(location.search);
      const t = qs.get('t') || localStorage.getItem('atok') || '';
      if (t) {
        h['Authorization'] = 'Bearer ' + t;
        h['x-local-token'] = t;
      }
    } catch (_e) {}
    return h;
  }

  function escHtml(s) {
    return String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }

  /* 1. Replace raw system Emoji chrome with crisp 1.75px Lucide SVGs */
  function upgradeIcons() {
    const map = [
      ['menuBtn', SVG.menu],
      ['settingsBtn', SVG.sliders],
      ['newBtn', SVG.plus + '<span>新建对话</span>'],
      ['wbBtn', SVG.bot + '<span>智体</span>'],
      ['cmdBtn', SVG.terminal + '<span>命令</span>'],
      ['treeBtn', SVG.folder + '<span>文件</span>'],
      ['usageBtn', SVG.chart + '<span>用量</span>'],
      ['jobBtn', SVG.cpu + '<span>任务</span><span id="jobDot"></span>'],
      ['taskBtn', SVG.clock + '<span>定时</span>'],
      ['relayBtn', SVG.shuffle + '<span>中转站网关</span>'],
      ['wbTopBtn', SVG.bot],
      ['attachBtn', SVG.plus],
      ['send', SVG.send + '<span>发送</span>'],
      ['stop', SVG.stop + '<span>停</span>'],
      ['toBot', SVG.down],
      ['councilPill', SVG.scale + '<span>议会</span>'],
    ];
    for (const [id, html] of map) {
      const el = $(id);
      if (el) el.innerHTML = html;
    }
    const sIc = document.querySelector('#searchBox .ic');
    if (sIc) sIc.innerHTML = SVG.search;

    document.querySelectorAll('#modeBar .mpill').forEach((btn) => {
      const m = btn.dataset.mode;
      if (m === 'agent') btn.innerHTML = SVG.wrench + '<span>Agent</span>';
      else if (m === 'chat') btn.innerHTML = SVG.msg + '<span>纯对话</span>';
      else if (m === 'plan') btn.innerHTML = SVG.list + '<span>Plan</span>';
    });
  }

  /* 2. Mount 0.2s Classic Rollback Pill + Right Inspector Toggle */
  function mountStudioControls() {
    const brand = document.querySelector('#side .brand');
    const setBtn = $('settingsBtn');
    if (brand && setBtn && !$('stClassicBtn')) {
      const btn = document.createElement('button');
      btn.id = 'stClassicBtn';
      btn.type = 'button';
      btn.className = 'st-classic-pill';
      btn.title = '0.2 秒无损切回只读经典版界面（随时可切回 Studio，不中断后台任务）';
      btn.innerHTML = SVG.history + '<span>经典版</span>';
      btn.onclick = async () => {
        if (!confirm('确定要切换到经典版界面吗？（不会中断后台任务，可随时切回 Studio）')) return;
        try {
          await fetch('/api/ui/edition', {
            method: 'POST',
            headers: getAuthHeaders(),
            body: JSON.stringify({ edition: 'classic' }),
          });
        } catch (_e) {}
        const u = new URL(location.href);
        u.searchParams.delete('ui');
        location.href = u.toString();
      };
      brand.insertBefore(btn, setBtn);
    }

    const header = document.querySelector('#main > header');
    if (header && !$('stInspTopBtn')) {
      const ib = document.createElement('button');
      ib.id = 'stInspTopBtn';
      ib.type = 'button';
      ib.className = 'iconbtn';
      ib.title = '展开/收起右侧执行检查器';
      ib.innerHTML = SVG.panelRight;
      ib.onclick = () => toggleInspector();
      header.appendChild(ib);
    }
  }

  /* 3. Wrap bottom controls into Floating Command Composer + Paste/Drop Upload */
  function mountFloatingComposer() {
    const main = $('main');
    const chips = $('chips');
    const modeBar = $('modeBar');
    const busyBar = $('busyBar');
    const footer = main ? main.querySelector(':scope > footer') : null;
    if (!main || !footer || $('stComposerDock')) return;

    const dock = document.createElement('div');
    dock.id = 'stComposerDock';
    main.insertBefore(dock, chips || modeBar || footer);
    if (chips) dock.appendChild(chips);
    if (modeBar) dock.appendChild(modeBar);
    if (busyBar) dock.appendChild(busyBar);
    dock.appendChild(footer);
    const existingMascot = $('chatMascotLayer');
    if (existingMascot && existingMascot.parentElement !== dock) {
      dock.appendChild(existingMascot);
      existingMascot.dataset.anchored = 'dock';
    }

    // Upload ownership lives solely in index.html; studio-ui only toggles drag highlight.
    dock.addEventListener('dragover', (e) => {
      e.preventDefault();
      dock.classList.add('st-dragover');
    });
    dock.addEventListener('dragleave', () => dock.classList.remove('st-dragover'));
    dock.addEventListener('drop', () => dock.classList.remove('st-dragover'));
  }

  /* 4. Live-Updating Right Execution Inspector Drawer (440px + Backdrop Mask + 44px Close) */
  let activeToolEl = null;

  function ensureInspector() {
    let mask = $('stInspectorMask');
    if (!mask) {
      mask = document.createElement('div');
      mask.id = 'stInspectorMask';
      mask.onclick = () => toggleInspector(false);
      document.body.appendChild(mask);
    }
    let el = $('stInspector');
    if (el) return el;
    el = document.createElement('aside');
    el.id = 'stInspector';
    el.innerHTML =
      '<div class="sti-hd">' +
      SVG.panelRight +
      '<span id="stiTitle">执行检查器</span><span style="flex:1"></span>' +
      '<button type="button" class="st-classic-pill" id="stiInlineToggle" style="display:none">行内展开</button>' +
      '<button type="button" class="iconbtn" id="stiClose" aria-label="关闭检查器" style="width:44px;height:44px">✕</button></div>' +
      '<div class="sti-bd" id="stiBody"><div style="color:var(--dim);font-size:13px">点击对话中的任意一条工具回执，即可在此实时查看格式化入参、流式输出与门禁诊断。</div></div>';
    document.body.appendChild(el);
    $('stiClose').onclick = () => toggleInspector(false);
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && el.classList.contains('on')) toggleInspector(false);
    });
    return el;
  }

  function toggleInspector(force) {
    const el = ensureInspector();
    const mask = $('stInspectorMask');
    const next = typeof force === 'boolean' ? force : !el.classList.contains('on');
    el.classList.toggle('on', next);
    if (mask) mask.classList.toggle('on', next);
    if (!next) activeToolEl = null;
  }

  function renderToolToInspector(toolEl) {
    if (!toolEl) return;
    const nm = (toolEl.querySelector('.nm') || {}).textContent || '工具调用';
    const st = (toolEl.querySelector('.st') || {}).textContent ||
      (toolEl.classList.contains('done') ? '已完成' : toolEl.classList.contains('err') ? '失败' : '执行中');
    const argsRaw = (toolEl.querySelector('.nm') || {}).title || '';
    const nextResEl = toolEl.nextElementSibling && toolEl.nextElementSibling.classList.contains('toolres')
      ? toolEl.nextElementSibling
      : null;
    const nextRes = nextResEl ? (nextResEl.textContent || '') : '';

    $('stiTitle').textContent = nm;
    const inlineBtn = $('stiInlineToggle');
    if (inlineBtn) {
      inlineBtn.style.display = nextResEl ? 'inline-flex' : 'none';
      inlineBtn.textContent = (nextResEl && nextResEl.classList.contains('on')) ? '收起行内' : '行内展开';
      inlineBtn.onclick = () => {
        if (!nextResEl) return;
        nextResEl.classList.toggle('on');
        inlineBtn.textContent = nextResEl.classList.contains('on') ? '收起行内' : '行内展开';
      };
    }

    let prettyArgs = argsRaw;
    try {
      if (argsRaw.trim().startsWith('{') || argsRaw.trim().startsWith('[')) {
        prettyArgs = JSON.stringify(JSON.parse(argsRaw), null, 2);
      }
    } catch (_e) {}

    $('stiBody').innerHTML =
      '<div class="sti-sec"><div class="sti-k"><span>状态</span><span>' + escHtml(st) + '</span></div>' +
      '<div style="font-family:var(--font-mono);font-size:12.5px">' + escHtml(nm) + '</div></div>' +
      (prettyArgs
        ? '<div class="sti-sec"><div class="sti-k"><span>调用参数</span></div><pre>' + escHtml(prettyArgs) + '</pre></div>'
        : '') +
      '<div class="sti-sec"><div class="sti-k"><span>执行输出 / 门禁诊断</span>' +
      '<button type="button" class="st-classic-pill" id="stiCopyOut">复制</button></div>' +
      '<pre>' + escHtml(nextRes || '(暂无输出或正在执行中…)') + '</pre></div>';

    const copyBtn = $('stiCopyOut');
    if (copyBtn) {
      copyBtn.onclick = () => {
        navigator.clipboard.writeText(nextRes || prettyArgs || '').catch(() => {});
        copyBtn.textContent = '已复制 ✓';
        setTimeout(() => { copyBtn.textContent = '复制'; }, 1200);
      };
    }
  }

  function openToolInInspector(toolEl) {
    ensureInspector();
    activeToolEl = toolEl;
    renderToolToInspector(toolEl);
    toggleInspector(true);
  }

  function bindInspectorDelegation() {
    const log = $('log');
    if (!log) return;
    // Use bubble phase (NO capture hijack!) so inner buttons keep working
    log.addEventListener('click', (e) => {
      const inspTrigger = e.target.closest('[data-open-inspector]');
      if (inspTrigger) {
        const hostTool = inspTrigger.closest('.tl-item')?.querySelector('.tool') || inspTrigger.closest('.tool');
        if (hostTool) openToolInInspector(hostTool);
        return;
      }
      if (e.target.closest('button, a, input')) return;
      const toolEl = e.target.closest('.tool');
      if (toolEl) {
        // Phase 5b micro-timeline tool cards expand inline smoothly; never collapse their drawer here.
        if (toolEl.classList.contains('tl-tool')) return;
        // Keep compact chat stream by closing accidental inline toggle when opening inspector
        const nextRes = toolEl.nextElementSibling;
        if (nextRes && nextRes.classList && nextRes.classList.contains('toolres')) {
          nextRes.classList.remove('on');
        }
        openToolInInspector(toolEl);
      }
    });

    // Live-update open inspector drawer whenever tool output streams in
    if (window.__AGY_HOOKS__) {
      window.__AGY_HOOKS__.onToolUpdate((toolEl) => {
        const insp = $('stInspector');
        if (insp && insp.classList.contains('on') && activeToolEl === toolEl) {
          renderToolToInspector(toolEl);
        }
      });
    }
  }

  /* 5. Flicker-Free Hero Welcome Screen (respects session loading & error .tip) */
  let sessionLoading = false;

  function renderHeroIfEmpty() {
    const log = $('log');
    if (!log) return;
    const hasMsgs = log.querySelector('.msg');
    const existingHero = log.querySelector('.st-hero');
    if (sessionLoading || hasMsgs) {
      if (existingHero) existingHero.remove();
      return;
    }
    // Never hide token gate / offline / error tips!
    const tip = log.querySelector('.tip');
    if (tip) {
      const txt = (tip.textContent || '').trim();
      const isBenignEmpty = !txt || /开始新对话|发条消息|会话已就绪/.test(txt);
      if (!isBenignEmpty) {
        if (existingHero) existingHero.remove();
        tip.style.display = '';
        return;
      }
      tip.style.display = 'none';
    }
    if (existingHero) return;

    const hero = document.createElement('div');
    hero.className = 'st-hero';
    hero.innerHTML =
      '<div class="st-hero-badge">' + SVG.sparkles + '<span>Antigravity Studio · SQLite WAL + 原子门禁</span></div>' +
      '<h1>你的私人全栈 Agent 工作台</h1>' +
      '<p>官方独立额度池、多协议高倍率中转、15fps 冻结渲染与锁屏安全审批已全部就位。随时开始一项任务：</p>' +
      '<div class="st-hero-grid">' +
      '<button type="button" class="st-hero-card" data-prompt="帮我审查当前项目的架构与近期改动，指出潜在风险并给出精简优化方案。"><div class="hc-t">' + SVG.code + '<span>代码重构与审查</span></div><div class="hc-d">落盘前硬语法门禁 + 持久化单 Hunk 撤回保护</div></button>' +
      '<button type="button" class="st-hero-card" data-prompt="帮我联网深度调研并对比最新开源方案，输出带一手来源链接的结论表："><div class="hc-t">' + SVG.globe + '<span>多引擎深度联网调研</span></div><div class="hc-d">五级容灾搜索 + Lightpanda 渲染 + /llms.txt 整站速读</div></button>' +
      '<button type="button" class="st-hero-card" data-prompt="请就下面这个问题发起多模型交叉评审，列出各方分歧并给出最终建议："><div class="hc-t">' + SVG.scale + '<span>多模型议会交叉评审</span></div><div class="hc-d">点亮下方「议会」胶囊，并发拉起多模型盲审互怼</div></button>' +
      '<button type="button" class="st-hero-card" data-prompt="帮我排查本机服务状态、日志报错与磁盘内存占用，列出最值得处理的项。"><div class="hc-t">' + SVG.shield + '<span>系统排障与文件处理</span></div><div class="hc-d">全链路隐私脱敏护盾 + 锁屏不断流人工审批</div></button>' +
      '</div>';
    hero.querySelectorAll('.st-hero-card').forEach((card) => {
      card.onclick = () => {
        const inp = $('inp');
        if (!inp) return;
        inp.value = card.dataset.prompt || '';
        inp.dispatchEvent(new Event('input', { bubbles: true }));
        inp.focus();
      };
    });
    log.appendChild(hero);
  }

  function observeLogForHero() {
    const log = $('log');
    if (!log) return;
    if (window.__AGY_HOOKS__) {
      window.__AGY_HOOKS__.onSessionLoading((flag) => {
        sessionLoading = !!flag;
        if (!sessionLoading) renderHeroIfEmpty();
      });
    }
    const obs = new MutationObserver(() => {
      if (!sessionLoading) renderHeroIfEmpty();
    });
    obs.observe(log, { childList: true });
    setTimeout(renderHeroIfEmpty, 400);
  }

  /* 6. Native-Hook Settings Enhancement (A1 Notify w/ Bark + Telegram + Clear + Errors) */
  function mountSettingsEnhancements(setBody) {
    if (!setBody || setBody.querySelector('#stNotifyCard')) return;
    const thNames = {
      dark: 'Obsidian 曜石',
      light: 'Porcelain 白瓷',
      midnight: 'Nordic 极夜',
      forest: 'Emerald 松石',
      sunset: 'Warm Dusk 暖金',
    };
    setBody.querySelectorAll('#thBox [data-th]').forEach((el) => {
      const k = el.dataset.th;
      if (thNames[k]) {
        const sp = el.querySelector('span:last-child') || el;
        if (sp && sp.childNodes.length <= 2) sp.textContent = thNames[k];
      }
    });

    const card = document.createElement('div');
    card.id = 'stNotifyCard';
    card.style.cssText = 'background:var(--bg3);border:1px solid var(--line2);border-radius:12px;padding:12px;display:flex;flex-direction:column;gap:8px';
    card.innerHTML =
      '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px">' +
      '<span class="lbl2" style="margin:0;color:var(--acc2)">A1 锁屏安全推送（高危审批深链 · 支持断流挂起恢复）</span>' +
      '<span id="stNotifyStat" style="font-size:11px;color:var(--dim2)">加载中…</span></div>' +
      '<input class="inp2" id="stPubUrl" placeholder="公网 HTTPS 访问基址（如 https://ai.example.com）" style="width:100%;font-size:12px">' +
      '<input class="inp2" id="stBarkUrl" placeholder="Bark 推送 URL（留空保留原配置，点清空可删除）" style="width:100%;font-size:12px">' +
      '<div style="display:flex;gap:6px">' +
      '<input class="inp2" id="stTgTok" placeholder="Telegram Bot Token（可选）" style="flex:1;font-size:12px">' +
      '<input class="inp2" id="stTgChat" placeholder="TG Chat ID" style="width:130px;font-size:12px">' +
      '</div>' +
      '<div style="display:flex;gap:8px;flex-wrap:wrap">' +
      '<button type="button" class="btn sm" id="stNotifySave" style="width:auto">保存推送配置</button>' +
      '<button type="button" class="btn ghost sm" id="stNotifyTest" style="width:auto">发送测试推送</button>' +
      '<button type="button" class="btn ghost sm" id="stNotifyClear" style="width:auto">清空渠道</button>' +
      '<button type="button" class="btn ghost sm" id="stSwitchClassicInSet" style="width:auto;margin-left:auto">切回只读经典版</button>' +
      '</div>';
    setBody.appendChild(card);

    const refreshStat = (d) => {
      if (!d) return;
      if ($('stPubUrl') && d.public_base_url !== undefined) $('stPubUrl').value = d.public_base_url || '';
      if ($('stNotifyStat')) {
        $('stNotifyStat').textContent = (d.bark_configured ? 'Bark 已配' : 'Bark 未配') + ' · ' + (d.telegram_configured ? 'TG 已配' : 'TG 未配');
      }
    };

    fetch('/api/notify/config', { headers: getAuthHeaders() })
      .then((r) => (r.ok ? r.json() : null))
      .then(refreshStat)
      .catch(() => {});

    $('stNotifySave').onclick = async () => {
      const body = { public_base_url: ($('stPubUrl').value || '').trim() };
      const bv = ($('stBarkUrl').value || '').trim();
      const tt = ($('stTgTok').value || '').trim();
      const tc = ($('stTgChat').value || '').trim();
      if (bv) body.bark_url = bv;
      if (tt) body.telegram_bot_token = tt;
      if (tc) body.telegram_chat_id = tc;
      const r = await fetch('/api/notify/config', { method: 'POST', headers: getAuthHeaders(), body: JSON.stringify(body) });
      const d = await r.json().catch(() => ({}));
      if (r.ok) {
        refreshStat(d);
        $('stNotifyStat').textContent += ' · 已保存 ✓';
      } else {
        $('stNotifyStat').textContent = '保存失败: ' + (d.error || r.status);
      }
    };
    $('stNotifyClear').onclick = async () => {
      if (!confirm('清空已保存的 Bark 与 Telegram 推送凭据？')) return;
      const r = await fetch('/api/notify/config', {
        method: 'POST',
        headers: getAuthHeaders(),
        body: JSON.stringify({ bark_url: '', telegram_bot_token: '', telegram_chat_id: '' }),
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok) {
        if ($('stBarkUrl')) $('stBarkUrl').value = '';
        if ($('stTgTok')) $('stTgTok').value = '';
        if ($('stTgChat')) $('stTgChat').value = '';
        refreshStat(d);
        $('stNotifyStat').textContent = '已清空推送渠道';
      }
    };
    $('stNotifyTest').onclick = async () => {
      const r = await fetch('/api/notify/test', { method: 'POST', headers: getAuthHeaders(), body: '{}' });
      const d = await r.json().catch(() => ({}));
      if (d.sent && d.sent.length) {
        $('stNotifyStat').textContent = '推送成功: ' + d.sent.join(', ');
      } else if (d.errors && d.errors.length) {
        $('stNotifyStat').textContent = '推送失败: ' + d.errors.join(' | ');
      } else {
        $('stNotifyStat').textContent = d.error || '未配置推送渠道';
      }
    };
    $('stSwitchClassicInSet').onclick = () => {
      const b = $('stClassicBtn');
      if (b) b.click();
    };
  }

  function enhanceSettingsModal() {
    if (window.__AGY_HOOKS__) {
      window.__AGY_HOOKS__.onOpenSettings(mountSettingsEnhancements);
    }
  }

  let _studioMounted = false;

  function bootStudio() {
    if (_studioMounted) return false;
    _studioMounted = true;
    document.documentElement.classList.add('studio-ui');
    upgradeIcons();
    mountStudioControls();
    mountFloatingComposer();
    ensureInspector();
    bindInspectorDelegation();
    observeLogForHero();
    enhanceSettingsModal();
    return true;
  }

  window.__AGY_STUDIO_UI__ = {
    mount: bootStudio,
    isMounted: () => _studioMounted,
  };

  // Explicit handoff from boot.js (no DOMContentLoaded listener race).
  if (window.__AGY_STUDIO_UI_PENDING_MOUNT__) {
    bootStudio();
  }
})();
