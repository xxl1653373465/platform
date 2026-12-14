/* 工具与服务页·MCP 客户端域：端口简写+自动探测试连、宽屏双栏 MCP 工具管理器（分组/搜索/批量启停/结构化参数表）与 CRUD。 */
import {post,patch,del,esc,chip,toast,modal,confirmBox} from '../core.js';
import {mountPicker,openEntityTags} from '../taxonomy.js';

const CAT_ORDER=['all','query','geo','mesh','export','manage','other'];
const CAT_LABELS={
  all:'全部', query:'查询检查', geo:'几何与水密',
  mesh:'网格与边界层', export:'边界与导出', manage:'删除与撤销', other:'其他',
};

function normalizeTools(c){
  return (c.tools||[]).map(t=>{
    if(typeof t==='string') return {name:t, description:'', inputSchema:{}, enabled:1, readonly:false};
    return {
      name:t.name||'',
      description:t.description||'',
      inputSchema:t.inputSchema||t.input_schema||{},
      enabled:t.enabled===0?0:1,
      readonly:!!t.readonly,
    };
  }).filter(t=>t.name);
}

function toolCategory(t){
  const nm=t.name||'';
  if(t.readonly || /^(get|query|list|check|examine|inspect|show|find|count|is)/i.test(nm)) return 'query';
  if(/(delete|remove|clear|undo|redo|reset|close)/i.test(nm)) return 'manage';
  if(/(border|boundary|bc|export|save|cgns|fluent|write|setupborder)/i.test(nm)) return 'export';
  if(/(mesh|grid|aniso|layer|volume|block|ugug|domain|farfield|cell|refine|smooth|size|spacing)/i.test(nm)) return 'mesh';
  if(/(cad|geo|watertight|edge|hole|stitch|face|curve|point|surface|import|open|project|spd|topo|defect|repair|classify|split|segment)/i.test(nm)) return 'geo';
  return 'other';
}

function renderParamTable(schema){
  const props=(schema && typeof schema==='object' && schema.properties) ? schema.properties : {};
  const req=new Set(Array.isArray(schema?.required) ? schema.required : []);
  const keys=Object.keys(props);
  if(!keys.length) return '<div class="pf-mini" style="margin:6px 0">该工具无需入参（或服务端未声明参数结构）。</div>';
  return `<table class="pf-tbl mct-ptbl"><thead><tr><th>参数名</th><th>类型</th><th>必填</th><th>说明 / 默认值</th></tr></thead><tbody>
    ${keys.map(k=>{
      const p=props[k]||{};
      const tp=Array.isArray(p.type)?p.type.join('|'):(p.type||(p.anyOf?'union':'any'));
      const def=p.default!==undefined?`（默认：${JSON.stringify(p.default)}）`:'';
      const en=Array.isArray(p.enum)?` 可选：${p.enum.join(' / ')}`:'';
      return `<tr><td class="pf-mono"><b>${esc(k)}</b></td><td class="pf-mono">${esc(tp)}</td>
        <td>${req.has(k)?'<span class="pf-pill warn">必填</span>':'<span class="pf-mini">可选</span>'}</td>
        <td>${esc((p.description||'—')+def+en)}</td></tr>`;
    }).join('')}
  </tbody></table>`;
}

export function makeClients({root,clients,newDialog}){
    /* ===== 宽屏双栏 MCP 工具管理器（全量展示、搜索/分组/读写筛选、单条与批量无刷新启停、参数检查器） ===== */
    const openClientToolsModal=(c)=>{
      const tools=normalizeTools(c).map(t=>({...t, cat:toolCategory(t)}));
      let curCat='all', curFilter='all', curQuery='', activeName=tools[0]?.name||'';

      const m=modal(`<div class="mct-head">
          <div>
            <div class="mct-title"><h3>MCP 工具管理器 · ${esc(c.name)}</h3>
              ${chip(c.status==='connected'?'已连接':'未连接', c.status==='connected'?'green':'red')}
              <span class="pf-mini pf-mono">${esc(c.endpoint||'')}</span>
            </div>
            <div class="pf-mini" id="mct-stats" style="margin-top:4px"></div>
          </div>
          <button type="button" class="btn tiny" data-x>关闭</button>
        </div>
        <div class="mct-toolbar">
          <input class="pf-input mct-search" id="mct-search" placeholder="搜索工具名 / 功能描述（共 ${tools.length} 个工具）…">
          <div class="mct-chips" id="mct-filters">
            <button type="button" class="mct-chip active" data-f="all">全部</button>
            <button type="button" class="mct-chip" data-f="ro">只读查询</button>
            <button type="button" class="mct-chip" data-f="rw">写 / 生成</button>
            <button type="button" class="mct-chip" data-f="on">已启用</button>
            <button type="button" class="mct-chip" data-f="off">已停用</button>
          </div>
          <div class="mct-batch">
            <button type="button" class="btn tiny" id="mct-batch-on" data-gate="config">筛选全启用</button>
            <button type="button" class="btn tiny" id="mct-batch-off" data-gate="config">筛选全停用</button>
          </div>
        </div>
        <div class="mct-cats" id="mct-cats"></div>
        <div class="mct-body">
          <div class="mct-list-pane" id="mct-list"></div>
          <div class="mct-detail-pane" id="mct-detail"></div>
        </div>`,{wide:true});
      m.el.classList.add('mct-explorer-modal');

      const syncCardBadge=()=>{
        const enCnt=tools.filter(t=>t.enabled).length;
        c.tools_enabled=enCnt;
        // 同步回内存中 clients.items，便于本次不刷新再次打开时状态一致
        const offSet=new Set(tools.filter(t=>!t.enabled).map(t=>t.name));
        (c.tools||[]).forEach(raw=>{ if(raw && typeof raw==='object') raw.enabled=offSet.has(raw.name)?0:1; });
        const slot=root.querySelector(`[data-mc-enabled-cnt="${CSS.escape(c.client_id)}"]`);
        if(slot) slot.innerHTML=chip(enCnt+' 启用','gray');
      };

      const filteredTools=()=>{
        const q=curQuery.trim().toLowerCase();
        return tools.filter(t=>{
          if(curCat!=='all' && t.cat!==curCat) return false;
          if(curFilter==='ro' && !t.readonly) return false;
          if(curFilter==='rw' && t.readonly) return false;
          if(curFilter==='on' && !t.enabled) return false;
          if(curFilter==='off' && t.enabled) return false;
          if(q && !(t.name.toLowerCase().includes(q) || t.description.toLowerCase().includes(q))) return false;
          return true;
        });
      };

      const renderStats=()=>{
        const en=tools.filter(t=>t.enabled).length;
        const ro=tools.filter(t=>t.readonly).length;
        const el=m.el.querySelector('#mct-stats');
        if(el) el.textContent=`共 ${tools.length} 个工具 · 已启用 ${en} · 已停用 ${tools.length-en} · 只读 ${ro} / 写操作 ${tools.length-ro}`;
      };

      const renderCats=()=>{
        const counts={all:tools.length};
        tools.forEach(t=>{ counts[t.cat]=(counts[t.cat]||0)+1; });
        const bar=m.el.querySelector('#mct-cats');
        if(!bar) return;
        bar.innerHTML=CAT_ORDER.filter(k=>k==='all'||counts[k]).map(k=>
          `<button type="button" class="mct-cat ${curCat===k?'active':''}" data-cat="${k}">${CAT_LABELS[k]} <span>${counts[k]||0}</span></button>`
        ).join('');
        bar.querySelectorAll('[data-cat]').forEach(b=>b.onclick=()=>{ curCat=b.dataset.cat; renderCats(); renderList(); });
      };

      const toggleNames=async(names, enabled)=>{
        if(!names.length) return;
        try{
          const d=await post('/mcp/clients/'+encodeURIComponent(c.client_id)+'/tools/toggle',{names, enabled:enabled?1:0});
          const offSet=new Set(d.disabled_tools||[]);
          tools.forEach(t=>{ t.enabled=offSet.has(t.name)?0:1; });
          syncCardBadge();
          renderStats(); renderList(); renderDetail();
          toast(`已${enabled?'启用':'停用'} ${names.length} 个工具，智能体下一轮生效`,'ok');
        }catch(e){ toast(esc(e.message),'err'); renderList(); renderDetail(); }
      };

      const renderDetail=()=>{
        const box=m.el.querySelector('#mct-detail'); if(!box) return;
        const t=tools.find(x=>x.name===activeName);
        if(!t){
          box.innerHTML='<div class="pf-empty" style="margin:auto">点击左侧工具查看完整描述与调用参数</div>';
          return;
        }
        box.innerHTML=`<div class="mct-d-head">
          <div style="min-width:0">
            <div class="mct-d-name pf-mono">${esc(t.name)}</div>
            <div class="pf-row" style="margin-top:6px;gap:6px;flex-wrap:wrap">
              ${chip(CAT_LABELS[t.cat]||t.cat,'blue')}
              ${t.readonly?chip('只读查询','teal'):chip('写 / 执行操作','amber')}
              ${t.enabled?chip('已启用','green'):chip('已停用','gray')}
            </div>
          </div>
          <button type="button" class="btn small ${t.enabled?'':'primary'}" id="mct-d-toggle" data-gate="config">${t.enabled?'停用此工具':'启用此工具'}</button>
        </div>
        <div class="mct-d-sec">
          <h4>功能说明</h4>
          <div class="mct-d-desc">${esc(t.description||'服务端未提供描述')}</div>
        </div>
        <div class="mct-d-sec">
          <h4>入参定义</h4>
          ${renderParamTable(t.inputSchema)}
        </div>
        <details class="mct-raw-schema"><summary>查看原始 JSON Schema</summary>
          <pre class="pf-code" style="margin-top:6px;max-height:220px;overflow:auto">${esc(JSON.stringify(t.inputSchema||{},null,2))}</pre>
        </details>`;
        box.querySelector('#mct-d-toggle')?.addEventListener('click',()=>toggleNames([t.name], !t.enabled));
      };

      const renderList=()=>{
        const listEl=m.el.querySelector('#mct-list'); if(!listEl) return;
        const items=filteredTools();
        if(!items.length){
          listEl.innerHTML='<div class="pf-empty" style="margin:12px">当前筛选条件下无匹配工具</div>';
          return;
        }
        if(!items.some(x=>x.name===activeName)) activeName=items[0].name;
        listEl.innerHTML=items.map(t=>`<div class="mct-row ${t.name===activeName?'active':''} ${t.enabled?'':'off'}" data-tn="${esc(t.name)}">
          <label class="mct-chk" onclick="event.stopPropagation()">
            <input type="checkbox" data-tchk="${esc(t.name)}" ${t.enabled?'checked':''} data-gate="config">
          </label>
          <div class="mct-row-main">
            <div class="mct-row-top">
              <span class="mct-row-nm pf-mono">${esc(t.name)}</span>
              ${t.readonly?'<span class="ag-ro-tag">只读</span>':'<span class="mct-rw-tag">写</span>'}
            </div>
            <div class="mct-row-desc">${esc(t.description||'—')}</div>
          </div>
        </div>`).join('');
        listEl.querySelectorAll('.mct-row').forEach(el=>el.onclick=()=>{
          activeName=el.dataset.tn;
          listEl.querySelectorAll('.mct-row').forEach(x=>x.classList.toggle('active', x===el));
          renderDetail();
        });
        listEl.querySelectorAll('input[data-tchk]').forEach(cb=>cb.onchange=()=>{
          toggleNames([cb.dataset.tchk], cb.checked);
        });
        renderDetail();
      };

      m.el.querySelector('#mct-search').oninput=(e)=>{ curQuery=e.target.value||''; renderList(); };
      m.el.querySelectorAll('#mct-filters [data-f]').forEach(b=>b.onclick=()=>{
        curFilter=b.dataset.f;
        m.el.querySelectorAll('#mct-filters [data-f]').forEach(x=>x.classList.toggle('active',x===b));
        renderList();
      });
      m.el.querySelector('#mct-batch-on').onclick=()=>{
        const names=filteredTools().filter(t=>!t.enabled).map(t=>t.name);
        if(!names.length){ toast('当前筛选结果已全部启用',''); return; }
        toggleNames(names, true);
      };
      m.el.querySelector('#mct-batch-off').onclick=()=>{
        const names=filteredTools().filter(t=>t.enabled).map(t=>t.name);
        if(!names.length){ toast('当前筛选结果已全部停用',''); return; }
        toggleNames(names, false);
      };
      m.el.querySelector('[data-x]').onclick=m.close;
      renderStats(); renderCats(); renderList();
    };

    root.querySelectorAll('[data-mc-tools]').forEach(b=>b.onclick=(e)=>{
      e.stopPropagation();
      const c=clients.items.find(x=>x.client_id===b.dataset.mcTools);
      if(c) openClientToolsModal(c);
    });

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

    root.querySelectorAll('[data-mc-tags]').forEach(b=>b.onclick=()=>openEntityTags('mcp_client',b.dataset.mcTags,b.dataset.nm,()=>location.reload()));
    root.querySelectorAll('[data-mc-del]').forEach(b=>b.onclick=async()=>{
      if(!await confirmBox('删除 MCP 客户端','删除后其远程工具在能力发现里立刻消失。此操作不可撤销。')) return;
      try{await del('/mcp/clients/'+b.dataset.mcDel);toast('客户端已删除','ok');location.reload();}catch(e){toast(esc(e.message),'err')}});

    /* ＋新增 MCP 客户端（支持直接填端口号/IP:端口 + 一键试连探测预览工具数 + 自动探测 SSE/HTTP） */
    root.querySelector('#mc-new')?.addEventListener('click',()=>newDialog('新增 MCP 客户端',
      `<div class="pf-form" style="margin-top:8px">
        <label class="pf-field" style="grid-column:1/-1"><b>名称</b><input class="pf-input" id="mc-name" value="GridStarAgent"></label>
        <label class="pf-field" style="grid-column:1/-1"><b>端点 / 端口</b>
          <div class="pf-row" style="gap:6px">
            <input class="pf-input" id="mc-ep" style="flex:1" placeholder="直接填端口如 5656，或 10.0.0.5:5656 / http://127.0.0.1:5656/sse" value="http://127.0.0.1:5656">
            <button type="button" class="btn small" id="mc-probe">试连探测</button>
          </div>
        </label>
        <label class="pf-field"><b>传输协议</b><select class="pf-select" id="mc-tr">
          <option value="auto" selected>自动探测（先 SSE 后 HTTP）</option>
          <option value="sse">SSE</option>
          <option value="http">Streamable HTTP</option>
          <option value="stdio">stdio</option></select></label>
        <label class="pf-field"><b>鉴权</b><select class="pf-select" id="mc-auth"><option value="none">无</option><option value="bearer">Bearer</option><option value="apikey">API Key</option></select></label>
        <label class="pf-field" style="grid-column:1/-1"><b>Token（可空）</b><input class="pf-input" id="mc-token" type="password"></label></div>
        <div id="mc-probe-out" class="pf-mini" style="margin-top:6px">输入端口号或地址后可点「试连探测」提前扫描工具数量，或直接注册入库。</div>`,
      async(m,taxOf)=>{ const out=m.el.querySelector('#nd-out'); out.textContent='连接并扫描工具…';
        try{const d=await post('/mcp/clients',{name:m.el.querySelector('#mc-name').value,endpoint:m.el.querySelector('#mc-ep').value,
            transport:m.el.querySelector('#mc-tr').value,auth:m.el.querySelector('#mc-auth').value,
            token:m.el.querySelector('#mc-token').value,tag_ids:taxOf()});
          out.innerHTML=`${d.status==='connected'?chip('已连接 · '+d.transport,'ok'):chip('连接失败','bad')} 发现 ${d.tools_count} 个工具 ${esc(d.error||'')}`;
          setTimeout(()=>{m.close();location.reload();},1000);
        }catch(e){out.innerHTML='<span class="pf-pill bad">失败</span> '+esc(e.message)} },
      {okText:'注册并发现工具', onMount(m){
        const btn=m.el.querySelector('#mc-probe'), pout=m.el.querySelector('#mc-probe-out');
        btn.onclick=async()=>{
          btn.disabled=true; pout.innerHTML=chip('探测中…','info')+' 正在扫描端口与工具清单…';
          try{
            const d=await post('/mcp/clients/probe',{
              endpoint:m.el.querySelector('#mc-ep').value,
              transport:m.el.querySelector('#mc-tr').value,
              auth:m.el.querySelector('#mc-auth').value,
              token:m.el.querySelector('#mc-token').value,
            });
            if(d.status==='connected'){
              const sample=(d.tools_preview||[]).slice(0,6).join('、');
              pout.innerHTML=`${chip('连通成功 · '+d.transport+' · '+d.latency_ms+'ms','green')} 扫描到 <b>${d.tools_count}</b> 个工具（端点：<code>${esc(d.endpoint)}</code>）${sample?`<div style="margin-top:3px">示例：${esc(sample)}${d.tools_count>6?' …':''}</div>`:''}`;
            }else{
              pout.innerHTML=`${chip('未连通','red')} ${esc(d.error||'无法连接到该端口')}（尝试端点：<code>${esc(d.endpoint||'')}</code>）`;
            }
          }catch(e){ pout.innerHTML=`${chip('探测失败','red')} ${esc(e.message)}`; }
          finally{ btn.disabled=false; }
        };
      }}));

    root.querySelector('#mc-json')?.addEventListener('click',async()=>{const txt=prompt('粘贴 mcpServers JSON','{"GridStarAgent":{"url":"http://127.0.0.1:5656/sse"}}'); if(!txt) return; try{const d=await post('/mcp/clients/import',{mcpServers:JSON.parse(txt)});toast(`已导入 ${d.items.length} 个客户端`,'ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
    root.querySelectorAll('[data-test]').forEach(b=>b.onclick=async()=>{toast('重连扫描中…','');try{const d=await post('/mcp/clients/'+b.dataset.test+'/test',{});toast(`状态 ${d.status}，扫描到 ${d.tools_count} 个工具`,'ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
    root.querySelectorAll('[data-cstop]').forEach(b=>b.onclick=async()=>{await post('/mcp/clients/'+b.dataset.cstop+'/stop',{});toast('已停止','');location.reload();});
}
