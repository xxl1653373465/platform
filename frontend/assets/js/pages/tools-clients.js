/* 工具与服务页·MCP 客户端域：编辑/工具启停/Schema/标签/删除/新建/JSON 导入/测试/停用（v3.46 自 tools.js 搬移）。
   makeClients(ctx) 接线本域 handler；ctx 属性名与原 mount 闭包变量同名，handler 体逐字搬移零改动。
   newDialog 等跨域共享助手由编排器 tools.js 定义并经 ctx 传入。 */
import {post,patch,del,esc,chip,toast,modal,confirmBox} from '../core.js';
import {mountPicker,openEntityTags} from '../taxonomy.js';

export function makeClients({root,clients,newDialog}){
    root.querySelectorAll('[data-mc-edit]').forEach(b=>b.onclick=async()=>{
      const c=clients.items.find(x=>x.client_id===b.dataset.mcEdit)||{};
      const m=modal(`<h3>编辑 MCP 客户端</h3><div class="pf-form">
        <label class="pf-field" style="grid-column:1/-1"><b>名称</b><input class="pf-input" id="ec-name" value="${esc(c.name||'')}"></label>
        <label class="pf-field" style="grid-column:1/-1"><b>描述</b><textarea class="pf-textarea" id="ec-desc" rows="2">${esc(c.description||'')}</textarea></label>
        <label class="pf-field"><b>启用</b><select class="pf-select" id="ec-on"><option value="1" ${c.enabled!==0?'selected':''}>启用（远程工具进入能力清单）</option><option value="0" ${c.enabled===0?'selected':''}>停用（远程工具立刻退出）</option></select></label>
        <label class="pf-field"><b>端点（只读）</b><input class="pf-input" value="${esc(c.endpoint||'')}" disabled></label></div>
        <div style="margin-top:8px"><b style="font-size:12px">分类（全平台共用）</b><div id="ec-tax"></div></div>
        <div class="pf-mini" style="margin-top:6px">端点 / 鉴权改动请删除后重新注册，避免半连接态。</div>
        <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>保存</button></div>`,{wide:true});
      const tax=await mountPicker(m.el.querySelector('#ec-tax'),{selected:(c.facet_tags||[]).map(t=>t.tag_id),compact:true});
      m.el.querySelector('[data-x]').onclick=m.close;
      m.el.querySelector('[data-ok]').onclick=async()=>{try{
        await patch('/mcp/clients/'+c.client_id,{name:m.el.querySelector('#ec-name').value,
          description:m.el.querySelector('#ec-desc').value,enabled:m.el.querySelector('#ec-on').value==='1'?1:0,
          tag_ids:tax.getSelected()});
        m.close();toast('已保存，下一轮对话生效','ok');location.reload();
      }catch(e){toast(esc(e.message),'err')}};
    });
    /* 单个远程工具启停：写 disabled_tools_json，capability 下一轮真的发现不到 */
    root.querySelectorAll('[data-ctool]').forEach(inp=>inp.onchange=async()=>{
      const i=inp.dataset.ctool.indexOf(':');
      const cid=inp.dataset.ctool.slice(0,i), name=inp.dataset.ctool.slice(i+1);
      try{ await post('/mcp/clients/'+cid+'/tools/toggle',{name,enabled:inp.checked?1:0});
        toast(`工具 ${esc(name)} 已${inp.checked?'启用':'停用'}，智能体下一轮生效`,'ok'); location.reload();
      }catch(e){ inp.checked=!inp.checked; toast(esc(e.message),'err'); }
    });
    root.querySelectorAll('[data-cschema]').forEach(b=>b.onclick=()=>{
      const i=b.dataset.cschema.indexOf(':');
      const cid=b.dataset.cschema.slice(0,i), name=b.dataset.cschema.slice(i+1);
      const c=clients.items.find(x=>x.client_id===cid)||{};
      const t=(c.tools||[]).find(x=>(typeof x==='string'?x:x.name)===name)||{};
      const sch=typeof t==='object'?(t.inputSchema||t.input_schema||{}):{};
      modal(`<h3>调用参数 · ${esc(name)}</h3>
        <div class="pf-mini">${esc(c.name||'')} · ${typeof t==='object'&&t.enabled===0?'已停用':'已启用'}</div>
        <div class="pf-sub" style="margin-top:6px">${esc(typeof t==='object'?(t.description||'—'):'—')}</div>
        <div class="pf-code" style="margin-top:8px">${esc(JSON.stringify(sch,null,2))}</div>
        <div class="pf-mini" style="margin-top:6px">参数来自服务端 tools/list 发现结果；启用后可供 Skill 与智能体调用。</div>`);
    });
    root.querySelectorAll('[data-mc-tags]').forEach(b=>b.onclick=()=>openEntityTags('mcp_client',b.dataset.mcTags,b.dataset.nm,()=>location.reload()));
    root.querySelectorAll('[data-mc-del]').forEach(b=>b.onclick=async()=>{
      if(!await confirmBox('删除 MCP 客户端','删除后其远程工具在能力发现里立刻消失。此操作不可撤销。')) return;
      try{await del('/mcp/clients/'+b.dataset.mcDel);toast('客户端已删除','ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
    root.querySelector('#mc-new')?.addEventListener('click',()=>newDialog('新增 MCP 客户端',
      `<div class="pf-form" style="margin-top:8px">
        <label class="pf-field" style="grid-column:1/-1"><b>名称</b><input class="pf-input" id="mc-name" value="GridStarAgent"></label>
        <label class="pf-field" style="grid-column:1/-1"><b>Endpoint</b><input class="pf-input" id="mc-ep" value="http://127.0.0.1:5656"></label>
        <label class="pf-field"><b>传输</b><select class="pf-select" id="mc-tr"><option value="sse">SSE</option><option value="http">Streamable HTTP</option><option value="stdio">stdio</option></select></label>
        <label class="pf-field"><b>鉴权</b><select class="pf-select" id="mc-auth"><option value="none">无</option><option value="bearer">Bearer</option><option value="apikey">API Key</option></select></label>
        <label class="pf-field" style="grid-column:1/-1"><b>Token</b><input class="pf-input" id="mc-token" type="password"></label></div>
        <div class="pf-mini" style="margin-top:6px">注册即连接并发现远程工具；发现的工具立刻进入智能体可用能力清单。</div>`,
      async(m,taxOf)=>{ const out=m.el.querySelector('#nd-out'); out.textContent='连接并发现工具…';
        try{const d=await post('/mcp/clients',{name:m.el.querySelector('#mc-name').value,endpoint:m.el.querySelector('#mc-ep').value,
            transport:m.el.querySelector('#mc-tr').value,auth:m.el.querySelector('#mc-auth').value,
            token:m.el.querySelector('#mc-token').value,tag_ids:taxOf()});
          out.innerHTML=`${d.status==='connected'?chip('connected','ok'):chip('error','bad')} 发现 ${d.tools_count} 个工具 ${esc(d.error||'')}`;
          setTimeout(()=>{m.close();location.reload();},1200);
        }catch(e){out.innerHTML='<span class="pf-pill bad">失败</span> '+esc(e.message)} },
      {okText:'注册并发现工具'}));
    root.querySelector('#mc-json')?.addEventListener('click',async()=>{const txt=prompt('粘贴 mcpServers JSON','{"GridStarAgent":{"url":"http://127.0.0.1:5656/sse"}}'); if(!txt) return; try{const d=await post('/mcp/clients/import',{mcpServers:JSON.parse(txt)});toast(`已导入 ${d.items.length} 个客户端`,'ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
    root.querySelectorAll('[data-test]').forEach(b=>b.onclick=async()=>{toast('测试连接中…','');try{const d=await post('/mcp/clients/'+b.dataset.test+'/test',{});toast(`状态 ${d.status}，工具 ${d.tools_count}`,'ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
    root.querySelectorAll('[data-cstop]').forEach(b=>b.onclick=async()=>{await post('/mcp/clients/'+b.dataset.cstop+'/stop',{});toast('已停止','');location.reload();});
}
