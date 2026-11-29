"""转场调度领域服务。

转场蜂群资格核验已收拢到 ``migration_eligibility``：登记与排定两个阶段
共用同一套蜂场/蜂群规则，只在生效口径上区分（登记可参照待确认记录，
排定只认实际生效记录）。本服务只保留模块骨架与阶段接线。
"""
from __future__ import annotations

from typing import Any

from app.services import migration_eligibility as eligibility
from app.services.base import BaseModuleService
from app.store import store


class MigrationService(BaseModuleService):
    MODULE = "migration"
    ENTITY = "转场计划"
    OPERATION_TERM = "排定转场"
    LIST_FIELDS = ["出发蜂场", "目标蜜源", "转运日期", "运输车辆", "关联蜂场", "关联蜂群", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["出发蜂场", "目标蜜源", "转运日期", "关联蜂场", "关联蜂群"]
    # 待复核插在已撤回之前：撤回目标仍是状态序最后一个，流转语义不变。
    STATUS_ORDER = ["草稿", "待确认", "已确认", eligibility.RECHECK_STATUS, "已撤回"]
    ACTION_RULES = {"排定转场": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def validate_create(self, values: dict[str, Any]) -> tuple[bool, str]:
        # 登记阶段：存在与归属检查，草稿可参照仍待确认的蜂场、蜂群。
        return eligibility.check_registration(
            values.get("关联蜂场"), values.get("关联蜂群"))

    def validate_action(self, entry: dict[str, Any], action: str) -> tuple[bool, str]:
        if action == "排定转场":
            # 排定阶段：在同一办理时点抓取生效快照，核验已确认状态与目的花期。
            # 只读核验，不向记录写入任何中间状态。
            snapshot = eligibility.build_handling_snapshot(
                entry.get("关联蜂场"), entry.get("关联蜂群"))
            ok, msg, _ = eligibility.check_scheduling(entry, snapshot)
            return ok, msg
        return True, ""

    def run_action(
        self,
        entry_id: int,
        action: str,
        snapshot: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        if action != "排定转场":
            return super().run_action(entry_id, action, snapshot=snapshot)

        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        # 归属与确认资格在同一个可说明的办理时点抓取，核验与落库共用该快照。
        snapshot = snapshot or eligibility.build_handling_snapshot(
            entry.get("关联蜂场"), entry.get("关联蜂群"))
        ok, msg, snapshot = eligibility.check_scheduling(entry, snapshot)
        if not ok:
            return None, msg

        entry["status"] = self.ACTION_RULES[action]
        # 待复核插入状态序后已确认不再是倒数第二位，排定成功的计划按原语义
        # 不属于待处理。
        entry["pending"] = False
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        self.after_action(entry, action, snapshot=snapshot)
        return entry, f"{self.ENTITY}已{action}"

    def after_action(
        self,
        entry: dict[str, Any],
        action: str,
        snapshot: dict[str, Any] | None = None,
    ) -> None:
        if action != "排定转场":
            return
        if snapshot is None:
            snapshot = eligibility.build_handling_snapshot(
                entry.get("关联蜂场"), entry.get("关联蜂场"))
        # 记录本次排定采用的办理时点与那次蜂群确认，供调度出具受理结论时核对。
        entry["办理快照"] = snapshot
        cid = snapshot.get("蜂群编号")
        receipt = eligibility.latest_confirmation_receipt(cid) if cid is not None else None
        if receipt is not None:
            entry["采用确认回执"] = receipt["id"]

    def recheck_plans_for_receipt(self, receipt_id: int) -> list[dict[str, Any]]:
        """按当次蜂群确认回执查询需要复核的待发转场计划。"""
        return eligibility.recheck_plans_for_receipt(receipt_id)

    def colony_receipts(self, colony_id: int) -> list[dict[str, Any]]:
        """蜂群管理员按蜂群编号查询确认/撤回回执。"""
        return eligibility.list_colony_receipts(colony_id)

    def get_eligibility_receipt(self, receipt_id: int) -> dict[str, Any] | None:
        """核对某次确认回执的原始办理信息。"""
        return eligibility.get_receipt(receipt_id)
