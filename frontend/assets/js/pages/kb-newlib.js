/* v3.39 上帝文件拆分：自 knowledge.js 按行原样搬出，行为不变。
   子模块不反依赖页面；跨模块协同走 core 的 pageState / 事件总线。 */
import {get,post,patch,del,esc,chip,statusChip,toast,modal,confirmBox,state,fmtTime,API,parseTags,can} from '../core.js';
import {onEvent,onCleanup,activateTab,paginate,pagerHTML,bindPager,resetPager,pageState,emit} from '../core.js';
import {mountPicker,tagChips,openEntityTags} from '../taxonomy.js';
import {closeSame} from './kb-common.js';

/* ── v3.23 #65 新建知识库弹窗：对齐原型 05 页 openLibModal ────────────
   用户口径：「新建知识库原型里都是在那个…和原型也不一致，你应该把它设计的和他一样」。
   原型是「先选入库方式（两张大卡二选一）→ 再填名称分类 → 展开对应配置面板」，
   平台原来只是一个 mode 下拉 + 常显的 folder 输入框，观感与字段都差很多。
   这里补齐：模式大卡、颜色、分块策略/大小/重叠、向量库、直读存放位置 + 浏览。
   **这些字段真实落库并生效**（后端 knowledge_library 新增 5 列，
   ingest.chunk_text 按库级策略切块），不是摆设。 */
const LIB_COLORS=[['#0d7d84','青'],['#1f5fbf','蓝'],['#b4690e','琥珀'],['#7048b6','紫'],['#2f9e44','绿'],['#d64545','红']];
const DIR_HINTS={
  local:['D:\\knowledge\\missile-engine','E:\\气动\\智能平台\\data\\knowledge','D:\\资料\\网格规范'],
  server:['\\\\cfd-fs01\\knowledge\\missile-engine','\\\\cfd-fs01\\knowledge\\gridstar-manual','/mnt/cfd-knowledge/missile'],
};
export async function newLibDialog(){
  // 向量模型 + Reranker + 推荐搭配
  let embedModels=[],rerankModels=[],presets=[],strategies=[];
  try{ embedModels=(await get('/llm/models?kind=embedding')).items; }catch{}
  try{ rerankModels=(await get('/llm/models?kind=reranker')).items; }catch{}
  try{ const p=await get('/knowledge/presets'); presets=p.presets||[]; strategies=p.strategies||[]; }catch{}
  closeSame('新建知识库');
  const m=modal(`<h3>新建知识库</h3>
    <div class="pf-mini" style="margin-bottom:8px">先选择入库方式，再填写名称与分类。两种方式在列表与详情中分别标记为「向量化」和「大模型直读」。</div>
    <div class="kb-choice" id="nl-mode-pick">
      <button class="kb-ch on" type="button" data-mode="vector"><span class="pick"></span>
        <div class="t">向量化模式</div><div class="d">选择 Embedding 模型，把文件分块后嵌入向量库；适合已有向量模型的团队。</div></button>
      <button class="kb-ch" type="button" data-mode="direct"><span class="pick"></span>
        <div class="t">大模型直读（免向量）</div><div class="d">不做嵌入、不建向量索引；指定文件夹，由大模型直接读取文件内容问答。</div></button>
    </div>
    <div class="pf-form" style="margin-top:12px">
      <label class="pf-field"><b>名称（必填）</b><input class="pf-input" id="nl-name" placeholder="如：Ma8 高超声速案例库"></label>
      <label class="pf-field"><b>描述</b><input class="pf-input" id="nl-desc" placeholder="这个库收什么资料"></label>
      <label class="pf-field"><b>可见范围</b><select class="pf-select" id="nl-scope"><option>全平台</option><option>团队</option><option>项目</option><option>个人</option></select></label>
      <label class="pf-field"><b>颜色</b><select class="pf-select" id="nl-color">${LIB_COLORS.map(c=>`<option value="${c[0]}">${c[1]}</option>`).join('')}</select></label>
    </div>
    <div id="nl-tax" style="margin-top:10px"></div>
    <div class="kb-mode-panel" data-panel="vector">
      <div class="mp-head"><b>向量化配置</b><span class="pf-pill ok">向量模型嵌入向量库</span></div>
      ${presets.length?`<div style="margin-bottom:10px"><b style="font-size:12px">推荐搭配</b><span class="pf-mini" style="margin-left:6px">点击自动填充下方配置</span>
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:6px" id="nl-presets">${presets.map(p=>`<button type="button" class="btn small ghost" data-preset="${p.id}" style="text-align:left;max-width:260px">
          <b style="font-size:12px">${esc(p.name)}</b><br><span class="pf-mini">${esc(p.desc).slice(0,50)}…</span>
          ${(p.tags||[]).map(t=>`<span class="pf-pill ok" style="font-size:10px;margin-left:3px">${esc(t)}</span>`).join('')}
        </button>`).join('')}</div></div>`:''}
      <div class="pf-form">
        <label class="pf-field" style="grid-column:1/-1"><b>向量（Embedding）模型</b><select class="pf-select" id="nl-embed"><option value="local-bge">本地 bge-small-zh（512 维）</option>${embedModels.map(x=>`<option value="${esc(x.model_id)}">${esc(x.label||x.api_model)}${x.dimension?'（'+x.dimension+' 维）':'（维度待探测）'}</option>`).join('')}</select></label>
        <label class="pf-field"><b>检索策略</b><select class="pf-select" id="nl-retrieve">${strategies.map(s=>`<option value="${s.id}">${esc(s.name)}</option>`).join('')||'<option value="hybrid_rrf">混合检索（FTS + 向量 RRF）</option><option value="vector_only">纯向量检索</option><option value="fts_only">纯全文检索</option><option value="hybrid_rerank">混合 + Reranker 精排</option>'}</select></label>
        <label class="pf-field"><b>Reranker 模型（精排，可选）</b><select class="pf-select" id="nl-rerank"><option value="">不使用</option>${rerankModels.map(x=>`<option value="${esc(x.model_id)}">${esc(x.label||x.api_model)}</option>`).join('')}</select></label>
        <label class="pf-field"><b>分块策略</b><select class="pf-select" id="nl-strategy"><option value="semantic">语义分块（推荐）</option><option value="paragraph">按段落</option><option value="fixed">固定长度</option></select></label>
        <label class="pf-field"><b>分块大小（tokens）</b><input class="pf-input" type="number" id="nl-size" value="512" min="64" max="4096" step="64"></label>
        <label class="pf-field"><b>重叠长度（tokens）</b><input class="pf-input" type="number" id="nl-overlap" value="64" min="0" max="2048" step="8"></label>
        <label class="pf-field"><b>向量库</b><select class="pf-select" id="nl-vstore"><option>Milvus Lite（本地）</option><option>FAISS（本地）</option><option>Chroma（本地）</option></select></label>
      </div>
      <div class="pf-mini" style="margin-top:6px" id="nl-chunk-hint">默认分块 512 / 重叠 64；重叠不得超过分块大小的一半。上传后按「上传 → 解析 → 分块 → 向量化 → 就绪 → 图谱抽取」六步推进。</div>
      <div class="pf-mini" style="margin-top:4px" id="nl-strategy-hint"></div>
      <div class="pf-warn" style="margin-top:8px"><b>建库后不可更换向量模型</b>：不同模型的向量空间不兼容（维度/语义不一致），已有向量的库换模型会导致检索失效；需要换模型时请新建库并迁移。Reranker 可随时更换（不影响已有向量）。</div>
    </div>
    <div class="kb-mode-panel" data-panel="direct" hidden>
      <div class="mp-head"><b>大模型直读配置</b><span class="pf-pill warn">免向量</span></div>
      <div class="pf-form">
        <label class="pf-field"><b>存放位置</b><select class="pf-select" id="nl-storage"><option value="local">本地文件夹</option><option value="server">服务器文件夹</option></select></label>
        <label class="pf-field" style="grid-column:span 2"><b>文件夹路径（必填）</b>
          <div class="pf-row"><input class="pf-input" id="nl-folder" placeholder="例如：D:\\knowledge\\missile-engine" style="flex:1"><button class="btn small" type="button" id="nl-browse">浏览…</button></div></label>
      </div>
      <div id="nl-dirs" class="kb-dirs" hidden></div>
      <div class="pf-warn" style="margin-top:8px">该模式<b>不做嵌入、不建向量索引</b>；检索方式为<b>大模型直接读取文件内容</b>。文件保留在所选文件夹，知识库只登记路径与文档清单。</div>
    </div>
    <div class="pf-mini" style="margin-top:8px">分类为全平台共用：这里勾选的分类，记忆/MCP/Skill/智能体的表单也能立刻选到。远程向量模型在「工具与服务 → 大模型」配置。</div>
    <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>创建知识库（向量化）</button></div>`,{wide:true});
  const R=m.el;
  let mode='vector';
  const applyMode=v=>{
    mode=v;
    R.querySelectorAll('#nl-mode-pick .kb-ch').forEach(b=>b.classList.toggle('on',b.dataset.mode===v));
    R.querySelectorAll('.kb-mode-panel').forEach(p=>p.hidden=p.dataset.panel!==v);
    R.querySelector('[data-ok]').textContent=v==='vector'?'创建知识库（向量化）':'创建知识库（大模型直读）';
  };
  R.querySelectorAll('#nl-mode-pick .kb-ch').forEach(b=>b.onclick=()=>applyMode(b.dataset.mode));
  /* 分块参数即时校验提示（与原型 chunk-hint 同口径） */
  const hint=()=>{
    const sz=Number(R.querySelector('#nl-size').value)||0, ov=Number(R.querySelector('#nl-overlap').value)||0;
    const el=R.querySelector('#nl-chunk-hint');
    el.innerHTML=(sz>=64&&sz<=4096&&ov>=0&&ov<=sz/2)
      ? `分块 <b>${sz}</b> / 重叠 <b>${ov}</b> tokens；上传后按六步推进。`
      : `<span style="color:#c0392b">参数不合法：分块需 64–4096，重叠需 0–${Math.floor(sz/2)}（不超过分块一半）。</span>`;
  };
  R.querySelector('#nl-size').oninput=hint; R.querySelector('#nl-overlap').oninput=hint;
  /* 推荐搭配点击 → 自动填充 */
  R.querySelectorAll('[data-preset]').forEach(b=>b.onclick=()=>{
    const p=presets.find(x=>x.id===b.dataset.preset); if(!p) return;
    R.querySelectorAll('[data-preset]').forEach(x=>x.classList.toggle('primary',x===b));
    if(p.embed_model) R.querySelector('#nl-embed').value=p.embed_model;
    if(p.retrieve_strategy) R.querySelector('#nl-retrieve').value=p.retrieve_strategy;
    R.querySelector('#nl-rerank').value=p.rerank_model||'';
    if(p.chunk_size) R.querySelector('#nl-size').value=p.chunk_size;
    if(p.chunk_overlap!=null) R.querySelector('#nl-overlap').value=p.chunk_overlap;
    if(p.chunk_strategy) R.querySelector('#nl-strategy').value=p.chunk_strategy;
    hint(); strategyHint();
  });
  /* 检索策略说明 */
  const strategyHint=()=>{
    const v=R.querySelector('#nl-retrieve').value;
    const s=strategies.find(x=>x.id===v);
    const el=R.querySelector('#nl-strategy-hint');
    el.innerHTML=s?`<b>${esc(s.name)}</b>：${esc(s.desc)}`:'';
    // 选精排时自动提示需要 reranker
    const rr=R.querySelector('#nl-rerank');
    if(v==='hybrid_rerank'&&!rr.value&&rerankModels.length) rr.value=rerankModels[0].model_id;
  };
  R.querySelector('#nl-retrieve').onchange=strategyHint;
  strategyHint();
  /* 浏览…：真实环境由系统对话框返回绝对路径，内网 Web 端拿不到本地路径，
     这里给出候选目录清单（与原型同口径，明确标注为候选而非系统对话框）。 */
  const dirs=R.querySelector('#nl-dirs');
  R.querySelector('#nl-browse').onclick=()=>{
    const st=R.querySelector('#nl-storage').value;
    dirs.hidden=false;
    dirs.innerHTML=`<div class="dh-title">选择${st==='server'?'服务器':'本地'}文件夹（候选路径；实际部署由系统对话框返回绝对路径）</div>`
      +DIR_HINTS[st].map(d=>`<button class="dh-item" type="button" data-dir="${esc(d)}"><span class="pf-mono">${esc(d)}</span><span class="pf-pill">选择</span></button>`).join('');
    dirs.querySelectorAll('[data-dir]').forEach(b=>b.onclick=()=>{R.querySelector('#nl-folder').value=b.dataset.dir;dirs.hidden=true;});
  };
  R.querySelector('#nl-storage').onchange=e=>{
    dirs.hidden=true; const f=R.querySelector('#nl-folder'); f.value='';
    f.placeholder=e.target.value==='server'?'例如：\\\\cfd-fs01\\knowledge\\missile-engine':'例如：D:\\knowledge\\missile-engine';
  };
  let ctl=null; try{ ctl=await mountPicker(R.querySelector('#nl-tax'),{}); }catch{}
  R.querySelector('[data-x]').onclick=m.close;
  R.querySelector('[data-ok]').onclick=async()=>{
    const name=R.querySelector('#nl-name').value.trim();
    if(!name){ toast('先填一个知识库名称','warn'); return; }
    const ids=ctl?ctl.getSelected():[];
    // 应用领域（domain 维度）仍投影到 library.domain，老检索/图谱领域过滤不改也能用
    let domain='';
    try{ const pk=await get('/taxonomy/picker'); const f=(pk.facets||[]).find(x=>x.facet_id==='domain');
      const flat=[]; const walk=a=>(a||[]).forEach(t=>{flat.push(t);walk(t.children)}); walk(f?.tags);
      domain=(flat.find(t=>ids.includes(t.tag_id))||{}).name||''; }catch{}
    const payload={name,description:R.querySelector('#nl-desc').value,scope:R.querySelector('#nl-scope').value,
      color:R.querySelector('#nl-color').value,mode,domain,tag_ids:ids};
    if(mode==='vector'){
      const sz=Number(R.querySelector('#nl-size').value), ov=Number(R.querySelector('#nl-overlap').value);
      if(!(sz>=64&&sz<=4096)){ toast('分块大小需在 64–4096 tokens 之间','warn'); return; }
      if(!(ov>=0&&ov<=sz/2)){ toast(`重叠长度需在 0–${Math.floor(sz/2)} tokens 之间`,'warn'); return; }
      Object.assign(payload,{embed_model:R.querySelector('#nl-embed').value,
        chunk_strategy:R.querySelector('#nl-strategy').value,chunk_size:sz,chunk_overlap:ov,
        vector_store:R.querySelector('#nl-vstore').value,
        retrieve_strategy:R.querySelector('#nl-retrieve').value,
        rerank_model:R.querySelector('#nl-rerank').value||undefined});
    }else{
      const folder=R.querySelector('#nl-folder').value.trim();
      if(!folder){ toast('大模型直读模式必须指定文件夹路径','warn'); return; }
      Object.assign(payload,{folder,storage_type:R.querySelector('#nl-storage').value,embed_model:'local-bge'});
    }
    try{ await post('/knowledge/libraries',payload); m.close();
      toast(`知识库「${esc(name)}」已创建（${mode==='vector'?'向量化':'大模型直读'}）`,'ok'); location.reload();
    }catch(e){ toast(esc(e.message),'err'); }
  };
}
