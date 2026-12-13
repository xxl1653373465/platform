/* v3.40 上帝文件拆分：defect.js HTML 骨架模板原样搬入工厂。
   模板字符串内空白是 DOM 的一部分，逐字保留不可重排。
   core/ui 名字直接 import；外层闭包态/派生助手/模块级助手经 ctx 传入。 */
import { get, post, patch, del, esc, toast, modal, state, onEvent, onCleanup, fmtTime, go, paginate, pagerHTML, bindPager, resetPager, pageJump, defaultPath } from '../core.js';
import { drawer, graphEvidence, failureCardHTML, bindFailure, applyGates } from '../ui.js';

export function pageHTML(ctx) {
  const { active, DEFS, DEFS_SUM, ROUTES, GEO_RULES, CAT, MODELS, byKey, modelOf, typeOf, D, existNames, tabs, detId, visible, visTypes, fileDets, judgeOf, judgeLabel, judgeChip, badJudge, pendingJudge, rowKey, rowOf, planCount, planTypes, typeHasPlan, missingTypes, defaultPlan, planIsDefault, treatedCount, totalQty, fileClean, cleanCount, reviewLabel, nowHM, logPush, EXPORT_DIR, ANNO_DIR, THUMBS, thumb, KIND_COLOR, kc, kindStyle, fmtSize, cleanName, q } = ctx;
  const html = `
  <div class="page-head">
    <div>
      <div class="page-kicker"><i></i>02A · 几何前处理 · 网格生成上游</div>
      <h1 class="page-title">缺陷识别与处理</h1>
      <!-- v3.22 用户口径：对外只有一个「缺陷检测」，不提两路、不提几何/AI 分路。
           分路是后台默认规则，用户不需要选，也不需要在页面上看到。 -->
      <p class="page-sub">导入数模 → 缺陷检测 → 选方法处理 → 人工确认 → 干净数模进网格</p>
    </div>
    <div class="head-tags">
      <span class="chip blue">11 类缺陷</span><span class="chip amber">增量识别</span>
    </div>
  </div>
  <div class="df-loopbar" id="df-loopbar"></div>
  <div class="df-loopback" id="df-loopback" hidden></div>
  <div class="pf-tabs df-tabs14">${tabs.map(t =>
    `<div class="pf-tab ${active === t[0] ? 'active' : ''}" data-tab="${t[0]}">${t[1]}<span class="df-tab-badge" id="df-badge-${t[0]}"></span></div>`).join('')}</div>

  <div class="pf-pane ${active === 'ident' ? 'active' : ''}" data-pane="ident">
    <!-- v3.22：识别路选择条整行删除。后台默认按规则+模型统一检测，用户不需要选路。
         「判据设置 / 识别设置 / 引擎」这些低频项收进一个「检测设置」弹窗。 -->
    <section class="card df-opbar">
      <div class="card-body tight">
        <div class="toolbar" style="align-items:flex-end">
          <label class="field" style="flex:1 1 320px;min-width:280px"><span>数模目录</span>
            <div class="flex"><input class="input" id="df-dir" readonly value="${esc(D.dir)}" style="flex:1;min-width:0">
            <button class="btn small" type="button" id="df-pick">导入数模…</button></div></label>
          <span class="grow"></span>
          <button class="btn small" type="button" id="df-settings-btn">检测设置 ⚙</button>
          <button class="btn small" type="button" id="df-incr" data-gate="train">增量识别 ↻</button>
          <button class="btn primary lg" type="button" id="df-run" data-gate="train">开始缺陷检测 →</button>
        </div>
        <div class="mt6" id="df-progress"></div>
      </div>
    </section>

    <!-- v3.22 用户口径：只要「导入了几个模型 → 检测出多少处缺陷」这一条主信息。
         原来并排的「几何模型 / 命中缺陷 / 覆盖类型 / 待人工判定」四宫格删除，
         次要读数收进「检测详情」弹窗。每类缺陷用不同颜色区分，一眼看出构成。 -->
    <section class="card df-aggcard mt10" id="df-aggcard">
      <div class="card-head"><div><h2 class="card-title">缺陷检测结果</h2></div>
        <div class="flex"><button class="btn small" type="button" id="df-detail-open">明细证据 ⤢</button>
        <button class="btn small" type="button" id="df-checks-open">检测详情 ⓘ</button></div></div>
      <div class="card-body">
        <div class="df-hero" id="df-hero"></div>
        <div class="df-type-summary" id="df-type-summary"></div>
        <div class="toolbar mt10">
          <span id="df-agg"></span>
          <span class="grow"></span>
          <button class="btn small" type="button" id="df-anno-tool">缺陷标注 ⚒</button>
          <button class="btn primary" type="button" id="df-agg-cta">去选方法处理 →</button></div>
      </div>
    </section>

    <!-- 判据读数改为弹窗内容宿主：页面不再常驻（低频，点开才看） -->
    <div id="df-checks-host" hidden>
      <div class="df-checks" id="df-checks"></div>
    </div>
    <span id="df-result-chip" hidden></span>
    <span id="df-rule-mini" hidden></span>
    <span id="df-checks-chip" hidden></span>

    <details class="df-fold card mt10" id="df-import-details">
      <summary><b>导入明细</b><span class="note">文件清单 / 来源路径 / 导出 STEP / 导出历史 / 批次日志</span></summary>
      <div class="card-body">
        <div class="df-import-head"><div><b>导入的数模文件</b><span class="note">真实文件名与来源；缺失文件明确标记</span></div>
          <button class="btn small" type="button" id="df-export-import">导出 STEP（导入原件）</button></div>
        <div id="df-filelist" class="df-filelist"></div>
        <div id="df-export-result" class="df-export-result"></div>
        <div class="table-scroll mt8" style="max-height:150px"><table class="table-v3" id="df-export-history">
          <thead><tr><th>时间</th><th>类型</th><th>源文件</th><th>产物</th><th>大小</th><th>落盘路径</th></tr></thead><tbody></tbody></table></div>
        <div class="evt-feed-v3 mt8" id="df-log" style="max-height:96px"></div>
      </div>
    </details>
  </div>

  <div class="pf-pane ${active === 'fix' ? 'active' : ''}" data-pane="fix">
    <section class="card" id="df-method-picker">
      <div class="card-body tight">
        <div class="df-picker-sum" id="df-picker-sum">—</div>
        <div class="df-defect-types" id="df-defect-types"></div>
        <div class="toolbar mt8">
          <button class="btn small" type="button" id="df-fixref-btn">方法参考 ⓘ</button>
          <button class="btn small" type="button" id="df-plan-reset-default">恢复默认方法</button>
          <button class="btn small" type="button" id="df-plan-clear">清空选择</button>
          <span class="grow"></span><span class="chip violet" id="df-picker-count">—</span>
        </div>
      </div>
      <div class="card-head"><div><h2 class="card-title">识别结果与处理方法（每页数模一个，翻页看下一个）</h2>
        <div class="card-sub">默认处理方法已预选（带「默认」标识），可改选或叠加其他方法，多类缺陷组合成一个处理方案</div></div>
        <span class="chip violet" id="df-plan-count">—</span><span class="chip green" id="df-plan-ev">—</span></div>
      <!-- v3.21：批量识别时原来把所有数模的方法选择区一路堆下去，要滑很久。
           改成「一个数模一页」，整屏就能看到当前数模的全部缺陷与默认方法。
           原下方「方案预览」与这里逐项重复（同样的缺陷 → 同样的方法），按用户要求删除。 -->
      <div class="card-body">
        <div class="df-model-nav" id="df-model-nav"></div>
        <div id="df-method-list" class="mt0"></div>
        <div class="df-success mt10" id="df-success" hidden></div>
        <div class="toolbar mt10"><span class="note" id="df-plan-sum">—</span><span class="grow"></span>
          <button class="btn small" type="button" id="df-fail-demo">失败演练</button>
          <span class="note">GeometryAgent · 自动修复执行</span></div>
      </div>
    </section>

    <div class="grid g2 mt10" style="gap:13px;align-items:start;grid-template-columns:minmax(0,1fr)">
      <section class="card">
        <div class="card-head"><div><h2 class="card-title">上游状态与流转</h2>
          <div class="card-sub">脏几何处理是网格生成的上游步骤</div></div><span class="chip violet">02A → 02</span></div>
        <div class="card-body">
          <div class="stat-grid" style="grid-template-columns:repeat(2,minmax(0,1fr))" id="df-upstream"></div>
          <div class="storage-path mt10"><span class="dot ok"></span><code>处理记录：${esc(defaultPath('reports_dir', 'data/geometry/reports'))}</code></div>
          <div class="note-line mt8"><span class="ic">✦</span><span>方案执行后流转到网格生成：CAD 导入沿用清洗后的几何，自由边检查从已处理状态继续。</span></div>
          <div class="toolbar mt10"><button class="btn" type="button" id="df-to-mesh">流转到网格生成 →</button>
            <span class="note" id="df-to-mesh-note">—</span></div>
        </div>
      </section>
    </div>

    <section class="card mt10" id="df-run-card">
      <div class="card-head"><div><h2 class="card-title">处理执行过程</h2>
        <div class="card-sub">执行状态 / 进度 / 处理前后结果说明；执行完成后自动进入「确认与流转」</div></div>
        <span class="chip blue" id="df-run-state">未执行</span></div>
      <div class="card-body">
        <div id="df-run-progress"></div>
        <div id="df-run-result"></div>
        <div class="toolbar mt10"><button class="btn primary" type="button" id="df-goto-review">去人工确认 →</button>
          <span class="note">执行完成后自动切换页签</span></div>
      </div>
    </section>

    <div class="df-sticky-bar">
      <button class="btn primary df-bigbtn" type="button" id="df-confirm" data-gate="train">确认并自动处理 →</button>
      <span class="note" id="df-confirm-note">—</span>
      <span class="chip blue" id="df-sticky-state">未执行</span>
    </div>
  </div>

  <div class="pf-pane ${active === 'review' ? 'active' : ''}" data-pane="review">
    <div id="df-review-empty">
      <section class="card"><div class="card-body">
        <div class="note"><b>尚未执行处理方案。</b><span id="df-review-empty-sum"></span></div>
        <div class="toolbar mt10"><button class="btn" type="button" id="df-review-back-fix">回到处理方案 →</button></div>
      </div></section>
    </div>
    <section class="card" id="df-review-card" hidden>
      <div class="card-head"><div><h2 class="card-title">人工确认处理结果（行 / 不行）</h2>
        <div class="card-sub">处理完成后必须由人判定「行 / 不行」，系统不会自动放行</div></div>
        <span class="chip amber" id="df-review-chip">待人工确认</span></div>
      <div class="card-body">
        <div id="df-review-sum"></div>
        <div class="df-review-actions">
          <button class="btn primary df-bigbtn" type="button" id="df-review-pass">确认通过（行）</button>
          <button class="btn df-bigbtn" type="button" id="df-review-fail" style="border-color:#d92d20;color:#b42318">确认不通过（不行）</button>
        </div>
        <div class="note-line mt8"><span class="ic">✦</span><span id="df-review-note">—</span>
          <b>通过</b>=生成干净数模并放行网格生成；<b>不通过</b>=回到识别换方法再来一轮，不进入增量训练。</div>
      </div>
    </section>
    <div id="df-review-passed" class="mt10"></div>
    <details class="df-fold card mt10" id="df-roundlog-fold">
      <summary><b>轮次记录</b><span class="note">每轮结果与已用方法数（真实落库）</span></summary>
      <div class="card-body"><table class="table-v3" id="df-roundlog">
        <thead><tr><th>轮次</th><th>结果</th><th>方法数</th><th>处理前</th><th>备注</th><th>时间</th></tr></thead><tbody></tbody></table></div>
    </details>
    <details class="df-fold card mt10" id="df-fixlog-fold">
      <summary><b>人工修复记录</b><span class="note">轻交互标注工具内的人工缺陷修复流水（方法取自缺陷处理目录；真实内核未接入时为流程记录）</span></summary>
      <div class="card-body"><table class="table-v3" id="df-fixlog">
        <thead><tr><th>轮次</th><th>数模</th><th>缺陷</th><th>方法</th><th>性质</th><th>操作人</th><th>时间</th></tr></thead><tbody></tbody></table></div>
    </details>
  </div>

  <div class="pf-pane ${active === 'train' ? 'active' : ''}" data-pane="train">
    <section class="card">
      <div class="card-head"><div><h2 class="card-title">识别纠错与增量训练（仅识别有误时使用）</h2>
        <div class="card-sub">识别错 → 人工标注 → 回流标注集 → 增量训练对应模型 → 新版本启用；处理结果「不通过」不走这里，而是回到识别换方法</div></div>
        <span class="chip green" id="df-loop-state">运行中</span></div>
      <div class="card-body">
        <div class="flow-strip" id="df-loop-steps" style="grid-template-columns:repeat(5,minmax(0,1fr))"></div>
        <div class="stat-grid mt12" style="grid-template-columns:repeat(4,minmax(0,1fr))" id="df-loop-stats"></div>
        <!-- v3.21 用户口径：训练闭环要能一眼看出
             「标注数据存到哪 → 存给哪个模型 → 一键训练 → 训练完启用该模型去识别」 -->
        <div class="df-chain mt12" id="df-chain"></div>
        <div class="toolbar mt10"><button class="btn small primary" type="button" id="df-annotate" data-gate="write">一键启动标注工具</button>
          <span class="note" id="df-annotate-note">先在识别结果中人工判定「识别有误」，标注入口才会开放</span></div>
      </div>
    </section>

    <div class="grid g2 mt10" style="gap:13px;align-items:start;grid-template-columns:minmax(0,1.15fr) minmax(340px,.85fr)">
      <section class="card">
        <div class="card-head"><div><h2 class="card-title">回流明细</h2>
          <div class="card-sub">每条纠错记录归属到对应专用识别模型（annotation_sample 真实表）</div></div>
          <span class="chip amber" id="df-reflux-chip">—</span></div>
        <div class="card-body tight table-scroll" style="max-height:420px">
          <table class="table-v3"><thead><tr><th>样本</th><th>几何模型</th><th>缺陷类型</th><th>归属识别模型</th><th>判定/备注</th><th>状态</th></tr></thead>
          <tbody id="df-reflux"></tbody></table>
        </div>
      </section>
      <section class="card">
        <div class="card-head"><div><h2 class="card-title">增量再训练</h2>
          <div class="card-sub">只训练产生纠错的专用模型；生成该模型的新版本（真实训练运行记录）</div></div>
          <span class="chip violet">按模型迭代</span></div>
        <div class="card-body">
          <label class="field"><span>目标识别模型</span><select class="select" id="df-train-model"></select></label>
          <div class="form-grid-3 mt8" style="grid-template-columns:repeat(3,minmax(0,1fr))">
            <label class="field"><span>训练轮次</span><select class="select" id="df-train-epoch"><option>4</option><option selected>8</option><option>12</option></select></label>
            <label class="field"><span>学习率</span><input class="input" id="df-train-lr" value="0.001"></label>
            <label class="field"><span>批大小</span><input class="input" id="df-train-bs" value="8"></label>
          </div>
          <div class="toolbar mt10"><button class="btn primary" type="button" id="df-train" data-gate="train">一键增量再训练 →</button>
            <span class="note" id="df-train-note">—</span></div>
          <div class="soft-divider"></div>
          <div class="evt-feed-v3" id="df-train-log" style="max-height:140px"></div>
          <div class="note-line mt8"><span class="ic">✦</span><span>新版本自动启用并写入版本表；旧版本归档保留，可回滚。缺陷模型权重未提供时，epoch 指标为登记口径模拟（明确标注）。</span></div>
        </div>
      </section>
    </div>

    <section class="card mt10">
      <div class="card-head"><div><h2 class="card-title">精度趋势（<span id="df-trend-model">—</span>）</h2>
        <div class="card-sub">同一模型的版本迭代与精度变化，体现越用越准</div></div>
        <span class="chip teal" id="df-trend-delta">—</span></div>
      <div class="card-body tight table-scroll"><table class="table-v3" id="df-trend"></table></div>
    </section>

    <section class="card mt10" id="df-t4-versions">
      <div class="card-head"><div><h2 class="card-title">模型版本管理（按模型独立）</h2>
        <div class="card-sub">每个专用模型独立版本、独立启用；历史版本保留（与识别设置抽屉同源，真实模型库）</div></div>
        <span class="chip blue" id="df-ver-count">—</span></div>
      <div class="card-body">
        <label class="field"><span>识别模型</span><select class="select" id="df-ver-model"></select></label>
        <div class="table-scroll mt8" style="max-height:250px;border:1px solid var(--line-2);border-radius:8px">
          <table class="table-v3" id="df-version-table"></table></div>
        <div class="note-line mt8"><span class="ic">✦</span><span>切换版本只影响该缺陷类型的识别模型，其余模型不变。</span></div>
      </div>
    </section>
  </div>

  <!-- v3.25 缺陷分类页签：航空航天流体 18 项定义（A水密性/B干涉/C尺度/D保留型/E简化型） -->
  <div class="pf-pane ${active === 'catalog' ? 'active' : ''}" data-pane="catalog">
    <section class="card">
      <div class="card-head"><div><h2 class="card-title">几何缺陷与特征定义分类</h2>
        <div class="card-sub">来源：《几何缺陷与特征定义分类（航空航天流体）》· 15 项缺陷 + 3 项特征 · 按机理分组</div></div>
        <div class="flex"><span class="chip blue" id="df-cat-total">${DEFS.length} 项</span><span class="chip green" id="df-cat-covered">${DEFS.filter(x=>x.covered).length} 可识别</span></div></div>
      <div class="card-body" id="df-catalog-body"></div>
    </section>
    <section class="card mt10">
      <div class="card-head"><div><h2 class="card-title">平台缺陷类型（执行层）</h2>
        <div class="card-sub">11 类 × 36 方法 · 按 A/B/C 分组 · 与上方定义层映射</div></div>
        <span class="chip teal">${CAT.length} 类</span></div>
      <div class="card-body" id="df-catalog-exec"></div>
    </section>
  </div>`;
  return html;
}
