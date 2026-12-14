/* 工具与服务页·智能体域：三路严格挂载选择器（MCP/平台工具 + Skill + 知识库）与新建/编辑/启停/删除。
   v3.54 方案 A：每个维度独立显式开关「仅已挂载（默认，未挂=0）/ 全平台开放」，支持按 MCP 客户端一键整包挂载。 */
import {get,post,patch,del,esc,chip,toast,modal,confirmBox} from '../core.js';
import {mountPicker} from '../taxonomy.js';

function mountSummary(st){
  const t=st.tools_mode==='all'?'全平台开放':`已挂载 ${(st.tools||[]).length} 个`;
  const s=st.skills_mode==='all'?'全平台开放':`已挂载 ${(st.skills||[]).length} 个`;
  const k=st.knowledge_mode==='all'?'全平台开放':`已挂载 ${(st.knowledge_libs||[]).length} 个`;
  return `工具/MCP：<b>${esc(t)}</b> ｜ Skill：<b>${esc(s)}</b> ｜ 知识库：<b>${esc(k)}</b>`;
}

export function makeAgents({root,agentList,agentCats,llmModels,newDialog}){
    /* ===== 三路统一挂载选择器（支持 MCP 客户端整包一键勾选 + 只读快捷勾选 + 三路显式开关） ===== */
    const mountCapabilityPicker=async(cur)=>{
      const d=await get('/agents/mountable');
      const selTools=new Set(cur.tools||[]);
      const selSkills=new Set(cur.skills||[]);
      const selLibs=new Set(cur.knowledge_libs||[]);
      let toolsMode=cur.tools_mode||'mounted';
      let skillsMode=cur.skills_mode||'mounted';
      let kbMode=cur.knowledge_mode||'mounted';
      const clients=d.mcp_clients||[];
      const platTools=d.tools||[];
      const skills=d.skills||[];
      const libs=d.libraries||[];

      const renderClientBlock=(cl, idx)=>{
        const ids=cl.tools.map(t=>t.id);
        const hit=ids.filter(id=>selTools.has(id)).length;
        const allOn=ids.length>0 && hit===ids.length;
        return `<details class="ag-mcp-grp" data-cl-idx="${idx}" ${idx===0?'open':''}>
          <summary class="ag-mcp-head">
            <label class="ag-mcp-chk" onclick="event.stopPropagation()">
              <input type="checkbox" data-cl-all="${idx}" ${allOn?'checked':''}>
              <b>${esc(cl.name)}</b>
            </label>
            <span class="pf-mini ag-mcp-cnt" data-cl-cnt="${idx}">已选 ${hit}/${ids.length}</span>
            <button type="button" class="btn tiny" data-cl-ro="${idx}" onclick="event.stopPropagation()">仅选只读</button>
          </summary>
          <div class="ag-mcp-tools">
            ${cl.tools.map(t=>`<label class="ag-chk-item" data-search="${esc((t.id+' '+cl.name).toLowerCase())}">
              <input type="checkbox" data-mt="${esc(t.id)}" data-cl="${idx}" data-ro="${t.readonly?1:0}" ${selTools.has(t.id)?'checked':''}>
              <span class="pf-mono">${esc(t.id)}</span>
              ${t.readonly?'<span class="ag-ro-tag">只读</span>':''}
            </label>`).join('')}
          </div>
        </details>`;
      };

      const m=modal(`<h3>配置智能体能力挂载</h3>
        <div class="pf-mini" style="margin-bottom:8px">默认采用<b>「仅已挂载」</b>严格隔离：挂在哪个智能体上，哪个智能体才能用（未勾选 = 0）；如需跨挂载访问请显式切为「全平台开放」。</div>
        <div class="ag-mp-tabs">
          <button type="button" class="ag-mp-tab active" data-mp-tab="tools">工具 / MCP</button>
          <button type="button" class="ag-mp-tab" data-mp-tab="skills">Skill（${skills.length}）</button>
          <button type="button" class="ag-mp-tab" data-mp-tab="kb">知识库（${libs.length}）</button>
        </div>

        <div class="ag-mp-pane active" data-mp-pane="tools">
          <div class="ag-mp-bar">
            <label class="ag-mode-opt"><input type="radio" name="mp-tm" value="mounted" ${toolsMode==='mounted'?'checked':''}> 仅已挂载（推荐）</label>
            <label class="ag-mode-opt"><input type="radio" name="mp-tm" value="all" ${toolsMode==='all'?'checked':''}> 全平台开放</label>
            <input class="pf-input ag-mp-filter" id="mp-t-filter" placeholder="筛选工具名 / 客户端…">
            <button type="button" class="btn tiny" id="mp-t-ro">全选只读</button>
            <button type="button" class="btn tiny" id="mp-t-clear">清空</button>
          </div>
          <div class="ag-mp-body ${toolsMode==='all'?'dimmed':''}" id="mp-t-body">
            ${clients.length?`<div class="ag-mp-sec-title">MCP 远程客户端（支持整包一键勾选）</div>${clients.map(renderClientBlock).join('')}`:'<div class="pf-mini" style="margin:6px 0">暂无已连接的 MCP 客户端</div>'}
            <div class="ag-mp-sec-title" style="margin-top:10px">平台纳管工具（${platTools.length}）
              ${platTools.length?'<button type="button" class="btn tiny" id="mp-pt-all" style="margin-left:8px">全选平台工具</button>':''}
            </div>
            <div class="ag-mcp-tools">${platTools.map(t=>`<label class="ag-chk-item" data-search="${esc((t.id+' '+(t.label||'')).toLowerCase())}">
              <input type="checkbox" data-mt="${esc(t.id)}" data-pt="1" data-ro="${t.readonly?1:0}" ${selTools.has(t.id)?'checked':''}>
              <span class="pf-mono">${esc(t.id)}</span>
              ${t.readonly?'<span class="ag-ro-tag">只读</span>':''}
            </label>`).join('')||'<div class="pf-mini">暂无平台工具</div>'}</div>
          </div>
        </div>

        <div class="ag-mp-pane" data-mp-pane="skills">
          <div class="ag-mp-bar">
            <label class="ag-mode-opt"><input type="radio" name="mp-sm" value="mounted" ${skillsMode==='mounted'?'checked':''}> 仅已挂载（推荐）</label>
            <label class="ag-mode-opt"><input type="radio" name="mp-sm" value="all" ${skillsMode==='all'?'checked':''}> 全平台开放</label>
            <span class="grow"></span>
            <button type="button" class="btn tiny" id="mp-s-all">全选</button>
            <button type="button" class="btn tiny" id="mp-s-clear">清空</button>
          </div>
          <div class="ag-mp-body ${skillsMode==='all'?'dimmed':''}" id="mp-s-body">
            <div class="ag-list-grid">${skills.map(s=>`<label class="ag-pick-card">
              <input type="checkbox" data-ms="${esc(s.id)}" ${selSkills.has(s.id)?'checked':''}>
              <div><b>${esc(s.name)}</b><div class="pf-mini pf-mono">${esc(s.id)}${s.domain?' · '+esc(s.domain):''} · ${s.file_count||1} 文件</div></div>
            </label>`).join('')||'<div class="pf-mini">暂无已启用 Skill</div>'}</div>
          </div>
        </div>

        <div class="ag-mp-pane" data-mp-pane="kb">
          <div class="ag-mp-bar">
            <label class="ag-mode-opt"><input type="radio" name="mp-km" value="mounted" ${kbMode==='mounted'?'checked':''}> 仅已挂载（推荐）</label>
            <label class="ag-mode-opt"><input type="radio" name="mp-km" value="all" ${kbMode==='all'?'checked':''}> 全平台开放</label>
            <span class="grow"></span>
            <button type="button" class="btn tiny" id="mp-k-all">全选</button>
            <button type="button" class="btn tiny" id="mp-k-clear">清空</button>
          </div>
          <div class="ag-mp-body ${kbMode==='all'?'dimmed':''}" id="mp-k-body">
            <div class="ag-list-grid">${libs.map(l=>`<label class="ag-pick-card">
              <input type="checkbox" data-ml="${esc(l.id)}" ${selLibs.has(l.id)?'checked':''}>
              <div><b>${esc(l.name)}</b><div class="pf-mini">${esc(l.id)}${l.domain?' · '+esc(l.domain):''} · 条目 ${l.entries} / 正文 ${l.chunks} 段</div></div>
            </label>`).join('')||'<div class="pf-mini">暂无知识库</div>'}</div>
          </div>
        </div>

        <div class="pf-actions" style="justify-content:space-between;margin-top:12px">
          <span class="pf-mini" id="mp-live-sum"></span>
          <div class="pf-row"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>确定</button></div>
        </div>`,{wide:true});

      const refreshCounts=()=>{
        clients.forEach((cl, idx)=>{
          const boxes=[...m.el.querySelectorAll(`input[data-cl="${idx}"]`)];
          const hit=boxes.filter(b=>b.checked).length;
          const cnt=m.el.querySelector(`[data-cl-cnt="${idx}"]`);
          if(cnt) cnt.textContent=`已选 ${hit}/${boxes.length}`;
          const head=m.el.querySelector(`input[data-cl-all="${idx}"]`);
          if(head){ head.checked=boxes.length>0 && hit===boxes.length; head.indeterminate=hit>0 && hit<boxes.length; }
        });
        const tN=m.el.querySelectorAll('input[data-mt]:checked').length;
        const sN=m.el.querySelectorAll('input[data-ms]:checked').length;
        const kN=m.el.querySelectorAll('input[data-ml]:checked').length;
        const sumEl=m.el.querySelector('#mp-live-sum');
        if(sumEl) sumEl.innerHTML=mountSummary({
          tools_mode:toolsMode, skills_mode:skillsMode, knowledge_mode:kbMode,
          tools:Array(tN), skills:Array(sN), knowledge_libs:Array(kN),
        });
      };

      // Tab 切换
      m.el.querySelectorAll('[data-mp-tab]').forEach(btn=>btn.onclick=()=>{
        const k=btn.dataset.mpTab;
        m.el.querySelectorAll('[data-mp-tab]').forEach(x=>x.classList.toggle('active',x===btn));
        m.el.querySelectorAll('[data-mp-pane]').forEach(p=>p.classList.toggle('active',p.dataset.mpPane===k));
      });
      // 三路模式单选
      m.el.querySelectorAll('input[name="mp-tm"]').forEach(r=>r.onchange=()=>{
        toolsMode=r.value; m.el.querySelector('#mp-t-body')?.classList.toggle('dimmed',toolsMode==='all'); refreshCounts();
      });
      m.el.querySelectorAll('input[name="mp-sm"]').forEach(r=>r.onchange=()=>{
        skillsMode=r.value; m.el.querySelector('#mp-s-body')?.classList.toggle('dimmed',skillsMode==='all'); refreshCounts();
      });
      m.el.querySelectorAll('input[name="mp-km"]').forEach(r=>r.onchange=()=>{
        kbMode=r.value; m.el.querySelector('#mp-k-body')?.classList.toggle('dimmed',kbMode==='all'); refreshCounts();
      });
      // MCP 客户端整包全选 / 仅选只读
      m.el.querySelectorAll('input[data-cl-all]').forEach(cb=>cb.onchange=()=>{
        const idx=cb.dataset.clAll;
        m.el.querySelectorAll(`input[data-cl="${idx}"]`).forEach(x=>{ x.checked=cb.checked; });
        refreshCounts();
      });
      m.el.querySelectorAll('[data-cl-ro]').forEach(btn=>btn.onclick=()=>{
        const idx=btn.dataset.clRo;
        m.el.querySelectorAll(`input[data-cl="${idx}"]`).forEach(x=>{ x.checked=(x.dataset.ro==='1'); });
        refreshCounts();
      });
      m.el.querySelector('#mp-t-ro')?.addEventListener('click',()=>{
        m.el.querySelectorAll('input[data-mt]').forEach(x=>{ x.checked=(x.dataset.ro==='1'); });
        refreshCounts();
      });
      m.el.querySelector('#mp-t-clear')?.addEventListener('click',()=>{
        m.el.querySelectorAll('input[data-mt]').forEach(x=>{ x.checked=false; });
        refreshCounts();
      });
      m.el.querySelector('#mp-pt-all')?.addEventListener('click',()=>{
        m.el.querySelectorAll('input[data-pt="1"]').forEach(x=>{ x.checked=true; });
        refreshCounts();
      });
      m.el.querySelector('#mp-s-all')?.addEventListener('click',()=>{
        m.el.querySelectorAll('input[data-ms]').forEach(x=>{ x.checked=true; }); refreshCounts();
      });
      m.el.querySelector('#mp-s-clear')?.addEventListener('click',()=>{
        m.el.querySelectorAll('input[data-ms]').forEach(x=>{ x.checked=false; }); refreshCounts();
      });
      m.el.querySelector('#mp-k-all')?.addEventListener('click',()=>{
        m.el.querySelectorAll('input[data-ml]').forEach(x=>{ x.checked=true; }); refreshCounts();
      });
      m.el.querySelector('#mp-k-clear')?.addEventListener('click',()=>{
        m.el.querySelectorAll('input[data-ml]').forEach(x=>{ x.checked=false; }); refreshCounts();
      });
      m.el.querySelector('#mp-t-filter')?.addEventListener('input',(e)=>{
        const q=(e.target.value||'').trim().toLowerCase();
        m.el.querySelectorAll('#mp-t-body .ag-chk-item').forEach(el=>{
          el.style.display=!q || (el.dataset.search||'').includes(q) ? '' : 'none';
        });
      });
      m.el.addEventListener('change',(e)=>{
        if(e.target.matches('input[data-mt],input[data-ms],input[data-ml]')) refreshCounts();
      });
      refreshCounts();

      return new Promise(res=>{
        m.el.querySelector('[data-x]').onclick=()=>{m.close();res(null)};
        m.el.querySelector('[data-ok]').onclick=()=>{
          const out={
            tools:[...m.el.querySelectorAll('input[data-mt]:checked')].map(x=>x.dataset.mt),
            skills:[...m.el.querySelectorAll('input[data-ms]:checked')].map(x=>x.dataset.ms),
            knowledge_libs:[...m.el.querySelectorAll('input[data-ml]:checked')].map(x=>x.dataset.ml),
            tools_mode:toolsMode,
            skills_mode:skillsMode,
            knowledge_mode:kbMode,
          };
          m.close();res(out);
        };
      });
    };

    /* ＋新建智能体（默认三路严格挂载：挂了才能用） */
    root.querySelector('#ag-new')?.addEventListener('click',()=>{
      let agMount={
        tools:[], skills:[], knowledge_libs:[],
        tools_mode:'mounted', skills_mode:'mounted', knowledge_mode:'mounted',
      };
      newDialog('新建智能体',
        `<div class="pf-form" style="margin-top:8px">
          <label class="pf-field" style="grid-column:1/-1"><b>名称</b><input class="pf-input" id="ag-name" placeholder="如：船舶网格智能体"></label>
          <label class="pf-field"><b>类别</b><select class="pf-select" id="ag-cat">${(agentCats.length?agentCats:[{key:'business',label:'业务智能体'},{key:'function',label:'功能智能体'}]).map(c=>`<option value="${c.key}">${esc(c.label)}</option>`).join('')}</select></label>
          <label class="pf-field"><b>绑定模型</b><select class="pf-select" id="ag-model"><option value="">默认模型</option>${llmModels.filter(m=>m.kind==='chat'&&m.enabled).map(m=>`<option value="${m.model_id}">${esc(m.label||m.api_model)}</option>`).join('')}</select></label>
          <label class="pf-field" style="grid-column:1/-1"><b>任务描述（调度器据此委派）</b><textarea class="pf-textarea" id="ag-desc" rows="2" placeholder="负责什么领域/什么任务，输入输出是什么"></textarea></label>
          <label class="pf-field" style="grid-column:1/-1"><b>专属工作准则（可空）</b><textarea class="pf-textarea" id="ag-prompt" rows="2"></textarea></label>
          <label class="pf-field"><b>业务领域</b><input class="pf-input" id="ag-domain" placeholder="如 导弹 / 船舶（用于记忆过滤）"></label>
          <label class="pf-field"><b>总调度</b><select class="pf-select" id="ag-disp"><option value="0">否（专业智能体）</option><option value="1">是（可发现并调用其他智能体）</option></select></label></div>
          <div class="ag-mount-box">
            <div class="pf-between"><b>能力挂载（工具/MCP · Skill · 知识库）</b><button type="button" class="btn small primary" id="ag-mount">配置挂载</button></div>
            <div class="pf-mini" id="ag-mount-out" style="margin-top:5px">${mountSummary(agMount)}</div>
          </div>`,
        async(m,taxOf)=>{try{
          await post('/agents/registry',{
            name:m.el.querySelector('#ag-name').value,
            category:m.el.querySelector('#ag-cat').value,
            description:m.el.querySelector('#ag-desc').value,
            system_prompt:m.el.querySelector('#ag-prompt').value,
            domain:m.el.querySelector('#ag-domain').value.trim(),
            model_id:m.el.querySelector('#ag-model').value,
            is_dispatcher:m.el.querySelector('#ag-disp').value==='1'?1:0,
            tools:agMount.tools, skills:agMount.skills, knowledge_libs:agMount.knowledge_libs,
            tools_mode:agMount.tools_mode, skills_mode:agMount.skills_mode, knowledge_mode:agMount.knowledge_mode,
            tag_ids:taxOf(),
          });
          m.close();toast('智能体已创建，总调度下一轮即可发现','ok');location.reload();
        }catch(e){m.el.querySelector('#nd-out').innerHTML=chip('失败','bad')+' '+esc(e.message)}},
        {onMount(m){ m.el.querySelector('#ag-mount').onclick=async()=>{
          const r=await mountCapabilityPicker(agMount); if(!r) return; agMount=r;
          m.el.querySelector('#ag-mount-out').innerHTML=mountSummary(agMount);
        }; }});
    });

    /* 编辑智能体（统一使用三路挂载选择器） */
    root.querySelectorAll('[data-ag-edit]').forEach(b=>b.onclick=async()=>{
      const a=await get('/agents/registry/'+b.dataset.agEdit);
      let cur={
        tools:[...(a.tools||[])],
        skills:[...(a.skills||[])],
        knowledge_libs:[...(a.knowledge_libs||[])],
        tools_mode:a.tools_mode||'mounted',
        skills_mode:a.skills_mode||'mounted',
        knowledge_mode:a.knowledge_mode||'mounted',
      };
      const m=modal(`<h3>编辑智能体 ${esc(a.name)}</h3><div class="pf-form">
        <label class="pf-field"><b>名称</b><input class="pf-input" id="ea-name" value="${esc(a.name)}"></label>
        <label class="pf-field"><b>分类</b><select class="pf-select" id="ea-cat"><option value="business" ${a.category==='business'?'selected':''}>业务智能体</option><option value="function" ${a.category==='function'?'selected':''}>功能智能体</option></select></label>
        <label class="pf-field" style="grid-column:1/-1"><b>任务描述</b><textarea class="pf-textarea" id="ea-desc" rows="2">${esc(a.description||'')}</textarea></label>
        <label class="pf-field" style="grid-column:1/-1"><b>专属工作准则</b><textarea class="pf-textarea" id="ea-prompt" rows="3">${esc(a.system_prompt||'')}</textarea></label>
        <label class="pf-field"><b>绑定模型</b><select class="pf-select" id="ea-model"><option value="">默认模型</option>${llmModels.filter(x=>x.kind==='chat').map(x=>`<option value="${x.model_id}" ${a.model_id===x.model_id?'selected':''}>${esc(x.label||x.api_model)}</option>`).join('')}</select></label>
        <label class="pf-field"><b>总调度</b><select class="pf-select" id="ea-disp"><option value="0" ${a.is_dispatcher?'':'selected'}>否</option><option value="1" ${a.is_dispatcher?'selected':''}>是</option></select></label></div>
        <div style="margin-top:8px"><b style="font-size:12px">分类（全平台共用）</b><div id="ea-tax"></div></div>
        <div style="margin-top:8px"><b style="font-size:12px">检索与记忆策略</b>
          <div class="pf-form" style="margin-top:4px">
            <label class="pf-field"><b>知识检索时机</b><select class="pf-select" id="ea-rag">
              <option value="smart" ${(a.rag_mode||'smart')==='smart'?'selected':''}>智能（按需检索）</option>
              <option value="always" ${a.rag_mode==='always'?'selected':''}>每轮都查</option>
              <option value="off" ${a.rag_mode==='off'?'selected':''}>关闭</option></select></label>
            <label class="pf-field"><b>长期记忆</b><select class="pf-select" id="ea-mem">
              <option value="1" ${a.memory_enabled!==0?'selected':''}>启用（召回历史参数/经验）</option>
              <option value="0" ${a.memory_enabled===0?'selected':''}>关闭</option></select></label>
            <label class="pf-field"><b>业务领域</b><input class="pf-input" id="ea-domain" value="${esc(a.domain||'')}" placeholder="如 导弹（用于记忆/知识过滤）"></label>
          </div>
        </div>
        <div class="ag-mount-box" id="ea-mount-box">
          <div class="pf-between"><b>能力挂载（严格按挂载隔离，可单维开放全平台）</b><button class="btn tiny primary" type="button" data-remount>配置挂载</button></div>
          <div class="pf-mini" id="ea-mount-info" style="margin-top:5px"></div>
        </div>
        <div class="pf-actions" style="justify-content:flex-end;margin-top:10px"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>保存</button></div>`,{wide:true});
      const agTax=await mountPicker(m.el.querySelector('#ea-tax'),{selected:(a.tags||[]).map(t=>t.tag_id),compact:true});
      const renderMountInfo=()=>{
        const info=m.el.querySelector('#ea-mount-info');
        if(info) info.innerHTML=mountSummary(cur);
      };
      m.el.querySelector('[data-remount]').onclick=async()=>{
        const r=await mountCapabilityPicker(cur); if(r){ cur=r; renderMountInfo(); }
      };
      renderMountInfo();
      m.el.querySelector('[data-x]').onclick=m.close;
      m.el.querySelector('[data-ok]').onclick=async()=>{try{
        await patch('/agents/registry/'+a.agent_id,{
          name:m.el.querySelector('#ea-name').value,
          category:m.el.querySelector('#ea-cat').value,
          description:m.el.querySelector('#ea-desc').value,
          system_prompt:m.el.querySelector('#ea-prompt').value,
          model_id:m.el.querySelector('#ea-model').value,
          is_dispatcher:m.el.querySelector('#ea-disp').value==='1'?1:0,
          rag_mode:m.el.querySelector('#ea-rag').value,
          memory_enabled:m.el.querySelector('#ea-mem').value==='1'?1:0,
          domain:m.el.querySelector('#ea-domain').value.trim(),
          tools:cur.tools, skills:cur.skills, knowledge_libs:cur.knowledge_libs,
          tools_mode:cur.tools_mode, skills_mode:cur.skills_mode, knowledge_mode:cur.knowledge_mode,
          tag_ids:agTax.getSelected(),
        });
        m.close();toast('已保存，下一轮对话生效','ok');location.reload();}catch(e){toast(esc(e.message),'err')}};
    });
    root.querySelectorAll('[data-ag-toggle]').forEach(b=>b.onclick=async()=>{
      const a=agentList.find(x=>x.agent_id===b.dataset.agToggle)||{};
      try{await patch('/agents/registry/'+a.agent_id,{name:a.name,enabled:b.dataset.on==='1'?1:0});toast('已切换','ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
    root.querySelectorAll('[data-ag-del]').forEach(b=>b.onclick=async()=>{
      if(!await confirmBox('删除智能体','删除后总调度目录里立刻消失。此操作不可撤销。')) return;
      try{await del('/agents/registry/'+b.dataset.agDel);toast('已删除','ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
}
