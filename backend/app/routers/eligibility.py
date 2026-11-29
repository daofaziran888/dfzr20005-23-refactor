"""转场蜂群资格接口：蜂群确认回执查询与待发复核。

固定路径必须在通用资源路由 ``/api/{module}`` 之前注册，否则会被动态
模块路径抢先匹配。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.services import service_for

router = APIRouter(prefix="/api", tags=["转场蜂群资格"])


@router.get("/colony/{colony_id}/receipts")
def colony_receipts(colony_id: int) -> dict[str, object]:
    """蜂群管理员按蜂群编号查询历次确认/撤回回执。"""
    service = service_for("colony")
    if service is None or service.get_entry(colony_id) is None:
        raise HTTPException(status_code=404, detail=f"蜂群 {colony_id} 不存在或已归档")
    items = service.receipts(colony_id)
    return {"items": items, "total": len(items)}


@router.get("/colony/receipts/{receipt_id}/recheck-plans")
def recheck_plans(receipt_id: int) -> dict[str, object]:
    """从蜂群确认回执发起待发复核，返回引用同一蜂群的待复核转场计划。"""
    migration_service = service_for("migration")
    receipt = migration_service.get_eligibility_receipt(receipt_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"确认回执 {receipt_id} 不存在")
    items = migration_service.recheck_plans_for_receipt(receipt_id)
    return {"items": items, "total": len(items), "receipt": receipt}


@router.get("/migration/eligibility-receipts/{receipt_id}")
def eligibility_receipt(receipt_id: int) -> dict[str, object]:
    """调度出具原受理结论时核对所采用的那次蜂群确认。"""
    migration_service = service_for("migration")
    receipt = migration_service.get_eligibility_receipt(receipt_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"确认回执 {receipt_id} 不存在")
    return receipt
