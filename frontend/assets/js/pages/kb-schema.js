/* v3.39 上帝文件拆分：自 knowledge.js 按行原样搬出，行为不变。
   子模块不反依赖页面；跨模块协同走 core 的 pageState / 事件总线。 */
import {get,post,patch,del,esc,chip,statusChip,toast,modal,confirmBox,state,fmtTime,API,parseTags,can} from '../core.js';
import {onEvent,onCleanup,activateTab,paginate,pagerHTML,bindPager,resetPager,pageState,emit} from '../core.js';
import {applyGates} from '../ui.js';
import {closeSame} from './kb-common.js';
import {loadGraph,highlightNodes,renderGraph,selectNode,paintGraphTable,showNodeDetail,
        runGraphQuery,runGraphRag,newNodeDialog,newEdgeDialog,graphUploadDialog,graphExtractDialog} from './kb-graph-ops.js';

/* ── v3.23 #65 Schema 管理对齐原型 ─────────────────────────────────
   原来是一整块裸 JSON textarea + 只读 chips，用户「和原型不一样」。
   原型是结构化类型行（色块 / key / 中文名 / 描述 / 关键词或边数 / 编辑），
   配「＋实体类型 / ＋关系类型 / 从配置文件重载 / 增量重抽」。
   JSON 源码保留为弹窗（高级用法不丢），但不再是主视图。 */
let _schema={schema_version:1,entities:[],relations:[]};
export async function loadSchema(root){
  const box=root.querySelector('#schema-entities'); if(!box) return;
  let d;
  try{ d=await get('/graph/schema'); }
  catch(e){ box.innerHTML='<div class="pf-empty">'+esc(e.message)+'</div>'; return; }
  _schema=d;
  const ver=root.querySelector('#schema-ver'); if(ver) ver.textContent='v'+(d.schema_version||1);
  const sub=root.querySelector('#schema-sub');
  if(sub) sub.textContent=`schema_version v${d.schema_version||1} · ${d.entities.length} 类实体 / ${d.relations.length} 类关系 · 更新 ${fmtTime(d.updated_at)}${d.updated_by?' · '+d.updated_by:''}`;
  const ec=root.querySelector('#schema-ent-count'); if(ec) ec.textContent=d.entities.length;
  const rc=root.querySelector('#schema-rel-count'); if(rc) rc.textContent=d.relations.length;
  /* 关系行右侧显示实际边数：让「类型定义」与「已建实例」对得上 */
  let rels=[]; try{ rels=(await get('/graph/relations')).items; }catch{}
  const gate=can('knowledge_approve')?'':'disabled';
  box.innerHTML=d.entities.map(t=>`<div class="kb-schema-row"><span class="sw" style="background:${esc(t.color||'#3b6fd4')}"></span>
    <span class="sk pf-mono">${esc(t.key)}</span><span class="sn">${esc(t.name||t.key)}</span>
    <span class="sd">${esc(t.description||'')}</span><span class="kw">${esc((t.keywords||[]).join(' · ')||'—')}</span>
    <button class="btn tiny" data-schema-edit="entity:${esc(t.key)}" ${gate}>编辑</button></div>`).join('')||'<div class="pf-empty">暂无实体类型</div>';
  const rbox=root.querySelector('#schema-relations');
  if(rbox) rbox.innerHTML=d.relations.map(r=>{
    const n=rels.filter(e=>e.relation===r.key).length;
    return `<div class="kb-schema-row"><span class="sw rel"></span><span class="sk pf-mono">${esc(r.key)}</span>
      <span class="sn">${esc(r.name||r.key)}</span><span class="sd">${esc(r.description||'')}</span>
      <span class="kw">${n} 条边</span>
      <button class="btn tiny" data-schema-edit="relation:${esc(r.key)}" ${gate}>编辑</button></div>`;
  }).join('')||'<div class="pf-empty">暂无关系类型</div>';
  root.querySelectorAll('[data-schema-edit]').forEach(b=>b.onclick=()=>{
    const [kind,key]=b.dataset.schemaEdit.split(':'); schemaTypeDialog(kind,key,root);
  });
  applyGates(root);
}
/* 类型编辑/新增弹窗（原型 gSchemaEdit 同口径）。保存即版本 +1。 */
export function schemaTypeDialog(kind,key,root){
  const isEnt=kind==='entity';
  const list=isEnt?_schema.entities:_schema.relations;
  const src=list.find(x=>x.key===key)||{};
  const editing=!!src.key;
  closeSame((editing?'编辑':'新增')+(isEnt?'实体类型':'关系类型'));
  const m=modal(`<h3>${editing?'编辑':'新增'}${isEnt?'实体类型':'关系类型'}</h3>
    <div class="pf-mini" style="margin-bottom:8px">schema_version v${_schema.schema_version||1} · 保存后版本 +1</div>
    <div class="pf-form">
      <label class="pf-field"><b>类型键${isEnt?'（英文）':''}</b><input class="pf-input" id="st-key" value="${esc(src.key||'')}" ${editing?'readonly':''} placeholder="${isEnt?'例如 thermal':'例如 触发'}"></label>
      <label class="pf-field"><b>中文名</b><input class="pf-input" id="st-name" value="${esc(src.name||'')}"></label>
      ${isEnt?`<label class="pf-field"><b>颜色</b><input class="pf-input" type="color" id="st-color" value="${esc(src.color||'#3b6fd4')}" style="height:32px;padding:2px"></label>`:''}
      <label class="pf-field" style="grid-column:1/-1"><b>描述</b><input class="pf-input" id="st-desc" value="${esc(src.description||'')}"></label>
      ${isEnt?`<label class="pf-field" style="grid-column:1/-1"><b>关键词（逗号分隔，参与规则抽取）</b><input class="pf-input" id="st-kw" value="${esc((src.keywords||[]).join('、'))}" placeholder="例如：热防护、气动加热"></label>`:''}
    </div>
    <div id="st-err" style="margin-top:8px"></div>
    <div class="pf-mini" style="margin-top:6px">${isEnt?'关键词会并入图谱规则抽取词表：新增类型后上传资料即可抽出该类实体。':'关系键用于新建关系与规则抽取，建议用简短中文动词（如 依赖 / 约束 / 顺序）。'}</div>
    <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button>${editing?'<button class="btn danger" id="st-del">删除类型</button>':''}<button class="btn primary" id="st-save">保存</button></div>`,{wide:true});
  const R=m.el;
  R.querySelector('[data-x]').onclick=m.close;
  const fail=(code,msg)=>{R.querySelector('#st-err').innerHTML=`<div class="pf-warn"><b>${code}</b> ${esc(msg)}</div>`;};
  R.querySelector('#st-save').onclick=async()=>{
    const k=R.querySelector('#st-key').value.trim(), name=R.querySelector('#st-name').value.trim();
    if(isEnt&&!/^[a-zA-Z][a-zA-Z0-9_]*$/.test(k)) return fail('SCHEMA_KEY_INVALID','类型键需以字母开头，仅含字母、数字、下划线。');
    if(!isEnt&&!k) return fail('SCHEMA_KEY_INVALID','关系键不能为空。');
    if(!name) return fail('SCHEMA_NAME_REQUIRED','中文名必填。');
    if(!editing&&list.some(x=>x.key===k)) return fail('SCHEMA_KEY_EXISTS','类型键已存在。');
    const obj={key:k,name,description:R.querySelector('#st-desc').value.trim()};
    if(isEnt){ obj.color=R.querySelector('#st-color').value;
      obj.keywords=R.querySelector('#st-kw').value.split(/[,，、]/).map(x=>x.trim()).filter(Boolean); }
    const next=list.slice(); const i=next.findIndex(x=>x.key===k);
    if(i>=0) next[i]=obj; else next.push(obj);
    const payload=isEnt?{entities:next}:{relations:next};
    try{ const r=await post('/graph/schema',payload); m.close();
      toast(`${editing?'已更新':'已新增'}${isEnt?'实体':'关系'}类型 ${name}（v${r.schema_version}）`,'ok');
      loadSchema(root);
      if(editing&&isEnt) schemaImpact(k,root);
    }catch(e){ fail('SAVE_FAILED',e.message); }
  };
  R.querySelector('#st-del')?.addEventListener('click',async()=>{
    if(!await confirmBox('删除类型',`将从 Schema 移除类型 <b>${esc(src.key)}</b>。<b>已入图的实体与关系不会被删除</b>，它们保留原 schema_version。`,'确认删除')) return;
    const next=list.filter(x=>x.key!==src.key);
    try{ const r=await post('/graph/schema',isEnt?{entities:next}:{relations:next});
      m.close(); toast('类型已删除（v'+r.schema_version+'）','ok'); loadSchema(root);
    }catch(e){ fail('DELETE_FAILED',e.message); }
  });
}
/* 类型定义变更后：统计受影响资料，给「增量重抽」入口（原型 gSchemaImpact 同口径） */
export async function schemaImpact(typeKey,root){
  const box=root.querySelector('#schema-impact'); if(!box) return;
  let ent=[]; try{ ent=(await get('/graph/entities')).items; }catch{ return; }
  const docs=[...new Set(ent.filter(n=>n.type===typeKey&&n.doc_id).map(n=>n.doc_id))];
  if(!docs.length){ box.innerHTML=''; return; }
  box.innerHTML=`<div class="pf-warn"><b>类型定义已变更：</b>${docs.length} 份资料需增量重抽；旧数据保留原 schema_version，不自动删除。
    <div class="pf-actions" style="margin-top:6px"><button class="btn tiny primary" id="schema-reextract">增量重抽 ${docs.length} 份</button><span class="pf-mini pf-mono">${esc(docs.slice(0,6).join(' · '))}</span></div></div>`;
  box.querySelector('#schema-reextract').onclick=async()=>{
    const b=box.querySelector('#schema-reextract'); b.disabled=true; b.textContent='重抽中…';
    let n=0,e=0;
    for(const doc of docs){
      /* 后端 /graph/extract 传 entry_id 时会自己取 summary，前端不必再查一次条目 */
      try{ const r=await post('/graph/extract',{entry_id:doc,doc_id:doc});
        n+=r.nodes_added||0; e+=r.edges_added||0;
      }catch{}
    }
    toast(`增量重抽完成：实体 +${n}，关系 +${e}`,'ok');
    box.innerHTML=''; loadSchema(root); loadInstances(root);
  };
}

/* Schema 管理页下半：已建实体与关系清单（分页 + 删除），
   证明「手工新建」与「规则抽取」落在同一张表、同一套查询口径。 */
export async function loadInstances(root){
  const box=root.querySelector('#gm-list'); if(!box) return;
  let ent=[],rel=[];
  try{ [ent,rel]=[(await get('/graph/entities')).items,(await get('/graph/relations')).items]; }
  catch(e){ box.innerHTML='<div class="pf-empty">'+esc(e.message)+'</div>'; return; }
  const cnt=root.querySelector('#gm-count'); if(cnt) cnt.innerHTML=chip('实体 '+ent.length)+chip('关系 '+rel.length,'info');
  const st=pageState('gm-data',{ent:[],rel:[]}); st.ent=ent; st.rel=rel;
  paintInstances(root);
}
export function paintInstances(root){
  const box=root.querySelector('#gm-list'); if(!box) return;
  const st=pageState('gm-data',{ent:[],rel:[]});
  const byId={}; st.ent.forEach(n=>byId[n.node_id]=n.label);
  const pe=paginate(st.ent,'gm-ent',8), pr=paginate(st.rel,'gm-rel',8);
  box.innerHTML=`<div class="pf-split">
    <section><div class="pf-mini" style="margin-bottom:4px"><b>实体</b>（source=manual 为手工新建）</div>
      <table class="pf-tbl"><thead><tr><th>名称</th><th>类型</th><th>来源</th><th>操作</th></tr></thead><tbody>${pe.pageItems.map(n=>`<tr><td><b>${esc(n.label)}</b></td><td>${esc(n.type)}</td><td class="pf-mini">${esc((n.properties||{}).source||'rule-extract')}</td><td class="pf-row" style="gap:4px"><button class="btn tiny" data-gm-locate="${esc(n.node_id)}">定位</button>${can('knowledge_write')?`<button class="btn tiny" data-gm-del-n="${esc(n.node_id)}">删除</button>`:''}</td></tr>`).join('')||'<tr><td colspan="4"><div class="pf-empty">暂无实体</div></td></tr>'}</tbody></table>${pagerHTML(pe,'gm-ent')}</section>
    <section><div class="pf-mini" style="margin-bottom:4px"><b>关系</b></div>
      <table class="pf-tbl"><thead><tr><th>起点</th><th>关系</th><th>终点</th><th>操作</th></tr></thead><tbody>${pr.pageItems.map(e=>`<tr><td>${esc(byId[e.source_id]||e.source_id)}</td><td>${chip(e.relation,'info')}</td><td>${esc(byId[e.target_id]||e.target_id)}</td><td>${can('knowledge_write')?`<button class="btn tiny" data-gm-del-e="${esc(e.edge_id)}">删除</button>`:''}</td></tr>`).join('')||'<tr><td colspan="4"><div class="pf-empty">暂无关系</div></td></tr>'}</tbody></table>${pagerHTML(pr,'gm-rel')}</section></div>`;
  /* 「定位」：跳到图谱页签并高亮该实体及其全部关系（原型 gm 表同口径） */
  box.querySelectorAll('[data-gm-locate]').forEach(b=>b.onclick=async()=>{
    const id=b.dataset.gmLocate;
    /* 走框架同一套切换：activateTab + replaceState（保住 URL 上下文），
       再 await loadGraph 保证数据到位后才高亮，否则 _graph.ent 还是空的。 */
    activateTab(root,'graph');
    const live=new URLSearchParams(location.hash.split('?')[1]||''); live.set('tab','graph');
    history.replaceState(null,'','#/knowledge?'+live.toString());
    await loadGraph(root);
    highlightNodes([id]); renderGraph(root); showNodeDetail(root,id);
  });
  box.querySelectorAll('[data-gm-del-n]').forEach(b=>b.onclick=async()=>{
    if(!await confirmBox('删除实体','将同时删除与该实体相连的<b>全部关系</b>（避免悬空边）。')) return;
    try{ const d=await del('/graph/nodes/'+encodeURIComponent(b.dataset.gmDelN)); toast(`已删除实体，级联清理 ${d.deleted_edges} 条关系`,'ok'); loadInstances(root); loadGraph(root); }catch(e){ toast(esc(e.message),'err'); }
  });
  box.querySelectorAll('[data-gm-del-e]').forEach(b=>b.onclick=async()=>{
    if(!await confirmBox('删除关系','仅删除这条关系，两端实体保留。')) return;
    try{ await del('/graph/edges/'+encodeURIComponent(b.dataset.gmDelE)); toast('已删除关系','ok'); loadInstances(root); loadGraph(root); }catch(e){ toast(esc(e.message),'err'); }
  });
  bindPager(box,'gm-ent',()=>paintInstances(root));
  bindPager(box,'gm-rel',()=>paintInstances(root));
}

/* JSON 源码弹窗：原 knowledge.js mount 内联处理器（L255-268）搬入。
   函数体逐字保留原缩进——模板字符串内的空白是 DOM 的一部分，不可重排。 */
export function openSchemaJSON(root){
      closeSame('Schema JSON');
      const m=modal(`<h3>Schema JSON 源码</h3>
        <div class="pf-mini" style="margin-bottom:6px">高级用法：直接编辑完整定义。常规增改请用上方「＋实体类型 / ＋关系类型 / 编辑」。</div>
        <textarea class="pf-textarea" id="schema-json" rows="18" style="font-family:var(--mono);font-size:11px">${esc(JSON.stringify(_schema,null,2))}</textarea>
        <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>关闭</button><button class="btn primary" id="schema-save">保存并版本+1</button></div>`,{wide:true});
      m.el.querySelector('[data-x]').onclick=m.close;
      m.el.querySelector('#schema-save').onclick=async()=>{
        try{ const payload=JSON.parse(m.el.querySelector('#schema-json').value);
          const r=await post('/graph/schema',payload); m.close();
          toast('Schema 已保存，版本 v'+r.schema_version,'ok'); loadSchema(root);
        }catch(e){ toast('保存失败：'+esc(e.message),'err'); }
      };
}
