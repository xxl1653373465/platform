import {get,post,esc,chip,statusChip,pct,toast,modal,state,fmtTime,icon,onCleanup,onEvent} from '../core.js';

const PERM_LABELS={approve:'任务审批',knowledge_read:'知识库读',knowledge_write:'知识库写',knowledge_approve:'知识库审批',memory_read:'记忆读',memory_write:'记忆写',memory_approve:'记忆审批',experience_read:'共享经验查看',experience_approve:'共享经验审批',train:'数据集与模型训练',config:'工具与 MCP 配置',user_admin:'用户与角色管理'};
function tabs(a){return `<div class="pf-tabs">${[['users','用户与权限'],['monitor','系统监控']].map(x=>`<div class="pf-tab ${a===x[0]?'active':''}" data-tab="${x[0]}">${x[1]}</div>`).join('')}</div>`}
export default async function(q){
  const active=q.tab||'users';
  const [users,me,roles,perms,sv,kpi,queue,errs,logs,act,evs]=await Promise.all([get('/users'),get('/users/me'),get('/roles'),get('/permissions'),get('/services'),get('/monitor/kpi'),get('/monitor/queue'),get('/monitor/errors'),get('/monitor/logs?limit=40'),get('/agents/activity').catch(()=>({items:[]})),get('/monitor/events?limit=40').catch(()=>({items:[]}))]);
  const html=`<div class="page-head"><div><div class="page-kicker"><i></i>09 · 知识与服务</div><h1 class="page-title">用户管理</h1></div></div>
  ${tabs(active)}
  <div class="pf-pane ${active==='users'?'active':''}" data-pane="users">
    <div class="pf-split"><section class="pf-sec"><div class="pf-between"><h3>用户列表</h3><span class="pf-mini">${state.me.switch_allowed?'切换身份即时生效':'仅管理员可切换'}</span></div>
      <div data-plist="gv-users" data-psize="10"><table class="pf-tbl" style="margin-top:8px"><thead><tr><th>用户</th><th>角色</th><th>团队 / 项目</th><th>状态</th><th>最近活动</th><th>操作</th></tr></thead><tbody>${users.items.map(u=>`<tr><td><span class="pf-avatar">${esc(u.avatar||u.name.slice(0,1))}</span><b>${esc(u.name)}</b>${u.user_id===me.user_id?chip('当前','info'):''}</td><td>${esc(roles.labels[u.role]||u.role)}</td><td>${esc(u.team||'—')} / ${esc(u.project||'—')}</td><td>${statusChip(u.status==='active'?'connected':'stopped')}</td><td>${esc(fmtTime(u.last_active_at))}</td><td>${u.user_id!==me.user_id && state.me.switch_allowed?`<button class="btn tiny" data-switch="${u.user_id}">切换</button>`:'—'}</td></tr>`).join('')}</tbody></table></div></section>
      <aside class="pf-sec"><h3>权限矩阵</h3><div class="table-scroll" style="margin-top:8px"><table class="pf-tbl gv-perm-tbl"><thead><tr><th>权限</th>${perms.roles.map(r=>`<th>${r}</th>`).join('')}</tr></thead><tbody>${perms.matrix.map(p=>`<tr><td>${esc(PERM_LABELS[p.key]||p.key)}</td>${perms.roles.map(r=>`<td class="gv-ck">${p.roles.includes(r)?'✓':'—'}</td>`).join('')}</tr>`).join('')}</tbody></table></div></aside></div></div>
  <div class="pf-pane ${active==='monitor'?'active':''}" data-pane="monitor">
    <div class="stat-grid">${[['任务总数',kpi.tasks_total,'blue'],['已完成',kpi.completed,'green'],['成功率',kpi.sample_sufficient?pct((kpi.success_rate||0)*100):'—','teal'],['队列',`${queue.queued} / ${queue.running}`,'amber']].map(x=>`<div class="stat-tile ${x[2]}"><div class="st-k">${x[0]}</div><div class="st-v">${x[1]}</div></div>`).join('')}</div>
    <div class="pf-row" style="margin:10px 0;gap:6px">
      <button type="button" class="btn small primary" data-mon-tab="usage">Token 与调用</button>
      <button type="button" class="btn small" data-mon-tab="sys">系统与服务</button>
      <button type="button" class="btn small" data-mon-tab="logs">日志与事件流</button>
    </div>
    <div data-mon-pane="usage">
      <section class="pf-sec"><div class="pf-between"><h3>大模型 Token 用量</h3>
        <div class="pf-row" style="gap:6px"><button class="btn tiny" type="button" data-tu-days="7">近 7 天</button><button class="btn tiny" type="button" data-tu-days="30">近 30 天</button><button class="btn tiny" type="button" data-tu-days="0">全部</button></div></div>
        <div id="tu-box" style="margin-top:8px"><div class="pf-mini">正在统计…</div></div></section>
      <section class="pf-sec" style="margin-top:10px"><div class="pf-between"><h3>调用吞吐</h3></div>
        <table class="pf-tbl" style="margin-top:8px"><thead><tr><th>Agent</th><th>调用</th><th>失败</th><th>总耗时</th><th>平均</th></tr></thead><tbody>${(act.items||[]).map(a=>`<tr><td><b>${esc(a.agent)}</b></td><td>${a.calls}</td><td>${a.failed}</td><td>${a.total_ms}ms</td><td>${a.avg_ms}ms</td></tr>`).join('')||'<tr><td colspan="5"><div class="pf-empty">暂无记录</div></td></tr>'}</tbody></table></section>
    </div>
    <div data-mon-pane="sys" hidden>
      <section class="pf-sec"><div class="pf-between"><h3>系统资源</h3><span class="pf-mini">实时采样</span></div><div id="res-box" class="pf-sub" style="margin-top:8px">加载中…</div>
        <div class="pf-grid g2" style="margin-top:12px"><div><b style="font-size:12.5px">服务健康</b>${sv.items.map(s=>`<div class="pf-row" style="margin-top:6px">${statusChip(s.status)}<span>${esc(s.name)}</span><span class="pf-mini">:${s.port}</span></div>`).join('')}</div><div><b style="font-size:12.5px">错误码</b><table class="pf-tbl" style="margin-top:4px"><tbody>${errs.items.map(e=>`<tr><td>${esc(e.code)}</td><td>${e.count}</td></tr>`).join('')||'<tr><td colspan="2"><div class="pf-mini">暂无错误</div></td></tr>'}</tbody></table></div></div></section>
    </div>
    <div data-mon-pane="logs" hidden>
      <div class="pf-split"><section class="pf-sec"><h3>实时日志</h3><div data-plist="gv-logs" data-psize="12"><div class="pf-feed" style="margin-top:8px">${logs.items.map(l=>`<div class="pf-evt ${l.level==='error'?'bad':l.level==='warn'?'warn':''}"><span class="sq">${esc(fmtTime(l.ts))}</span><span class="ty">${esc(l.level)}</span><span>${esc(l.message)}</span></div>`).join('')||'<div class="pf-empty">暂无日志</div>'}</div></div></section>
        <aside class="pf-sec"><div class="pf-between"><h3>事件流</h3><button class="btn tiny" id="mon-refresh">刷新</button></div><div class="pf-feed" id="mon-feed" style="margin-top:8px">${(evs.items||[]).slice(0,20).map(ev=>`<div class="pf-evt"><span class="sq">#${ev.seq}</span><span class="ty">${esc(ev.event_type)}</span><span>${esc(ev.correlation_id||ev.producer||'')}</span></div>`).join('')||'<div class="pf-mini">暂无历史事件</div>'}</div></aside></div>
    </div>
  </div>`;
  return {html, mount(root){
    root.querySelectorAll('[data-switch]').forEach(b=>b.onclick=async()=>{try{await post('/users/switch',{user_id:b.dataset.switch});toast('已切换身份','ok');setTimeout(()=>location.reload(),400);}catch(e){toast(esc(e.message),'err')}});
    if(active==='monitor'){
      root.querySelectorAll('[data-mon-tab]').forEach(b=>b.onclick=()=>{
        const k=b.dataset.monTab;
        root.querySelectorAll('[data-mon-tab]').forEach(x=>x.classList.toggle('primary',x.dataset.monTab===k));
        root.querySelectorAll('[data-mon-pane]').forEach(p=>p.hidden=p.dataset.monPane!==k);
      });
      const res=root.querySelector('#res-box'); const load=async()=>{if(document.hidden)return;try{const r=await get('/monitor/resources');res.innerHTML=`CPU <b>${r.cpu}%</b> · 内存 <b>${r.memory}%</b> · 磁盘 <b>${r.disk}%</b> · GPU ${r.gpu==null?'—':r.gpu+'%'}<div class="pf-mini">${esc(r.gpu_note||'')} · 队列 ${r.queue_len}</div>`;}catch(e){res.textContent=e.message}}; load();
      // 定时器必须注册清理：原来返回值被丢弃，每次进出监控页叠加一个 10s 轮询，
      // 闭包持有已卸载的 #res-box 永久打后端。标签页隐藏时也暂停采样。
      const resTimer=setInterval(load,10000); onCleanup(()=>clearInterval(resTimer));
      const feed=root.querySelector('#mon-feed'); const add=ev=>{const el=document.createElement('div');el.className='pf-evt';el.innerHTML=`<span class="sq">#${ev.seq}</span><span class="ty">${esc(ev.event_type)}</span><span>${esc(ev.correlation_id||ev.producer)}</span>`;feed.prepend(el);while(feed.children.length>40)feed.lastChild.remove();};
      root.querySelector('#mon-refresh')?.addEventListener('click',async()=>{try{const r=await get('/monitor/events?limit=40');feed.innerHTML=(r.items||[]).slice(0,20).map(ev=>`<div class="pf-evt"><span class="sq">#${ev.seq}</span><span class="ty">${esc(ev.event_type)}</span><span>${esc(ev.correlation_id||ev.producer||'')}</span></div>`).join('');toast('事件已刷新','ok')}catch(e){toast(e.message,'err')}});
      // Token 用量统计加载与日期切换
      const tuBox=root.querySelector('#tu-box');
      const fmtK=n=>n>=1000000?(n/1000000).toFixed(2)+'M':n>=1000?(n/1000).toFixed(1)+'k':String(n||0);
      const loadUsage=async(days=7)=>{
        if(!tuBox) return;
        root.querySelectorAll('[data-tu-days]').forEach(b=>b.classList.toggle('primary', Number(b.dataset.tuDays)===days));
        try{
          const u=await get('/monitor/token-usage?days='+days);
          const ov=u.overview||{};
          const series=u.series||[];
          const maxVal=Math.max(1,...series.map(s=>s.total||0));
          const bars=series.length?`<div style="display:flex;align-items:flex-end;gap:6px;height:78px;padding:6px 4px 2px;border-bottom:1px solid rgba(148,163,184,.2)">${series.slice(-14).map(s=>{
            const hIn=Math.max(2,Math.round((s.input/maxVal)*62));
            const hOut=Math.max(2,Math.round((s.output/maxVal)*62));
            return `<div style="flex:1;min-width:16px;display:flex;flex-direction:column;align-items:center;gap:2px" title="${esc(s.day)}：总计 ${fmtK(s.total)}（输入 ${fmtK(s.input)} / 输出 ${fmtK(s.output)} · ${s.turns} 轮）">
              <div style="display:flex;align-items:flex-end;gap:2px;height:62px"><i style="display:block;width:6px;height:${hIn}px;background:#3b82f6;border-radius:2px 2px 0 0"></i><i style="display:block;width:6px;height:${hOut}px;background:#10b981;border-radius:2px 2px 0 0"></i></div>
              <span class="pf-mini" style="font-size:9px">${esc(s.day.slice(5))}</span></div>`;
          }).join('')}</div>`:'<div class="pf-mini">当前时间范围内暂无对话 Token 记录</div>';
          const mRows=(u.by_model||[]).map(m=>`<tr><td><b>${esc(m.model)}</b></td><td>${m.turns}</td><td>${fmtK(m.input)}</td><td>${fmtK(m.output)}</td><td><b>${fmtK(m.total)}</b></td><td>${m.share_pct}%</td></tr>`).join('')||'<tr><td colspan="6"><div class="pf-mini">暂无模型明细</div></td></tr>';
          tuBox.innerHTML=`<div class="stat-grid" style="grid-template-columns:repeat(4,minmax(0,1fr))">
            <div class="stat-tile blue"><div class="st-k">总 Token</div><div class="st-v">${fmtK(ov.total_tokens)}</div><div class="st-s">${ov.turns||0} 轮对话</div></div>
            <div class="stat-tile teal"><div class="st-k">输入 / 输出</div><div class="st-v">${fmtK(ov.input_tokens)}<small> / ${fmtK(ov.output_tokens)}</small></div><div class="st-s">蓝=输入 · 绿=输出</div></div>
            <div class="stat-tile green"><div class="st-k">实测覆盖率</div><div class="st-v">${ov.measured_pct||0}%</div><div class="st-s">实测 ${ov.measured_turns||0} / 估算 ${ov.estimated_turns||0}</div></div>
            <div class="stat-tile violet"><div class="st-k">平均响应耗时</div><div class="st-v">${ov.avg_latency_ms?((ov.avg_latency_ms/1000).toFixed(1)+'s'):'—'}</div><div class="st-s">RAG ${u.by_route?.rag?.turns||0} / Agent ${u.by_route?.agent?.turns||0}</div></div>
          </div><div style="margin-top:10px">${bars}</div>
          <table class="pf-tbl" style="margin-top:10px"><thead><tr><th>模型</th><th>轮次</th><th>输入</th><th>输出</th><th>总计</th><th>占比</th></tr></thead><tbody>${mRows}</tbody></table>`;
        }catch(e){ tuBox.innerHTML='<div class="pf-mini">用量加载失败：'+esc(e.message)+'</div>'; }
      };
      root.querySelectorAll('[data-tu-days]').forEach(b=>b.onclick=()=>loadUsage(Number(b.dataset.tuDays)));
      loadUsage(7);
      // onEvent 返回解绑函数，注册进页面清理；原来 window.addEventListener 永不解绑，
      // 每次重进监控页叠加一个监听，向已卸载的 #mon-feed 写节点。
      onCleanup(onEvent('cfd-event',add));
    }
  }};
}
