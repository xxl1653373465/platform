/* 工具与服务页·Skill 域：直接上传文件/文件夹/ZIP 新建、磁盘导入、双栏目录树浏览器、编辑/启停/删除。
   makeSkills(ctx) 接线本域 handler；newDialog 等跨域共享助手由编排器 tools.js 定义并经 ctx 传入。 */
import { API, get, post, patch, del, esc, chip, toast, modal, confirmBox, defaultPath, can, rerender } from '../core.js';
import { mdToHtml } from '../ui.js';
import { mountPicker } from '../taxonomy.js';

const fmtBytes = (n) => {
  const v = Number(n) || 0;
  if (v < 1024) return v + ' B';
  if (v < 1024 * 1024) return (v / 1024).toFixed(1) + ' KB';
  return (v / (1024 * 1024)).toFixed(2) + ' MB';
};

const fileIcon = (f) => {
  if (f.is_entry || f.name === 'SKILL.md') return '📘';
  const ext = (f.ext || '').toLowerCase();
  if (ext === '.md' || ext === '.txt') return '📄';
  if (ext === '.py' || ext === '.js' || ext === '.sh' || ext === '.bat' || ext === '.ps1') return '⚙️';
  if (ext === '.json' || ext === '.yaml' || ext === '.yml' || ext === '.toml') return '📋';
  if (ext === '.csv') return '📊';
  return '📎';
};

/* 前端解析 SKILL.md frontmatter（仅用于上传选择文件后的表单自动预填，服务端仍会权威解析） */
function parseFrontmatter(text) {
  const meta = {};
  const m = String(text || '').match(/^\ufeff?---\s*\r?\n([\s\S]*?)\r?\n---/);
  if (!m) return meta;
  m[1].split(/\r?\n/).forEach(line => {
    const idx = line.indexOf(':');
    if (idx <= 0 || line.startsWith(' ')) return;
    const k = line.slice(0, idx).trim();
    const v = line.slice(idx + 1).trim().replace(/^['"]|['"]$/g, '');
    if (['name', 'description', 'version', 'trigger', 'domain'].includes(k)) meta[k] = v;
  });
  return meta;
}

/* 将 FileList（含 webkitRelativePath）归一化为预览树 */
function buildPreviewTree(items) {
  const root = { dirs: {}, files: [] };
  // 若全部路径共享同一顶层目录，预览时剥离该顶层目录（与服务端落库结构一致）
  const split = items.map(it => it.rel.replace(/\\/g, '/').split('/').filter(Boolean));
  const stripRoot = split.length > 0 && split.every(ps => ps.length >= 2 && ps[0] === split[0][0]);
  items.forEach((it, i) => {
    const parts = stripRoot ? split[i].slice(1) : split[i];
    let cur = root;
    for (let d = 0; d < parts.length - 1; d++) {
      const dn = parts[d];
      cur = cur.dirs[dn] = cur.dirs[dn] || { name: dn, dirs: {}, files: [] };
    }
    cur.files.push({ name: parts[parts.length - 1], path: parts.join('/'), size: it.file.size, is_entry: parts.join('/') === 'SKILL.md' });
  });
  const renderNode = (node, depth = 0) => {
    let html = '';
    const entries = node.files.filter(f => depth === 0 && f.is_entry);
    const others = node.files.filter(f => !(depth === 0 && f.is_entry)).sort((a, b) => a.name.localeCompare(b.name));
    entries.forEach(f => {
      html += `<div class="sk-prev-item entry" style="padding-left:${depth * 14 + 6}px">📘 <b>${esc(f.name)}</b> <span class="sk-f-sz">${fmtBytes(f.size)}</span></div>`;
    });
    Object.keys(node.dirs).sort().forEach(dn => {
      html += `<div class="sk-prev-dir" style="padding-left:${depth * 14 + 6}px">📁 ${esc(dn)}/</div>`;
      html += renderNode(node.dirs[dn], depth + 1);
    });
    others.forEach(f => {
      html += `<div class="sk-prev-item" style="padding-left:${depth * 14 + 6}px">📄 ${esc(f.name)} <span class="sk-f-sz">${fmtBytes(f.size)}</span></div>`;
    });
    return html;
  };
  return renderNode(root, 0);
}

/* 渲染后端返回的嵌套目录树 HTML（支持按关键词过滤） */
function renderTreeNodes(nodes, activePath, filterKw = '') {
  const kw = filterKw.trim().toLowerCase();
  const walk = (list) => {
    let html = '';
    for (const nd of list) {
      if (nd.kind === 'dir') {
        const inner = walk(nd.children || []);
        if (!inner) continue;
        html += `<details class="sk-dir" open>
          <summary class="sk-dir-head"><span class="sk-dir-ic">📁</span><span class="sk-dir-nm">${esc(nd.name)}</span><span class="sk-dir-cnt">${nd.count || 0}</span></summary>
          <div class="sk-dir-kids">${inner}</div>
        </details>`;
      } else {
        if (kw && !nd.path.toLowerCase().includes(kw)) continue;
        const on = nd.path === activePath;
        html += `<button type="button" class="sk-file${on ? ' active' : ''}${nd.is_entry ? ' entry' : ''}" data-sk-file="${esc(nd.path)}" title="${esc(nd.path)}">
          <span class="sk-f-ic">${fileIcon(nd)}</span>
          <span class="sk-f-nm">${esc(nd.name)}</span>
          ${nd.is_entry ? '<span class="sk-entry-tag">主文件</span>' : `<span class="sk-f-sz">${fmtBytes(nd.size)}</span>`}
        </button>`;
      }
    }
    return html;
  };
  return walk(nodes) || '<div class="pf-mini" style="padding:12px">无匹配文件</div>';
}

/* 通过 FormData 上传文件（复用后端 ApiError 解析口径） */
async function uploadForm(path, fd) {
  const r = await fetch(API + path, { method: 'POST', credentials: 'same-origin', body: fd });
  const text = await r.text();
  let data = {};
  try { data = text ? JSON.parse(text) : {}; } catch { data = { message: text }; }
  if (!r.ok) {
    const msg = data?.error?.message || data?.detail || data?.message || ('HTTP ' + r.status);
    throw new Error(msg);
  }
  return data;
}

/* ==================== 双栏 Skill 文件包层级浏览器 ==================== */
async function openSkillExplorer(skillId, skillAll) {
  const [s, res] = await Promise.all([
    get('/skills/' + encodeURIComponent(skillId)).catch(() => (skillAll || []).find(x => x.skill_id === skillId)),
    get('/skills/' + encodeURIComponent(skillId) + '/resources').catch(() => ({ files: [], tree: [], total_files: 0 })),
  ]);
  if (!s) { toast('Skill 不存在', 'err'); return; }

  let treeData = res.tree || [];
  let flatFiles = res.files || [];
  let activePath = (flatFiles.find(f => f.is_entry) || flatFiles[0] || {}).path || 'SKILL.md';
  let viewMode = 'preview'; // 'preview' | 'raw'
  let editMode = false;
  let editDraft = '';
  let editDirty = false;
  let pkgMutated = false;
  let filterKw = '';
  const canCfg = can('config');
  const fileCache = new Map();

  const m = modal(`
    <div class="sk-exp-head">
      <div style="min-width:0">
        <div class="sk-exp-title">
          <h3>${esc(s.name)}</h3>
          ${chip(s.domain || 'mesh', 'blue')}
          ${chip('v' + (s.version || '1.0.0'), 'gray')}
          ${chip(s.source === 'upload' ? '上传包' : (s.source === 'file' ? '文件包' : '手工'), 'info')}
          <span class="pf-pill ok" id="sk-exp-cnt">${flatFiles.length || 1} 个文件</span>
        </div>
        <div class="pf-mini" style="margin-top:4px">触发：${esc(s.trigger || '—')}${s.description ? ' · ' + esc(s.description) : ''}</div>
      </div>
      <div class="pf-row" style="flex:0 0 auto;gap:6px">
        <button type="button" class="btn tiny" id="sk-exp-new-file">＋ 新建文件</button>
        <button type="button" class="btn tiny primary" id="sk-exp-add">＋ 上传补充文件</button>
        <input type="file" id="sk-exp-file-in" multiple hidden>
        <input type="file" id="sk-exp-dir-in" webkitdirectory directory multiple hidden>
        <button type="button" class="btn tiny" data-x>关闭</button>
      </div>
    </div>
    ${(s.steps || []).length ? `<details class="sk-exp-steps"><summary>执行步骤（${s.steps.length} 步）</summary><ol class="pf-mini">${s.steps.map(x => `<li>${esc(String(x))}</li>`).join('')}</ol></details>` : ''}
    <div class="sk-explorer">
      <aside class="sk-tree-pane">
        <div class="sk-tree-bar">
          <b>目录结构</b>
          <input type="text" class="pf-input sk-tree-filter" id="sk-tree-filter" placeholder="筛选文件…">
        </div>
        <div class="sk-tree-list" id="sk-tree-list"></div>
        <div class="sk-tree-foot pf-mono" id="sk-tree-foot" title="${esc(res.source_path || '')}">${esc(res.source_path || '')}</div>
      </aside>
      <section class="sk-view-pane">
        <div class="sk-view-bar">
          <div class="sk-view-crumb pf-mono" id="sk-view-crumb">${esc(activePath)}</div>
          <div class="sk-view-meta pf-mini" id="sk-view-meta"></div>
          <div class="pf-row" style="gap:4px;flex-wrap:wrap">
            <button type="button" class="btn tiny on" id="sk-mode-prev">渲染预览</button>
            <button type="button" class="btn tiny" id="sk-mode-raw">源码</button>
            <button type="button" class="btn tiny" id="sk-copy">复制</button>
            <button type="button" class="btn tiny primary" id="sk-edit-btn">编辑</button>
            <button type="button" class="btn tiny primary" id="sk-save-btn" hidden>保存 (Ctrl+S)</button>
            <button type="button" class="btn tiny" id="sk-cancel-btn" hidden>取消</button>
            <button type="button" class="btn tiny ghost" id="sk-del-btn" style="color:#d93025">删除</button>
          </div>
        </div>
        <div class="sk-view-body" id="sk-view-body"><div class="pf-empty">正在读取文件内容…</div></div>
      </section>
    </div>`, { wide: true });

  const modalBox = m.el.querySelector('.pf-modal');
  if (modalBox) modalBox.classList.add('sk-explorer-modal');

  const treeListEl = m.el.querySelector('#sk-tree-list');
  const treeFootEl = m.el.querySelector('#sk-tree-foot');
  const crumbEl = m.el.querySelector('#sk-view-crumb');
  const metaEl = m.el.querySelector('#sk-view-meta');
  const bodyEl = m.el.querySelector('#sk-view-body');
  const prevBtn = m.el.querySelector('#sk-mode-prev');
  const rawBtn = m.el.querySelector('#sk-mode-raw');
  const copyBtn = m.el.querySelector('#sk-copy');
  const editBtn = m.el.querySelector('#sk-edit-btn');
  const saveBtn = m.el.querySelector('#sk-save-btn');
  const cancelBtn = m.el.querySelector('#sk-cancel-btn');
  const delBtn = m.el.querySelector('#sk-del-btn');
  const cntEl = m.el.querySelector('#sk-exp-cnt');

  const paintTree = () => {
    treeListEl.innerHTML = renderTreeNodes(treeData, activePath, filterKw);
  };

  const syncBarButtons = (data) => {
    const isMd = ((data && data.ext) || '').toLowerCase() === '.md';
    const isEntry = activePath === 'SKILL.md' || flatFiles.length <= 1;
    if (prevBtn) prevBtn.hidden = editMode || !isMd;
    if (rawBtn) rawBtn.hidden = editMode;
    if (copyBtn) copyBtn.hidden = editMode;
    if (editBtn) editBtn.hidden = editMode;
    if (saveBtn) saveBtn.hidden = !editMode;
    if (cancelBtn) cancelBtn.hidden = !editMode;
    if (delBtn) {
      delBtn.hidden = editMode;
      delBtn.disabled = isEntry;
      delBtn.style.opacity = isEntry ? '.45' : '';
      delBtn.title = isEntry ? '主文件 SKILL.md（或唯一文件）不可删除' : `删除文件 ${activePath}`;
    }
    if (!editMode) {
      const usePreview = isMd && viewMode === 'preview';
      prevBtn?.classList.toggle('primary', usePreview);
      rawBtn?.classList.toggle('primary', !usePreview);
    }
  };

  const renderFileContent = (data) => {
    if (!data) return;
    crumbEl.textContent = (data.path || activePath) + (editMode && editDirty ? ' *' : '');
    const curText = editMode ? editDraft : (data.content || '');
    const curLines = curText ? curText.split('\n').length : 0;
    metaEl.textContent = editMode
      ? `编辑中 · ${curLines} 行 · ${curText.length} 字`
      : `${fmtBytes(data.size)} · ${data.lines || 0} 行`;
    syncBarButtons(data);

    if (editMode) {
      bodyEl.innerHTML = `<textarea class="pf-textarea pf-mono" id="sk-edit-ta" style="width:100%;height:100%;min-height:420px;box-sizing:border-box;resize:none;border:0;border-radius:0;padding:14px;font-size:12.5px;line-height:1.65;background:#fcfdff"></textarea>`;
      const ta = bodyEl.querySelector('#sk-edit-ta');
      ta.value = editDraft;
      ta.focus();
      ta.addEventListener('input', () => {
        editDraft = ta.value;
        editDirty = editDraft !== (data.content || '');
        crumbEl.textContent = (data.path || activePath) + (editDirty ? ' *' : '');
        metaEl.textContent = `编辑中 · ${editDraft ? editDraft.split('\n').length : 0} 行 · ${editDraft.length} 字`;
      });
      ta.addEventListener('keydown', (ev) => {
        if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === 's') {
          ev.preventDefault();
          doSaveFile();
        }
      });
      return;
    }

    const isMd = (data.ext || '').toLowerCase() === '.md';
    const usePreview = isMd && viewMode === 'preview';
    if (usePreview) {
      bodyEl.innerHTML = `<div class="sk-md-doc md">${mdToHtml(data.content || '')}</div>`;
    } else {
      bodyEl.innerHTML = `<pre class="sk-raw-code">${esc(data.content || '（空文件）')}</pre>`;
    }
  };

  const doSaveFile = async () => {
    if (!editMode) return;
    if (saveBtn) { saveBtn.disabled = true; saveBtn.textContent = '保存中…'; }
    try {
      const saved = await patch(`/skills/${encodeURIComponent(skillId)}/files/content`, {
        path: activePath,
        content: editDraft,
      });
      treeData = saved.tree || treeData;
      flatFiles = saved.files || flatFiles;
      if (cntEl) cntEl.textContent = `${flatFiles.length} 个文件`;
      if (treeFootEl && saved.source_path) { treeFootEl.textContent = saved.source_path; treeFootEl.title = saved.source_path; }
      fileCache.set(activePath, saved.file);
      editMode = false;
      editDirty = false;
      pkgMutated = true;
      paintTree();
      renderFileContent(saved.file);
      toast('文件已保存，智能体下一轮对话生效', 'ok');
    } catch (e) {
      toast('保存失败：' + esc(e.message), 'err');
    } finally {
      if (saveBtn) { saveBtn.disabled = false; saveBtn.textContent = '保存 (Ctrl+S)'; }
    }
  };

  const openFile = async (relPath, enterEdit = false) => {
    if (editMode && editDirty && relPath !== activePath) {
      if (!await confirmBox('未保存的修改', `当前文件「${activePath}」有未保存修改，确定放弃并切换文件？`)) return;
    }
    editMode = false;
    editDirty = false;
    activePath = relPath;
    paintTree();
    let data = fileCache.get(relPath);
    if (!data) {
      bodyEl.innerHTML = '<div class="pf-empty">正在加载文件…</div>';
      try {
        data = await get(`/skills/${encodeURIComponent(skillId)}/resources/read?path=${encodeURIComponent(relPath)}`);
        fileCache.set(relPath, data);
      } catch (e) {
        bodyEl.innerHTML = `<div class="pf-empty">读取失败：${esc(e.message)}</div>`;
        return;
      }
    }
    if (activePath !== relPath) return;
    if (enterEdit && canCfg) {
      editMode = true;
      editDraft = data.content || '';
      editDirty = false;
    }
    renderFileContent(data);
  };

  treeListEl.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-sk-file]');
    if (!btn) return;
    openFile(btn.dataset.skFile);
  });
  m.el.querySelector('#sk-tree-filter')?.addEventListener('input', (e) => {
    filterKw = e.target.value || '';
    paintTree();
  });
  prevBtn?.addEventListener('click', () => { viewMode = 'preview'; renderFileContent(fileCache.get(activePath)); });
  rawBtn?.addEventListener('click', () => { viewMode = 'raw'; renderFileContent(fileCache.get(activePath)); });
  copyBtn?.addEventListener('click', async () => {
    const cur = fileCache.get(activePath);
    if (!cur) return;
    try { await navigator.clipboard.writeText(cur.content || ''); toast('已复制到剪贴板', 'ok'); }
    catch { toast('复制失败', 'err'); }
  });
  const ensureAdmin = async () => {
    if (can('config')) return true;
    if (!await confirmBox('需要平台管理员权限', '当前身份无编辑/删除 Skill 文件权限，是否立即切换为「平台管理员」？')) return false;
    try {
      await post('/users/switch', { user_id: 'u-admin' });
      toast('已切换为平台管理员，正在刷新…', 'ok');
      location.reload();
    } catch (e) { toast(esc(e.message), 'err'); }
    return false;
  };

  editBtn?.addEventListener('click', async () => {
    if (!await ensureAdmin()) return;
    const cur = fileCache.get(activePath);
    if (!cur) return;
    editMode = true;
    editDraft = cur.content || '';
    editDirty = false;
    renderFileContent(cur);
  });
  saveBtn?.addEventListener('click', doSaveFile);
  cancelBtn?.addEventListener('click', async () => {
    if (editDirty && !await confirmBox('放弃修改', '确定放弃当前未保存的修改？')) return;
    editMode = false;
    editDirty = false;
    renderFileContent(fileCache.get(activePath));
  });
  delBtn?.addEventListener('click', async () => {
    if (!await ensureAdmin()) return;
    if (activePath === 'SKILL.md' || flatFiles.length <= 1) { toast('主文件 SKILL.md 不可删除', 'warn'); return; }
    if (!await confirmBox('删除文件', `确定删除「${activePath}」？删除后不可撤销，智能体下一轮即不可见。`)) return;
    try {
      const d = await del(`/skills/${encodeURIComponent(skillId)}/files?path=${encodeURIComponent(activePath)}`);
      treeData = d.tree || [];
      flatFiles = d.files || [];
      fileCache.delete(activePath);
      pkgMutated = true;
      if (cntEl) cntEl.textContent = `${flatFiles.length} 个文件`;
      if (treeFootEl && d.source_path) { treeFootEl.textContent = d.source_path; treeFootEl.title = d.source_path; }
      toast(`已删除 ${activePath}`, 'ok');
      const next = (flatFiles.find(f => f.is_entry) || flatFiles[0] || {}).path || 'SKILL.md';
      openFile(next);
    } catch (e) {
      toast('删除失败：' + esc(e.message), 'err');
    }
  });
  m.el.querySelector('#sk-exp-new-file')?.addEventListener('click', async () => {
    if (!await ensureAdmin()) return;
    const sub = modal(`<h3>在「${esc(s.name)}」中新建文件</h3>
      <div class="pf-form" style="margin-top:8px">
        <label class="pf-field" style="grid-column:1/-1"><b>相对路径（支持子目录，如 references/guide.md）</b>
          <input class="pf-input pf-mono" id="sk-nf-path" placeholder="references/new-doc.md"></label>
      </div>
      <div class="pf-mini" style="margin-top:6px">支持 .md / .txt / .json / .yaml / .py / .sh / .csv 等文本文件，创建后自动进入编辑模式。</div>
      <div class="pf-actions" style="justify-content:flex-end;margin-top:10px">
        <button type="button" class="btn" data-x>取消</button>
        <button type="button" class="btn primary" id="sk-nf-ok">创建并编辑</button>
      </div>`);
    sub.el.querySelector('[data-x]').onclick = sub.close;
    const inp = sub.el.querySelector('#sk-nf-path');
    inp.focus();
    sub.el.querySelector('#sk-nf-ok').onclick = async () => {
      const rel = (inp.value || '').trim().replace(/\\/g, '/');
      if (!rel) { toast('请输入文件路径', 'warn'); return; }
      try {
        const saved = await patch(`/skills/${encodeURIComponent(skillId)}/files/content`, { path: rel, content: '' });
        sub.close();
        treeData = saved.tree || treeData;
        flatFiles = saved.files || flatFiles;
        pkgMutated = true;
        if (cntEl) cntEl.textContent = `${flatFiles.length} 个文件`;
        if (treeFootEl && saved.source_path) { treeFootEl.textContent = saved.source_path; treeFootEl.title = saved.source_path; }
        fileCache.set(rel, saved.file);
        toast(`已创建 ${rel}`, 'ok');
        openFile(rel, true);
      } catch (e) { toast('创建失败：' + esc(e.message), 'err'); }
    };
  });
  m.el.querySelector('[data-x]').onclick = async () => {
    if (editMode && editDirty) {
      if (!await confirmBox('未保存的修改', `文件「${activePath}」有未保存修改，确定直接关闭？`)) return;
    }
    m.close();
    if (pkgMutated) rerender();
  };

  /* 管理员直接在浏览器弹窗内补充上传文件/文件夹/ZIP */
  const addBtn = m.el.querySelector('#sk-exp-add');
  const addFileIn = m.el.querySelector('#sk-exp-file-in');
  const addDirIn = m.el.querySelector('#sk-exp-dir-in');
  const doAppendUpload = async (fileList) => {
    const arr = [...(fileList || [])];
    if (!arr.length) return;
    const fd = new FormData();
    const rels = arr.map(f => f.webkitRelativePath || f.name);
    arr.forEach(f => fd.append('files', f, f.name));
    fd.append('rel_paths', JSON.stringify(rels));
    try {
      const up = await uploadForm(`/skills/${encodeURIComponent(skillId)}/files`, fd);
      treeData = up.tree || [];
      flatFiles = up.files || [];
      fileCache.clear();
      pkgMutated = true;
      if (cntEl) cntEl.textContent = `${flatFiles.length} 个文件`;
      toast(`已上传 ${up.uploaded} 个文件，共 ${up.total_files} 个文件`, 'ok');
      paintTree();
      openFile(activePath);
    } catch (e) {
      toast('上传失败：' + esc(e.message), 'err');
    }
  };
  if (addBtn && addFileIn) {
    addBtn.onclick = async () => {
      if (!await ensureAdmin()) return;
      const sub = modal(`<h3>向「${esc(s.name)}」上传补充文件</h3>
        <div class="pf-sub" style="margin-top:6px">支持直接追加单个/多个文档（.md/.txt/.json/.yaml/.py 等）、整个子目录文件夹或 .zip 压缩包；同名文件会覆盖更新。</div>
        <div class="pf-actions" style="margin-top:12px;justify-content:flex-start">
          <button type="button" class="btn primary" id="sk-ap-files">选择文件（可多选 / ZIP）</button>
          <button type="button" class="btn" id="sk-ap-dir">选择文件夹（保留层级）</button>
          <button type="button" class="btn" data-x style="margin-left:auto">取消</button>
        </div>`);
      sub.el.querySelector('[data-x]').onclick = sub.close;
      sub.el.querySelector('#sk-ap-files').onclick = () => { sub.close(); addFileIn.value = ''; addFileIn.click(); };
      sub.el.querySelector('#sk-ap-dir').onclick = () => { sub.close(); addDirIn.value = ''; addDirIn.click(); };
    };
    addFileIn.onchange = () => doAppendUpload(addFileIn.files);
    addDirIn.onchange = () => doAppendUpload(addDirIn.files);
  }

  paintTree();
  openFile(activePath);
}

export function makeSkills({ root, skillAll, newDialog }) {
  /* ==================== 新建 Skill（支持直接上传文件/文件夹/ZIP + 手工填写） ==================== */
  root.querySelector('#sk-new')?.addEventListener('click', () => {
    let mode = 'upload'; // 'upload' | 'manual'
    let picked = []; // [{file, rel}]

    newDialog('新建 Skill',
      `<div class="sk-mode-tabs" id="sk-mode-tabs">
        <button type="button" class="sk-mt active" data-sk-mode="upload">📁 上传文件 / 文件夹 / ZIP</button>
        <button type="button" class="sk-mt" data-sk-mode="ai">✨ AI 帮写流程（自动匹配工具/知识/经验）</button>
        <button type="button" class="sk-mt" data-sk-mode="manual">✎ 手工填写正文</button>
      </div>
      <div id="sk-pane-upload" style="margin-top:10px">
        <div class="sk-dropzone" id="sk-dropzone">
          <div class="sk-dz-ic">📦</div>
          <div class="sk-dz-t">拖拽 Skill 文件 / ZIP 到此处，或点击下方选择</div>
          <div class="sk-dz-sub">支持单/多文件（.md/.txt/.json/.yaml/.py 等）、整个技能文件夹（自动保留 references/、doc/ 等子目录层级）或 .zip 技能包；若含 SKILL.md 会自动解析名称与描述。</div>
          <div class="pf-row" style="justify-content:center;gap:8px;margin-top:10px;flex-wrap:wrap">
            <button type="button" class="btn small primary" id="sk-pick-files">选择文件（可多选 / ZIP）</button>
            <button type="button" class="btn small" id="sk-pick-dir">选择整个文件夹（保留层级）</button>
            <button type="button" class="btn small ghost" id="sk-pick-clear" hidden>清空已选</button>
          </div>
          <input type="file" id="sk-in-files" multiple accept=".md,.txt,.json,.yaml,.yml,.csv,.py,.sh,.bat,.ps1,.toml,.ini,.xml,.html,.css,.js,.zip" hidden>
          <input type="file" id="sk-in-dir" webkitdirectory directory multiple hidden>
        </div>
        <div class="sk-prev-box" id="sk-prev-box" hidden>
          <div class="pf-between"><b style="font-size:11.5px">将创建的目录层级预览</b><span class="pf-mini" id="sk-prev-cnt"></span></div>
          <div class="sk-prev-tree" id="sk-prev-tree"></div>
        </div>
      </div>
      <div id="sk-pane-ai" hidden style="margin-top:10px;padding:10px 12px;border:1px solid #d5e3f7;border-radius:10px;background:#f7faff">
        <div class="pf-mini" style="margin-bottom:6px">AI 会<b>实时扫描平台当前所有可用工具（MCP + 1314/1315 托管端口）、知识库目录与记忆通道</b>，根据你的需求自动编写完整可执行流程（明确何时调哪个真实工具、何时查知识库与经验记忆、何时验收兜底）。</div>
        <label class="pf-field"><b>用自然语言描述你想要的工作流程</b>
          <textarea class="pf-textarea" id="sk-ai-goal" rows="3" placeholder="例如：帮我写一个脏几何缺陷检测与水密修复流程——先查历史水密公差经验与知识库规范，再检查自由边和孔洞，按阈值补洞缝合，最后复检自由边归零才算通过；失败两次则询问工程师。"></textarea>
        </label>
        <div class="pf-row" style="margin-top:8px;gap:8px;align-items:center;flex-wrap:wrap">
          <button type="button" class="btn small primary" id="sk-ai-gen">✨ AI 发现工具并生成完整 Skill</button>
          <span class="pf-mini" id="sk-ai-status"></span>
        </div>
      </div>
      <div id="sk-ai-matched" hidden style="margin-top:8px;padding:8px 10px;border-radius:8px;background:#f3f9f5;border:1px solid #cbe7d4"></div>
      <div class="pf-form" style="margin-top:10px">
        <label class="pf-field"><b>名称</b><input class="pf-input" id="sk-name" placeholder="上传或 AI 帮写时可留空自动生成"></label>
        <label class="pf-field"><b>域</b><select class="pf-select" id="sk-domain"><option value="geometry">geometry（脏几何/CAD）</option><option value="mesh" selected>mesh（网格生成）</option><option value="solver">solver（求解）</option><option value="post">post（后处理）</option></select></label>
        <label class="pf-field" style="grid-column:1/-1"><b>触发条件（逗号分隔关键词）</b><input class="pf-input" id="sk-trigger" placeholder="脏几何,自由边,补洞,水密修复"></label>
        <label class="pf-field" style="grid-column:1/-1"><b>描述</b><textarea class="pf-textarea" id="sk-desc" rows="2"></textarea></label>
      </div>
      <div id="sk-pane-manual" hidden>
        <div class="pf-form" style="margin-top:8px">
          <label class="pf-field" style="grid-column:1/-1"><b>流程正文（Markdown，智能体会读取并按此调工具/查库/查经验）</b><textarea class="pf-textarea pf-mono" id="sk-content" rows="9" placeholder="## 适用场景&#10;...&#10;## 标准执行流程&#10;1. 先调 recall_memory / search_knowledge ...&#10;2. 再调具体工具 ..."></textarea></label>
          <label class="pf-field" style="grid-column:1/-1"><b>步骤摘要（每行一个）</b><textarea class="pf-textarea" id="sk-steps" rows="3"></textarea></label>
        </div>
      </div>`,
      async (m, taxOf) => {
        const out = m.el.querySelector('#nd-out');
        try {
          if (mode === 'upload') {
            if (!picked.length) {
              out.innerHTML = chip('请先选择文件、文件夹或 ZIP 包', 'warn');
              return;
            }
            out.innerHTML = chip('正在上传并解析 Skill 包…', 'info');
            const fd = new FormData();
            picked.forEach(it => fd.append('files', it.file, it.file.name));
            fd.append('rel_paths', JSON.stringify(picked.map(it => it.rel)));
            fd.append('name', m.el.querySelector('#sk-name').value.trim());
            fd.append('domain', m.el.querySelector('#sk-domain').value.trim() || 'mesh');
            fd.append('trigger', m.el.querySelector('#sk-trigger').value.trim());
            fd.append('description', m.el.querySelector('#sk-desc').value.trim());
            fd.append('tag_ids', JSON.stringify(taxOf()));
            const r = await uploadForm('/skills/upload', fd);
            m.close();
            toast(`Skill「${r.name}」已上传创建（共 ${r.total_files} 个文件）`, 'ok');
            rerender();
          } else {
            const steps = m.el.querySelector('#sk-steps').value.split('\n').map(x => x.trim()).filter(Boolean);
            await post('/skills', {
              name: m.el.querySelector('#sk-name').value,
              domain: m.el.querySelector('#sk-domain').value,
              trigger: m.el.querySelector('#sk-trigger').value,
              description: m.el.querySelector('#sk-desc').value,
              content: m.el.querySelector('#sk-content').value,
              steps,
              tag_ids: taxOf(),
            });
            m.close();
            toast('Skill 已创建，智能体下一轮即可发现', 'ok');
            rerender();
          }
        } catch (e) {
          out.innerHTML = chip('失败', 'bad') + ' ' + esc(e.message);
        }
      },
      {
        extra: '<button type="button" class="btn" data-ai>✨ AI 帮写流程</button>',
        onMount(m) {
          const paneUp = m.el.querySelector('#sk-pane-upload');
          const paneAi = m.el.querySelector('#sk-pane-ai');
          const paneMan = m.el.querySelector('#sk-pane-manual');
          const matchedBox = m.el.querySelector('#sk-ai-matched');
          const aiStatus = m.el.querySelector('#sk-ai-status');
          const inFiles = m.el.querySelector('#sk-in-files');
          const inDir = m.el.querySelector('#sk-in-dir');
          const dz = m.el.querySelector('#sk-dropzone');
          const prevBox = m.el.querySelector('#sk-prev-box');
          const prevTree = m.el.querySelector('#sk-prev-tree');
          const prevCnt = m.el.querySelector('#sk-prev-cnt');
          const clearBtn = m.el.querySelector('#sk-pick-clear');

          const setMode = (next) => {
            mode = next;
            paneUp.hidden = mode !== 'upload';
            paneAi.hidden = mode !== 'ai';
            paneMan.hidden = mode === 'upload';
            m.el.querySelectorAll('[data-sk-mode]').forEach(b => b.classList.toggle('active', b.dataset.skMode === mode));
          };
          m.el.querySelectorAll('[data-sk-mode]').forEach(b => b.onclick = () => setMode(b.dataset.skMode));

          const acceptFiles = async (fileList) => {
            const arr = [...(fileList || [])].filter(f => !f.name.startsWith('.'));
            if (!arr.length) return;
            picked = arr.map(f => ({ file: f, rel: f.webkitRelativePath || f.name }));
            prevBox.hidden = false;
            clearBtn.hidden = false;
            prevCnt.textContent = `已选 ${picked.length} 个文件`;
            prevTree.innerHTML = buildPreviewTree(picked);
            // 自动读取 SKILL.md（或首个 .md）预填名称、描述与触发词
            const entry = picked.find(x => /(^|\/)SKILL\.md$/i.test(x.rel.replace(/\\/g, '/')))
              || picked.find(x => /\.md$/i.test(x.rel));
            if (entry) {
              try {
                const txt = await entry.file.text();
                const fm = parseFrontmatter(txt);
                const nameEl = m.el.querySelector('#sk-name');
                const descEl = m.el.querySelector('#sk-desc');
                const trigEl = m.el.querySelector('#sk-trigger');
                const domEl = m.el.querySelector('#sk-domain');
                if (nameEl && !nameEl.value.trim()) {
                  const dirHint = entry.rel.includes('/') ? entry.rel.split('/')[0] : entry.file.name.replace(/\.[^.]+$/, '');
                  nameEl.value = fm.name || dirHint;
                }
                if (descEl && !descEl.value.trim() && fm.description) descEl.value = fm.description;
                if (trigEl && !trigEl.value.trim() && fm.trigger) trigEl.value = fm.trigger;
                if (domEl && fm.domain) domEl.value = fm.domain;
              } catch {}
            } else if (picked.length === 1 && /\.zip$/i.test(picked[0].rel)) {
              const nameEl = m.el.querySelector('#sk-name');
              if (nameEl && !nameEl.value.trim()) nameEl.value = picked[0].file.name.replace(/\.zip$/i, '');
            }
          };

          m.el.querySelector('#sk-pick-files').onclick = () => { inFiles.value = ''; inFiles.click(); };
          m.el.querySelector('#sk-pick-dir').onclick = () => { inDir.value = ''; inDir.click(); };
          clearBtn.onclick = () => { picked = []; prevBox.hidden = true; clearBtn.hidden = true; prevTree.innerHTML = ''; };
          inFiles.onchange = () => acceptFiles(inFiles.files);
          inDir.onchange = () => acceptFiles(inDir.files);
          dz.addEventListener('dragover', (e) => { e.preventDefault(); dz.classList.add('over'); });
          dz.addEventListener('dragleave', () => dz.classList.remove('over'));
          dz.addEventListener('drop', (e) => {
            e.preventDefault(); dz.classList.remove('over');
            if (e.dataTransfer?.files?.length) acceptFiles(e.dataTransfer.files);
          });

          const runAiWrite = async () => {
            const nameVal = m.el.querySelector('#sk-name').value.trim();
            const domVal = m.el.querySelector('#sk-domain').value.trim() || 'mesh';
            const goalVal = (m.el.querySelector('#sk-ai-goal')?.value || '').trim()
              || m.el.querySelector('#sk-desc').value.trim()
              || nameVal;
            if (!goalVal) {
              setMode('ai');
              m.el.querySelector('#sk-ai-goal')?.focus();
              toast('请先填写 Skill 名称或流程需求描述', 'warn');
              return;
            }
            const genBtn = m.el.querySelector('#sk-ai-gen');
            const footAi = m.el.querySelector('[data-ai]');
            if (genBtn) { genBtn.disabled = true; genBtn.textContent = 'AI 扫描平台工具并生成中…'; }
            if (footAi) footAi.disabled = true;
            if (aiStatus) aiStatus.innerHTML = chip('正在扫描平台工具 / 知识库 / 经验并编写流程…', 'info');
            try {
              const d = await post('/skills/ai-write', {
                name: nameVal,
                domain: domVal,
                goal: goalVal,
                content: m.el.querySelector('#sk-content').value.trim(),
              });
              const dr = d.draft || {};
              if (dr.name && !nameVal) m.el.querySelector('#sk-name').value = dr.name;
              if (dr.domain && ['geometry', 'mesh', 'solver', 'post'].includes(dr.domain)) {
                m.el.querySelector('#sk-domain').value = dr.domain;
              }
              if (dr.trigger) m.el.querySelector('#sk-trigger').value = dr.trigger;
              if (dr.description) m.el.querySelector('#sk-desc').value = dr.description;
              if (dr.content) m.el.querySelector('#sk-content').value = dr.content;
              if (Array.isArray(dr.steps) && dr.steps.length) {
                m.el.querySelector('#sk-steps').value = dr.steps.join('\n');
              }
              // 生成完保持在可编辑区（mode='ai' 或 'manual' 均展示完整正文并走 POST /skills 落库）
              if (mode === 'upload') setMode('manual');
              const toolsHit = d.matched_tools || [];
              const libsHit = Array.isArray(dr.recommended_libs) ? dr.recommended_libs : [];
              if (matchedBox) {
                matchedBox.hidden = false;
                matchedBox.innerHTML = `<div class="pf-mini" style="margin-bottom:4px">
                  <b>AI 已扫描平台 ${d.available_tools_count || 0} 个可用工具与 ${d.available_libs_count || 0} 个知识库</b>（${d.latency_ms || 0}ms），已写入下方流程正文与步骤，可直接微调后点「创建」：</div>
                  <div class="pf-row" style="gap:4px;flex-wrap:wrap">
                    ${toolsHit.map(t => chip('⚙ ' + t, 'green')).join('') || chip('仅使用通用引导', 'gray')}
                    ${libsHit.map(l => chip('📚 ' + l, 'blue')).join('')}
                  </div>`;
              }
              if (aiStatus) aiStatus.innerHTML = chip(`已生成（命中 ${toolsHit.length} 个真实工具）`, 'ok');
              toast(`AI 流程已生成，命中 ${toolsHit.length} 个平台工具`, 'ok');
            } catch (e) {
              if (aiStatus) aiStatus.innerHTML = chip('生成失败', 'bad') + ' ' + esc(e.message);
              toast(esc(e.message), 'err');
            } finally {
              if (genBtn) { genBtn.disabled = false; genBtn.textContent = '✨ AI 发现工具并生成完整 Skill'; }
              if (footAi) footAi.disabled = false;
            }
          };
          m.el.querySelector('#sk-ai-gen')?.addEventListener('click', runAiWrite);
          m.el.querySelector('[data-ai]').onclick = runAiWrite;
        },
      });
  });

  /* ==================== 从磁盘目录批量导入 SKILL.md ==================== */
  root.querySelector('#sk-import-open')?.addEventListener('click', () => {
    const m = modal(`<h3>从磁盘导入 SKILL.md</h3>
      <div class="pf-sub" style="margin-top:6px">递归扫描目录下的 <span class="pf-mono">SKILL.md</span> 与子目录资源文件，按路径幂等更新不重复新增。</div>
      <label class="pf-field" style="margin-top:8px"><b>目录</b><input class="pf-input" id="sk-dir" value="${esc(defaultPath('skills_dir', ''))}" placeholder="${esc(defaultPath('skills_dir', 'skills'))}"></label>
      <div id="sk-import-out" class="pf-mini" style="margin-top:6px"></div>
      <div class="pf-actions" style="justify-content:flex-end;margin-top:10px"><button class="btn" data-x>关闭</button><button class="btn primary" id="sk-import">扫描并导入</button></div>`, { wide: true });
    m.el.querySelector('[data-x]').onclick = m.close;
    m.el.querySelector('#sk-import').onclick = async () => {
      const out = m.el.querySelector('#sk-import-out'); out.textContent = '扫描中…';
      try {
        const d = await post('/skills/import', { dir: m.el.querySelector('#sk-dir').value });
        out.innerHTML = `${chip('新增 ' + d.imported, 'ok')} ${chip('更新 ' + d.updated, 'info')} 共发现 ${d.found.length} 个 SKILL.md`;
        setTimeout(() => { m.close(); rerender(); }, 1000);
      } catch (e) { out.innerHTML = chip('失败', 'bad') + ' ' + esc(e.message); }
    };
  });

  /* ==================== 查看（双栏目录树浏览器） / 编辑 / 启停 / 删除 ==================== */
  root.querySelectorAll('[data-sk-view]').forEach(b => b.onclick = () => openSkillExplorer(b.dataset.skView, skillAll));
  root.querySelectorAll('[data-sk-edit]').forEach(b => b.onclick = async () => {
    const s = (skillAll || []).find(x => x.skill_id === b.dataset.skEdit) || await get('/skills/' + encodeURIComponent(b.dataset.skEdit));
    const m = modal(`<h3>编辑 Skill</h3><div class="pf-form">
      <label class="pf-field"><b>名称</b><input class="pf-input" id="e-name" value="${esc(s.name)}"></label>
      <label class="pf-field"><b>域</b><input class="pf-input" id="e-domain" value="${esc(s.domain || '')}"></label>
      <label class="pf-field" style="grid-column:1/-1"><b>触发条件</b><input class="pf-input" id="e-trigger" value="${esc(s.trigger || '')}"></label>
      <label class="pf-field" style="grid-column:1/-1"><b>描述</b><textarea class="pf-textarea" id="e-desc" rows="2">${esc(s.description || '')}</textarea></label>
      <label class="pf-field" style="grid-column:1/-1"><b>正文</b><textarea class="pf-textarea" id="e-content" rows="8">${esc(s.content || '')}</textarea></label>
      <label class="pf-field" style="grid-column:1/-1"><b>步骤（每行一个）</b><textarea class="pf-textarea" id="e-steps" rows="3">${esc((s.steps || []).join('\n'))}</textarea></label></div>
      <div style="margin-top:8px"><b style="font-size:12px">分类（全平台共用）</b><div id="e-tax"></div></div>
      <div id="e-ai-out" class="pf-mini" style="margin-top:6px"></div>
      <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button><button class="btn" type="button" id="e-ai-btn">✨ AI 按平台工具完善流程</button><button class="btn primary" data-ok>保存</button></div>`, { wide: true });
    const skTax = await mountPicker(m.el.querySelector('#e-tax'), { selected: (s.facet_tags || []).map(t => t.tag_id), compact: true });
    m.el.querySelector('[data-x]').onclick = m.close;
    m.el.querySelector('#e-ai-btn').onclick = async (ev) => {
      const btn = ev.currentTarget;
      const outEl = m.el.querySelector('#e-ai-out');
      btn.disabled = true; btn.textContent = 'AI 扫描工具并完善中…';
      outEl.innerHTML = chip('正在结合平台真实工具与知识库完善流程…', 'info');
      try {
        const d = await post('/skills/ai-write', {
          name: m.el.querySelector('#e-name').value.trim(),
          domain: m.el.querySelector('#e-domain').value.trim() || 'mesh',
          goal: m.el.querySelector('#e-desc').value.trim() || m.el.querySelector('#e-name').value.trim(),
          content: m.el.querySelector('#e-content').value.trim(),
        });
        const dr = d.draft || {};
        if (dr.trigger) m.el.querySelector('#e-trigger').value = dr.trigger;
        if (dr.description) m.el.querySelector('#e-desc').value = dr.description;
        if (dr.content) m.el.querySelector('#e-content').value = dr.content;
        if (Array.isArray(dr.steps) && dr.steps.length) m.el.querySelector('#e-steps').value = dr.steps.join('\n');
        const hit = d.matched_tools || [];
        outEl.innerHTML = `${chip(`已完善（命中 ${hit.length} 个真实工具）`, 'ok')} ${hit.map(x => chip(x, 'green')).join(' ')}`;
      } catch (e) {
        outEl.innerHTML = chip('完善失败', 'bad') + ' ' + esc(e.message);
      } finally {
        btn.disabled = false; btn.textContent = '✨ AI 按平台工具完善流程';
      }
    };
    m.el.querySelector('[data-ok]').onclick = async () => {
      try {
        await patch('/skills/' + encodeURIComponent(s.skill_id), {
          name: m.el.querySelector('#e-name').value,
          domain: m.el.querySelector('#e-domain').value,
          trigger: m.el.querySelector('#e-trigger').value,
          description: m.el.querySelector('#e-desc').value,
          content: m.el.querySelector('#e-content').value,
          steps: m.el.querySelector('#e-steps').value.split('\n').map(x => x.trim()).filter(Boolean),
          tag_ids: skTax.getSelected(),
        });
        m.close(); toast('已保存，下一轮对话生效', 'ok'); rerender();
      } catch (e) { toast(esc(e.message), 'err'); }
    };
  });
  root.querySelectorAll('[data-sk-toggle]').forEach(b => b.onclick = async () => {
    try { await patch('/skills/' + encodeURIComponent(b.dataset.skToggle), { enabled: b.dataset.on === '1' }); toast('已切换', 'ok'); rerender(); }
    catch (e) { toast(esc(e.message), 'err'); }
  });
  root.querySelectorAll('[data-sk-del]').forEach(b => b.onclick = async () => {
    if (!await confirmBox('删除 Skill', '删除后智能体实时发现里立刻消失，不会再被匹配或调用。此操作不可撤销。')) return;
    try { await del('/skills/' + encodeURIComponent(b.dataset.skDel)); toast('Skill 已删除', 'ok'); rerender(); }
    catch (e) { toast(esc(e.message), 'err'); }
  });
}
