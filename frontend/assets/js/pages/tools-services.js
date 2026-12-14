/* 工具与服务页·MCP 服务域：编辑/标签/删除/一键启动/启停重启/发布/新建（v3.46 自 tools.js 搬移）。
   makeServices(ctx) 接线本域 handler；ctx 属性名与原 mount 闭包变量同名，handler 体逐字搬移零改动。
   newDialog 等跨域共享助手由编排器 tools.js 定义并经 ctx 传入。 */
import {get,post,patch,del,esc,chip,toast,modal,confirmBox} from '../core.js';
import {mountPicker,openEntityTags} from '../taxonomy.js';

export function makeServices({root,services,newDialog}){
    root.querySelectorAll('[data-ms-edit]').forEach(b=>b.onclick=async()=>{
      const s=services.items.find(x=>x.service_id===b.dataset.msEdit)||{};
      const proto=s.protocol||'mcp';
      const m=modal(`<h3>编辑后端服务</h3><div class="pf-form">
        <label class="pf-field"><b>名称</b><input class="pf-input" id="es-name" value="${esc(s.name||'')}"></label>
        <label class="pf-field"><b>业务域</b><select class="pf-select" id="es-domain"><option value="mesh" ${s.domain==='mesh'?'selected':''}>网格生成</option><option value="geometry" ${s.domain==='geometry'?'selected':''}>脏几何与 CAD</option><option value="solver" ${s.domain==='solver'?'selected':''}>求解计算</option><option value="post" ${s.domain==='post'?'selected':''}>后处理</option></select></label>
        <label class="pf-field" style="grid-column:1/-1"><b>调用协议</b><select class="pf-select" id="es-proto">
          <option value="http-rpc" ${proto==='http-rpc'?'selected':''}>HTTP 函数直调（GridStar 同款，如 1314/1315，无需 MCP 中转）</option>
          <option value="mcp" ${proto==='mcp'?'selected':''}>MCP 协议服务（SSE / Streamable HTTP，如 5656）</option></select></label>
        <label class="pf-field" style="grid-column:1/-1"><b>端点 / 端口</b><input class="pf-input" id="es-ep" value="${esc(s.endpoint||'')}" placeholder="如 1314 或 http://127.0.0.1:1314"></label>
        <label class="pf-field"><b>版本</b><input class="pf-input" id="es-ver" value="${esc(s.version||'1.0.0')}"></label></div>
        <div style="margin-top:8px"><b style="font-size:12px">分类（全平台共用）</b><div id="es-tax"></div></div>
        <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>保存</button></div>`,{wide:true});
      const tax=await mountPicker(m.el.querySelector('#es-tax'),{selected:(s.facet_tags||[]).map(t=>t.tag_id),compact:true});
      m.el.querySelector('[data-x]').onclick=m.close;
      m.el.querySelector('[data-ok]').onclick=async()=>{try{
        await patch('/mcp/services/'+s.service_id,{name:m.el.querySelector('#es-name').value,
          endpoint:m.el.querySelector('#es-ep').value,domain:m.el.querySelector('#es-domain').value,
          protocol:m.el.querySelector('#es-proto').value,
          version:m.el.querySelector('#es-ver').value,tag_ids:tax.getSelected()});
        m.close();toast('已保存','ok');location.reload();
      }catch(e){toast(esc(e.message),'err')}};
    });
    root.querySelectorAll('[data-copy-mcp]').forEach(b=>b.onclick=async(e)=>{
      e.stopPropagation();
      const url=b.dataset.copyMcp||'';
      try{ await navigator.clipboard.writeText(url); }catch{
        const ta=document.createElement('textarea'); ta.value=url; document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove();
      }
      toast('已复制标准 MCP 地址：'+url,'ok');
    });
    root.querySelectorAll('[data-ms-tags]').forEach(b=>b.onclick=()=>openEntityTags('mcp_service',b.dataset.msTags,b.dataset.nm,()=>location.reload()));
    root.querySelectorAll('[data-ms-sync]').forEach(b=>b.onclick=(e)=>{
      e.stopPropagation();
      const s=services.items.find(x=>x.service_id===b.dataset.msSync)||{};
      const isHttp=(s.protocol||'mcp')==='http-rpc';
      const m=modal(`<h3>扫描同步服务工具 · ${esc(s.name||s.service_id)}</h3>
        <div class="pf-mini">协议：<b>${isHttp?'HTTP 函数直调':'MCP 协议'}</b> · 端点：<code class="pf-mono">${esc(s.endpoint||'未配置')}</code></div>
        <div class="pf-form" style="margin-top:8px">
          ${isHttp?`<label class="pf-field"><b>自描述元函数名</b><input class="pf-input pf-mono" id="sy-fn" value="ListFunctions" placeholder="ListFunctions"></label>`:''}
          <label class="pf-field"><b>重名处理策略</b><select class="pf-select" id="sy-mode">
            <option value="upsert" selected>新增并更新已有工具参数说明（推荐）</option>
            <option value="skip_existing">仅新增，跳过已有工具</option>
          </select></label>
        </div>
        ${isHttp?`<details style="margin-top:6px"><summary class="pf-mini" style="cursor:pointer;color:#2b7be4">查看 1314 侧 <code>ListFunctions</code> 约定返回格式</summary>
          <pre class="pf-code" style="margin-top:4px;font-size:11px;max-height:170px;overflow:auto">${esc(JSON.stringify({result:[{name:'DetectFreeEdges',label:'自由边检测',description:'检测自由边并返回数量与位置',params:[{name:'tolerance',type:'number',required:false,default:0.001,description:'判定容差（mm）'}]}]},null,2))}</pre>
          <div class="pf-mini">平台会先发 <code>POST {"function":"ListFunctions","param":{}}</code>，若未实现则兜底尝试 <code>GET /functions</code>；支持 <code>params</code> 简写数组或标准 JSON Schema。</div>
        </details>`:''}
        <div id="sy-out" class="pf-mini" style="margin-top:10px">点击「扫描预览」探测当前端口暴露的函数清单。</div>
        <div class="pf-actions" style="justify-content:flex-end;margin-top:10px">
          <button class="btn" data-x>关闭</button>
          <button class="btn" id="sy-scan">扫描预览</button>
          <button class="btn primary" id="sy-apply" disabled>确认同步入库</button>
        </div>`,{wide:true});
      const out=m.el.querySelector('#sy-out');
      const applyBtn=m.el.querySelector('#sy-apply');
      m.el.querySelector('[data-x]').onclick=m.close;
      const payload=(dry)=>({
        dry_run:dry,
        mode:m.el.querySelector('#sy-mode').value,
        function:m.el.querySelector('#sy-fn')?.value?.trim()||'ListFunctions',
      });
      m.el.querySelector('#sy-scan').onclick=async()=>{
        applyBtn.disabled=true;
        out.innerHTML=chip('正在扫描端口工具清单…','info');
        try{
          const d=await post('/mcp/services/'+encodeURIComponent(s.service_id)+'/sync',payload(true));
          const rows=(d.items||[]).map(it=>`<tr>
            <td><b class="pf-mono">${esc(it.target_tool_id||it.tool_id)}</b><div class="pf-mini">${esc(it.label||'')}</div></td>
            <td>${it.param_count||0} 个</td>
            <td>${it.sync_status==='new'?chip('新增','green'):chip('更新','blue')}</td>
            <td class="pf-mini">${esc((it.description||'—').slice(0,90))}</td>
          </tr>`).join('')||'<tr><td colspan="4" class="pf-mini" style="text-align:center">端口返回 0 个工具</td></tr>';
          out.innerHTML=`${chip(`扫描成功 · 共 ${d.count} 个（新增 ${d.new_count} / 更新 ${d.update_count}）`,'ok')}
            <div class="pf-mini" style="margin:4px 0">来源：<code>${esc(d.source||'')}</code></div>
            <div style="max-height:220px;overflow:auto;border:1px solid var(--line,#dce3ec);border-radius:8px;margin-top:4px">
              <table class="pf-tbl" style="margin:0"><thead><tr><th>工具 ID / 名称</th><th>参数</th><th>动作</th><th>描述</th></tr></thead><tbody>${rows}</tbody></table>
            </div>`;
          applyBtn.disabled=!(d.count>0);
        }catch(err){ out.innerHTML=chip('扫描失败','bad')+' '+esc(err.message); }
      };
      applyBtn.onclick=async()=>{
        if(s.status!=='published'){ toast('请先发布该服务再同步入库','warn'); return; }
        applyBtn.disabled=true;
        out.innerHTML=chip('正在同步入库…','info');
        try{
          const d=await post('/mcp/services/'+encodeURIComponent(s.service_id)+'/sync',payload(false));
          m.close();
          toast(`同步完成：新增 ${d.created} · 更新 ${d.updated}${d.skipped?' · 跳过 '+d.skipped:''}`,'ok');
          location.reload();
        }catch(err){ applyBtn.disabled=false; out.innerHTML=chip('同步失败','bad')+' '+esc(err.message); }
      };
    });
    root.querySelectorAll('[data-ms-del]').forEach(b=>b.onclick=async()=>{
      if(!await confirmBox('删除 MCP 服务','服务下若仍有工具会被拒绝，请先处理工具。此操作不可撤销。')) return;
      try{await del('/mcp/services/'+b.dataset.msDel);toast('服务已删除','ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
    /* 运行配置：GridStar 程序路径 / 后端 HTTP 地址 / MCP 端口，存 DB 即时生效（重启服务应用）。
       入口位于三软件服务中 GridStar 卡片的操作栏。 */
    const rcBtn=root.querySelector('#runtime-cfg');
    if(rcBtn) rcBtn.onclick=async()=>{
      let cfg={}; try{ cfg=(await get('/settings/runtime')).items||{}; }catch(e){ toast(esc(e.message),'err'); return; }
      const m=modal(`<h3>GridStar 运行配置</h3><div class="pf-form">
        <label class="pf-field" style="grid-column:1/-1"><b>GridStar 程序路径</b><input class="pf-input" id="rc-exe" value="${esc(cfg.gridstar_exe||'')}"></label>
        <label class="pf-field"><b>后端 HTTP 地址</b><input class="pf-input" id="rc-http" value="${esc(cfg.gridstar_http_url||'')}" placeholder="http://127.0.0.1:1313"></label>
        <label class="pf-field"><b>MCP 端口</b><input class="pf-input" id="rc-port" value="${esc(cfg.mcp_port||'5656')}"></label></div>
        <div class="pf-mini" style="margin-top:6px">保存后点 GridStar 服务卡「重启」生效；平台搬迁只需改这里。其他新增端口（如 :1314 / :1315）无需改这里，直接在下方「MCP 服务 → 新建服务」选「HTTP 函数直调」即可独立接入，并支持批量导入或扫描同步工具。</div>
        <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>保存</button></div>`,{wide:true});
      m.el.querySelector('[data-x]').onclick=m.close;
      m.el.querySelector('[data-ok]').onclick=async()=>{try{
        await patch('/settings/runtime',{gridstar_exe:m.el.querySelector('#rc-exe').value,
          gridstar_http_url:m.el.querySelector('#rc-http').value,mcp_port:m.el.querySelector('#rc-port').value});
        m.close();toast('已保存，重启服务后生效','ok');location.reload();
      }catch(e){toast(esc(e.message),'err')}};
    };
    root.querySelectorAll('[data-start]').forEach(b=>b.onclick=async()=>{try{await post('/services/'+b.dataset.start+'/start');toast('已启动','ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
    root.querySelectorAll('[data-stop]').forEach(b=>b.onclick=async()=>{try{await post('/services/'+b.dataset.stop+'/stop');toast('已停止','');location.reload();}catch(e){toast(esc(e.message),'err')}});
    /* 重启：服务端串行 stop→start（/services/{id}/restart），不在前端连发两个请求 */
    root.querySelectorAll('[data-restart]').forEach(b=>b.onclick=async()=>{
      const id=b.dataset.restart; b.disabled=true; const old=b.textContent; b.textContent='重启中';
      try{ await post('/services/'+id+'/restart'); toast('服务已重启','ok'); location.reload(); }
      catch(e){ b.disabled=false; b.textContent=old; toast(esc(e.message),'err'); }
    });
    root.querySelectorAll('[data-pub]').forEach(b=>b.onclick=async()=>{await post('/mcp/services/'+b.dataset.pub+'/publish',{});toast('已发布','ok');location.reload();});
    root.querySelector('#ms-new')?.addEventListener('click',()=>newDialog('新建后端 / MCP 服务',
      `<div class="pf-form" style="margin-top:8px">
        <label class="pf-field"><b>名称</b><input class="pf-input" id="ms-name" placeholder="如：脏几何处理后端(1314)"></label>
        <label class="pf-field"><b>业务域</b><select class="pf-select" id="ms-domain"><option value="geometry">geometry（脏几何/CAD）</option><option value="mesh">mesh（网格生成）</option><option value="solver">solver（求解）</option><option value="post">post（后处理）</option></select></label>
        <label class="pf-field" style="grid-column:1/-1"><b>调用协议</b><select class="pf-select" id="ms-proto">
          <option value="http-rpc" selected>HTTP 函数直调（GridStar 同款，直接填 1314 等端口，无需 MCP 中转）</option>
          <option value="mcp">MCP 协议服务（SSE / Streamable HTTP，如 5656）</option></select></label>
        <label class="pf-field" style="grid-column:1/-1"><b>端点 / 端口</b><input class="pf-input" id="ms-ep" placeholder="直接填端口如 1314，或 http://127.0.0.1:1314"></label>
        <label class="pf-field"><b>版本</b><input class="pf-input" id="ms-ver" value="1.0.0"></label>
        <label class="pf-field" style="justify-content:flex-end"><span style="font-size:12px;display:inline-flex;align-items:center;gap:6px"><input type="checkbox" id="ms-pub" checked> 创建并立即发布（可直接在其下注册工具）</span></label></div>
        <div class="pf-mini" style="margin-top:6px">选「HTTP 函数直调」并发布后：平台对内直接向该端口发送 <code>{"function":工具ID,"param":参数}</code>，同时自动在 <code>/mcp/{service_id}/mcp</code> 动态薄封装为标准 MCP 服务端（0 额外进程），以后新增 1315/1316 端口只需再建一条服务即可。</div>`,
      async(m,taxOf)=>{try{const pub=!!m.el.querySelector('#ms-pub')?.checked;
        await post('/mcp/services',{name:m.el.querySelector('#ms-name').value,endpoint:m.el.querySelector('#ms-ep').value,
          domain:m.el.querySelector('#ms-domain').value,protocol:m.el.querySelector('#ms-proto').value,
          version:m.el.querySelector('#ms-ver').value,publish:pub,tag_ids:taxOf()});
        m.close();toast(pub?'已创建并发布，现在可直接在其下注册工具':'已注册草稿','ok');location.reload();}catch(e){m.el.querySelector('#nd-out').innerHTML=chip('失败','bad')+' '+esc(e.message)}},
      {okText:'保存服务'}));
}
