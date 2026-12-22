export const API = '/api/v1';
export const state = { me:null, users:[], services:[], tasks:[], approvals:[], events:[], pending:0, offline:false, chatSid:null, paths:{} };
export function defaultPath(key, fallback=''){
  return (state.paths && state.paths[key]) || fallback;
}

/* 页面级状态仓库：切换页签/路由不再丢失识别结果、方案选择、轮次等。
   原型用 localStorage 保存演示态；平台把权威态放后端，这里只缓存 UI 态。 */
const _pageState = {};
export function pageState(key, init){
  if(!_pageState[key]) _pageState[key] = (typeof init==='function'?init():init) || {};
  return _pageState[key];
}
export function resetPageState(key){ delete _pageState[key]; }
export const pages = [
  {id:'workbench', no:'01', name:'工作台', group:'run', desc:'智能指挥 · 协同态势 · 任务总览'},
  {id:'defect', no:'02A', name:'脏几何处理', group:'run', desc:'缺陷识别 · 自动修复 · 人工确认'},
  {id:'mesh', no:'02', name:'网格生成', group:'run', desc:'分部件识别 · 8 阶段生成 · CGNS'},
  {id:'chat', no:'03', name:'智能问答', group:'run', desc:'多智能体编排 · 知识问答'},
  {id:'datasets', no:'04A', name:'数据集管理', group:'data', desc:'业务领域树 · .pgd 转换 · GridStar 标注'},
  {id:'small-models', no:'04B', name:'小模型管理', group:'data', desc:'Pointcept 训练 · 模型启停 · 推理实例'},
  {id:'knowledge', no:'05', name:'知识库', group:'know', desc:'文档向量 · 知识图谱 · 待审'},
  {id:'memory', no:'06', name:'记忆', group:'know', desc:'参数基线 · 经验沉淀 · 台账'},
  {id:'tools', no:'07', name:'工具与服务', group:'know', desc:'MCP · Skill · 模型 · 智能体'},
  {id:'governance', no:'09', name:'用户管理', group:'know', desc:'权限矩阵 · 运行监控'},
];
export const groups = [{id:'run',label:'运行'},{id:'data',label:'数据与训练'},{id:'know',label:'知识与服务'}];

export function esc(v){ return String(v==null?'':v).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
export function parseTags(v){
  if(Array.isArray(v)) return v;
  const t=String(v||'').trim(); if(!t) return [];
  try{ const x=JSON.parse(t); if(Array.isArray(x)) return x; if(typeof x==='string') return x.split(',').filter(Boolean); }catch{}
  return t.split(/[,，;；]/).map(x=>x.trim()).filter(Boolean);
}
export function fmtTime(v){ if(!v) return '—'; try{ const d=new Date(v); return d.toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}); }catch{ return v; } }
export function fmtDate(v){ if(!v) return '—'; try{ return new Date(v).toLocaleString('zh-CN'); }catch{ return v; } }
export function pct(v){ return v==null?'—':(Math.round(Number(v)*10)/10)+'%'; }
export function icon(name,size=16){
  const P={grid:'<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>', play:'<path d="M7 4l13 8-13 8z"/>', check:'<path d="M4 12l5 5L20 6"/>',
  alert:'<path d="M12 3l9 17H3z"/><path d="M12 9v5M12 17h.01"/>', clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  server:'<rect x="3" y="4" width="18" height="6" rx="2"/><rect x="3" y="14" width="18" height="6" rx="2"/><path d="M7 7h.01M7 17h.01"/>',
  bot:'<rect x="4" y="7" width="16" height="12" rx="4"/><path d="M9 12h.01M15 12h.01M9 16h6M12 7V4"/>',
  database:'<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v6c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/><path d="M4 11v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6"/>',
  book:'<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v16H6.5A2.5 2.5 0 0 0 4 21.5z"/><path d="M8 7h8M8 11h6"/>',
  brain:'<path d="M9.5 3a3 3 0 0 0-3 3 3 3 0 0 0-1 5.8A3 3 0 0 0 8 17a3 3 0 0 0 4 2V3z"/><path d="M14.5 3a3 3 0 0 1 3 3 3 3 0 0 1 1 5.8A3 3 0 0 1 16 17a3 3 0 0 1-4 2V3z"/>',
  wrench:'<path d="M14.5 6.5a4 4 0 0 0-5 5L4 17v3h3l5.5-5.5a4 4 0 0 0 5-5l-2.5 2.5-3-3z"/>',
  shield:'<path d="M12 3l8 3v6c0 4.5-3.2 7.8-8 9-4.8-1.2-8-4.5-8-9V6z"/><path d="M9 12l2 2 4-4"/>'};
  return `<svg class="ic" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${P[name]||P.grid}</svg>`;
}
export function chip(text, tone=''){ return `<span class="pf-pill ${tone}">${esc(text)}</span>`; }
export function statusChip(s){
  const map={running:['运行中','info'],queued:['排队','warn'],completed:['已完成','ok'],failed:['失败','bad'],cancelled:['已取消',''],draft:['待确认','warn'],pending:['待审','warn'],approved:['已批准','ok'],rejected:['已驳回','bad'],connected:['已连接','ok'],stopped:['未启动',''],error:['异常','bad'],not_implemented:['未接入',''],success:['通过','ok'],skipped:['跳过',''],starting:['启动中','warn'],quality:['质量校验','info'],published:['已发布','ok'],archived:['历史',''],active:['启用','ok'],disabled:['已停用',''],labeled:['已标注','ok'],review:['待复核','warn'],escalated:['已转人工','bad'],done:['已完成','ok'],idle:['未开始','']};
  const [t,c]=map[s]||[s||'—',''];
  return `<span class="pf-pill ${c}">${esc(t)}</span>`;
}
export function stageName(k){ return {import:'CAD 导入',watertight:'水密与自由边',segment:'自动分部件',surface:'表面网格',aniso:'各向异性',volume:'体网格/外场',space:'空间网格',quality:'质量与 CGNS 导出'}[k]||k; }

export async function api(path, opts={}){
  // 默认 30s 超时：原来裸 fetch 无超时，服务端挂起/网络黑洞会让请求永久占用
  // 连接、UI 卡死。重活（训练/推理）后端走后台线程秒回 run_id，上传走 FormData
  // 不经 api()，流式长连接各自 fetch+reader，均不受此超时影响。
  // 调用方可传 opts.timeout(ms) 覆盖、0 禁用，或 opts.signal 自带 AbortSignal。
  const timeout = opts.timeout ?? 30000;
  const ctrl = new AbortController();
  const timer = timeout>0 ? setTimeout(()=>ctrl.abort(), timeout) : null;
  if(opts.signal) opts.signal.addEventListener('abort', ()=>ctrl.abort(), {once:true});
  try{
    const r = await fetch(API+path, {credentials:'same-origin', headers:{'Content-Type':'application/json',...(opts.headers||{})}, ...opts, signal: ctrl.signal});
    let data=null;
    const txt=await r.text();
    try{ data=txt?JSON.parse(txt):null; }catch{ data={raw:txt}; }
    if(!r.ok){
      const e=(data&&data.error)||{code:'HTTP_'+r.status,message:txt||r.statusText};
      const err=new Error(e.message||'请求失败'); err.code=e.code; err.detail=e.detail; err.status=r.status; err.body=data; throw err;
    }
    return data;
  }catch(e){
    // 区分「本函数超时主动 abort」与「调用方自带 signal 取消」：后者原样抛出由调用方处理。
    if(ctrl.signal.aborted && !(opts.signal&&opts.signal.aborted)){
      const te=new Error('请求超时（'+timeout+'ms）'); te.code='TIMEOUT'; throw te;
    }
    throw e;
  }finally{
    if(timer) clearTimeout(timer);
  }
}
// 短时 GET 响应缓存 + 并发请求去重：
// 同一页面切换/mountFlowBar 重复请求（如 /flow/context、/services）直接命中，
// 任意写操作（POST/PATCH/DELETE）或 SSE 状态变更事件都会立即清空缓存，保证数据强一致。
const _getCache = new Map();     // path -> { ts, data }
const _getInflight = new Map();  // path -> Promise
const GET_CACHE_TTL_MS = 3000;
export function clearGetCache(prefix = '') {
  if (!prefix) { _getCache.clear(); return; }
  for (const k of [..._getCache.keys()]) {
    if (k.startsWith(prefix)) _getCache.delete(k);
  }
}

export const get=(p, opts={})=>{
  const fresh = !!opts.fresh;
  if(!fresh){
    const hit = _getCache.get(p);
    if(hit && (Date.now() - hit.ts) < GET_CACHE_TTL_MS){
      return Promise.resolve(hit.data);
    }
    const inflight = _getInflight.get(p);
    if(inflight) return inflight;
  }
  const req = api(p, opts).then(data=>{
    _getCache.set(p, {ts: Date.now(), data});
    return data;
  }).finally(()=>{
    _getInflight.delete(p);
  });
  _getInflight.set(p, req);
  return req;
};
export const post=(p,b)=>{ clearGetCache(); return api(p,{method:'POST',body:JSON.stringify(b||{})}); };
export const patch=(p,b)=>{ clearGetCache(); return api(p,{method:'PATCH',body:JSON.stringify(b||{})}); };
export const del=(p)=>{ clearGetCache(); return api(p,{method:'DELETE'}); };

/* toast 默认安全：msg 常是 e.message（后端错误会回显用户输入/LLM 内容），
   直接 innerHTML 是注入面。先解析再按白名单重建：只保留无属性的 b/br/i/em/strong
   （少数富文本提示用 <b>），其余一律降级为纯文本。
   已自行 esc() 的调用方不会被二次转义（解析器把实体还原成文本）。 */
const TOAST_OK_TAGS=new Set(['B','BR','I','EM','STRONG']);
function sanitizeToast(msg){
  const tpl=document.createElement('template');
  tpl.innerHTML=String(msg==null?'':msg);
  const walk=node=>{
    for(const n of [...node.childNodes]){
      if(n.nodeType!==1) continue;
      if(!TOAST_OK_TAGS.has(n.tagName)){
        n.replaceWith(document.createTextNode(n.textContent||''));
        continue;
      }
      for(const a of [...n.attributes]) n.removeAttribute(a.name);
      walk(n);
    }
  };
  walk(tpl.content);
  return tpl.innerHTML;
}
export function toast(msg, tone=''){
  const w=document.getElementById('toasts'); const el=document.createElement('div');
  el.className='pf-toast '+tone; el.innerHTML=sanitizeToast(msg); w.appendChild(el);
  setTimeout(()=>{ el.style.opacity='0'; el.style.transition='opacity .3s'; setTimeout(()=>el.remove(),350); }, 3600);
}
export function modal(html, {wide=false}={}){
  const root=document.getElementById('modals');
  const wrap=document.createElement('div'); wrap.className='pf-overlay';
  wrap.innerHTML=`<div class="pf-modal" ${wide?'style="max-width:980px"':''}>${html}</div>`;
  wrap.addEventListener('click',e=>{ if(e.target===wrap) wrap.remove(); });
  root.appendChild(wrap);
  return {el:wrap, close:()=>wrap.remove()};
}
export function closeModal(el){ const w=el.closest('.pf-overlay'); if(w) w.remove(); }
export function confirmBox(title, body, okText='确定'){
  return new Promise(res=>{
    const m=modal(`<h3>${esc(title)}</h3><div class="pf-sub" style="margin-bottom:14px">${body}</div>
      <div class="pf-row" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn primary" data-ok>${esc(okText)}</button></div>`);
    m.el.querySelector('[data-x]').onclick=()=>{m.close();res(false)};
    m.el.querySelector('[data-ok]').onclick=()=>{m.close();res(true)};
  });
}

export function taskCard(t){
  return `<a class="pf-sec" style="display:block;color:inherit" href="#/mesh?task=${encodeURIComponent(t.task_id||'')}">
    <div class="pf-between"><b style="font-size:13px">${esc(t.title||t.task_id)}</b>${statusChip(t.status)}</div>
    <div class="pf-mini" style="margin:4px 0 8px">${esc(t.task_id)} · ${esc(t.priority||'P1')} · ${esc(t.owner||'')}</div>
    <div class="pf-progress"><i style="width:${Number(t.progress||0)}%"></i></div>
    <div class="pf-mini" style="margin-top:4px">${esc(stageName(t.stage))} · ${pct(t.progress)}</div></a>`;
}

const _captureShown=new Set();
let _captureTimer=null;
export function capturePrompt(c){
  if(!c || !c.type || c.skip || c.action) return;
  // v3.49 问题4：只给「当前正在查看的会话」弹沉淀卡。SSE 会把所有会话的 capture.judged
  // 广播到前端，不过滤就会在别的会话 / 别的页面弹出内容无关的「假卡」。审批落库已服务端化
  // （capture_judge.judge 判定即转待审），这里只负责提示，不再 POST /approvals，避免重复入库。
  if(!state.chatSid || (c.session_id && c.session_id!==state.chatSid)) return;
  if(c.card_id){ if(_captureShown.has(c.card_id)) return; _captureShown.add(c.card_id); }
  if(c._age_ms && c._age_ms>120000) return;
  const target = c.type==='memory' ? '06 记忆 · 待审记忆' : '05 知识库 · 待审卡片';
  const root=document.getElementById('capture-root');
  if(!root) return;
  root.innerHTML=`<div class="pf-capture"><div class="box">
    <div class="pf-kicker">对话沉淀判定 · ${esc(c.judged_by||'agent')}</div>
    <h3>${esc(c.title||'对话沉淀')}</h3>
    <div class="pf-sub">${esc(c.summary||'')}</div>
    <div class="pf-sec" style="margin:12px 0;background:var(--panel,#f8fbff)"><b>判定理由</b><div class="pf-sub" style="margin-top:4px">${esc(c.rule||'')}</div>
    <div style="margin-top:8px">${chip('去向：'+target, c.type==='memory'?'info':'ok')} ${chip('scope：'+(c.scope||'全平台'))}</div></div>
    <div class="pf-mini">已自动转入待审批，无需手动操作。</div>
  </div></div>`;
  refreshBadges();
  if(_captureTimer) clearTimeout(_captureTimer);
  _captureTimer=setTimeout(()=>{ root.innerHTML=''; _captureTimer=null; },5000);
}

let _shellBuilt = false;
let _shellUserKey = '';
export function shell(force=false){
  const rid = currentRoute().page;
  const p = pages.find(x=>x.id===rid) || (rid==='index'?{no:'00',name:'平台导航',group:'run'}:null);
  const connected = state.services.filter(s=>s.status==='connected').length;
  const integrated = state.services.filter(s=>s.integrated).length;
  const user = state.me||{name:'—',role_label:'—',role:'viewer',location:''};
  const userKey = `${user.user_id||''}|${user.role||''}|${state.users.length}|${!!user.switch_allowed}`;

  const sb = document.getElementById('sidebar');
  const tb = document.getElementById('topbar');

  // 仅首次或用户身份切换时构建侧栏/顶栏骨架；日常点菜单只原地切换高亮与标题，避免整栏 DOM 重建抖动
  if(!_shellBuilt || force || _shellUserKey !== userKey || !sb.querySelector('.nav')){
    _shellBuilt = true;
    _shellUserKey = userKey;
    sb.innerHTML = `
      <a class="brand" href="#/index"><div class="brand-mark">CFD</div><div><div class="brand-name">CFD 网格平台</div><div class="brand-sub">流体仿真智能体平台</div></div></a>
      <nav class="nav">${groups.map(g=>{
        const ps=pages.filter(x=>x.group===g.id);
        return `<div class="nav-label">${g.label}<span class="nl-n">${ps.length}</span></div>`+ps.map(x=>
          `<a class="nav-item ${x.id===rid?'active':''}" data-nav="${x.id}" href="#/${x.id}"><span class="nav-num">${x.no}</span><span class="nav-txt">${esc(x.name)}<em>${esc(x.desc.split(' · ')[0])}</em></span></a>`).join('');
      }).join('')}</nav>
      <div class="side-foot"><div class="sf-brand"><span class="dot live"></span><b>Aero Intelligence</b></div><div class="sf-ver">流体仿真协同引擎</div></div>`;
    tb.innerHTML = `
      <div class="nav-progress" id="nav-progress"></div>
      <div class="crumb top-title" id="top-crumb">${p?.no?`<span class="top-no">${esc(p.no)}</span>`:''}<b>${esc(p?.name||'平台导航')}</b></div>
      <div class="top-actions">
        <button type="button" class="top-pill copilot-btn" id="open-copilot" title="随时呼出全局 AI 副驾驶 (Ctrl+K)">✦ AI 副驾驶 <kbd>Ctrl K</kbd></button>
        <a class="top-pill ${connected?'ok':'warn'}" id="top-svc-pill" href="#/tools"><span class="dot ${connected?'ok':'warn'}"></span><span>服务 ${connected}/${integrated}</span></a>
        <a class="top-pill approval" href="#/knowledge?tab=pending" title="模块内待审">${icon('alert',13)}<span>待审 <b id="top-pending">${state.pending||0}</b></span></a>
        <button type="button" class="top-pill theme-btn" id="toggle-theme" title="切换浅色 / 深色工程蓝图主题">${document.documentElement.dataset.theme==='dark'?'☀':'☾'}</button>
        <div class="user-switch"><span class="us-av">${esc((user.name||'U').slice(0,1))}</span><span class="us-meta"><b>${esc(user.name)}</b><span>${esc(user.role_label)}${user.location?' · '+esc(user.location):''}</span></span>
          ${user.switch_allowed?`<select id="user-switch" aria-label="切换当前用户">${state.users.map(u=>`<option value="${esc(u.user_id)}" ${u.user_id===user.user_id?'selected':''}>${esc(u.name)} · ${esc(roleLabel(u.role))}</option>`).join('')}</select>`:'<span class="pf-mini" style="margin-left:6px">身份切换需管理员</span>'}</div>
        <a class="btn tiny nav-home" href="#/index">导航</a>
      </div>`;
    const cpBtn=document.getElementById('open-copilot');
    if(cpBtn) cpBtn.onclick=()=>emit('cfd-copilot-open',{});
    const thBtn=document.getElementById('toggle-theme');
    if(thBtn) thBtn.onclick=toggleTheme;
    const sel=document.getElementById('user-switch');
    if(sel) sel.onchange=async e=>{ await post('/users/switch',{user_id:e.target.value}); toast('身份已切换，全站权限即时生效','ok'); await bootstrapAuth(); shell(true); render(); };
    return;
  }

  // 快速增量更新：只改侧栏 active、顶栏标题与服务/待审状态
  sb.querySelectorAll('.nav-item[data-nav]').forEach(a=>a.classList.toggle('active', a.dataset.nav===rid));
  const crumb = document.getElementById('top-crumb');
  if(crumb) crumb.innerHTML = `${p?.no?`<span class="top-no">${esc(p.no)}</span>`:''}<b>${esc(p?.name||'平台导航')}</b>`;
  const sp = document.getElementById('top-svc-pill');
  if(sp){
    sp.classList.toggle('ok', !!connected); sp.classList.toggle('warn', !connected);
    const dot = sp.querySelector('.dot'); if(dot){ dot.classList.toggle('ok', !!connected); dot.classList.toggle('warn', !connected); }
    const txt = sp.querySelector('span:last-child'); if(txt) txt.textContent = `服务 ${connected}/${integrated}`;
  }
  const pend = document.getElementById('top-pending');
  if(pend) pend.textContent = state.pending||0;
}
export function can(action){ return !!(state.me && state.me.permissions && state.me.permissions[action]); }
/* 待审项是否「我提交的」。审批权（*_approve）只给管理员/专家，但工程师自己
   沉淀的卡片必须能撤回，否则界面上就是「看得到卡片却删不掉」。
   与后端 DELETE /approvals/{uid} 的放行口径保持一致（按姓名或 user_id 匹配）。 */
export function mineApproval(a){ const me=state.me||{}; const s=(a&&a.submitter)||''; return !!s&&(s===me.name||s===me.user_id); }
export function roleLabel(r){ return {admin:'平台管理员',expert:'领域专家',engineer:'工程师',viewer:'只读访客',external:'外部协作方'}[r]||r; }
/* 浅色 / 深色工程蓝图主题切换（localStorage 持久化） */
export function applyTheme(theme){
  const t = theme === 'dark' ? 'dark' : 'light';
  document.documentElement.dataset.theme = t;
  try{ localStorage.setItem('cfd-theme', t); }catch{}
  const btn = document.getElementById('toggle-theme');
  if(btn){
    btn.textContent = t === 'dark' ? '☀' : '☾';
    btn.title = t === 'dark' ? '切换为浅色工作台主题' : '切换为深色工程蓝图主题';
  }
}
export function toggleTheme(){
  applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
}
function skeletonHTML(){
  return `<div class="pf-skel">
    <div class="sk-row"><div class="sk-bar w30"></div><div class="sk-bar w15"></div></div>
    <div class="sk-grid">
      <div class="sk-card"></div><div class="sk-card"></div><div class="sk-card"></div>
    </div>
    <div class="sk-panel"></div>
  </div>`;
}

export function currentRoute(){
  const h=(location.hash||'#/index').replace(/^#\/?/,'');
  const [path,qs]=h.split('?');
  const page=path||'index';
  const q={}; new URLSearchParams(qs||'').forEach((v,k)=>q[k]=v);
  return {page,q};
}

let registry={};
export function registerPage(id,fn){ registry[id]=fn; }

/* 局部重渲染：只重建当前页，保留会话/事件流，避免 location.reload 打断 SSE。 */
export async function rerender(){
  clearGetCache();
  await render();
}
export function go(page, q={}){
  const qs=new URLSearchParams(q).toString();
  location.hash = '#/'+page+(qs?'?'+qs:'');
}

export async function refreshBadges(){
  try{
    const [sv,ap]=await Promise.all([get('/services'),get('/approvals/stats')]);
    state.services=sv.items||[]; state.pending=(ap.knowledge?.pending||0)+(ap.memory?.pending||0);
    const el=document.getElementById('top-pending'); if(el) el.textContent=state.pending;
    const nav=document.querySelector('.top-pill[href="#/tools"] span:last-child'); if(nav) nav.textContent='服务 '+state.services.filter(s=>s.status==='connected').length+'/'+state.services.filter(s=>s.integrated).length;
  }catch(e){}
}

export async function bootstrapAuth(){
  const [me,us,meta]=await Promise.all([get('/users/me'),get('/users'),get('/meta').catch(()=>null)]);
  state.me=me; state.users=us.items||[];
  if(meta && meta.paths) state.paths=meta.paths;
}

/* 事件分发：统一走 emit()，同时投递到 document 与 window，
   兼容历史页面里 window.addEventListener('cfd-event') 的写法。 */
export function emit(name, detail){
  const ev = new CustomEvent(name,{detail});
  document.dispatchEvent(ev);
  window.dispatchEvent(new CustomEvent(name,{detail}));
}
export function onEvent(name, fn){
  const h = e=>fn(e.detail);
  document.addEventListener(name,h);
  return ()=>document.removeEventListener(name,h);
}

/* SSE 事件名清单：必须与后端 events.publish / _emit 的实际事件名逐一对齐。
   后端用 `event: <type>` 命名帧，浏览器只对显式 addEventListener 的名字回调，
   onmessage 仅接收无名帧 —— 名字写错等于静默丢事件（曾漏掉 task.progress，
   导致 02 网格进度页收不到任何推送）。新增后端事件时同步补这里。 */
export const SSE_TYPES = [
  // 任务生命周期（mesh_engine._emit）
  'task.created','task.approval.requested','task.approved','task.stage.started','task.stage.completed',
  'task.stage.failed','task.progress','task.gate.evaluated','task.completed','task.failed',
  'task.retried','task.rerun','task.cancelled','task.escalated',
  // 产物 / 网格人工确认
  'artifact.created','mesh.reviewed',
  // 02A 脏几何
  'defect.identified','defect.plan.executed','defect.review','defect.judged','defect.corrected',
  // 02 分部件
  'mesh.parts.identified','mesh.parts.judged','mesh.parts.corrected','mesh.parts.confirmed',
  // 跨页流转
  'flow.handover','flow.stage.changed',
  // 审批 / 服务 / 训练 / 推理
  'approval.created','approval.approved','approval.rejected','approval.transferred',
  'service.status_changed','training.progress','training.completed','inference.progress',
  // 知识 / 记忆 / 对话 / 采集
  'knowledge.library.created','ingest.progress','memory.forgotten','chat.message','capture.judged',
  // v3.22 #68 智能体注册表变更（新增/修改/删除）→ 问答页 Agent 下拉实时刷新
  'agent.registry.changed',
];

let _es=null, _esRetry=0;
export function initSSE(){
  if(!window.EventSource) return;
  const connect=()=>{
    // 断线重连时带上已收到的最大 seq，由后端 Last-Event-ID / seq 补发，避免丢事件
    const last=state.events.length?state.events[state.events.length-1].seq:0;
    const es=new EventSource(API+'/events?stream=all'+(last?'&seq='+last:''));
    _es=es;
    es.onopen=()=>{ state.offline=false; _esRetry=0; emit('cfd-sse',{online:true}); };
    // 命名事件（event: task.stage.started 等）不会触发 onmessage，需显式订阅。
    const handle=e=>{ try{
        const d=JSON.parse(e.data);
        // 补发可能重复：按 seq 去重
        if(d.seq && state.events.some(x=>x.seq===d.seq)) return;
        state.events.push(d); if(state.events.length>400) state.events.shift();
        clearGetCache();
        emit('cfd-event',d);
        if(d.event_type==='capture.judged'){
          const p=d.payload||{}; const age=Date.now()-new Date(d.occurred_at||Date.now()).getTime();
          capturePrompt({...p,_age_ms:age});
        }
        // v3.49：审批落库服务端化后，顶栏待审计数由这些事件驱动实时刷新
        if(d.event_type==='approval.created'||d.event_type==='approval.approved'||
           d.event_type==='approval.rejected'||d.event_type==='approval.transferred'){ refreshBadges(); }
      }catch{} };
    es.onmessage=handle;
    SSE_TYPES.forEach(t=>es.addEventListener(t,handle));
    es.onerror=()=>{ state.offline=true; emit('cfd-sse',{online:false}); es.close();
      _esRetry=Math.min(_esRetry+1,6); setTimeout(connect, 1000*_esRetry); };
  };
  connect();
}

let _cleanup=[];
export function onCleanup(fn){ _cleanup.push(fn); }

/* v3.19 页头精简（单点生效，各页无需改动）：
   大标题已提到顶栏，这里把页内重复的标题块剥离——
   - .page-head：移除 kicker / page-title / page-sub，保留 head-tags（操作按钮/状态 chips）；
     若剥离后为空则整块移除（mountFlowBar 已有 view.prepend 兜底，流程条位置不受影响）。
   - 索引页例外：无 page-head，直接移除 pf-kicker / pf-title，保留 head-tags。
   页面 HTML 保持原样，原型/平台页头契约不变，后续改样式只动这一处 + platform.css。 */
export function compactPageHead(view){
  const head=view.querySelector('.page-head');
  if(head){
    head.querySelectorAll('.page-kicker,.page-title,.page-sub').forEach(el=>el.remove());
    const tags=head.querySelector('.head-tags');
    if(tags){ head.innerHTML=''; head.appendChild(tags); head.classList.add('compact'); }
    else head.remove();
    return;
  }
  view.querySelectorAll(':scope > .pf-kicker, :scope > .pf-title').forEach(el=>el.remove());
}

/* 全站 5 节点主流程条（对齐原型 v3.13.4 core.js CFD.mountFlow）
   数模就绪 → 缺陷处理 → 分部件确认 → 网格执行 → 产物与沉淀；右侧给唯一下一步。 */
async function mountFlowBar(view, page, q){
  const old=document.getElementById('flowbar'); if(old) old.remove();
  if(!['defect','mesh','workbench','index'].includes(page)) return;
  let ctx=null, planN=0;
  try{ ctx=await get('/flow/context'); }catch{}
  if(page==='defect'){
    try{ const st=await get('/defect/state'); planN=Object.values(st.plan||{}).reduce((n,v)=>n+(Array.isArray(v)?v.length:0),0); }catch{}
  }
  let stage=0;
  if(ctx){
    if(ctx.taskId) stage=3;
    else if(ctx.partsConfirmed) stage=2;
    else if((ctx.cleanFiles||[]).length) stage=2;
    else if(ctx.planExecuted) stage=1;
    else if(ctx.dir || ctx.defects) stage=1;
  }
  const pageStage={defect:1, mesh:ctx&&ctx.taskId?3:2, workbench:Math.min(stage,1), index:Math.min(stage,1)}[page];
  const names=['数模就绪','缺陷处理','分部件确认','网格执行','产物与沉淀'];
  const stageHref=['#/defect?tab=ident','#/defect?tab=fix','#/mesh?tab=part','#/mesh?tab=progress','#/mesh?tab=result'];
  let label='', act='';
  if(page==='defect'){
    if(ctx&&ctx.review==='pass'&&(ctx.cleanFiles||[]).length){ label=`流转到网格生成（${ctx.cleanFiles.length} 个干净数模）`; act='handoff'; }
    else if(planN){ label=`确认并自动处理（${planN} 项方法）`; act='confirm'; }
    else { label='选择数模目录并识别缺陷'; act='ident'; }
  } else if(page==='mesh'){
    label=ctx&&ctx.taskId?'查看实时进度':'确认分部件并提交网格任务'; act='mesh';
  } else {
    if(ctx&&(ctx.cleanFiles||[]).length){ label=`继续网格生成（${ctx.cleanFiles.length} 个干净数模）`; act='mesh'; }
    else { label='从 02A 开始：上传数模并识别缺陷'; act='defect'; }
  }
  const bar=document.createElement('div'); bar.id='flowbar'; bar.className='flowbar';
  bar.innerHTML='<div class="flow-steps">'+names.map((n,i)=>{
    const cls=i<stage?'done':i===(pageStage==null?stage:pageStage)?'on':'';
    return `<button type="button" class="flow-step ${cls}" data-flow-step="${i}"><i>${i<stage?'✓':(i+1)}</i><span>${esc(n)}</span></button>`;
  }).join('<b class="flow-arw">›</b>')+'</div>'+
  `<div class="flow-next"><span>下一步</span><button type="button" class="btn small primary" id="flow-next">${esc(label)} ▸</button></div>`;
  const head=view.querySelector('.page-head');
  if(head) head.insertAdjacentElement('afterend',bar); else view.prepend(bar);
  bar.querySelectorAll('[data-flow-step]').forEach(b=>b.onclick=()=>{
    const href=stageHref[+b.dataset.flowStep];
    // v3.49 问题2：同页步骤直接切 tab（复用 [data-tab] 处理器，不整页重渲染）；跨页才走导航。
    const m=href.match(/^#\/([^?]+)\?(.*)$/);
    if(m && m[1]===currentRoute().page){
      const tab=new URLSearchParams(m[2]).get('tab');
      const btn=view.querySelector(`[data-tab="${tab}"]`);
      if(btn){ btn.click(); return; }
    }
    location.href=href;
  });
  const nb=bar.querySelector('#flow-next');
  if(nb) nb.onclick=()=>{
    if(act==='confirm'){ go('defect',{tab:'fix'}); setTimeout(()=>document.getElementById('df-confirm')?.click(),320); return; }
    if(act==='ident'){ go('defect',{tab:'ident'}); return; }
    if(act==='handoff'){ go('defect',{tab:'review'}); return; }
    if(act==='mesh'){ go('mesh',{tab:ctx&&ctx.taskId?'progress':'part'}); return; }
    go('defect',{tab:'ident'});
  };
}

/* v3.19 声明式分页：页面只需在容器上写
   <div data-plist="key" data-psize="10">…全量行/卡片…</div>
   render() 统一切片 + 追加分页条 + 绑翻页；翻页只切换行显示，不重渲染，
   行内按钮的 onclick 绑定全部保留（无需各页补绑）。搜索等数据源变化时
   页面自己重绘容器后再调 mountListPagers(root) 即可。 */
export function mountListPagers(root){
  root.querySelectorAll('[data-plist]').forEach(box=>{
    const key=box.dataset.plist, size=parseInt(box.dataset.psize||'10',10)||10;
    /* v3.24 #70 增加 .tl-cards：工具与服务页卡片流的单列容器（原型 07 同口径）。
       分页逻辑本身不变，只是多认一种 holder，表格/卡片/事件流三种列表共用一套分页。 */
    const holder=box.querySelector('table > tbody')||box.querySelector('.pf-card-grid')||box.querySelector('.tl-cards')||box.querySelector('.pf-feed')||box;
    const kids=[...holder.children].filter(el=>!el.querySelector('.pf-empty')&&!el.classList.contains('pf-empty'));
    const old=box.querySelector(':scope > .pf-pager'); if(old) old.remove();
    const st=pageState('pager:'+key,{page:1});
    const total=kids.length, pages=Math.max(1,Math.ceil(total/size));
    st.page=Math.min(Math.max(1,st.page||1),pages);
    const apply=()=>{ kids.forEach((el,i)=>{ el.style.display=(Math.floor(i/size)+1===st.page)?'':'none'; });
      const info=box.querySelector(':scope > .pf-pager .pg-info');
      if(info) info.innerHTML=`共 <b>${total}</b> 条 · 第 ${st.page}/${pages} 页`;
      box.querySelectorAll(':scope > .pf-pager [data-pg]').forEach(b=>{
        const v=b.dataset.pg;
        if(v==='prev') b.disabled=st.page<=1;
        else if(v==='next') b.disabled=st.page>=pages;
        else b.classList.toggle('on',parseInt(v,10)===st.page);
      });
    };
    if(total>size){
      box.insertAdjacentHTML('beforeend',pagerHTML({total,pages,page:st.page,size,key},key));
      apply();
      box.querySelectorAll(':scope > .pf-pager [data-pg]').forEach(b=>b.onclick=()=>{
        const v=b.dataset.pg;
        if(v==='prev') st.page=Math.max(1,st.page-1);
        else if(v==='next') st.page=Math.min(pages,st.page+1);
        else st.page=parseInt(v,10)||1;
        apply();
      });
    }else{ kids.forEach(el=>{ el.style.display=''; }); }
  });
}

// 单调递增导航序号：快速连点菜单时立即切到最新目标页、丢弃过期旧页结果，不再被慢请求阻塞排队。
let _navSeq = 0;
function setNavLoading(on){
  const bar = document.getElementById('nav-progress');
  if(!bar) return;
  if(on){
    bar.classList.remove('done');
    bar.classList.add('loading');
  }else{
    bar.classList.remove('loading');
    bar.classList.add('done');
    setTimeout(()=>bar.classList.remove('done'), 260);
  }
}

export async function render(){
  const seq = ++_navSeq;
  // 离开上一页前执行清理（定时器 / 事件订阅 / 残留弹窗），避免泄漏与遮罩滞留
  _cleanup.forEach(f=>{try{f()}catch{}}); _cleanup=[];
  const modalRoot=document.getElementById('modals'); if(modalRoot) modalRoot.innerHTML='';
  const {page,q}=currentRoute();
  shell();
  setNavLoading(true);
  const view=document.getElementById('view');
  // 首次空白时显示骨架屏；切页时保留旧页但加上轻柔加载态 + 顶部细进度条，给出 0ms 点击反馈
  if(!view.innerHTML.trim() || view.innerHTML.includes('加载中…')) view.innerHTML=skeletonHTML();
  else view.classList.add('pf-view-loading');
  try{
    const fn=registry[page];
    if(!fn){ view.innerHTML='<div class="pf-empty">页面不存在 · <a href="#/index">返回导航</a></div>'; return; }
    const mod=await fn(q);
    if(seq !== _navSeq) return;
    view.innerHTML=mod.html;
    view.classList.remove('pf-view-loading');
    compactPageHead(view); // v3.19：页内大标题/kicker/说明统一剥离，标题只在顶栏出现一次
    if(mod.mount) await mod.mount(view,q);
    if(seq !== _navSeq) return;
    mountListPagers(view); // v3.19：声明式分页（data-plist 容器），mount 后统一接管
    if(mod.tab) activateTab(view,mod.tab);
    /* 页签切换：保留其余 query（task/lib/session），不再丢失上下文。 */
    view.querySelectorAll('[data-tab]').forEach(b=>b.onclick=()=>{
      activateTab(view,b.dataset.tab);
      const live=currentRoute();
      const nq={...live.q,tab:b.dataset.tab};
      history.replaceState(null,'','#/'+(live.page||page)+'?'+new URLSearchParams(nq).toString());
      if(mod.onTab) mod.onTab(b.dataset.tab,view);
    });
    // 权限门禁统一应用
    try{ const {applyGates}=await import('./ui.js'); applyGates(view); }catch{}
    view.scrollTop=0;
    const main=document.querySelector('.main'); if(main) main.scrollTop=0;
  }catch(e){
    if(seq !== _navSeq) return;
    view.innerHTML=`<div class="pf-empty" style="border-color:var(--danger,#f1c4be);background:var(--danger-soft,#fff7f6);color:var(--danger,#b42318)">
      <b>页面加载失败</b><div style="margin-top:6px">${esc(e.message)}</div><div class="pf-mini" style="margin-top:4px">${esc(e.code||'')}</div>
      <div class="pf-actions" style="justify-content:center"><button class="btn tiny" onclick="location.reload()">重新加载</button></div></div>`;
  }finally{
    if(seq === _navSeq){
      view.classList.remove('pf-view-loading');
      setNavLoading(false);
    }
  }
}

export function activateTab(root,id){
  root.querySelectorAll('[data-tab]').forEach(b=>b.classList.toggle('active',b.dataset.tab===id));
  root.querySelectorAll('[data-pane]').forEach(p=>p.classList.toggle('active',p.dataset.pane===id));
}

/* ============ v3.19 通用分页组件（长列表不再一拉到底） ============
   用法（各页三步接入，互不耦合）：
     const p = paginate(items, 'kb-entries', 10);        // 切片 + 页码（存 pageState，切页签不丢）
     container.innerHTML = renderRows(p.pageItems) + pagerHTML(p, 'kb-entries');
     bindPager(root, 'kb-entries', repaint);             // 上一页/下一页/页码 → 回调重绘
   数据源变化（搜索/上传/删除）后调 resetPager(key) 回到第 1 页；
   总数不足一页时 pagerHTML 返回空串，不占空间。 */
export function paginate(items, key, size=10){
  const list=Array.isArray(items)?items:[];
  const st=pageState('pager:'+key,{page:1});
  const total=list.length;
  const pages=Math.max(1,Math.ceil(total/size));
  st.page=Math.min(Math.max(1,st.page||1),pages);
  const start=(st.page-1)*size;
  return {pageItems:list.slice(start,start+size),page:st.page,pages,total,size,key};
}
export function resetPager(key){ const st=pageState('pager:'+key,{page:1}); st.page=1; }
/* v3.21：跳转到指定页（越界由下一次 paginate 统一钳制）。
   给「按实体分页」的场景用：如脏几何处理方案按数模翻页、顶部导航条直接点第 N 个数模。 */
export function pageJump(key, n){ const st=pageState('pager:'+key,{page:1}); st.page=Math.max(1,parseInt(n,10)||1); }
export function pagerHTML(p, key){
  if(!p || p.total<=p.size) return '';
  const nums=[];
  if(p.pages<=7){ for(let i=1;i<=p.pages;i++) nums.push(i); }
  else{
    nums.push(1);
    if(p.page>3) nums.push('…');
    for(let i=Math.max(2,p.page-1);i<=Math.min(p.pages-1,p.page+1);i++) nums.push(i);
    if(p.page<p.pages-2) nums.push('…');
    nums.push(p.pages);
  }
  return `<div class="pf-pager" data-pager="${esc(key)}">
    <span class="pg-info">共 <b>${p.total}</b> 条 · 第 ${p.page}/${p.pages} 页</span>
    <button type="button" class="btn tiny" data-pg="prev" ${p.page<=1?'disabled':''}>‹ 上一页</button>
    ${nums.map(n=>n==='…'?'<span class="pg-gap">…</span>':`<button type="button" class="btn tiny pg-num ${n===p.page?'on':''}" data-pg="${n}">${n}</button>`).join('')}
    <button type="button" class="btn tiny" data-pg="next" ${p.page>=p.pages?'disabled':''}>下一页 ›</button>
  </div>`;
}
export function bindPager(root, key, onChange){
  const bar=root.querySelector(`[data-pager="${key}"]`);
  if(!bar) return;
  bar.querySelectorAll('[data-pg]').forEach(b=>b.onclick=()=>{
    if(b.disabled) return;
    const st=pageState('pager:'+key,{page:1});
    const v=b.dataset.pg;
    if(v==='prev') st.page=Math.max(1,(st.page||1)-1);
    else if(v==='next') st.page=(st.page||1)+1; // 越界由 paginate 统一钳制
    else st.page=parseInt(v,10)||1;
    onChange();
  });
}

export function init(){
  try{ applyTheme(localStorage.getItem('cfd-theme') || 'light'); }catch{}
  window.addEventListener('hashchange',render);
  initSSE();
}

export async function loadTasks(){ const d=await get('/tasks?size=50'); state.tasks=d.items||[]; return state.tasks; }
export async function loadApprovals(module){ const d=await get('/approvals?status=all'+(module?'&module='+module:'')); return d.items||[]; }
