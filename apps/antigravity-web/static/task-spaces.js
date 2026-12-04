/* Task spaces UI only. The host must await bootChild() before normal boot.
 * No generation endpoints, model preference writes, or parent history access. */
window.AGYTaskSpaces = (() => {
  'use strict';
  function create(a) {
    const childId = new URLSearchParams(location.search).get('taskSpace');
    const sid = () => a.current().sid ?? null;
    const same = parent => sid() === parent;
    const note = text => { if (a.toast) a.toast(text); };
    let origin = null, route = null, files = [], creating = false, resolveCreate = null;
    let requestKey = '', requestSignature = '', listParent = null, epoch = 0, timer = null;
    let frameId = null, bootPromise = null, observer = null;
    const operations = new Set();
    const el = (tag, text, cls) => {
      const n = document.createElement(tag);
      if (text !== undefined) n.textContent = text;
      if (cls) n.className = cls;
      return n;
    };
    const style = el('style');
    style.textContent = `
.task-spaces{box-sizing:border-box;width:min(980px,calc(100vw - 20px));max-height:92dvh;overflow:auto;background:var(--bg2,#171c23);color:var(--text,var(--fg,#edf2f7));border:1px solid var(--line,#4c5969);border-radius:14px;padding:16px;font:14px/1.65 system-ui,"PingFang SC",sans-serif}
.task-spaces::backdrop{background:rgba(0,0,0,.65)}
.task-spaces h2{font-size:19px;margin:0}.task-spaces h3{font-size:14px;margin:8px 0;font-weight:700}.task-spaces p{margin:10px 0}
.task-spaces button,.task-spaces textarea{box-sizing:border-box;min-height:44px;font:inherit;color:inherit;border:1px solid var(--line,#4c5969);border-radius:7px;background:var(--bg3,#242d38);padding:9px 12px;max-width:100%}
.task-spaces button{cursor:pointer;white-space:normal}.task-spaces button:disabled{opacity:.5;cursor:default}.task-spaces label{display:block;margin:12px 0;min-height:44px}
.task-spaces textarea{width:100%;resize:vertical;display:block}.task-spaces input[type=checkbox]{width:22px;height:22px;vertical-align:middle;margin:0 10px 0 0}
.task-spaces .ts-actions{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}.task-spaces .ts-head{display:flex;align-items:center;gap:10px}.task-spaces .ts-head button{margin-left:auto}
.task-spaces pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;margin:10px 0;padding:10px;background:var(--bg3,#242d38)}
.task-spaces article{border-top:1px solid var(--line,#4c5969);padding:12px 0;overflow-wrap:anywhere}.task-spaces summary{min-height:44px;cursor:pointer}.task-spaces fieldset{min-width:0;overflow-wrap:anywhere}.task-spaces [role=alert]{color:var(--err,#ff9c9c);white-space:pre-wrap}
.task-spaces iframe{width:100%;height:65dvh;min-height:280px;border:1px solid var(--line,#4c5969);background:var(--bg,#111820)}
.task-spaces [hidden]{display:none!important}
body[data-task-space] #taskSpacesOpen,body[data-task-space] #menuBtn,body[data-task-space] #stInspector:not(.on){display:none!important}
.ts-entry{min-height:44px;min-width:0;width:calc(100% - 24px);margin:2px 12px;font:inherit}.ts-child-banner{flex:0 0 auto;max-height:25dvh;overflow:auto;padding:12px;border-bottom:1px solid var(--line,#4c5969);font:14px/1.65 system-ui,sans-serif;overflow-wrap:anywhere}
@media(max-width:480px){.task-spaces{padding:12px}.task-spaces .ts-actions button{flex:1 1 130px}}
`;
    document.head.append(style);
    const d = el('dialog', undefined, 'task-spaces');
    d.id = 'taskSpacesDialog';
    d.setAttribute('aria-labelledby', 'taskSpacesTitle');
    d.innerHTML = `<div class="ts-head"><h2 id="taskSpacesTitle">任务子空间</h2><button type="button" id="taskSpacesClose" aria-label="关闭任务子空间">关闭</button></div>
<section id="tsReview" hidden><p id="tsRoute"></p><p>只使用下方任务文字，不读取父会话历史。创建只建会话，不运行模型，也不更改主会话模型或草稿。</p>
<label>任务<textarea id="tsTask" rows="5"></textarea></label><label>限制条件<textarea id="tsConstraints" rows="3"></textarea></label>
<fieldset id="tsFiles"><legend>附件（默认不外发，勾选才传入）</legend></fieldset>
<label>目标文件（每行一个绝对路径，可空）<textarea id="tsTargets" rows="3" placeholder="/absolute/path/to/file"></textarea></label>
<p>代码只在副本修改；应用前由后端校验原文件冲突。这不是 OS 沙箱，不能据此推断任意命令或工具已被隔离。</p>
<label><input type="checkbox" id="tsConsent">我确认将上述任务、限制条件及勾选附件外发给所选供应商</label>
<div class="ts-actions"><button type="button" id="tsCancel">取消，保留草稿</button><button type="button" id="tsCreate">确认创建（不运行）</button></div></section>
<section id="tsPanel" hidden><p>子空间已创建，点击发送才运行。不会自动发结果给官方；复制结果也只是填入主草稿，不会发送。</p>
<p>结果未必已应用到原文件；以应用状态和实际报告为准。GPU 是否已清理只能看报告，不能由完成状态推断。</p>
<div class="ts-actions"><button type="button" id="tsList">返回列表</button><button type="button" id="tsRefresh">刷新列表</button></div>
<div id="tsRows"></div><div id="tsFrameWrap" hidden><p id="tsFrameLabel"></p></div></section>
<div id="tsError" role="alert"></div>`;
    document.body.append(d);
    const $ = id => d.querySelector('#' + id);
    const error = text => { $('tsError').textContent = text; };
    const entry = el('button', '任务子空间', 'btn ghost ts-entry');
    entry.id = 'taskSpacesOpen'; entry.type = 'button'; entry.setAttribute('aria-haspopup', 'dialog');
    const anchor = document.getElementById('modeBar');
    if (anchor) anchor.before(entry); else document.body.append(entry);
    function stopPoll() { clearTimeout(timer); timer = null; ++epoch; }
    function show() { if (!d.open) d.showModal(); }
    function settle(value) { const done = resolveCreate; resolveCreate = null; if (done) done(value); }
    function close() { stopPoll(); settle(null); d.close(); }
    $('taskSpacesClose').onclick = close;
    $('tsCancel').onclick = close;
    d.addEventListener('cancel', e => { e.preventDefault(); close(); });
    d.addEventListener('close', () => { stopPoll(); settle(null); });
    d.addEventListener('keydown', e => e.stopPropagation());
    async function api(path, payload) {
      const headers = new Headers(a.headers());
      if (payload !== undefined) headers.set('Content-Type', 'application/json');
      const response = await fetch('/api/task-spaces' + path, {
        method: payload === undefined ? 'GET' : 'POST', headers,
        credentials: 'same-origin', ...(payload === undefined ? {} : {body: JSON.stringify(payload)})
      });
      let data;
      try { data = await response.json(); } catch (_) { throw new Error(`HTTP ${response.status}：响应不是有效 JSON`); }
      if (!response.ok) throw new Error(`HTTP ${response.status}：${data.error || data.detail || '任务子空间请求失败'}`);
      return data;
    }
    function requireParent(parent) {
      if (!same(parent)) { error('父会话已改变，请回到原会话后重新操作；未回填或执行新操作。'); return false; }
      return true;
    }
    async function openCreate(selected) {
      if (childId) { note('子空间内不能再创建子空间'); return null; }
      if (creating || resolveCreate) return null;
      if (!selected || !String(selected.provider || '').trim() || !selected.model) {
        note('请选择供应商非空的中转模型，不能使用官方渠道创建子空间'); return null;
      }
      stopPoll(); origin = sid();
      route = {provider: selected.provider, model: selected.model, effort: selected.effort || ''};
      const draft = a.draft() || {};
      // Snapshot only the explicitly supplied draft; there is no history callback.
      files = Array.isArray(draft.files) ? JSON.parse(JSON.stringify(draft.files)) : [];
      $('tsTask').value = String(draft.text || ''); $('tsConstraints').value = '';
      $('tsTargets').value = ''; $('tsConsent').checked = false;
      $('tsRoute').textContent = `供应商：${route.provider} · 模型：${route.model} · 思考：${route.effort || '默认'}`;
      $('tsFiles').replaceChildren(el('legend', '附件（默认不外发，勾选才传入）'));
      files.forEach((file, index) => {
        const label = el('label'), input = el('input'); input.type = 'checkbox'; input.value = String(index);
        label.append(input, document.createTextNode(String(file.name || file.path || '未命名附件')));
        $('tsFiles').append(label);
      });
      if (!files.length) $('tsFiles').append(el('p', '当前草稿没有附件'));
      requestKey = ''; requestSignature = ''; error('');
      $('tsReview').hidden = false; $('tsPanel').hidden = true; show();
      $('tsCancel').focus({preventScroll: true});
      return new Promise(resolve => { resolveCreate = resolve; });
    }
    $('tsCreate').onclick = async () => {
      if (creating || !requireParent(origin)) return;
      if (a.isBusy()) { error('主会话正在运行，请结束后再创建'); return; }
      if (!$('tsConsent').checked) { error('请显式勾选资料外发确认'); return; }
      const task = $('tsTask').value;
      if (!task.trim()) { error('请填写任务'); return; }
      const targets = $('tsTargets').value.split(/\r?\n/).map(x => x.trim()).filter(Boolean);
      if (targets.some(x => !x.startsWith('/') || x.includes('\0'))) { error('目标文件必须是绝对路径，每行一个'); return; }
      const parent = origin;
      const payload = {parent, ...route, task, constraints: $('tsConstraints').value,
        files: [...$('tsFiles').querySelectorAll('input:checked')].map(n => files[Number(n.value)]), targets};
      const signature = JSON.stringify(payload);
      if (!requestKey || signature !== requestSignature) {
        requestKey = crypto.randomUUID(); requestSignature = signature;
      }
      creating = true; $('tsCreate').disabled = true; error('');
      try {
        const data = await api('/create', {...payload, requestKey});
        if (!data.space || !data.space.id) throw new Error('创建响应缺少子空间 ID');
        if (data.space.parent !== parent) throw new Error('创建响应的父会话不匹配，未打开子空间');
        settle(data.space);
        if (!same(parent)) { note('子空间已创建，但父会话已切换；请在原父会话列表查看，未改变当前草稿'); return; }
        // Closing the review during a request never reopens it unexpectedly.
        if (!d.open) { note('子空间已创建，点击任务子空间入口查看；尚未运行'); return; }
        listParent = parent; $('tsReview').hidden = true; $('tsPanel').hidden = false;
        renderRows([data.space]); view(data.space); schedule();
        note('子空间已创建，点击发送才运行');
      } catch (e) { error(e.message); }
      finally { creating = false; $('tsCreate').disabled = false; }
    };
    let frame = null;
    function view(space) {
      if (!requireParent(listParent) || space.parent !== listParent) return;
      $('tsRows').hidden = true; $('tsFrameWrap').hidden = false;
      $('tsFrameLabel').textContent = `子空间 ${space.id}：点击子空间内的发送按钮才运行；关闭面板不会卸载会话。`;
      if (!frame) {
        frame = el('iframe'); frame.title = '独立任务子空间';
        $('tsFrameWrap').append(frame);
      }
      if (frameId !== space.id) {
        // Same-origin session auth only. Never propagate token or arbitrary query data.
        const query = new URLSearchParams();
        const ui = new URLSearchParams(location.search).get('ui');
        if (ui !== null) query.set('ui', ui);
        query.set('taskSpace', space.id);
        frameId = space.id;
        frame.src = location.pathname + '?' + query.toString();
      }
    }
    function rowButton(actions, title, callback) {
      const b = el('button', title); b.type = 'button'; b.onclick = callback; actions.append(b); return b;
    }
    function renderRows(spaces) {
      $('tsRows').replaceChildren();
      if (!spaces.length) $('tsRows').append(el('p', '当前父会话尚无任务子空间。请从模型调度板选择中转模型后创建。'));
      for (const space of spaces) {
        const row = el('article'); row.dataset.spaceId = space.id;
        row.append(el('h3', String(space.task || space.id)));
        const describe = value => typeof value === 'object' && value !== null ? JSON.stringify(value) : String(value ?? '未上报');
        row.append(el('p', `状态：${describe(space.status)} · 活动：${describe(space.active)} · 最后活动：${describe(space.lastActivity)} · 应用：${describe(space.applyState)}`));
        if (space.error) { const problem = el('p', describe(space.error)); problem.setAttribute('role', 'alert'); row.append(problem); }
        if (Array.isArray(space.targets) && space.targets.length) row.append(el('pre', space.targets.map(t => `${t.original} → ${t.staged}`).join('\n')));
        const result = typeof space.result === 'string' ? space.result : '';
        const details = el('details'), summary = el('summary', '结果全文（原样显示）');
        const pre = el('pre', result || '尚无结果'); pre.className = 'ts-result';
        details.append(summary, pre); row.append(details);
        const actions = el('div', undefined, 'ts-actions');
        rowButton(actions, '查看 / 继续', () => view(space));
        const copy = rowButton(actions, '复制回主草稿（不发送）', () => {
          if (!requireParent(listParent) || space.parent !== listParent) return;
          if (a.isBusy()) { error('主会话正在运行，暂不回填草稿'); return; }
          // Host insertion is atomic and must independently validate the parent.
          if (a.insertReceipt(result, listParent)) note('已复制到主草稿，未发送；结果未必已应用，GPU 清理请核对报告');
          else error('主草稿未接受结果，未发送；请确认仍在原父会话');
        });
        copy.disabled = !result;
        for (const [action, title, warning] of [
          ['apply', '应用副本', '确认将副本修改应用到原文件？后端将校验冲突，可能返回 409；结果文本不代表已经应用。这不是 OS 沙箱。'],
          ['rollback', '回滚应用', '确认回滚此子空间已应用的修改？后端将校验冲突，可能返回 409；不能据此推断 GPU 或其他资源已清理。']
        ]) {
          const operationButton = rowButton(actions, title, async event => {
            if (!requireParent(listParent) || space.parent !== listParent) return;
            const parent = listParent, b = event.currentTarget;
            if (b.disabled || operations.has(space.id) || !window.confirm(warning)) return;
            if (!requireParent(parent)) return;
            operations.add(space.id); b.disabled = true; error('');
            try {
              const data = await api('/' + action, {id: space.id});
              if (!data.space || data.space.parent !== parent) throw new Error('操作响应的父会话不匹配');
              if (!requireParent(parent)) return;
              note(action === 'apply' ? '应用请求完成，请查看应用状态' : '回滚请求完成，请查看应用状态');
              await refresh();
            } catch (e) { error(e.message); }
            finally { operations.delete(space.id); b.disabled = false; }
          });
          operationButton.disabled = operations.has(space.id);
        }
        row.append(actions); $('tsRows').append(row);
      }
    }
    function canPoll() { return !childId && d.open && !$('tsPanel').hidden && !document.hidden && same(listParent); }
    function schedule() {
      clearTimeout(timer); timer = null;
      if (canPoll()) timer = setTimeout(refresh, 5000);
    }
    async function refresh() {
      stopPoll();
      if (!canPoll()) { if (d.open && !same(listParent)) error('父会话已改变，请关闭并在目标会话重新打开列表'); return; }
      const ticket = epoch, parent = listParent;
      try {
        const data = await api('?parent=' + encodeURIComponent(parent ?? ''));
        if (ticket !== epoch || !canPoll()) return;
        if (!Array.isArray(data.spaces)) throw new Error('列表响应缺少 spaces');
        renderRows(data.spaces.filter(s => s.parent === parent)); error('');
      } catch (e) { if (ticket === epoch && d.open) error(e.message); }
      finally { if (ticket === epoch) schedule(); }
    }
    async function openList() {
      if (childId || creating || resolveCreate) return;
      listParent = sid(); error(''); $('tsReview').hidden = true; $('tsPanel').hidden = false;
      $('tsRows').hidden = false; $('tsFrameWrap').hidden = true; show();
      await refresh();
    }
    entry.onclick = openList;
    $('tsRefresh').onclick = refresh;
    $('tsList').onclick = () => { $('tsRows').hidden = false; $('tsFrameWrap').hidden = true; refresh(); };
    document.addEventListener('visibilitychange', () => { if (document.hidden) stopPoll(); else if (canPoll()) refresh(); });
    // Adapter for the existing dispatch board without changing its source.
    // Read the board's explicit local selection, never the host's default model.
    function attachDispatch() {
      if (childId) return;
      const board = document.getElementById('dispatchBoard');
      const actions = board && board.querySelector('.dispatch-actions');
      if (!actions || document.getElementById('dispatchTaskSpace')) return;
      const b = el('button', '在独立子空间执行（先审核）', 'btn ghost');
      b.type = 'button'; b.id = 'dispatchTaskSpace';
      b.onclick = () => {
        try {
          const selected = document.getElementById('dispatchModels');
          const [provider, model] = JSON.parse(selected.value);
          if (!provider || !model) { note('请选择供应商非空的中转模型，不能使用官方渠道'); return; }
          const effort = document.getElementById('dispatchEffort').value;
          board.close(); void openCreate({provider, model, effort});
        } catch (_) { note('请先在调度板选择有效的中转模型'); }
      };
      actions.append(b);
      if (observer) { observer.disconnect(); observer = null; }
    }
    if (childId) {
      // Suppress parent surfaces immediately, including before asynchronous boot.
      entry.hidden = true; d.hidden = true;
    } else {
      attachDispatch();
      if (!document.getElementById('dispatchTaskSpace')) {
        observer = new MutationObserver(attachDispatch);
        observer.observe(document.body, {childList: true, subtree: true});
      }
    }
    function bootChild() {
      if (!childId) return Promise.resolve(false);
      if (bootPromise) return bootPromise;
      bootPromise = (async () => {
        const banner = el('aside', '正在加载独立任务子空间…', 'ts-child-banner');
        banner.id = 'taskSpaceBanner'; banner.setAttribute('role', 'status');
        (document.getElementById('main') || document.body).prepend(banner);
        try {
          const data = await api('?id=' + encodeURIComponent(childId));
          if (!data.space || data.space.id !== childId || !data.space.route?.provider || !Array.isArray(data.providers)) throw new Error('子空间响应无效，未进入会话');
          await a.enterChild(data.space, data.providers);
          banner.textContent = `独立任务子空间 ${childId} · 父会话 ${data.space.parent ?? '新会话'}。子空间已创建，点击发送才运行。任务正文已在子会话历史，不自动重复发送；不自动回传或应用。代码副本不是 OS 沙箱。`;
        } catch (e) {
          banner.textContent = '子空间加载失败：' + e.message + '。未自动发送；请刷新重试。';
          banner.setAttribute('role', 'alert'); note(banner.textContent);
        }
        // Even on failure this URL belongs to a child. Never fall through to parent boot.
        return true;
      })();
      return bootPromise;
    }
    return {openCreate, bootChild, isOpen: () => d.open};
  }
  return {create};
})();
