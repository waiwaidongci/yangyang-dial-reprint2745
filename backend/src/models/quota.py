from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.config.database import Base


class QuotaBooking(Base):
    """复核通过时才写入的额度占用记录；每个运行至多占用一次。"""

    __tablename__ = "quota_bookings"
    __table_args__ = (UniqueConstraint("run_id", name="uq_quota_booking_run"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("analysis_runs.id"), index=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"))
    quota_key: Mapped[str] = mapped_column(String(64), index=True)
    reviewer_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    created_at: Mapped[str] = mapped_column(String(32))
