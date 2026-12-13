import {get,post,esc,chip,statusChip,pct,toast,modal,state,fmtTime,icon,onCleanup,onEvent} from '../core.js';

const PERM_LABELS={approve:'任务审批',knowledge_read:'知识库读',knowledge_write:'知识库写',knowledge_approve:'知识库审批',memory_read:'记忆读',memory_write:'记忆写',memory_approve:'记忆审批',experience_read:'共享经验查看',experience_approve:'共享经验审批',train:'数据集与模型训练',config:'工具与 MCP 配置',user_admin:'用户与角色管理'};
function tabs(a){return `<div class="pf-tabs">${[['users','用户与权限'],['monitor','系统监控']].map(x=>`<div class="pf-tab ${a===x[0]?'active':''}" data-tab="${x[0]}">${x[1]}</div>`).join('')}</div>`}
export default async function(q){
  const active=q.tab||'users';
  const [users,me,roles,perms,sv,kpi,queue,errs,logs,act,evs]=await Promise.all([get('/users'),get('/users/me'),get('/roles'),get('/permissions'),get('/services'),get('/monitor/kpi'),get('/monitor/queue'),get('/monitor/errors'),get('/monitor/logs?limit=40'),get('/agents/activity').catch(()=>({items:[]})),get('/monitor/events?limit=40').catch(()=>({items:[]}))]);
  const html=`<div class="page-head"><div><div class="page-kicker"><i></i>09 · 知识与服务</div><h1 class="page-title">用户管理</h1>
    <p class="page-sub">用户与权限 / 系统监控两个强隔离子模块。5 角色 × 11 权限矩阵；身份切换后全站即时生效；监控指标全部来自事件流与真实采样。</p></div>
    <div class="head-tags">${chip('当前：'+me.name+' · '+me.role_label,'info')}${chip('权限即时生效','ok')}</div></div>
  ${tabs(active)}
  <div class="pf-pane ${active==='users'?'active':''}" data-pane="users">
    <div class="pf-grid g3" style="margin-bottom:12px">${roles.items.map(r=>`<div class="pf-sec"><div class="pf-between"><b>${esc(r.label)}</b><span class="pf-pill">${esc(r.role)}</span></div><div class="pf-mini" style="margin-top:5px">审批 ${r.approve?'✓':'—'} · 写 ${r.write?'✓':'—'} · 训练 ${r.train?'✓':'—'} · 配置 ${r.config?'✓':'—'}</div><div class="pf-mini">scope：${esc(r.scope)}</div></div>`).join('')}</div>
    <div class="pf-split"><section class="pf-sec"><div class="pf-between"><h3>用户</h3><span class="pf-mini">${state.me.switch_allowed?'切换身份后无需刷新页面完成权限重算（本页操作会刷新数据）':'仅平台管理员可切换身份'}</span></div>
      <div data-plist="gv-users" data-psize="10"><table class="pf-tbl" style="margin-top:8px"><thead><tr><th>用户</th><th>角色</th><th>团队 / 项目</th><th>状态</th><th>最近活动</th><th>操作</th></tr></thead><tbody>${users.items.map(u=>`<tr><td><span class="pf-avatar">${esc(u.avatar||u.name.slice(0,1))}</span><b>${esc(u.name)}</b>${u.user_id===me.user_id?chip('当前','info'):''}</td><td>${esc(roles.labels[u.role]||u.role)}</td><td>${esc(u.team||'—')} / ${esc(u.project||'—')}</td><td>${statusChip(u.status==='active'?'connected':'stopped')}</td><td>${esc(fmtTime(u.last_active_at))}</td><td>${u.user_id!==me.user_id && state.me.switch_allowed?`<button class="btn tiny" data-switch="${u.user_id}">切换为此用户</button>`:'—'}</td></tr>`).join('')}</tbody></table></div></section>
      <aside class="pf-sec"><h3>11 项权限矩阵</h3><table class="pf-tbl" style="margin-top:8px"><thead><tr><th>权限</th>${perms.roles.map(r=>`<th>${r}</th>`).join('')}</tr></thead><tbody>${perms.matrix.map(p=>`<tr><td>${esc(PERM_LABELS[p.key]||p.key)}</td>${perms.roles.map(r=>`<td>${p.roles.includes(r)?'✓':'—'}</td>`).join('')}</tr>`).join('')}</tbody></table>
      <div class="pf-mini" style="margin-top:8px">scope 四层：全平台 / 团队 / 项目 / 个人；external 仅可见项目 scope 且匹配其项目。</div></aside></div></div>
  <div class="pf-pane ${active==='monitor'?'active':''}" data-pane="monitor">
    <div class="pf-grid g4">${[['任务总数',kpi.tasks_total],['已完成',kpi.completed],['成功率',kpi.sample_sufficient?pct((kpi.success_rate||0)*100):'样本不足'],['队列',`${queue.queued} 排队 / ${queue.running} 运行`]].map(x=>`<div class="pf-sec"><div class="pf-mini">${x[0]}</div><div style="font-size:26px;font-weight:800">${x[1]}</div></div>`).join('')}</div>
    <section class="pf-sec" style="margin-top:12px"><div class="pf-between"><h3>Agent 活动与吞吐</h3><span class="pf-mini">来自 /agents/activity · 调用 / 失败 / 平均耗时</span></div>
      <table class="pf-tbl" style="margin-top:8px"><thead><tr><th>Agent</th><th>调用</th><th>失败</th><th>总耗时</th><th>平均</th></tr></thead><tbody>${(act.items||[]).map(a=>`<tr><td><b>${esc(a.agent)}</b></td><td>${a.calls}</td><td>${a.failed}</td><td>${a.total_ms}ms</td><td>${a.avg_ms}ms</td></tr>`).join('')||'<tr><td colspan="5"><div class="pf-empty">暂无 Agent 活动</div></td></tr>'}</tbody></table></section>
    <div class="pf-split" style="margin-top:12px"><section class="pf-sec"><div class="pf-between"><h3>资源</h3><span class="pf-mini">10s 采样 · 真实 psutil</span></div><div id="res-box" class="pf-sub" style="margin-top:8px">加载中…</div>
      <div class="pf-grid g2" style="margin-top:10px"><div><b style="font-size:12.5px">服务健康</b>${sv.items.map(s=>`<div class="pf-row" style="margin-top:5px">${statusChip(s.status)}<span>${esc(s.name)}</span><span class="pf-mini">:${s.port}</span></div>`).join('')}</div><div><b style="font-size:12.5px">错误码</b><table class="pf-tbl"><tbody>${errs.items.map(e=>`<tr><td>${esc(e.code)}</td><td>${e.count}</td></tr>`).join('')||'<tr><td colspan="2"><div class="pf-mini">暂无错误</div></td></tr>'}</tbody></table></div></div>
      <div style="margin-top:12px"><b style="font-size:12.5px">实时日志</b><div data-plist="gv-logs" data-psize="10"><div class="pf-feed" style="margin-top:5px">${logs.items.map(l=>`<div class="pf-evt ${l.level==='error'?'bad':l.level==='warn'?'warn':''}"><span class="sq">${esc(fmtTime(l.ts))}</span><span class="ty">${esc(l.level)}</span><span>${esc(l.message)}</span></div>`).join('')||'<div class="pf-empty">暂无日志</div>'}</div></div></div></section>
      <aside class="pf-sec"><div class="pf-between"><h3>事件流</h3><span class="pf-pill info">SSE</span><button class="btn tiny" id="mon-refresh">刷新</button></div><div class="pf-feed" id="mon-feed" style="margin-top:8px">${(evs.items||[]).slice(0,20).map(ev=>`<div class="pf-evt"><span class="sq">#${ev.seq}</span><span class="ty">${esc(ev.event_type)}</span><span>${esc(ev.correlation_id||ev.producer||'')}</span></div>`).join('')||'<div class="pf-mini">暂无历史事件</div>'}</div></aside></div></div>`;
  return {html, mount(root){
    root.querySelectorAll('[data-switch]').forEach(b=>b.onclick=async()=>{try{await post('/users/switch',{user_id:b.dataset.switch});toast('已切换身份','ok');setTimeout(()=>location.reload(),400);}catch(e){toast(esc(e.message),'err')}});
    if(active==='monitor'){ const res=root.querySelector('#res-box'); const load=async()=>{if(document.hidden)return;try{const r=await get('/monitor/resources');res.innerHTML=`CPU <b>${r.cpu}%</b> · 内存 <b>${r.memory}%</b> · 磁盘 <b>${r.disk}%</b> · GPU ${r.gpu==null?'—':r.gpu+'%'}<div class="pf-mini">${esc(r.gpu_note||'')} · 队列 ${r.queue_len}</div>`;}catch(e){res.textContent=e.message}}; load();
      // 定时器必须注册清理：原来返回值被丢弃，每次进出监控页叠加一个 10s 轮询，
      // 闭包持有已卸载的 #res-box 永久打后端。标签页隐藏时也暂停采样。
      const resTimer=setInterval(load,10000); onCleanup(()=>clearInterval(resTimer));
      const feed=root.querySelector('#mon-feed'); const add=ev=>{const el=document.createElement('div');el.className='pf-evt';el.innerHTML=`<span class="sq">#${ev.seq}</span><span class="ty">${esc(ev.event_type)}</span><span>${esc(ev.correlation_id||ev.producer)}</span>`;feed.prepend(el);while(feed.children.length>40)feed.lastChild.remove();};
      root.querySelector('#mon-refresh')?.addEventListener('click',async()=>{try{const r=await get('/monitor/events?limit=40');feed.innerHTML=(r.items||[]).slice(0,20).map(ev=>`<div class="pf-evt"><span class="sq">#${ev.seq}</span><span class="ty">${esc(ev.event_type)}</span><span>${esc(ev.correlation_id||ev.producer||'')}</span></div>`).join('');toast('事件已刷新','ok')}catch(e){toast(e.message,'err')}});
      // onEvent 返回解绑函数，注册进页面清理；原来 window.addEventListener 永不解绑，
      // 每次重进监控页叠加一个监听，向已卸载的 #mon-feed 写节点。
      onCleanup(onEvent('cfd-event',add));
    }
  }};
}
