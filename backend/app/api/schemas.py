"""新接口 Pydantic 请求模型（v3.33）。

边界契约：类型在 API 边界校验，**业务校验仍归服务层**（如训练参数越界仍抛
TRAINING_PARAM_INVALID 带字段明细，不在此重复加范围约束，避免改变错误码口径）。

接入模式（零语义变化；v3.34 起 dump 用独立变量 data，避免类型重赋值告警）：
    def endpoint(body: XxxRequest, ...):
        data = body.model_dump(exclude_unset=True, by_alias=True)
        # 以下原有 .get(...) 逻辑不动，仅把 body 换成 data

- ``exclude_unset=True``：只保留客户端真实发送的键。原代码大量依赖
  「键缺失 → .get 默认值」与「键存在但为 None」的区别（如 correct 的
  corrected_part 缺省回退 cls），全量 dump 会抹掉这一区别，故必须 exclude_unset。
- ``by_alias=True``：``from`` 等 Python 关键字字段以别名出入，dump 后键名与原 dict 一致。
- 额外键默认忽略（与原 dict 行为一致）；类型非法从「静默强转/运行期报错」变为 422。
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _Req(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


# ---------------- api/models.py ----------------

class TrainRunRequest(_Req):
    """POST /training/runs。范围校验（epochs 1..200 等）仍在 train_svc.create_run。"""
    train_type: str = "incremental"
    base_model: str = "M-SEG"
    epochs: int = 8
    lr: float = 0.001
    batch_size: int = 16
    input_size: int = 640
    dataset_dir: str | None = None


class InferenceRequest(_Req):
    """POST /inference/jobs。model_dir 必填性由服务层抛 MODEL_MISSING（保留原错误码）。"""
    model_dir: str = ""
    base_model: str = "M-SEG"
    scope: str = "全部图片"
    dataset_id: str | None = None
    subdir: str | None = None


class CorrectRequest(_Req):
    """POST /inference/results/{rid}/correct。corrected_class/corrected_part 至少其一，
    由端点抛 VALIDATION_ERROR（保留原口径）。"""
    corrected_class: str | None = None
    corrected_part: str | None = None
    note: str = ""


class LabelRequest(_Req):
    """POST /annotations/{domain}/labels。label 为 {class, part, issue} 自由结构，
    class 是 Python 关键字，保持 dict 透传（服务层按 .get 取）。"""
    sample_id: str | None = None
    label: dict[str, Any] | None = None


class DemoDatasetRequest(_Req):
    """POST /models/demo-dataset（body 可整体缺省）。"""
    n_per_class: int = 160


class PickDirRequest(_Req):
    """POST /models/pick-dir。"""
    start_dir: str | None = None


# ---------------- api/flow.py ----------------

class FlowContextPatch(_Req):
    """PATCH /flow/context。白名单映射与 cleanFiles 双重序列化口径留在端点。
    defects/plan/review/wrongParts/planExecuted 为自由结构（Any 透传）。"""
    dir: str | None = None
    defects: Any = None
    plan: Any = None
    planExecuted: Any = None
    cleanFiles: list | None = None
    cleanDir: str | None = None
    partsConfirmed: bool | None = None
    taskId: str | None = None
    lastError: str | None = None
    wrongParts: Any = None
    loopback: bool | None = None
    loopReason: str | None = None
    review: Any = None


class FlowHandoverRequest(_Req):
    """POST /flow/handover。``from`` 为关键字，用别名。"""
    cleanFiles: list = Field(default_factory=list)
    cleanDir: str = ""
    from_: str = Field("defect", alias="from")
    skip_stages: list | None = None


# ---------------- api/knowledge.py ----------------

class VectorQueryRequest(_Req):
    """POST /vector/query。"""
    query: str = ""
    library_ids: list[str] | None = None
    top_k: int = 10


class KnowledgeQARequest(_Req):
    """POST /knowledge/qa。query 非空校验仍在端点（VALIDATION_ERROR 原口径）。
    model_id：测试页签可选指定对话模型（v3.34 补漏——v3.33 模型缺此字段致
    extra=ignore 静默丢弃，模型选择失效）。"""
    query: str = ""
    library_ids: list[str] | None = None
    top_k: int = 6
    model_id: str | None = None
