/* 工具与服务页·共享常量/助手/卡片渲染器（v3.46 自 tools.js 搬移）。
   全部是零闭包依赖的模块级纯函数/常量（同 defect-common.js 模式）：只依赖 core/taxonomy
   的导入与彼此，不依赖页面 mount 的可变状态。tools.js 编排器与六个域工厂共用。 */
import {esc,chip,icon,fmtTime} from '../core.js';
import {tagChips} from '../taxonomy.js';

export const SVC_META={
  geom:    {ic:'server', name:'CAD 几何', cls:''},
  gridstar:{ic:'grid',   name:'GridStar', cls:'mesh'},
  grid:    {ic:'grid',   name:'GridStar', cls:'mesh'},
  solver:  {ic:'bot',    name:'求解计算', cls:'solver'},
};
export const SVC_STATE={connected:'已连接',starting:'启动中',stopped:'未启动',error:'异常',not_implemented:'未接入'};
export const DOMAIN_LABEL={geometry:'CAD 导入与几何',mesh:'网格生成',solver:'求解计算'};
/* 工具可用性直接读后端 /tools 给的 available 字段，**不在前端重算**。
   原因：工具的 mcp_service_id 是 MCP 服务 id（svc-gridstar），
   而 /services 的 service_id 是软件服务 id（gridstar），两套 id 不同名；
   前端自己按 id 匹配会全判成不可用（实测 0/12，后端权威口径是 12/12）。
   后端已有唯一判定，前端只展示 → 解耦且口径不会漂移。 */
export const toolAvailable=t=>!!t.available;
/* 单张服务大卡：与原型 svcCard 同结构（图标 + 名称 + 状态徽标 + 软件/版本/端口 + KV + 三按钮 + 监控） */
export function svcCard(s){
  const meta=SVC_META[s.service_id]||{ic:'server',name:s.name,cls:''};
  const conn=s.status==='connected', planned=!s.integrated;
  const dis=planned?'disabled':'';
  return `<article class="svc-card ${s.status}"><div class="sc-body">
    <div class="svc-card-top"><div class="svc-ic ${meta.cls}">${icon(meta.ic,20)}</div>
      <div class="svc-title"><div class="svc-name">${esc(meta.name)} <span class="svc-state ${s.status}">${SVC_STATE[s.status]||esc(s.status)}</span></div>
        <div class="svc-soft">${esc(s.software||'—')} · v${esc(s.version||'—')} · :${s.port||'—'}${planned?' · 规划中':''}</div></div></div>
    <div class="svc-kv"><span class="k">PID</span><span class="v">${esc(s.pid||'—')}</span>
      <span class="k">运行时长</span><span class="v">${esc(s.uptime||'—')}</span>
      <span class="k">端点</span><span class="v">${s.endpoint?esc(s.endpoint):'<span class="faint">未接入</span>'}</span></div>
    <div class="svc-actions">
      <button class="btn tiny ${conn?'':'primary'}" type="button" data-start="${s.service_id}" data-gate="config" ${planned||conn?'disabled':''}>启动</button>
      <button class="btn tiny" type="button" data-stop="${s.service_id}" data-gate="config" ${conn?'':'disabled'}>停止</button>
      <button class="btn tiny" type="button" data-restart="${s.service_id}" data-gate="config" ${dis}>重启</button>
      <span class="grow"></span>${s.service_id==='gridstar'?'<button class="btn tiny ghost" type="button" id="runtime-cfg" data-gate="config" title="配置程序路径、后端 HTTP 地址与 MCP 端口">运行配置</button>':''}<a class="btn tiny ghost" href="#/governance?tab=monitor">监控</a></div>
  </div></article>`;
}
/* 可用性总览：四格总数 + 分域可用（原型 renderStats 同口径） */
export function availHTML(d){
  const avail=d.tools.filter(t=>toolAvailable(t)).length;
  const pub=d.services.filter(m=>m.status==='published').length;
  const skOn=d.skills.filter(s=>s.enabled!==0).length;
  const stats=[['工具总数',d.tools.length],['当前可用',avail],
               ['已发布 MCP',pub+'/'+d.services.length],['启用 Skill',skOn]];
  const doms=['geometry','mesh'].map(k=>{
    const list=d.tools.filter(t=>t.domain===k), ok=list.filter(t=>toolAvailable(t)).length;
    const tone=ok===list.length&&list.length?'ok':ok?'warn':'bad';
    return `<div class="tool-stat"><div class="k">${DOMAIN_LABEL[k]} <span class="pf-dot ${tone}"></span></div>
      <div class="v" style="font-size:15px">${ok}<small style="font-size:10px;color:var(--muted,#8a97a6)"> / ${list.length}</small></div></div>`;
  }).join('');
  return {avail,
    stats:stats.map(x=>`<div class="tool-stat"><div class="k">${x[0]}</div><div class="v">${x[1]}</div></div>`).join(''),
    doms};
}

/* v3.21 页签精简（用户口径）：
   - 删「工具技能」：MCP 与 Skill 本身就是工具技能，重复栏目；
   - 删「新建工具」：每个分组各自有新增入口，不需要单独一个新建页；
   - 删「能力发现」：能力发现是**功能实现**（智能体每轮自动发现挂在身上的 MCP/Skill 并调用），
     不该做成一个要人手动点「发现」的展示栏目。后端 /capabilities 与 chat 的能力注入保持不变。
   平台工具（/tools）的清单/启停/编辑/删除/新增迁到「MCP 服务」页签下半，
   因为平台工具就是挂在 MCP 服务上的能力，放一起才是同一件事。 */
export function tabs(a,counts){
  const c=counts||{};
  return `<div class="pf-tabs">${[['mcp','MCP 与工具'],['skills','Skill'],['llm','大模型'],['agents','智能体']]
    .map(x=>`<div class="pf-tab ${a===x[0]?'active':''}" data-tab="${x[0]}">${x[1]}${c[x[0]]!=null?`<span class="tb-count">${c[x[0]]}</span>`:''}</div>`).join('')}</div>`;
}
/* 分组标题：新增按钮统一放在各自分组标题最右侧（与知识库/记忆页同一处理） */
export function groupHead(title,sub,btn){
  return `<div class="pf-between" style="margin-bottom:8px"><div><h3 style="margin:0">${title}</h3>${sub?`<div class="pf-mini" style="margin-top:3px">${sub}</div>`:''}</div><div class="pf-row" style="flex-wrap:wrap">${btn||''}</div></div>`;
}

/* ===== v3.24 #70 列表全面卡片化（用户口径：「他应该以卡片的形式存在，这样才方便我们看」）=====
   原来 MCP 客户端 / MCP 服务 / Skill / 智能体 / 平台工具全是 pf-tbl 表格，
   原型 07 用的是 .client-card / .mcp-row / .skill-card / .tool-row 卡片。
   这些类平台 v3.css **早就有**（从原型拷过来的），所以只换 DOM 结构、不新增 CSS。
   分页仍走 core.js mountListPagers：它认 .pf-card-grid 容器，卡片流照样能翻页。 */
export const TR_LABEL={sse:'SSE',http:'Streamable HTTP',stdio:'stdio'};
export const domLabel=d=>DOMAIN_LABEL[d]||d||'—';

/* MCP 客户端卡片：名称+状态+传输 / 描述 / 端点行 / 工具统计 + 宽屏双栏工具管理器入口 */
export function clientCard(c){
  const on=c.status==='connected'&&c.enabled!==0;
  const st=c.enabled===0?chip('已停用','gray'):(c.status==='connected'?chip('已连接','green'):chip('连接失败','red'));
  const tools=c.tools||[];
  const enCnt=c.tools_enabled??tools.length;
  const roCnt=tools.filter(t=>typeof t==='object'&&t.readonly).length;
  return `<div class="client-card ${on?'':'off'}" data-client-card="${esc(c.client_id)}" data-card-click="mc:${esc(c.client_id)}">
    <div class="client-head"><div style="min-width:0">
      <div class="client-name">${esc(c.name)}${st}${chip(TR_LABEL[c.transport]||c.transport||'—','gray')}</div>
      <div class="client-desc">${c.description?esc(c.description):'<span style="color:#a6b3c1">未填写描述</span>'}</div></div>
      <div class="client-actions">
        ${tools.length?`<button class="btn tiny primary" type="button" data-mc-tools="${esc(c.client_id)}">管理工具 (${tools.length})</button>`:''}
        <button class="btn tiny" type="button" data-test="${esc(c.client_id)}">重连扫描</button>
        <button class="btn tiny" type="button" data-gate="config" data-mc-edit="${esc(c.client_id)}">编辑</button>
        <button class="btn tiny" type="button" data-gate="config" data-mc-tags="${esc(c.client_id)}" data-nm="${esc(c.name)}">分类</button>
        <button class="btn tiny" type="button" data-gate="config" data-cstop="${esc(c.client_id)}">停止</button>
        <button class="btn tiny" type="button" data-gate="config" data-mc-del="${esc(c.client_id)}">删除</button></div></div>
    <div class="client-target">${esc(c.transport||'远程')} · ${esc(c.endpoint||'—')}${c.auth&&c.auth!=='none'?' · 鉴权 '+esc(c.auth):''} · 更新 ${esc(fmtTime(c.updated_at||c.created_at))}</div>
    <div class="client-meta">${chip('发现 '+tools.length+' 个工具','blue')}<span data-mc-enabled-cnt="${esc(c.client_id)}">${chip(enCnt+' 启用','gray')}</span>${roCnt?chip(roCnt+' 只读','teal'):''}${tagChips(c.facet_tags)}</div>
  </div>`;
}
/* MCP / HTTP 直调服务卡片：名称+发布态+协议+端口可达 / 后端端点 + 自动封装 MCP 地址 / 操作栏 */
export function mcpCard(s){
  const pub=s.status==='published';
  const isHttp=(s.protocol||'mcp')==='http-rpc';
  const reach=s.reachable?chip('端口在线','green'):chip('端口未通','gray');
  const gwPath=s.gateway_mcp_path||(`/mcp/${s.service_id}/mcp`);
  const gwUrl=(typeof location!=='undefined'&&location.origin&&location.origin!=='null')?(location.origin+gwPath):gwPath;
  return `<div class="mcp-row" data-card-click="ms:${esc(s.service_id)}">
    <div class="mh"><span class="mn">${esc(s.name)}</span>${pub?chip('已发布','green'):chip('草稿','amber')}${isHttp?chip('HTTP 直调 + 动态MCP','teal'):chip('MCP','blue')}${reach}</div>
    <div class="me"><span>后端：${esc(s.endpoint||'—')}</span>${pub?`<div class="pf-mini" style="margin-top:3px;display:flex;align-items:center;gap:6px;flex-wrap:wrap"><span>标准 MCP：<code class="pf-mono">${esc(gwUrl)}</code></span><button class="btn tiny ghost" type="button" data-copy-mcp="${esc(gwUrl)}" style="padding:1px 6px">复制 MCP</button></div>`:''}</div>
    <div class="mm">${chip(domLabel(s.domain),'blue')}${chip('v'+(s.version||'1.0.0'),'gray')}<span data-ms-cnt="${esc(s.service_id)}">${chip((s.tools_count||0)+' 个工具','gray')}</span>${tagChips(s.facet_tags)}
      <span class="grow"></span>
      ${pub?'':`<button class="btn tiny primary" type="button" data-gate="config" data-pub="${esc(s.service_id)}">发布服务</button>`}
      <button class="btn tiny ${pub?'primary':''}" type="button" data-ms-tools="${esc(s.service_id)}">管理工具 (${s.tools_count||0})</button>
      <button class="btn tiny" type="button" data-gate="config" data-ms-sync="${esc(s.service_id)}">扫描同步</button>
      <button class="btn tiny" type="button" data-gate="config" data-ms-edit="${esc(s.service_id)}">编辑</button>
      <button class="btn tiny" type="button" data-gate="config" data-ms-tags="${esc(s.service_id)}" data-nm="${esc(s.name)}">改分类</button>
      <button class="btn tiny" type="button" data-gate="config" data-ms-del="${esc(s.service_id)}">删除</button></div></div>`;
}
/* Skill 卡片（原型 skill-card）：名称+描述+启用态 / 域·触发·版本·文件包数量 / 查看文件·编辑·启停·删除 */
export function skillCard(s){
  const on=s.enabled!==0;
  const fc=Number(s.file_count||0);
  const srcChip=s.source==='upload'?chip('上传包','teal'):(s.source==='file'?chip('文件包','amber'):'');
  const fileChip=fc>1?chip(`📁 ${fc} 个文件`,'blue'):'';
  return `<div class="skill-card" data-card-click="sk:${esc(s.skill_id)}">
    <div class="sh"><div style="min-width:0"><div class="sn">${esc(s.name)}</div>
      <div class="sd">${esc(s.description||'未填写描述')}</div></div>
      ${on?chip('已启用','green'):chip('已停用','gray')}</div>
    <div class="sm">${chip(domLabel(s.domain),'blue')}${chip('v'+(s.version||'1.0.0'),'gray')}${chip('触发：'+(s.trigger||'—'),'gray')}
      ${fileChip}${s.has_content?chip('正文 '+(s.content||'').length+' 字','green'):chip('仅描述','amber')}
      ${(s.steps||[]).length?chip(s.steps.length+' 步骤','gray'):''}
      ${srcChip}${tagChips(s.facet_tags)}
      <span class="grow"></span>
      <button class="btn tiny primary" type="button" data-sk-view="${esc(s.skill_id)}">${fc>1?`查看文件 (${fc})`:'查看'}</button>
      <button class="btn tiny" type="button" data-gate="config" data-sk-edit="${esc(s.skill_id)}">编辑</button>
      <button class="btn tiny" type="button" data-gate="config" data-sk-toggle="${esc(s.skill_id)}" data-on="${on?0:1}">${on?'停用':'启用'}</button>
      <button class="btn tiny" type="button" data-gate="config" data-sk-del="${esc(s.skill_id)}">删除</button></div></div>`;
}
/* 智能体卡片（原型 renderAgents 的 tool-row）：名称+总调度/内置+类别+启用态 / 任务描述 / 分类 / 三路挂载范围与模型 */
export function agentCard(a,llmModels){
  const m=llmModels.find(x=>x.model_id===a.model_id);
  const tMode=a.tools_mode||'mounted', sMode=a.skills_mode||'mounted', kMode=a.knowledge_mode||'mounted';
  const tTxt=tMode==='all'?(a.is_dispatcher?'工具:全平台(只读)':'工具:全平台'):`工具:${(a.tools||[]).length}`;
  const sTxt=sMode==='all'?'Skill:全平台':`Skill:${(a.skills||[]).length}`;
  const kTxt=(a.rag_mode==='off')?'知识库:关闭':(kMode==='all'?'知识库:全平台':`知识库:${(a.knowledge_libs||[]).length}`);
  return `<div class="tool-row ${a.enabled?'':'locked'}" data-card-click="ag:${esc(a.agent_id)}">
    <div><div class="tr-name">${esc(a.name)}${a.is_dispatcher?chip('总调度','violet'):''}${a.builtin?chip('内置','blue'):''}
      <span class="cn">${esc(a.category_label||a.category)}</span>
      <span class="tr-state ${a.enabled?'ok':'off'}">${a.enabled?'启用':'已停用'}</span></div>
      <div class="tr-d">${esc(a.description||'未填写任务描述')}</div>
      <div class="chips-wrap" style="margin-top:3px">${tagChips(a.tags)}</div>
      <div class="tr-m"><span>${esc(tTxt)} · ${esc(sTxt)} · ${esc(kTxt)}</span><span>模型：${esc(m?(m.label||m.api_model):'默认')}</span></div></div>
    <div class="tr-r">
      <button class="btn tiny" type="button" data-gate="config" data-ag-edit="${esc(a.agent_id)}">编辑</button>
      <button class="btn tiny" type="button" data-gate="config" data-ag-toggle="${esc(a.agent_id)}" data-on="${a.enabled?0:1}">${a.enabled?'停用':'启用'}</button>
      ${a.builtin?'':`<button class="btn tiny" type="button" data-gate="config" data-ag-del="${esc(a.agent_id)}">删除</button>`}</div></div>`;
}
/* 平台工具卡片：工具名+id+可用态+后端来源 / 描述 / 分类 / 启停·测试·参数·编辑·删除 */
export function toolCard(t){
  const ok=toolAvailable(t);
  const protoChip=t.service_protocol==='http-rpc'?chip('HTTP直调','teal'):'';
  const svcHint=t.service_endpoint?`${t.service_name||''} (${t.service_endpoint})`:domLabel(t.domain);
  const pCnt=Object.keys((t.schema&&t.schema.properties)||{}).length;
  return `<div class="tool-row ${ok?'':'locked'}" data-card-click="nt:${esc(t.tool_id)}">
    <div><div class="tr-name">${esc(t.label||t.tool_id)}${protoChip}<span class="tr-state ${ok?'ok':'off'}">${ok?'可用':'灰显'}</span></div>
      <div class="tr-d">${esc(t.description||'')}</div>
      <div class="chips-wrap" style="margin-top:3px">${tagChips(t.facet_tags)}</div>
      <div class="tr-m"><span>${esc(t.tool_id)}</span><span>参数 ${pCnt} 个</span><span>${esc(svcHint)}</span></div></div>
    <div class="tr-r">
      <button class="btn tiny" type="button" data-gate="config" data-toggle="${esc(t.tool_id)}">${t.enabled?'停用':'启用'}</button>
      <button class="btn tiny primary" type="button" data-gate="config" data-tool-test="${esc(t.tool_id)}">测试</button>
      <button class="btn tiny" type="button" data-schema="${esc(t.tool_id)}">参数</button>
      <button class="btn tiny" type="button" data-gate="config" data-tool-edit="${esc(t.tool_id)}">编辑</button>
      <button class="btn tiny" type="button" data-gate="config" data-tool-del="${esc(t.tool_id)}">删除</button></div></div>`;
}
/* 服务商卡片（原型 lp-list 的 tool-row）：名称+协议+启用态 / BaseURL·Key·挂几个模型 */
export function providerCard(p,models){
  const used=models.filter(m=>m.provider_id===p.provider_id).length;
  return `<div class="tool-row ${p.enabled?'':'locked'}" data-card-click="lp:${esc(p.provider_id)}">
    <div><div class="tr-name">${esc(p.name)}${p.is_default?chip('默认','teal'):''}
      <span class="cn">${p.api==='anthropic'?'Anthropic':'OpenAI 兼容'}</span>
      <span class="tr-state ${p.enabled?'ok':'off'}">${p.enabled?'启用':'已停用'}</span></div>
      <div class="tr-d"><span class="pf-mono">${esc(p.base_url)}</span> · Key ${esc(p.api_key||'（免鉴权）')} · 挂 ${used} 个模型</div></div>
    <div class="tr-r">
      <button class="btn tiny" type="button" data-gate="config" data-lp-discover="${esc(p.provider_id)}">发现模型</button>
      <button class="btn tiny" type="button" data-gate="config" data-lp-edit="${esc(p.provider_id)}">编辑</button>
      <button class="btn tiny" type="button" data-gate="config" data-lp-toggle="${esc(p.provider_id)}" data-on="${p.enabled?0:1}">${p.enabled?'停用':'启用'}</button>
      <button class="btn tiny" type="button" data-gate="config" data-lp-del="${esc(p.provider_id)}">删除</button></div></div>`;
}
/* 模型卡片（原型 lm-list 的 tool-row）：显示名+默认标+可用态 / 服务商侧模型名·类型·维度·服务商 */
const MODEL_KIND_SHORT={chat:'对话',embedding:'向量',mm_embedding:'多模态向量',reranker:'精排'};
const MODEL_KIND_FULL={chat:'对话模型',embedding:'向量模型',mm_embedding:'多模态向量模型',reranker:'精排模型'};
export function modelCard(m){
  const usable=m.enabled&&m.p_enabled;
  const kShort=MODEL_KIND_SHORT[m.kind]||'对话';
  const kFull=MODEL_KIND_FULL[m.kind]||'对话模型';
  const showDim=m.kind==='embedding'||m.kind==='mm_embedding';
  return `<div class="tool-row ${usable?'':'locked'}" data-card-click="lm:${esc(m.model_id)}">
    <div><div class="tr-name">${esc(m.label||m.api_model)}${m.is_default?chip('默认'+kShort,'teal'):''}
      <span class="tr-state ${usable?'ok':'off'}">${usable?'可用':(m.enabled?'服务商停用':'已停用')}</span></div>
      <div class="tr-d"><span class="pf-mono">${esc(m.api_model)}</span> · ${kFull}${showDim?' · '+(m.dimension?m.dimension+' 维':'维度待探测'):''} · ${esc(m.provider_name||m.provider_id)}</div></div>
    <div class="tr-r">
      <button class="btn tiny" type="button" data-gate="config" data-lm-test="${esc(m.model_id)}">测试</button>
      <button class="btn tiny" type="button" data-gate="config" data-lm-edit="${esc(m.model_id)}">编辑</button>
      ${m.is_default?'':`<button class="btn tiny" type="button" data-gate="config" data-lm-default="${esc(m.model_id)}" data-kind="${esc(m.kind)}">设默认</button>`}
      <button class="btn tiny" type="button" data-gate="config" data-lm-toggle="${esc(m.model_id)}" data-on="${m.enabled?0:1}">${m.enabled?'停用':'启用'}</button>
      <button class="btn tiny" type="button" data-gate="config" data-lm-del="${esc(m.model_id)}">删除</button></div></div>`;
}
/* v3.26 卡片网格容器：与知识库同风格（pf-card-grid 自适应多列），
   mountListPagers 认 .pf-card-grid，分页逻辑一行不用改。 */
export const cardBox=(key,size,inner)=>`<div data-plist="${key}" data-psize="${size}"><div class="pf-card-grid">${inner}</div></div>`;
/* ===== v3.25 #71 新增入口布局：回归「页签内可见」（用户 2026-12-03 裁定）=====
   用户原话：「就保留在当前页签内可见新增入口吧，这一条不用改了」。
   所以 v3.24 临时加的常驻「＋新增」下拉菜单**已撤除**，新增入口只跟着所属对象走，
   放在各分组标题右侧（与原型 07 完全一致）。分组内按钮一个都没动。

   但「看不到新增功能」的**真正主因不是布局，是权限灰显**，这条必须保住：
   这些按钮原来标 data-gate="config"，而 config 只给 admin（security.py），
   王工(engineer) 身份下 applyGates 会 disabled + opacity:.55；
   更致命的是 **disabled 的按钮连 click 事件都不触发** → 看得见也点不动，等于功能没了。
   现在的口径（与原型 CFD.gate() 一致）：入口按钮**不标 data-gate、永远可点**，
   权限判定放在点击动作里 —— 有权限直接开新增弹窗，无权限弹「切换为管理员并新增」。
   实现见下面 mount() 里的 guardEntry()，一处代码覆盖全部入口，不改任何新增逻辑。 */
export const ENTRY_IDS=['mc-new','mc-json','ms-new','nt-new','nt-batch','sk-new','sk-import-open','ag-new','lp-new','lm-new'];

/* 整卡可点主操作属性清单（Skill 卡片默认直接打开双栏文件浏览器）。 */
export const EDIT_ATTR={mc:'data-mc-edit',ms:'data-ms-edit',sk:'data-sk-view',nt:'data-tool-edit',ag:'data-ag-edit',lp:'data-lp-edit',lm:'data-lm-edit'};
