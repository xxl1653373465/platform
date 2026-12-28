/**
 * flow-pipeline.js —— 执行管道渲染器（v3.27 P1 新增，独立 ES Module）
 * ==================================================================
 * 作用：把智能体循环吐出的 SSE 事件，实时渲染成「卡片连成一条管道、连线在流动」
 *      的可视化执行过程。用户能看见每一次 MCP 工具调用何时开始、跑了多久、
 *      成功还是失败、失败原因是什么。
 *
 * 解耦边界（硬约束，改动前务必遵守）
 * --------------------------------
 * - 本模块**不 import 任何页面模块**，只依赖 core.js 的通用工具函数。
 * - 对外只暴露 mountPipeline(host)，返回 {feed, replay, collapse, expand, destroy, el}。
 *   页面（chat.js / 未来的 flow-canvas.js）只负责把事件喂进来，不碰渲染细节。
 * - 节点卡样式**复用 app.css 既有的 .agent-node / svg.links / @keyframes dashflow**，
 *   本模块只额外用到 platform.css 里的 .pipe-* 布局类。
 * - P3 的拖拽画布会复用本模块渲染节点，但**布局器另写**（画布用绝对定位，
 *   这里用 flex 横向流 + SVG overlay），两者共用节点卡样式不共用布局。
 *
 * 事件 → 管道动作契约（与后端 services/agent/loop.py 一一对应）
 * ----------------------------------------------------------
 *   session        建容器，记 session_id / agent_name / sandbox（沙箱打角标）
 *   capabilities   顶部显示「本轮可用 N 个工具 / M 个 Skill」
 *   knowledge      左侧插知识节点（虚线框），显示四组命中数
 *   plan_update    渲染/更新计划分组条，标出当前活跃叶子
 *   tool_call      新增节点，状态=运行中；上游连线标 .flow（流动动画）
 *   tool_result    落终态：verdict=success→成功，否则失败；写 duration_ms
 *   reflection     失败节点下挂归因摘要（root_cause / suggestions）
 *   agent_call     插子智能体委派节点（运行中）+ 为该智能体开一条**独立子画布**
 *   sub_event      子智能体内部事件（v3.28）→ 喂进它自己的子画布；
 *                  正文只刷新父级「执行过程说明」里的一行，不另起子答复气泡
 *   agent_result   委派节点落终态 + 子画布状态定稿；点节点看子答复全文
 *
 * 画布粒度（用户 2026-12-11 裁定）
 * --------------------------------
 * - **每轮对话一张主管道**（由 chat.js 按轮挂载），不再整个会话共用一张。
 * - 被调度的子智能体**各自一张子画布**（嵌在主管道下方的子泳道里）。
 * - 同一轮里同一个智能体被调用多次 → **复用同一条子画布**，只追加一个
 *   「第 N 次调用」分隔节点，绝不无限叠加画布。
 *   skill          插 Skill 节点（虚线框）
 *   ask_user       管道暂停，末尾出「需要你决定」卡 + 选项按钮
 *   warning        顶部黄条，**不改任何节点状态**
 *   error          当前运行节点标失败 + 红条
 *   done           撤掉全部 .flow，折叠成摘要，显示 turns / elapsed_ms / stop_reason
 *   text_chunk / reasoning_chunk  由页面处理（正文气泡），本模块只统计字数
 *
 * 并行批次：同一 turn 内的多个 tool_call 纵向并列在同一列，共享上游连线。
 */
import { esc, modal, toast, onCleanup } from './core.js';

// ── 小工具 ────────────────────────────────────────────────────────────
const ms = (v) => {
  const n = Number(v) || 0;
  return n >= 1000 ? (n / 1000).toFixed(1) + 's' : n + 'ms';
};
const shortName = (n) => String(n || '').replace(/^(mcp__|gridstar__)/, '');
/* 常见 CFD / 平台工具的中文业务语义映射：主标题人话可读，副标题保留原始工具名 */
const TOOL_LABELS = {
  ImportCADFile: '导入 CAD 几何',
  DealWatertight: '水密自由边修复',
  ClassifyMissile: '导弹自动分部件',
  GetAllSpitAssemblyGroupProperty: '读取部件分组',
  MissileSurfMeshGenerate: '表面网格生成',
  MissileBodyAniso: '弹身各向异性',
  MissileWingAniso: '弹翼各向异性',
  CreateMissileFarFieldBlock: '构建远场外场',
  UGUGSp: '空间边界层网格',
  ExamineDomain: '质量闸门检查',
  ExportGrid: '导出 CGNS 网格',
  query_knowledge: '检索平台知识库',
  read_knowledge_entry: '详读知识条目',
  read_knowledge_chunk: '详读文档原文',
  recall_memory: '召回长期记忆',
  propose_memory: '沉淀经验记忆',
  write_note: '写入共享草稿',
  read_note: '读取共享草稿',
  search_multimodal_kb: '多模态视觉检索',
  verify_gridstar_defect: '缺陷多模态核验',
  classify_gridstar_model: '三维机型识别',
  read_skill: '加载 Skill 规范',
  read_skill_resource: '读取 Skill 资源',
  load_tools: '按需加载工具',
  update_plan: '制定执行计划',
  update_node_status: '推进计划进度',
  call_agent: '委派子智能体',
};
const friendlyName = (n) => {
  const s = shortName(n);
  return TOOL_LABELS[s] || s;
};
const briefArgText = (args) => {
  if (!args || typeof args !== 'object') return '';
  for (const k of ['query', 'file', 'path', 'model_path', 'domain', 'tolerance', 'mach', 'strategy', 'skill_id', 'task']) {
    if (args[k] != null && String(args[k]).trim()) {
      return `${k}=${String(args[k]).replace(/\s+/g, ' ').slice(0, 22)}`;
    }
  }
  return '';
};
const initials = (n) => {
  const s = friendlyName(n).replace(/[^A-Za-z\u4e00-\u9fa5]/g, '');
  return (s.slice(0, 2) || 'T').toUpperCase();
};
const KIND_LABEL = {
  knowledge: '知识检索', skill: 'Skill', tool: '工具调用',
  agent: '子智能体', ask: '需要你决定', batch: '调用批次',
};
/**
 * 类型色（v3.28 需求「不同的东西用不同颜色」）。
 * 与状态色**正交**：类型决定左色条 / 图标底 / 角色字色，状态仍决定边框与背景
 * （绿=成功、红=失败、蓝=运行中、灰虚线=待执行），两个维度互不覆盖。
 * 色值与 platform.css 的 .pipe-node.kind-* 一一对应，改一处必须同步两处 +
 * 原型 assets/v3.css，否则图例与节点会对不上。
 */
const KIND_COLOR = {
  tool: '#2b7be4',       // 蓝 · MCP 工具调用
  knowledge: '#0d8a8f',  // 青 · 知识检索
  skill: '#7b5cc4',      // 紫 · Skill 流程
  agent: '#d97706',      // 橙 · 子智能体
  ask: '#b8860b',        // 金 · 人工介入
  batch: '#64748b',      // 灰 · 同一智能体在一轮里的第 N 次调用分隔
};
// 节点四态 → app.css 既有 class（plan 虚线 / active 高亮 / done 绿 / fail 红）
const STATE_CLASS = { plan: 'plan', active: 'active', done: 'done', fail: 'fail' };
const STATE_TEXT = { plan: '待执行', active: '运行中', done: '已完成', fail: '失败' };
/** 类型图例 HTML（主管道与子泳道共用一份口径） */
const legendHTML = () => `
      <span><i></i>依赖</span>
      <span><i class="flow"></i>正在执行</span>
      ${Object.entries(KIND_COLOR).map(([k, c]) =>
        `<span class="lg-kind"><b style="background:${c}"></b>${KIND_LABEL[k]}</span>`).join('')}
      <span>点节点看入参、返回与耗时</span>`;

let _uid = 0;
const nextId = () => 'pipe' + (++_uid);
// 全屏画布层级栈：支持「主画布全屏中再放大子智能体画布」，z-index 逐层递增，Esc 只退最顶层
const _fsStack = [];
let _fsSavedBodyOverflow = '';

/**
 * 在宿主元素里挂一条执行管道。
 * @param {HTMLElement} host 宿主容器（一般是对话流里紧跟用户气泡的位置）
 * @param {object} opts {title, onAsk(optionText), collapsed}
 * @returns {{feed, replay, collapse, expand, destroy, el, stats}}
 */
export function mountPipeline(host, opts = {}) {
  const pid = nextId();
  const wrap = document.createElement('div');
  wrap.className = 'pipe-wrap';
  wrap.dataset.pipe = pid;
  wrap.innerHTML = `
    <div class="pipe-head">
      <span class="pipe-title">${esc(opts.title || '执行管道')}</span>
      <span class="pipe-meta"></span>
      <span class="pipe-badges"></span>
      <span class="pipe-actions">
        <span class="pipe-zoom" title="拖拽平移 · 滚轮缩放">
          <button type="button" data-z="out" title="缩小">−</button>
          <button type="button" data-z="fit" title="缩放至看到全景">适应全景</button>
          <button type="button" data-z="in" title="放大">＋</button>
        </span>
        <button type="button" class="pipe-expand" title="全屏放大画布查看（支持实时更新，Esc 退出）">⛶ 放大画布</button>
        <button type="button" class="pipe-toggle" title="收起/展开管道">收起</button>
      </span>
    </div>
    <div class="pipe-hud" hidden></div>
    <div class="pipe-banner" hidden></div>
    <div class="pipe-plan" hidden></div>
    <div class="pipe-stage-shell">
      <div class="pipe-stage agent-stage" title="拖拽平移 · 滚轮缩放 · 点节点看详情">
        <div class="gridbg"></div>
        <button type="button" class="pipe-stage-fs" title="全屏放大画布查看（支持实时更新，Esc 退出）">⛶ 放大画布</button>
        <svg class="links" preserveAspectRatio="none">
          <defs>
            <marker id="arw-${pid}" viewBox="0 0 10 10" refX="9" refY="5"
                    markerWidth="5" markerHeight="5" orient="auto-start-reverse">
              <path d="M0,0 L10,5 L0,10 z" fill="#9fb6cf"></path>
            </marker>
            <marker id="arw-flow-${pid}" viewBox="0 0 10 10" refX="9" refY="5"
                    markerWidth="5" markerHeight="5" orient="auto-start-reverse">
              <path d="M0,0 L10,5 L0,10 z" fill="#38bdf8"></path>
            </marker>
          </defs>
          <g class="paths"></g>
        </svg>
        <div class="pipe-track"></div>
      </div>
      <aside class="pipe-inspector" hidden></aside>
    </div>
    <div class="pipe-subs"></div>
    <details class="pipe-log"><summary>执行过程说明</summary><div class="pl-body"></div></details>
    <div class="pipe-summary" hidden></div>
    <div class="legend-line">${legendHTML()}</div>`;
  host.appendChild(wrap);

  const track = wrap.querySelector('.pipe-track');
  const stage = wrap.querySelector('.pipe-stage');
  const stageShell = wrap.querySelector('.pipe-stage-shell');
  const hudEl = wrap.querySelector('.pipe-hud');
  const inspectorEl = wrap.querySelector('.pipe-inspector');
  const svg = wrap.querySelector('svg.links');
  const paths = wrap.querySelector('.paths');
  const metaEl = wrap.querySelector('.pipe-meta');
  const badgesEl = wrap.querySelector('.pipe-badges');
  const bannerEl = wrap.querySelector('.pipe-banner');
  const planEl = wrap.querySelector('.pipe-plan');
  const sumEl = wrap.querySelector('.pipe-summary');
  const expandBtn = wrap.querySelector('.pipe-expand');
  const stageFsBtn = wrap.querySelector('.pipe-stage-fs');
  const toggleBtn = wrap.querySelector('.pipe-toggle');
  const logEl = wrap.querySelector('.pipe-log');
  const logBody = wrap.querySelector('.pl-body');
  const subsEl = wrap.querySelector('.pipe-subs');
  // 箭头 marker-end 由 drawLinks() 单独挂在连线 <path> 上，不能批量挂给 <marker> 内部箭头 <path>

  // ── 过程文字说明（用户口径：「智能体运行过程应该有文字说明过程」）──────────
  // 把每个关键事件落成一行文字，运行中实时追加，跑完也能回看整条过程。
  function log(text) {
    if (!logBody || !text) return;
    const near = (logBody.scrollHeight - logBody.scrollTop - logBody.clientHeight) <= 40;
    const line = document.createElement('div');
    line.className = 'pl-line';
    line.textContent = text;
    logBody.appendChild(line);
    while (logBody.children.length > 200) logBody.removeChild(logBody.firstChild);
    if (near) logBody.scrollTop = logBody.scrollHeight;
  }
  /**
   * 可原地更新的一行说明（key 相同就覆盖，不追加）。
   * 子智能体的正文流用它实时刷新：过程看得见，但**不另起一块「子答复」**——
   * 用户口径「应该是总的一起回复，不是各是各的」，最终答复只有父级那一条气泡。
   */
  const liveLines = new Map();
  function logLive(key, text) {
    if (!logBody || !text) return;
    const near = (logBody.scrollHeight - logBody.scrollTop - logBody.clientHeight) <= 40;
    let line = liveLines.get(key);
    if (!line || !line.isConnected) {
      line = document.createElement('div');
      line.className = 'pl-line live';
      liveLines.set(key, line);
      logBody.appendChild(line);
      while (logBody.children.length > 200) logBody.removeChild(logBody.firstChild);
    }
    line.textContent = text;
    if (near) logBody.scrollTop = logBody.scrollHeight;
  }

  // ── 画布平移 / 缩放（用户口径：「管道流程图没办法移动看到全景」）──────────
  // stage 是固定视口，track 用 translate+scale 变换；拖拽平移、滚轮缩放、
  // 「适应全景」一键缩到整条管道可见。未手动操作前自动适应，节点增长始终看得到全貌。
  let pan = { x: 16, y: 14 }, zoom = 1, userView = false;
  let dragging = false, dragStart = null, justPanned = false;
  let askModal = null;
  // ── 画布全屏放大（原位 portal 到 body 遮罩层，运行中实时刷新不断流，支持主/子画布嵌套放大）──
  let isFs = false, fsBackdrop = null, fsAnchor = null, selectedNodeId = '';
  const onFsKey = (e) => {
    if (e.key === 'Escape' && isFs) {
      // 仅最顶层全屏画布响应 Esc，避免嵌套打开子智能体全屏时一次把主画布也关掉
      if (!_fsStack.length || _fsStack[_fsStack.length - 1].pid !== pid) return;
      // 若顶部还有节点详情弹窗（.pf-overlay）打开，先让用户关详情弹窗，不误关画布
      if (document.querySelector('#modals .pf-overlay')) return;
      if (inspectorEl && !inspectorEl.hidden) { closeInspector(); return; }
      exitFullscreen();
    }
  };
  function closeInspector() {
    selectedNodeId = '';
    if (inspectorEl) { inspectorEl.hidden = true; inspectorEl.innerHTML = ''; }
    track.querySelectorAll('.pipe-node.selected').forEach(el => el.classList.remove('selected'));
    if (isFs) refitAll();
  }
  function updateHud() {
    if (!hudEl) return;
    hudEl.hidden = !isFs;
    if (!isFs) return;
    const allNodes = [...byId.values()];
    const activeNode = allNodes.find(n => n.state === 'active');
    const knCnt = allNodes.filter(n => n.kind === 'knowledge' || n.kind === 'skill').length;
    const totalDone = stats.ok + stats.fail;
    const passRate = totalDone ? Math.round((stats.ok / totalDone) * 100) + '%' : '—';
    const stateTone = activeNode ? 'live' : (stats.fail ? 'warn' : (finished ? 'ok' : 'idle'));
    const stateTxt = activeNode ? `执行中 · ${friendlyName(activeNode.name)}` : (finished ? '执行完成' : '就绪');
    hudEl.innerHTML = `
      <div class="ph-item ph-state ${stateTone}"><span class="ph-dot"></span><span>${esc(stateTxt)}</span></div>
      <div class="ph-sep"></div>
      <div class="ph-item"><span class="ph-k">工具</span><b>${stats.tools}</b><span class="ph-sub">通过 ${passRate}</span></div>
      <div class="ph-item"><span class="ph-k">知识/Skill</span><b>${knCnt}</b></div>
      <div class="ph-item"><span class="ph-k">子智能体</span><b>${subs.size}</b></div>
      <div class="ph-item"><span class="ph-k">推理轮次</span><b>${stats.turns || 0}</b></div>
      <div class="ph-item"><span class="ph-k">总耗时</span><b>${stats.elapsed ? ms(stats.elapsed) : '实时'}</b></div>
      <span class="ph-tip">滚轮缩放 · 拖拽平移 · 点节点在右侧透视详情 · Esc 退出</span>`;
  }
  function refitAll() {
    requestAnimationFrame(() => {
      if (destroyed) return;
      userView = false;
      fit();
      subs.forEach(rec => { try { rec.pipe.fit(); } catch { /* 忽略 */ } });
    });
  }
  function enterFullscreen() {
    if (isFs || destroyed || !wrap.parentNode) return;
    if (wrap.classList.contains('collapsed')) expand();
    fsAnchor = document.createComment('pipe-fs-anchor-' + pid);
    wrap.parentNode.insertBefore(fsAnchor, wrap);
    if (_fsStack.length === 0) _fsSavedBodyOverflow = document.body.style.overflow;
    _fsStack.push({ pid });
    fsBackdrop = document.createElement('div');
    fsBackdrop.className = 'pipe-fs-backdrop';
    fsBackdrop.style.zIndex = String(900 + (_fsStack.length - 1) * 10);
    fsBackdrop.addEventListener('click', (e) => {
      if (e.target === fsBackdrop) exitFullscreen();
    });
    fsBackdrop.appendChild(wrap);
    document.body.appendChild(fsBackdrop);
    wrap.classList.add('fullscreen');
    isFs = true;
    document.body.style.overflow = 'hidden';
    if (expandBtn) { expandBtn.textContent = '✕ 退出放大'; expandBtn.title = '退出全屏画布（Esc）'; }
    if (stageFsBtn) stageFsBtn.hidden = true;
    if (logEl) logEl.open = !subs.size;
    window.addEventListener('keydown', onFsKey);
    updateHud();
    refitAll();
  }
  function exitFullscreen(silent = false) {
    if (!isFs) return;
    isFs = false;
    closeInspector();
    if (hudEl) hudEl.hidden = true;
    window.removeEventListener('keydown', onFsKey);
    wrap.classList.remove('fullscreen');
    if (fsAnchor && fsAnchor.parentNode) {
      fsAnchor.parentNode.insertBefore(wrap, fsAnchor);
      fsAnchor.remove();
    }
    fsAnchor = null;
    if (fsBackdrop) { fsBackdrop.remove(); fsBackdrop = null; }
    const idx = _fsStack.findIndex(x => x.pid === pid);
    if (idx >= 0) _fsStack.splice(idx, 1);
    if (_fsStack.length === 0) document.body.style.overflow = _fsSavedBodyOverflow;
    if (expandBtn) { expandBtn.textContent = '⛶ 放大画布'; expandBtn.title = '全屏放大画布查看（支持实时更新，Esc 退出）'; }
    if (stageFsBtn) stageFsBtn.hidden = false;
    if (logEl) logEl.open = false;
    if (!silent) refitAll();
  }
  if (expandBtn) expandBtn.onclick = () => (isFs ? exitFullscreen() : enterFullscreen());
  if (stageFsBtn) {
    stageFsBtn.addEventListener('pointerdown', (e) => e.stopPropagation());
    stageFsBtn.addEventListener('click', (e) => { e.stopPropagation(); isFs ? exitFullscreen() : enterFullscreen(); });
  }

  function applyTransform() {
    track.style.transform = `translate(${pan.x}px,${pan.y}px) scale(${zoom})`;
  }
  function fit() {
    const tw = track.scrollWidth, th = track.scrollHeight;
    const vw = stage.clientWidth, vh = stage.clientHeight;
    if (!tw || !th || !vw || !vh) return;
    // 全屏放大时允许适度放大到 1.3x 提升大屏可读性，内嵌小卡片保持上限 1.0
    const maxZ = isFs ? 1.3 : 1;
    const minZ = isFs ? 0.35 : 0.45;
    zoom = Math.max(minZ, Math.min((vw - 24) / tw, (vh - 24) / th, maxZ));
    const cw = tw * zoom, ch = th * zoom;
    pan.x = cw <= vw - 16 ? Math.max(8, (vw - cw) / 2) : vw - cw - 8;
    pan.y = ch <= vh - 16 ? Math.max(8, (vh - ch) / 2) : vh - ch - 8;
    applyTransform();
    requestAnimationFrame(drawLinks);
  }
  function zoomAt(mx, my, factor) {
    const nz = Math.min(2.5, Math.max(0.2, zoom * factor));
    pan.x = mx - (mx - pan.x) * (nz / zoom);
    pan.y = my - (my - pan.y) * (nz / zoom);
    zoom = nz; userView = true; applyTransform();
    requestAnimationFrame(drawLinks);
  }
  // 不用 setPointerCapture：它会把后续 click 重定向到 stage，导致点节点打不开详情。
  // 改为拖拽期间在 window 上跟踪 move/up；节点原生 click 不受影响，靠 justPanned 区分拖拽与点击。
  const onPanMove = (e) => {
    if (!dragging || !dragStart) return;
    const dx = e.clientX - dragStart.x, dy = e.clientY - dragStart.y;
    if (Math.abs(dx) + Math.abs(dy) > 4) justPanned = true;
    if (justPanned) {
      userView = true;
      pan.x = dragStart.px + dx; pan.y = dragStart.py + dy;
      applyTransform();
    }
  };
  const onPanUp = () => {
    window.removeEventListener('pointermove', onPanMove);
    window.removeEventListener('pointerup', onPanUp);
    window.removeEventListener('pointercancel', onPanUp);
    if (!dragging) return;
    dragging = false; stage.classList.remove('panning');
    if (justPanned) requestAnimationFrame(drawLinks);
  };
  stage.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    dragging = true; justPanned = false;
    dragStart = { x: e.clientX, y: e.clientY, px: pan.x, py: pan.y };
    stage.classList.add('panning');
    // 仅在拖拽期间挂 window 监听，抬起即解绑，避免每条历史管道长期常驻 3 个全局监听器
    window.addEventListener('pointermove', onPanMove);
    window.addEventListener('pointerup', onPanUp);
    window.addEventListener('pointercancel', onPanUp);
  });
  stage.addEventListener('wheel', (e) => {
    e.preventDefault();
    const r = stage.getBoundingClientRect();
    zoomAt(e.clientX - r.left, e.clientY - r.top, e.deltaY < 0 ? 1.12 : 0.89);
  }, { passive: false });
  wrap.querySelectorAll('[data-z]').forEach(b => b.onclick = () => {
    const z = b.dataset.z;
    if (z === 'fit') { userView = false; fit(); }
    else zoomAt(stage.clientWidth / 2, stage.clientHeight / 2, z === 'in' ? 1.2 : 0.83);
  });
  // 页面切走时统一销毁画布：关人工确认弹窗 + 解绑 window 指针监听 +
  // 断开 ResizeObserver + 递归销毁子画布。此前只有 kb-graph-ops 手动 destroy，
  // chat 的直播/历史回放画布从不销毁 → 每次进出页面泄漏 N×3 个 window 监听。
  // destroy 幂等（destroyed 标记 + 空集合），页面侧重复调用也安全。
  onCleanup(() => { try { destroy(); } catch { /* 已销毁 */ } });

  /** cols: [{nodes:[nodeModel]}]，一列 = 一个执行步（同 turn 的并行调用共列） */
  const cols = [];
  const byId = new Map();      // call_id → nodeModel
  let curTurn = 0;
  let replaySeq = 0;           // 第几次历史回放（保证节点 id 不撞）
  let idSeq = 0;               // 通用节点自增 id（知识节点等无 call_id 的节点）
  let curCol = null;
  let lastPlanSig = '';        // 计划日志去重：标题/进度/状态没变就不再刷一行
  let stats = { tools: 0, ok: 0, fail: 0, turns: 0, elapsed: 0, chars: 0, sandbox: false };
  let finished = false;
  let destroyed = false;
  let ro = null;
  let tickTimer = null;
  let batchDepth = 0;
  let renderDirty = false;
  function stopTick() {
    if (tickTimer) { clearInterval(tickTimer); tickTimer = null; }
  }
  function ensureTick() {
    if (destroyed || tickTimer) return;
    tickTimer = setInterval(() => {
      if (destroyed) { stopTick(); return; }
      let anyActive = false;
      const nowMs = Date.now();
      byId.forEach(n => {
        if (n.state !== 'active' || !n.startedAt) return;
        anyActive = true;
        const el = track.querySelector(`.pipe-node[data-node="${CSS.escape(n.id)}"] .an-ms[data-live-ms]`);
        if (el) el.textContent = ((nowMs - n.startedAt) / 1000).toFixed(1) + 's';
      });
      if (!anyActive) stopTick();
    }, 200);
  }
  function beginBatch() { batchDepth++; }
  function endBatch() {
    if (batchDepth > 0) batchDepth--;
    if (batchDepth === 0 && renderDirty && !destroyed) {
      renderDirty = false;
      render();
    }
  }

  /**
   * 子智能体子画布（用户 2026-12-11 口径）：
   *   「希望被调度的是单独的画布，就像之前那样；只是同样的智能体不要重复出现很多画布。」
   * 所以：每个**不同的智能体**在本轮主管道下方开一条独立子泳道（内嵌一张完整管道），
   * 同一轮里它被调用多次 → **复用同一条泳道**，只追加「第 N 次调用」分隔节点。
   * 子智能体的正文仍不另起答复气泡：最终答复只有父级那一条，
   * 它的输出实时刷新在父级「执行过程说明」里，全文点委派节点可看。
   * agentKey → {name, lane, pipe, statusEl, taskEl, calls}
   */
  const subs = new Map();
  /** call_id → {rec, node, steps, text}：一次委派 ↔ 子画布 ↔ 主管道节点 */
  const callMap = new Map();

  function subLane(agentKey, name, task) {
    let rec = subs.get(agentKey);
    if (rec) { if (name) rec.name = name; return rec; }
    const lane = document.createElement('div');
    lane.className = 'pipe-sub';
    lane.innerHTML = `<div class="pipe-sub-head">
        <span class="pipe-sub-t">${esc(name || '子智能体')}</span>
        <span class="pipe-sub-b">${esc(String(task || '').replace(/\s+/g, ' ').slice(0, 90))}</span>
        <span class="pipe-sub-st">执行中</span>
        <button type="button" class="pipe-expand pipe-sub-fs" title="全屏放大该子智能体画布（运行中实时更新，Esc 退出）">⛶ 放大画布</button>
      </div><div class="pipe-sub-body"></div>`;
    subsEl.appendChild(lane);
    const pipe = mountPipeline(lane.querySelector('.pipe-sub-body'), {
      title: `${name || '子智能体'} · 内部执行`, keepOpen: true, collapsed: false,
      onAsk: opts.onAsk,   // 子级要人工确认 → 同样弹卡片，选择结果回传给页面
    });
    const subFsBtn = lane.querySelector('.pipe-sub-fs');
    if (subFsBtn) subFsBtn.onclick = () => pipe.enterFullscreen();
    rec = {
      name: name || '子智能体', key: agentKey, lane, pipe, calls: 0,
      statusEl: lane.querySelector('.pipe-sub-st'),
      taskEl: lane.querySelector('.pipe-sub-b'),
    };
    subs.set(agentKey, rec);
    wrap.classList.add('has-subs');
    return rec;
  }

  /** 一次委派：主管道落委派节点 + 子画布按智能体复用（多次调用不新增画布） */
  function beginCall(cid, agentId, name, task, turn) {
    const key = agentId || name || 'sub';
    const rec = subLane(key, name, task);
    rec.calls++;
    if (rec.calls > 1) rec.pipe.separator('第 ' + rec.calls + ' 次调用');
    if (task) rec.taskEl.textContent = String(task).replace(/\s+/g, ' ').slice(0, 90);
    rec.statusEl.textContent = '执行中'; rec.statusEl.className = 'pipe-sub-st';
    const node = addNode({
      id: cid, kind: 'agent', callId: cid, name: name || '子智能体', state: 'active',
      turn: turn || curTurn, args: { agent_id: agentId, task: task || '' },
      result: null, duration: null, subCount: 0, statusText: '子智能体执行中',
    });
    const entry = { rec, node, steps: 0, text: '' };
    callMap.set(cid, entry);
    return entry;
  }

  /** 子画布里的一步（回放用）：只累计步数，节点由子管道自己渲染 */
  function countStep(entry, n = 1) {
    entry.steps += n;
    entry.node.subCount = entry.steps;
  }

  /**
   * 回放一个子智能体：与实时 agent_call→sub_event→agent_result 三帧同构
   * （主管道委派节点 + 该智能体自己的子画布），同一智能体复用同一条泳道。
   */
  function formatSubHandoffDetail(ans, ro) {
    const base = String(ans || (ro && ro.summary) || '').trim();
    if (!ro || typeof ro !== 'object') return base;
    const lines = [];
    if (base) lines.push(base);
    const tools = Array.isArray(ro.executed_tools) ? ro.executed_tools : [];
    if (tools.length) {
      lines.push('\n── 实际已执行工具 ──');
      tools.slice(0, 10).forEach(t => {
        const mark = t.ok === false ? '✗' : '✓';
        const ab = t.args_brief ? `(${t.args_brief})` : '';
        const sm = t.summary ? ` → ${t.summary}` : '';
        lines.push(`${mark} ${friendlyName(t.name)}${ab}${sm}`);
      });
    }
    const notes = Array.isArray(ro.notes_written) ? ro.notes_written : [];
    if (notes.length) lines.push('\n写入共享草稿纸：' + notes.join('、'));
    if (ro.ask_user && ro.ask_user.question) {
      const optsTxt = (ro.ask_user.options || []).length ? `（选项：${ro.ask_user.options.join(' / ')}）` : '';
      lines.push(`\n待用户确认：${ro.ask_user.question}${optsTxt}`);
    }
    return lines.join('\n').trim();
  }

  function addSubReplay(s) {
    if (!s) return;
    const cid = s.call_id || ('ag-rp-' + cols.length);
    const ro = s.result_object || null;
    const waiting = ro && ro.status === 'waiting_user';
    const okv = s.ok !== false;
    const name = s.name || s.agent_id || '子智能体';
    const entry = beginCall(cid, s.agent_id || name, name, s.task || '', s.turn || 0);
    const n = entry.node;
    n.state = waiting ? 'plan' : (okv ? 'done' : 'fail');
    const fullDetail = formatSubHandoffDetail(s.answer || '', ro);
    n.answer = fullDetail; n.result = fullDetail;
    n.duration = s.duration_ms;
    const toolCnt = ro && Array.isArray(ro.executed_tools) ? ro.executed_tools.length : 0;
    n.statusText = waiting
      ? '待确认参数'
      : (okv ? `已完成（${s.turns || 0} 轮${toolCnt ? ' · ' + toolCnt + ' 工具' : ''}）` : '失败');
    log(`委派子智能体「${name}」：${String(s.task || '').replace(/\s+/g, ' ').slice(0, 80) || '（无任务描述）'}`);
    const kn = s.knowledge || {};
    const skills = (s.skills || []).map(sk => (typeof sk === 'string' ? { name: sk } : sk));
    // 子画布用与实时同构的 replay 重建（工具/Skill/知识节点一次归并）
    entry.rec.pipe.replay(s.calls || [], {
      turns: s.turns, elapsed_ms: s.duration_ms,
      knowledge: kn, skills, collapsed: false,
    });
    countStep(entry, (s.calls || []).length + skills.length + (Object.keys(kn).length ? 1 : 0));
    entry.rec.statusEl.textContent = waiting ? '待确认' : (okv ? '已完成' : '失败');
    entry.rec.statusEl.className = 'pipe-sub-st ' + (waiting ? '' : (okv ? 'ok' : 'bad'));
    if (s.answer) log(`└ ${name} ${waiting ? '待确认' : '完成'}（${s.turns || 0} 轮）：${String(s.answer).replace(/\s+/g, ' ').slice(0, 160)}`);
    render();
  }

  // ── 节点渲染 ──────────────────────────────────────────────────────
  function nodeHTML(n) {
    const st = STATE_CLASS[n.state] || 'plan';
    const dashed = (n.kind === 'knowledge' || n.kind === 'skill') ? ' plan' : '';
    // v3.28：类型 class 与状态 class **并存**（kind-* 管左色条/图标底/角色字，
    // st 管边框与背景），所以「成功的工具」是蓝条绿框、「失败的 Skill」是紫条红框，
    // 类型与状态两个维度同时可读。
    const kc = ' kind-' + (KIND_COLOR[n.kind] ? n.kind : 'tool');
    const subBadge = (n.kind === 'agent' && n.subCount)
      ? `<span class="an-sub-n" title="子智能体内部执行了 ${n.subCount} 步">${n.subCount} 步</span>` : '';
    const rawName = shortName(n.name);
    const titleText = n.kind === 'tool' ? friendlyName(n.name) : rawName;
    const mappedTech = (n.kind === 'tool' && titleText !== rawName) ? rawName : '';
    const argHint = n.kind === 'tool' ? briefArgText(n.args) : '';
    const role = mappedTech || (KIND_LABEL[n.kind] || '');
    const durHtml = n.duration != null
      ? `<span class="an-ms">${ms(n.duration)}</span>`
      : (n.state === 'active' && n.startedAt
        ? `<span class="an-ms live-ms" data-live-ms="1">${((Date.now() - n.startedAt) / 1000).toFixed(1)}s</span>`
        : '');
    return `<div class="agent-node pipe-node ${st}${dashed}${kc}${selectedNodeId === n.id ? ' selected' : ''}" data-node="${esc(n.id)}"
                 title="${esc(titleText + (mappedTech ? ' (' + mappedTech + ')' : '') + (argHint ? ' · ' + argHint : ''))}">
      <div class="an-top">
        <span class="an-ic">${esc(initials(n.name))}</span>
        <span class="an-ph">${n.turn ? 'T' + n.turn : esc(KIND_LABEL[n.kind] || '')}</span>
      </div>
      <div class="an-name">${esc(titleText)}</div>
      <div class="an-role">${esc(role)}${subBadge}</div>
      <div class="an-st"><span class="dot ${n.state === 'done' ? 'ok' : n.state === 'fail' ? 'bad' : n.state === 'active' ? 'live' : ''}"></span>
        <span class="st-t">${esc(n.statusText || STATE_TEXT[n.state])}</span>
        ${durHtml}</div>
      ${n.note ? `<div class="an-note">${esc(n.note)}</div>` : (argHint ? `<div class="an-arg">${esc(argHint)}</div>` : '')}
    </div>`;
  }

  function render() {
    if (destroyed) return;
    if (batchDepth > 0) { renderDirty = true; return; }
    track.innerHTML = cols.map((c, ci) =>
      `<div class="pipe-col" data-col="${ci}">${c.nodes.map(nodeHTML).join('')}</div>`
    ).join('');
    drawLinks();
    updateMeta();
    // 未手动平移/缩放前自动适应全景：节点增长时整条管道始终可见
    requestAnimationFrame(() => { if (!destroyed && !userView) fit(); });
  }

  /** 按节点真实位置重算连线（flex 布局下位置会变，所以每次渲染/尺寸变化都重算） */
  function drawLinks() {
    const sr = stage.getBoundingClientRect();
    if (!sr.width) return;
    svg.setAttribute('viewBox', `0 0 ${sr.width} ${sr.height}`);
    const box = (el) => {
      const r = el.getBoundingClientRect();
      return {
        l: r.left - sr.left + stage.scrollLeft, t: r.top - sr.top + stage.scrollTop,
        r: r.right - sr.left + stage.scrollLeft, b: r.bottom - sr.top + stage.scrollTop,
        cy: r.top - sr.top + stage.scrollTop + r.height / 2,
      };
    };
    let d = '';
    for (let i = 1; i < cols.length; i++) {
      const prev = track.querySelectorAll(`.pipe-col[data-col="${i - 1}"] .pipe-node`);
      const cur = track.querySelectorAll(`.pipe-col[data-col="${i}"] .pipe-node`);
      // 本列是否含运行中节点 → 入边标 .flow（流动动画）
      const flowing = cols[i].nodes.some(n => n.state === 'active');
      const cls = flowing ? 'flow' : (cols[i].nodes.every(n => n.kind === 'knowledge' || n.kind === 'skill') ? 'back' : '');
      prev.forEach(p => {
        const a = box(p);
        cur.forEach(c => {
          const b = box(c);
          const x1 = a.r, y1 = a.cy, x2 = b.l, y2 = b.cy;
          const dx = Math.max(18, (x2 - x1) * 0.5);
          const pathD = `M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2},${y2}`;
          const arw = flowing ? `url(#arw-flow-${pid})` : `url(#arw-${pid})`;
          d += `<path class="${cls}" marker-end="${arw}" d="${pathD}"></path>`;
          if (flowing) {
            d += `<circle class="flow-orb" r="3.2"><animateMotion dur="1.15s" repeatCount="indefinite" path="${pathD}" /></circle>`;
          }
        });
      });
    }
    paths.innerHTML = d;
  }

  function updateMeta() {
    const bits = [];
    if (stats.turns) bits.push(`${stats.turns} 轮推理`);
    if (stats.tools) bits.push(`${stats.tools} 个工具`);
    if (subs.size) bits.push(`${subs.size} 个子智能体`);
    if (stats.ok || stats.fail) bits.push(`成功 ${stats.ok} / 失败 ${stats.fail}`);
    if (stats.elapsed) bits.push(ms(stats.elapsed));
    metaEl.textContent = bits.join(' · ');
    updateHud();
  }

  function banner(text, tone) {
    if (!text) { bannerEl.hidden = true; return; }
    bannerEl.hidden = false;
    bannerEl.className = 'pipe-banner ' + (tone || 'warn');
    bannerEl.textContent = text;
  }

  // ── 列/节点操作 ────────────────────────────────────────────────────
  function newCol() { curCol = { nodes: [] }; cols.push(curCol); return curCol; }

  /**
   * @param col 指定落到某一列（默认每个节点自成一列；同列用于同一轮的并行步骤）
   */
  function addNode(n, { sameCol = false, col = null } = {}) {
    if (n.state === 'active' && !n.startedAt) n.startedAt = Date.now();
    const target = col || (sameCol ? curCol : null);
    if (target) { target.nodes.push(n); curCol = target; }
    else { newCol().nodes.push(n); }
    byId.set(n.id, n);
    if (n.state === 'active') ensureTick();
    render();   // render 内自动适应全景（未手动操作时），无需再横向滚动
    return n;
  }

  function setState(n, state, extra = {}) {
    Object.assign(n, extra, { state });
    render();
  }

  // ── 计划分组条 ─────────────────────────────────────────────────────
  function renderPlan(plan) {
    if (!plan || !plan.children || !plan.children.length) { planEl.hidden = true; return; }
    planEl.hidden = false;
    const flat = [];
    const walk = (nodes, depth) => nodes.forEach(nd => {
      flat.push({ ...nd, depth });
      if (nd.children && nd.children.length) walk(nd.children, depth + 1);
    });
    walk(plan.children, 0);
    const active = flat.find(n => n.status === 'in_progress');
    planEl.innerHTML = `<div class="pipe-plan-t">${esc(plan.title || '执行计划')}</div>
      <div class="pipe-plan-row">${flat.map(n =>
        `<span class="pipe-step ${esc(n.status)}${active && n.id === active.id ? ' cur' : ''}"
               style="margin-left:${n.depth * 10}px" title="${esc(n.note || '')}">
           ${esc(n.label || '')} ${esc(n.title)}</span>`).join('')}</div>`;
  }

  /** 计划指纹：标题 + 每个节点的 id/标题/状态。计时变化不算「计划变了」。 */
  function planSig(plan) {
    if (!plan) return '';
    const walk = (n) => [n.id, n.title, n.status, (n.children || []).map(walk)];
    return JSON.stringify([plan.title, (plan.children || []).map(walk)]);
  }

  /** 叶子进度 (已完成, 总数)，与后端 PlanNode.progress 同口径。 */
  function planProgress(plan) {
    let done = 0, total = 0;
    const walk = (n) => {
      const kids = n.children || [];
      if (!kids.length) {
        total++;
        if (n.status === 'done' || n.status === 'skipped') done++;
        return;
      }
      kids.forEach(walk);
    };
    (plan && plan.children || []).forEach(walk);
    return [done, total];
  }

  function buildNodeDetailHTML(n) {
    const argsTxt = n.args != null ? JSON.stringify(n.args, null, 2) : '（无入参记录）';
    const resTxt = n.result != null && n.result !== '' ? String(n.result) : '（无返回内容）';
    return `<div class="pf-mini">${esc(KIND_LABEL[n.kind] || '')} ·
        ${esc(n.statusText || STATE_TEXT[n.state])}
        ${n.turn ? ' · 第 ' + n.turn + ' 轮' : ''}</div>
      <div class="pi-metrics">
        <div class="pi-m"><span>耗时</span><b>${n.duration != null ? ms(n.duration) : '—'}</b></div>
        <div class="pi-m"><span>判定</span><b>${esc(n.verdict || STATE_TEXT[n.state] || '—')}</b></div>
      </div>
      <div class="pipe-detail-k">入参 args</div>
      <pre class="pipe-detail">${esc(argsTxt)}</pre>
      <div class="pipe-detail-k">返回 result</div>
      <pre class="pipe-detail">${esc(resTxt)}</pre>
      ${n.note ? `<div class="pipe-detail-k">归因 / 备注</div><div class="pipe-detail-v">${esc(n.note)}</div>` : ''}
      ${n.kind === 'agent' && n.subCount ? `<div class="pipe-detail-k">子智能体内部过程</div>
        <div class="pipe-detail-v">本次调用共 ${n.subCount} 步，详见下方「${esc(n.name)}」的独立子画布。</div>` : ''}
      ${n.answer ? `<div class="pipe-detail-k">子智能体答复</div><pre class="pipe-detail">${esc(n.answer)}</pre>` : ''}`;
  }

  function openInspector(n) {
    if (!inspectorEl) return;
    selectedNodeId = n.id;
    track.querySelectorAll('.pipe-node').forEach(el => el.classList.toggle('selected', el.dataset.node === n.id));
    const wasHidden = inspectorEl.hidden;
    inspectorEl.hidden = false;
    inspectorEl.innerHTML = `<div class="pi-head">
        <div style="min-width:0"><div class="pi-title">${esc(friendlyName(n.name))}</div>
          <div class="pf-mini pf-mono" style="opacity:.75">${esc(shortName(n.name))}</div></div>
        <button type="button" class="btn tiny ghost" data-pi-close title="关闭检查器">✕</button>
      </div>
      <div class="pi-body">${buildNodeDetailHTML(n)}</div>`;
    inspectorEl.querySelector('[data-pi-close]').onclick = closeInspector;
    if (wasHidden) requestAnimationFrame(() => drawLinks());
  }

  // ── 节点详情（全屏态滑出右侧玻璃抽屉；小画布态弹居中详情窗） ───────────────
  track.addEventListener('click', (e) => {
    if (justPanned) { justPanned = false; return; }   // 刚拖拽过，不当作点节点
    const el = e.target.closest('.pipe-node');
    if (!el) return;
    const n = byId.get(el.dataset.node);
    if (!n) return;
    // 待人工确认的节点：点它重新弹出确认卡片（弹窗被关掉后也能找回）
    if (n.kind === 'ask' && n.state === 'plan' && typeof n._openAsk === 'function') { n._openAsk(); return; }
    if (isFs && inspectorEl) { openInspector(n); return; }
    modal(`<h3>${esc(friendlyName(n.name))}</h3>${buildNodeDetailHTML(n)}`, { wide: true });
  });

  // ── 折叠 / 展开 ────────────────────────────────────────────────────
  function summaryText() {
    const bits = [];
    bits.push(`${stats.tools} 个工具`);
    if (subs.size) {
      const steps = [...callMap.values()].reduce((a, r) => a + r.steps, 0);
      const calls = [...subs.values()].reduce((a, r) => a + r.calls, 0);
      bits.push(`${subs.size} 个子智能体（${calls} 次调用 · ${steps} 步子过程）`);
    }
    if (stats.fail) bits.push(`${stats.fail} 个失败`);
    if (stats.elapsed) bits.push(`总耗时 ${ms(stats.elapsed)}`);
    if (stats.turns) bits.push(`${stats.turns} 轮推理`);
    if (stats.sandbox) bits.push('沙箱模式');
    if (stats.stopReason) bits.push('结束：' + stopLabel(stats.stopReason));
    return bits.join(' · ');
  }
  function stopLabel(r) {
    return {
      stop: '正常完成', max_turns: '轮次预算用尽', max_reflection_exceeded: '多次未成功已停止',
      waiting_user: '等待你的决定', llm_error: '大模型调用失败', length: '输出被截断',
    }[r] || r || '—';
  }
  function collapse() {
    wrap.classList.add('collapsed');
    if (stageShell) stageShell.hidden = true;
    else stage.hidden = true;
    planEl.hidden = true;
    subsEl.hidden = true;
    if (logEl) logEl.hidden = true;
    wrap.querySelector('.legend-line').hidden = true;
    sumEl.hidden = false;
    sumEl.textContent = summaryText();
    toggleBtn.textContent = '展开';
  }
  function expand() {
    wrap.classList.remove('collapsed');
    if (stageShell) stageShell.hidden = false;
    else stage.hidden = false;
    subsEl.hidden = false;
    if (logEl) logEl.hidden = false;
    wrap.querySelector('.legend-line').hidden = false;
    sumEl.hidden = true;
    toggleBtn.textContent = '收起';
    requestAnimationFrame(() => { drawLinks(); if (!userView) fit(); });
  }
  toggleBtn.addEventListener('click', () => {
    wrap.classList.contains('collapsed') ? expand() : collapse();
  });
  sumEl.addEventListener('click', expand);

  // ── 事件入口 ──────────────────────────────────────────────────────
  function feed(ev) {
    if (destroyed || !ev || !ev.type) return;
    const t = ev.type;
    switch (t) {
      case 'session': {
        stats.sandbox = !!ev.sandbox;
        badgesEl.innerHTML =
          (ev.agent_name ? `<span class="pipe-badge">${esc(ev.agent_name)}</span>` : '') +
          (ev.sandbox ? `<span class="pipe-badge sandbox" title="不真实调用 GridStar，仅演示管道">沙箱</span>` : '');
        log('开始执行' + (ev.agent_name ? ' · ' + ev.agent_name : '') + (ev.sandbox ? '（沙箱演示）' : ''));
        break;
      }
      case 'capabilities': {
        // 每轮都会发一次 capabilities → 原地更新同一个徽标，不累积成一排重复
        let b = badgesEl.querySelector('.pipe-badge.cap');
        if (!b) { b = document.createElement('span'); b.className = 'pipe-badge cap'; badgesEl.appendChild(b); }
        b.textContent = `可用 ${ev.tool_total || 0} 工具 / ${(ev.skills || []).length} Skill`;
        break;
      }
      case 'knowledge': {
        const g = ev.groups || {};
        const total = Object.values(g).reduce((a, b) => a + (Number(b) || 0), 0);
        if (!total) break;
        // v3.50：分组中文化；recall_memory 复用本事件类型，靠 source 区分；
        // 命中库名一并显示，用户能看出「路由到了哪个库」。
        const GL = { param: '参数', gate: '判据', method: '方法', experience: '经验',
                     reference: '参考', chunk: '原文', ledger: '台账',
                     multimodal: '视觉样本', multimodal_verify: '缺陷核验', multimodal_classify: '机型识别' };
        const isMem = ev.source === 'memory';
        const libs = (ev.libs || []).join('、');
        const detail = Object.entries(g).map(([k, v]) => `${GL[k] || k}: ${v} 条`).join('\n')
          + (libs ? `\n来源库：${libs}` : '');
        addNode({
          id: 'kn-' + pid + '-' + (++idSeq), kind: 'knowledge',
          name: isMem ? '记忆召回' : '知识检索', state: 'done',
          statusText: `命中 ${total}`, turn: curTurn,
          args: g, result: detail,
          duration: null, verdict: 'success',
        });
        log((isMem ? '召回长期记忆：命中 ' : '检索知识库：命中 ') + total + ' 条'
          + (libs ? '（' + libs + '）' : ''));
        break;
      }
      case 'memory': {
        const sc = Number(ev.session_count) || 0;
        const lc = Number(ev.long_term_count) || 0;
        const nc = Number(ev.note_count) || 0;
        const total = sc + lc + nc;
        if (total > 0) {
          let mb = badgesEl.querySelector('.pipe-badge.mem');
          if (!mb) { mb = document.createElement('span'); mb.className = 'pipe-badge mem'; badgesEl.appendChild(mb); }
          const parts = [];
          if (sc) parts.push(`会话 ${sc}`);
          if (lc) parts.push(`长期 ${lc}`);
          if (nc) parts.push(`草稿 ${nc}`);
          mb.textContent = `记忆 ${parts.join('/')}`;
          mb.title = ev.message || '本轮已注入记忆上下文';
        }
        if (ev.message) log(ev.message);
        break;
      }
      case 'note': {
        if (ev.message) log('共享草稿：' + String(ev.message).replace(/\s+/g, ' ').slice(0, 120));
        break;
      }
      case 'skill': {
        addNode({
          id: 'sk-' + (ev.name || '') + '-' + cols.length, kind: 'skill',
          name: ev.name || 'Skill', state: 'done', statusText: ev.phase || '已加载',
          turn: curTurn, args: ev.args || null, result: ev.summary || ev.message || '',
          duration: null, verdict: 'success',
        });
        log('加载 Skill：' + (ev.name || '') + (ev.phase ? '（' + ev.phase + '）' : ''));
        break;
      }
      case 'plan_update': {
        renderPlan(ev.plan);
        // 日志去重：计划条照常刷新，但标题/进度/状态没变就不再写一行
        // （原来每帧都写「制定/更新执行计划」，一轮能刷几十行同样的话）。
        const sig = planSig(ev.plan);
        if (ev.plan && ev.plan.title && sig !== lastPlanSig) {
          lastPlanSig = sig;
          const [d, t] = planProgress(ev.plan);
          log('制定/更新执行计划：' + ev.plan.title + (t ? `（${d}/${t}）` : ''));
        }
        break;
      }
      case 'tool_call': {
        const turn = ev.turn || curTurn || 1;
        // 同一轮的多个调用视为并行批次 → 并列同一列
        const sameCol = turn === curTurn && curCol && curCol.nodes.some(n => n.kind === 'tool');
        curTurn = turn;
        // ask_user 由 ask_user 事件出暂停卡；call_agent 由 agent_call 出专属橙色子智能体委派卡与子画布。
        // 这里跳过避免同一调用画出两张重复节点且遗留 active 态。
        if (ev.name === 'ask_user' || ev.name === 'call_agent') break;
        stats.tools++;
        addNode({
          id: ev.id, kind: 'tool', name: ev.name, state: 'active', turn,
          args: ev.args || {}, result: null, duration: null, verdict: '',
        }, { sameCol });
        log('第 ' + turn + ' 轮 · ' + friendlyName(ev.name) + (friendlyName(ev.name) !== shortName(ev.name) ? '（' + shortName(ev.name) + '）' : ''));
        break;
      }
      case 'tool_result': {
        if (ev.name === 'ask_user' || ev.name === 'call_agent') break;
        const n = byId.get(ev.id);
        stats.turns = Math.max(stats.turns, ev.turn || curTurn || 0);
        const okv = (ev.verdict || 'success') === 'success' && !ev.error;
        okv ? stats.ok++ : stats.fail++;
        if (n) {
          setState(n, okv ? 'done' : 'fail', {
            duration: ev.duration_ms, verdict: ev.verdict || 'success',
            result: ev.error ? String(ev.error) : (ev.result || ''),
            statusText: okv ? '已完成' : '失败',
          });
        } else {
          // 没接到 tool_call（例如刷新回放中途接入）→ 补一个终态节点
          addNode({
            id: ev.id, kind: 'tool', name: ev.name, state: okv ? 'done' : 'fail',
            turn: ev.turn || curTurn, args: ev.args || {},
            result: ev.error ? String(ev.error) : (ev.result || ''),
            duration: ev.duration_ms, verdict: ev.verdict || 'success',
          });
        }
        log(friendlyName(ev.name) + ' ' + (okv ? '成功' : '失败') +
            (ev.duration_ms != null ? '（' + ms(ev.duration_ms) + '）' : '') +
            (!okv && ev.error ? '：' + String(ev.error).slice(0, 80) : ''));
        break;
      }
      case 'reflection': {
        // 归因挂到最近一个失败节点上；没有失败节点就挂最后一列
        const fails = [...byId.values()].filter(n => n.state === 'fail');
        const target = fails[fails.length - 1];
        const note = [ev.root_cause, (ev.suggestions || []).join('；')].filter(Boolean).join(' → ');
        if (target) { target.note = note; render(); }
        if (ev.verdict && ev.verdict !== 'success') banner('反思：' + (ev.summary || note), 'warn');
        log('反思归因：' + (ev.summary || note || '分析失败原因'));
        break;
      }
      case 'agent_call': {
        // call_id 是父子关联键（后端 v3.28 下发）；老事件没有 id 时退回按序号派生。
        const cid = ev.id || ('ag-' + (ev.agent_id || '') + '-' + cols.length);
        const task = ev.task || ev.message || '';   // 兼容旧字段名 message
        const name = ev.agent_name || ev.agent_id || '子智能体';
        beginCall(cid, ev.agent_id, name, task, ev.turn || curTurn);
        log('委派子智能体 ' + name + (task ? '：' + task : ''));
        break;
      }
      case 'sub_event': {
        // 子智能体内部事件 → 喂进**它自己那张子画布**（同一智能体复用同一条泳道）。
        // 父级统计口径不变：子步骤不计入 stats.tools，只在委派节点上记步数；
        // 父级「执行过程说明」同步落一行文字，保证不是黑盒。
        const cid = ev.call_id || '';
        const inner = ev.event || {};
        if (!inner.type) break;
        let entry = callMap.get(cid);
        if (!entry) {   // 没收到 agent_call（老事件/乱序）→ 按智能体补一条泳道
          entry = beginCall(cid, ev.agent_id, ev.agent_name || ev.agent_id || '子智能体', '', curTurn);
        }
        const rec = entry.rec;
        const it = inner.type;
        // 子智能体内部触发 ask_user：仅在子画布落地非弹窗的「请求参数确认」节点，
        // 统一交由总调度汇总（若并行兄弟智能体已查到参数可自动续跑，否则由总调度发顶层 ask_user 弹单次确认卡）。
        if (it === 'ask_user') {
          countStep(entry);
          rec.pipe.feed({ ...inner, _silentModal: true });
          log(`└ ${rec.name} 请求用户确认：${inner.question || ''}`);
          break;
        }
        if (it === 'tool_call' && inner.name !== 'ask_user' && inner.name !== 'call_agent') countStep(entry);
        else if (it === 'knowledge' && Object.values(inner.groups || {}).some(v => Number(v) > 0)) countStep(entry);
        else if (it === 'skill') countStep(entry);
        rec.pipe.feed(inner);
        if (it === 'tool_call') {
          log(`└ ${rec.name} 调用工具 ${shortName(inner.name)}`);
        } else if (it === 'tool_result') {
          // 与父级 tool_result 同口径：看 verdict + error，事件里没有 ok 字段
          const okv = (inner.verdict || 'success') === 'success' && !inner.error;
          log(`└ ${rec.name} 工具 ${shortName(inner.name)} ${okv ? '成功' : '失败'}` +
              (inner.duration_ms != null ? '（' + ms(inner.duration_ms) + '）' : ''));
        } else if (it === 'knowledge') {
          const txt = Object.entries(inner.groups || {}).map(([k, v]) => `${k} ${v}`).join(' · ');
          log(`└ ${rec.name} 知识检索：` + (txt || '完成'));
        } else if (it === 'skill') {
          log(`└ ${rec.name} 加载 Skill：${inner.name || ''}`);
        } else if (it === 'text_chunk') {
          // 子智能体正文只作为**过程说明**实时刷新，不另起一块「子答复」：
          // 最终答复统一由父级那条气泡给出（用户口径：总的一起回复，不是各是各的）。
          entry.text += (inner.delta || inner.text || '');
          logLive('sub-' + cid, `└ ${rec.name} 输出：` + entry.text.replace(/\s+/g, ' ').slice(-300));
        } else if (it === 'plan_update') {
          log(`└ ${rec.name} 更新计划：${inner.message || ''}`);
        } else if (it === 'reflection') {
          log(`└ ${rec.name} 反思：${inner.summary || ''}`);
        } else if (it === 'warning') {
          log(`└ ${rec.name} 注意：${inner.message || ''}`);
        } else if (it === 'error') {
          log(`└ ${rec.name} 错误：${inner.message || ''}`);
        }
        break;
      }
      case 'agent_result': {
        const cid = ev.id || '';
        const entry = callMap.get(cid);
        const n = (entry && entry.node) || byId.get(cid) ||
          [...byId.values()].reverse().find(x => x.kind === 'agent' && x.state === 'active');
        const ro = ev.result_object || null;
        const waiting = ro && ro.status === 'waiting_user';
        const okv = ev.ok !== false;
        const toolCnt = ro && Array.isArray(ro.executed_tools) ? ro.executed_tools.length : 0;
        const fullDetail = formatSubHandoffDetail(ev.answer || '', ro);
        if (n) {
          setState(n, waiting ? 'plan' : (okv ? 'done' : 'fail'), {
            answer: fullDetail, result: fullDetail,
            duration: ev.duration_ms != null ? ev.duration_ms : n.duration,
            statusText: waiting
              ? '待确认参数'
              : (okv ? `已完成（${ev.turns || 0} 轮${toolCnt ? ' · ' + toolCnt + ' 工具' : ''}）` : '失败'),
          });
        }
        if (entry) {
          entry.rec.statusEl.textContent = waiting ? '待确认' : (okv ? '已完成' : '失败');
          entry.rec.statusEl.className = 'pipe-sub-st ' + (waiting ? '' : (okv ? 'ok' : 'bad'));
        }
        const nm = n ? shortName(n.name) : (entry ? entry.rec.name : '子智能体');
        const ans = String(ev.answer || '').replace(/\s+/g, ' ');
        // 把实时输出行定稿为「完成 + 答复摘要」；全文与结构化工具回执点委派节点可看
        logLive('sub-' + cid, `└ ${nm} ${waiting ? '待确认' : (okv ? '完成' : '失败')}（${ev.turns || 0} 轮，${entry ? entry.steps : 0} 步子过程）：` +
                (ans.slice(0, 200) || '（无正文）'));
        break;
      }
      case 'ask_user': {
        // 人工确认改为「弹出卡片」（用户口径），不再埋在管道里的小横条。
        // 关掉弹窗后点管道里的「需要你决定」节点可重新打开，不会丢失这次确认。
        const choices = Array.isArray(ev.options) ? ev.options : [];
        const silent = !!ev._silentModal;
        const n = addNode({
          id: 'ask-' + cols.length, kind: 'ask', name: silent ? '请求参数确认' : '需要你决定', state: 'plan',
          statusText: silent ? '已上报总调度' : '等待选择', turn: curTurn,
          args: { question: ev.question, options: ev.options },
          result: ev.question || '', duration: null,
        });
        log('等待人工确认：' + (ev.question || ''));
        if (silent) break;
        const openAsk = () => {
          if (askModal) { try { askModal.close(); } catch { } }
          // 预置选项之外必须能自己输入（用户口径）：给定的几个选项常常都不贴合，
          // 没有「其他」就等于逼用户二选一。自由输入与选项走同一条回传通道。
          askModal = modal(`<h3>需要你的确认</h3>
            <div class="pipe-ask-q">${esc(ev.question || '请选择如何继续')}</div>
            <div class="pipe-ask-opts">${choices.map((o, i) =>
              `<button type="button" class="btn" data-opt="${i}">${esc(o)}</button>`).join('')}
              <button type="button" class="btn" data-other>其他（自己输入）</button></div>
            <div class="pipe-ask-custom" hidden>
              <textarea class="input" rows="3" placeholder="输入你的决定或补充说明（Ctrl+Enter 提交）"></textarea>
              <div class="pipe-ask-custom-act">
                <button type="button" class="btn tiny" data-back>返回选项</button>
                <button type="button" class="btn tiny primary" data-send>提交</button>
              </div>
            </div>
            <div class="pf-mini" style="margin-top:10px">选择后将继续执行；关闭本卡片后，可点击管道中的「需要你决定」节点重新打开。</div>`);
          const el = askModal.el;
          const custom = el.querySelector('.pipe-ask-custom');
          const ta = custom.querySelector('textarea');
          const submit = (text) => {
            const v = String(text || '').trim();
            if (!v) { toast('请先输入内容'); ta.focus(); return; }
            try { askModal.close(); } catch { }
            askModal = null;
            n.state = 'done'; n.statusText = '已选择：' + v; render();
            if (typeof opts.onAsk === 'function') opts.onAsk(v);
            else toast('已选择：' + v);
          };
          el.querySelectorAll('[data-opt]').forEach(b => b.onclick = () => submit(choices[Number(b.dataset.opt)] || ''));
          el.querySelector('[data-other]').onclick = () => { custom.hidden = false; ta.focus(); };
          el.querySelector('[data-back]').onclick = () => { custom.hidden = true; };
          el.querySelector('[data-send]').onclick = () => submit(ta.value);
          ta.addEventListener('keydown', (e) => {
            if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); submit(ta.value); }
          });
        };
        n._openAsk = openAsk;
        openAsk();
        break;
      }
      case 'warning':
        banner(ev.message || '', 'warn');
        log('注意：' + (ev.message || ''));
        break;
      case 'error': {
        const act = [...byId.values()].reverse().find(n => n.state === 'active');
        if (act) setState(act, 'fail', { statusText: '失败', result: ev.message || '' });
        banner(ev.message || '执行出错', 'bad');
        log('出错：' + (ev.message || '执行出错'));
        break;
      }
      case 'text_chunk':
        // 正文统一由对话气泡渲染（一条总的回复），管道只记字数不重复展示
        stats.chars += (ev.delta || ev.text || '').length;
        break;
      case 'done': {
        finished = true;
        stats.turns = ev.turns || stats.turns;
        stats.elapsed = ev.elapsed_ms || stats.elapsed;
        stats.stopReason = ev.stop_reason || '';
        // 撤掉所有流动动画：把还在 active 的节点收成终态
        [...byId.values()].forEach(n => {
          if (n.state === 'active') { n.state = 'done'; n.statusText = '已结束'; }
        });
        render();
        banner('');
        log('执行结束：' + stopLabel(ev.stop_reason) + ' · ' + (ev.turns || stats.turns || 0) +
            ' 轮' + (ev.elapsed_ms ? ' · ' + ms(ev.elapsed_ms) : ''));
        // opts.keepOpen：显式要求跑完保持展开（子画布用，由父级统一决定何时收起）
        if (!ev.keepOpen && opts.keepOpen !== true) collapse();
        break;
      }
      default:
        break;   // reasoning_chunk 等由页面处理，管道不关心
    }
  }

  /**
   * 历史回放：从 /agent/calls 的审计流水（或 meta.pipeline.calls）重建管道。
   * 刷新页面后不丢过程，是方案 §2.5 的要求。
   * @param {Array} calls [{id,turn,name,args,result,ok,verdict,duration_ms}]
   * @param {object} meta {turns, elapsed_ms, sandbox, stop_reason}
   */
  function replay(calls, meta = {}) {
    if (destroyed) return;
    // 同一张画布可能被多次 replay（如子智能体一轮里被调多次）：节点 id 带本次序号，
    // 否则 'kn-'+pid / 'sk-'+pid 撞 id，byId 互相覆盖、点节点详情串批次。
    const rp = ++replaySeq;
    stats.sandbox = !!meta.sandbox;
    if (meta.sandbox) badgesEl.innerHTML = `<span class="pipe-badge sandbox">沙箱</span>`;
    // 历史回放一次批量构建全部节点，收尾统一渲染一次（避免 N 次整棵 innerHTML 重建与同步 reflow）
    beginBatch();
    try {
    // 知识节点不在工具审计表里，由 meta.knowledge 单独带回来，
    // 保证刷新后的节点数与实时执行时一致（验收断言 10）。
    if (meta.knowledge && Object.keys(meta.knowledge).length) {
      const g = meta.knowledge;
      const total = Object.values(g).reduce((a, b) => a + (Number(b) || 0), 0);
      addNode({
        id: 'kn-' + pid + '-' + rp, kind: 'knowledge', name: '知识检索', state: 'done',
        statusText: `命中 ${total}`, turn: 0, args: g,
        result: Object.entries(g).map(([k, v]) => `${k}: ${v} 条`).join('\n'),
        duration: null, verdict: 'success',
      });
    }
    // ── v3.28 归并重放 ────────────────────────────────────────────────
    // 工具 / Skill / ask_user / 子智能体统一按**事件序号 seq** 排序后一次遍历。
    // 旧实现是「遍历工具 + Skill 末尾追加 + 子智能体按 turn 插」，三套口径拼在一起：
    // 只要 Skill 出现在两轮工具之间（实测子智能体里很常见），回放就会把它排到最后，
    // 与实时 DOM 逐节点比对不一致。后端已给每条记录打 seq，这里按 seq 归并即可。
    // 兼容：老快照没有 seq → 退回「工具原序 + Skill 收尾 + 子智能体按 turn」的旧口径。
    const items = [];
    const hasSeq = (calls || []).some(c => c.seq != null) ||
      (meta.skills || []).some(s => s.seq != null) ||
      (meta.sub_agents || []).some(s => s.seq != null);
    (calls || []).forEach((c, i) => items.push({
      ord: hasSeq ? (c.seq != null ? c.seq : 1e6 + i) : i, kind: 'call', data: c,
    }));
    (meta.skills || []).forEach((s, i) => items.push({
      // 无 seq 的老快照：排在所有工具之后（旧 flushSkills 口径），ask 之前
      ord: hasSeq ? (s.seq != null ? s.seq : 1e6 + i) : 1e5 + i, kind: 'skill', data: s, i,
    }));
    (meta.sub_agents || []).forEach((s, i) => items.push({
      ord: hasSeq ? (s.seq != null ? s.seq : 1e7 + i) : 1e6 + (s.turn || 0) * 100 + i,
      kind: 'sub', data: s,
    }));
    items.sort((a, b) => a.ord - b.ord);

    let lastTurn = null;
    items.forEach(it => {
      if (it.kind === 'skill') {
        const s = it.data;
        addNode({
          id: 'sk-' + pid + '-' + rp + '-' + it.i, kind: 'skill', name: s.name || 'Skill',
          state: 'done', statusText: s.phase || '已加载', turn: s.turn || 0,
          args: null, result: s.summary || '', duration: null, verdict: 'success',
        });
        return;
      }
      if (it.kind === 'sub') { addSubReplay(it.data); return; }
      const c = it.data;
      const turn = c.turn || 1;
      const sameCol = turn === lastTurn;
      lastTurn = turn;
      const name = c.name || c.tool_name;
      if (name === 'call_agent' && (meta.sub_agents || []).length) return;
      // ask_user 是「人工介入」而非工具：实时走 ask_user 事件出暂停卡、
      // 且不计入工具数。回放必须同口径，否则刷新后节点数与工具数都对不上。
      if (name === 'ask_user' || c.verdict === 'waiting_user') {
        const a = c.args || {};
        addNode({
          id: c.id || ('ask-' + cols.length), kind: 'ask', name: '需要你决定',
          state: 'plan', statusText: '已暂停', turn,
          args: { question: a.question, options: a.options },
          result: c.result || a.question || '', duration: null,
        }, { sameCol });
        return;
      }
      // interrupted = 只有 tool_call 没有 tool_result（子智能体跑满预算被截断）。
      // 实时口径是 done 帧把 active 收成「已结束」，回放必须同文案，
      // 否则刷新后凭空多出「失败」节点、失败计数也对不上。
      const cut = c.verdict === 'interrupted';
      const okv = !cut && (c.verdict || 'success') === 'success' && (c.ok === 1 || c.ok === true || c.ok == null);
      stats.tools++;
      if (cut) { /* 未落终态：既不计成功也不计失败，与实时一致 */ }
      else okv ? stats.ok++ : stats.fail++;
      addNode({
        id: c.id || c.call_id || ('rp-' + cols.length + '-' + stats.tools),
        kind: 'tool', name, state: cut ? 'done' : (okv ? 'done' : 'fail'),
        turn, args: c.args || {}, result: c.result || '',
        duration: cut ? null : c.duration_ms, verdict: c.verdict || 'success',
        statusText: cut ? '已结束' : (okv ? '已完成' : '失败'),
      }, { sameCol });
    });
    stats.turns = meta.turns || lastTurn || 0;
    // 与实时 done 帧同口径：用整轮墙钟耗时，不是各工具耗时之和
    // （实时读 ev.elapsed_ms；meta.latency_ms 就是它的落库值）。
    stats.elapsed = meta.elapsed_ms || meta.latency_ms || 0;
    stats.stopReason = meta.stop_reason || '';
    finished = true;
    renderDirty = true;
    } finally {
      endBatch();
    }
    // opts.collapsed 显式给了值（true/false）就以它为准，未给才默认收起。
    const wantCollapse = opts.collapsed === undefined ? true : !!opts.collapsed;
    if (wantCollapse) collapse();
  }

  /**
   * 子画布里的「第 N 次调用」分隔节点。
   * 同一智能体在一轮里被调多次 → 复用同一条泳道，只加一个灰色分隔，不新增画布。
   */
  function separator(label) {
    if (destroyed) return;
    addNode({
      id: 'sep-' + pid + '-' + (++idSeq), kind: 'batch', name: label || '下一次调用',
      state: 'done', statusText: '', args: null, result: null, duration: null,
    });
  }

  /** 一轮跑完：更新摘要并收起成一条（画布仍在，点开即看全过程） */
  function endRun() {
    if (destroyed) return;
    stopTick();
    finished = true;
    [...byId.values()].forEach(n => {
      if (n.state === 'active') { n.state = 'done'; n.statusText = '已结束'; }
    });
    // 子画布同步收尾：还在「执行中」的泳道落终态，避免永远转圈
    subs.forEach(rec => {
      if (rec.statusEl.textContent === '执行中') {
        rec.statusEl.textContent = '已结束'; rec.statusEl.className = 'pipe-sub-st';
      }
      try { rec.pipe.endRun(); } catch { /* 子画布已销毁 */ }
    });
    render();
    if (!isFs && opts.keepOpen !== true) collapse();
  }

  function destroy() {
    exitFullscreen(true);
    destroyed = true;
    stopTick();
    if (askModal) { try { askModal.close(); } catch { } askModal = null; }
    window.removeEventListener('pointermove', onPanMove);
    window.removeEventListener('pointerup', onPanUp);
    window.removeEventListener('pointercancel', onPanUp);
    if (ro) { try { ro.disconnect(); } catch { } ro = null; }
    // 子画布各自注册了 window 监听与 ResizeObserver，必须逐个销毁，否则切页泄漏
    subs.forEach(rec => { try { rec.pipe.destroy(); } catch { /* 已销毁 */ } });
    subs.clear(); callMap.clear();
    liveLines.clear();
    wrap.remove();
    byId.clear();
  }

  // 尺寸变化（窗口缩放 / 侧栏开合 / 字体加载）后重算连线，否则连线会错位
  if (typeof ResizeObserver !== 'undefined') {
    ro = new ResizeObserver(() => {
      if (destroyed || wrap.classList.contains('collapsed')) return;
      if (!userView) fit(); else drawLinks();
    });
    ro.observe(stage); ro.observe(track);
  }
  render();

  return {
    feed, replay, separator, endRun, collapse, expand, destroy, el: wrap,
    enterFullscreen, exitFullscreen,
    beginBatch, endBatch,
    get stats() { return { ...stats, finished }; },
    redraw: drawLinks, fit,
  };
}

export default mountPipeline;
