/* 工具与服务（v3.46 按域拆分）：MCP 服务 / MCP 客户端 / Skill / 大模型 / 智能体 / 平台工具。
   本文件是编排器：取数 + 页面 HTML + 跨域共享助手（能力自检 capProbe / 能力守卫 guardEntry /
   新建对话框 newDialog / data-gate 兜底 applyGates / 整卡可点 cardClickHandler）。
   各域 handler 接线委托给六个域工厂（tools-clients/services/skills/llm/agents/platform），
   共享常量/助手/卡片渲染器在 tools-common.js（零闭包纯函数，同 defect-common.js 模式）。 */
import {get,post,patch,del,esc,chip,statusChip,toast,modal,confirmBox,fmtTime,state,can,icon,mountListPagers,onCleanup} from '../core.js';
import {mountPicker,tagChips,openEntityTags} from '../taxonomy.js';
import {applyGates} from '../ui.js';
import {svcCard,availHTML,tabs,groupHead,cardBox,clientCard,mcpCard,skillCard,agentCard,toolCard,providerCard,modelCard,ENTRY_IDS,EDIT_ATTR} from './tools-common.js';
import {makeClients} from './tools-clients.js';
import {makeServices} from './tools-services.js';
import {makeSkills} from './tools-skills.js';
import {makeLlm} from './tools-llm.js';
import {makeAgents} from './tools-agents.js';
import {makePlatformTools} from './tools-platform.js';

export default async function(q){
  // 旧深链兼容：?tab=tools / ?tab=new 都落到 MCP 服务；?tab=caps 落到 MCP 客户端
  const raw=q.tab||'services';
  const active=(raw==='tools'||raw==='new')?'services':(raw==='caps'?'clients':raw);
  const [sv,tools,clients,services,skills,logs]=await Promise.all([get('/services'),get('/tools'),get('/mcp/clients'),get('/mcp/services'),get('/skills'),get('/mcp/logs')]);
  state.services=sv.items;
  // 大模型配置中心 + 智能体注册表（独立 try：新模块异常不能拖垮整页）
  let providers=[],llmModels=[],agentList=[],agentCats=[],skillAll=[];
  try{ providers=(await get('/llm/providers')).items; }catch{}
  try{ llmModels=(await get('/llm/models?all=1')).items; }catch{}
  try{ const ar=await get('/agents/registry?all=1'); agentList=ar.items; agentCats=ar.categories; }catch{}
  // 编辑弹窗要能改停用中的 Skill，因此单独取全量（列表仍只显示启用项，口径不变）
  try{ skillAll=(await get('/skills?enabled_only=0')).items; }catch{ skillAll=skills.items; }
  const av=availHTML({tools:tools.items,services:services.items,skills:skillAll,svcs:sv.items});
  const html=`<div class="page-head"><div><div class="page-kicker"><i></i>07 · 知识与服务</div><h1 class="page-title">工具与服务</h1>
    <p class="page-sub">三软件服务状态 → 工具/Skill/MCP 可用性 → 挂载给智能体</p></div>
    <div class="head-tags">${chip(sv.connected+' / '+sv.items.length+' 服务已连接',sv.connected?'ok':'warn')}<button class="btn small primary" id="start-grid" data-gate="config">启动 GridStar</button></div></div>
  <!-- v3.22 与原型 07 同构：左三软件服务大卡 + 右可用性总览 -->
  <div class="tool-hero">
    <section class="card" style="border-top:3px solid #2b7be4">
      <div class="card-head"><div><h2 class="card-title">三软件服务</h2>
        <div class="pf-mini">状态实时校验；未连接服务的工具与业务按钮统一灰显</div></div>
        <div class="pf-row"><span class="pf-pill ${sv.connected?'ok':'warn'}" id="svc-summary">${sv.connected} / ${sv.items.length} 已连接</span></div></div>
      <div class="card-body"><div class="svc-big" id="svc-cards">${sv.items.map(svcCard).join('')}</div></div>
    </section>
    <section class="card">
      <div class="card-head"><div><h2 class="card-title">可用性总览</h2>
        <div class="pf-mini">服务状态变化后即时刷新</div></div>
        <span class="pf-pill info" id="avail-chip">${av.avail} / ${tools.items.length} 可用</span></div>
      <div class="card-body"><div class="tool-stat-grid" id="tool-stats">${av.stats}</div>
        <div class="soft-divider"></div><div class="quick-grid two" id="domain-avail">${av.doms}</div></div>
    </section>
  </div>
  ${!can('config')?`<div class="pf-empty" style="margin-bottom:12px">当前身份「${esc(state.me?.name||'')}」无 MCP/工具配置权限：可浏览全部配置；新增 / 编辑 / 启停 / 删除需平台管理员。<div style="margin-top:8px"><button class="btn small primary" type="button" id="tl-switch-admin">切换为管理员</button></div></div>`:''}
  <div class="pf-between" style="align-items:flex-end;gap:10px">
    <div style="flex:1 1 auto;min-width:0">${tabs(active,{services:services.items.length,clients:clients.items.length,skills:skills.items.length,llm:llmModels.length,agents:agentList.filter(a=>a.enabled).length})}</div>
    <div class="pf-row" style="flex:0 0 auto;padding-bottom:14px">
      <a class="btn small" href="#/governance?tab=monitor">服务监控 →</a>
      <button class="btn small" type="button" id="cap-probe" title="查看智能体当前能发现哪些能力（调试用）">能力自检</button>
    </div>
  </div>
  <div class="pf-pane ${active==='clients'?'active':''}" data-pane="clients">
    ${groupHead('MCP 客户端','注册外部 MCP 服务端并发现其工具；连接后远程工具立刻进入智能体可用能力清单。',
      '<button class="btn small primary" id="mc-new">＋ 新增 MCP 客户端</button><button class="btn small" id="mc-json">粘贴 mcpServers JSON</button>')}
    <section class="pf-sec"><div class="pf-between"><h3>已注册 MCP 客户端</h3><span class="pf-mini">${clients.items.length} 个</span></div>
    ${cardBox('tl-clients',6,clients.items.map(clientCard).join('')||'<div class="pf-empty">尚未注册客户端；GridStarAgent 在 5656。点本组标题右侧「＋ 新增 MCP 客户端」。</div>')}
    <div class="pf-mini" style="margin-top:8px">连接日志：</div><div class="pf-feed" style="margin-top:5px">${logs.items.slice(0,8).map(l=>`<div class="pf-evt"><span class="sq">${esc(fmtTime(l.ts))}</span><span class="ty">${esc(l.level)}</span><span>${esc(l.message)}</span></div>`).join('')}</div></section></div>
  <div class="pf-pane ${active==='services'?'active':''}" data-pane="services">
    ${groupHead('MCP 服务（服务端）','把平台能力发布成 MCP 服务；草稿不可被工具引用，发布后才能挂工具。',
      '<button class="btn small primary" id="ms-new">＋ 新建 MCP 服务</button>')}
    <section class="pf-sec">${cardBox('tl-services',8,services.items.map(mcpCard).join('')||'<div class="pf-empty">暂无 MCP 服务，点本组标题右侧「＋ 新建 MCP 服务」。</div>')}</section>
    <!-- 平台工具并入本页：工具就是挂在 MCP 服务上的能力，原「工具技能」「新建工具」两个页签因此删除 -->
    <section class="pf-sec" style="margin-top:12px">
      ${groupHead('平台工具（挂在 MCP 服务上）','可用性 = 工具启用 ∧ 所属服务 connected。新建工具只能选 published 服务，否则返回 MCP_NOT_PUBLISHED。',
        '<button class="btn small primary" id="nt-new">＋ 新建工具</button>')}
      <div class="pf-grid g2"><section><div class="pf-between"><b style="font-size:12px">网格域工具</b><span class="pf-mini">${tools.items.filter(t=>t.domain==='mesh').length} 个</span></div>
        ${cardBox('tl-mesh',8,tools.items.filter(t=>t.domain==='mesh').map(toolCard).join('')||'<div class="pf-empty">暂无网格域工具</div>')}</section>
      <section><div class="pf-between"><b style="font-size:12px">其他域工具</b><span class="pf-mini">${tools.items.filter(t=>t.domain!=='mesh').length} 个</span></div>
        ${cardBox('tl-other',8,tools.items.filter(t=>t.domain!=='mesh').map(toolCard).join('')||'<div class="pf-empty">暂无</div>')}</section></div>
      <div class="pf-mini" style="margin-top:8px">调用统一经 ToolExecutionService：Schema 校验 → 权限 → 配额 → adapter → 台账。GridStar 返回 <span class="pf-mono">{"result":"&lt;json&gt;"}</span> 需二次解析；恒定值/空返回按不可用处理（skipped+note），禁止重试。</div></section></div>
  <div class="pf-pane ${active==='skills'?'active':''}" data-pane="skills">
    ${groupHead('Skill','正文与步骤会被智能体真实加载并注入提示词；新增/修改/删除后下一轮对话立刻生效，无需重启。',
      '<button class="btn small primary" id="sk-new">＋ 新建 Skill</button><button class="btn small" id="sk-import-open">从磁盘导入 SKILL.md</button>')}
    <section class="pf-sec">
    <div class="pf-between"><h3>Skill 列表</h3><span class="pf-mini">${skills.items.length} 个 · 智能体每轮实时读取</span></div>
    <div class="pf-sub">Skill 不再是登记表：正文与步骤会被智能体真实加载并注入提示词。新增/修改/删除后<b>下一轮对话立刻生效</b>，无需重启。</div>
    ${cardBox('tl-skills',8,skills.items.map(skillCard).join('')||'<div class="pf-empty">暂无 Skill，点本组标题右侧「＋ 新建 Skill」。</div>')}</section></div>
  <div class="pf-pane ${active==='llm'?'active':''}" data-pane="llm">
    ${groupHead('大模型配置中心','服务商管连接与鉴权，模型管具体模型名。改完即生效，无需重启。',
      '<button class="btn small primary" id="lp-new">＋ 新增服务商</button><button class="btn small primary" id="lm-new">＋ 新增模型</button>')}
    <section class="pf-sec">
    <div class="pf-between"><h3>大模型配置</h3><span class="pf-mini">${providers.length} 服务商 · ${llmModels.length} 模型 · 改完即生效，无需重启</span></div>
    <div class="pf-sub">参考 GridStarAgent 两级结构：<b>服务商</b>管连接与鉴权（base_url / API Key / 协议），<b>模型</b>管具体模型名。对话模型供智能问答选择；向量模型供知识库建库选择。API Key 读出永远打码，保存时留 ******** 表示不改。</div>
    <h3 style="margin-top:10px">服务商</h3>
    ${cardBox('tl-providers',6,providers.map(p=>providerCard(p,llmModels)).join('')||'<div class="pf-empty">暂无服务商，点本组标题右侧「＋ 新增服务商」。</div>')}
    <h3 style="margin-top:12px">模型</h3>
    ${cardBox('tl-models',8,llmModels.map(modelCard).join('')||'<div class="pf-empty">暂无模型，点本组标题右侧「＋ 新增模型」。</div>')}
    <div id="llm-out" class="pf-mini" style="margin-top:8px"></div>
    <div class="pf-mini" style="margin-top:8px">「发现模型」调服务商 /models 列出可用模型名，勾选后一键添加为对话模型。向量模型保存后点「测试」自动探测维度。</div></section></div>
  <div class="pf-pane ${active==='agents'?'active':''}" data-pane="agents">
    ${groupHead('智能体注册表','给它挂工具与 Skill、写任务描述，它就按挂载范围干活；总调度可实时发现并委派子任务。',
      '<button class="btn small primary" id="ag-new">＋ 新建智能体</button>')}
    <section class="pf-sec">
    <div class="pf-between"><h3>智能体注册表</h3><span class="pf-mini">${agentList.length} 个 · 业务/功能两类 · 总调度可发现并委派</span></div>
    <div class="pf-sub">智能体是可管理实体：给它挂工具与 Skill、写任务描述，它就按挂载范围干活。<b>总调度智能体</b>能实时发现其他智能体并把子任务委派出去（call_agent），子智能体独立执行后回报结论。挂载为空 = 可用全平台能力；工具/Skill 删除后自动失效。</div>
    ${cardBox('tl-agents',8,agentList.map(a=>agentCard(a,llmModels)).join('')||'<div class="pf-empty">暂无智能体，点本组标题右侧「＋ 新建智能体」。</div>')}</section></div>`;
  return {html, mount(root){
    /* ===== v3.22 #67 能力自检（原型 07 页 openCapProbe 同口径）=====
       用户口径：能力发现是**功能实现**不做成栏目，但要能核对实现结果。
       所以做成页签行右侧一个「能力自检」按钮 → 弹窗，可选智能体 + 可选问题。
       后端 /capabilities?agent_id= 复用 agent_registry.filter_caps，
       与 loop.py 真实执行时的裁剪是同一份代码 → 自检看到的就是智能体真能用的。 */
    const capProbe=()=>{
      document.querySelectorAll('#modals .pf-overlay').forEach(w=>{
        const h=w.querySelector('h3'); if(h&&h.textContent==='能力自检') w.remove();
      });
      const opts='<option value="">全部能力（不限定智能体）</option>'+agentList.filter(a=>a.enabled).map(a=>{
        const scope=(a.tools.length||a.skills.length)?`${a.tools.length} 工具 / ${a.skills.length} Skill`:'全平台能力';
        return `<option value="${esc(a.agent_id)}">${esc(a.name)}（${scope}）</option>`;
      }).join('');
      const m=modal(`<h3>能力自检</h3>
        <div class="pf-sub">智能体每轮实时读取挂载的 MCP 工具与 Skill，不缓存；此处仅用于核对实现结果。</div>
        <div class="pf-row" style="gap:8px;margin:10px 0;align-items:flex-end;flex-wrap:wrap">
          <label class="field" style="flex:0 0 260px;margin:0"><span>智能体</span><select class="pf-select" id="cp-agent">${opts}</select></label>
          <label class="field" style="flex:1 1 220px;margin:0"><span>问题（可选，用于命中匹配）</span><input class="pf-input" id="cp-q" placeholder="如：导弹 弹身 水密"></label>
          <button class="btn small primary" type="button" id="cp-run">重新发现</button></div>
        <div id="cp-out"><div class="pf-empty">正在发现能力…</div></div>
        <div class="pf-actions" style="justify-content:flex-end;margin-top:10px"><button class="btn primary" data-x>关闭</button></div>`,{wide:true});
      const out=m.el.querySelector('#cp-out');
      const run=async()=>{
        const aid=m.el.querySelector('#cp-agent').value, qq=m.el.querySelector('#cp-q').value.trim();
        out.innerHTML='<div class="pf-empty">正在发现能力…</div>';
        try{
          const d=await get('/capabilities?top_tools=500'+(aid?'&agent_id='+encodeURIComponent(aid):'')+(qq?'&q='+encodeURIComponent(qq):''));
          const ag=d.agent;
          const head=ag?`<div class="pf-row" style="flex-wrap:wrap;margin-bottom:8px">${chip(ag.name,'info')}${chip(ag.category_label||'')}
            ${ag.is_dispatcher?chip('总调度','ok'):''}${chip(ag.mounted_tools||ag.mounted_skills?`挂载 ${ag.mounted_tools} 工具 / ${ag.mounted_skills} Skill`:'全平台能力',ag.mounted_tools||ag.mounted_skills?'':'ok')}</div>`:'';
          const tl=(d.tools||[]).map(t=>`<tr><td><b>${esc(t.label||t.tool_id)}</b><div class="pf-mini pf-mono">${esc(t.tool_id)}</div></td>
            <td>${chip(t.domain||'—')}<div class="pf-mini">${esc(t.category||'')}</div></td>
            <td class="pf-mini">${esc(t.mcp_service_id||'—')}</td><td>${t.enabled?chip('启用','ok'):chip('停用','')}</td></tr>`).join('')
            ||'<tr><td colspan="4"><div class="pf-empty">该智能体挂载范围内没有平台工具</div></td></tr>';
          const rl=(d.remote_tools||[]).map(t=>`<tr><td><b>${esc(t.label||t.remote_name)}</b><div class="pf-mini pf-mono">${esc(t.remote_name||t.tool_id)}</div></td>
            <td class="pf-mini">${esc(t.client_name||t.client_id||'—')}</td><td>${chip(t.domain||'—')}</td><td>${t.enabled?chip('启用','ok'):chip('停用','')}</td></tr>`).join('')
            ||'<tr><td colspan="4"><div class="pf-empty">无可用远程 MCP 工具</div></td></tr>';
          const sl=(d.skills||[]).map(s=>`<tr><td><b>${esc(s.name)}</b><div class="pf-mini pf-mono">${esc(s.skill_id)} · v${esc(s.version||'1.0.0')}</div></td>
            <td class="pf-mini">${esc(s.trigger||'—')}</td><td>${(s.content||'').length?chip((s.content||'').length+' 字','ok'):chip('仅描述','warn')}</td></tr>`).join('')
            ||'<tr><td colspan="3"><div class="pf-empty">该智能体挂载范围内没有 Skill</div></td></tr>';
          const matched=(d.matched_skills||[]).map(s=>chip(s.name,'ok')).join('')||'<span class="pf-mini">本次问题未命中 Skill 触发词</span>';
          out.innerHTML=head+`<div class="tool-stat-grid" style="grid-template-columns:repeat(4,minmax(0,1fr))">
            ${[['平台工具',(d.tools||[]).length],['远程 MCP 工具',(d.remote_tools||[]).length],['Skill',(d.skills||[]).length],['命中 Skill',(d.matched_skills||[]).length]]
              .map(x=>`<div class="tool-stat"><div class="k">${x[0]}</div><div class="v">${x[1]}</div></div>`).join('')}</div>
            <div class="pf-mini" style="margin-top:8px">问题命中 Skill：${matched}</div>
            ${(d.degraded||[]).length?`<div class="pf-mini" style="margin-top:6px">${chip('降级：'+d.degraded.join('/'),'warn')}</div>`:''}
            <div class="soft-divider"></div>
            <b style="font-size:12px">平台工具</b>
            <div style="max-height:200px;overflow:auto;margin-top:5px"><table class="pf-tbl"><thead><tr><th>工具</th><th>域 / 分类</th><th>MCP 服务</th><th>状态</th></tr></thead><tbody>${tl}</tbody></table></div>
            <b style="font-size:12px;display:block;margin-top:10px">远程 MCP 工具（客户端发现）</b>
            <div style="max-height:180px;overflow:auto;margin-top:5px"><table class="pf-tbl"><thead><tr><th>工具</th><th>来源客户端</th><th>域</th><th>状态</th></tr></thead><tbody>${rl}</tbody></table></div>
            <b style="font-size:12px;display:block;margin-top:10px">Skill</b>
            <div style="max-height:180px;overflow:auto;margin-top:5px"><table class="pf-tbl"><thead><tr><th>Skill</th><th>触发词</th><th>正文</th></tr></thead><tbody>${sl}</tbody></table></div>`;
        }catch(e){ out.innerHTML='<div class="pf-empty">发现失败：'+esc(e.message)+'</div>'; }
      };
      m.el.querySelector('#cp-run').onclick=run;
      m.el.querySelector('#cp-agent').onchange=run;
      m.el.querySelectorAll('[data-x]').forEach(b=>b.onclick=m.close);
      run();
    };
    root.querySelector('#cap-probe')?.addEventListener('click',capProbe);

    /* ===== v3.25 #72 新增入口权限守卫（布局回归页签内，功能必须真能点开）=====
       为什么用**捕获阶段**监听器而不是改每个按钮的 onclick：
         ① 这些入口的点击逻辑分散在 9 处 addEventListener 里，逐个包一层会改 9 段业务代码；
         ② 捕获阶段先于目标阶段执行，stopImmediatePropagation() 能把后续所有监听器一起拦下，
            一处代码覆盖全部入口，新增表单本身一行都不用动（解耦口径）。
       有权限 → 直接 return，事件照常走到原来的新增弹窗；
       无权限 → 拦下事件，弹「切换为管理员并新增」，让人知道功能在、只是要换身份。
       ⚠ 入口按钮因此**不能标 data-gate**：applyGates 会把它 disabled，
         而 disabled 的按钮连 click 都不派发，守卫根本没机会执行。 */
    const guardEntry=(id)=>{
      const b=root.querySelector('#'+id); if(!b) return;
      b.addEventListener('click',(ev)=>{
        if(can('config')) return;                 // 有权限：放行，走原新增逻辑
        ev.preventDefault(); ev.stopImmediatePropagation();
        const label=(b.textContent||'新增').replace(/^[＋+\s]+/,'').trim();
        /* 幂等：清理必须紧邻 modal()（平台 modal 是 append 式可堆叠） */
        document.querySelectorAll('#modals .pf-overlay').forEach(w=>{
          const h=w.querySelector('h3'); if(h&&h.textContent==='需要平台管理员权限') w.remove();
        });
        const m=modal(`<h3>需要平台管理员权限</h3>
          <div class="pf-sub">「${esc(label)}」功能已就绪，当前身份「${esc(state.me?.name||'')}」无 MCP/工具配置权限。切换为管理员后可继续，已有数据不受影响。</div>
          <div class="pf-actions" style="justify-content:flex-end;margin-top:10px"><button class="btn" data-x>取消</button><button class="btn primary" data-sw>切换为管理员并新增</button></div>`);
        m.el.querySelector('[data-x]').onclick=m.close;
        m.el.querySelector('[data-sw]').onclick=async()=>{
          try{ await post('/users/switch',{user_id:'u-admin'}); toast('已切换为平台管理员','ok'); location.reload(); }
          catch(e){ toast(esc(e.message),'err'); }
        };
      },true);
    };
    ENTRY_IDS.forEach(guardEntry);

    /* ===== v3.21 新增表单统一改弹窗 =====
       每个分组标题右侧一个「＋新增」按钮 → 打开对应弹窗，弹窗内挂统一分类选择器。
       原来常驻右侧 aside 表单：① 页面很长要滑动；② 分类选择器被同名局部函数遮蔽而失效。
       现在分类选择器在每个弹窗内独立 mountPicker（taxonomy.js 的那个），互不影响。 */
    const newDialog=(title,bodyHtml,onOk,opts={})=>{
      // 幂等：清理必须紧邻 modal()（平台 modal 可堆叠）
      document.querySelectorAll('#modals .pf-overlay').forEach(w=>{
        const h=w.querySelector('h3'); if(h&&h.textContent===title) w.remove();
      });
      const m=modal(`<h3>${title}</h3>${bodyHtml}
        <div style="margin-top:10px"><b style="font-size:12px">分类（全平台共用，与知识库/记忆/MCP/Skill/智能体同一套）</b><div id="nd-tax" style="margin-top:4px"></div></div>
        <div id="nd-out" class="pf-mini" style="margin-top:8px"></div>
        <div class="pf-actions" style="justify-content:flex-end;margin-top:10px"><button class="btn" data-x>取消</button>${opts.extra||''}<button class="btn primary" data-ok>${opts.okText||'创建'}</button></div>`,{wide:true});
      m.el.querySelector('[data-x]').onclick=m.close;
      let ctl=null;
      mountPicker(m.el.querySelector('#nd-tax'),{compact:true}).then(c=>{ctl=c;}).catch(()=>{
        m.el.querySelector('#nd-tax').innerHTML='<div class="pf-mini">分类加载失败（不影响创建）</div>';
      });
      m.el.querySelector('[data-ok]').onclick=()=>onOk(m,()=>ctl?ctl.getSelected():[]);
      if(opts.onMount) opts.onMount(m);
      return m;
    };

    /* ===== v3.46 各域 handler 接线委托给域工厂 =====
       ctx 属性名与原 mount 闭包变量同名，工厂内 handler 体逐字搬移零改动。
       注册顺序按域分组（原为交错）；各 handler 多为 onclick 单绑或独立元素 addEventListener，
       guardEntry 走捕获阶段先于目标阶段，故分组不改变事件语义。 */
    makeClients({root,clients,newDialog});
    makeServices({root,services,newDialog});
    makeSkills({root,skillAll,newDialog});
    makeLlm({root,providers,llmModels});
    makeAgents({root,agentList,agentCats,llmModels,newDialog});
    makePlatformTools({root,tools,services,newDialog});

    /* v3.22 权限口径改为原型 data-gate：所有需 config 的**行内操作**按钮都渲染出来并标 data-gate="config"，
       由 applyGates 统一灰显加锁（disabled + .pf-gated + title）。
       原来是 can('config')?btn:'' 直接不渲染，用户看不到功能存在（「怎么都没有新增的功能了」）。
       这里保留一段行内兜底：给没标 data-gate 的历史行内操作（启停/发布）补门禁，防止漏标。
       ⚠ v3.25 #72 例外：**新增入口**（ENTRY_IDS）不走 data-gate，改由上面的 guardEntry 在点击时判权限。
         原因是 disabled 的按钮连 click 都不派发，灰显入口等于功能不可达；
         入口必须永远可点，无权限时给出「切换为管理员」的明确出路。 */
    root.querySelectorAll('[data-start],[data-stop],[data-restart],[data-toggle],[data-cstop],[data-pub]').forEach(b=>{
      if(!b.hasAttribute('data-gate')) b.setAttribute('data-gate','config');
    });
    applyGates(root);
    /* 无权限时给一次明确指引：切到管理员身份即可操作（原型 client-switch-admin 同口径） */
    const swAdmin=root.querySelector('#tl-switch-admin');
    if(swAdmin) swAdmin.onclick=async()=>{
      try{ await post('/users/switch',{user_id:'u-admin'}); toast('已切换为平台管理员','ok'); location.reload(); }
      catch(e){ toast(esc(e.message),'err'); }
    };
    /* v3.26 整卡点击 = 触发对应编辑按钮（打开同一个编辑弹窗）。
       编辑按钮可能被 applyGates disabled（无 config 权限），disabled 按钮 .click() 不派发事件，
       所以临时解锁 → 触发 → 还原，保证任何身份都能打开编辑弹窗查看内容。 */
    const cardClickHandler=ev=>{
      if(ev.target.closest('button,a,input,select,label,summary,details,.tr-r,.client-actions')) return;
      const card=ev.target.closest('[data-card-click]'); if(!card) return;
      const [kind]=card.dataset.cardClick.split(':');
      const attr=EDIT_ATTR[kind]; if(!attr) return;
      const btn=card.querySelector(`[${attr}]`); if(!btn) return;
      const wasDisabled=btn.disabled, wasGated=btn.classList.contains('pf-gated');
      if(wasDisabled){ btn.disabled=false; btn.classList.remove('pf-gated'); }
      btn.click();
      if(wasDisabled){ btn.disabled=true; if(wasGated) btn.classList.add('pf-gated'); }
    };
    root.addEventListener('click',cardClickHandler);
    onCleanup(()=>root.removeEventListener('click',cardClickHandler));
  }};
}
