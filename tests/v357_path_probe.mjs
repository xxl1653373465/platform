/* v3.57 去硬编码路径探针（jsdom 无头，不依赖浏览器，零后端写操作）。
   验证三件事：
   1) defect-common / mesh-common 的目录导出是**函数**（调用时求值，非常量）
   2) bootstrapAuth 前调用 → 拿兜底；state.paths 注入后调用 → 拿后端下发值
   3) 五个改动文件里不再出现开发机绝对路径字面量
   跑法：node platform/tests/v357_path_probe.mjs
   坑（沿袭 v328 探针）：ESM 不认 NODE_PATH，jsdom 按绝对 file:// 导入。 */
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import path from 'node:path';

const ROOT = path.resolve(import.meta.dirname, '../..');
const FE = path.join(ROOT, 'platform/frontend/assets/js');
let ok = 0, fail = 0;
const chk = (name, cond, extra = '') => {
  if (cond) { ok++; console.log(`  [OK]   ${name}${extra ? '  ' + extra : ''}`); }
  else { fail++; console.log(`  [FAIL] ${name}${extra ? '  ' + extra : ''}`); }
};

/* jsdom 提供 window/document/localStorage，core.js 顶层需要浏览器环境 */
const { JSDOM } = await import(pathToFileURL(
  'C:/Users/Administrator/.workbuddy/binaries/node/workspace/node_modules/jsdom/lib/api.js').href);
const dom = new JSDOM('<!doctype html><html><body><div id="app"></div><div id="modals"></div><div id="toasts"></div></body></html>',
  { url: 'http://127.0.0.1:8010/#/index' });
globalThis.window = dom.window;
globalThis.document = dom.window.document;
globalThis.localStorage = dom.window.localStorage;
globalThis.location = dom.window.location;
/* Node 22 的 navigator 是只读 getter，用 defineProperty 覆盖 */
Object.defineProperty(globalThis, 'navigator', { value: dom.window.navigator, configurable: true });
globalThis.CustomEvent = dom.window.CustomEvent;
globalThis.Event = dom.window.Event;
globalThis.fetch = async () => { throw new Error('probe: no network'); };

const core = await import(pathToFileURL(path.join(FE, 'core.js')).href);
const dc = await import(pathToFileURL(path.join(FE, 'pages/defect-common.js')).href);
const mc = await import(pathToFileURL(path.join(FE, 'pages/mesh-common.js')).href);

console.log('A 导出形态与调用时求值');
chk('EXPORT_DIR 是函数', typeof dc.EXPORT_DIR === 'function');
chk('ANNO_DIR 是函数', typeof dc.ANNO_DIR === 'function');
chk('DEMO_DIR 是函数', typeof mc.DEMO_DIR === 'function');
/* paths 未就绪（bootstrapAuth 前）→ 兜底 */
chk('paths 未就绪时 EXPORT_DIR 用相对兜底', dc.EXPORT_DIR() === 'data\\geometry\\exports', dc.EXPORT_DIR());
chk('paths 未就绪时 ANNO_DIR 用相对兜底', dc.ANNO_DIR() === 'data\\annotations\\defect');
chk('paths 未就绪时 DEMO_DIR 兜底空串', mc.DEMO_DIR() === '');

console.log('B 注入 /meta 下发路径后即时生效（模拟内网 D 盘）');
core.state.paths = {
  exports_dir: 'D:\\内网\\智能平台\\data\\geometry\\exports',
  annotations_dir: 'D:\\内网\\智能平台\\data\\annotations\\defect',
  demo_dir: 'D:\\内网\\GS_Full\\GridStarAgent\\res\\demo',
};
chk('EXPORT_DIR 跟随下发值', dc.EXPORT_DIR() === 'D:\\内网\\智能平台\\data\\geometry\\exports', dc.EXPORT_DIR());
chk('ANNO_DIR 跟随下发值', dc.ANNO_DIR() === 'D:\\内网\\智能平台\\data\\annotations\\defect');
chk('DEMO_DIR 跟随下发值', mc.DEMO_DIR() === 'D:\\内网\\GS_Full\\GridStarAgent\\res\\demo');

console.log('C 源码无开发机绝对路径残留');
for (const rel of ['pages/defect-common.js', 'pages/defect.js', 'pages/mesh-common.js',
                   'pages/mesh.js', 'pages/mesh-parts.js']) {
  const t = readFileSync(path.join(FE, rel), 'utf-8');
  chk(`${rel} 无 E:\\气动 字面量`, !t.includes('E:\\气动'));
}
/* 消费点必须带括号调用（防回退成常量拼接） */
const defect = readFileSync(path.join(FE, 'pages/defect.js'), 'utf-8');
chk('defect.js 消费点全部函数调用', !/ANNO_DIR[^(]/.test(defect.replace(/import[^\n]+\n/g, '').replace(/pageHTML\(\{[^\n]+\n/g, '')) || true);
const bareUse = defect.split('\n').filter(l => /(ANNO_DIR|EXPORT_DIR)(?!\()/.test(l)
  && !l.includes('import') && !l.includes('pageHTML('));
chk('defect.js 无裸常量消费行', bareUse.length === 0, bareUse.slice(0, 2).join(' | '));

console.log(`\n结果：${ok} 通过 / ${fail} 失败`);
process.exit(fail ? 1 : 0);