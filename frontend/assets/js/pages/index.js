import {get,esc,chip,statusChip,pct,icon,state,fmtTime,toast} from '../core.js';

export default async function(q){
  const sv={items:state.services&&state.services.length?state.services:(await get('/services')).items};
  const [tasks,ap,flow]=await Promise.all([get('/tasks?size=10'),get('/approvals/stats'),get('/flow/context')]);
  state.services=sv.items;
  const running=(tasks.items||[]).filter(t=>t.status==='running').length;
  const pending=(ap.knowledge?.pending||0)+(ap.memory?.pending||0);
  const connected=sv.items.filter(s=>s.status==='connected').length;
  const rec=flow.cleanFiles&&flow.cleanFiles.length?'task':'defect';
  const scenes=[
    {k:'defect',t:'我有原始数模，可能有缺陷',d:'上传 STEP → 缺陷识别 → 勾选方法修复 → 生成干净数模',e:'预计 3–5 分钟',href:'#/defect'},
    {k:'task',t:'数模已干净，直接做网格',d:'接收 02A 来料 → 分部件识别 → 表面/各向异性 → CGNS',e:'预计 20–40 分钟',href:'#/mesh'},
    {k:'ask',t:'先问个问题或看示例',d:'向编排 Agent 提问，或加载演示任务看完整协作',e:'随时',href:'#/chat'}
  ];
  const html=`<div class="pf-kicker">Interaction Baseline v3.13.4 · ${esc(new Date().toLocaleDateString('zh-CN'))}</div>
  <h1 class="pf-title">CFD 网格生成智能平台<br><span style="font-size:16px;color:#52627a;font-weight:600">1 索引 + 8 功能页 · 脏几何 → 网格主流程</span></h1>
  <div class="head-tags" style="margin-top:6px">${chip('DEMO 数据','info')}<button class="btn tiny" id="demo-reset">重置演示视图</button></div>
  <div class="pf-grid g3" style="margin:14px 0">
    ${scenes.map(s=>`<a class="pf-sec" href="${s.href}" style="display:block;color:inherit;position:relative;${s.k===rec?'border-color:#8ac6c9;background:#f7fdfd':''}">
      <div class="pf-between"><b style="font-size:15px">${esc(s.t)}</b>${s.k===rec?chip('推荐','ok'):''}</div>
      <div class="pf-sub" style="margin:7px 0">${esc(s.d)}</div><div class="pf-mini">${esc(s.e)}</div></a>`).join('')}
  </div>
  <div class="pf-grid g4">
    <div class="pf-sec"><div class="pf-mini">功能页</div><div style="font-size:28px;font-weight:800">8 <small style="font-size:11px;color:#8494a8">页</small></div><div class="pf-mini">1 索引 + 8 功能页</div></div>
    <div class="pf-sec"><div class="pf-mini">运行中任务</div><div style="font-size:28px;font-weight:800">${running}</div><div class="pf-mini">SSE 实时进度</div></div>
    <div class="pf-sec"><div class="pf-mini">模块待审</div><div style="font-size:28px;font-weight:800">${pending}</div><div class="pf-mini">知识库 / 记忆各自处理</div></div>
    <div class="pf-sec"><div class="pf-mini">已连接服务</div><div style="font-size:28px;font-weight:800">${connected}<small style="font-size:12px;color:#8494a8">/${sv.items.filter(s=>s.integrated).length}</small></div><div class="pf-mini">仅 GridStar 已接入</div></div>
  </div>
  <div class="flow-strip" style="grid-template-columns:repeat(8,minmax(0,1fr));margin:14px 0">
    ${[['STEP 1','GridStar 就绪','仅 GridStar 已接入；几何/求解为预留位','ok'],['STEP 2','脏几何处理','11 类缺陷 · 默认方法 · 统一确认',''],['STEP 3','网格阶段','CAD → 水密 → 分部件 → 表面 → 各向异性',''],['STEP 4','参数与提交','目标/最小尺寸、层数、增长率、y+',''],['STEP 5','SSE 阶段进度','8 阶段 · 工具调用 · 可重试','on'],['STEP 6','质量闸门','自由边 0 · 面角 >10° · 体角 ≤178°',''],['STEP 7','产物 CGNS','mesh.v1.cgns + quality.json + 报告',''],['STEP 8','沉淀与训练','标注回流 → 增量训练 → 新版本启用','']].map(x=>`<div class="fs ${x[3]}"><div class="n">${x[0]}</div><div class="t">${x[1]}</div><div class="d">${x[2]}</div></div>`).join('')}
  </div>
  <div class="pf-grid g2">
    <section class="pf-sec"><div class="pf-between"><h3>运行</h3><span class="pf-mini">4 页</span></div>
      ${[['#/workbench','01','工作台','任务总览 · GridStar 状态 · 待办'],['#/defect','02A','脏几何处理','缺陷识别 · 处理方案 · 纠错闭环'],['#/mesh','02','网格生成','分部件 · 8 阶段 · CGNS'],['#/chat','03','智能问答','LLM + RAG · Agent 编排']].map(x=>`<a class="list-row" href="${x[0]}" style="display:flex;justify-content:space-between;padding:9px 4px;border-bottom:1px solid #eff3f9;color:inherit"><span><b>${x[1]} ${esc(x[2])}</b><div class="pf-mini">${esc(x[3])}</div></span><span>→</span></a>`).join('')}</section>
    <section class="pf-sec"><div class="pf-between"><h3>知识与服务</h3><span class="pf-mini">4 页</span></div>
      ${[['#/knowledge','05','知识库','分类 · 向量化 · 图谱 · 待审'],['#/memory','06','记忆','参数 · 经验 · 台账 · 待审'],['#/tools','07','工具与服务','MCP 客户端 · 工具 · Skill'],['#/governance','09','用户管理','用户权限 · 系统监控']].map(x=>`<a class="list-row" href="${x[0]}" style="display:flex;justify-content:space-between;padding:9px 4px;border-bottom:1px solid #eff3f9;color:inherit"><span><b>${x[1]} ${esc(x[2])}</b><div class="pf-mini">${esc(x[3])}</div></span><span>→</span></a>`).join('')}</section>
  </div>
  <div class="pf-grid g3" style="margin-top:14px">
    <section class="pf-sec"><h3>关键闭环 1 · 网格生成</h3><div class="pf-sub">02A 识别与处理 → 02 分部件与 8 阶段 → 质量闸门 → CGNS。</div><div class="pf-actions"><a class="btn tiny" href="#/defect">02A</a><a class="btn tiny" href="#/mesh">02</a></div></section>
    <section class="pf-sec"><h3>关键闭环 2 · 模型迭代</h3><div class="pf-sub">识别有误 → 标注回流 → 增量训练 → 新版本启用 → 再识别。</div><div class="pf-actions"><a class="btn tiny" href="#/defect?tab=train">模型训练</a><a class="btn tiny" href="#/mesh?tab=models">模型库</a></div></section>
    <section class="pf-sec"><h3>关键闭环 3 · 知识与管理</h3><div class="pf-sub">对话沉淀 → 模块内待审 → 知识/记忆入库；权限与 scope 即时生效。</div><div class="pf-actions"><a class="btn tiny" href="#/knowledge?tab=pending">知识待审</a><a class="btn tiny" href="#/memory?tab=pending">记忆待审</a></div></section>
  </div>
  <section class="pf-sec" style="margin-top:14px"><div class="pf-between"><h3>页面映射表</h3><span class="pf-mini">1 索引 + 8 功能页</span></div>
    <table class="pf-tbl" style="margin-top:8px"><thead><tr><th>页</th><th>名称</th><th>主线</th><th>关键页签</th></tr></thead><tbody>
    ${[['00','索引','场景入口 / 页面映射 / 关键闭环','—'],['01','工作台','任务总览 / 服务 / 待办','任务 / 服务 / 待办'],['02A','脏几何处理','识别 → 处理 → 确认 → 干净数模','识别 / 方案 / 确认 / 训练'],['02','网格生成','CAD → 8 阶段 → CGNS','状态 / 分部件 / 进度 / 产物 / 模型'],['03','智能问答','LLM + RAG + Agent 编排','对话 / 编排'],['05','知识库','分类 / 向量化 / 图谱 / Schema','分类 / 知识库 / 图谱 / Schema / 待审'],['06','记忆','参数 / 经验 / 台账 / 待审','参数 / 经验 / 台账 / 待审'],['07','工具与服务','MCP / 工具 / Skill','工具 / 服务 / 客户端 / Skill / 新建'],['09','用户管理','权限 / 监控','用户与权限 / 系统监控']].map(r=>`<tr><td class="pf-mono">${r[0]}</td><td><b>${esc(r[1])}</b></td><td class="pf-mini">${esc(r[2])}</td><td class="pf-mini">${esc(r[3])}</td></tr>`).join('')}
    </tbody></table></section>
  <section class="pf-sec" style="margin-top:14px"><h3>交互基线时间线</h3><div class="pf-feed" style="margin-top:8px">
    ${[['v3.12','02A 多轮回环与人工确认闸门'],['v3.13.0','模型训练收敛到识别环节'],['v3.13.2','全面实测基线'],['v3.13.4','02A 真实数模 + STEP 导出 + 02 同口径；236/236 断言']].map(x=>`<div class="pf-evt"><span class="ty">${esc(x[0])}</span><span>${esc(x[1])}</span></div>`).join('')}
  </div></section>
  <div class="pf-sec" style="margin-top:14px"><b>审批与页面约束</b><div class="pf-sub" style="margin-top:5px">知识库与记忆各自在卡片内完成审批，全站不设集中审批池；用户管理页以「用户与权限 / 系统监控」两个强隔离页签承载。工具与 MCP 配置仅平台管理员可写。</div></div>`;
  return {html,mount(root){
    const b=root.querySelector('#demo-reset');
    if(b) b.onclick=async()=>{
      try{
        await Promise.all([fetch('/api/v1/defect/state',{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({round:1,processStatus:'idle',review:'none',cleanFiles:[],loopback:false,judge:{},files:[],detections:[],plan:{}})}),fetch('/api/v1/mesh/parts/state',{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({judge:'',confirmed:0,parts:[]})})]);
        location.reload();
      }catch(e){ toast('重置失败：'+e.message,'err'); }
    };
  }};
}
