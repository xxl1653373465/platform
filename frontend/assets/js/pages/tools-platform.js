/* 工具与服务页·平台工具域：启停/Schema/编辑/删除/新建（含从 MCP 服务导入）（v3.46 自 tools.js 搬移）。
   makePlatformTools(ctx) 接线本域 handler；ctx 属性名与原 mount 闭包变量同名，handler 体逐字搬移零改动。
   newDialog 等跨域共享助手由编排器 tools.js 定义并经 ctx 传入。 */
import {get,post,patch,del,esc,chip,toast,modal,confirmBox} from '../core.js';
import {mountPicker} from '../taxonomy.js';

export function makePlatformTools({root,tools,services,newDialog}){
    root.querySelectorAll('[data-toggle]').forEach(b=>b.onclick=async()=>{try{await post('/tools/'+b.dataset.toggle+'/enable',{});toast('已切换','ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
    root.querySelectorAll('[data-schema]').forEach(b=>b.onclick=async()=>{const d=await get('/tools/'+b.dataset.schema+'/schema');modal(`<h3>${esc(b.dataset.schema)} Schema</h3><div class="pf-code">${esc(JSON.stringify(d.schema,null,2))}</div>`)});
    root.querySelectorAll('[data-tool-edit]').forEach(b=>b.onclick=async()=>{
      const id=b.dataset.toolEdit; const t=(tools.items||[]).find(x=>x.tool_id===id)||{};
      const sc=await get('/tools/'+id+'/schema');
      const m=modal(`<h3>编辑工具 ${esc(id)}</h3><div class="pf-form">
        <label class="pf-field"><b>中文标签</b><input class="pf-input" id="t-label" value="${esc(t.label||'')}"></label>
        <label class="pf-field"><b>分类</b><input class="pf-input" id="t-cat" value="${esc(t.category||t.domain||'')}" placeholder="如：几何处理"></label>
        <label class="pf-field" style="grid-column:1/-1"><b>描述</b><textarea class="pf-textarea" id="t-desc" rows="2">${esc(t.description||'')}</textarea></label>
        <label class="pf-field" style="grid-column:1/-1"><b>参数 Schema (JSON)</b><textarea class="pf-textarea" id="t-schema" rows="6">${esc(JSON.stringify(sc.schema||{},null,2))}</textarea></label></div>
        <div style="margin-top:8px"><b style="font-size:12px">分类（全平台共用）</b><div id="t-tax"></div></div>
        <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>保存</button></div>`,{wide:true});
      const tTax=await mountPicker(m.el.querySelector('#t-tax'),{selected:(t.facet_tags||[]).map(x=>x.tag_id),compact:true});
      m.el.querySelector('[data-x]').onclick=m.close;
      m.el.querySelector('[data-ok]').onclick=async()=>{try{
        await patch('/tools/'+id,{label:m.el.querySelector('#t-label').value,category:m.el.querySelector('#t-cat').value,
          description:m.el.querySelector('#t-desc').value,schema:JSON.parse(m.el.querySelector('#t-schema').value),
          tag_ids:tTax.getSelected()});
        m.close();toast('工具已更新','ok');location.reload();}catch(e){toast(esc(e.message),'err')}};
    });
    root.querySelectorAll('[data-tool-del]').forEach(b=>b.onclick=async()=>{
      if(!await confirmBox('删除工具','删除后智能体实时发现里立刻消失，不会再被推荐或调用。此操作不可撤销。')) return;
      try{await del('/tools/'+b.dataset.toolDel);toast('工具已删除','ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
    /* ＋新建工具（挂在 MCP 服务上的平台能力）
       v3.21：原「新建工具」独立页签删除，入口收进「MCP 服务」页签的平台工具分组标题右侧。
       能力发现不再做成页面栏目——它是功能实现：智能体每轮自动发现挂在身上的 MCP/Skill 并调用，
       后端 /capabilities 与 chat 的能力注入逻辑保持不动。 */
    const openNewTool=(presetSvc)=>{
      const pub=services.items.filter(s=>s.status==='published');
      newDialog('新建工具',
        `<div class="pf-form" style="margin-top:8px">
          <label class="pf-field"><b>工具 ID</b><input class="pf-input" id="nt-id" placeholder="mesh_check_quality"></label>
          <label class="pf-field"><b>显示名</b><input class="pf-input" id="nt-label" placeholder="网格质量检查"></label>
          <label class="pf-field"><b>业务域</b><select class="pf-select" id="nt-domain"><option value="mesh">mesh</option><option value="geometry">geometry</option><option value="solver">solver</option><option value="post">post</option></select></label>
          <label class="pf-field"><b>所属 MCP 服务（仅已发布）</b><select class="pf-select" id="nt-svc">${pub.map(s=>`<option value="${s.service_id}" ${presetSvc===s.service_id?'selected':''}>${esc(s.name)}</option>`).join('')||'<option value="">（暂无已发布服务，请先发布）</option>'}</select></label>
          <label class="pf-field" style="grid-column:1/-1"><b>描述（智能体据此判断何时调用）</b><textarea class="pf-textarea" id="nt-desc" rows="2"></textarea></label>
          <label class="pf-field" style="grid-column:1/-1"><b>参数 Schema（JSON）</b><textarea class="pf-textarea" id="nt-schema" rows="4">{"type":"object","properties":{},"required":[]}</textarea></label></div>
          <div class="pf-mini" style="margin-top:6px">创建后智能体下一轮对话即可发现并调用；可用性 = 工具启用 ∧ 所属服务 connected。</div>`,
        async(m,taxOf)=>{const out=m.el.querySelector('#nd-out');
          try{const d=await post('/tools',{tool_id:m.el.querySelector('#nt-id').value,label:m.el.querySelector('#nt-label').value,
              domain:m.el.querySelector('#nt-domain').value,mcp_service_id:m.el.querySelector('#nt-svc').value,
              description:m.el.querySelector('#nt-desc').value,schema:JSON.parse(m.el.querySelector('#nt-schema').value),tag_ids:taxOf()});
            m.close();toast('已创建 '+d.tool_id,'ok');location.reload();
          }catch(e){out.innerHTML=chip(e.code||'ERROR','bad')+' '+esc(e.message)}},
        {okText:'创建工具',extra:'<button class="btn" data-ai>AI 帮写描述/Schema</button>',
         onMount(m){ m.el.querySelector('[data-ai]').onclick=async()=>{
           const out=m.el.querySelector('#nd-out'); out.textContent='AI 生成中…';
           try{const d=await post('/tools/ai-write',{label:m.el.querySelector('#nt-label').value,domain:m.el.querySelector('#nt-domain').value});
             m.el.querySelector('#nt-desc').value=d.draft.description||'';
             if(d.draft.schema) m.el.querySelector('#nt-schema').value=JSON.stringify(d.draft.schema,null,2);
             out.textContent='已填入 AI 草稿，可编辑后提交';
           }catch(e){out.textContent=e.message} }; }});
    };
    root.querySelector('#nt-new')?.addEventListener('click',()=>openNewTool(''));
    /* v3.24 #70 原型「从该 MCP 新建工具」：预选该服务，未发布先提示发布（不静默失败） */
    root.querySelectorAll('[data-nt-from]').forEach(b=>b.onclick=()=>{
      const s=services.items.find(x=>x.service_id===b.dataset.ntFrom)||{};
      if(s.status!=='published'){ toast('该服务仍是草稿，请先点「发布服务」再新建工具','warn'); return; }
      openNewTool(s.service_id);
    });
}
