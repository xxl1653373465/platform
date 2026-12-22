/* 全平台统一分类选择器（跨模块共用组件）
 *
 * 用户需求（2026-12-01）：
 *   「知识库的分类，记忆的分类，MCP 的分类、Skill 的分类、智能体的分类都可以
 *     共用同一个分类体系，以后直接新建分类，其他的无论是知识库新增还是 MCP、
 *     Skill、智能体等的新增都可以直接选择就行，全都解耦了。」
 *
 * 为什么独立成文件：
 *   05 知识库 / 06 记忆 / 07 工具与服务（MCP 客户端·MCP 服务·工具·Skill·智能体）
 *   都要用同一个选择器。放这里，任何模块只 import 两个函数即可接入，
 *   分类体系怎么改都不牵动各模块自身的表单与业务逻辑。
 *
 * 对外只暴露：
 *   mountPicker(host, {selected, facetIds, compact})  在容器里渲染选择器，返回 controller
 *   tagChips(tags)                                    渲染已选分类的彩色标签
 *   openManager(onChange)                             打开「分类管理」弹窗（新建维度/章节）
 *   loadPickerData()                                  预取选择器数据（可缓存）
 */
import { get, post, patch, del, esc, chip, toast, modal, confirmBox, can } from './core.js';

let _cache = null;
let _cacheAt = 0;

/** 取统一分类数据（维度 + 章节树）。30 秒内复用缓存，新建分类后自动失效。 */
export async function loadPickerData(force = false) {
  if (!force && _cache && Date.now() - _cacheAt < 30000) return _cache;
  const d = await get('/taxonomy/picker');
  _cache = d; _cacheAt = Date.now();
  return d;
}
export function invalidatePicker() { _cache = null; }

/** 已选分类 → 彩色标签 HTML。tags 来自后端 facet_tags / tags 字段。 */
export function tagChips(tags) {
  if (!tags || !tags.length) return '<span class="pf-mini">未分类</span>';
  return tags.map(t => `<span class="pf-pill" style="border-color:${esc(t.color || '#1f5fbf')};color:${esc(t.color || '#1f5fbf')}"
    title="${esc(t.facet_name || t.facet_id || '')}">${esc(t.name)}</span>`).join(' ');
}

/**
 * 在 host 容器内渲染统一分类选择器。
 * @param {HTMLElement} host 容器
 * @param {object} opt
 *   selected: string[]   已选 tag_id
 *   facetIds: string[]   只显示这些维度（不传=全部）
 *   compact: boolean     紧凑模式（侧栏表单用，默认 false）
 *   allowCreate: boolean 是否显示「＋ 新建分类」（默认按 taxonomy_write 权限）
 * @returns {Promise<{getSelected:()=>string[], setSelected:(ids)=>void, refresh:()=>Promise}>}
 */
export async function mountPicker(host, opt = {}) {
  if (!host) return { getSelected: () => [], setSelected: () => {}, refresh: async () => {} };
  const selected = new Set(opt.selected || []);
  const allowCreate = opt.allowCreate !== undefined ? opt.allowCreate : can('taxonomy_write');
  host.innerHTML = '<div class="pf-mini">加载统一分类…</div>';
  let data;
  try { data = await loadPickerData(); }
  catch (e) { host.innerHTML = `<div class="pf-mini">分类加载失败：${esc(e.message)}</div>`;
    return { getSelected: () => [...selected], setSelected: () => {}, refresh: async () => {} }; }

  const render = () => {
    const fs = (data.facets || []).filter(f => !opt.facetIds || opt.facetIds.includes(f.facet_id));
    host.innerHTML = `
      <div class="pf-between" style="margin-bottom:5px">
        <span class="pf-mini">统一分类体系 · 与知识库/记忆/MCP/Skill/智能体共用</span>
        ${allowCreate ? '<button type="button" class="btn tiny" data-tax-new>＋ 新建分类</button>' : ''}
      </div>
      <div class="tax-box" style="max-height:${opt.compact ? 200 : 300}px;overflow:auto;border:1px solid var(--line,#e5edf5);border-radius:8px;padding:8px;background:var(--panel,#fbfdff)">
        ${fs.map(f => `
          <div style="margin-bottom:7px">
            <div class="pf-mini" style="color:${esc(f.color || '#1f5fbf')};font-weight:600;margin-bottom:3px">
              ${esc(f.name)}${f.multi ? '' : ' · 单选'}</div>
            <div class="pf-row" style="flex-wrap:wrap;gap:4px 10px">
              ${(f.tags || []).map(t => tagRow(t, f, 0)).join('') || '<span class="pf-mini">该维度暂无分类</span>'}
            </div>
          </div>`).join('')}
      </div>
      <div class="pf-mini" style="margin-top:4px">已选 <b data-tax-n>${selected.size}</b> 项；取消勾选即解挂，不会删除对象本身。</div>`;
    bind();
  };

  // 章节行：有子章节时缩进显示，父章节勾选不影响子章节（后端反查含子孙）
  function tagRow(t, f, depth) {
    const kids = (t.children || []).map(c => tagRow(c, f, depth + 1)).join('');
    const type = f.multi ? 'checkbox' : 'radio';
    return `<label class="pf-row" style="gap:3px;cursor:pointer;${depth ? 'margin-left:' + depth * 12 + 'px;' : ''}"
        title="${esc(t.description || '')}">
        <input type="${type}" ${f.multi ? '' : `name="tax-${esc(f.facet_id)}"`} data-tax="${esc(t.tag_id)}"
          ${selected.has(t.tag_id) ? 'checked' : ''}>
        <span style="font-size:11.5px">${esc(t.name)}</span>
        ${t.subtree_count ? `<span class="pf-mini">${t.subtree_count}</span>` : ''}
      </label>${kids}`;
  }

  function bind() {
    // 递归收集一个维度下的全部 tag_id（含子孙章节）
    const collect = (arr, out) => { (arr || []).forEach(t => { out.add(t.tag_id); collect(t.children, out); }); return out; };
    host.querySelectorAll('[data-tax]').forEach(inp => inp.onchange = () => {
      // 注意：必须递归找，否则单选维度里「勾选子章节」会找不到所属维度而清不掉同级选项
      const f = (data.facets || []).find(x => collect(x.tags, new Set()).has(inp.dataset.tax));
      if (inp.type === 'radio' && f) {
        // 单选维度：先清掉本维度其它选择（含子孙）
        collect(f.tags, new Set()).forEach(id => selected.delete(id));
      }
      if (inp.checked) selected.add(inp.dataset.tax); else selected.delete(inp.dataset.tax);
      const n = host.querySelector('[data-tax-n]'); if (n) n.textContent = selected.size;
    });
    host.querySelector('[data-tax-new]')?.addEventListener('click', () => openManager(async () => {
      data = await loadPickerData(true);
      render();
    }));
  }

  render();
  return {
    getSelected: () => [...selected],
    setSelected: (ids) => { selected.clear(); (ids || []).forEach(i => selected.add(i)); render(); },
    refresh: async () => { data = await loadPickerData(true); render(); },
  };
}

/** 分类管理弹窗：新建维度 / 新建章节。建完立刻对所有模块生效。 */
export function openManager(onChange) {
  const m = modal(`<h3>统一分类管理</h3>
    <div class="pf-sub">这里新建的维度与分类，<b>知识库、记忆、MCP、Skill、智能体</b>的新增/编辑表单都能立刻选到。
      分类只是标签，删除分类不会删除任何知识或能力。</div>
    <div class="pf-form" style="margin-top:10px">
      <label class="pf-field"><b>新增维度（分类角度）</b><input class="pf-input" id="tx-fname" placeholder="如：密级 / 来源单位"></label>
      <label class="pf-field"><b>说明</b><input class="pf-input" id="tx-fdesc"></label>
    </div>
    <div class="pf-actions"><button class="btn small" data-tax-addf>创建维度</button></div>
    <hr style="border:none;border-top:1px solid var(--line-2,#eef2f7);margin:12px 0">
    <div class="pf-form">
      <label class="pf-field"><b>所属维度</b><select class="pf-select" id="tx-facet"></select></label>
      <label class="pf-field"><b>上级分类（可空）</b><select class="pf-select" id="tx-parent"><option value="">顶层</option></select></label>
      <label class="pf-field"><b>分类名称</b><input class="pf-input" id="tx-tname" placeholder="如：高超声速"></label>
      <label class="pf-field"><b>同义词（逗号分隔，用于自动归类）</b><input class="pf-input" id="tx-alias" placeholder="高超,Ma10"></label>
    </div>
    <div class="pf-actions" style="justify-content:flex-end">
      <button class="btn" data-x>关闭</button><button class="btn primary" data-tax-addt>创建分类</button></div>`, { wide: true });

  const fillFacets = async () => {
    const d = await loadPickerData(true);
    const sel = m.el.querySelector('#tx-facet');
    sel.innerHTML = (d.facets || []).map(f => `<option value="${esc(f.facet_id)}">${esc(f.name)}</option>`).join('');
    const fillParents = () => {
      const f = (d.facets || []).find(x => x.facet_id === sel.value);
      const flat = [];
      const walk = (arr, dep) => (arr || []).forEach(t => { flat.push({ ...t, dep }); walk(t.children, dep + 1); });
      walk(f?.tags, 0);
      m.el.querySelector('#tx-parent').innerHTML = '<option value="">顶层</option>' +
        flat.map(t => `<option value="${esc(t.tag_id)}">${'　'.repeat(t.dep)}${esc(t.name)}</option>`).join('');
    };
    sel.onchange = fillParents;
    fillParents();
  };
  fillFacets();

  m.el.querySelector('[data-x]').onclick = () => { m.close(); if (onChange) onChange(); };
  m.el.querySelector('[data-tax-addf]').onclick = async () => {
    const name = m.el.querySelector('#tx-fname').value.trim();
    if (!name) { toast('维度名称必填', 'err'); return; }
    try {
      await post('/taxonomy/facets', { name, description: m.el.querySelector('#tx-fdesc').value });
      toast('维度已创建，各模块表单可选', 'ok');
      m.el.querySelector('#tx-fname').value = ''; m.el.querySelector('#tx-fdesc').value = '';
      await fillFacets(); if (onChange) onChange();
    } catch (e) { toast(esc(e.message), 'err'); }
  };
  m.el.querySelector('[data-tax-addt]').onclick = async () => {
    const name = m.el.querySelector('#tx-tname').value.trim();
    if (!name) { toast('分类名称必填', 'err'); return; }
    try {
      await post('/taxonomy/tags', {
        facet_id: m.el.querySelector('#tx-facet').value, name,
        parent_id: m.el.querySelector('#tx-parent').value || null,
        aliases: m.el.querySelector('#tx-alias').value.split(/[,，]/).map(s => s.trim()).filter(Boolean),
      });
      toast('分类已创建，各模块表单可选', 'ok');
      m.el.querySelector('#tx-tname').value = ''; m.el.querySelector('#tx-alias').value = '';
      await fillFacets(); if (onChange) onChange();
    } catch (e) { toast(esc(e.message), 'err'); }
  };
  return m;
}

/** 给「编辑某对象分类」用的独立弹窗（列表页一键改分类）。 */
export async function openEntityTags(etype, eid, name, onSaved) {
  let cur = [];
  try { cur = (await get(`/taxonomy/${etype}/${eid}/tags`)).items || []; } catch {}
  const m = modal(`<h3>编辑分类 · ${esc(name || eid)}</h3>
    <div class="pf-sub">全平台共用同一套分类。勾选即归类，取消即解挂。</div>
    <div id="tx-host" style="margin-top:10px"></div>
    <div class="pf-actions" style="justify-content:flex-end">
      <button class="btn" data-x>取消</button><button class="btn primary" data-ok>保存分类</button></div>`, { wide: true });
  const ctl = await mountPicker(m.el.querySelector('#tx-host'), { selected: cur.map(t => t.tag_id) });
  m.el.querySelector('[data-x]').onclick = m.close;
  m.el.querySelector('[data-ok]').onclick = async () => {
    try {
      const { api } = await import('./core.js');
      await api(`/taxonomy/${etype}/${eid}/tags`, { method: 'PUT', body: JSON.stringify({ tag_ids: ctl.getSelected() }) });
      m.close(); toast('分类已保存', 'ok'); if (onSaved) onSaved();
    } catch (e) { toast(esc(e.message), 'err'); }
  };
  return m;
}
