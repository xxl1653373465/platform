/* ============================================================
   前端 ES Module 静态一致性校验（零依赖，纯 Node 内置模块）
   ------------------------------------------------------------
   为什么需要它：
     浏览器对 ES Module 的 import/export 不匹配是「加载期硬错误」——
     只要某个页面 import 了一个源模块没有 export 的名字，整个模块图
     直接解析失败，页面白屏，且 `node --check` 查不出来（它只看语法）。
     本项目无构建步骤、无打包器，所以必须自己补这道校验。

   校验内容：
     1. 每个 import 的具名符号，在目标模块中确实有对应 export
     2. import 的相对路径文件确实存在
     3. 每个模块内不存在重复的 export 名
     4. 动态 import('./pages/x.js') 的目标文件存在

   用法（Windows / Git Bash）：
     node platform/tools/check_frontend_imports.mjs
   退出码：0 全部通过；1 存在问题（可用于 CI / 交付前自检）
   ============================================================ */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
// 前端 JS 根目录：platform/tools/../frontend/assets/js
const JS_ROOT = path.resolve(HERE, '..', 'frontend', 'assets', 'js');

/** 递归收集 .js 文件（跳过 node_modules 等无关目录） */
function walk(dir, acc = []) {
  for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, ent.name);
    if (ent.isDirectory()) walk(p, acc);
    else if (ent.name.endsWith('.js')) acc.push(p);
  }
  return acc;
}

/**
 * 剥离注释（块 /* … *\/ 与行 // …），保留换行以维持行号准确。
 * 为什么需要：头部文档注释里常写示例 `import { feed, replay } from './core.js'`
 * 之类的文案，正则会误当成真实 import（flow-pipeline.js / taxonomy.js 曾报 9 个误报）。
 * 状态机尊重字符串/模板字面量，避免误删字符串内的 // 或 /*（如 URL 'http://x'）。
 * 模板字面量整体视为不透明（真实 import/export 不会出现在模板表达式里）。
 */
function stripComments(src) {
  let out = '', i = 0;
  const n = src.length;
  let st = 'code'; // code | line | block | single | double | template
  while (i < n) {
    const c = src[i], d = src[i + 1];
    if (st === 'code') {
      if (c === '/' && d === '/') { st = 'line'; i += 2; continue; }
      if (c === '/' && d === '*') { st = 'block'; i += 2; continue; }
      if (c === "'") { st = 'single'; out += c; i++; continue; }
      if (c === '"') { st = 'double'; out += c; i++; continue; }
      if (c === '`') { st = 'template'; out += c; i++; continue; }
      out += c; i++; continue;
    }
    if (st === 'line') {
      if (c === '\n') { st = 'code'; out += c; }
      i++; continue;
    }
    if (st === 'block') {
      if (c === '*' && d === '/') { st = 'code'; i += 2; continue; }
      if (c === '\n') out += c; // 保留换行 → 行号不变
      i++; continue;
    }
    if (st === 'single' || st === 'double') {
      const q = st === 'single' ? "'" : '"';
      out += c;
      if (c === '\\') { out += d ?? ''; i += 2; continue; }
      if (c === q) st = 'code';
      i++; continue;
    }
    // template
    out += c;
    if (c === '\\') { out += d ?? ''; i += 2; continue; }
    if (c === '`') st = 'code';
    i++; continue;
  }
  return out;
}

/** 去掉 BOM（避免首个 export 正则漏匹配）并剥离注释（避免注释内示例 import 误报） */
const read = f => stripComments(fs.readFileSync(f, 'utf8').replace(/^\uFEFF/, ''));

/**
 * 提取一个模块导出的具名符号集合。
 * 覆盖三种写法：
 *   export function foo / export async function foo / export class Foo
 *   export const foo / export let / export var（含一行多个：export const a=1, b=2）
 *   export { a, b as c }
 */
function exportsOf(src) {
  const names = new Set();
  const reDecl = /export\s+(?:async\s+)?(?:function\*?|class|const|let|var)\s+([A-Za-z_$][\w$]*)/g;
  let m;
  while ((m = reDecl.exec(src))) names.add(m[1]);
  // export const a = 1, b = 2; —— 补抓同一语句里的后续变量名
  const reMulti = /export\s+(?:const|let|var)\s+([^;\n]+)[;\n]/g;
  while ((m = reMulti.exec(src))) {
    // 只在顶层逗号处切分：括号/花括号/方括号深度为 0
    let depth = 0, buf = '', parts = [];
    for (const ch of m[1]) {
      if ('([{'.includes(ch)) depth++;
      else if (')]}'.includes(ch)) depth--;
      if (ch === ',' && depth === 0) { parts.push(buf); buf = ''; } else buf += ch;
    }
    parts.push(buf);
    for (const p of parts) {
      const n = p.trim().match(/^([A-Za-z_$][\w$]*)/);
      if (n) names.add(n[1]);
    }
  }
  const reList = /export\s*\{([^}]*)\}/g;
  while ((m = reList.exec(src))) {
    for (const seg of m[1].split(',')) {
      const s = seg.trim();
      if (!s) continue;
      const as = s.match(/\bas\s+([A-Za-z_$][\w$]*)$/);
      names.add(as ? as[1] : s.split(/\s+/)[0]);
    }
  }
  return names;
}

/** 提取 import 语句：[{ from, names:[...], line }] */
function importsOf(src) {
  const out = [];
  // import { a, b as c } from './x.js';  /  import def from '...'  /  import './x.js'
  const re = /import\s+([\s\S]*?)\s*from\s*['"]([^'"]+)['"]/g;
  let m;
  while ((m = re.exec(src))) {
    const clause = m[1].trim();
    const line = src.slice(0, m.index).split('\n').length;
    const names = [];
    const braces = clause.match(/\{([\s\S]*)\}/);
    if (braces) {
      for (const seg of braces[1].split(',')) {
        const s = seg.trim();
        if (!s) continue;
        // import { a as b } —— 校验的是源模块里的原名 a
        names.push(s.split(/\s+as\s+/)[0].trim());
      }
    }
    out.push({ from: m[2], names, line });
  }
  // 动态 import('./pages/mesh.js')
  const reDyn = /import\(\s*['"]([^'"]+)['"]\s*\)/g;
  while ((m = reDyn.exec(src))) {
    out.push({ from: m[1], names: [], line: src.slice(0, m.index).split('\n').length, dynamic: true });
  }
  return out;
}

const files = walk(JS_ROOT).sort();
const exportCache = new Map();
const getExports = f => {
  if (!exportCache.has(f)) exportCache.set(f, exportsOf(read(f)));
  return exportCache.get(f);
};

const problems = [];
let checkedImports = 0, checkedSymbols = 0;

for (const f of files) {
  const rel = path.relative(JS_ROOT, f).replace(/\\/g, '/');
  const src = read(f);

  // 3) 重复 export 检测
  const seen = new Map();
  const reDecl = /export\s+(?:async\s+)?(?:function\*?|class|const|let|var)\s+([A-Za-z_$][\w$]*)/g;
  let m;
  while ((m = reDecl.exec(src))) {
    if (seen.has(m[1])) problems.push(`${rel}: 重复导出 "${m[1]}"`);
    seen.set(m[1], 1);
  }

  for (const imp of importsOf(src)) {
    if (!imp.from.startsWith('.')) continue; // 裸模块名（本项目应为 0）
    checkedImports++;
    const target = path.resolve(path.dirname(f), imp.from);
    if (!fs.existsSync(target)) {
      problems.push(`${rel}:${imp.line} 目标文件不存在 → ${imp.from}`);
      continue;
    }
    if (imp.dynamic) continue;
    const ex = getExports(target);
    for (const n of imp.names) {
      checkedSymbols++;
      if (!ex.has(n)) {
        problems.push(`${rel}:${imp.line} 导入了 "${n}"，但 ${imp.from} 未导出该符号`);
      }
    }
  }
}

console.log(`扫描 ${files.length} 个模块 · ${checkedImports} 条 import · ${checkedSymbols} 个具名符号`);
if (problems.length) {
  console.log(`\n发现 ${problems.length} 个问题：`);
  problems.forEach(p => console.log('  ✗ ' + p));
  process.exit(1);
}
console.log('✓ import/export 一致性校验全部通过');
