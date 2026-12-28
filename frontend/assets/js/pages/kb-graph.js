/* ============================================================
   知识图谱画布（v3.23 #65 对齐原型 05 页 graph 页签）
   ------------------------------------------------------------
   用户口径：「知识图谱的前端这里应该也设计的和原型一样，你现在也是不一样的」。
   平台原来是**静态 SVG 环形布局 + 截断 28 个节点 + 详情走弹窗**；
   原型是 Canvas 力导向图，可拖拽/缩放/平移，带图例过滤、分层布局、
   只看本次新增、节点定位、右侧常驻详情面板。这里按原型补齐。

   为什么独立成模块（解耦）：
     - 画布只关心「节点/关系数组 → 画面 + 交互」，不碰入库、审批、Schema 任何逻辑；
     - 页面通过 mountGraphCanvas(host, opts) 挂载，拿到 {setData, highlight, focus, destroy}；
     - 数据来源仍是既有 /graph/entities、/graph/relations，后端一行没改。

   离线零依赖：力导向自己算（与原型 gSimulate 同一套参数），不引 d3。
   ============================================================ */
import {esc, chip, get, toast} from '../core.js';

/* 类型配色：优先用 Schema 里定义的颜色，取不到时退回这套内置色 */
const FALLBACK_COLOR = {
  Model:'#1f5fbf', Part:'#0f8f7a', Process:'#2b7be4', Metric:'#b4690e',
  Gate:'#d64545', Artifact:'#7048b6', Tool:'#0d7d84', Error:'#c0392b',
  System:'#5b6b7c', Rule:'#8a97a6',
};

export function mountGraphCanvas(host, opts = {}) {
  const st = {
    nodes: [], edges: [], byId: {},
    scale: 1, tx: 0, ty: 0,
    hlNodes: new Set(), hlEdges: new Set(), near: new Set(), hlOn: false,
    /* 命中判定只看 hlNodes（与原型一致）；near 只用于「实体表排序」，
       否则邻居也会被算成命中，淡化逻辑失效、整张图全亮。 */
    sel: '', hover: '', hidden: new Set(), freshOnly: false,
    layout: 'force', colors: {}, schemaVersion: 1,
    drag: null, pan: null, raf: 0, dead: false,
  };

  host.innerHTML = `<div class="kbg-toolbar">
      <span class="kbg-fl">实体类型</span><div class="kbg-legend" id="kbg-legend"></div>
      <span class="grow"></span>
      <select class="pf-select" id="kbg-pick" style="max-width:180px" title="定位到某个节点"><option value="">定位节点…</option></select>
      <span class="pf-pill" id="kbg-compat" title="节点按抽取时的 Schema 版本记录">—</span>
    </div>
    <div class="kbg-toolbar" style="border-top:1px dashed var(--line-2,#e3ebf3)">
      <button class="btn tiny" id="kbg-layout">切换分层布局</button>
      <button class="btn tiny" id="kbg-reset">重置视图</button>
      <button class="btn tiny" id="kbg-fresh">只看本次新增</button>
      <span class="pf-pill ok" id="kbg-fresh-count">新增 0</span>
      <span class="grow"></span><span class="pf-mini" id="kbg-hl-count"></span>
    </div>
    <div class="kbg-stage" id="kbg-stage"><canvas id="kbg-canvas"></canvas>
      <div class="kbg-hint">拖拽节点 · 滚轮缩放 · 拖动空白平移 · 点击节点查看详情</div></div>`;

  const cv = host.querySelector('#kbg-canvas');
  const stage = host.querySelector('#kbg-stage');
  const ctx = cv.getContext('2d');

  /* ---------- 数据 ---------- */
  function setData(nodes, edges, meta = {}) {
    const keep = {};
    st.nodes.forEach(n => { keep[n.id] = n; });
    st.nodes = nodes.map((n, i) => {
      const old = keep[n.node_id];
      const a = 2 * Math.PI * i / Math.max(1, nodes.length);
      return {
        id: n.node_id, label: n.label || n.node_id, type: n.type || 'Rule',
        fresh: !!n.fresh, doc: n.doc_id || '', sv: n.schema_version || 1, raw: n,
        x: old ? old.x : Math.cos(a) * 190, y: old ? old.y : Math.sin(a) * 150,
        vx: 0, vy: 0, fixed: false,
      };
    });
    st.byId = {}; st.nodes.forEach(n => { st.byId[n.id] = n; });
    st.edges = edges.filter(e => st.byId[e.source_id] && st.byId[e.target_id])
      .map(e => ({ id: e.edge_id, from: e.source_id, to: e.target_id, rel: e.relation, fresh: !!e.fresh, raw: e }));
    st.colors = meta.colors || {};
    st.schemaVersion = meta.schemaVersion || 1;
    simulate(st.layout === 'force' ? 240 : 0);
    if (st.layout === 'layered') layered();
    fit(); paintLegend(); paintPick(); paintCompat(); draw();
  }

  const colorOf = t => st.colors[t] || FALLBACK_COLOR[t] || '#8a97a6';
  const visible = () => st.nodes.filter(n => !st.hidden.has(n.type) && (!st.freshOnly || n.fresh));

  /* ---------- 布局：力导向（参数与原型 gSimulate 一致） ---------- */
  function simulate(times) {
    const ns = st.nodes, es = st.edges;
    for (let k = 0; k < times; k++) {
      for (let i = 0; i < ns.length; i++) {
        const a = ns[i];
        for (let j = i + 1; j < ns.length; j++) {
          const b = ns[j];
          let dx = b.x - a.x, dy = b.y - a.y, d2 = dx * dx + dy * dy;
          if (d2 < 1) { d2 = 1; dx = Math.random() * .6 - .3; dy = Math.random() * .6 - .3; }
          if (d2 > 250000) continue;
          const d = Math.sqrt(d2) || 1, f = 17000 / d2;
          const fx = dx / d * f, fy = dy / d * f;
          a.vx -= fx; a.vy -= fy; b.vx += fx; b.vy += fy;
        }
      }
      for (const e of es) {
        const a = st.byId[e.from], b = st.byId[e.to];
        const ex = b.x - a.x, ey = b.y - a.y, ed = Math.hypot(ex, ey) || 1;
        const ef = (ed - 152) * .012, efx = ex / ed * ef, efy = ey / ed * ef;
        a.vx += efx; a.vy += efy; b.vx -= efx; b.vy -= efy;
      }
      for (const n of ns) {
        n.vx -= n.x * .0012; n.vy -= n.y * .0012;
        n.vx *= .85; n.vy *= .85;
        if (!n.fixed) { n.x += n.vx; n.y += n.vy; }
      }
    }
  }
  /* 分层布局：按类型分列，列内均分（原型 gLayered 同思路） */
  function layered() {
    const types = [...new Set(st.nodes.map(n => n.type))];
    const cols = {}; types.forEach((t, i) => { cols[t] = i; });
    const bucket = {};
    st.nodes.forEach(n => { (bucket[n.type] = bucket[n.type] || []).push(n); });
    types.forEach(t => {
      const arr = bucket[t], cx = (cols[t] - (types.length - 1) / 2) * 170;
      arr.forEach((n, i) => { n.x = cx; n.y = (i - (arr.length - 1) / 2) * 62; n.vx = n.vy = 0; });
    });
  }
  function fit() {
    const w = stage.clientWidth, h = stage.clientHeight;
    const ns = visible(); if (!w || !h || !ns.length) return;
    let x0 = 1e9, x1 = -1e9, y0 = 1e9, y1 = -1e9;
    ns.forEach(n => { x0 = Math.min(x0, n.x); x1 = Math.max(x1, n.x); y0 = Math.min(y0, n.y); y1 = Math.max(y1, n.y); });
    const pad = 64;
    const sx = (w - pad * 2) / Math.max(1, x1 - x0), sy = (h - pad * 2) / Math.max(1, y1 - y0);
    st.scale = Math.max(.32, Math.min(1.15, Math.min(sx, sy)));
    st.tx = w / 2 - (x0 + x1) / 2 * st.scale;
    st.ty = h / 2 - (y0 + y1) / 2 * st.scale;
  }

  /* ---------- 绘制 ---------- */
  function draw() {
    if (st.dead) return;
    const w = stage.clientWidth, h = stage.clientHeight; if (!w || !h) return;
    const dpr = window.devicePixelRatio || 1;
    if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
      cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
      cv.style.width = w + 'px'; cv.style.height = h + 'px';
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const dark = document.documentElement.dataset.theme === 'dark';
    const vis = {}; visible().forEach(n => { vis[n.id] = 1; });
    const pos = {}; st.nodes.forEach(n => { pos[n.id] = [n.x * st.scale + st.tx, n.y * st.scale + st.ty]; });
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle';

    for (const e of st.edges) {
      if (!vis[e.from] || !vis[e.to]) continue;
      const a = pos[e.from], b = pos[e.to];
      const hl = st.hlOn && st.hlEdges.has(e.id);
      const dim = st.hlOn && !hl;
      const act = st.sel && (e.from === st.sel || e.to === st.sel);
      const ang = Math.atan2(b[1] - a[1], b[0] - a[0]);
      const ax = a[0] + Math.cos(ang) * 9, ay = a[1] + Math.sin(ang) * 9;
      const bx = b[0] - Math.cos(ang) * 10, by = b[1] - Math.sin(ang) * 10;
      const col = hl ? '#f59e0b'
        : dim ? (dark ? 'rgba(90,122,158,.24)' : 'rgba(201,214,228,.35)')
        : e.fresh ? (dark ? '#34d399' : '#2f9e6b')
        : act ? (dark ? '#38bdf8' : '#2b7be4')
        : (dark ? '#334e6e' : '#c9d6e4');
      ctx.beginPath(); ctx.moveTo(ax, ay); ctx.lineTo(bx, by);
      ctx.strokeStyle = col; ctx.lineWidth = hl ? 2.4 : act ? 1.7 : 1; ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(bx, by); ctx.lineTo(bx - 7 * Math.cos(ang - .42), by - 7 * Math.sin(ang - .42));
      ctx.moveTo(bx, by); ctx.lineTo(bx - 7 * Math.cos(ang + .42), by - 7 * Math.sin(ang + .42));
      ctx.lineWidth = hl ? 2 : act ? 1.6 : 1; ctx.stroke();
      const len = Math.hypot(b[0] - a[0], b[1] - a[1]);
      if (hl || len > 56) {
        const vx = (bx - ax) / (len || 1), vy = (by - ay) / (len || 1);
        const mx = (ax + bx) / 2 - vy * 8, my = (ay + by) / 2 + vx * 8;
        ctx.font = (hl ? '700 8.6px' : '8px') + " 'Segoe UI','Microsoft YaHei',sans-serif";
        ctx.lineWidth = 3; ctx.strokeStyle = dark ? 'rgba(11,21,34,.92)' : 'rgba(255,255,255,.96)'; ctx.strokeText(e.rel || '', mx, my);
        ctx.fillStyle = hl ? (dark ? '#fbbf24' : '#b35c0e')
          : dim ? (dark ? 'rgba(148,163,184,.38)' : 'rgba(132,150,168,.45)')
          : act ? (dark ? '#7dd3fc' : '#1a4d9b')
          : (dark ? '#8fa8c2' : '#8496a8');
        ctx.fillText(e.rel || '', mx, my);
      }
    }
    /* 命中节点后画，压在淡化节点之上 */
    const list = st.nodes.slice().sort((a, b) => (st.hlNodes.has(a.id) ? 1 : 0) - (st.hlNodes.has(b.id) ? 1 : 0));
    for (const n of list) {
      if (!vis[n.id]) continue;
      const p = pos[n.id];
      const hl = st.hlNodes.has(n.id), dim = st.hlOn && !hl;
      const sel = n.id === st.sel, hov = n.id === st.hover;
      const r = hl ? 12 : sel ? 12 : hov ? 11 : 9;
      ctx.globalAlpha = dim ? .3 : 1;
      if (hl) { ctx.beginPath(); ctx.arc(p[0], p[1], r + 6, 0, 7); ctx.strokeStyle = 'rgba(245,158,11,.55)'; ctx.lineWidth = 3.4; ctx.stroke(); }
      if (sel) { ctx.beginPath(); ctx.arc(p[0], p[1], r + 5, 0, 7); ctx.strokeStyle = 'rgba(56,189,248,.48)'; ctx.lineWidth = 3; ctx.stroke(); }
      if (n.fresh) {
        ctx.beginPath(); ctx.arc(p[0], p[1], r + 8, 0, 7); ctx.strokeStyle = dark ? 'rgba(52,211,153,.55)' : 'rgba(28,100,64,.5)';
        ctx.lineWidth = 1.6; ctx.setLineDash([3, 3]); ctx.stroke(); ctx.setLineDash([]);
      }
      ctx.beginPath(); ctx.arc(p[0], p[1], r, 0, 7);
      ctx.fillStyle = hl ? '#f59e0b' : colorOf(n.type); ctx.fill();
      ctx.strokeStyle = dark ? '#0d1a2a' : '#fff'; ctx.lineWidth = 1.6; ctx.stroke();
      ctx.font = (hl || sel ? '700 10.5px' : '9.4px') + " 'Segoe UI','Microsoft YaHei',sans-serif";
      const txt = n.label.length > 14 ? n.label.slice(0, 14) + '…' : n.label;
      ctx.lineWidth = 3.2; ctx.strokeStyle = dark ? 'rgba(11,21,34,.92)' : 'rgba(255,255,255,.95)'; ctx.strokeText(txt, p[0], p[1] + r + 9);
      ctx.fillStyle = dim ? (dark ? '#647d99' : '#9aa8b8') : (dark ? '#e6f1fc' : '#22303f'); ctx.fillText(txt, p[0], p[1] + r + 9);
      ctx.globalAlpha = 1;
    }
    const c = host.querySelector('#kbg-hl-count');
    if (c) c.innerHTML = st.hlOn ? `已高亮 <b>${st.hlNodes.size}</b> 实体 / <b>${st.hlEdges.size}</b> 关系` : '';
  }

  /* ---------- 图例 / 定位 / 版本 ---------- */
  function paintLegend() {
    const box = host.querySelector('#kbg-legend'); if (!box) return;
    const cnt = {}; st.nodes.forEach(n => { cnt[n.type] = (cnt[n.type] || 0) + 1; });
    box.innerHTML = Object.keys(cnt).map(t =>
      `<button class="kbg-lg ${st.hidden.has(t) ? 'off' : ''}" type="button" data-lg="${esc(t)}" title="点击隐藏/显示该类型">
        <i style="background:${colorOf(t)}"></i>${esc(t)}<span>${cnt[t]}</span></button>`).join('');
    box.querySelectorAll('[data-lg]').forEach(b => b.onclick = () => {
      const t = b.dataset.lg;
      if (st.hidden.has(t)) st.hidden.delete(t); else st.hidden.add(t);
      paintLegend(); draw();
    });
  }
  function paintPick() {
    const sel = host.querySelector('#kbg-pick'); if (!sel) return;
    sel.innerHTML = '<option value="">定位节点…</option>' +
      st.nodes.map(n => `<option value="${esc(n.id)}">${esc(n.label)}（${esc(n.type)}）</option>`).join('');
    sel.onchange = () => { if (sel.value) api.focus(sel.value); };
    const fc = host.querySelector('#kbg-fresh-count');
    if (fc) fc.textContent = '新增 ' + st.nodes.filter(n => n.fresh).length;
  }
  function paintCompat() {
    const el = host.querySelector('#kbg-compat'); if (!el) return;
    const old = st.nodes.filter(n => (n.sv || 1) < st.schemaVersion).length;
    el.className = 'pf-pill ' + (old ? 'warn' : 'ok');
    el.textContent = old ? `${old} 个节点为旧 Schema v${st.schemaVersion} 之前` : `Schema v${st.schemaVersion} 一致`;
  }

  /* ---------- 交互 ---------- */
  const xy = ev => { const r = cv.getBoundingClientRect(); return [ev.clientX - r.left, ev.clientY - r.top]; };
  const pick = (mx, my) => {
    let best = null, bd = 16;
    for (const n of visible()) {
      const d = Math.hypot(n.x * st.scale + st.tx - mx, n.y * st.scale + st.ty - my);
      if (d < bd) { bd = d; best = n; }
    }
    return best;
  };
  cv.addEventListener('mousedown', ev => {
    const [mx, my] = xy(ev), n = pick(mx, my);
    if (n) { st.drag = { n, dx: mx - (n.x * st.scale + st.tx), dy: my - (n.y * st.scale + st.ty) }; n.fixed = true; cv.style.cursor = 'grabbing'; }
    else { st.pan = { mx, my, tx: st.tx, ty: st.ty }; cv.style.cursor = 'move'; }
  });
  const onMouseMove = ev => {
    if (st.dead) return;
    const [mx, my] = xy(ev);
    if (st.drag) {
      st.drag.n.x = (mx - st.drag.dx - st.tx) / st.scale;
      st.drag.n.y = (my - st.drag.dy - st.ty) / st.scale;
      draw(); return;
    }
    if (st.pan) { st.tx = st.pan.tx + (mx - st.pan.mx); st.ty = st.pan.ty + (my - st.pan.my); draw(); return; }
    if (mx < 0 || my < 0 || mx > stage.clientWidth || my > stage.clientHeight) return;
    const n = pick(mx, my), id = n ? n.id : '';
    if (id !== st.hover) { st.hover = id; cv.style.cursor = n ? 'pointer' : 'grab'; draw(); }
  };
  const onMouseUp = () => {
    if (st.drag) { st.drag.n.fixed = false; st.drag = null; }
    st.pan = null; cv.style.cursor = 'grab';
  };
  window.addEventListener('mousemove', onMouseMove);
  window.addEventListener('mouseup', onMouseUp);
  cv.addEventListener('click', ev => {
    const [mx, my] = xy(ev), n = pick(mx, my);
    if (!n) return;
    st.sel = n.id; api.highlight([n.id]); draw();
    if (opts.onSelect) opts.onSelect(n.id, n.raw);
  });
  cv.addEventListener('wheel', ev => {
    ev.preventDefault();
    const [mx, my] = xy(ev);
    const k = ev.deltaY < 0 ? 1.12 : 1 / 1.12;
    const ns = Math.max(.2, Math.min(3, st.scale * k));
    st.tx = mx - (mx - st.tx) * (ns / st.scale);
    st.ty = my - (my - st.ty) * (ns / st.scale);
    st.scale = ns; draw();
  }, { passive: false });

  host.querySelector('#kbg-layout').onclick = e => {
    st.layout = st.layout === 'force' ? 'layered' : 'force';
    e.target.textContent = st.layout === 'force' ? '切换分层布局' : '切换力导向布局';
    if (st.layout === 'layered') layered(); else simulate(240);
    fit(); draw();
  };
  host.querySelector('#kbg-reset').onclick = () => {
    st.hidden.clear(); st.freshOnly = false; st.sel = ''; st.hover = '';
    host.querySelector('#kbg-fresh').classList.remove('primary');
    api.highlight([]); simulate(st.layout === 'force' ? 160 : 0);
    if (st.layout === 'layered') layered();
    fit(); paintLegend(); draw();
  };
  host.querySelector('#kbg-fresh').onclick = e => {
    st.freshOnly = !st.freshOnly;
    e.target.classList.toggle('primary', st.freshOnly);
    fit(); draw();
  };
  const onResize = () => { fit(); draw(); };
  window.addEventListener('resize', onResize);

  const api = {
    setData,
    /* 高亮：命中节点 + 相连边 + 邻居（与页面原有 highlightNodes 同口径） */
    highlight(ids) {
      st.hlNodes = new Set(ids || []); st.hlEdges = new Set(); st.near = new Set(ids || []);
      st.hlOn = st.hlNodes.size > 0;
      for (const e of st.edges) {
        if (st.hlNodes.has(e.from) || st.hlNodes.has(e.to)) {
          st.hlEdges.add(e.id); st.near.add(e.from); st.near.add(e.to);
        }
      }
      draw();
    },
    addEdges(ids) { (ids || []).forEach(i => st.hlEdges.add(i)); st.hlOn = true; draw(); },
    focus(id) {
      const n = st.byId[id]; if (!n) return;
      st.sel = id; st.hidden.delete(n.type); st.freshOnly = false;
      host.querySelector('#kbg-fresh').classList.remove('primary');
      st.tx = stage.clientWidth / 2 - n.x * st.scale;
      st.ty = stage.clientHeight / 2 - n.y * st.scale;
      api.highlight([id]); paintLegend(); draw();
      if (opts.onSelect) opts.onSelect(id, n.raw);
    },
    redraw: draw,
    get state() { return st; },
    destroy() {
      st.dead = true;
      window.removeEventListener('resize', onResize);
      window.removeEventListener('mousemove', onMouseMove);
      window.removeEventListener('mouseup', onMouseUp);
      themeObs.disconnect();
    },
  };
  const themeObs = new MutationObserver(() => draw());
  themeObs.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  return api;
}

/* 右侧常驻节点详情面板（原型 gDetail 同口径）：属性 / 关系跳转 / 来源溯源。
   与画布解耦：只接收 nodeId，自己去拉 /graph/entities/{id}/refs。 */
export async function paintNodeDetail(box, nodeId, ctx = {}) {
  if (!box) return;
  if (!nodeId) {
    box.innerHTML = '<div class="pf-empty">点击画布中的节点，或用上方「定位节点」选择一个实体，这里显示它的属性、关系与来源。</div>';
    return;
  }
  box.innerHTML = '<div class="pf-mini">加载中…</div>';
  let d;
  try { d = await get('/graph/entities/' + encodeURIComponent(nodeId) + '/refs'); }
  catch (e) { box.innerHTML = '<div class="pf-empty">' + esc(e.message) + '</div>'; return; }
  const byId = ctx.byId || {};
  const edges = d.edges || [], entries = d.entries || [];
  box.innerHTML = `<div class="pf-between"><b style="font-size:13px">${esc(d.label || nodeId)}</b>${chip(d.type || '')}</div>
    <div class="pf-mini" style="margin:5px 0 8px">关系 ${edges.length} 条 · 溯源条目 ${entries.length} 篇${d.schema_version ? ' · Schema v' + d.schema_version : ''}</div>
    <div class="kb-gsh">关系（点邻居可跳转）</div>
    <div class="kbg-rel-list">${edges.map(e => {
      const other = e.source_id === nodeId ? e.target_id : e.source_id;
      const dir = e.source_id === nodeId ? '→' : '←';
      return `<button class="kbg-rel" type="button" data-jump="${esc(other)}">
        <span class="pf-pill info">${esc(e.relation)}</span><span class="dir">${dir}</span>
        <span class="lb">${esc(byId[other] || other)}</span><span class="cf">置信 ${e.confidence}</span></button>`;
    }).join('') || '<div class="pf-mini">暂无关系</div>'}</div>
    <div class="kb-gsh" style="margin-top:10px">来源溯源</div>
    ${entries.map(x => `<div class="pf-src"><b>${esc(x.title)}</b><div class="pf-mini">${esc((x.summary || '').slice(0, 150))}</div></div>`).join('')
      || '<div class="pf-mini">该实体暂无关联条目（可能由手工新建）</div>'}`;
  box.querySelectorAll('[data-jump]').forEach(b => b.onclick = () => { if (ctx.onJump) ctx.onJump(b.dataset.jump); });
}