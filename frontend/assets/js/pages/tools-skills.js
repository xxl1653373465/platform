/* 工具与服务页·Skill 域：新建/文件导入/查看/编辑/启停/删除（v3.46 自 tools.js 搬移）。
   makeSkills(ctx) 接线本域 handler；ctx 属性名与原 mount 闭包变量同名，handler 体逐字搬移零改动。
   newDialog 等跨域共享助手由编排器 tools.js 定义并经 ctx 传入。 */
import {get,post,patch,del,esc,chip,toast,modal,confirmBox,defaultPath} from '../core.js';
import {mountPicker} from '../taxonomy.js';

export function makeSkills({root,skillAll,newDialog}){
    root.querySelector('#sk-new')?.addEventListener('click',()=>newDialog('新建 Skill',
      `<div class="pf-form" style="margin-top:8px">
        <label class="pf-field"><b>名称</b><input class="pf-input" id="sk-name"></label>
        <label class="pf-field"><b>域</b><input class="pf-input" id="sk-domain" value="mesh"></label>
        <label class="pf-field" style="grid-column:1/-1"><b>触发条件（逗号分隔关键词）</b><input class="pf-input" id="sk-trigger" placeholder="船舶,船体,水密"></label>
        <label class="pf-field" style="grid-column:1/-1"><b>描述</b><textarea class="pf-textarea" id="sk-desc" rows="2"></textarea></label>
        <label class="pf-field" style="grid-column:1/-1"><b>正文（智能体会读取并注入）</b><textarea class="pf-textarea" id="sk-content" rows="5" placeholder="第一步…第二步…"></textarea></label>
        <label class="pf-field" style="grid-column:1/-1"><b>步骤（每行一个）</b><textarea class="pf-textarea" id="sk-steps" rows="3"></textarea></label></div>`,
      async(m,taxOf)=>{try{
        const steps=m.el.querySelector('#sk-steps').value.split('\n').map(x=>x.trim()).filter(Boolean);
        await post('/skills',{name:m.el.querySelector('#sk-name').value,domain:m.el.querySelector('#sk-domain').value,
          trigger:m.el.querySelector('#sk-trigger').value,description:m.el.querySelector('#sk-desc').value,
          content:m.el.querySelector('#sk-content').value,steps,tag_ids:taxOf()});
        m.close();toast('Skill 已创建，智能体下一轮即可发现','ok');location.reload();
      }catch(e){m.el.querySelector('#nd-out').innerHTML=chip('失败','bad')+' '+esc(e.message)}},
      {extra:'<button class="btn" data-ai>AI 帮写</button>',
       onMount(m){ m.el.querySelector('[data-ai]').onclick=async()=>{
         try{const d=await post('/skills/ai-write',{name:m.el.querySelector('#sk-name').value,domain:m.el.querySelector('#sk-domain').value});
           m.el.querySelector('#sk-trigger').value=d.draft.trigger||'';m.el.querySelector('#sk-desc').value=d.draft.description||'';
           toast('AI 草稿已填入','ok');}catch(e){toast(esc(e.message),'err')}}; }}));
    /* 从磁盘导入 SKILL.md */
    root.querySelector('#sk-import-open')?.addEventListener('click',()=>{
      const m=modal(`<h3>从磁盘导入 SKILL.md</h3>
        <div class="pf-sub" style="margin-top:6px">扫描目录下的 <span class="pf-mono">SKILL.md</span> 与 <span class="pf-mono">*/SKILL.md</span>，读取 frontmatter 与正文。按路径幂等，重复导入只更新不新增。</div>
        <label class="pf-field" style="margin-top:8px"><b>目录</b><input class="pf-input" id="sk-dir" placeholder="${esc(defaultPath('skills_dir', 'skills'))}"></label>
        <div id="sk-import-out" class="pf-mini" style="margin-top:6px"></div>
        <div class="pf-actions" style="justify-content:flex-end;margin-top:10px"><button class="btn" data-x>关闭</button><button class="btn primary" id="sk-import">扫描并导入</button></div>`,{wide:true});
      m.el.querySelector('[data-x]').onclick=m.close;
      m.el.querySelector('#sk-import').onclick=async()=>{
        const out=m.el.querySelector('#sk-import-out'); out.textContent='扫描中…';
        try{const d=await post('/skills/import',{dir:m.el.querySelector('#sk-dir').value});
          out.innerHTML=`${chip('新增 '+d.imported,'ok')} ${chip('更新 '+d.updated,'info')} 共发现 ${d.found.length} 个 SKILL.md`;
          setTimeout(()=>{m.close();location.reload();},1500);
        }catch(e){out.innerHTML=chip('失败','bad')+' '+esc(e.message)}};
    });
    /* Skill 全生命周期：查看正文 / 编辑 / 启停 / 删除 */
    root.querySelectorAll('[data-sk-view]').forEach(b=>b.onclick=async()=>{
      const s=await get('/skills/'+b.dataset.skView);
      modal(`<h3>${esc(s.name)}</h3><div class="pf-row">${chip(s.domain||'mesh')}${chip('v'+(s.version||'1.0.0'))}${chip(s.source==='file'?'文件导入':'手工','info')}</div>
        <div class="pf-mini" style="margin-top:6px">触发：${esc(s.trigger||'—')}</div>
        ${(s.steps||[]).length?`<div style="margin-top:8px"><b>步骤</b><ol class="pf-mini">${s.steps.map(x=>`<li>${esc(String(x))}</li>`).join('')}</ol></div>`:''}
        <div style="margin-top:8px"><b>正文</b><div class="pf-code" style="max-height:340px;overflow:auto;white-space:pre-wrap">${esc(s.content||s.description||'（无正文）')}</div></div>
        ${s.source_path?`<div class="pf-mini pf-mono" style="margin-top:6px">${esc(s.source_path)}</div>`:''}`,{wide:true});
    });
    root.querySelectorAll('[data-sk-edit]').forEach(b=>b.onclick=async()=>{
      // 用全量清单兜底：停用中的 Skill 也能改（/skills/{id} 走启用过滤会 404）
      const s=(skillAll||[]).find(x=>x.skill_id===b.dataset.skEdit) || await get('/skills/'+b.dataset.skEdit);
      const m=modal(`<h3>编辑 Skill</h3><div class="pf-form">
        <label class="pf-field"><b>名称</b><input class="pf-input" id="e-name" value="${esc(s.name)}"></label>
        <label class="pf-field"><b>域</b><input class="pf-input" id="e-domain" value="${esc(s.domain||'')}"></label>
        <label class="pf-field" style="grid-column:1/-1"><b>触发条件</b><input class="pf-input" id="e-trigger" value="${esc(s.trigger||'')}"></label>
        <label class="pf-field" style="grid-column:1/-1"><b>描述</b><textarea class="pf-textarea" id="e-desc" rows="2">${esc(s.description||'')}</textarea></label>
        <label class="pf-field" style="grid-column:1/-1"><b>正文</b><textarea class="pf-textarea" id="e-content" rows="8">${esc(s.content||'')}</textarea></label>
        <label class="pf-field" style="grid-column:1/-1"><b>步骤（每行一个）</b><textarea class="pf-textarea" id="e-steps" rows="3">${esc((s.steps||[]).join('\n'))}</textarea></label></div>
        <div style="margin-top:8px"><b style="font-size:12px">分类（全平台共用）</b><div id="e-tax"></div></div>
        <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>保存</button></div>`,{wide:true});
      const skTax=await mountPicker(m.el.querySelector('#e-tax'),{selected:(s.facet_tags||[]).map(t=>t.tag_id),compact:true});
      m.el.querySelector('[data-x]').onclick=m.close;
      m.el.querySelector('[data-ok]').onclick=async()=>{try{
        await patch('/skills/'+s.skill_id,{name:m.el.querySelector('#e-name').value,domain:m.el.querySelector('#e-domain').value,
          trigger:m.el.querySelector('#e-trigger').value,description:m.el.querySelector('#e-desc').value,
          content:m.el.querySelector('#e-content').value,
          steps:m.el.querySelector('#e-steps').value.split('\n').map(x=>x.trim()).filter(Boolean),
          tag_ids:skTax.getSelected()});
        m.close();toast('已保存，下一轮对话生效','ok');location.reload();}catch(e){toast(esc(e.message),'err')}};
    });
    root.querySelectorAll('[data-sk-toggle]').forEach(b=>b.onclick=async()=>{
      try{await patch('/skills/'+b.dataset.skToggle,{enabled:b.dataset.on==='1'});toast('已切换','ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
    root.querySelectorAll('[data-sk-del]').forEach(b=>b.onclick=async()=>{
      if(!await confirmBox('删除 Skill','删除后智能体实时发现里立刻消失，不会再被匹配或调用。此操作不可撤销。')) return;
      try{await del('/skills/'+b.dataset.skDel);toast('Skill 已删除','ok');location.reload();}catch(e){toast(esc(e.message),'err')}});
}
