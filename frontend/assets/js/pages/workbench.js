import {get,post,esc,chip,statusChip,pct,icon,state,fmtTime,toast,render,can} from '../core.js';
import {loadTasks,loadApprovals,refreshBadges} from '../core.js';

function svcCard(s){
  const planned=!s.integrated;
  const name={geom:'CAD 几何',gridstar:'GridStar 网格',solver:'求解计算（规划）'}[s.service_id]||s.name;
  return `<article class="svc-card ${s.status}" data-svc="${s.service_id}"><div class="sc-body">
    <div class="svc-card-top"><div class="svc-ic ${s.service_id==='gridstar'?'mesh':''}">${icon(s.service_id==='geom'?'database':s.service_id==='gridstar'?'grid':'server',20)}</div>
    <div class="svc-title"><div class="svc-name">${esc(name)} <span class="svc-state ${s.status}">${planned?'预留位 · 未接入':(s.status==='connected'?'已连接':s.status==='starting'?'启动中':s.status==='error'?'异常':'未启动')}</span></div>
    <div class="svc-soft">${esc(s.software)} · :${s.port||'—'}</div></div></div>
    <div class="svc-kv"><span class="k">PID</span><span class="v">${esc(s.pid||'—')}</span><span class="k">最近校验</span><span class="v">${esc(fmtTime(s.last_check_at))}</span></div>
    <div class="svc-actions">${planned?`<span class="chip gray">未接入</span>`:`<button class="btn tiny ${s.status==='connected'?'':'primary'}" data-start="${s.service_id}" ${s.status==='connected'?'disabled':''}>${s.status==='connected'?'已启动':'启动'}</button><button class="btn tiny" data-stop="${s.service_id}" ${s.status==='connected'?'':'disabled'}>停止</button>`}<span class="grow"></span><a class="btn tiny ghost" href="#/tools">详情</a></div>
  </div></article>`;
}

export default async function(q){
  const [sv,tasks,flow,apK,apM]=await Promise.all([get('/services'),loadTasks(),get('/flow/context'),loadApprovals('knowledge'),loadApprovals('memory')]);
  state.services=sv.items;
  const running=tasks.find(t=>t.status==='running')||tasks.find(t=>t.status==='queued')||tasks[0];
  const pending=[...apK,...apM].filter(a=>a.status==='pending');
  const today=tasks.filter(t=>new Date(t.created_at||0).toDateString()===new Date().toDateString());
  let detail=null,agentLog=[];
  if(running) { try{ detail=await get('/tasks/'+running.task_id); }catch{}; try{ agentLog=(await get('/tasks/'+running.task_id+'/agent-log')).items||[]; }catch{} }
  const stages=detail?.stages||[];
  const connected=sv.items.filter(s=>s.status==='connected').length;
  const stats=[
    ['运行中任务',tasks.filter(t=>t.status==='running').length,'SSE 实时推进','blue'],
    ['模块待审',pending.length,'知识库 / 记忆各自卡片内处理','amber'],
    ['已连接服务',`${connected}/${sv.items.filter(s=>s.integrated).length}`,'GridStar 已接入','teal'],
    ['今日网格任务',today.length,`累计 ${tasks.filter(t=>t.status==='completed').length} 个完成`,'violet']
  ];
  const html=`<div class="page-head"><div><div class="page-kicker"><i></i>01 · 运行</div><h1 class="page-title">工作台</h1>
    <p class="page-sub">任务总览、服务状态与待办入口。完整智能体对话归 03 智能问答，这里只保留任务级摘要。</p></div>
    <div class="head-tags">${chip('任务级摘要','info')}${chip('SSE 在线','ok')}<span class="chip amber">待审 ${pending.length}</span><a class="btn small primary" href="#/mesh?tab=status">＋ 新建任务</a></div></div>
  <div class="pf-between" style="margin-bottom:8px"><div class="pf-inline"><span class="src teal"><span class="dot live"></span>三软件服务</span><span class="pf-mini">未连接服务的工具与按钮统一灰显</span></div></div>
  <div class="svc-big">${sv.items.map(svcCard).join('')}</div>
  <div class="stat-grid" style="margin-top:12px">${stats.map(s=>`<div class="stat-tile ${s[3]}"><div class="st-top"><div class="st-k">${esc(s[0])}</div><span class="st-trend">${s[3]==='amber'?'需处理':''}</span></div><div class="st-v">${s[1]}</div><div class="st-s"><span>${esc(s[2])}</span></div></div>`).join('')}</div>
  <div class="pf-split" style="margin-top:14px">
    <div class="pf-grid">
      <section class="pf-sec"><div class="pf-between"><h3>当前任务 · 网格生成进度</h3><div class="pf-row">${statusChip(running?.status||'draft')}<a class="btn tiny" href="#/mesh?task=${running?.task_id||''}">打开任务</a></div></div>
        ${running?`<div class="pf-mini" style="margin:4px 0 10px">${esc(running.task_id)} · ${esc(running.title)}</div>
        <div class="pf-progress"><i style="width:${Number(running.progress||0)}%"></i></div>
        <div class="pf-dag" style="margin-top:12px">${(stages.length?stages:[{stage_key:'import',name:'CAD 导入',status:'pending'}]).map(s=>`<div class="pf-node ${s.status}"><span class="nn">${esc(s.name||s.stage_key)}</span><span class="na">${esc(s.status)}</span></div>`).join('')}</div>`
        :`<div class="pf-empty">还没有任务。可由 02A 处理数模，或直接<a href="#/mesh?tab=status">新建网格任务</a>。</div>`}
        <div style="margin-top:12px"><div class="pf-between"><b style="font-size:12.5px">任务级对话摘要</b><span class="pf-mini">来自任务 Agent 日志</span></div>
          <div class="pf-feed" style="margin-top:6px">${(agentLog||[]).slice(-6).reverse().map(e=>`<div class="pf-evt"><span class="sq">${esc(e.agent||'')}</span><span>${esc(e.message||e.type||'')}</span></div>`).join('')||'<div class="pf-mini">暂无对话/交接记录</div>'}</div></div>
        <div style="margin-top:12px"><b style="font-size:12.5px">时间轴</b><div class="pf-feed" style="margin-top:6px">${(stages||[]).map(s=>`<div class="pf-evt"><span class="ty">${esc(s.name)}</span><span>${esc(s.status)} · ${s.duration_ms||0}ms</span></div>`).join('')||'<div class="pf-mini">暂无阶段</div>'}</div></div>
      </section>
      <section class="pf-sec"><div class="pf-between"><h3>最近任务</h3><a class="src" href="#/mesh?tab=status">全部任务 →</a></div>
        <div data-plist="wb-tasks" data-psize="8"><table class="pf-tbl"><thead><tr><th>任务</th><th>优先级</th><th>状态</th><th>进度</th><th>更新</th></tr></thead><tbody>
        ${tasks.map(t=>`<tr><td><a href="#/mesh?task=${t.task_id}">${esc(t.task_id)}</a><div class="pf-mini">${esc(t.title)}</div></td><td>${esc(t.priority)}</td><td>${statusChip(t.status)}</td><td style="width:110px"><div class="pf-progress"><i style="width:${Number(t.progress||0)}%"></i></div><span class="pf-mini">${pct(t.progress)}</span></td><td>${esc(fmtTime(t.updated_at))}</td></tr>`).join('')||'<tr><td colspan="5"><div class="pf-empty">暂无任务</div></td></tr>'}
        </tbody></table></div></section>
    </div>
    <aside class="pf-grid">
      <section class="pf-sec"><div class="pf-between"><h3>现在做到哪一步</h3><span class="pf-mini">${esc(running?.agent||'—')}</span></div>
        <div style="display:flex;flex-direction:column;gap:7px;margin-top:8px">${['CAD 导入','水密与自由边','自动分部件','表面网格','各向异性','体网格/外场','空间网格','质量与 CGNS 导出'].map((n,i)=>{const s=stages[i];return `<div class="pf-inline"><span class="pf-pill ${s?.status==='success'?'ok':s?.status==='running'?'info':s?.status==='failed'?'bad':''}" style="min-width:22px;justify-content:center">${i+1}</span><span style="font-size:12.5px;flex:1">${n}</span>${statusChip(s?.status||'pending')}</div>`}).join('')}</div></section>
      <section class="pf-sec"><div class="pf-between"><h3>需要你拍板</h3><span class="pf-pill warn">${pending.length}</span></div>
        ${pending.slice(0,4).map(a=>`<div class="pf-approval" style="margin-top:8px;padding:9px"><div class="t">${esc(a.title)}</div><div class="pf-mini">${a.module==='knowledge'?'知识库':'记忆'} · ${esc(a.rule||'')}</div><div class="pf-actions"><a class="btn tiny" href="#/${a.module==='knowledge'?'knowledge':'memory'}?tab=pending">查看</a>${can('approve')?`<button class="btn tiny primary" data-wb-approve="${a.uid}">批准并继续</button><button class="btn tiny" data-wb-reject="${a.uid}">驳回</button>`:''}</div></div>`).join('')||'<div class="pf-empty" style="margin-top:8px">没有待审项</div>'}
      </section>
      <section class="pf-sec"><h3>快捷入口</h3><div style="display:flex;flex-direction:column;gap:6px;margin-top:8px">
        <a class="btn tiny" href="#/mesh?tab=progress">查看运行中任务</a><a class="btn tiny" href="#/chat?tab=topology">看 Agent 怎么交接</a><a class="btn tiny" href="#/mesh?tab=part">分部件识别 / 训练</a><a class="btn tiny" href="#/knowledge?tab=pending">知识库对话沉淀</a></div></section>
    </aside>
  </div>
  <div class="footer-note"><span>CFD 网格平台 · 工作台</span><span>服务状态、任务与待审数量均来自 API</span></div>`;
  return {html, mount(root){
    root.querySelectorAll('[data-start]').forEach(b=>b.onclick=async()=>{
      b.disabled=true; b.textContent='启动中…';
      try{ await post('/services/'+b.dataset.start+'/start'); toast('服务已连接，相关工具已解锁','ok'); render(); }
      catch(e){ toast('启动失败：'+esc(e.message),'err'); b.disabled=false; b.textContent='启动'; }
    });
    root.querySelectorAll('[data-stop]').forEach(b=>b.onclick=async()=>{ try{await post('/services/'+b.dataset.stop+'/stop'); toast('服务已停止',''); render();}catch(e){toast(esc(e.message),'err')} });
    root.querySelectorAll('[data-wb-approve]').forEach(b=>b.onclick=async()=>{try{await post('/approvals/'+b.dataset.wbApprove+'/approve',{});toast('已批准','ok');render();}catch(e){toast(esc(e.message),'err')}});
    root.querySelectorAll('[data-wb-reject]').forEach(b=>b.onclick=async()=>{const r=prompt('驳回理由（必填）');if(!r)return;try{await post('/approvals/'+b.dataset.wbReject+'/reject',{reason:r});toast('已驳回','');render();}catch(e){toast(esc(e.message),'err')}});
  }};
}

