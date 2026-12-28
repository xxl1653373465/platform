/* 知识库多维分面工作台（05 知识库 · 分类体系页签）
 *
 * 为什么独立成文件：分类体系与「入库/检索/审批」是两件事，
 * 放一起会让 knowledge.js 继续膨胀。这里只依赖 core.js 的通用能力，
 * 由 knowledge.js 在 categories 页签调用 mountFacets(root) 挂载。
 * 改分类体系只需改本文件，不牵动入库与检索。
 *
 * v3.21 按交互原型 05-知识库.html「分类体系」页签的布局重做（用户口径）：
 *   顶部：维度切换条 + ＋新维度
 *   左栏：① 章节列表（该维度下的标签，可增删改 / 建子章节）
 *         ② 视图库（保存的筛选组合，不复制数据）
 *         ③ 可见范围（按当前角色 + scope 说明能看到什么）
 *   右栏：① 分类详情卡（选中章节的概览 + 子分类 + 跨模块反查）
 *         ② 该分类下的知识条目（**分页**，原型没有分页，条目多了要长滑）
 *         ③ 领域 × 性质 分布矩阵
 *         ④ 执行期知识注入（按业务语义取方法/经验/参数/判据）
 *
 * 两个概念的用户答疑（界面上也写清楚）：
 *   - 章节树 = 某个维度下的层级标签。它是「打标节点」，不是文件夹：
 *     条目挂到章节上，选中父章节会含子章节聚合；同义词供上传时自动归类。
 *   - 视图库 = 保存下来的筛选组合快捷方式（filters:{维度:[短码]}）。
 *     同维 OR、跨维 AND，**不复制任何数据**，同一批知识可同时出现在多个视图。
 */
import { api, get, post, patch, del, esc, chip, toast, modal, confirmBox, can, fmtTime, state, paginate, pagerHTML, bindPager, resetPager } from '../core.js';

/* 当前选中的维度与章节（模块内状态，切页重置，避免跨页串数据） */
let curFacet = 'nature';
let curTag = '';
let curView = null;        // 选中视图时用它重取条目（分页重绘要能复现同一份数据）
let curSearch = '';        // 分类内搜索词
let curItems = [];         // 当前分类/视图下的全部条目（分页只切片，不重复请求）

export async function mountFacets(root) {
  const host = root.querySelector('#facet-host');
  if (!host) return;
  // 重新挂载（如切页/切用户）时重置旧筛选与条目缓存，避免跨用户或跨页残留
  curTag = '';
  curView = null;
  curSearch = '';
  curItems = [];
  host.innerHTML = '<div class="pf-empty">加载分类体系…</div>';
  try {
    const [fs, vs] = await Promise.all([get('/kb/facets'), get('/kb/views')]);
    if (!fs.items.some(f => f.facet_id === curFacet)) curFacet = fs.items[0]?.facet_id || '';
    host.innerHTML = shell(fs.items, vs.items);
    bindShell(host, fs.items, vs.items);
    await loadTree(host);
    loadMatrix(host);
  } catch (e) {
    host.innerHTML = `<div class="pf-empty">分类体系加载失败：${esc(e.message)}</div>`;
  }
}

function shell(facets, views) {
  return `
  <div class="pf-between" style="margin-bottom:10px;flex-wrap:nowrap"><div style="flex:1;min-width:0"><h3 style="margin:0">分类维度</h3><div class="pf-mini" style="margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">点击维度卡片切换章节树；同维 OR、跨维 AND，一个条目可同时属于多个维度。</div></div>
    ${can('knowledge_write') ? '<button class="btn small primary" id="facet-new" style="white-space:nowrap;flex-shrink:0">＋ 新维度</button>' : ''}</div>
  <div class="pf-card-grid kf-facet-cards" id="facet-bar">
    ${facets.map(f => `<div class="kf-facet-card${f.facet_id === curFacet ? ' on' : ''}" data-facet="${esc(f.facet_id)}">
      <div class="pf-between"><b>${esc(f.name)}</b><span class="pf-pill">${f.entry_count} 条目</span></div>
      <div class="pf-mini" style="margin-top:5px">${esc(f.description || '自定义维度')}</div>
      ${can('knowledge_write') ? `<button type="button" class="kf-facet-del" data-fdel="${esc(f.facet_id)}" title="删除该维度（含其下全部章节）">×</button>` : ''}
    </div>`).join('')}
  </div>
  <div class="kb-facet-layout">
    <aside class="kf-side">
      <div class="kb-tree">
        <div class="kt-head"><span id="facet-title">章节列表</span>
          <span class="pf-row">${can('knowledge_write') ? '<button class="btn tiny" id="tag-new">＋ 新章节</button>' : ''}
          <button class="btn tiny ghost" id="facet-rename">改维度</button></span></div>
        <div class="kt-body">
          <div class="kf-hint" id="facet-desc"></div>
          <div id="facet-tree" class="kt-scroll">加载中…</div>
        </div>
      </div>
      <div class="kb-tree">
        <div class="kt-head"><span>视图库</span>${can('knowledge_write') ? '<button class="btn tiny" id="view-new">＋ 新建</button>' : ''}</div>
        <div class="kt-body">
          <div class="kf-hint">视图 = <b>保存的筛选组合</b>（同维「或」、跨维「且」），<b>不复制数据</b>。</div>
          <div id="view-list" class="kt-scroll">${views.map(viewRow).join('') || '<div class="pf-empty">暂无视图，点「＋ 新建」保存一个筛选组合</div>'}</div>
        </div>
      </div>
      <div class="kb-tree">
        <div class="kt-head"><span>可见范围</span><span class="pf-mini">按角色 + scope</span></div>
        <div class="kt-body"><div id="scope-summary"></div></div>
      </div>
      <div class="kf-hint" style="padding:0 2px">章节是<b>打标节点</b>不是文件夹：条目挂上去即归类，选父章节含子章节聚合；同义词供上传时自动归类。</div>
    </aside>
    <div class="kf-main">
      <section class="pf-sec">
        <div class="pf-between"><div><h3 id="cat-title" style="margin:0">分类详情</h3>
          <div class="pf-sub" id="cat-sub" style="margin-top:3px">左侧选择一个章节，这里显示它的概览、子分类与跨模块引用</div></div>
          <span class="pf-row">${can('knowledge_write') ? '<button class="btn tiny" id="cat-add-sub">＋ 新增子分类</button>' : ''}
          <a class="btn tiny" href="#/knowledge?tab=pending">本模块待审 →</a></span></div>
        <div id="cat-detail" style="margin-top:8px"></div>
      </section>
      <section class="pf-sec" style="margin-top:10px">
        <div class="pf-between"><div><h3 id="entry-title" style="margin:0">该分类下的知识条目 <span class="pf-pill" id="cat-entry-count">—</span></h3>
          <div class="pf-sub" id="cat-entry-sub" style="margin-top:3px">含子章节，去重；每页 8 条</div></div>
          <span class="pf-row"><input class="pf-input" id="facet-search" placeholder="在本分类内搜索" style="max-width:190px">
          <button class="btn tiny" id="facet-search-go">搜索</button>
          <button class="btn tiny" id="facet-clear">看全部</button></span></div>
        <div id="facet-entries" style="margin-top:8px"><div class="pf-empty">左侧选择一个章节查看其覆盖的知识条目</div></div>
      </section>
      <section class="pf-sec" style="margin-top:10px">
        <div class="pf-between"><h3>领域 × 性质 分布</h3><span class="pf-mini">0 / · 表示该领域尚无此类沉淀</span></div>
        <div id="facet-matrix" style="margin-top:6px">加载中…</div>
      </section>
      <section class="pf-sec" style="margin-top:10px">
        <div class="pf-between"><h3>执行期知识注入</h3><span class="pf-mini">02A 处理单子 / 02 数模 / 编排节点统一入口</span></div>
        <div class="kf-hint">执行层只传业务语义（领域 / 数模 / 部件 / 缺陷 / 阶段），不认标签 id；由知识层翻译成标签筛选，返回分组好的<b>处理方法 / 经验 / 参数 / 判据</b>，直接注入处理计划与参数节点。</div>
        <div class="pf-row" style="gap:6px;flex-wrap:wrap;margin-top:8px">
          <select class="pf-select" id="rs-domain" style="max-width:130px"></select>
          <input class="pf-input" id="rs-model" placeholder="数模型号，可空" style="max-width:130px">
          <input class="pf-input" id="rs-part" placeholder="部件，如 弹身" style="max-width:120px">
          <input class="pf-input" id="rs-defect" placeholder="缺陷，如 孔洞" style="max-width:120px">
          <input class="pf-input" id="rs-stage" placeholder="阶段，如 水密" style="max-width:110px">
          <button class="btn small primary" id="rs-run">取知识</button>
        </div>
        <div id="rs-out" style="margin-top:8px"></div>
      </section>
    </div>
  </div>`;
}

/* 可见范围卡：原型 05 的 scope-summary，平台按真实角色的 scope 字段渲染 */
function renderScope(host) {
  const box = host.querySelector('#scope-summary'); if (!box) return;
  const me = state.me || {};
  const role = me.role_label || me.role || '—';
  const sc = String(me.scope || '');
  const has = k => sc.indexOf(k) >= 0;
  /* v3.23 对齐原型 scope-card：标题行右侧一个状态圆点（.dot ok/warn），不是整块染色 */
  const cell = (name, ok, note) => `<div class="scope-card"><b>${esc(name)}<i class="dot ${ok ? 'ok' : 'warn'}"></i></b><span>${esc(note)}</span></div>`;
  box.innerHTML = `<div class="scope-grid">
    ${cell('全平台', true, '所有角色可见')}
    ${cell('团队', has('团队'), has('团队') ? '同团队可见' : '当前角色不可见')}
    ${cell('项目', has('项目'), has('项目') ? '项目成员可见' : '当前角色不可见')}
    ${cell('个人', has('个人'), has('个人') ? '仅创建者可见' : '当前角色不可见')}
  </div><div class="pf-mini" style="margin-top:6px">当前身份：<b>${esc(me.name || '—')} · ${esc(role)}</b>${sc ? ' · ' + esc(sc) : ''}</div>`;
}

/* v3.23 对齐原型：视图行复用 .kb-cat 紧凑行（原型 L460 同款），
   筛选条件与描述挪到 title，避免左栏每行三行小字。 */
function viewRow(v) {
  const fl = Object.entries(v.filters || {}).map(([k, arr]) => `${k}:${(arr || []).join('/')}`).join(' · ');
  const activeVid = typeof curView === 'object' && curView ? curView.id : curView;
  const col = /^#[0-9a-fA-F]{3,8}$/.test(v.color || '') ? v.color : '#1f5fbf';
  return `<div class="kb-cat${activeVid === v.view_id ? ' on' : ''}" data-view="${esc(v.view_id)}"
      title="${esc((v.description || '') + (fl ? ' | ' + fl : ' | 全部条目'))}">
    <span class="ci" style="background:${col}"></span>
    <span class="cn">${esc(v.name)}</span><span class="cc">${v.count ?? 0}</span>
    ${can('knowledge_write') ? `<span class="ca">
      <button class="btn tiny ghost" data-view-edit="${esc(v.view_id)}" title="编辑视图">改</button>
      <button class="btn tiny ghost" data-view-del="${esc(v.view_id)}" title="删除视图">×</button></span>` : ''}
  </div>`;
}

function bindShell(host, facets, views) {
  host.querySelectorAll('[data-facet]').forEach(b => b.onclick = async () => {
    curFacet = b.dataset.facet; curTag = '';
    host.querySelectorAll('[data-facet]').forEach(x => x.classList.toggle('on', x.dataset.facet === curFacet));
    resetPager('kf-entries');
    await loadTree(host);
    host.querySelector('#facet-entries').innerHTML = '<div class="pf-empty">左侧选择一个章节查看其覆盖的知识条目</div>';
    renderCatDetail(host, null);
  });

  /* 维度卡片上的直接删除（用户口径：「分类维度的应该也可以删除」）。
     与「改维度」弹窗里的删除同口径：删维度下全部章节并解除条目分类，知识条目保留。 */
  host.querySelectorAll('[data-fdel]').forEach(b => b.onclick = async e => {
    e.stopPropagation();
    const f = facets.find(x => x.facet_id === b.dataset.fdel);
    if (!f) return;
    if (!await confirmBox(`删除维度「${f.name}」？`,
      `会删除该维度下<b>全部章节</b>，并解除所有模块（知识条目 / 记忆 / 工具 / Skill / 智能体）对它的分类标记。<br>
       业务对象本身<b>全部保留</b>，只是不再带这个分类；引用该维度的视图会自动摘掉这一维。<br>
       ${f.builtin ? '这是<b>内置维度</b>，删除后重启也不会再自动出现。' : ''}`, '删除维度')) return;
    try { await del('/kb/facets/' + f.facet_id); toast('维度已删除', 'ok'); if (curFacet === f.facet_id) { curFacet = ''; curTag = ''; } mountFacets(document.getElementById('view')); }
    catch (err) { toast(esc(err.message), 'err'); }
  });

  host.querySelector('#facet-new')?.addEventListener('click', () => facetDialog(host));
  host.querySelector('#facet-rename')?.addEventListener('click', () => {
    const f = facets.find(x => x.facet_id === curFacet);
    if (f) facetDialog(host, f);
  });
  host.querySelector('#tag-new')?.addEventListener('click', () => tagDialog(host, curFacet, null));
  host.querySelector('#cat-add-sub')?.addEventListener('click', () => {
    if (!curTag) { toast('先在左侧选中一个章节，再为它新增子分类', 'warn'); return; }
    tagDialog(host, curFacet, null, curTag);
  });
  host.querySelector('#view-new')?.addEventListener('click', () => viewDialog(host, facets, null));
  host.querySelector('#facet-clear')?.addEventListener('click', () => { curTag = ''; renderCatDetail(host, null); loadEntries(host, {}, '全部知识条目'); });
  host.querySelector('#facet-search-go')?.addEventListener('click', () => {
    const s = host.querySelector('#facet-search').value.trim();
    resetPager('kf-entries');
    if (curTag) loadEntries(host, { tag_id: curTag }, null, s);
    else loadEntries(host, {}, '全部知识条目', s);
  });
  renderScope(host);
  bindResolve(host, facets);

  host.querySelectorAll('[data-view]').forEach(b => b.onclick = async ev => {
    if (ev.target.closest('button')) return;   // 行内改/删不触发选中
    const v = views.find(x => x.view_id === b.dataset.view);
    try {
      const d = await get(`/kb/views/${b.dataset.view}/entries`);
      resetPager('kf-entries');
      curView = { id: b.dataset.view, name: v?.name || '' };
      curTag = '';
      /* 视图与章节互斥选中：清掉章节高亮，点亮当前视图行 */
      host.querySelectorAll('[data-tagrow]').forEach(r => r.classList.remove('on'));
      host.querySelectorAll('[data-view]').forEach(r => r.classList.toggle('on', r.dataset.view === b.dataset.view));
      /* entry-title 里挂着 #cat-entry-count 徽标，只能改文本节点，
         直接 textContent= 会把徽标一起抹掉（v3.23 踩点）。 */
      const et = host.querySelector('#entry-title');
      et.childNodes[0].nodeValue = `视图：${v?.name || ''} `;
      host.querySelector('#cat-entry-sub').textContent = `视图筛选结果 · 共 ${d.items.length} 条 · 每页 8 条`;
      paintEntries(host, d.items);
      renderCatDetail(host, null, v);
    } catch (e) { toast(esc(e.message), 'err'); }
  });
  host.querySelectorAll('[data-view-edit]').forEach(b => b.onclick = ev => {
    ev.stopPropagation();
    const v = views.find(x => x.view_id === b.dataset.viewEdit);
    viewDialog(host, facets, v);
  });
  host.querySelectorAll('[data-view-del]').forEach(b => b.onclick = async ev => {
    ev.stopPropagation();
    if (!await confirmBox('删除视图', '只删除这个筛选视图，不会删除任何知识条目。')) return;
    try { await del('/kb/views/' + b.dataset.viewDel); toast('视图已删除', 'ok'); mountFacets(document.getElementById('view')); }
    catch (e) { toast(esc(e.message), 'err'); }
  });
}

async function loadTree(host) {
  const box = host.querySelector('#facet-tree');
  const f = (await get('/kb/facets')).items.find(x => x.facet_id === curFacet);
  host.querySelector('#facet-title').textContent = (f?.name || '') + ' · 章节树';
  host.querySelector('#facet-desc').textContent = f?.description || '';
  try {
    const d = await get('/kb/tags?facet_id=' + encodeURIComponent(curFacet));
    box.innerHTML = d.items.map(t => treeRow(t, 0)).join('') || '<div class="pf-empty">该维度暂无章节，点「＋ 新章节」创建</div>';
    bindTree(host);
  } catch (e) { box.innerHTML = esc(e.message); }
}

/* v3.23 #65 对齐原型 renderFacetTree：章节是**扁平紧凑行** `.kb-cat`
   （圆点 .ci + 名称 + 右对齐 mono 计数 .cc + 行尾操作），不是多行大卡片。
   平台比原型多「层级子章节 + 编辑」，用 .kb-cat-children 缩进容器承载（原型同款类名），
   操作按钮默认半透明、hover 才显形，避免每行三个按钮把左栏撑爆。
   短码/同义词这类次要信息挪到 title 提示，不再每行占一整行小字。 */
function treeRow(t, depth) {
  const kids = (t.children || []).length
    ? `<div class="kb-cat-children">${t.children.map(c => treeRow(c, depth + 1)).join('')}</div>` : '';
  const tip = [t.code, (t.aliases || []).length ? '同义词 ' + t.aliases.join('/') : '', t.builtin ? '内置' : '自定义']
    .filter(Boolean).join(' · ');
  return `<div class="kb-cat${curTag === t.tag_id ? ' on' : ''}" data-tagrow="${esc(t.tag_id)}" data-tag="${esc(t.tag_id)}" title="${esc(tip)}">
      <span class="ci"${t.builtin ? '' : ' style="background:#e0a458"'}></span>
      <span class="cn">${esc(t.name)}</span>
      <span class="cc">${t.subtree_count ?? 0}</span>
      ${can('knowledge_write') ? `<span class="ca">
        <button class="btn tiny ghost" data-tag-add="${esc(t.tag_id)}" title="新增子分类">＋</button>
        <button class="btn tiny ghost" data-tag-edit="${esc(t.tag_id)}" title="编辑章节">改</button>
        <button class="btn tiny ghost" data-tag-del="${esc(t.tag_id)}" title="删除章节">×</button></span>` : ''}
    </div>${kids}`;
}

function bindTree(host) {
  host.querySelectorAll('[data-tag]').forEach(a => a.onclick = async ev => {
    /* v3.23：整行可点（原型口径）。行内的 ＋/改/× 按钮要阻止冒泡，
       否则点「删除」会先触发一次选中，把详情刷成即将被删的章节。 */
    if (ev.target.closest('button')) return;
    curTag = a.dataset.tag; curView = null;
    resetPager('kf-entries');
    host.querySelectorAll('[data-tagrow]').forEach(r => r.classList.toggle('on', r.dataset.tagrow === curTag));
    const d = await get('/kb/tags?facet_id=' + encodeURIComponent(curFacet) + '&tree=0');
    const t = d.items.find(x => x.tag_id === curTag);
    renderCatDetail(host, t);
    loadEntries(host, { tag_id: curTag });
  });
  host.querySelectorAll('[data-tag-add]').forEach(b => b.onclick = ev => { ev.stopPropagation(); tagDialog(host, curFacet, null, b.dataset.tagAdd); });
  host.querySelectorAll('[data-tag-edit]').forEach(b => b.onclick = async ev => {
    ev.stopPropagation();
    const d = await get('/kb/tags?facet_id=' + encodeURIComponent(curFacet) + '&tree=0');
    const t = d.items.find(x => x.tag_id === b.dataset.tagEdit);
    if (t) tagDialog(host, curFacet, t);
  });
  /* v3.21 对齐原型：删章节前先给「跨模块影响」统计。
     这套分类是全平台共用的，删一个章节会同时解挂记忆 / MCP / Skill / 智能体上的标记，
     只提示「知识条目保留」不够——用户需要看到到底影响多少个对象。 */
  host.querySelectorAll('[data-tag-del]').forEach(b => b.onclick = async ev => {
    ev.stopPropagation();
    const tid = b.dataset.tagDel;
    let usage = null;
    try { usage = await get('/taxonomy/tag/' + encodeURIComponent(tid) + '/entities'); } catch (e) { }
    const byType = {};
    (usage?.items || []).forEach(x => { const k = x.type_label || x.entity_type_label || x.entity_type; byType[k] = (byType[k] || 0) + 1; });
    const lines = Object.entries(byType).map(([k, n]) => `${k} ${n} 个`).join(' · ');
    const body = `会连带删除其子章节，并解除<b>所有模块</b>对该分类的标记。<br>
      跨模块影响：<b>${usage?.total ?? '—'}</b> 个对象${lines ? '（' + esc(lines) + '）' : ''}。<br>
      业务对象本身（知识条目 / 记忆 / MCP / Skill / 智能体）<b>全部保留</b>，只是不再带这个分类。`;
    if (!await confirmBox('删除章节 · 跨模块影响', body)) return;
    try {
      const r = await del('/kb/tags/' + encodeURIComponent(tid));
      toast(`已删除 ${r.removed_tags} 个章节，业务对象保留`, 'ok');
      if (curTag === tid) { curTag = ''; renderCatDetail(host, null); }
      await loadTree(host);
    } catch (e) { toast(esc(e.message), 'err'); }
  });
}

/* 分类详情卡（原型 cat-detail）：概览 + 子分类 + 跨模块反查。
   选中视图时改为展示视图的筛选条件，让「视图到底是什么」一目了然。 */
async function renderCatDetail(host, t, view) {
  const box = host.querySelector('#cat-detail'); if (!box) return;
  const title = host.querySelector('#cat-title');
  const sub = host.querySelector('#cat-sub');
  if (view) {
    title.textContent = '视图：' + (view.name || '');
    sub.textContent = '保存的筛选组合，不复制数据';
    const fl = Object.entries(view.filters || {}).map(([k, arr]) => `${k} = ${(arr || []).join(' / ')}`).join('　且　');
    box.innerHTML = `<div class="kf-ov"><div class="kf-ov-b"><b>${view.count ?? '—'} 条</b><span>命中条目</span></div>
      <div class="kf-ov-b"><b>${Object.keys(view.filters || {}).length}</b><span>参与维度</span></div></div>
      <div class="pf-mini pf-mono" style="margin-top:6px">${esc(fl || '全部条目（无筛选条件）')}</div>
      <div class="kf-hint" style="margin-top:6px">${esc(view.description || '')}</div>`;
    return;
  }
  if (!t) {
    title.textContent = '分类详情';
    sub.textContent = '左侧选择一个章节，这里显示它的概览、子分类与跨模块引用';
    box.innerHTML = '<div class="pf-empty">未选择分类。一个条目可同时属于多个维度；下方条目清单会列出它的全部多维分类。</div>';
    return;
  }
  title.textContent = '分类：' + t.name;
  sub.textContent = `${t.code} · ${curFacet} 维度${(t.aliases || []).length ? ' · 同义词 ' + t.aliases.join('/') : ''}`;
  let usage = null;
  try { usage = await get('/taxonomy/tag/' + encodeURIComponent(t.tag_id) + '/entities'); } catch (e) { }
  const byType = {};
  (usage?.items || []).forEach(x => { const k = x.type_label || x.entity_type_label || x.entity_type; byType[k] = (byType[k] || 0) + 1; });
  let kids = [];
  try {
    const all = await get('/kb/tags?facet_id=' + encodeURIComponent(curFacet) + '&tree=0');
    kids = all.items.filter(x => x.parent_id === t.tag_id);
  } catch (e) { }
  box.innerHTML = `<div class="kf-ov">
      <div class="kf-ov-b"><b>${t.subtree_count ?? t.entry_count ?? 0}</b><span>知识条目（含子章节）</span></div>
      <div class="kf-ov-b"><b>${kids.length}</b><span>直接子分类</span></div>
      <div class="kf-ov-b"><b>${usage?.total ?? 0}</b><span>跨模块引用对象</span></div>
    </div>
    ${kids.length ? `<div class="pf-row" style="flex-wrap:wrap;gap:5px;margin-top:8px">${kids.map(k => chip(k.name + ' ' + (k.subtree_count || 0), 'info')).join('')}</div>` : '<div class="pf-mini" style="margin-top:6px">无子分类</div>'}
    <div class="kf-xmod" style="margin-top:8px">
      <b style="font-size:11.5px">跨模块反查</b>
      <div class="pf-row" style="flex-wrap:wrap;gap:5px;margin-top:4px">
        ${Object.keys(byType).length ? Object.entries(byType).map(([k, n]) => chip(k + ' ' + n, 'ok')).join('') : '<span class="pf-mini">该分类目前只用于知识条目，未被其他模块引用</span>'}
      </div>
      <div class="pf-mini" style="margin-top:5px">这套分类全平台共用：在这里新建/删除分类，记忆 / MCP / Skill / 智能体的表单立刻同步。</div>
    </div>
    ${t.description ? `<div class="kf-hint" style="margin-top:6px">${esc(t.description)}</div>` : ''}`;
}

/* #entry-title 内含计数徽标 #cat-entry-count，只能替换首个文本节点。 */
function setEntryTitle(host, text) {
  const et = host.querySelector('#entry-title'); if (!et) return;
  if (et.firstChild && et.firstChild.nodeType === 3) et.firstChild.nodeValue = text + ' ';
  else et.insertBefore(document.createTextNode(text + ' '), et.firstChild);
}

/* 按章节或按维度条件取条目。tag_id 走「含子孙」的展开逻辑。
   v3.21：取回后存 curItems，渲染走 paintEntries（每页 8 条），翻页不重复请求。 */
async function loadEntries(host, sel, title, search) {
  const box = host.querySelector('#facet-entries');
  box.innerHTML = '<div class="pf-empty">加载中…</div>';
  curSearch = search || '';
  try {
    let items = [];
    if (sel.tag_id) {
      const g = await get('/kb/tags?facet_id=' + encodeURIComponent(curFacet) + '&tree=0');
      const t = g.items.find(x => x.tag_id === sel.tag_id);
      const d = await post('/kb/query', { filters: { [curFacet]: [t?.code || sel.tag_id] }, limit: 300 });
      items = d.items;
      setEntryTitle(host, `分类：${t?.name || ''} 下的知识条目`);
    } else {
      const d = await post('/kb/query', { filters: {}, limit: 300 });
      items = d.items;
      setEntryTitle(host, title || '全部知识条目');
    }
    if (curSearch) {
      const s = curSearch.toLowerCase();
      items = items.filter(e => (e.title || '').toLowerCase().includes(s) || (e.summary || '').toLowerCase().includes(s));
    }
    curItems = items;
    paintEntries(host, items);
  } catch (e) { box.innerHTML = esc(e.message); }
}

/* 条目分页渲染：原型没有分页，条目一多就要长滑；用户明确要求「还是要加上分页」。 */
function paintEntries(host, items) {
  const box = host.querySelector('#facet-entries'); if (!box) return;
  curItems = items || [];
  const sub = host.querySelector('#cat-entry-sub');
  if (sub) sub.textContent = `共 ${curItems.length} 条${curSearch ? '（已按「' + curSearch + '」过滤）' : '（含子章节，去重）'} · 每页 8 条`;
  const cnt = host.querySelector('#cat-entry-count');
  if (cnt) cnt.textContent = curItems.length + ' 条';
  const p = paginate(curItems, 'kf-entries', 8);
  box.innerHTML = entryCards(p.pageItems) + pagerHTML(p, 'kf-entries');
  bindPager(host, 'kf-entries', () => paintEntries(host, curItems));
  bindEntryActions(host);
}

/* v3.23 #65 对齐原型 renderFacetEntries：条目是 `.entry-v3` **卡片流**不是表格。
   结构 eh(标题 et + 摘要 es + 可见范围徽标) / ef(按维度分色 chip + 条目 id .em)。
   平台比原型多「编辑分类 / 自动归类」两个操作，放在 ef 行尾（原型卡片无操作），
   分页与搜索是用户后加的需求，保留在外层 paintEntries 里不动。 */
function entryCards(items) {
  if (!items.length) return '<div class="pf-empty">该分类下暂无条目。上传文件时会按同义词自动归类，也可在条目上手动「编辑分类」。</div>';
  return items.map(e => `<div class="entry-v3">
    <div class="eh">
      <div style="min-width:0">
        <div class="et">${esc(e.title)}</div>
        <div class="es">${esc((e.summary || '').slice(0, 140))}</div>
      </div>
      ${chip(e.scope || '全平台')}
    </div>
    <div class="ef">${facetChips(e.facets || [])}
      <span class="em">${esc(e.entry_id)} · ${esc(fmtTime(e.updated_at))}</span>
      ${can('knowledge_write') ? `<span class="ea">
        <button class="btn tiny" data-tagentry="${esc(e.entry_id)}">编辑分类</button>
        <button class="btn tiny" data-autotag="${esc(e.entry_id)}">自动归类</button></span>` : ''}
    </div></div>`).join('');
}

/* 执行期知识注入（原型 bindResolve）：调真实 /kb/resolve，四类分组各自展示。 */
function bindResolve(host, facets) {
  const sel = host.querySelector('#rs-domain');
  const dom = facets.find(f => f.facet_id === 'domain');
  (async () => {
    try {
      const d = await get('/kb/tags?facet_id=domain&tree=0');
      sel.innerHTML = d.items.map(t => `<option value="${esc(t.name)}">${esc(t.name)}</option>`).join('') || '<option value="">无领域标签</option>';
    } catch (e) { sel.innerHTML = `<option value="导弹">导弹</option>`; }
  })();
  const btn = host.querySelector('#rs-run'); if (!btn) return;
  btn.onclick = async () => {
    const out = host.querySelector('#rs-out');
    out.innerHTML = '<div class="pf-empty">按场景取知识中…</div>';
    try {
      const d = await post('/kb/resolve', {
        domain: sel.value, model: host.querySelector('#rs-model').value.trim(),
        part: host.querySelector('#rs-part').value.trim(), defect: host.querySelector('#rs-defect').value.trim(),
        stage: host.querySelector('#rs-stage').value.trim(), limit: 6,
      });
      // /kb/resolve 的分组在 d.groups 下（不是顶层），顶层还有 filters/keys/total
      const gs = d.groups || {};
      const G = [['method', '处理方法'], ['experience', '经验'], ['param', '参数'], ['gate', '判据'], ['reference', '参考']];
      const total = G.reduce((a, g) => a + (gs[g[0]] || []).length, 0);
      out.innerHTML = `<div class="pf-row" style="flex-wrap:wrap;gap:5px">${G.map(g => chip(g[1] + ' ' + (gs[g[0]] || []).length, (gs[g[0]] || []).length ? 'ok' : '')).join('')}${chip('命中 ' + (d.total ?? total), 'info')}</div>`
        + (total ? G.filter(g => (gs[g[0]] || []).length).map(g => `<div class="kf-rs-g"><b>${g[1]}</b>`
          + gs[g[0]].map(e => `<div class="kf-rs-i"><b>${esc(e.title)}</b>${chip('匹配分 ' + (e.match_score ?? 0), 'info')}
            <div class="pf-mini">${esc((e.summary || '').slice(0, 130))}</div></div>`).join('') + '</div>').join('')
          : '<div class="pf-empty" style="margin-top:8px">该场景暂无沉淀：该领域还没有相关知识，处理完成后会自动沉淀进来。</div>');
    } catch (e) { out.innerHTML = '<div class="pf-empty">' + esc(e.message) + '</div>'; }
  };
}

/* 按维度着色。core.chip 产出的 pf-pill 只认 ok/warn/bad/info 四档，
   所以**弹窗里的建议列表**仍用 chip + FACET_COLOR；
   条目卡片上改用原型同款 .fc chip（blue/teal/amber/violet/gray 五色，见 platform.css），
   这样五个维度一眼可分，不再挤成三种色调。 */
const FACET_COLOR = { domain: 'info', discipline: 'ok', nature: 'warn', object: 'info', model: '' };
const FACET_TONE = { domain: 'blue', discipline: 'teal', nature: 'amber', object: 'violet', model: 'gray' };
function facetChips(facets) {
  if (!facets.length) return '<span class="pf-mini">未分类</span>';
  return facets.map(t => `<span class="fc ${FACET_TONE[t.facet_id] || 'gray'}" title="${esc(t.facet_id)}">${esc(t.name)}</span>`).join('');
}

function bindEntryActions(host) {
  host.querySelectorAll('[data-tagentry]').forEach(b => b.onclick = () => tagEntryDialog(host, b.dataset.tagentry));
  host.querySelectorAll('[data-autotag]').forEach(b => b.onclick = async () => {
    try {
      const d = await post(`/kb/entries/${b.dataset.autotag}/auto-tag`, {});
      if (!d.items.length) { toast('规则未命中任何分类，可手动编辑分类', ''); return; }
      const m = modal(`<h3>自动归类建议</h3>
        <div class="pf-sub">纯规则匹配（标签名/同义词），可离线、可解释。勾选后采纳。</div>
        <div class="pf-feed" style="margin-top:8px;max-height:320px;overflow:auto">
        ${d.items.map(s => `<label class="pf-evt" style="cursor:pointer">
          <input type="checkbox" data-sug="${esc(s.tag_id)}" checked>
          <span style="flex:1"><b>${esc(s.name)}</b> ${chip(s.facet_id, FACET_COLOR[s.facet_id] || '')}
            ${chip('置信 ' + s.confidence, 'ok')}
            <div class="pf-mini">命中证据：${esc((s.evidence || []).join(' / '))}</div></span></label>`).join('')}
        </div>
        <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button>
        <button class="btn primary" data-ok>采纳所选</button></div>`);
      m.el.querySelector('[data-x]').onclick = m.close;
      m.el.querySelector('[data-ok]').onclick = async () => {
        const ids = [...m.el.querySelectorAll('[data-sug]')].filter(c => c.checked).map(c => c.dataset.sug);
        await post(`/kb/entries/${b.dataset.autotag}/tags`, { tag_ids: ids, origin: 'auto' });
        m.close(); toast(`已归类 ${ids.length} 个标签`, 'ok');
        reloadEntries(host);
      };
    } catch (e) { toast(esc(e.message), 'err'); }
  });
}

/* 打标 / 自动归类后重取当前清单：分类 / 视图 / 全部 三种上下文都要能复现 */
async function reloadEntries(host) {
  if (curView) {
    try {
      const d = await get(`/kb/views/${curView.id}/entries`);
      paintEntries(host, d.items);
    } catch (e) { toast(esc(e.message), 'err'); }
    return;
  }
  if (curTag) await loadEntries(host, { tag_id: curTag }, null, curSearch);
  else await loadEntries(host, {}, '全部知识条目', curSearch);
}

/* ---------------- 弹窗：维度 / 章节 / 视图 / 条目分类 ---------------- */
function facetDialog(host, f) {
  const edit = !!f;
  const m = modal(`<h3>${edit ? '修改维度' : '新增分类维度'}</h3>
    <div class="pf-sub">维度是彼此正交的分类角度。例如「密级」「来源单位」都可以作为新维度，
      新增后立即可用于打标与建视图，无需改动任何业务代码。</div>
    <label class="pf-field" style="margin-top:8px"><b>维度名称</b><input class="pf-input" id="f-name" value="${esc(f?.name || '')}" placeholder="如：来源单位"></label>
    <label class="pf-field"><b>说明</b><input class="pf-input" id="f-desc" value="${esc(f?.description || '')}"></label>
    <label class="pf-field"><b>颜色</b><input class="pf-input" id="f-color" value="${esc(f?.color || '#1f5fbf')}"></label>
    <label class="pf-field"><b>是否多选</b><select class="pf-select" id="f-multi">
      <option value="1" ${f?.multi !== 0 ? 'selected' : ''}>多选（一个条目可挂多个章节）</option>
      <option value="0" ${f?.multi === 0 ? 'selected' : ''}>单选（一个条目只能挂一个）</option></select></label>
    <div class="pf-actions" style="justify-content:flex-end">
      ${edit ? '<button class="btn danger" data-del>删除维度</button>' : ''}
      <button class="btn" data-x>取消</button><button class="btn primary" data-ok>保存</button></div>`);
  m.el.querySelector('[data-x]').onclick = m.close;
  m.el.querySelector('[data-del]')?.addEventListener('click', async () => {
    if (!await confirmBox(`删除维度「${f.name}」？`,
      `会删除该维度下<b>全部章节</b>并解除所有模块对它的分类标记；业务对象本身保留。<br>${f.builtin ? '这是<b>内置维度</b>，删除后重启也不会再自动出现。' : ''}`, '删除维度')) return;
    try { await del('/kb/facets/' + f.facet_id); m.close(); toast('维度已删除', 'ok'); if (curFacet === f.facet_id) { curFacet = ''; curTag = ''; } mountFacets(document.getElementById('view')); }
    catch (e) { toast(esc(e.message), 'err'); }
  });
  m.el.querySelector('[data-ok]').onclick = async () => {
    const body = {
      name: m.el.querySelector('#f-name').value.trim(),
      description: m.el.querySelector('#f-desc').value,
      color: m.el.querySelector('#f-color').value,
      multi: m.el.querySelector('#f-multi').value === '1',
    };
    if (!body.name) { toast('名称必填', 'err'); return; }
    try {
      if (edit) await patch('/kb/facets/' + f.facet_id, body); else await post('/kb/facets', body);
      m.close(); toast('已保存', 'ok'); mountFacets(document.getElementById('view'));
    } catch (e) { toast(esc(e.message), 'err'); }
  };
}

function tagDialog(host, facetId, t, parentId) {
  const edit = !!t;
  const m = modal(`<h3>${edit ? '修改章节' : (parentId ? '新增子章节' : '新增章节')}</h3>
    <label class="pf-field"><b>章节名称</b><input class="pf-input" id="t-name" value="${esc(t?.name || '')}" placeholder="如：高超声速"></label>
    <label class="pf-field"><b>短码（机器寻址用，可留空自动生成）</b>
      <input class="pf-input" id="t-code" value="${esc(t?.code || '')}" ${edit ? 'disabled' : ''} placeholder="如：hypersonic"></label>
    <label class="pf-field"><b>同义词（逗号分隔，用于上传时自动归类）</b>
      <input class="pf-input" id="t-alias" value="${esc((t?.aliases || []).join(','))}" placeholder="高超声速,高超,Ma10"></label>
    <label class="pf-field"><b>说明</b><input class="pf-input" id="t-desc" value="${esc(t?.description || '')}"></label>
    <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button>
      <button class="btn primary" data-ok>保存</button></div>`);
  m.el.querySelector('[data-x]').onclick = m.close;
  m.el.querySelector('[data-ok]').onclick = async () => {
    const name = m.el.querySelector('#t-name').value.trim();
    if (!name) { toast('名称必填', 'err'); return; }
    const aliases = m.el.querySelector('#t-alias').value.split(/[,，]/).map(s => s.trim()).filter(Boolean);
    try {
      if (edit) await patch('/kb/tags/' + encodeURIComponent(t.tag_id), { name, aliases, description: m.el.querySelector('#t-desc').value });
      else await post('/kb/tags', { facet_id: facetId, name, code: m.el.querySelector('#t-code').value.trim(), parent_id: parentId || null, aliases, description: m.el.querySelector('#t-desc').value });
      m.close(); toast('章节已保存', 'ok'); await loadTree(host);
    } catch (e) { toast(esc(e.message), 'err'); }
  };
}

function viewDialog(host, facets, v) {
  const edit = !!v;
  const m = modal(`<h3>${edit ? '修改视图库' : '新建视图库'}</h3>
    <div class="pf-sub">选择维度条件即成一个库。同维度内多选是「或」，跨维度是「且」。
      例如 领域=航天 且 性质=失败教训 → 航天失败教训库。视图不复制数据。</div>
    <label class="pf-field" style="margin-top:8px"><b>视图名称</b><input class="pf-input" id="v-name" value="${esc(v?.name || '')}" placeholder="如：航天失败教训库"></label>
    <label class="pf-field"><b>说明</b><input class="pf-input" id="v-desc" value="${esc(v?.description || '')}"></label>
    <div id="v-filters" style="margin-top:8px"></div>
    <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button>
      <button class="btn primary" data-ok>保存</button></div>`, { wide: true });
  const box = m.el.querySelector('#v-filters');
  (async () => {
    const lists = await Promise.all(
      facets.map(f => get('/kb/tags?facet_id=' + encodeURIComponent(f.facet_id) + '&tree=0').catch(() => ({ items: [] })))
    );
    const rows = facets.map((f, idx) => {
      const d = lists[idx];
      const sel = new Set((v?.filters || {})[f.facet_id] || []);
      return `<div class="pf-field"><b>${esc(f.name)}</b>
        <div class="pf-row" style="flex-wrap:wrap;gap:5px;margin-top:4px">
        ${d.items.map(t => `<label class="pf-row" style="gap:3px;cursor:pointer">
          <input type="checkbox" data-vf="${esc(f.facet_id)}" value="${esc(t.code)}" ${sel.has(t.code) ? 'checked' : ''}>
          <span>${esc(t.name)}</span></label>`).join('')}</div></div>`;
    });
    box.innerHTML = rows.join('');
  })();
  m.el.querySelector('[data-x]').onclick = m.close;
  m.el.querySelector('[data-ok]').onclick = async () => {
    const name = m.el.querySelector('#v-name').value.trim();
    if (!name) { toast('名称必填', 'err'); return; }
    const filters = {};
    m.el.querySelectorAll('[data-vf]').forEach(c => {
      if (!c.checked) return;
      (filters[c.dataset.vf] = filters[c.dataset.vf] || []).push(c.value);
    });
    try {
      if (edit) await patch('/kb/views/' + encodeURIComponent(v.view_id), { name, description: m.el.querySelector('#v-desc').value, filters });
      else await post('/kb/views', { name, description: m.el.querySelector('#v-desc').value, filters });
      m.close(); toast('视图已保存', 'ok'); mountFacets(document.getElementById('view'));
    } catch (e) { toast(esc(e.message), 'err'); }
  };
}

async function tagEntryDialog(host, entryId) {
  const eid = encodeURIComponent(entryId);
  const [fs, cur] = await Promise.all([get('/kb/facets'), get(`/kb/entries/${eid}/tags`)]);
  const on = new Set(cur.items.map(t => t.tag_id));
  const m = modal(`<h3>编辑条目的多维分类</h3>
    <div class="pf-sub">一个条目可同时属于多个维度。勾选即归类，取消即解挂；不会删除条目本身。</div>
    <div id="te-box" style="margin-top:8px;max-height:420px;overflow:auto">加载中…</div>
    <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button>
      <button class="btn primary" data-ok>保存分类</button></div>`, { wide: true });
  const box = m.el.querySelector('#te-box');
  const lists = await Promise.all(
    fs.items.map(f => get('/kb/tags?facet_id=' + encodeURIComponent(f.facet_id) + '&tree=0').catch(() => ({ items: [] })))
  );
  const rows = fs.items.map((f, idx) => {
    const d = lists[idx];
    return `<div class="pf-field"><b>${esc(f.name)} ${f.multi ? '' : chip('单选', 'warn')}</b>
      <div class="pf-row" style="flex-wrap:wrap;gap:5px;margin-top:4px">
      ${d.items.map(t => `<label class="pf-row" style="gap:3px;cursor:pointer">
        <input type="${f.multi ? 'checkbox' : 'radio'}" ${f.multi ? '' : `name="te-${esc(f.facet_id)}"`}
          data-te="${esc(t.tag_id)}" ${on.has(t.tag_id) ? 'checked' : ''}>
        <span>${esc(t.name)}</span></label>`).join('')}</div></div>`;
  });
  box.innerHTML = rows.join('');
  m.el.querySelector('[data-x]').onclick = m.close;
  m.el.querySelector('[data-ok]').onclick = async () => {
    const ids = [...m.el.querySelectorAll('[data-te]')].filter(c => c.checked).map(c => c.dataset.te);
    try {
      // 必须用 PUT（整体替换）而不是 POST（增量追加），
      // 否则用户取消勾选的标签不会被解挂，界面看着保存了其实没生效。
      await api(`/kb/entries/${eid}/tags`, { method: 'PUT', body: JSON.stringify({ tag_ids: ids }) });
      m.close(); toast('分类已保存', 'ok');
      await reloadEntries(host);
    } catch (e) { toast(esc(e.message), 'err'); }
  };
}

async function loadMatrix(host) {
  const box = host.querySelector('#facet-matrix');
  try {
    const d = await get('/kb/matrix');
    box.innerHTML = `<table class="pf-tbl" style="font-size:11px"><thead><tr><th>领域</th>
      ${d.cols.map(c => `<th>${esc(c.name)}</th>`).join('')}</tr></thead><tbody>
      ${d.rows.map(r => `<tr><td><b>${esc(r.name)}</b></td>
        ${r.cells.map(c => `<td style="text-align:center;${c.count ? '' : 'color:var(--faint,#9aa7b4)'}">${c.count || '·'}</td>`).join('')}
      </tr>`).join('')}</tbody></table>`;
  } catch (e) { box.innerHTML = esc(e.message); }
}