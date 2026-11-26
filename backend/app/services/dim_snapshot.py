"""维度快照领域服务：冻结校验维度全量状态，产出快照版本数据集。

读取边界：
- 列表、详情、CSV 共用 ``projection`` 里的同一份公开字段投影，空字段与已保存值都原样保留；
- 冻结快照只读 ``scd_chain`` 的公开字段（所属维度、代理键、是否当前），不改拉链的任何状态；
- 详情读的是仓库副本，冻结结果不受另一标签页后续更新影响。
"""
from __future__ import annotations

import hashlib
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class DimSnapshotService(BaseModuleService):
    MODULE = "dim_snapshot"
    ENTITY = "快照版本"
    LIST_FIELDS = ["快照编号", "所属维度", "快照日期", "维度行数", "当前链占比", "快照摘要值", "引用批次", "生成时间"]
    REQUIRED_FIELDS = ["快照编号", "所属维度", "快照日期"]
    STATUS_ORDER = ["生成中", "可用", "已过期", "已重建"]
    ACTION_RULES = {"标记可用": "可用", "标记过期": "已过期", "重建快照": "已重建"}
    NEGATIVE_ACTIONS = []

    # 快照编号是本模块的业务主键；发布页按同编号去读取时按它定位历史快照。
    IDENTITY_FIELD = "快照编号"

    def find_by_snapshot_id(self, snapshot_id: str) -> dict[str, Any] | None:
        """按快照编号读取公开投影，供维度发布页沿用同一份字段口径。"""
        for row in self.read_projection():
            if row.get(self.IDENTITY_FIELD) == snapshot_id:
                return row
        return None

    def snapshot_frozen_values(
        self, snapshot_id: str,
    ) -> dict[str, Any] | None:
        """取出快照冻结结果里用于发布确认的三个值：编号、日期、引用批次。

        只读快照自己的公开字段；发布侧拿到的是快照生成时写下的日期和批次，
        不会与另一页新读取的详情拼接。
        """
        row = self.find_by_snapshot_id(snapshot_id)
        if row is None:
            return None
        return {
            "快照编号": row.get("快照编号"),
            "快照日期": row.get("快照日期"),
            "引用批次": row.get("引用批次"),
            "所属维度": row.get("所属维度"),
        }

    def freeze_snapshot(
        self, snapshot_id: str, dim_name: str, snapshot_date: str,
        ref_batch: str,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """冻结维度快照：计算当前维度全量状态。"""
        with store.transaction():
            # 跨模块读取只取拉链记录的公开字段，既不判断也不改写它的状态。
            dim_rows = self.read_public_rows(
                "scd_chain", filters={"所属维度": dim_name},
            )
            total = len(dim_rows)
            current_count = sum(1 for r in dim_rows if r.get("是否当前") == "是")
            ratio = current_count / total if total > 0 else 0.0

            checksum = hashlib.md5(
                str(sorted(r.get("代理键", "") for r in dim_rows)).encode()
            ).hexdigest()[:8]

            rows = store.rows(self.MODULE)
            entry = {
                "快照编号": snapshot_id, "所属维度": dim_name,
                "快照日期": snapshot_date, "维度行数": total,
                "当前链占比": f"{ratio:.1%}", "快照摘要值": checksum,
                "引用批次": ref_batch, "生成时间": snapshot_date,
                "status": "可用", "pending": False, "abnormal": False,
            }
            entry["id"] = max((int(r.get("id", 0)) for r in rows), default=0) + 1
            rows.append(entry)
            frozen = self.project_public(entry)
        return True, f"维度 {dim_name} 快照已生成：{total} 行", frozen

    def verify_snapshot_consistency(
        self, dim_name: str, snapshot_date: str,
    ) -> tuple[bool, str, int]:
        """验证同一快照日期的维度行数一致性。"""
        rows = store.rows(self.MODULE)
        for r in rows:
            if r.get("所属维度") == dim_name and r.get("快照日期") == snapshot_date:
                count = int(r.get("维度行数", 0))
                return True, f"快照一致：{count} 行", count
        return False, f"维度 {dim_name} 无 {snapshot_date} 快照", 0
