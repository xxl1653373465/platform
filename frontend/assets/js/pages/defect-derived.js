/* v3.40 上帝文件拆分：defect.js 派生计算助手原样搬入工厂。
   函数体逐字保留（含 normalizePlan IIFE，执行时机与原外层一致）；
   闭包态经 ctx 传入，全部为 const 引用，无写回风险。 */
export function makeDerived(ctx) {
  const { D, existNames, typeOf, CAT, MODELS } = ctx;
  const detId = d => `${d.file}|${d.type}|${d.location}`;
  const visible = () => D.detections.filter(d => D.selected.includes(d.type));
  const visTypes = () => [...new Set(visible().map(d => d.type))];
  const fileDets = f => visible().filter(d => d.file === f);
  const judgeOf = f => D.judge[f] || 'pending';
  const judgeLabel = f => ({ ok: '已判识别正确', bad: '已判识别有误', fixed: '已标注待训练' }[judgeOf(f)] || '待人工判定');
  const judgeChip = f => ({ ok: 'green', bad: 'red', fixed: 'blue' }[judgeOf(f)] || 'amber');
  const badJudge = () => existNames.filter(f => fileDets(f).length && judgeOf(f) === 'bad').length;
  const pendingJudge = () => existNames.filter(f => fileDets(f).length && judgeOf(f) === 'pending').length;
  const rowKey = d => `${d.file}|${d.type}`;
  const rowOf = k => visible().find(d => rowKey(d) === k) || null;
  const planCount = () => Object.values(D.plan).reduce((n, v) => n + (Array.isArray(v) ? v.length : 0), 0);
  const planTypes = () => Object.keys(D.plan).filter(k => (D.plan[k] || []).length);
  const typeHasPlan = k => (D.plan[k] || []).length > 0;
  const missingTypes = () => visible().filter(d => !typeHasPlan(rowKey(d)));
  const defaultPlan = () => {
    const p = {};
    visible().forEach(d => { p[rowKey(d)] = (typeOf(d.type).methods || []).filter(m => m.default).map(m => m.name); });
    return p;
  };
  const planIsDefault = () => {
    const dp = defaultPlan(), ks = Object.keys(dp);
    return ks.length === planTypes().length && ks.every(k => {
      const a = (D.plan[k] || []).slice().sort(), b = dp[k].slice().sort();
      return a.length === b.length && a.every((x, i) => x === b[i]);
    });
  };
  const treatedCount = () => visible().filter(d => typeHasPlan(rowKey(d))).reduce((n, d) => n + (d.count || 0), 0);
  const totalQty = () => visible().reduce((n, d) => n + (d.count || 0), 0);
  const fileClean = f => D.review === 'pass' && ['ok', 'fixed'].includes(judgeOf(f))
    && D.process.status === 'done' && fileDets(f).length > 0 && fileDets(f).every(d => typeHasPlan(rowKey(d)));
  /* 兼容旧会话：历史 plan 以 type 为键，展开为「文件|类型」逐缺陷方案（原型 D-xx|method 口径） */
  (function normalizePlan() {
    const old = D.plan || {}, np = {};
    Object.keys(old).forEach(k => {
      if (k.includes('|')) { np[k] = old[k]; return; }
      visible().filter(d => d.type === k).forEach(d => { np[rowKey(d)] = old[k]; });
    });
    D.plan = np;
  })();
  const cleanCount = () => D.cleanFiles.length || existNames.filter(fileClean).length;
  const reviewLabel = () => ({ pass: '人工确认通过', fail: '人工确认不通过', pending: '待人工确认' }[D.review] || '未确认');
  const nowHM = () => new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' });
  const logPush = (ty, m) => { D.log.unshift({ t: nowHM(), ty, m }); if (D.log.length > 40) D.log.pop(); };
  return { detId, visible, visTypes, fileDets, judgeOf, judgeLabel, judgeChip, badJudge, pendingJudge, rowKey, rowOf, planCount, planTypes, typeHasPlan, missingTypes, defaultPlan, planIsDefault, treatedCount, totalQty, fileClean, cleanCount, reviewLabel, nowHM, logPush };
}
