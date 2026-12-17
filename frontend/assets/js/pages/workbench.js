import {get,post,esc,chip,statusChip,pct,icon,state,fmtTime,toast,render,can,modal,go,emit,pageState} from '../core.js';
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
  const safeGet=(p)=>get(p).catch(()=>({items:[]}));
  const [sv,tasks,flow,apK,apM,mcpSvcs,mcpClis,agReg,skRes,kbLibs,memExp,memPar]=await Promise.all([
    get('/services'),loadTasks(),get('/flow/context'),loadApprovals('knowledge'),loadApprovals('memory'),
    safeGet('/mcp/services'),safeGet('/mcp/clients'),safeGet('/agents/registry'),safeGet('/skills'),
    safeGet('/knowledge/libraries'),safeGet('/memory/experiences'),safeGet('/memory/params'),
  ]);
  state.services=sv.items;
  const httpSvcs=(mcpSvcs.items||[]).filter(s=>(s.protocol||'mcp')==='http-rpc'&&s.status==='published');
  const httpOnline=httpSvcs.filter(s=>s.reachable).length;
  const remoteToolsTotal=(mcpClis.items||[]).reduce((n,c)=>n+(Number(c.tools_count)||0),0);
  const enabledAgents=(agReg.items||[]).filter(a=>a.enabled!==0).length;
  const skillCount=(skRes.items||[]).length;
  const kbLibCount=(kbLibs.items||[]).length;
  const kbEntryCount=(kbLibs.items||[]).reduce((n,l)=>n+(Number(l.entries||l.entry_count)||0),0);
  const expCount=(memExp.items||[]).length;
  const paramCount=(memPar.items||[]).length;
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
  const gridstarSvc=sv.items.find(s=>s.service_id==='gridstar');
  const alertBits=[];
  if(gridstarSvc && gridstarSvc.status!=='connected') alertBits.push('GridStar 网格引擎尚未启动（可一键启动或走沙箱演示）');
  if(running && running.status==='failed') alertBits.push(`最近任务 ${running.task_id} 存在失败阶段，可呼出 AI 副驾驶快速诊断`);
  if(pending.length) alertBits.push(`有 ${pending.length} 条对话沉淀待人工拍板`);
  const html=`<div class="page-head"><div><div class="page-kicker"><i></i>01 · 智能指挥舱</div><h1 class="page-title">工作台</h1></div></div>
  <section class="wb-cmd-hero">
    <div class="wb-cmd-top">
      <div class="wb-cmd-kicker">✦ AI COMMAND CENTER · 气动网格智能编排</div>
      <div class="wb-cmd-status">${alertBits.length?esc(alertBits[0]):'全部核心通道就绪 · 可直接下达自然语言目标'}</div>
    </div>
    <div class="wb-cmd-bar">
      <input type="text" class="wb-cmd-input" id="wb-cmd-input" placeholder="直接描述目标，例如：做导弹 Ma6 网格生成（Ma 6.0、攻角 0°、加密一档）或询问自由边修复方案…" autocomplete="off">
      <button type="button" class="btn primary" id="wb-cmd-go">✦ 智能执行</button>
      <button type="button" class="btn wb-cmd-cp" id="wb-cmd-cp" title="在侧边副驾驶中快速问答 (Ctrl+K)">侧边副驾驶</button>
    </div>
    <div class="wb-cmd-chips">
      <button type="button" class="wb-qk" data-wb-q="做导弹 Ma6 网格生成，Ma 6.0、攻角 0°，加密一档">⚡ 生成导弹 Ma6 加密网格</button>
      <button type="button" class="wb-qk" data-wb-q="导弹 Ma6 水密自由边不为 0 时应该怎么处理？">🔍 诊断水密自由边问题</button>
      <button type="button" class="wb-qk" data-wb-q="汇总知识库里弹身/弹翼各向异性网格的关键参数基线与质量闸门">📘 查核心参数基线</button>
    </div>
  </section>
  <section class="wb-topo-card" aria-label="平台全链路实时协同拓扑">
    <div class="wb-topo-head">
      <div class="pf-inline" style="gap:8px">
        <span class="wb-topo-pulse"></span>
        <b>全链路智能仿真协同态势</b>
      </div>
      <div class="pf-row" style="gap:6px">
        <a class="btn tiny" href="#/mesh?tab=status">＋ 新建任务</a>
        <a class="btn tiny" href="#/tools">工具与 MCP →</a>
        <a class="btn tiny primary" href="#/chat">进入智能对话 →</a>
      </div>
    </div>
    <div class="wb-topo-stage">
      <svg class="wb-topo-svg" viewBox="0 0 1000 280" preserveAspectRatio="none" aria-hidden="true">
        <defs>
          <linearGradient id="wbFlowL" x1="0%" y1="0%" x2="100%" y2="0%">
            <stop offset="0%" stop-color="#38bdf8" stop-opacity=".28"/><stop offset="100%" stop-color="#2b7be4" stop-opacity=".85"/>
          </linearGradient>
          <linearGradient id="wbFlowR" x1="0%" y1="0%" x2="100%" y2="0%">
            <stop offset="0%" stop-color="#2b7be4" stop-opacity=".85"/><stop offset="100%" stop-color="#10b981" stop-opacity=".75"/>
          </linearGradient>
        </defs>
        <path id="wbl1" class="wb-wire" stroke="url(#wbFlowL)" d="M278,42 C345,42 365,126 420,136"/>
        <path id="wbl2" class="wb-wire" stroke="url(#wbFlowL)" d="M278,108 C345,108 365,136 420,140"/>
        <path id="wbl3" class="wb-wire" stroke="url(#wbFlowL)" d="M278,174 C345,174 365,146 420,144"/>
        <path id="wbl4" class="wb-wire dash" stroke="url(#wbFlowL)" d="M278,238 C345,238 365,158 420,150"/>
        <path id="wbr1" class="wb-wire" stroke="url(#wbFlowR)" d="M580,136 C635,126 655,58 722,58"/>
        <path id="wbr2" class="wb-wire" stroke="url(#wbFlowR)" d="M580,140 C635,140 655,140 722,140"/>
        <path id="wbr3" class="wb-wire" stroke="url(#wbFlowR)" d="M580,146 C635,156 655,222 722,222"/>
        <circle class="wb-orb c1" r="3.4"><animateMotion dur="2.6s" repeatCount="indefinite"><mpath href="#wbl1"/></animateMotion></circle>
        <circle class="wb-orb c2" r="3.2"><animateMotion dur="3.1s" begin="0.7s" repeatCount="indefinite"><mpath href="#wbl2"/></animateMotion></circle>
        <circle class="wb-orb c3" r="3.0"><animateMotion dur="3.4s" begin="1.3s" repeatCount="indefinite"><mpath href="#wbl3"/></animateMotion></circle>
        <circle class="wb-orb c4" r="3.4"><animateMotion dur="2.8s" begin="0.4s" repeatCount="indefinite"><mpath href="#wbr1"/></animateMotion></circle>
        <circle class="wb-orb c5" r="3.2"><animateMotion dur="3.0s" begin="1.1s" repeatCount="indefinite"><mpath href="#wbr2"/></animateMotion></circle>
        <circle class="wb-orb c6" r="3.4"><animateMotion dur="2.9s" begin="1.8s" repeatCount="indefinite"><mpath href="#wbr3"/></animateMotion></circle>
      </svg>
      <div class="wb-topo-col left">
        <a class="wb-tnode ${gridstarSvc?.status==='connected'?'on':''}" href="#/tools">
          <div class="wtn-top"><span class="wtn-dot ${gridstarSvc?.status==='connected'?'ok':'warn'}"></span><b>GridStar 网格引擎</b><span class="wtn-tag pf-mono">:1313/5656</span></div>
          <div class="wtn-sub">${gridstarSvc?.status==='connected'?'在线运行':'未启动'} · ${remoteToolsTotal} 个 MCP 工具就绪</div>
        </a>
        <a class="wb-tnode ${httpOnline?'on':''}" href="#/tools">
          <div class="wtn-top"><span class="wtn-dot ${httpOnline?'ok':'info'}"></span><b>脏几何 / 托管端口</b><span class="wtn-tag pf-mono">:1314+</span></div>
          <div class="wtn-sub">${httpSvcs.length} 个动态封装服务 · ${httpOnline} 在线 · 自动暴露 MCP</div>
        </a>
        <a class="wb-tnode on" href="#/mesh?tab=part">
          <div class="wtn-top"><span class="wtn-dot info"></span><b>内网部件小模型</b><span class="wtn-tag">自适应训练</span></div>
          <div class="wtn-sub">支持自动上传标注数据集，部件识别持续增强</div>
        </a>
        <a class="wb-tnode ext" href="#/tools">
          <div class="wtn-top"><span class="wtn-dot"></span><b>求解器 &amp; 扩展 MCP</b><span class="wtn-tag">即插即用</span></div>
          <div class="wtn-sub">注册 MCP 与 Skill 即可零代码并入协同链路</div>
        </a>
      </div>
      <div class="wb-topo-core">
        <div class="wb-core-ring"></div>
        <div class="wb-core-inner">
          <div class="wb-core-k">MULTI-AGENT HUB</div>
          <div class="wb-core-t">智能编排中枢</div>
          <div class="wb-core-nums">
            <span><b>${enabledAgents}</b> 智能体</span>
            <span><b>${skillCount}</b> Skill</span>
          </div>
          <div class="wb-core-sub">感知 · 规划 · 反思 · 权限隔离</div>
        </div>
      </div>
      <div class="wb-topo-col right">
        <a class="wb-tnode on" href="#/knowledge?tab=graph">
          <div class="wtn-top"><span class="wtn-dot ok"></span><b>知识库 &amp; 知识图谱</b><span class="wtn-tag">${kbLibCount} 库</span></div>
          <div class="wtn-sub">沉淀 ${kbEntryCount} 条领域规范与图谱关联推理</div>
        </a>
        <a class="wb-tnode on" href="#/memory">
          <div class="wtn-top"><span class="wtn-dot info"></span><b>经验与参数记忆</b><span class="wtn-tag">${expCount+paramCount} 条</span></div>
          <div class="wtn-sub">${expCount} 条实战经验 · ${paramCount} 条参数基线实时召回</div>
        </a>
        <a class="wb-tnode ${pending.length?'warn-on':'on'}" href="#/memory?tab=pending">
          <div class="wtn-top"><span class="wtn-dot ${pending.length?'warn':'ok'}"></span><b>权限治理 &amp; 经验沉淀</b><span class="wtn-tag">越用越强</span></div>
          <div class="wtn-sub">待人工审批 ${pending.length} 条 · RBAC 分级授权审计</div>
        </a>
      </div>
    </div>
  </section>
  <div class="svc-big">${sv.items.map(svcCard).join('')}</div>
  <div class="stat-grid" style="margin-top:12px">${stats.map(s=>`<div class="stat-tile ${s[3]}"><div class="st-top"><div class="st-k">${esc(s[0])}</div><span class="st-trend">${s[3]==='amber'?'需处理':''}</span></div><div class="st-v">${s[1]}</div><div class="st-s"><span>${esc(s[2])}</span></div></div>`).join('')}</div>
  <div class="pf-split" style="margin-top:14px">
    <div class="pf-grid">
      <section class="pf-sec"><div class="pf-between"><h3>当前任务 · 网格生成进度</h3><div class="pf-row">${statusChip(running?.status||'draft')}<a class="btn tiny" href="#/mesh?task=${running?.task_id||''}">打开任务</a></div></div>
        ${running?`<div class="pf-mini" style="margin:4px 0 10px">${esc(running.task_id)} · ${esc(running.title)}</div>
        <div class="pf-progress"><i style="width:${Number(running.progress||0)}%"></i></div>
        <div class="pf-dag" style="margin-top:12px">${(stages.length?stages:[{stage_key:'import',name:'CAD 导入',status:'pending'}]).map(s=>`<div class="pf-node ${s.status}"><span class="nn">${esc(s.name||s.stage_key)}</span><span class="na">${esc(s.status)}</span></div>`).join('')}</div>`
        :`<div class="pf-empty">还没有任务。可由 02A 处理数模，或直接<a href="#/mesh?tab=status">新建网格任务</a>。</div>`}
        <div style="margin-top:12px"><div class="pf-between"><b style="font-size:12.5px">执行摘要</b></div>
          <div class="pf-feed" style="margin-top:6px">${(agentLog||[]).slice(-6).reverse().map(e=>`<div class="pf-evt"><span class="sq">${esc(e.agent||'')}</span><span>${esc(e.message||e.type||'')}</span></div>`).join('')||'<div class="pf-mini">暂无记录</div>'}</div></div>
        <div style="margin-top:12px"><b style="font-size:12.5px">阶段耗时</b><div class="pf-feed" style="margin-top:6px">${(stages||[]).map(s=>`<div class="pf-evt"><span class="ty">${esc(s.name)}</span><span>${esc(s.status)} · ${s.duration_ms||0}ms</span></div>`).join('')||'<div class="pf-mini">暂无阶段</div>'}</div></div>
      </section>
      <section class="pf-sec"><div class="pf-between"><h3>最近任务</h3><a class="src" href="#/mesh?tab=status">全部任务 →</a></div>
        <div data-plist="wb-tasks" data-psize="8"><table class="pf-tbl"><thead><tr><th>任务</th><th>优先级</th><th>状态</th><th>进度</th><th>更新</th></tr></thead><tbody>
        ${tasks.map(t=>`<tr><td><a href="#/mesh?task=${t.task_id}">${esc(t.task_id)}</a><div class="pf-mini">${esc(t.title)}</div></td><td>${esc(t.priority)}</td><td>${statusChip(t.status)}</td><td style="width:110px"><div class="pf-progress"><i style="width:${Number(t.progress||0)}%"></i></div><span class="pf-mini">${pct(t.progress)}</span></td><td>${esc(fmtTime(t.updated_at))}</td></tr>`).join('')||'<tr><td colspan="5"><div class="pf-empty">暂无任务</div></td></tr>'}
        </tbody></table></div></section>
    </div>
    <aside class="pf-grid">
      <section class="pf-sec"><div class="pf-between"><h3>阶段进度</h3><span class="pf-mini">${esc(running?.agent||'—')}</span></div>
        <div style="display:flex;flex-direction:column;gap:7px;margin-top:8px">${['CAD 导入','水密与自由边','自动分部件','表面网格','各向异性','体网格/外场','空间网格','质量与 CGNS 导出'].map((n,i)=>{const s=stages[i];return `<div class="pf-inline"><span class="pf-pill ${s?.status==='success'?'ok':s?.status==='running'?'info':s?.status==='failed'?'bad':''}" style="min-width:22px;justify-content:center">${i+1}</span><span style="font-size:12.5px;flex:1">${n}</span>${statusChip(s?.status||'pending')}</div>`}).join('')}</div></section>
      <section class="pf-sec"><div class="pf-between"><h3>待拍板</h3><span class="pf-pill warn">${pending.length}</span></div>
        ${pending.slice(0,4).map(a=>`<div class="pf-approval" style="margin-top:8px;padding:9px"><div class="t">${esc(a.title)}</div><div class="pf-mini">${a.module==='knowledge'?'知识库':'记忆'} · ${esc(a.rule||'')}</div><div class="pf-actions"><a class="btn tiny" href="#/${a.module==='knowledge'?'knowledge':'memory'}?tab=pending">查看</a>${can('approve')?`<button class="btn tiny primary" data-wb-approve="${a.uid}">批准</button><button class="btn tiny" data-wb-reject="${a.uid}">驳回</button>`:''}</div></div>`).join('')||'<div class="pf-empty" style="margin-top:8px">没有待审项</div>'}
      </section>
      <section class="pf-sec"><h3>快捷入口</h3><div style="display:flex;flex-direction:column;gap:6px;margin-top:8px">
        <a class="btn tiny" href="#/mesh?tab=progress">运行中任务</a><a class="btn tiny" href="#/chat?tab=topology">Agent 协作拓扑</a><a class="btn tiny" href="#/mesh?tab=part">分部件识别 / 训练</a><a class="btn tiny" href="#/knowledge?tab=pending">待审知识沉淀</a></div></section>
    </aside>
  </div>`;
  return {html, mount(root){
    const cmdInput=root.querySelector('#wb-cmd-input');
    const dispatchCmd=(text)=>{
      const q=(text||'').trim();
      if(!q){ toast('请先输入目标或问题','warn'); cmdInput?.focus(); return; }
      const pre=pageState('chat-prefill',{text:''});
      pre.text=q; pre.route='auto'; pre.autoSend=true;
      go('chat');
    };
    root.querySelector('#wb-cmd-go')?.addEventListener('click',()=>dispatchCmd(cmdInput?.value));
    cmdInput?.addEventListener('keydown',e=>{ if(e.key==='Enter'&&!e.isComposing){ e.preventDefault(); dispatchCmd(cmdInput.value); } });
    root.querySelector('#wb-cmd-cp')?.addEventListener('click',()=>emit('cfd-copilot-open',{prefill:(cmdInput?.value||'').trim()}));
    root.querySelectorAll('[data-wb-q]').forEach(b=>b.onclick=()=>dispatchCmd(b.dataset.wbQ));
    root.querySelectorAll('[data-start]').forEach(b=>b.onclick=async()=>{
      b.disabled=true; b.textContent='启动中…';
      try{ await post('/services/'+b.dataset.start+'/start'); toast('服务已连接，相关工具已解锁','ok'); render(); }
      catch(e){ toast('启动失败：'+esc(e.message),'err'); b.disabled=false; b.textContent='启动'; }
    });
    root.querySelectorAll('[data-stop]').forEach(b=>b.onclick=async()=>{ try{await post('/services/'+b.dataset.stop+'/stop'); toast('服务已停止',''); render();}catch(e){toast(esc(e.message),'err')} });
    root.querySelectorAll('[data-wb-approve]').forEach(b=>b.onclick=async()=>{try{await post('/approvals/'+b.dataset.wbApprove+'/approve',{});toast('已批准','ok');render();}catch(e){toast(esc(e.message),'err')}});
    root.querySelectorAll('[data-wb-reject]').forEach(b=>b.onclick=()=>{
      const uid=b.dataset.wbReject;
      const m=modal(`<h3>驳回待审项</h3>
        <div class="pf-sub" style="margin-top:6px">请填写驳回理由，便于后续追溯与改进沉淀质量。</div>
        <textarea class="pf-textarea" id="wb-rej-reason" rows="3" style="margin-top:10px;width:100%" placeholder="请输入驳回理由（必填）"></textarea>
        <div class="pf-actions" style="justify-content:flex-end;margin-top:12px">
          <button type="button" class="btn" data-x>取消</button>
          <button type="button" class="btn danger" data-ok>确认驳回</button>
        </div>`);
      const ta=m.el.querySelector('#wb-rej-reason');
      ta?.focus();
      m.el.querySelector('[data-x]').onclick=m.close;
      m.el.querySelector('[data-ok]').onclick=async()=>{
        const r=(ta?.value||'').trim();
        if(!r){ toast('请填写驳回理由','warn'); ta?.focus(); return; }
        try{ await post('/approvals/'+encodeURIComponent(uid)+'/reject',{reason:r}); m.close(); toast('已驳回',''); render(); }
        catch(e){ toast(esc(e.message),'err'); }
      };
    });
  }};
}

