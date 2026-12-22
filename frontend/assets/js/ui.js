/* ============================================================
   平台共享 UI 组件库
   对齐 06-交互原型 v3.13.4 的组件口径，但全部接真实后端。
   提供：抽屉 / 向导 / 统一失败卡 / 5 节点流程条 / Canvas 标注 /
         迷你图表 / 权限门禁 / 页面局部重渲染。
   ============================================================ */
import { esc, chip, modal, toast, post, get, state, can, icon } from './core.js';

/* ---------- 抽屉（右侧滑出，原型 .drawer） ---------- */
export function drawer({ title, sub = '', body = '', footer = '', wide = false, onMount }) {
  const root = document.getElementById('modals');
  const mask = document.createElement('div');
  mask.className = 'drawer-mask';
  mask.innerHTML = `<div class="drawer ${wide ? 'lg' : ''}">
    <div class="drawer-head"><div><h3>${esc(title)}</h3>${sub ? `<p>${esc(sub)}</p>` : ''}</div>
      <button class="btn tiny" data-dclose>关闭</button></div>
    <div class="drawer-body">${body}</div>
    ${footer ? `<div class="drawer-foot">${footer}</div>` : ''}</div>`;
  const close = () => mask.remove();
  mask.addEventListener('click', e => { if (e.target === mask) close(); });
  mask.querySelector('[data-dclose]').onclick = close;
  root.appendChild(mask);
  const api = { el: mask.querySelector('.drawer'), mask, close };
  if (onMount) onMount(api.el, api);
  return api;
}

/* ---------- 多步向导（原型 .wizard-v3 / .wizard-steps） ---------- */
export function wizard({ title, steps, body, footer, onMount }) {
  /* steps: [{key,name}]
     body(stepKey, idx, data) 返回该步 HTML；data 是向导累积的表单数据对象，
     由 collect() 在每次「上一步/下一步」时按 [data-wfield] 收集，
     因此第 2/3 步可以直接读第 1 步选过的值来渲染摘要（如建任务向导的确认页）。
     注意 data 必须声明在 paint() 之前，否则首次 paint 会踩 TDZ。 */
  let idx = 0;
  const data = {};
  const m = modal('', { wide: true });
  const box = m.el.querySelector('.pf-modal');
  function paint() {
    const key = steps[idx].key;
    box.innerHTML = `<h3>${esc(title)}</h3>
      <div class="wizard-steps" style="margin-top:10px">${steps.map((s, i) =>
        `<div class="ws ${i === idx ? 'on' : i < idx ? 'done' : ''}"><span class="n">${i + 1}</span><span>${esc(s.name)}</span></div>`).join('')}</div>
      <div class="wiz-body">${body(key, idx, data)}</div>
      <div class="pf-actions" style="justify-content:flex-end;margin-top:14px">
        <button class="btn" data-wx>取消</button>
        ${idx > 0 ? '<button class="btn" data-wprev>上一步</button>' : ''}
        ${idx < steps.length - 1 ? '<button class="btn primary" data-wnext>下一步 →</button>' : (footer || '<button class="btn primary" data-wdone>确认提交</button>')}
      </div>`;
    box.querySelector('[data-wx]').onclick = m.close;
    const prev = box.querySelector('[data-wprev]');
    if (prev) prev.onclick = () => { collect(); idx--; paint(); };
    const next = box.querySelector('[data-wnext]');
    if (next) next.onclick = () => { if (collect() === false) return; idx++; paint(); };
    if (onMount) onMount(box, key, idx, m, data);
  }
  function collect() {
    box.querySelectorAll('[data-wfield]').forEach(el => {
      data[el.dataset.wfield] = el.type === 'checkbox' ? el.checked : el.value;
    });
    return true;
  }
  paint();
  return { el: box, data, close: m.close, repaint: paint };
}

/* ---------- 统一失败卡（原型 failureInfo / failureActions 口径） ---------- */
const FAIL_MAP = {
  WATERTIGHT_FREE_EDGE: {
    title: '水密失败：自由边未清零', category: '参数', cls: 'warn',
    reason: '公差 ×5 重试后自由边仍不为 0，可能由缝隙、穿插或孔洞导致。',
    kb: [['EX-05', '自由边清零后再分部件'], ['E-1201', '网格最小角偏低的三步处理']],
  },
  MESH_QUALITY_GATE: {
    title: '质量闸门失败：最小角低于阈值', category: '参数', cls: 'warn',
    reason: '局部狭长面导致最小角低于 10°，需回退加密或重做表面网格。',
    kb: [['E-1201', '网格最小角偏低的三步处理']],
  },
  SERVICE_UNAVAILABLE: {
    title: '服务不可用：GridStar 未连接', category: '环境', cls: 'err',
    reason: 'GridStar 1313 / FastMCP 5656 无响应，无法派发网格工具调用。', kb: [],
  },
  MODEL_MISSING: {
    title: '模型缺失：识别权重未提供', category: '模型', cls: 'warn',
    reason: '11 类缺陷专用识别模型权重未提供，真实识别不可用；可切换沙箱模式验证流程。', kb: [],
  },
  TOOL_ERROR: {
    title: '工具执行失败：未返回结构化结果', category: '工具', cls: 'err',
    reason: '工具进程退出或返回恒定值，按不可用处理，禁止盲目重试。', kb: [],
  },
};

export function failureInfo(code) {
  return { code, title: '任务失败：' + code, reason: '阶段执行未通过，需要人工确认。', category: '工具', cls: 'err', kb: [], ...(FAIL_MAP[code] || {}) };
}

/**
 * 渲染统一失败卡。
 * card 可为后端 /tasks/{id}/failure 返回，或 {code,message,evidence,retry:{attempt,max}}
 * 返回 HTML；动作按钮带 data-fail-act，需调用 bindFailure 绑定。
 */
export function failureCardHTML(card, taskId) {
  const info = failureInfo(card.code);
  const attempt = card.retry?.attempt ?? card.attempt ?? 0;
  const max = card.retry?.max ?? 3;
  const exhausted = attempt >= max;
  const acts = [];
  if (info.category === '环境') acts.push({ k: 'service', label: '重启 GridStar 服务', primary: true });
  if (!exhausted) acts.push({ k: 'retry', label: `按建议调参重试（第 ${attempt + 1}/${max} 次）`, primary: info.category !== '环境' });
  acts.push({ k: 'geom', label: '回 02A 重新识别（开新一轮）' });
  if (['WATERTIGHT_FREE_EDGE', 'MESH_QUALITY_GATE'].includes(card.code)) acts.push({ k: 'annotate', label: '一键标注可疑区域' });
  acts.push({ k: 'ask', label: '转对话求助' });
  const ev = typeof card.evidence === 'string' ? card.evidence : (card.evidence ? JSON.stringify(card.evidence) : '');
  return `<div class="fail-card" data-fail-card="${esc(taskId || '')}" data-code="${esc(card.code)}">
    <div class="fc-h"><div>${icon('alert', 14)}<b>${esc(info.title)}</b>
      ${chip(card.code, 'bad')}${chip('归类：' + info.category, info.cls === 'err' ? 'bad' : 'warn')}
      ${chip(`重试 ${attempt}/${max}`, exhausted ? 'bad' : '')}</div></div>
    <div class="fc-body">
      <p><b>原因</b>：${esc(card.message || info.reason)}</p>
      ${ev ? `<p><b>证据</b>：<span class="pf-mono">${esc(ev)}</span></p>` : ''}
      ${card.stage ? `<p><b>失败阶段</b>：${esc(card.stage)}</p>` : ''}
      ${exhausted ? '<p style="color:var(--danger,#b42318)"><b>自动重试已用尽（3/3），已转人工。</b>请调参、回 02A 或转对话求助。</p>' : ''}
      ${info.kb.length ? `<p><b>知识库参考</b>：${info.kb.map(k => `<a href="#/knowledge?search=${encodeURIComponent(k[1])}">${esc(k[0])} ${esc(k[1])}</a>`).join(' · ')}</p>` : ''}
      <details style="margin-top:6px"><summary style="cursor:pointer;font-size:11px">协作过程（失败如何被处理）</summary>
        <div class="pf-mini" style="margin-top:5px;line-height:1.8">1 执行位判定失败 → 2 Orchestrator 归类（${esc(info.category)}）→ 3 按归类选择回退目标 → 4 重试计数 +1 → 5 耗尽转人工并给出 ≤4 个出路</div></details>
      <div class="pf-actions">${acts.slice(0, 4).map(a =>
        `<button class="btn tiny ${a.primary ? 'primary' : ''}" data-fail-act="${a.k}" data-task="${esc(taskId || '')}">${esc(a.label)}</button>`).join('')}</div>
    </div></div>`;
}

export function bindFailure(root, { onRetry, onReload } = {}) {
  root.querySelectorAll('[data-fail-act]').forEach(b => b.onclick = async () => {
    const k = b.dataset.failAct, tid = b.dataset.task;
    const card = b.closest('[data-fail-card]');
    const code = card?.dataset.code || '';
    try {
      if (k === 'service') {
        toast('正在重启 GridStar…', '');
        await post('/services/gridstar/start', {});
        toast('GridStar 已连接，可重试任务', 'ok');
      } else if (k === 'retry') {
        if (!tid) { toast('该失败未绑定任务，无法重试', 'warn'); return; }
        if (onRetry) await onRetry(tid); else await post(`/tasks/${tid}/retry`, { mode: 'resume' });
        toast('已从失败阶段重派', 'ok');
      } else if (k === 'geom') {
        await post('/flow/context', { lastError: code, cleanFiles: [], planExecuted: false }).catch(() => {});
        location.hash = '#/defect?tab=ident&loopback=1';
        return;
      } else if (k === 'annotate') {
        annotateTool({
          title: '失败区域标注', sub: '框选可疑区域，保存后回流对应识别模型',
          labels: [{ key: 'hole', name: '孔洞/缝隙' }, { key: 'overlap', name: '面重叠/自相交' }, { key: 'leak', name: '泄漏口' }],
          verdicts: [{ key: 'false', name: '误检' }, { key: 'miss', name: '漏检' }],
          onSave: async p => {
            await post('/annotations/mesh/labels', {
              sample_id: 'FAIL-' + (tid || 'manual'), source_uri: tid || '',
              label: { class: p.labelName, part: p.labelName, issue: p.verdictName, note: p.note, boxes: p.boxes },
            }).catch(() => {});
            toast('失败区域标注已保存并回流', 'ok');
          },
        });
        return;
      } else if (k === 'ask') {
        const info = failureInfo(code);
        sessionStorage.setItem('cfd.ask', `任务 ${tid} ${info.title}。${info.reason} 请帮我诊断下一步。`);
        location.hash = '#/chat?ask=1';
        return;
      }
      if (onReload) onReload();
    } catch (e) { toast(esc(e.message), 'err'); }
  });
}

/* ---------- 全站 5 节点流程条（原型 CFD.flow） ---------- */
export const FLOW_NODES = [
  { key: 'ready', name: '数模就绪', href: '#/defect?tab=ident' },
  { key: 'defect', name: '缺陷处理', href: '#/defect?tab=fix' },
  { key: 'parts', name: '分部件确认', href: '#/mesh?tab=part' },
  { key: 'mesh', name: '网格执行', href: '#/mesh?tab=progress' },
  { key: 'done', name: '产物与沉淀', href: '#/mesh?tab=result' },
];

export function flowIndex(ctx) {
  if (!ctx) return 0;
  if (ctx.taskId) return 3;
  if (ctx.partsConfirmed) return 3;
  if ((ctx.cleanFiles || []).length) return 2;
  if (ctx.planExecuted) return 1;
  if (ctx.dir || ctx.defects) return 1;
  return 0;
}

export function flowStrip(ctx, current = '') {
  const at = flowIndex(ctx);
  const desc = [
    `${(ctx?.dir ? 1 : 0) ? '目录已选' : '待导入数模'}`,
    ctx?.planExecuted ? '方案已执行' : `${ctx?.defects || 0} 类待处理`,
    ctx?.partsConfirmed ? '已确认' : '待人工确认',
    ctx?.taskId ? ctx.taskId : '未提交任务',
    (ctx?.cleanFiles || []).length ? `${ctx.cleanFiles.length} 个干净数模` : '待放行',
  ];
  return `<div class="flow-strip" style="grid-template-columns:repeat(5,minmax(0,1fr))">${FLOW_NODES.map((n, i) =>
    `<a class="fs ${i < at ? 'ok' : i === at ? 'on' : ''}" href="${n.href}" style="text-decoration:none;color:inherit">
      <div class="n">STEP ${i + 1}</div><div class="t">${esc(n.name)}</div><div class="d">${esc(desc[i])}</div></a>`).join('')}</div>`;
}

/* ---------- Canvas 标注工具（原型 annotate.js 口径，保存走真实接口） ---------- */
export function annotateTool(opts = {}) {
  const labels = opts.labels || [{ key: 'x', name: '未分类' }];
  const verdicts = opts.verdicts || [{ key: 'false', name: '误检' }, { key: 'miss', name: '漏检' }, { key: 'label', name: '类别标错' }];
  const boxes = [];
  let cur = null, start = null;
  const m = modal(`<h3>${esc(opts.title || '标注工具')}</h3>
    <div class="pf-sub" style="margin-bottom:10px">${esc(opts.sub || '在几何视图上框选区域，选择类别与判定后保存')}</div>
    <div class="at-wrap">
      <div class="at-canvas-box"><canvas id="at-canvas" width="560" height="330"></canvas>
        <div class="at-hint">按住鼠标拖拽框选区域；可框选多处</div></div>
      <div class="at-side">
        <label class="pf-field"><b>类别标签</b><select class="pf-select" id="at-label">${labels.map(l => `<option value="${esc(l.key)}">${esc(l.name)}</option>`).join('')}</select></label>
        <label class="pf-field" style="margin-top:8px"><b>判定</b><select class="pf-select" id="at-verdict">${verdicts.map(v => `<option value="${esc(v.key)}">${esc(v.name)}</option>`).join('')}</select></label>
        <label class="pf-field" style="margin-top:8px"><b>说明</b><input class="pf-input" id="at-note" placeholder="例如：尾段对接环应为 2 处"></label>
        <div class="at-list-h">已框选 <b id="at-count">0</b> 处</div>
        <div class="at-list" id="at-list"></div>
        <div class="pf-actions"><button class="btn tiny" id="at-undo">撤销最后一处</button><button class="btn tiny" id="at-clear">清空</button></div>
        <div class="note-line" style="margin-top:10px"><span class="ic">✦</span><span>保存后写入标注数据集，样本数 +1 回流到对应识别模型；可在训练页增量训练。</span></div>
      </div></div>
    <div class="pf-actions" style="justify-content:flex-end;margin-top:12px">
      <button class="btn" data-x>取消</button><button class="btn primary" id="at-save">保存标注</button></div>`, { wide: true });
  const el = m.el;
  const cv = el.querySelector('#at-canvas'), ctx = cv.getContext('2d');
  const listEl = el.querySelector('#at-list'), countEl = el.querySelector('#at-count');

  function draw() {
    const W = cv.width, H = cv.height;
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = '#fbfdff'; ctx.fillRect(0, 0, W, H);
    ctx.strokeStyle = '#e8eef5'; ctx.lineWidth = 1;
    for (let x = 40; x < W; x += 40) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke(); }
    for (let y = 40; y < H; y += 40) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke(); }
    ctx.strokeStyle = '#7b8a99'; ctx.lineWidth = 1.6; ctx.fillStyle = '#f2f7fd';
    ctx.beginPath();
    ctx.moveTo(40, 165); ctx.quadraticCurveTo(90, 90, 150, 78);
    ctx.lineTo(430, 92); ctx.quadraticCurveTo(478, 96, 520, 128);
    ctx.lineTo(520, 202); ctx.quadraticCurveTo(478, 236, 430, 240);
    ctx.lineTo(150, 252); ctx.quadraticCurveTo(90, 240, 40, 165);
    ctx.closePath(); ctx.fill(); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(300, 92); ctx.lineTo(300, 240); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(430, 92); ctx.lineTo(430, 240); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(250, 95); ctx.lineTo(300, 40); ctx.lineTo(330, 45); ctx.lineTo(300, 95); ctx.closePath(); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(250, 237); ctx.lineTo(300, 292); ctx.lineTo(330, 287); ctx.lineTo(300, 237); ctx.closePath(); ctx.stroke();
    ctx.fillStyle = '#8a97a6'; ctx.font = '10px sans-serif';
    ctx.fillText('弹头', 100, 150); ctx.fillText('弹身', 210, 150); ctx.fillText('尾段', 350, 150);
    if (opts.focus) {
      const f = opts.focus;
      ctx.strokeStyle = '#b42318'; ctx.lineWidth = 1.4;
      ctx.beginPath(); ctx.arc(f.x, f.y, 9, 0, Math.PI * 2); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(f.x - 13, f.y); ctx.lineTo(f.x + 13, f.y);
      ctx.moveTo(f.x, f.y - 13); ctx.lineTo(f.x, f.y + 13); ctx.stroke();
    }
    boxes.forEach((b, i) => {
      ctx.strokeStyle = '#1c6440'; ctx.fillStyle = 'rgba(28,100,64,.10)'; ctx.lineWidth = 1.4;
      ctx.fillRect(b.x, b.y, b.w, b.h); ctx.strokeRect(b.x, b.y, b.w, b.h);
      ctx.fillStyle = '#1c6440'; ctx.font = '10px sans-serif'; ctx.fillText('#' + (i + 1), b.x + 3, b.y + 12);
    });
    if (cur) {
      ctx.strokeStyle = '#1f5fbf'; ctx.setLineDash([4, 3]); ctx.fillStyle = 'rgba(31,95,191,.08)';
      ctx.fillRect(cur.x, cur.y, cur.w, cur.h); ctx.strokeRect(cur.x, cur.y, cur.w, cur.h); ctx.setLineDash([]);
    }
  }
  function renderList() {
    countEl.textContent = boxes.length;
    listEl.innerHTML = boxes.length ? boxes.map((b, i) =>
      `<div class="at-item"><span class="pf-mono">#${i + 1}</span><span>${Math.round(b.x)},${Math.round(b.y)} · ${Math.round(b.w)}×${Math.round(b.h)}</span>
       <span class="grow"></span><button class="btn tiny" data-at-del="${i}">删除</button></div>`).join('')
      : '<div class="pf-mini">尚未框选区域。</div>';
    el.querySelectorAll('[data-at-del]').forEach(b => b.onclick = () => { boxes.splice(+b.dataset.atDel, 1); renderList(); draw(); });
  }
  const pos = e => { const r = cv.getBoundingClientRect(); return { x: (e.clientX - r.left) * cv.width / r.width, y: (e.clientY - r.top) * cv.height / r.height }; };
  cv.addEventListener('mousedown', e => { start = pos(e); cur = { x: start.x, y: start.y, w: 0, h: 0 }; draw(); });
  cv.addEventListener('mousemove', e => {
    if (!start) return; const p = pos(e);
    cur = { x: Math.min(start.x, p.x), y: Math.min(start.y, p.y), w: Math.abs(p.x - start.x), h: Math.abs(p.y - start.y) };
    draw();
  });
  function onUp() {
    if (!el.isConnected) { window.removeEventListener('mouseup', onUp); return; }
    if (!start) return;
    if (cur && cur.w > 6 && cur.h > 6) { boxes.push(cur); renderList(); }
    start = null; cur = null; draw();
  }
  window.addEventListener('mouseup', onUp);
  const origClose = m.close;
  m.close = () => { window.removeEventListener('mouseup', onUp); origClose(); };
  el.querySelector('#at-undo').onclick = () => { boxes.pop(); renderList(); draw(); };
  el.querySelector('#at-clear').onclick = () => { boxes.length = 0; renderList(); draw(); };
  el.querySelector('[data-x]').onclick = m.close;
  el.querySelector('#at-save').onclick = () => {
    if (!boxes.length) { toast('请先在几何视图上框选区域', 'warn'); return; }
    const lab = el.querySelector('#at-label'), ver = el.querySelector('#at-verdict');
    const payload = {
      label: lab.value, labelName: lab.selectedOptions[0].textContent,
      verdict: ver.value, verdictName: ver.selectedOptions[0].textContent,
      note: el.querySelector('#at-note').value.trim(),
      boxes: boxes.map(b => ({ x: Math.round(b.x), y: Math.round(b.y), w: Math.round(b.w), h: Math.round(b.h) })),
    };
    m.close();
    if (opts.onSave) opts.onSave(payload);
  };
  renderList(); draw();
  return m;
}

/* ---------- 迷你图表（无外部依赖） ---------- */
export function spark(vals, { w = 90, h = 26, color = '#1f5fbf' } = {}) {
  const a = (vals || []).map(Number).filter(v => !isNaN(v));
  if (a.length < 2) return `<svg class="pf-spark" width="${w}" height="${h}"></svg>`;
  const mn = Math.min(...a), mx = Math.max(...a), sp = (mx - mn) || 1;
  const pts = a.map((v, i) => `${(i / (a.length - 1) * (w - 4) + 2).toFixed(1)},${(h - 3 - (v - mn) / sp * (h - 6)).toFixed(1)}`).join(' ');
  return `<svg class="pf-spark" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">
    <polyline points="${pts}" fill="none" stroke="${color}" stroke-width="1.6" stroke-linejoin="round"/>
    <circle cx="${(w - 2).toFixed(1)}" cy="${(h - 3 - (a[a.length - 1] - mn) / sp * (h - 6)).toFixed(1)}" r="2" fill="${color}"/></svg>`;
}

export function bars(items, { max = 0, color = '#2f6fbf' } = {}) {
  const mx = max || Math.max(1, ...items.map(i => Number(i.value) || 0));
  return `<div style="display:grid;gap:5px">${items.map(i =>
    `<div class="pf-row" style="gap:7px"><span class="pf-mini" style="min-width:96px">${esc(i.label)}</span>
     <div class="pf-bar" style="flex:1"><span style="width:${Math.min(100, (Number(i.value) || 0) / mx * 100)}%;background:${esc(i.color || color)}"></span></div>
     <b class="pf-mono" style="min-width:42px;text-align:right">${esc(i.value)}</b></div>`).join('')}</div>`;
}

export function confBar(v) {
  const p = Math.max(0, Math.min(1, Number(v) || 0));
  const c = p >= .85 ? '#2f9e6b' : p >= .6 ? '#c9a24a' : '#c0392b';
  return `<div class="pf-row" style="gap:6px"><div class="pf-bar" style="width:56px"><span style="width:${p * 100}%;background:${c}"></span></div><span class="pf-mono">${p.toFixed(2)}</span></div>`;
}

/* ---------- 权限门禁（原型 data-gate / applyGates） ---------- */
const GATE_PERM = {
  approve: 'approve', write: 'knowledge_write', train: 'train',
  writeMemory: 'memory_write', config: 'config', userAdmin: 'user_admin',
  knowledgeApprove: 'knowledge_approve', memoryApprove: 'memory_approve',
};
export function applyGates(root) {
  root.querySelectorAll('[data-gate]').forEach(el => {
    const perm = GATE_PERM[el.dataset.gate] || el.dataset.gate;
    if (can(perm)) {
      /* v3.23 修复：原来有权限时直接 return，**只加锁不解锁**。
         页面二次调用 applyGates（如 Schema 类型行异步重绘）或身份切换到更高权限后，
         上一轮打的 disabled / .pf-gated 会一直留着，表现为「管理员也点不动」。
         这里只撤销**本函数自己加的**锁（认 .pf-gated 标记），
         业务侧自己设的 disabled（如「已连接时禁用启动」）一概不动。 */
      if (el.classList.contains('pf-gated')) {
        el.classList.remove('pf-gated');
        el.disabled = false;
        if (el.title === '当前身份无此操作权限') el.removeAttribute('title');
      }
      if (el.dataset.gateMode === 'hide') el.style.display = '';
      return;
    }
    if (el.dataset.gateMode === 'hide') { el.style.display = 'none'; return; }
    el.disabled = true;
    el.title = '当前身份无此操作权限';
    el.classList.add('pf-gated');
  });
}

/* ---------- 空态 / 骨架 ---------- */
export function empty(text, action = '') {
  return `<div class="pf-empty">${esc(text)}${action ? `<div style="margin-top:8px">${action}</div>` : ''}</div>`;
}
export function loading(text = '加载中…') { return `<div class="pf-empty">${esc(text)}</div>`; }

/* ---------- 图谱依据弹窗（原型「图谱依据 · <类型>」） ---------- */
export async function graphEvidence(title, query) {
  const m = modal(`<h3>图谱依据 · ${esc(title)}</h3><div class="pf-sub" style="margin-bottom:10px">图谱路径 + 知识原文，来自 GraphRAG 混合检索</div><div id="ge-body">${loading('检索图谱与知识库…')}</div>
    <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>关闭</button><a class="btn primary" href="#/knowledge?tab=graph">在图谱中查看</a></div>`, { wide: true });
  m.el.querySelector('[data-x]').onclick = m.close;
  const box = m.el.querySelector('#ge-body');
  try {
    const d = await post('/graph/query', { query: query || title, top_k: 5 });
    const paths = d.paths || [];
    box.innerHTML = paths.length ? `${paths.map(p =>
      `<div class="gpath"><span class="sc">${(p.score ?? 0).toFixed ? p.score.toFixed(2) : p.score ?? ''}</span>
        <b>${esc(p.node?.label || '')}</b> <span class="rel">${esc(p.node?.type || '')}</span>
        ${(p.edges || []).map(e => `<div style="margin-top:3px">—<span class="rel">${esc(e.relation)}</span>→ ${esc(e.label || e.target_id || '')}</div>`).join('')}
        ${p.refs?.kbEntryId ? `<div style="margin-top:4px"><a href="#/knowledge?entry=${esc(p.refs.kbEntryId)}">查看知识条目 ${esc(p.refs.kbEntryId)}</a></div>` : ''}</div>`).join('')}
      <div class="pf-mini" style="margin-top:6px">权重：图谱 0.45 / 向量 0.40 / 关键词 0.15</div>`
      : '<div class="ev-degrade" style="border:1px solid;border-radius:8px;padding:8px">本轮未检索到图谱依据，按 Skill 规则回答。</div>';
  } catch (e) {
    box.innerHTML = `<div class="ev-degrade" style="border:1px solid;border-radius:8px;padding:8px">图谱不可用（${esc(e.code || e.message)}），已降级为规则口径。</div>`;
  }
  return m;
}

/* ---------- 轻量 Markdown 渲染（v3.22 #64 智能问答回复排版正规化） ----------
   用户口径：「智能问答这里你这个回复的格式啊、字体应该更正规一点吧」。
   问题根因：原来气泡是 esc(content) + white-space:pre-wrap 纯文本，
   LLM 输出的 ## 标题 / - 列表 / **粗体** / `代码` / 表格 全以原始符号显示，
   而原型 03 页用的是结构化 HTML（<p>/<b>/<code>/列表），两边观感差很多。

   为什么自己写而不引 marked/markdown-it：内网离线、零 CDN 是硬约束，
   而对话回复用到的 Markdown 子集很小。这里只实现必要语法，**先整体转义再受控放行**，
   所以不存在 XSS：任何用户/模型内容里的 < > & 都已变成实体，
   只有本函数自己生成的标签才是真标签。

   支持：标题 h1-h4、无序/有序列表（含嵌套一层）、粗体/斜体/行内代码、
        围栏代码块、引用块、分隔线、表格、链接（仅 http/https/站内 hash）、段落。
   不支持（有意省略）：图片、HTML 直通、脚注 —— 对话场景用不到，且放开有风险。 */
export function mdToHtml(src) {
  const raw = String(src == null ? '' : src);
  if (!raw.trim()) return '';
  // 统一换行，去掉围栏代码块外的行尾多余空格
  const lines = raw.replace(/\r\n?/g, '\n').split('\n');

  /* 行内语法：入参必须是**已转义**的文本，输出受控 HTML */
  const inline = (t) => {
    let s = esc(t);
    // 行内代码与链接先抽出占位，避免其中的 * / _ 被误判为强调语法（如含下划线的 URL）
    const codes = [];
    s = s.replace(/`([^`]+)`/g, (_m, c) => {
      codes.push(c);
      return '\u0000C' + (codes.length - 1) + '\u0000';
    });
    const links = [];
    s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_m, txt, href) => {
      const safe = /^(https?:\/\/|#\/)/i.test(href);
      links.push(safe ? `<a href="${href}" target="_blank" rel="noopener">${txt}</a>` : txt);
      return '\u0000L' + (links.length - 1) + '\u0000';
    });
    s = s.replace(/\*\*\*([^*]+)\*\*\*/g, '<strong><em>$1</em></strong>')
         .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
         .replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>')
         .replace(/(^|\W)_([^_\n]+)_(?=\W|$)/g, '$1<em>$2</em>')
         .replace(/~~([^~]+)~~/g, '<del>$1</del>');
    // 知识库/记忆引用标注做成小徽标，与来源行呼应
    s = s.replace(/\[(\d+)\]/g, '<sup class="md-cite">[$1]</sup>')
         .replace(/\(M(\d+)\)/g, '<sup class="md-cite mem">(M$1)</sup>');
    s = s.replace(/\u0000L(\d+)\u0000/g, (_m, i) => links[+i]);
    s = s.replace(/\u0000C(\d+)\u0000/g, (_m, i) => '<code>' + codes[+i] + '</code>');
    return s;
  };

  const out = [];
  let i = 0;
  /* 列表栈：支持一层嵌套（对话里够用），元素为 {tag, indent} */
  let listStack = [];
  const closeLists = (toDepth = 0) => {
    while (listStack.length > toDepth) out.push('</' + listStack.pop().tag + '>');
  };
  let para = [];
  const flushPara = () => {
    if (para.length) { out.push('<p>' + inline(para.join(' ')) + '</p>'); para = []; }
  };

  while (i < lines.length) {
    const line = lines[i];

    // 围栏代码块 ```lang
    const fence = line.match(/^\s*```(\w*)\s*$/);
    if (fence) {
      flushPara(); closeLists();
      const buf = [];
      i++;
      while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) { buf.push(lines[i]); i++; }
      i++; // 跳过收尾 ```
      out.push('<pre class="md-pre"' + (fence[1] ? ' data-lang="' + esc(fence[1]) + '"' : '')
        + '><code>' + esc(buf.join('\n')) + '</code></pre>');
      continue;
    }

    // 空行 → 段落/列表边界
    if (!line.trim()) { flushPara(); closeLists(); i++; continue; }

    // 分隔线
    if (/^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/.test(line)) {
      flushPara(); closeLists(); out.push('<hr class="md-hr">'); i++; continue;
    }

    // 标题
    const h = line.match(/^\s*(#{1,6})\s+(.*)$/);
    if (h) {
      flushPara(); closeLists();
      const lv = Math.min(h[1].length, 4);   // 气泡里最多到 h4，避免字号失控
      out.push('<h' + lv + ' class="md-h">' + inline(h[2].replace(/\s*#+\s*$/, '')) + '</h' + lv + '>');
      i++; continue;
    }

    // 引用块（连续多行合并）
    if (/^\s*>\s?/.test(line)) {
      flushPara(); closeLists();
      const buf = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) { buf.push(lines[i].replace(/^\s*>\s?/, '')); i++; }
      out.push('<blockquote class="md-quote">' + inline(buf.join(' ')) + '</blockquote>');
      continue;
    }

    // 表格：| a | b | 紧跟 |---|---|
    if (/^\s*\|.*\|\s*$/.test(line) && i + 1 < lines.length && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1])) {
      flushPara(); closeLists();
      const cells = (r) => r.trim().replace(/^\||\|$/g, '').split('|').map(x => x.trim());
      const head = cells(line);
      i += 2;
      const body = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) { body.push(cells(lines[i])); i++; }
      out.push('<table class="md-tbl"><thead><tr>' + head.map(c => '<th>' + inline(c) + '</th>').join('')
        + '</tr></thead><tbody>' + body.map(r => '<tr>' + r.map(c => '<td>' + inline(c) + '</td>').join('') + '</tr>').join('')
        + '</tbody></table>');
      continue;
    }

    // 列表项（按缩进决定层级：每 2 空格一层）
    const li = line.match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
    if (li) {
      flushPara();
      const depth = Math.min(Math.floor(li[1].replace(/\t/g, '  ').length / 2), 1) + 1;
      const tag = /^\d/.test(li[2]) ? 'ol' : 'ul';
      while (listStack.length > depth) out.push('</' + listStack.pop().tag + '>');
      if (listStack.length < depth) { out.push('<' + tag + ' class="md-list">'); listStack.push({ tag }); }
      else if (listStack[listStack.length - 1].tag !== tag) {
        out.push('</' + listStack.pop().tag + '>');
        out.push('<' + tag + ' class="md-list">'); listStack.push({ tag });
      }
      out.push('<li>' + inline(li[3]) + '</li>');
      i++; continue;
    }

    // 普通文本行：累积成段落（软换行合并，与原型 <p> 观感一致）
    closeLists();
    para.push(line.trim());
    i++;
  }
  flushPara(); closeLists();
  return out.join('');
}