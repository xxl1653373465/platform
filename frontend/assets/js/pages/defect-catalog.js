/* ============================================================
   02A 缺陷分类页签（catalog）· v3.43 从 defect.js mount 闭包抽出
   ------------------------------------------------------------
   分类/定义/类型的增删改查 + 分页 + 刷新。工厂 makeCatalog(ctx)：
   DEFS/CAT 为共享数组引用（refreshCatalog 原地 mutate）；initialGroups
   为初始分类；$ 为 mount 局部查询助手。GROUPS/catGroup 两个可变态仅本簇
   消费，内部持有。返回 { renderCatalog, refreshCatalog }，renderCatalog
   由 defect.js 的 renderAll 调用。core/ui 函数直接 import。
   ============================================================ */
import { get, post, patch, del, esc, toast, modal, paginate, pagerHTML, bindPager, resetPager } from '../core.js';
import { applyGates } from '../ui.js';

export function makeCatalog({ DEFS, CAT, initialGroups, $ }) {
  const safeColor = c => /^#[0-9a-fA-F]{3,8}$/.test(c || '') ? c : '#6b7280';
  let GROUPS = initialGroups || [];
  /* ================= v3.25 缺陷分类页签：横向分类 + 分页 ================= */
  let catGroup = GROUPS.length ? GROUPS[0].code : 'A';  // 当前选中分类

  function renderCatalog() {
    const box = $('#df-catalog-body'); if (!box) return;
    const execBox = $('#df-catalog-exec');
    // ---- 横向分类标签栏 ----
    const tabsHTML = GROUPS.map(g => {
      const cnt = DEFS.filter(x => x.group === g.code).length;
      const active = g.code === catGroup;
      const col = safeColor(g.color);
      return `<button class="btn sm ${active ? '' : 'ghost'}" data-cat-tab="${esc(g.code)}"
        style="${active ? `background:${col};color:#fff;border-color:${col}` : `border-color:${col}66;color:${col}`}">
        ${esc(g.name)}<span style="opacity:.7;margin-left:4px;font-size:11px">${cnt}</span></button>`;
    }).join('');
    const curGroup = GROUPS.find(g => g.code === catGroup) || GROUPS[0] || { code: 'A', name: '未分类', color: '#6b7280', kind: 'defect' };
    const curCol = safeColor(curGroup.color);
    const its = DEFS.filter(x => x.group === catGroup);
    // ---- 分页 ----
    const pg = paginate(its, 'dfcat', 6);
    const cardsHTML = pg.pageItems.map(x => `<div class="card" style="border-left:3px solid ${curCol};padding:12px">
      <div class="flex items-center gap8 mb6">
        <b style="font-size:14px">${esc(x.name)}</b>
        ${x.covered ? '<span class="chip green" style="font-size:11px">可识别</span>' : '<span class="chip" style="font-size:11px;background:var(--line-2,#f3f4f6);color:var(--muted,#6b7280)">待接入</span>'}
        ${x.kind === 'feature' ? '<span class="chip teal" style="font-size:11px">特征</span>' : ''}
        <span style="margin-left:auto;display:flex;gap:4px">
          <button class="btn xs ghost" data-def-edit="${esc(x.key)}" title="编辑">✎</button>
          ${x.builtin ? '' : `<button class="btn xs ghost" data-def-del="${esc(x.key)}" title="删除" style="color:#ef4444">✕</button>`}
        </span>
      </div>
      <div class="muted" style="font-size:12px;line-height:1.5;margin-bottom:6px">${esc(x.definition || '')}</div>
      ${x.criteria ? `<div style="font-size:12px;margin-bottom:4px"><b>判据：</b><code style="font-size:11px;background:var(--panel,#f8fafc);padding:1px 4px;border-radius:3px">${esc(x.criteria)}</code></div>` : ''}
      ${x.cause ? `<div style="font-size:12px;margin-bottom:4px"><b>成因：</b>${esc(x.cause)}</div>` : ''}
      ${x.impact ? `<div style="font-size:12px;margin-bottom:4px;color:var(--amber,#b45309)"><b>影响：</b>${esc(x.impact)}</div>` : ''}
      <div style="font-size:12px;margin-bottom:4px"><b>处理技术族：</b><span class="chip blue" style="font-size:11px">${esc(x.family)}</span></div>
      <div style="font-size:11px;color:var(--muted,#6b7280);margin-bottom:4px"><b>工具：</b>${esc(x.tools_text || '')}</div>
      ${x.covered && x.methods.length ? `<div style="font-size:11px;margin-top:6px;padding-top:6px;border-top:1px solid var(--line,#e5e7eb)">
        <b>平台方法（${x.methods.length}）：</b>${x.methods.map(m => `<span class="chip ${m.default ? 'teal' : ''}" style="font-size:10px;margin:2px">${esc(m.name)}${m.default ? ' ★' : ''}</span>`).join('')}
      </div>` : ''}
    </div>`).join('');

    box.innerHTML = `
      <div class="flex items-center gap6 mb12" style="flex-wrap:wrap">
        ${tabsHTML}
        <button class="btn sm ghost" id="df-group-add" style="border-style:dashed">＋ 新增分类</button>
        <span style="margin-left:auto;display:flex;gap:6px">
          <button class="btn xs ghost" id="df-group-edit" title="编辑当前分类">✎ 分类</button>
          ${curGroup.builtin ? '' : '<button class="btn xs ghost" id="df-group-del" style="color:#ef4444" title="删除当前分类">✕ 分类</button>'}
          <button class="btn sm" id="df-def-add">＋ 新增定义</button>
        </span>
      </div>
      <div class="muted mb8" style="font-size:12px">${esc(curGroup.name)} · ${its.length} 项 · ${curGroup.kind === 'feature' ? '特征（非缺陷）' : '缺陷'}</div>
      ${its.length ? `<div class="grid" style="grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:10px">${cardsHTML}</div>
      ${pagerHTML(pg, 'dfcat')}` : '<div class="muted" style="padding:20px;text-align:center">该分类暂无条目，点击「＋ 新增定义」添加</div>'}`;

    // ---- 执行层表格（同样按选中分类过滤） ----
    if (execBox) {
      const ts = CAT.filter(t => t.category === catGroup);
      execBox.innerHTML = `<div class="flex mb10"><button class="btn sm" id="df-type-add">＋ 新增类型</button></div>` +
        (ts.length ? `<table class="pf-tbl"><thead><tr><th>缺陷类型</th><th>识别模型</th><th>方法数</th><th>默认方法</th><th>影响</th><th style="width:70px">操作</th></tr></thead><tbody>
          ${ts.map(t => `<tr><td><b>${esc(t.name)}</b></td><td class="muted">${esc(t.model)}</td><td>${t.methods.length}</td>
            <td>${t.defaults.map(d => `<span class="chip teal" style="font-size:10px">${esc(d)}</span>`).join(' ')}</td>
            <td class="muted" style="font-size:12px">${esc(t.impact)}</td>
            <td><button class="btn xs ghost" data-type-edit="${esc(t.key)}">✎</button>${t.builtin ? '' : `<button class="btn xs ghost" data-type-del="${esc(t.key)}" style="color:#ef4444">✕</button>`}</td></tr>`).join('')}
        </tbody></table>` : '<div class="muted" style="padding:12px">该分类下暂无执行层类型</div>');
    }

    // ---- 事件绑定 ----
    box.querySelectorAll('[data-cat-tab]').forEach(b => b.onclick = () => { catGroup = b.dataset.catTab; resetPager('dfcat'); renderCatalog(); });
    $('#df-group-add') && ($('#df-group-add').onclick = () => openGroupEdit(null));
    $('#df-group-edit') && ($('#df-group-edit').onclick = () => openGroupEdit(curGroup));
    $('#df-group-del') && ($('#df-group-del').onclick = async () => {
      if (!confirm(`确认删除分类「${curGroup.name}」？`)) return;
      try { await del('/defect/groups/' + encodeURIComponent(curGroup.code)); toast('已删除', 'ok'); catGroup = GROUPS[0]?.code || 'A'; await refreshCatalog(); } catch (e) { toast(e.message, 'err'); }
    });
    $('#df-def-add') && ($('#df-def-add').onclick = () => openDefEdit(null));
    $('#df-type-add') && ($('#df-type-add').onclick = () => openTypeEdit(null));
    box.querySelectorAll('[data-def-edit]').forEach(b => b.onclick = () => openDefEdit(DEFS.find(x => x.key === b.dataset.defEdit)));
    box.querySelectorAll('[data-def-del]').forEach(b => b.onclick = async () => {
      if (!confirm('确认删除该定义？')) return;
      try { await del('/defect/definitions/' + encodeURIComponent(b.dataset.defDel)); toast('已删除', 'ok'); await refreshCatalog(); } catch (e) { toast(e.message, 'err'); }
    });
    execBox && execBox.querySelectorAll('[data-type-edit]').forEach(b => b.onclick = () => openTypeEdit(CAT.find(t => t.key === b.dataset.typeEdit)));
    execBox && execBox.querySelectorAll('[data-type-del]').forEach(b => b.onclick = async () => {
      if (!confirm('确认删除该类型？')) return;
      try { await del('/defect/types/' + encodeURIComponent(b.dataset.typeDel)); toast('已删除', 'ok'); await refreshCatalog(); } catch (e) { toast(e.message, 'err'); }
    });
    bindPager(box, 'dfcat', () => renderCatalog());
  }

  async function refreshCatalog() {
    try {
      const [r1, r2] = await Promise.all([get('/defect/methods'), get('/defect/definitions')]);
      CAT.length = 0; CAT.push(...r1.items);
      DEFS.length = 0; DEFS.push(...r2.items);
      GROUPS = r2.groups || GROUPS;
      if (!GROUPS.find(g => g.code === catGroup)) catGroup = GROUPS[0]?.code || 'A';
      renderCatalog();
    } catch (e) { toast('刷新目录失败: ' + e.message, 'err'); }
  }

  /* ---- 分类编辑弹窗 ---- */
  function openGroupEdit(item) {
    const isNew = !item;
    const g = item || { code: '', name: '', kind: 'defect', color: '#6b7280' };
    /* v3.41 修复：core modal(html,{wide}) 收 HTML 字符串、返回 {el,close}，
       原对象式 {title,body,actions} 不被支持（渲染成 [object Object]）。
       改字符串式 + el.querySelector 接线（弹窗挂全局 #modals，不在 root 内）。 */
    const m = modal(`<h3>${isNew ? '新增分类' : '编辑分类 · ' + esc(g.name)}</h3>
      <div class="form-grid">
        <label>分类名称<input id="ge-name" value="${esc(g.name)}"></label>
        <label>类型<select id="ge-kind"><option value="defect" ${g.kind==='defect'?'selected':''}>缺陷</option><option value="feature" ${g.kind==='feature'?'selected':''}>特征</option></select></label>
        <label>颜色<input id="ge-color" type="color" value="${safeColor(g.color)}" style="height:36px;padding:2px"></label>
        ${isNew ? `<label>编码（可选，留空自动生成）<input id="ge-code" value="" placeholder="如 F"></label>` : ''}
      </div>
      <div class="pf-actions" style="justify-content:flex-end;margin-top:10px">
        <button class="btn" data-x>取消</button>
        <button class="btn primary" id="ge-save">${isNew ? '创建' : '保存'}</button></div>`);
    const el = m.el;
    el.querySelector('[data-x]').onclick = m.close;
    el.querySelector('#ge-save').onclick = async () => {
      const body = { name: el.querySelector('#ge-name').value.trim(), kind: el.querySelector('#ge-kind').value, color: el.querySelector('#ge-color').value };
      if (!body.name) { toast('名称不能为空', 'warn'); return; }
      if (isNew && el.querySelector('#ge-code') && el.querySelector('#ge-code').value.trim()) body.code = el.querySelector('#ge-code').value.trim();
      try {
        if (isNew) { const r = await post('/defect/groups', body); catGroup = r.code; }
        else await patch('/defect/groups/' + g.code, body);
        toast(isNew ? '已创建' : '已保存', 'ok'); m.close(); await refreshCatalog();
      } catch (e) { toast(e.message, 'err'); }
    };
    applyGates(el);
  }

  /* ---- 定义编辑弹窗 ---- */
  function openDefEdit(item) {
    const isNew = !item;
    const d = item || { key: '', group: catGroup, name: '', definition: '', criteria: '', cause: '', impact: '', family: '', tools_text: '', maps_to: '' };
    /* v3.41 修复：同 openGroupEdit，对象式 modal → 字符串式 + el.querySelector。 */
    const m = modal(`<h3>${isNew ? '新增缺陷/特征定义' : '编辑定义 · ' + esc(d.name)}</h3>
      <div class="form-grid">
        <label>名称<input id="de-name" value="${esc(d.name)}"></label>
        <label>所属分类<select id="de-group">${GROUPS.map(g => `<option value="${esc(g.code)}" ${d.group===g.code?'selected':''}>${esc(g.name)}</option>`).join('')}</select></label>
        <label>定义<textarea id="de-def" rows="2">${esc(d.definition||'')}</textarea></label>
        <label>判据<input id="de-criteria" value="${esc(d.criteria||'')}"></label>
        <label>产生原因<input id="de-cause" value="${esc(d.cause||'')}"></label>
        <label>影响机理<textarea id="de-impact" rows="2">${esc(d.impact||'')}</textarea></label>
        <label>处理技术族<input id="de-family" value="${esc(d.family||'')}"></label>
        <label>代表工具/命令<input id="de-tools" value="${esc(d.tools_text||'')}"></label>
        <label>映射平台类型<select id="de-maps"><option value="">（无）</option>${CAT.map(t => `<option value="${esc(t.key)}" ${d.maps_to===t.key?'selected':''}>${esc(t.name)}</option>`).join('')}</select></label>
      </div>
      <div class="pf-actions" style="justify-content:flex-end;margin-top:10px">
        <button class="btn" data-x>取消</button>
        <button class="btn primary" id="de-save">${isNew ? '创建' : '保存'}</button></div>`);
    const el = m.el;
    el.querySelector('[data-x]').onclick = m.close;
    el.querySelector('#de-save').onclick = async () => {
      const body = { name: el.querySelector('#de-name').value.trim(), group: el.querySelector('#de-group').value,
        definition: el.querySelector('#de-def').value, criteria: el.querySelector('#de-criteria').value,
        cause: el.querySelector('#de-cause').value, impact: el.querySelector('#de-impact').value,
        family: el.querySelector('#de-family').value, tools_text: el.querySelector('#de-tools').value, maps_to: el.querySelector('#de-maps').value };
      if (!body.name) { toast('名称不能为空', 'warn'); return; }
      try {
        if (isNew) await post('/defect/definitions', body);
        else await patch('/defect/definitions/' + d.key, body);
        toast(isNew ? '已创建' : '已保存', 'ok'); m.close(); await refreshCatalog();
      } catch (e) { toast(e.message, 'err'); }
    };
    applyGates(el);
  }

  /* ---- 类型编辑弹窗 ---- */
  function openTypeEdit(item) {
    const isNew = !item;
    const t = item || { key: '', category: catGroup, name: '', model: '', impact: '', methods: [] };
    const methodsHTML = (t.methods || []).map((m, i) => `<div class="flex gap6 mb4" data-mrow="${i}">
      <input style="flex:2" placeholder="方法名" value="${esc(m.name)}" data-mname>
      <input style="flex:3" placeholder="说明" value="${esc(m.desc||'')}" data-mdesc>
      <label style="flex:0 0 auto;display:flex;align-items:center;gap:3px;font-size:12px"><input type="checkbox" data-mdef ${m.default?'checked':''}>默认</label>
      <button class="btn xs ghost" data-mdel style="color:#ef4444">✕</button>
    </div>`).join('');
    /* v3.41 修复：同 openGroupEdit，对象式 modal → 字符串式 + el.querySelector。
       弹窗后「添加方法/删除方法」接线一并改用 el 查询（原 $('#te-madd') 查 root 得 null）。 */
    const m = modal(`<h3>${isNew ? '新增缺陷类型' : '编辑类型 · ' + esc(t.name)}</h3>
      <div class="form-grid">
        <label>名称<input id="te-name" value="${esc(t.name)}"></label>
        <label>分类<select id="te-cat">${GROUPS.filter(g=>g.kind==='defect').map(g => `<option value="${esc(g.code)}" ${t.category===g.code?'selected':''}>${esc(g.name)}</option>`).join('')}</select></label>
        <label>识别模型名<input id="te-model" value="${esc(t.model||'')}"></label>
        <label>影响<input id="te-impact" value="${esc(t.impact||'')}"></label>
      </div>
      <div class="mt10"><b style="font-size:13px">处理方法</b><button class="btn xs ml8" id="te-madd">＋ 添加方法</button></div>
      <div id="te-methods" class="mt6">${methodsHTML}</div>
      <div class="pf-actions" style="justify-content:flex-end;margin-top:10px">
        <button class="btn" data-x>取消</button>
        <button class="btn primary" id="te-save">${isNew ? '创建' : '保存'}</button></div>`);
    const el = m.el;
    el.querySelector('[data-x]').onclick = m.close;
    el.querySelector('#te-save').onclick = async () => {
      const methods = [...el.querySelector('#te-methods').querySelectorAll('[data-mrow]')].map(row => ({
        name: row.querySelector('[data-mname]').value.trim(),
        desc: row.querySelector('[data-mdesc]').value.trim(),
        default: row.querySelector('[data-mdef]').checked,
      })).filter(x => x.name);
      const body = { name: el.querySelector('#te-name').value.trim(), category: el.querySelector('#te-cat').value,
        model: el.querySelector('#te-model').value, impact: el.querySelector('#te-impact').value, methods };
      if (!body.name) { toast('名称不能为空', 'warn'); return; }
      try {
        if (isNew) await post('/defect/types', body);
        else await patch('/defect/types/' + t.key, body);
        toast(isNew ? '已创建' : '已保存', 'ok'); m.close(); await refreshCatalog();
      } catch (e) { toast(e.message, 'err'); }
    };
    const mbox = el.querySelector('#te-methods');
    el.querySelector('#te-madd').onclick = () => {
      const div = document.createElement('div');
      div.className = 'flex gap6 mb4'; div.dataset.mrow = mbox.children.length;
      div.innerHTML = `<input style="flex:2" placeholder="方法名" data-mname><input style="flex:3" placeholder="说明" data-mdesc><label style="flex:0 0 auto;display:flex;align-items:center;gap:3px;font-size:12px"><input type="checkbox" data-mdef>默认</label><button class="btn xs ghost" data-mdel style="color:#ef4444">✕</button>`;
      mbox.appendChild(div);
      div.querySelector('[data-mdel]').onclick = () => div.remove();
    };
    mbox.querySelectorAll('[data-mdel]').forEach(b => b.onclick = () => b.closest('[data-mrow]').remove());
    applyGates(el);
  }
  return { renderCatalog, refreshCatalog };
}
