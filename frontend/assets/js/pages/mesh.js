/* ============================================================
   02 网格生成 · 完整闭环（对齐交互原型 v3.13.4）
   ------------------------------------------------------------
   页签：status 任务与状态 / part 分部件识别 / progress 进度 /
         result 产物与质量 / models 数据与模型（平台增强页签）
   与原型的关键差异（平台口径，全部接真实后端）：
   - 分部件不再前端硬编码：/mesh/parts/batch 单一数据源，会话持久化，刷新不丢
   - 4 个领域分割模型（M-SEG-MS/AIR/AERO/ROCKET）读真实模型库版本表
   - 逐数模人工判定 ok/bad/fixed，再点同值撤销；判 bad/fixed 才出标注入口
   - 标注走 Canvas（19 类部件标签）→ /mesh/parts/correct 真实回流 annotation_sample
   - 增量训练走 /mesh/parts/train：无样本 409、参数越界拦截、新版本真实登记
   - 建任务改 3 步向导（数模三选一 → 参数含 Ma/策略/外场四选项/半模 → 摘要+审批）
   - 产物按版本隔离（v1/v2…），报告按版本取，旧版可下载
   - 网格人工确认：闸门 8/8 通过 ≠ 人工满意；bad 必须选根因
     geometry → 回 02A 重新识别；params → 02 内调参重跑（rerun 产新版本）
   - 失败态接 /tasks/{id}/failure + 统一失败卡（≤4 个出路）
   ============================================================ */
import {
  get, post, patch, esc, toast, modal, confirmBox, state, onEvent, onCleanup,
  fmtTime, go, rerender, icon, mountListPagers, resetPager, defaultPath,
} from '../core.js';
import {
  wizard, graphEvidence, failureCardHTML, bindFailure,
  applyGates, confBar, spark, empty, mdToHtml,
} from '../ui.js';
import { STAGES, STAGE_KEYS, stageIdx, STRATEGY, FARFIELD, DOMAIN_COLOR, dc, domStyle, DEMO_DIR, GEO_CHOICES, fmtSize, num, chip, nowHM, stChip } from './mesh-common.js';
import { makeParts } from './mesh-parts.js';
import { openPartStudio, openGridStarDesktop } from './mesh-part-studio.js';

export default async function (q) {
  /* 兼容历史链接：旧页签名 tasks/parts/artifacts → 新页签名 */
  const ALIAS = { tasks: 'status', parts: 'part', artifacts: 'result' };
  const rawTab = ALIAS[q.tab] || q.tab || 'status';
  const active = ['status', 'part', 'progress', 'result', 'models'].includes(rawTab) ? rawTab : 'status';

  /* ---------- 拉取权威数据 ---------- */
  const [tasksD, partD, geo, flow, bases, jobs, dirs, trends, ann] = await Promise.all([
    get('/tasks?size=50').catch(() => ({ items: [], total: 0 })),
    get('/mesh/parts/batch').catch(() => null),
    get('/geometry/files').catch(() => ({ items: [], demo_dir: DEMO_DIR() })),
    get('/flow/context').catch(() => ({})),
    get('/models/base').catch(() => ({ items: [] })),
    get('/inference/jobs').catch(() => ({ items: [] })),
    get('/models/dirs').catch(() => ({ items: [] })),
    get('/training/trends').catch(() => ({ series: {} })),
    get('/annotations/mesh/samples').catch(() => ({ items: [] })),
  ]);
  const tasks = tasksD.items || [];
  state.tasks = tasks;
  const taskId = q.task || tasks[0]?.task_id || '';
  let detail = null, failure = null, versions = { items: [], current: '' };
  if (taskId) {
    detail = await get('/tasks/' + taskId).catch(() => null);
    if (detail?.status === 'failed') failure = await get(`/tasks/${taskId}/failure`).catch(() => null);
    versions = await get(`/tasks/${taskId}/versions`).catch(() => ({ items: [], current: '' }));
  }
  const corr = await get('/mesh/parts/corrections').catch(() => ({ items: [], pending_by_model: {}, total: 0, pending: 0 }));

  /* ---------- 页面态：权威字段来自后端，纯 UI 态本地 ---------- */
  const P = partD || { dir: DEMO_DIR(), selected: [], checked: [], files: [], models: [], round: 0,
    batch: { status: 'idle', done: 0, total: 0, accuracy: 0, batch_id: '' }, log: [],
    stats: { files: 0, visible_parts: 0, identified_files: 0, pending_files: 0, bad_files: 0, wrong_parts: 0, checked_files: 0, pending_samples: 0 },
    part_labels: [], confirmed: false };
  const D = {
    filter: ['all', 'running', 'queued', 'completed', 'failed'].includes(q.filter) ? q.filter : 'all',
    taskId, detail, failure, versions,
    resultVersion: q.version || versions.current || '',
    sseOn: true,
    part: P,
    corrections: corr.items || [],
    trainTarget: P.models?.[0]?.model_id || 'M-SEG-MS',
    train: { status: 'idle', runId: '', pct: 0, log: [] },
    verFocus: P.models?.[0]?.model_id || 'M-SEG-MS',
    sandbox: true,                       // 分部件识别模式：沙箱 / 真实 GridStar 分组
    reviewPending: false,                // 「不满意」已点但未选根因
    cleanFiles: (() => { try { return typeof flow.cleanFiles === 'string' ? JSON.parse(flow.cleanFiles) : (flow.cleanFiles || []); } catch { return []; } })(),
    cleanDir: flow.cleanDir || '',
    loopback: !!flow.loopback,
    loopReason: flow.loopReason || '',
  };

  /* ---------- 派生计算（原型 pVisible / pJudge / pPendingFiles 口径） ---------- */
  const pModels = () => D.part.models || [];
  const modelOf = id => pModels().find(m => m.model_id === id) || {};
  const selModels = () => pModels().filter(m => D.part.selected.includes(m.model_id));
  const filesOf = mid => (D.part.files || []).filter(f => f.model === mid);
  const checkedFiles = () => (D.part.files || []).filter(f => D.part.checked.includes(f.id) && D.part.selected.includes(f.model));
  const visibleParts = () => (D.part.files || []).flatMap(f => (f.parts || []).filter(p => D.part.selected.includes(p.model)));
  const judgeOf = f => f.judge || 'pending';
  const judgeLabel = f => ({ ok: '已判识别正确', bad: '已判识别有误', fixed: '已标注待训练' }[judgeOf(f)] || '待人工判定');
  const judgeCls = f => ({ ok: 'green', bad: 'red', fixed: 'blue' }[judgeOf(f)] || 'amber');
  const wrongOf = f => (f.parts || []).filter(p => D.part.selected.includes(p.model) && p.status === 'wrong').length;
  const stats = () => D.part.stats || {};
  const confirmBlocked = () => {
    const s = stats();
    if (!s.identified_files) return '尚未执行分部件识别';
    if (!s.visible_parts) return '当前所选领域模型下没有可见部件';
    if (s.wrong_parts) return `先标注 ${s.wrong_parts} 处错误部件`;
    if (s.bad_files) return `先标注人工判定有误的 ${s.bad_files} 个数模`;
    if (s.pending_files) return `请先人工确认 ${s.pending_files} 个数模的识别结果`;
    return '';
  };
  const totalPending = () => pModels().reduce((n, m) => n + (m.pending || 0), 0);
  const totalSamples = () => pModels().reduce((n, m) => n + (m.samples || 0), 0);
  const filteredTasks = () => D.filter === 'all' ? tasks : tasks.filter(t => t.status === D.filter);
  const review = () => D.detail?.review || { verdict: 'none', reason: '', root_cause: '', reviewer: '' };
  const curVersion = () => D.versions.items.find(v => v.version === D.resultVersion) || D.versions.items[0] || null;

  /* ---------- HTML 骨架 ---------- */
  const tabs = [['status', '任务与状态'], ['part', '分部件识别'], ['progress', '进度'],
    ['result', '产物与质量'], ['models', '数据与模型']];
  const html = `
  <div class="page-head">
    <div>
      <div class="page-kicker"><i></i>02 · 运行 · 网格生成</div>
      <h1 class="page-title">网格生成</h1>
      <p class="page-sub">分部件确认 → 建网格任务 → 8 阶段执行 → 质量闸门 → 人工采纳</p>
    </div>
    <div class="head-tags">
      <button class="btn primary lg" type="button" id="ms-new" data-gate="approve">＋ 新建网格任务</button>
    </div>
  </div>

  <!-- 与原型 02 对齐：页头 → 全站流程条（core.js 挂载）→ 页签 → 内容。
       页级 5 步闭环条与全站流程条重复，已并入「分部件识别」页签内部；
       回环警示条也移入该页签（仅存在回环时显示），页头公共区不再堆叠横条。 -->

  <div class="pf-tabs">${tabs.map(t =>
    `<div class="pf-tab ${active === t[0] ? 'active' : ''}" data-tab="${t[0]}">${t[1]}<span class="df-tab-badge" id="ms-badge-${t[0]}"></span></div>`).join('')}</div>

  <!-- ============ 分部件识别 ============ -->
  <div class="pf-pane ${active === 'part' ? 'active' : ''}" data-pane="part">
    <!-- 02 五步闭环（数模就绪→分部件→人工确认→网格执行→产物采纳）：
         属于分部件工作流自身的进度，放在本页签顶部，不再占用页头公共区域 -->
    <div class="df-loopback df2-loopback" id="ms-loopback" ${D.loopback ? '' : 'hidden'} style="margin:0 0 10px"></div>
    <div id="ms-upstream"></div>

    <!-- v3.22 页面精简：操作条提到最上方，主流程一眼看到「选目录 → 识别 → 确认」。
         领域模型勾选压成一行彩色标签；数模清单/识别模式/统计读数/训练与版本
         全部下沉到弹窗（点击才展开），页面只留主结论。 -->
    <section class="card">
      <div class="card-body tight">
        <div class="toolbar" style="align-items:flex-end">
          <label class="field" style="flex:1 1 320px;min-width:280px"><span>数模目录</span>
            <div class="flex" style="gap:6px"><input class="input" id="ms-dir" readonly value="${esc(D.part.dir)}" style="flex:1;min-width:0">
              <button class="btn small" type="button" id="ms-pick-dir">选择目录…</button></div></label>
          <span class="grow"></span>
          <button class="btn small" type="button" id="ms-settings-btn">识别设置 ⚙</button>
          <button class="btn small" type="button" id="ms-incr" data-gate="train">增量识别 ↻</button>
          <button class="btn primary lg" type="button" id="ms-run">开始分部件识别 →</button>
        </div>
        <div class="df-set-kinds mt8" id="ms-models" style="max-height:none"></div>
        <div class="mt6" id="ms-progress"></div>
      </div>
    </section>

    <section class="card mt10">
      <div class="card-head"><div><h2 class="card-title">分部件识别结果</h2></div>
        <div class="flex">
          <button class="btn small" type="button" id="ms-gs-focus" title="拉起或将本机 GridStar 主窗口切换到前台">唤起 GridStar ↗</button>
          <button class="btn small" type="button" id="ms-studio-open" title="前往「04B 小模型管理」训练与启停部件识别模型">小模型管理 ✦</button>
          <button class="btn small" type="button" id="ms-detail-open">识别详情 ⓘ</button>
          <button class="btn small" type="button" id="ms-train-open">训练与版本 ⚒</button>
        </div></div>
      <div class="card-body">
        <div class="df-hero" id="ms-hero"></div>
        <div class="df-type-summary mt10" id="ms-dom-summary"></div>
        <div class="toolbar mt10"><span id="ms-agg"></span><span class="grow"></span>
          <span class="chip amber" id="ms-result-chip" hidden>—</span></div>
        <div id="ms-results" class="mt8"></div>
        <div class="df-sticky-bar">
          <span class="note" id="ms-confirm-note">—</span><span class="grow"></span>
          <button class="btn small" type="button" id="ms-again">再识别一轮</button>
          <button class="btn primary lg" type="button" id="ms-confirm" data-gate="approve">确认分部件 → 进入网格</button>
        </div>
      </div>
    </section>

    <!-- 隐藏宿主：低频区块常驻 DOM（渲染函数照常写入），弹窗打开时整体搬入、关闭时搬回。
         这样既精简页面，又不动任何既有渲染函数与后端契约。 -->
    <div id="ms-hidden-host" hidden>
      <div id="ms-files-live">
        <div class="toolbar"><span class="chip gray" id="ms-file-chip">—</span>
          <span class="note">每个数模归属一个领域模型；可整批识别，也可单个数模识别</span></div>
        <div id="ms-files" class="mt8" style="display:grid;gap:6px"></div>
      </div>
      <div id="ms-mode-live">
        <label class="field"><span>识别模式</span>
          <select class="select" id="ms-mode"><option value="1">沙箱（按领域标准部件模拟）</option><option value="0">真实 GridStar 分组</option></select></label>
      </div>
      <div id="ms-stats-live">
        <div class="storage-path" id="ms-path"></div>
        <div class="stat-grid mt8" id="ms-stats"></div>
        <div class="gsh mt10">批次日志</div>
        <div class="evt-feed-v3 mt6" id="ms-log" style="max-height:180px"></div>
      </div>
      <div id="ms-train-live">
        <div class="df-loopbar" id="ms-loop" style="margin-top:0"></div>
        <div class="gsh mt10">样本库<span class="note">标注回流 → 样本 → 增量训练 → 新版本</span></div>
        <div class="table-scroll mt6" style="max-height:200px"><table class="table-v3" id="ms-sample-table"></table></div>
        <div class="toolbar mt10" style="align-items:flex-end">
          <label class="field" style="min-width:200px"><span>训练目标模型</span><select class="select" id="ms-train-model"></select></label>
          <label class="field" style="width:104px"><span>epochs（1–200）</span><input class="input" id="ms-tr-epochs" type="number" value="8"></label>
          <label class="field" style="width:110px"><span>lr（0–0.1]</span><input class="input" id="ms-tr-lr" type="number" step="0.0001" value="0.001"></label>
          <label class="field" style="width:110px"><span>batch（1–128）</span><input class="input" id="ms-tr-batch" type="number" value="8"></label>
          <span class="grow"></span>
          <button class="btn primary" type="button" id="ms-train-start" data-gate="train">一键增量再训练 →</button>
        </div>
        <div class="note mt6" id="ms-train-note">—</div>
        <div class="pbar thin mt6"><i id="ms-train-bar" style="width:0"></i></div>
        <div class="note mt6" id="ms-train-state">—</div>
        <div class="evt-feed-v3 mt6" id="ms-train-log" style="max-height:120px"></div>
        <div class="gsh mt10">回流明细<span class="note">真实 annotation_sample，domain=parts</span></div>
        <div class="table-scroll mt6" style="max-height:170px"><table class="table-v3" id="ms-anno-table"></table></div>
        <div class="gsh mt10">领域模型版本管理<span class="note" id="ms-ver-count">—</span></div>
        <label class="field mt6"><span>领域模型</span><select class="select" id="ms-ver-model"></select></label>
        <div class="table-scroll mt6" style="max-height:220px"><table class="table-v3" id="ms-version-table"></table></div>
        <div class="note-line mt8"><span class="ic">✦</span><span>回滚 = 启用入参指定的那个历史版本；同模型其余版本自动归档。切换版本只影响该领域的分部件识别。</span></div>
      </div>
      <span id="ms-sel-chip" hidden>—</span><span id="ms-loop-chip" hidden>—</span>
    </div>
  </div>

  <!-- ============ 任务与状态 ============ -->
  <div class="pf-pane ${active === 'status' ? 'active' : ''}" data-pane="status">
    <!-- 与原型 02 同口径：左窄任务列表（352px）+ 右宽任务详情（弹性），
         避免通用 pf-split 的「左宽右窄」在任务池页产生右侧大片空白 -->
    <div class="pf-split" style="grid-template-columns:minmax(280px,352px) minmax(0,1fr)">
      <section class="card">
        <div class="card-head"><div><h2 class="card-title">网格任务池</h2>
          <div class="card-sub">任务级摘要；点击进入详情，进度页看 SSE 直播</div></div>
          <span class="chip gray" id="ms-task-count">—</span></div>
        <div class="pool-toolbar-v3"><div class="pool-filter" id="ms-filter">
          ${[['all', '全部'], ['running', '运行'], ['queued', '排队'], ['completed', '完成'], ['failed', '失败']]
            .map(f => `<button type="button" class="${D.filter === f[0] ? 'on' : ''}" data-f="${f[0]}">${f[1]}</button>`).join('')}
        </div><span class="grow"></span><button class="btn tiny" type="button" id="ms-refresh">刷新</button></div>
        <div class="card-body flush" data-plist="ms-tasks" data-psize="10"><div class="table-scroll" style="max-height:520px"><table class="table-v3" id="ms-task-table"></table></div></div>
      </section>
      <div id="ms-detail"></div>
    </div>
  </div>

  <!-- ============ 进度 ============ -->
  <div class="pf-pane ${active === 'progress' ? 'active' : ''}" data-pane="progress">
    <section class="card">
      <div class="card-head"><div><h2 class="card-title">实时进度</h2>
        <div class="card-sub" id="ms-prog-sub">—</div></div>
        <div class="toolbar">
          <select class="select" id="ms-prog-task" style="max-width:280px"></select>
          <button class="btn small" type="button" id="ms-sse-toggle">暂停接收</button>
        </div></div>
      <div class="card-body" id="ms-prog-body"></div>
    </section>
    <div class="pf-grid g2 mt10">
      <section class="card"><div class="card-head"><div><h2 class="card-title">阶段时间轴</h2>
        <div class="card-sub">固定顺序：SEG → SURF → ANISO → VOL → SPACE</div></div></div>
        <div class="card-body"><div class="timeline" id="ms-timeline"></div></div></section>
      <section class="card"><div class="card-head"><div><h2 class="card-title">SSE 事件流</h2>
        <div class="card-sub">真实 domain_event，按任务 ID 过滤</div></div>
        <span class="chip teal" id="ms-evt-count">0 条</span></div>
        <div class="card-body tight"><div class="evt-feed-v3" id="ms-evt-feed" style="max-height:330px"></div></div></section>
    </div>
  </div>

  <!-- ============ 产物与质量 ============ -->
  <div class="pf-pane ${active === 'result' ? 'active' : ''}" data-pane="result">
    <div id="ms-result-body"></div>
  </div>

  <!-- ============ 数据与模型（平台增强） ============ -->
  <div class="pf-pane ${active === 'models' ? 'active' : ''}" data-pane="models">
    <div class="pf-grid g2">
      <section class="card"><div class="card-head"><div><h2 class="card-title">基础模型库</h2>
        <div class="card-sub">全部已登记模型与版本（含 11 类缺陷模型与 4 个领域分割模型）</div></div></div>
        <div class="card-body tight" id="ms-bases"></div></section>
      <section class="card"><div class="card-head"><div><h2 class="card-title">批量推理（先选模型文件夹）</h2>
        <div class="card-sub">真实轻量 softmax 基线；未安装 torch/ultralytics（非 YOLO）</div></div></div>
        <div class="card-body">
          <div class="form-grid-3">
            <label class="field span2"><span>模型所在文件夹</span><select class="select" id="ms-inf-model">
              ${(dirs.items || []).map(d => `<option value="${esc(d)}">${esc(d)}</option>`).join('') || '<option value="">暂无训练模型，请先训练</option>'}</select></label>
            <label class="field span2"><span>数据集目录</span><input class="input" id="ms-inf-dataset" value="${esc(defaultPath('datasets_dir', 'data/datasets/missile'))}"></label>
            <label class="field"><span>范围</span><select class="select" id="ms-inf-scope"><option>全部图片</option><option>当前子目录</option></select></label>
          </div>
          <div class="toolbar mt8"><button class="btn small primary" type="button" id="ms-inf-run" data-gate="train">开始批量推理</button>
            <button class="btn small" type="button" id="ms-demo-ds">生成演示数据集</button></div>
          <div class="note mt6" id="ms-inf-result">—</div>
          <div class="table-scroll mt8" style="max-height:190px"><table class="table-v3" id="ms-jobs"></table></div>
        </div></section>
      <section class="card"><div class="card-head"><div><h2 class="card-title">部件识别标注样本</h2>
        <div class="card-sub">parts 域数据集（标注工具为 GridStar）；与缺陷识别的 defect 数据集完全独立</div></div></div>
        <div class="card-body tight table-scroll" style="max-height:260px"><table class="table-v3" id="ms-ann"></table></div></section>
      <section class="card"><div class="card-head"><div><h2 class="card-title">精度趋势</h2>
        <div class="card-sub">来自 model_version，体现越用越准</div></div></div>
        <div class="card-body tight" id="ms-trends"></div></section>
    </div>
  </div>`;

  return {
    html,
    tab: active,
    async mount(root) {
      // 优先查当前页 root；对于被活体搬运到 #modals 的单 id 容器，回退 document.getElementById，
      // 防止弹窗打开期间训练进度/日志/版本等局部刷新静默失效。
      const $ = s => root.querySelector(s) || (typeof s === 'string' && s[0] === '#' && !/[\s>+~[,]/.test(s) ? document.getElementById(s.slice(1)) : null);
      const $$ = s => [...root.querySelectorAll(s)];
      const setHTML = (id, h) => { const el = $('#' + id); if (el) el.innerHTML = h; };
      const setText = (id, t) => { const el = $('#' + id); if (el) el.textContent = t; };
      const switchTab = key => { const b = root.querySelector(`[data-tab="${key}"]`); if (b) b.click(); };
      /* 局部重渲染：拉最新会话后重绘，不用 location.reload（会打断 SSE）。
         带单飞互斥与 SSE 防抖合并，避免 8 阶段 SSE 突发触发上百次并发 GET 风暴。 */
      let _reloading = false;
      let _reloadPending = false;
      let _reloadNeedList = false;
      let _reloadTimer = null;
      let _meshUnmounted = false;
      onCleanup(() => {
        _meshUnmounted = true;
        if (_reloadTimer) { clearTimeout(_reloadTimer); _reloadTimer = null; }
      });
      async function reloadTask(withList = true) {
        if (!D.taskId || _meshUnmounted) return;
        if (_reloading) {
          _reloadPending = true;
          if (withList) _reloadNeedList = true;
          return;
        }
        _reloading = true;
        const tid = D.taskId;
        try {
          const [detail, versions, t] = await Promise.all([
            get('/tasks/' + encodeURIComponent(tid)),
            get(`/tasks/${encodeURIComponent(tid)}/versions`).catch(() => ({ items: [], current: '' })),
            withList ? get('/tasks?size=50').catch(() => null) : Promise.resolve(null),
          ]);
          if (_meshUnmounted || D.taskId !== tid) return;
          D.detail = detail;
          D.versions = versions;
          if (!D.resultVersion || !D.versions.items.some(v => v.version === D.resultVersion)) D.resultVersion = D.versions.current;
          D.failure = D.detail.status === 'failed'
            ? await get(`/tasks/${encodeURIComponent(tid)}/failure`).catch(() => null)
            : null;
          if (_meshUnmounted || D.taskId !== tid) return;
          if (t) { tasks.length = 0; tasks.push(...(t.items || [])); state.tasks = tasks; }
          else {
            const idx = tasks.findIndex(x => x.task_id === tid);
            if (idx >= 0) tasks[idx] = { ...tasks[idx], status: detail.status, progress: detail.progress, updated_at: detail.updated_at };
          }
          renderTasks(); renderDetail(); renderProgress(); renderResult(); renderBadges();
        } catch (e) { /* 任务可能已被清理，静默 */ }
        finally {
          _reloading = false;
          if (_reloadPending && !_meshUnmounted) {
            const needList = _reloadNeedList;
            _reloadPending = false;
            _reloadNeedList = false;
            reloadTask(needList);
          }
        }
      }
      function scheduleReloadTask(immediate = false, withList = false) {
        if (_meshUnmounted || !D.taskId) return;
        if (withList) _reloadNeedList = true;
        if (immediate) {
          if (_reloadTimer) { clearTimeout(_reloadTimer); _reloadTimer = null; }
          const needList = _reloadNeedList || withList;
          _reloadNeedList = false;
          reloadTask(needList);
          return;
        }
        if (_reloadTimer) return;
        _reloadTimer = setTimeout(() => {
          _reloadTimer = null;
          const needList = _reloadNeedList;
          _reloadNeedList = false;
          reloadTask(needList);
        }, 250);
      }

      /* ================= 顶部流程条 / 回环 ================= */
      function renderLoopbar() {
        const s = stats();
        const steps = [
          { n: 1, t: '数模就绪', d: D.cleanFiles.length ? `${D.cleanFiles.length} 个干净数模` : (D.part.dir ? '目录已选' : '待导入'), cls: D.cleanFiles.length || D.part.dir ? 'done' : '' },
          { n: 2, t: '分部件识别', d: s.identified_files ? `${s.identified_files} 数模 / ${s.visible_parts} 部件` : '待识别', cls: s.identified_files ? 'done' : 'on' },
          { n: 3, t: '人工确认', d: D.part.confirmed ? '已确认' : `待确认 ${s.pending_files}`, cls: D.part.confirmed ? 'done' : s.identified_files ? 'on' : '' },
          { n: 4, t: '网格执行', d: D.detail ? `${D.detail.status} · ${Math.round(D.detail.progress || 0)}%` : '未提交任务', cls: D.detail?.status === 'completed' ? 'done' : D.detail ? 'on' : '' },
          { n: 5, t: '产物采纳', d: review().verdict === 'good' ? '人工已确认' : review().verdict === 'bad' ? '人工不满意' : '待人工确认', cls: review().verdict === 'good' ? 'done' : review().verdict === 'bad' ? 'fail' : '' },
        ];
        setHTML('ms-loopbar', steps.map((x, i) =>
          `${i ? '<span class="pt-arw">→</span>' : ''}<div class="df-lstep ${x.cls}"><span class="n">${x.n}</span><div><b>${esc(x.t)}</b><em>${esc(x.d)}</em></div></div>`).join(''));
        const lb = $('#ms-loopback');
        if (lb) {
          lb.hidden = !D.loopback;
          if (D.loopback) lb.innerHTML = `${icon('alert', 14)}<div><b>来自 02 网格的回环</b>：${esc(D.loopReason || '人工判定几何仍有缺陷')}
            <div class="note">请回 02A 重新识别与处理，产出新的干净数模后再回到本页。</div></div>
            <button class="btn small primary" type="button" id="ms-back-defect">回 02A 脏几何处理 →</button>`;
          const b = $('#ms-back-defect'); if (b) b.onclick = () => go('defect', { tab: 'ident', loopback: '1' });
        }
      }

      function renderBadges() {
        const s = stats();
        setText('ms-badge-status', tasks.length ? `${tasks.length} 个` : '');
        setText('ms-badge-part', s.identified_files ? `${s.visible_parts} 部件${s.pending_files ? ' · 待确认 ' + s.pending_files : ''}` : '');
        setText('ms-badge-progress', D.detail?.status === 'running' ? 'SSE' : '');
        setText('ms-badge-result', review().verdict === 'good' ? '已采纳' : review().verdict === 'bad' ? '不满意' : '');
        const rb = $('#ms-badge-result');
        if (rb) rb.dataset.verdict = review().verdict || '';
      }

      /* ================= 分部件 part 簇（v3.47 抽至 mesh-parts.js makeParts 工厂） =================
         ctx 名与原 mount/页面闭包变量同名 → 簇内函数体逐字搬移零改动。
         依赖单向：part → {renderLoopbar, renderBadges}（共享，留编排器），无环。
         返回 9 个被尾部接线/SSE/初始渲染调用的方法。 */
      const parts = makeParts({
        $, $$, setHTML, setText, root, D, geo,
        pModels, modelOf, selModels, filesOf, checkedFiles,
        judgeOf, judgeLabel, judgeCls, wrongOf, stats,
        confirmBlocked, totalPending, totalSamples,
        renderLoopbar, renderBadges,
      });


      /* ================= 任务与状态 ================= */
      function renderTasks() {
        const list = filteredTasks();
        setText('ms-task-count', `${list.length} / ${tasks.length} 个`);
        $$('#ms-filter button').forEach(b => b.classList.toggle('on', b.dataset.f === D.filter));
        setHTML('ms-task-table', '<thead><tr><th>任务</th><th>状态</th><th>阶段</th><th>进度</th><th>更新</th></tr></thead><tbody>' +
          (list.map(t => `<tr class="${t.task_id === D.taskId ? 'on' : ''}">
            <td><a href="#/mesh?task=${esc(t.task_id)}" data-ms-open="${esc(t.task_id)}" class="mono">${esc(t.task_id)}</a>
              <div class="note">${esc(t.title)}</div></td>
            <td>${stChip(t.status)}${t.approval === 'pending' ? ' ' + chip('待确认', 'amber') : ''}
              <div style="margin-top:3px"><span class="prio ${esc(t.priority)}">${esc(t.priority)}</span></div></td>
            <td class="note">${esc(STAGES[stageIdx(t.stage)]?.name || (t.stage === 'done' ? '全部完成' : t.stage || '—'))}</td>
            <td style="width:110px"><div class="pbar thin"><i style="width:${Number(t.progress || 0)}%"></i></div>
              <span class="mono tiny">${Math.round(Number(t.progress || 0))}%</span></td>
            <td class="mono tiny">${esc(fmtTime(t.updated_at))}</td></tr>`).join('')
            || `<tr><td colspan="5">${empty('该筛选下暂无任务', '<button class="btn tiny primary" type="button" id="ms-empty-new">新建网格任务</button>')}</td></tr>`) + '</tbody>');
        $$('[data-ms-open]').forEach(a => a.onclick = e => { e.preventDefault(); openTask(a.dataset.msOpen); });
        const en = $('#ms-empty-new'); if (en) en.onclick = () => openWizard();
        /* v3.19 任务表分页：重绘后重新接管（筛选变化在调用处 resetPager） */
        mountListPagers(root);
      }
      function openTask(tid, tab) {
        D.taskId = tid;
        const nq = { task: tid, tab: tab || active };
        history.replaceState(null, '', '#/mesh?' + new URLSearchParams(nq).toString());
        reloadTask();
      }

      function renderDetail() {
        const d = D.detail;
        if (!d) { setHTML('ms-detail', `<section class="card"><div class="card-body">${empty('选择左侧任务查看详情')}</div></section>`); return; }
        const p = d.params || {};
        const gates = d.quality_rows || [];
        const passed = gates.filter(g => g.pass).length;
        setHTML('ms-detail', `<section class="card">
          <div class="card-head"><div><h2 class="card-title">${esc(d.title)}</h2>
            <div class="card-sub mono">${esc(d.task_id)} · ${esc(d.project_id)}</div></div>${stChip(d.status)}</div>
          <div class="card-body">
            <div class="kv-list">
              <div class="k">优先级</div><div class="v"><span class="prio ${esc(d.priority)}">${esc(d.priority)}</span></div>
              <div class="k">负责人</div><div class="v">${esc(d.owner)}</div>
              <div class="k">执行模式</div><div class="v">${p.sandbox ? chip('沙箱（真实工具未执行）', 'amber') : chip('GridStar MCP', 'teal')}</div>
              <div class="k">网格策略</div><div class="v">${esc(p.strategy_label || '—')} · Ma ${esc(p.mach ?? '—')}</div>
              <div class="k">数模</div><div class="v mono" style="word-break:break-all">${esc(d.model_path || '—')}</div>
              <div class="k">产物版本</div><div class="v mono">${esc(d.current_version || '—')}${d.versions?.length > 1 ? ` （共 ${d.versions.length} 版）` : ''}</div>
            </div>
            ${D.failure ? '<div class="mt10">' + failureCardHTML(D.failure, d.task_id) + '</div>' : ''}
            <div class="pf-dag mt10">${(d.stages || []).map(s => `<div class="pf-node ${esc(s.status)}">
              <span class="nn">${s.seq}. ${esc(s.name)}</span><span class="na">${esc(s.agent || '')}</span>
              <div class="note" style="margin-top:3px">${s.duration_ms ? Math.round(s.duration_ms) + 'ms' : ''}</div></div>`).join('')}</div>
            <div class="soft-divider"></div>
            <div class="card-sub" style="margin-bottom:6px">阶段时间轴（工具与摘要）</div>
            <div class="table-scroll" style="max-height:230px"><table class="table-v3">
              <thead><tr><th>阶段</th><th>工具</th><th>状态</th><th>耗时</th><th>摘要</th></tr></thead><tbody>
              ${(d.stages || []).map(s => `<tr><td>${esc(s.name)}</td><td class="mono tiny">${esc(s.tools || '')}</td>
                <td>${stChip(s.status === 'success' ? 'completed' : s.status)}</td><td class="num">${s.duration_ms || 0}ms</td>
                <td class="note">${esc(s.summary || '')}</td></tr>`).join('')}</tbody></table></div>
            ${gates.length ? `<div class="soft-divider"></div>
              <div class="toolbar" style="margin-bottom:6px"><b style="font-size:12px">质量闸门</b>
                ${chip(`${passed}/${gates.length} 通过`, passed === gates.length ? 'green' : 'red')}</div>
              <div class="table-scroll" style="max-height:200px"><table class="table-v3">
                <thead><tr><th>闸门</th><th>期望</th><th>实际</th><th>结果</th></tr></thead><tbody>
                ${gates.map(g => `<tr><td>${esc(g.gate)}</td><td class="note">${esc(g.expect)}</td>
                  <td class="mono">${esc(g.actual ?? '—')}</td>
                  <td>${g.pass ? chip(g.warning ? '通过（警告）' : '通过', g.warning ? 'amber' : 'green') : chip('未过', 'red')}</td></tr>`).join('')}
              </tbody></table></div>` : ''}
            <div class="toolbar mt10">
              ${d.approval === 'pending' && d.status === 'draft' ? `<button class="btn small primary" type="button" id="ms-approve" data-gate="approve">人工确认并入队</button>` : ''}
              ${d.status === 'failed' ? `<button class="btn small primary" type="button" id="ms-retry">从失败阶段重试</button>
                <button class="btn small" type="button" id="ms-adjust">调参重试</button>` : ''}
              ${['completed', 'cancelled'].includes(d.status) ? `<button class="btn small" type="button" id="ms-rerun">调参重跑（产新版本）</button>` : ''}
              ${['queued', 'running', 'draft'].includes(d.status) ? `<button class="btn small" type="button" id="ms-cancel">取消任务</button>` : ''}
              <span class="grow"></span>
              <button class="btn small" type="button" id="ms-go-progress">看进度</button>
              <button class="btn small" type="button" id="ms-go-result">产物与质量</button>
            </div>
          </div></section>`);

        const on = (id, fn) => { const b = $('#' + id); if (b) b.onclick = fn; };
        on('ms-approve', async () => {
          try { await post(`/tasks/${d.task_id}/approve`, {}); toast('任务已确认入队', 'ok'); await reloadTask(); }
          catch (e) { toast(esc(e.message), 'err'); }
        });
        on('ms-retry', async () => {
          try { const r = await post(`/tasks/${d.task_id}/retry`, { mode: 'resume' }); toast(`已从 ${r.from_stage} 阶段重派（第 ${r.attempt}/${r.max} 次）`, 'ok'); await reloadTask(); }
          catch (e) { toast(esc(e.message), 'err'); }
        });
        on('ms-adjust', () => openAdjust(d, 'retry'));
        on('ms-rerun', () => openAdjust(d, 'rerun'));
        on('ms-cancel', async () => {
          if (!await confirmBox('取消任务', '任务将停止推进，已生成产物保留。确认取消？')) return;
          try { await post(`/tasks/${d.task_id}/cancel`, {}); toast('任务已取消', ''); await reloadTask(); }
          catch (e) { toast(esc(e.message), 'err'); }
        });
        on('ms-go-progress', () => { switchTab('progress'); renderProgress(); });
        on('ms-go-result', () => { switchTab('result'); renderResult(); });
        /* 失败卡的「按建议调参重试」必须真的给调参机会：
           直接 post retry{mode:'resume'} 会用原参数重派，必然再次撞同一闸门，
           与按钮文案（调参）不符。这里统一打开调参弹窗，由用户改参数后提交。 */
        if (D.failure) bindFailure($('#ms-detail'), {
          onRetry: async tid => {
            const dd = tid === d.task_id ? d : await get('/tasks/' + tid);
            openAdjust(dd, 'retry');
          },
          onReload: reloadTask,
        });
        applyGates($('#ms-detail'));
      }

      /* ---------- 调参弹窗（retry / rerun 共用） ---------- */
      function openAdjust(d, mode) {
        const p = d.params || {};
        const title = mode === 'rerun' ? '调参重跑（全阶段，产出新产物版本）' : '调参后从失败阶段重试';
        const m = modal(`<h3>${esc(title)}</h3>
          <div class="note" style="margin-bottom:10px">${mode === 'rerun'
            ? '旧版本产物保留可回看；重跑后需重新人工确认。参数越界会在提交前被拦截。'
            : '只重跑失败阶段及其后续；自动重试上限 3 次，耗尽后转人工。'}</div>
          <div class="form-grid-3">
            <label class="field"><span>网格策略</span><select class="select" id="aj-strategy">
              ${STRATEGY.map(s => `<option value="${s.key}" ${p.strategy === s.key ? 'selected' : ''}>${esc(s.label)}</option>`).join('')}</select></label>
            <label class="field"><span>外场形状</span><select class="select" id="aj-far">
              ${FARFIELD.map(f => `<option value="${f.key}" ${p.farfield_shape === f.key ? 'selected' : ''}>${esc(f.label)}</option>`).join('')}</select></label>
            <label class="field"><span>目标尺寸</span><input class="input" id="aj-target" type="number" step="0.001" value="${esc(p.target_size ?? 0.05)}"></label>
            <label class="field"><span>最小尺寸</span><input class="input" id="aj-min" type="number" step="0.001" value="${esc(p.min_size ?? 0.005)}"></label>
            <label class="field"><span>空间层数（1–500）</span><input class="input" id="aj-layers" type="number" value="${esc(p.space_layers ?? 60)}"></label>
            <label class="field"><span>增长率（1.0–3.0）</span><input class="input" id="aj-growth" type="number" step="0.01" value="${esc(p.growth_rate ?? 1.2)}"></label>
            <label class="field"><span>首层 y+（0.01–300）</span><input class="input" id="aj-yplus" type="number" step="0.1" value="${esc(p.first_layer_yplus ?? 1.0)}"></label>
            <label class="field"><span>马赫数 Ma（0–30）</span><input class="input" id="aj-ma" type="number" step="0.1" value="${esc(p.mach ?? 6.0)}"></label>
            <label class="field span2"><span>沙箱失败注入（回归用，留空为正常）</span><select class="select" id="aj-fail">
              <option value="">不注入</option><option value="watertight" ${p.sandbox_fail === 'watertight' ? 'selected' : ''}>水密自由边失败</option>
              <option value="quality" ${p.sandbox_fail === 'quality' ? 'selected' : ''}>质量闸门失败</option></select></label>
          </div>
          <div class="note mt8" id="aj-err"></div>
          <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button>
            <button class="btn primary" id="aj-ok">${mode === 'rerun' ? '提交重跑' : '提交重试'}</button></div>`, { wide: true });
        m.el.querySelector('[data-x]').onclick = m.close;
        m.el.querySelector('#aj-ok').onclick = async () => {
          const g = id => m.el.querySelector('#' + id).value;
          const params = { strategy: g('aj-strategy'), farfield_shape: g('aj-far'),
            target_size: +g('aj-target'), min_size: +g('aj-min'), space_layers: +g('aj-layers'),
            growth_rate: +g('aj-growth'), first_layer_yplus: +g('aj-yplus'), mach: +g('aj-ma'),
            sandbox_fail: g('aj-fail') };
          try {
            const r = await post(`/tasks/${d.task_id}/${mode}`, { params, mode: 'resume' });
            m.close();
            toast(mode === 'rerun' ? `已提交重跑，将产出 ${r.next_version}` : `已从 ${r.from_stage} 重派（第 ${r.attempt}/${r.max} 次）`, 'ok');
            D.resultVersion = '';
            await reloadTask();
          } catch (e) {
            const det = Array.isArray(e.detail) ? e.detail.map(x => `${x.field}：${x.message}`).join('；') : '';
            m.el.querySelector('#aj-err').innerHTML = `<span style="color:var(--danger,#b42318)">${esc(e.message)}${det ? ' · ' + esc(det) : ''}</span>`;
          }
        };
      }

      /* ================= 进度 ================= */
      function renderProgress() {
        const d = D.detail;
        const sel = $('#ms-prog-task');
        if (sel) {
          sel.innerHTML = tasks.map(t => `<option value="${esc(t.task_id)}" ${t.task_id === D.taskId ? 'selected' : ''}>${esc(t.task_id)} · ${esc(t.title)}</option>`).join('')
            || '<option value="">暂无任务</option>';
          sel.onchange = () => openTask(sel.value, 'progress');
        }
        const tg = $('#ms-sse-toggle');
        if (tg) { tg.textContent = D.sseOn ? '暂停接收' : '恢复接收'; tg.onclick = () => { D.sseOn = !D.sseOn; renderProgress(); toast(D.sseOn ? '已恢复 SSE 接收' : '已暂停 SSE 接收（后端仍在推进）', ''); }; }
        if (!d) { setHTML('ms-prog-body', empty('暂无任务：请先新建网格任务')); setHTML('ms-timeline', ''); setText('ms-prog-sub', '—'); return; }
        setText('ms-prog-sub', `${d.task_id} · ${d.title}`);
        const idx = stageIdx(d.stage);
        const pctv = Math.round(Number(d.progress || 0));
        const cur = STAGES[idx];
        const p = d.params || {};
        setHTML('ms-prog-body', `
          <div class="flex between" style="margin-bottom:6px"><span class="chip blue">${esc(cur?.agent || 'OrchestratorAgent')}</span>
            <span class="note">执行位 · 架构归属见 03 编排</span></div>
          <div class="progress-hero">
            <div class="ring" style="--p:${pctv}"><div class="pc">${pctv}%<small>总进度</small></div></div>
            <div class="ph-main"><div class="pt">${stChip(d.status)}<span class="prio ${esc(d.priority)}">${esc(d.priority)}</span>
              ${chip(p.strategy_label || '—', 'gray')}${p.sandbox ? chip('沙箱', 'amber') : ''}</div>
              <div class="ps">${esc(cur ? `${cur.name} · ${cur.tech}` : d.status === 'completed' ? '全部阶段完成' : '等待队列')}</div>
              <div class="pbar"><i style="width:${pctv}%"></i></div>
              <div class="flex between mt6"><span class="note">${d.status === 'running' ? '预计剩余 ' + esc(d.eta || '—')
                : d.status === 'completed' ? '全部阶段完成' : d.status === 'failed' ? '已停止，可重试' : '等待队列'}</span>
                <span class="mono tiny">${esc(d.task_id)} · ${esc(d.owner)}</span></div></div></div>
          ${D.failure ? '<div class="mt10">' + failureCardHTML(D.failure, d.task_id) + '</div>' : ''}
          <div class="stat-grid mt12">
            <div class="stat-tile"><div class="st-k">整体进度</div><div class="st-v" style="font-size:20px">${pctv}<small>%</small></div><div class="st-s">SSE 增量推送</div></div>
            <div class="stat-tile blue"><div class="st-k">当前阶段</div><div class="st-v" style="font-size:16px">${esc(cur?.name || '完成')}</div><div class="st-s">${esc((cur?.tech || 'CGNS').split(' ')[0])}</div></div>
            <div class="stat-tile ${d.attempt ? 'amber' : ''}"><div class="st-k">失败重试</div><div class="st-v" style="font-size:20px">${d.attempt || 0}<small>/3</small></div><div class="st-s">${d.status === 'failed' ? '可重试' : '暂无失败'}</div></div>
            <div class="stat-tile teal"><div class="st-k">网格规模</div><div class="st-v" style="font-size:18px">${esc(d.cells || '—')}</div><div class="st-s">${d.status === 'completed' ? 'CGNS 已导出' : '估算值'}</div></div>
          </div>
          <div class="soft-divider"></div>
          <div class="note-line"><span class="ic">✦</span><span>进度由 SSE 推送；阶段顺序固定为 <b>ImportCADFile → DealWatertight → ProcessWithServer → 表面网格 → 各向异性 → UGBlockCreate → UGUGSp → ExamineBlock/ExamineDomain → CGNS</b>。失败按 <b>WATERTIGHT_FREE_EDGE / MESH_QUALITY_GATE / SERVICE_UNAVAILABLE</b> 分类展示。</span></div>`);
        if (D.failure) bindFailure($('#ms-prog-body'), { onRetry: tid => post(`/tasks/${tid}/retry`, { mode: 'resume' }), onReload: reloadTask });

        setHTML('ms-timeline', STAGES.map((s, i) => {
          const row = (d.stages || []).find(x => x.stage_key === s.key);
          const st = row?.status;
          const cls = st === 'success' ? 'done' : st === 'failed' ? 'err' : st === 'running' ? 'on' : st === 'skipped' ? 'done' : '';
          const label = st === 'success' ? '完成' : st === 'failed' ? '失败' : st === 'running' ? '进行中' : st === 'skipped' ? '跳过（上游已完成）' : '等待';
          return `<div class="tl-item ${cls}"><div class="tt">${esc(s.name)}<span class="tm">${esc(label)}${row?.duration_ms ? ' · ' + row.duration_ms + 'ms' : ''}</span></div>
            <div class="td">${esc(s.tech)} · ${esc(s.d)}${s.key === 'watertight' && D.cleanFiles.length ? ' · 已由上游完成（仍校验）' : ''}
            ${row?.summary ? '<br>' + esc(row.summary) : ''}</div></div>`;
        }).join(''));
        renderEvents();
        /* 进度页也渲染了失败卡，必须同样绑定动作，否则这里的 4 个出路按钮是死的。
           与任务详情页共用 openAdjust，保证「调参重试」语义一致。 */
        if (D.failure) {
          const host = $('#ms-prog-body') || root;
          bindFailure(host, {
            onRetry: async tid => {
              const dd = tid === D.detail?.task_id ? D.detail : await get('/tasks/' + tid);
              openAdjust(dd, 'retry');
            },
            onReload: reloadTask,
          });
        }
      }

      const evtList = [];
      function pushEvent(ev) {
        if (!D.sseOn) return;
        if (ev.correlation_id !== D.taskId) return;
        if (evtList.some(x => x.seq === ev.seq)) return;
        evtList.unshift(ev);
        while (evtList.length > 60) evtList.pop();
        renderEvents();
        // 阶段/任务事件到达时防抖合并刷新详情与进度；终态立即全量刷新
        if (/^task\.(completed|failed)$/.test(ev.event_type)) scheduleReloadTask(true, true);
        else if (/^task\.(stage|progress|gate)/.test(ev.event_type)) scheduleReloadTask(false, false);
      }
      function renderEvents() {
        const p = ev => ev.payload || {};
        setHTML('ms-evt-feed', evtList.map(ev => {
          const pay = p(ev);
          const ty = ev.event_type.includes('failed') ? 'error' : ev.event_type.includes('artifact') ? 'artifact'
            : ev.event_type.includes('gate') ? 'metric' : ev.event_type.includes('progress') ? 'progress' : 'task';
          const msg = pay.summary || pay.message || (pay.error && pay.error.message)
            || (pay.stage ? `${pay.stage}${pay.progress != null ? ' · ' + pay.progress + '%' : ''}` : '')
            || ev.event_type;
          return `<div class="evt"><span class="t">${esc((ev.occurred_at || '').slice(11,19) || '')}</span>
            <span class="ty ${ty}">#${ev.seq} ${esc(ev.event_type)}</span><span class="m">${esc(msg)}</span></div>`;
        }).join('') || '<div class="note" style="padding:8px">暂无该任务的事件；任务推进时会实时出现。</div>');
        setText('ms-evt-count', evtList.length + ' 条');
      }

      /* ================= 产物与质量 ================= */
      function renderResult() {
        const d = D.detail;
        if (!d) { setHTML('ms-result-body', `<section class="card"><div class="card-body">${empty('请先在「任务与状态」选择一个任务')}</div></section>`); return; }
        const vs = D.versions.items || [];
        const cv = curVersion();
        const ver = cv?.version || '';
        const p = d.params || {};
        const gates = d.quality_rows || [];
        const passed = gates.filter(g => g.pass).length;
        const rv = review();
        const rvChip = rv.verdict === 'good' ? chip('人工已确认：好', 'green') : rv.verdict === 'bad' ? chip('人工不满意', 'red') : chip('未确认', 'amber');
        const rvNote = rv.verdict === 'good' ? `已采纳：产物标记人工已确认（${rv.reviewer || '—'}），经验已沉淀到记忆台账`
          : rv.verdict === 'bad' ? `不满意（${rv.root_cause === 'geometry' ? '几何仍有缺陷' : '参数/阶段问题'}）：${rv.reason || ''}`
          : '闸门通过 ≠ 人工满意：请人工判定网格是否可用';
        const files = cv?.files || [];
        const dl = name => `/api/v1/tasks/${d.task_id}/artifacts/${encodeURIComponent(name)}${ver ? '?version=' + encodeURIComponent(ver) : ''}`;

        setHTML('ms-result-body', `
          <section class="card">
            <div class="card-head"><div><h2 class="card-title">产物与质量 · ${esc(d.task_id)}</h2>
              <div class="card-sub">产物按版本隔离；报告与质量明细绑定任务 ID 与阶段参数</div></div>
              <div class="toolbar">
                <select class="select" id="ms-ver-sel" style="max-width:230px">
                  ${vs.map(v => `<option value="${esc(v.version)}" ${v.version === ver ? 'selected' : ''}>${esc(v.version)}${v.current ? '（最新）' : ''} · ${esc(v.cells || '—')} · ${v.gates_passed}/${v.gates_total}</option>`).join('')
                    || '<option value="">暂无产物版本</option>'}</select>
                ${chip(`${passed}/${gates.length || 8} 通过`, gates.length && passed === gates.length ? 'green' : 'amber')}
              </div></div>
            <div class="card-body">
              ${d.status !== 'completed' ? `<div class="banner ${d.status === 'failed' ? 'red' : 'blue'}">${icon('alert', 14)}
                <div>任务当前状态 <b>${esc(d.status)}</b>，尚未产出可确认的网格产物。${d.status === 'failed' ? '请在「任务与状态」按失败卡处理。' : '请等待 8 阶段完成。'}</div></div>` : ''}
              ${cv?.sandbox ? `<div class="banner mt8">${icon('alert', 14)}<div><b>沙箱产物</b>：未调用真实 GridStar 工具，网格文件为占位文本，<b>不可用于计算</b>。</div></div>` : ''}
              <div class="pf-grid g2 mt10">
                <div>
                  <div class="card-sub" style="margin-bottom:6px">产物摘要</div>
                  <div class="kv-list">
                    <div class="k">人工确认</div><div class="v">${rvChip}</div>
                    <div class="k">任务</div><div class="v mono">${esc(d.task_id)}</div>
                    <div class="k">状态</div><div class="v">${stChip(d.status)}</div>
                    <div class="k">产物版本</div><div class="v mono">${esc(ver || '—')}${cv ? ` · 第 ${cv.attempt} 次运行` : ''}</div>
                    <div class="k">数模</div><div class="v mono" style="word-break:break-all">${esc(d.model_path || '—')}</div>
                    <div class="k">单位 / 角度</div><div class="v">${esc(p.unit || 'mm')} · ${esc(p.import_angle ?? '—')}°</div>
                    <div class="k">网格策略</div><div class="v">${esc(p.strategy_label || '—')}</div>
                    <div class="k">算例</div><div class="v">Ma ${esc(p.mach ?? '—')} · Re ${esc(p.reynolds ?? '—')}</div>
                    <div class="k">单元数</div><div class="v mono">${esc(cv?.cells || d.cells || '—')}</div>
                    <div class="k">空间网格</div><div class="v mono">${esc(p.space_layers ?? '—')} 层 · ${esc(p.growth_rate ?? '—')} · y+ ${esc(p.first_layer_yplus ?? '—')}</div>
                    <div class="k">外场</div><div class="v">${esc(FARFIELD.find(f => f.key === p.farfield_shape)?.label || '—')}</div>
                  </div>
                  <div class="soft-divider"></div>
                  <div class="card-sub" style="margin-bottom:6px">产物文件（${esc(ver || '当前')}）</div>
                  ${files.length ? files.map(f => `<div class="list-row"><div class="l">
                    <div class="t mono">${esc(f.name)}</div><div class="d">${esc(f.kind || '文件')} · ${fmtSize(f.size)}</div></div>
                    <a class="btn tiny" href="${dl(f.name)}">下载</a></div>`).join('')
                    : empty('该版本下暂无产物文件')}
                </div>
                <div>
                  <div class="card-sub" style="margin-bottom:6px">质量闸门（${gates.length || 8} 项）</div>
                  <div class="table-scroll" style="max-height:300px"><table class="table-v3">
                    <thead><tr><th>检查项</th><th>实测</th><th>判定依据</th><th>结论</th></tr></thead><tbody>
                    ${gates.map(g => `<tr><td><b>${esc(g.gate)}</b></td><td class="mono">${esc(g.actual ?? '—')}</td>
                      <td class="note" style="font-size:9.6px">${esc(g.metric)} ${esc(g.expect)}</td>
                      <td>${g.pass ? chip(g.warning ? '通过（警告）' : '通过', g.warning ? 'amber' : 'green') : chip('未过', 'red')}</td></tr>`).join('')
                      || '<tr><td colspan="4" class="note">质量闸门尚未生成</td></tr>'}</tbody></table></div>
                  <div class="soft-divider"></div>
                  <div class="card-sub" style="margin-bottom:6px">可追溯链路</div>
                  <div class="mini-list">
                    <div class="mi"><span class="k">任务</span><span class="v mono">${esc(d.task_id)}</span></div>
                    <div class="mi"><span class="k">CAD</span><span class="v">ImportCADFile · ${esc(p.import_angle ?? '—')}° / ${esc(p.unit || 'mm')}</span></div>
                    <div class="mi"><span class="k">水密</span><span class="v">DealWatertight · 自由边 ${esc(gates.find(g => g.metric === 'free_edge_count')?.actual ?? '—')}</span></div>
                    <div class="mi"><span class="k">网格</span><span class="v">Surface + Aniso + UGUGSp</span></div>
                    <div class="mi"><span class="k">闸门</span><span class="v">${passed}/${gates.length || 8}</span></div>
                    <div class="mi"><span class="k">产物</span><span class="v mono">${esc((cv?.mesh_file || d.mesh_file || '').split(/[\\/]/).pop() || '—')}</span></div>
                    <div class="mi"><span class="k">依据</span><span class="v"><a href="#/knowledge?tab=graph">图谱 y+≤1.0 → 导弹 Ma6</a></span></div>
                  </div>
                </div>
              </div>

              <div class="soft-divider"></div>
              <div class="toolbar"><b style="font-size:12.5px">网格产物人工确认</b>${rvChip}<span class="grow"></span>
                <span class="note">${esc(rvNote)}</span></div>
              <div class="df-review-actions">
                <button class="btn primary df-bigbtn" type="button" id="ms-rv-good" data-gate="approve"
                  ${d.status !== 'completed' || rv.verdict === 'good' ? 'disabled' : ''}>👍 网格可用（采纳）</button>
                <button class="btn df-bigbtn" type="button" id="ms-rv-bad" data-gate="approve"
                  ${d.status !== 'completed' || rv.verdict === 'bad' ? 'disabled' : ''}>👎 不满意</button>
                ${rv.verdict !== 'none' ? `<button class="btn small" type="button" id="ms-rv-reset" data-gate="approve">撤销判定</button>` : ''}
              </div>
              <div id="ms-rv-reason" ${D.reviewPending ? '' : 'hidden'} class="mt8">
                <div class="banner">${icon('alert', 14)}<div>判定不满意必须选择根因并填写原因，平台据此决定回环目标。</div></div>
                <label class="field mt8"><span>原因（必填）</span><input class="input" id="ms-rv-text" placeholder="例如：弹身过渡区网格过粗，尾翼前缘未加密"></label>
                <div class="toolbar mt8">
                  <button class="btn primary" type="button" id="ms-rv-geo">几何仍有缺陷 → 回 02A 重新识别</button>
                  <button class="btn" type="button" id="ms-rv-param">参数/阶段问题 → 在 02 内调参重跑</button>
                  <button class="btn" type="button" id="ms-rv-cancel">取消</button>
                </div>
              </div>

              <div class="soft-divider"></div>
              <div class="toolbar"><b style="font-size:12.5px">网格生成报告（5 节）</b>
                ${chip(ver || '—', 'blue')}<span class="grow"></span>
                <button class="btn tiny" type="button" id="ms-report-load">加载报告</button>
                <a class="btn tiny" id="ms-report-dl" href="/api/v1/tasks/${esc(d.task_id)}/report${ver ? '?version=' + encodeURIComponent(ver) : ''}" target="_blank">原始接口</a></div>
              <div id="ms-report" class="mt8">${empty('点击「加载报告」查看该版本的 5 节报告（结论 / 方法 / 关键数据 / 产物 / 限制）')}</div>
            </div>
          </section>`);

        const vsel = $('#ms-ver-sel');
        if (vsel) vsel.onchange = () => { D.resultVersion = vsel.value; renderResult(); };
        const on = (id, fn) => { const b = $('#' + id); if (b) b.onclick = fn; };
        on('ms-rv-good', () => setReview('good'));
        on('ms-rv-bad', () => { D.reviewPending = true; renderResult(); });
        on('ms-rv-cancel', () => { D.reviewPending = false; renderResult(); });
        on('ms-rv-reset', async () => {
          try { await post(`/tasks/${d.task_id}/review`, { verdict: 'none' }); toast('已撤销人工判定', ''); D.reviewPending = false; await reloadTask(); }
          catch (e) { toast(esc(e.message), 'err'); }
        });
        const submitBad = async cause => {
          const reason = ($('#ms-rv-text')?.value || '').trim();
          if (!reason) { toast('判定不满意必须填写原因。', 'warn'); return; }
          try {
            const r = await post(`/tasks/${d.task_id}/review`, { verdict: 'bad', root_cause: cause, reason });
            D.reviewPending = false;
            toast('人工确认：不满意。' + r.next, 'warn');
            await reloadTask();
            if (cause === 'geometry') {
              if (await confirmBox('回 02A 重新处理', '已记录回环：几何仍有缺陷。是否现在跳转 02A 脏几何处理？', '前往 02A')) {
                go('defect', { tab: 'ident', loopback: '1' });
              }
            } else {
              switchTab('status');
              openAdjust(D.detail, 'rerun');
            }
          } catch (e) { toast(esc(e.message), 'err'); }
        };
        on('ms-rv-geo', () => submitBad('geometry'));
        on('ms-rv-param', () => submitBad('params'));
        on('ms-report-load', loadReport);
        applyGates($('#ms-result-body'));
      }

      async function setReview(v) {
        try {
          const r = await post(`/tasks/${D.taskId}/review`, { verdict: v });
          toast('人工确认：网格可用。' + r.next, 'ok');
          await reloadTask();
        } catch (e) { toast(esc(e.message), 'err'); }
      }

      async function loadReport() {
        const box = $('#ms-report');
        if (!box) return;
        box.innerHTML = empty('加载报告中…');
        try {
          const r = await get(`/tasks/${encodeURIComponent(D.taskId)}/report${D.resultVersion ? '?version=' + encodeURIComponent(D.resultVersion) : ''}`);
          // 统一复用 ui.js 的 mdToHtml（含 XSS 转义、表格/代码块/链接修复），移除重复 Markdown 解析器
          const body = mdToHtml(r.content);
          const meta = `<div class="meta"><span>任务 ${esc(D.taskId)} · 版本 ${esc(r.version)}</span>
            <span class="mono">${esc(r.md_path)}</span></div>`;
          box.innerHTML = `<div class="report-doc">${meta}<div class="md">${body}</div><div class="stamp">可追溯 · 已生成</div></div>
            <div class="toolbar mt8"><a class="btn tiny" href="${esc(r.download_url)}">下载 Markdown</a></div>`;
        } catch (e) {
          box.innerHTML = `<div class="banner">${icon('alert', 14)}<div>${esc(e.message)}（${esc(e.code || '')}）</div></div>`;
        }
      }

      /* ================= 数据与模型 ================= */
      function renderModelsTab() {
        const bs = bases.items || [];
        setHTML('ms-bases', bs.map(b => `<div style="border:1px solid var(--line-2);border-radius:9px;padding:9px 11px;margin-bottom:8px">
          <div class="toolbar"><b>${esc(b.name)}</b>${chip(b.enabled ? '启用中' : '未启用', b.enabled ? 'green' : 'gray')}
            <span class="grow"></span><span class="note mono">${esc(b.model_id)} · 当前 ${esc(b.version || '—')}</span></div>
          <div class="note">精度 ${b.metric != null ? (b.metric * 100).toFixed(1) + '%' : '—'} · 样本 ${num(b.train_samples)} · ${(b.versions || []).length} 个版本</div>
          <div class="table-scroll mt6" style="max-height:150px"><table class="table-v3">
            <thead><tr><th>版本</th><th>类型</th><th>样本</th><th>acc</th><th>状态</th><th>操作</th></tr></thead><tbody>
            ${(b.versions || []).map(v => `<tr><td class="mono">${esc(v.version)}</td><td class="note">${esc(v.train_type)}</td>
              <td class="num">${num(v.sample_count)}</td><td class="num">${v.acc != null ? (v.acc * 100).toFixed(1) + '%' : '—'}</td>
              <td>${chip(v.status === 'active' ? '启用中' : '已归档', v.status === 'active' ? 'green' : 'gray')}</td>
              <td>${v.status === 'active' ? `<button class="btn tiny" data-bs-vdis="${esc(v.version)}">停用</button>`
                : `<button class="btn tiny" data-bs-ven="${esc(v.version)}">启用</button>`}</td></tr>`).join('')
              || '<tr><td colspan="6" class="note">暂无版本</td></tr>'}</tbody></table></div></div>`).join('')
          || empty('暂无基础模型'));
        const act = async (vid, op) => {
          try { await post(`/models/${encodeURIComponent(vid)}/${op}`, {}); toast('版本已' + (op === 'enable' ? '启用' : '停用'), 'ok'); await rerender(); }
          catch (e) { toast(esc(e.message), 'err'); }
        };
        $$('[data-bs-ven]').forEach(b => b.onclick = () => act(b.dataset.bsVen, 'enable'));
        $$('[data-bs-vdis]').forEach(b => b.onclick = () => act(b.dataset.bsVdis, 'disable'));

        setHTML('ms-jobs', '<thead><tr><th>任务</th><th>状态</th><th>进度</th><th>正确/可疑/错误</th><th>准确率</th></tr></thead><tbody>' +
          ((jobs.items || []).slice(0, 10).map(j => `<tr><td class="mono">${esc(j.job_id)}</td><td>${stChip(j.status)}</td>
            <td class="num">${j.processed}/${j.total}</td><td class="num">${j.correct}/${j.suspicious}/${j.wrong}</td>
            <td class="num">${j.accuracy ?? '—'}</td></tr>`).join('')
            || '<tr><td colspan="5" class="note">暂无推理任务</td></tr>') + '</tbody>');

        setHTML('ms-ann', '<thead><tr><th>样本</th><th>来源</th><th>类别</th><th>状态</th></tr></thead><tbody>' +
          ((ann.items || []).slice(0, 20).map(x => `<tr><td class="mono">${esc(x.sample_id)}</td>
            <td class="note">${esc(String(x.source_uri || '').slice(-40))}</td><td>${esc(x.label_class || '—')}</td>
            <td>${chip(x.state === 'labeled' ? '已标注' : '待标注', x.state === 'labeled' ? 'green' : 'amber')}</td></tr>`).join('')
            || '<tr><td colspan="4" class="note">暂无标注样本</td></tr>') + '</tbody>');

        const series = (trends && trends.series) || {};
        setHTML('ms-trends', Object.entries(series).map(([k, arr]) => `<div style="margin-bottom:9px">
          <div class="toolbar"><b>${esc(k)}</b>${spark(arr.map(v => v.acc))}<span class="grow"></span>
            <span class="note">${arr.length} 个版本</span></div>
          <div class="table-scroll" style="max-height:130px"><table class="table-v3">
            <thead><tr><th>版本</th><th>acc</th><th>f1</th><th>状态</th><th>训练时间</th></tr></thead><tbody>
            ${arr.map(v => `<tr><td class="mono">${esc(v.version)}</td><td class="num">${v.acc}</td><td class="num">${v.f1}</td>
              <td>${chip(v.status === 'active' ? '启用中' : '已归档', v.status === 'active' ? 'green' : 'gray')}</td>
              <td class="note">${esc(v.trained_at || '')}</td></tr>`).join('')}</tbody></table></div></div>`).join('')
          || empty('暂无趋势'));
        const sug = $('#ms-trends');
        if (sug && trends.suggestion) sug.insertAdjacentHTML('beforeend', `<div class="note-line"><span class="ic">✦</span><span>${esc(trends.suggestion)}</span></div>`);

        const ir = $('#ms-inf-run');
        if (ir) ir.onclick = async () => {
          const out = $('#ms-inf-result');
          out.textContent = '提交推理…';
          try {
            const d = await post('/inference/jobs', { model_dir: $('#ms-inf-model').value, base_model: 'M-SEG',
              dataset_id: $('#ms-inf-dataset').value, scope: $('#ms-inf-scope').value });
            out.textContent = `推理任务 ${d.job_id} 已排队（${d.total} 张）`;
            const t = setInterval(async () => {
              try {
                const r = await get('/inference/jobs/' + d.job_id);
                out.textContent = `${r.status} · ${r.processed}/${r.total} · 准确率 ${r.accuracy} · 正确 ${r.correct} / 可疑 ${r.suspicious} / 错误 ${r.wrong}`;
                if (['completed', 'failed'].includes(r.status)) { clearInterval(t); await rerender(); }
              } catch (e) { out.textContent = e.message; clearInterval(t); }
            }, 1500);
            onCleanup(() => clearInterval(t));
          } catch (e) { out.textContent = e.message; }
        };
        const dd = $('#ms-demo-ds');
        if (dd) dd.onclick = async () => {
          try { const d = await post('/datasets/demo', { n_per_class: 160 }); toast(`演示数据集已生成：${d.total} 张`, 'ok'); }
          catch (e) { toast(esc(e.message), 'err'); }
        };
        applyGates(root.querySelector('[data-pane="models"]'));
      }

      /* ================= 3 步建任务向导 ================= */
      function openWizard() {
        const exist = Object.fromEntries((geo.items || []).map(f => [f.name, f]));
        const w = wizard({
          title: '新建网格任务',
          steps: [{ key: 'geo', name: '选择模型' }, { key: 'param', name: '网格参数' }, { key: 'sum', name: '确认提交' }],
          body: (key, idx, data) => {
            if (key === 'geo') {
              const cur = data.geo_choice || 'missile-ma6';
              return `<div class="note" style="margin-bottom:9px">选择数模；导入后由几何处理服务执行单位校验、水密与自由边检查。缺失文件如实标注。</div>
                <div class="choice-v3" id="wz-geo">
                  ${GEO_CHOICES.map(g => {
                    const f = exist[g.file];
                    return `<div class="ch-v3 ${cur === g.key ? 'on' : ''}" data-wz-geo="${g.key}" data-file="${esc(g.file)}" data-pipeline="${g.pipeline}">
                      <span class="pick"></span><div class="t">${esc(g.title)}</div>
                      <div class="d">${esc(g.file)} · ${esc(g.desc)}</div>
                      <div class="d">${f ? (f.exists ? chip('真实文件 · ' + fmtSize(f.size), 'green') : chip('磁盘缺失', 'red')) : chip('未登记', 'gray')}</div></div>`;
                  }).join('')}
                </div>
                <input type="hidden" data-wfield="geo_choice" id="wz-geo-val" value="${esc(cur)}">
                <div class="banner blue mt10">${icon('layers', 14)}<div>也可手动填写绝对路径使用其他 STEP / IGES；导入后同样执行单位校验与水密检查。</div></div>
                <label class="field mt8"><span>自定义数模路径（留空则用上方选择）</span>
                  <input class="input" data-wfield="custom_path" id="wz-custom" value="${esc(data.custom_path || '')}" placeholder="${esc(DEMO_DIR())}\\missile.iges"></label>
                <label class="field mt8"><span>任务标题</span>
                  <input class="input" data-wfield="title" id="wz-title" value="${esc(data.title || '导弹 Ma6 网格生成 · 加密一档')}"></label>`;
            }
            if (key === 'param') {
              const v = (k, d) => esc(data[k] ?? d);
              return `<div class="form-grid-3">
                <label class="field"><span>单位</span><select class="select" data-wfield="unit" id="wz-unit">
                  <option value="mm" ${data.unit !== 'm' ? 'selected' : ''}>mm</option><option value="m" ${data.unit === 'm' ? 'selected' : ''}>m</option></select></label>
                <label class="field"><span>CAD 导入角度 (°)　0.1–90</span><input class="input" data-wfield="import_angle" id="wz-angle" type="number" step="0.1" value="${v('import_angle', 10)}"></label>
                <label class="field"><span>目标尺寸</span><input class="input" data-wfield="target_size" id="wz-target" type="number" step="0.001" value="${v('target_size', 0.05)}"></label>
                <label class="field"><span>最小尺寸（≤ 目标尺寸）</span><input class="input" data-wfield="min_size" id="wz-min" type="number" step="0.001" value="${v('min_size', 0.005)}"></label>
                <label class="field"><span>空间网格层数　1–500</span><input class="input" data-wfield="space_layers" id="wz-layers" type="number" value="${v('space_layers', 60)}"></label>
                <label class="field"><span>增长率　1.0–3.0</span><input class="input" data-wfield="growth_rate" id="wz-growth" type="number" step="0.01" value="${v('growth_rate', 1.2)}"></label>
                <label class="field"><span>首层 y+　0.01–300 <button type="button" class="lk" id="wz-yplus-ev">图谱依据</button></span>
                  <input class="input" data-wfield="first_layer_yplus" id="wz-yplus" type="number" step="0.1" value="${v('first_layer_yplus', 1.0)}"></label>
                <label class="field"><span>来流马赫数 Ma　0–30</span><input class="input" data-wfield="mach" id="wz-ma" type="number" step="0.1" value="${v('mach', 6.0)}"></label>
                <label class="field"><span>外场形状</span><select class="select" data-wfield="farfield_shape" id="wz-far">
                  ${FARFIELD.map(f => `<option value="${f.key}" ${(data.farfield_shape || 'bow') === f.key ? 'selected' : ''}>${esc(f.label)}</option>`).join('')}</select></label>
                <label class="field"><span>网格策略</span><select class="select" data-wfield="strategy" id="wz-strategy">
                  ${STRATEGY.map(s => `<option value="${s.key}" ${(data.strategy || 'fine1') === s.key ? 'selected' : ''}>${esc(s.label)}</option>`).join('')}</select></label>
                <label class="field span2"><span class="flex" style="gap:8px;align-items:center">
                  <input type="checkbox" data-wfield="half_model" id="wz-half" ${data.half_model ? 'checked' : ''}> 半模（UGUGSp 前先设置半模边界线）</span></label>
                <label class="field span2"><span>执行模式</span><select class="select" data-wfield="sandbox" id="wz-sandbox">
                  <option value="1" ${data.sandbox !== '0' ? 'selected' : ''}>沙箱验证（不调用真实工具，产物明确标注）</option>
                  <option value="0" ${data.sandbox === '0' ? 'selected' : ''}>GridStar MCP（真实工具）</option></select></label>
              </div>
              <div class="banner mt10">${icon('alert', 14)}<div>硬闸门：自由边 = 0；表面网格最小角 &gt; 10°；体网格最大角 ≤ 178°；首次边界铺底 property = -10。参数越界会在创建前被拦截。</div></div>
              <div class="note mt8" id="wz-err"></div>`;
            }
            const g = GEO_CHOICES.find(x => x.key === (data.geo_choice || 'missile-ma6')) || GEO_CHOICES[0];
            const st = STRATEGY.find(s => s.key === (data.strategy || 'fine1')) || STRATEGY[1];
            const far = FARFIELD.find(f => f.key === (data.farfield_shape || 'bow')) || FARFIELD[0];
            const path = (data.custom_path || '').trim() || `${DEMO_DIR()}\\${g.file}`;
            return `<div class="summary-box"><div class="st">提交摘要</div><ul>
              <li>数模：<b>${esc(g.title)}</b> · <span class="mono">${esc(path)}</span></li>
              <li>参数：<b>${esc(data.unit || 'mm')} · ${esc(data.import_angle ?? 10)}° · ${esc(data.target_size ?? 0.05)} / ${esc(data.min_size ?? 0.005)} · ${esc(data.space_layers ?? 60)} 层 · ${esc(data.growth_rate ?? 1.2)}</b></li>
              <li>算例：<b>Ma ${esc(data.mach ?? 6.0)} · ${esc(st.label)} · ${esc(far.label)}${data.half_model ? ' · 半模' : ''}</b></li>
              <li>首层 y+：<b>${esc(data.first_layer_yplus ?? 1.0)}</b>（图谱建议 ≤ 1.0）</li>
              <li>闸门：<b>自由边 0 · 面网格 &gt;10° · 体网格 ≤178° · 共 8 项</b></li>
              <li>执行模式：<b>${data.sandbox === '0' ? 'GridStar MCP 真实工具' : '沙箱验证（产物为占位文本）'}</b></li>
              <li>最终产物：<b class="mono">mesh.v1.cgns</b>（重跑产 v2/v3…，旧版保留）</li>
            </ul></div>
            <div class="toolbar mt10">
              <label class="switch"><input type="checkbox" data-wfield="auto_approve" id="wz-approval" ${data.auto_approve ? 'checked' : ''}> 创建时一并人工确认（直接入队）</label>
              <span class="grow"></span>${chip('SSE 订阅将自动建立', 'teal')}</div>
            <div class="banner blue mt10">${icon('shield', 14)}<div>默认创建后停在 <b>draft 待审</b>，需人工确认才入队（HITL：不默认替人做确认）。任务轨迹通过任务 ID 与 03 智能问答解耦；不包含求解 / 后处理阶段。</div></div>
            <div class="note mt8" id="wz-err"></div>`;
          },
          footer: '<button class="btn primary" data-wdone>提交网格任务 →</button>',
          onMount(box, key, idx, m, data) {
            if (key === 'geo') {
              box.querySelectorAll('[data-wz-geo]').forEach(c => c.onclick = () => {
                box.querySelectorAll('[data-wz-geo]').forEach(x => x.classList.remove('on'));
                c.classList.add('on');
                box.querySelector('#wz-geo-val').value = c.dataset.wzGeo;
                data.geo_choice = c.dataset.wzGeo;
              });
            }
            if (key === 'param') {
              const ev = box.querySelector('#wz-yplus-ev');
              if (ev) ev.onclick = e => { e.preventDefault(); graphEvidence('首层 y+ ≤ 1.0', '导弹 Ma6 首层 y+ 取值依据'); };
            }
            const done = box.querySelector('[data-wdone]');
            if (done) done.onclick = async () => {
              // 收集最后一步字段
              box.querySelectorAll('[data-wfield]').forEach(el => { data[el.dataset.wfield] = el.type === 'checkbox' ? el.checked : el.value; });
              const g = GEO_CHOICES.find(x => x.key === (data.geo_choice || 'missile-ma6')) || GEO_CHOICES[0];
              const body = {
                title: data.title || `网格任务 · ${g.title}`,
                model_path: (data.custom_path || '').trim() || `${DEMO_DIR()}\\${g.file}`,
                pipeline: g.pipeline, geo_choice: g.key,
                unit: data.unit || 'mm', import_angle: +data.import_angle, target_size: +data.target_size,
                min_size: +data.min_size, space_layers: +data.space_layers, growth_rate: +data.growth_rate,
                first_layer_yplus: +data.first_layer_yplus, mach: +data.mach,
                farfield_shape: data.farfield_shape || 'bow', strategy: data.strategy || 'fine1',
                half_model: !!data.half_model, sandbox: data.sandbox !== '0',
                auto_approve: !!data.auto_approve,
              };
              try {
                const r = await post('/tasks', body);
                m.close();
                toast(`任务已创建：${r.task_id}${r.auto_approved ? '（已确认入队）' : '（待人工确认）'}`, 'ok');
                D.taskId = r.task_id; D.resultVersion = '';
                history.replaceState(null, '', '#/mesh?' + new URLSearchParams({ task: r.task_id, tab: 'progress' }).toString());
                switchTab('progress');
                await reloadTask();
              } catch (e) {
                const det = Array.isArray(e.detail) ? e.detail.map(x => `${x.field}：${x.message}`).join('；') : '';
                const errBox = box.querySelector('#wz-err');
                if (errBox) errBox.innerHTML = `<span style="color:var(--danger,#b42318)">${esc(e.message)}${det ? ' · ' + esc(det) : ''}</span>`;
                toast('创建失败：' + esc(e.message), 'err');
              }
            };
            // 「下一步」前做前端预校验（后端仍会再校验一次）
            const next = box.querySelector('[data-wnext]');
            if (next && key === 'param') {
              const orig = next.onclick;
              next.onclick = () => {
                const g = id => box.querySelector('#' + id);
                const probs = [];
                const rng = (id, lo, hi, label) => { const v = +g(id).value; if (!(v >= lo && v <= hi)) probs.push(`${label} 需在 [${lo}, ${hi}]`); };
                rng('wz-angle', 0.1, 90, '导入角度'); rng('wz-target', 1e-5, 10, '目标尺寸');
                rng('wz-min', 1e-6, 10, '最小尺寸'); rng('wz-layers', 1, 500, '空间层数');
                rng('wz-growth', 1.0, 3.0, '增长率'); rng('wz-yplus', 0.01, 300, '首层 y+'); rng('wz-ma', 0, 30, '马赫数');
                if (+g('wz-min').value > +g('wz-target').value) probs.push('最小尺寸不能大于目标尺寸');
                const eb = box.querySelector('#wz-err');
                if (probs.length) { if (eb) eb.innerHTML = `<span style="color:var(--danger,#b42318)">${esc(probs.join('；'))}</span>`; return; }
                if (eb) eb.innerHTML = '';
                orig();
              };
            }
          },
        });
        return w;
      }

      /* ================= 绑定与初始化 ================= */
      $('#ms-new').onclick = () => openWizard();
      $('#ms-run').onclick = () => parts.runBatch(null);
      $('#ms-pick-dir').onclick = parts.openDirPicker;
      /* v3.22：识别模式已移入「识别设置」弹窗，绑定改在 parts.openSettings 内做 */
      $('#ms-settings-btn').onclick = parts.openSettings;
      $('#ms-detail-open').onclick = () => parts.openIdentDetail('');
      $('#ms-train-open').onclick = parts.openTrain;
      $('#ms-studio-open').onclick = () => openPartStudio('models');
      $('#ms-gs-focus').onclick = () => openGridStarDesktop();
      $('#ms-incr').onclick = parts.runPartIncremental;
      $('#ms-again').onclick = async () => {
        try {
          D.part = await post('/mesh/parts/again', { sandbox: D.sandbox });
          toast(`第 ${(D.part.round || 0) + 1} 轮再识别完成：置信度按轮次 +0.02，人工判定已清零。`, 'ok');
          await parts.reloadPart();
        } catch (e) { toast(esc(e.message), 'err'); }
      };
      $('#ms-confirm').onclick = async () => {
        const blocked = confirmBlocked();
        if (blocked) { toast(blocked, 'warn'); return; }
        try {
          const r = await post('/mesh/parts/batch/confirm', {});
          toast(`分部件已确认：${r.identified_files} 个数模 / ${r.visible_parts} 个部件，可提交网格任务。`, 'ok');
          await parts.reloadPart();
          if (await confirmBox('进入网格生成', '分部件已确认放行。现在新建网格任务？', '新建任务')) openWizard();
        } catch (e) {
          toast(esc(e.message), 'err');
          if (e.detail) toast('门控未通过：' + esc(JSON.stringify(e.detail)), 'warn');
        }
      };
      $('#ms-train-start').onclick = parts.startTrain;
      $('#ms-refresh').onclick = async () => { await reloadTask(); toast('已刷新', ''); };
      $$('#ms-filter button').forEach(b => b.onclick = () => {
        D.filter = b.dataset.f;
        resetPager('ms-tasks'); // 筛选变化回第 1 页
        history.replaceState(null, '', '#/mesh?' + new URLSearchParams({ ...q, tab: 'status', filter: D.filter }).toString());
        renderTasks();
      });

      parts.renderPart(); renderTasks(); renderDetail(); renderProgress(); renderResult(); renderModelsTab(); renderBadges();
      applyGates(root);

      /* 历史事件回填：优先后端事件表，再合并本次 SSE 缓存（无当前任务时跳过请求） */
      const hist = D.taskId ? await get(`/tasks/${encodeURIComponent(D.taskId)}/events`).catch(() => ({ items: [] })) : { items: [] };
      const merged = [...(hist.items || []), ...state.events.filter(e => e.correlation_id === D.taskId)];
      const seen = new Set();
      merged.filter(e => e.correlation_id === D.taskId && !seen.has(e.seq) && seen.add(e.seq))
        .slice(-60).forEach(e => { if (!evtList.some(x => x.seq === e.seq)) evtList.push(e); });
      evtList.sort((a, b) => b.seq - a.seq);
      renderEvents();

      /* SSE：任务事件刷新进度；分部件事件刷新会话 */
      const off = onEvent('cfd-event', async ev => {
        const t = ev.event_type || '';
        if (t.startsWith('mesh.parts.') && D.part) { await parts.reloadPart(); return; }
        if (t === 'training.completed' && D.train.runId && ev.payload?.run_id === D.train.runId) return; // 由轮询统一收口
        if (ev.correlation_id === D.taskId) pushEvent(ev);
      });
      onCleanup(off);
      /* 页签切回进度/产物时确保内容是最新的 */
      root.querySelectorAll('[data-tab]').forEach(b => b.addEventListener('click', () => {
        if (b.dataset.tab === 'progress') renderProgress();
        if (b.dataset.tab === 'result') renderResult();
        if (b.dataset.tab === 'status') { renderTasks(); renderDetail(); }
      }));
    },
  };
}
