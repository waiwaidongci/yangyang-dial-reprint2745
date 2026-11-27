"""零依赖额度语义检查：不引入 SQLAlchemy，直接模拟 quotas 服务的锁与事务规则。

运行（仓库根目录）：
  PYTHONDONTWRITEBYTECODE=1 python3.11 \
    test-artifacts/yangyang-dial-reprint/tests/quota_logic_checks.py -v
"""

import threading
import unittest
from dataclasses import dataclass, field

APPROVED_LIMIT = 2


class QuotaError(Exception):
    def __init__(self, status_code, detail):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass
class FakeBooking:
    run_id: int
    quota_key: str


@dataclass
class FakeRun:
    id: int
    quota_key: str
    reviewed: bool = False


class FakeStore:
    """内存账本：模拟 SQLite 计数查询与 run_id 唯一约束。"""

    def __init__(self):
        self.bookings: list[FakeBooking] = []
        self.runs: dict[int, FakeRun] = {}
        self.lock = threading.RLock()

    def usage(self, quota_key):
        return sum(1 for booking in self.bookings if booking.quota_key == quota_key)

    def apply(self, run_id, approve):
        # 与 services/quotas.py 相同：进程锁内做资格判断，事务内一次写入。
        with self.lock:
            run = self.runs.get(run_id)
            if run is None or run.reviewed:
                raise QuotaError(409, "仅可复核一次，且计算必须成功完成")
            if approve:
                used = self.usage(run.quota_key)
                if used >= APPROVED_LIMIT:
                    raise QuotaError(
                        409,
                        f"该批号口径已占用 {used} 册，每批最多 {APPROVED_LIMIT} 册；"
                        "本册整册退回，请换批重算后重新提交复核。",
                    )
                # 模拟唯一约束：同一 run_id 不可重复占用。
                if any(booking.run_id == run_id for booking in self.bookings):
                    raise QuotaError(409, "并发复核导致批号额度扣不齐，本册整册退回。")
                self.bookings.append(FakeBooking(run_id, run.quota_key))
            run.reviewed = True
            return self.usage(run.quota_key) if approve else None


class QuotaLogicChecks(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        for run_id in range(1, 7):
            self.store.runs[run_id] = FakeRun(run_id, "batch-A")
        for run_id in range(7, 9):
            self.store.runs[run_id] = FakeRun(run_id, "batch-B")

    def test_two_approvals_succeed_third_is_whole_book_return(self):
        self.assertEqual(self.store.apply(1, True), 1)
        self.assertEqual(self.store.apply(2, True), 2)
        with self.assertRaises(QuotaError) as context:
            self.store.apply(3, True)
        self.assertEqual(context.exception.status_code, 409)
        self.assertIn("整册退回", context.exception.detail)
        self.assertEqual(len(self.store.bookings), 2)
        self.assertFalse(self.store.runs[3].reviewed)

    def test_rejection_never_consumes_quota(self):
        self.assertIsNone(self.store.apply(1, False))
        self.assertEqual(self.store.apply(2, True), 1)
        self.assertIsNone(self.store.apply(3, False))
        self.assertEqual(len(self.store.bookings), 1)

    def test_retry_same_run_does_not_double_charge(self):
        self.store.apply(1, True)
        with self.assertRaises(QuotaError):
            self.store.apply(1, True)
        self.assertEqual(len(self.store.bookings), 1)

    def test_quota_is_per_batch_key(self):
        self.assertEqual(self.store.apply(1, True), 1)
        self.assertEqual(self.store.apply(2, True), 2)
        # 换批（新口径键）额度重新计算。
        self.assertEqual(self.store.apply(7, True), 1)

    def test_concurrent_approvals_never_oversell(self):
        outcomes = []

        def worker(run_id):
            try:
                self.store.apply(run_id, True)
                outcomes.append("ok")
            except QuotaError as error:
                outcomes.append(error.status_code)

        threads = [threading.Thread(target=worker, args=(run_id,)) for run_id in range(1, 7)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(outcomes.count("ok"), APPROVED_LIMIT)
        self.assertEqual(len(self.store.bookings), APPROVED_LIMIT)
        self.assertTrue(all(value == 409 for value in outcomes if value != "ok"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
