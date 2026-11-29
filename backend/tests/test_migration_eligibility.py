"""转场蜂群资格收拢后的端到端业务测试。

覆盖验收口径：
1. 同一转场计划分两次核验：草稿参照仍待确认的记录，排定只认实际生效记录；
2. 用同样编号存在、尚未确认的历史输入核对草稿与排定结果；
3. 交错撤回群 1 与排定，蜂群确认/撤回经同一业务核验影响能否排车；
4. 从蜂群确认回执发起待发复核：旧已发车记录可查、群 1 待发可继续办理、
   群 2 计划不受影响；
5. 原有编号登记用法、缺项处理、动作结果与受理结论文案保持兼容。
"""
from __future__ import annotations

import pytest

from app.routers import eligibility as eligibility_router
from app.services import service_for
from app.services import migration_eligibility as eligibility
from app.store import store


@pytest.fixture(autouse=True)
def fresh_store():
    """每个用例从种子数据开始，避免与其他测试模块的内存数据互相污染。"""
    store.reset()
    yield
    store.reset()


def make_migration(colony_id: int, apiary_id: int, target: str = "洋槐"):
    svc = service_for("migration")
    entry, missing = svc.create_entry({
        "出发蜂场": "测试蜂场（转出）",
        "目标蜜源": target,
        "转运日期": "2026-12-15",
        "关联蜂场": apiary_id,
        "关联蜂群": colony_id,
    })
    assert entry is not None, f"登记应成功，缺失/错误：{missing}"
    return entry


class TestTwoStageVerification:
    """同一转场计划在登记、排定两个阶段走同一套资格规则、不同生效口径。"""

    def test_draft_can_reference_unconfirmed_records(self):
        """草稿可以参照同样编号存在但尚未确认的蜂场 3 / 蜂群 4。"""
        entry = make_migration(colony_id=4, apiary_id=3)
        assert entry["status"] == "草稿"
        assert entry["pending"] is True

        # 排定阶段必须查实际生效的蜂场和蜂群，草稿记录不满足。
        svc = service_for("migration")
        acted, msg = svc.run_action(entry["id"], "排定转场")
        assert acted is None
        assert "未确认" in msg

    def test_scheduling_uses_effective_records_and_keeps_conclusion(self):
        """同编号已确认记录可排定，原受理结论文案不变，并绑定当次确认。"""
        entry = make_migration(colony_id=1, apiary_id=1)
        svc = service_for("migration")

        acted, msg = svc.run_action(entry["id"], "排定转场")
        assert acted is not None
        assert msg == "转场计划已排定转场"
        assert acted["status"] == "已确认"
        assert acted["pending"] is False

        snapshot = acted["办理快照"]
        assert snapshot["蜂场编号"] == 1
        assert snapshot["蜂群编号"] == 1
        assert snapshot["蜂场已确认"] is True
        assert snapshot["蜂群已确认"] is True
        assert snapshot["归属一致"] is True
        assert "办理时点" in snapshot

        # 种子已确认蜂群也留有初始确认回执，排定时采用当前生效的那次。
        effective = eligibility.latest_confirmation_receipt(1)
        assert effective is not None
        assert acted["采用确认回执"] == effective["id"]
        assert eligibility.get_receipt(acted["采用确认回执"])["已替代"] is False

    def test_missing_references_keep_legacy_behavior(self):
        """关联蜂场/蜂群缺项沿用原行为：两个阶段的资格核验都不拦。"""
        # 登记阶段缺项直接走共用核验（必填字段拦截仍由通用登记流程负责）。
        ok, msg = eligibility.check_registration("", "")
        assert ok and msg == ""
        ok, msg = eligibility.check_registration(None, None)
        assert ok and msg == ""

        # 排定阶段缺项：无蜂场/蜂群可核验，目的花期仍按原规则检查。
        svc = service_for("migration")
        bare_entry = {"关联蜂场": "", "关联蜂群": "", "目标蜜源": "洋槐"}
        ok, msg, snapshot = eligibility.check_scheduling(bare_entry)
        assert ok and msg == ""
        assert snapshot["蜂场编号"] is None and snapshot["蜂群编号"] is None

        # 经通用流程登记的完整记录排定后状态、动作结果保持原样。
        entry = make_migration(colony_id=1, apiary_id=1)
        acted, _ = svc.run_action(entry["id"], "排定转场")
        assert acted is not None
        assert acted["status"] == "已确认"
        assert acted["pending"] is False

    def test_invalid_and_unknown_ids_keep_legacy_messages(self):
        """无效编号与不存在编号的报错口径与原实现一致。"""
        svc = service_for("migration")

        entry, missing = svc.create_entry({
            "出发蜂场": "测试", "目标蜜源": "洋槐", "转运日期": "2026-12-15",
            "关联蜂场": "abc", "关联蜂群": 1,
        })
        assert entry is None
        assert missing[0] == "关联蜂场 ID 无效：abc"

        entry, missing = svc.create_entry({
            "出发蜂场": "测试", "目标蜜源": "洋槐", "转运日期": "2026-12-15",
            "关联蜂场": 1, "关联蜂群": 99999,
        })
        assert entry is None
        assert "99999" in missing[0]
        assert "不存在或已被撤回" in missing[0]

    def test_ownership_check_survives_into_scheduling_snapshot(self):
        """归属检查两阶段共用；排定时快照同样可说明归属不一致。"""
        svc = service_for("migration")
        entry, missing = svc.create_entry({
            "出发蜂场": "测试", "目标蜜源": "洋槐", "转运日期": "2026-12-15",
            "关联蜂场": 2, "关联蜂群": 1,
        })
        assert entry is None
        assert "不属于蜂场" in missing[0]

        # 直接构造一份归属被篡改的待办记录，排定阶段仍要在同一时点拦下。
        tampered = make_migration(colony_id=1, apiary_id=1)
        tampered["关联蜂场"] = 2
        acted, msg = svc.run_action(tampered["id"], "排定转场")
        assert acted is None
        assert "不属于蜂场" in msg

    def test_floral_period_check_remains_at_scheduling(self):
        """目的花期检查仍只在排定阶段执行，文案保持原样。"""
        svc = service_for("migration")
        entry = make_migration(colony_id=1, apiary_id=1, target="无花期蜜源")
        acted, msg = svc.run_action(entry["id"], "排定转场")
        assert acted is None
        assert "暂无已确认的花期记录" in msg


class TestInterleavedWithdrawAndSchedule:
    """交错撤回群 1 与排定：确认、撤回都经同一业务核验影响能否排车。"""

    def test_withdraw_blocks_scheduling_and_reconfirm_resumes(self):
        colony_svc = service_for("colony")
        migration_svc = service_for("migration")

        # 种子群 1 已确认，再确认一次以产生可核对的当次确认回执。
        _, msg = colony_svc.run_action(1, "登记蜂群")
        assert msg == "蜂群已登记蜂群"
        first_receipt = eligibility.latest_confirmation_receipt(1)
        assert first_receipt is not None
        assert first_receipt["事件类型"] == eligibility.COLONY_CONFIRM_EVENT

        plan_a = make_migration(colony_id=1, apiary_id=1)

        # 撤回群 1：待发计划被挂入待复核，排车随即被资格核验拦下。
        _, msg = colony_svc.run_action(1, "撤回记录")
        assert msg == "蜂群已撤回记录"
        assert store.find("colony", 1)["status"] == "已撤回"

        plan_a = store.find("migration", plan_a["id"])
        assert plan_a["status"] == eligibility.RECHECK_STATUS
        assert plan_a["待复核回执"] == first_receipt["id"]

        acted, msg = migration_svc.run_action(plan_a["id"], "排定转场")
        assert acted is None
        assert "关联蜂群 1 未确认" in msg

        # 重新确认群 1：产生新回执；待发计划可继续办理并采用新确认。
        _, msg = colony_svc.run_action(1, "登记蜂群")
        assert msg == "蜂群已登记蜂群"
        second_receipt = eligibility.latest_confirmation_receipt(1)
        assert second_receipt is not None
        assert second_receipt["id"] != first_receipt["id"]
        assert eligibility.get_receipt(first_receipt["id"])["已替代"] is True

        acted, msg = migration_svc.run_action(plan_a["id"], "排定转场")
        assert acted is not None
        assert acted["status"] == "已确认"
        assert acted["采用确认回执"] == second_receipt["id"]
        # 待复核来源回执保留，可追溯当时为什么被挂起。
        assert acted["待复核回执"] == first_receipt["id"]

    def test_other_colony_plans_never_enter_recheck(self):
        """另一蜂群的计划不进入复核，且交错操作中始终可正常排定。"""
        colony_svc = service_for("colony")
        migration_svc = service_for("migration")

        plan_group1 = make_migration(colony_id=1, apiary_id=1)
        plan_group2 = make_migration(colony_id=3, apiary_id=2, target="椴树")

        colony_svc.run_action(1, "撤回记录")

        group1 = store.find("migration", plan_group1["id"])
        group2 = store.find("migration", plan_group2["id"])
        assert group1["status"] == eligibility.RECHECK_STATUS
        assert group2["status"] == "草稿"

        acted, msg = migration_svc.run_action(group2["id"], "排定转场")
        assert acted is not None
        assert acted["status"] == "已确认"
        assert msg == "转场计划已排定转场"

    def test_dispatched_history_stays_queryable_after_withdraw(self):
        """已发车（已确认）的旧转场记录在蜂群撤回后保持可查、不被翻动。"""
        migration_svc = service_for("migration")
        dispatched = store.find("migration", 1)
        assert dispatched["status"] == "已确认"

        service_for("colony").run_action(1, "撤回记录")

        dispatched = store.find("migration", 1)
        assert dispatched["status"] == "已确认"
        assert "待复核回执" not in dispatched

    def test_withdrawn_migration_is_not_re_marked(self):
        """已撤回的转场计划不参与待发复核。"""
        migration_svc = service_for("migration")
        plan = make_migration(colony_id=1, apiary_id=1)
        migration_svc.run_action(plan["id"], "撤回记录")

        service_for("colony").run_action(1, "撤回记录")
        assert store.find("migration", plan["id"])["status"] == "已撤回"


class TestReceiptDrivenRecheck:
    """从蜂群确认回执发起待发复核的完整查询口径。"""

    def test_recheck_plans_found_by_confirmation_receipt(self):
        colony_svc = service_for("colony")
        migration_svc = service_for("migration")

        colony_svc.run_action(1, "登记蜂群")
        confirmation = eligibility.latest_confirmation_receipt(1)
        plan = make_migration(colony_id=1, apiary_id=1)
        other = make_migration(colony_id=3, apiary_id=2, target="椴树")

        colony_svc.run_action(1, "撤回记录")

        # 蜂群管理员按当次确认回执找到需复核的待发计划。
        found = migration_svc.recheck_plans_for_receipt(confirmation["id"])
        assert [row["id"] for row in found] == [plan["id"]]
        assert all(row["id"] != other["id"] for row in found)

        # 路由层同样以该回执发起复核。
        payload = eligibility_router.recheck_plans(confirmation["id"])
        assert payload["total"] == 1
        assert payload["items"][0]["id"] == plan["id"]
        assert payload["receipt"]["id"] == confirmation["id"]

    def test_dispatcher_can_verify_adopted_confirmation(self):
        """调度出具原受理结论时能核对排定采用的那次确认回执。"""
        colony_svc = service_for("colony")
        migration_svc = service_for("migration")

        colony_svc.run_action(1, "登记蜂群")
        plan = make_migration(colony_id=1, apiary_id=1)
        migration_svc.run_action(plan["id"], "排定转场")

        scheduled = store.find("migration", plan["id"])
        receipt_id = scheduled["采用确认回执"]
        receipt = eligibility_router.eligibility_receipt(receipt_id)
        assert receipt["事件类型"] == eligibility.COLONY_CONFIRM_EVENT
        assert receipt["关联蜂群"] == 1
        assert receipt["已替代"] is False

    def test_colony_receipt_listing_and_unknown_receipt(self):
        """蜂群管理员按蜂群编号列出回执；未知回执给出 404。"""
        colony_svc = service_for("colony")
        # 种子中群 1 已带一份初始确认回执。
        seed_receipts = colony_svc.receipts(1)
        assert len(seed_receipts) == 1
        assert seed_receipts[0]["事件类型"] == eligibility.COLONY_CONFIRM_EVENT

        colony_svc.run_action(1, "登记蜂群")
        colony_svc.run_action(1, "撤回记录")
        colony_svc.run_action(1, "登记蜂群")

        payload = eligibility_router.colony_receipts(1)
        events = [item["事件类型"] for item in payload["items"]]
        assert events == [
            eligibility.COLONY_CONFIRM_EVENT,
            eligibility.COLONY_CONFIRM_EVENT,
            eligibility.COLONY_WITHDRAW_EVENT,
            eligibility.COLONY_CONFIRM_EVENT,
        ]
        # 两次确认（种子确认、再确认）均已被后续撤回替代；最新确认仍生效。
        confirmations = [item for item in payload["items"]
                         if item["事件类型"] == eligibility.COLONY_CONFIRM_EVENT]
        assert [item["已替代"] for item in confirmations] == [True, True, False]
        withdrawals = [item for item in payload["items"]
                       if item["事件类型"] == eligibility.COLONY_WITHDRAW_EVENT]
        assert len(withdrawals) == 1 and withdrawals[0]["替代回执"] == confirmations[1]["id"]
        latest = eligibility.latest_confirmation_receipt(1)
        assert latest["事件类型"] == eligibility.COLONY_CONFIRM_EVENT
        assert latest["已替代"] is False

        from fastapi import HTTPException
        with pytest.raises(HTTPException) as exc:
            eligibility_router.eligibility_receipt(99999)
        assert exc.value.status_code == 404

        with pytest.raises(HTTPException) as exc:
            eligibility_router.colony_receipts(99999)
        assert exc.value.status_code == 404
