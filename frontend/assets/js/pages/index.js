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
    {k:'defect',t:'脏几何识别与修复',d:'导入 STEP 数模 → 识别缺陷 → 自动修复 → 输出干净几何',e:'前处理入口',href:'#/defect'},
    {k:'task',t:'空间网格生成',d:'接收干净数模 → 分部件识别 → 表面/各向异性 → 导出 CGNS',e:'核心仿真链路',href:'#/mesh'},
    {k:'ask',t:'智能体对话编排',d:'自然语言下达仿真目标，多智能体协同调用工具与知识库',e:'AI 编排入口',href:'#/chat'}
  ];
  const html=`
  <section class="wb-cmd-hero idx-hero">
    <div class="wb-cmd-top">
      <div class="wb-cmd-kicker">✦ AERO INTELLIGENCE · 流体仿真智能体平台</div>
      <div class="pf-row" style="gap:8px">
        <a class="btn tiny primary" href="#/workbench">进入指挥舱 →</a>
        <button class="btn tiny wb-cmd-cp" id="demo-reset" style="height:auto;padding:4px 10px" title="重置脏几何与分部件演示进度">重置演示态</button>
      </div>
    </div>
    <div style="font-size:20px;font-weight:800;letter-spacing:-.2px;color:#f3f9ff;margin-bottom:4px">脏几何处理 · 空间网格生成 · 多智能体协同</div>
    <div style="font-size:12.5px;color:#a7c4dc">打通 GridStar 多端口引擎、内网部件小模型、知识图谱与经验沉淀闭环，按需接入求解器与外部 MCP。</div>
  </section>
  <div class="pf-grid g3" style="margin-bottom:14px">
    ${scenes.map(s=>`<a class="pf-sec idx-scene ${s.k===rec?'rec':''}" href="${s.href}">
      <div class="pf-between"><b style="font-size:14.5px">${esc(s.t)}</b>${s.k===rec?chip('推荐','ok'):''}</div>
      <div class="pf-sub" style="margin:7px 0 9px">${esc(s.d)}</div>
      <div class="pf-between"><span class="pf-mini">${esc(s.e)}</span><span class="pf-mini" style="color:var(--brand);font-weight:700">进入 →</span></div></a>`).join('')}
  </div>
  <div class="stat-grid" style="margin-bottom:14px">
    <div class="stat-tile blue"><div class="st-k">运行中任务</div><div class="st-v">${running}</div><div class="st-s">实时进度追踪</div></div>
    <div class="stat-tile ${pending?'amber':'green'}"><div class="st-k">待审沉淀</div><div class="st-v">${pending}</div><div class="st-s">知识库与记忆待确认</div></div>
    <div class="stat-tile ${connected?'green':'amber'}"><div class="st-k">引擎在线</div><div class="st-v">${connected}<small style="font-size:13px;font-weight:600;color:var(--faint)">/${sv.items.filter(s=>s.integrated).length}</small></div><div class="st-s">核心仿真服务</div></div>
    <div class="stat-tile teal"><div class="st-k">智能协同</div><div class="st-v">3 闭环</div><div class="st-s">仿真 · 模型 · 知识沉淀</div></div>
  </div>
  <div class="pf-grid g2">
    <section class="pf-sec"><div class="pf-between"><h3>核心工作流</h3><span class="pf-mini">运行模块</span></div>
      ${[['#/workbench','01','工作台','智能指挥 · 协同态势 · 任务总览'],['#/defect','02A','脏几何处理','缺陷识别 · 自动修复 · 人工确认'],['#/mesh','02','网格生成','分部件识别 · 8 阶段生成 · CGNS'],['#/chat','03','智能问答','多智能体编排 · 知识问答']].map(x=>`<a class="list-row idx-link" href="${x[0]}"><span><b>${x[1]} ${esc(x[2])}</b><div class="pf-mini">${esc(x[3])}</div></span><span class="idx-arw">→</span></a>`).join('')}</section>
    <section class="pf-sec"><div class="pf-between"><h3>知识与能力中心</h3><span class="pf-mini">资产与治理</span></div>
      ${[['#/knowledge','05','知识库','文档向量 · 知识图谱 · 待审'],['#/memory','06','记忆','参数基线 · 经验沉淀 · 台账'],['#/tools','07','工具与服务','MCP · Skill · 模型 · 智能体'],['#/governance','09','用户管理','权限矩阵 · 运行监控']].map(x=>`<a class="list-row idx-link" href="${x[0]}"><span><b>${x[1]} ${esc(x[2])}</b><div class="pf-mini">${esc(x[3])}</div></span><span class="idx-arw">→</span></a>`).join('')}</section>
  </div>
  <div class="pf-grid g3" style="margin-top:14px">
    <section class="pf-sec"><h3>仿真主链路</h3><div class="pf-sub">脏几何清洗 → 分部件识别 → 8 阶段网格生成 → 质量闸门与 CGNS 导出。</div><div class="pf-actions"><a class="btn tiny" href="#/defect">脏几何处理</a><a class="btn tiny" href="#/mesh">网格生成</a></div></section>
    <section class="pf-sec"><h3>小模型自迭代</h3><div class="pf-sub">人工标注纠偏回流数据集，增量训练部件识别模型，持续提升精度。</div><div class="pf-actions"><a class="btn tiny" href="#/datasets">数据集管理</a><a class="btn tiny" href="#/small-models">小模型管理</a><a class="btn tiny" href="#/defect?tab=train">缺陷训练</a></div></section>
    <section class="pf-sec"><h3>知识与经验沉淀</h3><div class="pf-sub">对话与任务自动提炼参数与经验，经审批入库并持续反哺后续推理。</div><div class="pf-actions"><a class="btn tiny" href="#/knowledge?tab=pending">知识待审</a><a class="btn tiny" href="#/memory?tab=pending">记忆待审</a></div></section>
  </div>`;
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
