"""转场蜂群资格的共用办理逻辑。

登记（草稿）与排定两个阶段原先各自写了一遍蜂场、蜂群规则，后续追加业务
条件容易走两个口径。本模块把转场蜂群资格核验收拢为一处：

- ``check_registration``：登记阶段的存在与归属检查（可参照仍待确认的记录）；
- ``check_scheduling``：排定阶段的已确认状态与目的花期检查（以同一办理时点
  抓取的生效快照为准）；
- 蜂群确认/撤回均形成确认回执，撤回会把引用该蜂群的待发转场计划挂入待复核。

登记阶段保留“同编号存在且未撤回即可（草稿可参照）”的口径，排定阶段只认
实际生效（已确认）的蜂场与蜂群，蜂群归属与确认资格在同一个可说明的办理
时点内核验。缺项（关联蜂场/关联蜂群为空）的处理与动作结果保持原有行为。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.store import store

# 待发计划被撤回事件挂起后的复核状态，插入在“已撤回”之前：
# 撤回目标仍是状态序最后一个，既有状态流转语义不变。
RECHECK_STATUS = "待复核"

COLONY_RECEIPT_TABLE = "colony_receipt"
COLONY_CONFIRM_EVENT = "蜂群确认"
COLONY_WITHDRAW_EVENT = "蜂群撤回"

# 撤回后需要重新核验的待发计划状态（已发车/已撤回的历史记录不动）。
PENDING_MIGRATION_STATUSES = ("草稿", "待确认")


def _parse_ref(value: Any, label: str) -> tuple[int | None, str]:
    """解析蜂场/蜂群编号，沿用原登记用法的报错口径；空值按缺项放行。"""
    if value is None or str(value).strip() == "":
        return None, ""
    try:
        return int(value), ""
    except (ValueError, TypeError):
        return None, f"{label} ID 无效：{value}"


def check_registration(apiary_id: Any, colony_id: Any) -> tuple[bool, str]:
    """登记阶段资格核验：同编号存在且未撤回即可（允许参照待确认记录）。

    蜂群的关联蜂场必须与转场计划填写的关联蜂场一致。关联编号缺项时沿用
    原有行为，跳过对应检查。
    """
    aid, msg = _parse_ref(apiary_id, "关联蜂场")
    if msg:
        return False, msg
    if aid is not None and not store.exists("apiary_site", aid):
        return False, f"关联蜂场 {aid} 不存在或已被撤回"

    cid, msg = _parse_ref(colony_id, "关联蜂群")
    if msg:
        return False, msg
    if cid is not None:
        if not store.exists("colony", cid):
            return False, f"关联蜂群 {cid} 不存在或已被撤回"

        colony_entry = store.find("colony", cid)
        if colony_entry and aid is not None:
            colony_apiary = str(colony_entry.get("关联蜂场", ""))
            if colony_apiary != str(aid):
                return False, (
                    f"蜂群 {cid} 不属于蜂场 {aid}"
                    f"（蜂群关联蜂场为 {colony_apiary}）"
                )
    return True, ""


def build_handling_snapshot(apiary_id: Any, colony_id: Any) -> dict[str, Any]:
    """在同一个可说明的办理时点抓取蜂场与蜂群的生效快照。

    排定时蜂群状态可能正在更正，归属与确认资格必须取自同一份快照，避免
    两次读取之间状态被改动后口径不一致。
    """
    aid, apiary_error = _parse_ref(apiary_id, "关联蜂场")
    cid, colony_error = _parse_ref(colony_id, "关联蜂群")
    apiary = store.find("apiary_site", aid) if aid is not None else None
    colony = store.find("colony", cid) if cid is not None else None
    return {
        "办理时点": datetime.now().isoformat(timespec="seconds"),
        "蜂场编号": aid,
        "蜂场记录": dict(apiary) if apiary else None,
        "蜂场已确认": bool(apiary and apiary.get("status") == "已确认"),
        "蜂群编号": cid,
        "蜂群记录": dict(colony) if colony else None,
        "蜂群已确认": bool(colony and colony.get("status") == "已确认"),
        "归属一致": (
            aid is None
            or colony is None
            or str(colony.get("关联蜂场", "")) == str(aid)
        ),
        "编号错误": [text for text in (apiary_error, colony_error) if text],
    }


def check_scheduling(
    entry: dict[str, Any],
    snapshot: dict[str, Any] | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """排定阶段资格核验：只认实际生效的蜂场、蜂群，并检查目的花期。

    蜂场、蜂群的归属与确认资格取自同一份办理时点快照；目标蜜源需存在
    已确认的花期记录。缺项沿用原有行为。返回 ``(是否通过, 结论, 快照)``，
    原受理结论的文案保持不变。
    """
    if snapshot is None:
        snapshot = build_handling_snapshot(entry.get("关联蜂场"), entry.get("关联蜂群"))

    for text in snapshot["编号错误"]:
        return False, text, snapshot

    aid = snapshot["蜂场编号"]
    if aid is not None:
        if snapshot["蜂场记录"] is None:
            return False, f"关联蜂场 {aid} 不存在或已被撤回", snapshot
        if not snapshot["蜂场已确认"]:
            return False, f"关联蜂场 {aid} 未确认，请先确认蜂场", snapshot

    cid = snapshot["蜂群编号"]
    if cid is not None:
        if snapshot["蜂群记录"] is None:
            return False, f"关联蜂群 {cid} 不存在或已被撤回", snapshot
        if not snapshot["蜂群已确认"]:
            return False, f"关联蜂群 {cid} 未确认，请先确认蜂群", snapshot
        if not snapshot["归属一致"]:
            colony_apiary = snapshot["蜂群记录"].get("关联蜂场", "")
            return False, (
                f"蜂群 {cid} 不属于蜂场 {aid}"
                f"（蜂群关联蜂场为 {colony_apiary}）"
            ), snapshot

    target = entry.get("目标蜜源", "")
    if target:
        floral_records = store.find_by_field("floral_period", "蜜源植物", target)
        active_floral = [r for r in floral_records if r.get("status") == "已确认"]
        if not active_floral:
            return False, (
                f"目标蜜源「{target}」暂无已确认的花期记录，"
                "建议先建立花期监测数据"
            ), snapshot

    return True, "", snapshot


# ---------------------------------------------------------------------------
# 蜂群确认回执：确认、撤回都落一份回执，作为排定与复核的核对依据。
# ---------------------------------------------------------------------------

def _receipt_rows() -> list[dict[str, Any]]:
    return store.rows(COLONY_RECEIPT_TABLE)


def list_colony_receipts(colony_id: int) -> list[dict[str, Any]]:
    """按蜂群编号取全部确认/撤回回执，回执按时间先后排列。"""
    return [row for row in _receipt_rows() if int(row["关联蜂群"]) == int(colony_id)]


def get_receipt(receipt_id: int) -> dict[str, Any] | None:
    return store.find(COLONY_RECEIPT_TABLE, receipt_id)


def latest_confirmation_receipt(colony_id: int) -> dict[str, Any] | None:
    """取当前仍生效的那次蜂群确认回执（未被后续撤回替代）。"""
    for row in reversed(_receipt_rows()):
        if int(row["关联蜂群"]) != int(colony_id):
            continue
        if row["事件类型"] == COLONY_CONFIRM_EVENT and not row.get("已替代"):
            return row
    return None


def append_colony_receipt(colony_id: int, event_type: str) -> dict[str, Any]:
    """登记一份蜂群确认/撤回回执。

    新一次确认会替代此前所有仍生效的确认回执（同一时点只保留一次有效
    确认）；撤回则替代当前仍生效的那次确认。
    """
    rows = _receipt_rows()
    superseded_receipt: dict[str, Any] | None = None
    if event_type == COLONY_WITHDRAW_EVENT:
        superseded_receipt = latest_confirmation_receipt(colony_id)
        if superseded_receipt is not None:
            superseded_receipt["已替代"] = True
    else:
        # 重复确认：让此前仍生效的确认退出，最新一次成为唯一有效确认。
        for row in rows:
            if (
                int(row["关联蜂群"]) == int(colony_id)
                and row["事件类型"] == COLONY_CONFIRM_EVENT
                and not row.get("已替代")
            ):
                row["已替代"] = True
                if superseded_receipt is None:
                    superseded_receipt = row

    receipt = {
        "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
        "回执编号": f"RCPT-COLO-{colony_id}-{len(rows) + 1:03d}",
        "关联蜂群": colony_id,
        "事件类型": event_type,
        "办理时点": datetime.now().isoformat(timespec="seconds"),
        "已替代": False,
        "替代回执": superseded_receipt["id"] if superseded_receipt else None,
    }
    rows.append(receipt)
    return receipt


def mark_pending_migrations_for_recheck(
    colony_id: int,
    receipt: dict[str, Any],
) -> list[dict[str, Any]]:
    """撤回后挂起引用该蜂群的待发转场计划，返回被挂起的计划。

    只处理草稿、待确认的待发计划；已确认（已发车）与已撤回的历史记录
    保持可查、不受影响。另一蜂群的计划不进入复核。
    """
    superseded_id = receipt.get("替代回执")
    superseded = get_receipt(superseded_id) if superseded_id else None
    marked: list[dict[str, Any]] = []
    for migration in store.rows("migration"):
        if migration.get("status") not in PENDING_MIGRATION_STATUSES:
            continue
        if str(migration.get("关联蜂群", "")) != str(colony_id):
            continue
        migration["status"] = RECHECK_STATUS
        migration["pending"] = True
        migration["abnormal"] = True
        # 记录采用的是哪次确认/哪次撤回，便于调度出具结论时核对。
        migration["待复核回执"] = (
            superseded["id"] if superseded is not None else receipt["id"]
        )
        marked.append(migration)
    return marked


def recheck_plans_for_receipt(receipt_id: int) -> list[dict[str, Any]]:
    """蜂群管理员按当次确认回执找出需要复核的待发计划。"""
    receipt = get_receipt(receipt_id)
    if receipt is None:
        return []
    colony_id = receipt["关联蜂群"]
    return [
        row
        for row in store.rows("migration")
        if row.get("status") == RECHECK_STATUS
        and str(row.get("关联蜂群", "")) == str(colony_id)
        and row.get("待复核回执") == receipt_id
    ]
