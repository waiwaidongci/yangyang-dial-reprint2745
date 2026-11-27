"""批号额度与复核：复核通过才占用，重传按同一口径键累计，每批最多两册。"""

import threading

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from src.constants.workflow import APPROVED_LIMIT, Decision, RunStatus
from src.models.dataset import Dataset
from src.models.quota import QuotaBooking
from src.models.review import Review
from src.models.run import Run
from src.utils.time import utc_stamp

# 同一部署内的并发复核串行化；事务内再计数，并依赖 run_id 唯一约束兜底。
_quota_lock = threading.RLock()


def quota_usage(session, quota_key: str) -> int:
    return session.scalar(select(func.count()).select_from(QuotaBooking).where(
        QuotaBooking.quota_key == quota_key))


def quota_status(session, quota_key: str) -> dict:
    used = quota_usage(session, quota_key)
    return {"quota_key": quota_key, "used": used, "limit": APPROVED_LIMIT,
            "remaining": max(APPROVED_LIMIT - used, 0)}


def apply_decision(session, run_id: int, payload, actor) -> tuple[Review, dict | None]:
    """原子地写入复核决定；批准同时占用一册，扣不齐则整册退回。"""
    with _quota_lock:
        run = session.scalar(select(Run).where(Run.id == run_id))
        if run is None:
            raise LookupError("找不到运行")
        if run.status != RunStatus.COMPLETED or session.get(Review, run_id) is not None:
            raise HTTPException(409, "仅可复核一次，且计算必须成功完成")
        dataset = session.get(Dataset, run.dataset_id)
        if dataset is None:
            raise LookupError("找不到来源台账")

        review = Review(run_id=run_id, reviewer_id=actor.id, decision=payload.decision,
                        note=payload.note, created_at=utc_stamp())
        session.add(review)
        approved = payload.decision == Decision.APPROVED
        if approved:
            quota_key = dataset.quota_key
            used = quota_usage(session, quota_key)
            if used >= APPROVED_LIMIT:
                session.rollback()
                raise HTTPException(
                    409,
                    f"该批号口径已占用 {used} 册，每批最多 {APPROVED_LIMIT} 册；"
                    "本册整册退回，请换批重算后重新提交复核。",
                )
            session.add(QuotaBooking(run_id=run_id, dataset_id=run.dataset_id, quota_key=quota_key,
                                     reviewer_id=actor.id, created_at=utc_stamp()))
        try:
            session.flush()
            session.commit()
        except IntegrityError:
            session.rollback()
            raise HTTPException(409, "并发复核导致批号额度扣不齐，本册整册退回，请换批重算后再审。")
        quota = quota_status(session, dataset.quota_key) if approved else None
        return review, quota
