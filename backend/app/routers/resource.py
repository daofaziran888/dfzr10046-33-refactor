"""统一资源接口：查询、导出、登记和动作按模块 key 分派到领域服务。

读取边界说明（快照页与发布页共用）：

- 列表、详情、导出都只按 ``module`` 自己的字段投影取数，另一模块同号条目不会被带出，
  也不会被改写；
- 导出在请求进入时冻结一轮投影并写进 CSV；响应头带上 ``X-Projection-Token`` 和
  ``X-Resource-Version``。用该 token 读取详情，拿到的一定是同一轮版本；
- token 失效或版本对不上时返回 409，提示重新获取，而不是把新旧数据拼在一起；
- 详情不带 token 时读当前冻结副本并返回当前版本号。
"""
from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse

from app.schemas import ActionPayload, ActionResult, AdoptPayload, EntryPayload, PageResult
from app.services import service_for

router = APIRouter(prefix="/api", tags=["业务资源"])

VERSION_HEADER = "X-Resource-Version"
TOKEN_HEADER = "X-Projection-Token"


def require_service(module: str):
    service = service_for(module)
    if service is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{module}")
    return service


def _list_filters(request: Request, service) -> dict[str, str]:
    return {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }


@router.get("/{module}", response_model=PageResult[dict])
def list_entries(
    module: str,
    request: Request,
    response: Response,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> PageResult[dict]:
    service = require_service(module)
    items, total, version = service.list_entries_versioned(
        filters=_list_filters(request, service), keyword=keyword, status=status,
        page=page, size=size,
    )
    response.headers[VERSION_HEADER] = version
    return PageResult(items=items, total=total, page=page, size=size)


@router.get("/{module}/export")
def export_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> StreamingResponse:
    service = require_service(module)
    # 请求进入即冻结：筛选、投影和 CSV 写入都基于同一份行，不受并发更新影响。
    frozen = service.freeze_read()
    if frozen is None:
        raise HTTPException(status_code=409, detail="导出读取失败，请重试")
    rows = service.filter_rows(
        frozen.rows, filters=_list_filters(request, service),
        keyword=keyword, status=status,
    )
    output = io.StringIO()
    output.write("﻿")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(service.projection.export_columns)
    for row in rows:
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in service.project_export_row(row)
        ])
    return StreamingResponse(
        iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{module}.csv"',
            TOKEN_HEADER: frozen.token,
            VERSION_HEADER: frozen.version,
        },
    )


@router.get("/{module}/by-number/{business_number}", response_model=dict)
def get_entry_by_number(
    module: str, business_number: str, response: Response,
) -> dict[str, Any]:
    """按业务编号读取：快照按旧编号仍可定位历史。"""
    service = require_service(module)
    field = getattr(service, "IDENTITY_FIELD", None)
    if not field or field not in service.LIST_FIELDS:
        raise HTTPException(status_code=404, detail=f"{service.ENTITY}不支持按业务编号读取")
    entry, version = service.get_entry_by_business_number(business_number)
    if entry is None:
        raise HTTPException(
            status_code=404,
            detail=f"{service.ENTITY} {business_number} 不存在或已归档",
        )
    response.headers[VERSION_HEADER] = version
    return entry


@router.get("/{module}/{entry_id}", response_model=dict)
def get_entry(
    module: str,
    entry_id: int,
    response: Response,
    projection: str | None = Query(default=None),
) -> dict[str, Any]:
    service = require_service(module)
    if projection:
        # 同一轮详情：只从导出那一刻冻结的投影里取，保证与文件逐字段对得上。
        from app.services.projection import projection_registry

        frozen = projection_registry.resolve(projection)
        if frozen is None or frozen.module != module:
            raise HTTPException(status_code=409, detail="投影已失效，请重新获取详情与文件")
        row = frozen.entries.get(entry_id)
        if row is None:
            raise HTTPException(
                status_code=404,
                detail=f"{service.ENTITY} {entry_id} 不存在或已归档",
            )
        response.headers[VERSION_HEADER] = frozen.version
        response.headers[TOKEN_HEADER] = frozen.token
        return service.project_detail(row)

    entry, version = service.get_entry_versioned(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"{service.ENTITY} {entry_id} 不存在或已归档")
    response.headers[VERSION_HEADER] = version
    return entry


@router.post("/{module}", response_model=ActionResult)
def create_entry(module: str, payload: EntryPayload) -> ActionResult:
    service = require_service(module)
    entry, missing = service.create_entry(payload.values)
    if missing:
        return ActionResult(ok=False, message=f"缺少必填字段：{'、'.join(missing)}")
    return ActionResult(ok=True, message=f"{service.ENTITY}已登记", entry=entry)


@router.post("/dim_publish/adopt", response_model=ActionResult)
def adopt_snapshot(payload: AdoptPayload) -> ActionResult:
    """维度发布确认采用：登记一笔发布，快照出处由快照冻结结果提供。

    这是 ``POST /api/dim_publish`` 的补充入口而不是替代：旧页面仍可走原登记接口，
    拿到同样的字段与状态；新入口额外校验快照版本，避免新旧详情被拼成一次采用。
    """
    service = require_service("dim_publish")
    entry, message = service.adopt_snapshot(
        values=payload.values,
        snapshot_id=payload.snapshot_id,
        expected_snapshot_version=payload.expected_snapshot_version,
    )
    if entry is None:
        return ActionResult(ok=False, message=message)
    return ActionResult(ok=True, message=message, entry=entry)


@router.post("/{module}/{entry_id}/actions", response_model=ActionResult)
def run_action(module: str, entry_id: int, payload: ActionPayload) -> ActionResult:
    service = require_service(module)
    entry, message = service.run_action(
        entry_id, payload.action.strip(), context=payload.values,
    )
    return ActionResult(ok=entry is not None, message=message, entry=entry)
