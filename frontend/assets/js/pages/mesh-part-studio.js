/* ============================================================
   部件识别（part-recognition）公共工具模块
   ------------------------------------------------------------
   供 04A 数据集管理、04B 小模型管理、02 网格生成 共同复用：
   - openGridStarDesktop(): 唤起/前置本机 GridStar 标注程序
   - openStudioConfigModal(): 配置本机/远端 dataset_admin & Pointcept 训练服务地址
   - promptInputModal(): 统一风格输入弹窗（替代浏览器原生 prompt）
   - fmtBytes(): 体积格式化
   - openPartStudio(): 兼容旧调用，直接跳转到独立菜单页
   ============================================================ */
import { can, esc, get, go, modal, patch, post, toast } from '../core.js';

export const PART_BUSINESS_ID = 'part-recognition';

export function fmtBytes(value) {
  const n = Number(value || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  return `${(n / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

export function fmtShortTime(value) {
  const text = String(value || '');
  return text ? text.replace('T', ' ').slice(0, 16) : '—';
}

export async function openGridStarDesktop() {
  try {
    const r = await post('/parts-studio/gridstar/open', {});
    if (r.error) {
      toast(esc(r.error), 'err');
      return r;
    }
    if (r.launched) {
      toast(r.warning ? esc(r.warning) : '正在启动 GridStar 主程序…', r.warning ? 'warn' : 'ok');
    } else if (r.focused) {
      toast(`已将 GridStar 切换到前台${r.window_title ? '（' + esc(r.window_title) + '）' : ''}`, 'ok');
    } else {
      toast(esc(r.warning || 'GridStar 已在运行，请查看任务栏窗口'), 'info');
    }
    return r;
  } catch (e) {
    toast(esc(e.message || '唤起 GridStar 失败'), 'err');
    return null;
  }
}

export function promptInputModal({ title, message = '', placeholder = '', initialValue = '', confirmText = '确定', extraFields = '' }) {
  return new Promise(resolve => {
    const m = modal(`
      <div class="pf-mh"><h3>${esc(title)}</h3><button class="pf-x" type="button">×</button></div>
      <div class="pf-mb">
        ${message ? `<div class="pf-sub" style="margin-bottom:10px">${esc(message)}</div>` : ''}
        <label class="field">
          <span>名称</span>
          <input class="input" id="ps-prompt-in" value="${esc(initialValue)}" placeholder="${esc(placeholder)}" autocomplete="off">
        </label>
        ${extraFields}
      </div>
      <div class="pf-mf">
        <button class="btn" type="button" id="ps-prompt-cancel">取消</button>
        <button class="btn primary" type="button" id="ps-prompt-ok">${esc(confirmText)}</button>
      </div>
    `);
    const inp = m.el.querySelector('#ps-prompt-in');
    const done = val => { m.close(); resolve(val); };
    m.el.querySelector('#ps-prompt-cancel').onclick = () => done(null);
    m.el.querySelector('.pf-x').onclick = () => done(null);
    const submit = () => {
      const v = (inp.value || '').trim();
      if (!v) { inp.focus(); return; }
      const extras = {};
      m.el.querySelectorAll('[data-extra-field]').forEach(el => {
        extras[el.dataset.extraField] = (el.value || '').trim();
      });
      done(Object.keys(extras).length ? { value: v, ...extras } : v);
    };
    m.el.querySelector('#ps-prompt-ok').onclick = submit;
    inp.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); submit(); } };
    setTimeout(() => inp.focus(), 30);
  });
}

export async function openStudioConfigModal(onSaved) {
  let cfg = {};
  try {
    cfg = await get('/parts-studio/config');
  } catch (e) {
    toast('读取连接配置失败：' + esc(e.message), 'err');
    return;
  }
  document.querySelectorAll('#modals .pf-overlay').forEach(w => {
    const h = w.querySelector('h3');
    if (h && h.textContent === '数据集与训练服务连接设置') w.remove();
  });
  const m = modal(`
    <div class="pf-mh"><h3>数据集与训练服务连接设置</h3><button class="pf-x" type="button">×</button></div>
    <div class="pf-mb">
      <div class="pf-sub" style="margin-bottom:12px">
        留空时默认使用本机离线目录（<code>${esc(cfg.local_dataset_root || 'data/part_datasets')}</code>）与本地模型扫描；填入内网 Linux GPU 服务器地址后，将透明转发到远端 <code>dataset_admin.py</code> 与 <code>training_service.py</code>。
      </div>
      <div class="pf-stack" style="gap:10px">
        <label class="field">
          <span>远端数据集服务地址（dataset_admin，留空走本机）</span>
          <input class="input" id="ps-cfg-ds" value="${esc(cfg.part_dataset_admin_url || '')}" placeholder="例：http://192.168.1.50:8766">
        </label>
        <label class="field">
          <span>远端 Pointcept 训练服务地址（training_service，留空走本机只读）</span>
          <input class="input" id="ps-cfg-tr" value="${esc(cfg.part_training_url || '')}" placeholder="例：http://192.168.1.50:8767">
        </label>
        <label class="field">
          <span>推理服务主机地址（用于生成推理访问 URL）</span>
          <input class="input" id="ps-cfg-inf" value="${esc(cfg.part_inference_host || '')}" placeholder="例：192.168.1.50">
        </label>
      </div>
      <div class="pf-mini" style="margin-top:10px">
        点云代码库：${cfg.pointcloud_server_ready ? '已就绪' : '未检测到'} · 本机 GridStar：${cfg.gridstar_exe ? esc(cfg.gridstar_exe) : '未配置路径（可在「07 工具与服务」配置）'}
      </div>
    </div>
    <div class="pf-mf">
      <button class="btn" type="button" id="ps-cfg-cancel">取消</button>
      <button class="btn primary" type="button" id="ps-cfg-save" ${can('config') ? '' : 'disabled title="需要 config 权限"'}>保存配置</button>
    </div>
  `);
  m.el.querySelector('#ps-cfg-cancel').onclick = m.close;
  m.el.querySelector('#ps-cfg-save').onclick = async () => {
    try {
      const saved = await patch('/parts-studio/config', {
        part_dataset_admin_url: m.el.querySelector('#ps-cfg-ds').value.trim(),
        part_training_url: m.el.querySelector('#ps-cfg-tr').value.trim(),
        part_inference_host: m.el.querySelector('#ps-cfg-inf').value.trim(),
      });
      toast('服务连接配置已保存', 'ok');
      m.close();
      if (typeof onSaved === 'function') await onSaved(saved);
    } catch (e) {
      toast(esc(e.message), 'err');
    }
  };
}

export function openPartStudio(initialTab = 'datasets') {
  go(initialTab === 'models' || initialTab === 'train' ? 'small-models' : 'datasets');
}
