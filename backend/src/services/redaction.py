"""印刷班（viewer）脱敏：只给加噪结果，不给原始标签与精确返印件数。"""

from src.constants.workflow import Role

# 这些表携带逐件确认标签或精确返印件数，对印刷班整列移除。
# 注意：frozen_codebook 的 reprints 是加噪计数，属于允许公开的 DP 输出，不在此列。
SENSITIVE_COLUMNS = {
    "historical_out_of_fold": ("reprint",),
    "holdout_encodings": ("reprint",),
    "holdout_comparison": ("reprints",),
}


def redact_table(table: dict) -> dict:
    sensitive = SENSITIVE_COLUMNS.get(table["key"])
    if not sensitive:
        return table
    removed = set(sensitive)
    columns = [column for column in table["columns"] if column not in removed]
    rows = [{key: value for key, value in row.items() if key not in removed} for row in table["rows"]]
    return {**table, "columns": columns, "rows": rows}


def redacted_result(result: dict | None, actor) -> dict | None:
    if result is None or actor.role != Role.VIEWER:
        return result
    return {**result, "tables": [redact_table(table) for table in result["tables"]]}


def redact_dataset_rows(rows: list[dict]) -> list[dict]:
    """来源表对印刷班只保留批号、件号与类别，返印列整列遮蔽。"""
    return [{**row, "reprint": None} for row in rows]
