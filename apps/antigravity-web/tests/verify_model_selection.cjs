// Synthetic DOM contract; no network, credentials, or production API.
const fs=require('fs'),vm=require('vm'),assert=require('assert'),path=require('path');
const root=path.resolve(__dirname,'..');
class Option {
  constructor(text='',value=''){this.textContent=text;this.value=value;this.disabled=false;this.dataset={};}
  remove(){if(this.owner)this.owner.options=this.owner.options.filter(x=>x!==this);}
}
class Select {
  constructor(){this.options=[];this.style={};this.value='';}
  add(o){o.owner=this;this.options.push(o);}
  replaceChildren(){this.options=[];this.value='';}
  querySelectorAll(){return this.options.filter(o=>o.dataset.missingModel);}
}
function readEditionScriptSource(edition) {
  if (edition === 'index_classic.html') {
    return fs.readFileSync(path.join(root, edition), 'utf8');
  }
  const mfPath = path.join(root, 'static', 'app-studio.manifest.json');
  const mf = JSON.parse(fs.readFileSync(mfPath, 'utf8'));
  assert(mf && typeof mf.file === 'string' && /^static\/app-studio\.[0-9a-f]{8}\.js$/.test(mf.file), 'valid studio bundle manifest');
  return fs.readFileSync(path.join(root, mf.file), 'utf8');
}
for(const edition of ['index.html','index_classic.html']) {
  const source=readEditionScriptSource(edition);
  const mStart=/(?:const|var) modelSelection =/.exec(source);
  const start=mStart ? mStart.index : -1;
  const mEnd=start>=0 ? /\n[ \t]*(?:let|var) _openSeq\b/.exec(source.slice(start)) : null;
  const end=mEnd ? start + mEnd.index : -1;
  assert(start>=0&&end>start,'real wrapper markers');
  const sel=new Select(),eff=new Select(),badge={style:{}};
  sel.add(new Option('replacement','relay:synthetic:weaker-first'));sel.value='relay:synthetic:weaker-first';
  const warnings=[],ctx={Option,sel,useRelay:null,relaySid:null,session:'synthetic-session',
    RELAY:{list:[{id:'synthetic',name:'fixture',models:['weaker-first'],modelMeta:{'weaker-first':{reasoning_modes:['high']}}}]},
    $:id=>id==='effortSel'?eff:badge,toast:t=>warnings.push(t),
    loadSessionModel:()=>({model:'relay:synthetic:removed-premium-model',effort:'high'}),saveSessionModel:()=>{}};
  ctx.window=ctx;ctx.confirm=()=>false;
  vm.createContext(ctx);
  for(const name of ['model-dispatch.js','model-selection.js'])vm.runInContext(fs.readFileSync(path.join(root,'static',name),'utf8'),ctx);
  vm.runInContext(source.slice(start,end),ctx);
  vm.runInContext("applySavedSessionModel('synthetic-session','','')",ctx);
  assert.equal(ctx.useRelay.model,'removed-premium-model');assert.equal(ctx.sel.value,'relay:synthetic:removed-premium-model');
  assert(warnings.length);assert.equal(vm.runInContext("modelSelection.canSend({provider:'synthetic',model:'removed-premium-model'},false)",ctx),false);
  console.log('NOT_REPRODUCED missing_saved_model_replaced_by_first',edition);
  vm.runInContext("configureEffortForRelay({reasoning_modes:['low','high']},'max')",ctx);
  assert.equal(eff.value,'');assert(!eff.options.some(o=>o.value==='max'));
  vm.runInContext("configureEffortForRelay({reasoning_modes:['minimal','high']},'minimal')",ctx);
  assert.equal(eff.value,'minimal');
  console.log('NOT_REPRODUCED effort_options_ignore_advertised_modes',edition);
}
