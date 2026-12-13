# 前端浏览器烟测手册（02 网格生成）

后端接口烟测（`tests/*_smoke.py`）只能证明 API 正确，**证明不了前端接线正确**。
本轮实测发现的 4 个缺陷全部是「后端对、前端错」，接口测试一个都抓不到：

| 缺陷 | 症状 | 接口测试为何抓不到 |
|---|---|---|
| `core.js` SSE 事件名写错 | 进度页一条推送都收不到 | 后端确实发了事件，只是前端没订阅对名字 |
| `ui.wizard` body 回调少传 `data` | 建任务向导第 1 步直接 TypeError | 纯前端函数签名问题 |
| `core.render` 页签点击用旧 `q` 覆盖 URL | 提交任务后 `task=` 被抹掉，进度停在旧任务 | 后端返回的 task_id 是对的 |
| 进度页失败卡未 `bindFailure` | 4 个出路按钮点了没反应 | HTML 渲染正常，只是没绑 onclick |

所以每次改完前端，除了跑 `node --check` 和 import 校验，**必须做一轮浏览器烟测**。

## 0. 前置

```bash
# 静态校验（秒级，先跑）
node platform/tools/check_frontend_imports.mjs

# 起后端（禁用 --reload，避免僵尸进程）
cd platform/backend
MESH_SANDBOX=1 <python> -m uvicorn app.main:app --host 127.0.0.1 --port 8010
```

后端已对 `/assets` 与 `/` 加 `Cache-Control: no-cache, must-revalidate`。
但**同一浏览器会话内已加载的 ES Module 不会因响应头变化而重新拉取** ——
改完 JS 必须换 query 强制新文档，否则测的还是旧代码：

```bash
agent-browser open "http://127.0.0.1:8010/?bust=1#/mesh?tab=part"
# 下一轮改完代码用 ?bust=2、?bust=3 …
```

## 1. 两个必须知道的坑

**坑一：`agent-browser click` 对滚动容器外的元素静默失效。**
页面主区是独立滚动容器，元素 `y=1637` 而视口高 568 时，CLI 报 `✓ Done`
但事件根本没派发。判断方法：

```js
const r = el.getBoundingClientRect();
document.elementFromPoint(r.x + r.width/2, r.y + r.height/2) === el  // false 就是点不到
```

对策：**统一用 `agent-browser eval "(()=>{el.click();return 1})()"`**，
绕过命中测试，直接验证处理函数本身。

**坑二：`.evt` / `.fail-card` 等类名在多个页签容器里同时存在。**
`document.querySelectorAll('.evt')` 会把分部件页的事件也数进来（43 vs 32），
导致误判「事件流串了」。查询必须带容器前缀：

```js
document.querySelector('#ms-evt-feed').querySelectorAll('.evt')   // 任务事件流
document.querySelector('#ms-prog-body .fail-card')                // 进度页失败卡
document.querySelector('#ms-detail .fail-card')                   // 详情页失败卡
```

## 2. 关键容器 id 速查

| 用途 | id |
|---|---|
| 分部件结果区 | `ms-results` |
| 分部件批量进度 | `ms-progress`（**注意：不是任务进度页**） |
| 任务进度主体 | `ms-prog-body` |
| 任务详情 | `ms-detail` |
| 任务事件流 | `ms-evt-feed` / 计数 `ms-evt-count` |
| 产物与质量 | `ms-result-body` |
| 版本下拉 | `ms-ver-sel` |
| 人工确认根因面板 | `ms-rv-reason`（内联展开，**不是弹窗**） |
| 报告容器 | `ms-report`（`.report-doc` 为渲染结果） |
| 用户切换 | `#user-switch`，value 为 `u-admin/u-expert/u-eng1/u-eng2/u-viewer/u-ext` |

## 3. 烟测步骤（按顺序，全部用 eval 触发）

### 3.1 切管理员（否则 approve/train 按钮被门禁禁用）
```js
const s=document.querySelector('#user-switch'); s.value='u-admin';
s.dispatchEvent(new Event('change'));
```

### 3.2 分部件闭环
1. `#ms-new` 可点（门禁已解）
2. 批量识别：点「批量识别 →」→ 5 数模 / 20 部件
3. 判 bad：`document.querySelector('[data-ms-j=bad]').click()`
   → `.part-file[data-ms-judge=bad]`，出现 `[data-ms-anno]`，确认按钮仍禁用且提示「先标注人工判定有误的 1 个数模」
4. 再点同值 → 撤销回 `pending`
5. 标注：点 `[data-ms-anno]` → `#at-label` 应有 **19** 个中文部件标签，`#at-verdict` 三项（类别标错/误检/漏检）
6. Canvas 框选（用 MouseEvent 派发，坐标按 canvas 比例换算）：
   ```js
   const cv=document.querySelector('#at-canvas'), r=cv.getBoundingClientRect();
   const pt=(fx,fy)=>({clientX:r.left+r.width*fx, clientY:r.top+r.height*fy, bubbles:true});
   cv.dispatchEvent(new MouseEvent('mousedown',pt(.5,.35)));
   cv.dispatchEvent(new MouseEvent('mousemove',pt(.62,.55)));
   window.dispatchEvent(new MouseEvent('mouseup',pt(.62,.55)));
   ```
   `#at-count` 应为 1
7. `#at-save` → judge 变 `fixed`，`corrections.pending` +1，训练按钮解禁
8. `#ms-train-start` → 等 5s，模型版本 +0.1、样本 +1、精度上升、pending 归零

### 3.3 三重门控
全部数模判 ok 后，`#ms-confirm.disabled === false`，
`#ms-confirm-note` 为「全部数模已人工确认识别正确，可进入表面网格」。
缺任一条件时按钮必须禁用并给出**具体**阻塞原因。

### 3.4 3 步向导
1. `#ms-new` → `.wizard-steps .ws` 三步，`[data-wz-geo]` 三张卡
2. 选卡 → `[data-wnext]` → 第 2 步 12 个 `[data-wfield]`，外场 4 选项
3. **越界拦截**：`#wz-growth=5`、`#wz-min=0.9` → 点下一步应停在第 2 步，
   `#wz-err` 显示「增长率 需在 [1, 3]；最小尺寸不能大于目标尺寸」
4. 改回合法值 → 第 3 步 `.summary-box` 必须**正确回显前两步的选值**
   （这是 `wizard` body 第三参 `data` 的验证点）
5. 勾 `#wz-approval` → `[data-wdone]`
6. **URL 必须保留 task**：`location.hash` 应为 `#/mesh?task=T-xxxxx&tab=progress`

### 3.5 SSE 与 8 阶段
等 12s 后：
- `.tl-item` 8 条
- `#ms-evt-feed .evt` 含 `task.progress` / `task.gate.evaluated` / `task.completed`
  （**这三类是 SSE 事件名修复的直接验证点**）

### 3.6 产物 / 报告 / 人工确认分流
1. 切 result → 质量表 8 行 + 表头 = 9 个 `tr`；下载链接均带 `?version=v1`
2. 「加载报告」→ `.report-doc` 内 `h3` 恰为 5 节：结论 / 方法 / 关键数据 / 产物 / 限制
3. `#ms-rv-bad` → `#ms-rv-reason.hidden === false`（内联面板）
4. 原因留空点 `#ms-rv-param` → toast「判定不满意必须填写原因。」且面板不关
5. 填原因 → `#ms-rv-param` → 自动切 `tab=status` 并弹「调参重跑」9 参数弹窗
6. 提交 → 等 14s → versions 为 `['v2','v1']`，`current='v2'`，review 重置为 `none`
7. `#ms-ver-sel` 切 v1 → 下载链接变 `?version=v1`
8. geometry 根因 → `flow/context` 与 `defect/session` 写回；
   跳 `#/defect?tab=ident&loopback=1` 后 `#df-loopback.hidden === false` 且带原因文案

### 3.7 失败卡（两处都要测）
注入失败**正确字段是 `sandbox_fail`**（不是 `fail_stage`/`fail_code`）：
```js
POST /tasks {model_path:'x.iges', sandbox:true, sandbox_fail:'watertight', auto_approve:true}
```
- `#ms-detail .fail-card` 与 `#ms-prog-body .fail-card` **两处**都要有 4 个出路且 `onclick` 非空
- 点 retry 应弹「调参后从失败阶段重试」（**不是**直接 resume 重派）
- 清除失败注入后提交 → 8 阶段完成
- 连续重试 3 次 → `retry.attempt=3/3`，retry 按钮消失（禁止盲目重试）

### 3.8 模型版本与门禁
- models 页「回滚到此版」→ 确认框 → 版本回落（`M-SEG-MS:v2.6` 含冒号，须 encode）
- 切 `u-viewer` → 所有 `[data-gate]` 元素 `disabled === true`

## 4. 收尾

```bash
agent-browser close      # 必须，否则 Chromium 僵尸进程
```
