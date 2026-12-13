/* v3.39 上帝文件拆分：knowledge 子模块共享小助手（原样搬出）。 */
import {chip} from '../core.js';

export function scopeChip(s){return chip(s||'全平台',s==='项目'?'info':s==='团队'?'ok':'')}

export function closeSame(titlePrefix){
  // 幂等清理：必须紧邻 modal() 调用（见 openLibDetail 注释）
  document.querySelectorAll('#modals .pf-overlay').forEach(w=>{
    const h=w.querySelector('h3'); if(h&&h.textContent.indexOf(titlePrefix)===0) w.remove();
  });
}
