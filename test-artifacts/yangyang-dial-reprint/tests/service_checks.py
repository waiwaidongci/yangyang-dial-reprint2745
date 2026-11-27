"""服务层检查：批号额度、并发复核整册退回、重传累计与印刷班脱敏。

运行（仓库根目录）：
  PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend \
    python3.11 test-artifacts/yangyang-dial-reprint/tests/service_checks.py -v
"""

import copy
import os
import sys
import threading
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.abspath(os.path.join(ROOT, "..", "..", "..", "backend"))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from src.config.database import Base  # noqa: E402
from src.constants.workflow import APPROVED_LIMIT, Decision, Role, RunStatus  # noqa: E402
from src.domain.fixtures import demo_rows  # noqa: E402
from src.models import Account, Dataset, QuotaBooking, Review, Run  # noqa: E402
from src.schemas.reviews import ReviewCreate  # noqa: E402
from src.services import quotas  # noqa: E402
from src.services.catalog import add_dataset  # noqa: E402
from src.services.redaction import redacted_result, redact_dataset_rows  # noqa: E402
from src.utils.security import hash_password  # noqa: E402


class Payload:
    def __init__(self, decision, note="复核通过，口径核对无误。"):
        self.decision = decision
        self.note = note


class QuotaChecks(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        with self.Session.begin() as session:
            self.admin = Account(email="admin@demo.local", role=Role.ADMIN,
                                 password_hash=hash_password("x"))
            session.add(self.admin)
            session.flush()
            self.admin_id = self.admin.id
            dataset = add_dataset(session, "20261125-字盘首件交班.csv", demo_rows(), self.admin_id)
            self.dataset_id = dataset.id
            self.quota_key = dataset.quota_key

    def _new_run(self, session, label_suffix=1):
        run = Run(label=f"运行{label_suffix}", dataset_id=self.dataset_id, created_by=self.admin_id,
                  created_at="2026-11-27T08:00:00", settings={}, result={"tables": []},
                  error=None, status=RunStatus.COMPLETED)
        session.add(run)
        session.flush()
        return run

    def test_approval_consumes_quota_and_rejection_does_not(self):
        with self.Session() as session:
            rejected = self._new_run(session, "驳回")
            review, quota = quotas.apply_decision(
                session, rejected.id, Payload(Decision.REJECTED, "数据存疑，退回重算。"), self.admin)
            self.assertIsNone(quota)
            self.assertEqual(quotas.quota_usage(session, self.quota_key), 0)

            run = self._new_run(session, "通过")
            review, quota = quotas.apply_decision(
                session, run.id, Payload(Decision.APPROVED), self.admin)
            self.assertEqual(quota["used"], 1)
            self.assertEqual(quota["limit"], APPROVED_LIMIT)
            self.assertEqual(quotas.quota_usage(session, self.quota_key), 1)
            bookings = session.scalars(select(QuotaBooking)).all()
            self.assertEqual(len(bookings), 1)

    def test_max_two_books_then_whole_book_returned(self):
        with self.Session() as session:
            for index in range(APPROVED_LIMIT):
                run = self._new_run(session, index)
                _, quota = quotas.apply_decision(
                    session, run.id, Payload(Decision.APPROVED), self.admin)
                self.assertEqual(quota["remaining"], APPROVED_LIMIT - index - 1)
            third = self._new_run(session, "第三册")
            with self.assertRaises(HTTPException) as context:
                quotas.apply_decision(session, third.id, Payload(Decision.APPROVED), self.admin)
            self.assertEqual(context.exception.status_code, 409)
            self.assertIn("整册退回", context.exception.detail)
            # 整册退回：没有复核记录，也没有第三条占用。
            self.assertIsNone(session.get(Review, third.id))
            self.assertIsNone(session.get(QuotaBooking, third.id))
            self.assertEqual(quotas.quota_usage(session, self.quota_key), APPROVED_LIMIT)
            # 复核本身仍可重新提交（先驳回不占额度）。
            review, _ = quotas.apply_decision(
                session, third.id, Payload(Decision.REJECTED, "换批前先驳回。"), self.admin)
            self.assertEqual(review.decision, Decision.REJECTED)

    def test_retry_does_not_double_charge_and_review_is_single_shot(self):
        with self.Session() as session:
            run = self._new_run(session)
            quotas.apply_decision(session, run.id, Payload(Decision.APPROVED), self.admin)
            with self.assertRaises(HTTPException):
                quotas.apply_decision(session, run.id, Payload(Decision.APPROVED), self.admin)
            self.assertEqual(quotas.quota_usage(session, self.quota_key), 1)

    def test_relabeled_reupload_accumulates_under_same_quota_key(self):
        with self.Session.begin() as session:
            relabeled = copy.deepcopy(demo_rows())
            for row in relabeled:
                if row["reprint"] is not None:
                    row["reprint"] = 1 - row["reprint"]
            second = add_dataset(session, "重传-换标签.csv", relabeled, self.admin_id)
            self.assertEqual(second.quota_key, self.quota_key)
            second_id = second.id
        with self.Session() as session:
            first_run = self._new_run(session, "首册")
            quotas.apply_decision(session, first_run.id, Payload(Decision.APPROVED), self.admin)
            reupload = Run(label="重传册", dataset_id=second_id, created_by=self.admin_id,
                           created_at="2026-11-27T09:00:00", settings={}, result={"tables": []},
                           error=None, status=RunStatus.COMPLETED)
            session.add(reupload)
            session.flush()
            _, quota = quotas.apply_decision(
                session, reupload.id, Payload(Decision.APPROVED), self.admin)
            self.assertEqual(quota["used"], 2)
            # 同口径第三册仍然被拒。
            third = Run(label="第三册", dataset_id=second_id, created_by=self.admin_id,
                        created_at="2026-11-27T09:30:00", settings={}, result={"tables": []},
                        error=None, status=RunStatus.COMPLETED)
            session.add(third)
            session.flush()
            with self.assertRaises(HTTPException):
                quotas.apply_decision(session, third.id, Payload(Decision.APPROVED), self.admin)

    def test_concurrent_approvals_never_exceed_the_limit(self):
        results = []

        def approve(run_id):
            session = self.Session()
            try:
                quotas.apply_decision(session, run_id, Payload(Decision.APPROVED), self.admin)
                results.append("ok")
            except HTTPException as error:
                results.append(error.status_code)
            finally:
                session.close()

        with self.Session() as session:
            run_ids = [self._new_run(session, index).id for index in range(6)]
        threads = [threading.Thread(target=approve, args=(run_id,)) for run_id in run_ids]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        with self.Session() as session:
            self.assertEqual(quotas.quota_usage(session, self.quota_key), APPROVED_LIMIT)
            self.assertEqual(results.count("ok"), APPROVED_LIMIT)
            self.assertTrue(all(value == 409 for value in results if value != "ok"))

    def test_viewer_redaction_hides_raw_labels_and_exact_reprints(self):
        viewer = type("Actor", (), {"role": Role.VIEWER})()
        analyst = type("Actor", (), {"role": Role.ANALYST})()
        result = {
            "tables": [
                {"key": "historical_out_of_fold", "columns": ["id", "reprint", "plate_code_rate"],
                 "rows": [{"id": "DP-H01-01", "reprint": 1, "plate_code_rate": 0.41}]},
                {"key": "holdout_comparison",
                 "columns": ["scope", "rows", "reprints", "baseline_brier"],
                 "rows": [{"scope": "全部留出批次", "rows": 40, "reprints": 13,
                           "baseline_brier": 0.23}]},
                {"key": "frozen_codebook",
                 "columns": ["feature", "code", "support", "reprints", "encoded_rate"],
                 "rows": [{"feature": "印版编号", "code": "DP-24", "support": 19,
                           "reprints": 3, "encoded_rate": 0.2}]},
                {"key": "first_piece_queue", "columns": ["position", "id"],
                 "rows": [{"position": 1, "id": "DP-P01-01"}]},
            ]
        }
        hidden = redacted_result(result, viewer)
        hidden_by_key = {table["key"]: table for table in hidden["tables"]}
        out_of_fold = hidden_by_key["historical_out_of_fold"]
        self.assertNotIn("reprint", out_of_fold["columns"])
        self.assertNotIn("reprint", out_of_fold["rows"][0])
        comparison = hidden_by_key["holdout_comparison"]
        self.assertNotIn("reprints", comparison["columns"])
        self.assertNotIn("reprints", comparison["rows"][0])
        # 加噪编码表的加噪件数与加噪返印件数对印刷班保留。
        codebook = hidden_by_key["frozen_codebook"]
        self.assertIn("reprints", codebook["columns"])
        self.assertEqual(codebook["rows"][0]["reprints"], 3)
        # 加噪 Brier 与名单仍可查阅。
        self.assertIn("baseline_brier", comparison["rows"][0])
        # 分析员看到完整列。
        full = redacted_result(result, analyst)
        self.assertIn("reprint", full["tables"][0]["columns"])

        source = [{"id": "DP-H01-01", "reprint": 1}, {"id": "DP-H01-02", "reprint": 0}]
        self.assertTrue(all(row["reprint"] is None for row in redact_dataset_rows(source)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
