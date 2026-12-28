import {get,post,del,esc,chip,statusChip,pct,icon,state,fmtTime,toast,capturePrompt,modal,confirmBox,API,onEvent,go,onCleanup,pageState,paginate,pagerHTML,bindPager,resetPager,pageJump,rerender} from '../core.js';
/* v3.22 #64：回复 Markdown 渲染 + 抽屉证据溯源 */
import {mdToHtml, drawer} from '../ui.js';
/* v3.27 P1：执行管道渲染器（独立模块，本页只负责喂事件，不碰渲染细节）。
   它不 import 任何页面模块，P3 的拖拽画布可以原样复用。 */
import {mountPipeline} from '../flow-pipeline.js';
/* v3.59：多模态附件 / 上下文环 / 轮次导航轨 / 写工具审批卡（独立模块） */
import {mountChatEnhancements, msgAttachmentsHTML} from '../chat-enhancements.js';

/* ── v3.27 P1 路线自动判定（用户 2026-12-10 裁定「按问题自动判断」）──────────
   两条路线并存，互不改写：
     rag   → /chat/sessions/{sid}/messages/stream（NDJSON，检索知识库后单次作答）
     agent → /agent/run（SSE，多轮工具调用循环，会在对话里长出执行管道）
   词表外置成常量，要加口头习惯词只改这里一处。
   规则优先级：动作意图 > 纯疑问 > 兜底 rag；
   动作词与疑问词同时命中时**纯问答优先**（避免「为什么要先检查水密？」被误判成执行）。 */
const ROUTE_RULES={
  // 动作动词：用户想「让平台去做一件事」
  action:['做','生成','处理','修复','执行','跑','开始','检查','导出','加密','重新','帮我',
          '弄一下','弄个','弄','走一遍','过一下','跑一遍','跑一下','搞一下','搞个','建个','建立',
          '启动','提交','导入','删掉','删除','改一下','调整','优化','算一下','计算'],
  // 祈使/流程句式
  imperative:[/^把/,/^先.+再/,/按.+流程/,/^给我/,/^请.+一下/,/一步步/,/全流程/],
  // 纯知识疑问
  question:['为什么','是什么','怎么理解','有什么区别','区别','原理','定义','多少','能不能解释',
            '什么意思','如何理解','为啥','讲讲','解释','是不是','含义'],
};
/** 判定本轮路线。返回 {route:'rag'|'agent', why:[命中依据], pinned:是否被下拉钉死} */
function pickRoute(text,toolNames=[],mode='auto'){
  const t=String(text||'').trim();
  if(mode==='rag')   return {route:'rag',why:['已手动指定'],pinned:true};
  if(mode==='agent') return {route:'agent',why:['已手动指定'],pinned:true};
  if(!t) return {route:'rag',why:[],pinned:false};
  const hits=(list)=>list.filter(w=>typeof w==='string'?t.includes(w):w.test(t));
  const acts=hits(ROUTE_RULES.action);
  const imps=ROUTE_RULES.imperative.filter(r=>r.test(t)).map(()=>'祈使句式');
  const qs=hits(ROUTE_RULES.question);
  // 工具名命中：能力清单里的真实工具名出现在问题里，几乎一定是要调它
  const toolHit=(toolNames||[]).filter(n=>n&&t.includes(n));
  // 纯问答优先：同时命中动作词与疑问词时，按「解释类」处理
  if(qs.length) return {route:'rag',why:qs.slice(0,2),pinned:false};
  if(toolHit.length) return {route:'agent',why:toolHit.slice(0,2),pinned:false};
  if(acts.length||imps.length) return {route:'agent',why:[...acts,...imps].slice(0,2),pinned:false};
  if(/[？?]$/.test(t)) return {route:'rag',why:['疑问句'],pinned:false};
  return {route:'rag',why:['未识别到执行意图'],pinned:false};
}
const ROUTE_LABEL={rag:'纯问答',agent:'智能体'};

/* 旧的 7 个拓扑 Agent 名：保留为「流程视角」分组，兼容历史会话里存的署名。
   v3.22 #68：真正可选可生效的是「工具与服务 → 智能体注册表」里的智能体，
   用户口径「我在工具服务这里面新增智能体了以后，那我在智能问答应该可以看到他也可以选择他」。 */
const AGENTS=['OrchestratorAgent','CADAgent','WatertightAgent','SegmentAgent','SurfaceMeshAgent','AnisoAgent','QualityAgent'];
/* Agent 下拉：注册表智能体（真实人设/挂载/绑定模型）优先，旧拓扑名归到第二个 optgroup。
   option 的 value 用 agent_id，后端 _resolve_agent 按 id 查注册表；
   旧名的 value 就是名字本身，后端查不到 → 退回原行为，不破坏兼容。 */
function agentOptions(reg,cur){
  const list=(reg||[]).filter(a=>a.enabled);
  const g1=list.length?`<optgroup label="智能体注册表（工具与服务页可新增）">${list.map(a=>{
    const scope=(a.tools?.length||a.skills?.length)?`${a.tools.length} 工具 / ${a.skills.length} Skill`:'全平台能力';
    return `<option value="${esc(a.agent_id)}" ${a.agent_id===cur?'selected':''}>${esc(a.name)}${a.is_dispatcher?' · 总调度':''}（${scope}）</option>`;
  }).join('')}</optgroup>`:'';
  const g2=`<optgroup label="流程视角（7 Agent 拓扑）">${AGENTS.map(a=>`<option value="${a}" ${a===cur?'selected':''}>${a}</option>`).join('')}</optgroup>`;
  return g1+g2;
}
function tabs(a){return `<div class="pf-tabs">${[['chat','智能体对话'],['topology','Agent 编排']].map(x=>`<div class="pf-tab ${a===x[0]?'active':''}" data-tab="${x[0]}">${x[1]}</div>`).join('')}</div>`}
/* 将 Markdown 渲染后的正文中的 [n] / (Mn) 升级为可点击高亮证据徽章（仅替换标签外文本） */
function linkifyCitations(html, srcs, mems){
  if(!html || (!srcs.length && !mems.length)) return html;
  return html.replace(/(<[^>]+>)|\[(\d+)\]|\(M(\d+)\)/g, (all, tag, kbN, memN)=>{
    if(tag) return tag;
    if(kbN){
      const idx=+kbN-1;
      if(idx>=0 && idx<srcs.length){
        const s=srcs[idx];
        return `<button type="button" class="cite-pill kb" data-cite-kb="${idx}" title="${esc((s.library_name||s.library_id||'')+' · 相似 '+s.score)}">${kbN}</button>`;
      }
      return all;
    }
    if(memN){
      const idx=+memN-1;
      if(idx>=0 && idx<mems.length){
        const s=mems[idx];
        return `<button type="button" class="cite-pill mem" data-cite-mem="${idx}" title="${esc((s.title||'')+'（'+(s.scope||'')+'）')}">M${memN}</button>`;
      }
      return all;
    }
    return all;
  });
}

/* 回答底部上下文行动芯片：把「问答」直接接回「执行与沉淀」 */
function actionChipsHTML(m){
  if(m.role==='user') return '';
  const text=String(m.content||'');
  const meta=m.meta||{};
  if(!text.trim()) return '';
  const acts=[];
  if(/(网格|马赫|Ma\s?\d|加密|y\+|CGNS|表面网格|各向异性)/i.test(text)){
    acts.push({k:'mesh', label:'去 02 新建网格任务'});
  }
  if(/(水密|自由边|孔洞|脏几何|缝合|穿插|缺陷)/i.test(text)){
    acts.push({k:'defect', label:'去 02A 脏几何检查'});
  }
  if((meta.sources||[]).length || (meta.memory_sources||[]).length){
    acts.push({k:'evidence', label:`查看全部依据（${(meta.sources||[]).length+(meta.memory_sources||[]).length}）`});
  }
  if(meta.route!=='agent' && text.length>40){
    acts.push({k:'followup', label:'转为可执行步骤', prompt:'请把上面的结论整理成可直接执行的步骤与关键参数清单。'});
  }
  if(!acts.length) return '';
  return `<div class="chat-act-bar">${acts.slice(0,3).map(a=>`<button type="button" class="chat-act-chip" data-chat-act="${a.k}"${a.prompt?` data-prompt="${esc(a.prompt)}"`:''}>${esc(a.label)}</button>`).join('')}</div>`;
}

/* AI 三路感知微徽标：单行嵌入气泡抬头右侧（0 额外占高，不挡正文），悬停看完整明细 */
function senseStripHTML(s){
  if(!s) return '';
  const skills=s.skills||[];
  const kb=Number(s.kb||0);
  const mem=Number(s.mem||0);
  const tools=Number(s.tools||0);
  if(!skills.length && !kb && !mem && !tools) return '';
  const pills=[];
  if(skills.length) pills.push(`<span class="ai-sense-pill sk" title="已加载 Skill：${esc(skills.join('、'))}"><i>📘</i>${skills.length}</span>`);
  if(kb) pills.push(`<span class="ai-sense-pill kb" data-sense-ev="1" title="命中知识库/图谱 ${kb} 条（点击查看依据）"><i>📚</i>${kb}</span>`);
  if(mem) pills.push(`<span class="ai-sense-pill mem" data-sense-ev="1" title="召回经验与参数记忆 ${mem} 条（点击查看依据）"><i>🧠</i>${mem}</span>`);
  if(tools) pills.push(`<span class="ai-sense-pill tl" title="本轮${s.toolsLabel||'调用'}工具 ${tools} 个"><i>⚙</i>${tools}</span>`);
  return `<span class="ai-sense-inline">${pills.join('')}</span>`;
}

function renderSidebarSense(el, s){
  if(!el) return;
  if(!s || (!(s.skills||[]).length && !s.kb && !s.mem && !s.tools)){
    el.innerHTML='<span class="pf-mini">待触发（提问后自动点亮）</span>';
    return;
  }
  const rows=[];
  if((s.skills||[]).length) rows.push(`<div class="ctx-sense-row"><span class="ai-sense-pill sk"><i>📘</i>Skill</span><span class="pf-mini" title="${esc(s.skills.join('、'))}">${esc(s.skills.slice(0,2).join('、'))}${s.skills.length>2?' +'+(s.skills.length-2):''}</span></div>`);
  if(s.kb) rows.push(`<div class="ctx-sense-row"><span class="ai-sense-pill kb"><i>📚</i>知识库</span><span class="pf-mini">命中 ${s.kb} 条</span></div>`);
  if(s.mem) rows.push(`<div class="ctx-sense-row"><span class="ai-sense-pill mem"><i>🧠</i>记忆</span><span class="pf-mini">召回 ${s.mem} 条</span></div>`);
  if(s.tools) rows.push(`<div class="ctx-sense-row"><span class="ai-sense-pill tl"><i>⚙</i>工具</span><span class="pf-mini">${esc(s.toolsLabel||'调用')} ${s.tools} 个</span></div>`);
  el.innerHTML=rows.join('');
}

function metaToSense(meta){
  if(!meta) return null;
  const pl=meta.pipeline||{};
  const sks=[...(pl.skills||[]).map(x=>typeof x==='string'?x:(x.name||'')), ...(meta.capabilities?.skills||[])].filter(Boolean);
  const uniqSk=[...new Set(sks)];
  const kbCnt=(meta.sources||[]).length || Object.values(pl.knowledge||{}).reduce((n,v)=>n+(Array.isArray(v)?v.length:(Number(v)||0)),0);
  const memCnt=(meta.memory_sources||[]).length;
  const toolCnt=(pl.calls||[]).length;
  return {skills:uniqSk, kb:kbCnt, mem:memCnt, tools:toolCnt, toolsLabel:meta.route==='agent'?'调用工具':'可用工具'};
}

function msgHTML(m){
  const meta=m.meta||{};
  // 来源标注：只列回答里真实引用过的 [n]/(Mn)，低相关检索命中不标为「依据」，避免误导。
  // 用户要能分清答案依据来自哪个知识库还是记忆；没引用就不显示来源行。
  const srcs=meta.sources||[], mems=meta.memory_sources||[];
  const citedKb=[...new Set([...String(m.content||'').matchAll(/\[(\d+)\]/g)].map(x=>+x[1]))].filter(n=>n>=1&&n<=srcs.length);
  const citedMem=[...new Set([...String(m.content||'').matchAll(/\(M(\d+)\)/g)].map(x=>+x[1]))].filter(n=>n>=1&&n<=mems.length);
  const kbSrc=(m.role!=='user'&&citedKb.length)?`<div class="pf-src">知识库依据：${citedKb.map(n=>{const s=srcs[n-1];return `<button type="button" class="src-link" data-cite-kb="${n-1}">[${n}] ${esc(s.library_name||s.library_id)}${s.domain?'（'+esc(s.domain)+'）':''} · 相似 ${s.score}</button>`;}).join(' ')}</div>`:'';
  const memSrc=(m.role!=='user'&&citedMem.length)?`<div class="pf-src">记忆依据：${citedMem.map(n=>{const s=mems[n-1];return `<button type="button" class="src-link mem" data-cite-mem="${n-1}">(M${n}) ${s.kind==='param'?'参数':'经验'} · ${esc(s.title)}（${esc(s.scope||'')}）</button>`;}).join(' ')}</div>`:'';
  const modelTag=(m.role!=='user'&&(meta.model_label||meta.model))?`<span class="pf-pill" style="margin-left:6px;font-size:9.5px">${esc(meta.model_label||meta.model)}</span>`:'';
  /* v3.27 P1 三重保险③：气泡路线角标（落库在 meta.route，刷新后仍在），
     让用户事后也能分清这条回答是「检索作答」还是「真的跑了工具」。 */
  const routeTag=(m.role!=='user'&&meta.route)?`<span class="pf-pill ${meta.route==='agent'?'info':''}" style="margin-left:6px;font-size:9.5px" title="${meta.route==='agent'?'本轮真实执行了工具调用循环':'本轮走知识库检索作答'}">${esc(ROUTE_LABEL[meta.route]||meta.route)}</span>`:'';
  const sandboxTag=(m.role!=='user'&&meta.sandbox)?`<span class="pf-pill warn" style="margin-left:4px;font-size:9.5px" title="沙箱模式：未真实调用 GridStar">沙箱</span>`:'';
  /* v3.22 #64 回复排版正规化：助手回复按 Markdown 渲染并把 [n]/(Mn) 升级为可点溯源徽章 */
  const bodyHtml=m.role==='user'
    ? `<div class="body plain">${esc(m.content)}</div>${msgAttachmentsHTML(meta.attachments)}`
    : `<div class="body md">${linkifyCitations(mdToHtml(m.content), srcs, mems)}</div>`;
  const senseHtml=m.role==='user'?'':senseStripHTML(metaToSense(meta));
  return `<div class="pf-msg ${m.role==='user'?'user':'assistant'}"${m.message_id?` data-mid="${esc(m.message_id)}"`:''}><div class="who"><span class="who-l">${m.role==='user'?'你':esc(m.agent||'OrchestratorAgent')}${modelTag}${routeTag}${sandboxTag}</span>${senseHtml}</div>${bodyHtml}${kbSrc}${memSrc}${meta.chips?.length?`<div class="pf-src">${meta.chips.map(c=>chip(c.label,c.status==='queued'?'info':'')).join('')}</div>`:''}${actionChipsHTML(m)}</div>`;
}

/* v3.21 思考态：三点跳动 + 旋转圈 + 阶段文字。
   之前是静态「思考中…」几个字，用户明确说「一直看到思考中这几个字很不合理」。
   stage 由流式首帧（context）与首个 delta 驱动，让等待有实际内容可看。 */
function thinkingHTML(agent,stage){
  return `<div class="who">${esc(agent)}</div>
    <div class="pf-thinking"><span class="spin"></span><span class="dots"><i></i><i></i><i></i></span>
      <span class="stage">${esc(stage||'正在检索知识库与记忆…')}</span></div>`;
}

/* ── v3.49 问题1：会话状态徽章（进行中 / 待确认 / 已结束，一眼可辨）────────── */
const SESS_STATUS={running:['进行中','info'],pending:['待确认','warn'],done:['已结束','ok']};
function sessBadge(s){ if(s==='done'||!SESS_STATUS[s]) return ''; const [t,c]=SESS_STATUS[s]; return `<span class="sess-status ${c}">${t}</span>`; }

/* ── 会话列表：分页 + 删除（用户口径：「历史会话应该可以选择删除」「展开太长了应该分页」）──
   侧栏窄，一页放 8 条，翻页代替一长条往下滑；每条右上角「×」删除（含确认）。 */
const SESS_PAGE_SIZE=8;
function sessItemHTML(s,activeSid){
  const sidEsc=esc(s.session_id);
  return `<div class="sess-item ${s.session_id===activeSid?'active':''}" data-sid="${sidEsc}">
    <div class="sess-title">${esc(s.title||'新会话')}</div>
    <div class="sess-meta">${sessBadge(s.status)}<span class="sess-time">${fmtTime(s.updated_at)}</span></div>
    <button type="button" class="sess-del" data-sdel="${sidEsc}" title="删除该会话">×</button>
  </div>`;
}

/* ── v3.49 问题1：跨页签存活的活动流 registry ────────────────────────────────
   单页 hash 路由下，切走页面不会中断 fetch 流（document 仍在），但 render() 会从
   DB 重建对话区——进行中的回答尚未落库，切回来就「没有了」。这里把每条进行中的流
   登记到模块级 _runs：切回该会话时按缓冲重建气泡/管道并挂活监听，流结束落库后收尾。
   配合后端「断连不中止任务」，彻底消除切走丢失。run 结构：
   {sid,route,agentName,sandbox,acc,events[],stage,status,final,errText,listeners:Set} */
const _runs=new Map(); // sid -> run
/* 流式渲染节流：原来每个 delta 都同步触发 v.sync 全量 mdToHtml(acc) 重排，
   高频 token 下每帧多次整段重渲染，长回答时明显掉帧。这里把 running 态的通知
   用 requestAnimationFrame 合帧——一帧最多渲染一次，且 v.sync 读的是 run 最新
   缓冲（acc/events），合帧不丢内容；管道 events 靠 v.fed 计数逐条补喂，同样不丢。
   done/error 收尾立即同步渲染，保证 finalize/onDone 时序确定。
   后台标签页 rAF 暂停时通知自然积压，回前台一帧追平，期间不做无谓渲染。 */
const _notifyPending=new Set();
let _notifyRaf=0;
function _flushNotify(){
  _notifyRaf=0;
  const runs=[..._notifyPending]; _notifyPending.clear();
  runs.forEach(run=>run.listeners.forEach(fn=>{try{fn(run)}catch{}}));
}
function _notify(run){
  if(run.status!=='running'){
    _notifyPending.delete(run);
    run.listeners.forEach(fn=>{try{fn(run)}catch{}});
    return;
  }
  _notifyPending.add(run);
  if(!_notifyRaf) _notifyRaf=requestAnimationFrame(_flushNotify);
}
/* 为一个 run 建一个 DOM 视图（发起页与切回重挂共用）。v.sync 从 run 缓冲增量同步：
   agent 管道按 events 补喂，正文按 acc 重渲染；status=done 时收尾并解绑。 */
function createView(run, box, scroll, onDone){
  box.querySelector('.pf-empty')?.remove();
  const v={run, box, scroll, fed:0, finalized:false, think:null, body:null, reasonWrap:null, reasonBody:null, reasonTitle:null, reasonAutoCollapsed:false, pipe:null, holder:null, onDone};
  if(run.route==='agent'){
    /* 用户 2026-12-11 口径：**每轮对话一张画布**，内联在本轮消息流里，随内容一起滚动，
       不吸顶、不遮挡后面的对话。被调度的子智能体在这张画布下方各开一条独立子画布；
       同一智能体在一轮里被调多次只复用同一条泳道，不无限叠加。 */
    v.holder=document.createElement('div'); v.holder.className='pipe-holder';
    box.appendChild(v.holder);
    v.pipe=mountPipeline(v.holder,{title:'本轮执行管道',onAsk:(opt)=>{
      // 人工确认卡片选中/输入后：填入输入框并锁定智能体路线自动续跑
      const inp=document.querySelector('#chat-input');
      const rs=document.querySelector('#route-select'); if(rs)rs.value='agent';
      if(inp){inp.value=opt;}
      document.querySelector('#chat-send')?.click();
    }});
  }
  v.think=document.createElement('div'); v.think.className='pf-msg assistant';
  v.think.innerHTML=thinkingHTML(run.agentName, run.route==='agent'?'正在准备工具与计划…':'正在检索知识库与记忆…');
  box.appendChild(v.think);
  v.ensureBubble=()=>{
    if(v.body) return;
    v.think.className='pf-msg assistant streaming';
    const tags=run.route==='agent'?`<span class="pf-pill info" style="margin-left:6px;font-size:9.5px">智能体</span>${run.sandbox?'<span class="pf-pill warn" style="margin-left:4px;font-size:9.5px">沙箱</span>':''}`:'';
    v.think.innerHTML=`<div class="who"><span class="who-l">${esc(run.agentName)}${tags}</span><span class="ai-sense-slot"></span></div>
      <details class="pf-reason" hidden open>
        <summary><span class="rs-dot"></span><span class="rs-title">深度思考中…</span></summary>
        <div class="rs-body"></div>
      </details>
      <div class="body md"></div>`;
    v.senseSlot=v.think.querySelector('.ai-sense-slot');
    v.reasonWrap=v.think.querySelector('.pf-reason');
    v.reasonBody=v.think.querySelector('.rs-body');
    v.reasonTitle=v.think.querySelector('.rs-title');
    v.body=v.think.querySelector('.body');
  };
  v.syncReason=(r)=>{
    if(!r.reasoning) return;
    v.ensureBubble();
    if(v.reasonWrap){
      v.reasonWrap.hidden=false;
      const secs=((r.reasoningMs || (r.reasoningStart ? (Date.now()-r.reasoningStart) : 0))/1000).toFixed(1);
      const active=r.status==='running' && !r.acc;
      v.reasonWrap.classList.toggle('live', active);
      if(v.reasonTitle) v.reasonTitle.textContent=active?`深度思考中 · ${secs}s`:`已完成深度思考（用时 ${secs}s，点击展开）`;
      if(v.reasonBody){
        const near=(v.reasonBody.scrollHeight - v.reasonBody.scrollTop - v.reasonBody.clientHeight) <= 40;
        v.reasonBody.textContent=r.reasoning;
        if(active && near) v.reasonBody.scrollTop=v.reasonBody.scrollHeight;
      }
      if(r.acc && !v.reasonAutoCollapsed){ v.reasonWrap.open=false; v.reasonAutoCollapsed=true; }
    }
  };
  v.sync=(r)=>{
    if(v.finalized) return;
    let changed=false;
    if(r.route==='agent'&&v.pipe&&v.fed<r.events.length){
      changed=true;
      const batch=r.events.length-v.fed>1 && typeof v.pipe.beginBatch==='function';
      if(batch) v.pipe.beginBatch();
      try{
        while(v.fed<r.events.length){ v.pipe.feed(r.events[v.fed]); v.fed++; }
      }finally{
        if(batch) v.pipe.endBatch();
      }
    }
    if(r.sense){
      if(v.senseSlot) v.senseSlot.innerHTML=senseStripHTML(r.sense);
      const sbSense=document.getElementById('ctx-sense-list');
      if(sbSense && state.chatSid===r.sid) renderSidebarSense(sbSense, r.sense);
    }
    if(r.reasoning){ changed=true; v.syncReason(r); }
    if(r.acc){ changed=true; v.ensureBubble(); v.body.innerHTML=mdToHtml(r.acc); }
    else if(v.body){
      v.body.innerHTML=r.stage?`<div class="pf-mini" style="color:var(--muted,#6c7a89)">${esc(r.stage)}</div>`:'';
    }
    else if(r.stage && !r.reasoning){ const s=v.think.querySelector('.stage'); if(s) s.textContent=r.stage; }
    v.scroll(false, changed);
    if(r.status==='done') v.finalize(r);
  };
  v.finalize=(r)=>{
    if(v.finalized) return; v.finalized=true;
    v.think.classList.remove('streaming');
    const savedReason=r.reasoning ? {text:r.reasoning, secs:((r.reasoningMs||(r.reasoningStart?(Date.now()-r.reasoningStart):0))/1000).toFixed(1)} : null;
    if(r.final&&r.final.message){
      const tmp=document.createElement('div');
      tmp.innerHTML=msgHTML(r.final.message);
      const node=tmp.firstElementChild;
      if(savedReason && node){
        const det=document.createElement('details');
        det.className='pf-reason';
        det.innerHTML=`<summary><span class="rs-dot"></span><span class="rs-title">深度思考过程（用时 ${esc(savedReason.secs)}s，点击展开）</span></summary><div class="rs-body">${esc(savedReason.text)}</div>`;
        node.querySelector('.who')?.after(det);
      }
      if(node) v.think.replaceWith(node);
    }
    else if(!r.acc){ v.think.innerHTML=`<div class="who">${esc(r.agentName)}</div><div class="body">${esc(r.aborted?'已手动停止本轮生成。':(r.errText||'本轮未产生结论（可能只执行了工具或等待你的决定），过程见本轮执行管道。'))}</div>`; }
    // 本轮跑完：本轮画布收起成一条统计（画布仍在，点开即看全过程与子智能体子画布）
    if(v.pipe){ try{v.pipe.endRun();}catch{} }
    v.scroll(false, true);
    run.listeners.delete(v.sync);
    if(v.onDone) v.onDone(r);
  };
  run.listeners.add(v.sync);
  v.sync(run); // 立即追平缓冲（重挂时据此回放已收到的事件/正文）
  if(run.route==='agent' && run.events.length && v.pipe && !v.finalized){
    requestAnimationFrame(()=>{ if(v.pipe && !v.finalized) try{ v.pipe.fit(); }catch{} });
  }
  return v;
}

export default async function(q){
  const sessions=await get('/chat/sessions');
  /* 切出去再回来（左侧导航 #/chat 不带 session 参数）必须回到**刚才那个会话**。
     原来直接取列表第一条：一旦新建会话/排序变化让第一条换了人，就落到别的会话上，
     表现为「当前会话的消息和管道都不见了」。用 pageState 记住最近访问的会话 id。 */
  const uiMem=pageState('chat-ui',{collapsed:false,ctxOpen:false});
  let sid=q.session||uiMem.lastSid||sessions.items[0]?.session_id;
  // 记住的会话可能已被删除或不在最近 30 条里 → 落回列表第一条（本地 _runs 仍追踪的会话不回退）
  if(sid&&!_runs.has(sid)&&!sessions.items.some(x=>x.session_id===sid)) sid=sessions.items[0]?.session_id;
  if(sid) uiMem.lastSid=sid;
  // 并行加载消息、模型、注册表与右侧拓扑上下文，显著缩短切会话时的等待窗口
  const [msgsRes, modelsRes, regRes, top, tasks, flows] = await Promise.all([
    sid ? get('/chat/sessions/'+encodeURIComponent(sid)+'/messages').catch(()=>({items:[]})) : Promise.resolve({items:[]}),
    get('/llm/models?kind=chat').catch(()=>({items:[]})),
    get('/agents/registry').catch(()=>({items:[]})),
    get('/agents/topology'),
    get('/tasks?size=5'),
    get('/flow/context'),
  ]);
  let msgs=msgsRes.items||[];
  let chatModels=modelsRes.items||[];
  let agentReg=regRes.items||[];
  // 会话里存的署名可能是 agent_id（新）或 Agent 名（旧），都能正确回显选中项
  const curAgent=(msgs.find(m=>m.role==='user')||{}).agent||'';
  let sessAgent=''; try{ sessAgent=(sessions.items.find(x=>x.session_id===sid)||{}).agent||''; }catch{}
  const selAgent=agentReg.some(a=>a.agent_id===sessAgent)?sessAgent
    :(agentReg.find(a=>a.is_dispatcher)||{}).agent_id||'OrchestratorAgent';
  const cur=tasks.items[0];
  let detail=null; if(cur){ try{ detail=await get('/tasks/'+cur.task_id); }catch{} }
  const active=q.tab||'chat';
  const html=`<div class="page-head compact"><div><div class="page-kicker"><i></i>03 · 运行</div><h1 class="page-title">智能问答</h1></div></div>
  ${tabs(active)}
  <div class="pf-pane ${active==='chat'?'active':''}" data-pane="chat">
    <!-- 精简双栏默认布局：左侧会话列表 / 中间专注对话 / 右侧上下文抽屉（默认收起，按需展开） -->
    <div class="chat-layout${uiMem.ctxOpen?'':' ctx-collapsed'}">
      <nav class="chat-sidebar" id="chat-sidebar">
        <div class="sess-head">
          <button class="btn small primary new-sess-btn" id="new-session">＋ 新会话</button>
          <button type="button" class="sess-collapse" id="sess-collapse" title="收起会话列表">⟨</button>
        </div>
        <div class="sess-list" id="sess-list">
          ${paginate(sessions.items,'sess',SESS_PAGE_SIZE).pageItems.map(s=>sessItemHTML(s,sid)).join('')||'<div class="pf-empty" style="padding:12px">暂无会话</div>'}
        </div>
        <div class="sess-pager" id="sess-pager">${pagerHTML(paginate(sessions.items,'sess',SESS_PAGE_SIZE),'sess')}</div>
      </nav>
      <main class="chat-main">
        <div class="chat-box-wrap">
          <button type="button" class="ctx-toggle-btn" id="ctx-toggle" title="展开/收起右侧上下文面板（记忆、能力与证据）">${uiMem.ctxOpen?'收起上下文':'上下文'}</button>
          <div class="chat-drop-mask" id="chat-drop-mask" hidden>松开以添加附件（图片 / PDF / Office / 文本）</div>
          <nav class="chat-turn-rail" id="chat-turn-rail" hidden aria-label="对话轮次导航"></nav>
          <div class="pf-chat" id="chat-box">${msgs.length>20?`<div class="chat-load-more" id="load-more">↑ 加载更早消息（还有 ${msgs.length-20} 条）</div>`:''}${msgs.slice(-20).map(msgHTML).join('')||`<div class="chat-welcome"><div class="cw-title">有什么可以帮你？</div><div class="cw-sub">支持气动知识问答、GridStar 缺陷核验与自动化网格生成</div><div class="chat-quick"><button type="button" class="qk" data-quick="导弹 Ma6 水密自由边不为 0 时应该怎么处理？">水密自由边怎么处理？</button><button type="button" class="qk" data-quick="做导弹 Ma6 网格生成，Ma 6.0、攻角 0°，加密一档">发起导弹 Ma6 网格任务</button><button type="button" class="qk" data-quick="各向异性为什么要先弹身后弹翼？">各向异性为何先弹身后弹翼？</button></div></div>`}</div>
          <button type="button" class="chat-jump-bottom" id="chat-jump-bottom" hidden title="回到底部并恢复自动跟随">↓ 回到底部</button>
        </div>
        <div class="chat-input-area">
          <div class="chat-composer">
            <!-- v3.27 P1 三重保险①：发送前就告诉用户这轮会走哪条路线、依据是什么 -->
            <div class="pipe-route" id="route-hint" hidden></div>
            <div class="chat-approval-host" id="chat-approval-host" hidden></div>
            <div class="chat-attach-bar" id="chat-attach-bar" hidden></div>
            <div class="chat-inputrow">
              <textarea class="pf-textarea" id="chat-input" rows="1" placeholder="输入问题或任务目标… Enter 发送，Shift+Enter 换行"></textarea>
            </div>
            <div class="chat-config">
              <div class="cfg-left">
                <button type="button" class="btn chat-attach-btn" id="chat-attach-btn" title="添加附件（也可拖拽或粘贴截图）">📎</button>
                <input type="file" id="chat-file-input" multiple hidden accept=".png,.jpg,.jpeg,.webp,.gif,.bmp,.pdf,.docx,.xlsx,.pptx,.md,.txt,.csv,.json,.yaml,.yml,.py,.js,.ts,.cpp,.h,.ini,.xml,.log">
                <select class="pf-select" id="agent-select" title="选择本轮对话的智能体">${agentOptions(agentReg,selAgent)}</select>
                <select class="pf-select" id="model-select" title="选择本轮对话使用的大模型"><option value="">默认模型</option>${chatModels.map(m=>`<option value="${esc(m.model_id)}" ${m.is_default?'selected':''}>${esc(m.label||m.api_model)}${m.is_default?'（默认）':''}</option>`).join('')}</select>
                <label class="cfg-sandbox cfg-chip" title="默认关闭以获得 1~2 秒极速响应；开启后模型先深度思考再作答（适合复杂气动推理）">
                  <input type="checkbox" id="thinking-toggle"><span>深度思考</span></label>
                <details class="cfg-more">
                  <summary title="更多选项：路线锁定 / 沙箱模式 / 写操作审批">⚙ 更多</summary>
                  <div class="cfg-more-pop">
                    <div class="cfg-more-row">
                      <span class="cfg-lb">路线</span>
                      <select class="pf-select" id="route-select" title="自动=按问题判断；也可钉死为纯问答或智能体">
                        <option value="auto">自动判断</option><option value="rag">纯问答</option><option value="agent">智能体</option></select>
                    </div>
                    <label class="cfg-sandbox" title="勾选后不真实调用 GridStar，只演示执行管道（内网离线或 GridStar 未启动时用）">
                      <input type="checkbox" id="sandbox-toggle"><span>沙箱模式（不调真实 GridStar）</span></label>
                    <label class="cfg-sandbox" title="开启后，智能体执行有副作用的写操作工具前会暂停并弹出参数审批卡，可在线修改参数后再放行">
                      <input type="checkbox" id="approval-toggle"><span>写操作执行前审批</span></label>
                  </div>
                </details>
              </div>
              <div class="cfg-right">
                <div class="ctx-ring-wrap" id="ctx-ring-wrap" tabindex="0" title="上下文窗口用量">
                  <svg viewBox="0 0 36 36" width="20" height="20" aria-hidden="true">
                    <circle class="ctx-ring-track" cx="18" cy="18" r="15.5" fill="none" stroke-width="4"></circle>
                    <circle class="ctx-ring-arc" id="ctx-ring-arc" cx="18" cy="18" r="15.5" fill="none" stroke-width="4" stroke-linecap="round" stroke-dasharray="97.39" stroke-dashoffset="97.39" transform="rotate(-90 18 18)"></circle>
                  </svg>
                  <div class="ctx-ring-pop">
                    <div><b>上下文用量</b> <span id="ctx-ring-pct">—</span></div>
                    <div class="rp-row"><span>窗口上限</span><b id="ctx-ring-max">—</b></div>
                    <div class="rp-row"><span>已用（估算）</span><b id="ctx-ring-used">—</b></div>
                    <div class="rp-row"><span>剩余</span><b id="ctx-ring-left">—</b></div>
                    <div class="rp-bar"><i id="ctx-ring-bar" style="width:0"></i></div>
                  </div>
                </div>
                <button type="button" class="btn danger small" id="chat-stop" hidden title="中止当前流式回答与工具循环">■ 停止</button>
                <button class="btn primary small chat-send-btn" id="chat-send">发送</button>
              </div>
            </div>
          </div>
        </div>
        ${cur?`<div class="chat-task-strip"><span class="pf-mini">当前任务</span>${statusChip(cur.status)}<span class="pf-mini ts-title">${esc(cur.title)}</span><div class="pf-progress" style="flex:1;max-width:110px"><i style="width:${cur.progress||0}%"></i></div><a class="btn tiny" href="#/mesh?task=${cur.task_id}">打开</a></div>`:''}
      </main>
      <aside class="chat-context" id="chat-context">
        <section class="ctx-sec">
          <h4>上下文状态</h4>
          <div class="ctx-badge" id="ctx-badge">${msgs.length>14?'已压缩 · 摘要+6轮':msgs.length?Math.floor(msgs.length/2)+'轮对话':'新会话'}</div>
        </section>
        <section class="ctx-sec">
          <h4>会话记忆</h4>
          <div class="ctx-mem-list" id="ctx-mem-list"><span class="pf-mini">加载中…</span></div>
        </section>
        <section class="ctx-sec">
          <h4>本轮能力激活</h4>
          <div class="ctx-sense-list" id="ctx-sense-list"><span class="pf-mini">待触发</span></div>
        </section>
        <section class="ctx-sec">
          <div class="pf-between"><h4>检索证据</h4><button class="btn tiny" id="ev-open">详情</button></div>
          <div class="pf-mini" id="ev-brief">${(()=>{const a=[...msgs].reverse().find(m=>m.role!=='user'&&m.meta&&((m.meta.sources&&m.meta.sources.length)||(m.meta.memory_sources&&m.meta.memory_sources.length)));if(!a)return '暂无';return `知识库 ${(a.meta.sources||[]).length} 条 · 记忆 ${(a.meta.memory_sources||[]).length} 条`;})()}</div>
        </section>
        <section class="ctx-sec">
          <div class="pf-between"><h4>沉淀</h4><button class="btn tiny" id="rule-open">规则</button></div>
          <div class="pf-actions" style="margin-top:4px"><a class="btn tiny" href="#/knowledge?tab=pending">知识待审</a><a class="btn tiny" href="#/memory?tab=pending">记忆待审</a><button class="btn tiny" id="dest-open">去向</button></div>
        </section>
      </aside>
    </div></div>
  <div class="pf-pane ${active==='topology'?'active':''}" data-pane="topology">
    <div class="pf-split"><div><section class="pf-sec" style="margin-bottom:12px"><div class="pf-between"><h3>编排直播 / 回放</h3><span class="pf-pill info" id="flow-state">直播 · 0 / ${(detail?.stages||[]).length}</span></div>
        <div class="pf-row" style="margin-top:8px"><button class="btn tiny primary" id="flow-live">直播</button><button class="btn tiny" id="flow-play">按序回放</button><input type="range" id="flow-seek" min="0" max="${(detail?.stages||[]).length}" value="0" style="flex:1"><button class="btn tiny" id="flow-fail">失败剧本</button><button class="btn tiny" id="flow-group">用当前编组发起任务</button></div>
        <div class="pf-sub" id="flow-preview" style="margin-top:8px">事件按任务阶段顺序回放；失败剧本用于演示转人工路径。</div></section>
      <section class="pf-sec"><div class="pf-between"><h3>7 Agent 拓扑</h3><span class="pf-mini">执行位 + 架构归属</span></div>
      <div class="pf-grid g3" style="margin-top:10px">${top.nodes.map(n=>`<div class="pf-amodel ${n.status==='running'?'on':''}" data-agent="${n.id}" style="cursor:pointer"><div class="pf-between"><b>${esc(n.name)}</b><span class="pf-pill">${esc(n.badge)}</span></div><div class="pf-mini">${esc(n.domain)} · ${esc(n.role)}</div><div style="margin-top:6px">${statusChip(n.status==='success'?'completed':n.status==='running'?'running':n.status==='failed'?'failed':'pending')}</div></div>`).join('')}</div></section>
      <section class="pf-sec" style="margin-top:12px"><div class="pf-between"><h3>任务 DAG</h3><span class="pf-mini">${esc(cur?.task_id||'—')}</span></div><div class="pf-dag" style="margin-top:8px">${(detail?.stages||[]).map(s=>`<div class="pf-node ${s.status}"><span class="nn">${esc(s.name)}</span><span class="na">${esc(s.agent)}</span></div>`).join('')||'<div class="pf-empty" style="grid-column:1/-1">暂无任务</div>'}</div></section>
      <section class="pf-sec" style="margin-top:12px"><h3>状态泳道</h3><table class="pf-tbl"><thead><tr><th>阶段</th><th>状态</th><th>耗时</th></tr></thead><tbody>${(detail?.stages||[]).map(s=>`<tr><td>${esc(s.name)}</td><td>${statusChip(s.status)}</td><td>${s.duration_ms||0}ms</td></tr>`).join('')||'<tr><td colspan="3"><div class="pf-empty">暂无</div></td></tr>'}</tbody></table></section>
    </div><aside><section class="pf-sec" id="agent-detail"><h3>Agent 详情</h3><div class="pf-empty">点击左侧 Agent 查看输入/输出/目录权限</div></section>
      <section class="pf-sec" style="margin-top:12px"><h3>交接日志</h3><div class="pf-feed" style="margin-top:8px">${(detail?.stages||[]).filter(s=>s.summary).map(s=>`<div class="pf-evt"><span class="sq">#${s.seq}</span><span class="ty">${esc(s.agent)}</span><span>${esc(s.summary)}</span></div>`).join('')||'<div class="pf-empty">暂无交接记录</div>'}</div></section></aside></div></div>`;
  return {html, mount(root){
    const box=root.querySelector('#chat-box');
    const jumpBtn=root.querySelector('#chat-jump-bottom');
    // 智能自动滚动：仅当用户停留在底部附近时跟随新消息；一旦向上滚动查看历史或管道，立即锁定视口不往上顶
    let autoFollow=true;
    let hasUnread=false;
    const BOTTOM_GAP=72;
    const isNearBottom=()=> (box.scrollHeight - box.scrollTop - box.clientHeight) <= BOTTOM_GAP;
    const syncJumpBtn=()=>{
      if(!jumpBtn) return;
      const scrollable=(box.scrollHeight - box.clientHeight) > BOTTOM_GAP;
      const show=!autoFollow && scrollable;
      jumpBtn.hidden=!show;
      jumpBtn.classList.toggle('has-new', show && hasUnread);
      jumpBtn.textContent=(show && hasUnread) ? '↓ 有新内容 · 回到底部' : '↓ 回到底部';
    };
    const scroll=(force=false, isNew=false)=>{
      if(force){
        autoFollow=true;
        hasUnread=false;
        box.scrollTop=box.scrollHeight;
        syncJumpBtn();
        return;
      }
      if(autoFollow){
        box.scrollTop=box.scrollHeight;
        hasUnread=false;
        syncJumpBtn();
      }else{
        if(isNew) hasUnread=true;
        syncJumpBtn();
      }
    };
    // 向上滚轮 / 触摸下拉查看上方消息时，抢在下一帧流式渲染前立即解除自动跟随
    box.addEventListener('wheel',(e)=>{
      if(e.deltaY < 0){ autoFollow=false; syncJumpBtn(); }
    },{passive:true});
    let touchY=null;
    box.addEventListener('touchstart',(e)=>{
      touchY=e.touches?.[0]?.clientY ?? null;
    },{passive:true});
    box.addEventListener('touchmove',(e)=>{
      const y=e.touches?.[0]?.clientY;
      if(touchY!=null && y!=null && y > touchY + 6){ autoFollow=false; syncJumpBtn(); }
    },{passive:true});
    let lastTop=0;
    box.addEventListener('scroll',()=>{
      const curTop=box.scrollTop;
      const near=isNearBottom();
      if(near){
        autoFollow=true;
        hasUnread=false;
      }else if(curTop < lastTop - 2){
        autoFollow=false;
      }
      lastTop=curTop;
      syncJumpBtn();
    },{passive:true});
    if(jumpBtn) jumpBtn.onclick=()=>{
      autoFollow=true;
      hasUnread=false;
      syncJumpBtn();
      box.scrollTo({top:box.scrollHeight, behavior:'smooth'});
    };
    scroll(true);
    // v3.49 问题4：登记当前会话，沉淀卡只给本会话弹（core.js 按 state.chatSid 过滤）
    state.chatSid=sid||null;
    const _attached=[]; // 本 mount 挂到活动流上的视图，离开时解绑（run 本身留在 _runs 供切回重挂）
    onCleanup(()=>{ state.chatSid=null; _attached.forEach(v=>{try{v.run.listeners.delete(v.sync)}catch{}}); });
    // v3.26：分页加载历史——初始只渲染最近 20 条，点击顶部按钮加载更早的
    let renderedCount=Math.min(20,msgs.length);
    const loadMoreBtn=root.querySelector('#load-more');
    if(loadMoreBtn) loadMoreBtn.onclick=()=>{
      const prevH=box.scrollHeight;
      const start=Math.max(0,msgs.length-renderedCount-20);
      const chunk=msgs.slice(start,msgs.length-renderedCount);
      loadMoreBtn.insertAdjacentHTML('afterend',chunk.map(msgHTML).join(''));
      renderedCount+=chunk.length;
      if(renderedCount>=msgs.length) loadMoreBtn.remove();
      else loadMoreBtn.textContent=`↑ 加载更早消息（还有 ${msgs.length-renderedCount} 条）`;
      autoFollow=false;
      box.scrollTop=box.scrollHeight-prevH; // 保持视觉位置不跳
      syncJumpBtn();
    };
    /* v3.22 #68：订阅注册表变更事件 → Agent 下拉实时重建。
       在「工具与服务 → 智能体」新增/改名/停用/删除后，问答页不用刷新就能看到并选中。
       重建时保留当前选中项；若选中的智能体被删/停用，自动落到总调度。 */
    const refreshAgents=async()=>{
      const sel=root.querySelector('#agent-select'); if(!sel) return;
      const keep=sel.value;
      try{
        agentReg=(await get('/agents/registry')).items;
        const still=agentReg.some(a=>a.agent_id===keep)||AGENTS.includes(keep);
        const next=still?keep:((agentReg.find(a=>a.is_dispatcher)||{}).agent_id||'OrchestratorAgent');
        sel.innerHTML=agentOptions(agentReg,next);
        if(!still) toast('原智能体已不可用，已切回总调度','warn');
      }catch{}
    };
    /* ── v3.27 P1 路线提示条 + 工具名清单（三重保险①②的接线）───────────── */
    let toolNames=[];
    const loadToolNames=async()=>{
      try{
        const d=await get('/agent/capabilities?top_tools=200');
        toolNames=[...(d.remote_tools||[]),...(d.tools||[])].map(t=>t.name||t.tool_id).filter(Boolean);
      }catch{ toolNames=[]; }   // 能力清单异常不能挡住问答（解耦口径一致）
    };
    loadToolNames();
    const hintEl=root.querySelector('#route-hint');
    const hideRouteHint=()=>{ if(hintEl) hintEl.hidden=true; };
    const showRouteHint=()=>{
      if(!hintEl) return;
      const inp=root.querySelector('#chat-input');
      const t=(inp?.value||'').trim();
      if(!t){ hideRouteHint(); return; }
      const mode=root.querySelector('#route-select')?.value||'auto';
      const d=pickRoute(t,toolNames,mode);
      hintEl.hidden=false;
      hintEl.className='pipe-route '+d.route;
      hintEl.innerHTML=`<span class="rt-lb">本轮走 <b>${ROUTE_LABEL[d.route]}</b></span>
        <span class="rt-why">${d.pinned?'已手动指定':'依据：'+esc(d.why.join('、')||'默认')}</span>
        ${d.pinned?'':`<button type="button" class="alt" id="route-alt">改为${ROUTE_LABEL[d.route==='agent'?'rag':'agent']}</button>`}
        <span class="rt-tip">${d.route==='agent'?'会真实调用工具并在下方显示执行管道':'检索知识库后直接作答，不调用工具'}</span>`;
      const alt=hintEl.querySelector('#route-alt');
      if(alt) alt.onclick=()=>{
        const selr=root.querySelector('#route-select');
        if(selr){ selr.value=d.route==='agent'?'rag':'agent'; showRouteHint(); }
      };
    };
    let hintTimer=null;
    onCleanup(()=>{ if(hintTimer){ clearTimeout(hintTimer); hintTimer=null; } });
    const chatInputEl=root.querySelector('#chat-input');
    const autoResizeInput=()=>{
      if(!chatInputEl) return;
      chatInputEl.style.height='auto';
      chatInputEl.style.height=Math.min(chatInputEl.scrollHeight,120)+'px';
    };
    chatInputEl?.addEventListener('input',()=>{
      autoResizeInput();
      clearTimeout(hintTimer); hintTimer=setTimeout(showRouteHint,300);   // 300ms 防抖
    });
    root.querySelector('#route-select')?.addEventListener('change',showRouteHint);
    /* 能力清单变更后重取工具名（工具与服务页增删工具 → 判定立即跟着变） */
    const offCap=onEvent('cfd-event',d=>{
      if(d&&['tool.created','tool.deleted','mcp.client.changed','skill.changed'].includes(d.event_type)) loadToolNames();
    });
    // 注册进页面清理而不是 hashchange{once}：身份切换/rerender 不触发 hashchange，旧订阅会残留
    onCleanup(offCap);

    /* ── 历史回放：刷新后从落库的 meta.pipeline 重建管道（§2.5）──────────────
       用户 2026-12-11 口径：**每轮一张画布**，插在该轮回答气泡之前，随消息流滚动，
       不吸顶不遮挡。子智能体在各自轮次的画布下方开独立子画布（同一智能体复用同一条）。 */
    const replayPipes=()=>{
      msgs.slice(-20).forEach(m=>{
        const pl=(m.meta||{}).pipeline;
        // 只有子智能体、父级没有工具调用的轮次也要重建，否则「委派子智能体」那轮会丢
        if(m.role==='user'||!pl||(!(pl.calls||[]).length&&!(pl.sub_agents||[]).length)) return;
        const target=box.querySelector(`[data-mid="${CSS.escape(m.message_id)}"]`);
        if(!target||target.dataset.piped) return;
        target.dataset.piped='1';
        const holder=document.createElement('div'); holder.className='pipe-holder';
        target.before(holder);
        const p=mountPipeline(holder,{title:'执行管道（历史回放）'});
        // 耗时优先用整轮墙钟 latency_ms（与实时 done.elapsed_ms 同源），
        // pl.elapsed_ms 是各工具耗时之和，口径不同会让刷新前后数字不一致。
        p.replay(pl.calls,{turns:m.meta.turns,elapsed_ms:m.meta.latency_ms||pl.elapsed_ms,
                           sandbox:m.meta.sandbox,stop_reason:m.meta.stop_reason,
                           knowledge:pl.knowledge,skills:pl.skills,
                           sub_agents:pl.sub_agents});
      });
    };
    replayPipes();

    const offReg=onEvent('cfd-event',d=>{ if(d&&d.event_type==='agent.registry.changed') refreshAgents(); });
    // 页面卸载时解绑，避免多次进出问答页累积监听（平台是单页 hash 路由）
    onCleanup(offReg);
    // v3.49 问题2：会话切换/新建改软导航（go → hashchange → render），不再 location.reload，
    // 消除整页闪烁，也不打断进行中的流（document 不重载，fetch 继续跑）。
    root.querySelector('#new-session').onclick=async()=>{ const d=await post('/chat/sessions',{title:'新会话',agent:root.querySelector('#agent-select').value}); resetPager('sess'); go('chat',{session:d.session_id}); };

    /* 会话列表：分页渲染 + 切换 + 删除。翻页只重绘侧栏，不整页重渲染（不打断进行中的流）。 */
    const sessListEl=root.querySelector('#sess-list'), sessPagerEl=root.querySelector('#sess-pager');
    const renderSessList=()=>{
      if(!sessListEl) return;
      const pg=paginate(sessions.items,'sess',SESS_PAGE_SIZE);
      sessListEl.innerHTML=pg.pageItems.map(s=>sessItemHTML(s,sid)).join('')||'<div class="pf-empty" style="padding:12px">暂无会话</div>';
      if(sessPagerEl){ sessPagerEl.innerHTML=pagerHTML(pg,'sess'); bindPager(sessPagerEl,'sess',renderSessList); }
      sessListEl.querySelectorAll('.sess-item').forEach(el=>el.onclick=()=>{ const s=el.dataset.sid; if(s&&s!==sid) go('chat',{session:s}); });
      sessListEl.querySelectorAll('[data-sdel]').forEach(b=>b.onclick=async e=>{
        e.stopPropagation();
        const target=b.dataset.sdel;
        const s=sessions.items.find(x=>x.session_id===target)||{};
        if(!await confirmBox(`删除会话「${s.title||'新会话'}」？`,'该会话的消息、记忆与沉淀卡将一并删除，且无法恢复。','删除会话')) return;
        try{
          await del('/chat/sessions/'+encodeURIComponent(target));
          sessions.items=sessions.items.filter(x=>x.session_id!==target);
          const live=_runs.get(target);
          if(live){ live.abort(); _runs.delete(target); }
          toast('会话已删除','ok');
          if(target===sid){ const next=sessions.items[0]; go('chat',next?{session:next.session_id}:{}); }
          else renderSessList();
        }catch(err){ toast(err.message,'err'); }
      });
    };
    // 让当前会话落在可见页（避免 active 会话在别的页上看不到）
    const activeIdx=sessions.items.findIndex(x=>x.session_id===sid);
    if(activeIdx>=0){
      const cur=paginate(sessions.items,'sess',SESS_PAGE_SIZE);
      // 仅当 active 会话不在当前页时才跳页，避免覆盖用户手动翻到的页码
      if(!cur.pageItems.some(x=>x.session_id===sid)) pageJump('sess',Math.floor(activeIdx/SESS_PAGE_SIZE)+1);
    }
    renderSessList();

    // v3.49 问题1：会话列表展开/收回（折叠态存 pageState，切页签不丢）
    const layout=root.querySelector('.chat-layout'), sidebar=root.querySelector('#chat-sidebar'), colBtn=root.querySelector('#sess-collapse');
    const uiSt=pageState('chat-ui',{collapsed:false,ctxOpen:false});
    const ctxBtn=root.querySelector('#ctx-toggle');
    const applyCollapse=()=>{
      layout.classList.toggle('sess-collapsed',!!uiSt.collapsed);
      layout.classList.toggle('ctx-collapsed',!uiSt.ctxOpen);
      sidebar.classList.toggle('collapsed',!!uiSt.collapsed);
      if(colBtn){ colBtn.textContent=uiSt.collapsed?'⟩':'⟨'; colBtn.title=uiSt.collapsed?'展开会话列表':'收起会话列表'; }
      if(ctxBtn){ ctxBtn.textContent=uiSt.ctxOpen?'收起上下文':'上下文'; ctxBtn.classList.toggle('on',!!uiSt.ctxOpen); }
    };
    if(colBtn) colBtn.onclick=()=>{ uiSt.collapsed=!uiSt.collapsed; applyCollapse(); };
    if(ctxBtn) ctxBtn.onclick=()=>{ uiSt.ctxOpen=!uiSt.ctxOpen; applyCollapse(); };
    applyCollapse();

    // v3.49 问题1：会话状态徽章实时刷新（本轮发起/结束、后台判定都会改变状态）
    /* 会话状态/排序实时刷新：服务端按 updated_at DESC 返回，直接替换本地列表再重绘。
       原来只改徽章 —— 新建的会话根本不出现、刚跑完的会话也不会浮到最上面，
       用户看到的「最新会话不在最上面」就是这么来的。翻页页码由 paginate 保留。 */
    const refreshSessStatus=async()=>{
      try{
        const d=await get('/chat/sessions');
        if(!sessListEl) return;
        sessions.items=d.items;
        renderSessList();
      }catch{}
    };
    const offSess=onEvent('cfd-event',d=>{
      if(!d) return;
      if(['chat.message','agent.run.started','agent.run.finished','agent.run.cancelled','capture.judged'].includes(d.event_type)) refreshSessStatus();
      // 若当前正在看的会话由副驾驶/他端新启动了任务，自动挂接实时流
      if(d.event_type==='agent.run.started' && sid && d.payload?.session_id===sid && !_runs.get(sid)){
        attachBackendRun(sid, sessions.items.find(x=>x.session_id===sid));
      }
    });
    onCleanup(offSess);
    // v3.26：加载会话记忆到右侧面板（封装为可重入刷新函数：每轮对话完成或记忆更新后即时同步）
    const refreshSessionMemories=(targetSid=sid)=>{
      if(!targetSid || state.chatSid!==targetSid) return;
      get('/chat/sessions/'+encodeURIComponent(targetSid)+'/memories').then(d=>{
        if(state.chatSid!==targetSid) return;
        const list=root.querySelector('#ctx-mem-list'); if(!list) return;
        list.innerHTML=(d.items||[]).length
          ? d.items.map(m=>`<div class="ctx-mem-item" title="${esc(m.title)}"><span class="mem-kind ${esc(m.kind)}">${m.kind==='param'?'参数':'决策'}</span>${esc(m.title)}</div>`).join('')
          : '<span class="pf-mini">暂无记忆</span>';
      }).catch(()=>{ const list=root.querySelector('#ctx-mem-list'); if(list) list.innerHTML='<span class="pf-mini">—</span>'; });
    };
    if(sid) refreshSessionMemories(sid);
    root.querySelectorAll('[data-quick]').forEach(b=>b.onclick=()=>{ root.querySelector('#chat-input').value=b.dataset.quick; });
    /* ── v3.21 真流式输出 ──────────────────────────────────────────
       走 /messages/stream（NDJSON）：后端边生成边吐 delta，前端逐帧追加。
       与知识库上传进度同一套 fetch+ReadableStream 读法，不引第三方库。
       兜底：网关/浏览器不支持流式读取时，自动退回老非流式端点，功能不丢。 */
    let sending=false;
    const sendBtn=root.querySelector('#chat-send');
    const stopBtn=root.querySelector('#chat-stop');
    const setSendBusy=()=>{ sending=true; if(sendBtn){sendBtn.disabled=true;sendBtn.textContent='生成中';} if(stopBtn) stopBtn.hidden=false; };
    const setSendIdle=()=>{ sending=false; if(sendBtn){sendBtn.disabled=false;sendBtn.textContent='发送';} if(stopBtn) stopBtn.hidden=true; };
    if(stopBtn) stopBtn.onclick=async()=>{
      const targetSid=sid;
      if(!targetSid) return;
      const live=_runs.get(targetSid);
      if(live) live.abort();
      try{ await post('/agent/cancel/'+encodeURIComponent(targetSid),{}); }catch{}
      toast('已停止本轮生成','');
    };
    // 收尾副作用（任务提示 / 沉淀卡 / 检索证据摘要 / 会话记忆同步 / 落库消息入列），发起与重挂共用
    const finishRun=(r)=>{
      const d=r.final||{};
      if(d.task_id){ toast('已生成任务 '+d.task_id,'ok'); }
      if(d.capture && d.capture.type && !d.capture.skip){ setTimeout(()=>{ if(document.getElementById('capture-root')?.children.length===0) capturePrompt(d.capture); },350); }
      const brief=root.querySelector('#ev-brief');
      if(brief&&d.message){ const mt=d.message.meta||{}; brief.textContent=`知识库 ${(mt.sources||[]).length} 条 · 记忆 ${(mt.memory_sources||[]).length} 条`; }
      if(d.message) msgs.push(d.message);
      if(r.sid) refreshSessionMemories(r.sid);
      if(r.errText) toast('本轮异常：'+esc(r.errText),'warn');
    };
    // v3.49 问题1：活动流登记/收尾。run 存模块级 _runs，切走再切回可重挂（见 mount 末尾）
    const MAX_PIPE_EVENTS=600;
    const RUN_GRACE_MS=20000;
    const startRun=(session,route,agentName,sandbox)=>{
      const ctrl=new AbortController();
      const run={
        sid:session,route,agentName,sandbox,question:'',baseMsgCount:msgs.length,
        startedAt:Date.now(),endedAt:0,acc:'',reasoning:'',reasoningStart:0,reasoningMs:0,
        events:[],stage:'',status:'running',final:null,errText:'',listeners:new Set(),
        ctrl,aborted:false,
        abort(){ if(!run.aborted){ run.aborted=true; try{ ctrl.abort(); }catch{} } },
      };
      _runs.set(session,run); return run;
    };
    const endRun=(run, dropNow=false)=>{
      run.status='done';
      run.endedAt=Date.now();
      _notify(run);
      if(dropNow){
        if(_runs.get(run.sid)===run) _runs.delete(run.sid);
      }else{
        // 保留 20s 宽限期：防止用户在「刚切回且 GET /messages 已返回旧数据、mount 尚未执行」的窗口里撞上刚结束的流而显示空白
        setTimeout(()=>{ if(_runs.get(run.sid)===run) _runs.delete(run.sid); }, RUN_GRACE_MS);
      }
      refreshSessStatus();
    };
    /* ── v3.27 P1 智能体路线（新增分支，原 NDJSON 分支一行未改）─────────────
       走 POST /agent/run 的 SSE：边收事件边喂给**本轮那一张**管道，正文另起气泡。
       视觉上就是「用户提问 → 本轮执行管道（含子智能体子画布）→ 结论气泡」。 */
    /* 共用 SSE 消费器：既服务本页发起的 POST /agent/run，也服务刷新/副驾驶交接后的 GET /agent/stream/{sid} 断点续接 */
    const consumeAgentSSE=async(run, r)=>{
      let alreadyDone=false;
      const reader=r.body.getReader(), dec=new TextDecoder(); let buf='';
      for(;;){
        const {done,value}=await reader.read(); if(done) break;
        buf+=dec.decode(value,{stream:true});
        const frames=buf.split('\n\n'); buf=frames.pop();
        for(const fr of frames){
          const line=fr.split('\n').find(l=>l.startsWith('data:'));
          if(!line) continue;
          let ev; try{ ev=JSON.parse(line.slice(5).trim()); }catch{ continue; }
          if(ev.type==='session'){
            if(ev.agent_name) run.agentName=ev.agent_name;
            if(ev.sandbox!=null) run.sandbox=!!ev.sandbox;
          }
          if(ev.type==='text_chunk'){
            if(run.reasoningStart && !run.reasoningMs) run.reasoningMs=Date.now()-run.reasoningStart;
            run.acc+=ev.delta||''; _notify(run); continue;
          }
          if(ev.type==='turn_reset'){
            // 中间轮过渡独白转入执行状态提示，不再拼接到最终结论气泡里（模型上下文与工具数据不受影响）
            run.stage=(ev.note||'').trim().slice(0,80)||'正在执行工具…';
            run.acc='';
            _notify(run); continue;
          }
          if(ev.type==='reasoning_chunk'){
            if(!run.reasoningStart) run.reasoningStart=Date.now();
            run.reasoning+=ev.delta||ev.text||'';
            _notify(run); continue;
          }
          if(ev.type==='capabilities'){
            run.sense=run.sense||{skills:[],kb:0,mem:0,tools:0,toolsLabel:'调用工具'};
            if((ev.skills||[]).length) run.sense.skills=[...new Set([...run.sense.skills,...ev.skills])];
          }else if(ev.type==='knowledge'){
            run.sense=run.sense||{skills:[],kb:0,mem:0,tools:0,toolsLabel:'调用工具'};
            const n=Object.values(ev.groups||{}).reduce((a,b)=>a+(Number(b)||0),0);
            if(ev.source==='memory'){
              if(n) run.sense.mem=Math.max(run.sense.mem, n);
            }else if(n){
              run.sense.kb=Math.max(run.sense.kb, n);
            }
          }else if(ev.type==='memory'){
            run.sense=run.sense||{skills:[],kb:0,mem:0,tools:0,toolsLabel:'调用工具'};
            const mc=(Number(ev.session_count)||0)+(Number(ev.long_term_count)||0)+(Number(ev.note_count)||0)||((ev.sources||[]).length)||1;
            run.sense.mem=Math.max(run.sense.mem, mc);
            refreshSessionMemories(run.sid);
          }else if(ev.type==='note'){
            run.sense=run.sense||{skills:[],kb:0,mem:0,tools:0,toolsLabel:'调用工具'};
            run.sense.mem=Math.max(run.sense.mem, 1);
          }else if(ev.type==='skill' && ev.name){
            run.sense=run.sense||{skills:[],kb:0,mem:0,tools:0,toolsLabel:'调用工具'};
            if(!run.sense.skills.includes(ev.name)) run.sense.skills.push(ev.name);
          }else if(ev.type==='tool_call'){
            if(ev.name!=='ask_user' && ev.name!=='call_agent'){
              run.sense=run.sense||{skills:[],kb:0,mem:0,tools:0,toolsLabel:'调用工具'};
              run.sense.tools++;
            }
          }else if(ev.type==='sub_event' && ev.event){
            const se=ev.event;
            run.sense=run.sense||{skills:[],kb:0,mem:0,tools:0,toolsLabel:'调用工具'};
            if(se.type==='skill' && se.name && !run.sense.skills.includes(se.name)) run.sense.skills.push(se.name);
            else if(se.type==='knowledge'){
              const sn=Object.values(se.groups||{}).reduce((a,b)=>a+(Number(b)||0),0);
              if(se.source==='memory'){ if(sn) run.sense.mem=Math.max(run.sense.mem, sn); }
              else if(sn){ run.sense.kb=Math.max(run.sense.kb, sn); }
            }else if(se.type==='memory'){
              const smc=(Number(se.session_count)||0)+(Number(se.long_term_count)||0)+(Number(se.note_count)||0)||1;
              run.sense.mem=Math.max(run.sense.mem, smc);
            }else if(se.type==='tool_call' && se.name!=='ask_user' && se.name!=='call_agent'){
              run.sense.tools++;
            }
          }else if(ev.type==='tool_approval_required'){
            if(enh) enh.enqueueApproval(run.sid, ev);
            run.stage=`等待确认写操作工具：${ev.name||'tool'}`;
          }else if(ev.type==='done'){
            if(ev.stop_reason==='already_done'){ alreadyDone=true; continue; }
            run.final=ev;
          }
          else if(ev.type==='error'){ run.errText=ev.message||'执行出错'; }
          const isSubChunk=ev.type==='agent_progress'&&ev.event&&ev.event.type==='text_chunk';
          if(!isSubChunk || run.events.length<MAX_PIPE_EVENTS){
            if(run.events.length<MAX_PIPE_EVENTS*2 || ev.type==='done' || ev.type==='error'){
              run.events.push(ev);
            }
          }
          _notify(run);
        }
      }
      return alreadyDone;
    };

    /* 断点续接：左侧会话显示「进行中」但本地 _runs 无登记（如刷新页面、副驾驶发起或跨标签页），
       立即展示实时视图并重放缓冲事件 + 续接实时流，结束后无缝同步落库消息。 */
    const attachBackendRun=async(targetSid, sessInfo)=>{
      if(!targetSid || _runs.get(targetSid)?.status==='running') return;
      const agName=(sessInfo&&sessInfo.agent)||selAgent||'智能体';
      const run=startRun(targetSid,'agent',agName,false);
      run.stage='正在同步后台进行中的对话进度…';
      let needReload=false;
      const v=createView(run,box,scroll,(r)=>{
        setSendIdle(); finishRun(r); refreshSessStatus();
        if(needReload && state.chatSid===targetSid){
          rerender();
        }
      });
      _attached.push(v); setSendBusy();
      let alreadyDone=false;
      try{
        const r=await fetch(API+'/agent/stream/'+encodeURIComponent(targetSid),{
          method:'GET',headers:{'Accept':'text/event-stream'},credentials:'same-origin',
          signal:run.ctrl.signal,
        });
        if(r.ok && r.body){
          alreadyDone=await consumeAgentSSE(run, r);
          if(alreadyDone || (!run.final?.message && !run.aborted)) needReload=true;
        }else{
          needReload=true;
        }
      }catch(e){
        if(!run.aborted && e?.name!=='AbortError') run.errText=e.message;
      }
      endRun(run, alreadyDone && !run.acc && !run.events.length);
    };

    // 挂载多模态附件 / 上下文环 / 轮次导航轨 / 写工具审批卡
    const enh=mountChatEnhancements({
      root, box,
      getSid: ()=>sid,
      getModelId: ()=>root.querySelector('#model-select')?.value||'',
    });

    // 记忆「深度思考」与「写审批」开关（默认关闭）
    const thinkChk=root.querySelector('#thinking-toggle');
    if(thinkChk){
      try{ thinkChk.checked=localStorage.getItem('cfd_enable_thinking')==='1'; }catch{}
      thinkChk.addEventListener('change',()=>{ try{ localStorage.setItem('cfd_enable_thinking', thinkChk.checked?'1':'0'); }catch{} });
    }
    const apprChk=root.querySelector('#approval-toggle');
    if(apprChk){
      // P0-5：写审批默认开启。未显式关闭（值为 '0'）时一律勾选，避免静默放开写操作。
      try{ apprChk.checked=localStorage.getItem('cfd_write_approval')!=='0'; }catch{ apprChk.checked=true; }
      apprChk.addEventListener('change',()=>{ try{ localStorage.setItem('cfd_write_approval', apprChk.checked?'1':'0'); }catch{} });
    }
    const sendAgent=async(content,{session,agent_id,agentName,model_id,sandbox,enable_thinking,attachments,require_write_approval})=>{
      const run=startRun(session,'agent',agentName,sandbox);
      run.question=content;
      const v=createView(run,box,scroll,(r)=>{ setSendIdle(); finishRun(r); enh.refreshContextUsage(); enh.refreshTurnRail(); });
      _attached.push(v);
      try{
        const r=await fetch(API+'/agent/run',{method:'POST',
          headers:{'Content-Type':'application/json','Accept':'text/event-stream'},
          credentials:'same-origin',
          signal:run.ctrl.signal,
          body:JSON.stringify({session_id:session,message:content,agent_id,model_id,sandbox,enable_thinking:!!enable_thinking,attachments:attachments||[],require_write_approval:!!require_write_approval})});
        if(!r.ok||!r.body) throw new Error('智能体通道不可用（HTTP '+r.status+'）');
        await consumeAgentSSE(run, r);
      }catch(e){ if(!run.aborted && e?.name!=='AbortError') run.errText=e.message; }
      endRun(run);
      return v.pipe;
    };

    const send=async()=>{
      if(sending) return; // 流式期间禁止重复发送，避免两条流交错写同一个气泡
      const input=root.querySelector('#chat-input');
      const rawContent=input.value.trim();
      const attIds=enh.getPendingIds();
      const attMetas=enh.getPendingMetas();
      if(!rawContent && !attIds.length) return;
      const content=rawContent || ('请查看并分析附件：'+attMetas.slice(0,3).map(a=>a.name).join('、'));
      // v3.49 问题1：本会话已有进行中的流（可能由别的页签发起）→ 不重复发起
      if(sid&&_runs.get(sid)?.status==='running'){ toast('本轮仍在执行中，请稍候','warn'); return; }
      const sel=root.querySelector('#agent-select');
      const agent=sel.value;
      /* v3.22 #68：注册表智能体传 agent_id（后端查人设+裁剪挂载+绑定模型）；
         旧拓扑名的 value 就是名字，只传 agent，后端解析不到 → 原行为。
         气泡署名用下拉里的中文名而不是 ag-xxxx 这种 id。 */
      const regHit=agentReg.find(a=>a.agent_id===agent);
      const agent_id=regHit?agent:undefined;
      const agentName=regHit?regHit.name:agent;
      const model_id=root.querySelector('#model-select').value||undefined;
      /* v3.27 P1：本轮路线判定（下拉钉死优先，否则按问题自动判断） */
      const routeMode=root.querySelector('#route-select')?.value||'auto';
      const decision=pickRoute(content,toolNames,routeMode);
      const sandbox=!!root.querySelector('#sandbox-toggle')?.checked;
      const enable_thinking=!!root.querySelector('#thinking-toggle')?.checked;
      const require_write_approval=!!root.querySelector('#approval-toggle')?.checked;
      setSendBusy();
      let session=sid;
      try{
        if(!session){ const d=await post('/chat/sessions',{title:content.slice(0,20),agent}); session=d.session_id; sid=session; state.chatSid=session; uiMem.lastSid=session;
          history.replaceState(null,'','#/chat?session='+encodeURIComponent(session));
          // 新建会话立刻进侧栏并置顶（原来要等下一次整页渲染才出现，看着像「最新会话不在最上面」）
          sessions.items.unshift({session_id:session,title:content.slice(0,20),status:'running',updated_at:new Date().toISOString()});
          resetPager('sess'); renderSessList(); }
        input.value='';
        input.style.height='auto';
        enh.clearPending();
        box.querySelector('.pf-empty')?.remove();
        box.querySelector('.chat-welcome')?.remove();
        box.insertAdjacentHTML('beforeend',msgHTML({role:'user',content,meta:attMetas.length?{attachments:attMetas}:{}}));
        enh.refreshTurnRail();
        scroll(true);
        hideRouteHint();
        // v3.27 P1：智能体路线走独立分支，下面的 RAG 逻辑完全不受影响
        if(decision.route==='agent'){
          await sendAgent(content,{session,agent_id,agentName,model_id,sandbox,enable_thinking,attachments:attIds,require_write_approval});
          return;
        }
        // v3.49 问题1：RAG 流式也登记到 _runs，切走再切回可重挂（createView 统一渲染）
        const run=startRun(session,'rag',agentName,false);
        run.question=content;
        const v=createView(run,box,scroll,(r)=>{ setSendIdle(); finishRun(r); enh.refreshContextUsage(); enh.refreshTurnRail(); });
        _attached.push(v);
        // 流中断 / 兜底请求失败也必须 endRun（对齐 sendAgent 的写法）：
        // 否则 run 以 running 永留 _runs，永久拦截本会话新发送，切回时按钮卡在「生成中」。
        try{
        let r;
        try{ r=await fetch(API+'/chat/sessions/'+encodeURIComponent(session)+'/messages/stream',
            {method:'POST',headers:{'Content-Type':'application/json'},credentials:'same-origin',
             signal:run.ctrl.signal,
             body:JSON.stringify({content,agent,agent_id,model_id,enable_thinking,attachments:attIds})}); }
        catch(netErr){ if(run.aborted || netErr?.name==='AbortError') throw netErr; r=null; }
        if(!r||!r.ok||!r.body){
          // 兜底：退回非流式（老端点一行没改，随时可用）
          run.stage='流式不可用，改用整段返回…'; _notify(run);
          const d=await post('/chat/sessions/'+encodeURIComponent(session)+'/messages',{content,agent,agent_id,model_id,enable_thinking,attachments:attIds});
          run.final=d; run.acc=d.message?.content||'';
        }else{
          const reader=r.body.getReader(), dec=new TextDecoder(); let buf='';
          let got=false;
          for(;;){
            const {done,value}=await reader.read(); if(done) break;
            buf+=dec.decode(value,{stream:true});
            const lines=buf.split('\n'); buf=lines.pop();
            for(const ln of lines){
              if(!ln.trim()) continue;
              let d; try{ d=JSON.parse(ln); }catch{ continue; }
              if(d.step==='context'){
                got=true;
                const bits=[];
                if(d.history_turns) bits.push('历史 '+d.history_turns+' 轮');
                if((d.session_memories||[]).length) bits.push('会话记忆：'+d.session_memories.map(m=>m.title).join('、'));
                if(d.rag_decision==='skip') bits.push('知识检索：跳过（'+(d.rag_reason||'')+'）');
                else if((d.sources||[]).length) bits.push('知识库 '+(d.sources||[]).length+' 条'+(d.rag_reason?'（'+d.rag_reason+'）':''));
                else if(d.rag_decision==='fts_probe') bits.push('知识试探：无命中');
                if(d.rag_filtered) bits.push('过滤低相关 '+d.rag_filtered+' 条');
                if(d.memory_count) bits.push('全局记忆 '+d.memory_count+' 条');
                if(d.tool_total) bits.push('可用工具 '+d.tool_total+' 个');
                if((d.skills||[]).length) bits.push('Skill：'+d.skills.join('/'));
                run.sense={
                  skills:d.skills||[],
                  kb:(d.sources||[]).length,
                  mem:(d.memory_count||0)+((d.session_memories||[]).length),
                  tools:d.tool_total||0,
                  toolsLabel:'可用工具',
                };
                run.stage=bits.length?('已取到 '+bits.join(' · ')+'，正在组织回答…'):'未命中知识库，正在直接作答…';
                // v3.26：更新上下文状态徽标
                const badge=root.querySelector('#ctx-badge');
                if(badge&&d.history_turns!=null){
                  const compressed=d.history_turns>12;
                  badge.textContent=compressed?'已压缩 · 摘要+6轮':(d.history_turns?Math.floor(d.history_turns/2)+'轮对话':'新会话');
                  badge.classList.toggle('compressed',compressed);
                }
                _notify(run);
              }else if(d.step==='reasoning'){
                got=true;
                if(!run.reasoningStart) run.reasoningStart=Date.now();
                run.reasoning+=d.text||'';
                _notify(run);
              }else if(d.step==='delta'){
                /* v3.22 #64：流式期间也按 Markdown 渲染（createView.sync 里 mdToHtml(acc)），
                   边生成边看到正规排版；mdToHtml 对未闭合语法本身容错。 */
                got=true;
                if(run.reasoningStart && !run.reasoningMs) run.reasoningMs=Date.now()-run.reasoningStart;
                run.acc+=d.text; _notify(run);
              }else if(d.step==='done'||d.step==='error'){
                run.final=d; if(d.step==='error') run.errText=d.error||'生成失败';
              }
            }
          }
          if(!got&&!run.final) run.errText='流式通道无响应';
        }
        }catch(streamErr){
          if(!run.aborted && streamErr?.name!=='AbortError') run.errText=streamErr.message||'生成失败';
        }finally{
          endRun(run);
        }
      }catch(e){
        box.insertAdjacentHTML('beforeend',`<div class="pf-msg assistant"><div class="who">错误</div><div class="body">${esc(e.message)}</div></div>`); scroll();
      }finally{
        setSendIdle();
      }
    };
    // v3.49 问题1 + v3.53 断点续接 + 切回宽限期兜底：
    // ① 同页签内切回进行中会话：优先重挂本地 _runs 缓冲；
    // ② 切回瞬间该轮刚刚完成（落库消息尚未出现在本轮 GET /messages 中）：从 20s 宽限缓存即时回放，绝不空白；
    // ③ 刷新页面 / 从副驾驶跳入 / 跨标签页：后端状态为 running 但本地 _runs 为空 → 自动订阅 /agent/stream/{sid} 续接实时进度！
    if(sid){
      const liveRun=_runs.get(sid);
      const curSess=sessions.items.find(x=>x.session_id===sid);
      const ensureQuestionVisible=(run)=>{
        if(!run?.question) return;
        const lastMsg=msgs[msgs.length-1];
        const alreadyUser=!!(lastMsg && lastMsg.role==='user' && lastMsg.content===run.question);
        const alreadyReply=!!(run.final?.message?.message_id && msgs.some(m=>m.message_id===run.final.message.message_id));
        if(!alreadyUser && !alreadyReply){
          box.querySelector('.pf-empty')?.remove();
        box.querySelector('.chat-welcome')?.remove();
          box.insertAdjacentHTML('beforeend',msgHTML({role:'user',content:run.question}));
        }
      };
      if(liveRun&&liveRun.status==='running'){
        ensureQuestionVisible(liveRun);
        const v=createView(liveRun,box,scroll,(r)=>{ setSendIdle(); finishRun(r); refreshSessStatus(); });
        _attached.push(v); setSendBusy();
      }else if(liveRun&&liveRun.status==='done'){
        const finalMid=liveRun.final?.message?.message_id;
        const inMsgs=finalMid
          ? msgs.some(m=>m.message_id===finalMid)
          : (msgs.length>(liveRun.baseMsgCount||0) && msgs[msgs.length-1]?.role==='assistant');
        const hasLocal=!!(liveRun.acc||liveRun.reasoning||liveRun.events.length||liveRun.final?.message||liveRun.errText);
        if(!inMsgs && hasLocal){
          ensureQuestionVisible(liveRun);
          const v=createView(liveRun,box,scroll,(r)=>{ finishRun(r); refreshSessStatus(); });
          _attached.push(v);
          get('/chat/sessions/'+encodeURIComponent(sid)+'/messages').then(d=>{
            if(state.chatSid!==sid) return;
            if(d?.items?.length>msgs.length) msgs=d.items;
          }).catch(()=>{});
        }
      }else if(curSess&&curSess.status==='running'){
        attachBackendRun(sid, curSess);
      }
    }
    // 初始化右侧栏「本轮能力激活」为最近一条助手回复的能力明细
    const lastAssist=[...msgs].reverse().find(m=>m.role!=='user'&&m.meta);
    renderSidebarSense(root.querySelector('#ctx-sense-list'), lastAssist?metaToSense(lastAssist.meta):null);
    root.querySelector('#chat-send').onclick=send;
    // Enter 直接发送；Shift+Enter 换行；输入法组合中的 Enter（选字）不触发。
    root.querySelector('#chat-input').onkeydown=e=>{
      if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();send();}
    };
    /* 文内 [n]/(Mn) 证据溯源抽屉 + 回答底部上下文行动芯片（事件委托，覆盖历史消息与新回答） */
    const openCitationDrawer=(msg, kind, idx)=>{
      const meta=msg?.meta||{};
      if(kind==='kb'){
        const s=(meta.sources||[])[idx];
        if(!s){ toast('未找到该知识库依据','warn'); return; }
        drawer({
          title:`知识库依据 [${idx+1}]`,
          sub:`${s.library_name||s.library_id||'知识库'}${s.domain?' · '+s.domain:''} · 相似度 ${s.score}`,
          body:`<div class="cite-drawer-card">
            <div class="pf-mini">来源库：<b>${esc(s.library_name||s.library_id||'—')}</b>${s.domain?` · 领域：<b>${esc(s.domain)}</b>`:''}</div>
            <div class="cite-drawer-text">${esc(s.text||s.summary||'（无原文片段）')}</div>
          </div>`,
          footer:`<a class="btn tiny primary" href="#/knowledge">前往 05 知识库</a>`,
        });
      }else{
        const s=(meta.memory_sources||[])[idx];
        if(!s){ toast('未找到该记忆依据','warn'); return; }
        drawer({
          title:`记忆依据 (M${idx+1})`,
          sub:`${s.kind==='param'?'参数记忆':'经验记忆'} · ${s.scope||'全平台'}`,
          body:`<div class="cite-drawer-card">
            <h4 style="margin:0 0 8px">${esc(s.title||'—')}</h4>
            <div class="cite-drawer-text">${esc(s.text||s.summary||'（无详细内容）')}</div>
          </div>`,
          footer:`<a class="btn tiny primary" href="#/memory">前往 06 记忆中心</a>`,
        });
      }
    };
    box.addEventListener('click', (e)=>{
      const senseEv=e.target.closest('[data-sense-ev]');
      if(senseEv){ root.querySelector('#ev-open')?.click(); return; }
      const kbBtn=e.target.closest('[data-cite-kb]');
      const memBtn=e.target.closest('[data-cite-mem]');
      const actBtn=e.target.closest('[data-chat-act]');
      if(kbBtn || memBtn){
        const msgEl=(kbBtn||memBtn).closest('.pf-msg');
        const mid=msgEl?.dataset?.mid;
        const msg=(mid && msgs.find(x=>x.message_id===mid)) || lastEvidence();
        openCitationDrawer(msg, kbBtn?'kb':'mem', Number((kbBtn||memBtn).dataset[kbBtn?'citeKb':'citeMem']));
        return;
      }
      if(actBtn){
        const k=actBtn.dataset.chatAct;
        if(k==='mesh'){ go('mesh',{tab:'status'}); }
        else if(k==='defect'){ go('defect',{tab:'ident'}); }
        else if(k==='evidence'){ root.querySelector('#ev-open')?.click(); }
        else if(k==='followup'){
          const inp=root.querySelector('#chat-input');
          if(inp){ inp.value=actBtn.dataset.prompt||'请展开说明执行步骤与关键参数'; inp.focus(); send(); }
        }
      }
    });
    /* 工作台指挥栏 / 副驾驶交接过来的预填指令 */
    const prefill=pageState('chat-prefill',{text:''});
    if(prefill && prefill.text){
      const text=prefill.text, route=prefill.route, autoSend=!!prefill.autoSend;
      prefill.text=''; prefill.autoSend=false;
      const inp=root.querySelector('#chat-input');
      const rs=root.querySelector('#route-select');
      if(rs && route) rs.value=route;
      if(inp){ inp.value=text; showRouteHint(); }
      if(autoSend) setTimeout(()=>{ if(!sending) send(); }, 80);
    }
    /* v3.19 侧栏长文本弹窗：检索证据 / 沉淀规则 / 沉淀去向 */
    const lastEvidence=()=>[...msgs].reverse().find(m=>m.role!=='user'&&m.meta&&((m.meta.sources&&m.meta.sources.length)||(m.meta.memory_sources&&m.meta.memory_sources.length)));
    root.querySelector('#ev-open')?.addEventListener('click',()=>{
      const a=lastEvidence();
      if(!a){ toast('暂无检索证据','warn'); return; }
      const kb=(a.meta.sources||[]).map((s,i)=>`<div class="pf-src" style="margin-top:6px">[${i+1}] <b>${esc(s.library_name||s.library_id)}</b>${s.domain?' · '+esc(s.domain):''} · 相似 ${s.score}<div class="pf-mini" style="margin-top:3px">${esc((s.text||'').slice(0,300))}</div></div>`).join('');
      const mem=(a.meta.memory_sources||[]).map((s,i)=>`<div class="pf-src" style="margin-top:6px">(M${i+1}) 记忆·${s.kind==='param'?'参数':'经验'} <b>${esc(s.title)}</b>（${esc(s.scope||'')}）<div class="pf-mini" style="margin-top:3px">${esc((s.text||'').slice(0,300))}</div></div>`).join('');
      const m=modal(`<h3>本轮检索证据</h3><div class="pf-mini" style="margin-bottom:8px">知识库 ${(a.meta.sources||[]).length} 条 · 记忆 ${(a.meta.memory_sources||[]).length} 条（回答中 [n]/(Mn) 即引用此处）</div>
        <div style="max-height:56vh;overflow:auto">${kb||'<div class="pf-mini">无知识库命中</div>'}${mem||''}</div>
        <div class="pf-actions" style="justify-content:flex-end;margin-top:10px"><button class="btn" data-x>关闭</button></div>`,{wide:true});
      m.el.querySelector('[data-x]').onclick=m.close;
    });
    root.querySelector('#rule-open')?.addEventListener('click',()=>{
      const m=modal(`<h3>对话沉淀规则</h3>
        <div class="pf-kv" style="margin-top:10px;grid-template-columns:1fr">
          <div><b>先判值不值</b>：只有新的可复用结论（新参数/新教训/新约定）才沉淀，普通问答与复述不沉淀</div>
          <div><b>知识库</b>：可泛化、脱离本次对话仍成立的客观领域知识</div>
          <div><b>记忆</b>：绑定特定用户/项目/会话的偏好与结论</div>
          <div><b>模糊难判</b>：默认进入待审批，由人裁决</div>
          <div><b>提示卡</b>：5 秒后自动转待审，无倒计时，无需手动操作</div></div>
        <div class="pf-actions" style="justify-content:flex-end;margin-top:12px"><button class="btn" data-x>关闭</button></div>`);
      m.el.querySelector('[data-x]').onclick=m.close;
    });
    root.querySelector('#dest-open')?.addEventListener('click',()=>{
      const m=modal(`<h3>沉淀去向</h3>
        <div class="pf-sub" style="margin-top:8px">知识类 → 05 知识库待审卡片；经验类 → 06 记忆待审。判定理由随卡片保留，可在模块内编辑、驳回或改投（知识↔记忆互转）。</div>
        <div class="pf-actions" style="margin-top:12px"><a class="btn tiny primary" href="#/knowledge?tab=pending">知识库待审</a><a class="btn tiny" href="#/memory?tab=pending">记忆待审</a><button class="btn tiny" data-x>关闭</button></div>`);
      m.el.querySelector('[data-x]').onclick=m.close;
    });
    root.querySelectorAll('[data-agent]').forEach(el=>el.onclick=async()=>{
      try{ const d=await get('/agents/'+el.dataset.agent); root.querySelector('#agent-detail').innerHTML=`<h3>${esc(d.name)} <span class="pf-pill">${esc(d.badge)}</span></h3><div class="pf-kv" style="margin-top:8px"><b>架构归属</b><span>${esc(d.arch)}</span><b>输入</b><span>${esc(d.inputs)}</span><b>输出</b><span>${esc(d.outputs)}</span><b>目录权限</b><span>${esc(d.dirs)}</span><b>关键规则</b><span>${esc(d.note)}</span></div>`; }
      catch(e){ toast(esc(e.message),'err'); }
    });
    const flowStages=(detail?.stages||[]);
    const flowState=root.querySelector('#flow-state'), seek=root.querySelector('#flow-seek'), preview=root.querySelector('#flow-preview');
    let flowTimer=null;
    // 回放定时器注册页面清理：原来切页后 700ms 间隔继续向已卸载的预览节点写内容
    onCleanup(()=>{ if(flowTimer){ clearInterval(flowTimer); flowTimer=null; } });
    const flowRender=(i)=>{ const s=flowStages[i-1]; if(!s){preview.textContent='尚未开始';return} preview.innerHTML=`<b>#${s.seq} ${esc(s.name)}</b> · ${esc(s.status)} · ${s.duration_ms||0}ms<div class="pf-mini">${esc(s.summary||'')}</div>`; };
    root.querySelector('#flow-live')?.addEventListener('click',()=>{ if(flowTimer){clearInterval(flowTimer);flowTimer=null} if(seek)seek.value=flowStages.length; flowState.textContent=`直播 · ${flowStages.length} / ${flowStages.length}`; flowRender(flowStages.length); toast('已切到直播（当前任务最新阶段）',''); });
    root.querySelector('#flow-play')?.addEventListener('click',()=>{ if(flowTimer)clearInterval(flowTimer); let i=0; if(seek)seek.value=0; flowState.textContent=`回放 0 / ${flowStages.length}`; preview.textContent='回放开始…'; flowTimer=setInterval(()=>{ i++; if(i>flowStages.length){clearInterval(flowTimer);flowTimer=null;return} if(seek)seek.value=i; flowState.textContent=`回放 ${i} / ${flowStages.length}`; flowRender(i); },700); });
    seek?.addEventListener('input',()=>{ if(flowTimer){clearInterval(flowTimer);flowTimer=null} flowState.textContent=`回放 ${seek.value} / ${flowStages.length}`; flowRender(+seek.value); });
    root.querySelector('#flow-fail')?.addEventListener('click',()=>{ if(flowTimer){clearInterval(flowTimer);flowTimer=null} flowState.textContent='失败剧本 · 已转人工'; preview.innerHTML='<span class="pf-pill bad">失败剧本</span> 已停止自动推进，转人工处理；可到工作台查看待办或到 02A 检查几何。'; });
    root.querySelector('#flow-group')?.addEventListener('click',()=>{ const m=modal(`<h3>用当前编组发起任务</h3><div class="pf-sub">编组：OrchestratorAgent → CAD/Watertight/Segment/Surface/Aniso/Quality。演示口径只生成编排确认单，不直接入队。</div><div class="pf-actions"><a class="btn tiny primary" href="#/mesh">去 02 新建任务</a><button class="btn tiny" data-x>关闭</button></div>`); m.el.querySelector('[data-x]').onclick=m.close; });
  }};
}
