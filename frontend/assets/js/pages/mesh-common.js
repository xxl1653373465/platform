/* ============================================================
   mesh.js 模块级常量 / 助手（v3.42 安全搬移）
   ------------------------------------------------------------
   8 阶段口径 / 网格策略 / 外场形状 / 领域色表 / 数模选项 / 通用小助手。
   零闭包依赖，仅用 core.esc；mount 闭包仍在 mesh.js（强连通，未拆）。
   ============================================================ */
import { esc, defaultPath } from '../core.js';

/* 8 阶段权威口径（与后端 mesh_dag.STAGES 一致，用于时间轴与工具标注） */
const STAGES = [
  { key: 'import', name: 'CAD 导入', tech: 'ImportCADFile', d: '单位校验 mm / 导入角度', agent: 'CADAgent · GeometryAgent' },
  { key: 'watertight', name: '水密与自由边', tech: 'DealWatertight', d: '公差递增重试，自由边必须为 0', agent: 'WatertightAgent · GeometryAgent' },
  { key: 'segment', name: '自动分部件', tech: 'ClassifyMissile / GetAllSpitAssemblyGroupProperty', d: '先分部件，后表面网格', agent: 'SegmentAgent · MeshingAgent' },
  { key: 'surface', name: '表面网格', tech: 'MissileSurfMeshGenerate', d: '最小角 > 10°（5–10° 记模型特征警告）', agent: 'SurfaceMeshAgent · MeshingAgent' },
  { key: 'aniso', name: '各向异性', tech: 'MissileBodyAniso / MissileWingAniso', d: '先弹身后弹翼', agent: 'AnisoAgent · MeshingAgent' },
  { key: 'volume', name: '体网格/外场', tech: 'CreateMissileFarFieldBlock', d: '外场形状按 Ma 选择', agent: 'SurfaceMeshAgent · MeshingAgent' },
  { key: 'space', name: '空间网格', tech: 'UGUGSp', d: '层数 / 增长率 / 首层 y+', agent: 'AnisoAgent · MeshingAgent' },
  { key: 'quality', name: '质量与 CGNS 导出', tech: 'ExamineDomain / ExportGrid', d: '8 项闸门全过后导出 CGNS', agent: 'QualityAgent · EvaluatorAgent' },
];
const STAGE_KEYS = STAGES.map(s => s.key);
const stageIdx = k => STAGE_KEYS.indexOf(k);

/* 网格策略 / 外场形状（与后端 mesh_engine.STRATEGY / FARFIELD 同键） */
const STRATEGY = [
  { key: 'base', label: '基准网格（1.0×）', scale: 1.0 },
  { key: 'fine1', label: '加密一档（+18%）', scale: 1.18 },
  { key: 'fine2', label: '加密两档（+42%）', scale: 1.42 },
];
const FARFIELD = [
  { key: 'bow', label: '弓形（超音速）' }, { key: 'sphere', label: '球形（亚音速）' },
  { key: 'box', label: '立方体' }, { key: 'cylinder', label: '圆柱' },
];

/* v3.22 用户口径：「不同的缺陷你用不同的颜色表示一下」「重要的地方有颜色」。
   4 个领域分部件模型各给一个固定色，勾选块 / 汇总卡 / 结果分组共用同一套色，
   与 02A 的 11 类缺陷色表是同一套 CSS 变量（--kc / --kbg / --kbd）。 */
const DOMAIN_COLOR = {
  'M-SEG-MS':     { c: '#1971c2', bg: '#eef6fd', bd: '#bcdcf5' },  // 导弹 · 蓝
  'M-SEG-AIR':    { c: '#2f9e44', bg: '#f0fbf3', bd: '#bfe6c9' },  // 飞机 · 绿
  'M-SEG-AERO':   { c: '#9c36b5', bg: '#fbf0fd', bd: '#e8c8f0' },  // 空天飞机 · 紫
  'M-SEG-ROCKET': { c: '#d9480f', bg: '#fff4ed', bd: '#f7c9ae' },  // 火箭 · 橙
};
const dc = id => DOMAIN_COLOR[id] || { c: '#0c8599', bg: '#ecfafc', bd: '#b6e5ee' };
const domStyle = id => { const x = dc(id); return `--kc:${x.c};--kbg:${x.bg};--kbd:${x.bd}`; };

/* v3.57 去硬编码：demo 目录改为调用时读后端 /meta 下发的 paths.demo_dir
   （后端按 GS_ROOT 环境变量解析，内网换路径只改 .env 不动代码）。
   必须是函数：模块加载早于 bootstrapAuth()，常量会在 paths 就绪前被求值。
   兜底空串 —— 消费点都是 geo.demo_dir || DEMO_DIR()，后端值优先。 */
const DEMO_DIR = () => defaultPath('demo_dir', '');
/* 原型向导第 1 步的三个数模选项（真实磁盘文件，缺失如实标注） */
const GEO_CHOICES = [
  { key: 'missile-ma6', title: '导弹 Ma6 外形', file: 'missile.iges', desc: '已水密 · 弹头/弹身/尾段/弹翼', pipeline: 'missile' },
  { key: 'missile-sweep', title: '导弹攻角扫掠', file: '弹.igs', desc: '共享几何 · 多攻角状态', pipeline: 'missile' },
  { key: 'wing', title: '机翼巡航构型', file: 'modelban.iges', desc: '翼身组合体 · 需重新水密与分部件', pipeline: 'aircraft' },
];

const fmtSize = n => (!n && n !== 0) ? '—' : n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB';
const num = n => Number(n || 0).toLocaleString('zh-CN');
const chip = (t, c = '') => `<span class="chip ${c}">${esc(t)}</span>`;
const nowHM = () => new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' });
/* 状态徽标（原型 status-chip 口径） */
function stChip(s) {
  const map = { draft: ['待确认', 'pending'], queued: ['排队中', 'queued'], running: ['运行中', 'running'],
    completed: ['已完成', 'completed'], failed: ['失败', 'failed'], cancelled: ['已取消', 'cancelled'],
    validating: ['校验中', 'queued'] };
  const [label, cls] = map[s] || [s || '—', 'pending'];
  const dot = s === 'running' ? 'live' : s === 'completed' ? 'ok' : s === 'failed' ? 'bad' : 'warn';
  return `<span class="status-chip ${cls}"><span class="dot ${dot}"></span>${esc(label)}</span>`;
}

export { STAGES, STAGE_KEYS, stageIdx, STRATEGY, FARFIELD, DOMAIN_COLOR, dc, domStyle, DEMO_DIR, GEO_CHOICES, fmtSize, num, chip, nowHM, stChip };
