/* 05 知识库 · 多模态视觉工作台（独立模块，与文本知识库/图谱完全解耦）。
 * 覆盖三项核心能力，一屏紧凑切换：
 *   1. 以图搜图 / 以文搜图 + 样本入库（Milvus 独立多模态向量空间）
 *   2. GridStar 缺陷识别对比验证 + 准确率统计
 *   3. 网格生成前三维模型机型识别（飞机 / 导弹 / 空天飞机等 → 推荐工作流 Skill）
 */
import {API, get, post, del, esc, chip, toast, modal, confirmBox, can} from '../core.js';

const ASSET_LABELS = {defect:'缺陷样本', normal:'合格基准', model_geometry:'三维外形', document:'图文资料'};
const VEH_OPTS = [['','不限机型'],['missile','导弹'],['aircraft','飞机'],['spaceplane','空天飞机'],['rocket','运载火箭'],['uav','无人机'],['helicopter','直升机']];

function hitCards(hits) {
  if (!hits || !hits.length) return '<div class="pf-empty">暂无匹配的视觉样本（可先在右上角「＋入库视觉样本」上传样本）</div>';
  return `<div class="pf-card-grid" style="margin-top:8px">${hits.map(h => {
    const it = h.item || h;
    const iid = it.item_id;
    const score = typeof h.score === 'number' ? chip('相似 ' + h.score.toFixed(3), h.score >= 0.6 ? 'ok' : 'info') : '';
    return `<div class="pf-sec" style="padding:10px;display:flex;gap:10px;align-items:flex-start">
      <img src="${API}/knowledge/multimodal/items/${encodeURIComponent(iid)}/raw" alt="${esc(it.title || '')}"
           style="width:72px;height:54px;object-fit:cover;border-radius:6px;border:1px solid var(--line,#1e293b);flex-shrink:0;background:#0f172a"
           onerror="this.style.display='none'">
      <div style="flex:1;min-width:0">
        <div class="pf-between"><b class="card-h-title">${esc(it.title || ('样本 #' + iid))}</b>${score}</div>
        <div class="pf-row" style="flex-wrap:wrap;gap:4px;margin-top:4px">
          ${chip(ASSET_LABELS[it.asset_type] || it.asset_type || '样本', 'blue')}
          ${it.vehicle_category ? chip(it.vehicle_category, 'teal') : ''}
          ${it.defect_type ? chip(it.defect_type, 'amber') : ''}
        </div>
        <div class="pf-mini" style="margin-top:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(it.description || ('ID #' + iid))}</div>
      </div>
      ${can('knowledge_write') ? `<button class="btn tiny ghost" data-mm-del="${iid}" title="删除样本">×</button>` : ''}
    </div>`;
  }).join('')}</div>`;
}

export async function mountMultimodal(root, libs = []) {
  const host = root.querySelector('#mm-host');
  if (!host) return;
  host.innerHTML = '<div class="pf-empty">加载多模态知识库…</div>';
  try {
    const [st, listRes, met] = await Promise.all([
      get('/knowledge/multimodal/status'),
      get('/knowledge/multimodal/items?limit=12'),
      get('/knowledge/multimodal/metrics/verification'),
    ]);
    const emb = st.embedding || {};
    const cnt = st.counts || {};
    const libOpts = `<option value="">全平台共享</option>` + libs.map(l => `<option value="${esc(l.library_id)}">${esc(l.name)}</option>`).join('');
    const vehOpts = VEH_OPTS.map(([v, l]) => `<option value="${v}">${l}</option>`).join('');

    host.innerHTML = `
      <div class="pf-between" style="margin-bottom:8px;flex-wrap:wrap;gap:8px">
        <div class="pf-row" style="flex-wrap:wrap;gap:6px">
          ${chip((emb.degraded ? '离线视觉特征兜底' : (emb.label || emb.model || '多模态向量')), emb.degraded ? 'warn' : 'ok')}
          ${chip((emb.dimension || 128) + ' 维', 'info')}
          ${chip('总样本 ' + (cnt.total || 0))}
          ${chip('缺陷 ' + (cnt.defect || 0) + ' / 外形 ' + (cnt.model_geometry || 0), 'teal')}
          ${chip('核验一致率 ' + (((met.kb_agreement_rate || 0) * 100).toFixed(0)) + '%（' + (met.total_verifications || 0) + ' 次）', 'info')}
        </div>
        <div class="pf-row" style="gap:6px">
          ${can('knowledge_write') ? '<button class="btn small primary" id="mm-add-btn">＋ 入库视觉样本</button>' : ''}
        </div>
      </div>
      <div class="pf-tabs" style="margin-bottom:8px">
        <div class="pf-tab active" data-mm-mode="search">以图/以文检索</div>
        <div class="pf-tab" data-mm-mode="verify">缺陷对比验证</div>
        <div class="pf-tab" data-mm-mode="classify">网格前机型识别</div>
      </div>
      <section class="pf-sec" data-mm-pane="search">
        <div class="pf-row" style="flex-wrap:wrap;gap:6px">
          <input class="pf-input" id="mm-q" placeholder="输入视觉描述（以文搜图），或同时选图做图文混合检索…" style="flex:1;min-width:200px">
          <input type="file" id="mm-q-file" accept="image/*" class="pf-input" style="max-width:210px" title="选择查询截图（以图搜图）">
          <select class="pf-select" id="mm-f-type" style="max-width:118px"><option value="">全部类型</option><option value="defect">缺陷样本</option><option value="normal">合格基准</option><option value="model_geometry">三维外形</option></select>
          <select class="pf-select" id="mm-f-veh" style="max-width:112px">${vehOpts}</select>
          <button class="btn small primary" id="mm-search-btn">检索</button>
          <button class="btn small" id="mm-reset-btn">最新样本</button>
        </div>
        <div id="mm-results" style="max-height:46vh;overflow:auto">${hitCards(listRes.items)}</div>
      </section>
      <section class="pf-sec" data-mm-pane="verify" style="display:none">
        <div class="pf-row" style="flex-wrap:wrap;gap:6px">
          <input class="pf-input" id="mm-v-label" placeholder="检测器预测标签，如 hole / overlap / badface" style="max-width:220px">
          <input class="pf-input" id="mm-v-conf" type="number" step="0.05" min="0" max="1" value="0.78" style="max-width:95px" title="检测器置信度">
          <select class="pf-select" id="mm-v-veh" style="max-width:118px">${vehOpts}</select>
          <input type="file" id="mm-v-file" accept="image/*" class="pf-input" style="max-width:220px">
          <button class="btn small primary" id="mm-v-run">上传核验</button>
          <button class="btn small" id="mm-v-cap" title="直接抓拍本机正在运行的 GridStar 窗口">抓拍 GridStar 核验</button>
        </div>
        <div id="mm-v-out" style="margin-top:8px"><div class="pf-mini">将 GridStar 缺陷截图与多模态知识库历史样本做 k-NN 共识交叉比对，自动识别疑似误报、错分与新缺陷。</div></div>
      </section>
      <section class="pf-sec" data-mm-pane="classify" style="display:none">
        <div class="pf-row" style="flex-wrap:wrap;gap:6px">
          <input type="file" id="mm-c-files" accept="image/*" multiple class="pf-input" style="max-width:250px" title="可多选多个视口角度截图">
          <input class="pf-input" id="mm-c-hint" placeholder="可选提示（如文件名或特征）" style="flex:1;min-width:160px">
          <button class="btn small primary" id="mm-c-run">识别机型并推荐工作流</button>
          <button class="btn small" id="mm-c-cap">抓拍 GridStar 识别</button>
        </div>
        <div id="mm-c-out" style="margin-top:8px"><div class="pf-mini">网格划分前识别当前数模是飞机、导弹、空天飞机、火箭或旋翼机，自动匹配对应 CFD 网格工作流 Skill。</div></div>
      </section>`;

    host.querySelectorAll('[data-mm-mode]').forEach(t => t.onclick = () => {
      const m = t.dataset.mmMode;
      host.querySelectorAll('[data-mm-mode]').forEach(x => x.classList.toggle('active', x.dataset.mmMode === m));
      host.querySelectorAll('[data-mm-pane]').forEach(p => { p.style.display = p.dataset.mmPane === m ? 'block' : 'none'; });
    });

    const bindDel = () => {
      host.querySelectorAll('[data-mm-del]').forEach(b => b.onclick = async () => {
        if (!await confirmBox('删除视觉样本', '将从 SQLite 与 Milvus 多模态集合同步移除该样本。')) return;
        try { await del('/knowledge/multimodal/items/' + b.dataset.mmDel); toast('样本已删除', 'ok'); mountMultimodal(root, libs); }
        catch (e) { toast(esc(e.message), 'err'); }
      });
    };
    bindDel();

    host.querySelector('#mm-reset-btn').onclick = async () => {
      host.querySelector('#mm-q').value = '';
      host.querySelector('#mm-q-file').value = '';
      const d = await get('/knowledge/multimodal/items?limit=12');
      host.querySelector('#mm-results').innerHTML = hitCards(d.items);
      bindDel();
    };

    const runSearch = async () => {
      const q = host.querySelector('#mm-q').value.trim();
      const f = host.querySelector('#mm-q-file').files[0];
      const at = host.querySelector('#mm-f-type').value;
      const vc = host.querySelector('#mm-f-veh').value;
      const box = host.querySelector('#mm-results');
      if (!q && !f) { toast('请输入检索词或选择查询图片', 'warn'); return; }
      box.innerHTML = '<div class="pf-empty">多模态向量检索中…</div>';
      try {
        let d;
        if (f && q) {
          const fd = new FormData();
          fd.append('file', f); fd.append('query', q); fd.append('top_k', '8');
          if (at) fd.append('asset_type', at);
          if (vc) fd.append('vehicle_category', vc);
          const r = await fetch(API + '/knowledge/multimodal/search/hybrid', {method:'POST', body:fd, credentials:'same-origin'});
          d = await r.json(); if (!r.ok) throw new Error((d.error || {}).message || '检索失败');
        } else if (f) {
          const fd = new FormData();
          fd.append('file', f); fd.append('top_k', '8');
          if (at) fd.append('asset_type', at);
          if (vc) fd.append('vehicle_category', vc);
          const r = await fetch(API + '/knowledge/multimodal/search/image', {method:'POST', body:fd, credentials:'same-origin'});
          d = await r.json(); if (!r.ok) throw new Error((d.error || {}).message || '检索失败');
        } else {
          d = await post('/knowledge/multimodal/search/text', {query:q, top_k:8, asset_type:at, vehicle_category:vc});
        }
        box.innerHTML = hitCards(d.hits || []);
        bindDel();
      } catch (e) { box.innerHTML = `<div class="pf-empty">${esc(e.message)}</div>`; }
    };
    host.querySelector('#mm-search-btn').onclick = runSearch;
    host.querySelector('#mm-q').onkeydown = e => { if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); runSearch(); } };

    const doVerify = async (capture) => {
      const lbl = host.querySelector('#mm-v-label').value.trim();
      const conf = host.querySelector('#mm-v-conf').value || '0.75';
      const vc = host.querySelector('#mm-v-veh').value;
      const f = host.querySelector('#mm-v-file').files[0];
      if (!lbl) { toast('请填写检测器预测标签', 'warn'); return; }
      if (!capture && !f) { toast('请选择截图或点击「抓拍 GridStar 核验」', 'warn'); return; }
      const out = host.querySelector('#mm-v-out');
      out.innerHTML = '<div class="pf-empty">正在检索相似案例并交叉核验…</div>';
      try {
        const fd = new FormData();
        fd.append('predicted_label', lbl); fd.append('confidence', conf);
        if (vc) fd.append('vehicle_category', vc);
        if (capture) fd.append('capture_gridstar', '1');
        else if (f) fd.append('file', f);
        const r = await fetch(API + '/knowledge/multimodal/verify/defect', {method:'POST', body:fd, credentials:'same-origin'});
        const d = await r.json(); if (!r.ok) throw new Error((d.error || {}).message || '核验失败');
        out.innerHTML = `<div class="pf-row" style="flex-wrap:wrap;gap:6px;margin-bottom:6px">
          ${chip(d.status, d.is_consistent ? 'ok' : 'warn')}
          ${chip('检测器：' + d.predicted_label + ' (' + d.detector_confidence + ')', 'info')}
          ${chip('知识库共识：' + (d.kb_consensus_label || '无') + ' (' + d.kb_consensus_score + ')', 'teal')}
          ${d.needs_human_review ? chip('建议人工复核', 'amber') : chip('自动放行', 'ok')}
        </div><div class="pf-sub">${esc(d.reason)}</div>` + hitCards(d.similar_cases || []);
      } catch (e) { out.innerHTML = `<div class="pf-empty">${esc(e.message)}</div>`; }
    };
    host.querySelector('#mm-v-run').onclick = () => doVerify(false);
    host.querySelector('#mm-v-cap').onclick = () => doVerify(true);

    const doClassify = async (capture) => {
      const files = [...(host.querySelector('#mm-c-files').files || [])];
      const hint = host.querySelector('#mm-c-hint').value.trim();
      if (!capture && !files.length) { toast('请选择视口截图或点击「抓拍 GridStar 识别」', 'warn'); return; }
      const out = host.querySelector('#mm-c-out');
      out.innerHTML = '<div class="pf-empty">正在识别飞行器几何类别…</div>';
      try {
        const fd = new FormData();
        if (hint) fd.append('hint_text', hint);
        if (capture) fd.append('capture_gridstar', '1');
        else files.forEach(f => fd.append('files', f));
        const r = await fetch(API + '/knowledge/multimodal/classify/model', {method:'POST', body:fd, credentials:'same-origin'});
        const d = await r.json(); if (!r.ok) throw new Error((d.error || {}).message || '识别失败');
        out.innerHTML = `<div class="pf-row" style="flex-wrap:wrap;gap:6px;margin-bottom:6px">
          ${chip('识别机型：' + d.label_zh + ' (' + d.predicted_category + ')', 'ok')}
          ${chip('置信度 ' + d.confidence, 'info')}
          ${chip('推荐 Skill：' + d.recommended_skill, 'teal')}
          ${chip('网格预设：' + d.recommended_mesh_preset)}
        </div>` + hitCards(d.similar_models || []);
      } catch (e) { out.innerHTML = `<div class="pf-empty">${esc(e.message)}</div>`; }
    };
    host.querySelector('#mm-c-run').onclick = () => doClassify(false);
    host.querySelector('#mm-c-cap').onclick = () => doClassify(true);

    host.querySelector('#mm-add-btn')?.addEventListener('click', () => {
      const m = modal(`<h3>入库多模态视觉样本</h3>
        <div class="pf-form" style="margin-top:8px">
          <label class="pf-field" style="grid-column:1/-1"><b>截图文件</b><input type="file" id="mmi-file" accept="image/*" class="pf-input"></label>
          <label class="pf-field"><b>标题</b><input class="pf-input" id="mmi-title" placeholder="如：导弹弹翼根部缝隙缺陷"></label>
          <label class="pf-field"><b>所属知识库</b><select class="pf-select" id="mmi-lib">${libOpts}</select></label>
          <label class="pf-field"><b>样本类型</b><select class="pf-select" id="mmi-type"><option value="defect">缺陷样本 (defect)</option><option value="normal">合格基准 (normal)</option><option value="model_geometry">三维外形 (model_geometry)</option></select></label>
          <label class="pf-field"><b>飞行器类别</b><select class="pf-select" id="mmi-veh">${vehOpts}</select></label>
          <label class="pf-field"><b>缺陷编码（缺陷样本填写）</b><input class="pf-input" id="mmi-def" placeholder="如 hole / overlap / badface / curvegap"></label>
          <label class="pf-field"><b>视角</b><input class="pf-input" id="mmi-view" placeholder="如 iso / front / wing_root"></label>
          <label class="pf-field" style="grid-column:1/-1"><b>描述说明</b><input class="pf-input" id="mmi-desc" placeholder="部位特征、判据或修复建议"></label>
        </div>
        <div class="pf-actions" style="justify-content:flex-end;margin-top:10px"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>向量化并入库</button></div>`, {wide:true});
      m.el.querySelector('[data-x]').onclick = m.close;
      m.el.querySelector('[data-ok]').onclick = async () => {
        const f = m.el.querySelector('#mmi-file').files[0];
        if (!f) { toast('请选择图片文件', 'err'); return; }
        const fd = new FormData();
        fd.append('file', f);
        fd.append('title', m.el.querySelector('#mmi-title').value.trim());
        fd.append('library_id', m.el.querySelector('#mmi-lib').value);
        fd.append('asset_type', m.el.querySelector('#mmi-type').value);
        fd.append('vehicle_category', m.el.querySelector('#mmi-veh').value);
        fd.append('defect_type', m.el.querySelector('#mmi-def').value.trim());
        fd.append('view_angle', m.el.querySelector('#mmi-view').value.trim());
        fd.append('description', m.el.querySelector('#mmi-desc').value.trim());
        fd.append('fuse_text_weight', '0.25');
        try {
          const r = await fetch(API + '/knowledge/multimodal/items/image', {method:'POST', body:fd, credentials:'same-origin'});
          const d = await r.json();
          if (!r.ok) throw new Error((d.error || {}).message || '入库失败');
          m.close();
          toast(d.deduplicated ? '样本已存在（自动去重）' : '视觉样本已向量化入库', 'ok');
          mountMultimodal(root, libs);
        } catch (e) { toast(esc(e.message), 'err'); }
      };
    });
  } catch (e) {
    host.innerHTML = `<div class="pf-empty">多模态模块加载失败：${esc(e.message)}</div>`;
  }
}
