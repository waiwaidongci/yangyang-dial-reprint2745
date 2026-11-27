import json

from sqlalchemy import inspect, text

from src.config.database import Base, engine
from src.domain.records import quota_key_for
from src.models import account, dataset, quota, review, run  # noqa: F401


def _backfill_quota_keys(connection):
    existing = {column["name"] for column in inspect(connection).get_columns("datasets")}
    if "quota_key" not in existing:
        connection.execute(text("ALTER TABLE datasets ADD COLUMN quota_key VARCHAR(64)"))
    # SQLite 的 JSON 列以文本存储，取出后在应用层回填，避免依赖数据库 JSON 函数。
    records = connection.execute(text("SELECT id, rows FROM datasets")).fetchall()
    for dataset_id, payload in records:
        parsed = json.loads(payload)
        connection.execute(
            text("UPDATE datasets SET quota_key = :key WHERE id = :id"),
            {"key": quota_key_for(parsed), "id": dataset_id},
        )
    connection.execute(text("CREATE INDEX IF NOT EXISTS ix_datasets_quota_key ON datasets (quota_key)"))


def bootstrap():
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        if inspect(connection).has_table("datasets"):
            _backfill_quota_keys(connection)
