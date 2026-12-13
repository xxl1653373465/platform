import {get,post,patch,del,esc,chip,statusChip,toast,modal,confirmBox,state,fmtTime,API,parseTags,can,mineApproval} from '../core.js';
/* 多维分面工作台独立成模块：分类体系的改动不牵动入库/检索/审批代码 */
import {mountFacets} from './kb-facets.js';
/* v3.23 #65 图谱画布独立成模块：Canvas 力导向 / 拖拽缩放 / 图例 / 常驻详情，
   与入库、审批、Schema 逻辑完全解耦（页面只负责喂数据与响应选中）。 */
import {mountGraphCanvas,paintNodeDetail} from './kb-graph.js';
/* 统一分类：知识库与记忆/MCP/Skill/智能体共用同一套章节 */
import {mountPicker,tagChips,openEntityTags} from '../taxonomy.js';
/* v3.23 #65：Schema 类型行的「编辑/新增」按权限灰显（与原型 data-gate 同口径） */
import {applyGates} from '../ui.js';
import {onEvent,onCleanup,activateTab,paginate,pagerHTML,bindPager,resetPager,pageState,emit} from '../core.js';
/* v3.39 拆出的子模块（原样搬移，见各模块头注释） */
import {scopeChip,closeSame} from './kb-common.js';
import {openLibDetail,paintIngest,uploadWithProgress,entryTable,paintEntries,bindEntries} from './kb-libdetail.js';
import {loadGraph,highlightNodes,renderGraph,selectNode,paintGraphTable,showNodeDetail,
        runGraphQuery,runGraphRag,newNodeDialog,newEdgeDialog,graphUploadDialog,graphExtractDialog} from './kb-graph-ops.js';
import {loadSchema,schemaTypeDialog,schemaImpact,loadInstances,paintInstances,openSchemaJSON} from './kb-schema.js';
import {newLibDialog} from './kb-newlib.js';

function tabs(a){return `<div class="pf-tabs">${[['categories','分类体系'],['libraries','知识库'],['graph','知识图谱'],['schema','Schema 管理'],['pending','待审卡片']].map(x=>`<div class="pf-tab ${a===x[0]?'active':''}" data-tab="${x[0]}">${x[1]}</div>`).join('')}</div>`}
/* 库卡片 HTML（初始渲染与翻页重绘共用同一份，避免两处漂移）
   v3.21：「查看条目」改为「查看详情」（弹窗内含条目/上传/问答三页签），
   卡片内直接给「上传文件」，并补「删除」。原来条目常驻页面要一直往下滑。 */
function libCard(l){
  return `<div class="pf-sec pf-clickable" data-card-click="lib:${l.library_id}"><div class="pf-between"><b>${esc(l.name)}</b>${scopeChip(l.scope)}</div><div class="pf-mini" style="margin:5px 0">${esc(l.description)}</div><div class="pf-row" style="flex-wrap:wrap;gap:3px">${tagChips(l.facet_tags)}</div><div class="pf-row" style="flex-wrap:wrap;margin-top:4px">${chip(l.docs+' 文档')}${chip(l.vectors+' 向量','info')}${chip(l.mode==='direct'?'大模型直读':'向量化','ok')}${chip((l.embed_model||'local-bge')==='local-bge'?'本地 bge':l.embed_model)}</div><div class="pf-mini" style="margin-top:4px">${esc(fmtTime(l.updated_at))}</div><div class="pf-actions">${can('knowledge_write')?`<button class="btn tiny" data-lib-upload="${l.library_id}">上传文件</button><button class="btn tiny" data-lib-tags="${l.library_id}">分类</button><button class="btn tiny" data-lib-del="${l.library_id}">删除</button>`:''}</div></div>`;
}
/* v3.21 分组标题：新建按钮放在各自分组标题最右侧（与记忆/工具页同一处理） */
function groupHead(title,sub,btn){
  return `<div class="pf-between" style="margin-bottom:8px"><div><h3 style="margin:0">${title}</h3>${sub?`<div class="pf-mini" style="margin-top:3px">${sub}</div>`:''}</div><div class="pf-row" style="flex-wrap:wrap">${btn||''}</div></div>`;
}

export default async function(q){
  const active=q.tab||'libraries';
  const [cats,libs,pending,stats]=await Promise.all([get('/knowledge/categories'),get('/knowledge/libraries'),get('/approvals?module=knowledge&status=pending'),get('/approvals/stats')]);
  /* v3.21：条目不再在进页面时预取 —— 条目已改到「查看详情」弹窗里按需加载，
     进页面只拉库清单，首屏更快。图谱页「从选中库条目抽取」也改成弹窗里现选现取。
     #/knowledge?lib=xxx 深链仍然有效：mount 时直接打开对应库的详情弹窗。 */
  const libId=q.lib||'';
  /* 统一分类筛选：库列表按同一套章节过滤（与 06/07 完全同口径）。
     只多一次反查请求，不动 /knowledge/libraries 本身的任何逻辑。 */
  /* 库清单登记到 pageState，供卡片弹窗（openLibDetail）取库名/统计，
     不必把 libs 一路当参数传，弹窗函数与页面渲染解耦。 */
  pageState('kb-libs-all',{items:[]}).items=libs.items;
  let taxTags=[]; try{ taxTags=(await get('/taxonomy/tags?tree=0')).items; }catch{}
  const taxSel=q.tag||'';
  /* v3.23 #65 对齐原型：知识库卡头右侧三个筛选器（业务领域 / 数模型号 / 作用对象）
     ＋ 原有的「统一分类」全量筛选。三筛选走 /taxonomy/query（同维 OR、跨维 AND），
     与分类体系页的视图口径**同一份后端逻辑**，不另起炉灶。 */
  let picker={facets:[]}; try{ picker=await get('/taxonomy/picker'); }catch{}
  const facetOf=id=>(picker.facets||[]).find(f=>f.facet_id===id)||{tags:[]};
  const flatTags=f=>{const out=[];const walk=a=>(a||[]).forEach(t=>{out.push(t);walk(t.children)});walk(f.tags);return out;};
  const fSel={domain:q.f_domain||'',model:q.f_model||'',object:q.f_object||''};
  const filters={}; Object.entries(fSel).forEach(([k,v])=>{ if(v) filters[k]=[v]; });
  let taxLibIds=null;
  if(taxSel||Object.keys(filters).length){
    try{
      const ids=new Set();
      if(taxSel){ (await get('/taxonomy/tag/'+encodeURIComponent(taxSel)+'/entities')).items
        .filter(x=>x.entity_type==='kb_library').forEach(x=>ids.add(x.entity_id)); }
      let inter=null;
      if(Object.keys(filters).length){
        const d=await post('/taxonomy/query',{filters,entity_type:'kb_library',limit:500});
        inter=new Set(d.items.map(x=>x.entity_id));
      }
      if(taxSel&&inter) taxLibIds=new Set([...ids].filter(x=>inter.has(x)));
      else taxLibIds=inter||ids;
    }catch{ taxLibIds=new Set(); }
  }
  const libsShown=taxLibIds?libs.items.filter(l=>taxLibIds.has(l.library_id)):libs.items;
  const fSelect=(id,facet,label)=>`<select class="pf-select" id="${id}" style="max-width:132px" title="${label}"><option value="">${label}</option>${flatTags(facetOf(facet)).map(t=>`<option value="${esc(t.code)}" ${fSel[facet]===t.code?'selected':''}>${esc(t.name)}</option>`).join('')}</select>`;
  /* v3.19 分页：库卡片 9 个/页、待审卡片 6 个/页；条目/图谱实体表在各自容器内分页 */
  const libPg=paginate(libsShown,'kb-libs',9);
  const pendPg=paginate(pending.items,'kb-pending',6);
  const html=`<div class="page-head"><div><div class="page-kicker"><i></i>05 · 知识与服务</div><h1 class="page-title">知识库</h1>
    <p class="page-sub">自定义库、上传即向量化（bge-small-zh-v1.5 + Milvus Lite）、FTS5+向量 RRF(k=60) 混合检索；审批在卡片内直接完成，无集中审批池。分类与记忆/MCP/Skill/智能体<b>共用同一套体系</b>。</p></div>
    <div class="head-tags">${chip('待审 '+(stats.knowledge?.pending||0),'warn')}${chip('RRF 混合检索','ok')}</div></div>
  <div class="stat-grid" style="margin-bottom:12px">${[['知识库',libs.items.length,'自定义库'],['条目',libs.items.reduce((n,l)=>n+(l.docs||0),0),'文档条目'],['向量',libs.items.reduce((n,l)=>n+(l.vectors||0),0),'Milvus Lite'],['待审',stats.knowledge?.pending||0,'模块内卡片']].map(x=>`<div class="stat-tile"><div class="st-k">${x[0]}</div><div class="st-v">${x[1]}</div><div class="st-s">${esc(x[2])}</div></div>`).join('')}</div>
  ${tabs(active)}
  <div class="pf-pane ${active==='categories'?'active':''}" data-pane="categories">
    <div class="pf-sec" style="margin-bottom:10px"><b>多维分类体系</b>
      <div class="pf-sub">分类不是单一的数模树，而是多个正交维度：<b>应用领域</b>（导弹/飞机/空天/火箭/航天/船舶）、
        <b>学科方向</b>（气动/结构/流体/热/网格/几何）、<b>知识性质</b>（成功经验/失败教训/参考规范/处理方法/参数基线/闸门判据）、
        <b>作用对象</b>（阶段/部件/缺陷）、<b>数模型号</b>。一个条目可同时属于多个维度，
        「航天库」「结构库」「失败教训库」都是同一批知识的不同视图，文件只存一份。可自建任意新维度。</div></div>
    <div id="facet-host"></div>
    <div class="pf-sec" style="margin-top:12px"><b>可见范围（与分类正交）</b>
      <div class="pf-kv" style="margin-top:8px;grid-template-columns:1fr"><div><b>scope</b>：全平台 / 团队 / 项目 / 个人 —— 决定谁能看到，不受分类影响</div><div><b>外部协作方</b>：仅项目 scope 匹配项目</div><div><b>旧分类树</b>：${cats.items.length} 条历史分类保留兼容，新体系以上方维度为准</div></div></div></div>
  <div class="pf-pane ${active==='schema'?'active':''}" data-pane="schema">
    <!-- v3.21 项目管理：Schema 定义类型，这里同时提供「按类型新建具体实体/关系」 -->
    ${groupHead('项目管理 · Schema 与实例','上半：实体/关系<b>类型</b>定义（唯一数据源，保存即版本+1）；下半：按类型<b>新建具体实体与关系</b>。',
      `<span class="pf-pill info" id="schema-ver">v—</span><button class="btn small" id="schema-reload" data-gate="knowledge_approve">从配置文件重载</button>${can('knowledge_write')?'<button class="btn small primary" id="gm-new-node">＋ 新建实体</button><button class="btn small primary" id="gm-new-edge">＋ 新建关系</button>':''}`)}
    <section class="pf-sec">
      <div class="pf-between"><div><h3 style="margin:0">Schema 配置（唯一数据源）</h3><div class="pf-mini" style="margin-top:3px" id="schema-sub">类型定义保存即版本 +1，旧数据保留原 schema_version</div></div>
        <div class="pf-row"><button class="btn tiny" id="schema-add-entity" data-gate="knowledge_approve">＋ 实体类型</button><button class="btn tiny" id="schema-add-relation" data-gate="knowledge_approve">＋ 关系类型</button><button class="btn tiny" id="schema-refresh">刷新</button><button class="btn tiny ghost" id="schema-json-open">JSON 源码</button></div></div>
      <div class="kb-gsh" style="margin-top:10px">实体类型 <span class="pf-pill" id="schema-ent-count">—</span></div>
      <div class="kb-schema-table" id="schema-entities">加载中…</div>
      <div class="kb-gsh" style="margin-top:12px">关系类型 <span class="pf-pill" id="schema-rel-count">—</span></div>
      <div class="kb-schema-table" id="schema-relations">加载中…</div>
      <div id="schema-impact" style="margin-top:10px"></div>
      <div id="schema-box" hidden></div><div id="schema-types" hidden></div>
    </section>
    <section class="pf-sec" style="margin-top:10px"><div class="pf-between"><h3>已建实体与关系</h3><span class="pf-mini" id="gm-count">加载中…</span></div>
      <div class="pf-mini" style="margin-top:4px">手工新建的实体与规则抽取的实体<b>同表同口径</b>：同名同类自动合并，图谱查询 / 溯源 / 缺口统计都能查到。</div>
      <div id="gm-list" style="margin-top:8px">加载中…</div></section></div>
  <div class="pf-pane ${active==='libraries'?'active':''}" data-pane="libraries">
    <div class="pf-between" style="margin-bottom:8px;flex-wrap:nowrap"><div style="flex:1;min-width:0;overflow:hidden"><h3 style="margin:0">知识库</h3><div class="pf-mini" style="margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">点击卡片打开详情（条目 / 上传 / 问答测试）；文件只存一份，多库多分类是不同视图。</div></div>
    <div class="pf-row" style="flex-wrap:nowrap;flex-shrink:0">${fSelect('kb-f-domain','domain','全部业务领域')}${fSelect('kb-f-model','model','全部数模型号')}${fSelect('kb-f-object','object','全部作用对象')}<select class="pf-select" id="kb-tax" style="max-width:150px" title="按全平台共用分类筛选知识库（不限维度）"><option value="">全部分类</option>${taxTags.map(t=>`<option value="${esc(t.tag_id)}" ${t.tag_id===taxSel?'selected':''}>${esc(t.name)}</option>`).join('')}</select>${can('knowledge_write')?'<button class="btn small primary" id="new-lib" style="white-space:nowrap">＋ 新建知识库</button>':''}</div></div>
    <div class="pf-mini" style="margin-bottom:6px">共 ${libsShown.length} / ${libs.items.length} 个库${taxLibIds?'（已按分类过滤）':''}</div>
    <div id="kb-lib-grid"><div class="pf-card-grid" style="margin-bottom:4px">${libPg.pageItems.map(libCard).join('')||'<div class="pf-empty">该分类下暂无知识库</div>'}</div>${pagerHTML(libPg,'kb-libs')}</div>
    <section class="pf-sec" style="margin-top:10px"><div class="pf-between"><h3>检索与向量状态</h3><button class="btn tiny" id="vec-refresh">刷新状态</button></div><div id="vec-status" class="pf-sub" style="margin-top:6px">加载中…</div></section></div>
  <div class="pf-pane ${active==='pending'?'active':''}" data-pane="pending">
    <!-- v3.21 判定与互转规则从页底移到分组标题右侧按钮（弹窗查看），不再突兀 -->
    ${groupHead('待审知识卡片','卡片内直接批准 / 编辑 / 驳回 / 改投记忆，无集中审批池。','<button class="btn small" id="kb-rule-open">判定与互转规则</button>')}
    ${can('knowledge_approve')?`<div id="kb-pending-box"><div class="pf-card-grid">${pendPg.pageItems.map(a=>approvalCard(a)).join('')||'<div class="pf-empty">暂无待审知识</div>'}</div>${pagerHTML(pendPg,'kb-pending')}</div>`:'<div class="pf-empty">当前角色无知识库审批权限（仅平台管理员 / 领域专家可见待审页签）。</div>'}</div>
  <div class="pf-pane ${active==='graph'?'active':''}" data-pane="graph">
    ${groupHead('知识图谱','实体—关系—溯源。进入即自动加载；查询或点节点会高亮该实体及其全部关系。可上传资料自动解析，也可手工新建。',
      `${can('knowledge_write')?'<button class="btn small primary" id="graph-upload-open">＋ 上传资料解析</button><button class="btn small" id="graph-new-node">＋ 新建实体</button><button class="btn small" id="graph-new-edge">＋ 新建关系</button>':''}<button class="btn small" id="graph-extract">从知识库条目抽取</button>`)}
    <div class="kb-graph-layout">
      <section class="pf-sec" style="padding:0;overflow:hidden">
        <div class="pf-between" style="padding:11px 13px 8px"><div><h3 style="margin:0">图谱画布</h3><div class="pf-mini" id="graph-status" style="margin-top:3px">加载中</div></div>
          <div class="pf-row"><select class="pf-select" id="graph-domain" style="max-width:150px"><option value="">全部领域</option>${[...new Set(libs.items.map(l=>l.domain).filter(Boolean))].map(d=>`<option>${esc(d)}</option>`).join('')}</select><button class="btn tiny" id="graph-refresh">刷新</button></div></div>
        <div class="kbg-query">
          <span class="kbg-fl">图谱查询</span>
          <input class="pf-input" id="graph-q" placeholder="输入实体 / 关系关键词，如：水密、自由边、各向异性（Enter 查询）" style="flex:1;min-width:200px">
          <button class="btn tiny primary" id="graph-query-btn">查询并高亮</button><button class="btn tiny" id="graph-clear">清除高亮</button></div>
        <div id="graph-visual"></div>
      </section>
      <aside class="kb-graph-side">
        <section class="pf-sec"><div class="pf-between"><h3 style="margin:0">节点详情</h3><span class="pf-mini" id="gd-type">未选中</span></div>
          <div id="graph-detail" style="margin-top:8px"></div></section>
        <section class="pf-sec"><h3 style="margin:0">缺口提示</h3><div id="graph-gaps" class="pf-sub" style="margin-top:6px">加载中…</div></section>
        <section class="pf-sec"><div class="pf-between"><h3 style="margin:0">图谱与知识库分工</h3><span class="pf-pill ok">GraphRAG</span></div>
          <div class="pf-kv" style="margin-top:8px;grid-template-columns:76px 1fr">
            <b>知识库</b><span>全文 + 向量语义召回，回答「像不像 / 原文是什么」</span>
            <b>知识图谱</b><span>实体—关系—溯源，回答「和谁有关 / 为什么 / 从哪来」</span>
            <b>混合检索</b><span>图谱定位实体关系 → 知识库取正文 → 合并上下文交给智能体</span>
            <b>同步</b><span>入库 / 审批通过后自动抽取三元组</span></div></section>
      </aside>
    </div>
    <section class="pf-sec" style="margin-top:10px"><div class="pf-between"><h3 style="margin:0">图谱实体清单</h3><span class="pf-mini">点行可定位并高亮</span></div>
      <div id="graph-entities" style="margin-top:8px"></div><div id="graph-result" style="margin-top:8px"></div></section>
    <section class="pf-sec" style="margin-top:10px">
      <div class="pf-between"><div><h3 style="margin:0">混合检索演示（GraphRAG）</h3><div class="pf-mini" style="margin-top:3px">同一问题同时给出「图谱命中关系」与「知识库命中全文」，再合并为上下文</div></div><span class="pf-pill ok">演示</span></div>
      <div class="pf-row" style="margin-top:8px"><input class="pf-input" id="gr-q" placeholder="例如：自由边为什么必须清零" style="flex:1;min-width:220px">
        <button class="btn small primary" id="gr-run">混合检索</button>
        <button class="btn tiny ghost" data-grq="自由边为什么必须清零">自由边清零</button>
        <button class="btn tiny ghost" data-grq="各向异性先弹身还是先弹翼">各向异性顺序</button>
        <button class="btn tiny ghost" data-grq="面网格最小角判据">最小角判据</button></div>
      <div class="pf-split" style="margin-top:10px">
        <div><div class="kb-gsh">图谱命中 · 关系路径 <span class="pf-pill info" id="gr-path-count">0</span></div><div id="gr-paths"><div class="pf-mini">输入问题后运行混合检索。</div></div></div>
        <div><div class="kb-gsh">知识库命中 · 全文条目 <span class="pf-pill ok" id="gr-kb-count">0</span></div><div id="gr-kb"><div class="pf-mini">按 FTS5 + 向量 RRF 召回，标注来源与相似度。</div></div></div>
      </div>
      <div id="gr-merged" class="kb-merged" style="margin-top:10px"><b>合并上下文：</b>运行后展示「关系路径 + 条目正文片段」的拼装结果。</div>
    </section></div>`;
  /* 页签切到图谱/Schema/分类体系时才加载：既保证「切过去就有视图」，
     又不给别的页签添无谓请求。必须定义在 return 之前（对象字面量里引用）。 */
  const onTab=(tab,root)=>{ if(tab==='graph') loadGraph(root); if(tab==='schema'){loadSchema(root);loadInstances(root);} if(tab==='categories') mountFacets(root); };
  return {html, mount(root){
    root.querySelector('#new-lib')?.addEventListener('click',()=>newLibDialog());
    /* 分类体系页签交给独立模块挂载；其他页签不加载，避免无谓请求 */
    if(active==='categories') mountFacets(root);
    /* v3.21 库卡片操作：查看详情（弹窗，含条目/上传/问答）、上传文件、分类、删除。
       条目与上传不再常驻页面 —— 原来要一直往下滑才能看到处理入口。 */
    const bindLibCards=()=>{
      root.querySelectorAll('[data-lib-upload]').forEach(b=>b.onclick=()=>openLibDetail(b.dataset.libUpload,'upload'));
      root.querySelectorAll('[data-lib-tags]').forEach(b=>b.onclick=()=>{const l=libs.items.find(x=>x.library_id===b.dataset.libTags);openEntityTags('kb_library',b.dataset.libTags,l?.name||b.dataset.libTags,()=>location.reload());});
      root.querySelectorAll('[data-lib-del]').forEach(b=>b.onclick=async()=>{
        const l=libs.items.find(x=>x.library_id===b.dataset.libDel);
        if(!await confirmBox('删除知识库',`将永久删除 <b>${esc(l?.name||b.dataset.libDel)}</b> 及其全部条目、分块、FTS 索引、向量、分类关联与磁盘原文（${l?.docs||0} 文档 / ${l?.vectors||0} 向量）。<b>此操作不可撤销</b>，删除后检索不再命中该库。`,'确认删除'))return;
        try{ const d=await del('/knowledge/libraries/'+b.dataset.libDel); toast(`已删除知识库，清理 ${d.deleted_chunks} 个分块`,'ok'); location.reload(); }
        catch(e){ toast(esc(e.message),'err'); }
      });
    };
    bindLibCards();
    /* v3.26 整卡点击：库→详情，待审→编辑弹窗（与记忆/工具页同口径） */
    const cardClickHandler=ev=>{
      if(ev.target.closest('button,a,input,select,label,.pf-actions')) return;
      const card=ev.target.closest('[data-card-click]'); if(!card) return;
      const [kind,id]=card.dataset.cardClick.split(':');
      if(kind==='lib') openLibDetail(id,'entries');
      else if(kind==='ap'){ const btn=card.querySelector('[data-ed]'); if(btn) btn.click(); }
    };
    root.addEventListener('click',cardClickHandler);
    onCleanup(()=>root.removeEventListener('click',cardClickHandler));
    const paintLibs=()=>{ const p=paginate(libsShown,'kb-libs',9); const g=root.querySelector('#kb-lib-grid'); if(!g) return;
      g.innerHTML=`<div class="pf-card-grid" style="margin-bottom:4px">${p.pageItems.map(libCard).join('')||'<div class="pf-empty">该分类下暂无知识库</div>'}</div>`+pagerHTML(p,'kb-libs');
      bindLibCards(); bindPager(root,'kb-libs',paintLibs); };
    const paintPending=()=>{ const p=paginate(pending.items,'kb-pending',6); const g=root.querySelector('#kb-pending-box'); if(!g) return;
      g.innerHTML=`<div class="pf-card-grid">${p.pageItems.map(a=>approvalCard(a)).join('')||'<div class="pf-empty">暂无待审知识</div>'}</div>`+pagerHTML(p,'kb-pending');
      bindApprovals(root); bindPager(root,'kb-pending',paintPending); };
    bindPager(root,'kb-libs',paintLibs);
    bindPager(root,'kb-pending',paintPending);
    /* 弹窗内上传完成后由 uploadWithProgress 派发此事件，页面用自己的 paintLibs 重绘，
       按钮绑定与分页状态都留在页面闭包里，弹窗模块不碰页面 DOM（解耦）。 */
    onCleanup(onEvent('kb-lib-stats-changed',()=>paintLibs()));
    /* 统一分类：库列表按共用章节筛选 + 一键改库分类（不动库本身字段） */
    /* 四个筛选器共用一个 URL 构造函数：改任一个都保留其余条件（与原型 renderLibs 同口径） */
    const applyLibFilter=()=>{
      resetPager('kb-libs');
      const p=new URLSearchParams({tab:'libraries'});
      const t=root.querySelector('#kb-tax')?.value; if(t) p.set('tag',t);
      [['kb-f-domain','f_domain'],['kb-f-model','f_model'],['kb-f-object','f_object']].forEach(([id,k])=>{
        const v=root.querySelector('#'+id)?.value; if(v) p.set(k,v);
      });
      location.hash='#/knowledge?'+p.toString();
    };
    root.querySelector('#kb-tax')?.addEventListener('change',applyLibFilter);
    ['kb-f-domain','kb-f-model','kb-f-object'].forEach(id=>root.querySelector('#'+id)?.addEventListener('change',applyLibFilter));
    root.querySelector('#vec-refresh')?.addEventListener('click',loadVec);
    if(active==='libraries') loadVec();
    bindApprovals(root);
    /* v3.21 判定与互转规则：弹窗查看（原来压在待审页最下方，要滑很久） */
    root.querySelector('#kb-rule-open')?.addEventListener('click',()=>{
      const m=modal(`<h3>知识判定与互转规则</h3>
        <div class="pf-kv" style="margin-top:10px;grid-template-columns:1fr">
          <div><b>知识库</b>：可泛化、脱离本次对话仍成立的客观领域知识</div>
          <div><b>记忆</b>：绑定特定用户/项目/会话的偏好与结论</div>
          <div><b>模糊难判</b>：默认进入待审批，由人裁决</div>
          <div><b>互转</b>：改投＝移动同一对象；升级/降级批准后才移除源条目，驳回保留</div></div>
        <div class="pf-actions" style="justify-content:flex-end;margin-top:12px"><button class="btn" data-x>关闭</button></div>`);
      m.el.querySelector('[data-x]').onclick=m.close;
    });
    if(active==='graph') loadGraph(root);
    if(active==='schema'){ loadSchema(root); loadInstances(root); }
    /* v3.21 图谱：上传资料解析 + 手工新建实体/关系（图谱页与 Schema 页共用同一组弹窗） */
    const afterGraphChange=()=>{ loadGraph(root); if(root.querySelector('#gm-list')) loadInstances(root); };
    root.querySelector('#graph-upload-open')?.addEventListener('click',()=>graphUploadDialog(afterGraphChange));
    root.querySelector('#graph-new-node')?.addEventListener('click',()=>newNodeDialog(afterGraphChange));
    root.querySelector('#graph-new-edge')?.addEventListener('click',()=>newEdgeDialog(afterGraphChange));
    root.querySelector('#gm-new-node')?.addEventListener('click',()=>newNodeDialog(afterGraphChange));
    root.querySelector('#gm-new-edge')?.addEventListener('click',()=>newEdgeDialog(afterGraphChange));
    root.querySelector('#graph-refresh')?.addEventListener('click',()=>loadGraph(root));
    root.querySelector('#graph-domain')?.addEventListener('change',()=>{resetPager('kb-graph-ent');loadGraph(root);});
    root.querySelector('#graph-query-btn')?.addEventListener('click',()=>runGraphQuery(root));
    root.querySelector('#graph-clear')?.addEventListener('click',()=>{ const i=root.querySelector('#graph-q'); if(i) i.value=''; runGraphQuery(root); });
    root.querySelector('#graph-q')?.addEventListener('keydown',e=>{ if(e.key==='Enter'&&!e.isComposing){e.preventDefault();runGraphQuery(root);} });
    /* v3.23 #65 GraphRAG 混合检索演示：图谱路径 + 知识库全文，一次问题两路召回 */
    const grRun=()=>runGraphRag(root);
    root.querySelector('#gr-run')?.addEventListener('click',grRun);
    root.querySelector('#gr-q')?.addEventListener('keydown',e=>{ if(e.key==='Enter'&&!e.isComposing){e.preventDefault();grRun();} });
    root.querySelectorAll('[data-grq]').forEach(b=>b.onclick=()=>{ const i=root.querySelector('#gr-q'); if(i) i.value=b.dataset.grq; grRun(); });
    /* 入库/审批后图谱自动更新：只在图谱页签当前可见时刷新，避免后台空跑 */
    const offGraph=onEvent('cfd-event',d=>{
      const t=d&&d.event_type;
      if(!['ingest.progress','approval.approved','knowledge.library.created'].includes(t)) return;
      if(t==='ingest.progress'&&(d.payload||{}).step!=='ready') return;
      const pane=root.querySelector('[data-pane="graph"]');
      if(pane&&pane.classList.contains('active')) loadGraph(root);
    });
    onCleanup(offGraph);
    root.querySelector('#schema-refresh')?.addEventListener('click',()=>loadSchema(root));
    /* v3.23 #65 Schema 页新增入口（与原型 05 页 schema 页签同口径） */
    root.querySelector('#schema-add-entity')?.addEventListener('click',()=>schemaTypeDialog('entity','',root));
    root.querySelector('#schema-add-relation')?.addEventListener('click',()=>schemaTypeDialog('relation','',root));
    root.querySelector('#schema-reload')?.addEventListener('click',async()=>{
      if(!await confirmBox('从配置文件重载','将丢弃当前自定义 Schema，回到平台内置默认类型定义。<b>已入图的实体与关系不会被删除</b>，它们保留原 schema_version。','确认重载')) return;
      try{ const r=await post('/graph/schema/reload',{}); toast('已重载内置 Schema（v'+r.schema_version+'）','ok'); loadSchema(root); }
      catch(e){ toast(esc(e.message),'err'); }
    });
    /* JSON 源码：高级用法保留，但从主视图降级为弹窗 */
    root.querySelector('#schema-json-open')?.addEventListener('click',()=>openSchemaJSON(root));
    /* v3.21「从选中库条目抽取」：条目已移入弹窗，这里改成弹窗内现选库 + 现选条目，
       不再依赖页面级 entries 变量（那个变量已随常驻区块一起移除）。 */
    root.querySelector('#graph-extract')?.addEventListener('click',()=>graphExtractDialog(()=>{loadGraph(root);if(root.querySelector('#gm-list'))loadInstances(root);}));
    /* #/knowledge?lib=xxx 深链：直接打开该库详情弹窗（原来的 ?lib= 语义保留） */
    if(libId&&active==='libraries') openLibDetail(libId,'entries');
  }, onTab};
}

function approvalCard(a){
  const tags=parseTags(a.tags);
  return `<div class="pf-approval pf-clickable" data-uid="${a.uid}" data-card-click="ap:${a.uid}"><div class="pf-between"><div class="t">${esc(a.title)}</div>${statusChip(a.status)}</div><div class="s">${esc(a.summary)}</div>
    <div class="meta">${a.movedFrom?chip('由'+(a.movedFrom==='memory'?'记忆':'知识')+'改投','info'):''}${a.convert?chip('源模块：'+a.convert.from,'warn'):''}${scopeChip(a.scope)}${(a.domain?chip(a.domain):'')}${(a.model?chip(a.model):'')}${(a.part?chip(a.part):'')}</div>
    <div class="pf-mini" style="margin-bottom:7px">判定：${esc(a.rule||'—')}</div>
    <div class="pf-actions">${a.status==='pending'&&can('knowledge_approve')?`<button class="btn tiny primary" data-ap>批准入库</button><button class="btn tiny" data-ed>编辑</button><button class="btn tiny" data-rj>驳回</button><button class="btn tiny" data-tr>改投记忆</button>`:''}${a.status==='pending'&&(can('knowledge_approve')||mineApproval(a))?`<button class="btn tiny danger" data-del title="彻底删除这条待审卡片（区别于驳回保留记录）">删除</button>`:''}</div></div>`;
}
function bindApprovals(root){
  root.querySelectorAll('.pf-approval[data-uid]').forEach(card=>{
    const uid=card.dataset.uid;
    card.querySelector('[data-ap]')?.addEventListener('click',async()=>{try{await post(`/approvals/${uid}/approve`,{});toast('已批准入库','ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
    card.querySelector('[data-rj]')?.addEventListener('click',async()=>{const reason=prompt('驳回理由（必填）'); if(!reason) return; try{await post(`/approvals/${uid}/reject`,{reason});toast('已驳回，源条目保留','');location.reload();}catch(e){toast(esc(e.message),'err')}});
    card.querySelector('[data-ed]')?.addEventListener('click',()=>{const m=modal(`<h3>编辑待审内容</h3><label class="pf-field"><b>标题</b><input class="pf-input" id="e-t" value="${esc(card.querySelector('.t').textContent)}"></label><label class="pf-field" style="margin-top:8px"><b>摘要</b><textarea class="pf-textarea" id="e-s" rows="5">${esc(card.querySelector('.s').textContent)}</textarea></label><div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>保存并批准</button></div>`); m.el.querySelector('[data-x]').onclick=m.close; m.el.querySelector('[data-ok]').onclick=async()=>{await post(`/approvals/${uid}/edit`,{title:m.el.querySelector('#e-t').value,summary:m.el.querySelector('#e-s').value});await post(`/approvals/${uid}/approve`,{});toast('已编辑并批准','ok');location.reload();};});
    card.querySelector('[data-tr]')?.addEventListener('click',async()=>{try{const d=await post(`/approvals/${uid}/transfer`,{target_module:'memory'});toast('已改投记忆待审','ok');location.reload();}catch(e){if(e.code==='DUPLICATE_FOUND'){if(await confirmBox('发现相似条目',esc((e.detail&&Object.keys(e.detail).length)?JSON.stringify(e.detail):'检测到标题或摘要相似；确认后将强制创建，并保留原条目。'),'仍然改投')){await post(`/approvals/${uid}/transfer`,{target_module:'memory',force:true});toast('已强制改投','ok');location.reload();}}else toast(esc(e.message),'err')}});
    card.querySelector('[data-del]')?.addEventListener('click',async e=>{e.stopPropagation();
      if(!await confirmBox('删除这条待审卡片？','将彻底移除该待审项（区别于「驳回」保留记录），无法恢复。','删除待审卡片'))return;
      try{await del(`/approvals/${uid}`);toast('待审卡片已删除','ok');location.reload();}catch(err){toast(esc(err.message),'err')}});
  });
}

async function loadVec(){
  const el=document.getElementById('vec-status'); if(!el) return;
  const d=await get('/vector/status'); el.innerHTML=`<div>嵌入：${d.embedding.available?chip(d.embedding.kind,'ok'):chip('不可用','bad')} · ${d.embedding.dimension} 维</div><div style="margin-top:5px">向量库：${d.vector.available?chip('Milvus Lite 可用','ok'):chip('不可用','bad')}</div><div class="pf-mini" style="margin-top:5px">${esc(d.vector.db)}</div>`;
}
