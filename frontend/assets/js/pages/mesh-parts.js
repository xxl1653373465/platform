/* ============================================================
   02 网格生成 · 分部件 part 簇（v3.47 自 mesh.js mount 闭包抽出）
   ------------------------------------------------------------
   模型/数模勾选 · 批量识别 · 人工判定 · GridStar 标注回流 · 增量训练 ·
   训练轮询 · 版本管理 · 识别设置/详情/训练/目录弹窗。工厂 makeParts(ctx)：
   ctx 属性名与原 mount/页面闭包变量同名 → 簇内函数体逐字搬移零改动。
   D 为本体引用（part/train/trainTarget/verFocus/sandbox/corrections 原地写）；
   派生助手与 renderLoopbar/renderBadges 由编排器传入（依赖单向，无环）。
   返回 9 个被尾部接线/SSE/初始渲染调用的方法。core/ui/common 直接 import。
   ============================================================ */
import { get, post, patch, esc, toast, modal, confirmBox, onCleanup, fmtTime } from '../core.js';
import { applyGates, confBar, empty } from '../ui.js';
import { domStyle, num, chip, fmtSize, stChip, nowHM, DEMO_DIR } from './mesh-common.js';

export function makeParts({
  $, $$, setHTML, setText, root, D, geo,
  pModels, modelOf, selModels, filesOf, checkedFiles,
  judgeOf, judgeLabel, judgeCls, wrongOf, stats,
  confirmBlocked, totalPending, totalSamples,
  renderLoopbar, renderBadges,
}) {
      async function reloadPart() {
        try {
          const [p, c] = await Promise.all([get('/mesh/parts/batch'), get('/mesh/parts/corrections').catch(() => null)]);
          D.part = p;
          if (c) D.corrections = c.items || [];
          renderPart();
        } catch (e) { toast(esc(e.message), 'err'); }
      }

      /* ================= 分部件：模型 / 数模 ================= */
      /* v3.22：领域模型从「四行带徽标的列表」压成一行彩色勾选块，
         每块只显示名称 + 版本/精度 + 样本数，低频信息（启用态、预留域、待回流、版本按钮）
         统一进「训练与版本」弹窗。 */
      function renderModels() {
        setHTML('ms-models', pModels().map(m => {
          const on = D.part.selected.includes(m.model_id);
          return `<label class="df-set-kind ${on ? '' : 'off'}" style="${domStyle(m.model_id)}" title="${esc(m.domain)}领域 · ${esc(m.ver)} · ${num(m.samples)} 样本${m.pending ? ' · 待回流 +' + m.pending : ''}${m.reserved ? ' · 预留域' : ''}">
            <input type="checkbox" data-ms-pick="${esc(m.model_id)}" ${on ? 'checked' : ''} aria-label="选择 ${esc(m.name)}">
            <span class="sk-t"><b>${esc(m.name)}</b><i>${esc(m.ver)} · ${Number(m.acc || 0).toFixed(1)}%</i></span>
            <span class="sk-n">${num(m.samples)}<small>样本</small></span></label>`;
        }).join('') || empty('暂无领域模型登记'));
        setText('ms-sel-chip', `已选模型 ${D.part.selected.length}/${pModels().length}`);
        $$('[data-ms-pick]').forEach(cb => cb.onchange = async () => {
          const id = cb.dataset.msPick;
          const next = cb.checked ? [...new Set([...D.part.selected, id])] : D.part.selected.filter(x => x !== id);
          try { D.part = await patch('/mesh/parts/batch', { selected: next }); renderPart(); }
          catch (e) { toast(esc(e.message), 'err'); cb.checked = !cb.checked; }
        });
      }

      /* 主结论：两个大数字（与 02A 同版式） */
      function heroHTML() {
        const nf = (D.part.files || []).filter(f => f.exists).length;
        const s = stats();
        return `<div class="df-hero-nums two">
          <div class="hn files"><span class="hk">导入数模</span><span class="hv">${nf}<small>个</small></span></div>
          <div class="hn arrow">→</div>
          <div class="hn total"><span class="hk">识别出部件</span><span class="hv">${s.visible_parts || 0}<small>个 · ${selModels().length} 个领域</small></span></div>
        </div>`;
      }
      /* 4 个领域一张彩色卡：部件数 + 占比条，点进去看该领域的数模与部件清单 */
      function domSummaryHTML() {
        const ms = selModels();
        if (!ms.length) return '<div class="note">尚未识别：勾选领域模型与数模后点「开始分部件识别」。</div>';
        const rows = ms.map(m => {
          const fs = filesOf(m.model_id);
          const n = fs.reduce((k, f) => k + (f.identified ? (f.parts || []).length : 0), 0);
          return { m, n, nf: fs.length };
        }).filter(x => x.nf);
        if (!rows.length) return '<div class="note">所选领域下没有数模：在「识别设置」里勾选数模。</div>';
        const total = rows.reduce((k, x) => k + x.n, 0) || 1;
        return rows.map(x => `<div class="df-kind" data-ms-dom="${esc(x.m.model_id)}" style="${domStyle(x.m.model_id)}" title="点击查看该领域的数模与部件清单">
          <span class="dk-t"><b>${esc(x.m.name)}</b><i class="dk-bar"><u style="width:${Math.round(x.n / total * 100)}%"></u></i></span>
          <span class="dk-n">${x.n}<small>个部件</small></span></div>`).join('');
      }

      function renderFiles() {
        setHTML('ms-files', (D.part.files || []).map(f => {
          const m = modelOf(f.model), on = D.part.checked.includes(f.id);
          return `<div class="part-m">
            <input type="checkbox" data-ms-file="${esc(f.id)}" ${on ? 'checked' : ''} aria-label="选择 ${esc(f.name)}">
            <div class="pm-t"><b class="mono" style="font-size:10px">${esc(f.name)}</b>
              <span>${esc(f.title || '')} · ${esc(m.name || f.model)} · ${(f.parts || []).length || 4} 个部件${f.size ? ' · ' + fmtSize(f.size) : ''}</span>
              <em class="mono" style="font-size:8.4px;color:var(--faint,#9aa7b4);word-break:break-all" title="${esc(f.src)}">${esc(f.src)}</em></div>
            ${f.exists ? chip('真实文件', 'green') : chip('磁盘缺失', 'red')}
            ${f.identified ? chip(judgeLabel(f), judgeCls(f)) : chip('未识别', 'gray')}
            <button class="btn tiny" type="button" data-ms-one="${esc(f.id)}" ${f.exists ? '' : 'title="文件缺失，沙箱模式仍可验证流程"'}>单个数模识别</button></div>`;
        }).join('') || empty('未扫描到数模'));
        setText('ms-file-chip', `已选数模 ${checkedFiles().length}/${(D.part.files || []).length}`);
        $$('[data-ms-file]').forEach(cb => cb.onchange = async () => {
          const id = cb.dataset.msFile;
          const next = cb.checked ? [...new Set([...D.part.checked, id])] : D.part.checked.filter(x => x !== id);
          try { D.part = await patch('/mesh/parts/batch', { checked: next }); renderPart(); }
          catch (e) { toast(esc(e.message), 'err'); cb.checked = !cb.checked; }
        });
        $$('[data-ms-one]').forEach(b => b.onclick = () => runBatch([b.dataset.msOne]));
      }

      function renderBatch() {
        const b = D.part.batch || {}, s = stats();
        const pct = b.total ? Math.round(b.done / b.total * 100) : 0;
        const done = b.status === 'done';
        const dirEl = $('#ms-dir'); if (dirEl) dirEl.value = D.part.dir || '';
        setHTML('ms-path', `<span class="dot ${D.part.dir ? 'ok' : 'warn'}"></span>
          <code>数模目录：${esc(D.part.dir || '未选择')}</code>
          ${chip(`模型 ${D.part.selected.length}/${pModels().length}`, 'blue')}
          ${chip(`已选数模 ${checkedFiles().length}/${(D.part.files || []).length}`, 'gray')}
          ${chip('轮次 ' + ((D.part.round || 0) + 1), 'violet')}`);
        /* v3.22：进度区从「圆环 + 4 行说明」压成一行状态条，
           详细读数（目录/模型数/轮次/四宫格/批次日志）改由「识别详情」弹窗承载。 */
        setHTML('ms-progress', b.status === 'running'
          ? `<div class="progress-hero"><div class="ring" style="--p:${pct}"><div class="pc">${pct}%<small>识别中</small></div></div>
             <div class="ph-main"><div class="pt">${stChip('running')}${b.batch_id ? chip(b.batch_id, 'blue') : ''}</div>
               <div class="ps">已完成 ${b.done} / ${b.total} 个数模</div>
               <div class="pbar"><i style="width:${pct}%"></i></div></div></div>`
          : done
            ? `<div class="flex">${chip('识别完成', 'green')}${D.sandbox ? chip('沙箱口径', 'amber') : chip('真实 GridStar 分组', 'teal')}
                <span class="note">${b.done || 0} / ${b.total || 0} 个数模 · ${esc(b.elapsed || '—')}</span></div>`
            : `<div class="note">${D.part.dir ? '点「开始分部件识别」；识别对错由你逐个数模判定。' : '先「选择目录…」，再点「开始分部件识别」。'}</div>`);
        setHTML('ms-stats', [
          ['数模', `${b.done || 0}<small>/${b.total || 0}</small>`, '逐个识别', ''],
          ['部件', String(s.visible_parts || 0), '按所选模型', 'blue'],
          ['待人工确认', String(s.pending_files || 0), `识别有误 ${s.bad_files || 0}`, s.pending_files ? 'amber' : 'teal'],
          ['准确率', `${Number(b.accuracy || 0).toFixed(1)}<small>%</small>`, '按已处理部件置信度均值', 'violet'],
        ].map(x => `<div class="stat-tile ${x[3]}"><div class="st-k">${esc(x[0])}</div><div class="st-v">${x[1]}</div><div class="st-s">${esc(x[2])}</div></div>`).join(''));
        setHTML('ms-log', (D.part.log || []).slice(0, 12).map(e =>
          `<div class="evt"><span class="t">${esc(e.t)}</span><span class="ty ${esc(e.ty)}">${esc(e.ty)}</span><span class="m">${esc(e.m)}</span></div>`).join('')
          || '<div class="note" style="padding:8px">暂无批次日志</div>');
        const run = $('#ms-run');
        if (run) {
          run.disabled = !D.part.dir || !D.part.selected.length || !checkedFiles().length || b.status === 'running';
          run.title = !D.part.selected.length ? '先勾选至少 1 个领域模型'
            : !checkedFiles().length ? '先在「识别设置」里勾选至少 1 个数模' : '';
        }
      }

      function renderResults() {
        const s = stats();
        setText('ms-result-chip', `${(D.part.files || []).length} 个数模 · ${s.visible_parts || 0} 个部件 · 待人工确认 ${s.pending_files || 0}`);
        setHTML('ms-hero', heroHTML());
        setHTML('ms-dom-summary', domSummaryHTML());
        $$('#ms-dom-summary [data-ms-dom]').forEach(c => c.onclick = () => openIdentDetail(c.dataset.msDom));
        /* v3.22：常驻 7 个胶囊压成「只报异常」——一切正常时这一行是空的，不占版面。 */
        setHTML('ms-agg', [
          s.pending_files ? chip(`待你确认 ${s.pending_files} 个数模`, 'amber') : '',
          s.bad_files ? chip(`识别有误 ${s.bad_files}`, 'red') : '',
          s.wrong_parts ? chip(`待标注部件 ${s.wrong_parts}`, 'amber') : '',
          D.part.confirmed ? chip('已确认放行', 'green') : '',
        ].join(''));

        const blocks = selModels().map(m => {
          const fs = filesOf(m.model_id);
          if (!fs.length) return '';
          return `<div class="pt-dom" style="${domStyle(m.model_id)}"><div class="pt-dom-h"><b>${esc(m.name)}</b>
            ${chip(`${m.ver} · ${Number(m.acc || 0).toFixed(1)}%`, 'blue')}
            <span class="note">${fs.length} 个数模 · ${fs.reduce((k, f) => k + (f.identified ? (f.parts || []).length : 0), 0)} 个部件</span></div>
            ${fs.map(f => {
              if (!f.identified) return `<div class="part-file"><div class="pm-head"><div class="ph-t"><b>${esc(f.name)}</b>
                <span>${esc(f.title || '')} · 尚未识别</span></div>${chip('未识别', 'gray')}<span class="grow"></span>
                <button class="btn tiny" type="button" data-ms-one2="${esc(f.id)}">识别此数模</button></div></div>`;
              const j = judgeOf(f), bad = j === 'bad' || j === 'fixed', wrong = wrongOf(f);
              return `<div class="part-file" data-ms-judge="${esc(j)}">
                <div class="pm-head"><div class="ph-t"><b>${esc(f.name)}</b>
                  <span>${esc(f.title || '')} · ${(f.parts || []).length} 个部件${f.degraded ? ' · 分组缺失' : ''}</span></div>
                  ${chip(wrong ? '待标注 ' + wrong : judgeLabel(f), wrong ? 'amber' : judgeCls(f))}
                  <span class="grow"></span>
                  <span class="pt-judge-btns">
                    <button class="btn tiny ${j === 'ok' ? 'on' : ''}" type="button" data-ms-j="ok" data-ms-jf="${esc(f.id)}">识别正确</button>
                    <button class="btn tiny ${j === 'bad' ? 'on' : ''}" type="button" data-ms-j="bad" data-ms-jf="${esc(f.id)}">识别有误</button>
                  </span>
                  ${bad ? `<button class="btn tiny primary" type="button" data-ms-anno="${esc(f.id)}">调起 GridStar 标注 ⚒</button>` : ''}
                </div>
                <div>${(f.parts || []).map(p => `<div class="pm-row">
                  <div class="pr-t"><b>${esc(p.name)}${p.label && p.label !== p.name ? ' → ' + esc(p.label) : ''}</b>
                    <em>${esc(m.name)}${p.group ? ' · 分组 ' + esc(p.group) : ''}</em></div>
                  ${confBar(p.conf)}
                  ${chip(p.status === 'corrected' ? '已标注' : p.status === 'wrong' ? '待标注' : '待人工判定',
                    p.status === 'corrected' ? 'green' : p.status === 'wrong' ? 'amber' : 'gray')}
                  ${bad ? `<button class="btn tiny" type="button" data-ms-one-part="${esc(f.id)}|${esc(p.name)}">在 GridStar 标注此部件</button>` : ''}
                </div>`).join('')}</div>
                ${f.note ? `<div class="note" style="padding:6px 11px;border-top:1px dashed var(--line-2,#edf1f6)">${esc(f.note)}</div>` : ''}
              </div>`;
            }).join('')}</div>`;
        }).join('');
        setHTML('ms-results', blocks || empty('当前未勾选任何领域模型，或所选领域下没有数模'));

        $$('[data-ms-j]').forEach(b => b.onclick = () => setJudge(b.dataset.msJf, b.dataset.msJ));
        $$('[data-ms-anno]').forEach(b => b.onclick = () => openAnnotate(b.dataset.msAnno, null));
        $$('[data-ms-one-part]').forEach(b => b.onclick = () => { const [fid, pn] = b.dataset.msOnePart.split('|'); openAnnotate(fid, pn); });
        $$('[data-ms-one2]').forEach(b => b.onclick = () => runBatch([b.dataset.msOne2]));

        const blocked = confirmBlocked();
        const btn = $('#ms-confirm');
        if (btn) { btn.disabled = !!blocked; btn.title = blocked; }
        setText('ms-confirm-note', blocked || '全部数模已人工确认识别正确，可进入表面网格');
        const again = $('#ms-again'); if (again) again.disabled = !stats().identified_files;
        const incr = $('#ms-incr');
        if (incr) {
          incr.disabled = !stats().identified_files;
          incr.title = stats().identified_files ? '只重跑新增/待复核数模，已有人工判定保留'
            : '先做一次分部件识别后才能增量识别';
        }
      }

      function renderLoop() {
        const m = modelOf(D.trainTarget);
        setText('ms-loop-chip', `待回流 ${totalPending()} 条`);
        /* 入口按钮上标出待回流条数，有样本才提示去训练 */
        const tb = $('#ms-train-open');
        if (tb) {
          tb.textContent = totalPending() ? `训练与版本 ⚒ +${totalPending()}` : '训练与版本 ⚒';
          tb.classList.toggle('violet', !!totalPending());
        }
        setHTML('ms-loop', [
          ['批量识别', `${(D.part.files || []).length} 数模 / ${D.part.selected.length} 模型`],
          ['人工纠错', `待回流 ${totalPending()} 条`],
          ['样本库', `${num(totalSamples())} 条`],
          ['增量训练', D.train.status === 'running' ? `进行中 ${Math.round(D.train.pct)}%` : '就绪'],
          ['新版本', pModels().map(x => x.ver).join(' · ')],
        ].map((x, i) => `${i ? '<span class="pt-arw">→</span>' : ''}<div class="pt-step"><span class="n">${i + 1}</span><div><b>${esc(x[0])}</b><em>${esc(x[1])}</em></div></div>`).join(''));

        setHTML('ms-sample-table', '<thead><tr><th>模型</th><th>版本</th><th>样本</th><th>待回流</th><th>精度</th><th>状态</th><th>操作</th></tr></thead><tbody>' +
          pModels().map(x => `<tr><td><b>${esc(x.name)}</b><div class="note">${esc(x.domain)}</div></td>
            <td class="mono">${esc(x.ver)}</td><td class="num">${num(x.samples)}</td>
            <td class="num" style="color:${x.pending ? '#7d4c00' : '#7b8a99'}">${x.pending ? '+' + x.pending : '0'}</td>
            <td class="num">${Number(x.acc || 0).toFixed(1)}%</td>
            <td>${chip(x.active ? '已启用' : '未启用', x.active ? 'green' : 'gray')}</td>
            <td><button class="btn tiny ${x.model_id === D.trainTarget ? 'on' : ''}" type="button" data-ms-target="${esc(x.model_id)}">设为训练目标</button></td></tr>`).join('') + '</tbody>');
        $$('[data-ms-target]').forEach(b => b.onclick = () => { D.trainTarget = b.dataset.msTarget; renderLoop(); });

        const sel = $('#ms-train-model');
        if (sel) {
          sel.innerHTML = pModels().map(x => `<option value="${esc(x.model_id)}" ${x.model_id === D.trainTarget ? 'selected' : ''}>${esc(x.name)}</option>`).join('');
          sel.onchange = () => { D.trainTarget = sel.value; renderLoop(); };
        }
        setText('ms-train-note', D.train.status === 'running' ? '训练中…'
          : m.pending ? `待回流 ${m.pending} 条 · 基线 ${m.ver} · 精度 ${Number(m.acc || 0).toFixed(1)}%`
          : `${m.name || '该模型'} 暂无待回流样本：请先判「识别有误」并标注错误部件`);
        const ts = $('#ms-train-start'); if (ts) ts.disabled = D.train.status === 'running' || !m.pending;
        const bar = $('#ms-train-bar'); if (bar) bar.style.width = (D.train.pct || 0) + '%';
        setText('ms-train-state', D.train.status === 'running' ? `训练中 ${Math.round(D.train.pct)}%` : `待训练 ${totalPending()} 条`);
        setHTML('ms-train-log', (D.train.log || []).slice(0, 10).map(e =>
          `<div class="evt"><span class="t">${esc(e.t)}</span><span class="ty ${esc(e.ty)}">${esc(e.ty)}</span><span class="m">${esc(e.m)}</span></div>`).join('')
          || '<div class="note" style="padding:8px">暂无训练日志</div>');

        setHTML('ms-anno-table', '<thead><tr><th>时间</th><th>数模</th><th>部件</th><th>判定</th><th>回流模型</th><th>状态</th></tr></thead><tbody>' +
          (D.corrections.length ? D.corrections.slice(0, 10).map(a => `<tr>
            <td class="mono">${esc(fmtTime(a.updated_at))}</td><td class="mono">${esc(a.file)}</td>
            <td>${esc(a.part)} → ${esc(a.label)}</td><td class="note">${esc((a.issue || '').replace(/^\[[^\]]+\]\s*/, ''))}</td>
            <td>${esc(modelOf(a.model).name || a.model || '—')}</td>
            <td>${chip(a.refluxed ? '已训练消费' : '待回流', a.refluxed ? 'green' : 'amber')}</td></tr>`).join('')
            : '<tr><td colspan="6" class="note">暂无回流记录</td></tr>') + '</tbody>');
      }

      function versionRows(m) {
        return (m.versions || []).map(v => `<tr>
          <td class="mono">${esc(v.ver)}</td><td class="num">${Number(v.acc || 0).toFixed(1)}%</td>
          <td class="num">${Number(v.f1 || 0).toFixed(3)}</td><td class="num">${num(v.samples)}</td>
          <td>${chip(v.status === 'active' ? '启用中' : v.status === 'history' ? '已归档' : v.status, v.status === 'active' ? 'green' : 'gray')}</td>
          <td class="mono">${esc(v.date || '—')}</td>
          <td>${v.status === 'active'
            ? `<button class="btn tiny" type="button" data-ms-vdis="${esc(v.version_id)}">停用</button>`
            : `<button class="btn tiny" type="button" data-ms-ven="${esc(v.version_id)}">启用</button>
               <button class="btn tiny" type="button" data-ms-vrb="${esc(v.version_id)}">回滚到此版</button>`}</td></tr>`).join('')
          || '<tr><td colspan="7" class="note">暂无版本</td></tr>';
      }
      function renderVersions() {
        const sel = $('#ms-ver-model');
        if (sel) {
          sel.innerHTML = pModels().map(m => `<option value="${esc(m.model_id)}" ${m.model_id === D.verFocus ? 'selected' : ''}>${esc(m.name)}</option>`).join('');
          sel.onchange = () => { D.verFocus = sel.value; renderVersions(); };
        }
        const m = modelOf(D.verFocus);
        setHTML('ms-version-table', '<thead><tr><th>版本</th><th>精度</th><th>F1</th><th>样本</th><th>状态</th><th>训练日期</th><th>操作</th></tr></thead><tbody>' + versionRows(m) + '</tbody>');
        setText('ms-ver-count', `${m.name || '—'} · ${(m.versions || []).length} 个版本`);
        bindVersionOps($('#ms-version-table'));
      }
      function bindVersionOps(scope) {
        if (!scope) return;
        const act = async (vid, op, label) => {
          try {
            await post(`/models/${encodeURIComponent(vid)}/${op}`, {});
            toast(`${label}成功：${vid}`, 'ok');
            await reloadPart();
          } catch (e) { toast(esc(e.message), 'err'); }
        };
        scope.querySelectorAll('[data-ms-ven]').forEach(b => b.onclick = () => act(b.dataset.msVen, 'enable', '启用'));
        scope.querySelectorAll('[data-ms-vdis]').forEach(b => b.onclick = () => act(b.dataset.msVdis, 'disable', '停用'));
        scope.querySelectorAll('[data-ms-vrb]').forEach(b => b.onclick = async () => {
          if (!await confirmBox('回滚版本', `将启用 ${esc(b.dataset.msVrb)}，同模型其余版本归档。确认回滚？`)) return;
          act(b.dataset.msVrb, 'rollback', '回滚');
        });
        applyGates(scope);
      }

      function renderUpstream() {
        const box = $('#ms-upstream');
        if (!box) return;
        if (!D.cleanFiles.length) { box.innerHTML = ''; return; }
        const names = D.cleanFiles.map(x => typeof x === 'string' ? x : (x.name || x.file || '')).filter(Boolean);
        box.innerHTML = `<section class="card" style="border-color:var(--teal,#8ac6c9);background:var(--teal-soft,#f7fdfd);margin-bottom:10px">
          <div class="card-body tight"><div class="toolbar"><div><b>已接收 02A 干净数模 ${names.length} 个</b>
            <div class="note">水密 / 自由边检查已通过，可跳过重复水密（仍会校验）；列表：${esc(names.join('、'))}</div>
            <div class="note mono">${esc(D.cleanDir || D.part.dir)}</div></div>
            <span class="grow"></span>${chip('可跳过重复水密', 'teal')}</div></div></section>`;
      }

      function renderPart() {
        renderUpstream(); renderModels(); renderFiles(); renderBatch();
        renderResults(); renderLoop(); renderVersions(); renderLoopbar(); renderBadges();
        applyGates(root);
      }

      /* ---------- 分部件动作 ---------- */
      async function runBatch(ids) {
        if (!D.part.dir) { toast('先选择数模目录。', 'warn'); return; }
        if (!D.part.selected.length) { toast('至少勾选一个领域识别模型。', 'warn'); return; }
        if (!ids && !checkedFiles().length) { toast('没有可识别的数模：请勾选数模，并确认其领域模型已勾选。', 'warn'); return; }
        const run = $('#ms-run'); if (run) run.disabled = true;
        try {
          D.part = await post('/mesh/parts/batch/run', { file_ids: ids || [], sandbox: D.sandbox });
          toast(`分部件识别完成：${D.part.batch.done} 个数模 / ${stats().visible_parts} 个部件。请人工判定识别是否正确。`, 'ok');
          await reloadPart();
        } catch (e) {
          toast(esc(e.message), 'err');
          if (e.code === 'SERVICE_UNAVAILABLE') toast('GridStar 未连接：可切换「沙箱」模式先验证流程。', 'warn');
          if (run) run.disabled = false;
        }
      }
      async function setJudge(fid, v) {
        try {
          const r = await post('/mesh/parts/batch/judge', { file_id: fid, verdict: v });
          if (r.judge === 'bad') toast('已判「识别有误」：点该数模的「调起 GridStar 标注」，在 GridStar 内改分组后读回并保存回流。', 'warn');
          else if (r.judge === 'ok') toast('已确认「识别正确」；全部数模确认后可一键进入表面网格。', 'ok');
          else toast('已撤销该数模的人工判定。', 'warn');
          await reloadPart();
        } catch (e) { toast(esc(e.message), 'err'); }
      }
      /* ============================================================
         部件识别的标注工具 = GridStar（用户 2026-12-02 权威口径）
         平台不自建标注画布，只负责：调起 GridStar → 给出分组标注指引 →
         读回分组 → 保存回流 parts 域数据集。
         与缺陷识别不同：缺陷用的是平台自建轻交互示例工具（defect-annotate.js）。
         ============================================================ */
      async function openAnnotate(fid, partName) {
        const f = (D.part.files || []).find(x => x.id === fid);
        if (!f) return;
        // 幂等：平台 modal() 是 append 式可堆叠（confirmBox 依赖），重复点击会叠出多个同名弹窗，
        // 导致 getElementById 命中旧弹窗、新弹窗的读回提示看不到。这里先关同类旧弹窗再开。
        // 注意：清理必须紧邻 modal()、位于所有 await 之后，否则连点时会在「还没有弹窗」时
        // 各自清理一遍，await 返回后照样叠 N 个（defect-annotate.js 踩过这个坑）。
        document.querySelectorAll('#modals .pf-overlay').forEach(w => {
          const h = w.querySelector('h3');
          if (h && h.textContent.trim() === '调起 GridStar 标注工具') w.remove();
        });
        const labels = D.part.part_labels || [];
        const target = partName ? (f.parts || []).find(p => p.name === partName)
          : (f.parts || []).find(p => p.status === 'wrong') || (f.parts || [])[0];
        const m = modal(`<h3>调起 GridStar 标注工具</h3>
          <div class="pf-sub" style="margin-bottom:8px">${esc(f.name)} · 部件识别的标注工具就是 GridStar 本体，平台只负责调起与回填。</div>
          <div id="gs-launch-box"><div class="note">正在拉起 GridStar（1313）与 FastMCP（5656）…</div></div>
          <div class="pf-actions" style="justify-content:flex-end;margin-top:12px">
            <button class="btn" data-x>关闭</button></div>`, { wide: true });
        m.el.querySelector('[data-x]').onclick = m.close;
        const box = m.el.querySelector('#gs-launch-box');
        let launch = null;
        try {
          launch = await post('/mesh/parts/annotate/launch', { file_id: fid });
        } catch (e) {
          box.innerHTML = `<div class="gs-launch err"><div class="gs-launch-h"><b>调起失败</b>
            ${chip(e.code || 'ERROR', 'red')}</div><div class="note">${esc(e.message)}</div></div>`;
          return;
        }
        box.innerHTML = `<div class="gs-launch ${launch.launched ? 'ok' : 'err'}">
          <div class="gs-launch-h"><b>${launch.launched ? 'GridStar 已调起' : 'GridStar 未能调起'}</b>
            ${chip(launch.status, launch.launched ? 'green' : 'red')}
            ${chip('MCP ' + (launch.mcp_ready ? '就绪' : '未就绪'), launch.mcp_ready ? 'green' : 'amber')}
            <span class="note mono">${escLaunch(launch.endpoint)}</span></div>
          <ol class="gs-steps">${(launch.steps || []).map(s => `<li>${esc(s)}</li>`).join('')}</ol>
          <div class="gs-tools">${(launch.tools || []).map(t =>
            `<div class="gs-tool"><b>${esc(t.tool)}</b><span>${esc(t.purpose)}</span></div>`).join('')}</div>
          <div class="note mt8">${esc(launch.note || '')}</div>
        </div>
        <div class="toolbar mt10">
          <button class="btn small" type="button" id="gs-sync" ${launch.launched ? '' : 'disabled'}>读回 GridStar 分组 ↺</button>
          <span class="note" id="gs-sync-note">在 GridStar 内完成分组标注后点此读回</span>
        </div>
        <div class="form-grid-3 mt10">
          <label class="field"><span>要纠正的部件</span><select class="select" id="gs-part">
            ${(f.parts || []).map(p => `<option value="${esc(p.name)}" ${target && p.name === target.name ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}</select></label>
          <label class="field"><span>正确类别（19 类标准）</span><select class="select" id="gs-label">
            ${labels.map(n => `<option value="${esc(n)}">${esc(n)}</option>`).join('')}</select></label>
          <label class="field"><span>判定</span><select class="select" id="gs-verdict">
            <option value="label">类别标错</option><option value="false">误检</option><option value="miss">漏检</option></select></label>
        </div>
        <label class="field mt8"><span>标注备注</span><input class="input" id="gs-note" placeholder="例如：GridStar 中已把该面组移入弹翼分组"></label>
        <div class="note-line mt10"><span class="ic">✦</span><span>保存写入 <b>parts</b> 标注集（与缺陷识别 defect 数据集完全独立），回流对应领域模型，可立即增量训练。</span></div>
        <div class="pf-actions" style="justify-content:flex-end;margin-top:10px">
          <button class="btn primary" id="gs-save">保存标注并回流</button></div>`;

        m.el.querySelector('#gs-sync').onclick = async () => {
          try {
            const r = await post('/mesh/parts/annotate/sync', { file_id: fid });
            const noteEl = m.el.querySelector('#gs-sync-note');
            if (r.empty || !r.group_count) {
              // 真实空态：GridStar 未打开数模 / 未建分组。明确告知，不伪报读回成功
              noteEl.textContent = '读回 0 个分组：GridStar 当前未打开数模或尚未建装配分组';
              noteEl.title = r.note || '';
              let hint = m.el.querySelector('#gs-empty-hint');
              if (!hint) {
                hint = document.createElement('div');
                hint.id = 'gs-empty-hint';
                hint.className = 'note-line mt8';
                noteEl.closest('.toolbar').insertAdjacentElement('afterend', hint);
              }
              hint.innerHTML = `<span class="ic">✦</span><span>${esc(r.note || '')}</span>`;
              toast('GridStar 实时返回 0 个分组：请先在 GridStar 内打开数模并建装配分组，再读回。也可直接在下方登记纠正结论后保存回流。', 'warn');
            } else {
              noteEl.textContent = `读回 ${r.group_count} 个分组，匹配标准部件 ${r.matched_labels.length} 个`;
              noteEl.title = '';
              const hint = m.el.querySelector('#gs-empty-hint');
              if (hint) hint.remove();
              toast(`已读回 GridStar 分组：${r.group_count} 个（匹配 ${r.matched_labels.length} 个标准部件名）。`, 'ok');
            }
            await reloadPart();
          } catch (e) { toast(esc(e.message), 'err'); }
        };
        m.el.querySelector('#gs-save').onclick = async () => {
          const pn = m.el.querySelector('#gs-part').value;
          if (!pn) { toast('该数模没有可标注的部件，请先识别。', 'warn'); return; }
          try {
            const r = await post('/mesh/parts/correct', {
              file_id: fid, part: pn, verdict: m.el.querySelector('#gs-verdict').value,
              label: m.el.querySelector('#gs-label').value,
              note: m.el.querySelector('#gs-note').value.trim() || 'GridStar 标注回填',
            });
            m.close();
            toast(`标注已回流：${modelOf(r.model).name || r.model} 待回流 +1（当前 ${r.pending_samples}），可立即增量训练。`, 'ok');
            D.trainTarget = r.model;
            await reloadPart();
          } catch (e) { toast(esc(e.message), 'err'); }
        };
      }
      /* 小工具：endpoint 直接展示，不需转义（固定后端常量），保留函数便于后续复用 */
      function escLaunch(s) { return esc(String(s || '')); }

      async function runPartIncremental() {
        if (!stats().identified_files) { toast('先做一次分部件识别，再增量识别。', 'warn'); return; }
        try {
          const r = await post('/mesh/parts/identify/incremental', { sandbox: D.sandbox });
          D.part = r;
          toast(`增量识别完成：${r.updated_files} 个数模（新增/待复核），已有人工判定保留。`, 'ok');
          renderPart();
        } catch (e) { toast(esc(e.message), 'err'); }
      }
      async function startTrain() {
        const m = modelOf(D.trainTarget);
        if (!m.pending) { toast('该模型暂无待回流样本：请先判「识别有误」并标注错误部件。', 'warn'); return; }
        const body = { model: D.trainTarget, epochs: +$('#ms-tr-epochs').value,
          lr: +$('#ms-tr-lr').value, batch_size: +$('#ms-tr-batch').value };
        try {
          const r = await post('/mesh/parts/train', body);
          D.train = { status: 'running', runId: r.run_id, pct: 0, log: [{ t: nowHM(), ty: 'task', m: `${r.run_id} 启动 · ${m.name} · 基线 ${r.baseline_version} → ${r.target_version} · 样本 ${r.pending_samples}` }] };
          renderLoop();
          toast(`增量训练已启动：${r.run_id} → ${r.target_version}`, 'ok');
          pollTrain(r.run_id);
        } catch (e) {
          toast(esc(e.message), 'err');
          if (e.detail && Array.isArray(e.detail)) toast('参数越界：' + e.detail.map(x => `${x.field} ${x.message}`).join('；'), 'warn');
        }
      }
      function pollTrain(rid) {
        const timer = setInterval(async () => {
          try {
            const r = await get('/training/runs/' + rid);
            D.train.pct = r.progress || 0;
            if (r.epoch) {
              const line = `${nowHM()} epoch ${r.epoch}/${r.epochs} loss=${r.loss ?? '—'}（登记口径模拟）`;
              if (D.train.log[0]?.m !== line) D.train.log.unshift({ t: nowHM(), ty: 'progress', m: `epoch ${r.epoch}/${r.epochs} loss=${r.loss ?? '—'}（登记口径模拟，权重未提供）` });
              D.train.log = D.train.log.slice(0, 20);
            }
            if (r.status === 'completed') {
              clearInterval(timer);
              D.train.status = 'idle'; D.train.pct = 100;
              D.train.log.unshift({ t: nowHM(), ty: 'task', m: `${rid} 完成 · 新版本 ${r.target_version} 已启用 · 样本已消费` });
              toast(`训练完成：${r.target_version} 已启用，旧版本归档可回滚。`, 'ok');
              await reloadPart();
            } else if (r.status === 'failed') {
              clearInterval(timer);
              D.train.status = 'idle';
              D.train.log.unshift({ t: nowHM(), ty: 'error', m: `${rid} 失败：${r.reason || '未知原因'}` });
              toast('训练失败：' + esc(r.reason || ''), 'err');
              renderLoop();
            } else renderLoop();
          } catch (e) { clearInterval(timer); }
        }, 1200);
        onCleanup(() => clearInterval(timer));
      }

      /* ============================================================
         v3.22 页面精简：低频区块下沉弹窗
         ------------------------------------------------------------
         平台 modal() 是 append 式可堆叠，且关闭只做 wrap.remove()。
         如果直接把常驻 DOM 搬进弹窗，关闭时会被一起销毁，下次渲染函数
         就找不到宿主了。所以统一用「活体容器搬运」：
           打开 → 把 #ms-xxx-live 从隐藏宿主搬进弹窗槽位
           关闭 → 先搬回 #ms-hidden-host，再关弹窗
         渲染函数完全不用改（它们照旧按 id 写入），符合「解耦、改动一小点」。
         ============================================================ */
      function reclaimLive() {
        const host = $('#ms-hidden-host');
        if (!host) return;
        ['ms-files-live', 'ms-mode-live', 'ms-stats-live', 'ms-train-live'].forEach(id => {
          const el = document.getElementById(id);
          if (el && el.parentElement !== host) host.appendChild(el);
        });
      }
      /* 幂等：同名弹窗先归还容器再删，避免连点叠出多个 */
      function closeSameModal(titlePrefix) {
        document.querySelectorAll('#modals .pf-overlay').forEach(w => {
          const h = w.querySelector('h3');
          if (h && h.textContent.indexOf(titlePrefix) === 0) { reclaimLive(); w.remove(); }
        });
      }
      function bindLiveModal(m, ids) {
        const slot = m.el.querySelector('.ms-slot');
        ids.forEach(id => { const el = document.getElementById(id); if (el && slot) slot.appendChild(el); });
        const close = () => { reclaimLive(); m.close(); };
        m.el.querySelectorAll('[data-x]').forEach(b => b.onclick = close);
        m.el.addEventListener('click', e => { if (e.target === m.el) close(); });
        applyGates(m.el);
        return close;
      }

      /* 识别设置：数模清单 + 识别模式（原来占两张常驻卡） */
      function openSettings() {
        closeSameModal('识别设置');
        const m = modal(`<h3>识别设置</h3>
          <div class="pf-sub" style="margin-bottom:10px">选哪些数模、用哪种口径识别；不改设置可直接开始分部件识别</div>
          <div class="ms-slot" id="ms-mode-slot"></div>
          <div class="gsh mt10">数模清单<span class="note">真实磁盘扫描；勾选后参与批量识别</span></div>
          <div class="ms-slot mt6" id="ms-files-slot" style="max-height:300px;overflow:auto"></div>
          <div class="pf-actions" style="justify-content:flex-end"><button class="btn primary" data-x>完成</button></div>`, { wide: true });
        const slot = m.el.querySelector('.ms-slot');
        const modeEl = document.getElementById('ms-mode-live');
        const filesEl = document.getElementById('ms-files-live');
        if (modeEl) m.el.querySelector('#ms-mode-slot').appendChild(modeEl);
        if (filesEl) m.el.querySelector('#ms-files-slot').appendChild(filesEl);
        const close = () => { reclaimLive(); m.close(); };
        m.el.querySelectorAll('[data-x]').forEach(b => b.onclick = close);
        m.el.addEventListener('click', e => { if (e.target === m.el) close(); });
        const mode = m.el.querySelector('#ms-mode');
        if (mode) { mode.value = D.sandbox ? '1' : '0'; mode.onchange = e => { D.sandbox = e.target.value === '1'; renderBatch(); }; }
        applyGates(m.el);
      }

      /* 识别详情：目录/轮次/四宫格读数/批次日志 + 按领域筛选的结果清单 */
      function openIdentDetail(focusDom) {
        closeSameModal('识别详情');
        const s = stats(), b = D.part.batch || {};
        const nf = (D.part.files || []).filter(f => f.exists).length;
        const domName = focusDom ? (modelOf(focusDom).name || focusDom) : '';
        const m = modal(`<h3>识别详情${domName ? ' · ' + esc(domName) : ''}</h3>
          <div class="pf-sub" style="margin-bottom:10px">次要读数与批次日志；主结论在页面上</div>
          <div class="stat-grid" style="grid-template-columns:repeat(4,minmax(0,1fr))">
            <div class="stat-tile blue"><div class="st-k">数模</div><div class="st-v">${nf}<small>个</small></div><div class="st-s">本次扫描</div></div>
            <div class="stat-tile teal"><div class="st-k">部件</div><div class="st-v">${s.visible_parts || 0}</div><div class="st-s">${selModels().length} 个领域</div></div>
            <div class="stat-tile ${s.pending_files ? 'amber' : 'teal'}"><div class="st-k">待你确认</div><div class="st-v">${s.pending_files || 0}</div><div class="st-s">识别有误 ${s.bad_files || 0}</div></div>
            <div class="stat-tile violet"><div class="st-k">准确率</div><div class="st-v">${Number(b.accuracy || 0).toFixed(1)}<small>%</small></div><div class="st-s">置信度均值</div></div>
          </div>
          <div class="ms-slot mt10" id="ms-stats-slot"></div>
          <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>关闭</button></div>`, { wide: true });
        bindLiveModal(m, ['ms-stats-live']);
      }

      /* 训练与版本：五步闭环 + 样本库 + 训练参数 + 回流明细 + 版本表（原来占两张大卡） */
      function openTrain() {
        closeSameModal('训练与版本');
        const m = modal(`<h3>训练与版本</h3>
          <div class="pf-sub" style="margin-bottom:10px">标注回流 → 样本库 → 增量训练 → 新版本启用；权重未提供时 epoch 指标为登记口径模拟</div>
          <div class="ms-slot" id="ms-train-slot" style="max-height:62vh;overflow:auto;padding-right:3px"></div>
          <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>关闭</button></div>`, { wide: true });
        bindLiveModal(m, ['ms-train-live']);
        renderLoop(); renderVersions();
      }

      /* ---------- 目录选择（服务端枚举，无桌面对话框时可用） ---------- */
      function openDirPicker() {
        const m = modal(`<h3>选择数模目录</h3>
          <div class="note" style="margin-bottom:10px">服务端目录枚举；也可手动输入绝对路径。平台按 5 个登记数模名在该目录下扫描。</div>
          <label class="field"><span>已选路径（可手动输入）</span><input class="input" id="mdir-path" value="${esc(D.part.dir)}"></label>
          <div class="toolbar mt8"><button class="btn tiny" id="mdir-up">上一级</button>
            <button class="btn tiny" id="mdir-demo">GridStar demo 目录</button><span class="note" id="mdir-cur"></span></div>
          <div class="pf-scroll mt8" id="mdir-list" style="max-height:260px"></div>
          <div class="pf-actions" style="justify-content:flex-end"><button class="btn" data-x>取消</button>
            <button class="btn primary" id="mdir-ok">使用此目录</button></div>`, { wide: true });
        m.el.querySelector('[data-x]').onclick = m.close;
        const input = m.el.querySelector('#mdir-path');
        async function load(path) {
          try {
            const d = await post('/directories/pick', { start_dir: path });
            m.el.querySelector('#mdir-cur').textContent = '当前：' + d.current;
            input.value = d.current;
            m.el.querySelector('#mdir-list').innerHTML = (d.items || []).map(x =>
              `<div class="list-row"><div class="l"><div class="t mono" style="font-size:11px">${esc(x.name)}</div>
                <div class="d">${esc(x.path)}</div></div><button class="btn tiny" data-mdir="${esc(x.path)}">进入</button></div>`).join('')
              || '<div class="note">该目录下没有子目录；可直接使用当前路径。</div>';
            m.el.querySelectorAll('[data-mdir]').forEach(b => b.onclick = () => load(b.dataset.mdir));
          } catch (e) { toast(esc(e.message), 'err'); }
        }
        m.el.querySelector('#mdir-up').onclick = () => {
          const p = input.value.replace(/[\\/]+$/, '');
          const i = Math.max(p.lastIndexOf('\\'), p.lastIndexOf('/'));
          load(i > 2 ? p.slice(0, i) : p);
        };
        m.el.querySelector('#mdir-demo').onclick = () => load(geo.demo_dir || DEMO_DIR());
        m.el.querySelector('#mdir-ok').onclick = async () => {
          const path = input.value.trim();
          if (!path) { toast('请选择一个数模目录。', 'warn'); return; }
          try {
            // reset=true 让后端按新目录重新扫描 5 个登记数模，避免沿用旧目录的存在性标记
            D.part = await patch('/mesh/parts/batch', { dir: path, reset: true });
            m.close(); toast('数模目录已切换并重新扫描：' + esc(path), 'ok'); renderPart();
          } catch (e) { toast(esc(e.message), 'err'); }
        };
        load(D.part.dir || geo.demo_dir || DEMO_DIR());
      }

  return {
  renderPart, reloadPart, runBatch, openDirPicker, openSettings,
  openIdentDetail, openTrain, runPartIncremental, startTrain,
  };
}
