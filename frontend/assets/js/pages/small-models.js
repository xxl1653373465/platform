/* ============================================================
   04B 小模型管理（独立菜单 · 复刻 GridStarAgent 左树右栏布局）
   ------------------------------------------------------------
   - 左侧树栏：部件自动识别 [已开放] → 可展开领域节点（箭头 + 领域名 + 分类数 + 行尾「＋」进训练）
               展开后展示该领域下已训练好的模型（运行态绿点 / 启动中黄点 / 异常红点 / 未启动灰点 + 类别数）
               以及未匹配领域的历史模型（default）
   - 右侧主区：两种视图无缝切换
     1. 训练工作台视图（点领域行尾「＋」）：分类卡片网格（显示 .pgd 数）→ 选定分类自动干跑预检
        → 从零训练 / 基于已有模型微调、模型名、部件类别勾选、Epoch/Batch/Preset → 提交训练
        → 下方实时训练作业进度条 + 取消 + 实时日志尾查
     2. 已训练模型详情视图（点展开后的模型项）：模型元信息、部件标签、评估指标、推理地址
        → 一键启用推理实例 / 停用实例 + 轮询启动状态
   ============================================================ */
import { can, confirmBox, esc, get, go, onCleanup, pageState, post, toast } from '../core.js';
import {
  PART_BUSINESS_ID,
  fmtShortTime,
  openStudioConfigModal,
} from './mesh-part-studio.js';

const MODEL_CLASSES = [
  { id: 0, en: 'nose', zh: '机头' },
  { id: 1, en: 'fuselage', zh: '机身' },
  { id: 2, en: 'vertical_tail', zh: '垂直尾翼' },
  { id: 3, en: 'horizontal_tail', zh: '水平尾翼' },
  { id: 4, en: 'main_wing', zh: '主机翼' },
  { id: 5, en: 'engine', zh: '发动机' },
  { id: 6, en: 'tail', zh: '机尾' },
];

const TRAIN_PRESETS = {
  quick: { label: '快速验证（20 epochs）', epochs: 20, batch_size: 4 },
  standard: { label: '标准训练（100 epochs）', epochs: 100, batch_size: 4 },
  deep: { label: '高精度深训（200 epochs）', epochs: 200, batch_size: 2 },
};

const JOB_STATUS_MAP = {
  queued: ['排队中', 'warn'],
  running: ['训练中', 'info'],
  succeeded: ['已完成', 'ok'],
  completed: ['已完成', 'ok'],
  failed: ['失败', 'bad'],
  cancelled: ['已取消', ''],
};

export default async function smallModelsPage(q = {}) {
  const st = pageState('small-models-workspace', () => ({
    cfg: {},
    root: '',
    businesses: [],
    models: [],
    modelsByDomain: {},
    modelsError: '',
    geoCounts: {},
    openDomains: new Set(),
    view: 'main', // 'main' | 'detail'
    domain: q.domain || '',
    classification: q.classification || '',
    selectedModel: null,
    preview: null,
    previewLoading: false,
    trainMode: 'scratch', // 'scratch' | 'finetune'
    baseModel: '',
    modelName: '',
    preset: 'standard',
    epochs: 100,
    batchSize: 4,
    selectedClasses: MODEL_CLASSES.map(c => c.en),
    jobs: [],
    selectedLogJob: '',
    logLines: [],
    activating: false,
  }));

  if (q.domain) {
    st.domain = q.domain;
    st.view = 'main';
    st.openDomains.add(q.domain);
  }
  if (q.classification) {
    st.classification = q.classification;
    st.view = 'main';
  }

  const html = `
  <div class="ds-shell sm-shell" id="sm-shell">
    <aside class="ds-sidebar sm-sidebar">
      <div class="ds-side-head">
        <div>
          <div class="ds-side-title">小模型管理 <span class="ds-count-badge" id="sm-model-total">0</span></div>
          <div class="ds-side-sub" id="sm-status">正在读取领域与模型…</div>
        </div>
        <button class="btn tiny" type="button" id="sm-refresh" title="刷新模型与数据集">刷新</button>
      </div>
      <div class="ds-tree" id="sm-tree"></div>
      <div class="ds-side-foot">
        <div class="ds-root-path" id="sm-root">从数据集管理中选取分类提交 Pointcept 点云分割训练。</div>
        <div class="ds-side-actions">
          <button class="btn tiny" type="button" id="sm-cfg-btn">连接设置 ⚙</button>
          <button class="btn tiny" type="button" id="sm-goto-ds">← 去数据集管理</button>
        </div>
      </div>
    </aside>

    <section class="ds-main sm-main">
      <div class="sm-main-body" id="sm-main-body">
        <div class="ds-empty">正在加载小模型工作台…</div>
      </div>
    </section>
  </div>`;

  return {
    html,
    async mount(root) {
      const $ = s => root.querySelector(s);
      let pollTimer = null;

      onCleanup(() => {
        if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
      });

      const getBiz = () => (st.businesses || []).find(b => b.id === PART_BUSINESS_ID) || null;
      const getDomain = id => {
        const b = getBiz();
        return b ? (b.domains || []).find(d => d.id === (id || st.domain)) || null : null;
      };
      const getClassifications = dom => (dom && dom.classifications) || [];

      function groupModels(list) {
        const map = {};
        (list || []).forEach(m => {
          if (!m) return;
          const k = m.dataset_type || 'default';
          (map[k] = map[k] || []).push(m);
        });
        return map;
      }

      function modelStateOf(m) {
        return m.state || (m.active === true ? 'ready' : 'idle');
      }

      function defaultModelName(domId, clsName) {
        const clean = String(clsName || 'model').replace(/[^a-zA-Z0-9_-]+/g, '_').slice(0, 24);
        return `${domId || 'part'}_${clean}_v1`;
      }

      function renderDomainNode(cfg) {
        const open = st.openDomains.has(cfg.id);
        const models = cfg.models || [];
        const isTraining = st.view === 'main' && st.domain === cfg.id;
        const sel = st.view === 'detail' ? st.selectedModel : null;

        let htmlStr = `<div class="sm-domain-row${isTraining ? ' active' : ''}">
          <button type="button" class="sm-domain-btn${isTraining ? ' active' : ''}" data-toggle-dom="${esc(cfg.id)}" aria-expanded="${open}" title="${esc(cfg.desc || cfg.name)}">
            <span class="sm-chevron${open ? ' open' : ''}">▸</span>
            <span class="ds-domain-name">${esc(cfg.name)}</span>
            <b title="${cfg.count != null ? '分类数' : '模型数'}">${cfg.count != null ? cfg.count : models.length}</b>
          </button>
          ${cfg.canTrain ? `<button type="button" class="sm-domain-add" data-train-dom="${esc(cfg.id)}" title="打开「${esc(cfg.name)}」模型训练面板">＋</button>` : ''}
        </div>`;

        if (open) {
          if (models.length) {
            htmlStr += `<div class="sm-model-list">` + models.map(m => {
              const on = sel && sel.name === m.name && (sel.dataset_type || 'default') === cfg.id;
              const ms = modelStateOf(m);
              const dotCls = ms === 'ready' ? 'ready' : (ms === 'starting' ? 'starting' : (ms === 'error' ? 'err' : 'off'));
              const tag = ms === 'ready' ? ' · 运行中' : (ms === 'starting' ? ' · 启动中' : (ms === 'error' ? ' · 异常' : ''));
              return `<button type="button" class="sm-model-item${on ? ' sel' : ''}" data-sel-dom="${esc(cfg.id)}" data-sel-model="${esc(m.name)}" title="${esc(m.name)}${tag}">
                <span class="sm-dot ${dotCls}"></span>
                <span class="sm-model-name">${esc(m.name)}</span>
                <span class="sm-model-tag">${m.num_classes != null ? m.num_classes + ' 类' : ''}</span>
              </button>`;
            }).join('') + `</div>`;
          } else {
            htmlStr += `<div class="sm-model-empty">还没有训练好的模型</div>`;
          }
        }
        return htmlStr;
      }

      function renderTree() {
        const treeEl = $('#sm-tree');
        const biz = getBiz();
        if (!biz) {
          treeEl.innerHTML = `<div class="ds-empty">没有「部件自动识别」业务方向的数据集。</div>`;
          return;
        }
        const domains = biz.domains || [];
        const byDom = st.modelsByDomain || {};
        const known = {};
        domains.forEach(d => { known[d.id] = true; });
        const orphans = Object.keys(byDom).filter(k => !known[k]).sort();

        let h = `<div class="ds-biz-head"><span>${esc(biz.name)}</span><span class="ds-biz-badge">已开放</span></div>`;
        if (st.modelsError) {
          h += `<div class="sm-model-empty err">模型列表读取失败：${esc(st.modelsError)}</div>`;
        }
        if (!domains.length && !orphans.length) {
          treeEl.innerHTML = h + `<div class="ds-empty">暂无领域。请先在「数据集管理」中创建领域与分类。</div>`;
          return;
        }
        h += domains.map(d => renderDomainNode({
          id: d.id,
          name: d.name,
          desc: d.desc,
          count: getClassifications(d).length,
          models: byDom[d.id] || [],
          canTrain: true,
        })).join('');
        h += orphans.map(k => renderDomainNode({
          id: k,
          name: k === 'default' ? '未归类（default）' : k,
          desc: '未匹配到领域',
          count: null,
          models: byDom[k] || [],
          canTrain: false,
        })).join('');
        treeEl.innerHTML = h;

        treeEl.querySelectorAll('[data-toggle-dom]').forEach(btn => {
          btn.onclick = () => {
            const id = btn.dataset.toggleDom;
            if (st.openDomains.has(id)) st.openDomains.delete(id);
            else st.openDomains.add(id);
            renderTree();
          };
        });
        treeEl.querySelectorAll('[data-train-dom]').forEach(btn => {
          btn.onclick = e => {
            e.stopPropagation();
            selectDomainForTrain(btn.dataset.trainDom);
          };
        });
        treeEl.querySelectorAll('[data-sel-model]').forEach(btn => {
          btn.onclick = () => selectModelDetail(btn.dataset.selDom, btn.dataset.selModel);
        });
      }

      function renderDetailView() {
        const m = st.selectedModel;
        if (!m) return `<div class="ds-empty">请选择左侧模型查看详情。</div>`;
        const ms = modelStateOf(m);
        const stateLabel = ms === 'ready' ? '推理实例运行中' : (ms === 'starting' ? '正在启动推理实例…' : (ms === 'error' ? '启动失败' : '未启动'));
        const pillCls = ms === 'ready' ? 'ok' : (ms === 'starting' ? 'warn' : (ms === 'error' ? 'bad' : ''));
        const dom = getDomain(m.dataset_type);
        const labels = Array.isArray(m.label_names) ? m.label_names : (Array.isArray(m.classes) ? m.classes : []);
        const metrics = m.metrics || {};

        return `
        <div class="sm-detail-wrap">
          <div class="sm-sec-head">
            <div>
              <div class="sm-eyebrow">已训练模型 · ${esc(dom ? dom.name : (m.dataset_type || 'default'))}</div>
              <h2 class="sm-title">${esc(m.name)} <span class="pf-pill ${pillCls}">${esc(stateLabel)}</span></h2>
            </div>
            <div class="pf-row" style="gap:8px">
              ${ms === 'ready' || ms === 'starting'
                ? `<button type="button" class="btn small danger" id="sm-deactivate-btn" ${can('train') ? '' : 'disabled'}>停用推理实例</button>`
                : `<button type="button" class="btn small primary" id="sm-activate-btn" ${can('train') ? '' : 'disabled'}>启用推理实例</button>`}
              ${dom ? `<button type="button" class="btn small" id="sm-finetune-this">基于此模型微调 →</button>` : ''}
            </div>
          </div>

          <div class="stat-grid mt10">
            <div class="stat-tile blue"><div class="st-k">所属领域</div><div class="st-v" style="font-size:18px">${esc(dom ? dom.name : (m.dataset_type || 'default'))}</div><div class="st-s">${esc(m.dataset_type || '—')}</div></div>
            <div class="stat-tile teal"><div class="st-k">识别类别数</div><div class="st-v">${m.num_classes ?? labels.length ?? '—'}</div><div class="st-s">点云语义分割</div></div>
            <div class="stat-tile green"><div class="st-k">mIoU / 准确率</div><div class="st-v" style="font-size:18px">${metrics.miou != null ? (Number(metrics.miou) * 100).toFixed(1) + '%' : (m.best_miou != null ? (Number(m.best_miou) * 100).toFixed(1) + '%' : '—')}</div><div class="st-s">${metrics.accuracy != null ? 'Acc ' + (Number(metrics.accuracy) * 100).toFixed(1) + '%' : '来自 meta.json'}</div></div>
            <div class="stat-tile ${ms === 'ready' ? 'green' : 'amber'}"><div class="st-k">推理端口</div><div class="st-v" style="font-size:18px">${m.port ? ':' + esc(m.port) : '—'}</div><div class="st-s">${m.endpoint ? esc(m.endpoint) : (ms === 'ready' ? '已就绪' : '启用后自动分配')}</div></div>
          </div>

          <section class="card mt10">
            <div class="card-head"><div><h3 class="card-title">模型元信息与部件标签</h3></div></div>
            <div class="card-body">
              <div class="sm-kv-grid">
                <div><span class="pf-mini">模型路径</span><div class="mono">${esc(m.path || m.checkpoint || '—')}</div></div>
                <div><span class="pf-mini">训练时间</span><div>${esc(fmtShortTime(m.created_at || m.updated_at))}</div></div>
                <div><span class="pf-mini">训练来源</span><div>${esc(m.source || m.classification || 'Pointcept')}</div></div>
                <div><span class="pf-mini">推理服务地址</span><div class="mono">${esc(m.endpoint || (m.port && st.cfg.part_inference_host ? `http://${st.cfg.part_inference_host}:${m.port}` : '未启动'))}</div></div>
              </div>
              <div class="sm-label-wrap mt10">
                <div class="pf-mini" style="margin-bottom:6px">支持识别的部件类别（按训练标签顺序）：</div>
                <div class="pf-row" style="gap:6px;flex-wrap:wrap">
                  ${labels.length ? labels.map((lb, idx) => `<span class="pf-pill">${idx}: ${esc(lb)}</span>`).join('') : '<span class="pf-mini">meta.json 未记录标签列表</span>'}
                </div>
              </div>
              ${m.error ? `<div class="banner mt10" style="color:var(--bad)">最近异常：${esc(m.error)}</div>` : ''}
            </div>
          </section>
        </div>`;
      }

      function renderTrainForm() {
        const domainModels = st.modelsByDomain[st.domain] || [];
        const p = st.preview;
        const previewHtml = st.previewLoading
          ? `<div class="sm-preview-box">正在干跑预检该分类下的 .pgd / .npz 样本…</div>`
          : (p ? `<div class="sm-preview-box ${p.ok === false ? 'err' : 'ok'}">
              <b>数据预检：</b>${p.ok === false
                ? esc(p.error || '预检未通过')
                : `共发现 <b>${p.sample_count ?? p.npz_count ?? 0}</b> 个 .npz 样本，<b>${p.pgd_count ?? 0}</b> 个 .pgd 文件${p.dataset_dir ? ' · 目录 <code>' + esc(p.dataset_dir) + '</code>' : ''}${p.offline_local ? '（本机离线预检）' : ''}`}
            </div>` : '');

        const classChecks = MODEL_CLASSES.map(c => {
          const checked = st.selectedClasses.includes(c.en);
          return `<label class="sm-cls-chip${checked ? ' on' : ''}">
            <input type="checkbox" data-cls-en="${esc(c.en)}" ${checked ? 'checked' : ''}>
            <span>${esc(c.zh)}</span><small>${esc(c.en)}</small>
          </label>`;
        }).join('');

        return `
        <section class="card mt10">
          <div class="card-head">
            <div>
              <h3 class="card-title">配置 Pointcept 训练参数 · ${esc(st.classification)}</h3>
              <div class="card-sub">选择从零训练或基于已有模型微调，勾选目标部件类别后提交 GPU 训练作业</div>
            </div>
            <button type="button" class="btn tiny" id="sm-repreview">重新预检样本</button>
          </div>
          <div class="card-body">
            ${previewHtml}
            <div class="sm-mode-row mt10">
              <button type="button" class="sm-mode-btn${st.trainMode === 'scratch' ? ' active' : ''}" data-train-mode="scratch">从零训练（Scratch）</button>
              <button type="button" class="sm-mode-btn${st.trainMode === 'finetune' ? ' active' : ''}" data-train-mode="finetune">基于已有模型微调（Finetune）</button>
            </div>

            <div class="form-grid-3 mt10">
              <label class="field">
                <span>输出模型名称</span>
                <input class="input" id="sm-out-name" value="${esc(st.modelName || defaultModelName(st.domain, st.classification))}" placeholder="如：missile_ma6_v1">
              </label>
              <label class="field">
                <span>训练预设</span>
                <select class="select" id="sm-preset">
                  ${Object.entries(TRAIN_PRESETS).map(([k, v]) => `<option value="${k}" ${st.preset === k ? 'selected' : ''}>${esc(v.label)}</option>`).join('')}
                </select>
              </label>
              <label class="field">
                <span>Epochs / Batch Size</span>
                <div class="pf-row" style="gap:6px">
                  <input class="input" id="sm-epochs" type="number" min="1" max="1000" value="${st.epochs}" style="width:90px">
                  <input class="input" id="sm-batch" type="number" min="1" max="64" value="${st.batchSize}" style="width:76px">
                </div>
              </label>
              ${st.trainMode === 'finetune' ? `
              <label class="field span2">
                <span>基础模型（当前领域已有模型）</span>
                <select class="select" id="sm-base-model">
                  ${domainModels.length
                    ? domainModels.map(m => `<option value="${esc(m.name)}" ${st.baseModel === m.name ? 'selected' : ''}>${esc(m.name)} (${m.num_classes ?? '?'} 类)</option>`).join('')
                    : '<option value="">该领域暂无已训练模型</option>'}
                </select>
              </label>` : ''}
            </div>

            <div class="mt10">
              <div class="pf-mini" style="margin-bottom:6px">目标部件类别（至少选 2 类，按勾选顺序映射 0..N-1）：</div>
              <div class="sm-cls-grid">${classChecks}</div>
            </div>

            <div class="toolbar mt10">
              <span class="pf-mini">${st.cfg.part_training_url ? `训练服务：${esc(st.cfg.part_training_url)}` : '当前未配置远端 GPU 训练地址（点击左下角「连接设置」填入 training_service 地址后可提交真实训练）'}</span>
              <span class="grow"></span>
              <button type="button" class="btn primary" id="sm-submit-train" ${can('train') ? '' : 'disabled'}>提交 Pointcept 训练 →</button>
            </div>
          </div>
        </section>`;
      }

      function renderJobsSection() {
        const jobs = st.jobs || [];
        const rows = jobs.length ? jobs.map(j => {
          const [lbl, tone] = JOB_STATUS_MAP[j.status] || [j.status || '—', ''];
          const pctVal = j.progress != null ? Math.round(Number(j.progress) * 100) : (j.status === 'succeeded' || j.status === 'completed' ? 100 : 0);
          const live = j.status === 'queued' || j.status === 'running';
          return `<div class="sm-job-card${st.selectedLogJob === j.job_id ? ' sel' : ''}">
            <div class="pf-between">
              <div>
                <b>${esc(j.name || j.model_name || j.job_id)}</b>
                <span class="pf-pill ${tone}" style="margin-left:6px">${esc(lbl)}</span>
                <span class="pf-mini" style="margin-left:6px">${esc(j.domain || '')}${j.classification ? ' / ' + esc(j.classification) : ''}</span>
              </div>
              <div class="pf-row" style="gap:6px">
                <button type="button" class="btn tiny" data-job-log="${esc(j.job_id)}">查看日志</button>
                ${live && can('train') ? `<button type="button" class="btn tiny danger" data-job-cancel="${esc(j.job_id)}">取消</button>` : ''}
              </div>
            </div>
            <div class="sm-job-bar"><div class="sm-job-fill" style="width:${Math.min(100, Math.max(0, pctVal))}%"></div></div>
            ${j.error ? `<div class="pf-mini" style="color:var(--bad);margin-top:4px">${esc(j.error)}</div>` : ''}
          </div>`;
        }).join('') : `<div class="pf-mini">暂无训练作业记录。</div>`;

        const logBox = st.selectedLogJob ? `
          <div class="sm-log-wrap mt10">
            <div class="pf-between" style="margin-bottom:6px">
              <span class="pf-mini"><b>训练日志</b> · ${esc(st.selectedLogJob)}</span>
              <button type="button" class="btn tiny" id="sm-log-refresh">刷新日志</button>
            </div>
            <pre class="sm-log-pre">${esc((st.logLines || []).join('\n') || '暂无日志输出…')}</pre>
          </div>` : '';

        return `
        <section class="card mt10">
          <div class="card-head">
            <div><h3 class="card-title">训练作业队列</h3><div class="card-sub">提交后自动轮询进度与日志</div></div>
            <button type="button" class="btn tiny" id="sm-jobs-refresh">刷新作业</button>
          </div>
          <div class="card-body">
            <div class="sm-jobs-list">${rows}</div>
            ${logBox}
          </div>
        </section>`;
      }

      function renderMain() {
        const body = $('#sm-main-body');
        if (st.view === 'detail') {
          body.innerHTML = renderDetailView();
          bindDetailEvents();
          return;
        }
        const dom = getDomain();
        if (!dom) {
          body.innerHTML = `<div class="ds-empty">在左侧点领域行尾的 <b>＋</b> 打开训练面板，或点击领域展开查看已训练好的模型。</div>` + renderJobsSection();
          bindJobEvents();
          return;
        }
        const cats = getClassifications(dom);
        let h = `<div class="sm-sec-head">
          <div>
            <div class="sm-eyebrow">训练数据源 · 部件自动识别</div>
            <h2 class="sm-title">${esc(dom.name)}</h2>
          </div>
          <div class="pf-row" style="gap:8px;align-items:center">
            <span class="pf-mini">点击分类卡片选定该分类下的 .pgd / .npz 数据</span>
            <button type="button" class="btn tiny" id="sm-manage-dom-ds">管理该领域数据集 →</button>
          </div>
        </div>`;

        if (!cats.length) {
          h += `<div class="ds-empty mt10">「${esc(dom.name)}」下还没有分类。请先前往「数据集管理」创建分类并上传 .pgd。</div>`;
        } else {
          h += `<div class="sm-cat-grid mt10">` + cats.map(c => {
            const on = st.classification === c.name;
            const geo = st.geoCounts[c.name];
            const meta = geo != null ? `${geo} 个 .pgd · ${c.dataset_count || 0} 个数据集` : `${c.dataset_count || 0} 个数据集`;
            return `<button type="button" class="sm-cat-card${on ? ' active' : ''}" data-pick-cat="${esc(c.name)}">
              <strong>${esc(c.name)}</strong>
              <span>${esc(meta)}</span>
            </button>`;
          }).join('') + `</div>`;
        }

        if (st.classification && cats.some(c => c.name === st.classification)) {
          h += renderTrainForm();
        }
        h += renderJobsSection();
        body.innerHTML = h;
        bindMainEvents();
        bindJobEvents();
      }

      function bindDetailEvents() {
        const m = st.selectedModel;
        if (!m) return;
        const actBtn = $('#sm-activate-btn');
        if (actBtn) actBtn.onclick = async () => {
          try {
            toast(`正在启用模型「${esc(m.name)}」推理实例…`, 'info');
            await post('/parts-studio/training/model/activate', {
              name: m.name,
              dataset_type: m.dataset_type || 'default',
            });
            toast('已发送启用指令，正在刷新实例状态', 'ok');
            await refreshModelsAndJobs();
            ensurePolling();
          } catch (e) { toast(esc(e.message), 'err'); }
        };
        const deactBtn = $('#sm-deactivate-btn');
        if (deactBtn) deactBtn.onclick = async () => {
          if (!await confirmBox('停用推理实例', `确定停用模型「${m.name}」的推理实例吗？`, '停用')) return;
          try {
            await post('/parts-studio/training/model/deactivate', {
              name: m.name,
              dataset_type: m.dataset_type || 'default',
            });
            toast('推理实例已停用', 'ok');
            await refreshModelsAndJobs();
          } catch (e) { toast(esc(e.message), 'err'); }
        };
        const ftBtn = $('#sm-finetune-this');
        if (ftBtn) ftBtn.onclick = () => {
          st.domain = m.dataset_type || st.domain;
          st.view = 'main';
          st.trainMode = 'finetune';
          st.baseModel = m.name;
          renderTree();
          renderMain();
        };
      }

      function bindMainEvents() {
        const body = $('#sm-main-body');
        const goDs = $('#sm-manage-dom-ds');
        if (goDs) goDs.onclick = () => go('datasets', { domain: st.domain });

        body.querySelectorAll('[data-pick-cat]').forEach(btn => {
          btn.onclick = () => selectClassificationForTrain(btn.dataset.pickCat);
        });

        body.querySelectorAll('[data-train-mode]').forEach(btn => {
          btn.onclick = () => {
            st.trainMode = btn.dataset.trainMode;
            if (st.trainMode === 'finetune' && !st.baseModel) {
              const first = (st.modelsByDomain[st.domain] || [])[0];
              st.baseModel = first ? first.name : '';
            }
            renderMain();
          };
        });

        const outName = $('#sm-out-name');
        if (outName) outName.oninput = e => { st.modelName = e.target.value; };
        const presetSel = $('#sm-preset');
        if (presetSel) presetSel.onchange = e => {
          st.preset = e.target.value;
          const pr = TRAIN_PRESETS[st.preset];
          if (pr) { st.epochs = pr.epochs; st.batchSize = pr.batch_size; }
          renderMain();
        };
        const epIn = $('#sm-epochs');
        if (epIn) epIn.oninput = e => { st.epochs = Number(e.target.value) || 100; };
        const bsIn = $('#sm-batch');
        if (bsIn) bsIn.oninput = e => { st.batchSize = Number(e.target.value) || 4; };
        const baseSel = $('#sm-base-model');
        if (baseSel) baseSel.onchange = e => { st.baseModel = e.target.value; };

        body.querySelectorAll('[data-cls-en]').forEach(cb => {
          cb.onchange = () => {
            const en = cb.dataset.clsEn;
            if (cb.checked) {
              if (!st.selectedClasses.includes(en)) st.selectedClasses.push(en);
            } else {
              st.selectedClasses = st.selectedClasses.filter(x => x !== en);
            }
            cb.closest('.sm-cls-chip').classList.toggle('on', cb.checked);
          };
        });

        const rePrev = $('#sm-repreview');
        if (rePrev) rePrev.onclick = () => runPreview();

        const submitBtn = $('#sm-submit-train');
        if (submitBtn) submitBtn.onclick = async () => {
          if (st.selectedClasses.length < 2) {
            toast('请至少选择 2 个部件类别', 'warn');
            return;
          }
          const name = (st.modelName || defaultModelName(st.domain, st.classification)).trim();
          if (!name) { toast('请填写输出模型名称', 'warn'); return; }
          try {
            const r = await post('/parts-studio/training/submit', {
              domain: st.domain,
              classification: st.classification,
              model_name: name,
              mode: st.trainMode,
              base_model: st.trainMode === 'finetune' ? st.baseModel : '',
              classes: st.selectedClasses,
              epochs: st.epochs,
              batch_size: st.batchSize,
              preset: st.preset,
            });
            toast(`训练作业已提交：${esc(r.job_id || name)}`, 'ok');
            if (r.job_id) st.selectedLogJob = r.job_id;
            await refreshModelsAndJobs();
            ensurePolling();
          } catch (e) { toast(esc(e.message), 'err'); }
        };
      }

      function bindJobEvents() {
        const body = $('#sm-main-body');
        const refBtn = $('#sm-jobs-refresh');
        if (refBtn) refBtn.onclick = () => refreshModelsAndJobs();
        const logRef = $('#sm-log-refresh');
        if (logRef) logRef.onclick = () => loadJobLog(st.selectedLogJob);

        body.querySelectorAll('[data-job-log]').forEach(btn => {
          btn.onclick = () => loadJobLog(btn.dataset.jobLog);
        });
        body.querySelectorAll('[data-job-cancel]').forEach(btn => {
          btn.onclick = async () => {
            const jid = btn.dataset.jobCancel;
            if (!await confirmBox('取消训练', `确定取消训练作业「${jid}」吗？`, '取消训练')) return;
            try {
              await post(`/parts-studio/training/cancel/${encodeURIComponent(jid)}`, {});
              toast('已发送取消指令', 'ok');
              await refreshModelsAndJobs();
            } catch (e) { toast(esc(e.message), 'err'); }
          };
        });
      }

      async function loadGeoCounts(domId) {
        if (!domId) { st.geoCounts = {}; return; }
        try {
          const qs = `business=${encodeURIComponent(PART_BUSINESS_ID)}&domain=${encodeURIComponent(domId)}`;
          const data = await get(`/parts-studio/classifications?${qs}`);
          const map = {};
          (data.classifications || []).forEach(c => { map[c.name] = c.geometry_count || 0; });
          st.geoCounts = map;
        } catch { st.geoCounts = {}; }
      }

      async function runPreview() {
        if (!st.domain || !st.classification) return;
        st.previewLoading = true;
        renderMain();
        try {
          st.preview = await post('/parts-studio/training/resolve_dataset', {
            business: PART_BUSINESS_ID,
            domain: st.domain,
            classification: st.classification,
          });
        } catch (e) {
          st.preview = { ok: false, error: e.message };
        } finally {
          st.previewLoading = false;
          renderMain();
        }
      }

      async function loadJobLog(jobId) {
        if (!jobId) return;
        st.selectedLogJob = jobId;
        try {
          const r = await get(`/parts-studio/training/log/${encodeURIComponent(jobId)}?tail=120`);
          st.logLines = r.lines || (r.log ? String(r.log).split('\n') : []);
        } catch (e) {
          st.logLines = ['读取日志失败：' + e.message];
        }
        renderMain();
      }

      async function selectDomainForTrain(domId) {
        st.domain = domId;
        st.view = 'main';
        st.selectedModel = null;
        st.classification = '';
        st.preview = null;
        st.trainMode = 'scratch';
        st.baseModel = '';
        st.modelName = '';
        st.openDomains.add(domId);
        renderTree();
        renderMain();
        await loadGeoCounts(domId);
        renderMain();
      }

      async function selectClassificationForTrain(clsName) {
        st.classification = clsName;
        st.modelName = defaultModelName(st.domain, clsName);
        renderMain();
        await runPreview();
      }

      function selectModelDetail(domId, modelName) {
        const hit = (st.modelsByDomain[domId] || []).find(m => m.name === modelName);
        if (!hit) return;
        st.view = 'detail';
        st.selectedModel = hit;
        renderTree();
        renderMain();
      }

      async function refreshModelsAndJobs() {
        const [mData, jData] = await Promise.all([
          get('/parts-studio/training/models').catch(e => ({ ok: false, error: e.message, models: [] })),
          get('/parts-studio/training/jobs').catch(() => ({ ok: true, jobs: [] })),
        ]);
        if (mData && mData.ok === false && mData.error) {
          st.modelsError = mData.error;
          st.models = [];
        } else {
          st.modelsError = '';
          st.models = (mData && mData.models) || [];
        }
        st.modelsByDomain = groupModels(st.models);
        st.jobs = (jData && jData.jobs) || [];
        $('#sm-model-total').textContent = String(st.models.length);

        if (st.view === 'detail' && st.selectedModel) {
          const list = st.modelsByDomain[st.selectedModel.dataset_type || 'default'] || [];
          const fresh = list.find(x => x.name === st.selectedModel.name);
          if (fresh) st.selectedModel = fresh;
        }
        renderTree();
        renderMain();
      }

      function ensurePolling() {
        const hasLive = (st.jobs || []).some(j => j.status === 'queued' || j.status === 'running')
          || (st.models || []).some(m => modelStateOf(m) === 'starting');
        if (!hasLive) {
          if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
          return;
        }
        if (pollTimer) return;
        pollTimer = setInterval(async () => {
          await refreshModelsAndJobs();
          if (st.selectedLogJob) await loadJobLog(st.selectedLogJob);
          ensurePolling();
        }, 3000);
      }

      async function loadAll() {
        $('#sm-status').textContent = '正在读取领域与模型…';
        try {
          const [cfg, tree] = await Promise.all([
            get('/parts-studio/config').catch(() => ({})),
            get('/parts-studio/datasets/tree'),
          ]);
          st.cfg = cfg || {};
          st.root = tree.root || '';
          st.businesses = tree.businesses || [];
          const biz = getBiz();
          const domains = (biz && biz.domains) || [];
          if (!st.domain && domains[0]) {
            st.domain = domains[0].id;
            st.openDomains.add(domains[0].id);
          }
          await Promise.all([loadGeoCounts(st.domain), refreshModelsAndJobs()]);
          const modeTag = st.cfg.part_training_url ? `训练服：${st.cfg.part_training_url}` : '本机只读模式';
          $('#sm-root').textContent = `${modeTag}${st.root ? ' · ' + st.root : ''}`;
          $('#sm-status').textContent = `共 ${st.models.length} 个模型 · ${domains.length} 个领域`;
          if (st.classification && st.view === 'main') await runPreview();
          ensurePolling();
        } catch (e) {
          $('#sm-status').textContent = e.message;
          $('#sm-tree').innerHTML = `<div class="ds-empty">${esc(e.message)}</div>`;
        }
      }

      $('#sm-refresh').onclick = () => loadAll();
      $('#sm-cfg-btn').onclick = () => openStudioConfigModal(() => loadAll());
      $('#sm-goto-ds').onclick = () => go('datasets', st.domain ? { domain: st.domain } : {});

      await loadAll();
    },
  };
}
