"""Input columns and settings shared by the domain and the application."""

COLUMNS = ("id", "batch_id", "split", "plate_code", "ink_code", "reprint")
FEATURES = ("plate_code", "ink_code")
FIELDS = {
    "id": "首件记录号",
    "batch_id": "生产批次",
    "split": "样本用途",
    "plate_code": "印版编号",
    "ink_code": "油墨编号",
    "reprint": "已确认返印",
}
SETTINGS = [
    {"key": "smoothing", "label": "平滑权重（等效历史件数）", "default": 8,
     "min": 1, "max": 50, "step": 1},
    {"key": "review_threshold", "label": "首件优先复核线", "default": 0.5,
     "min": 0, "max": 1, "step": 0.01},
    {"key": "dp_noise_seed", "label": "差分隐私噪声种子", "default": 251127,
     "min": 1, "max": 2_147_483_647, "step": 1},
]

# 每个数据集（同一批号、件号与类别口径）每册 ε=0.5，整批替换标签只改变一个人的邻接数据集。
DP_EPSILON = 0.5
# 每个分区取两个加噪计数：总件数与返印件数。
NOISE_MECHANISMS_PER_PARTITION = 2
# 每个批号最多两册通过复核后占用额度。
APPROVED_BOOKS_PER_BATCH = 2

SPEC = {
    "columns": list(COLUMNS),
    "features": list(FEATURES),
    "fields": FIELDS,
    "settings": SETTINGS,
    "modules": {
        "datasets": "首件来源台账",
        "runs": "编码运行",
        "results": "返印编码册",
        "reviews": "交班复核",
    },
    "privacy": {
        "epsilon": DP_EPSILON,
        "mechanisms_per_partition": NOISE_MECHANISMS_PER_PARTITION,
        "approved_books_per_batch": APPROVED_BOOKS_PER_BATCH,
        "description": "每册 ε=0.5 差分隐私，仅发布加噪后的件数与返印件数；复核通过才占额度，每批最多两册。",
    },
    "limitation": "留出对照仅反映本次已留批次，且全部基于加噪计数。少量返印和回退样本会影响结果，新类别需由印刷班核对。",
    "dataset_name": "20261125-字盘首件交班.csv",
    "recommendation": "先核对新印版和新油墨，再按印版编码复核达到优先线的待检首件。",
}


def parse_settings(settings: dict) -> dict[str, float]:
    parsed = {}
    for spec in SETTINGS:
        value = settings.get(spec["key"], spec["default"])
        if type(value) not in (int, float) or not spec["min"] <= value <= spec["max"]:
            raise ValueError(f'{spec["label"]}须为 {spec["min"]} 至 {spec["max"]} 之间的数值。')
        parsed[spec["key"]] = float(value)
    return parsed
