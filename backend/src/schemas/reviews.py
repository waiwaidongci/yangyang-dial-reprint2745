from pydantic import BaseModel, ConfigDict, Field

from src.constants.workflow import Decision


class ReviewCreate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    decision: Decision
    note: str = Field(min_length=4, max_length=1000)


class QuotaInfo(BaseModel):
    quota_key: str
    used: int
    limit: int
    remaining: int


class ReviewInfo(BaseModel):
    run_id: int
    decision: Decision
    note: str
    created_at: str
    quota: QuotaInfo | None = None
