/* v3.39 上帝文件拆分：自 knowledge.js 按行原样搬出，行为不变。
   子模块不反依赖页面；跨模块协同走 core 的 pageState / 事件总线。 */
import {get,post,patch,del,esc,chip,statusChip,toast,modal,confirmBox,state,fmtTime,API,parseTags,can} from '../core.js';
import {onEvent,onCleanup,activateTab,paginate,pagerHTML,bindPager,resetPager,pageState,emit} from '../core.js';
import {mountGraphCanvas,paintNodeDetail} from './kb-graph.js';
import {closeSame} from './kb-common.js';

/* ── #37 知识图谱：自动加载 + 命中高亮 ──────────────────────────────
   1) 进入页签自动加载（含从别的页签切过来），不必手点刷新；
   2) 查询/点击节点 → 高亮该实体与它的全部关系，无关节点淡化；
   3) 入库/审批产生的新图谱数据通过 SSE 自动刷新（只在图谱页签可见时）。 */
let _graph={ent:[],rel:[],hlNodes:new Set(),hlEdges:new Set(),focus:'',canvas:null,colors:{},sv:1};

export async function loadGraph(root){
  const dom=root.querySelector('#graph-domain')?.value||'';
  const stEl=root.querySelector('#graph-status'); if(stEl) stEl.innerHTML='<span class="pf-pill info">加载中…</span>';
  let ent,rel,gaps,st,schema;
  try{
    [ent,rel,gaps,st,schema]=await Promise.all([get('/graph/entities'+(dom?'?domain='+encodeURIComponent(dom):'')),
      get('/graph/relations'),get('/graph/gaps'),get('/graph/status'),get('/graph/schema').catch(()=>({entities:[]}))]);
  }catch(e){ if(stEl) stEl.innerHTML=chip('加载失败：'+e.message,'bad'); return; }
  _graph.ent=ent.items; _graph.rel=rel.items;
  /* 节点配色取 Schema 定义（唯一数据源），Schema 改了颜色画布立刻跟着变 */
  _graph.colors={}; (schema.entities||[]).forEach(t=>{ if(t.color) _graph.colors[t.key]=t.color; });
  _graph.sv=schema.schema_version||1;
  if(stEl) stEl.innerHTML=(st.connected?chip('Neo4j 已连接','ok'):chip('Neo4j 未连接（缓存层）','warn'))
    +chip('节点 '+ent.items.length)+chip('关系 '+rel.items.length,'info');
  const gapsEl=root.querySelector('#graph-gaps');
  if(gapsEl) gapsEl.innerHTML=gaps.items.map(g=>`<div class="pf-row" style="margin-bottom:6px">${g.ok?chip('✓','ok'):chip('缺口','warn')}<span>${esc(g.label)}</span><span class="pf-mini">${esc(g.value)}</span></div>`).join('');
  renderGraph(root);
}

/* 计算高亮集合：命中节点 + 与之相连的全部边 + 边的另一端（邻居） */
export function highlightNodes(ids){
  _graph.hlNodes=new Set(ids); _graph.hlEdges=new Set();
  const near=new Set(ids);
  _graph.rel.forEach(e=>{
    if(_graph.hlNodes.has(e.source_id)||_graph.hlNodes.has(e.target_id)){
      _graph.hlEdges.add(e.edge_id); near.add(e.source_id); near.add(e.target_id);
    }
  });
  _graph.near=near;
}

/* v3.23 #65：静态 SVG 环形布局 → Canvas 力导向画布（独立模块 kb-graph.js）。
   不再截断 28 个节点：全部节点入画布，靠图例过滤 / 缩放 / 定位查看。
   详情从弹窗改为右侧常驻面板（原型同口径），弹窗版 showNodeDetail 保留给
   Schema 页「定位」等跨页签场景复用。 */
export function renderGraph(root){
  const host=root.querySelector('#graph-visual'); if(!host) return;
  const near=_graph.near||new Set();
  const ordered=[..._graph.ent].sort((a,b)=>(near.has(b.node_id)?1:0)-(near.has(a.node_id)?1:0));
  if(!_graph.canvas||!host.querySelector('#kbg-canvas')){
    if(_graph.canvas) _graph.canvas.destroy();
    _graph.canvas=mountGraphCanvas(host,{onSelect:(id)=>selectNode(root,id)});
    onCleanup(()=>{ if(_graph.canvas){_graph.canvas.destroy();_graph.canvas=null;} });
  }
  _graph.canvas.setData(_graph.ent,_graph.rel,{colors:_graph.colors,schemaVersion:_graph.sv});
  if(_graph.hlNodes.size) _graph.canvas.highlight([..._graph.hlNodes]);
  _graph.ordered=ordered;
  paintGraphTable(root);
  const byId={}; _graph.ent.forEach(n=>byId[n.node_id]=n.label);
  paintNodeDetail(root.querySelector('#graph-detail'),_graph.focus,{byId,onJump:id=>{
    _graph.canvas.focus(id);
  }});
}
/* 选中节点：画布高亮 + 右侧详情 + 类型徽标，三处同步（唯一入口，避免各画各的） */
export function selectNode(root,id){
  _graph.focus=id; highlightNodes([id]);
  if(_graph.canvas) _graph.canvas.highlight([id]);
  const n=_graph.ent.find(x=>x.node_id===id);
  const t=root.querySelector('#gd-type'); if(t) t.innerHTML=n?chip(n.type,'info'):'未选中';
  const byId={}; _graph.ent.forEach(x=>byId[x.node_id]=x.label);
  paintNodeDetail(root.querySelector('#graph-detail'),id,{byId,onJump:j=>_graph.canvas&&_graph.canvas.focus(j)});
  paintGraphTable(root);
}
export function paintGraphTable(root){
  const tbl=root.querySelector('#graph-entities'); if(!tbl) return;
  const p=paginate(_graph.ordered||[],'kb-graph-ent',10);
  tbl.innerHTML=`<table class="pf-tbl"><thead><tr><th>实体</th><th>类型</th><th>关系</th><th>文档</th></tr></thead><tbody>${p.pageItems.map(n=>{
    const deg=_graph.rel.filter(e=>e.source_id===n.node_id||e.target_id===n.node_id).length;
    const hit=_graph.hlNodes.has(n.node_id);
    return `<tr data-row-node="${esc(n.node_id)}" style="cursor:pointer;${hit?'background:var(--amber-soft,#fff6ec)':''}"><td><b>${esc(n.label)}</b>${hit?chip('命中','warn'):''}${n.fresh?chip('fresh','ok'):''}</td><td>${esc(n.type)}</td><td>${deg}</td><td class="pf-mono">${esc((n.doc_id||'').slice(0,20))}</td></tr>`;
  }).join('')||'<tr><td colspan="4"><div class="pf-empty">暂无节点，可先上传资料或点「从选中库条目抽取」</div></td></tr>'}</tbody></table>`+pagerHTML(p,'kb-graph-ent');
  tbl.querySelectorAll('[data-row-node]').forEach(tr=>tr.onclick=()=>{
    if(_graph.canvas) _graph.canvas.focus(tr.dataset.rowNode); else selectNode(root,tr.dataset.rowNode);
  });
  bindPager(tbl,'kb-graph-ent',()=>paintGraphTable(root));
}

/* 点节点 → 弹窗展示它的关系与溯源条目（回答「和谁有关 / 从哪来」）。
   v3.19：原来塞在页底 #graph-result 长列表要往下拉很久才看到，
   改弹窗后一眼可见；关闭弹窗不影响画布高亮。 */
export async function showNodeDetail(root,nodeId){
  const m=modal(`<h3>实体详情</h3><div class="pf-sub">加载中…</div>`);
  let d; try{ d=await get('/graph/entities/'+encodeURIComponent(nodeId)+'/refs'); }
  catch(e){ m.el.querySelector('.pf-modal').innerHTML=`<h3>实体详情</h3><div class="pf-sub">${esc(e.message)}</div><div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>关闭</button></div>`; m.el.querySelector('[data-x]').onclick=m.close; return; }
  const byId={}; _graph.ent.forEach(n=>byId[n.node_id]=n.label);
  m.el.querySelector('.pf-modal').innerHTML=`
    <div class="pf-between"><h3 style="margin:0">${esc(d.label||nodeId)}</h3>${chip(d.type||'')}</div>
    <div class="pf-mini" style="margin:6px 0 10px">关系 ${(d.edges||[]).length} 条 · 溯源条目 ${(d.entries||[]).length} 篇</div>
    <div style="max-height:52vh;overflow:auto">
      ${(d.edges||[]).map(e=>`<div class="pf-evt"><span class="ty">${esc(byId[e.source_id]||e.source_id)}</span>
        <span>${esc(e.relation)} → ${esc(byId[e.target_id]||e.target_id)} · 置信 ${e.confidence}</span></div>`).join('')||'<div class="pf-mini">暂无关系</div>'}
      ${(d.entries||[]).map(x=>`<div class="pf-src" style="margin-top:6px"><b>${esc(x.title)}</b> · ${esc((x.summary||'').slice(0,160))}</div>`).join('')}
    </div>
    <div class="pf-actions" style="justify-content:flex-end;margin-top:10px"><button class="btn" data-x>关闭</button></div>`;
  m.el.querySelector('[data-x]').onclick=m.close;
}

export async function runGraphQuery(root){
  const q=(root.querySelector('#graph-q')?.value||'').trim();
  const out=root.querySelector('#graph-result');
  if(!q){ _graph.hlNodes=new Set(); _graph.hlEdges=new Set(); _graph.near=new Set(); _graph.focus='';
    resetPager('kb-graph-ent'); if(_graph.canvas) _graph.canvas.highlight([]);
    paintGraphTable(root); selectNode(root,''); if(out) out.innerHTML=''; return; }
  if(out) out.innerHTML='<div class="pf-empty">图谱查询中…</div>';
  let d; try{ d=await post('/graph/query',{query:q,top_k:8}); }catch(e){ if(out) out.innerHTML=esc(e.message); return; }
  const ids=(d.paths||[]).map(p=>p.node.node_id);
  highlightNodes(ids);
  resetPager('kb-graph-ent'); // 命中优先排前，回第 1 页保证高亮行可见
  // 关系名命中的边（后端 matched_relations）直接标为命中边，两端实体也算相邻
  (d.matched_relations||[]).forEach(eid=>{
    _graph.hlEdges.add(eid);
    const e=_graph.rel.find(x=>x.edge_id===eid);
    if(e){ _graph.near=_graph.near||new Set(); _graph.near.add(e.source_id); _graph.near.add(e.target_id); }
  });
  if(ids.length) selectNode(root,ids[0]);   // 内部已 highlight + 重绘表格
  /* 关系名直接命中的边再补进去（selectNode 只按节点重算，会覆盖掉这部分） */
  if(_graph.canvas){ _graph.canvas.addEdges(d.matched_relations||[]); }
  paintGraphTable(root);
  if(out) out.innerHTML=(d.paths||[]).map(p=>`<div class="pf-sec" style="padding:9px;margin-bottom:6px;background:var(--panel,#fffaf4)">
      <div class="pf-between"><b>${esc(p.node.label)}</b>${chip(p.node.type,'warn')}</div>
      ${(p.edges||[]).map(e=>{const o=e.source_id===p.node.node_id?e.target_id:e.source_id;
        const n=_graph.ent.find(x=>x.node_id===o);
        return `<div class="pf-evt"><span class="ty">${esc(e.relation)}</span><span>${e.source_id===p.node.node_id?'→':'←'} ${esc(n?.label||o)}</span></div>`;}).join('')||'<div class="pf-mini">该实体暂无关系</div>'}
    </div>`).join('')||'<div class="pf-empty">无匹配实体，换个关键词试试（如 水密 / 自由边 / 弹翼）</div>';
}
/* ── v3.23 #65 GraphRAG 混合检索演示（对齐原型 05 页 graph 页签下半） ──
   同一个问题跑两条真实通道：/graph/query 出关系路径，/vector/query 出全文片段，
   再把两者拼成「合并上下文」。全部走既有接口，后端零改动。 */
export async function runGraphRag(root){
  const q=(root.querySelector('#gr-q')?.value||'').trim();
  const pBox=root.querySelector('#gr-paths'), kBox=root.querySelector('#gr-kb'), merged=root.querySelector('#gr-merged');
  if(!q){ toast('先输入一个问题','warn'); return; }
  if(pBox) pBox.innerHTML='<div class="pf-mini">检索中…</div>';
  if(kBox) kBox.innerHTML='<div class="pf-mini">检索中…</div>';
  const [g,k]=await Promise.all([
    post('/graph/query',{query:q,top_k:6}).catch(e=>({error:e.message})),
    post('/vector/query',{query:q,top_k:5}).catch(e=>({error:e.message})),
  ]);
  const paths=(g&&g.paths)||[], hits=(k&&k.items)||[];
  const pc=root.querySelector('#gr-path-count'); if(pc) pc.textContent=paths.length;
  const kc=root.querySelector('#gr-kb-count'); if(kc) kc.textContent=hits.length;
  const byId={}; _graph.ent.forEach(n=>byId[n.node_id]=n.label);
  if(pBox) pBox.innerHTML=g.error?'<div class="pf-empty">'+esc(g.error)+'</div>':
    paths.map(p=>`<div class="pf-sec" style="padding:8px;margin-bottom:6px;background:var(--panel,#fffaf4)">
      <div class="pf-between"><b>${esc(p.node.label)}</b>${chip(p.node.type,'warn')}</div>
      ${(p.edges||[]).map(e=>{const o=e.source_id===p.node.node_id?e.target_id:e.source_id;
        return `<div class="pf-evt"><span class="ty">${esc(e.relation)}</span><span>${e.source_id===p.node.node_id?'→':'←'} ${esc(byId[o]||o)}</span></div>`;}).join('')||'<div class="pf-mini">该实体暂无关系</div>'}
    </div>`).join('')||'<div class="pf-empty">图谱无命中，换个关键词（如 水密 / 自由边 / 弹翼）</div>';
  if(kBox) kBox.innerHTML=k.error?'<div class="pf-empty">'+esc(k.error)+'</div>':
    hits.map((x,i)=>`<div class="pf-src"><b>[${i+1}] ${esc(x.library_name||x.chunk_id)}</b> ${chip('score '+x.score,'info')}
      <div class="pf-mini" style="margin-top:3px">${esc((x.text||'').slice(0,220))}</div></div>`).join('')
    ||'<div class="pf-empty">知识库无命中（可先在知识库页上传资料）</div>';
  if(merged){
    const relTxt=paths.slice(0,3).map(p=>`${p.node.label}${(p.edges||[]).slice(0,2).map(e=>{
      const o=e.source_id===p.node.node_id?e.target_id:e.source_id;
      return ` —${e.relation}→ ${byId[o]||o}`;}).join('')}`).join('；');
    const kbTxt=hits.slice(0,3).map((x,i)=>`[${i+1}] ${esc((x.text||'').slice(0,110))}`).join(' ');
    merged.innerHTML=`<b>合并上下文（交给智能体的拼装结果）：</b>
      <div style="margin-top:5px"><span class="pf-pill info">图谱关系</span> ${esc(relTxt||'（无）')}</div>
      <div style="margin-top:4px"><span class="pf-pill ok">知识库正文</span> ${kbTxt||'（无）'}</div>
      <div class="pf-mini" style="margin-top:5px">图谱定关系、知识库取全文；两路都为空时智能体按 Skill 规则兜底作答。</div>`;
  }
}

/* ── v3.21 图谱：手工新建实体 / 关系 / 上传资料解析 ────────────────
   用户口径：「项目管理…我可以新建实体和新建关系吗？但是你现在这个真实的工程里没有」
   「知识图谱…我也同样有上传文件，可以解析成实体关系的一个功能吧」。
   后端新增 POST /graph/nodes、/graph/edges、/graph/parse-file，
   全部转调既有 _upsert_node/_upsert_edge，与规则抽取同表同口径。 */
export async function newNodeDialog(onDone){
  let schema={entities:[],relations:[]};
  try{ schema=await get('/graph/schema'); }catch{}
  closeSame('新建实体');
  const m=modal(`<h3>新建实体</h3>
    <div class="pf-form">
      <label class="pf-field"><b>实体名称</b><input class="pf-input" id="gn-label" placeholder="如：水密公差重试策略"></label>
      <label class="pf-field"><b>实体类型</b><select class="pf-select" id="gn-type">${(schema.entities||[]).map(x=>`<option value="${esc(x.key)}">${esc(x.name||x.key)}（${esc(x.key)}）</option>`).join('')}</select></label>
      <label class="pf-field" style="grid-column:1/-1"><b>说明（可选）</b><input class="pf-input" id="gn-note" placeholder="属性 note，会写入实体 properties"></label>
      <label class="pf-field" style="grid-column:1/-1"><b>溯源条目 ID（可选）</b><input class="pf-input" id="gn-ref" placeholder="知识条目 entry_id，用于「从哪来」溯源"></label>
    </div>
    <div class="pf-mini" style="margin-top:8px">类型来自 Schema 管理页的定义（唯一数据源）。同名同类型会自动合并到已有实体，不会产生重复节点。</div>
    <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>创建</button></div>`,{wide:true});
  m.el.querySelector('[data-x]').onclick=m.close;
  m.el.querySelector('[data-ok]').onclick=async()=>{
    const label=m.el.querySelector('#gn-label').value.trim();
    if(!label){ toast('请填写实体名称','err'); return; }
    const ref=m.el.querySelector('#gn-ref').value.trim();
    try{
      const d=await post('/graph/nodes',{label,type:m.el.querySelector('#gn-type').value,
        properties:{note:m.el.querySelector('#gn-note').value},refs:ref?[ref]:[]});
      m.close(); toast(d.merged?'已合并到同名实体：'+d.label:'实体已创建：'+d.label,'ok');
      if(onDone) onDone();
    }catch(e){ toast(esc(e.message),'err'); }
  };
}
export async function newEdgeDialog(onDone){
  let ent=[],schema={relations:[]};
  try{ [ent,schema]=[(await get('/graph/entities')).items,await get('/graph/schema')]; }catch{}
  closeSame('新建关系');
  const opts=ent.map(n=>`<option value="${esc(n.node_id)}">${esc(n.label)}（${esc(n.type)}）</option>`).join('');
  const m=modal(`<h3>新建关系</h3>
    <div class="pf-form">
      <label class="pf-field"><b>起点实体</b><select class="pf-select" id="ge-src">${opts}</select></label>
      <label class="pf-field"><b>关系类型</b><select class="pf-select" id="ge-rel">${(schema.relations||[]).map(x=>`<option value="${esc(x.key)}">${esc(x.key)}${x.description?' · '+esc(x.description):''}</option>`).join('')}</select></label>
      <label class="pf-field"><b>终点实体</b><select class="pf-select" id="ge-tgt">${opts}</select></label>
      <label class="pf-field"><b>置信度</b><input class="pf-input" id="ge-conf" value="0.9" placeholder="0 ~ 1"></label>
    </div>
    <div class="pf-mini" style="margin-top:8px">关系类型来自 Schema 定义。两端实体必须已存在（不允许悬空边），起点与终点不能相同。共 ${ent.length} 个实体可选。</div>
    <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>创建</button></div>`,{wide:true});
  m.el.querySelector('[data-x]').onclick=m.close;
  m.el.querySelector('[data-ok]').onclick=async()=>{
    const s=m.el.querySelector('#ge-src').value,t=m.el.querySelector('#ge-tgt').value;
    if(!s||!t){ toast('请先创建至少两个实体','warn'); return; }
    if(s===t){ toast('起点与终点不能相同','err'); return; }
    try{
      await post('/graph/edges',{source_id:s,target_id:t,relation:m.el.querySelector('#ge-rel').value,
        confidence:parseFloat(m.el.querySelector('#ge-conf').value)||0.9});
      m.close(); toast('关系已创建','ok'); if(onDone) onDone();
    }catch(e){ toast(esc(e.message),'err'); }
  };
}
export function graphUploadDialog(onDone){
  closeSame('上传资料解析');
  const m=modal(`<h3>上传资料解析成实体关系</h3>
    <div class="pf-upload"><b>选择资料文件</b><div class="pf-mini">支持 TXT/MD/PDF/DOCX。按平台内置实体词表与关系模式做规则抽取（离线、可解释），结果直接入图谱。</div>
      <div class="pf-row" style="justify-content:center;margin-top:8px"><input type="file" id="gu-file" class="pf-input" style="max-width:300px"><button class="btn small primary" id="gu-run">解析并入图</button></div></div>
    <div style="margin-top:10px"><div class="pf-mini" style="margin-bottom:4px">或直接粘贴文本</div>
      <textarea class="pf-textarea" id="gu-text" rows="4" placeholder="例：水密处理要求自由边为 0，否则触发质量闸门。表面网格完成后由 DealWatertight 校验质量。"></textarea></div>
    <div id="gu-result" style="margin-top:10px"></div>
    <div class="pf-actions" style="justify-content:flex-end;margin-top:10px"><button class="btn" data-x>关闭</button></div>`,{wide:true});
  m.el.querySelector('[data-x]').onclick=m.close;
  m.el.querySelector('#gu-run').onclick=async()=>{
    const f=m.el.querySelector('#gu-file').files[0];
    const txt=m.el.querySelector('#gu-text').value.trim();
    if(!f&&!txt){ toast('请选择文件或粘贴文本','err'); return; }
    const out=m.el.querySelector('#gu-result'); out.innerHTML='<div class="pf-empty">解析中…</div>';
    const btn=m.el.querySelector('#gu-run'); btn.disabled=true;
    const fd=new FormData(); if(f) fd.append('file',f); if(txt) fd.append('text',txt);
    try{
      const r=await fetch(API+'/graph/parse-file',{method:'POST',body:fd,credentials:'same-origin'});
      const d=await r.json();
      if(!r.ok) throw new Error((d.error||{}).message||('HTTP '+r.status));
      out.innerHTML=`<div class="pf-row" style="flex-wrap:wrap">${chip('新增实体 '+d.nodes_added,'ok')}${chip('新增关系 '+d.edges_added,'info')}${chip('文本 '+d.chars+' 字')}${d.filename?chip(d.filename):''}</div>
        ${(d.candidates||[]).length?`<div class="pf-mini" style="margin-top:8px">候选新词（未入图，需人工确认）：</div>`+d.candidates.map(c=>`<div class="pf-src">${chip(c.proposed_type)} <b>${esc(c.label)}</b> · ${esc((c.sample||'').slice(0,90))}</div>`).join(''):''}
        <div class="pf-mini" style="margin-top:8px">已入图的实体与关系可在图谱画布查询高亮，或在「Schema 管理 → 已建实体与关系」里查看与删除。</div>`;
      toast(`解析完成：实体 +${d.nodes_added}，关系 +${d.edges_added}`,'ok');
      if(onDone) onDone();
    }catch(e){ out.innerHTML='<div class="pf-empty">'+esc(e.message)+'</div>'; }
    btn.disabled=false;
  };
}
/* 「从选中库条目抽取」：选库 → 拉条目 → 选一条 → 抽取。
   与「上传资料解析」互补：前者针对已入库条目，后者针对外部新资料。 */
export async function graphExtractDialog(onDone){
  const libs=pageState('kb-libs-all',{items:[]}).items||[];
  closeSame('从知识库条目抽取');
  const m=modal(`<h3>从知识库条目抽取实体关系</h3>
    <div class="pf-form"><label class="pf-field"><b>选择知识库</b><select class="pf-select" id="gx-lib">${libs.map(l=>`<option value="${esc(l.library_id)}">${esc(l.name)}（${l.docs||0} 文档）</option>`).join('')}</select></label>
      <label class="pf-field"><b>选择条目</b><select class="pf-select" id="gx-entry"><option value="">加载条目中…</option></select></label></div>
    <div id="gx-result" style="margin-top:10px"></div>
    <div class="pf-actions" style="justify-content:flex-end;margin-top:10px"><button class="btn" data-x>关闭</button><button class="btn primary" id="gx-run">抽取并入图</button></div>`,{wide:true});
  m.el.querySelector('[data-x]').onclick=m.close;
  const loadEntries=async()=>{
    const id=m.el.querySelector('#gx-lib').value; const sel=m.el.querySelector('#gx-entry');
    if(!id){ sel.innerHTML='<option value="">暂无知识库</option>'; return; }
    try{ const d=await get(`/knowledge/libraries/${id}/entries`);
      sel.innerHTML=d.items.map(e=>`<option value="${esc(e.entry_id)}">${esc(e.title)}</option>`).join('')||'<option value="">该库暂无条目</option>';
    }catch(e){ sel.innerHTML='<option value="">加载失败</option>'; }
  };
  m.el.querySelector('#gx-lib').onchange=loadEntries;
  await loadEntries();
  m.el.querySelector('#gx-run').onclick=async()=>{
    const eid=m.el.querySelector('#gx-entry').value;
    if(!eid){ toast('该库没有可抽取的条目，请先上传资料','warn'); return; }
    const out=m.el.querySelector('#gx-result'); out.innerHTML='<div class="pf-empty">抽取中…</div>';
    try{ const d=await post('/graph/extract',{entry_id:eid,doc_id:eid});
      out.innerHTML=`<div class="pf-row" style="flex-wrap:wrap">${chip('新增实体 '+d.nodes_added,'ok')}${chip('新增关系 '+d.edges_added,'info')}</div>`;
      toast(`抽取完成：实体 +${d.nodes_added}，关系 +${d.edges_added}`,'ok');
      if(onDone) onDone();
    }catch(e){ out.innerHTML='<div class="pf-empty">'+esc(e.message)+'</div>'; }
  };
}
