"""蜂群管理领域服务：蜂群必须挂靠在已确认的蜂场下，为后续转场、病害防治、采收提供基础对象。

蜂群确认、撤回都通过转场蜂群资格的共用办理逻辑落确认回执；撤回时引用该
蜂群的待发转场计划会被挂入待复核，蜂群管理员可按当次确认回执找到它们。
"""
from __future__ import annotations

from typing import Any

from app.services import migration_eligibility as eligibility
from app.services.base import BaseModuleService
from app.store import store


class ColonyService(BaseModuleService):
    MODULE = "colony"
    ENTITY = "蜂群"
    OPERATION_TERM = "登记蜂群"
    LIST_FIELDS = ["蜂种品系", "群势框数", "蜂王年龄", "产卵能力", "关联蜂场", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["蜂种品系", "群势框数", "蜂王年龄", "关联蜂场"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"登记蜂群": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def validate_create(self, values: dict[str, Any]) -> tuple[bool, str]:
        apiary_id = values.get("关联蜂场")
        if apiary_id is not None:
            try:
                aid = int(apiary_id)
            except (ValueError, TypeError):
                return False, f"关联蜂场 ID 无效：{apiary_id}"
            if not store.exists("apiary_site", aid):
                return False, f"关联蜂场 {aid} 不存在或已被撤回"
        return True, ""

    def validate_action(self, entry: dict[str, Any], action: str) -> tuple[bool, str]:
        if action == "登记蜂群":
            apiary_id = entry.get("关联蜂场")
            if apiary_id is not None:
                try:
                    aid = int(apiary_id)
                except (ValueError, TypeError):
                    return False, f"关联蜂场 ID 无效：{apiary_id}"
                if not store.exists_confirmed("apiary_site", aid):
                    return False, f"关联蜂场 {aid} 未确认，请先确认蜂场后再确认蜂群"
        return True, ""

    def after_action(
        self,
        entry: dict[str, Any],
        action: str,
        snapshot: dict[str, Any] | None = None,
    ) -> None:
        if action not in ("登记蜂群", "撤回记录"):
            return
        colony_id = int(entry["id"])
        event_type = (
            eligibility.COLONY_CONFIRM_EVENT
            if action == "登记蜂群"
            else eligibility.COLONY_WITHDRAW_EVENT
        )
        receipt = eligibility.append_colony_receipt(colony_id, event_type)
        entry["最近回执"] = receipt["id"]
        if action == "撤回记录":
            # 蜂群值班：找出引用该蜂群、因此需要重新核验的旧待发计划。
            eligibility.mark_pending_migrations_for_recheck(colony_id, receipt)

    def receipts(self, colony_id: int) -> list[dict[str, Any]]:
        """蜂群管理员按蜂群编号查询当次及历次确认回执。"""
        return eligibility.list_colony_receipts(colony_id)

    def recheck_plans(self, receipt_id: int) -> list[dict[str, Any]]:
        """按当次确认回执定位需复核的待发转场计划。"""
        return eligibility.recheck_plans_for_receipt(receipt_id)
