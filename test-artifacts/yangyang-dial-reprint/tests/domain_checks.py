"""交班验收领域检查：ε=0.5 差分隐私、固定口径、冻结加噪编码与脱敏导出。

运行（仓库根目录）：
  PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend \
    python3.11 test-artifacts/yangyang-dial-reprint/tests/domain_checks.py -v
"""

import copy
import math
import os
import sys
import unittest
from collections import Counter

ROOT = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.abspath(os.path.join(ROOT, "..", "..", "..", "backend"))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

from src.domain.differential_privacy import (  # noqa: E402
    build_private_reference,
    private_count,
    private_frozen_reference,
    private_grouped_out_of_fold,
    private_transform,
)
from src.domain.encoding import EncodedRow, fit_history  # noqa: E402
from src.domain.evaluation import holdout_diagnostics  # noqa: E402
from src.domain.fixtures import demo_rows  # noqa: E402
from src.domain.project import analyze, normalize_rows  # noqa: E402
from src.domain.records import quota_key_for  # noqa: E402
from src.domain.reports import review_queue  # noqa: E402
from src.domain.settings import DP_EPSILON, FEATURES, SPEC  # noqa: E402

SEED = 251127


def split_rows(rows, split):
    return [row for row in rows if row["split"] == split]


class DomainChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = sorted(demo_rows(), key=lambda row: row["id"])
        cls.train = split_rows(cls.rows, "train")
        cls.holdout = split_rows(cls.rows, "holdout")
        cls.pending = split_rows(cls.rows, "pending")

    def test_fixture_is_deterministic_and_matches_csv_normalization(self):
        again = sorted(demo_rows(), key=lambda row: row["id"])
        self.assertEqual(again, self.rows)
        normalized = normalize_rows(copy.deepcopy(self.rows))
        self.assertEqual(normalized, self.rows)
        self.assertEqual(Counter(row["split"] for row in self.rows),
                         Counter({"train": 108, "holdout": 40, "pending": 24}))
        self.assertEqual(len({row["batch_id"] for row in self.train}), 18)

    def test_validation_rejects_bad_labels_columns_and_cohort_overlap(self):
        rows = copy.deepcopy(self.rows)
        moved = next(row for row in rows if row["split"] == "holdout")
        moved["split"] = "train"
        with self.assertRaisesRegex(ValueError, "整批划分"):
            normalize_rows(rows)

        labeled_pending = copy.deepcopy(self.rows)
        next(row for row in labeled_pending if row["split"] == "pending")["reprint"] = 1
        with self.assertRaisesRegex(ValueError, "留空"):
            normalize_rows(labeled_pending)

        bad_columns = copy.deepcopy(self.rows)
        bad_columns[0] = {key: bad_columns[0][key] for key in list(bad_columns[0])[:-1]}
        with self.assertRaises(ValueError):
            normalize_rows(bad_columns)

    def test_every_fold_uses_noised_whole_batch_reference_with_epsilon_half(self):
        history = fit_history(self.train)
        encoded = private_grouped_out_of_fold(self.train, history, 8, SEED, FEATURES)
        by_id = {row.record["id"]: row for row in encoded}
        batches = {}
        for row in self.train:
            batches.setdefault(row["batch_id"], []).append(row)

        target_row = by_id["DP-H18-06"]
        # DP-R08 只在 DP-H18 出现：折外加噪件数为 0，编码回退到该折加噪均值。
        self.assertEqual(target_row.encodings["plate_code"].support, 0)
        fold_reference = build_private_reference(
            SEED, "DP-H18", history, fit_history(batches["DP-H18"]), FEATURES)
        self.assertEqual(target_row.prior, fold_reference.prior)
        self.assertEqual(target_row.encodings["plate_code"].rate, fold_reference.prior)
        # 加噪均值只由加噪计数构成，均为非负整数且返印不超过件数。
        self.assertIsInstance(fold_reference.total.rows, int)
        self.assertIsInstance(fold_reference.total.positives, int)
        self.assertGreaterEqual(fold_reference.total.rows, fold_reference.total.positives)
        self.assertGreaterEqual(fold_reference.total.positives, 0)

        # 每个折使用独立分区键：同输入下逐折重跑结果可复现，且不同折噪声流不同。
        rerun = private_grouped_out_of_fold(self.train, history, 8, SEED, FEATURES)
        self.assertEqual(
            [(row.prior, tuple((f, e.rate, e.support) for f, e in row.encodings.items())) for row in rerun],
            [(row.prior, tuple((f, e.rate, e.support) for f, e in row.encodings.items())) for row in encoded],
        )
        fold_priors = {row.record["batch_id"]: row.prior for row in encoded}
        self.assertGreater(len(set(fold_priors.values())), 1)

        # 改动本折标签后重算：本册输出只包含加噪计数，原始件数不以明文出现在结果里。
        changed = copy.deepcopy(self.train)
        probe = next(row for row in changed if row["batch_id"] == "DP-H18")
        probe["reprint"] = 1 - probe["reprint"]
        changed_encoded = {
            row.record["id"]: row
            for row in private_grouped_out_of_fold(changed, fit_history(changed), 8, SEED, FEATURES)
        }
        changed_row = changed_encoded["DP-H18-01"]
        self.assertIsInstance(changed_row.encodings["plate_code"].support, int)
        self.assertNotIn("reprint", changed_row.encodings)

    def test_private_counts_are_reproducible_and_bounded(self):
        first = private_count(SEED, "DP-H07", "plate_code", "DP-24", 12, 5)
        second = private_count(SEED, "DP-H07", "plate_code", "DP-24", 12, 5)
        self.assertEqual(first, second)
        other = private_count(SEED, "DP-H07", "plate_code", "DP-36", 12, 5)
        # 不同类别使用独立随机流，键不同几乎必然得到不同噪声（演示种子下验证不串流）。
        self.assertNotEqual((first.rows, first.positives), (other.rows, other.positives))
        for trial in range(200):
            count = private_count(SEED + trial, "fold", "plate_code", "DP-24", 3, 2)
            self.assertGreaterEqual(count.rows, 0)
            self.assertGreaterEqual(count.positives, 0)
            self.assertLessEqual(count.positives, count.rows)
        self.assertEqual(DP_EPSILON, 0.5)

    def test_frozen_transforms_use_noised_training_only_and_ignore_held_out_labels(self):
        frozen = private_frozen_reference(self.train, SEED, FEATURES)
        holdout_encoded = [private_transform(frozen, row, 8, FEATURES) for row in self.holdout]
        pending_encoded = [private_transform(frozen, row, 8, FEATURES) for row in self.pending]

        changed_holdout = copy.deepcopy(self.rows)
        for row in changed_holdout:
            if row["split"] == "holdout":
                row["reprint"] = 1 - row["reprint"]
        frozen_again = private_frozen_reference(split_rows(changed_holdout, "train"), SEED, FEATURES)
        self.assertEqual(frozen_again, frozen)

        # DP-N72、INK-GRY 对历史仍为未见类别，回退到冻结加噪均值。
        unseen_plate = next(row for row in pending_encoded if row.record["plate_code"] == "DP-N72")
        self.assertEqual(unseen_plate.encodings["plate_code"].support, 0)
        self.assertEqual(unseen_plate.encodings["plate_code"].rate, frozen.prior)
        unseen_ink = next(row for row in pending_encoded if row.record["ink_code"] == "INK-GRY")
        self.assertEqual(unseen_ink.encodings["ink_code"].support, 0)
        # 留出件与待检件共用同一冻结参考。
        shared = holdout_encoded[0]
        self.assertEqual(shared.prior, frozen.prior)

    def test_holdout_comparison_is_paired_and_aggregated_per_batch(self):
        frozen = private_frozen_reference(self.train, SEED, FEATURES)
        encoded = [private_transform(frozen, row, 8, FEATURES) for row in self.holdout]
        comparison, _ = holdout_diagnostics(encoded)
        pooled = comparison[0]
        self.assertEqual(pooled["rows"], 40)
        self.assertEqual(pooled["scope"], "全部留出批次")
        # 手工按件重算 Brier，必须与报表一致（舍入前计算，报表保留六位）。
        baseline = sum((row.prior - row.record["reprint"]) ** 2 for row in encoded) / len(encoded)
        self.assertAlmostEqual(pooled["baseline_brier"], round(baseline, 6), places=9)
        plate = sum(
            (row.encodings["plate_code"].rate - row.record["reprint"]) ** 2 for row in encoded
        ) / len(encoded)
        self.assertAlmostEqual(pooled["plate_code_brier"], round(plate, 6), places=9)
        self.assertEqual(len(comparison), 6)
        for batch_result in comparison[1:]:
            self.assertGreater(batch_result["rows"], 0)

    def test_smoothing_and_threshold_have_separate_effects(self):
        frozen = private_frozen_reference(self.train, SEED, FEATURES)
        light = [private_transform(frozen, row, 8, FEATURES) for row in self.pending]
        heavy = [private_transform(frozen, row, 30, FEATURES) for row in self.pending]
        # 平滑权重改变编码，但加噪件数与均值不变。
        self.assertEqual(light[0].prior, heavy[0].prior)
        supported = next(row for row in light if row.encodings["plate_code"].support > 0)
        heavy_match = next(row for row in heavy if row.record["id"] == supported.record["id"])
        self.assertNotEqual(
            supported.encodings["plate_code"].rate,
            heavy_match.encodings["plate_code"].rate,
        )
        queue_50, prioritized_50 = review_queue(light, 0.50)
        queue_100, prioritized_100 = review_queue(light, 1.00)
        self.assertGreater(prioritized_50, prioritized_100)
        self.assertEqual(len(queue_50["rows"]), len(queue_100["rows"]))
        # 新类别始终排在最前。
        self.assertEqual(queue_50["rows"][0]["action"], "先查新类别")

    def test_quota_key_is_label_invariant_and_noise_reuses_original_batch(self):
        baseline_key = quota_key_for(self.rows)
        relabeled = copy.deepcopy(self.rows)
        for row in relabeled:
            if row["reprint"] is not None:
                row["reprint"] = 1 - row["reprint"]
        self.assertEqual(quota_key_for(relabeled), baseline_key)
        shuffled = list(reversed(relabeled))
        self.assertEqual(quota_key_for(shuffled), baseline_key)

        changed_code = copy.deepcopy(self.rows)
        next(row for row in changed_code if row["split"] == "train")["plate_code"] = "DP-CHANGED"
        self.assertNotEqual(quota_key_for(changed_code), baseline_key)

        # 重传（同口径、同种子、同原始输入）噪声流一致：加噪参考逐字节复现。
        first = private_frozen_reference(self.train, SEED, FEATURES)
        self.assertEqual(private_frozen_reference(self.train, SEED, FEATURES), first)
        # 换种子会切换噪声流；类别键集合不变（仍是同样的印版与油墨）。
        relabeled_train = split_rows(relabeled, "train")
        second = private_frozen_reference(relabeled_train, SEED, FEATURES)
        self.assertEqual(second.categories.keys(), first.categories.keys())
        rekeyed = private_frozen_reference(self.train, SEED + 1, FEATURES)
        self.assertNotEqual(rekeyed.total, first.total)

    def test_analyze_tables_expose_only_noised_counts_and_full_pipeline_runs(self):
        result = analyze(self.rows, {})
        self.assertEqual(result["privacy"]["epsilon"], 0.5)
        keys = {table["key"] for table in result["tables"]}
        self.assertEqual(
            keys,
            {"first_piece_queue", "holdout_comparison", "historical_out_of_fold",
             "holdout_encodings", "frozen_codebook"},
        )
        codebook = next(table for table in result["tables"] if table["key"] == "frozen_codebook")
        # 编码表中的件数全部是加噪后的整数；不存在能还原原始计数的字段。
        for row in codebook["rows"]:
            self.assertIsInstance(row["support"], int)
            self.assertIsInstance(row["reprints"], int)
            self.assertGreaterEqual(row["support"], row["reprints"])
        # 加噪后的支持度可与真实历史件数不同（ε=0.5 下演示数据中至少一类被噪声改变）。
        real_support = Counter(row["plate_code"] for row in self.train)
        noised_support = {
            row["code"]: row["support"]
            for row in codebook["rows"] if row["feature"] == SPEC["fields"]["plate_code"]
        }
        self.assertTrue(any(
            noised_support[code] != support for code, support in real_support.items()
        ))
        # 结果可 JSON 化，且不含 NaN。
        import json

        json.dumps(result, ensure_ascii=False, allow_nan=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
