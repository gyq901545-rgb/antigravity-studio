/**
 * Settings Panel, Font/Width/Density Sliders, Privacy Shield, Sync & MCP/Plugins (Phase 4b ESM).
 */
import { hdrs, getToken } from '../core/api-auth.js';
import { $, toast, esc } from '../core/dom-events.js';
import { CFG, store } from '../core/store.js';
import {
  applyCfg, saveCfg, patchCfg, avatarHtml, renderAcctCard,
  mountThemeControls, openThemeStudio, normalizeCanonicalUploadPath,
} from './theme-studio.js';
import { renderModeBadge, openExecutionModePicker, curMode, setConfig, triggerSafeWebReload } from './status-bar.js';
import { fillModels, refreshSessions } from './sessions.js';
import { prepareImageForUpload, uploadRawBinary } from './composer.js';
import { mountAccountSlotsAndLogin } from './providers-modal.js';

/** 独立登录页 URL：凭据只放 # 片段，不进服务器访问日志 */
function gateHref(u, rid){
  const base = (typeof window !== 'undefined' && window.__AGY_BASE__) || '';
  let href = base + '/static/oauth-gate.html?u=' + encodeURIComponent(u || '') + '&rid=' + encodeURIComponent(rid || 0);
  let tok = '';
  try{ tok = getToken() || ''; }catch(e){}
  if (tok) href += '#t=' + encodeURIComponent(tok);
  return href;
}

export function openSettings(){
  const b = $('setBody');
  b.innerHTML = '';
  // 外观
  b.innerHTML += '<div><div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:6px"><span class="lbl2" style="margin:0">主题</span><button type="button" class="btn ghost sm" id="openThemeStudioFromSet" style="width:auto">打开主题调色板 · 传图取色</button></div><div class="themes" id="thBox"></div></div>';
  // 强调色
  b.innerHTML += '<div><span class="lbl2">强调色</span><div class="swatches" id="acBox"></div></div>';
  // 滑杆
  b.innerHTML +=
    '<div><div class="setrow"><div><div class="k">字号</div>' +
    '<div class="v">当前 <span id="fsVal"></span> px</div></div>' +
    '<input type="range" id="fsRng" min="13" max="20" step="1"></div>' +
    '<div class="setrow"><div><div class="k">消息宽度</div>' +
    '<div class="v">当前 <span id="mwVal"></span>%</div></div>' +
    '<input type="range" id="mwRng" min="60" max="100" step="5"></div>' +
    '<div class="setrow"><div><div class="k">侧栏宽度</div>' +
    '<div class="v">当前 <span id="swVal"></span> px</div></div>' +
    '<input type="range" id="swRng" min="220" max="380" step="10"></div></div>';
  // 密度
  b.innerHTML += '<div><span class="lbl2">间距</span><div class="swatches" id="dnBox">' +
    ['compact','normal','loose'].map(d =>
      '<div class="btn sm" data-dn="'+d+'" style="flex:1">' +
      ({compact:'紧凑',normal:'标准',loose:'宽松'})[d] + '</div>').join('') +
    '</div></div>';
  // 开关
  b.innerHTML += '<div>' +
    [['showThinking','显示思考过程'],['showTools','显示工具调用'],
     ['markdown','Markdown + KaTeX 公式渲染']].map(([k,label]) =>
      '<div class="setrow"><div class="k">'+label+'</div>' +
      '<div class="toggle" data-tg="'+k+'"></div></div>').join('') +
    '<div class="setrow"><div><div class="k">操作权限：常设授权</div>' +
    '<div class="v">所有模型及子代理免操作审批；保留日志、备份及环境硬限制。</div></div></div>' +
    '<div class="setrow"><div><div class="k">发送键</div>' +
    '<div class="v">Enter 或 Ctrl+Enter</div></div>' +
    '<div class="swatches" style="flex:0 0 auto">' +
    '<div class="btn sm" data-sk="enter" style="width:auto">Enter</div>' +
    '<div class="btn sm" data-sk="ctrl" style="width:auto">Ctrl+↵</div>' +
    '</div></div></div>' +
    '<div style="background:var(--bg3);border:1px solid var(--line2);border-radius:12px;padding:11px 13px;display:flex;flex-direction:column;gap:8px">' +
    '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px">' +
    '<span class="lbl2" style="margin:0;color:var(--ok)">🛡️ 全局中转隐私护盾（全中转站通用 · 零降智）</span>' +
    '<span style="font-size:11px;color:var(--dim2)">官方池直连不经过</span></div>' +
    '<div class="setrow"><div><div class="k">本机可逆替身护盾（默认开启）</div>' +
    '<div class="v">密钥/密码/Cookie/IP/邮箱/钱包/隐私词出站替换、流式还原，保缓存</div></div>' +
    '<div class="toggle" data-tg="privacyShield"></div></div>' +
    '<div class="setrow"><div><div class="k">不可信中转防偷钥匙 / 防预言机闸</div>' +
    '<div class="v">禁读 ~/.ssh、providers.json 等受保护文件（关闭后允许读写全部本地文件，保留 bash 禁调 agy --print）</div></div>' +
    '<div class="toggle" data-tg="privacyStrictTools"></div></div>' +
    '<div style="display:flex;flex-direction:column;gap:5px">' +
    '<div style="font-size:12px;color:var(--dim)">自定义隐私词典（每行或逗号分隔：真实姓名、私人域名、项目代号、常用账号）</div>' +
    '<textarea class="inp2" id="pvWatchInp" rows="3" placeholder="例如：\nmy-private-domain.xyz\n张三\n内部项目代号" style="width:100%;resize:vertical;font-size:12px;line-height:1.5">' +
    esc((Array.isArray(CFG.privacyWatchlist) ? CFG.privacyWatchlist : []).join('\n')) + '</textarea>' +
    '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px">' +
    '<span style="font-size:11px;color:var(--dim2)">同会话+同中转固定映射，跨中转独立盐防关联</span>' +
    '<button class="btn sm" id="pvWatchSave" style="width:auto">保存隐私词典</button></div></div></div>';

  // 账户与头像
  const authOpts = (store.AUTH_METHODS.length ? store.AUTH_METHODS : [
    {id:'oauth-personal', name:'Log in with Google'},
    {id:'oauth-business', name:'Log in with Gemini Enterprise'},
    {id:'gemini-api-key', name:'Gemini API key'},
    {id:'agent-platform', name:'Gemini Enterprise Agent Platform'}
  ]);
  const curEmail = (store.ACCT_INFO && store.ACCT_INFO.email) || '';
  const hasAuthFlow = Boolean(store.ACCT_INFO && store.ACCT_INFO.loginActive);
  const loginErr = (!hasAuthFlow && store.ACCT_INFO && store.ACCT_INFO.loginError) ? store.ACCT_INFO.loginError : '';
  const runTag = (store.ACCT_INFO && store.ACCT_INFO.loginRunId) ? (' · 会话 #' + store.ACCT_INFO.loginRunId) : '';
  b.insertAdjacentHTML('afterbegin',
    '<div style="background:var(--bg3);border:1px solid var(--line2);' +
    'border-radius:12px;padding:12px 13px;display:flex;flex-direction:column;gap:10px">' +
    '<div style="display:flex;align-items:center;gap:11px">' +
    '<div id="avPrev">' + avatarHtml(true, 48) + '</div>' +
    '<div style="flex:1;min-width:0">' +
    '<div style="font-weight:700;font-size:14px">' + esc((CFG.userName||'你').trim() || '我的账号') + '</div>' +
    '<div style="font-size:12px;color:var(--acc);margin-top:2px;word-break:break-all">' +
    (curEmail ? ('📧 ' + esc(curEmail)) : '<span style="color:var(--dim2)">未检测到已登录邮箱</span>') + '</div>' +
    '<div style="font-size:11.5px;color:var(--dim2);margin-top:2px">' +
    esc((store.TIER && store.TIER.name) ? ('当前档位：' + store.TIER.name) : 'Antigravity 账户') +
    (store.ACCT_INFO && store.ACCT_INFO.projectId ? (' · 项目 ' + esc(store.ACCT_INFO.projectId)) : '') +
    (CFG.userNote ? (' · ' + esc(CFG.userNote)) : '') + '</div>' +
    '</div>' +
    (store.TIER && store.TIER.upgradeUri ? '<a href="'+esc(store.TIER.upgradeUri)+'" target="_blank" ' +
    'style="font-size:12px;color:var(--acc);text-decoration:none;flex:0 0 auto">升级 →</a>' : '') +
    '</div>' +
    '<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center">' +
    '<button class="btn sm" id="avUpBtn" style="width:auto">📷 上传头像</button>' +
    '<button class="btn ghost sm" id="avClrBtn" style="width:auto">重置</button>' +
    ['😎','🚀','🐱','🦊','✨'].map(em =>
      '<button class="btn ghost sm av-em" data-em="'+em+'" style="width:auto;padding:4px 8px">'+em+'</button>'
    ).join('') +
    '</div>' +
    '<div style="display:flex;gap:6px">' +
    '<input class="inp2" id="profName" placeholder="显示昵称（如：你的名字）" value="'+esc(CFG.userName||'')+'" style="flex:1">' +
    '<input class="inp2" id="profNote" placeholder="备注（可选）" value="'+esc(CFG.userNote||'')+'" style="flex:1.2">' +
    '<button class="btn sm" id="profSave" style="width:auto">保存</button>' +
    '</div>' +
    '<div id="setVfySlot"></div>' +
    '<div id="agySlotsCard" style="border-top:1px solid var(--line);padding-top:9px;display:flex;flex-direction:column;gap:8px">' +
    '<button type="button" class="btn sm" id="openAccountCenterFromSet" style="width:100%;background:var(--acc);border-color:var(--acc);color:#061322;font-weight:700">🛡️ 打开统一账号与配额中心 v2（后台零打断绑号 · 推荐切号 · 审计与金库）→</button>' +
    '<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap">' +
    '<span class="lbl2" style="margin:0;color:var(--acc)">🛡️ 独立指纹槽位与国家硬锁（防跨国封号）</span>' +
    '<span id="slotMetaBadge" style="font-size:11px;color:var(--dim2)">' +
    esc(((store.ACCT_INFO && store.ACCT_INFO.regionLabel) || '加载中…') + (store.ACCT_INFO && store.ACCT_INFO.installationIdShort ? (' · 指纹 ' + store.ACCT_INFO.installationIdShort) : '')) +
    '</span></div>' +
    '<div id="slotDangerBanner" style="display:none;background:rgba(239,68,68,.18);border:2px solid #ef4444;color:#fecaca;border-radius:10px;padding:10px 12px;font-size:12.5px;font-weight:600;line-height:1.55;box-shadow:0 0 0 3px rgba(239,68,68,.18)"></div>' +
    '<div id="agySlotsList" style="display:flex;flex-direction:column;gap:6px"></div>' +
    '<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap">' +
    '<span style="font-size:11px;color:var(--dim2);line-height:1.45;flex:1;min-width:180px">' +
    '每个槽位<strong>永久硬锁单一国家 IP</strong>（2 个仅限🇺🇸美国 + 2 个仅限🇯🇵日本）与独立设备指纹 <code>installation_id</code>。若选错国家或异国代理离线，系统会直接<strong>红色强警报阻断</strong>，绝不静默串国！' +
    '</span>' +
    '<button class="btn ghost sm" id="slotAddBtn" style="width:auto">+ 新增槽位</button>' +
    '</div></div>' +
    '<div style="border-top:1px solid var(--line);padding-top:9px;display:flex;flex-direction:column;gap:8px">' +
    '<span class="lbl2" style="margin:0">当前槽位 Google 登录管理（agy acp --login）</span>' +
    '<div style="display:flex;gap:6px;flex-wrap:wrap">' +
    '<button class="btn sm" id="acctSwitchBtn" style="flex:1;min-width:150px">🔄 更换当前槽位账号</button>' +
    '<button class="btn ghost sm" id="acctLogoutBtn" style="width:auto;color:var(--err);border-color:var(--err)">退出登录</button>' +
    '</div>' +
    '<div style="display:flex;gap:6px;flex-wrap:wrap">' +
    '<select id="authMethSel" class="inp2" style="flex:1;min-width:160px">' +
    authOpts.map(m => '<option value="'+esc(m.id)+'">'+esc(m.name||m.id)+'</option>').join('') +
    '</select>' +
    '<button class="btn ghost sm" id="acctAuthBtn" style="width:auto">🔑 重新登录</button>' +
    '</div>' +
    '<a href="' + esc(gateHref('', 0)) + '" target="_blank" rel="noopener" class="btn sm" style="display:block;text-align:center;text-decoration:none;background:var(--acc);border-color:var(--acc);color:#fff">🪟 独立登录页 · 换号 / 账号已满 8 个用这里 →</a>' +
    '<div style="font-size:11.5px;color:var(--dim2);line-height:1.5">独立页面，可把链接复制到无痕/私密窗口打开；页里没有现成链接时会自动向面板申请一条新的，不受本机已满的 Google 账号列表影响。</div>' +
    (loginErr ? (
      '<div style="background:rgba(255,95,109,.1);border:1px solid var(--err);border-radius:10px;padding:9px 11px;font-size:12px;display:flex;flex-direction:column;gap:7px">' +
      '<div style="color:var(--err);line-height:1.5">⚠️ 上次登录未成功：' + esc(loginErr) + '</div>' +
      '<button class="btn sm" id="acctRetryBtn" style="width:auto;align-self:flex-start">🔄 重新生成新的 Google 登录链接</button>' +
      '</div>'
    ) : '') +
    '<div id="authUrlBox" style="display:' + (hasAuthFlow ? 'flex' : 'none') +
    ';flex-direction:column;gap:8px;background:var(--bg);border:1px solid var(--acc);border-radius:10px;padding:10px 11px;font-size:12px">' +
    '<div style="font-weight:600;color:var(--acc)">Google 授权码登录（3 步完成，不会自动跳回' + esc(runTag) + '）</div>' +
    (store.ACCT_INFO && store.ACCT_INFO.authUrl ? (
      '<div style="display:flex;gap:6px;flex-wrap:wrap">' +
      '<a href="' + esc(store.ACCT_INFO.authUrl) + '" target="_blank" rel="noopener" class="btn sm" style="flex:1;text-align:center;text-decoration:none">① 打开 Google 选择账号登录 →</a>' +
      '<button class="btn ghost sm" id="oauthCopyBtn" style="width:auto">📋 复制链接</button>' +
      '<button class="btn ghost sm" id="oauthCancelBtn" style="width:auto">取消</button>' +
      '</div>' +
      '<a href="' + esc(gateHref(store.ACCT_INFO.authUrl, store.ACCT_INFO.loginRunId)) + '" target="_blank" rel="noopener" class="btn sm" style="display:block;text-align:center;text-decoration:none;background:var(--acc);border-color:var(--acc);color:#fff">🪟 独立登录页 · 账号列表已满/换号用这个 →</a>'
    ) : (
      '<div style="display:flex;justify-content:space-between;align-items:center;gap:6px">' +
      '<span style="color:var(--dim2)">⏳ 正在向 Google 获取登录链接，请稍候…</span>' +
      '<button class="btn ghost sm" id="oauthCancelBtn" style="width:auto">取消</button></div>'
    )) +
    '<div style="font-size:11.5px;color:var(--dim2);line-height:1.6">' +
    '<b>①</b> 点上方蓝色按钮打开 Google 页面（每次点「切换」都会作废旧链接，务必用本次新链接），选择新账号并点「允许」。<br>' +
    '<b>⚠️</b> 如果 Google 账号选择页已经列满 8 个账号、加不进新号：<b>不要在这里硬点</b>，改点上面的「🪟 独立登录页」，在无痕/私密窗口里完成换号（那边是全新的空账号列表）。<br>' +
    '<b>②</b> 授权后 Google 会显示一串 <code>4/0A...</code> 授权码，点页面上的黑色 <b>「复制到剪贴板」</b>。<br>' +
    '<b>③</b> 回到这里把授权码粘贴到下方输入框，点 <b>「确认登录」</b>（无需等待自动跳转）。' +
    '</div>' +
    '<div style="display:flex;gap:6px;flex-wrap:wrap">' +
    '<input class="inp2" id="oauthCbInp" placeholder="③ 粘贴 4/0A... 授权码（或完整回调网址）" style="flex:1;min-width:180px">' +
    '<button class="btn ghost sm" id="oauthPasteBtn" style="width:auto">📋 粘贴并登录</button>' +
    '<button class="btn sm" id="oauthCbBtn" style="width:auto">确认登录</button>' +
    '</div>' +
    '<div id="oauthPollStat" style="font-size:11.5px;color:var(--dim2)">' +
    (store.ACCT_INFO && store.ACCT_INFO.authUrl
      ? '👉 复制授权码后粘贴到上面并点「确认登录」即可完成换号。'
      : (store.ACCT_INFO && store.ACCT_INFO.loginActive ? '⏳ 正在获取官方登录链接…' : '')) +
    '</div>' +
    '</div>' +
    '<div style="font-size:11px;color:var(--dim2);line-height:1.5">' +
    '提示：官方 <code>agy acp --login</code> 采用一次性授权码模式；若授权码提交报错，重新点「🔄 切换 Google 账号」生成新链接再授权即可。' +
    '</div></div></div>');

  // 运行时
  b.insertAdjacentHTML('beforeend',
    '<div><span class="lbl2">运行时（改后需重启 ACP）</span>' +
    '<div class="setrow"><div><div class="k">沙箱模式</div>' +
    '<div class="v">限制终端命令范围</div></div>' +
    '<div class="toggle' + (store.RT.sandbox?' on':'') + '" id="sbTg"></div></div>' +
    '<div class="setrow"><div><div class="k">Effort</div>' +
    '<div class="v">推理强度，留空用默认</div></div>' +
    '<select id="efSel" class="inp2" style="width:auto">' +
    ['','low','medium','high','xhigh','max'].map(v =>
      '<option value="'+v+'"'+(store.RT.effort===v?' selected':'')+'>' +
      (v||'默认')+'</option>').join('') + '</select></div>' +
    '<div style="margin-top:8px"><span class="lbl2">附加工作目录</span>' +
    '<div id="adList" style="display:flex;flex-direction:column;gap:5px;' +
    'margin-bottom:6px"></div>' +
    '<div style="display:flex;gap:6px">' +
    '<input class="inp2" id="adInp" placeholder="/root/Documents">' +
    '<button class="btn sm" id="adAdd" style="width:auto">加</button></div></div>' +
    '<div style="display:flex;gap:6px;margin-top:9px">' +
    '<button class="btn sm" id="rtSave" style="flex:1">保存并重启 ACP</button>' +
    '<button class="btn ghost sm" id="webReloadBtn" style="width:auto">重启 Web 服务</button>' +
    '</div><div style="font-size:11px;color:var(--dim2);margin-top:6px;text-align:right">WebUI 版本：2026.11.24-r18 / 2026.11.25-r19（DSHA 防掉模型 + 思考防丢抢救 + 双端实时全同步）</div></div>' +
    '<div id="peerSyncCard" style="background:var(--bg3);border:1px solid var(--line2);border-radius:12px;padding:11px 13px;display:flex;flex-direction:column;gap:8px;margin-top:10px">' +
    '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px">' +
    '<span class="lbl2" style="margin:0;color:var(--acc)">🔄 双端实时全同步（平板 ⇄ VPS）</span>' +
    '<span id="syncStatBadge" style="font-size:11px;color:var(--dim2)">加载中…</span></div>' +
    '<div style="font-size:11.5px;color:var(--dim2);line-height:1.5">聊天、思考过程、上传附件、共享记忆与工作区文档自动双向增量同步（排除密钥、日志、node_modules 与运行中服务源码）。</div>' +
    '<div class="setrow"><div><div class="k">开启实时全同步</div><div class="v">每 3 秒自动同步聊天与记忆</div></div><div class="toggle" id="syncEnTg"></div></div>' +
    '<div class="setrow"><div><div class="k">同步工作区文件</div><div class="v">冲突自动保留副本，绝不静默覆盖</div></div><div class="toggle" id="syncFilesTg"></div></div>' +
    '<input class="inp2" id="syncUrlInp" placeholder="远端 VPS 地址，如 https://workbench.example.com">' +
    '<input class="inp2" id="syncTokInp" type="password" placeholder="远端 VPS Token（留空保持不变）">' +
    '<input class="inp2" id="syncWsInp" placeholder="本机工作区同步目录">' +
    '<div id="syncDetailLine" style="font-size:11px;color:var(--dim2)"></div>' +
    '<div style="display:flex;gap:6px">' +
    '<button class="btn sm" id="syncSaveBtn" style="flex:1">保存同步设置</button>' +
    '<button class="btn ghost sm" id="syncNowBtn" style="width:auto">🔄 立即同步</button></div></div>');
  window.__AGY_HOOKS__.emitSettings(b);
  const openAcBtn = $('openAccountCenterFromSet');
  if (openAcBtn) openAcBtn.onclick = () => {
    if ($('setPanel')) $('setPanel').classList.remove('on');
    if (typeof window.openAccountCenter === 'function') window.openAccountCenter();
  };
  (async () => {
    try{
      const sr = await fetch('/api/sync/status', {headers: hdrs()});
      const sj = await sr.json();
      if (!sj || !sj.ok) return;
      const sc = sj.config || {}, ss = sj.stats || {};
      const enTg = $('syncEnTg'), fTg = $('syncFilesTg');
      if (enTg){ enTg.classList.toggle('on', !!sc.enabled); enTg.onclick = () => enTg.classList.toggle('on'); }
      if (fTg){ fTg.classList.toggle('on', sc.syncFiles !== false); fTg.onclick = () => fTg.classList.toggle('on'); }
      if ($('syncUrlInp')) $('syncUrlInp').value = sc.peerUrl || '';
      if ($('syncWsInp')) $('syncWsInp').value = sc.workspaceRoot || '';
      if ($('syncTokInp') && sc.hasToken) $('syncTokInp').placeholder = '已保存远端 Token（留空不变，填入则更新）';
      const badge = $('syncStatBadge');
      if (badge){
        const ago = ss.lastSyncAt ? (Math.max(0, Math.round(Date.now()/1000 - ss.lastSyncAt)) + 's 前') : '未同步';
        badge.textContent = !sc.enabled ? '未启用（可作为被同步中心）'
          : (ss.state === 'error' ? ('⚠️ ' + (ss.lastError || '失败').slice(0, 28))
          : ('✅ ' + ago + ' · ' + (ss.lastDurationMs || 0) + 'ms'));
        badge.style.color = ss.state === 'error' ? 'var(--err)' : (sc.enabled ? 'var(--ok)' : 'var(--dim2)');
      }
      const det = $('syncDetailLine');
      if (det){
        det.textContent = '会话 ' + (ss.sessionsSynced||0) + ' · 推/拉消息 ' + (ss.msgsPushed||0) + '/' + (ss.msgsPulled||0) +
          ' · 工作区文件 ' + (ss.workspaceFiles||0) + '（推/拉 ' + (ss.filesPushed||0) + '/' + (ss.filesPulled||0) +
          (ss.conflicts ? (' · 冲突副本 ' + ss.conflicts) : '') + '）';
      }
      const svBtn = $('syncSaveBtn');
      if (svBtn){
        svBtn.onclick = async () => {
          svBtn.disabled = true;
          try{
            const r2 = await fetch('/api/sync/config', {method:'POST', headers:hdrs(), body: JSON.stringify({
              enabled: enTg ? enTg.classList.contains('on') : false,
              syncFiles: fTg ? fTg.classList.contains('on') : true,
              peerUrl: ($('syncUrlInp') && $('syncUrlInp').value || '').trim(),
              peerToken: ($('syncTokInp') && $('syncTokInp').value || '').trim(),
              workspaceRoot: ($('syncWsInp') && $('syncWsInp').value || '').trim(),
            })});
            const j2 = await r2.json();
            if (!r2.ok || j2.error) throw new Error(j2.error || ('HTTP ' + r2.status));
            toast('✅ 双端同步设置已保存');
            openSettings();
          }catch(e){ toast('保存失败：' + e.message); }
          finally{ svBtn.disabled = false; }
        };
      }
      const nwBtn = $('syncNowBtn');
      if (nwBtn){
        nwBtn.onclick = async () => {
          nwBtn.disabled = true; nwBtn.textContent = '同步中…';
          try{
            const r2 = await fetch('/api/sync/now', {method:'POST', headers:hdrs(), body: JSON.stringify({includeFiles: true})});
            const j2 = await r2.json();
            if (!r2.ok || !j2.ok) throw new Error(j2.error || ('HTTP ' + r2.status));
            const f = j2.files || {};
            toast('✅ 同步完成：消息 +' + (j2.msgsPushed||0) + '/-' + (j2.msgsPulled||0) + ' · 文件 +' + (f.pushed||0) + '/-' + (f.pulled||0));
            refreshSessions();
            openSettings();
          }catch(e){ toast('同步失败：' + e.message); }
          finally{ nwBtn.disabled = false; nwBtn.textContent = '🔄 立即同步'; }
        };
      }
    }catch(_){}
  })();

  // 推理与模式
  const thLevel = store.CONFIG.find(c=>c.id==='thought_level');
  if (thLevel){
    b.insertAdjacentHTML('beforeend',
      '<div><span class="lbl2">思考等级（' + esc(thLevel.name) + '）</span>' +
      '<div class="seg" id="tlBox"></div></div>');
    const tl = $('tlBox');
    (thLevel.options||[]).forEach(o => {
      const d = document.createElement('div');
      d.className = 'o' + (thLevel.current===o.value?' on':'');
      d.textContent = o.name;
      d.onclick = async () => {
        await setConfig('thought_level', o.value); openSettings();
      };
      tl.appendChild(d);
    });
  }
  if (store.MODES.length){
    b.insertAdjacentHTML('beforeend',
      '<div><span class="lbl2">执行模式</span><div class="seg" id="mdBox"></div>' +
      '<div style="font-size:11.5px;color:var(--dim2);margin-top:5px" id="mdDesc"></div></div>');
    const md = $('mdBox');
    store.MODES.forEach(m => {
      const d = document.createElement('div');
      d.className = 'o' + (curMode()===m.id?' on':'');
      d.textContent = m.name;
      d.onclick = async () => {
        await setConfig('mode', m.id); openSettings();
      };
      md.appendChild(d);
    });
    const cm = store.MODES.find(m=>m.id===curMode());
    $('mdDesc').textContent = cm ? (cm.description||'') : '';
  }

  // MCP
  b.insertAdjacentHTML('beforeend',
    '<div><span class="lbl2">MCP 服务器</span><div id="mcpBox" ' +
    'style="display:flex;flex-direction:column;gap:6px"></div>' +
    '<div style="display:flex;gap:6px;margin-top:7px">' +
    '<input class="inp2" id="mcpName" placeholder="名称" style="flex:0 0 90px">' +
    '<input class="inp2" id="mcpTarget" placeholder="命令或 URL" style="flex:1">' +
    '<button class="btn sm" id="mcpAdd" style="width:auto">添加</button></div></div>');
  const mbox = $('mcpBox');
  if (!store.MCP.length){
    mbox.innerHTML = '<div style="font-size:12px;color:var(--dim2)">还没配置</div>';
  }
  store.MCP.forEach(m => {
    const d = document.createElement('div');
    d.className = 'mcpitem';
    d.innerHTML = '<span class="nm" title="'+esc(m.cmd||'')+'">'+esc(m.name)+'</span>' +
      '<span class="tg'+(m.status==='enabled'?' on':'')+'">'+esc(m.status)+'</span>' +
      '<span class="rm">✕</span>';
    d.querySelector('.tg').onclick = async () => {
      await mcpOp(m.status==='enabled'?'disable':'enable', m.name);
    };
    d.querySelector('.rm').onclick = async () => {
      if (confirm('删除 MCP「'+m.name+'」？')) await mcpOp('remove', m.name);
    };
    mbox.appendChild(d);
  });
  $('mcpAdd').onclick = async () => {
    const n = $('mcpName').value.trim(), t = $('mcpTarget').value.trim();
    if (!n || !t){ toast('需要名称和命令'); return; }
    await mcpOp('add', n, t);
  };

  // 插件
  b.insertAdjacentHTML('beforeend',
    '<div><span class="lbl2">插件</span><div id="plBox" ' +
    'style="display:flex;flex-direction:column;gap:6px"></div>' +
    '<div style="display:flex;gap:6px;margin-top:7px">' +
    '<input class="inp2" id="plName" placeholder="插件名@市场" style="flex:1">' +
    '<button class="btn sm" id="plAdd" style="width:auto">安装</button></div></div>');
  const pbox = $('plBox');
  if (!store.PLUGINS.length){
    pbox.innerHTML = '<div style="font-size:12px;color:var(--dim2)">还没装插件</div>';
  }
  store.PLUGINS.forEach(pl => {
    const d = document.createElement('div');
    d.className = 'mcpitem';
    d.innerHTML = '<span class="nm" title="'+esc(pl.components||'')+'">' +
      esc(pl.name)+'</span>' +
      '<span style="font-size:10.5px;color:var(--dim2)">'+esc(pl.components||'')+'</span>' +
      '<span class="tg'+(pl.status==='enabled'?' on':'')+'">'+esc(pl.status)+'</span>' +
      '<span class="rm">✕</span>';
    d.querySelector('.tg').onclick = async () => {
      await pluginOp(pl.status==='enabled'?'disable':'enable', pl.name);
    };
    d.querySelector('.rm').onclick = async () => {
      if (confirm('卸载插件「'+pl.name+'」？')) await pluginOp('uninstall', pl.name);
    };
    pbox.appendChild(d);
  });
  $('plAdd').onclick = async () => {
    const n = $('plName').value.trim();
    if (!n){ toast('需要插件名'); return; }
    await pluginOp('install', n);
  };

  // Theme & accent pickers delegated to theme-studio.js
  mountThemeControls($('thBox'), $('acBox'), openSettings);
  if ($('openThemeStudioFromSet')) {
    $('openThemeStudioFromSet').onclick = () => {
      $('setPanel').classList.remove('on');
      openThemeStudio();
    };
  }
  $('fsRng').value = CFG.fontSize; $('fsVal').textContent = CFG.fontSize;
  $('fsRng').oninput = e => { CFG.fontSize = +e.target.value;
    $('fsVal').textContent = CFG.fontSize; applyCfg(); };
  $('fsRng').onchange = saveCfg;
  $('mwRng').value = CFG.msgWidth; $('mwVal').textContent = CFG.msgWidth;
  $('mwRng').oninput = e => { CFG.msgWidth = +e.target.value;
    $('mwVal').textContent = CFG.msgWidth; applyCfg(); };
  $('mwRng').onchange = saveCfg;
  $('swRng').value = CFG.sidebarWidth; $('swVal').textContent = CFG.sidebarWidth;
  $('swRng').oninput = e => { CFG.sidebarWidth = +e.target.value;
    $('swVal').textContent = CFG.sidebarWidth; applyCfg(); };
  $('swRng').onchange = saveCfg;

  b.querySelectorAll('[data-dn]').forEach(el => {
    el.style.borderColor = CFG.density===el.dataset.dn ? 'var(--acc)' : '';
    el.onclick = () => { CFG.density = el.dataset.dn; saveCfg(); openSettings(); };
  });
  b.querySelectorAll('[data-tg]').forEach(el => {
    el.classList.toggle('on', !!CFG[el.dataset.tg]);
    el.onclick = () => { CFG[el.dataset.tg] = !CFG[el.dataset.tg];
      el.classList.toggle('on', CFG[el.dataset.tg]); saveCfg(); };
  });
  const pvSaveBtn = $('pvWatchSave');
  if (pvSaveBtn){
    pvSaveBtn.onclick = async () => {
      const raw = ($('pvWatchInp') && $('pvWatchInp').value) || '';
      const list = raw.split(/[\n,;，；]+/).map(s => s.trim()).filter(s => s.length >= 2);
      CFG.privacyWatchlist = Array.from(new Set(list));
      await saveCfg();
      toast('已保存 ' + CFG.privacyWatchlist.length + ' 条自定义隐私词');
    };
  }
  b.querySelectorAll('[data-sk]').forEach(el => {
    el.style.borderColor = CFG.sendKey===el.dataset.sk ? 'var(--acc)' : '';
    el.onclick = () => { CFG.sendKey = el.dataset.sk; saveCfg(); openSettings(); };
  });
  // 运行时控件
  const adList = $('adList');
  const renderAd = () => {
    adList.innerHTML = '';
    if (!store.RT.addDirs.length){
      adList.innerHTML = '<div style="font-size:11.5px;color:var(--dim2)">' +
        '只有主工作目录</div>';
    }
    store.RT.addDirs.forEach((d, i) => {
      const el = document.createElement('div');
      el.className = 'mcpitem';
      el.innerHTML = '<span class="nm">' + esc(d) + '</span><span class="rm">✕</span>';
      el.querySelector('.rm').onclick = () => {
        store.RT.addDirs.splice(i, 1); renderAd();
      };
      adList.appendChild(el);
    });
  };
  renderAd();
  $('adAdd').onclick = () => {
    const v = $('adInp').value.trim();
    if (!v) return;
    store.RT.addDirs.push(v); $('adInp').value = ''; renderAd();
  };
  $('sbTg').onclick = () => {
    store.RT.sandbox = !store.RT.sandbox;
    $('sbTg').classList.toggle('on', store.RT.sandbox);
  };
  $('efSel').onchange = e => { store.RT.effort = e.target.value; };
  $('rtSave').onclick = async () => {
    toast('正在重启 ACP…');
    try{
      const r = await fetch('/api/runtime', {method:'POST', headers:hdrs(),
        body: JSON.stringify({runtime: store.RT, restart: true})});
      const c = await r.json();
      if (c.ok){
        toast(c.ready ? 'ACP 已重启' : 'ACP 重启失败');
        if (c.ready){
          const br = await fetch('/api/bootstrap', {headers:hdrs()});
          const bc = await br.json();
          store.CONFIG = bc.config || store.CONFIG;
          store.MODES = (bc.modes||{}).availableModes || store.MODES;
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
      } else toast('保存失败');
    }catch(e){ toast('保存失败：' + e.message); }
  };

  // 账号头像与资料绑定
  $('avUpBtn').onclick = () => { $('avatarInput').value = ''; $('avatarInput').click(); };
  $('avClrBtn').onclick = async () => {
    CFG.userAvatar = ''; await saveCfg(); toast('已恢复默认头像'); openSettings();
  };
  b.querySelectorAll('.av-em').forEach(btn => {
    btn.onclick = async () => {
      CFG.userAvatar = btn.dataset.em; await saveCfg(); toast('已更换头像'); openSettings();
    };
  });
  $('profSave').onclick = async () => {
    CFG.userName = $('profName').value.trim() || '你';
    CFG.userNote = $('profNote').value.trim();
    await saveCfg(); toast('资料已保存'); openSettings();
  };
  // 6-slot account & OAuth login flow delegated to providers-modal.js
  mountAccountSlotsAndLogin({ onRefreshSettings: openSettings });
  $('webReloadBtn').onclick = async () => {
    const button = $('webReloadBtn');
    await triggerSafeWebReload(button, { defaultLabel: '重启 Web 服务' });
  };

  $('setPanel').classList.add('on');
}

export async function mcpOp(action, name, target){
  try{
    const r = await fetch('/api/mcp', {method:'POST', headers:hdrs(),
      body: JSON.stringify({action, name, target})});
    const c = await r.json();
    store.MCP = c.mcp || store.MCP;
    toast(c.ok ? '已' + ({add:'添加',remove:'删除',enable:'启用',disable:'停用'}[action]||action)
      : ('失败：' + (c.message||'').slice(0,80)));
    openSettings();
  }catch(e){ toast('操作失败'); }
}
export async function pluginOp(action, name){
  toast('正在处理，可能要几十秒…');
  try{
    const r = await fetch('/api/plugins', {method:'POST', headers:hdrs(),
      body: JSON.stringify({action, name})});
    const c = await r.json();
    store.PLUGINS = c.plugins || store.PLUGINS;
    toast(c.ok ? '完成' : ('失败：' + (c.message||'').slice(0,90)));
    openSettings();
  }catch(e){ toast('操作失败'); }
}

let _settingsInit = false;
export function initSettings() {
  if (_settingsInit) return;
  _settingsInit = true;
$('settingsBtn').onclick = openSettings;
$('acctCard').onclick = openSettings;
$('avatarInput').onchange = async e => {
  const f = e.target.files && e.target.files[0];
  if (!f) return;
  try{
    const prep = await prepareImageForUpload(f, {maxSide: 512, quality: 0.85, force: true});
    const ext = (prep.name.split('.').pop() || 'jpg').replace(/[^a-zA-Z0-9]/g,'') || 'jpg';
    const c = await uploadRawBinary(prep.blob, 'avatar_' + Date.now() + '.' + ext);
    const canonical = normalizeCanonicalUploadPath(c.canonicalPath || c.url || '');
    await patchCfg({ userAvatar: canonical });
    toast('头像已更新');
    if ($('setPanel').classList.contains('on')) openSettings();
  }catch(err){ toast('头像上传失败：' + err.message); }
};
}
