/* Multi-account read-only quota view. No generation, model changes or account switching. */
window.AGAccountQuota = {create({headers}) {
  const style=document.createElement('style');
  style.textContent=`
  #accountQuotaDialog{width:min(970px,calc(100vw - 24px));max-width:none;max-height:calc(100dvh - 32px);margin:auto;padding:0;border:1px solid var(--line2,#354555);border-radius:18px;background:var(--bg2,#111721);color:var(--txt,#e7eef7);box-shadow:0 20px 80px #0008;font-family:inherit;font-size:15px;overflow:auto}
  #accountQuotaDialog::backdrop{background:#000a}
  #accountQuotaDialog *{box-sizing:border-box}
  #accountQuotaDialog button,#accountQuotaDialog select{font:inherit;min-height:44px;color:inherit;background:var(--bg3,#1a2431);border:1px solid var(--line2,#354555);border-radius:10px;padding:8px 12px;cursor:pointer;width:auto}
  #accountQuotaDialog button:disabled{opacity:.5;cursor:default}
  #accountQuotaDialog button:focus-visible,#accountQuotaDialog select:focus-visible{outline:2px solid var(--acc,#4c9aff);outline-offset:2px}
  #accountQuotaDialog .aq-head{display:flex;align-items:center;gap:12px;padding:18px 20px;border-bottom:1px solid var(--line,#293645);position:sticky;top:0;background:var(--bg2,#111721);z-index:1}
  #accountQuotaDialog h2{margin:0;font-size:21px;flex:1}
  #accountQuotaDialog .aq-body{padding:16px 20px 22px}
  #accountQuotaDialog .aq-toolbar{display:flex;gap:12px;justify-content:space-between;align-items:center;flex-wrap:wrap}
  #accountQuotaDialog .aq-toolbar label{display:flex;align-items:center;gap:8px;min-width:0}
  #accountQuotaDialog .aq-toolbar select{max-width:220px}
  #accountQuotaDialog #aqRefresh{background:var(--acc,#4c9aff);color:#071626;font-weight:700}
  #accountQuotaDialog .aq-note{font-size:13px;color:var(--dim,#a0afc1);line-height:1.65;margin:12px 0}
  #accountQuotaDialog #aqMessage{min-height:24px;font-size:13px;color:var(--dim,#a0afc1)}
  #accountQuotaDialog .aq-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:0 20px}
  #accountQuotaDialog .aq-card{min-width:0;padding:18px 0;border-top:1px solid var(--line,#293645)}
  #accountQuotaDialog .aq-name{display:flex;align-items:center;gap:8px;font-size:15px;font-weight:700;overflow-wrap:anywhere}
  #accountQuotaDialog .aq-active{font-size:13px;font-weight:400;color:var(--ok,#35d29a)}
  #accountQuotaDialog .aq-email{font-size:13px;color:var(--dim,#a0afc1);overflow-wrap:anywhere;margin-top:5px;min-height:20px}
  #accountQuotaDialog .aq-rings{display:flex;align-items:center;justify-content:space-evenly;gap:8px;margin:15px 0}
  #accountQuotaDialog .aq-ring{width:108px;flex:0 1 108px;text-align:center;min-width:0}
  #accountQuotaDialog .aq-ring svg{display:block;width:100%;height:auto}
  #accountQuotaDialog .aq-ring text{font-family:inherit;font-variant-numeric:tabular-nums;font-size:21px;font-weight:700;fill:var(--txt,#e7eef7)}
  #accountQuotaDialog .aq-caption{font-size:13px;color:var(--dim,#a0afc1)}
  #accountQuotaDialog .aq-meta{font-size:13px;line-height:1.65;color:var(--dim,#a0afc1);overflow-wrap:anywhere}
  #accountQuotaDialog .aq-error{color:var(--warn,#ffb454)}
  #accountQuotaDialog .aq-card button{margin-top:10px;min-height:44px;font-size:13px}
  @media(max-width:760px){#accountQuotaDialog .aq-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
  @media(max-width:470px){#accountQuotaDialog .aq-grid{grid-template-columns:1fr}#accountQuotaDialog .aq-body{padding:12px 16px}#accountQuotaDialog .aq-head{padding:12px 16px}#accountQuotaDialog .aq-toolbar select{max-width:180px}#accountQuotaDialog .aq-ring{width:118px;flex-basis:118px}}
  `;document.head.append(style);
  const dialog=document.createElement('dialog');dialog.id='accountQuotaDialog';dialog.setAttribute('aria-labelledby','aqTitle');
  dialog.innerHTML='<div class="aq-head"><h2 id="aqTitle">账号额度总览</h2><button id="aqClose" aria-label="关闭账号额度总览">关闭</button></div><div class="aq-body"><div class="aq-toolbar"><label>模型组 <select id="aqGroup" aria-label="选择额度模型组"></select></label><button id="aqRefresh">刷新全部</button></div><p class="aq-note">圆环表示剩余额度，账号之间不合并。只读查询，不切换账号、不发送模型消息。过期快照会标注；每个账号至少间隔3分钟查询一次。</p><div id="aqMessage" role="status" aria-live="polite"></div><div class="aq-grid" id="aqGrid"></div></div>';
  document.body.append(dialog);
  const $=id=>dialog.querySelector('#'+id);
  let timer=null,epoch=0,inflight=false,data=null,lastFocus=null;
  const text=(tag,cls,value)=>{const n=document.createElement(tag);n.className=cls;n.textContent=value;return n;};
  const when=ts=>ts?new Date(ts*1000).toLocaleString('zh-CN',{hour12:false}):'尚未查询';
  function resetAt(value){if(!value)return '未提供';const d=new Date(value);return Number.isNaN(d.getTime())?'未提供':d.toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false})+(d.getTime()<=Date.now()?'（已到期，待刷新）':'');}
  function ring(q,label){
    const p=q&&typeof q.pct==='number'&&Number.isFinite(q.pct)&&q.pct>=0&&q.pct<=100?q.pct:null;
    const n=text('div','aq-ring',''),col=p===null?'var(--dim2,#5f7188)':p>=50?'var(--ok,#35d29a)':p>=20?'var(--warn,#ffb454)':'var(--err,#ff6b81)';
    n.setAttribute('role','img');n.setAttribute('aria-label',label+'剩余'+(p===null?'未知':p+'%'));
    n.innerHTML='<svg viewBox="0 0 112 112" aria-hidden="true"><circle cx="56" cy="56" r="46" fill="none" stroke="var(--line,#293645)" stroke-width="8"/><circle cx="56" cy="56" r="46" fill="none" stroke="'+col+'" stroke-width="8" stroke-linecap="round" stroke-opacity="'+(p===null||p===0?'0':'1')+'" stroke-dasharray="'+(p===null||p===0?'0 290':(p*2.89027)+' 289.027')+'" transform="rotate(-90 56 56)"/><text x="56" y="63" text-anchor="middle">'+(p===null?'—':p+'%')+'</text></svg>';
    n.append(text('div','aq-caption',label+'剩余'));return n;
  }
  function render(d){
    data=d;const group=$('aqGroup'),prev=group.value;
    const groups=[...new Set((d.slots||[]).flatMap(s=>(s.quotas||[]).map(q=>q.group)))];
    if(!groups.length)groups.push('Gemini Models');
    group.replaceChildren(...groups.map(g=>{const o=document.createElement('option');o.value=g;o.textContent=g;return o;}));
    group.value=groups.includes(prev)?prev:groups.find(g=>/gemini/i.test(g))||groups[0];
    $('aqGrid').replaceChildren();
    const statuses={querying:'排队 / 查询中',logged_out:'未登录，未查询',blocked:'出口保护阻止查询',error:'查询失败，保留上次快照',unknown:'尚未查询',ready:'快照可用'};
    for(const s of d.slots||[]){
      const card=text('section','aq-card','');card.dataset.slot=s.id;
      const name=text('div','aq-name',s.name||s.id);if(s.active)name.append(text('span','aq-active','当前使用'));card.append(name);
      card.append(text('div','aq-email',s.email||s.id));
      const qs=(s.quotas||[]).filter(q=>q.group===group.value);
      const five=qs.find(q=>q.window==='5h'||/five|5.hour/i.test(q.label));
      const week=qs.find(q=>q.window==='weekly'||/week/i.test(q.label));
      const rings=text('div','aq-rings','');rings.append(ring(five,'五小时'),ring(week,'每周'));card.append(rings);
      card.append(text('div','aq-meta',(s.lockedCountryLabel||'')+' · '+(statuses[s.status]||'未知')));
      card.append(text('div','aq-meta','更新：'+when(s.fetchedAt)+(s.stale?' · 旧快照':'')));
      card.append(text('div','aq-meta','5h重置：'+resetAt(five&&five.resetAt)));
      card.append(text('div','aq-meta','周重置：'+resetAt(week&&week.resetAt)));
      if(s.error)card.append(text('div','aq-meta aq-error',s.error));
      const mRetry = typeof s.manualRetryAfter === 'number' ? s.manualRetryAfter : 0;
      const b=text('button','',s.status==='querying'?'查询中…':(mRetry>0?'冷却 '+mRetry+'s':'刷新此账号'));b.disabled=s.status==='querying'||!s.loggedIn||s.status==='blocked';b.onclick=()=>refresh(s.id);card.append(b);
      $('aqGrid').append(card);
    }
    $('aqRefresh').disabled=!!d.refreshing;
    $('aqMessage').textContent=d.refreshing?'正在逐个查询（当前账号优先），先完成的账号先显示；关闭面板不会中断已提交的只读查询。':(d.slots||[]).length+'个账号 · '+(d.slots||[]).filter(s=>s.fetchedAt).length+'个已有快照 · 非连续实时监控';
  }
  function schedule(){clearTimeout(timer);if(dialog.open&&!document.hidden&&data&&data.refreshing)timer=setTimeout(()=>load(false),1500);}
  async function request(url,options={}){
    const r=await fetch(url,{...options,headers:{...headers(),...(options.method?{'Content-Type':'application/json'}:{})},cache:'no-store',signal:AbortSignal.timeout(12000)});
    const d=await r.json().catch(()=>({}));if(!r.ok)throw new Error(d.error||(r.status===404?'后台尚未加载账号总览，请等待空闲加载':'查询失败：HTTP '+r.status));return d;
  }
  async function load(auto){
    if(inflight||!dialog.open)return;inflight=true;const e=epoch;let shouldRefresh=false;
    try{const d=await request('/api/quota/accounts');if(e!==epoch)return;render(d);shouldRefresh=auto&&!d.refreshing&&(d.slots||[]).some(s=>s.loggedIn&&s.status!=='blocked'&&(!s.fetchedAt||s.stale)&&!s.retryAfter);}
    catch(err){if(e===epoch)$('aqMessage').textContent=err.message;}
    finally{inflight=false;if(e===epoch){if(shouldRefresh)refresh();else schedule();}else if(dialog.open)load(true);}
  }
  async function refresh(slot){
    if(inflight||!dialog.open)return;inflight=true;clearTimeout(timer);const e=epoch;$('aqRefresh').disabled=true;$('aqMessage').textContent='提交只读额度查询…';
    try{const d=await request('/api/quota/accounts/refresh',{method:'POST',body:JSON.stringify(slot?{slot}:{})});if(e!==epoch)return;render(d);if(!d.refreshing){const targetSlot=slot?(d.slots||[]).find(x=>x.id===slot):null;const waitSec=targetSlot&&typeof targetSlot.manualRetryAfter==='number'?targetSlot.manualRetryAfter:Math.min(...(d.slots||[]).filter(x=>x.loggedIn&&x.status!=='blocked'&&typeof x.manualRetryAfter==='number'&&x.manualRetryAfter>0).map(x=>x.manualRetryAfter),0);$('aqMessage').textContent=waitSec>0?('手动刷新防抖冷却中，请约 '+waitSec+' 秒后再试（自动刷新间隔 3分钟）；请查看各账号更新时间。'):'快照已是近期查询结果，3分钟内不重复请求官方；请查看各账号更新时间。';}}
    catch(err){if(e===epoch){$('aqMessage').textContent=err.message;$('aqRefresh').disabled=false;}}
    finally{inflight=false;if(e===epoch)schedule();else if(dialog.open)load(true);}
  }
  function open(){
    if(dialog.open)return;lastFocus=document.activeElement;epoch++;dialog.showModal();$('aqMessage').textContent='读取账号快照…';load(true);
  }
  $('aqGroup').onchange=()=>{if(data)render(data);};
  $('aqRefresh').onclick=()=>refresh();$('aqClose').onclick=()=>dialog.close();
  dialog.addEventListener('click',e=>{if(e.target===dialog)dialog.close();});
  dialog.addEventListener('close',()=>{epoch++;clearTimeout(timer);if(lastFocus&&lastFocus.isConnected)lastFocus.focus();});
  document.addEventListener('visibilitychange',()=>{if(document.hidden)clearTimeout(timer);else if(dialog.open)load(false);});
  const trigger=document.getElementById('accountQuotaBtn');if(trigger)trigger.onclick=open;
  return {open};
}};
