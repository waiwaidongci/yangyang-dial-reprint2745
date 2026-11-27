"""Domain entry points for the application and its background worker."""

from .differential_privacy import (
    private_frozen_reference,
    private_grouped_out_of_fold,
    private_transform,
)
from .encoding import fit_history
from .evaluation import holdout_diagnostics
from .fixtures import demo_rows
from .records import normalize_rows, quota_key_for
from .reports import comparison_table, frozen_codebook, review_queue, trace_table
from .settings import DP_EPSILON, FEATURES, SPEC, parse_settings

__all__ = ["SPEC", "demo_rows", "normalize_rows", "quota_key_for", "analyze"]


def analyze(rows: list[dict], settings: dict) -> dict:
    options = parse_settings(settings)
    ordered = sorted(normalize_rows(rows), key=lambda row: row["id"])
    train = [row for row in ordered if row["split"] == "train"]
    holdout_rows = [row for row in ordered if row["split"] == "holdout"]
    pending = [row for row in ordered if row["split"] == "pending"]
    weight = options["smoothing"]
    seed = int(options["dp_noise_seed"])
    features = tuple(FEATURES)

    # 历史折外：每折一个 DP 分区，均值与编码全部基于该折的加噪件数。
    history = fit_history(train)
    historical_encodings = private_grouped_out_of_fold(train, history, weight, seed, features)

    # 冻结全量历史也是一个 DP 分区；留出与待检共用同一份加噪参考。
    frozen = private_frozen_reference(train, seed, features)
    holdout = [private_transform(frozen, row, weight, features) for row in holdout_rows]
    pending_encodings = [private_transform(frozen, row, weight, features) for row in pending]

    comparison, warnings = holdout_diagnostics(holdout)
    queue, prioritized = review_queue(pending_encodings, options["review_threshold"])
    historical_batches = len({row["batch_id"] for row in train})
    if frozen.total.positives in (0, frozen.total.rows) and frozen.total.rows > 0:
        warnings.append("加噪后的历史返印计数仅保留一种结果，编码区分度受限，请复核原始台账划分。")
    if any(row.has_fallback for row in historical_encodings):
        warnings.append("部分历史类别在折外加噪参考中件数为零，编码回退到该折的加噪返印率。")
    if not pending:
        warnings.append("本次未导入待检首件，交班名单为空。")
    warnings.append(
        f"本册全部均值与编码均基于 ε={DP_EPSILON:g} 差分隐私加噪后的件数，"
        "原始返印件数不进入结果表；加噪计数可能与真实件数不同。"
    )
    return {
        "summary": (
            f"{len(train)} 件历史首件按 {historical_batches} 个生产批次逐批留出，"
            f"各折与冻结全量历史均在 ε={DP_EPSILON:g} 下对返印件数加噪后编码。"
            f"冻结加噪编码后，在 {len(comparison) - 1} 个留出批次共 {len(holdout_rows)} 件上"
            "对照加噪历史均值、印版编码与油墨编码的 Brier 分数。"
            f"{len(pending)} 件待检首件中有 {prioritized} 件需先查新类别或优先复核。"
        ),
        "privacy": {
            "epsilon": DP_EPSILON,
            "noise_seed": seed,
            "mechanisms_per_partition": 2,
            "note": "每册每分区两个加噪机制（总件数、返印件数），合计 ε=0.5；重传沿用同一批号口径与噪声流。",
        },
        "metrics": {
            "冻结加噪返印率": round(frozen.prior, 6),
            "优先处理首件数": prioritized,
            "留出历史均值 Brier": comparison[0]["baseline_brier"],
            "留出印版 Brier": comparison[0]["plate_code_brier"],
            "留出油墨 Brier": comparison[0]["ink_code_brier"],
        },
        "tables": [
            queue,
            comparison_table(comparison),
            trace_table("historical_out_of_fold", "历史分组折外加噪编码", historical_encodings),
            trace_table("holdout_encodings", "留出件加噪编码明细", holdout),
            frozen_codebook("frozen_codebook", "冻结历史加噪编码表", frozen, weight, features),
        ],
        "warnings": warnings,
    }
