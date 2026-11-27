from fastapi import APIRouter, Query

from src.constants.workflow import Role
from src.controllers.dependencies import Actor, Db, Writer
from src.schemas.datasets import DatasetImport, DatasetInfo
from src.services.catalog import get_dataset, import_dataset, list_datasets, overview
from src.services.redaction import redact_dataset_rows

router = APIRouter(prefix='/datasets')


@router.get('', response_model=list[DatasetInfo])
def datasets(session: Db, actor: Actor):
    return list_datasets(session)


@router.get('/{dataset_id}')
def detail(dataset_id: int, session: Db, actor: Actor, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200)):
    dataset = get_dataset(session, dataset_id)
    rows = dataset.rows[offset:offset + limit]
    if actor.role == Role.VIEWER:
        # 来源表不向印刷班暴露原始返印标签或精确返印结果。
        rows = redact_dataset_rows(rows)
    return {**overview(dataset), 'rows': rows}


@router.post('', response_model=DatasetInfo, status_code=201)
def insert(payload: DatasetImport, session: Db, actor: Writer):
    return import_dataset(session, payload, actor.id)

