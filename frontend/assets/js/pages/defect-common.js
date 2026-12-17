/* v3.40 上帝文件拆分：defect.js 模块级常量/助手原样搬出（零闭包依赖）。 */
/* v3.57 去硬编码：目录改为**调用时**读后端 /meta 下发的 paths（core.defaultPath）。
   必须是函数不能是常量 —— 模块加载早于 bootstrapAuth()，常量会在 paths 就绪前
   被求值而永远拿到兜底值。兜底用相对路径（相对项目根），不再写死开发机盘符。 */
import { defaultPath } from '../core.js';
export const EXPORT_DIR = () => defaultPath('exports_dir', 'data\\geometry\\exports');
export const ANNO_DIR = () => defaultPath('annotations_dir', 'data\\annotations\\defect');

/* 缺陷缩略图（原型 THUMBS 口径） */
export const THUMBS = {
  hole: '<rect x="5" y="5" width="38" height="24" rx="3"/><circle cx="24" cy="17" r="4.5" stroke-dasharray="2 1.6"/>',
  overlap: '<rect x="6" y="7" width="20" height="18" rx="2"/><rect x="19" y="10" width="20" height="18" rx="2" stroke-dasharray="3 2"/>',
  redun: '<path d="M6 24L24 8l18 16z"/><path d="M15 16h18M24 8v16"/><path d="M38 22l4 5"/>',
  baffle: '<rect x="7" y="6" width="34" height="22" rx="3"/><path d="M24 8v18" stroke-dasharray="3 2"/>',
  curve: '<path d="M6 24c8-16 28-16 36 0"/><circle cx="14" cy="18" r="1.6"/><circle cx="34" cy="18" r="1.6"/>',
  nonmanifold: '<path d="M8 8l16 18 16-18"/><path d="M24 26V9"/><circle cx="24" cy="26" r="1.8"/>',
  badface: '<rect x="7" y="6" width="34" height="22" rx="3"/><path d="M17 6l5 5-4 4 6 4-3 5"/>',
  tangent: '<path d="M9 26a9 9 0 0 1 18 0"/><path d="M27 26a9 9 0 0 1 12 0"/>',
  curvegap: '<path d="M6 22c7-13 12 6 16 0"/><path d="M28 20c4-8 9 4 14-2"/>',
  inexact: '<path d="M6 24c8-16 28-16 36 0" stroke-dasharray="4 2"/><circle cx="18" cy="15" r="1.4"/><circle cx="30" cy="13" r="1.4"/><circle cx="10" cy="20" r="1.4"/>',
  leak: '<rect x="7" y="6" width="30" height="22" rx="3"/><path d="M37 17h6"/><path d="M40 13l4 4-4 4"/><path d="M31 9v16" stroke-dasharray="2 2"/>',
};
export const thumb = k => `<svg class="dg-svg" viewBox="0 0 48 34" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${THUMBS[k] || THUMBS.hole}</svg>`;

/* v3.22 用户口径：「不同的缺陷你用不同的颜色表示一下」。
   11 类缺陷各给一个固定色，结果卡、明细清单、方法选择区共用同一套色，
   同一个缺陷在哪都是同一个颜色，扫一眼就能对上。 */
export const KIND_COLOR = {
  hole:        { c: '#d9480f', bg: '#fff4ed', bd: '#f7c9ae' },  // 孔洞 · 橙
  leak:        { c: '#c92a2a', bg: '#fff0f0', bd: '#f5c2c2' },  // 缝隙泄漏 · 红
  overlap:     { c: '#9c36b5', bg: '#fbf0fd', bd: '#e8c8f0' },  // 面重叠 · 紫
  nonmanifold: { c: '#e8590c', bg: '#fff4e6', bd: '#ffd8a8' },  // 非流形 · 深橙
  badface:     { c: '#1971c2', bg: '#eef6fd', bd: '#bcdcf5' },  // 坏面 · 蓝
  redun:       { c: '#0c8599', bg: '#ecfafc', bd: '#b6e5ee' },  // 冗余面 · 青
  baffle:      { c: '#2f9e44', bg: '#f0fbf3', bd: '#bfe6c9' },  // 挡板 · 绿
  tangent:     { c: '#6741d9', bg: '#f3f0ff', bd: '#d0bfff' },  // 相切 · 靛
  curve:       { c: '#0b7285', bg: '#e9f7fa', bd: '#b0dde6' },  // 曲率异常 · 深青
  curvegap:    { c: '#a61e4d', bg: '#fdf0f5', bd: '#f0bfd2' },  // 曲线缝隙 · 玫红
  inexact:     { c: '#846358', bg: '#faf5f2', bd: '#e0cec4' },  // 不精确几何 · 棕
};
export const kc = k => KIND_COLOR[k] || { c: '#5b6b7c', bg: '#f6f8fa', bd: '#dbe3ec' };
export const kindStyle = k => { const x = kc(k); return `--kc:${x.c};--kbg:${x.bg};--kbd:${x.bd}`; };

export function fmtSize(n) {
  if (!n && n !== 0) return '—';
  if (n >= 1048576) return (n / 1048576).toFixed(1) + ' MB';
  return Math.max(1, Math.round(n / 1024)) + ' KB';
}
export const cleanName = f => 'clean_' + String(f).replace(/\.[^.]+$/, '') + '.step';
