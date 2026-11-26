"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    # 动作附带的业务参数（例如发布确认时只传版本和可见范围，快照出处由服务自己读）。
    values: dict[str, Any] = Field(default_factory=dict)


class AdoptPayload(BaseModel):
    """维度发布确认采用：引用一笔快照冻结结果，而不是重新拼装字段。"""

    values: dict[str, Any] = Field(default_factory=dict)
    snapshot_id: str
    # 发布页打开快照详情时记下的版本号；实际读取时校验，不一致就请用户重新获取。
    expected_snapshot_version: str | None = None
    remark: str | None = None
