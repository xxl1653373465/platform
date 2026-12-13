import {get,post,patch,del,esc,chip,statusChip,toast,modal,confirmBox,state,fmtTime,parseTags,can,mineApproval,paginate,pagerHTML,bindPager,resetPager,pageState,onCleanup,rerender} from '../core.js';
/* 统一分类选择器：记忆与知识库/MCP/Skill/智能体共用同一套分类 */
import {mountPicker,tagChips,openEntityTags} from '../taxonomy.js';

function tabs(a){return `<div class="pf-tabs">${[['params','参数记忆'],['experiences','经验记忆'],['ledger','任务台账'],['pending','待审记忆']].map(x=>`<div class="pf-tab ${a===x[0]?'active':''}" data-tab="${x[0]}">${x[1]}</div>`).join('')}</div>`}

/* v3.26 卡片化：与知识库 libCard 同结构（pf-sec 白底圆角大卡），不再用表格。
   data-card-click 标记整卡可点击弹详情（按钮区域除外）。 */
function paramCard(p){
  return `<div class="pf-sec pf-clickable" data-card-click="p:${p.id}"><div class="pf-between"><b>${esc(p.key)}</b>${chip(p.status||'published',p.status==='pending'?'warn':'ok')}</div>
    <div class="pf-mono" style="margin:6px 0;font-size:15px;font-weight:600;color:#1d4ed8">${esc(p.value)}</div>
    <div class="pf-row" style="flex-wrap:wrap;gap:3px;margin:4px 0">${tagChips(p.facet_tags)}</div>
    <div class="pf-row" style="gap:6px;margin:4px 0">${chip(p.scope)}${chip('置信 '+p.confidence,'info')}</div>
    <div class="pf-mini">来源：${esc(p.source_task||'—')} · ${esc(fmtTime(p.updated_at))}</div>
    <div class="pf-actions">${can('memory_write')?`<button class="btn tiny" data-p-tags="${p.id}">分类</button><button class="btn tiny" data-forget="${p.id}">删除</button>`:''}</div></div>`;
}
function expCard(e){
  return `<div class="pf-sec pf-clickable" data-card-click="e:${e.id}"><div class="pf-between"><b>${esc(e.title)}</b>${chip(e.scope)}</div><div class="pf-sub" style="margin:6px 0">${esc((e.statement||'').slice(0,150))}${(e.statement||'').length>150?'…':''}</div><div class="pf-row" style="flex-wrap:wrap;gap:3px;margin:4px 0">${tagChips(e.facet_tags)}</div><div class="pf-mini">证据：${esc(e.evidence||'—')} · 复用 ${e.frequency}</div><div class="pf-actions"><button class="btn tiny primary" data-promote="${e.id}">升级为知识</button>${can('memory_write')?`<button class="btn tiny" data-e-tags="${e.id}">分类</button>`:''}<button class="btn tiny" data-reuse="${e.id}">复用</button><button class="btn tiny" data-share="${e.id}">提交共享</button>${can('memory_write')?`<button class="btn tiny" data-del-e="${e.id}">删除</button>`:''}</div></div>`;
}
/* v3.21 分组标题：新建按钮放在**各自页签分组标题最右侧**，
   不再堆在顶部公共工具条（顶部只留筛选/搜索这类全局操作）。 */
function groupHead(title,sub,btn){
  return `<div class="pf-between" style="margin-bottom:8px"><div><h3 style="margin:0">${title}</h3>${sub?`<div class="pf-mini" style="margin-top:3px">${sub}</div>`:''}</div><div class="pf-row">${btn||''}</div></div>`;
}
function ledgerCard(l){
  return `<div class="pf-sec pf-clickable" data-card-click="l:${esc(l.task_id)}"><div class="pf-between"><b>${esc(l.task_id)}</b><span class="pf-mini">${esc(fmtTime(l.updated_at))}</span></div>
    <div class="pf-sub" style="margin:6px 0">${esc(l.result||'—')}</div>
    ${l.lesson?`<div class="pf-mini" style="margin:4px 0">经验：${esc(l.lesson)}</div>`:''}
    <div class="pf-row" style="gap:6px;margin:4px 0;flex-wrap:wrap">${l.reusable_params?`<span class="pf-mono" style="font-size:10px;background:#f0f4f8;padding:2px 6px;border-radius:4px">${esc(l.reusable_params)}</span>`:''}${l.artifacts?`<span class="pf-mono" style="font-size:10px;background:#f0fdf4;padding:2px 6px;border-radius:4px">${esc(l.artifacts)}</span>`:''}</div></div>`;
}

export default async function(q){
  const active=q.tab||'params'; let scope=q.scope||'';
  const qs=scope?'?scope='+encodeURIComponent(scope):'';
  const allowed=!!(state.me&&state.me.permissions&&state.me.permissions.memory_read);
  const deny=e=>{if(e&&e.code==='PERMISSION_DENIED')return {items:[],denied:true};throw e};
  const safe=(p,fallback)=>allowed?get(p).catch(deny):Promise.resolve(fallback);
  const [params,exps,ledger,pending,stats]=await Promise.all([safe('/memory/params'+qs,{items:[],denied:true}),safe('/memory/experiences',{items:[],denied:true}),safe('/memory/ledger',{items:[],denied:true}),safe('/approvals?module=memory&status=pending',{items:[]}),get('/approvals/stats').catch(()=>({memory:{pending:0}}))]);
  const denied=params.denied;
  // 统一分类筛选：与知识库/MCP/Skill/智能体同一套章节（跨模块共用）
  let taxTags=[]; try{ taxTags=(await get('/taxonomy/tags?tree=0')).items; }catch{}
  const taxSel=q.tag||'';
  let taxIds=null;
  if(taxSel){ try{ taxIds=new Set((await get('/taxonomy/tag/'+encodeURIComponent(taxSel)+'/entities')).items
      .filter(x=>x.entity_type==='memory_param'||x.entity_type==='memory_experience').map(x=>x.entity_id)); }catch{ taxIds=new Set(); } }
  const byTax=arr=>taxIds?arr.filter(x=>taxIds.has(x.id)):arr;
  const paramsShown=byTax(params.items), expsShown=byTax(exps.items);
  /* v3.19 分页数据源存 pageState：搜索/状态筛选在内存过滤后重绘当前页，
     不再用 DOM display:none 隐藏行（那样翻页会翻出被隐藏的行，且总数不对）。 */
  const D=pageState('mem-lists',{params:[],exps:[],ledger:[],pending:[],paramsAll:[],expsAll:[],q:'',status:''});
  D.params=paramsShown; D.exps=expsShown; D.ledger=ledger.items; D.pending=pending.items;
  D.paramsAll=params.items; D.expsAll=exps.items; // 行内按钮查全量（编辑/分类不受筛选影响）
  const pgP=paginate(paramsShown,'mem-params',6), pgE=paginate(expsShown,'mem-exps',6),
        pgL=paginate(ledger.items,'mem-ledger',6), pgA=paginate(pending.items,'mem-pending',6);
  // 待审参数在「参数记忆」里标黄显示，批准后才转 published；驳回则连同分类一起丢弃
  const html=`<div class="page-head"><div><div class="page-kicker"><i></i>06 · 知识与服务</div><h1 class="page-title">记忆</h1>
    <p class="page-sub">参数记忆、经验记忆、任务台账与待审记忆。scope 四层过滤；经验可升级为知识，批准后才从记忆移除。分类与知识库/MCP/Skill/智能体<b>共用同一套体系</b>。</p></div>
    <div class="head-tags">${chip('待审 '+(stats.memory?.pending||0),'warn')}${chip('模块内审批','ok')}</div></div>
  ${denied?'<div class="pf-empty" style="margin-bottom:12px">当前角色无记忆查看权限（memory_read）。页面按权限显示空态，不泄露条目。</div>':''}
  <div class="stat-grid" style="margin-bottom:12px">${[['参数记忆',params.items.length,'可复用参数'],['经验记忆',exps.items.length,'项目结论'],['任务台账',ledger.items.length,'任务沉淀'],['待审记忆',stats.memory?.pending||0,'卡片内审批']].map(x=>`<div class="stat-tile"><div class="st-k">${x[0]}</div><div class="st-v">${x[1]}</div><div class="st-s">${esc(x[2])}</div></div>`).join('')}</div>
  <div class="pf-row" style="margin-bottom:8px"><span class="pf-mini">scope</span>${['','全平台','团队','项目','个人'].map(s=>`<button type="button" class="btn tiny ${scope===s?'primary':''}" data-scope="${s}">${s||'全部'}</button>`).join('')}
    <select class="pf-select" id="mem-tax" style="max-width:190px" title="按统一分类筛选（与知识库等模块共用）"><option value="">全部分类</option>${taxTags.map(t=>`<option value="${esc(t.tag_id)}" ${t.tag_id===taxSel?'selected':''}>${esc(t.name)}</option>`).join('')}</select>
    <span style="flex:1"></span><input class="pf-input" id="mem-search" placeholder="搜索参数/经验/台账" style="max-width:220px"><select class="pf-select" id="mem-status" style="max-width:130px"><option value="">全部状态</option><option>published</option><option>pending</option></select></div>
  ${tabs(active)}
  <div class="pf-pane ${active==='params'?'active':''}" data-pane="params">
    ${groupHead('参数记忆','可复用的数值口径：目标尺寸、公差、比例、阈值等。新建后进入待审，批准才发布。',can('memory_write')?'<button class="btn small primary" id="add-param">＋ 新建参数记忆</button>':'')}
    <div id="mem-params-box"><div class="pf-card-grid">${pgP.pageItems.map(paramCard).join('')||'<div class="pf-empty">暂无参数记忆</div>'}</div>${pagerHTML(pgP,'mem-params')}</div></div>
  <div class="pf-pane ${active==='experiences'?'active':''}" data-pane="experiences">
    ${groupHead('经验记忆','绑定用户/项目/会话的结论与教训。可升级为知识（批准后移除源经验）。',can('memory_write')?'<button class="btn small primary" id="add-exp">＋ 新建经验</button>':'')}
    <div id="mem-exps-box"><div class="pf-card-grid">${pgE.pageItems.map(expCard).join('')||'<div class="pf-empty">暂无经验记忆</div>'}</div>${pagerHTML(pgE,'mem-exps')}</div></div>
  <div class="pf-pane ${active==='ledger'?'active':''}" data-pane="ledger">
    ${groupHead('任务台账','任务结束自动沉淀：结果 / 经验结论 / 可复用参数 / 产物版本。')}
    <div id="mem-ledger-box"><div class="pf-card-grid">${pgL.pageItems.map(ledgerCard).join('')||'<div class="pf-empty">暂无台账</div>'}</div>${pagerHTML(pgL,'mem-ledger')}</div></div>
  <div class="pf-pane ${active==='pending'?'active':''}" data-pane="pending">
    <!-- v3.21 判定与互转规则不再压在页底（原来要滑过全部卡片才看到，很突兀）：
         改为分组标题右侧的一个按钮，点开弹窗看规则，与知识库页同一处理方式。 -->
    ${groupHead('待审记忆','卡片内直接批准 / 编辑 / 驳回 / 改投知识库，无集中审批池。','<button class="btn small" id="mem-rule-open">判定与互转规则</button>')}
    ${can('memory_approve')?`<div id="mem-pending-box"><div class="pf-card-grid">${pgA.pageItems.map(a=>approvalCard(a)).join('')||'<div class="pf-empty">暂无待审记忆</div>'}</div>${pagerHTML(pgA,'mem-pending')}</div>`:'<div class="pf-empty">当前角色无记忆审批权限（仅平台管理员 / 领域专家可见待审页签）。</div>'}</div>`;
  return {html, mount(root){
    root.querySelector('#add-param')?.addEventListener('click',()=>paramDialog());
    root.querySelector('#add-exp')?.addEventListener('click',()=>expDialog());
    root.querySelector('#mem-rule-open')?.addEventListener('click',()=>{
      const m=modal(`<h3>记忆判定与互转规则</h3>
        <div class="pf-kv" style="margin-top:10px;grid-template-columns:1fr">
          <div><b>知识库</b>：可泛化、脱离本次对话仍成立的客观领域知识</div>
          <div><b>记忆</b>：绑定特定用户/项目/会话的偏好与结论</div>
          <div><b>模糊难判</b>：默认进入待审批，由人裁决</div>
          <div><b>互转</b>：改投＝移动同一对象；升级/降级批准后才移除源条目，驳回则保留</div>
          <div><b>删除</b>：立即从记忆移除并清分类关联，智能体下一轮检索即不可见</div></div>
        <div class="pf-actions" style="justify-content:flex-end;margin-top:12px"><button class="btn" data-x>关闭</button></div>`);
      m.el.querySelector('[data-x]').onclick=m.close;
    });
    // 统一分类筛选：切换即按同一套章节过滤（v3.49 改局部重绘，见下方 applyTag）
    const taxSelEl=root.querySelector('#mem-tax');

    /* ── v3.19 四个列表统一分页 + 内存搜索/状态筛选 ──
       paint(key)：过滤 → paginate → 重绘容器 → 补绑行内按钮 → bindPager。
       搜索只影响当前页签的数据源，翻页/筛选互不干扰。 */
    const filtered=key=>{
      const kw=(D.q||'').trim();
      let arr=D[key]||[];
      if(key==='params'&&D.status) arr=arr.filter(p=>(p.status||'published')===D.status);
      if(kw) arr=arr.filter(x=>JSON.stringify(x).includes(kw));
      return arr;
    };
    const paintParams=()=>{ const box=root.querySelector('#mem-params-box'); if(!box) return;
      const p=paginate(filtered('params'),'mem-params',6);
      box.innerHTML=`<div class="pf-card-grid">${p.pageItems.map(paramCard).join('')||'<div class="pf-empty">暂无参数记忆</div>'}</div>`+pagerHTML(p,'mem-params');
      bindParamRows(root); bindPager(box,'mem-params',paintParams); };
    const paintExps=()=>{ const box=root.querySelector('#mem-exps-box'); if(!box) return;
      const p=paginate(filtered('exps'),'mem-exps',6);
      box.innerHTML=`<div class="pf-card-grid">${p.pageItems.map(expCard).join('')||'<div class="pf-empty">暂无经验记忆</div>'}</div>`+pagerHTML(p,'mem-exps');
      bindExpRows(root); bindPager(box,'mem-exps',paintExps); };
    const paintLedger=()=>{ const box=root.querySelector('#mem-ledger-box'); if(!box) return;
      const p=paginate(filtered('ledger'),'mem-ledger',6);
      box.innerHTML=`<div class="pf-card-grid">${p.pageItems.map(ledgerCard).join('')||'<div class="pf-empty">暂无台账</div>'}</div>`+pagerHTML(p,'mem-ledger');
      bindPager(box,'mem-ledger',paintLedger); };
    const paintPending=()=>{ const box=root.querySelector('#mem-pending-box'); if(!box) return;
      const p=paginate(filtered('pending'),'mem-pending',6);
      box.innerHTML=`<div class="pf-card-grid">${p.pageItems.map(a=>approvalCard(a)).join('')||'<div class="pf-empty">暂无待审记忆</div>'}</div>`+pagerHTML(p,'mem-pending');
      bindApprovals(root); bindPager(box,'mem-pending',paintPending); };
    const painters={params:paintParams,experiences:paintExps,ledger:paintLedger,pending:paintPending};
    // 初始分页条绑定（首屏 HTML 已含第一页）
    bindPager(root,'mem-params',paintParams); bindPager(root,'mem-exps',paintExps);
    bindPager(root,'mem-ledger',paintLedger); bindPager(root,'mem-pending',paintPending);
    // 搜索/状态筛选：只重绘当前页签，回第 1 页
    const repaintActive=()=>{ const pane=root.querySelector('.pf-pane.active'); if(!pane) return;
      const key=pane.dataset.pane; resetPager('mem-'+(key==='experiences'?'exps':key));
      (painters[key]||(()=>{}))(); };
    const search=root.querySelector('#mem-search'); if(search) search.oninput=()=>{D.q=search.value;repaintActive();};
    const statusSel=root.querySelector('#mem-status'); if(statusSel) statusSel.onchange=()=>{D.status=statusSel.value;repaintActive();};
    /* v3.49 问题2：scope / 分类切换改局部重绘 —— 不再 location.hash 触发整页 render，
       消除「点全部/全平台/团队整页闪一下」。URL 用 replaceState 同步（不触发 hashchange）。 */
    const curTab=()=>root.querySelector('.pf-pane.active')?.dataset.pane||active;
    const syncUrl=()=>{ const u=new URLSearchParams(); u.set('tab',curTab());
      if(scope)u.set('scope',scope); const tv=taxSelEl?taxSelEl.value:''; if(tv)u.set('tag',tv);
      history.replaceState(null,'','#/memory?'+u.toString()); };
    const scopeBtns=[...root.querySelectorAll('[data-scope]')];
    const applyScope=async(s)=>{ scope=s;
      scopeBtns.forEach(b=>b.classList.toggle('primary',b.dataset.scope===s));
      syncUrl();
      try{ const pr=await safe('/memory/params'+(s?'?scope='+encodeURIComponent(s):''),{items:[],denied:true});
        D.paramsAll=pr.items; D.params=byTax(pr.items); resetPager('mem-params'); paintParams(); }catch{}
    };
    scopeBtns.forEach(b=>b.onclick=()=>applyScope(b.dataset.scope));
    const applyTag=async(v)=>{
      if(v){ try{ taxIds=new Set((await get('/taxonomy/tag/'+encodeURIComponent(v)+'/entities')).items
          .filter(x=>x.entity_type==='memory_param'||x.entity_type==='memory_experience').map(x=>x.entity_id)); }catch{ taxIds=new Set(); } }
      else taxIds=null;
      D.params=byTax(D.paramsAll); D.exps=byTax(D.expsAll);
      ['mem-params','mem-exps'].forEach(resetPager);
      repaintActive(); syncUrl();
    };
    if(taxSelEl) taxSelEl.onchange=()=>applyTag(taxSelEl.value);
    // 切页签时把搜索词带到新页签（数据源各自过滤），并清掉旧输入框视觉残留
    onCleanup(()=>{D.q='';D.status='';});

    bindParamRows(root); bindExpRows(root); bindApprovals(root);
    /* v3.26 整卡点击 = 打开编辑弹窗（按钮已移除，直接调函数）；台账弹只读详情 */
    const cardClickHandler=ev=>{
      if(ev.target.closest('button,a,input,select,label,.pf-actions')) return;
      const card=ev.target.closest('[data-card-click]'); if(!card) return;
      const [kind,id]=card.dataset.cardClick.split(':');
      if(kind==='p') openParamEdit(id);
      else if(kind==='e') openExpEdit(id);
      else if(kind==='l'){
        const l=(D.ledger||[]).find(x=>x.task_id===id); if(!l) return;
        detailModal(l.task_id,`<b>任务 ID</b><span class="pf-mono">${esc(l.task_id)}</span>
          <b>结果</b><span style="white-space:pre-wrap">${esc(l.result||'—')}</span>
          <b>经验结论</b><span style="white-space:pre-wrap">${esc(l.lesson||'—')}</span>
          <b>可复用参数</b><span class="pf-mono">${esc(l.reusable_params||'—')}</span>
          <b>产物</b><span class="pf-mono">${esc(l.artifacts||'—')}</span>
          <b>更新时间</b><span>${esc(fmtTime(l.updated_at))}</span>`,'');
      }
    };
    root.addEventListener('click',cardClickHandler);
    onCleanup(()=>root.removeEventListener('click',cardClickHandler));
  }};
}
/* v3.21 详情弹窗：卡片/行上只放摘要，完整内容点开看（与知识库卡片同口径）。
   幂等清理必须紧邻 modal()、位于所有同步取数之后 —— 平台 modal 是 append 式可堆叠。 */
function detailModal(title,rowsHtml,tagsHtml){
  document.querySelectorAll('#modals .pf-overlay').forEach(w=>{
    const h=w.querySelector('h3'); if(h&&h.textContent.indexOf('记忆详情')===0) w.remove();
  });
  const m=modal(`<div class="pf-detail-head"><div class="pf-detail-icon" style="background:#eef2ff;color:#6366f1">🧠</div><h3>记忆详情 · ${esc(title)}</h3></div>
    <div class="pf-kv" style="grid-template-columns:110px 1fr">${rowsHtml}</div>
    ${tagsHtml?`<div style="margin-top:12px;padding:10px 12px;background:#f8fafc;border-radius:8px;border:1px solid #e8edf5"><div class="pf-mini" style="margin-bottom:6px;font-weight:600;color:#52627a">统一分类</div><div class="pf-row" style="flex-wrap:wrap;gap:4px">${tagsHtml}</div></div>`:''}
    <div class="pf-actions" style="justify-content:flex-end;margin-top:14px"><button class="btn" data-x>关闭</button></div>`,{wide:true});
  m.el.querySelector('[data-x]').onclick=m.close;
  return m;
}
/* v3.26 整卡点击直接调用的编辑函数（按钮已移除） */
async function openParamEdit(id){
  const p=(pageState('mem-lists',{}).paramsAll||[]).find(x=>x.id===id); if(!p) return;
  const m=modal(`<h3>编辑参数</h3><div class="pf-form"><label class="pf-field"><b>参数</b><input class="pf-input" id="p-k" value="${esc(p.key)}"></label><label class="pf-field"><b>值</b><input class="pf-input" id="p-v" value="${esc(p.value)}"></label></div><div id="p-tax" style="margin-top:10px"></div><div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>保存</button></div>`,{wide:true});
  let ctl=null; try{ ctl=await mountPicker(m.el.querySelector('#p-tax'),{selected:(p.facet_tags||[]).map(t=>t.tag_id),compact:true}); }catch{}
  m.el.querySelector('[data-x]').onclick=m.close;
  m.el.querySelector('[data-ok]').onclick=async()=>{await patch('/memory/params/'+p.id,{key:m.el.querySelector('#p-k').value,value:m.el.querySelector('#p-v').value,tag_ids:ctl?ctl.getSelected():undefined});m.close();toast('已保存','ok');rerender();};
}
async function openExpEdit(id){
  const e=(pageState('mem-lists',{}).expsAll||[]).find(x=>x.id===id); if(!e) return;
  const m=modal(`<h3>编辑经验</h3><label class="pf-field"><b>标题</b><input class="pf-input" id="e-t" value="${esc(e.title)}"></label><label class="pf-field" style="margin-top:8px"><b>结论</b><textarea class="pf-textarea" id="e-s" rows="4">${esc(e.statement)}</textarea></label><div id="e-tax" style="margin-top:10px"></div><div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>保存</button></div>`,{wide:true});
  let ctl=null; try{ ctl=await mountPicker(m.el.querySelector('#e-tax'),{selected:(e.facet_tags||[]).map(t=>t.tag_id),compact:true}); }catch{}
  m.el.querySelector('[data-x]').onclick=m.close;
  m.el.querySelector('[data-ok]').onclick=async()=>{await patch('/memory/experiences/'+e.id,{title:m.el.querySelector('#e-t').value,statement:m.el.querySelector('#e-s').value,tag_ids:ctl?ctl.getSelected():undefined});m.close();toast('已保存','ok');rerender();};
}
/* 参数行内按钮（分类/删除）：初始与翻页重绘共用 */
function bindParamRows(root){
  root.querySelectorAll('[data-p-tags]').forEach(b=>b.onclick=()=>{const p=(pageState('mem-lists',{}).paramsAll||[]).find(x=>x.id===b.dataset.pTags);openEntityTags('memory_param',b.dataset.pTags,p?.key||b.dataset.pTags,()=>rerender());});
  root.querySelectorAll('[data-forget]').forEach(b=>b.onclick=async()=>{
    const p=(pageState('mem-lists',{}).paramsAll||[]).find(x=>x.id===b.dataset.forget);
    if(!await confirmBox('删除参数记忆',`将永久删除参数 <b>${esc(p?.key||b.dataset.forget)}</b>，并清除其分类关联。智能体下一轮检索将不再命中。`,'确认删除'))return;
    try{await del('/memory/params/'+b.dataset.forget);toast('已删除','ok');rerender();}catch(e){toast(esc(e.message),'err');}});
}
/* 经验卡片按钮（升级/分类/复用/共享/删除）：初始与翻页重绘共用 */
function bindExpRows(root){
  const all=()=>pageState('mem-lists',{}).expsAll||[];
  root.querySelectorAll('[data-del-e]').forEach(b=>b.onclick=async()=>{
    const e=all().find(x=>x.id===b.dataset.delE);
    if(!await confirmBox('删除经验记忆',`将永久删除经验 <b>${esc(e?.title||b.dataset.delE)}</b>，并清除其分类关联。已升级为知识的副本不受影响。`,'确认删除'))return;
    try{await del('/memory/experiences/'+b.dataset.delE);toast('已删除','ok');rerender();}catch(err){toast(esc(err.message),'err');}});
  root.querySelectorAll('[data-e-tags]').forEach(b=>b.onclick=()=>{const e=all().find(x=>x.id===b.dataset.eTags);openEntityTags('memory_experience',b.dataset.eTags,e?.title||b.dataset.eTags,()=>rerender());});
  root.querySelectorAll('[data-promote]').forEach(b=>b.onclick=async()=>{try{const d=await post(`/memory/experiences/${b.dataset.promote}/promote`,{});toast('已创建知识待审：'+d.uid,'ok');}catch(e){if(e.code==='DUPLICATE_FOUND'){if(await confirmBox('发现相似知识',esc((e.detail&&Object.keys(e.detail).length)?JSON.stringify(e.detail):'检测到标题或摘要相似；确认后将强制创建，并保留原条目。'),'仍然升级')){await post(`/memory/experiences/${b.dataset.promote}/promote`,{force:true});toast('已强制创建待审','ok');}}else if(e.code==='TRANSFER_ALREADY_PENDING'){toast('已在待审，无需重复提交','warn');}else toast(esc(e.message),'err')}});
  root.querySelectorAll('[data-reuse]').forEach(b=>b.onclick=()=>toast('已复用该经验到当前任务上下文','ok'));
  root.querySelectorAll('[data-share]').forEach(b=>b.onclick=async()=>{const e=all().find(x=>x.id===b.dataset.share);try{const d=await post('/memory/experiences',{title:'共享：'+(e?.title||''),statement:e?.statement||'',scope:'团队'});toast('已提交共享经验待审：'+d.uid,'ok')}catch(err){toast(err.message,'err')}});
}
function approvalCard(a){
  const tags=parseTags(a.tags);
  return `<div class="pf-approval" data-uid="${a.uid}"><div class="pf-between"><div class="t">${esc(a.title)}</div>${statusChip(a.status)}</div><div class="s">${esc(a.summary)}</div><div class="meta">${a.movedFrom?chip('由'+(a.movedFrom==='knowledge'?'知识':'记忆')+'改投','info'):''}${a.convert?chip('源模块：'+a.convert.from,'warn'):''}${chip(a.scope||'全平台')}${a.model?chip(a.model):''}${a.part?chip(a.part):''}</div><div class="pf-mini" style="margin-bottom:7px">判定：${esc(a.rule||'—')}</div><div class="pf-actions">${a.status==='pending'&&can('memory_approve')?`<button class="btn tiny primary" data-ap>批准</button><button class="btn tiny" data-ed>编辑</button><button class="btn tiny" data-rj>驳回</button><button class="btn tiny" data-tr>改投知识库</button>`:''}${a.status==='pending'&&(can('memory_approve')||mineApproval(a))?`<button class="btn tiny danger" data-del title="彻底删除这条待审记忆（区别于驳回保留记录）">删除</button>`:''}</div></div>`;
}
function bindApprovals(root){
  root.querySelectorAll('.pf-approval[data-uid]').forEach(card=>{
    const uid=card.dataset.uid;
    card.querySelector('[data-ap]')?.addEventListener('click',async()=>{try{await post(`/approvals/${uid}/approve`,{});toast('已批准','ok');rerender();}catch(e){toast(esc(e.message),'err')}});
    card.querySelector('[data-rj]')?.addEventListener('click',async()=>{const r=prompt('驳回理由（必填）');if(!r)return;try{await post(`/approvals/${uid}/reject`,{reason:r});toast('已驳回','');rerender();}catch(e){toast(esc(e.message),'err')}});
    card.querySelector('[data-ed]')?.addEventListener('click',()=>{const m=modal(`<h3>编辑待审记忆</h3><label class="pf-field"><b>标题</b><input class="pf-input" id="e-t" value="${esc(card.querySelector('.t').textContent)}"></label><label class="pf-field" style="margin-top:8px"><b>摘要</b><textarea class="pf-textarea" id="e-s" rows="5">${esc(card.querySelector('.s').textContent)}</textarea></label><div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>保存并批准</button></div>`);m.el.querySelector('[data-x]').onclick=m.close;m.el.querySelector('[data-ok]').onclick=async()=>{await post(`/approvals/${uid}/edit`,{title:m.el.querySelector('#e-t').value,summary:m.el.querySelector('#e-s').value});await post(`/approvals/${uid}/approve`,{});toast('已编辑并批准','ok');rerender();};});
    card.querySelector('[data-tr]')?.addEventListener('click',async()=>{try{await post(`/approvals/${uid}/transfer`,{target_module:'knowledge'});toast('已改投知识库待审','ok');rerender();}catch(e){if(e.code==='DUPLICATE_FOUND'){if(await confirmBox('发现相似知识',esc((e.detail&&Object.keys(e.detail).length)?JSON.stringify(e.detail):'检测到标题或摘要相似；确认后将强制改投，并保留原条目。'),'仍然改投')){await post(`/approvals/${uid}/transfer`,{target_module:'knowledge',force:true});toast('已强制改投','ok');rerender();}}else toast(esc(e.message),'err')}});
    /* 彻底删除待审记忆（用户口径：待审卡片要能删掉，不是只能驳回留档） */
    card.querySelector('[data-del]')?.addEventListener('click',async e=>{e.stopPropagation();
      if(!await confirmBox('删除这条待审记忆？','将彻底移除该待审项（区别于「驳回」保留记录），无法恢复。','删除待审卡片'))return;
      try{await del(`/approvals/${uid}`);toast('待审卡片已删除','ok');rerender();}catch(err){toast(esc(err.message),'err')}});
  });
}
async function paramDialog(){
  const m=modal(`<h3>新建参数记忆</h3><div class="pf-form"><label class="pf-field"><b>参数名</b><input class="pf-input" id="np-k" placeholder="target_size"></label><label class="pf-field"><b>值</b><input class="pf-input" id="np-v" placeholder="0.05"></label><label class="pf-field"><b>scope</b><select class="pf-select" id="np-s"><option>全平台</option><option>团队</option><option>项目</option><option>个人</option></select></label><label class="pf-field"><b>来源任务</b><input class="pf-input" id="np-t"></label></div><div id="np-tax" style="margin-top:10px"></div><div class="pf-mini" style="margin-top:8px">提交后进入记忆待审，由有审批权限的角色处理；分类会随审批一起落到正式记忆上。</div><div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>提交</button></div>`,{wide:true});
  let ctl=null; try{ ctl=await mountPicker(m.el.querySelector('#np-tax'),{compact:true}); }catch{}
  m.el.querySelector('[data-x]').onclick=m.close;
  m.el.querySelector('[data-ok]').onclick=async()=>{try{const d=await post('/memory/params',{key:m.el.querySelector('#np-k').value,value:m.el.querySelector('#np-v').value,scope:m.el.querySelector('#np-s').value,source_task:m.el.querySelector('#np-t').value,tag_ids:ctl?ctl.getSelected():[]});m.close();toast('已提交待审：'+d.uid,'ok');if(location.hash!=='#/memory?tab=pending'){location.hash='#/memory?tab=pending';}else{rerender();}}catch(e){toast(esc(e.message),'err')}};
}
async function expDialog(){
  const m=modal(`<h3>新建经验记忆</h3><label class="pf-field"><b>标题</b><input class="pf-input" id="ne-t"></label><label class="pf-field" style="margin-top:8px"><b>结论</b><textarea class="pf-textarea" id="ne-s" rows="4"></textarea></label><label class="pf-field" style="margin-top:8px"><b>scope</b><select class="pf-select" id="ne-sc"><option>项目</option><option>团队</option><option>个人</option><option>全平台</option></select></label><div id="ne-tax" style="margin-top:10px"></div><div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>提交</button></div>`,{wide:true});
  let ctl=null; try{ ctl=await mountPicker(m.el.querySelector('#ne-tax'),{compact:true}); }catch{}
  m.el.querySelector('[data-x]').onclick=m.close;
  m.el.querySelector('[data-ok]').onclick=async()=>{try{const d=await post('/memory/experiences',{title:m.el.querySelector('#ne-t').value,statement:m.el.querySelector('#ne-s').value,scope:m.el.querySelector('#ne-sc').value,tag_ids:ctl?ctl.getSelected():[]});m.close();toast('已提交待审：'+d.uid,'ok');rerender();}catch(e){toast(esc(e.message),'err')}};
}