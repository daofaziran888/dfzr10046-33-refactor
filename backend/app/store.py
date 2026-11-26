"""内存数据仓库：给每个业务模块准备一份可筛选、可流转的示例数据。

真实项目里这里会换成数据库访问层；当前实现只依赖标准库，保证克隆下来就能起。
"""
from __future__ import annotations

from threading import RLock
from typing import Any

from app.seed import SEED_ROWS


class Store:
    """内存仓库。

    每个模块一张表，读写都按模块 key 隔离：``rows``/``find`` 永远不会跨表查找，
    因此两个模块里同号条目互不影响。``transaction`` 提供进程内互斥，登记、
    动作和一轮读取投影都在这把锁里完成，避免并发请求读到写了一半的行。
    """

    def __init__(self) -> None:
        self._tables: dict[str, list[dict[str, Any]]] = {
            name: [dict(row) for row in rows] for name, rows in SEED_ROWS.items()
        }
        self._lock = RLock()

    def module_names(self) -> list[str]:
        with self._lock:
            return sorted(self._tables)

    def rows(self, module: str) -> list[dict[str, Any]]:
        """返回模块自己的行表（真实引用，供领域服务原地更新）。"""
        with self._lock:
            return self._tables.setdefault(module, [])

    def find(self, module: str, entry_id: int) -> dict[str, Any] | None:
        """只在指定模块内按 id 查找；不会命中另一模块的同号条目。"""
        with self._lock:
            for row in self.rows(module):
                if int(row.get("id", 0)) == entry_id:
                    return row
            return None

    def snapshot_rows(self, module: str) -> list[dict[str, Any]]:
        """在锁内复制模块的全部行，作为一轮读取的冻结视图。"""
        with self._lock:
            return [dict(row) for row in self._tables.get(module, [])]

    def snapshot_row(self, module: str, entry_id: int) -> dict[str, Any] | None:
        """在锁内复制单行，读取方拿到的是副本，改不到仓库。"""
        with self._lock:
            row = self.find(module, entry_id)
            return None if row is None else dict(row)

    def transaction(self) -> RLock:
        """模块读写的互斥范围；返回的锁可直接用于 ``with``。"""
        return self._lock

    def overview(self) -> dict[str, object]:
        modules: list[dict[str, object]] = []
        for name in self.module_names():
            rows = self.rows(name)
            modules.append({
                "name": name,
                "created": len(rows),
                "pending": sum(1 for row in rows if row.get("pending")),
                "abnormal": sum(1 for row in rows if row.get("abnormal")),
            })
        cards = [
            {"label": "业务模块", "value": len(modules)},
            {"label": "今日新增", "value": sum(int(item["created"]) for item in modules)},
            {"label": "待处理", "value": sum(int(item["pending"]) for item in modules)},
            {"label": "异常量", "value": sum(int(item["abnormal"]) for item in modules)},
        ]
        return {"cards": cards, "modules": modules}


store = Store()
