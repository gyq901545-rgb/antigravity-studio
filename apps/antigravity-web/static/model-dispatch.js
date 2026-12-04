/* Local-only routing UI. No fetch, no model classification, no automatic compaction. */
window.AGYDispatchBoard = (() => {
  'use strict';
  // Local cost reminder only. Recognize edits in either word order, including
  // natural requests such as “在 AGENTS.md 里加上…”, not just “修改…”.
  const maintenanceTarget = String.raw`(?:SKILL\.md|AGENTS\.md|antigravity[-_]web|agent_tools\.py|providers\.py|systemctl|服务配置|服务)`;
  const maintenanceAction = String.raw`(?:修改|改|编辑|修复|修补|优化|调整|重写|更新|维护|打磨|添加|删除|替换|加上|加入|加到|加进|增加|新增|追加|补充|补上|写入|写进|添上|删掉|删去|移除|重启|重载|部署|\b(?:restart|reload|patch|edit|modify|fix|update|append|prepend|insert|add|remove|delete|replace|rewrite|deploy)\b)`;
  const maintenancePattern = new RegExp(`${maintenanceAction}[\\s\\S]{0,180}${maintenanceTarget}|${maintenanceTarget}[\\s\\S]{0,180}${maintenanceAction}`, 'i');
  const gpuMaintenance = /(?:colab(?:-pool)?|云(?:端)?\s*GPU)/i;
  const logMaintenance = /(?:查|读取|检查|核对|分析|排查|查看|read|inspect|audit)[\s\S]{0,100}(?:本机日志|会话日志|transcript|额度日志|用量日志)|(?:本机日志|会话日志|transcript|额度日志|用量日志)[\s\S]{0,100}(?:核对|检查|排查|读取|查看|额度)/i;
  const maintenance = text => maintenancePattern.test(text || '') || gpuMaintenance.test(text || '') || logMaintenance.test(text || '');
  const read = (key, fallback) => { try { const v=JSON.parse(localStorage.getItem(key)); return Array.isArray(v) ? v.filter(x=>typeof x==='string').slice(0,100) : fallback; } catch (_) { return fallback; } };
  const store = (k,v) => { try { localStorage.setItem(k,JSON.stringify(v)); } catch (_) {} };
  const identity = r => JSON.stringify([r.provider || '',r.model]);
  function efforts(meta) {
    const modes=meta && meta.reasoning_modes;
    const known=Array.isArray(modes);
    const opts=[['','默认（由上游决定）']];
    if(known && !modes.length) return opts;
    const allowed=known ? new Set(modes.map(x=>String(x).toLowerCase())) : null;
    for(const [id,label] of [['none','关思考'],['minimal','极低'],['low','低'],['medium','中'],['high','高'],['xhigh','极高'],['max','最高']]){
      const ok=!known || allowed.has(id) || (id==='none' && (allowed.has('off')||allowed.has('standard'))) || (id==='high' && allowed.has('extended_thinking'));
      if(ok)opts.push([id,label+(known?'':'（能力未验证）')]);
    }
    return opts;
  }
  function create(a) {
    let resolver=null, pending=null, origin='', sending=false, list=[], selected=null, readyAt=0, openSeq=0;
    const muted=new Set();
    const button=document.createElement('button'); button.type='button';button.id='dispatchOpen';button.className='btn ghost';
    button.textContent='模型调度 ▾';button.setAttribute('aria-haspopup','dialog');button.style.cssText='min-height:44px;min-width:100px;width:auto;margin:2px 12px;align-self:flex-end';
    document.getElementById('modeBar').insertAdjacentElement('beforebegin',button);
    const style=document.createElement('style');style.textContent=`
#dispatchBoard{box-sizing:border-box;width:min(680px,calc(100vw - 24px));max-height:90dvh;overflow:auto;background:var(--bg2);color:var(--text,var(--fg));border:1px solid var(--line);border-radius:16px;padding:18px;font-size:14px;line-height:1.6}
#dispatchBoard::backdrop{background:rgba(0,0,0,.65)}
#dispatchBoard h2{font-size:19px;margin:0} #dispatchBoard p{margin:8px 0;color:var(--dim)}
#dispatchBoard button,#dispatchBoard select,#dispatchBoard input:not([type=checkbox]){min-height:46px;font-size:14px;box-sizing:border-box;max-width:100%}
#dispatchBoard select,#dispatchBoard input[type=search]{width:100%;background:var(--bg3);color:inherit;border:1px solid var(--line);border-radius:8px;padding:8px}
#dispatchBoard label{display:block;margin:10px 0} #dispatchBoard input[type=checkbox]{width:20px;height:20px;vertical-align:middle;margin-right:8px}
#dispatchBoard .dispatch-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}
#dispatchModels{height:180px} #dispatchSummary{padding:10px 0;border-top:1px solid var(--line);overflow-wrap:anywhere}
#dispatchBoard .dispatch-actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px;position:sticky;bottom:-18px;background:var(--bg2);padding:10px 0;border-top:1px solid var(--line);z-index:1} #dispatchBoard .dispatch-actions button{flex:1 1 150px;width:auto}
#dispatchBoard #dispatchError{color:var(--err);white-space:pre-wrap}
@media(max-width:480px){#dispatchBoard .dispatch-grid{grid-template-columns:1fr;gap:0} #dispatchModels{height:135px} #dispatchBoard .dispatch-actions{position:static;bottom:auto}}
`;
    document.head.appendChild(style);
    const d=document.createElement('dialog');d.id='dispatchBoard';d.setAttribute('aria-labelledby','dispatchTitle');
    d.innerHTML=`<div style="display:flex;align-items:center;gap:12px"><h2 id="dispatchTitle">模型调度</h2><button type="button" class="btn ghost" id="dispatchClose" aria-label="取消并关闭" style="margin-left:auto;width:46px">✕</button></div>
<p id="dispatchReason"></p><p>此面板只在本地筛选。确认前不向模型发送草稿，不自动压缩、开新会话或派代理。</p>
<div class="dispatch-grid"><label>调用渠道<select id="dispatchChannel"><option value="relay">中转站模型</option><option value="official">官方模型</option></select></label><label>供应商<select id="dispatchProvider"></select></label></div>
<label>搜索模型<input type="search" id="dispatchSearch" placeholder="模型名称 / 型号" autocomplete="off"></label>
<label>筛选<select id="dispatchFilter"><option value="all">全部已配置模型</option><option value="recent">最近使用</option><option value="favorite">收藏</option></select></label>
<label>选择模型<select id="dispatchModels" size="5" aria-label="模型列表"></select></label>
<div class="dispatch-grid"><label>思考档位<select id="dispatchEffort"></select></label><button type="button" class="btn ghost" id="dispatchFavorite" style="align-self:end;margin:10px 0">收藏 / 取消收藏</button></div>
<div id="dispatchSummary" role="status"></div>
<p id="dispatchScope">若改用另一供应商，本轮文字、新附件以及后端按现有规则装配的相关历史/历史附件可能发送给它；不是只发送这一句。供应商能力和收费不同，不保证同档同能力。</p>
<label><input type="checkbox" id="dispatchConsent">我确认向所选渠道发送上述会话资料（跨供应商时必选）</label>
<label id="dispatchMuteLabel"><input type="checkbox" id="dispatchMute">本会话本页面期间不再提醒维护任务（刷新后恢复）</label>
<div id="dispatchError" role="alert"></div>
<div class="dispatch-actions"><button type="button" class="btn ghost" id="dispatchCancel">取消，保留草稿</button><button type="button" class="btn ghost" id="dispatchContinue">仍用当前模型发送</button><button type="button" class="btn ghost" id="dispatchOnce">仅本条使用并发送</button><button type="button" class="btn primary" id="dispatchSession">切换本会话并发送</button></div>`;
    document.body.appendChild(d);
    const $=id=>document.getElementById(id);
    function all(){return a.catalog().map(r=>({...r,key:identity(r)}));}
    function stamp(){return String(a.current().sid || '__new__');}
    function finish(value){const res=resolver;resolver=null;d.close();if(res)res(value);}
    function error(text){$('dispatchError').textContent=text;}
    function currentRoute(){const r=a.current();return {provider:r.provider || '',model:r.model,effort:r.effort || '',name:r.name || '官方'};}
    function channels(){
      const relay=$('dispatchChannel').value==='relay';
      const prev=$('dispatchProvider').value;
      $('dispatchProvider').replaceChildren();
      const any=new Option('全部供应商','');$('dispatchProvider').append(any);
      if(relay){const seen=new Set();for(const r of all())if(r.provider&&!seen.has(r.provider)){seen.add(r.provider);$('dispatchProvider').add(new Option(r.name,r.provider));}}
      $('dispatchProvider').disabled=!relay;
      if([...$('dispatchProvider').options].some(x=>x.value===prev))$('dispatchProvider').value=prev;
      render();
    }
    function render(){
      const old=selected&&selected.key, favorites=read('agy_dispatch_favorites',[]),recent=read('agy_dispatch_recent',[]);
      const query=$('dispatchSearch').value.toLowerCase().trim(),filter=$('dispatchFilter').value,relay=$('dispatchChannel').value==='relay',provider=$('dispatchProvider').value;
      list=all().filter(r=>Boolean(r.provider)===relay && (!relay||!provider||r.provider===provider) && (!query||(r.label+' '+r.model+' '+r.name).toLowerCase().includes(query)) && (filter==='all'||(filter==='favorite'?favorites:recent).includes(r.key)));
      list.sort((x,y)=>{const rank=r=>(favorites.includes(r.key)?-1000:0)+(recent.includes(r.key)?recent.indexOf(r.key):100);return rank(x)-rank(y);});
      const select=$('dispatchModels');select.replaceChildren();
      for(const r of list){select.add(new Option((favorites.includes(r.key)?'★ ':'')+r.name+' · '+r.label,r.key));}
      if(old&&list.some(r=>r.key===old))select.value=old;
      choose();
    }
    function choose(){
      const previous=selected;
      selected=list.find(r=>r.key===$('dispatchModels').value)||null;
      const effort=$('dispatchEffort');const old=previous&&selected&&previous.key===selected.key&&effort.options.length?effort.value:null;
      effort.replaceChildren();
      if(selected){
        for(const [id,label] of (selected.provider?efforts(selected.meta):[['','档位包含在官方模型名称中']]))effort.add(new Option(label,id));
        const cur=currentRoute();const want=old!==null?old:(selected.key===identity(cur)?cur.effort:'');
        if([...effort.options].some(x=>x.value===want))effort.value=want;
        $('dispatchFavorite').textContent=read('agy_dispatch_favorites',[]).includes(selected.key)?'★ 已收藏（点此取消）':'☆ 收藏此模型';
      }
      summary();
    }
    function summary(){
      $('dispatchSummary').textContent=selected?`${selected.name} · ${selected.model} · ${$('dispatchEffort').selectedOptions[0]?.textContent || '默认'} · ${selected.provider?'中转API账单（以平台实际计费为准）':'官方订阅/额度'}${selected.warning?' · ⚠ '+selected.warning:''}`:(list.length?'请在列表中点选一个模型；不会自动替你选择。':'没有匹配模型。请调整筛选或先在设置中配置上游。');
      for(const id of ['dispatchOnce','dispatchSession','dispatchFavorite'])$(id).disabled=!selected || Date.now()<readyAt;
    }
    function open(isSending){
      if(d.open)return Promise.resolve(null);
      sending=isSending;origin=stamp();error('');
      readyAt=Date.now()+400;const seq=++openSeq;$('dispatchContinue').disabled=true;
      setTimeout(()=>{if(seq===openSeq){$('dispatchContinue').disabled=false;summary();}},410);
      $('dispatchReason').textContent=isSending?'检测到维护相关字样：先选择调用渠道，可继续用原模型。这只是成本提醒，不判定任务危险或必然触发官方误判。':'手动选择模型；确认前不改变当前选择。';
      $('dispatchContinue').hidden=!isSending;
      $('dispatchOnce').textContent=isSending?'仅本条使用并发送':'仅下一条使用';
      $('dispatchSession').textContent=isSending?'切换本会话并发送':'应用到本会话';
      $('dispatchMuteLabel').hidden=!isSending;
      $('dispatchMute').checked=false;$('dispatchConsent').checked=false;
      $('dispatchSearch').value='';$('dispatchFilter').value='all';
      const cur=currentRoute();$('dispatchChannel').value=isSending?'relay':(cur.provider?'relay':'official');
      selected=all().find(r=>r.key===identity(cur))||null;
      $('dispatchEffort').replaceChildren();channels();d.showModal();$('dispatchCancel').focus({preventScroll:true});
      return new Promise(resolve=>{resolver=resolve;});
    }
    function remember(r){const k=identity(r);store('agy_dispatch_recent',[k,...read('agy_dispatch_recent',[]).filter(x=>x!==k)].slice(0,20));}
    function validOrigin(){if(stamp()!==origin){error('会话已改变，请取消后在目标会话重新选择。');return false;}return true;}
    function commit(scope){
      if(Date.now()<readyAt||!validOrigin()||!selected)return;
      const match=all().find(r=>r.key===selected.key);
      if(!match){error('该模型已从目录移除，请重新选择。');return;}
      const route={provider:match.provider,model:match.model,name:match.name,effort:$('dispatchEffort').value};
      if(route.provider!==currentRoute().provider && !$('dispatchConsent').checked){error('调用渠道改变，请先确认资料发送范围。');return;}
      if(a.busy()){error('当前会话正在运行，请等待结束再切换或发送。');return;}
      if(scope==='session'&&!a.apply(route)){error('模型不可用，未切换。');return;}
      if($('dispatchMute').checked&&sending)muted.add(origin);
      remember(route);
      if(sending)finish({route,once:scope==='once'});
      else {pending=scope==='once'?{route,sid:origin}:null;button.textContent=pending?'下条：'+route.model+' ▾':'模型调度 ▾';finish(null);a.toast(scope==='once'?'仅下一条使用所选模型；可点调度板取消':'已更新本会话模型，尚未发送消息');}
    }
    button.onclick=()=>{if(!d.open){pending=null;button.textContent='模型调度 ▾';open(false);}};
    for(const id of ['dispatchClose','dispatchCancel'])$(id).onclick=()=>finish(null);
    d.addEventListener('cancel',e=>{e.preventDefault();finish(null);});
    d.addEventListener('click',e=>{if(e.target===d){const r=d.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)finish(null);}});
    d.addEventListener('keydown',e=>e.stopPropagation());
    d.addEventListener('close',()=>{if(resolver){const res=resolver;resolver=null;res(null);}});
    $('dispatchChannel').onchange=channels;$('dispatchProvider').onchange=render;
    $('dispatchSearch').oninput=render;$('dispatchFilter').onchange=render;
    $('dispatchModels').onchange=choose;$('dispatchEffort').onchange=summary;
    $('dispatchFavorite').onclick=()=>{if(!selected)return;const items=read('agy_dispatch_favorites',[]);store('agy_dispatch_favorites',items.includes(selected.key)?items.filter(x=>x!==selected.key):[selected.key,...items]);render();};
    $('dispatchOnce').onclick=()=>commit('once');$('dispatchSession').onclick=()=>commit('session');
    $('dispatchContinue').onclick=()=>{if(Date.now()<readyAt||!validOrigin())return;if($('dispatchMute').checked)muted.add(origin);finish({route:currentRoute(),once:false});};
    return {
      isOpen:()=>d.open,
      beforeSend:async text=>{
        if(d.open)return null;
        if(pending){const p=pending;pending=null;button.textContent='模型调度 ▾';if(p.sid===stamp()&&all().some(r=>r.key===identity(p.route)))return {route:p.route,once:true};a.toast('下一条模型选择已过期，请重新确认');return null;}
        const route=currentRoute();
        if(route.provider||muted.has(stamp())||!maintenance(text))return {route,once:false};
        return open(true);
      }
    };
  }
  return {create,maintenance,efforts};
})();
