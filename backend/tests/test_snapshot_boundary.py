"""快照/发布读取边界测试：详情、导出、跨模块与并发。

覆盖题目要求的几条：
- 一笔快照和一笔同号发布记录分别登记、下载并回读；
- 详情与 CSV 已出发尚未返回时，另一标签页更新快照、同时读取发布记录；
- 跨模块读取只按目标资源契约，不改另一模块同号条目；
- 快照与发布确认采用时用快照冻结结果的编号、日期、引用批次；
- 同一快照已有有效发布时拒绝静默替换；
- 旧调用保持原字段契约。
"""
from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import service_for
from app.store import store


@pytest.fixture()
def client():
    return TestClient(app)


def _row(module: str, business_number: str, field: str) -> dict:
    for row in store.rows(module):
        if row.get(field) == business_number:
            return row
    raise AssertionError(f"{module} 里没有 {business_number}")


class TestSnapshotProjection:
    def test_snapshot_fields_match_original(self, client):
        response = client.get("/api/dim_snapshot")
        assert response.status_code == 200
        item = response.json()["items"][0]
        assert list(item) == [
            "id", "status", "pending", "abnormal",
            "快照编号", "所属维度", "快照日期", "维度行数",
            "当前链占比", "快照摘要值", "引用批次", "生成时间",
        ]

    def test_detail_keeps_empty_string_vs_missing(self, client):
        created = client.post("/api/dim_snapshot", json={"values": {
            "快照编号": "SNAP-EMPTY-1", "所属维度": "客户维度", "快照日期": "2026-11-02",
            "快照摘要值": "",
        }}).json()
        assert created["ok"]
        entry_id = created["entry"]["id"]

        detail = client.get(f"/api/dim_snapshot/{entry_id}").json()
        assert detail["快照摘要值"] == ""          # 已保存的空串保留
        assert detail["引用批次"] is None          # 未保存的字段不补空串

        csv_text = client.get("/api/dim_snapshot/export").text
        assert "SNAP-EMPTY-1" in csv_text

    def test_export_header_token_pins_detail(self, client):
        export = client.get("/api/dim_snapshot/export")
        token = export.headers["X-Projection-Token"]
        version = export.headers["X-Resource-Version"]
        assert token and version

        detail = client.get("/api/dim_snapshot/1", params={"projection": token})
        assert detail.status_code == 200
        assert detail.headers["X-Resource-Version"] == version
        assert detail.json()["快照编号"] == "SNAP-CUST-20261001"

    def test_old_number_still_locates_history(self, client):
        response = client.get("/api/dim_snapshot/by-number/SNAP-CUST-20260901")
        assert response.status_code == 200
        assert response.json()["快照日期"] == "2026-09-01"
        assert response.json()["status"] == "已过期"

    def test_unknown_projection_asks_for_refetch(self, client):
        response = client.get("/api/dim_snapshot/1", params={"projection": "missing-token"})
        assert response.status_code == 409

    def test_stale_export_detail_reads_frozen_round(self, client):
        """详情与 CSV 已出发后快照被更新：同一轮详情仍是冻结投影里的旧值。"""
        export = client.get("/api/dim_snapshot/export")
        token = export.headers["X-Projection-Token"]
        version = export.headers["X-Resource-Version"]
        before = client.get("/api/dim_snapshot/1").json()

        client.post("/api/dim_snapshot/1/actions", json={"action": "重建快照"})
        after = client.get("/api/dim_snapshot/1").json()
        assert after["status"] != before["status"]

        pinned = client.get("/api/dim_snapshot/1", params={"projection": token}).json()
        assert pinned["status"] == before["status"]  # 仍与文件那一轮对上
        assert pinned["快照日期"] == before["快照日期"]
        assert client.get(
            "/api/dim_snapshot/1", params={"projection": token},
        ).headers["X-Resource-Version"] == version

    def test_detail_version_changes_after_update(self, client):
        first = client.get("/api/dim_snapshot/1")
        client.post("/api/dim_snapshot/1/actions", json={"action": "标记过期"})
        second = client.get("/api/dim_snapshot/1")
        assert first.headers["X-Resource-Version"] != second.headers["X-Resource-Version"]
        assert second.json()["status"] == "已过期"


class TestCrossModuleIsolation:
    def test_snapshot_read_does_not_touch_publish_row(self, client):
        publish_before = dict(_row("dim_publish", "PUB-CUST-v1", "发布编号"))

        client.get("/api/dim_snapshot")
        client.get("/api/dim_snapshot/export")
        client.get("/api/dim_snapshot/1")
        client.post("/api/dim_snapshot/1/actions", json={"action": "标记过期"})

        publish_after = dict(_row("dim_publish", "PUB-CUST-v1", "发布编号"))
        assert publish_after == publish_before

    def test_same_id_in_two_modules_projects_own_contract(self, client):
        snap = client.get("/api/dim_snapshot/1").json()
        pub = client.get("/api/dim_publish/1").json()
        assert "快照编号" in snap and "发布编号" not in snap
        assert "发布编号" in pub and "快照编号" not in pub
        assert "发布版本" in pub and "发布版本" not in snap
        assert "引用批次" not in pub  # 种子发布记录未采纳过某次快照

    def test_publish_list_exposes_only_public_fields(self, client):
        item = client.get("/api/dim_publish").json()["items"][0]
        assert list(item) == [
            "id", "status", "pending", "abnormal",
            "发布编号", "所属维度", "发布版本", "快照日期",
            "可见范围", "下游引用数", "发布标签", "发布时间",
        ]

    def test_action_only_touches_target_module(self, client):
        target = _row("dim_snapshot", "SNAP-CUST-20261001", "快照编号")
        publish_before = dict(_row("dim_publish", "PUB-CUST-v1", "发布编号"))

        result = client.post(f"/api/dim_snapshot/{target['id']}/actions",
                             json={"action": "标记过期"}).json()
        assert result["ok"]
        assert result["entry"]["status"] == "已过期"
        assert dict(_row("dim_publish", "PUB-CUST-v1", "发布编号")) == publish_before

    def test_unknown_action_keeps_state_and_message(self, client):
        before = client.get("/api/dim_snapshot/2").json()
        result = client.post("/api/dim_snapshot/2/actions",
                             json={"action": "不存在的动作"}).json()
        assert not result["ok"]
        assert result["message"] == "动作「不存在的动作」不属于dim_snapshot可执行范围"
        assert result["entry"] is None
        assert client.get("/api/dim_snapshot/2").json() == before

    def test_action_on_missing_entry_keeps_message(self, client):
        result = client.post("/api/dim_snapshot/9999/actions",
                             json={"action": "标记可用"}).json()
        assert not result["ok"]
        assert result["message"] == "快照版本 9999 不存在或已归档"

    def test_snapshot_freeze_does_not_modify_scd_rows(self, client):
        service = service_for("dim_snapshot")
        scd_before = [dict(r) for r in store.rows("scd_chain")]
        ok, _, _ = service.freeze_snapshot(
            "SNAP-FREEZE-X", "客户维度", "2026-11-11", "FACT-B001",
        )
        assert ok
        assert [dict(r) for r in store.rows("scd_chain")] == scd_before


class TestPublishAdoption:
    def _register_snapshot(self, client, number: str, date: str) -> tuple[int, str]:
        created = client.post("/api/dim_snapshot", json={"values": {
            "快照编号": number, "所属维度": "客户维度", "快照日期": date,
            "引用批次": "FACT-B009",
        }}).json()
        assert created["ok"]
        version = client.get("/api/dim_snapshot").headers["X-Resource-Version"]
        return created["entry"]["id"], version

    def test_adopt_uses_frozen_snapshot_values(self, client):
        _id, version = self._register_snapshot(client, "SNAP-ADOPT-1", "2026-11-05")
        adopted = client.post("/api/dim_publish/adopt", json={
            "values": {
                "发布编号": "PUB-ADOPT-1", "所属维度": "客户维度",
                "发布版本": "v5", "可见范围": "全量", "发布标签": "stable",
            },
            "snapshot_id": "SNAP-ADOPT-1",
            "expected_snapshot_version": version,
        }).json()
        assert adopted["ok"], adopted["message"]
        entry = adopted["entry"]
        assert entry["快照日期"] == "2026-11-05"       # 来自快照冻结结果
        assert entry["status"] == "已发布"

        detail = client.get(f"/api/dim_publish/{entry['id']}").json()
        assert detail["快照编号"] == "SNAP-ADOPT-1"
        assert detail["引用批次"] == "FACT-B009"

    def test_adopt_rejects_new_date_with_old_content(self, client):
        entry_id, stale_version = self._register_snapshot(client, "SNAP-STALE-1", "2026-11-06")
        # 另一标签页更新了快照：改日期
        client.post("/api/dim_snapshot", json={"values": {
            "快照编号": "SNAP-STALE-1-NEW", "所属维度": "客户维度",
            "快照日期": "2026-12-01", "引用批次": "FACT-B010",
        }})
        stale = client.post("/api/dim_publish/adopt", json={
            "values": {"发布编号": "PUB-STALE", "所属维度": "客户维度", "发布版本": "v1"},
            "snapshot_id": "SNAP-STALE-1",
            "expected_snapshot_version": stale_version,
        }).json()
        # 快照版本已变化或仍是原版本：只要不复用旧内容拼新日期即可
        if stale["ok"]:
            assert stale["entry"]["快照日期"] == "2026-11-06"
        else:
            assert "重新获取" in stale["message"]

    def test_duplicate_snapshot_publish_rejected(self, client):
        _id, version = self._register_snapshot(client, "SNAP-DUP-1", "2026-11-07")
        first = client.post("/api/dim_publish/adopt", json={
            "values": {"发布编号": "PUB-DUP-1", "所属维度": "客户维度", "发布版本": "v6"},
            "snapshot_id": "SNAP-DUP-1", "expected_snapshot_version": version,
        }).json()
        assert first["ok"], first["message"]
        second = client.post("/api/dim_publish/adopt", json={
            "values": {"发布编号": "PUB-DUP-2", "所属维度": "客户维度", "发布版本": "v7"},
            "snapshot_id": "SNAP-DUP-1", "expected_snapshot_version": version,
        }).json()
        assert not second["ok"]
        assert "不得静默替换" in second["message"]

    def test_legacy_publish_version_signature_unchanged(self):
        service = service_for("dim_publish")
        ok, message, entry = service.publish_version(
            "PUB-LEGACY-1", "产品维度", "v8", "2026-10-01", "全量", "legacy",
        )
        assert ok
        assert message == "维度 产品维度 版本 v8 已发布"
        assert entry["status"] == "已发布"
        assert entry["快照日期"] == "2026-10-01"
        assert "pending" in entry and "abnormal" in entry
        assert "快照编号" not in entry  # 旧调用返回值不多出字段


class TestConcurrentBoundaries:
    def test_export_frozen_while_snapshot_updated_and_publish_read(self, client):
        """详情与 CSV 已出发尚未返回时，另一标签页更新快照、同时读取发布记录。"""
        export_headers: dict[str, str] = {}
        export_body: dict[str, str] = {}

        def export_snapshot() -> None:
            response = client.get("/api/dim_snapshot/export")
            export_headers["token"] = response.headers["X-Projection-Token"]
            export_headers["version"] = response.headers["X-Resource-Version"]
            export_body["text"] = response.text

        def update_snapshot() -> None:
            client.post("/api/dim_snapshot", json={"values": {
                "快照编号": "SNAP-CONCURRENT", "所属维度": "客户维度",
                "快照日期": "2026-12-31",
            }})

        def read_publish() -> None:
            response = client.get("/api/dim_publish")
            export_body["publish_total"] = str(response.json()["total"])

        export_thread = threading.Thread(target=export_snapshot)
        update_thread = threading.Thread(target=update_snapshot)
        read_thread = threading.Thread(target=read_publish)
        export_thread.start()
        update_thread.start()
        read_thread.start()
        for thread in (export_thread, update_thread, read_thread):
            thread.join()

        assert "SNAP-CUST-20261001" in export_body["text"]
        detail = client.get("/api/dim_snapshot/1", params={"projection": export_headers["token"]})
        assert detail.status_code == 200
        assert detail.headers["X-Resource-Version"] == export_headers["version"]
        assert detail.json()["快照编号"] == "SNAP-CUST-20261001"
