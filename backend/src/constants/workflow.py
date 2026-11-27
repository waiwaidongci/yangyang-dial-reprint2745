from enum import StrEnum

from src.domain.settings import APPROVED_BOOKS_PER_BATCH


class Role(StrEnum):
    ADMIN = 'admin'
    ANALYST = 'analyst'
    VIEWER = 'viewer'


class RunStatus(StrEnum):
    COMPLETED = 'completed'
    FAILED = 'failed'


class Decision(StrEnum):
    APPROVED = 'approved'
    REJECTED = 'rejected'


# 同一批号口径（批号、件号、类别固定）复核通过的编码册上限。
APPROVED_LIMIT = APPROVED_BOOKS_PER_BATCH

