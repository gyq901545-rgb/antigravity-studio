/* Local official usage ledger. Does not call models or query remote quota. */
(function () {
  'use strict';
  let stopPrevious = null;
  const node = (tag, text) => {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    return el;
  };
  const count = value => {
    if (value === null || value === undefined) return '未知';
    const n = Number(value);
    if (!Number.isFinite(n)) return '未知';
    const abs = Math.abs(n);
    if (abs >= 1e9) return (n / 1e9).toFixed(2) + 'B';
    if (abs >= 1e6) return (n / 1e6).toFixed(2) + 'M';
    return n.toLocaleString();
  };
  const exactCount = value => value === null || value === undefined ? '' : Number(value).toLocaleString();
  window.AGOfficialUsage = {
    mount(box, options) {
      if (stopPrevious) stopPrevious();
      let stopped = false, timer = null, serial = 0, controller = null;
      const stop = () => {
        stopped = true;
        clearTimeout(timer);
        if (controller) controller.abort();
      };
      stopPrevious = stop;
      box.style.cssText = 'background:var(--bg3);border:1px solid var(--line2);border-radius:11px;padding:11px 12px';
      const head = node('div');
      head.style.cssText = 'display:flex;gap:8px;align-items:center;flex-wrap:wrap';
      head.appendChild(node('b', '官方用量 · 含已识别子任务'));
      const hours = node('select');
      hours.className = 'inp2'; hours.style.cssText = 'width:auto;min-height:34px';
      [1, 6, 24].forEach(h => { const opt = node('option', '近' + h + '小时'); opt.value = h; hours.appendChild(opt); });
      hours.value = '6';
      const scope = node('select'); scope.className = 'inp2'; scope.style.cssText = 'width:auto;min-height:34px';
      [['all', '全部官方会话'], ['session', '当前会话树']].forEach(([value, label]) => {
        const opt = node('option', label); opt.value = value; scope.appendChild(opt);
      });
      const refresh = node('button', '↻ 本地刷新'); refresh.className = 'btn ghost sm'; refresh.style.width = 'auto';
      head.append(hours, scope, refresh); box.appendChild(head);
      const dataBox = node('div'); dataBox.style.cssText = 'font-size:12px;margin-top:9px;overflow-wrap:anywhere'; box.appendChild(dataBox);
      const info = node('div', '只读本地日志，打开时每30秒刷新；不发模型请求，不混入中转用量。日志可能延迟，时间窗不等于本轮任务。');
      info.style.cssText = 'font-size:11px;color:var(--dim2);margin-top:8px'; box.appendChild(info);
      function render(data) {
        dataBox.replaceChildren();
        const t = data.total || {};
        const sum = node('div'); sum.style.cssText = 'display:grid;grid-template-columns:repeat(auto-fit,minmax(100px,1fr));gap:7px';
        [['生成轮数', t.rounds], ['未缓存输入', t.input_uncached], ['缓存读取', t.cache_read], ['输出(含思考)', t.output]].forEach(([label, value]) => {
          const cell = node('div');
          cell.style.cssText = 'min-width:0;overflow:hidden';
          const numEl = node('b', count(value));
          numEl.style.cssText = 'display:block;font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden;text-overflow:ellipsis';
          if (value !== null && value !== undefined) cell.title = label + '精确值：' + exactCount(value);
          cell.appendChild(numEl); cell.appendChild(node('div', label)); sum.appendChild(cell);
        });
        dataBox.appendChild(sum);
        const unknown = (t.input_uncached_unknown_rounds || 0) + (t.cache_read_unknown_rounds || 0) + (t.output_unknown_rounds || 0);
        const rate = t.cache_rate === null || t.cache_rate === undefined ? '未知' : t.cache_rate + '%';
        dataBox.appendChild(node('p', '输入缓存占比 ' + rate + (unknown ? '（部分轮次未上报，以上为已知量）' : '') + ' · 已记录原生会话 ' + (data.sessions || []).length));
        if (t.large_zero_cache_rounds) {
          const alert = node('div', '⚠ ' + t.large_zero_cache_rounds + '轮输入≥10万且缓存读取为0。可能是首次请求、换模、前缀变化或上游行为，尚不能判定故障。');
          alert.style.color = 'var(--warn)'; dataBox.appendChild(alert);
        }
        const detail = node('details'); detail.appendChild(node('summary', '查看按原生会话拆分（前12项）'));
        (data.sessions || []).slice(0, 12).forEach(s => {
          const row = node('div', s.slot + ' · ' + (s.parent_cid ? '子任务 ' : '主控/辅助 ') + s.cid.slice(0, 8) + ' · ' + (s.models || []).join(', ') + '\n' + s.rounds + '轮｜未缓存 ' + count(s.input_uncached) + '｜缓存 ' + count(s.cache_read) + '｜输出 ' + count(s.output));
          row.style.cssText = 'white-space:pre-wrap;border-top:1px solid var(--line);padding:6px 0'; detail.appendChild(row);
        });
        dataBox.appendChild(detail);
        const errors = data.scan || {};
        const note = node('div', '日志采样：' + new Date((errors.sampled_at || 0) * 1000).toLocaleTimeString() + '。token不是额度账单，不能反推固定倍率或价格。' + ((errors.invalid_lines || errors.unreadable_files) ? '部分源记录读取不完整。' : ''));
        note.style.cssText = 'color:var(--dim2);font-size:11px;margin-top:7px'; dataBox.appendChild(note);
      }
      async function load() {
        clearTimeout(timer);
        const panel = document.getElementById('usagePanel');
        if (stopped || !box.isConnected || !panel || !panel.classList.contains('on')) { stop(); return; }
        if (document.hidden) { timer = setTimeout(load, 30000); return; }
        const seq = ++serial;
        if (controller) controller.abort();
        controller = new AbortController();
        const ownController = controller;
        const timeout = setTimeout(() => ownController.abort(), 20000);
        try {
          refresh.disabled = true;
          const sid = typeof options.session === 'function' ? options.session() : options.session;
          if (scope.value === 'session' && !sid) throw new Error('请先打开一个会话');
          const url = '/api/usage/official?hours=' + hours.value + (scope.value === 'session' ? '&session=' + encodeURIComponent(sid) : '');
          const response = await fetch(url, {headers: options.headers(), signal: ownController.signal});
          const data = await response.json();
          if (!response.ok) throw new Error(data.error || '账本暂不可用');
          if (!stopped && seq === serial) render(data);
        } catch (err) {
          if (!stopped && seq === serial) dataBox.textContent = err.name === 'AbortError' ? '读取超时，请稍后本地刷新。' : '用量暂不可用：' + err.message;
        } finally {
          clearTimeout(timeout);
          if (!stopped && seq === serial) { refresh.disabled = false; timer = setTimeout(load, 30000); }
        }
      }
      hours.onchange = load; scope.onchange = load; refresh.onclick = load;
      load();
      return stop;
    }
  };
}());
