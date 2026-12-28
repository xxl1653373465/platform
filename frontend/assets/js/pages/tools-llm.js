/* 工具与服务页·大模型域：服务商/模型启停/新建/编辑/删除/发现模型/测试/设默认（v3.46 自 tools.js 搬移）。
   makeLlm(ctx) 接线本域 handler；ctx 属性名与原 mount 闭包变量同名，handler 体逐字搬移零改动。
   newDialog 等跨域共享助手由编排器 tools.js 定义并经 ctx 传入。 */
import {post,patch,del,esc,chip,toast,modal,confirmBox} from '../core.js';

export function makeLlm({root,providers,llmModels}){
    root.querySelectorAll('[data-lp-toggle]').forEach(b=>b.onclick=async()=>{
      try{ await patch('/llm/providers/'+b.dataset.lpToggle,{enabled:b.dataset.on==='1'?1:0});
        toast('已切换','ok');location.reload(); }catch(e){toast(esc(e.message),'err')}});
    root.querySelectorAll('[data-lm-toggle]').forEach(b=>b.onclick=async()=>{
      try{ await patch('/llm/models/'+b.dataset.lmToggle,{enabled:b.dataset.on==='1'?1:0});
        toast('已切换','ok');location.reload(); }catch(e){toast(esc(e.message),'err')}});
    /* ===== 大模型配置中心 ===== */
    const llmOut=root.querySelector('#llm-out');
    const parseHeadersInput=(raw)=>{
      const s=(raw||'').trim();
      if(!s) return {};
      let obj;
      try{ obj=JSON.parse(s); }catch{ throw new Error('自定义 Headers 必须是合法 JSON 对象，如 {"X-Token":"abc"}'); }
      if(!obj || typeof obj!=='object' || Array.isArray(obj)) throw new Error('自定义 Headers 必须是 JSON 对象');
      return obj;
    };
    /* ＋新增服务商 / ＋新增模型（大模型配置不参与统一分类：它是连接配置，不是知识对象） */
    root.querySelector('#lp-new')?.addEventListener('click',()=>{
      const m=modal(`<h3>新增服务商</h3><div class="pf-form" style="margin-top:8px">
        <label class="pf-field" style="grid-column:1/-1"><b>名称</b><input class="pf-input" id="lp-name" placeholder="如：内网 vLLM / TEI / Ollama / 百炼"></label>
        <label class="pf-field" style="grid-column:1/-1"><b>Base URL</b><input class="pf-input" id="lp-url" placeholder="http://10.0.0.5:8000 或 http://10.0.0.5:8000/v1（自动补全，也支持 TEI/DashScope 完整端点）"></label>
        <label class="pf-field"><b>协议</b><select class="pf-select" id="lp-api"><option value="openai-chat">OpenAI 兼容（含 vLLM / SGLang / Ollama / TEI）</option><option value="anthropic-messages">Anthropic</option></select></label>
        <label class="pf-field"><b>API Key（可空）</b><input class="pf-input" id="lp-key" type="password" placeholder="内网 vLLM / TEI 可留空"></label>
        <label class="pf-field" style="grid-column:1/-1"><b>自定义请求头 Headers（JSON，可空）</b><textarea class="pf-textarea pf-mono" id="lp-headers" rows="2" placeholder='内网网关额外鉴权头，如 {"X-Gateway-Token": "..."}'></textarea></label></div>
        <div class="pf-actions" style="justify-content:flex-end;margin-top:10px"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>保存服务商</button></div>`,{wide:true});
      m.el.querySelector('[data-x]').onclick=m.close;
      m.el.querySelector('[data-ok]').onclick=async()=>{try{
        const headers=parseHeadersInput(m.el.querySelector('#lp-headers').value);
        await post('/llm/providers',{name:m.el.querySelector('#lp-name').value,base_url:m.el.querySelector('#lp-url').value,
          api:m.el.querySelector('#lp-api').value,api_key:m.el.querySelector('#lp-key').value,headers});
        m.close();toast('服务商已保存','ok');location.reload();}catch(e){toast(esc(e.message),'err')}};
    });
    root.querySelector('#lm-new')?.addEventListener('click',()=>{
      const m=modal(`<h3>新增模型</h3><div class="pf-form" style="margin-top:8px">
        <label class="pf-field" style="grid-column:1/-1"><b>所属服务商</b><select class="pf-select" id="lm-provider">${providers.map(p=>`<option value="${p.provider_id}">${esc(p.name)}</option>`).join('')}</select></label>
        <label class="pf-field" style="grid-column:1/-1"><b>服务商侧模型名</b><input class="pf-input" id="lm-api-model" placeholder="如 Qwen2.5-32B-Instruct 或 bge-m3"></label>
        <label class="pf-field"><b>显示名（可空）</b><input class="pf-input" id="lm-label"></label>
        <label class="pf-field"><b>类型</b><select class="pf-select" id="lm-kind"><option value="chat">对话（Chat）</option><option value="embedding">向量化（Embedding）</option><option value="mm_embedding">多模态向量（MM Embedding）</option><option value="reranker">精排（Reranker）</option></select></label></div>
        <div class="pf-mini" style="margin-top:6px">对话模型供智能问答选择；向量模型供文本知识库建库选择；多模态向量模型供以图搜图/缺陷核验/机型识别使用；Reranker 供检索精排。</div>
        <div class="pf-actions" style="justify-content:flex-end;margin-top:10px"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>保存模型</button></div>`,{wide:true});
      m.el.querySelector('[data-x]').onclick=m.close;
      m.el.querySelector('[data-ok]').onclick=async()=>{try{
        await post('/llm/models',{provider_id:m.el.querySelector('#lm-provider').value,
          api_model:m.el.querySelector('#lm-api-model').value,label:m.el.querySelector('#lm-label').value||undefined,
          kind:m.el.querySelector('#lm-kind').value});
        m.close();toast('模型已保存，对话/建库下拉立即可选','ok');location.reload();}catch(e){toast(esc(e.message),'err')}};
    });
    root.querySelectorAll('[data-lp-edit]').forEach(b=>b.onclick=async()=>{
      const p=providers.find(x=>x.provider_id===b.dataset.lpEdit)||{};
      const hdrStr=p.headers&&Object.keys(p.headers).length?JSON.stringify(p.headers,null,2):'';
      const m=modal(`<h3>编辑服务商</h3><div class="pf-form">
        <label class="pf-field" style="grid-column:1/-1"><b>名称</b><input class="pf-input" id="ep-name" value="${esc(p.name||'')}"></label>
        <label class="pf-field" style="grid-column:1/-1"><b>Base URL</b><input class="pf-input" id="ep-url" value="${esc(p.base_url||'')}"></label>
        <label class="pf-field"><b>协议</b><select class="pf-select" id="ep-api"><option value="openai-chat" ${p.api==='openai-chat'?'selected':''}>OpenAI 兼容</option><option value="anthropic-messages" ${p.api==='anthropic-messages'?'selected':''}>Anthropic</option></select></label>
        <label class="pf-field"><b>API Key（********=不改）</b><input class="pf-input" id="ep-key" value="${esc(p.api_key||'')}"></label>
        <label class="pf-field" style="grid-column:1/-1"><b>自定义请求头 Headers（JSON，可空）</b><textarea class="pf-textarea pf-mono" id="ep-headers" rows="2" placeholder='{"X-Gateway-Token": "..."}'>${esc(hdrStr)}</textarea></label></div>
        <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>保存</button></div>`);
      m.el.querySelector('[data-x]').onclick=m.close;
      m.el.querySelector('[data-ok]').onclick=async()=>{try{
        const headers=parseHeadersInput(m.el.querySelector('#ep-headers').value);
        await patch('/llm/providers/'+p.provider_id,{name:m.el.querySelector('#ep-name').value,base_url:m.el.querySelector('#ep-url').value,
          api:m.el.querySelector('#ep-api').value,api_key:m.el.querySelector('#ep-key').value,headers});
        m.close();toast('已保存','ok');location.reload();}catch(e){toast(esc(e.message),'err')}};
    });
    root.querySelectorAll('[data-lp-del]').forEach(b=>b.onclick=async()=>{
      if(!await confirmBox('删除服务商','其下必须没有模型才能删除。此操作不可撤销。')) return;
      try{await del('/llm/providers/'+b.dataset.lpDel);toast('已删除','ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
    root.querySelectorAll('[data-lp-discover]').forEach(b=>b.onclick=async()=>{
      llmOut.textContent='正在调服务商 /models 发现模型…';
      try{const d=await post('/llm/providers/'+b.dataset.lpDiscover+'/discover',{});
        const m=modal(`<h3>发现 ${d.models.length} 个模型</h3>
          <div class="pf-row" style="margin:6px 0 8px"><span class="pf-mini">添加类型：</span>
            <select class="pf-select" id="dm-kind" style="width:200px">
              <option value="chat">对话（Chat）</option>
              <option value="embedding">向量化（Embedding）</option>
              <option value="mm_embedding">多模态向量（MM Embedding）</option>
              <option value="reranker">精排（Reranker）</option>
            </select></div>
          <div style="max-height:300px;overflow:auto">${d.models.map((n,i)=>`<label class="pf-row" style="gap:6px;padding:3px 0"><input type="checkbox" data-dm="${esc(n)}" ${i<3?'checked':''}><span class="pf-mono pf-mini">${esc(n)}</span></label>`).join('')||'<div class="pf-empty">未发现模型</div>'}</div>
          <div class="pf-actions" style="justify-content:flex-end;margin-top:10px"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>添加所选</button></div>`,{wide:true});
        m.el.querySelector('[data-x]').onclick=m.close;
        m.el.querySelector('[data-ok]').onclick=async()=>{
          const sel=[...m.el.querySelectorAll('[data-dm]:checked')].map(x=>x.dataset.dm);
          const kind=m.el.querySelector('#dm-kind')?.value||'chat';
          try{for(const n of sel){await post('/llm/models',{provider_id:b.dataset.lpDiscover,api_model:n,kind});}
            m.close();toast(`已添加 ${sel.length} 个 ${kind} 模型`,'ok');location.reload();}catch(e){toast(esc(e.message),'err')}};
        llmOut.textContent='';
      }catch(e){llmOut.innerHTML=chip('发现失败','bad')+' '+esc(e.message)}});
    root.querySelectorAll('[data-lm-test]').forEach(b=>b.onclick=async()=>{
      llmOut.textContent='连通性测试中…';
      try{const d=await post('/llm/models/'+b.dataset.lmTest+'/test',{});
        let detail='';
        if(d.ok){
          if(d.kind==='embedding'||d.kind==='mm_embedding') detail='向量维度 '+d.dimension;
          else if(d.kind==='reranker'){
            const top=(d.scores||[])[0];
            const sc=top&&typeof top.relevance_score==='number'?top.relevance_score.toFixed(4):'—';
            detail=`重排 ${(d.scores||[]).length} 条，最高分 ${sc}`;
          }else detail=d.reply||'';
        }
        llmOut.innerHTML=d.ok?chip('连通成功 '+d.latency_ms+'ms','ok')+' '+esc(detail)
          :chip('失败','bad')+' '+esc(d.error||'');
      }catch(e){llmOut.innerHTML=chip('失败','bad')+' '+esc(e.message)}});
    root.querySelectorAll('[data-lm-edit]').forEach(b=>b.onclick=async()=>{
      const mm=llmModels.find(x=>x.model_id===b.dataset.lmEdit)||{};
      const m=modal(`<h3>编辑模型</h3><div class="pf-form">
        <label class="pf-field" style="grid-column:1/-1"><b>服务商侧模型名</b><input class="pf-input" id="em-api" value="${esc(mm.api_model||'')}"></label>
        <label class="pf-field"><b>显示名</b><input class="pf-input" id="em-label" value="${esc(mm.label||'')}"></label>
        <label class="pf-field"><b>类型</b><select class="pf-select" id="em-kind"><option value="chat" ${mm.kind==='chat'?'selected':''}>对话（Chat）</option><option value="embedding" ${mm.kind==='embedding'?'selected':''}>向量化（Embedding）</option><option value="mm_embedding" ${mm.kind==='mm_embedding'?'selected':''}>多模态向量（MM Embedding）</option><option value="reranker" ${mm.kind==='reranker'?'selected':''}>精排（Reranker）</option></select></label></div>
        <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>保存</button></div>`);
      m.el.querySelector('[data-x]').onclick=m.close;
      m.el.querySelector('[data-ok]').onclick=async()=>{try{
        await patch('/llm/models/'+mm.model_id,{provider_id:mm.provider_id,api_model:m.el.querySelector('#em-api').value,
          label:m.el.querySelector('#em-label').value,kind:m.el.querySelector('#em-kind').value});
        m.close();toast('已保存','ok');location.reload();}catch(e){toast(esc(e.message),'err')}};
    });
    root.querySelectorAll('[data-lm-default]').forEach(b=>b.onclick=async()=>{
      try{await patch('/llm/models/'+b.dataset.lmDefault,{is_default:true,provider_id:(llmModels.find(x=>x.model_id===b.dataset.lmDefault)||{}).provider_id,api_model:(llmModels.find(x=>x.model_id===b.dataset.lmDefault)||{}).api_model,kind:b.dataset.kind});
        toast('已设为该类型默认模型','ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
    root.querySelectorAll('[data-lm-del]').forEach(b=>b.onclick=async()=>{
      if(!await confirmBox('删除模型','被知识库或智能体引用的模型会被拒绝删除（先解绑）。此操作不可撤销。')) return;
      try{await del('/llm/models/'+b.dataset.lmDel);toast('已删除','ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
}
