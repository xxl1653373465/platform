/* ============================================================
   03 智能问答 · 交互增强套件（自 GridStarAgent 合并重构为独立 ESM）
   ------------------------------------------------------------
   1. 多模态附件（拖拽/点选上传图片+文档、待发预览条、气泡缩略图、「图片只活一轮」）；
   2. 实时上下文窗口环形进度表（Context Ring + 悬停明细卡片）；
   3. 对话轮次导航轨（Turn Rail：超过 2 轮自动浮现，悬停看提问摘要，点击平滑定位）；
   4. 写操作工具执行前参数审批浮层卡（按 JSON Schema 动态生成可编辑表单 + 默认参数记忆）。
   ============================================================ */
import { API, esc, get, post, toast, onCleanup } from './core.js';

function fmtBytes(n) {
  const b = Number(n || 0);
  if (b < 1024) return b + ' B';
  if (b < 1024 * 1024) return (b / 1024).toFixed(1) + ' KB';
  return (b / (1024 * 1024)).toFixed(1) + ' MB';
}

function fmtTokens(n) {
  const v = Number(n || 0);
  if (v >= 1000) return (v / 1000).toFixed(1) + 'k';
  return String(v);
}

/** 渲染用户气泡内的已发附件缩略图与文档芯片 */
export function msgAttachmentsHTML(atts) {
  if (!Array.isArray(atts) || !atts.length) return '';
  return `<div class="chat-msg-atts">${atts.map(a => {
    if (a.kind === 'image' && a.preview_url) {
      return `<a class="chat-att-thumb" href="${esc(a.preview_url)}" target="_blank" rel="noopener" title="${esc(a.name)}（仅首轮送入视觉上下文）">
        <img src="${esc(a.preview_url)}" alt="${esc(a.name)}" loading="lazy">
        <span>${esc(a.name)}</span>
      </a>`;
    }
    return `<span class="chat-att-chip" title="${esc(a.name)} (${fmtBytes(a.size)})">📄 <b>${esc(a.name)}</b> <i>${fmtBytes(a.size)}</i></span>`;
  }).join('')}</div>`;
}

export function mountChatEnhancements({ root, box, getSid, getModelId }) {
  const pendingAtts = [];
  const approvalQueue = [];
  let activeApproval = null;

  const attachBar = root.querySelector('#chat-attach-bar');
  const attachBtn = root.querySelector('#chat-attach-btn');
  const fileInput = root.querySelector('#chat-file-input');
  const dropMask = root.querySelector('#chat-drop-mask');
  const ringWrap = root.querySelector('#ctx-ring-wrap');
  const turnRail = root.querySelector('#chat-turn-rail');
  const approvalHost = root.querySelector('#chat-approval-host');
  const chatInput = root.querySelector('#chat-input');

  /* ---------------- 1. 多模态附件上传与预览条 ---------------- */
  function renderPendingAtts() {
    if (!attachBar) return;
    if (!pendingAtts.length) {
      attachBar.hidden = true;
      attachBar.innerHTML = '';
      return;
    }
    attachBar.hidden = false;
    attachBar.innerHTML = pendingAtts.map((a, idx) => {
      const thumb = a.kind === 'image' && a.preview_url
        ? `<img src="${esc(a.preview_url)}" alt="">`
        : `<span class="att-ic">📄</span>`;
      return `<div class="pending-att-pill" title="${esc(a.name)} · 约 ${fmtTokens(a.est_tokens)} tokens">
        ${thumb}
        <span class="att-nm">${esc(a.name)}</span>
        <span class="att-sz">${fmtBytes(a.size)}</span>
        <button type="button" class="att-rm" data-att-rm="${idx}" aria-label="移除附件">×</button>
      </div>`;
    }).join('');
    attachBar.querySelectorAll('[data-att-rm]').forEach(btn => {
      btn.onclick = () => {
        pendingAtts.splice(+btn.dataset.attRm, 1);
        renderPendingAtts();
        refreshContextUsage();
      };
    });
  }

  async function uploadFiles(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    if (pendingAtts.length + files.length > 6) {
      toast('单轮最多添加 6 个附件', 'warn');
      return;
    }
    const fd = new FormData();
    files.forEach(f => fd.append('files', f));
    if (attachBtn) attachBtn.disabled = true;
    try {
      const r = await fetch(API + '/chat/attachments', {
        method: 'POST',
        credentials: 'same-origin',
        body: fd,
      });
      const body = await r.json().catch(() => ({}));
      if (!r.ok) {
        const msg = body?.error?.message || body?.detail || `上传失败 HTTP ${r.status}`;
        throw new Error(msg);
      }
      (body.items || []).forEach(item => pendingAtts.push(item));
      renderPendingAtts();
      refreshContextUsage();
      toast(`已添加 ${(body.items || []).length} 个附件`, 'ok');
    } catch (e) {
      toast(esc(e.message || '附件上传失败'), 'err');
    } finally {
      if (attachBtn) attachBtn.disabled = false;
      if (fileInput) fileInput.value = '';
    }
  }

  if (attachBtn && fileInput) {
    attachBtn.onclick = () => fileInput.click();
    fileInput.onchange = () => uploadFiles(fileInput.files);
  }

  // 支持粘贴剪贴板截图直接作为多模态附件
  if (chatInput) {
    chatInput.addEventListener('paste', e => {
      const items = Array.from(e.clipboardData?.items || []);
      const imgFiles = items.filter(it => it.kind === 'file' && it.type.startsWith('image/')).map(it => it.getAsFile()).filter(Boolean);
      if (imgFiles.length) uploadFiles(imgFiles);
    });
  }

  // 整个对话主区拖拽上传
  const mainEl = root.querySelector('.chat-main');
  if (mainEl && dropMask) {
    let dragDepth = 0;
    const hasFiles = e => Array.from(e.dataTransfer?.types || []).includes('Files');
    const onEnter = e => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      dragDepth++;
      dropMask.hidden = false;
    };
    const onOver = e => { if (hasFiles(e)) e.preventDefault(); };
    const onLeave = e => {
      if (!hasFiles(e)) return;
      dragDepth = Math.max(0, dragDepth - 1);
      if (!dragDepth) dropMask.hidden = true;
    };
    const onDrop = e => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      dragDepth = 0;
      dropMask.hidden = true;
      if (e.dataTransfer?.files?.length) uploadFiles(e.dataTransfer.files);
    };
    mainEl.addEventListener('dragenter', onEnter);
    mainEl.addEventListener('dragover', onOver);
    mainEl.addEventListener('dragleave', onLeave);
    mainEl.addEventListener('drop', onDrop);
  }

  /* ---------------- 2. 实时上下文窗口环形进度表 ---------------- */
  const CIRC = 97.39; // 2 * PI * 15.5
  async function refreshContextUsage() {
    if (!ringWrap) return;
    const sid = getSid() || 'new';
    const mid = getModelId() || '';
    const pendingTok = pendingAtts.reduce((s, a) => s + (Number(a.est_tokens) || 0), 0)
      + Math.ceil((chatInput?.value || '').length / 2);
    try {
      const d = await get(`/chat/sessions/${encodeURIComponent(sid)}/context-usage?model_id=${encodeURIComponent(mid)}&pending_tokens=${pendingTok}`);
      const p = Math.min(100, Math.max(0, Number(d.pct) || 0));
      const arc = ringWrap.querySelector('#ctx-ring-arc');
      if (arc) {
        arc.style.strokeDashoffset = (CIRC * (1 - p / 100)).toFixed(2);
        arc.classList.toggle('warn', p >= 65 && p < 85);
        arc.classList.toggle('danger', p >= 85);
      }
      const setT = (sel, val) => { const el = ringWrap.querySelector(sel); if (el) el.textContent = val; };
      setT('#ctx-ring-pct', p.toFixed(1) + '%');
      setT('#ctx-ring-max', fmtTokens(d.max_tokens));
      setT('#ctx-ring-used', fmtTokens(d.used_tokens));
      setT('#ctx-ring-left', fmtTokens(d.left_tokens));
      const bar = ringWrap.querySelector('#ctx-ring-bar');
      if (bar) bar.style.width = p + '%';
    } catch {}
  }

  let inputTimer = 0;
  if (chatInput) {
    chatInput.addEventListener('input', () => {
      clearTimeout(inputTimer);
      inputTimer = setTimeout(refreshContextUsage, 350);
    });
  }
  root.querySelector('#model-select')?.addEventListener('change', refreshContextUsage);

  /* ---------------- 3. 对话轮次导航轨（Turn Rail） ---------------- */
  function refreshTurnRail() {
    if (!turnRail || !box) return;
    const userMsgs = Array.from(box.querySelectorAll('.pf-msg.user'));
    if (userMsgs.length < 2) {
      turnRail.hidden = true;
      turnRail.innerHTML = '';
      return;
    }
    turnRail.hidden = false;
    turnRail.innerHTML = userMsgs.map((node, i) => {
      const txt = (node.querySelector('.body')?.textContent || '').trim().replace(/\s+/g, ' ');
      const short = txt.length > 42 ? txt.slice(0, 42) + '…' : (txt || `第 ${i + 1} 轮`);
      node.dataset.turnIdx = String(i);
      return `<button type="button" class="turn-rail-dot" data-turn-go="${i}" aria-label="跳到第 ${i + 1} 轮">
        <span class="tr-tip"><b>#${i + 1}</b> ${esc(short)}</span>
      </button>`;
    }).join('');
    turnRail.querySelectorAll('[data-turn-go]').forEach(btn => {
      btn.onclick = () => {
        const target = userMsgs[+btn.dataset.turnGo];
        if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
      };
    });
    highlightActiveTurn();
  }

  function highlightActiveTurn() {
    if (!turnRail || turnRail.hidden || !box) return;
    const userMsgs = Array.from(box.querySelectorAll('.pf-msg.user'));
    if (!userMsgs.length) return;
    const viewMid = box.scrollTop + box.clientHeight * 0.32;
    let activeIdx = 0;
    userMsgs.forEach((node, idx) => {
      if (node.offsetTop <= viewMid) activeIdx = idx;
    });
    turnRail.querySelectorAll('.turn-rail-dot').forEach((dot, idx) => {
      dot.classList.toggle('active', idx === activeIdx);
    });
  }

  if (box) {
    box.addEventListener('scroll', highlightActiveTurn, { passive: true });
    const mo = new MutationObserver(() => {
      const cnt = box.querySelectorAll('.pf-msg.user').length;
      if (cnt !== Number(turnRail?.dataset.count || -1)) {
        if (turnRail) turnRail.dataset.count = String(cnt);
        refreshTurnRail();
      }
    });
    mo.observe(box, { childList: true });
    onCleanup(() => mo.disconnect());
  }

  /* ---------------- 4. 写操作工具执行前参数审批卡 ---------------- */
  function coerceFieldValue(raw, propSchema, origVal) {
    const t = propSchema?.type;
    if (t === 'boolean') return raw === 'true' || raw === true;
    if (t === 'integer') { const n = parseInt(raw, 10); return Number.isNaN(n) ? origVal : n; }
    if (t === 'number') { const n = parseFloat(raw); return Number.isNaN(n) ? origVal : n; }
    if (t === 'object' || t === 'array' || (origVal && typeof origVal === 'object')) {
      try { return JSON.parse(raw); } catch { return origVal; }
    }
    return raw;
  }

  function renderNextApproval() {
    if (!approvalHost) return;
    if (activeApproval || !approvalQueue.length) {
      if (!activeApproval) {
        approvalHost.hidden = true;
        approvalHost.innerHTML = '';
      }
      return;
    }
    activeApproval = approvalQueue.shift();
    const { sid, ev } = activeApproval;
    const args = { ...(ev.args || {}) };
    const props = (ev.schema && ev.schema.properties) || {};
    const reqSet = new Set((ev.schema && ev.schema.required) || []);
    const keys = [...new Set([...Object.keys(props), ...Object.keys(args)])];

    approvalHost.hidden = false;
    approvalHost.innerHTML = `<div class="tool-appr-card">
      <div class=" pf-between" style="gap:8px;flex-wrap:wrap">
        <div><span class="pf-pill warn">写操作待确认</span> <b class="mono" style="margin-left:6px">${esc(ev.name)}</b>
          ${ev.description ? `<span class="pf-mini" style="margin-left:8px">${esc(ev.description.slice(0, 80))}</span>` : ''}</div>
        <label class="pf-mini" style="display:inline-flex;align-items:center;gap:4px;cursor:pointer">
          <input type="checkbox" id="appr-remember" checked><span>记住修改后的参数为默认偏好</span>
        </label>
      </div>
      ${keys.length ? `<div class="tool-appr-fields">
        ${keys.map(k => {
          const ps = props[k] || {};
          const val = args[k] !== undefined ? args[k] : (ps.default !== undefined ? ps.default : '');
          const strVal = (val && typeof val === 'object') ? JSON.stringify(val) : String(val ?? '');
          const isReq = reqSet.has(k);
          return `<label class="appr-field">
            <span><b class="mono">${esc(k)}</b>${isReq ? '<i class="req">*</i>' : ''}${ps.description ? ` <em>${esc(ps.description.slice(0, 44))}</em>` : ''}</span>
            ${ps.type === 'boolean'
              ? `<select class="pf-select" data-appr-key="${esc(k)}"><option value="true" ${val === true ? 'selected' : ''}>true</option><option value="false" ${val !== true ? 'selected' : ''}>false</option></select>`
              : `<input class="pf-input mono" data-appr-key="${esc(k)}" value="${esc(strVal)}" placeholder="${esc(ps.type || 'string')}">`}
          </label>`;
        }).join('')}
      </div>` : '<div class="pf-mini" style="margin-top:6px">该工具无入参，确认后直接执行。</div>'}
      <div class="pf-actions" style="justify-content:flex-end;margin-top:8px;gap:8px">
        <button type="button" class="btn small" id="appr-reject">拒绝并跳过</button>
        <button type="button" class="btn small primary" id="appr-approve">批准执行 →</button>
      </div>
    </div>`;

    const submitDecision = async approved => {
      const updatedArgs = { ...args };
      approvalHost.querySelectorAll('[data-appr-key]').forEach(inp => {
        const k = inp.dataset.apprKey;
        updatedArgs[k] = coerceFieldValue(inp.value, props[k], args[k]);
      });
      const remember = !!approvalHost.querySelector('#appr-remember')?.checked;
      try {
        await post(`/agent/tool-approvals/${encodeURIComponent(sid)}/${encodeURIComponent(ev.id)}`, {
          approved,
          args: updatedArgs,
          remember: approved && remember,
        });
      } catch (e) {
        toast('提交工具审批失败：' + esc(e.message), 'err');
      } finally {
        activeApproval = null;
        renderNextApproval();
      }
    };

    approvalHost.querySelector('#appr-approve').onclick = () => submitDecision(true);
    approvalHost.querySelector('#appr-reject').onclick = () => submitDecision(false);
  }

  function enqueueApproval(sid, ev) {
    approvalQueue.push({ sid, ev });
    renderNextApproval();
  }

  refreshContextUsage();
  refreshTurnRail();

  return {
    getPendingIds: () => pendingAtts.map(a => a.att_id),
    getPendingMetas: () => pendingAtts.map(a => ({ ...a })),
    hasPendingAttachments: () => pendingAtts.length > 0,
    clearPending: () => { pendingAtts.length = 0; renderPendingAtts(); },
    refreshContextUsage,
    refreshTurnRail,
    enqueueApproval,
  };
}
