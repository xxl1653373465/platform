/* ============================================================
   全局 AI 副驾驶侧滑抽屉（Ctrl+K / 顶栏 ✦ AI 副驾驶呼出）
   ------------------------------------------------------------
   不依赖任何页面模块，只依赖 core.js 与 ui.js；自动感知当前路由、
   任务、服务状态并附带上下文，支持流式思考链、实时工具步骤胶囊、
   随时中止与一键交接到 03 完整智能问答页。
   ============================================================ */
import { API, esc, get, post, state, pages, currentRoute, onEvent, go, toast } from './core.js';
import { mdToHtml } from './ui.js';

let _host = null;
let _open = false;
let _sid = null;
let _ctrl = null;
let _running = false;
const _history = []; // [{role, text, reasoning, steps:[]}]

const PAGE_SUGGESTIONS = {
  workbench: [
    '帮我总结当前平台运行态势、服务状态和待优先处理的任务',
    '做导弹 Ma6 网格生成，Ma 6.0、攻角 0°，加密一档',
    '列出当前所有待审批的知识与记忆要点',
  ],
  defect: [
    '分析当前 02A 脏几何常见自由边/孔洞的推荐修复策略',
    '水密自由边不为 0 时，公差递增和人工缝合该如何配合？',
    '对照知识库说明 11 类几何缺陷的判据与处理优先级',
  ],
  mesh: [
    '诊断当前网格任务的 8 阶段进度、质量闸门与调参建议',
    '导弹 Ma6 表面网格最小角偏低时应该怎么调整参数？',
    '各向异性网格为什么必须先弹身后弹翼？给推荐首层 y+ 基线',
  ],
  knowledge: [
    '汇总知识库里与导弹网格相关的核心参数基线与质量闸门',
    '有哪些历史失败教训需要在做高马赫数网格前规避？',
    '对比当前知识库各维度的沉淀覆盖情况，指出薄弱项',
  ],
  memory: [
    '召回我最近沉淀的参数记忆与成功经验',
    '汇总记忆台账里的最优网格参数配置',
    '哪些待审记忆值得优先批准入库？',
  ],
  tools: [
    '盘点当前可用的 GridStar MCP 工具与已注册 Skill',
    '解释如何通过 load_tools 按需加载未展示的远程工具',
    '当前注册表里有哪些专业智能体及其职责边界？',
  ],
};

function detectContext() {
  const { page, q } = currentRoute();
  const meta = pages.find(x => x.id === page) || { no: '00', name: '平台导航' };
  const activeTask = (q.task && state.tasks.find(t => t.task_id === q.task))
    || state.tasks.find(t => t.status === 'running')
    || state.tasks[0];
  const conn = state.services.filter(s => s.status === 'connected').length;
  const total = state.services.filter(s => s.integrated).length;
  const bits = [`页面：${meta.no} ${meta.name}`];
  if (q.tab) bits.push(`页签：${q.tab}`);
  if (activeTask) bits.push(`关联任务：${activeTask.task_id}（${activeTask.title || ''}，${activeTask.status}）`);
  bits.push(`服务在线：${conn}/${total}`);
  return {
    page, meta, activeTask,
    label: `${meta.no} ${meta.name}` + (activeTask ? ` · ${activeTask.task_id}` : ''),
    contextPrefix: `[当前前端上下文：${bits.join('；')}]\n`,
    suggestions: PAGE_SUGGESTIONS[page] || PAGE_SUGGESTIONS.workbench,
  };
}

function ensureHost() {
  if (_host && _host.isConnected) return _host;
  _host = document.createElement('div');
  _host.id = 'copilot-root';
  _host.className = 'cp-wrap';
  _host.hidden = true;
  _host.innerHTML = `
    <div class="cp-backdrop" data-cp-close></div>
    <aside class="cp-panel" role="dialog" aria-label="AI 副驾驶">
      <div class="cp-head">
        <div class="cp-brand">
          <span class="cp-spark">✦</span>
          <div>
            <div class="cp-title">AI 副驾驶</div>
            <div class="cp-ctx" id="cp-ctx">正在感知页面上下文…</div>
          </div>
        </div>
        <div class="cp-head-act">
          <button type="button" class="btn tiny ghost" id="cp-full" title="在 03 智能问答页打开完整执行管道">完整页 ↗</button>
          <button type="button" class="btn tiny ghost" id="cp-clear" title="清空当前副驾驶会话">新对话</button>
          <button type="button" class="btn tiny" data-cp-close>✕</button>
        </div>
      </div>
      <div class="cp-body" id="cp-body"></div>
      <div class="cp-suggest" id="cp-suggest"></div>
      <div class="cp-foot">
        <div class="cp-input-row">
          <textarea class="pf-textarea" id="cp-input" rows="2" placeholder="随时提问或下达执行指令（Enter 发送，Esc 关闭）"></textarea>
          <button type="button" class="btn danger small" id="cp-stop" hidden>■ 停止</button>
          <button type="button" class="btn primary small" id="cp-send">发送</button>
        </div>
        <div class="cp-foot-meta">
          <label class="cp-chk"><input type="checkbox" id="cp-ctx-on" checked><span>附带当前页上下文</span></label>
          <label class="cp-chk"><input type="checkbox" id="cp-sandbox"><span>沙箱模式</span></label>
          <span class="cp-kbd">Ctrl+K 呼出</span>
        </div>
      </div>
    </aside>`;
  document.body.appendChild(_host);

  _host.querySelectorAll('[data-cp-close]').forEach(el => el.addEventListener('click', closeCopilot));
  _host.querySelector('#cp-send').addEventListener('click', sendFromInput);
  _host.querySelector('#cp-stop').addEventListener('click', stopRun);
  _host.querySelector('#cp-clear').addEventListener('click', () => {
    stopRun();
    _sid = null;
    _history.length = 0;
    renderMessages();
    refreshContext();
  });
  _host.querySelector('#cp-full').addEventListener('click', () => {
    const targetSid = _sid;
    closeCopilot();
    go('chat', targetSid ? { session: targetSid } : {});
  });
  _host.querySelector('#cp-input').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      sendFromInput();
    } else if (e.key === 'Escape') {
      closeCopilot();
    }
  });
  _host.querySelector('#cp-suggest').addEventListener('click', (e) => {
    const b = e.target.closest('[data-cp-q]');
    if (!b) return;
    _host.querySelector('#cp-input').value = b.dataset.cpQ;
    sendFromInput();
  });
  return _host;
}

function refreshContext() {
  if (!_host) return;
  const ctx = detectContext();
  const ctxEl = _host.querySelector('#cp-ctx');
  if (ctxEl) ctxEl.textContent = ctx.label;
  const sugEl = _host.querySelector('#cp-suggest');
  if (sugEl) {
    sugEl.hidden = _history.length > 0;
    sugEl.innerHTML = `<div class="cp-sug-lb">针对「${esc(ctx.meta.name)}」的快捷建议</div>` +
      ctx.suggestions.map(s => `<button type="button" class="cp-sug-btn" data-cp-q="${esc(s)}">${esc(s)}</button>`).join('');
  }
}

function renderMessages() {
  if (!_host) return;
  const body = _host.querySelector('#cp-body');
  if (!_history.length) {
    body.innerHTML = `<div class="cp-welcome">
      <div class="cp-w-ic">✦</div>
      <h4>全局智能副驾驶已就绪</h4>
      <p>无需切换页面，直接结合当前业务上下文诊断问题、检索知识库/记忆或调度工具执行。</p>
    </div>`;
    return;
  }
  body.innerHTML = _history.map(m => {
    if (m.role === 'user') {
      return `<div class="cp-msg user"><div class="cp-bubble">${esc(m.text)}</div></div>`;
    }
    const reasonHtml = m.reasoning
      ? `<details class="pf-reason"${m.streaming && !m.text ? ' open' : ''}>
           <summary><span class="rs-dot"></span><span class="rs-title">${m.streaming && !m.text ? '深度思考中…' : '深度思考过程（点击展开）'}</span></summary>
           <div class="rs-body">${esc(m.reasoning)}</div>
         </details>` : '';
    const stepsHtml = (m.steps && m.steps.length)
      ? `<div class="cp-steps">${m.steps.map(s =>
          `<span class="cp-step ${s.state}"><i class="dot ${s.state === 'done' ? 'ok' : s.state === 'fail' ? 'bad' : 'live'}"></i>${esc(s.label)}${s.ms != null ? ` <em>${s.ms}ms</em>` : ''}</span>`
        ).join('')}</div>` : '';
    const bodyHtml = m.text
      ? `<div class="cp-bubble md">${mdToHtml(m.text)}</div>`
      : `<div class="cp-bubble"><div class="pf-thinking"><span class="spin"></span><span class="dots"><i></i><i></i><i></i></span><span class="stage">${esc(m.stage || '正在分析上下文与调度能力…')}</span></div></div>`;
    return `<div class="cp-msg assistant">${reasonHtml}${stepsHtml}${bodyHtml}</div>`;
  }).join('');
  body.scrollTop = body.scrollHeight;
}

function setBusy(busy) {
  _running = busy;
  if (!_host) return;
  const send = _host.querySelector('#cp-send');
  const stop = _host.querySelector('#cp-stop');
  if (send) { send.disabled = busy; send.textContent = busy ? '执行中' : '发送'; }
  if (stop) stop.hidden = !busy;
}

async function stopRun() {
  if (_ctrl) { try { _ctrl.abort(); } catch {} _ctrl = null; }
  if (_running && _sid) {
    try { await post('/agent/cancel/' + encodeURIComponent(_sid), {}); } catch {}
  }
  setBusy(false);
}

async function sendFromInput() {
  if (_running) return;
  const inp = _host.querySelector('#cp-input');
  const raw = (inp.value || '').trim();
  if (!raw) return;
  inp.value = '';
  const attachCtx = !!_host.querySelector('#cp-ctx-on')?.checked;
  const sandbox = !!_host.querySelector('#cp-sandbox')?.checked;
  const ctx = detectContext();
  const payloadMsg = attachCtx ? (ctx.contextPrefix + raw) : raw;

  _history.push({ role: 'user', text: raw });
  const reply = { role: 'assistant', text: '', reasoning: '', steps: [], stage: '正在准备智能体与知识上下文…', streaming: true };
  _history.push(reply);
  refreshContext();
  renderMessages();
  setBusy(true);

  const ctrl = new AbortController();
  _ctrl = ctrl;
  try {
    if (!_sid) {
      const s = await post('/chat/sessions', { title: '副驾驶 · ' + raw.slice(0, 14) });
      _sid = s.session_id;
    }
    const r = await fetch(API + '/agent/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      credentials: 'same-origin',
      signal: ctrl.signal,
      body: JSON.stringify({ session_id: _sid, message: payloadMsg, sandbox }),
    });
    if (!r.ok || !r.body) throw new Error('智能体通道暂不可用（HTTP ' + r.status + '）');
    const reader = r.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const frames = buf.split('\n\n');
      buf = frames.pop();
      for (const fr of frames) {
        const line = fr.split('\n').find(l => l.startsWith('data:'));
        if (!line) continue;
        let ev;
        try { ev = JSON.parse(line.slice(5).trim()); } catch { continue; }
        if (ev.type === 'reasoning_chunk') {
          reply.reasoning += (ev.delta || ev.text || '');
        } else if (ev.type === 'text_chunk') {
          reply.text += (ev.delta || '');
        } else if (ev.type === 'knowledge') {
          reply.steps.push({ id: 'kn-' + reply.steps.length, label: '知识检索', state: 'done', ms: null });
        } else if (ev.type === 'tool_call') {
          reply.steps.push({ id: ev.id, label: String(ev.name || '').replace(/^(mcp__|gridstar__)/, ''), state: 'active', ms: null });
          reply.stage = '正在执行：' + (ev.name || '');
        } else if (ev.type === 'tool_result') {
          const hit = reply.steps.find(x => x.id === ev.id);
          const okv = (ev.verdict || 'success') === 'success' && !ev.error;
          if (hit) { hit.state = okv ? 'done' : 'fail'; hit.ms = ev.duration_ms; }
        } else if (ev.type === 'error') {
          reply.text += (reply.text ? '\n\n' : '') + '⚠ ' + (ev.message || '执行出错');
        }
        renderMessages();
      }
    }
    if (!reply.text) reply.text = '本轮已完成执行，可点击右上角「完整页 ↗」查看详细执行管道。';
  } catch (e) {
    if (e?.name === 'AbortError') {
      if (!reply.text) reply.text = '已手动停止本轮生成。';
    } else {
      reply.text = '⚠ 调用失败：' + (e?.message || '未知错误');
      toast(e?.message || '副驾驶调用失败', 'err');
    }
  } finally {
    reply.streaming = false;
    _ctrl = null;
    setBusy(false);
    renderMessages();
  }
}

export function openCopilot(prefill = '') {
  const h = ensureHost();
  _open = true;
  h.hidden = false;
  requestAnimationFrame(() => h.classList.add('open'));
  refreshContext();
  renderMessages();
  const inp = h.querySelector('#cp-input');
  if (prefill && inp) inp.value = prefill;
  if (inp) inp.focus();
}

export function closeCopilot() {
  if (!_host) return;
  _open = false;
  _host.classList.remove('open');
  setTimeout(() => { if (!_open && _host) _host.hidden = true; }, 200);
}

export function toggleCopilot() {
  _open ? closeCopilot() : openCopilot();
}

export function initCopilot() {
  onEvent('cfd-copilot-open', (detail) => {
    if (detail && detail.prefill) openCopilot(detail.prefill);
    else toggleCopilot();
  });
  window.addEventListener('hashchange', () => { if (_open) refreshContext(); });
  window.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      toggleCopilot();
    } else if (e.key === 'Escape' && _open) {
      closeCopilot();
    }
  });
}
