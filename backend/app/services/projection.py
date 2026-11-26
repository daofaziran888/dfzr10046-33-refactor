"""资源读取投影：详情、列表和 CSV 共用同一套字段契约。

三个概念在这里收拢，避免各模块各写一份：

- ``public_fields``：列表、CSV 与前端表格使用的公开字段（即各服务的 ``LIST_FIELDS``）。
- ``reserved_fields``：只在详情里保留、不进入列表和 CSV 的模块保留字段，例如
  ``dim_entry`` 的「合并至」、``scd_chain`` 的「冲突原因」、``load_window`` 的
  「偏差率」，以及 ``dim_publish`` 采纳快照时记下的「快照编号」「引用批次」。
- ``meta_fields``：所有资源共有的 ``id`` / ``status`` / ``pending`` / ``abnormal``。

投影只读取传入的行，绝不回写仓库；因此跨模块读取、详情与导出的旧值都来自
请求进入时冻结的那一份拷贝，不会把另一模块的同号条目带进来。
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from hashlib import md5
from json import dumps
from threading import Lock
from typing import Any, Iterable, Mapping, Sequence
from uuid import uuid4

META_FIELDS: tuple[str, ...] = ("id", "status", "pending", "abnormal")


def _fingerprint(payload: Any) -> str:
    encoded = dumps(payload, ensure_ascii=False, default=str, sort_keys=True, separators=(",", ":"))
    return md5(encoded.encode("utf-8")).hexdigest()[:12]


def row_revision(row: Mapping[str, Any]) -> str:
    """按行内容生成稳定版本号；任何字段变化都会得到新的版本号。"""
    return _fingerprint({str(key): row[key] for key in row})


def module_revision(rows: Iterable[Mapping[str, Any]]) -> str:
    """按模块全部行生成稳定版本号，供导出时校验读取时点。"""
    parts = [f"{row.get('id')}:{row_revision(row)}" for row in rows]
    return _fingerprint(sorted(parts))


@dataclass(frozen=True)
class FieldProjection:
    """一类资源的字段投影规则。"""

    module: str
    entity: str
    public_fields: tuple[str, ...]
    reserved_fields: tuple[str, ...] = ()

    @property
    def detail_fields(self) -> tuple[str, ...]:
        return (*META_FIELDS, *self.public_fields, *self.reserved_fields)

    @property
    def export_columns(self) -> tuple[str, ...]:
        # CSV 列保持旧契约：id + 公开字段 + status，不因增加保留字段而变宽。
        return ("id", *self.public_fields, "status")

    def detail(self, row: Mapping[str, Any]) -> dict[str, Any]:
        """详情投影：只保留本资源声明的字段。

        - 已保存的空串原样保留为 ``""``；
        - 未保存（行里没有该键）的字段不会补成空串，缺失与空值仍可区分；
        - 不在本资源声明里的键（例如别的模块的同号条目字段）一律丢弃。
        """
        allowed = set(self.detail_fields)
        return {key: value for key, value in row.items() if key in allowed}

    def export_row(self, row: Mapping[str, Any]) -> list[Any]:
        """CSV 行：缺失或 None 写出空单元格，已保存的值（含 "0"/"否"）原样写出。"""
        values: list[Any] = [row.get("id")]
        for field in self.public_fields:
            values.append(row.get(field, ""))
        values.append(row.get("status", ""))
        return values


@dataclass(frozen=True)
class FrozenProjection:
    """请求进入时冻结的一轮读取结果。"""

    token: str
    module: str
    version: str
    rows: tuple[dict[str, Any], ...]
    entries: dict[int, dict[str, Any]]

    def row_ids(self) -> tuple[int, ...]:
        return tuple(self.entries)


class ProjectionRegistry:
    """保存短期的冻结投影，供详情与同轮导出复用。

    只保留最近若干轮，进程内使用；找不到时由调用方提示重新获取，而不是
    猜测一份新数据。
    """

    def __init__(self, capacity: int = 512) -> None:
        self._capacity = capacity
        self._frozen: OrderedDict[str, FrozenProjection] = OrderedDict()
        self._lock = Lock()

    def freeze(
        self,
        module: str,
        *,
        version: str,
        rows: Sequence[Mapping[str, Any]],
        entries: Mapping[int, Mapping[str, Any]] | None = None,
    ) -> FrozenProjection:
        token = f"{module}-{uuid4().hex[:16]}"
        frozen_rows = tuple(dict(row) for row in rows)
        if entries is None:
            frozen_entries = {
                int(row.get("id", 0)): dict(row) for row in frozen_rows
            }
        else:
            frozen_entries = {int(key): dict(value) for key, value in entries.items()}
        projection = FrozenProjection(
            token=token, module=module, version=version,
            rows=frozen_rows, entries=frozen_entries,
        )
        with self._lock:
            self._frozen[token] = projection
            while len(self._frozen) > self._capacity:
                self._frozen.popitem(last=False)
        return projection

    def resolve(self, token: str) -> FrozenProjection | None:
        with self._lock:
            projection = self._frozen.get(token)
            if projection is None:
                return None
            self._frozen.move_to_end(token)
            return projection


projection_registry = ProjectionRegistry()
