/* 工具与服务页·MCP 服务域：编辑/标签/删除/一键启动/启停重启/发布/新建（v3.46 自 tools.js 搬移）。
   makeServices(ctx) 接线本域 handler；ctx 属性名与原 mount 闭包变量同名，handler 体逐字搬移零改动。
   newDialog 等跨域共享助手由编排器 tools.js 定义并经 ctx 传入。 */
import {post,patch,del,esc,chip,toast,modal,confirmBox} from '../core.js';
import {mountPicker,openEntityTags} from '../taxonomy.js';

export function makeServices({root,services,newDialog}){
    root.querySelectorAll('[data-ms-edit]').forEach(b=>b.onclick=async()=>{
      const s=services.items.find(x=>x.service_id===b.dataset.msEdit)||{};
      const m=modal(`<h3>编辑 MCP 服务</h3><div class="pf-form">
        <label class="pf-field"><b>名称</b><input class="pf-input" id="es-name" value="${esc(s.name||'')}"></label>
        <label class="pf-field"><b>业务域</b><select class="pf-select" id="es-domain"><option value="mesh" ${s.domain==='mesh'?'selected':''}>网格生成</option><option value="geometry" ${s.domain==='geometry'?'selected':''}>CAD 导入与几何</option></select></label>
        <label class="pf-field" style="grid-column:1/-1"><b>端点</b><input class="pf-input" id="es-ep" value="${esc(s.endpoint||'')}"></label>
        <label class="pf-field"><b>版本</b><input class="pf-input" id="es-ver" value="${esc(s.version||'1.0.0')}"></label></div>
        <div style="margin-top:8px"><b style="font-size:12px">分类（全平台共用）</b><div id="es-tax"></div></div>
        <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>保存</button></div>`,{wide:true});
      const tax=await mountPicker(m.el.querySelector('#es-tax'),{selected:(s.facet_tags||[]).map(t=>t.tag_id),compact:true});
      m.el.querySelector('[data-x]').onclick=m.close;
      m.el.querySelector('[data-ok]').onclick=async()=>{try{
        await patch('/mcp/services/'+s.service_id,{name:m.el.querySelector('#es-name').value,
          endpoint:m.el.querySelector('#es-ep').value,domain:m.el.querySelector('#es-domain').value,
          version:m.el.querySelector('#es-ver').value,tag_ids:tax.getSelected()});
        m.close();toast('已保存','ok');location.reload();
      }catch(e){toast(esc(e.message),'err')}};
    });
    root.querySelectorAll('[data-ms-tags]').forEach(b=>b.onclick=()=>openEntityTags('mcp_service',b.dataset.msTags,b.dataset.nm,()=>location.reload()));
    root.querySelectorAll('[data-ms-del]').forEach(b=>b.onclick=async()=>{
      if(!await confirmBox('删除 MCP 服务','服务下若仍有工具会被拒绝，请先处理工具。此操作不可撤销。')) return;
      try{await del('/mcp/services/'+b.dataset.msDel);toast('服务已删除','ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
    const startGrid=root.querySelector('#start-grid');
    if(startGrid) startGrid.onclick=async()=>{try{toast('正在启动 GridStar…','');await post('/services/gridstar/start');toast('GridStar 已连接','ok');location.reload();}catch(e){toast(esc(e.message),'err')}};
    root.querySelectorAll('[data-start]').forEach(b=>b.onclick=async()=>{try{await post('/services/'+b.dataset.start+'/start');toast('已启动','ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
    root.querySelectorAll('[data-stop]').forEach(b=>b.onclick=async()=>{try{await post('/services/'+b.dataset.stop+'/stop');toast('已停止','');location.reload();}catch(e){toast(esc(e.message),'err')}});
    /* 重启：服务端串行 stop→start（/services/{id}/restart），不在前端连发两个请求 */
    root.querySelectorAll('[data-restart]').forEach(b=>b.onclick=async()=>{
      const id=b.dataset.restart; b.disabled=true; const old=b.textContent; b.textContent='重启中';
      try{ await post('/services/'+id+'/restart'); toast('服务已重启','ok'); location.reload(); }
      catch(e){ b.disabled=false; b.textContent=old; toast(esc(e.message),'err'); }
    });
    root.querySelectorAll('[data-pub]').forEach(b=>b.onclick=async()=>{await post('/mcp/services/'+b.dataset.pub+'/publish',{});toast('已发布','ok');location.reload();});
    root.querySelector('#ms-new')?.addEventListener('click',()=>newDialog('新建 MCP 服务',
      `<div class="pf-form" style="margin-top:8px">
        <label class="pf-field"><b>名称</b><input class="pf-input" id="ms-name"></label>
        <label class="pf-field"><b>业务域</b><select class="pf-select" id="ms-domain"><option>mesh</option><option>geometry</option></select></label>
        <label class="pf-field" style="grid-column:1/-1"><b>端点</b><input class="pf-input" id="ms-ep" placeholder="http://127.0.0.1:5656/sse"></label>
        <label class="pf-field"><b>版本</b><input class="pf-input" id="ms-ver" value="1.0.0"></label></div>
        <div class="pf-mini" style="margin-top:6px">先注册为草稿，发布后才能被工具引用。</div>`,
      async(m,taxOf)=>{try{await post('/mcp/services',{name:m.el.querySelector('#ms-name').value,endpoint:m.el.querySelector('#ms-ep').value,
        domain:m.el.querySelector('#ms-domain').value,version:m.el.querySelector('#ms-ver').value,tag_ids:taxOf()});
        m.close();toast('已注册草稿','ok');location.reload();}catch(e){m.el.querySelector('#nd-out').innerHTML=chip('失败','bad')+' '+esc(e.message)}},
      {okText:'注册草稿'}));
}
