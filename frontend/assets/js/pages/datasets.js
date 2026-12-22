/* ============================================================
   04A 数据集管理（独立菜单 · 复刻 GridStarAgent 左树右栏布局）
   ------------------------------------------------------------
   - 左侧树栏：业务方向（部件自动识别 [已开放]）→ 领域列表（显示分类数）+ 新建领域
   - 右侧主区：顶部工具条（面包屑 / 新建分类 / 新建数据集 / 上传 .pgd / 一键转 .npz /
               唤起 GridStar 标注 / 连接设置 / 刷新）+ 分类表 → 数据集表 → 数据集详情下钻
   - 严格只归属「部件自动识别（part-recognition）」，与缺陷识别 DF-* 及 Milvus 知识库独立
   ============================================================ */
import { API, can, confirmBox, del, esc, get, go, pageState, post, toast } from '../core.js';
import {
  PART_BUSINESS_ID,
  fmtBytes,
  fmtShortTime,
  openGridStarDesktop,
  openStudioConfigModal,
  promptInputModal,
} from './mesh-part-studio.js';

const STATUS_LABELS = { ready: '就绪', draft: '草稿', empty: '空', annotating: '标注中' };
const statusLabel = s => STATUS_LABELS[s] || s || '—';

export default async function datasetsPage(q = {}) {
  const st = pageState('datasets-workspace', () => ({
    cfg: {},
    root: '',
    businesses: [],
    business: PART_BUSINESS_ID,
    domain: q.domain || '',
    classification: q.classification || '',
    classifications: [],
    datasets: [],
    detail: null,
    curPath: '',
    error: '',
  }));
  if (q.domain) st.domain = q.domain;
  if (q.classification) st.classification = q.classification;

  const html = `
  <div class="ds-shell" id="ds-shell">
    <aside class="ds-sidebar">
      <div class="ds-side-head">
        <div>
          <div class="ds-side-title">数据集目录 <span class="ds-count-badge" id="ds-total">0</span></div>
          <div class="ds-side-sub" id="ds-status">正在读取数据集…</div>
        </div>
        <button class="btn tiny" type="button" id="ds-add-domain" title="新建领域" ${can('train') ? '' : 'disabled'}>＋ 领域</button>
      </div>
      <div class="ds-tree" id="ds-tree"></div>
      <div class="ds-side-foot">
        <div class="ds-root-path" id="ds-root">数据集按「业务 / 领域 / 分类 / 数据集 / 版本」存放。</div>
        <div class="ds-side-actions">
          <button class="btn tiny" type="button" id="ds-cfg-btn">连接设置 ⚙</button>
          <button class="btn tiny" type="button" id="ds-goto-models">去小模型管理 →</button>
        </div>
      </div>
    </aside>

    <section class="ds-main">
      <div class="ds-toolbar">
        <div class="ds-crumb-wrap">
          <div class="ds-crumbs" id="ds-crumbs">请从左侧选择一个领域</div>
          <div class="ds-path" id="ds-path"></div>
        </div>
        <div class="ds-tool-btns">
          <button class="btn small primary" type="button" id="ds-new-cls" hidden ${can('train') ? '' : 'disabled'}>＋ 新建分类</button>
          <button class="btn small primary" type="button" id="ds-new-ds" hidden ${can('train') ? '' : 'disabled'}>＋ 新建数据集</button>
          <button class="btn small" type="button" id="ds-upload-pgd" hidden ${can('train') ? '' : 'disabled'}>上传 .pgd</button>
          <button class="btn small" type="button" id="ds-convert-npz" hidden ${can('train') ? '' : 'disabled'}>一键转 .npz</button>
          <button class="btn small" type="button" id="ds-open-gs" title="拉起或将本机 GridStar 主窗口切换到前台">在 GridStar 标注 ↗</button>
          <button class="btn small" type="button" id="ds-refresh">刷新</button>
          <input type="file" id="ds-pgd-input" accept=".pgd" multiple hidden>
        </div>
      </div>

      <div class="ds-content" id="ds-content">
        <div class="ds-empty">从左侧选一个领域，即可查看其下分类与标注数据集。</div>
      </div>
    </section>
  </div>`;

  return {
    html,
    async mount(root) {
      const $ = s => root.querySelector(s);

      const getBiz = id => (st.businesses || []).find(b => b.id === id) || null;
      const getDomain = (bizId, domId) => {
        const b = getBiz(bizId);
        return b ? (b.domains || []).find(d => d.id === domId) || null : null;
      };

      function updateToolbar() {
        const inDomain = !!(st.business && st.domain);
        const inCls = !!(inDomain && st.classification);
        const inDetail = !!(inCls && st.detail);
        $('#ds-new-cls').hidden = !(inDomain && !inCls);
        $('#ds-new-ds').hidden = !(inCls && !inDetail);
        $('#ds-upload-pgd').hidden = !inCls;
        $('#ds-convert-npz').hidden = !inCls;

        const biz = getBiz(st.business);
        const dom = getDomain(st.business, st.domain);
        if (!inDomain) {
          $('#ds-crumbs').innerHTML = '请从左侧选择一个领域';
        } else if (!inCls) {
          $('#ds-crumbs').innerHTML = `<b>${esc(biz ? biz.name : st.business)}</b> <span class="ds-sep">/</span> <span>${esc(dom ? dom.name : st.domain)}</span>`;
        } else if (!inDetail) {
          $('#ds-crumbs').innerHTML = `<b>${esc(biz ? biz.name : st.business)}</b> <span class="ds-sep">/</span> <button type="button" class="ds-crumb-btn" id="ds-back-domain">${esc(dom ? dom.name : st.domain)}</button> <span class="ds-sep">/</span> <span>${esc(st.classification)}</span>`;
        } else {
          $('#ds-crumbs').innerHTML = `<b>${esc(biz ? biz.name : st.business)}</b> <span class="ds-sep">/</span> <button type="button" class="ds-crumb-btn" id="ds-back-domain">${esc(dom ? dom.name : st.domain)}</button> <span class="ds-sep">/</span> <button type="button" class="ds-crumb-btn" id="ds-back-cls">${esc(st.classification)}</button> <span class="ds-sep">/</span> <span>${esc(st.detail.name)}</span>`;
        }
        $('#ds-path').textContent = st.curPath || '';

        const backDom = $('#ds-back-domain');
        if (backDom) backDom.onclick = () => selectDomain(st.business, st.domain);
        const backCls = $('#ds-back-cls');
        if (backCls) backCls.onclick = () => selectClassification(st.classification);
      }

      function renderTree() {
        const treeEl = $('#ds-tree');
        const activeBiz = (st.businesses || []).filter(b => b.status === 'active');
        if (!activeBiz.length) {
          treeEl.innerHTML = `<div class="ds-empty">${esc(st.error || '暂无业务方向')}</div>`;
          return;
        }
        treeEl.innerHTML = activeBiz.map(biz => {
          const domains = biz.domains || [];
          const rows = domains.map(dom => {
            const on = st.business === biz.id && st.domain === dom.id;
            return `<div class="ds-domain-row${on ? ' active' : ''}">
              <button type="button" class="ds-domain-btn${on ? ' active' : ''}" data-biz="${esc(biz.id)}" data-dom="${esc(dom.id)}" title="${esc(dom.desc || dom.name)}">
                <span class="ds-domain-name">${esc(dom.name)}</span>
                <b title="分类数">${dom.classification_count || 0}</b>
              </button>
              ${dom.custom && can('train') ? `<button type="button" class="ds-domain-del" data-del-dom="${esc(dom.id)}" title="删除自定义领域">×</button>` : ''}
            </div>`;
          }).join('');
          return `<div class="ds-biz-head"><span>${esc(biz.name)}</span><span class="ds-biz-badge">已开放</span></div>${rows}`;
        }).join('');

        treeEl.querySelectorAll('.ds-domain-btn').forEach(btn => {
          btn.onclick = () => selectDomain(btn.dataset.biz, btn.dataset.dom);
        });
        treeEl.querySelectorAll('.ds-domain-del').forEach(btn => {
          btn.onclick = async e => {
            e.stopPropagation();
            const domId = btn.dataset.delDom;
            if (!await confirmBox('删除领域', `确定删除自定义领域「${domId}」吗？仅允许删除空领域。`, '删除')) return;
            try {
              await del(`/parts-studio/domains/${encodeURIComponent(domId)}`);
              toast('领域已删除', 'ok');
              if (st.domain === domId) { st.domain = ''; st.classification = ''; st.detail = null; }
              await loadTree();
            } catch (err) { toast(esc(err.message), 'err'); }
          };
        });
      }

      function renderClassifications() {
        updateToolbar();
        const box = $('#ds-content');
        const items = st.classifications || [];
        if (!items.length) {
          box.innerHTML = `<div class="ds-empty">这个领域还没有分类。点右上角「＋ 新建分类」先建目录，再上传 .pgd 或在 GridStar 中写入标注产物。</div>`;
          return;
        }
        const rows = items.map(item => `
          <tr class="ds-click-row" data-open-cls="${esc(item.name)}">
            <td class="ds-name-cell"><strong>${esc(item.name)}</strong></td>
            <td class="ds-num">${item.geometry_count || 0} 个 .pgd</td>
            <td class="ds-num">${item.dataset_count || 0} 个数据集</td>
            <td class="ds-num">${esc(fmtShortTime(item.updated_at))}</td>
            <td class="ds-act-cell">
              <button type="button" class="btn tiny" data-open-cls="${esc(item.name)}">进入</button>
              ${can('train') ? `<button type="button" class="btn tiny danger" data-del-cls="${esc(item.name)}" title="删除该分类（需先清空其下数据集）">删除</button>` : ''}
            </td>
          </tr>`).join('');
        box.innerHTML = `<table class="table-v3 ds-table">
          <thead><tr><th>分类名称</th><th>几何文件 (.pgd)</th><th>数据集数</th><th>更新时间</th><th style="width:130px">操作</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>`;

        box.querySelectorAll('[data-open-cls]').forEach(el => {
          el.onclick = e => {
            if (e.target.closest('[data-del-cls]')) return;
            selectClassification(el.dataset.openCls);
          };
        });
        box.querySelectorAll('[data-del-cls]').forEach(btn => {
          btn.onclick = async e => {
            e.stopPropagation();
            const name = btn.dataset.delCls;
            if (!await confirmBox('删除分类', `确定删除分类「${name}」吗？（需先清空其下数据集）`, '删除')) return;
            try {
              const qs = `business=${encodeURIComponent(st.business)}&domain=${encodeURIComponent(st.domain)}`;
              await del(`/parts-studio/classifications/${encodeURIComponent(name)}?${qs}`);
              toast('分类已删除', 'ok');
              await loadTree();
            } catch (err) { toast(esc(err.message), 'err'); }
          };
        });
      }

      function renderDatasets() {
        updateToolbar();
        const box = $('#ds-content');
        const items = st.datasets || [];
        if (!items.length) {
          box.innerHTML = `<div class="ds-empty">分类「${esc(st.classification)}」下还没有数据集。点右上角「＋ 新建数据集」或直接「上传 .pgd」后「一键转 .npz」。</div>`;
          return;
        }
        const rows = items.map(item => `
          <tr class="ds-click-row" data-open-ds="${esc(item.name)}">
            <td class="ds-name-cell"><strong>${esc(item.name)}</strong></td>
            <td class="ds-num">${esc(item.version || '—')}</td>
            <td class="ds-num">${item.sample_count || 0}</td>
            <td class="ds-num">${item.class_count || 0}</td>
            <td><span class="pf-pill ${item.status === 'ready' ? 'ok' : (item.status === 'annotating' ? 'warn' : '')}">${esc(statusLabel(item.status))}</span></td>
            <td class="ds-num">${esc(fmtShortTime(item.updated_at))}</td>
            <td class="ds-act-cell">
              <button type="button" class="btn tiny" data-open-ds="${esc(item.name)}">详情</button>
              ${can('train') ? `<button type="button" class="btn tiny danger" data-del-ds="${esc(item.name)}" title="删除该数据集（含所有版本）">删除</button>` : ''}
            </td>
          </tr>`).join('');
        box.innerHTML = `<table class="table-v3 ds-table">
          <thead><tr><th>数据集</th><th>最新版本</th><th>样本数</th><th>类别数</th><th>状态</th><th>更新时间</th><th style="width:130px">操作</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>`;

        box.querySelectorAll('[data-open-ds]').forEach(el => {
          el.onclick = e => {
            if (e.target.closest('[data-del-ds]')) return;
            loadDetail(el.dataset.openDs);
          };
        });
        box.querySelectorAll('[data-del-ds]').forEach(btn => {
          btn.onclick = async e => {
            e.stopPropagation();
            const name = btn.dataset.delDs;
            if (!await confirmBox('删除数据集', `确定删除数据集「${name}」（含所有版本）吗？`, '删除')) return;
            try {
              await del(`/parts-studio/datasets/${encodeURIComponent(st.business)}/${encodeURIComponent(st.domain)}/${encodeURIComponent(st.classification)}/${encodeURIComponent(name)}`);
              toast('数据集已删除', 'ok');
              await loadTree();
            } catch (err) { toast(esc(err.message), 'err'); }
          };
        });
      }

      function renderDetail(data) {
        updateToolbar();
        const box = $('#ds-content');
        const versions = data.versions || [];
        const latest = versions[versions.length - 1];
        const vRows = versions.slice().reverse().map(v => `
          <tr>
            <td><b>${esc(v.version)}</b></td>
            <td class="ds-num">${v.sample_count || 0}</td>
            <td class="ds-num">${v.class_count || 0}</td>
            <td><span class="pf-pill ${v.status === 'ready' ? 'ok' : ''}">${esc(statusLabel(v.status))}</span></td>
            <td class="ds-num">${esc(fmtShortTime(v.updated_at))}</td>
            <td class="ds-num">${esc(fmtBytes(v.size_bytes))}</td>
          </tr>`).join('') || '<tr><td colspan="6" class="ds-num">暂无版本</td></tr>';
        const files = data.files || [];
        const fileHtml = files.length
          ? files.map(f => `<span class="ds-file-chip">${esc(f.name)} <small>${esc(fmtBytes(f.size))}</small></span>`).join('')
          : '<span class="pf-mini">最近版本里还没有样本文件，可点右上角「上传 .pgd」并「一键转 .npz」。</span>';

        box.innerHTML = `
          <div class="ds-detail-head">
            <div class="pf-row" style="gap:10px;align-items:center">
              <button type="button" class="btn tiny" id="ds-detail-back">← 返回列表</button>
              <h3 style="margin:0">${esc(data.name || '')}</h3>
              ${latest ? `<span class="pf-pill ${latest.status === 'ready' ? 'ok' : ''}">${esc(statusLabel(latest.status))}</span>` : ''}
            </div>
            <button type="button" class="btn tiny primary" id="ds-go-train-this">用此分类去训练 →</button>
          </div>
          <div class="ds-detail-sec">
            <div class="ds-sec-title">版本历史</div>
            <table class="table-v3 ds-table">
              <thead><tr><th>版本</th><th>样本数</th><th>类别数</th><th>状态</th><th>更新时间</th><th>体积</th></tr></thead>
              <tbody>${vRows}</tbody>
            </table>
          </div>
          <div class="ds-detail-sec">
            <div class="ds-sec-title">最近版本文件（最多显示 100 个）</div>
            <div class="ds-file-list">${fileHtml}</div>
          </div>`;
        $('#ds-detail-back').onclick = () => selectClassification(st.classification);
        $('#ds-go-train-this').onclick = () => go('small-models', { domain: st.domain, classification: st.classification });
      }

      async function loadClassifications() {
        st.classification = '';
        st.detail = null;
        st.datasets = [];
        updateToolbar();
        $('#ds-content').innerHTML = '<div class="ds-empty">正在读取分类…</div>';
        try {
          const qs = `business=${encodeURIComponent(st.business)}&domain=${encodeURIComponent(st.domain)}`;
          const data = await get(`/parts-studio/classifications?${qs}`);
          st.classifications = data.classifications || [];
          st.curPath = data.path || '';
          renderClassifications();
        } catch (e) {
          $('#ds-content').innerHTML = `<div class="ds-empty">${esc(e.message)}</div>`;
        }
      }

      async function loadDatasets() {
        st.detail = null;
        updateToolbar();
        $('#ds-content').innerHTML = '<div class="ds-empty">正在读取数据集…</div>';
        try {
          const qs = `business=${encodeURIComponent(st.business)}&domain=${encodeURIComponent(st.domain)}&classification=${encodeURIComponent(st.classification)}`;
          const data = await get(`/parts-studio/datasets?${qs}`);
          st.datasets = data.datasets || [];
          st.curPath = data.path || '';
          renderDatasets();
        } catch (e) {
          $('#ds-content').innerHTML = `<div class="ds-empty">${esc(e.message)}</div>`;
        }
      }

      async function loadDetail(name) {
        $('#ds-content').innerHTML = '<div class="ds-empty">正在读取数据集详情…</div>';
        try {
          const data = await get(`/parts-studio/datasets/${encodeURIComponent(st.business)}/${encodeURIComponent(st.domain)}/${encodeURIComponent(st.classification)}/${encodeURIComponent(name)}`);
          st.detail = data;
          renderDetail(data);
        } catch (e) {
          $('#ds-content').innerHTML = `<div class="ds-empty">${esc(e.message)}</div>`;
        }
      }

      function selectDomain(bizId, domId) {
        st.business = bizId;
        st.domain = domId;
        st.classification = '';
        st.detail = null;
        renderTree();
        loadClassifications();
      }

      function selectClassification(clsName) {
        st.classification = clsName;
        st.detail = null;
        loadDatasets();
      }

      async function loadTree() {
        $('#ds-status').textContent = '正在读取数据集…';
        try {
          const [cfg, data] = await Promise.all([
            get('/parts-studio/config').catch(() => ({})),
            get('/parts-studio/datasets/tree'),
          ]);
          st.cfg = cfg || {};
          st.root = data.root || '';
          st.businesses = data.businesses || [];
          st.error = '';
          const total = st.businesses.reduce((sum, b) =>
            sum + (b.domains || []).reduce((s, d) => s + (d.dataset_count || 0), 0), 0);
          $('#ds-total').textContent = String(total);
          const modeTag = st.cfg.part_dataset_admin_url ? `远端：${st.cfg.part_dataset_admin_url}` : '本机目录';
          $('#ds-root').textContent = st.root ? `${modeTag} · ${st.root}` : '数据集按「业务 / 领域 / 分类 / 数据集 / 版本」存放。';
          $('#ds-status').textContent = total ? `共 ${total} 个数据集` : '还没有数据集；可在 GridStar 标注或上传 .pgd。';

          const biz = getBiz(st.business) || st.businesses.find(b => b.status === 'active');
          if (biz) {
            st.business = biz.id;
            if (!st.domain || !(biz.domains || []).some(d => d.id === st.domain)) {
              st.domain = (biz.domains && biz.domains[0] && biz.domains[0].id) || '';
              st.classification = '';
              st.detail = null;
            }
          }
          renderTree();
          if (st.business && st.domain) {
            if (st.classification) await loadDatasets();
            else await loadClassifications();
          } else {
            updateToolbar();
          }
        } catch (e) {
          st.error = e.message;
          $('#ds-status').textContent = e.message;
          $('#ds-tree').innerHTML = `<div class="ds-empty">${esc(e.message)}</div>`;
        }
      }

      /* ---------- 工具栏事件绑定 ---------- */
      $('#ds-add-domain').onclick = async () => {
        const res = await promptInputModal({
          title: '新建领域',
          message: '领域会挂在「部件自动识别」下，作为数据集与模型训练的一级目录。',
          placeholder: '如：无人机、旋翼机',
          confirmText: '创建领域',
          extraFields: `<label class="field" style="margin-top:8px"><span>说明（可选）</span><input class="input" data-extra-field="desc" placeholder="简短描述该领域气动构型"></label>`,
        });
        if (!res) return;
        const name = typeof res === 'string' ? res : res.value;
        const desc = typeof res === 'object' ? (res.desc || '') : '';
        try {
          const r = await post('/parts-studio/domains', { name, desc });
          toast(`领域「${esc(name)}」已创建`, 'ok');
          if (r && r.domain && r.domain.id) st.domain = r.domain.id;
          st.classification = '';
          await loadTree();
        } catch (e) { toast(esc(e.message), 'err'); }
      };

      $('#ds-new-cls').onclick = async () => {
        if (!st.business || !st.domain) return;
        const name = await promptInputModal({
          title: '新建分类',
          message: '会在当前领域下创建分类目录（文件夹名），GridStar 按分类写入 .pgd 与标注产物。',
          placeholder: '如：ma6-missile、delta-wing',
          confirmText: '创建分类',
        });
        if (!name) return;
        try {
          const qs = `business=${encodeURIComponent(st.business)}&domain=${encodeURIComponent(st.domain)}`;
          await post(`/parts-studio/classifications?${qs}`, { name });
          toast('分类已创建', 'ok');
          await loadTree();
        } catch (e) { toast(esc(e.message), 'err'); }
      };

      $('#ds-new-ds').onclick = async () => {
        if (!st.business || !st.domain || !st.classification) return;
        const name = await promptInputModal({
          title: '新建数据集',
          message: '会在当前分类下创建 v1 目录与 manifest.json。',
          placeholder: '如：batch-01',
          confirmText: '创建数据集',
        });
        if (!name) return;
        try {
          const qs = `business=${encodeURIComponent(st.business)}&domain=${encodeURIComponent(st.domain)}&classification=${encodeURIComponent(st.classification)}`;
          await post(`/parts-studio/datasets?${qs}`, { name });
          toast('数据集已创建', 'ok');
          await loadTree();
        } catch (e) { toast(esc(e.message), 'err'); }
      };

      $('#ds-upload-pgd').onclick = () => $('#ds-pgd-input').click();
      $('#ds-pgd-input').onchange = async e => {
        const files = [...(e.target.files || [])];
        e.target.value = '';
        if (!files.length || !st.classification) return;
        let ok = 0;
        for (const f of files) {
          const fd = new FormData();
          fd.append('file', f);
          const qs = `business=${encodeURIComponent(st.business)}&domain=${encodeURIComponent(st.domain)}&classification=${encodeURIComponent(st.classification)}`;
          try {
            const resp = await fetch(`${API}/parts-studio/pgd/upload?${qs}`, { method: 'POST', body: fd });
            const j = await resp.json();
            if (!resp.ok) throw new Error(j.detail || j.message || '上传失败');
            ok++;
          } catch (err) {
            toast(`${esc(f.name)} 上传失败：${esc(err.message)}`, 'err');
          }
        }
        if (ok) {
          toast(`已上传 ${ok} 个 .pgd 文件`, 'ok');
          await loadTree();
        }
      };

      $('#ds-convert-npz').onclick = async () => {
        if (!st.classification) return;
        const dsName = (st.detail && st.detail.name) || (st.datasets[0] && st.datasets[0].name) || 'converted';
        try {
          toast('正在将 .pgd 转换为 .npz 训练样本…', 'info');
          const r = await post('/parts-studio/pgd/convert', {
            business: st.business,
            domain: st.domain,
            classification: st.classification,
            dataset: dsName,
          });
          toast(`转换完成：生成 ${r.converted || 0} 个 .npz 样本（跳过 ${r.skipped || 0}）`, 'ok');
          await loadTree();
        } catch (e) { toast(esc(e.message), 'err'); }
      };

      $('#ds-open-gs').onclick = () => openGridStarDesktop();
      $('#ds-refresh').onclick = () => loadTree();
      $('#ds-cfg-btn').onclick = () => openStudioConfigModal(() => loadTree());
      $('#ds-goto-models').onclick = () => go('small-models', st.domain ? { domain: st.domain } : {});

      await loadTree();
    },
  };
}
