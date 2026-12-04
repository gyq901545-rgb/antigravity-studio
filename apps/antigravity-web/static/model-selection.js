/* Shared model recovery guard. Local-only; no fetch and no implicit fallback. */
window.AGYModelSelection = (() => {
  'use strict';
  const valueOf = route => route.provider ? 'relay:' + route.provider + ':' + route.model : route.model;
  const parse = value => {
    if (!value.startsWith('relay:')) return {provider:'',model:value};
    const parts=value.split(':');return {provider:parts[1],model:parts.slice(2).join(':')};
  };
  function configureEffort(element, meta, preferred) {
    const opts=window.AGYDispatchBoard.efforts(meta || {});
    const want=preferred == null ? element.value : preferred;
    const mapped=(want==='standard'||want==='off')?'none':want;
    element.replaceChildren();
    for (const [value,label] of opts) element.add(new Option(label,value));
    element.value=opts.some(([value])=>value===mapped)?mapped:'';
    element.style.display=Array.isArray(meta?.reasoning_modes)&&!meta.reasoning_modes.length?'none':'block';
    return element.value || null;
  }
  function create(a) {
    const sel=a.select;
    let missing=null;
    function available(value) {
      if (!value || ![...sel.options].some(o=>o.value===value && !o.disabled)) return false;
      const route=parse(value);
      if (!route.provider) return true;
      const p=(a.providers() || []).find(p=>p.id===route.provider);
      return Boolean(p && (p.models || []).includes(route.model));
    }
    function removePlaceholders() {
      sel.querySelectorAll('option[data-missing-model]').forEach(o=>o.remove());
    }
    function retain(value) {
      let option=[...sel.options].find(o=>o.value===value);
      if (!option) {
        option=new Option('⚠ 原模型不可用：'+parse(value).model+'（请选择并确认）',value);
        option.disabled=true;option.dataset.missingModel='true';sel.add(option);
      }
      sel.value=value;
    }
    function restore(sid,saved) {
      missing=null;removePlaceholders();
      if (!saved || !saved.model) return false;
      const value=String(saved.model),route=parse(value);
      const p=route.provider?(a.providers() || []).find(p=>p.id===route.provider):null;
      if (!available(value)) {
        missing={sid,value,effort:saved.effort || ''};retain(value);
        a.setRelay(route.provider?{...route,name:p?.name || route.provider,effort:saved.effort || null,unavailable:true}:null,sid);
        a.effort.style.display='none';a.badge.style.display=route.provider?'none':'block';
        a.toast('⚠ 原会话模型「'+route.model+'」不可用，未替换；请手动选择并确认新模型后发送');
        return true; // Handled but blocked: callers must not choose a fallback.
      }
      sel.value=value;
      if (route.provider) {
        const relay={...route,name:p.name || p.id,effort:saved.effort || null};
        a.setRelay(relay,sid);
        relay.effort=configureEffort(a.effort,(p.modelMeta && p.modelMeta[route.model]) || {},saved.effort || '');
        a.badge.style.display='none';
      } else {
        a.setRelay(null,null);a.effort.style.display='none';a.badge.style.display='block';
      }
      return true;
    }
    function preserve(previous) {
      if (!previous) return;
      if (missing && missing.value===previous && available(previous)) {
        restore(a.session(),{model:previous,effort:missing.effort});return;
      }
      if (available(previous)) {sel.value=previous;return;}
      const effort=missing?.effort || a.relay()?.effort || a.effort.value || '';
      restore(a.session(),{model:previous,effort});
    }
    function confirmSelection() {
      const candidate=sel.value;
      if (!available(candidate)) {if(missing)retain(missing.value);return false;}
      if (missing && !window.confirm('原模型「'+parse(missing.value).model+'」已不可用。确认将本会话改为「'+parse(candidate).model+'」？相关会话资料将按现有规则发给所选渠道。')) {
        retain(missing.value);return false;
      }
      const previousEffort=missing?.effort;
      missing=null;removePlaceholders();sel.value=candidate;
      if (previousEffort != null) {
        const route=parse(candidate),p=(a.providers() || []).find(p=>p.id===route.provider);
        if (p) configureEffort(a.effort,(p.modelMeta && p.modelMeta[route.model]) || {},previousEffort);
      }
      return true;
    }
    function accept(value) {
      // Called only by an already-confirmed dispatch/task-space route.
      if (!available(value)) return false;
      missing=null;removePlaceholders();sel.value=value;return true;
    }
    function canSend(route,once) {
      const value=valueOf(route);
      if (available(value) && (once || (!missing && sel.value===value))) return true;
      if (missing) retain(missing.value);
      else if (!available(sel.value) && sel.value) preserve(sel.value);
      a.toast('原模型不可用或尚未确认替换，未发送；请先选择并确认模型');
      return false;
    }
    return {restore,preserve,confirmSelection,accept,canSend,available,isMissing:()=>Boolean(missing)};
  }
  return {create,configureEffort};
})();
