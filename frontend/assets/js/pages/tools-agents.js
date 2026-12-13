/* 工具与服务页·智能体域：能力选择器/新建/编辑/启停/删除（v3.46 自 tools.js 搬移）。
   makeAgents(ctx) 接线本域 handler；ctx 属性名与原 mount 闭包变量同名，handler 体逐字搬移零改动。
   newDialog 等跨域共享助手由编排器 tools.js 定义并经 ctx 传入。 */
import {get,post,patch,del,esc,chip,toast,modal,confirmBox} from '../core.js';
import {mountPicker} from '../taxonomy.js';

export function makeAgents({root,agentList,agentCats,llmModels,newDialog}){
    /* ===== 智能体注册表 ===== */
    let agMount={tools:[],skills:[]};
    /* ⚠ 真实 bug 修复（v3.21）：这里原来叫 mountPicker，**遮蔽**了文件顶部从
       taxonomy.js import 的统一分类 mountPicker。于是 mountTax() 实际调用的是
       「挂载能力选择器」——它会弹出一个选工具的窗、返回值没有 getSelected()，
       被 try/catch 吞掉后分类区显示「分类加载失败」。这就是用户说
       「MCP 客户端新增的时候没有可以选择分类」的根因。改名为 mountCapabilityPicker。 */
    const mountCapabilityPicker=async(cur)=>{
      const d=await get('/agents/mountable');
      const ck=(arr,id)=>arr.includes(id)?'checked':'';
      const m=modal(`<h3>选择挂载能力（不选 = 全平台能力）</h3><div class="pf-split">
        <section><b>平台工具（${d.tools.length}）</b><div style="max-height:260px;overflow:auto;margin-top:6px">${d.tools.map(t=>`<label class="pf-row" style="gap:6px;padding:2px 0"><input type="checkbox" data-mt="${esc(t.id)}" ${ck(cur.tools,t.id)}><span class="pf-mini pf-mono">${esc(t.id)}</span></label>`).join('')||'<div class="pf-mini">暂无</div>'}</div>
        <b style="display:block;margin-top:8px">MCP 远程工具（${d.remote_tools.length}）</b><div style="max-height:200px;overflow:auto;margin-top:6px">${d.remote_tools.map(t=>`<label class="pf-row" style="gap:6px;padding:2px 0"><input type="checkbox" data-mt="${esc(t.id)}" ${ck(cur.tools,t.id)}><span class="pf-mini pf-mono">${esc(t.id)}</span></label>`).join('')||'<div class="pf-mini">暂无（MCP 客户端未连接）</div>'}</div></section>
        <aside><b>Skill（${d.skills.length}）</b><div style="max-height:460px;overflow:auto;margin-top:6px">${d.skills.map(s=>`<label class="pf-row" style="gap:6px;padding:2px 0"><input type="checkbox" data-ms="${esc(s.id)}" ${ck(cur.skills,s.id)}><span class="pf-mini">${esc(s.name)}</span></label>`).join('')||'<div class="pf-mini">暂无</div>'}</div></aside></div>
        <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>确定</button></div>`,{wide:true});
      return new Promise(res=>{
        m.el.querySelector('[data-x]').onclick=()=>{m.close();res(null)};
        m.el.querySelector('[data-ok]').onclick=()=>{
          const out={tools:[...m.el.querySelectorAll('[data-mt]:checked')].map(x=>x.dataset.mt),
                     skills:[...m.el.querySelectorAll('[data-ms]:checked')].map(x=>x.dataset.ms)};
          m.close();res(out)};
      });
    };
    /* ＋新建智能体（含统一分类 + 挂载能力选择） */
    root.querySelector('#ag-new')?.addEventListener('click',()=>{
      agMount={tools:[],skills:[]};
      newDialog('新建智能体',
        `<div class="pf-form" style="margin-top:8px">
          <label class="pf-field" style="grid-column:1/-1"><b>名称</b><input class="pf-input" id="ag-name" placeholder="如：船舶网格智能体"></label>
          <label class="pf-field"><b>类别</b><select class="pf-select" id="ag-cat">${(agentCats.length?agentCats:[{key:'business',label:'业务智能体'},{key:'function',label:'功能智能体'}]).map(c=>`<option value="${c.key}">${esc(c.label)}</option>`).join('')}</select></label>
          <label class="pf-field"><b>绑定模型</b><select class="pf-select" id="ag-model"><option value="">默认模型</option>${llmModels.filter(m=>m.kind==='chat'&&m.enabled).map(m=>`<option value="${m.model_id}">${esc(m.label||m.api_model)}</option>`).join('')}</select></label>
          <label class="pf-field" style="grid-column:1/-1"><b>任务描述（调度器据此委派）</b><textarea class="pf-textarea" id="ag-desc" rows="2" placeholder="负责什么领域/什么任务，输入输出是什么"></textarea></label>
          <label class="pf-field" style="grid-column:1/-1"><b>专属工作准则（可空）</b><textarea class="pf-textarea" id="ag-prompt" rows="2"></textarea></label>
          <label class="pf-field" style="grid-column:1/-1"><b>总调度</b><select class="pf-select" id="ag-disp"><option value="0">否（专业智能体）</option><option value="1">是（可发现并调用其他智能体）</option></select></label></div>
          <div class="pf-row" style="margin-top:8px"><button class="btn small" id="ag-mount">选择挂载工具 / Skill</button><span class="pf-mini" id="ag-mount-out">未选择挂载 = 可用全平台能力</span></div>`,
        async(m,taxOf)=>{try{
          await post('/agents/registry',{name:m.el.querySelector('#ag-name').value,category:m.el.querySelector('#ag-cat').value,
            description:m.el.querySelector('#ag-desc').value,system_prompt:m.el.querySelector('#ag-prompt').value,
            model_id:m.el.querySelector('#ag-model').value,is_dispatcher:m.el.querySelector('#ag-disp').value==='1'?1:0,
            tools:agMount.tools,skills:agMount.skills,tag_ids:taxOf()});
          m.close();toast('智能体已创建，总调度下一轮即可发现','ok');location.reload();
        }catch(e){m.el.querySelector('#nd-out').innerHTML=chip('失败','bad')+' '+esc(e.message)}},
        {onMount(m){ m.el.querySelector('#ag-mount').onclick=async()=>{
          const r=await mountCapabilityPicker(agMount); if(!r) return; agMount=r;
          m.el.querySelector('#ag-mount-out').textContent=r.tools.length||r.skills.length?`已选 ${r.tools.length} 工具 / ${r.skills.length} Skill`:'未选择挂载 = 可用全平台能力';
        }; }});
    });
    root.querySelectorAll('[data-ag-edit]').forEach(b=>b.onclick=async()=>{
      const a=await get('/agents/registry/'+b.dataset.agEdit);
      const kbLibs=((await get('/knowledge/libraries').catch(()=>({items:[]})))||{}).items||[];
      const selLibs=new Set(a.knowledge_libs||[]);
      const m=modal(`<h3>编辑智能体 ${esc(a.name)}</h3><div class="pf-form">
        <label class="pf-field"><b>名称</b><input class="pf-input" id="ea-name" value="${esc(a.name)}"></label>
        <label class="pf-field"><b>分类</b><select class="pf-select" id="ea-cat"><option value="business" ${a.category==='business'?'selected':''}>业务智能体</option><option value="function" ${a.category==='function'?'selected':''}>功能智能体</option></select></label>
        <label class="pf-field" style="grid-column:1/-1"><b>任务描述</b><textarea class="pf-textarea" id="ea-desc" rows="2">${esc(a.description||'')}</textarea></label>
        <label class="pf-field" style="grid-column:1/-1"><b>专属工作准则</b><textarea class="pf-textarea" id="ea-prompt" rows="3">${esc(a.system_prompt||'')}</textarea></label>
        <label class="pf-field"><b>绑定模型</b><select class="pf-select" id="ea-model"><option value="">默认模型</option>${llmModels.filter(x=>x.kind==='chat').map(x=>`<option value="${x.model_id}" ${a.model_id===x.model_id?'selected':''}>${esc(x.label||x.api_model)}</option>`).join('')}</select></label>
        <label class="pf-field"><b>总调度</b><select class="pf-select" id="ea-disp"><option value="0" ${a.is_dispatcher?'':'selected'}>否</option><option value="1" ${a.is_dispatcher?'selected':''}>是</option></select></label></div>
        <div style="margin-top:8px"><b style="font-size:12px">分类（全平台共用）</b><div id="ea-tax"></div></div>
        <div style="margin-top:8px"><b style="font-size:12px">知识与记忆</b>
          <div class="pf-form" style="margin-top:4px">
            <label class="pf-field"><b>知识检索</b><select class="pf-select" id="ea-rag">
              <option value="smart" ${(a.rag_mode||'smart')==='smart'?'selected':''}>智能（按需检索）</option>
              <option value="always" ${a.rag_mode==='always'?'selected':''}>每轮都查</option>
              <option value="off" ${a.rag_mode==='off'?'selected':''}>关闭</option></select></label>
            <label class="pf-field"><b>长期记忆</b><select class="pf-select" id="ea-mem">
              <option value="1" ${a.memory_enabled!==0?'selected':''}>启用（召回历史参数/经验）</option>
              <option value="0" ${a.memory_enabled===0?'selected':''}>关闭</option></select></label>
            <label class="pf-field"><b>业务领域</b><input class="pf-input" id="ea-domain" value="${esc(a.domain||'')}" placeholder="如 导弹（用于记忆/知识过滤）"></label>
          </div>
          <div class="pf-mini" style="margin-top:4px">指定检索库（不选 = 按问题内容自动路由到相关库）</div>
          <div id="ea-libs" style="display:flex;flex-wrap:wrap;gap:6px;margin-top:4px;max-height:120px;overflow:auto">
            ${kbLibs.map(l=>`<label class="pf-mini" style="display:flex;align-items:center;gap:4px;border:1px solid var(--line,#ddd);border-radius:6px;padding:2px 6px">
              <input type="checkbox" data-lib="${esc(l.library_id)}" ${selLibs.has(l.library_id)?'checked':''}>${esc(l.name||l.library_id)}</label>`).join('')||'<span class="pf-mini">暂无知识库</span>'}
          </div>
        </div>
        <div class="pf-mini" id="ea-mount-info" style="margin-top:6px"></div>
        <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>保存</button></div>`,{wide:true});
      const agTax=await mountPicker(m.el.querySelector('#ea-tax'),{selected:(a.tags||[]).map(t=>t.tag_id),compact:true});
      let cur={tools:[...a.tools],skills:[...a.skills]};
      // 重选挂载：整段重渲染 info 区再重绑（ES Module 严格模式禁 arguments.callee）
      const renderMountInfo=()=>{
        const info=m.el.querySelector('#ea-mount-info');
        info.innerHTML=`当前挂载：${cur.tools.length} 工具 / ${cur.skills.length} Skill <button class="btn tiny" data-remount>重新选择</button>`;
        info.querySelector('[data-remount]').onclick=async()=>{const r=await mountCapabilityPicker(cur);if(r){cur=r;renderMountInfo();}};
      };
      renderMountInfo();
      m.el.querySelector('[data-x]').onclick=m.close;
      m.el.querySelector('[data-ok]').onclick=async()=>{try{
        await patch('/agents/registry/'+a.agent_id,{name:m.el.querySelector('#ea-name').value,category:m.el.querySelector('#ea-cat').value,
          description:m.el.querySelector('#ea-desc').value,system_prompt:m.el.querySelector('#ea-prompt').value,
          model_id:m.el.querySelector('#ea-model').value,is_dispatcher:m.el.querySelector('#ea-disp').value==='1'?1:0,
          rag_mode:m.el.querySelector('#ea-rag').value,
          memory_enabled:m.el.querySelector('#ea-mem').value==='1'?1:0,
          domain:m.el.querySelector('#ea-domain').value.trim(),
          knowledge_libs:[...m.el.querySelectorAll('#ea-libs input[data-lib]:checked')].map(x=>x.dataset.lib),
          tools:cur.tools,skills:cur.skills,tag_ids:agTax.getSelected()});
        m.close();toast('已保存，下一轮对话生效','ok');location.reload();}catch(e){toast(esc(e.message),'err')}};
    });
    root.querySelectorAll('[data-ag-toggle]').forEach(b=>b.onclick=async()=>{
      const a=agentList.find(x=>x.agent_id===b.dataset.agToggle)||{};
      try{await patch('/agents/registry/'+a.agent_id,{name:a.name,enabled:b.dataset.on==='1'?1:0});toast('已切换','ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
    root.querySelectorAll('[data-ag-del]').forEach(b=>b.onclick=async()=>{
      if(!await confirmBox('删除智能体','删除后总调度目录里立刻消失。此操作不可撤销。')) return;
      try{await del('/agents/registry/'+b.dataset.agDel);toast('已删除','ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
}
