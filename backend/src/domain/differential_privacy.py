"""ε=0.5 差分隐私：对返印件数加噪后再计算均值与类别编码。

每个分区（一个折或冻结全量历史，再按印版/油墨类别细分）独立发布两个加噪
计数：参考总件数与参考返印件数。单个首件的标签被整批替换时，任一计数至多
变化 1，因此每个机制在 ε/2 下满足差分隐私；同一分区两个机制合计 ε=0.5，
每册即每个数据集在该 ε 下保护全部历史标签。原始件数与返印件数不进入任何
返回给印刷班的结果。
"""

import math
from dataclasses import dataclass
from random import Random
from types import MappingProxyType
from typing import Mapping

from .encoding import EncodedRow, Encoding, History, TargetCount, fit_history
from .settings import DP_EPSILON, NOISE_MECHANISMS_PER_PARTITION

FOLD_PARTITION = "__fold__"
FROZEN_PARTITION = "__frozen__"
ALL_CATEGORIES = "__all__"
MECHANISM_ROWS = "rows"
MECHANISM_POSITIVES = "positives"


@dataclass(frozen=True)
class PrivateCount:
    """加噪并做非负/包含约束后的计数，不再含任何原始值。"""

    rows: int
    positives: int


@dataclass(frozen=True)
class PrivateReference:
    total: PrivateCount
    categories: Mapping[tuple[str, str], PrivateCount]

    @property
    def prior(self) -> float:
        if self.total.rows == 0:
            return 0.0
        return self.total.positives / self.total.rows


def _stream_rng(seed: int, batch_partition: str, field: str, code: str, mechanism: str) -> Random:
    """按口径键派生独立随机流；同键重试得到同一串噪声，不同键互不串用。"""
    material = "|".join((str(seed), batch_partition, field, code, mechanism))
    rng = Random()
    rng.seed(material.encode("utf-8"))
    return rng


def _geometric_draw(rng: Random, q: float) -> int:
    """取值 0,1,2,... 的几何分布，P(K=k)=(1-q)q^k，逆变换采样。"""
    return int(math.log(rng.random()) / math.log(q))


def _mechanism_noise(rng: Random, epsilon: float) -> int:
    """双侧几何（离散拉普拉斯）：两个独立几何变量之差。"""
    q = math.exp(-epsilon)
    return _geometric_draw(rng, q) - _geometric_draw(rng, q)


def _clamp_nonnegative(value: int) -> int:
    return value if value > 0 else 0


def private_count(seed: int, batch_partition: str, field: str, code: str,
                  raw_rows: int, raw_positives: int,
                  epsilon: float = DP_EPSILON) -> PrivateCount:
    """对一个分区的总件数与返印件数分别加噪，并约束为非负且返印不超过件数。"""
    mechanism_epsilon = epsilon / NOISE_MECHANISMS_PER_PARTITION
    rows_rng = _stream_rng(seed, batch_partition, field, code, MECHANISM_ROWS)
    positives_rng = _stream_rng(seed, batch_partition, field, code, MECHANISM_POSITIVES)
    noised_rows = _clamp_nonnegative(raw_rows + _mechanism_noise(rows_rng, mechanism_epsilon))
    noised_positives = _clamp_nonnegative(raw_positives + _mechanism_noise(positives_rng, mechanism_epsilon))
    return PrivateCount(noised_rows, min(noised_positives, noised_rows))


def build_private_reference(seed: int, batch_partition: str, history: History,
                            excluded: History, features: tuple[str, ...]) -> PrivateReference:
    """从原始参考样本生成只含加噪计数的分区参考表。"""
    reference_total = history.total - excluded.total
    total = private_count(seed, batch_partition, FOLD_PARTITION, ALL_CATEGORIES,
                          reference_total.rows, reference_total.positives)
    categories = {}
    for field in features:
        for (category_field, code), count in history.categories.items():
            if category_field != field:
                continue
            reference_count = count - excluded.categories.get((field, code), TargetCount())
            categories[(field, code)] = private_count(
                seed, batch_partition, field, code,
                reference_count.rows, reference_count.positives)
    return PrivateReference(total, MappingProxyType(categories))


def private_transform(reference: PrivateReference, row: dict, weight: float,
                      features: tuple[str, ...]) -> EncodedRow:
    """用加噪后的件数计算参考均值与平滑编码；未见类别回退到加噪均值。"""
    prior = reference.prior
    encodings = {}
    for field in features:
        count = reference.categories.get((field, row[field]), PrivateCount(0, 0))
        if count.rows == 0:
            rate = prior
        else:
            rate = (count.positives + weight * prior) / (count.rows + weight)
        encodings[field] = Encoding(rate, count.rows)
    return EncodedRow(row, prior, encodings)


def private_grouped_out_of_fold(rows: list[dict], history: History, weight: float,
                                seed: int, features: tuple[str, ...]) -> list[EncodedRow]:
    """逐生产批次留出，每折在独立分区键上生成加噪参考后编码本折首件。"""
    batches: dict[str, list[dict]] = {}
    for row in rows:
        batches.setdefault(row["batch_id"], []).append(row)
    excluded = {batch: fit_history(group) for batch, group in batches.items()}
    references = {
        batch: build_private_reference(seed, batch, history, excluded[batch], features)
        for batch in batches
    }
    return [private_transform(references[row["batch_id"]], row, weight, features) for row in rows]


def private_frozen_reference(rows: list[dict], seed: int, features: tuple[str, ...]) -> PrivateReference:
    """冻结全量历史的加噪参考表，留出与待检共用同一份。"""
    history = fit_history(rows)
    empty = History(TargetCount(), MappingProxyType({}))
    return build_private_reference(seed, FROZEN_PARTITION, history, empty, features)
