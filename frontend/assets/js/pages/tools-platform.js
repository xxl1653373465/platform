/* 工具与服务页·服务工具管理器（双栏浏览器）与工具 CRUD / 可视化参数编辑 / 在线测试 / 批量导入。
   与 MCP 客户端宽屏双栏管理器共用 .mct-* 样式，实现 MCP 服务与 MCP 客户端 100% 统一交互。 */
import {get,post,patch,del,esc,chip,toast,modal,confirmBox,can} from '../core.js';
import {mountPicker} from '../taxonomy.js';

const PARAM_TYPES=['string','number','integer','boolean','array','object'];

/* 标准 JSON Schema <-> 参数行数组双向转换（可视化参数表与原始 JSON 切换） */
function schemaToRows(sc){
  const props=(sc&&typeof sc==='object'&&sc.properties&&typeof sc.properties==='object')?sc.properties:{};
  const reqSet=new Set(Array.isArray(sc?.required)?sc.required:[]);
  return Object.entries(props).map(([name,spec])=>{
    const s=(spec&&typeof spec==='object')?spec:{};
    let def='';
    if(s.default!==undefined && s.default!==null){
      def=typeof s.default==='object'?JSON.stringify(s.default):String(s.default);
    }
    return {
      name,
      type:PARAM_TYPES.includes(s.type)?s.type:'string',
      required:reqSet.has(name),
      default:def,
      description:String(s.description||''),
    };
  });
}

function parseDefaultVal(raw, type){
  const s=String(raw??'').trim();
  if(!s) return undefined;
  if(type==='number'){ const n=Number(s); return Number.isFinite(n)?n:s; }
  if(type==='integer'){ const n=parseInt(s,10); return Number.isFinite(n)?n:s; }
  if(type==='boolean'){ return s==='true'||s==='1'; }
  if(type==='array'||type==='object'){ try{ return JSON.parse(s); }catch{ return s; } }
  return s;
}

function rowsToSchema(rows){
  const properties={};
  const required=[];
  for(const r of rows){
    const name=(r.name||'').trim();
    if(!name) continue;
    const type=PARAM_TYPES.includes(r.type)?r.type:'string';
    const spec={type};
    if((r.description||'').trim()) spec.description=r.description.trim();
    const defVal=parseDefaultVal(r.default, type);
    if(defVal!==undefined) spec.default=defVal;
    properties[name]=spec;
    if(r.required) required.push(name);
  }
  return {type:'object', properties, required};
}

function schemaSampleArgs(sc){
  const props=(sc&&typeof sc==='object'&&sc.properties&&typeof sc.properties==='object')?sc.properties:{};
  const out={};
  for(const [k,spec] of Object.entries(props)){
    const s=(spec&&typeof spec==='object')?spec:{};
    if(s.default!==undefined){ out[k]=s.default; continue; }
    if(Array.isArray(s.enum)&&s.enum.length){ out[k]=s.enum[0]; continue; }
    switch(s.type){
      case 'number': out[k]=0.0; break;
      case 'integer': out[k]=0; break;
      case 'boolean': out[k]=false; break;
      case 'array': out[k]=[]; break;
      case 'object': out[k]={}; break;
      default: out[k]='';
    }
  }
  return out;
}

function renderParamTable(schema){
  const props=(schema&&typeof schema==='object'&&schema.properties)?schema.properties:{};
  const req=new Set(Array.isArray(schema?.required)?schema.required:[]);
  const keys=Object.keys(props);
  if(!keys.length) return '<div class="pf-mini" style="margin:6px 0">该工具暂无声明入参；点「编辑参数」可逐行补充。</div>';
  return `<table class="pf-tbl mct-ptbl"><thead><tr><th>参数名</th><th>类型</th><th>必填</th><th>说明 / 默认值</th></tr></thead><tbody>
    ${keys.map(k=>{
      const p=props[k]||{};
      const tp=Array.isArray(p.type)?p.type.join('|'):(p.type||'string');
      const def=p.default!==undefined?`（默认：${JSON.stringify(p.default)}）`:'';
      const en=Array.isArray(p.enum)?` 可选：${p.enum.join(' / ')}`:'';
      return `<tr><td class="pf-mono"><b>${esc(k)}</b></td><td class="pf-mono">${esc(tp)}</td>
        <td>${req.has(k)?'<span class="pf-pill warn">必填</span>':'<span class="pf-mini">可选</span>'}</td>
        <td>${esc((p.description||'—')+def+en)}</td></tr>`;
    }).join('')}
  </tbody></table>`;
}

/* 可视化参数表 + 原始 JSON Schema 双模式编辑器（新建工具 / 编辑工具共用） */
function mountParamEditor(host, initialSchema){
  let mode='visual';
  let rows=schemaToRows(initialSchema);
  host.innerHTML=`
    <div class="pf-between" style="margin-bottom:6px;gap:8px;flex-wrap:wrap">
      <div style="display:flex;align-items:center;gap:6px">
        <b style="font-size:12px">参数定义与说明（透传给智能体与动态 MCP）</b>
        <span class="pf-mini" data-pe-cnt></span>
      </div>
      <div style="display:flex;gap:6px">
        <button type="button" class="btn tiny primary" data-pe-mode="visual">可视化参数表</button>
        <button type="button" class="btn tiny" data-pe-mode="json">原始 JSON</button>
      </div>
    </div>
    <div data-pe-visual>
      <div style="overflow:auto;max-height:240px;border:1px solid var(--line,#dce3ec);border-radius:8px;background:var(--panel,#fff)">
        <table class="pf-tbl" style="margin:0;width:100%">
          <thead><tr>
            <th style="width:140px">参数名</th>
            <th style="width:92px">类型</th>
            <th style="width:46px;text-align:center">必填</th>
            <th style="width:92px">默认值</th>
            <th>参数说明（智能体据此填参）</th>
            <th style="width:42px"></th>
          </tr></thead>
          <tbody data-pe-tbody></tbody>
        </table>
      </div>
      <div style="margin-top:6px;display:flex;align-items:center;gap:8px">
        <button type="button" class="btn tiny" data-pe-add>＋ 添加参数</button>
        <span class="pf-mini">无参数的函数可保持为空；复杂嵌套对象可点右上角「原始 JSON」编辑。</span>
      </div>
    </div>
    <div data-pe-json style="display:none">
      <textarea class="pf-textarea pf-mono" data-pe-ta rows="7"></textarea>
    </div>`;

  const tbody=host.querySelector('[data-pe-tbody]');
  const vBox=host.querySelector('[data-pe-visual]');
  const jBox=host.querySelector('[data-pe-json]');
  const ta=host.querySelector('[data-pe-ta]');
  const cntEl=host.querySelector('[data-pe-cnt]');
  const btnV=host.querySelector('[data-pe-mode="visual"]');
  const btnJ=host.querySelector('[data-pe-mode="json"]');

  const collectRows=()=>Array.from(tbody.querySelectorAll('tr[data-pe-row]')).map(tr=>({
    name:tr.querySelector('[data-f="name"]').value,
    type:tr.querySelector('[data-f="type"]').value,
    required:tr.querySelector('[data-f="req"]').checked,
    default:tr.querySelector('[data-f="def"]').value,
    description:tr.querySelector('[data-f="desc"]').value,
  }));

  const updateCount=()=>{
    const n=mode==='visual'?collectRows().filter(r=>r.name.trim()).length
      :(()=>{try{return Object.keys((JSON.parse(ta.value||'{}').properties)||{})}catch{return []}})().length;
    cntEl.textContent=`共 ${n} 个参数`;
  };

  const renderRows=()=>{
    if(!rows.length){
      tbody.innerHTML=`<tr><td colspan="6" class="pf-mini" style="text-align:center;padding:12px;color:var(--muted,#8a97a6)">暂无参数，点击下方「＋ 添加参数」逐行配置</td></tr>`;
      updateCount();
      return;
    }
    tbody.innerHTML=rows.map((r,idx)=>`<tr data-pe-row="${idx}">
      <td style="padding:4px"><input class="pf-input pf-mono" data-f="name" value="${esc(r.name||'')}" placeholder="如 tolerance" style="padding:4px 6px;font-size:12px"></td>
      <td style="padding:4px"><select class="pf-select" data-f="type" style="padding:4px 6px;font-size:12px">${PARAM_TYPES.map(tp=>`<option value="${tp}" ${r.type===tp?'selected':''}>${tp}</option>`).join('')}</select></td>
      <td style="padding:4px;text-align:center"><input type="checkbox" data-f="req" ${r.required?'checked':''}></td>
      <td style="padding:4px"><input class="pf-input pf-mono" data-f="def" value="${esc(r.default||'')}" placeholder="可选" style="padding:4px 6px;font-size:12px"></td>
      <td style="padding:4px"><input class="pf-input" data-f="desc" value="${esc(r.description||'')}" placeholder="参数含义、单位与取值说明" style="padding:4px 6px;font-size:12px"></td>
      <td style="padding:4px;text-align:center"><button type="button" class="btn tiny ghost" data-pe-del="${idx}" title="删除该参数">✕</button></td>
    </tr>`).join('');
    tbody.querySelectorAll('[data-pe-del]').forEach(b=>b.onclick=()=>{
      rows=collectRows();
      rows.splice(Number(b.dataset.peDel),1);
      renderRows();
    });
    tbody.querySelectorAll('input,select').forEach(el=>el.addEventListener('input',updateCount));
    updateCount();
  };

  host.querySelector('[data-pe-add]').onclick=()=>{
    rows=collectRows();
    rows.push({name:'',type:'string',required:false,default:'',description:''});
    renderRows();
    const inputs=tbody.querySelectorAll('[data-f="name"]');
    inputs[inputs.length-1]?.focus();
  };

  const switchMode=(next)=>{
    if(next===mode) return;
    if(next==='json'){
      rows=collectRows();
      ta.value=JSON.stringify(rowsToSchema(rows),null,2);
      vBox.style.display='none';
      jBox.style.display='';
      btnV.classList.remove('primary');
      btnJ.classList.add('primary');
      mode='json';
    }else{
      try{
        const parsed=JSON.parse(ta.value||'{}');
        rows=schemaToRows(parsed);
      }catch{
        toast('当前 JSON 语法有误，请修正后再切回参数表','err');
        return;
      }
      jBox.style.display='none';
      vBox.style.display='';
      btnJ.classList.remove('primary');
      btnV.classList.add('primary');
      mode='visual';
      renderRows();
    }
    updateCount();
  };
  btnV.onclick=()=>switchMode('visual');
  btnJ.onclick=()=>switchMode('json');
  ta.addEventListener('input',updateCount);

  ta.value=JSON.stringify(rowsToSchema(rows),null,2);
  renderRows();

  return {
    getSchema(){
      if(mode==='json'){
        const parsed=JSON.parse(ta.value||'{}');
        if(!parsed||typeof parsed!=='object'||Array.isArray(parsed)) throw new Error('Schema 必须是 JSON 对象');
        return parsed;
      }
      rows=collectRows();
      return rowsToSchema(rows);
    },
    setSchema(sc){
      rows=schemaToRows(sc);
      ta.value=JSON.stringify(sc&&typeof sc==='object'?sc:{type:'object',properties:{},required:[]},null,2);
      if(mode==='visual') renderRows();
      else updateCount();
    },
  };
}

const SAMPLE_BATCH_JSON=JSON.stringify([
  {
    tool_id:'DetectFreeEdges',
    label:'自由边检测',
    description:'检测当前几何模型中的自由边，返回自由边数量与位置列表',
    params:[
      {name:'tolerance',type:'number',required:false,default:0.001,description:'判定容差（mm），默认 0.001'},
      {name:'part_ids',type:'array',required:false,description:'指定检测的部件 ID 列表，为空表示全部'}
    ]
  },
  {
    tool_id:'FillHoles',
    label:'表面补洞',
    description:'自动修补小于指定直径的表面孔洞',
    params:[
      {name:'max_diameter',type:'number',required:true,description:'允许修补的最大孔洞直径（mm）'}
    ]
  }
],null,2);

export function makePlatformTools({root,tools,services,newDialog}){
    const requireConfig=()=>{
      if(can('config')) return true;
      toast('当前身份无配置权限，请先切换为平台管理员','warn');
      return false;
    };

    const openTestTool=(t)=>{
      if(!requireConfig()) return;
      const id=t.tool_id;
      const sample=schemaSampleArgs(t.schema);
      const m=modal(`<h3>在线测试工具 · ${esc(t.label||id)}</h3>
        <div class="pf-mini">函数名：<code class="pf-mono">${esc(t.gs_function||id)}</code> · 路由：<code>${esc(t.service_endpoint||'默认 MCP')}</code>（${t.service_protocol==='http-rpc'?'HTTP 直调':'MCP 转发'}）</div>
        <label class="pf-field" style="margin-top:8px"><b>测试入参 param（JSON 对象，已按参数表预填模板）</b>
          <textarea class="pf-textarea pf-mono" id="tt-args" rows="5">${esc(JSON.stringify(sample,null,2))}</textarea></label>
        <div id="tt-out" class="pf-mini" style="margin-top:8px">填写 JSON 参数后点击「发送测试调用」，结果实时返回。</div>
        <div class="pf-actions" style="justify-content:flex-end;margin-top:10px"><button class="btn" data-x>关闭</button><button class="btn primary" id="tt-run">发送测试调用</button></div>`,{wide:true});
      m.el.querySelector('[data-x]').onclick=m.close;
      m.el.querySelector('#tt-run').onclick=async()=>{
        const out=m.el.querySelector('#tt-out');
        let args={};
        try{ args=JSON.parse(m.el.querySelector('#tt-args').value||'{}'); }catch{ out.innerHTML=chip('JSON 格式错误','bad'); return; }
        out.innerHTML=chip('调用中…','info');
        try{
          const d=await post('/tools/'+encodeURIComponent(id)+'/test',{args});
          out.innerHTML=`${d.ok?chip('调用成功 · '+d.duration_ms+'ms','green'):chip('调用失败 · '+d.duration_ms+'ms','red')} 端点：<code>${esc(d.endpoint||'')}</code>
            <pre class="pf-code" style="margin-top:6px;max-height:240px;overflow:auto">${esc(JSON.stringify(d.ok?d.result:{error:d.error,result:d.result},null,2))}</pre>`;
        }catch(err){ out.innerHTML=chip('请求失败','red')+' '+esc(err.message); }
      };
    };

    const openEditTool=async(t, onSaved)=>{
      if(!requireConfig()) return;
      const id=t.tool_id;
      const sc=await get('/tools/'+encodeURIComponent(id)+'/schema');
      const m=modal(`<h3>编辑工具 ${esc(id)}</h3><div class="pf-form">
        <label class="pf-field"><b>中文标签</b><input class="pf-input" id="t-label" value="${esc(t.label||'')}"></label>
        <label class="pf-field"><b>后端函数名（gs_function）</b><input class="pf-input pf-mono" id="t-fn" value="${esc(t.gs_function||id)}" placeholder="默认同工具 ID"></label>
        <label class="pf-field"><b>分类</b><input class="pf-input" id="t-cat" value="${esc(t.category||t.domain||'')}" placeholder="如：几何处理"></label>
        <label class="pf-field"><b>业务域</b><select class="pf-select" id="t-domain">${['geometry','mesh','solver','post'].map(dm=>`<option value="${dm}" ${(t.domain||'mesh')===dm?'selected':''}>${dm}</option>`).join('')}</select></label>
        <label class="pf-field" style="grid-column:1/-1"><b>工具描述（智能体据此判断何时调用）</b><textarea class="pf-textarea" id="t-desc" rows="2">${esc(t.description||'')}</textarea></label></div>
        <div id="t-pe" style="margin-top:10px"></div>
        <div style="margin-top:10px"><b style="font-size:12px">分类（全平台共用）</b><div id="t-tax"></div></div>
        <div class="pf-actions" style="justify-content:flex-end;margin-top:10px"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>保存</button></div>`,{wide:true});
      const pe=mountParamEditor(m.el.querySelector('#t-pe'), sc.schema||{});
      const tTax=await mountPicker(m.el.querySelector('#t-tax'),{selected:(t.facet_tags||[]).map(x=>x.tag_id),compact:true});
      m.el.querySelector('[data-x]').onclick=m.close;
      m.el.querySelector('[data-ok]').onclick=async()=>{try{
        await patch('/tools/'+encodeURIComponent(id),{label:m.el.querySelector('#t-label').value,
          gs_function:m.el.querySelector('#t-fn').value.trim()||id,
          category:m.el.querySelector('#t-cat').value,
          domain:m.el.querySelector('#t-domain').value,
          description:m.el.querySelector('#t-desc').value,
          schema:pe.getSchema(),
          tag_ids:tTax.getSelected()});
        m.close();toast('工具已更新，动态 MCP 与智能体实时生效','ok');
        if(onSaved) await onSaved(id); else location.reload();
      }catch(e){toast(esc(e.message),'err')}};
    };

    const openNewTool=(presetSvc, onCreated)=>{
      if(!requireConfig()) return;
      const pub=services.items.filter(s=>s.status==='published');
      const presetObj=pub.find(s=>s.service_id===presetSvc);
      const initDom=presetObj?.domain||'geometry';
      let pe=null;
      newDialog('新建工具',
        `<div class="pf-form" style="margin-top:8px">
          <label class="pf-field"><b>工具 ID（后端函数名）</b><input class="pf-input pf-mono" id="nt-id" placeholder="如 DetectFreeEdges"></label>
          <label class="pf-field"><b>中文显示名</b><input class="pf-input" id="nt-label" placeholder="如 自由边检测"></label>
          <label class="pf-field"><b>业务域</b><select class="pf-select" id="nt-domain">${['geometry','mesh','solver','post'].map(dm=>`<option value="${dm}" ${initDom===dm?'selected':''}>${dm}</option>`).join('')}</select></label>
          <label class="pf-field"><b>所属后端服务（仅已发布）</b><select class="pf-select" id="nt-svc">${pub.map(s=>`<option value="${s.service_id}" ${presetSvc===s.service_id?'selected':''}>${esc(s.name)}（${s.protocol==='http-rpc'?'HTTP直调':'MCP'} · ${esc(s.endpoint||'')}）</option>`).join('')||'<option value="">（暂无已发布服务，请先发布）</option>'}</select></label>
          <label class="pf-field" style="grid-column:1/-1"><b>工具描述（智能体据此判断何时调用）</b><textarea class="pf-textarea" id="nt-desc" rows="2" placeholder="说明工具用途、适用场景与返回内容"></textarea></label></div>
          <div id="nt-pe" style="margin-top:10px"></div>
          <div class="pf-mini" style="margin-top:6px">挂在「HTTP 直调」服务（如 1314/1315）下时，平台对内直接发 <code>{"function":工具ID,"param":参数}</code>，同时自动经 <code>/mcp/{service_id}/mcp</code> 对外暴露为标准 MCP 工具。</div>`,
        async(m,taxOf)=>{const out=m.el.querySelector('#nd-out');
          try{const d=await post('/tools',{tool_id:m.el.querySelector('#nt-id').value.trim(),label:m.el.querySelector('#nt-label').value.trim(),
              domain:m.el.querySelector('#nt-domain').value,mcp_service_id:m.el.querySelector('#nt-svc').value,
              description:m.el.querySelector('#nt-desc').value,schema:pe.getSchema(),tag_ids:taxOf()});
            m.close();toast('已创建 '+d.tool_id,'ok');
            if(onCreated) await onCreated(d.tool_id); else location.reload();
          }catch(e){out.innerHTML=chip(e.code||'ERROR','bad')+' '+esc(e.message)}},
        {okText:'创建工具',extra:'<button class="btn" data-ai>AI 帮写描述/参数</button>',
         onMount(m){
           pe=mountParamEditor(m.el.querySelector('#nt-pe'),{type:'object',properties:{},required:[]});
           m.el.querySelector('[data-ai]').onclick=async()=>{
             const out=m.el.querySelector('#nd-out'); out.textContent='AI 生成中…';
             try{const d=await post('/tools/ai-write',{
                 tool_id:m.el.querySelector('#nt-id').value,
                 label:m.el.querySelector('#nt-label').value,
                 domain:m.el.querySelector('#nt-domain').value,
                 description:m.el.querySelector('#nt-desc').value,
               });
               if(d.draft?.description) m.el.querySelector('#nt-desc').value=d.draft.description;
               if(d.draft?.schema) pe.setSchema(d.draft.schema);
               out.textContent='已填入 AI 草稿并同步到参数表，可微调后提交';
             }catch(e){out.textContent=e.message} }; }});
    };

    const openBatchImport=(presetSvc, onDone)=>{
      if(!requireConfig()) return;
      const pub=services.items.filter(s=>s.status==='published');
      if(!pub.length){ toast('暂无已发布服务，请先新建并发布服务','warn'); return; }
      const presetObj=pub.find(s=>s.service_id===presetSvc)||pub[0];
      const m=modal(`<h3>批量导入服务工具</h3>
        <div class="pf-form" style="margin-top:6px">
          <label class="pf-field"><b>目标后端服务（仅已发布）</b>
            <select class="pf-select" id="bi-svc">${pub.map(s=>`<option value="${s.service_id}" ${presetObj.service_id===s.service_id?'selected':''}>${esc(s.name)}（${s.protocol==='http-rpc'?'HTTP直调':'MCP'} · ${esc(s.endpoint||'')}）</option>`).join('')}</select></label>
          <label class="pf-field"><b>默认业务域</b>
            <select class="pf-select" id="bi-domain">${['geometry','mesh','solver','post'].map(dm=>`<option value="${dm}" ${(presetObj.domain||'geometry')===dm?'selected':''}>${dm}</option>`).join('')}</select></label>
          <label class="pf-field" style="grid-column:1/-1"><b>重名处理策略</b>
            <select class="pf-select" id="bi-mode">
              <option value="upsert" selected>存在同名工具时覆盖更新描述与参数（推荐）</option>
              <option value="skip_existing">存在同名工具时跳过不覆盖</option>
            </select></label>
        </div>
        <div class="pf-row" style="margin-top:10px;gap:6px">
          <button type="button" class="btn small primary" data-bi-tab="json">① JSON 粘贴 / 上传文件</button>
          <button type="button" class="btn small" data-bi-tab="ai">② 粘贴接口文档 · AI 识别</button>
        </div>
        <div data-bi-pane="json" style="margin-top:8px">
          <div class="pf-between" style="margin-bottom:6px;gap:8px;flex-wrap:wrap">
            <div class="pf-row" style="gap:6px">
              <label class="btn tiny" style="cursor:pointer">上传 .json 文件<input type="file" id="bi-file" accept=".json,.txt" style="display:none"></label>
              <button type="button" class="btn tiny" id="bi-sample">填入示例模板</button>
            </div>
            <span class="pf-mini" id="bi-count">支持标准 JSON Schema 或简写 params 数组</span>
          </div>
          <textarea class="pf-textarea pf-mono" id="bi-json" rows="10" placeholder='[{"tool_id":"DetectFreeEdges","label":"自由边检测","description":"...","params":[{"name":"tolerance","type":"number","required":false,"description":"容差"}]}]'></textarea>
        </div>
        <div data-bi-pane="ai" style="display:none;margin-top:8px">
          <div class="pf-mini" style="margin-bottom:6px">直接粘贴 1314 侧的 C++ 头文件、Python 函数列表、Markdown 接口表或口述说明，AI 会抽取函数名、描述和参数并填回 JSON 预览区。</div>
          <textarea class="pf-textarea pf-mono" id="bi-doc" rows="9" placeholder="例如：\n1. DetectFreeEdges(tolerance: float=0.001) - 检测自由边\n2. FillHoles(max_diameter: float) - 修补小于指定直径的孔洞"></textarea>
          <div style="margin-top:8px"><button type="button" class="btn small primary" id="bi-ai-run">AI 解析为工具清单 →</button></div>
        </div>
        <div id="bi-out" class="pf-mini" style="margin-top:8px"></div>
        <div class="pf-actions" style="justify-content:flex-end;margin-top:10px">
          <button class="btn" data-x>取消</button>
          <button class="btn primary" id="bi-go">确认批量导入</button>
        </div>`,{wide:true});

      const tabBtns=m.el.querySelectorAll('[data-bi-tab]');
      const panes=m.el.querySelectorAll('[data-bi-pane]');
      const ta=m.el.querySelector('#bi-json');
      const cnt=m.el.querySelector('#bi-count');
      const out=m.el.querySelector('#bi-out');
      const showTab=(k)=>{
        tabBtns.forEach(b=>b.classList.toggle('primary',b.dataset.biTab===k));
        panes.forEach(p=>p.style.display=p.dataset.biPane===k?'':'none');
      };
      tabBtns.forEach(b=>b.onclick=()=>showTab(b.dataset.biTab));

      const refreshCount=()=>{
        const v=ta.value.trim();
        if(!v){ cnt.textContent='支持标准 JSON Schema 或简写 params 数组'; return; }
        try{
          const d=JSON.parse(v);
          const arr=Array.isArray(d)?d:(d.items||d.tools||d.functions);
          if(Array.isArray(arr)) cnt.innerHTML=chip(`已识别 ${arr.length} 个工具`,'ok');
          else cnt.innerHTML=chip('JSON 需为工具数组或包含 items 字段','warn');
        }catch{ cnt.innerHTML=chip('JSON 格式有误','bad'); }
      };
      ta.addEventListener('input',refreshCount);
      m.el.querySelector('#bi-sample').onclick=()=>{ ta.value=SAMPLE_BATCH_JSON; refreshCount(); };
      m.el.querySelector('#bi-file').onchange=async(ev)=>{
        const f=ev.target.files?.[0]; if(!f) return;
        ta.value=await f.text();
        refreshCount();
        out.textContent=`已载入文件：${f.name}`;
      };
      m.el.querySelector('#bi-ai-run').onclick=async()=>{
        const txt=m.el.querySelector('#bi-doc').value.trim();
        if(!txt){ out.innerHTML=chip('请先粘贴接口文档内容','warn'); return; }
        out.innerHTML=chip('AI 正在解析接口文档，请稍候…','info');
        try{
          const d=await post('/tools/ai-parse-batch',{text:txt,domain:m.el.querySelector('#bi-domain').value});
          ta.value=JSON.stringify(d.items||[],null,2);
          showTab('json');
          refreshCount();
          out.innerHTML=chip(`AI 解析完成：提取 ${d.count} 个工具，请核对后点「确认批量导入」`,'ok');
        }catch(e){ out.innerHTML=chip('解析失败','bad')+' '+esc(e.message); }
      };
      m.el.querySelector('[data-x]').onclick=m.close;
      m.el.querySelector('#bi-go').onclick=async()=>{
        const v=ta.value.trim();
        if(!v){ out.innerHTML=chip('请先粘贴或上传工具清单 JSON','warn'); return; }
        out.innerHTML=chip('正在批量导入…','info');
        try{
          const d=await post('/tools/batch',{
            mcp_service_id:m.el.querySelector('#bi-svc').value,
            domain:m.el.querySelector('#bi-domain').value,
            mode:m.el.querySelector('#bi-mode').value,
            json_text:v,
          });
          m.close();
          toast(`批量导入完成：新增 ${d.created} · 更新 ${d.updated}${d.skipped?' · 跳过 '+d.skipped:''}`,'ok');
          if(onDone) await onDone(); else location.reload();
        }catch(e){ out.innerHTML=chip(e.code||'ERROR','bad')+' '+esc(e.message); }
      };
    };

    /* ===== 宽屏双栏服务工具管理器（与 MCP 客户端同款布局 + 在线测试/可视化参数编辑/新建/批量导入/扫描同步） ===== */
    const openServiceToolsModal=(svc)=>{
      let svcTools=(tools.items||[]).filter(t=>t.mcp_service_id===svc.service_id);
      let curFilter='all', curQuery='', activeId=svcTools[0]?.tool_id||'';
      const isHttp=(svc.protocol||'mcp')==='http-rpc';
      const pub=svc.status==='published';
      const gwPath=svc.gateway_mcp_path||(`/mcp/${svc.service_id}/mcp`);
      const gwUrl=(typeof location!=='undefined'&&location.origin&&location.origin!=='null')?(location.origin+gwPath):gwPath;

      const m=modal(`<div class="mct-head">
          <div style="min-width:0">
            <div class="mct-title"><h3>服务工具管理器 · ${esc(svc.name)}</h3>
              ${pub?chip('已发布','green'):chip('草稿','amber')}
              ${isHttp?chip('HTTP 直调 + 动态MCP','teal'):chip('MCP','blue')}
              <span class="pf-mini pf-mono">${esc(svc.endpoint||'')}</span>
            </div>
            <div class="pf-mini" id="mst-stats" style="margin-top:4px"></div>
          </div>
          <div class="pf-row" style="gap:6px;flex-wrap:wrap;flex:0 0 auto">
            <button type="button" class="btn tiny" id="mst-sync">扫描同步</button>
            <button type="button" class="btn tiny" id="mst-batch">批量导入</button>
            <button type="button" class="btn tiny primary" id="mst-new">＋ 新建工具</button>
            <button type="button" class="btn tiny" data-x>关闭</button>
          </div>
        </div>
        ${pub?`<div class="pf-mini" style="margin-bottom:8px;display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <span>标准 MCP 端点：<code class="pf-mono">${esc(gwUrl)}</code></span>
          <button type="button" class="btn tiny ghost" id="mst-copy-mcp" style="padding:1px 6px">复制 MCP</button>
        </div>`:''}
        <div class="mct-toolbar">
          <input class="pf-input mct-search" id="mst-search" placeholder="搜索工具 ID / 中文名 / 功能描述…">
          <div class="mct-chips" id="mst-filters">
            <button type="button" class="mct-chip active" data-f="all">全部</button>
            <button type="button" class="mct-chip" data-f="on">已启用</button>
            <button type="button" class="mct-chip" data-f="off">已停用</button>
            <button type="button" class="mct-chip" data-f="hasp">已配参数</button>
            <button type="button" class="mct-chip" data-f="nop">无参数</button>
          </div>
          <div class="mct-batch">
            <button type="button" class="btn tiny" id="mst-batch-on">筛选全启用</button>
            <button type="button" class="btn tiny" id="mst-batch-off">筛选全停用</button>
          </div>
        </div>
        <div class="mct-body">
          <div class="mct-list-pane" id="mst-list"></div>
          <div class="mct-detail-pane" id="mst-detail"></div>
        </div>`,{wide:true});
      m.el.classList.add('mct-explorer-modal');

      const paramCnt=t=>Object.keys((t.schema&&t.schema.properties)||{}).length;

      const syncCardBadges=()=>{
        svc.tools_count=svcTools.length;
        const cntSlot=root.querySelector(`[data-ms-cnt="${CSS.escape(svc.service_id)}"]`);
        if(cntSlot) cntSlot.innerHTML=chip(svcTools.length+' 个工具','gray');
        const btn=root.querySelector(`[data-ms-tools="${CSS.escape(svc.service_id)}"]`);
        if(btn) btn.textContent=`管理工具 (${svcTools.length})`;
      };

      const reloadFromServer=async(selectId)=>{
        try{
          const fresh=await get('/tools');
          tools.items=fresh.items||[];
          svcTools=tools.items.filter(t=>t.mcp_service_id===svc.service_id);
          if(selectId) activeId=selectId;
          syncCardBadges();
          renderStats(); renderList();
        }catch(e){ toast(esc(e.message),'err'); }
      };

      const filtered=()=>{
        const q=curQuery.trim().toLowerCase();
        return svcTools.filter(t=>{
          if(curFilter==='on' && !t.enabled) return false;
          if(curFilter==='off' && t.enabled) return false;
          if(curFilter==='hasp' && paramCnt(t)===0) return false;
          if(curFilter==='nop' && paramCnt(t)>0) return false;
          if(q){
            const hay=`${t.tool_id} ${t.gs_function||''} ${t.label||''} ${t.description||''}`.toLowerCase();
            if(!hay.includes(q)) return false;
          }
          return true;
        });
      };

      const renderStats=()=>{
        const en=svcTools.filter(t=>t.enabled).length;
        const el=m.el.querySelector('#mst-stats');
        if(el) el.textContent=`共 ${svcTools.length} 个工具 · 已启用 ${en} · 已停用 ${svcTools.length-en} · 修改与启停实时同步至智能体与动态 MCP`;
      };

      const toggleTools=async(ids, enabled)=>{
        if(!requireConfig() || !ids.length) return;
        try{
          await Promise.all(ids.map(id=>post('/tools/'+encodeURIComponent(id)+'/enable',{enabled:enabled?1:0})));
          toast(`已${enabled?'启用':'停用'} ${ids.length} 个工具`,'ok');
          await reloadFromServer(activeId);
        }catch(e){ toast(esc(e.message),'err'); }
      };

      const renderDetail=()=>{
        const box=m.el.querySelector('#mst-detail'); if(!box) return;
        const t=svcTools.find(x=>x.tool_id===activeId);
        if(!t){
          box.innerHTML=`<div class="pf-empty" style="margin:auto;text-align:center">
            ${svcTools.length?'点击左侧工具查看完整描述、入参表并测试/编辑':'该服务下暂无工具。<br>可点右上角「扫描同步」「批量导入」或「＋ 新建工具」添加。'}
          </div>`;
          return;
        }
        const fn=t.gs_function||t.tool_id;
        box.innerHTML=`<div class="mct-d-head">
          <div style="min-width:0">
            <div class="mct-d-name pf-mono">${esc(t.tool_id)}</div>
            <div class="pf-mini" style="margin-top:3px">${esc(t.label||'未填中文名')}${fn!==t.tool_id?` · 后端函数：<code class="pf-mono">${esc(fn)}</code>`:''}</div>
            <div class="pf-row" style="margin-top:6px;gap:6px;flex-wrap:wrap">
              ${chip(t.domain||'mesh','blue')}
              ${t.enabled?chip('已启用','green'):chip('已停用','gray')}
              ${chip('参数 '+paramCnt(t)+' 个','teal')}
            </div>
          </div>
          <div class="pf-row" style="gap:6px;flex-wrap:wrap;flex:0 0 auto">
            <button type="button" class="btn small primary" id="mst-d-test">在线测试</button>
            <button type="button" class="btn small" id="mst-d-edit">编辑参数</button>
            <button type="button" class="btn small" id="mst-d-toggle">${t.enabled?'停用':'启用'}</button>
            <button type="button" class="btn small ghost" id="mst-d-del">删除</button>
          </div>
        </div>
        <div class="mct-d-sec">
          <h4>功能说明</h4>
          <div class="mct-d-desc">${esc(t.description||'暂未填写描述，点击右上角「编辑参数」补充说明以便智能体准确调用。')}</div>
        </div>
        <div class="mct-d-sec">
          <h4>入参定义</h4>
          ${renderParamTable(t.schema)}
        </div>
        <details class="mct-raw-schema"><summary>查看原始 JSON Schema</summary>
          <pre class="pf-code" style="margin-top:6px;max-height:220px;overflow:auto">${esc(JSON.stringify(t.schema||{},null,2))}</pre>
        </details>`;
        box.querySelector('#mst-d-test').onclick=()=>openTestTool(t);
        box.querySelector('#mst-d-edit').onclick=()=>openEditTool(t,(id)=>reloadFromServer(id));
        box.querySelector('#mst-d-toggle').onclick=()=>toggleTools([t.tool_id], !t.enabled);
        box.querySelector('#mst-d-del').onclick=async()=>{
          if(!requireConfig()) return;
          if(!await confirmBox('删除工具',`确定删除工具「${t.tool_id}」？删除后智能体与动态 MCP 端点将立刻移除它。`)) return;
          try{
            await del('/tools/'+encodeURIComponent(t.tool_id));
            toast('工具已删除','ok');
            activeId='';
            await reloadFromServer('');
          }catch(e){ toast(esc(e.message),'err'); }
        };
      };

      const renderList=()=>{
        const listEl=m.el.querySelector('#mst-list'); if(!listEl) return;
        const items=filtered();
        if(!items.length){
          listEl.innerHTML=`<div class="pf-empty" style="margin:12px">${svcTools.length?'当前筛选条件下无匹配工具':'暂无工具，点右上角「扫描同步」或「批量导入」'}</div>`;
          renderDetail();
          return;
        }
        if(!items.some(x=>x.tool_id===activeId)) activeId=items[0].tool_id;
        listEl.innerHTML=items.map(t=>`<div class="mct-row ${t.tool_id===activeId?'active':''} ${t.enabled?'':'off'}" data-tid="${esc(t.tool_id)}">
          <label class="mct-chk" onclick="event.stopPropagation()">
            <input type="checkbox" data-tchk="${esc(t.tool_id)}" ${t.enabled?'checked':''}>
          </label>
          <div class="mct-row-main">
            <div class="mct-row-top">
              <span class="mct-row-nm pf-mono">${esc(t.tool_id)}</span>
              <span class="ag-ro-tag">${paramCnt(t)} 参</span>
            </div>
            <div class="mct-row-desc">${esc(t.label&&t.label!==t.tool_id?(t.label+' · '+(t.description||'')):(t.description||'—'))}</div>
          </div>
        </div>`).join('');
        listEl.querySelectorAll('.mct-row').forEach(el=>el.onclick=()=>{
          activeId=el.dataset.tid;
          listEl.querySelectorAll('.mct-row').forEach(x=>x.classList.toggle('active',x===el));
          renderDetail();
        });
        listEl.querySelectorAll('input[data-tchk]').forEach(cb=>cb.onchange=()=>{
          toggleTools([cb.dataset.tchk], cb.checked);
        });
        renderDetail();
      };

      m.el.querySelector('#mst-search').oninput=(e)=>{ curQuery=e.target.value||''; renderList(); };
      m.el.querySelectorAll('#mst-filters [data-f]').forEach(b=>b.onclick=()=>{
        curFilter=b.dataset.f;
        m.el.querySelectorAll('#mst-filters [data-f]').forEach(x=>x.classList.toggle('active',x===b));
        renderList();
      });
      m.el.querySelector('#mst-batch-on').onclick=()=>{
        const ids=filtered().filter(t=>!t.enabled).map(t=>t.tool_id);
        if(!ids.length){ toast('当前筛选结果已全部启用',''); return; }
        toggleTools(ids, true);
      };
      m.el.querySelector('#mst-batch-off').onclick=()=>{
        const ids=filtered().filter(t=>t.enabled).map(t=>t.tool_id);
        if(!ids.length){ toast('当前筛选结果已全部停用',''); return; }
        toggleTools(ids, false);
      };
      m.el.querySelector('#mst-new').onclick=()=>{
        if(!pub){ toast('该服务仍是草稿，请先点「发布服务」再新建工具','warn'); return; }
        openNewTool(svc.service_id,(id)=>reloadFromServer(id));
      };
      m.el.querySelector('#mst-batch').onclick=()=>{
        if(!pub){ toast('该服务仍是草稿，请先点「发布服务」再批量导入','warn'); return; }
        openBatchImport(svc.service_id,()=>reloadFromServer(activeId));
      };
      m.el.querySelector('#mst-sync').onclick=()=>{
        const syncBtn=root.querySelector(`[data-ms-sync="${CSS.escape(svc.service_id)}"]`);
        if(syncBtn){ m.close(); syncBtn.click(); }
      };
      m.el.querySelector('#mst-copy-mcp')?.addEventListener('click',async()=>{
        try{ await navigator.clipboard.writeText(gwUrl); }catch{
          const ta=document.createElement('textarea'); ta.value=gwUrl; document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove();
        }
        toast('已复制标准 MCP 地址：'+gwUrl,'ok');
      });
      m.el.querySelector('[data-x]').onclick=m.close;
      renderStats(); renderList();
    };

    root.querySelector('#nt-new')?.addEventListener('click',()=>openNewTool(''));
    root.querySelector('#nt-batch')?.addEventListener('click',()=>openBatchImport(''));
    root.querySelectorAll('[data-ms-tools]').forEach(b=>b.onclick=(e)=>{
      e.stopPropagation();
      const s=services.items.find(x=>x.service_id===b.dataset.msTools);
      if(s) openServiceToolsModal(s);
    });
}
