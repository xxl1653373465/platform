/* ============================================================
   缺陷识别 · 轻交互标注示例工具（独立组件，解耦）
   ------------------------------------------------------------
   用户口径（2026-12-02）：
     「缺陷识别直接做一个轻交互工具（做一个示例就好，后续别人会做，
       我只要展示调起），里面不仅能标注缺陷数据（展示出已知的一些缺陷），
       还能人工处理一些缺陷修复（目前可以先用缺陷处理的那几种）」

   因此本组件只做三件事，且每件都接真实后端：
     1. 展示已知缺陷  GET  /defect/annotate/known
        （本轮识别结果 + 11 类缺陷目录 + 历史回流样本）
     2. 标注缺陷数据  POST /defect/correct   → 回流 defect 域标注集
     3. 人工缺陷修复  POST /defect/manual-fix（方法取自缺陷处理目录）

   解耦要点：
     - 独立文件，不改动 ui.js 的 annotateTool（部件侧曾共用，现已改调 GridStar）
     - 不依赖任何页面内部状态，只吃 opts + 后端接口，任何页面都能调起
     - 完整标注工具由他人后续实现，本文件顶部与界面内均明确标注「示例」
   ============================================================ */
import { esc, get, post, toast, modal } from './core.js';

/* 11 类缺陷缩略图（与 02A 页面同一套视觉语言，独立复制一份避免跨页依赖） */
const THUMBS = {
  hole: '<rect x="5" y="5" width="38" height="24" rx="3"/><circle cx="24" cy="17" r="4.5" stroke-dasharray="2 1.6"/>',
  overlap: '<rect x="6" y="7" width="20" height="18" rx="2"/><rect x="19" y="10" width="20" height="18" rx="2" stroke-dasharray="3 2"/>',
  redun: '<path d="M6 24L24 8l18 16z"/><path d="M15 16h18M24 8v16"/><path d="M38 22l4 5"/>',
  baffle: '<rect x="7" y="6" width="34" height="22" rx="3"/><path d="M24 8v18" stroke-dasharray="3 2"/>',
  curve: '<path d="M6 24c8-16 28-16 36 0"/><circle cx="14" cy="18" r="1.6"/><circle cx="34" cy="18" r="1.6"/>',
  nonmanifold: '<path d="M8 8l16 18 16-18"/><path d="M24 26V9"/><circle cx="24" cy="26" r="1.8"/>',
  badface: '<rect x="7" y="6" width="34" height="22" rx="3"/><path d="M17 6l5 5-4 4 6 4-3 5"/>',
  tangent: '<path d="M9 26a9 9 0 0 1 18 0"/><path d="M27 26a9 9 0 0 1 12 0"/>',
  curvegap: '<path d="M6 22c7-13 12 6 16 0"/><path d="M28 20c4-8 9 4 14-2"/>',
  inexact: '<path d="M6 24c8-16 28-16 36 0" stroke-dasharray="4 2"/><circle cx="18" cy="15" r="1.4"/><circle cx="30" cy="13" r="1.4"/><circle cx="10" cy="20" r="1.4"/>',
  leak: '<rect x="7" y="6" width="30" height="22" rx="3"/><path d="M37 17h6"/><path d="M40 13l4 4-4 4"/><path d="M31 9v16" stroke-dasharray="2 2"/>',
};
const thumb = k => `<svg class="dg-svg" viewBox="0 0 48 34" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${THUMBS[k] || THUMBS.hole}</svg>`;

/**
 * 调起缺陷轻交互标注示例工具。
 * @param {object} opts
 *   focus      {file,type} 打开时定位到的缺陷（可空）
 *   onSaved    保存标注 / 人工修复成功后的回调（页面据此刷新）
 * @returns {Promise<object>} modal api
 */
export async function defectAnnotateTool(opts = {}) {
  let data = { known: [], catalog: [], history: [], counts: {} };
  try {
    data = await get('/defect/annotate/known');
  } catch (e) {
    toast('已知缺陷清单加载失败：' + esc(e.message), 'err');
  }
  const CAT = data.catalog || [];
  const KNOWN = data.known || [];
  const typeOf = k => CAT.find(t => t.key === k) || CAT[0] || { key: k, name: k, methods: [] };

  /* 当前选中的缺陷：优先 opts.focus，否则第一条已知缺陷 */
  let cur = KNOWN.find(x => (!opts.focus || (x.file === opts.focus.file && x.type === opts.focus.type)))
    || KNOWN[0] || null;
  const boxes = [];
  let start = null, drag = null;
  let mode = 'annotate';                       // annotate 标注 / fix 人工修复

  /* 幂等：平台 modal() 是 append 式可堆叠（confirmBox 依赖），重复调起会叠出多个同名弹窗，
     getElementById 会命中旧弹窗。必须放在所有 await 之后、紧邻 modal()：
     若放在 await 之前，连点时多次调用会在「还没有任何弹窗」时各自清理一遍，
     await 返回后再各自 modal()，照样叠 N 个（这是上一版没修好的真实原因）。 */
  document.querySelectorAll('#modals .pf-overlay').forEach(w => {
    const h = w.querySelector('h3');
    if (h && h.textContent.indexOf('缺陷标注工具') === 0) w.remove();
  });
  const m = modal(`<h3>缺陷标注工具 <span class="chip amber">轻交互示例</span></h3>
    <div class="pf-sub" style="margin-bottom:8px">展示已知缺陷 → 框选标注缺陷数据 / 人工修复缺陷。
      本工具为<b>示例实现</b>，用于演示平台调起标注工具的能力，完整功能后续由他人实现。</div>
    <div class="da-tabs">
      <button class="btn tiny primary" type="button" data-da-mode="annotate">① 标注缺陷数据</button>
      <button class="btn tiny" type="button" data-da-mode="fix">② 人工缺陷修复</button>
      <span class="grow"></span>
      <span class="chip blue" id="da-known-count">已知缺陷 ${KNOWN.length} 处 · ${CAT.length} 类目录</span>
    </div>
    <div class="da-wrap">
      <div class="da-known">
        <div class="da-h">已知缺陷（本轮识别结果）</div>
        <div class="da-known-list" id="da-known-list"></div>
        <div class="da-h" style="margin-top:8px">历史标注样本 <b>${(data.history || []).length}</b> 条</div>
        <div class="da-hist" id="da-hist"></div>
      </div>
      <div class="da-main">
        <div class="da-canvas-box"><canvas id="da-canvas" width="520" height="300"></canvas>
          <div class="at-hint">按住鼠标拖拽框选缺陷区域；可框选多处</div></div>
        <div class="da-cur" id="da-cur"></div>
      </div>
      <div class="da-side" id="da-side"></div>
    </div>
    <div class="pf-actions" style="justify-content:flex-end;margin-top:12px">
      <button class="btn" data-x>关闭</button>
      <button class="btn primary" id="da-save">保存标注并回流</button>
    </div>`, { wide: true });

  const el = m.el;
  const cv = el.querySelector('#da-canvas'), ctx = cv.getContext('2d');

  /* ---------- 已知缺陷列表 ---------- */
  function renderKnown() {
    const box = el.querySelector('#da-known-list');
    box.innerHTML = KNOWN.length ? KNOWN.map((x, i) => {
      const on = cur && cur.file === x.file && cur.type === x.type;
      return `<button class="da-item ${on ? 'on' : ''}" type="button" data-da-pick="${i}">
        ${thumb(x.type)}
        <span class="da-item-t"><b>${esc(x.name)}</b>
          <span class="pf-mini">${esc(x.file)} · ${x.count} 处 · ${x.route === 'geometry' ? '几何规则' : 'AI 识别'}${x.corrected ? ' · 已标注' : ''}${x.manual_fixed ? ' · 已人工修复' : ''}</span></span>
      </button>`;
    }).join('') : '<div class="pf-mini">本轮暂无识别结果。可先在识别页跑一次识别，或直接在下方按缺陷目录标注。</div>';
    el.querySelectorAll('[data-da-pick]').forEach(b => b.onclick = () => {
      cur = KNOWN[+b.dataset.daPick]; boxes.length = 0;
      renderKnown(); renderCur(); renderSide(); draw();
    });
    const hist = el.querySelector('#da-hist');
    const H = (data.history || []).slice(0, 8);
    hist.innerHTML = H.length ? H.map(h =>
      `<div class="da-hist-row"><span class="pf-mono">${esc(h.sample_id)}</span>
        <span>${esc(h.name || h.type)}</span><span class="grow"></span>
        <span class="chip ${h.refluxed ? 'gray' : 'blue'} tiny">${h.refluxed ? '已消费' : '待训练'}</span></div>`).join('')
      : '<div class="pf-mini">暂无历史标注样本。</div>';
  }

  function renderCur() {
    const box = el.querySelector('#da-cur');
    if (!cur) { box.innerHTML = '<span class="pf-mini">未选中缺陷；将按缺陷目录第一项标注。</span>'; return; }
    const geo = cur.route === 'geometry';
    box.innerHTML = `<b>${esc(cur.file)}</b> · ${esc(cur.name)} · ${esc(cur.location || '—')}
      <span class="chip ${geo ? 'teal' : 'blue'} tiny">${geo ? '几何规则路（无训练）' : 'AI 路（可增量训练）'}</span>
      ${cur.rule ? `<span class="pf-mini">判据 ${esc(cur.rule)}</span>` : ''}
      <span class="pf-mini">${esc(cur.impact || '')}</span>`;
  }

  /* ---------- 右侧面板：标注 / 人工修复 ---------- */
  function renderSide() {
    const t = cur ? typeOf(cur.type) : CAT[0];
    const side = el.querySelector('#da-side');
    const saveBtn = el.querySelector('#da-save');
    if (mode === 'annotate') {
      saveBtn.textContent = '保存标注并回流';
      side.innerHTML = `
        <label class="pf-field"><b>缺陷类型（决定回流模型）</b>
          <select class="pf-select" id="da-label">${CAT.map(x =>
            `<option value="${esc(x.key)}" ${t && x.key === t.key ? 'selected' : ''}>${esc(x.name)}</option>`).join('')}</select></label>
        <label class="pf-field" style="margin-top:8px"><b>判定</b>
          <select class="pf-select" id="da-verdict">
            <option value="confirm">确认缺陷</option><option value="false">误检</option>
            <option value="miss">漏检</option><option value="label">类别标错</option></select></label>
        <label class="pf-field" style="margin-top:8px"><b>数量</b>
          <input class="pf-input" id="da-count" value="${cur ? cur.count : 1}"></label>
        <label class="pf-field" style="margin-top:8px"><b>说明</b>
          <input class="pf-input" id="da-note" placeholder="例如：尾段对接环实际 2 处"></label>
        <div class="at-list-h">已框选 <b id="da-count-box">0</b> 处</div>
        <div class="at-list" id="da-boxlist"></div>
        <div class="pf-actions"><button class="btn tiny" id="da-undo">撤销</button><button class="btn tiny" id="da-clear">清空</button></div>
        <div class="note-line" style="margin-top:10px"><span class="ic">✦</span>
          <span>保存写入 <b>defect</b> 标注集（与部件识别数据集完全独立），回流对应 DF-* 模型，可在训练页增量训练。</span></div>`;
      el.querySelector('#da-undo').onclick = () => { boxes.pop(); renderBoxes(); draw(); };
      el.querySelector('#da-clear').onclick = () => { boxes.length = 0; renderBoxes(); draw(); };
      renderBoxes();
    } else {
      saveBtn.textContent = '执行人工修复';
      const ms = (t && t.methods) || [];
      side.innerHTML = `
        <div class="pf-field"><b>人工修复方法</b>
          <span class="pf-mini">方法取自「缺陷处理」目录 · ${esc(t ? t.name : '')} 共 ${ms.length} 项</span></div>
        <div class="da-methods" id="da-methods">${ms.map(x =>
          `<label class="da-method"><input type="checkbox" data-da-m="${esc(x.name)}" ${x.default ? 'checked' : ''}>
            <span><b>${esc(x.name)}</b>${x.default ? '<span class="chip green tiny">默认</span>' : ''}
            <span class="pf-mini">${esc(x.desc || '')}</span></span></label>`).join('')}</div>
        <label class="pf-field" style="margin-top:8px"><b>修复备注</b>
          <input class="pf-input" id="da-fixnote" placeholder="例如：先补大孔再封小孔"></label>
        <div class="note-line" style="margin-top:10px"><span class="ic">✦</span>
          <span>人工修复直接复用缺陷处理的方法；真实几何内核未接入时为流程记录（响应带 simulated 标记），不伪报修复成功。</span></div>`;
    }
  }

  function renderBoxes() {
    const c = el.querySelector('#da-count-box'), l = el.querySelector('#da-boxlist');
    if (!c || !l) return;
    c.textContent = boxes.length;
    l.innerHTML = boxes.length ? boxes.map((b, i) =>
      `<div class="at-item"><span class="pf-mono">#${i + 1}</span>
        <span>${Math.round(b.x)},${Math.round(b.y)} · ${Math.round(b.w)}×${Math.round(b.h)}</span>
        <span class="grow"></span><button class="btn tiny" data-da-del="${i}">删除</button></div>`).join('')
      : '<div class="pf-mini">尚未框选区域。</div>';
    el.querySelectorAll('[data-da-del]').forEach(b => b.onclick = () => {
      boxes.splice(+b.dataset.daDel, 1); renderBoxes(); draw();
    });
  }

  /* ---------- 画布（弹体轮廓 + 网格 + 框选） ---------- */
  // Canvas 无法用 CSS 变量，按当前主题切换配色（深色模式下白底改深底）
  const isDark = () => document.documentElement.getAttribute('data-theme') === 'dark';
  function draw() {
    const dark = isDark();
    const C = dark
      ? { bg: '#111d2d', grid: '#22354c', body: '#1a2b40', bodyLine: '#8fa7bf',
          label: '#93aac2', box: '#34d399', boxFill: 'rgba(52,211,153,.14)',
          drag: '#4f9cff', dragFill: 'rgba(79,156,255,.14)' }
      : { bg: '#fbfdff', grid: '#e8eef5', body: '#f2f7fd', bodyLine: '#7b8a99',
          label: '#8a97a6', box: '#1c6440', boxFill: 'rgba(28,100,64,.10)',
          drag: '#1f5fbf', dragFill: 'rgba(31,95,191,.08)' };
    const W = cv.width, H = cv.height;
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = C.bg; ctx.fillRect(0, 0, W, H);
    ctx.strokeStyle = C.grid; ctx.lineWidth = 1;
    for (let x = 40; x < W; x += 40) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke(); }
    for (let y = 40; y < H; y += 40) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke(); }
    ctx.strokeStyle = C.bodyLine; ctx.lineWidth = 1.6; ctx.fillStyle = C.body;
    ctx.beginPath();
    ctx.moveTo(36, 150); ctx.quadraticCurveTo(84, 82, 140, 72);
    ctx.lineTo(400, 84); ctx.quadraticCurveTo(444, 88, 484, 116);
    ctx.lineTo(484, 184); ctx.quadraticCurveTo(444, 214, 400, 218);
    ctx.lineTo(140, 228); ctx.quadraticCurveTo(84, 218, 36, 150);
    ctx.closePath(); ctx.fill(); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(280, 84); ctx.lineTo(280, 218); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(400, 84); ctx.lineTo(400, 218); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(232, 87); ctx.lineTo(280, 36); ctx.lineTo(308, 41); ctx.lineTo(280, 87); ctx.closePath(); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(232, 215); ctx.lineTo(280, 266); ctx.lineTo(308, 261); ctx.lineTo(280, 215); ctx.closePath(); ctx.stroke();
    ctx.fillStyle = C.label; ctx.font = '10px sans-serif';
    ctx.fillText('弹头', 92, 138); ctx.fillText('弹身', 196, 138); ctx.fillText('尾段', 326, 138);
    /* 已知缺陷位置提示（十字标） */
    if (cur) {
      const fx = 240, fy = 136;
      ctx.strokeStyle = '#b42318'; ctx.lineWidth = 1.4;
      ctx.beginPath(); ctx.arc(fx, fy, 9, 0, Math.PI * 2); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(fx - 13, fy); ctx.lineTo(fx + 13, fy);
      ctx.moveTo(fx, fy - 13); ctx.lineTo(fx, fy + 13); ctx.stroke();
      ctx.fillStyle = '#b42318'; ctx.fillText(cur.name, fx + 14, fy - 10);
    }
    boxes.forEach((b, i) => {
      ctx.strokeStyle = C.box; ctx.fillStyle = C.boxFill; ctx.lineWidth = 1.4;
      ctx.fillRect(b.x, b.y, b.w, b.h); ctx.strokeRect(b.x, b.y, b.w, b.h);
      ctx.fillStyle = C.box; ctx.font = '10px sans-serif'; ctx.fillText('#' + (i + 1), b.x + 3, b.y + 12);
    });
    if (drag) {
      ctx.strokeStyle = C.drag; ctx.setLineDash([4, 3]); ctx.fillStyle = C.dragFill;
      ctx.fillRect(drag.x, drag.y, drag.w, drag.h); ctx.strokeRect(drag.x, drag.y, drag.w, drag.h); ctx.setLineDash([]);
    }
  }
  const pos = e => {
    const r = cv.getBoundingClientRect();
    return { x: (e.clientX - r.left) * cv.width / r.width, y: (e.clientY - r.top) * cv.height / r.height };
  };
  cv.addEventListener('mousedown', e => { start = pos(e); drag = { x: start.x, y: start.y, w: 0, h: 0 }; draw(); });
  cv.addEventListener('mousemove', e => {
    if (!start) return; const p = pos(e);
    drag = { x: Math.min(start.x, p.x), y: Math.min(start.y, p.y), w: Math.abs(p.x - start.x), h: Math.abs(p.y - start.y) };
    draw();
  });
  function onUp() {
    if (!el.isConnected) { window.removeEventListener('mouseup', onUp); return; }
    if (!start) return;
    if (drag && drag.w > 6 && drag.h > 6) { boxes.push(drag); renderBoxes(); }
    start = null; drag = null; draw();
  }
  window.addEventListener('mouseup', onUp);

  /* ---------- 模式切换 ---------- */
  el.querySelectorAll('[data-da-mode]').forEach(b => b.onclick = () => {
    mode = b.dataset.daMode;
    el.querySelectorAll('[data-da-mode]').forEach(x =>
      x.classList.toggle('primary', x.dataset.daMode === mode));
    renderSide(); draw();
  });

  /* ---------- 保存 ---------- */
  el.querySelector('[data-x]').onclick = m.close;
  el.querySelector('#da-save').onclick = async () => {
    const t = cur ? typeOf(cur.type) : CAT[0];
    const file = cur ? cur.file : '';
    if (!file) { toast('请先在左侧选择一处已知缺陷。', 'warn'); return; }
    try {
      if (mode === 'annotate') {
        if (!boxes.length) { toast('请先在视图上框选缺陷区域。', 'warn'); return; }
        const cnt = parseInt(el.querySelector('#da-count').value, 10);
        if (isNaN(cnt) || cnt < 0) { toast('数量需为不小于 0 的整数。', 'warn'); return; }
        const r = await post('/defect/correct', {
          file, type: el.querySelector('#da-label').value,
          verdict: el.querySelector('#da-verdict').value,
          count: cnt, location: cur.location || '',
          note: el.querySelector('#da-note').value.trim() || '轻交互工具标注',
          boxes: boxes.map(b => ({ x: Math.round(b.x), y: Math.round(b.y), w: Math.round(b.w), h: Math.round(b.h) })),
        });
        cur.corrected = true; cur.count = cnt;
        toast(`标注已回流 <b>${esc(r.model)}</b>（defect 数据集样本 +1），可对该模型增量训练。`, 'ok');
      } else {
        const ms = [...el.querySelectorAll('[data-da-m]')].filter(x => x.checked).map(x => x.dataset.daM);
        if (!ms.length) { toast('请至少选择一种人工修复方法。', 'warn'); return; }
        const r = await post('/defect/manual-fix', {
          file, type: cur.type, methods: ms,
          note: el.querySelector('#da-fixnote').value.trim(),
        });
        cur.manual_fixed = true; cur.count = 0;
        toast(`人工修复已记录：${esc(r.methods.join(' / '))}${r.simulated ? '（流程记录，真实内核未接入）' : ''}`, r.simulated ? 'warn' : 'ok');
      }
      renderKnown(); renderCur(); renderSide(); draw();
      if (opts.onSaved) await opts.onSaved();
    } catch (e) { toast(esc(e.message), 'err'); }
  };

  renderKnown(); renderCur(); renderSide(); draw();
  return m;
}
