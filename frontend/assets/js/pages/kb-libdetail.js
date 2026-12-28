/* v3.39 上帝文件拆分：自 knowledge.js 按行原样搬出，行为不变。
   子模块不反依赖页面；跨模块协同走 core 的 pageState / 事件总线。 */
import {get,post,patch,del,esc,chip,statusChip,toast,modal,confirmBox,state,fmtTime,API,parseTags,can} from '../core.js';
import {onEvent,onCleanup,activateTab,paginate,pagerHTML,bindPager,resetPager,pageState,emit} from '../core.js';
import {tagChips} from '../taxonomy.js';
import {scopeChip} from './kb-common.js';

/* ── v3.21 知识库详情弹窗 ────────────────────────────────────────
   用户口径：「点击某一个知识库它才会弹出详细的里面的条目」，
   卡片内还要能直接「上传文件」，问答测试也一并进弹窗。
   三个页签：条目 / 上传并向量化 / 问答测试。条目沿用既有分页（10 条/页）。

   解耦：上传仍走 uploadWithProgress()（一行没改，只是 root 换成弹窗元素），
   条目仍走 paintEntries()，问答仍走 /knowledge/qa 与 /vector/query。
   页面只是把「常驻区块」换成「弹窗容器」，业务逻辑零改动。 */
export async function openLibDetail(libId,tab){
  const libs=pageState('kb-libs-all',{items:[]}).items||[];
  const lib=libs.find(x=>x.library_id===libId)||{library_id:libId,name:libId};
  let items=[];
  try{ items=(await get(`/knowledge/libraries/${libId}/entries`)).items; }catch(e){ toast('条目加载失败：'+esc(e.message),'err'); }
  pageState('kb-entries-data',{items:[]}).items=items; resetPager('kb-entries');
  /* 幂等：平台 modal() 是 append 式可堆叠（confirmBox 依赖堆叠），重复点开会叠出多个同名弹窗。
     清理必须放在所有 await 之后、紧邻 modal()，否则连点时会在「还没有弹窗」时各自清理一遍，
     await 返回后照样叠 N 个（v3.20 踩过这个坑）。 */
  document.querySelectorAll('#modals .pf-overlay').forEach(w=>{
    const h=w.querySelector('h3'); if(h&&h.textContent.indexOf('知识库详情')===0) w.remove();
  });
  const tb=t=>`<div class="pf-tab ${tab===t?'active':''}" data-ld-tab="${t}">${{entries:'条目',upload:'上传并向量化',qa:'问答测试'}[t]}</div>`;
  const m=modal(`<h3>知识库详情 · ${esc(lib.name)}</h3>
    <div class="pf-row" style="flex-wrap:wrap;margin:6px 0">${scopeChip(lib.scope)}${chip((lib.docs||0)+' 文档')}${chip((lib.vectors||0)+' 向量','info')}${chip(lib.mode==='direct'?'大模型直读':'向量化','ok')}${chip((lib.embed_model||'local-bge')==='local-bge'?'本地 bge':lib.embed_model)}<span class="pf-mini pf-mono">${esc(libId)}</span></div>
    <div class="pf-mini" style="margin-bottom:6px">${esc(lib.description||'')}</div>
    <div class="pf-row" style="flex-wrap:wrap;gap:3px;margin-bottom:8px">${tagChips(lib.facet_tags)}</div>
    <div class="pf-tabs" style="margin-bottom:10px">${tb('entries')}${tb('upload')}${tb('qa')}</div>
    <div data-ld-pane="entries" style="display:${tab==='entries'?'block':'none'}">
      <div class="pf-row" style="margin-bottom:8px"><input class="pf-input" id="lib-search" placeholder="搜索标题/摘要/标签" style="flex:1"><button class="btn tiny" id="lib-do-search">搜索</button><span class="pf-mini" id="ld-count">${items.length} 条</span></div>
      <div id="entry-list" style="max-height:46vh;overflow:auto"></div>
    </div>
    <div data-ld-pane="upload" style="display:${tab==='upload'?'block':'none'}">
      <div class="pf-upload"><b>上传并向量化</b><div class="pf-mini">支持 TXT/MD/PDF/DOCX；分块 512/768/1024 tokens；写入 Milvus Lite 与 FTS5，并自动抽取图谱实体关系</div>
        <div class="pf-row" style="justify-content:center;margin-top:8px"><input type="file" id="lib-file" class="pf-input" style="max-width:280px"><select class="pf-select" id="lib-chunk" style="max-width:130px"><option>512</option><option>768</option><option>1024</option></select>${can('knowledge_write')?'<button class="btn small primary" id="lib-upload">上传</button>':''}</div>
        <div id="ingest-steps" class="pf-row" style="justify-content:center;flex-wrap:wrap;gap:4px;margin-top:8px">${[['uploaded','1 上传'],['parsed','2 解析'],['chunked','3 分块'],['vectorized','4 向量化'],['ready','5 就绪'],['graph','6 图谱抽取']].map(s=>`<span class="pf-pill" data-st="${s[0]}">${s[1]}</span>`).join('')}</div>
        <div class="pf-progress" style="margin-top:8px"><i id="ingest-bar" style="width:0%"></i></div>
        <div class="pf-between" style="margin-top:5px"><span id="ingest-status" class="pf-mini">等待上传</span><span class="pf-mini pf-mono" id="ingest-pct">0%</span></div></div>
      <div class="pf-mini" style="margin-top:8px">上传完成后「条目」页签会自动刷新；六步进度保留终态，不会被重置。</div>
    </div>
    <div data-ld-pane="qa" style="display:${tab==='qa'?'block':'none'}">
      <div class="pf-row"><input class="pf-input" id="vq" placeholder="测试问答：如“自由边不为 0 怎么处理”（Enter 提问）" style="flex:1"><button class="btn small primary" id="qa-run">问答</button><button class="btn small" id="vq-run">仅检索</button></div>
      <div class="pf-mini" style="margin-top:4px">问答 = 检索本库片段 + 大模型依据片段作答并标注来源；仅检索 = 调试检索质量（FTS5 + 向量 RRF）。</div>
      <div id="vq-result" style="margin-top:8px;max-height:44vh;overflow:auto"></div>
    </div>
    <div class="pf-actions" style="justify-content:flex-end;margin-top:12px"><button class="btn" data-x>关闭</button></div>`,{wide:true});
  const R=m.el; // 弹窗内所有查询都以弹窗为 root，与页面 DOM 完全隔离
  R.querySelectorAll('[data-ld-tab]').forEach(t=>t.onclick=()=>{
    const k=t.dataset.ldTab;
    R.querySelectorAll('[data-ld-tab]').forEach(x=>x.classList.toggle('active',x.dataset.ldTab===k));
    R.querySelectorAll('[data-ld-pane]').forEach(p=>p.style.display=p.dataset.ldPane===k?'block':'none');
  });
  R.querySelector('[data-x]').onclick=m.close;
  paintEntries(R);
  R.querySelector('#lib-do-search').onclick=async()=>{
    const s=R.querySelector('#lib-search').value;
    try{ const d=await get(`/knowledge/libraries/${libId}/entries?search=${encodeURIComponent(s)}`);
      pageState('kb-entries-data',{items:[]}).items=d.items; resetPager('kb-entries'); paintEntries(R);
      const c=R.querySelector('#ld-count'); if(c) c.textContent=d.items.length+' 条';
    }catch(e){ toast(esc(e.message),'err'); }
  };
  R.querySelector('#lib-search').onkeydown=e=>{ if(e.key==='Enter'&&!e.isComposing){e.preventDefault();R.querySelector('#lib-do-search').click();} };
  R.querySelector('#lib-upload')?.addEventListener('click',()=>uploadWithProgress(R,libId));
  R.querySelector('#vq-run').onclick=async()=>{
    const q=R.querySelector('#vq').value; const out=R.querySelector('#vq-result'); out.innerHTML='<div class="pf-empty">检索中…</div>';
    try{ const d=await post('/vector/query',{library_ids:[libId],query:q,top_k:5});
      out.innerHTML=`<div class="pf-row" style="flex-wrap:wrap">${chip('RRF k='+d.rrf_k)}${chip('FTS '+d.channels.fts,'info')}${chip('向量 '+d.channels.vector,'ok')}${d.degraded.length?chip('降级 '+d.degraded.join(','),'warn'):''}</div>${d.items.map((x,i)=>`<div class="pf-sec" style="margin-top:8px;padding:10px"><b>[${i+1}] 片段 ${x.chunk_id}</b> ${chip('score '+x.score,'info')}<div class="pf-sub" style="margin-top:4px">${esc(x.text.slice(0,320))}</div></div>`).join('')||'<div class="pf-empty">无命中</div>'}`;
    }catch(e){ out.innerHTML=esc(e.message); }
  };
  const runQA=async()=>{
    const q=R.querySelector('#vq').value.trim(); if(!q) return;
    const out=R.querySelector('#vq-result'); out.innerHTML='<div class="pf-empty">检索并生成回答中…</div>';
    try{ const d=await post('/knowledge/qa',{library_ids:[libId],query:q,top_k:6});
      const llmDown=!!(d.llm_error||(d.degraded||[]).includes('llm_unavailable'));
      const badge=d.model?chip(d.model,'info'):(llmDown?chip('仅检索（LLM 调用失败）','warn'):chip('未命中文档','gray'));
      const errNote=llmDown&&d.llm_error?`<div class="pf-mini" style="margin-top:6px;color:var(--danger,#b42318)">LLM 报错详情：${esc(d.llm_error)}</div>`:'';
      out.innerHTML=`<div class="pf-sec" style="padding:12px;background:var(--panel,#f8fbff)"><div class="pf-between"><b>回答</b>${badge}</div>
        <div class="pf-sub" style="margin-top:6px;white-space:pre-wrap">${esc(d.answer)}</div>${errNote}</div>
        ${d.sources.length?`<div class="pf-mini" style="margin-top:8px">来源：</div>`+d.sources.map((s,i)=>`<div class="pf-src">[${i+1}] <b>${esc(s.library_name)}</b>${s.domain?'（'+esc(s.domain)+'）':''} · 相似 ${s.score} · ${esc(s.text.slice(0,120))}</div>`).join(''):'<div class="pf-mini" style="margin-top:6px">无检索命中</div>'}`;
    }catch(e){ out.innerHTML=esc(e.message); }
  };
  R.querySelector('#qa-run').onclick=runQA;
  R.querySelector('#vq').onkeydown=e=>{ if(e.key==='Enter'&&!e.isComposing){e.preventDefault();runQA();} };
}

/* ── #38 上传解析进度 ─────────────────────────────────────────────
   走 /files/stream（NDJSON）：后端边入库边吐进度，前端逐帧点亮六步。
   老 /files 端点保留，这里只是换了个调用方式，入库逻辑一行没改。 */
const INGEST_STEPS=['uploaded','parsed','chunked','vectorized','ready','graph'];
const INGEST_TEXT={uploaded:'已上传，准备解析…',parsed:'文本解析完成，正在分块…',
  chunked:'分块完成，写入 FTS5，开始向量化…',vectorized:'向量化中（写入 Milvus Lite）…',
  ready:'入库就绪，正在抽取图谱实体关系…',graph:'图谱抽取完成',done:'全部完成'};

export function paintIngest(root,step,percent,note){
  /* done 不在六步清单里，indexOf 会返回 -1 —— 那样 k<i / k===i 全不成立，
     刚点亮的六步会在「完成」这一帧被整体清空。这里把 done 视为「全部完成」。 */
  const i=step==='done'?INGEST_STEPS.length:INGEST_STEPS.indexOf(step);
  root.querySelectorAll('#ingest-steps [data-st]').forEach((el,k)=>{
    el.className='pf-pill '+(step==='error'?'bad':k<i?'ok':k===i?'info':'');
  });
  const bar=root.querySelector('#ingest-bar'); if(bar) bar.style.width=Math.max(0,Math.min(100,percent||0))+'%';
  const pctEl=root.querySelector('#ingest-pct'); if(pctEl) pctEl.textContent=(percent||0)+'%';
  const st=root.querySelector('#ingest-status');
  if(st) st.innerHTML=note||(step==='error'?'<span class="pf-pill bad">失败</span>':'<span class="pf-pill info">'+esc(INGEST_TEXT[step]||step)+'</span>');
}

export async function uploadWithProgress(root,libId){
  const f=root.querySelector('#lib-file').files[0]; if(!f){toast('请选择文件','err');return;}
  if(!libId){toast('请先选择或新建知识库','err');return;}
  const btn=root.querySelector('#lib-upload'); if(btn) btn.disabled=true;
  const fd=new FormData(); fd.append('file',f); fd.append('scope','全平台'); fd.append('chunk_size',root.querySelector('#lib-chunk').value);
  paintIngest(root,'uploaded',2,'<span class="pf-pill info">上传中… '+esc(f.name)+'</span>');
  let result=null,failed='';
  try{
    const r=await fetch(API+`/knowledge/libraries/${libId}/files/stream`,{method:'POST',body:fd,credentials:'same-origin'});
    if(!r.ok||!r.body){ // 兜底：不支持流式读取时退回老端点
      const d=await r.json().catch(()=>({}));
      throw new Error((d.error||{}).message||('上传失败 HTTP '+r.status));
    }
    const reader=r.body.getReader(), dec=new TextDecoder(); let buf='';
    for(;;){
      const {done,value}=await reader.read(); if(done) break;
      buf+=dec.decode(value,{stream:true});
      const lines=buf.split('\n'); buf=lines.pop();
      for(const ln of lines){ if(!ln.trim()) continue;
        let d; try{ d=JSON.parse(ln); }catch{ continue; }
        if(d.step==='error'){ failed=d.error||'入库失败'; paintIngest(root,'error',0,'<span class="pf-pill bad">失败</span> '+esc(failed)); continue; }
        if(d.step==='done'){ result=d.result; continue; }
        paintIngest(root,d.step,d.percent);
      }
    }
  }catch(e){ failed=e.message; paintIngest(root,'error',0,'<span class="pf-pill bad">失败</span> '+esc(failed)); }
  if(btn) btn.disabled=false;
  if(failed){ toast('入库失败：'+esc(failed),'err'); return; }
  if(result){
    const summary=`<span class="pf-pill ok">完成</span> 分块 ${result.chunks} · 向量 ${result.vectors}`
      +` · 图谱 +${(result.graph||{}).nodes_added||0} 节点/${(result.graph||{}).edges_added||0} 关系`
      +(result.degraded?' · 向量通道降级（已写 FTS）':'')
      +((result.auto_tags||[]).length?' · 自动归类 '+result.auto_tags.length+' 项':'');
    paintIngest(root,'done',100,summary);
    toast('已入库：'+esc(f.name),'ok');
    /* 只刷新条目列表，不整页 reload —— 整页刷新会把刚点亮的六步进度重置回
       「等待上传 0%」，用户根本看不到解析结果。进度面板保留终态。 */
    try{
      const d=await get(`/knowledge/libraries/${libId}/entries`);
      pageState('kb-entries-data',{items:[]}).items=d.items; resetPager('kb-entries');
      paintEntries(root);
      const c=root.querySelector('#ld-count'); if(c) c.textContent=d.items.length+' 条';
      /* v3.21 弹窗内上传后同步库卡片计数：只更新内存对象，然后**派发事件**让页面
         自己用它自己的 paintLibs 重绘（闭包与按钮绑定都在页面里，这里不碰 DOM）。
         不整页 reload —— 那会连带关掉弹窗、把六步进度重置回 0%。 */
      const libs=pageState('kb-libs-all',{items:[]}).items||[];
      const lib=libs.find(x=>x.library_id===libId);
      if(lib){ lib.docs=d.items.length; lib.vectors=(lib.vectors||0)+(result.vectors||0); }
      emit('kb-lib-stats-changed',{library_id:libId});
    }catch{}
    const fi=root.querySelector('#lib-file'); if(fi) fi.value='';
  }
}

/* v3.19 分页：条目数据源存 pageState，初始/搜索/上传完成三条路径统一走 paintEntries，
   翻页只重绘表格不重发请求；数据源变化时 resetPager 回第 1 页。 */
export function entryTable(items){
  return `<table class="pf-tbl"><thead><tr><th>条目</th><th>scope</th><th>标签</th><th>操作</th></tr></thead><tbody>${items.map(e=>`<tr><td><b>${esc(e.title)}</b><div class="pf-mini">${esc((e.summary||'').slice(0,140))}</div></td><td>${scopeChip(e.scope)}</td><td>${parseTags(e.tags).map(t=>`<span class="pf-tag">${esc(t)}</span>`).join('')}</td><td><div class="pf-row" style="gap:4px"><button class="btn tiny" data-demote="${e.entry_id}">降级为记忆</button>${can('knowledge_write')?`<button class="btn tiny danger" data-del-entry="${e.entry_id}" data-lib="${e.library_id||''}">删除</button>`:''}</div></td></tr>`).join('')||'<tr><td colspan="4"><div class="pf-empty">暂无条目</div></td></tr>'}</tbody></table>`;
}
export function paintEntries(root){
  const st=pageState('kb-entries-data',{items:[]});
  const box=root.querySelector('#entry-list'); if(!box) return;
  const p=paginate(st.items,'kb-entries',10);
  box.innerHTML=entryTable(p.pageItems)+pagerHTML(p,'kb-entries');
  bindEntries(root);
  bindPager(box,'kb-entries',()=>paintEntries(root));
}
export function bindEntries(root){
  root.querySelectorAll('[data-demote]').forEach(b=>b.onclick=async()=>{ if(!await confirmBox('降级为记忆','将在 06 记忆创建待审经验；批准后才从知识库移除源条目。')) return; try{ const d=await post(`/knowledge/entries/${b.dataset.demote}/demote`,{}); toast('已创建记忆待审：'+d.uid,'ok'); }catch(e){ if(e.code==='DUPLICATE_FOUND'){ if(await confirmBox('发现相似记忆',esc((e.detail&&Object.keys(e.detail).length)?JSON.stringify(e.detail):'检测到标题或摘要相似；确认后将强制创建，并保留原条目。'),'仍然降级')){ await post(`/knowledge/entries/${b.dataset.demote}/demote`,{force:true}); toast('已强制创建待审','ok'); } } else toast(esc(e.message),'err'); } });
  root.querySelectorAll('[data-del-entry]').forEach(b=>b.onclick=async()=>{
    if(!await confirmBox('删除知识条目','将同时清理该条目关联的分块、FTS 索引、Milvus 向量与源文件，此操作不可撤销。','确认删除')) return;
    try{
      const eid=b.dataset.delEntry, lid=b.dataset.lib;
      const r=await del(`/knowledge/entries/${eid}`);
      const st=pageState('kb-entries-data',{items:[]});
      st.items=(st.items||[]).filter(x=>x.entry_id!==eid);
      paintEntries(root);
      const c=root.querySelector('#ld-count'); if(c) c.textContent=st.items.length+' 条';
      if(lid){
        const libs=pageState('kb-libs-all',{items:[]}).items||[];
        const lib=libs.find(x=>x.library_id===lid);
        if(lib){ lib.docs=st.items.length; lib.vectors=Math.max(0,(lib.vectors||0)-(r.deleted_chunks||0)); }
        emit('kb-lib-stats-changed',{library_id:lid});
      }
      toast('已删除条目','ok');
    }catch(e){ toast(esc(e.message),'err'); }
  });
}
