/* ============================================================
   02A 脏几何处理 · 完整闭环（对齐交互原型 v3.13.4）
   ------------------------------------------------------------
   4 页签：ident 识别结果 / fix 处理方案 / review 确认与流转 / train 模型训练
   与原型的关键差异（平台口径，全部接真实后端）：
   - 缺陷目录不再前端硬编码：/defect/methods 权威 11 类 × 36 方法 × 13 默认
   - 会话态（轮次/判定/方案/确认/回环）持久化在 /defect/state，刷新不丢
   - 识别：真实模式返回 MODEL_MISSING（权重未提供）；沙箱模式明确标注
   - 人工确认走 /defect/review：fail → 轮次+1 回识别自动重跑；pass → 放行干净数模
   - 判「识别有误」才开放纠正/标注（Canvas）→ /defect/correct 回流标注集
   - 增量再训练走 /defect/train：真实训练运行记录 + 新版本登记 + 样本消费
   - 版本启用/停用/回滚走真实模型库 /models/{version}/enable|disable|rollback
   - 导出 STEP / 导出历史 / 轮次记录 / 回流明细 / 精度趋势全部真实落库
   ============================================================ */
import { get, post, patch, del, esc, toast, modal, state, onEvent, onCleanup, fmtTime, go, paginate, pagerHTML, bindPager, resetPager, pageJump, defaultPath } from '../core.js';
import { drawer, graphEvidence, failureCardHTML, bindFailure, applyGates } from '../ui.js';
import { defectAnnotateTool } from '../defect-annotate.js';
/* v3.40 拆出的子模块（原样搬移，见各模块头注释） */
import { EXPORT_DIR, ANNO_DIR, THUMBS, thumb, KIND_COLOR, kc, kindStyle, fmtSize, cleanName } from './defect-common.js';
import { makeDerived } from './defect-derived.js';
import { pageHTML } from './defect-html.js';
import { makeCatalog } from './defect-catalog.js';

export default async function (q) {
  const active = ['ident', 'fix', 'review', 'train', 'catalog'].includes(q.tab) ? q.tab : 'ident';

  /* ---------- 拉取权威数据（目录 / 模型 / 会话态 / 文件 / 回流 / 导出） ---------- */
  const [methods, modelsD, st, geo, corr, exportsD, routesD, defsD] = await Promise.all([
    get('/defect/methods'),
    get('/defect/models'),
    get('/defect/state'),
    get('/geometry/files').catch(() => ({ items: [], demo_dir: '' })),
    get('/defect/corrections').catch(() => ({ items: [], pending_by_model: {}, total: 0, pending: 0 })),
    get('/geometry/exports').catch(() => ({ items: [] })),
    get('/defect/routes').catch(() => ({ items: [] })),
    /* v3.24 #69 航空航天流体缺陷定义表（18 条）。独立 catch：
       这份参考目录取不到不能拖垮识别主流程（解耦口径）。 */
    get('/defect/definitions').catch(() => ({ items: [], summary: null, source: '' })),
  ]);
  const DEFS = defsD.items || [];
  const DEFS_SUM = defsD.summary || null;
  // v3.43 GROUPS 移入 defect-catalog.js makeCatalog 内部态（仅 catalog 簇消费，初始值 defsD.groups 经 ctx 传入）
  /* 两路识别能力声明：几何规则路（无训练）+ AI 路（唯一可训练） */
  const ROUTES = routesD.items || [];
  const GEO_RULES = (ROUTES.find(r => r.route === 'geometry') || {}).rules || [];

  const CAT = methods.items || [];                 // 11 类权威目录
  const MODELS = modelsD.items || [];              // 11 模型 + 真实版本表
  const byKey = Object.fromEntries(CAT.map(t => [t.key, t]));
  const modelOf = k => MODELS.find(m => m.model_id === k) || MODELS[0] || {};
  const typeOf = k => byKey[k] || CAT[0] || { key: k, name: k, model: k, methods: [], impact: '' };

  /* ---------- 页面态：权威字段来自后端，UI 态本地 ---------- */
  const D = {
    round: st.round || 1,
    dir: st.dir || geo.demo_dir || '',
    judge: st.judge || {},
    review: st.review || 'none',
    cleanFiles: st.cleanFiles || [],
    loopback: !!st.loopback,
    loopReason: st.loopReason || '',
    detections: st.detections || [],
    plan: (st.plan && Object.keys(st.plan).length) ? JSON.parse(JSON.stringify(st.plan)) : {},
    process: { status: (st.process && st.process.status) || 'idle', pct: 0, step: '', log: [] },
    sandbox: !!st.sandbox,
    selected: (st.models && st.models.length) ? st.models.slice() : CAT.map(t => t.key),
    files: (geo.items || []).filter(f => f.expected && f.name !== '1v02.stp'),
    fileSel: [],
    recMode: 'batch',                             // batch=整个文件夹 single=仅选中数模
    target: '',
    engine: '1',                                  // 1=沙箱 0=真实（MODEL_MISSING）
    route: 'both',                                // geometry 几何规则路 / ai AI 路 / both 两路合并
    ruleSel: GEO_RULES.map(r => r.key),           // 几何路勾选的判据
    checks: [],                                   // 几何路逐条判据读数（含未命中）
    batch: { status: (st.detections || []).length ? 'done' : 'idle', done: 0, total: 0 },
    corrections: corr.items || [],
    pendingByModel: corr.pending_by_model || {},
    exports: exportsD.items || [],
    rounds: st.rounds || [],
    manualFixes: st.manualFixes || [],   // 人工缺陷修复流水（与轮次记录分表）
    focus: MODELS[0]?.model_id || 'hole',          // 版本管理焦点模型
    trainModel: MODELS[0]?.model_id || 'hole',     // 增量训练目标模型
    train: { status: 'idle', runId: null },
    log: [],
  };
  if (D.process.status === 'done' && D.review === 'none') D.review = 'pending';
  // 文件选择默认：会话 files 优先，否则全部存在文件
  const existNames = D.files.filter(f => f.exists).map(f => f.name);
  D.fileSel = (st.files || []).filter(n => existNames.includes(n));
  if (!D.fileSel.length) D.fileSel = existNames.slice();
  D.target = D.fileSel[0] || existNames[0] || '';

  /* ---------- 派生计算（原型口径） ---------- */
  const { detId, visible, visTypes, fileDets, judgeOf, judgeLabel, judgeChip, badJudge, pendingJudge, rowKey, rowOf, planCount, planTypes, typeHasPlan, missingTypes, defaultPlan, planIsDefault, treatedCount, totalQty, fileClean, cleanCount, reviewLabel, nowHM, logPush } = makeDerived({ D, existNames, typeOf, CAT, MODELS });

  /* ---------- HTML 骨架（原型 DOM 契约，平台类名） ---------- */
  const tabs = [['ident', '识别结果'], ['fix', '处理方案'], ['review', '确认与流转'], ['train', '模型训练'], ['catalog', '缺陷分类']];
  const html = pageHTML({ active, DEFS, DEFS_SUM, ROUTES, GEO_RULES, CAT, MODELS, byKey, modelOf, typeOf, D, existNames, tabs, detId, visible, visTypes, fileDets, judgeOf, judgeLabel, judgeChip, badJudge, pendingJudge, rowKey, rowOf, planCount, planTypes, typeHasPlan, missingTypes, defaultPlan, planIsDefault, treatedCount, totalQty, fileClean, cleanCount, reviewLabel, nowHM, logPush, EXPORT_DIR, ANNO_DIR, THUMBS, thumb, KIND_COLOR, kc, kindStyle, fmtSize, cleanName, q });

  return {
    html,
    tab: active,
    onTab(key) { /* 各页签内容由 mount 内动作与渲染函数维护 */ },
    mount(root) {
      const $ = s => root.querySelector(s);
      const $$ = s => [...root.querySelectorAll(s)];
      const setHTML = (id, h) => { const el = $('#' + id); if (el) el.innerHTML = h; };
      const setText = (id, t) => { const el = $('#' + id); if (el) el.textContent = t; };
      const chip = (t, c = '') => `<span class="chip ${c}">${esc(t)}</span>`;
      function switchTab(key) { const b = root.querySelector(`[data-tab="${key}"]`); if (b) b.click(); }

      /* ================= 渲染函数 ================= */
      function renderBadges() {
        setText('df-badge-ident', visible().length ? `${totalQty()} 处 / ${visTypes().length} 类` : '');
        setText('df-badge-fix', planCount() ? `已选 ${planCount()} 方法` : '');
        const br = $('#df-badge-review');
        if (br) {
          br.textContent = D.review === 'pass' ? '已通过' : D.review === 'pending' ? '待确认'
            : D.review === 'fail' ? `第 ${D.round} 轮不通过` : '';
          br.style.background = D.review === 'pass' ? '#e6f4ea' : D.review === 'pending' ? '#fff4e0' : D.review === 'fail' ? '#fde8e6' : '';
          br.style.color = D.review === 'pass' ? '#1a7f37' : D.review === 'pending' ? '#a15c07' : D.review === 'fail' ? '#b42318' : '';
        }
        const bt = $('#df-badge-train');
        if (bt) {
          const n = D.corrections.filter(c => !c.refluxed).length;
          bt.textContent = n ? `待回流 ${n}` : '';
          bt.style.background = n ? '#fff4e0' : ''; bt.style.color = n ? '#a15c07' : '';
        }
        setText('df-sel-mini', `已选 ${D.selected.length}/${CAT.length} 模型`);
      }

      /* v3.22：原页顶「支路入口」提示条常驻占位，已删除。
         只有真的判了「识别有误」才在结果卡下方冒出一条短提示，平时不占版面。 */
      function renderBranchTip() {
        const host = $('#df-agg');
        if (!host) return;
        const bad = badJudge();
        host.innerHTML = bad
          ? `${chip(`识别有误 ${bad} 个数模`, 'red')}<button class="btn tiny" type="button" id="df-tip-train">去标注 / 训练 →</button>`
          : '';
        const b = $('#df-tip-train'); if (b) b.onclick = () => switchTab('train');
      }

      function renderLoopbar() {
        const running = D.batch.status === 'running';
        const processing = D.process.status === 'running';
        const done = D.process.status === 'done';
        const steps = [
          { n: '1', t: '导入数模', d: D.dir ? `${D.files.filter(f => f.exists).length} 个数模` : '待导入', s: D.dir ? 'done' : 'on' },
          { n: '2', t: '缺陷识别', d: `${totalQty()} 处 / ${visTypes().length} 类`, s: running ? 'on' : D.batch.status === 'done' ? 'done' : '' },
          { n: '3', t: '选择方法并处理', d: `第 ${D.round} 轮`, s: processing ? 'on' : done ? 'done' : D.review === 'fail' ? 'fail' : '' },
          { n: '4', t: '人工确认', d: reviewLabel(), s: D.review === 'pending' ? 'on' : D.review === 'pass' ? 'done' : D.review === 'fail' ? 'fail' : '' },
          { n: '5', t: '干净数模 → 网格生成', d: `${cleanCount()} 个数模`, s: D.review === 'pass' ? 'done' : '' },
        ];
        setHTML('df-loopbar', `<div class="df-loopround">第 <b>${D.round}</b> 轮</div><div class="df-loopsteps">${steps.map(s =>
          `<div class="df-lstep ${s.s}"><span class="n">${s.n}</span><div><b>${esc(s.t)}</b><em>${esc(s.d)}</em></div></div>`).join('<i class="df-larr">→</i>')}</div><div class="df-loopreturn${D.review === 'fail' ? ' on' : ''}">不通过 ↺ 回到识别 · 换方法再处理</div>`);
        const lb = $('#df-loopback');
        if (lb) {
          if (D.loopback) {
            lb.hidden = false;
            lb.innerHTML = `<span class="ic">↺</span><div><b>第 ${D.round} 轮：${esc(D.loopReason || '人工确认不通过')}</b><span>已自动回到「识别结果」重新识别；请查看新增缺陷，换用其他处理方法后再处理。处理不通过不会进入增量训练；识别有误才走标注训练。</span></div>`;
          } else { lb.hidden = true; lb.innerHTML = ''; }
        }
      }

      /* v3.22：操作条只留「目录 + 检测设置 + 增量识别 + 开始缺陷检测」。
         识别模式 / 识别对象 / 引擎 / 路径胶囊 / 四宫格统计全部下沉：
         前三项进「检测设置」弹窗，统计并入下方大数字，路径进「检测详情」。 */
      function renderOpbar() {
        $('#df-dir').value = D.dir;
        const b = D.batch;
        const pct = b.total ? Math.round(b.done / b.total * 100) : (b.status === 'done' ? 100 : 0);
        if (b.status === 'running') {
          setHTML('df-progress', `<div class="progress-hero"><div class="ring" style="--p:${pct};position:relative"><div class="pc">${pct}%<small>检测中</small></div></div>
            <div class="ph-main"><div class="pt"><span class="status-chip running"><span class="dot live"></span>缺陷检测中</span></div>
            <div class="ps">已完成 ${b.done} / ${b.total} 个数模</div>
            <div class="pbar"><i style="width:${pct}%"></i></div></div></div>`);
        } else if (b.status === 'error') {
          setHTML('df-progress', b.errorHTML || '');
        } else if (b.status === 'done') {
          setHTML('df-progress', `<div class="flex">${chip('检测完成', 'green')}${D.sandbox ? chip('沙箱口径（无真实权重）', 'amber') : ''}</div>`);
        } else {
          setHTML('df-progress', D.dir ? '' : '<div class="note">先「导入数模…」选择目录，再点「开始缺陷检测」。</div>');
        }
        $('#df-run').disabled = !D.dir || b.status === 'running' || !D.selected.length;
        $('#df-run').title = !D.selected.length ? '先在「检测设置」里勾选至少 1 类缺陷' : '';
      }

      function renderFileList() {
        setHTML('df-filelist', D.files.map(f => `
          <div class="df-file">
            <input type="checkbox" class="df-file-sel" value="${esc(f.name)}" ${D.fileSel.includes(f.name) ? 'checked' : ''} ${f.exists ? '' : 'disabled'} aria-label="选中 ${esc(f.name)}">
            <div class="df-file-ic">CAD</div>
            <div class="df-file-t"><b>${esc(f.name)}</b><span>${f.expected ? '原型清单' : '目录发现'} · ${fmtSize(f.size)}</span>
              <em title="${esc(f.path || '')}">${esc(f.path || (D.dir + '\\' + f.name))}</em></div>
            ${f.exists ? chip('已导入', 'teal') : chip('文件缺失', 'red')}
            <button class="btn tiny" type="button" data-export-file="${esc(f.name)}" ${f.exists ? '' : 'disabled'}>导出 STEP</button>
          </div>`).join('') || '<div class="note">尚未导入数模：点「导入数模…」选择目录。</div>');
        $$('.df-file-sel').forEach(c => c.onchange = () => {
          D.fileSel = $$('.df-file-sel').filter(x => x.checked).map(x => x.value);
        });
        $$('[data-export-file]').forEach(b => b.onclick = () => doExport([b.dataset.exportFile], 'import'));
      }

      function renderExports() {
        const latest = D.exports[0];
        setHTML('df-export-result', latest
          ? `<div class="df-export-ok"><span class="ic">✓</span><div><b>最近导出：${esc(latest.out_name)}</b><span>${latest.kind === 'clean' ? '干净数模' : '导入原件'} · ${fmtSize(latest.size)} · ${latest.simulated ? '模拟 STEP（已标注）' : '真实 STEP 复制'}</span><em>${esc(latest.out_path)}</em></div></div>`
          : '<div class="note">尚未导出 STEP。导入后可导出原件；人工确认干净后可导出干净数模。</div>');
        const tb = $('#df-export-history tbody');
        if (tb) tb.innerHTML = D.exports.slice(0, 12).map(x => `
          <tr><td class="mono tiny">${esc(fmtTime(x.created_at))}</td>
          <td>${chip(x.kind === 'clean' ? '干净数模' : '导入原件', x.kind === 'clean' ? 'green' : 'blue')}</td>
          <td class="mono">${esc(x.source_name)}</td><td class="mono">${esc(x.out_name)}</td>
          <td class="mono">${fmtSize(x.size)}</td><td class="mono tiny">${esc(x.out_path)}</td></tr>`).join('')
          || '<tr><td colspan="6"><span class="note">暂无导出记录</span></td></tr>';
      }

      function renderLog() {
        setHTML('df-log', D.log.map(e => `<div class="evt"><span class="t">${esc(e.t)}</span><span class="ty ${esc(e.ty)}">${esc(e.ty)}</span><span class="m">${esc(e.m)}</span></div>`).join('')
          || '<div class="evt"><span class="t">—</span><span class="ty task">task</span><span class="m">等待批量识别…</span></div>');
      }

      /* v3.22 用户口径：「我这里显示就是我导入模型识别，然后能够识别出多少缺陷就可以了」。
         只留两个大数字：导入几个数模 → 检测出多少处缺陷。
         「覆盖类型 / 待人工判定 / 几何命中」等次要读数移到「检测详情」弹窗。 */
      function heroHTML() {
        const nf = D.files.filter(f => f.exists).length;
        const kinds = Object.keys(kindMap()).length;
        return `<div class="df-hero-nums two">
          <div class="hn files"><span class="hk">导入数模</span><span class="hv">${nf}<small>个</small></span></div>
          <div class="hn arrow">→</div>
          <div class="hn total"><span class="hk">检测出缺陷</span><span class="hv">${totalQty()}<small>处 · ${kinds} 类</small></span></div>
        </div>`;
      }
      function kindMap() {
        const map = {};
        visible().forEach(d => { const g = map[d.type] = map[d.type] || { n: 0, qty: 0 }; g.n++; g.qty += d.count || 0; });
        return map;
      }
      /* 每类缺陷一张彩色卡：色条 + 彩色图标 + 彩色大数字，按处数降序（最严重排最前） */
      function typeSummaryHTML() {
        const map = kindMap(), keys = Object.keys(map);
        if (!keys.length) return '<div class="note">尚未检测：导入数模后点「开始缺陷检测」。</div>';
        keys.sort((a, b) => map[b].qty - map[a].qty);
        const total = totalQty() || 1;
        return keys.map(k => `<div class="df-kind" data-kind="${esc(k)}" style="${kindStyle(k)}" title="点击查看该类的明细证据">
          <span class="dk-ic">${thumb(k)}</span>
          <span class="dk-t"><b>${esc(typeOf(k).name)}</b><i class="dk-bar"><u style="width:${Math.round(map[k].qty / total * 100)}%"></u></i></span>
          <span class="dk-n">${map[k].qty}<small>处</small></span></div>`).join('');
      }

      function renderAgg() {
        setText('df-result-chip', `${totalQty()} 处 · ${visTypes().length} 类`);
        setHTML('df-hero', heroHTML());
        setHTML('df-type-summary', typeSummaryHTML());
        renderBranchTip();
        // 点某一类 → 直接打开明细弹窗并只看这一类
        $$('#df-type-summary [data-kind]').forEach(c => c.onclick = () => openDetailModal(c.dataset.kind));
      }

      function methodOptsHTML(d) {
        const t = typeOf(d.type);
        const k = rowKey(d), sel = D.plan[k] || [];
        return (t.methods || []).map(m => `
          <label class="df-mopt${sel.includes(m.name) ? ' on' : ''}${m.default ? ' default' : ''}" title="${esc(m.desc)}">
            <input type="checkbox" data-plan-row="${esc(k)}" value="${esc(m.name)}" ${sel.includes(m.name) ? 'checked' : ''}>
            <span><b>${esc(m.name)}${m.default ? '<i class="df-def-tag">默认</i>' : ''}</b><em>${esc(m.desc)}</em></span>
          </label>`).join('');
      }

      /* ---------- 明细证据（v3.21 改弹窗） ----------
         原来整块常驻页面，批量识别后要一直往下滑。现在：
         - 页面只留「识别结论」大数字 + 「查看明细证据」按钮；
         - 弹窗内按数模分页（一个数模一页），可人工判定 / 纠正 / 标注 / 看图谱依据；
         - 弹窗与页面共用 D.plan 与判定态，操作后两边同步（syncPlan / renderAll）。 */
      let detailFilter = '';   // 从某类缺陷卡片点进来时只看这一类
      function detailNames() {
        return existNames.filter(f => (detailFilter ? fileDets(f).some(d => d.type === detailFilter) : fileDets(f).length));
      }
      /* 明细弹窗内的查询必须限定在弹窗内：
         页面的 $ / $$ 只看 root，而弹窗挂在 #modals 下（root 之外），
         直接用 $('#df-results') 会拿到 null 导致弹窗空白。 */
      const inModal = id => detailModalRef ? detailModalRef.el.querySelector('#' + id) : null;
      function openDetailModal(kind) {
        detailFilter = kind || '';
        resetPager('df-detail');
        // 幂等：清理必须紧邻 modal()（平台 modal 可堆叠）
        document.querySelectorAll('#modals .pf-overlay').forEach(w => {
          const h = w.querySelector('h3');
          if (h && h.textContent.indexOf('明细证据') === 0) w.remove();
        });
        const m = modal(`<h3>明细证据 · 数模 → 缺陷清单</h3>
          <div class="pf-sub" style="margin-bottom:8px">每个数模的缺陷类型、位置、数量、置信度；可人工判定识别对错、纠正 / 标注回流。一个数模一页。</div>
          <div class="df-detail-bar" id="df-detail-bar"></div>
          <div class="df-detail-body" id="df-results"></div>
          <div class="pf-actions" style="justify-content:flex-end;margin-top:10px">
            <button class="btn" type="button" id="df-detail-anno">调起缺陷标注工具 ⚒</button>
            <button class="btn primary" data-x>关闭</button></div>`, { wide: true });
        m.el.querySelector('[data-x]').onclick = m.close;
        m.el.querySelector('#df-detail-anno').onclick = () => openAnnotate(D.detections[0] || null);
        detailModalRef = m;
        renderResults();
      }
      let detailModalRef = null;

      function renderResults() {
        const host = inModal('df-results');
        if (!host) return;               // 弹窗未打开时不渲染（页面已不常驻明细）
        const scope = detailModalRef.el;
        const bar = inModal('df-detail-bar');
        const all = existNames.filter(f => fileDets(f).length);
        const names = detailNames();
        if (bar) {
          const kinds = [...new Set(visible().map(d => d.type))];
          bar.innerHTML = `<button class="btn tiny${detailFilter ? '' : ' on'}" type="button" data-dfilter="">全部（${all.length} 个数模）</button>`
            + kinds.map(k => `<button class="btn tiny${detailFilter === k ? ' on' : ''}" type="button" data-dfilter="${esc(k)}">${esc(typeOf(k).name)}</button>`).join('');
          bar.querySelectorAll('[data-dfilter]').forEach(b => b.onclick = () => {
            detailFilter = b.dataset.dfilter; resetPager('df-detail'); renderResults();
          });
        }
        const p = paginate(names, 'df-detail', 1);   // 一个数模一页
        host.innerHTML = p.pageItems.map(f => {
          const ds = detailFilter ? fileDets(f).filter(d => d.type === detailFilter) : fileDets(f);
          if (!ds.length) return '';
          const j = judgeOf(f);
          const types = [...new Set(ds.map(d => d.type))];
          return `<div class="df-fmodel" data-df-file="${esc(f)}">
            <div class="dfm-head">
              <div class="dfm-ht"><b>${esc(f)}</b><span>${types.length} 类 / ${ds.length} 项 · ${ds.reduce((n, d) => n + (d.count || 0), 0)} 处</span></div>
              <span class="grow"></span>
              ${chip(fileClean(f) ? '干净数模' : '待处理', fileClean(f) ? 'green' : 'gray')}
              ${chip(judgeLabel(f), judgeChip(f))}
              <span class="df-judge-btns">
                <button class="btn tiny${j === 'ok' ? ' on' : ''}" type="button" data-judge="ok" data-jfile="${esc(f)}">识别正确</button>
                <button class="btn tiny${j === 'bad' ? ' on' : ''}" type="button" data-judge="bad" data-jfile="${esc(f)}">识别有误</button>
              </span>
              ${j === 'bad' ? `<button class="btn tiny" type="button" data-annotate-file="${esc(f)}" data-gate="write">一键启动标注工具</button>` : ''}
            </div>
            <div class="dfm-rows">${ds.map(d => {
              const t = typeOf(d.type);
              const treated = typeHasPlan(rowKey(d)) && D.process.status === 'done';
              /* v3.22：不再标「几何规则 / AI / 两路一致」——对外只有一个缺陷检测。
                 缺陷类型改用与结果卡一致的专属颜色（左侧色条 + 彩色图标）。 */
              return `<div class="df-def" data-def="${esc(detId(d))}" style="${kindStyle(d.type)}"><span class="dd-color"></span>${thumb(d.type)}
                <div class="dr-f"><b>${esc(t.name)}</b><em>${esc(d.location)}${d.loop_new ? ' · 回环新增' : ''}</em></div>
                <span class="mono dg-count">×${d.count}</span>
                ${d.incremental ? chip('增量识别', 'violet') : ''}
                ${d.manual_fixed ? chip('已人工修复', 'green') : ''}
                ${d.loop_new ? chip('回环新增', 'violet') : ''}
                ${chip(d.corrected ? '已纠正' : '待人工复核', d.corrected ? 'green' : 'amber')}
                ${chip(!treated ? '未处理' : D.review === 'pass' ? '已修复' : '已处理', !treated ? 'gray' : D.review === 'pass' ? 'green' : 'blue')}
                ${j === 'bad' ? `<button class="btn tiny" type="button" data-correct="${esc(detId(d))}" data-gate="write">纠正</button>
                  <button class="btn tiny" type="button" data-annotate="${esc(detId(d))}" data-gate="write">标注</button>` : ''}
                <button class="btn tiny" type="button" data-ev="${esc(detId(d))}">参考图谱</button>
                <span class="df-mopts">${methodOptsHTML(d)}</span>
              </div>`;
            }).join('')}</div></div>`;
        }).join('') || '<div class="note">没有可展示的识别结果：请先完成批量识别（勾选识别模型后点「开始批量识别」）。</div>';
        host.insertAdjacentHTML('beforeend', pagerHTML(p, 'df-detail'));
        bindPager(scope, 'df-detail', renderResults);
        bindPlanChecks(host);
        const q$ = s => [...scope.querySelectorAll(s)];
        q$('[data-judge]').forEach(b => b.onclick = () => setJudge(b.dataset.jfile, b.dataset.judge));
        q$('[data-correct]').forEach(b => b.onclick = () => openCorrect(findDet(b.dataset.correct)));
        q$('[data-annotate]').forEach(b => b.onclick = () => openAnnotate(findDet(b.dataset.annotate)));
        q$('[data-annotate-file]').forEach(b => b.onclick = () => {
          const d = fileDets(b.dataset.annotateFile)[0]; if (d) openAnnotate(d);
        });
        q$('[data-ev]').forEach(b => b.onclick = () => {
          const d = findDet(b.dataset.ev); if (!d) return;
          const t = typeOf(d.type);
          graphEvidence(t.name, `${t.name} ${d.location} 处理方法`).catch(() => { });
        });
        applyGates(scope);
      }

      function findDet(id) { return D.detections.find(d => detId(d) === id) || null; }

      /* ---------- v3.22：不再对外暴露「识别路」 ----------
         后台固定按规则 + 模型统一检测（D.route 恒为 both），页面上没有选择条，
         按钮文案恒为「开始缺陷检测」。这里只维护增量识别的可用性。 */
      function renderRoute() {
        setText('df-rule-mini', `${D.ruleSel.length}/${GEO_RULES.length}`);
        $('#df-run').textContent = '开始缺陷检测 →';
        $('#df-incr').disabled = !D.detections.length;
        $('#df-incr').title = D.detections.length ? '只重跑新增 / 待复核数模，保留已有人工判定'
          : '先做一次缺陷检测后才能增量识别';
      }

      /* 判据读数改为弹窗内容：这里只把 HTML 渲染进隐藏宿主，点开时搬进弹窗 */
      function renderChecks() {
        const cs = D.checks || [];
        const hit = cs.filter(c => !c.pass).length;
        setText('df-checks-chip', `${cs.length} 条判据 · 命中 ${hit} · 通过 ${cs.length - hit}`);
        if (!cs.length) { setHTML('df-checks', '<div class="note">本次没有判据读数。</div>'); return; }
        setHTML('df-checks', cs.map(c => `<div class="df-check-row">
          <span class="pf-mono">${esc(c.file)}</span>
          <span class="cr-n">${esc(c.rule_name)}</span>
          <span class="mono">${c.measured}${esc(c.unit)}</span>
          <span class="note">${esc(c.op)} ${c.threshold}${esc(c.unit)}</span>
          <span class="grow"></span>
          ${chip(c.pass ? '通过' : '命中缺陷', c.pass ? 'green' : 'red')}
        </div>`).join(''));
      }

      function openRules() {
        const m = modal(`<h3>几何判据设置</h3>
          <div class="pf-sub" style="margin-bottom:10px">勾选要跑的判据并可改阈值。几何规则路靠判据 + 阈值直接判定，<b>无模型、无训练、无增量训练</b>。</div>
          <div class="df-checks" style="max-height:340px">${GEO_RULES.map(r => `
            <label class="df-check-row" style="cursor:pointer">
              <input type="checkbox" data-rule-k="${esc(r.key)}" ${D.ruleSel.includes(r.key) ? 'checked' : ''}>
              <span class="cr-n"><b>${esc(r.name)}</b><br><span class="note">${esc(r.desc)}</span></span>
              <span class="note">${esc(r.metric)}（${esc(r.unit)}） ${esc(r.op)}</span>
              <input class="input" style="width:82px" data-rule-t="${esc(r.key)}" value="${r.threshold}">
            </label>`).join('')}</div>
          <div class="note-line mt10"><span class="ic">✦</span><span>阈值可改；测量值当前为演示口径（逐条标注），接入真实几何内核后只需替换后端测量函数，本判据表不变。</span></div>
          <div class="pf-actions" style="justify-content:flex-end">
            <button class="btn" data-x>取消</button><button class="btn primary" id="rl-save">应用</button></div>`, { wide: true });
        m.el.querySelector('[data-x]').onclick = m.close;
        m.el.querySelector('#rl-save').onclick = () => {
          const sel = [...m.el.querySelectorAll('[data-rule-k]')].filter(x => x.checked).map(x => x.dataset.ruleK);
          if (!sel.length) { toast('至少勾选 1 条判据。', 'warn'); return; }
          D.ruleSel = sel;
          D.thresholds = {};
          m.el.querySelectorAll('[data-rule-t]').forEach(x => {
            const v = parseFloat(x.value);
            if (!isNaN(v)) D.thresholds[x.dataset.ruleT] = v;
          });
          m.close(); renderRoute();
          toast(`已应用 ${sel.length} 条判据；下次识别生效。`, 'ok');
        };
      }

      async function runIncremental() {
        if (!D.detections.length) { toast('先做一次识别，再增量识别。', 'warn'); return; }
        try {
          const r = await post('/defect/identify/incremental', { dir: D.dir });
          D.detections = r.detections || [];
          D.plan = JSON.parse(JSON.stringify(r.default_plan || D.plan));
          logPush('task', `增量识别 · ${r.targets.length} 个数模 · 新增 ${r.added} 项 / 更新 ${r.updated} 项 · 判定保留`);
          toast(`增量识别完成：${r.targets.length} 个数模，新增 ${r.added} 项、更新 ${r.updated} 项（已有判定保留）。`, 'ok');
          renderAll();
        } catch (e) { toast(esc(e.message), 'err'); }
      }

      function bindPlanChecks(scope) {
        scope.querySelectorAll('[data-plan-row]').forEach(cb => cb.onchange = () => {
          const k = cb.dataset.planRow;
          // 逐缺陷行选择：只读取当前面板内的勾选，去重后写回；另一面板由 syncPlan 重渲染同步
          const vals = [...new Set([...scope.querySelectorAll(`[data-plan-row="${k}"]`)].filter(x => x.checked).map(x => x.value))];
          if (vals.length) D.plan[k] = vals; else delete D.plan[k];
          syncPlan();
        });
      }

      /* 弹窗（明细证据）挂在 #modals 下，不在 root 内：
         所有跨面板同步都要同时覆盖页面与已打开的弹窗，否则弹窗里的勾选/判定会停在旧态。 */
      function scopes() {
        // isConnected 兜底：点遮罩关闭时 core.modal 直接 remove()，引用还在但 DOM 已脱离
        return detailModalRef && detailModalRef.el.isConnected ? [root, detailModalRef.el] : [root];
      }
      function syncPlan() {
        // 明细弹窗 / 处理方案页共用 D.plan：重渲染前先把所有勾选框同步到权威态
        scopes().forEach(sc => sc.querySelectorAll('[data-plan-row]').forEach(x => {
          x.checked = (D.plan[x.dataset.planRow] || []).includes(x.value);
          x.closest('.df-mopt')?.classList.toggle('on', x.checked);
        }));
        renderBadges(); renderAgg(); renderResults(); renderMethodPicker(); renderPlan(); renderUpstream(); renderSuccess(); renderProcess();
      }

      function renderMethodPicker() {
        const total = planCount(), isDef = planIsDefault();
        setText('df-picker-count', total + ' 项');
        setHTML('df-picker-sum', chip(`已选 ${total} 项处理方法`, 'violet')
          + chip(isDef ? '默认方案' : '已改选', isDef ? 'green' : 'blue')
          + '<span class="note">每个缺陷的默认方法已预选（带「默认」标识）；可手工改选或叠加其他方法，多类缺陷组合成一个处理方案</span>'
          + (badJudge() ? chip(`${badJudge()} 个数模识别有误：请先标注`, 'red') : '')
          + chip(`待人工确认识别 ${pendingJudge()}`, pendingJudge() ? 'amber' : 'green'));
        const byType = {};
        visible().forEach(d => { const g = byType[d.type] = byType[d.type] || { qty: 0, n: 0 }; g.qty += d.count || 0; g.n++; });
        const keys = Object.keys(byType);
        setHTML('df-defect-types', `<span class="dt-label">本次识别出 <b>${keys.length} 类缺陷</b>：</span>` +
          keys.map(k => `<span class="df-type-chip">${esc(typeOf(k).name)}<b>${byType[k].qty} 处</b><i>默认 ${(typeOf(k).methods || []).filter(m => m.default).length} 项</i></span>`).join(''));
        const host = $('#df-method-list');
        const names = existNames.filter(f => fileDets(f).length);
        /* v3.21：一个数模一页。顶部数模导航条可直接跳某个数模，
           下方分页器上一页/下一页；每页数模的缺陷与默认方法整屏可见，不用长滑。 */
        const p = paginate(names, 'df-fixmodel', 1);
        const nav = $('#df-model-nav');
        if (nav) {
          nav.innerHTML = names.length ? `<span class="mn-lb">数模</span>` + names.map((f, i) => {
            const nn = fileDets(f).reduce((a, d) => a + (D.plan[rowKey(d)] || []).length, 0);
            const miss = fileDets(f).some(d => !(D.plan[rowKey(d)] || []).length);
            return `<button class="btn tiny mn-i${i + 1 === p.page ? ' on' : ''}" type="button" data-fixpage="${i + 1}" title="${esc(f)}">
              ${i + 1}. ${esc(f.replace(/\.[^.]+$/, ''))}<i class="${miss ? 'miss' : ''}">${nn}</i></button>`;
          }).join('') : '';
          nav.querySelectorAll('[data-fixpage]').forEach(b => b.onclick = () => {
            pageJump('df-fixmodel', parseInt(b.dataset.fixpage, 10));
            renderMethodPicker();
          });
        }
        host.innerHTML = p.pageItems.map(f => {
          const ds = fileDets(f);
          const types = [...new Set(ds.map(d => d.type))];
          const n = ds.reduce((a, d) => a + (D.plan[rowKey(d)] || []).length, 0);
          return `<div class="df-pick-g"><div class="pg-h"><b>${esc(f)}</b><span class="note">${types.length} 类缺陷 · ${ds.length} 项 · 第 ${p.page}/${p.pages} 个数模</span>
            <span class="grow"></span>${chip('已选 ' + n + ' 项方法', n ? 'violet' : 'gray')}${chip(judgeLabel(f), judgeChip(f))}
            <button class="btn tiny" type="button" data-fix-detail="${esc(f)}">看明细证据 ⤢</button></div>
            ${ds.map(d => {
              const t = typeOf(d.type), k = rowKey(d), sel = D.plan[k] || [];
              const qty = d.count || 0;
              return `<div class="df-pick-row" data-def="${esc(detId(d))}"><div class="pr-t"><b>${esc(t.name)}</b><em>${esc(d.location || t.impact)} · ×${qty} · 置信度 ${Number(d.confidence || 0).toFixed(2)}</em></div>
                <div class="df-pick-opts"><span class="df-def-tag">默认 ${(t.methods || []).filter(m => m.default).length} 项</span>
                ${(t.methods || []).map(m => `
                  <label class="df-mopt${sel.includes(m.name) ? ' on' : ''}${m.default ? ' default' : ''}" title="${esc(m.desc)}">
                    <input type="checkbox" data-plan-row="${esc(k)}" value="${esc(m.name)}" ${sel.includes(m.name) ? 'checked' : ''}>
                    <span><b>${esc(m.name)}${m.default ? '<i class="df-def-tag">默认</i>' : ''}</b><em>${esc(m.desc)}</em></span>
                  </label>`).join('')}</div></div>`;
            }).join('')}</div>`;
        }).join('') || '<div class="note">当前没有可见缺陷：先在「识别结果」完成批量识别。</div>';
        host.insertAdjacentHTML('beforeend', pagerHTML(p, 'df-fixmodel'));
        bindPager(root, 'df-fixmodel', renderMethodPicker);
        host.querySelectorAll('[data-fix-detail]').forEach(b => b.onclick = () => {
          openDetailModal('');
          // 明细弹窗按「全部有缺陷的数模」分页，这里要用同一份名单定位页码
          const allNames = existNames.filter(x => fileDets(x).length);
          pageJump('df-detail', allNames.indexOf(b.dataset.fixDetail) + 1);
          renderResults();
        });
        bindPlanChecks(host);
        const running = D.process.status === 'running';
        const miss = missingTypes().length;
        const btn = $('#df-confirm');
        btn.disabled = total === 0 || miss > 0 || running || D.review === 'pending' || D.review === 'pass';
        btn.title = miss > 0 ? `还有 ${miss} 项缺陷未选处理方法` : running ? '处理执行中' : D.review === 'pending' ? '先完成人工确认' : '';
        setText('df-confirm-note', running ? '处理执行中，请等待执行完成'
          : D.review === 'pending' ? '处理已完成，请在「确认与流转」人工确认「行 / 不行」'
          : D.review === 'pass' ? '本轮已人工确认通过，可流转网格生成'
          : miss > 0 ? `还有 ${miss} 项缺陷未选方法，补齐后可确认`
          : isDef ? '当前全部为默认方法，直接点确认即可按默认方案自动处理' : '已改选方法，确认后按当前所选执行');
        setText('df-sticky-state', running ? '执行中' : D.process.status === 'done' ? (D.review === 'pass' ? '已通过' : D.review === 'fail' ? '不通过' : '已执行 · 待确认') : '未执行');
      }

      /* v3.21 去重：原「方案预览（缺陷 → 所选方法）」整块删除。
         它逐项重复上方选择区的内容（同样的数模、同样的缺陷、同样的已选方法），
         用户明确要求「去重不要了，要不然太多不用的信息」。
         这里只保留三个汇总读数（方法数 / 图谱依据 / 一句话方案摘要），
         以及「流转到网格生成」按钮的可用性判定——这些是选择区没有的信息。 */
      function renderPlan() {
        const ks = planTypes();
        setText('df-plan-count', planCount() + ' 项方法');
        setText('df-plan-sum', ks.length
          ? `当前方案：${ks.length} 项缺陷 · ${planCount()} 项处理方法 · ${planIsDefault() ? '全部默认方法' : '已手工改选'}`
          : '方案为空：勾选处理方法后再确认；默认方法已预选，也可直接点「确认并自动处理」。');
        setText('df-plan-ev', `图谱依据 ${planCount()}/${planCount()}`);
        $('#df-to-mesh').disabled = cleanCount() === 0;
      }

      function renderUpstream() {
        const okN = existNames.filter(f => fileDets(f).length && ['ok', 'fixed'].includes(judgeOf(f))).length;
        const running = D.process.status === 'running';
        const st = running ? '处理执行中' : D.review === 'pass' ? '人工确认通过' : D.review === 'fail' ? '人工确认不通过' : D.review === 'pending' ? '待人工确认' : '未处理';
        setHTML('df-upstream', [
          ['方案方法', planCount(), `${planTypes().length} 类缺陷`],
          ['干净数模', `${cleanCount()}<small>/${existNames.length}</small>`, cleanCount() ? '可一键到网格生成' : '需人工确认通过'],
          ['人工判定', `${okN}<small>/${existNames.length}</small>`, `待确认 ${pendingJudge()} · 有误 ${badJudge()}`],
          ['确认状态', `<span style="font-size:15px">${esc(st)}</span>`, `第 ${D.round} 轮 · ${reviewLabel()}`],
        ].map(x => `<div class="stat-tile"><div class="st-k">${x[0]}</div><div class="st-v">${x[1]}</div><div class="st-s">${esc(x[2])}</div></div>`).join(''));
        const btn = $('#df-to-mesh');
        btn.disabled = cleanCount() === 0;
        btn.title = cleanCount() === 0 ? '需人工确认处理结果通过后才能流转' : '';
        setText('df-to-mesh-note', cleanCount() ? `已生成 ${cleanCount()} 个干净数模，可流转`
          : D.review === 'pending' ? '等待人工确认处理结果' : D.review === 'fail' ? '已回到识别，请换方法再处理' : '处理完成并通过人工确认后可流转');
      }

      function renderProcess() {
        const p = D.process;
        const labels = { idle: '未执行', running: '执行中', done: D.review === 'pass' ? '已通过' : D.review === 'fail' ? '不通过' : '已执行 · 待确认', error: '执行失败' };
        const el = $('#df-run-state');
        el.textContent = labels[p.status] || '未执行';
        el.className = 'chip ' + (p.status === 'running' ? 'blue' : p.status === 'done' ? (D.review === 'pass' ? 'green' : D.review === 'fail' ? 'red' : 'amber') : p.status === 'error' ? 'red' : 'gray');
        if (p.status === 'idle') {
          setHTML('df-run-progress', '<div class="note">尚未执行处理：在上方确认方法后点「确认并自动处理」，执行过程会显示在这里。</div>');
        } else if (p.status === 'error') {
          setHTML('df-run-progress', p.errorHTML || `<div class="note">${esc(p.step || '执行失败')}</div>`);
        } else {
          setHTML('df-run-progress', `<div class="flex between"><span class="note">${esc(p.step || '处理中')}</span><span class="mono">${p.pct}%</span></div>
            <div class="pbar mt6"><i style="width:${p.pct}%"></i></div>` +
            (p.log.length ? `<div class="df-runlog mt8">${p.log.slice(0, 5).map(m => `<div><span class="dot ${p.status === 'running' ? 'live' : 'ok'}"></span>${esc(m)}</div>`).join('')}</div>` : ''));
        }
        setHTML('df-run-result', p.status === 'done'
          ? `<div class="df-compare"><div><span>处理前</span><b>${totalQty()} 处缺陷 · ${visTypes().length} 类</b></div><i>→</i><div><span>本轮执行</span><b>${planCount()} 项处理方法</b></div><i>→</i><div><span>处理后</span><b>${treatedCount()} 处已处理 · ${D.review === 'pass' ? '已确认通过' : D.review === 'fail' ? '人工确认不通过' : '待人工确认'}</b></div></div>`
          : '');
        ['df-confirm', 'df-plan-reset-default', 'df-plan-clear'].forEach(id => {
          const b = $('#' + id); if (b && p.status === 'running') b.disabled = true;
        });
      }

      function renderReview() {
        const p = D.process;
        const showReview = p.status === 'done' || ['pass', 'fail', 'pending'].includes(D.review);
        $('#df-review-card').hidden = !showReview;
        $('#df-review-empty').hidden = showReview || D.review === 'pass';
        setText('df-review-empty-sum', ` 当前方案：${visTypes().length} 类缺陷 · ${planCount()} 项方法（具体见「处理方案」页签）`);
        if (!showReview) { $('#df-review-passed').innerHTML = ''; return; }
        const rc = $('#df-review-chip');
        rc.textContent = reviewLabel();
        rc.className = 'chip ' + (D.review === 'pass' ? 'green' : D.review === 'fail' ? 'red' : 'amber');
        setHTML('df-review-sum', `<div class="df-review-grid">
          <div><span>轮次</span><b>第 ${D.round} 轮</b></div>
          <div><span>处理前</span><b>${totalQty()} 处 / ${visTypes().length} 类</b></div>
          <div><span>本轮方法</span><b>${planCount()} 项</b></div>
          <div><span>处理后</span><b>${treatedCount()} 处已处理</b></div></div>
          <div class="note-line mt8"><span class="ic">✦</span><span>${D.review === 'pass'
            ? '人工已确认处理结果可行：模型状态变为「干净数模」，可流转网格生成。'
            : D.review === 'fail'
              ? '人工已判定处理结果不行：已回到识别环节重新识别，请换用其他处理方法；此路径不进入增量训练。'
              : '必须由人工判定「行 / 不行」，系统不会自动放行。不通过会回到识别换方法，不进入增量训练。'}</span></div>`);
        $('#df-review-pass').disabled = D.review !== 'pending';
        $('#df-review-fail').disabled = D.review !== 'pending';
        setText('df-review-note', D.review === 'pending' ? '请人工确认本轮处理结果' : D.review === 'pass' ? '已放行：可进入网格生成' : '已回到识别环节，请换方法再处理');
        $('#df-review-passed').innerHTML = D.review === 'pass' ? successHTML() : '';
        bindSuccess($('#df-review-passed'));
      }

      function successHTML() {
        const n = cleanCount();
        const repDir = defaultPath('reports_dir', 'data/geometry/reports');
        const list = (D.cleanFiles.length ? D.cleanFiles : existNames.filter(fileClean).map(cleanName)).map(name =>
          `<tr><td class="mono">${esc(name)}</td><td class="mono tiny">PR-${esc(name.replace(/^clean_/, '').replace(/\.step$/, ''))} · ${esc(repDir)}</td></tr>`).join('');
        const lastClean = D.exports.find(x => x.kind === 'clean');
        const info = lastClean ? `<div class="df-clean-export-info"><span class="ic">✓</span><div><b>已导出干净 STEP：${esc(lastClean.out_name)}</b><span>${fmtSize(lastClean.size)} · ${lastClean.simulated ? '模拟口径（已标注）' : '真实复制'}</span><em>${esc(lastClean.out_path)}</em></div></div>` : '';
        return `<section class="card"><div class="card-body">
          <div class="df-review-grid"><div><span>干净数模</span><b>${n} 个</b></div><div><span>轮次</span><b>第 ${D.round} 轮 · 人工确认通过</b></div><div><span>方法</span><b>${planCount()} 项</b></div><div><span>处理记录</span><b>data\\geometry\\reports\\</b></div></div>
          <table class="table-v3 mt10"><thead><tr><th>干净数模</th><th>处理记录</th></tr></thead><tbody>${list}</tbody></table>
          <div class="toolbar mt10"><button class="btn" type="button" id="df-export-clean2">导出 STEP（干净数模）</button>
          <button class="btn primary" type="button" id="df-success-flow2">一键到网格生成 →</button></div>${info}</div></section>`;
      }

      function bindSuccess(scope) {
        const f = scope.querySelector('#df-success-flow2'); if (f) f.onclick = handoff;
        const e = scope.querySelector('#df-export-clean2');
        if (e) e.onclick = () => doExport(D.cleanFiles.length ? D.cleanFiles : existNames.filter(fileClean).map(cleanName), 'clean');
      }

      function renderSuccess() {
        const box = $('#df-success');
        if (D.review !== 'pass' || !cleanCount()) { box.hidden = true; box.innerHTML = ''; return; }
        box.hidden = false;
        box.innerHTML = `${chip('处理成功 · 人工确认通过', 'green')}<b>${cleanCount()} 个干净数模</b><span class="note">可导出 STEP 或一键进入网格生成（见「确认与流转」页签）</span>`;
      }

      function renderRoundLog() {
        const fold = $('#df-roundlog-fold');
        if (fold) fold.open = D.rounds.length > 0;
        const tb = $('#df-roundlog tbody');
        if (tb) tb.innerHTML = D.rounds.map(r => `
          <tr><td class="mono">第 ${r.round} 轮</td>
          <td>${chip(r.result === 'pass' ? '通过' : '不通过', r.result === 'pass' ? 'green' : 'red')}</td>
          <td class="mono">${r.method_count || 0} 项</td><td class="mono">${r.before_count || 0} 处</td>
          <td class="tiny">${esc(r.note || '')}</td><td class="mono tiny">${esc(fmtTime(r.created_at))}</td></tr>`).join('')
          || '<tr><td colspan="6"><span class="note">暂无轮次记录</span></td></tr>';
        // 人工修复流水独立成表：同一轮可多次修复，不占用「每轮一条」的轮次记录
        const ff = $('#df-fixlog-fold');
        if (ff) ff.open = D.manualFixes.length > 0;
        const ft = $('#df-fixlog tbody');
        if (ft) ft.innerHTML = D.manualFixes.map(r => {
          // 接口 /defect/manual-fixes 已把 methods_json 反序列化成 methods 数组；
          // 这里优先用 methods，methods_json 仅作旧数据兜底（早前直接读 methods_json 会全列显示「—」）。
          let ms = Array.isArray(r.methods) ? r.methods : [];
          if (!ms.length) { try { ms = JSON.parse(r.methods_json || '[]'); } catch (e) { } }
          // r.type 是缺陷类型 key（hole/leak…），不是模型 id，不能拿 MODELS 去匹配
          // （匹配不到会退化成英文 key）。复用页面已有的缺陷目录解析函数 typeOf。
          const tname = typeOf(r.type).name || r.type || '—';
          return `<tr><td class="mono">第 ${r.round} 轮</td><td class="mono tiny">${esc(r.file || '—')}</td>
          <td>${esc(tname)}</td>
          <td class="tiny">${esc(ms.join(' / ') || '—')}</td>
          <td>${r.simulated ? chip('流程记录', 'amber') : chip('真实修复', 'green')}</td>
          <td class="tiny">${esc(r.by_user || '')}</td><td class="mono tiny">${esc(fmtTime(r.created_at))}</td></tr>`;
        }).join('') || '<tr><td colspan="7"><span class="note">暂无人工修复记录（在「调起缺陷标注工具 → 人工缺陷修复」中产生）</span></td></tr>';
      }

      /* ---------- train 页签 ---------- */
      /* v3.21 训练闭环四联卡：标注保存位置 → 归属模型（含待回流样本数）→ 一键训练 → 启用去识别。
         每一步都给出真实落盘路径 / 真实模型 id / 真实版本号，不做假展示。
         「启用去识别」直接把当前识别路切到 AI 并跳回识别页签，形成闭合回路。 */
      function renderChain() {
        const box = $('#df-chain'); if (!box) return;
        const mid = D.trainModel;
        const lm = modelOf(mid);
        const pend = D.pendingByModel[mid] || 0;
        const dir = ANNO_DIR() + '\\' + (mid || 'model');
        const running = D.train.status === 'running';
        const active = (lm.versions || []).find(v => v.status === 'active') || {};
        box.innerHTML = `
          <div class="dc-step">
            <div class="dc-n">① 标注数据保存位置</div>
            <div class="dc-b"><code class="dc-path">${esc(dir)}</code>
              <div class="dc-s">标注工具保存后写入 <b>annotation_sample</b> 表（corrected=true），按缺陷类型归到对应模型子目录</div></div>
          </div>
          <div class="dc-arrow">→</div>
          <div class="dc-step">
            <div class="dc-n">② 保存给哪个模型训练</div>
            <div class="dc-b"><b class="dc-model">${esc(lm.name || '—')}</b>
              <div class="dc-s"><span class="mono">${esc(mid || '—')}</span> · 待回流 <b>${pend}</b> 条 · 基线 ${esc(lm.version || '—')}</div></div>
          </div>
          <div class="dc-arrow">→</div>
          <div class="dc-step">
            <div class="dc-n">③ 一键增量训练</div>
            <div class="dc-b"><button class="btn small primary" type="button" id="df-chain-train" data-gate="train" ${pend === 0 || running ? 'disabled' : ''}>${running ? '训练中…' : '训练该模型 →'}</button>
              <div class="dc-s">${pend === 0 ? '该模型暂无待回流样本' : `将消费 ${pend} 条样本生成新版本`}</div></div>
          </div>
          <div class="dc-arrow">→</div>
          <div class="dc-step">
            <div class="dc-n">④ 启用新版本去识别</div>
            <div class="dc-b"><b class="dc-model">${esc(active.version || lm.version || '—')}</b>${active.version ? chip('启用中', 'green') : ''}
              <div class="dc-s">精度 ${(lm.acc || 0).toFixed(1)}% · <button class="btn tiny" type="button" id="df-chain-run">用该模型重新识别 ↻</button></div></div>
          </div>`;
        const tb = box.querySelector('#df-chain-train');
        if (tb) tb.onclick = () => doTrain();
        const rb = box.querySelector('#df-chain-run');
        if (rb) rb.onclick = () => {
          // 闭合回路：回到检测结果页签 → 用启用中的版本重跑
          D.focus = mid;
          switchTab('ident');
          toast(`已回到检测结果，将用 ${lm.name || mid} 的启用版本 ${active.version || lm.version || ''} 重新检测。`, 'ok');
        };
        applyGates(box);
      }

      function renderLoop() {
        const n = D.corrections.length;
        const models = {}; D.corrections.forEach(c => { models[c.type] = 1; });
        const lm = modelOf(D.trainModel);
        const steps = [
          { n: '01', t: '批量识别', d: `${existNames.length} 个几何模型` },
          { n: '02', t: '人工确认识别有误', d: `${badJudge()} 个数模待标注` },
          { n: '03', t: '标注并回流', d: `${n} 条样本` },
          { n: '04', t: '增量再训练', d: lm.name ? lm.name.replace('识别模型', '') : '—' },
          { n: '05', t: '新版本启用', d: `${lm.version || '—'} · ${lm.name ? lm.name.replace('识别模型', '') : '—'}` },
        ];
        setHTML('df-loop-steps', steps.map((s, i) => `<div class="fs ${i < 3 ? 'ok' : 'on'}"><div class="n">${s.n}</div><div class="t">${esc(s.t)}</div><div class="d">${esc(s.d)}</div></div>`).join(''));
        renderChain();
        const ab = $('#df-annotate');
        ab.disabled = badJudge() === 0;
        ab.title = badJudge() === 0 ? '先在缺陷识别结果中人工判定「识别有误」' : '';
        setText('df-annotate-note', badJudge() ? `仅对人工判定「识别有误」的 ${badJudge()} 个数模开放标注；保存后样本回流对应识别模型` : '先在识别结果中人工判定「识别有误」，标注入口才会开放');
        setHTML('df-loop-stats', [
          ['已回流', n, 'corrected=true'],
          ['涉及模型', Object.keys(models).length, '按缺陷归属'],
          ['待训练', D.corrections.filter(c => !c.refluxed).length, '未消费样本'],
          ['最近版本', `<span style="font-size:17px">${esc(lm.version || '—')}</span>`, `${esc(lm.name || '')} · ${(lm.acc || 0).toFixed(1)}%`],
        ].map(x => `<div class="stat-tile"><div class="st-k">${x[0]}</div><div class="st-v">${x[1]}</div><div class="st-s">${esc(x[2])}</div></div>`).join(''));
        setText('df-loop-state', D.train.status === 'running' ? '训练中' : '运行中');
        const vmap = { confirm: '确认缺陷', false: '误报', miss: '漏检补标', label: '类别标错' };
        setHTML('df-reflux', n ? D.corrections.map(c => `
          <tr><td><b class="mono">${esc(c.sample_id)}</b></td><td><div class="tiny">${esc(c.file)}</div></td>
          <td>${esc(c.type_name)}</td><td>${esc(c.model)}</td>
          <td class="tiny">${esc(c.issue || '—')}</td>
          <td>${c.refluxed ? chip('已训练', 'green') : chip('待训练', 'amber')}</td></tr>`).join('')
          : '<tr><td colspan="6"><span class="note">暂无纠错记录：在「识别结果」中判「识别有误」→ 纠正/标注并保存后，自动回流到对应模型。</span></td></tr>');
        setText('df-reflux-chip', `${n} 条 · ${D.corrections.filter(c => !c.refluxed).length} 条待训练`);
      }

      function renderTrain() {
        const sel = $('#df-train-model');
        sel.innerHTML = MODELS.map(m => {
          const p = D.pendingByModel[m.model_id] || 0;
          return `<option value="${esc(m.model_id)}" ${m.model_id === D.trainModel ? 'selected' : ''}>${esc(m.name)} · 待回流 ${p}</option>`;
        }).join('');
        const m = modelOf(D.trainModel);
        const p = D.pendingByModel[D.trainModel] || 0;
        setText('df-train-note', D.train.status === 'running' ? '训练中…' : p === 0 ? '该模型暂无待回流样本'
          : `该模型待回流 ${p} 条 · 基线 ${m.version} · 精度 ${(m.acc || 0).toFixed(1)}%`);
        $('#df-train').disabled = D.train.status === 'running' || p === 0;
        $('#df-train').title = '';
        setText('df-trend-model', m.name || '—');
        const vs = m.versions || [];
        if (vs.length) {
          const best = Math.max(...vs.map(v => v.acc)), worst = Math.min(...vs.map(v => v.acc));
          setText('df-trend-delta', '+' + (best - worst).toFixed(1) + ' pts');
        } else setText('df-trend-delta', '—');
        setHTML('df-trend', '<thead><tr><th>版本</th><th>精度</th><th>F1</th><th>样本</th><th>状态</th><th>日期</th></tr></thead><tbody>' +
          vs.map(v => `<tr><td><b class="mono">${esc(v.version)}</b></td>
            <td style="min-width:150px"><div class="flex" style="gap:8px"><span class="mono">${v.acc.toFixed(1)}%</span><span class="pbar thin grow"><i style="width:${v.acc}%"></i></span></div></td>
            <td class="mono">${(v.f1 || 0).toFixed(3)}</td><td class="mono tiny">${v.samples}</td>
            <td>${chip(v.status === 'active' ? '启用中' : v.status === 'disabled' ? '已停用' : '已归档', v.status === 'active' ? 'green' : 'gray')}</td>
            <td class="mono tiny">${esc(v.trained_at)}</td></tr>`).join('') + '</tbody>');
      }

      function versionRowsHTML(m) {
        return (m.versions || []).map(v => {
          const ops = v.status === 'active'
            ? `<button class="btn tiny" type="button" data-ver-off="${esc(v.version_id)}" data-gate="train">停用</button>`
            : v.status === 'disabled'
              ? `<button class="btn tiny" type="button" data-ver-on="${esc(v.version_id)}" data-gate="train">启用</button>`
              : `<button class="btn tiny" type="button" data-ver-on="${esc(v.version_id)}" data-gate="train">启用</button>
                 <button class="btn tiny" type="button" data-ver-back="${esc(v.version_id)}" data-gate="train">回滚</button>`;
          return `<tr><td><b class="mono">${esc(v.version)}</b></td><td class="mono">${v.acc.toFixed(1)}%</td>
            <td class="mono">${(v.f1 || 0).toFixed(3)}</td><td class="mono tiny">${v.samples}</td>
            <td>${chip(v.status === 'active' ? '启用中' : v.status === 'disabled' ? '已停用' : '已归档', v.status === 'active' ? 'green' : 'gray')}</td>
            <td class="mono tiny">${esc(v.trained_at)}</td><td>${ops}</td></tr>`;
        }).join('');
      }

      function renderVersionPanel() {
        const sel = $('#df-ver-model');
        sel.innerHTML = MODELS.map(m => `<option value="${esc(m.model_id)}" ${m.model_id === D.focus ? 'selected' : ''}>${esc(m.name)}</option>`).join('');
        const m = modelOf(D.focus);
        setHTML('df-version-table', '<thead><tr><th>版本</th><th>精度</th><th>F1</th><th>样本</th><th>状态</th><th>日期</th><th>操作</th></tr></thead><tbody>' + versionRowsHTML(m) + '</tbody>');
        setText('df-ver-count', `${m.name || '—'} · ${(m.versions || []).length} 个版本`);
        bindVersionOps($('#df-version-table'));
        applyGates(root);
      }

      function bindVersionOps(scope) {
        scope.querySelectorAll('[data-ver-on]').forEach(b => b.onclick = () => activateVersion(b.dataset.verOn, false));
        scope.querySelectorAll('[data-ver-back]').forEach(b => b.onclick = () => activateVersion(b.dataset.verBack, true));
        scope.querySelectorAll('[data-ver-off]').forEach(b => b.onclick = async () => {
          try {
            await post(`/models/${encodeURIComponent(b.dataset.verOff)}/disable`, {});
            toast('版本已停用，历史版本保留。', 'warn');
            await refreshModels(); renderVersionPanel(); renderTrain(); syncDrawer();
          } catch (e) { toast(esc(e.message), 'err'); }
        });
      }

      async function activateVersion(vid, isRollback) {
        try {
          await post(`/models/${encodeURIComponent(vid)}/${isRollback ? 'rollback' : 'enable'}`, {});
          toast(`${isRollback ? '已回滚' : '已启用'} <b>${esc(vid.split(':').pop())}</b>；其余模型版本不变。`, isRollback ? 'warn' : 'ok');
          await refreshModels(); renderVersionPanel(); renderTrain(); syncDrawer();
        } catch (e) { toast(esc(e.message), 'err'); }
      }

      async function refreshModels() {
        try {
          const d = await get('/defect/models');
          MODELS.length = 0; MODELS.push(...(d.items || []));
        } catch (e) { }
      }
      async function refreshCorrections() {
        try {
          const d = await get('/defect/corrections');
          D.corrections = d.items || []; D.pendingByModel = d.pending_by_model || {};
        } catch (e) { }
      }
      async function refreshRounds() {
        try { D.rounds = (await get('/defect/rounds')).items || []; } catch (e) { }
        try { D.manualFixes = (await get('/defect/manual-fixes')).items || []; } catch (e) { }
      }
      async function refreshExports() {
        try { D.exports = (await get('/geometry/exports')).items || []; } catch (e) { }
      }

      /* ================= 动作 ================= */
      async function setJudge(f, v) {
        const next = judgeOf(f) === v ? 'none' : v;   // 原型：再点一次撤销
        try {
          const r = await post('/defect/judge', { file: f, verdict: next });
          D.judge = r.judge || {};
          if (next === 'bad') {
            D.process = { status: 'idle', pct: 0, step: '', log: [] };
            D.review = 'none'; D.cleanFiles = [];
            toast('已人工判定「识别有误」：请用该数模的「纠正 / 标注」框选并纠正，保存后样本回流对应识别模型。', 'warn');
          } else if (next === 'ok') {
            toast('已人工确认「识别正确」；为缺陷选择处理方法并执行后即可一键进入网格生成。', 'ok');
          } else {
            toast('已撤销该数模的人工判定，请重新确认。', 'warn');
          }
          renderAll();
        } catch (e) { toast(esc(e.message), 'err'); }
      }

      function openCorrect(d) {
        if (!d) return;
        const t = typeOf(d.type);
        const m = modal(`<h3>纠正识别结果</h3>
          <div class="pf-sub" style="margin-bottom:10px">${esc(d.file)} · ${esc(t.name)}</div>
          <div class="summary-box"><div class="st">原识别</div>
            <div class="list-row"><div class="l"><div class="t">${esc(t.name)} · 置信度 ${(d.confidence || 0).toFixed(2)} · 归属 ${esc(t.model)}</div>
            <div class="d">${esc(d.location)} · 数量 ${d.count}</div></div><span class="chip gray">${esc(detId(d))}</span></div></div>
          <div class="form-grid-3 mt10">
            <label class="field"><span>判定结论</span><select class="select" id="cf-verdict">
              <option value="confirm">确认缺陷</option><option value="false">误报（不是缺陷）</option><option value="miss">漏检（补充类型）</option></select></label>
            <label class="field"><span>缺陷类型（决定回流模型）</span><select class="select" id="cf-type">
              ${CAT.map(x => `<option value="${esc(x.key)}" ${x.key === d.type ? 'selected' : ''}>${esc(x.name)}</option>`).join('')}</select></label>
            <label class="field"><span>数量</span><input class="input" id="cf-count" value="${d.count}"></label>
          </div>
          <label class="field mt8"><span>位置描述</span><input class="input" id="cf-loc" value="${esc(d.location)}"></label>
          <label class="field mt8"><span>纠错备注</span><input class="input" id="cf-note" placeholder="例如：尾段对接环实际为 2 处，第 3 处是识别重复"></label>
          <div class="note-line mt10"><span class="ic">✦</span><span>保存即回流 <b id="cf-target-model">${esc(t.model)}</b> 的标注样本（${esc(ANNO_DIR())}，corrected=true），并进入该模型的增量训练样本池。</span></div>
          <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" id="cf-save">保存并回流</button></div>`, { wide: true });
        m.el.querySelector('[data-x]').onclick = m.close;
        m.el.querySelector('#cf-type').onchange = e => {
          m.el.querySelector('#cf-target-model').textContent = typeOf(e.target.value).model;
        };
        m.el.querySelector('#cf-save').onclick = async () => {
          const count = parseInt(m.el.querySelector('#cf-count').value, 10);
          if (isNaN(count) || count < 0) { toast('数量需为不小于 0 的整数。', 'warn'); return; }
          const newType = m.el.querySelector('#cf-type').value;
          try {
            const r = await post('/defect/correct', {
              file: d.file, type: newType, verdict: m.el.querySelector('#cf-verdict').value,
              count, location: m.el.querySelector('#cf-loc').value.trim() || d.location,
              note: m.el.querySelector('#cf-note').value.trim(),
            });
            d.type = newType; d.corrected = true; d.count = count;
            D.judge = r.judge || D.judge;
            D.review = 'none'; D.process = { status: 'idle', pct: 0, step: '', log: [] };
            m.close();
            await refreshCorrections();
            toast(`纠正已回流到 <b>${esc(r.model)}</b>（样本 +1），可对该模型增量再训练。`, 'ok');
            renderAll();
          } catch (e) { toast(esc(e.message), 'err'); }
        };
      }

      /* 缺陷标注工具 = 平台自建轻交互示例工具（独立组件 defect-annotate.js）。
         工具内可：展示已知缺陷 / 框选标注缺陷数据 / 人工修复缺陷（复用缺陷处理方法）。
         与部件识别不同：部件的标注工具是 GridStar，走调起而非本地画布。 */
      async function openAnnotate(d) {
        await defectAnnotateTool({
          focus: d ? { file: d.file, type: d.type } : null,
          onSaved: async () => {
            try {
              const st2 = await get('/defect/state');
              D.detections = st2.detections || D.detections;
              D.judge = st2.judge || D.judge;
              D.review = st2.review || 'none';
              D.process = { status: 'idle', pct: 0, step: '', log: [] };
              await refreshCorrections();
              // 人工修复流水必须一起刷新：工具内「执行人工修复」写的是 defect_manual_fix 独立表，
              // /defect/state 虽也带 manualFixes，但这里只取了 detections/judge，不刷就看不到新记录。
              await refreshRounds();
              renderAll();
            } catch (e) { renderAll(); }
          },
        });
      }

      async function runBatch(auto) {
        if (!D.dir) { toast('先导入数模目录。', 'warn'); return; }
        if (!D.selected.length) { toast('先在「检测设置」里勾选至少 1 类缺陷。', 'warn'); return; }
        const sandbox = D.engine === '1';
        const single = D.recMode === 'single';
        const files = single ? (D.target ? [D.target] : []) : existNames;
        if (!files.length) { toast(single ? '请选择一个检测对象。' : '目录下没有可检测的数模文件。', 'warn'); return; }
        if (!auto) { D.loopback = false; D.review = 'none'; D.process = { status: 'idle', pct: 0, step: '', log: [] }; }
        D.batch = { status: 'running', done: 0, total: files.length };
        logPush('task', `缺陷检测启动 · ${files.length} 个数模 · ${D.selected.length} 类 · ${sandbox ? '沙箱' : '真实'}模式`);
        renderOpbar(); renderLog(); renderLoopbar();
        // 视觉进度：逐文件推进（后端为同步识别，进度条为展示口径）
        let i = 0;
        const timer = setInterval(() => {
          i = Math.min(i + 1, files.length - 1);
          D.batch.done = i;
          logPush('progress', `${files[i]} · 推理中 · 累计 ${i}/${files.length} 个模型`);
          renderOpbar(); renderLog();
        }, 260);
        // 识别期间切页也要停表：原来只在成功/失败分支 clearInterval，
        // 中途导航会让 260ms 定时器永久向已卸载 DOM 写进度。
        onCleanup(() => clearInterval(timer));
        try {
          const r = await post('/defect/identify', {
            dir: D.dir, files, models: D.selected, sandbox, round: D.round,
            route: D.route, rules: D.ruleSel, thresholds: D.thresholds || {},
          });
          clearInterval(timer);
          D.detections = r.detections || [];
          D.checks = r.checks || [];
          D.plan = JSON.parse(JSON.stringify(r.default_plan || {}));
          D.judge = {}; D.review = D.loopback ? 'fail' : 'none';
          D.cleanFiles = []; D.sandbox = !!r.sandbox;
          D.process = { status: 'idle', pct: 0, step: '', log: [] };
          D.batch = { status: 'done', done: files.length, total: files.length };
          D.fileSel = files.slice();
          // 几何路命中的缺陷类型不在 AI 模型勾选内时，自动补进可见集合，避免结果被过滤掉
          if (D.route !== 'ai') {
            const need = [...new Set(D.detections.map(d => d.type))];
            need.forEach(k => { if (!D.selected.includes(k)) D.selected.push(k); });
          }
          logPush('task', `缺陷检测完成 · ${r.file_count} 个数模 · ${r.defect_count} 处 · ${r.type_count} 类 · 默认方法已预选`);
          toast(`检测完成：${r.file_count} 个数模，共 ${r.defect_count} 处缺陷、${r.type_count} 类。`, 'ok');
          const agg = $('#df-aggcard');
          if (agg) { agg.scrollIntoView({ block: 'start', behavior: 'smooth' }); agg.style.outline = '2px solid #364fc3'; setTimeout(() => agg.style.outline = '', 1600); }
        } catch (e) {
          clearInterval(timer);
          D.batch = {
            status: 'error', done: 0, total: files.length,
            errorHTML: failureCardHTML({ code: e.code || 'ERROR', message: e.message, evidence: e.detail ? JSON.stringify(e.detail) : '' }, ''),
          };
          logPush('task', `识别失败 · ${e.code || 'ERROR'} · ${e.message}`);
          toast(`识别失败：${esc(e.message)}（可切换沙箱模式验证流程）`, 'err');
        }
        renderAll();
      }

      async function executePlan() {
        if (D.process.status === 'running') return;
        if (D.review === 'pending') { toast('处理已完成，请先在「确认与流转」人工确认「行 / 不行」。', 'warn'); return; }
        if (D.review === 'pass') { toast('本轮已人工确认通过，可直接流转网格生成。', 'ok'); return; }
        if (!planCount()) { toast('还没有选择处理方法：可直接使用默认方法或手工勾选。', 'warn'); return; }
        const miss = missingTypes().length;
        if (miss) { toast(`还有 <b>${miss}</b> 项缺陷未选处理方法，补齐后再确认。`, 'warn'); return; }
        D.review = 'none'; D.loopback = false;
        D.process = { status: 'running', pct: 8, step: '准备执行处理方案', log: [`准备执行 · ${planCount()} 项处理方法`] };
        renderProcess(); renderMethodPicker();
        const steps = ['校验处理方法与缺陷覆盖', `执行几何修复：${planCount()} 项处理方法`, '复检自由边与缺陷残留', '生成本轮处理结果'];
        let i = 0;
        const timer = setInterval(() => {
          D.process.pct = Math.min(92, D.process.pct + 28);
          D.process.step = steps[Math.min(i, steps.length - 1)];
          D.process.log.unshift(D.process.step + ' · ' + D.process.pct + '%');
          i++; renderProcess();
        }, 420);
        onCleanup(() => clearInterval(timer));  // 处理期间切页同样停表
        try {
          const before = totalQty();
          const r = await post('/defect/plan/execute', {
            plan: D.plan, cleanFiles: existNames.map(cleanName), cleanDir: EXPORT_DIR(),
            before, round: D.round, real: false,
          });
          clearInterval(timer);
          D.process = { status: 'done', pct: 100, step: '处理完成，等待人工确认', log: ['处理完成 · 等待人工确认「行 / 不行」'] };
          D.review = 'pending';
          logPush('task', `处理执行完成 · ${r.method_count} 项方法 · 前 ${r.before_count} 处 → 后 ${r.after_count} 处（流程口径）`);
          toast('处理完成，已自动进入「确认与流转」，请人工确认「行 / 不行」。', 'ok');
          renderAll();
          setTimeout(() => switchTab('review'), 500);
        } catch (e) {
          clearInterval(timer);
          D.process = { status: 'error', pct: 0, step: e.message, log: [], errorHTML: failureCardHTML({ code: e.code || 'ERROR', message: e.message }, '') };
          toast(esc(e.message), 'err');
          renderProcess();
        }
      }

      async function reviewPass() {
        if (D.review !== 'pending') return;
        if (badJudge() > 0) {
          toast(`还有 ${badJudge()} 个数模被人工判定识别有误：请先标注回流或重新识别，再确认处理结果。`, 'warn');
          return;
        }
        // 原型口径：未判定的文件自动视为识别正确
        for (const f of existNames) {
          if (fileDets(f).length && judgeOf(f) === 'pending') {
            try { const r = await post('/defect/judge', { file: f, verdict: 'ok' }); D.judge = r.judge || D.judge; } catch (e) { }
          }
        }
        try {
          const r = await post('/defect/review', {
            verdict: 'pass', cleanFiles: existNames.filter(fileClean).map(cleanName), note: '人工确认通过',
          });
          D.review = 'pass'; D.cleanFiles = r.cleanFiles || []; D.loopback = false;
          await refreshRounds();
          logPush('task', `人工确认通过 · 第 ${D.round} 轮 · ${r.clean_count} 个干净数模放行`);
          toast(`人工确认通过：<b>${r.clean_count} 个干净数模</b>，可一键进入网格生成。`, 'ok');
          renderAll();
        } catch (e) { toast(esc(e.message), 'err'); }
      }

      async function reviewFail() {
        if (D.review !== 'pending') return;
        const m = modal(`<h3>确认不通过（不行）</h3>
          <div class="pf-sub" style="margin-bottom:10px">不通过会回到识别环节开启新一轮（第 ${D.round + 1} 轮），换方法再处理；此路径不进入增量训练。</div>
          <label class="field"><span>不通过原因（写入轮次记录）</span>
          <input class="input" id="rf-reason" placeholder="例如：孔洞未封净，换 Shrink Wrap 再来"></label>
          <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button>
          <button class="btn primary" id="rf-ok" style="background:#b42318;border-color:#b42318">确认不通过 · 回识别</button></div>`);
        m.el.querySelector('[data-x]').onclick = m.close;
        m.el.querySelector('#rf-ok').onclick = async () => {
          const reason = m.el.querySelector('#rf-reason').value.trim() || '人工确认不通过，换方法再处理';
          m.close();
          try {
            const r = await post('/defect/review', { verdict: 'fail', reason });
            D.review = 'fail'; D.round = r.round; D.loopback = true; D.loopReason = reason;
            D.process = { status: 'idle', pct: 0, step: '', log: [] };
            D.cleanFiles = []; D.plan = {};
            await refreshRounds();
            logPush('task', `人工确认不通过 · 回到识别 · 第 ${D.round} 轮${r.new_defect_name ? ' · 预计新增 ' + r.new_defect_name : ''}`);
            toast(`人工确认不通过：已回到识别环节（第 ${D.round} 轮），自动重新识别。处理不通过不进入增量训练。`, 'warn');
            renderAll();
            switchTab('ident');
            setTimeout(() => runBatch(true), 380);
          } catch (e) { toast(esc(e.message), 'err'); }
        };
      }

      async function doExport(names, kind) {
        if (!names.length) { toast('没有可导出的数模。', 'warn'); return; }
        try {
          const r = await post('/geometry/export-step', { files: names, kind });
          await refreshExports();
          const sim = (r.items || []).filter(x => x.simulated).length;
          toast(`${kind === 'clean' ? '干净数模' : '导入原件'}已导出 <b>${(r.items || []).length} 个 STEP</b>${sim ? ` · ${sim} 个为模拟 STEP（无转换内核，已标注）` : ' · 真实 STEP 复制'}`, 'ok');
          renderExports(); renderSuccess(); renderReview();
        } catch (e) { toast('导出失败：' + esc(e.message), 'err'); }
      }

      async function handoff() {
        if (D.review !== 'pass') { toast('必须先由人工确认处理结果「行」，才能流转网格生成。', 'warn'); return; }
        const files = D.cleanFiles.length ? D.cleanFiles : existNames.filter(fileClean).map(cleanName);
        if (!files.length) { toast('还没有干净数模：请人工确认识别正确并完成处理与确认。', 'warn'); return; }
        try {
          await post('/flow/context/handover', { from: 'defect', cleanFiles: files, cleanDir: EXPORT_DIR(), skip_stages: ['watertight'], verify_only: true });
          toast(`已携带 <b>${files.length} 个干净数模</b> 流转到网格生成。`, 'ok');
          setTimeout(() => go('mesh', { tab: 'part' }), 320);
        } catch (e) { toast(esc(e.message), 'err'); }
      }

      async function doTrain() {
        if (D.train.status === 'running') return;
        const p = D.pendingByModel[D.trainModel] || 0;
        if (!p) { toast('该模型暂无待回流样本，先纠正识别结果。', 'warn'); return; }
        const lr = parseFloat($('#df-train-lr').value);
        const bs = parseInt($('#df-train-bs').value, 10);
        const epochs = parseInt($('#df-train-epoch').value, 10);
        if (!(lr > 0 && lr <= 0.1)) { toast('学习率需大于 0 且不超过 0.1。', 'warn'); return; }
        if (!(bs >= 1 && bs <= 512)) { toast('批大小需在 1–512 之间。', 'warn'); return; }
        try {
          const r = await post('/defect/train', { model: D.trainModel, epochs, lr, batch_size: bs });
          D.train = { status: 'running', runId: r.run_id };
          setHTML('df-train-log', '');
          trainLog('task', `TRAIN 启动 · ${r.base_model} ${r.baseline_version} → ${r.target_version} · 待回流 ${r.pending_samples} 条 · lr ${lr} · bs ${bs} · epochs ${epochs}`);
          renderLoop(); renderTrain();
          pollTrain(r.run_id);
        } catch (e) { toast(esc(e.message), 'err'); }
      }

      function trainLog(ty, msg) {
        const lg = $('#df-train-log'); if (!lg) return;
        const d = document.createElement('div');
        d.className = 'evt';
        d.innerHTML = `<span class="t">${nowHM()}</span><span class="ty ${ty}">${ty}</span><span class="m">${esc(msg)}</span>`;
        lg.insertBefore(d, lg.firstChild);
      }

      let trainTimer = null;
      function pollTrain(rid) {
        clearInterval(trainTimer);
        trainTimer = setInterval(async () => {
          try {
            const r = await get('/training/runs/' + rid);
            if (r.epoch) trainLog('metric', `epoch ${r.epoch}/${r.epochs} · loss ${r.loss ?? '—'}（登记口径模拟）`);
            if (r.status === 'completed') {
              clearInterval(trainTimer);
              D.train = { status: 'idle', runId: null };
              await refreshModels(); await refreshCorrections();
              trainLog('task', `训练完成 · ${r.base_model} ${r.target_version} · 新版本已自动启用（指标为登记口径）`);
              toast(`增量再训练完成：<b>${esc(r.base_model)} ${esc(r.target_version)}</b> 已启用。`, 'ok');
              const lg = $('#df-train-log');
              if (lg) {
                const row = document.createElement('div');
                row.className = 'evt';
                row.innerHTML = `<span class="t">${nowHM()}</span><span class="ty task">task</span><span class="m">建议用新版本重新识别：</span>`;
                const btn = document.createElement('button');
                btn.className = 'btn tiny primary'; btn.textContent = '用新版本重新识别 →';
                btn.onclick = () => { switchTab('ident'); setTimeout(() => runBatch(true), 260); };
                row.querySelector('.m').appendChild(btn);
                lg.insertBefore(row, lg.firstChild);
              }
              renderAll();
            } else if (r.status === 'failed') {
              clearInterval(trainTimer);
              D.train = { status: 'idle', runId: null };
              trainLog('task', '训练失败：' + (r.reason || '未知原因'));
              toast('训练失败：' + esc(r.reason || ''), 'err');
              renderLoop(); renderTrain();
            }
          } catch (e) { clearInterval(trainTimer); D.train = { status: 'idle', runId: null }; }
        }, 900);
        onCleanup(() => clearInterval(trainTimer));
      }

      /* ---------- 目录选择（服务端枚举 + 手动输入） ---------- */
      function openDirPicker() {
        const m = modal(`<h3>导入数模目录</h3>
          <div class="pf-sub" style="margin-bottom:10px">对目录下的一批几何模型批量识别（服务端真实枚举）</div>
          <div class="pf-form">
            <label class="field" style="grid-column:1/-1"><span>已选路径（可手动输入绝对路径）</span>
              <input class="input" id="dir-path" value="${esc(D.dir)}"></label>
          </div>
          <div class="toolbar mt8"><button class="btn tiny" id="dir-up">上一级</button>
            <button class="btn tiny" id="dir-demo">GridStar demo 目录</button><span class="note" id="dir-cur"></span></div>
          <div class="pf-scroll mt8" id="dir-list" style="max-height:260px"></div>
          <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button>
            <button class="btn primary" id="dir-ok">使用此目录</button></div>`, { wide: true });
        m.el.querySelector('[data-x]').onclick = m.close;
        const input = m.el.querySelector('#dir-path');
        async function load(path) {
          try {
            const d = await post('/directories/pick', { start_dir: path });
            m.el.querySelector('#dir-cur').textContent = '当前：' + d.current;
            input.value = d.current;
            m.el.querySelector('#dir-list').innerHTML = (d.items || []).map(x =>
              `<div class="list-row"><div class="l"><div class="t mono" style="font-size:11px">${esc(x.name)}</div>
               <div class="d">${esc(x.path)}</div></div><button class="btn tiny" data-dir="${esc(x.path)}">进入</button></div>`).join('')
              || '<div class="note">该目录下没有子目录；可直接使用当前路径。</div>';
            m.el.querySelectorAll('[data-dir]').forEach(b => b.onclick = () => load(b.dataset.dir));
          } catch (e) { toast(esc(e.message), 'err'); }
        }
        m.el.querySelector('#dir-up').onclick = () => {
          const p = input.value.replace(/[\\/]+$/, '');
          const idx = Math.max(p.lastIndexOf('\\'), p.lastIndexOf('/'));
          load(idx > 2 ? p.slice(0, idx) : p);
        };
        m.el.querySelector('#dir-demo').onclick = () => load(geo.demo_dir || D.dir);
        m.el.querySelector('#dir-ok').onclick = async () => {
          const path = input.value.trim();
          if (!path) { toast('请选择一个几何目录。', 'warn'); return; }
          D.dir = path;
          try { await patch('/defect/state', { dir: path }); } catch (e) { }
          // 重新扫描该目录文件（geometry/files 固定扫 demo 目录，这里用 import 校验手动路径）
          m.close();
          toast('几何目录已选择：' + esc(path) + '（识别时按该目录扫描）', 'ok');
          renderOpbar();
        };
        load(D.dir || geo.demo_dir);
      }

      /* ---------- 识别设置抽屉（模型多选 + 版本管理，与 train 页签同源） ---------- */
      let drawerApi = null;
      function syncDrawer() {
        if (!drawerApi || !drawerApi.el.isConnected) return;
        const el = drawerApi.el;
        const chipEl = el.querySelector('#df-sel-chip');
        if (chipEl) chipEl.textContent = `已选模型 ${D.selected.length}/11`;
        const v2 = el.querySelector('#df-ver-model2'), t2 = el.querySelector('#df-version-table2');
        if (v2 && t2) {
          v2.innerHTML = MODELS.map(m => `<option value="${esc(m.model_id)}" ${m.model_id === D.focus ? 'selected' : ''}>${esc(m.name)}</option>`).join('');
          t2.innerHTML = '<thead><tr><th>版本</th><th>精度</th><th>F1</th><th>样本</th><th>状态</th><th>日期</th><th>操作</th></tr></thead><tbody>' + versionRowsHTML(modelOf(D.focus)) + '</tbody>';
          bindVersionOps(t2);
          const c2 = el.querySelector('#df-ver-count2');
          if (c2) c2.textContent = `${modelOf(D.focus).name || '—'} · ${(modelOf(D.focus).versions || []).length} 个版本`;
        }
        el.querySelectorAll('[data-df-pick]').forEach(cb => {
          cb.checked = D.selected.includes(cb.dataset.dfPick);
        });
        applyGates(el);
      }

      function openDrawer() {
        drawerApi = drawer({
          title: '识别设置（专用识别模型 + 版本管理）',
          sub: '低频配置收纳于此；不改设置可直接开始批量识别',
          wide: true,
          body: `
          <section class="card">
            <div class="card-head"><div><h2 class="card-title">专用识别模型（按 11 类缺陷拆分）</h2>
              <div class="card-sub">识别前勾选本次启用的模型；结果只来自所选模型</div></div>
              <span class="chip blue" id="df-sel-chip">—</span></div>
            <div class="card-body">
              <div class="toolbar">
                <button class="btn tiny" type="button" id="df-sel-all">全选</button>
                <button class="btn tiny" type="button" id="df-sel-none">清空</button>
                <span class="grow"></span>
                <select class="select" id="df-sel-type" style="max-width:190px">${CAT.map(t => `<option value="${esc(t.key)}">${esc(t.name)}</option>`).join('')}</select>
                <button class="btn tiny" type="button" id="df-sel-type-btn">选中该类型</button>
              </div>
              <div class="df-model-grid mt8" id="df-models">${MODELS.map(m => `
                <div class="df-m">
                  <input type="checkbox" data-df-pick="${esc(m.model_id)}" ${D.selected.includes(m.model_id) ? 'checked' : ''} aria-label="本次识别启用 ${esc(m.name)}">
                  <div class="dfm-t"><b>${esc(m.name)}</b><span class="mono">${esc(m.defect)} · ${esc(m.version)} · ${m.train_samples} 样本</span></div>
                  <span class="dfm-acc">${(m.acc || 0).toFixed(1)}%</span>
                  ${chip(m.available ? '权重就绪' : '权重未提供', m.available ? 'green' : 'gray')}
                  <button class="btn tiny" type="button" data-df-ver="${esc(m.model_id)}">版本</button>
                </div>`).join('')}</div>
              <div class="df-drawer-note">11 类专用模型权重未提供：真实识别返回 MODEL_MISSING，沙箱模式用于流程验证（产物明确标注）。</div>
            </div>
          </section>
          <section class="card mt10">
            <div class="card-head"><div><h2 class="card-title">版本管理（按模型独立）</h2>
              <div class="card-sub">与模型训练页签版本区同源；切换只影响该类型（真实模型库）</div></div>
              <span class="chip blue" id="df-ver-count2">—</span></div>
            <div class="card-body">
              <label class="field"><span>识别模型</span><select class="select" id="df-ver-model2"></select></label>
              <div class="table-scroll mt8" style="max-height:220px"><table class="table-v3" id="df-version-table2"></table></div>
            </div>
          </section>`,
          footer: '<button class="btn" type="button" id="df-drawer-cancel">关闭</button><button class="btn primary" type="button" id="df-drawer-save">保存并重新识别</button>',
          onMount(el, api) {
            el.querySelectorAll('[data-df-pick]').forEach(cb => cb.onchange = () => {
              const id = cb.dataset.dfPick, i = D.selected.indexOf(id);
              if (cb.checked && i < 0) D.selected.push(id);
              if (!cb.checked && i >= 0) D.selected.splice(i, 1);
              patch('/defect/state', { models: D.selected }).catch(() => { });
              syncDrawer(); renderBadges(); renderOpbar();
            });
            el.querySelector('#df-sel-all').onclick = () => { D.selected = CAT.map(t => t.key); patch('/defect/state', { models: D.selected }).catch(() => { }); syncDrawer(); renderBadges(); renderOpbar(); toast('已全选 11 个识别模型。', 'ok'); };
            el.querySelector('#df-sel-none').onclick = () => { D.selected = []; patch('/defect/state', { models: D.selected }).catch(() => { }); syncDrawer(); renderBadges(); renderOpbar(); toast('已清空识别模型选择。', 'warn'); };
            el.querySelector('#df-sel-type-btn').onclick = () => {
              const k = el.querySelector('#df-sel-type').value;
              D.selected = [k]; patch('/defect/state', { models: D.selected }).catch(() => { });
              syncDrawer(); renderBadges(); renderOpbar();
              toast(`仅选择「${typeOf(k).name}」识别模型。`, 'ok');
            };
            el.querySelectorAll('[data-df-ver]').forEach(b => b.onclick = () => {
              D.focus = b.dataset.dfVer; syncDrawer();
              el.querySelector('#df-ver-model2').scrollIntoView({ block: 'nearest' });
            });
            el.querySelector('#df-ver-model2').onchange = e => { D.focus = e.target.value; syncDrawer(); };
            el.querySelector('#df-drawer-cancel').onclick = api.close;
            el.querySelector('#df-drawer-save').onclick = () => {
              api.close();
              toast(`识别设置已保存（${D.selected.length} 个模型），按当前设置重新识别。`, 'ok');
              runBatch(false);
            };
            syncDrawer();
          },
        });
      }

      /* ---------- 方法参考弹窗 ----------
         v3.24 #69：这里就是「缺陷名称 + 处理方法」的落点，分两个页签：
           platform 平台可识别缺陷（11 类，来自 /defect/methods，带影响与默认方法）
           aero     航空航天流体缺陷定义（18 条，来自用户提供的定义表 /defect/definitions）
         第二个页签按用户「其他多余的不要」只列：名称 / 处理技术族 / 代表工具命令 /
         平台是否已能识别（covered）。表里的定义、详细描述、参数等级、产生原因等一律不搬。 */
      /* 注意：本文件用的是原型口径的 .chip（green/amber/blue），不是 core.js 的 .pf-pill（ok/warn）。 */
      const rchip = (t, c = '') => `<span class="chip ${c}">${esc(t)}</span>`;
      function defsRows(list) {
        if (!list.length) return '<tr><td colspan="5"><div class="pf-empty">该筛选下暂无条目</div></td></tr>';
        return list.map(x => `<tr>
          <td><b>${esc(x.name)}</b><div class="tiny">${esc(x.group)} · ${esc(x.group_name)}</div></td>
          <td>${x.covered
            ? `${rchip('可识别', 'green')}<div class="tiny" style="margin-top:3px">${esc(x.platform_type)}</div>`
            : `${rchip('待接入', 'amber')}<div class="tiny" style="margin-top:3px">${x.kind === 'feature' ? '物理特征，非缺陷' : '尚无识别判据'}</div>`}</td>
          <td><span class="df-fam">${esc(x.family)}</span></td>
          <td><div class="df-method-flat">${(x.methods || []).length
            ? x.methods.map(mm => `<span class="df-mtag${mm.default ? ' on' : ''}" title="${esc(mm.desc)}">${esc(mm.name)}${mm.default ? '<i>默认</i>' : ''}</span>`).join('')
            : '<span class="tiny">—</span>'}</div></td>
          <td class="tiny df-tools">${x.tools.map(t => `<span class="df-tool">${esc(t)}</span>`).join('')}</td>
        </tr>`).join('');
      }
      function openFixRef() {
        const s = DEFS_SUM || { total: DEFS.length, covered: 0, pending: 0, groups: [] };
        const m = modal(`<h3>方法参考 · 缺陷名称与处理方法</h3>
          <div class="df-ref-tabs">
            <button class="df-ref-tab on" data-reftab="platform">平台可识别缺陷<span>${CAT.length}</span></button>
            <button class="df-ref-tab" data-reftab="aero">航空航天流体缺陷定义<span>${s.total}</span></button>
          </div>
          <div data-refpane="platform">
            <div class="pf-sub" style="margin-bottom:10px">带「默认」的为该类缺陷的预选方法（权威目录 /defect/methods：11 类 / 36 方法条目 / 13 默认）</div>
            <div class="df-fixref-pop table-scroll">
              <table class="table-v3" id="df-fix-table">
                <thead><tr><th style="width:150px">缺陷类型</th><th style="width:190px">对仿真的影响</th><th>可用处理方法（默认项已预选）</th></tr></thead>
                <tbody>${CAT.map(t => {
                  const n = visible().filter(d => d.type === t.key).length;
                  return `<tr><td><b>${esc(t.name)}</b><div class="tiny mono">${esc(t.model)}</div><div class="tiny">命中 ${n} 项</div></td>
                    <td class="df-impact">${esc(t.impact)}</td>
                    <td><div class="df-method-flat">${(t.methods || []).map(mm =>
                      `<span class="df-mtag${mm.default ? ' on' : ''}" title="${esc(mm.desc)}">${esc(mm.name)}${mm.default ? '<i>默认</i>' : ''}</span>`).join('')}</div></td></tr>`;
                }).join('')}</tbody>
              </table>
            </div>
          </div>
          <div data-refpane="aero" hidden>
            <div class="df-def-bar">
              <span class="df-def-stat">${rchip('共 ' + s.total + ' 条', 'blue')}${rchip('平台可识别 ' + s.covered, 'green')}${rchip('待接入 ' + s.pending, 'amber')}</span>
              <select class="select" id="df-def-group" style="max-width:210px">
                <option value="">全部分组</option>
                ${(s.groups || []).map(g => `<option value="${esc(g.code)}">${esc(g.code)} ${esc(g.name)}（${g.count}）</option>`).join('')}
              </select>
              <select class="select" id="df-def-cover" style="max-width:150px">
                <option value="">全部覆盖状态</option><option value="1">仅平台可识别</option><option value="0">仅待接入</option>
              </select>
            </div>
            <div class="df-fixref-pop table-scroll">
              <table class="table-v3" id="df-def-table">
                <thead><tr><th style="width:150px">缺陷 / 特征名称</th><th style="width:104px">平台识别</th><th style="width:118px">处理技术族</th><th style="width:250px">平台可用处理方法</th><th>代表工具 / 命令</th></tr></thead>
                <tbody id="df-def-body">${defsRows(DEFS)}</tbody>
              </table>
            </div>
            <div class="tiny mt8">来源：${esc(defsD.source || '几何缺陷与特征定义分类（航空航天流体）')}。只保留名称与处理方法；「待接入」为平台尚未提供识别判据的条目，不伪报能力。</div>
          </div>
          <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>关闭</button></div>`, { wide: true });
        m.el.querySelector('[data-x]').onclick = m.close;
        m.el.querySelectorAll('[data-reftab]').forEach(b => b.onclick = () => {
          const k = b.dataset.reftab;
          m.el.querySelectorAll('[data-reftab]').forEach(x => x.classList.toggle('on', x === b));
          m.el.querySelectorAll('[data-refpane]').forEach(p => p.hidden = p.dataset.refpane !== k);
        });
        const paintDefs = () => {
          const g = m.el.querySelector('#df-def-group').value;
          const c = m.el.querySelector('#df-def-cover').value;
          const list = DEFS.filter(x => (!g || x.group === g) && (c === '' || String(x.covered ? 1 : 0) === c));
          m.el.querySelector('#df-def-body').innerHTML = defsRows(list);
        };
        m.el.querySelector('#df-def-group').onchange = paintDefs;
        m.el.querySelector('#df-def-cover').onchange = paintDefs;
      }

      /* ---------- v3.22 检测设置弹窗 ----------
         用户口径：「那些小的字一些没必要的，你可以不要或者用弹窗的形式」。
         原来常驻操作条上的「识别模式 / 识别对象 / 识别引擎」三个下拉，
         以及独立的「识别设置」抽屉、「判据设置」按钮，全部收进这一个弹窗。 */
      function openSettings() {
        document.querySelectorAll('#modals .pf-overlay').forEach(w => {
          const h = w.querySelector('h3');
          if (h && h.textContent.indexOf('检测设置') === 0) w.remove();
        });
        const m = modal(`<h3>检测设置</h3>
          <div class="pf-form">
            <label class="field"><span>检测范围</span>
              <select class="select" id="st-mode"><option value="batch">整个目录</option><option value="single">仅一个数模</option></select></label>
            <label class="field"><span>检测对象（仅单个时生效）</span>
              <select class="select" id="st-target">${existNames.map(n => `<option value="${esc(n)}">${esc(n)}</option>`).join('')}</select></label>
            <label class="field"><span>运行口径</span>
              <select class="select" id="st-engine"><option value="1">沙箱流程（无真实权重，产物明确标注）</option><option value="0">真实模型（缺权重返回 MODEL_MISSING）</option></select></label>
            <label class="field"><span>本次检测的缺陷类别</span>
              <select class="select" id="st-count" disabled><option>${D.selected.length} / ${CAT.length} 类</option></select></label>
          </div>
          <div class="pf-sub mt10">按缺陷类别勾选检测项；阈值判据属低频配置，一般不用改。</div>
          <div class="df-set-kinds mt8" id="st-kinds">${CAT.map(t => `
            <label class="df-set-kind" style="${kindStyle(t.key)}">
              <input type="checkbox" data-st-kind="${esc(t.key)}" ${D.selected.includes(t.key) ? 'checked' : ''}>
              <span class="sk-ic">${thumb(t.key)}</span><b>${esc(t.name)}</b>
            </label>`).join('')}</div>
          <div class="toolbar mt8">
            <button class="btn tiny" id="st-all">全选</button>
            <button class="btn tiny" id="st-none">清空</button>
            <span class="grow"></span>
            <button class="btn small" id="st-models">模型与版本管理 ⚙</button>
            <button class="btn small" id="st-rules">阈值判据 ⚙</button>
          </div>
          <div class="pf-actions mt10" style="justify-content:flex-end">
            <button class="btn" data-x>取消</button>
            <button class="btn primary" id="st-save">保存设置</button></div>`, { wide: true });
        const el = m.el;
        el.querySelector('#st-mode').value = D.recMode;
        el.querySelector('#st-target').value = D.target || existNames[0] || '';
        el.querySelector('#st-engine').value = D.engine;
        const syncCount = () => {
          const n = [...el.querySelectorAll('[data-st-kind]')].filter(x => x.checked).length;
          el.querySelector('#st-count').innerHTML = `<option>${n} / ${CAT.length} 类</option>`;
        };
        el.querySelectorAll('[data-st-kind]').forEach(cb => cb.onchange = syncCount);
        el.querySelector('#st-all').onclick = () => { el.querySelectorAll('[data-st-kind]').forEach(x => x.checked = true); syncCount(); };
        el.querySelector('#st-none').onclick = () => { el.querySelectorAll('[data-st-kind]').forEach(x => x.checked = false); syncCount(); };
        el.querySelector('#st-mode').onchange = e => { el.querySelector('#st-target').disabled = e.target.value !== 'single'; };
        el.querySelector('#st-target').disabled = D.recMode !== 'single';
        el.querySelector('#st-models').onclick = () => { m.close(); openDrawer(); };
        el.querySelector('#st-rules').onclick = () => { m.close(); openRules(); };
        el.querySelector('[data-x]').onclick = m.close;
        el.querySelector('#st-save').onclick = () => {
          D.selected = [...el.querySelectorAll('[data-st-kind]')].filter(x => x.checked).map(x => x.dataset.stKind);
          D.recMode = el.querySelector('#st-mode').value;
          D.target = el.querySelector('#st-target').value;
          D.engine = el.querySelector('#st-engine').value;
          patch('/defect/state', { models: D.selected }).catch(() => { });
          m.close();
          renderAll();
          toast(`检测设置已保存：${D.selected.length} 类缺陷。`, 'ok');
        };
        syncCount();
        applyGates(el);
      }

      /* ---------- v3.22 检测详情弹窗 ----------
         被删掉的次要读数（覆盖类型 / 待人工判定 / 判据命中 / 路径口径）都在这里，
         想看再点，不占页面版面。判据读数用「活体容器搬运」，关闭时搬回隐藏宿主。 */
      function openChecksModal() {
        const host = $('#df-checks-host'), live = $('#df-checks');
        const reclaim = () => { if (host && live && live.parentElement !== host) host.appendChild(live); };
        document.querySelectorAll('#modals .pf-overlay').forEach(w => {
          const h = w.querySelector('h3');
          if (h && h.textContent.indexOf('检测详情') === 0) { reclaim(); w.remove(); }
        });
        const cs = D.checks || [];
        const hit = cs.filter(c => !c.pass).length;
        const nf = D.files.filter(f => f.exists).length;
        const m = modal(`<h3>检测详情</h3>
          <div class="stat-grid" style="grid-template-columns:repeat(4,minmax(0,1fr))">
            ${[['数模', `${nf}<small>个</small>`, '本次导入'],
              ['缺陷', `${totalQty()}<small>处</small>`, `${visTypes().length} / ${CAT.length} 类`],
              ['待人工判定', pendingJudge(), '判定后才开放标注'],
              ['判据命中', `${hit}<small>/${cs.length}</small>`, cs.length ? '规则测量' : '本次无读数']]
              .map(x => `<div class="stat-tile"><div class="st-k">${x[0]}</div><div class="st-v">${x[1]}</div><div class="st-s">${esc(x[2])}</div></div>`).join('')}
          </div>
          <div class="storage-path mt10"><span class="dot ${D.dir ? 'ok' : 'warn'}"></span><code>${esc(D.dir || '未选择目录')}</code></div>
          <div class="gsh mt10">判据读数<span class="note">命中即缺陷，未命中即通过</span></div>
          <div id="ck-slot" class="mt8" style="max-height:300px;overflow:auto"></div>
          <div class="pf-actions mt10" style="justify-content:flex-end"><button class="btn" data-x>关闭</button></div>`, { wide: true });
        const slot = m.el.querySelector('#ck-slot');
        if (live && slot) slot.appendChild(live);
        const close = () => { reclaim(); m.close(); };
        m.el.querySelector('[data-x]').onclick = close;
        m.el.addEventListener('click', e => { if (e.target === m.el) close(); });
        applyGates(m.el);
      }

      /* ================= v3.43 缺陷分类页签：抽至 defect-catalog.js（makeCatalog 工厂） ================= */
      const catalog = makeCatalog({ DEFS, CAT, initialGroups: defsD.groups, $ });
      const renderCatalog = catalog.renderCatalog;

      /* ================= 总渲染与事件绑定 ================= */
      function renderAll() {
        renderBadges(); renderBranchTip(); renderLoopbar(); renderRoute(); renderOpbar();
        renderFileList(); renderExports(); renderLog(); renderAgg(); renderResults(); renderChecks();
        renderMethodPicker(); renderPlan(); renderUpstream(); renderProcess();
        renderReview(); renderRoundLog(); renderSuccess();
        renderLoop(); renderTrain(); renderVersionPanel(); renderCatalog();
        scopes().forEach(sc => applyGates(sc));   // 明细弹窗内的权限门禁同样生效
      }

      $('#df-pick').onclick = openDirPicker;
      $('#df-run').onclick = () => runBatch(false);
      $('#df-settings-btn').onclick = openSettings;
      $('#df-checks-open').onclick = openChecksModal;
      $('#df-incr').onclick = runIncremental;
      $('#df-anno-tool').onclick = () => openAnnotate(D.detections[0] || null);
      /* v3.21：明细证据改弹窗入口 */
      $('#df-detail-open').onclick = () => openDetailModal('');
      $('#df-agg-cta').onclick = () => switchTab('fix');
      $('#df-fixref-btn').onclick = openFixRef;
      const failBtn = $('#df-fail-demo');
      if (failBtn) failBtn.onclick = () => {
        const m = modal(`<h3>失败演练 · 水密自由边未清零</h3>
          <div class="pf-sub" style="margin-bottom:10px">预演网格生成失败后的统一处置卡（≤4 个出路）；演练不派发真实任务。</div>
          ${failureCardHTML({ code: 'WATERTIGHT_FREE_EDGE', message: '公差 ×5 重试 2 次后自由边仍为 2，可能由缝隙、穿插或孔洞导致。', evidence: 'quality.surf.json · free_edge_count=2 · tolerance=0.004', stage: '水密与自由边', retry: { attempt: 2, max: 3 } }, 'T-45198')}`, { wide: true });
        bindFailure(m.el, { onRetry: async () => { m.close(); toast('失败演练：已模拟按建议调参重试（第 3/3 次，未派发真实任务）', 'warn'); } });
      };
      $('#df-plan-reset-default').onclick = () => { D.plan = defaultPlan(); syncPlan(); toast('已恢复默认方法。', 'ok'); };
      $('#df-plan-clear').onclick = () => { D.plan = {}; syncPlan(); toast('已清空选择。', 'warn'); };
      $('#df-confirm').onclick = executePlan;
      $('#df-goto-review').onclick = () => switchTab('review');
      $('#df-review-back-fix').onclick = () => switchTab('fix');
      $('#df-review-pass').onclick = reviewPass;
      $('#df-review-fail').onclick = reviewFail;
      $('#df-to-mesh').onclick = handoff;
      $('#df-export-import').onclick = () => doExport(existNames, 'import');
      $('#df-annotate').onclick = () => {
        const f = existNames.find(x => judgeOf(x) === 'bad' && fileDets(x).length);
        if (!f) { toast('先在识别结果中人工判定「识别有误」，标注工具才会开放。', 'warn'); return; }
        openAnnotate(fileDets(f)[0]);
      };
      $('#df-train-model').onchange = e => { D.trainModel = e.target.value; renderTrain(); renderLoop(); };
      $('#df-train').onclick = doTrain;
      $('#df-ver-model').onchange = e => { D.focus = e.target.value; renderVersionPanel(); };

      /* SSE：训练完成 / 回流事件 → 局部刷新（不打断当前操作） */
      const off1 = onEvent('cfd-event', async d => {
        const t = d && d.event_type;
        if (t === 'training.completed' && String(d.payload?.base_model || '').startsWith('DF-')) {
          await refreshModels(); renderVersionPanel(); renderTrain();
        }
        if (t === 'defect.corrected') { await refreshCorrections(); renderLoop(); renderTrain(); renderBadges(); }
      });
      onCleanup(off1);

      /* 跨页回环：从 02 网格失败卡「回 02A 重新识别」跳转进来 */
      if (q.loopback === '1' && D.process.status !== 'done') {
        D.loopback = true;
        if (!D.loopReason) D.loopReason = '下游网格阶段失败，回到脏几何重新识别';
      }

      renderAll();
      // 识别结果存在但方案为空（例如刷新后 plan 丢失）→ 补默认方案
      if (D.detections.length && !planCount()) { D.plan = defaultPlan(); syncPlan(); }
    },
  };
}

