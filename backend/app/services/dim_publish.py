"""维度发布领域服务：版本化发布维度快照数据集给下游，校验导出版本不得静默替换。

读取边界：
- 列表/CSV 仍只暴露原有 8 个公开字段；「快照编号」「引用批次」是详情保留字段，
  用来证明这条发布采纳的是哪一次快照冻结结果；
- 确认采用时只从快照资源读取一次冻结结果（编号、日期、引用批次），不把发布页
  新读到的日期与旧出档内容拼在一起；
- 同一快照已有有效发布时拒绝静默替换，沿用原有错误消息。
"""
from __future__ import annotations

from typing import Any, Mapping

from app.services.base import BaseModuleService
from app.services.dim_snapshot import DimSnapshotService
from app.store import store


class DimPublishService(BaseModuleService):
    MODULE = "dim_publish"
    ENTITY = "发布版本"
    LIST_FIELDS = ["发布编号", "所属维度", "发布版本", "快照日期", "可见范围", "下游引用数", "发布标签", "发布时间"]
    # 采纳快照时记下的出处；只在详情/动作返回里保留，不进列表和 CSV。
    RESERVED_FIELDS = ["快照编号", "引用批次"]
    REQUIRED_FIELDS = ["发布编号", "所属维度", "发布版本"]
    STATUS_ORDER = ["待发布", "发布中", "已发布", "已撤回"]
    ACTION_RULES = {"启动发布": "发布中", "确认发布": "已发布", "撤回发布": "已撤回"}
    NEGATIVE_ACTIONS = []

    # 发布编号是本模块的业务主键；发布页按同编号读取时按它定位，快照同号条目互不干扰。
    IDENTITY_FIELD = "发布编号"

    def _snapshot_service(self) -> DimSnapshotService:
        from app.services import service_for

        service = service_for("dim_snapshot")
        if not isinstance(service, DimSnapshotService):
            raise RuntimeError("维度快照服务未注册")
        return service

    def _effective_publish_for_snapshot(self, snapshot_id: str) -> Mapping[str, Any] | None:
        """同一快照已有未撤回的发布版本；只读本模块行，不碰快照资源。"""
        for row in store.rows(self.MODULE):
            if row.get("快照编号") == snapshot_id and row.get("status") == "已发布":
                return row
        return None

    def adopt_snapshot(
        self,
        *,
        values: Mapping[str, Any],
        snapshot_id: str,
        expected_snapshot_version: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """发布页确认采用：只认快照冻结结果，不接另一页的新日期。

        ``values`` 仍是旧登记载荷（发布编号/所属维度/发布版本等公开字段）；
        快照日期、快照编号和引用批次均由快照资源一次读齐。
        """
        publish_id = str(values.get("发布编号") or "").strip()
        version = str(values.get("发布版本") or "").strip()
        missing = [
            field for field, value in (
                ("发布编号", publish_id),
                ("所属维度", str(values.get("所属维度") or "").strip()),
                ("发布版本", version),
            )
            if not value
        ]
        if missing:
            return None, f"缺少必填字段：{'、'.join(missing)}"

        dim_name = str(values.get("所属维度") or "").strip()
        visible_scope = str(values.get("可见范围") or "全量")
        label = str(values.get("发布标签") or "")

        with store.transaction():
            snap_service = self._snapshot_service()
            if expected_snapshot_version is not None \
                    and snap_service.current_revision() != expected_snapshot_version:
                return None, "快照详情已更新，请重新获取后再确认采用"

            frozen = snap_service.snapshot_frozen_values(snapshot_id)
            if frozen is None:
                return None, f"快照 {snapshot_id} 不存在或已归档"
            if str(frozen.get("所属维度") or "") != dim_name:
                return None, (
                    f"快照 {snapshot_id} 属于维度 {frozen.get('所属维度')}，"
                    f"与发布维度 {dim_name} 不一致"
                )

            existing = self._effective_publish_for_snapshot(snapshot_id)
            if existing is not None:
                return None, (
                    f"快照 {snapshot_id} 已有发布版本 {existing.get('发布版本')}，不得静默替换"
                )
            if self._duplicate_version(dim_name, version) is not None:
                return None, (
                    f"维度 {dim_name} 版本 {version} 已有发布记录，不得静默替换"
                )

            entry = self._create_publish(
                publish_id=publish_id, dim_name=dim_name, version=version,
                snapshot_date=str(frozen.get("快照日期") or ""),
                visible_scope=visible_scope, label=label,
                snapshot_id=str(frozen.get("快照编号") or snapshot_id),
                ref_batch=frozen.get("引用批次"),
            )
            return self.project_public(entry), f"维度 {dim_name} 版本 {version} 已发布"

    def publish_version(
        self, publish_id: str, dim_name: str, version: str,
        snapshot_date: str, visible_scope: str, label: str,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """发布维度版本：绑定快照日期与可见范围。

        旧调用保持原签名与字段：按「所属维度 + 快照日期」定位同一份快照冻结结果，
        找到时用快照自己的日期和引用批次入账；找不到时沿用旧行为按传入日期入账。
        """
        with store.transaction():
            conflict = self._duplicate_version(dim_name, version)
            if conflict is not None:
                return False, (
                    f"维度 {dim_name} 版本 {version} 已有发布记录，不得静默替换"
                ), None

            snap_service = self._snapshot_service()
            frozen = None
            for row in snap_service.read_projection(
                filters={"所属维度": dim_name, "快照日期": snapshot_date},
            ):
                frozen = row
                break
            if frozen is not None:
                snapshot_id = str(frozen.get("快照编号") or "")
                existing = self._effective_publish_for_snapshot(snapshot_id)
                if existing is not None:
                    return False, (
                        f"快照 {snapshot_id} 已有发布版本 {existing.get('发布版本')}，不得静默替换"
                    ), None
                entry = self._create_publish(
                    publish_id=publish_id, dim_name=dim_name, version=version,
                    snapshot_date=str(frozen.get("快照日期") or snapshot_date),
                    visible_scope=visible_scope, label=label,
                    snapshot_id=snapshot_id, ref_batch=frozen.get("引用批次"),
                )
            else:
                entry = self._create_publish(
                    publish_id=publish_id, dim_name=dim_name, version=version,
                    snapshot_date=snapshot_date, visible_scope=visible_scope,
                    label=label, snapshot_id=None, ref_batch=None,
                )
            return True, f"维度 {dim_name} 版本 {version} 已发布", self.project_public(entry)

    def _duplicate_version(self, dim_name: str, version: str) -> Mapping[str, Any] | None:
        for row in store.rows(self.MODULE):
            if row.get("所属维度") == dim_name and row.get("发布版本") == version \
                    and row.get("status") == "已发布":
                return row
        return None

    def _create_publish(
        self,
        *,
        publish_id: str,
        dim_name: str,
        version: str,
        snapshot_date: str,
        visible_scope: str,
        label: str,
        snapshot_id: str | None,
        ref_batch: Any,
    ) -> dict[str, Any]:
        rows = store.rows(self.MODULE)
        entry = {
            "发布编号": publish_id, "所属维度": dim_name,
            "发布版本": version, "快照日期": snapshot_date,
            "可见范围": visible_scope, "下游引用数": "0",
            "发布标签": label, "发布时间": "2026-11-21",
            "status": "已发布", "pending": False, "abnormal": False,
        }
        if snapshot_id is not None:
            entry["快照编号"] = snapshot_id
        if ref_batch is not None:
            entry["引用批次"] = ref_batch
        entry["id"] = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        rows.append(entry)
        return entry

    def withdraw_publish(self, publish_id: str) -> tuple[bool, str]:
        """撤回发布：更新已撤回状态。"""
        with store.transaction():
            rows = store.rows(self.MODULE)
            for r in rows:
                if r.get("发布编号") == publish_id:
                    if r.get("status") == "已撤回":
                        return False, f"发布 {publish_id} 已撤回"
                    r["status"] = "已撤回"
                    r["pending"] = False
                    return True, f"发布 {publish_id} 已撤回"
            return False, f"发布 {publish_id} 不存在"

    def count_downstream_refs(self, dim_name: str) -> int:
        """统计下游引用数。"""
        rows = store.rows(self.MODULE)
        return sum(1 for r in rows if r.get("所属维度") == dim_name and r.get("status") == "已发布")
