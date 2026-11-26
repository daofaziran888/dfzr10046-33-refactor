"""模块服务基类：共享查询、投影、登记、动作和统计骨架，业务差异留在各模块文件。

读取边界统一走 ``projection.FieldProjection``：

- ``public_fields``（即 ``LIST_FIELDS``）是列表、CSV 和跨模块读取共同使用的公开字段；
- ``reserved_fields`` 是只在详情/动作返回里保留的模块字段，例如「合并至」「冲突原因」
  「偏差率」，以及维度发布采纳快照时记下的「快照编号」「引用批次」；
- CSV 列固定为 ``id + 公开字段 + status``，不因保留字段变宽；
- 所有查询、登记和动作都只作用于 ``self.MODULE``；跨模块读取只拿对方的公开投影，
  绝不回写、也不触碰对方同号条目。
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from app.services.projection import (
    META_FIELDS,
    FieldProjection,
    FrozenProjection,
    module_revision,
    projection_registry,
    row_revision,
)
from app.store import store


class BaseModuleService:
    MODULE = ""
    ENTITY = ""
    LIST_FIELDS: list[str] = []
    # 只在详情里保留的模块字段，不进 CSV（例如「合并至」「冲突原因」「偏差率」）。
    RESERVED_FIELDS: list[str] = []
    REQUIRED_FIELDS: list[str] = []
    STATUS_ORDER: list[str] = []
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []

    @property
    def projection(self) -> FieldProjection:
        """本资源的字段投影规则；详情、列表和导出共用一份。"""
        return FieldProjection(
            module=self.MODULE,
            entity=self.ENTITY,
            public_fields=tuple(self.LIST_FIELDS),
            reserved_fields=tuple(self.RESERVED_FIELDS),
        )

    # ---- 投影 ----

    def project_detail(self, row: Mapping[str, Any]) -> dict[str, Any]:
        """详情投影：公开字段 + 保留字段 + 共用元字段。

        - 已保存的空串保留为 ``""``，已保存的 ``"0"``/``"否"`` 原样保留；
        - 行里没有的字段不补空串，缺失与空值可区分；
        - 不属于本资源声明的键（例如另一模块同号条目的字段）一律丢弃。
        """
        return self.projection.detail(row)

    def project_public(self, row: Mapping[str, Any]) -> dict[str, Any]:
        """公开投影：跨模块读取只按目标资源的公开字段契约取数。"""
        allowed = (*META_FIELDS, *self.LIST_FIELDS)
        return {key: value for key, value in row.items() if key in allowed}

    def project_row(self, row: Mapping[str, Any]) -> dict[str, Any]:
        """列表/动作返回沿用公开字段集：与旧调用看到的字段一致。

        保留字段不进列表，只走详情；这样发布页拿到同号记录时也只按公开字段解释。
        """
        return self.project_public(row)

    def project_export_row(self, row: Mapping[str, Any]) -> list[Any]:
        return self.projection.export_row(row)

    def revision_of(self, row: Mapping[str, Any]) -> str:
        return row_revision(row)

    def current_revision(self) -> str:
        """模块当前版本号；任何一行变化都会改变它。"""
        return module_revision(store.snapshot_rows(self.MODULE))

    # ---- 读取 ----

    def filter_rows(
        self,
        rows: Iterable[Mapping[str, Any]],
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
    ) -> list[Mapping[str, Any]]:
        """按公开字段筛选任意行集合（仓库行或冻结投影行）。"""
        selected = list(rows)
        for field, expected in (filters or {}).items():
            if field in self.LIST_FIELDS:
                selected = [
                    row for row in selected
                    if expected.casefold() in str(row.get(field, "")).casefold()
                ]
        if keyword and self.LIST_FIELDS:
            field = self.LIST_FIELDS[0]
            selected = [
                row for row in selected
                if keyword.casefold() in str(row.get(field, "")).casefold()
            ]
        if status:
            selected = [row for row in selected if row.get("status") == status]
        return selected

    def filtered_rows(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
    ) -> list[Mapping[str, Any]]:
        return self.filter_rows(
            store.rows(self.MODULE), filters=filters, keyword=keyword, status=status,
        )

    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        items, total, _ = self.list_entries_versioned(
            filters=filters, keyword=keyword, status=status, page=page, size=size,
        )
        return items, total

    def list_entries_versioned(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int, str]:
        """列表与版本号在同一把锁内产出，版本一定对应当前这一页数据。"""
        with store.transaction():
            rows = self.filtered_rows(filters=filters, keyword=keyword, status=status)
            total = len(rows)
            start = (page - 1) * size
            items = [self.project_row(row) for row in rows[start:start + size]]
            version = module_revision(rows)
        return items, total, version

    def freeze_read(
        self, *, expected_revision: str | None = None,
    ) -> FrozenProjection | None:
        """在仓库锁内冻结一轮模块投影。

        ``expected_revision`` 有值时，只有当前模块版本与之一致才会冻结；
        不一致返回 ``None``，由调用方请用户重新获取，而不是把新旧数据拼在一起。
        """
        with store.transaction():
            rows = store.snapshot_rows(self.MODULE)
            version = module_revision(rows)
            if expected_revision is not None and version != expected_revision:
                return None
            return projection_registry.freeze(
                self.MODULE, version=version, rows=rows,
            )

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        """详情读的是仓库副本再投影，调用方拿到的是冻结快照。"""
        entry, _ = self.get_entry_versioned(entry_id)
        return entry

    def get_entry_versioned(
        self, entry_id: int,
    ) -> tuple[dict[str, Any] | None, str]:
        """详情与读取版本在同一把锁内产出，避免详情与版本号错位。"""
        with store.transaction():
            row = store.find(self.MODULE, entry_id)
            version = module_revision(store.rows(self.MODULE))
            if row is None:
                return None, version
            return self.project_detail(row), version

    def get_raw_entry(self, entry_id: int) -> dict[str, Any] | None:
        """模块内部按需取原始行（真实引用），仅供本模块服务改写状态。"""
        return store.find(self.MODULE, entry_id)

    def find_by_business_number(
        self, business_number: str,
    ) -> tuple[dict[str, Any], str] | None:
        """按模块自己的业务主键定位一行，返回详情投影和读取版本。"""
        field = getattr(self, "IDENTITY_FIELD", None)
        if not field or field not in self.LIST_FIELDS:
            return None
        with store.transaction():
            rows = store.rows(self.MODULE)
            version = module_revision(rows)
            for row in rows:
                if str(row.get(field, "")) == business_number:
                    return self.project_detail(row), version
        return None

    def get_entry_by_business_number(
        self, business_number: str,
    ) -> tuple[dict[str, Any] | None, str]:
        version = self.current_revision()
        found = self.find_by_business_number(business_number)
        if found is None:
            return None, version
        return found

    # ---- 写入 ----

    def build_entry(self, values: Mapping[str, Any]) -> dict[str, Any]:
        """按公开字段登记一行；未填字段保留缺失，不补空串。

        调用方显式给出的保留字段（例如发布记录登记时附带的「快照编号」）一并保存，
        但不会进入列表公开字段或 CSV。
        """
        with store.transaction():
            rows = store.rows(self.MODULE)
            entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
            entry.update({field: values.get(field) for field in self.LIST_FIELDS})
            for field in self.RESERVED_FIELDS:
                if field in values:
                    entry[field] = values[field]
            entry["status"] = self.STATUS_ORDER[0]
            entry["pending"] = True
            entry["abnormal"] = False
            rows.append(entry)
        return entry

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """旧登记入口：返回字段与状态和原来一致（仅公开字段 + 元字段）。"""
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        entry = self.build_entry(values)
        return self.project_public(entry), []

    def run_action(
        self, entry_id: int, action: str, *, context: Mapping[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """动作只按目标模块的行处理；失败返回原错误消息且不改状态。

        动作返回值沿用详情投影：本资源声明的字段（含历史保留字段如「合并至」
        「冲突原因」「偏差率」）都保留，另一模块的字段不会混进来。
        """
        with store.transaction():
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            target = self.ACTION_RULES.get(action)
            if target is None:
                return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
            self.apply_action(entry, action, target, context=context)
            return self.project_detail(entry), f"{self.ENTITY}已{action}"

    def apply_action(
        self,
        entry: dict[str, Any],
        action: str,
        target: str,
        *,
        context: Mapping[str, Any] | None = None,
    ) -> None:
        """把动作落到目标行上；子类可覆盖以补充字段。"""
        entry["status"] = target
        entry["pending"] = target != self.STATUS_ORDER[-1]
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS

    def domain_snapshot(self) -> dict[str, Any]:
        """输出模块级数据质量快照，供跨模块消费和题位源码锚点使用。"""
        rows = store.rows(self.MODULE)
        by_status = {
            status: sum(1 for row in rows if row.get("status") == status)
            for status in self.STATUS_ORDER
        }
        return {
            "module": self.MODULE,
            "entity": self.ENTITY,
            "artifact": f"{self.ENTITY}数据集",
            "count": len(rows),
            "by_status": by_status,
            "abnormal": sum(1 for row in rows if row.get("abnormal")),
        }

    # ---- 跨模块只读 ----

    def read_public_rows(
        self, module: str, *, filters: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        """跨模块读取：只按目标资源的公开字段契约返回，绝不触碰其保留字段或改写它。"""
        from app.services import service_for

        other = service_for(module)
        if other is None:
            return []
        return other.read_projection(filters=filters)

    def read_projection(
        self, *, filters: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        rows: Sequence[Mapping[str, Any]] = store.snapshot_rows(self.MODULE)
        if filters:
            rows = [
                row for row in rows
                if all(
                    field in self.LIST_FIELDS
                    and str(expected).casefold() in str(row.get(field, "")).casefold()
                    for field, expected in filters.items()
                )
            ]
        return [self.project_public(row) for row in rows]
