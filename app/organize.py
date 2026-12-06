"""旧档整理层：把含大量同值抄件的旧档整理成「条数 ≤ 分馆数」的核算依据。

背景
----
旧档抄件一多，若每次算年报都遍历全部原记录（数万条 0/1 等式），有理消元与
整数可行性校验的开销会随抄件数线性甚至超线性增长。本模块在**导入时**做一次
流式整理：

* 全部原档（``OldRecord``）由 Store 原样保留、随时可查阅；
* 整理过程只维护一个系数行的有理秩基：每条被采用的依据行本身就是一条
  **实际存在的旧档原记录**（按出现顺序取极大线性无关组），因此依据条数
  ``len(basis) ≤ n``（n 为分馆数，硬上限 14）；
* 同一名单（同一 0/1 系数向量）的同值抄件走 O(1) 向量键去重，不进入依据；
* 名单不同但系数向量落在基张成空间内的记录，用有理关系核对右端小计，
  一致则记为「相关抄件」，不一致则记为冲突；
* 整理结束后对依据做一次有理数相容 + 非负整数可行性核对，覆盖
  「有理相容但无整数解」（如三角形半值）与「强制负馆次」等矛盾。

整理态额外持有的计算结构（基、向量键、冲突汇总）规模只随分馆数/不同向量数
（≤ 2^n）增长，**不随同值抄件条数增长**；逐记录的状态标注直接挂在原档
对象上，属于「原档」本身的展示信息。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import solver

# 原档逐条核对状态（挂在 OldRecord.status 上，随原档一起保留）
STATUS_ADOPTED = "adopted"        # 被选入核算依据（极大无关组中的实际原记录）
STATUS_DUPLICATE = "duplicate"    # 同名单同值抄件（与已核对记录同式同值）
STATUS_RELATED = "related"         # 名单不同、经有理关系核对一致的相关记录
STATUS_CONFLICT = "conflict"       # 核对发现矛盾

# 冲突代码（同时写入 OldRecord.conflict_codes 与 Conflict.code）
CODE_DUP_MISMATCH = "duplicate_value_mismatch"
CODE_RELATION_MISMATCH = "relation_mismatch"
CODE_FEASIBILITY = "nonnegative_integer_conflict"

CONFLICT_MESSAGES = {
    CODE_DUP_MISMATCH: "同一分馆名单的记录小计不一致",
    CODE_RELATION_MISMATCH: "不同分馆名单的记录在有理组合关系上互相矛盾",
    CODE_FEASIBILITY: "全部小计无法同时来自同一套非负整数分馆册次",
}

# 冲突明细中每类冲突最多回带多少个具体记录 id（洪峰时用 record_count 表达总数）
MAX_CONFLICT_IDS = 8


@dataclass
class BasisRow:
    """一条参算依据：直接指向一条实际采用的旧档原记录。"""

    seq: int
    record_id: str
    label: str
    branches: List[str]
    volume: int
    vector: List[int]  # 整理时刻 branch_order 下的 0/1 系数向量

    def to_dict(self) -> Dict[str, Any]:
        return {
            "seq": self.seq,
            "record_id": self.record_id,
            "label": self.label,
            "branches": list(self.branches),
            "volume": self.volume,
            "status": STATUS_ADOPTED,
            "provenance": "old_record",
        }


@dataclass
class _VectorInfo:
    """某个系数向量（某种分馆名单组合）首次出现时的核对结论。"""

    key: Tuple[int, ...]
    first_record_id: str
    first_label: str
    first_volume: int
    basis_seq: Optional[int] = None          # 该向量被选为依据时的序号
    predicted: Optional[Fraction] = None    # 相关记录：基关系预测的右端值


@dataclass
class OrganizedArchive:
    """一次旧档整理的产物：依据 + 逐条状态 + 冲突汇总。"""

    branch_order: List[str]
    basis: List[BasisRow] = field(default_factory=list)
    status_by_record: Dict[str, str] = field(default_factory=dict)
    codes_by_record: Dict[str, List[str]] = field(default_factory=dict)
    conflicts: List[Dict[str, Any]] = field(default_factory=list)
    conflict_map: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    counts: Dict[str, int] = field(default_factory=dict)

    @property
    def status(self) -> str:
        return "conflict" if self.conflicts else "ready"

    @property
    def raw_count(self) -> int:
        return int(self.counts.get("raw", 0))

    @property
    def basis_count(self) -> int:
        return len(self.basis)

    def basis_equations(self) -> List[Tuple[List[int], int]]:
        """供求解器直接使用的紧凑等式集（旧小计条数 ≤ n）。"""
        return [(list(row.vector), row.volume) for row in self.basis]

    def basis_rows(self) -> List[List[int]]:
        return [list(row.vector) for row in self.basis]

    def public_conflicts(self) -> List[Dict[str, Any]]:
        return [dict(c) for c in self.conflicts]

    def to_public(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "branch_order": list(self.branch_order),
            "raw_count": self.raw_count,
            "basis_count": self.basis_count,
            "participating_count": self.basis_count,
            "max_basis_rows": len(self.branch_order),
            "counts": dict(self.counts),
            "basis": [row.to_dict() for row in self.basis],
            "conflicts": self.public_conflicts(),
            "subtotals_paused": self.status == "conflict",
        }


class ArchiveOrganizer:
    """流式整理器：逐条 ``add_record``，内部计算结构只随馆数/不同向量增长。"""

    def __init__(self, branch_order: Sequence[str]):
        self.branch_order: List[str] = list(branch_order)
        self.index = {b: i for i, b in enumerate(self.branch_order)}
        self.n = len(self.branch_order)
        self.basis: List[BasisRow] = []
        self._basis_vectors: List[List[int]] = []
        self._vectors: Dict[Tuple[int, ...], _VectorInfo] = {}
        self.status_by_record: Dict[str, str] = {}
        self.codes_by_record: Dict[str, List[str]] = {}
        self.conflicts: List[Dict[str, Any]] = []
        self._conflict_map: Dict[str, Dict[str, Any]] = {}
        self._status_counts = {
            STATUS_ADOPTED: 0, STATUS_DUPLICATE: 0,
            STATUS_RELATED: 0, STATUS_CONFLICT: 0,
        }
        self._conflict_record_set: set[str] = set()

    # ------------------------------------------------------------- 冲突汇总
    def _mark_conflict_record(self, record_id: str, code: str) -> None:
        codes = self.codes_by_record.setdefault(record_id, [])
        if code not in codes:
            codes.append(code)
        self._conflict_record_set.add(record_id)

    def _add_conflict(
        self,
        merge_key: str,
        code: str,
        message: str,
        record_ids: Sequence[str],
        record_labels: Sequence[str],
        record_count: int,
        basis_record_ids: Sequence[str] = (),
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """按矛盾签名聚合：同值抄件洪峰只增加 record_count，不增加冲突条数。"""
        existing = self._conflict_map.get(merge_key)
        if existing is not None:
            # 同签名的重复矛盾事件：每来一条新的冲突抄件，涉及原档总数 +1
            existing["record_count"] = int(existing.get("record_count", 1)) + 1
            for rid, lab in zip(record_ids, record_labels):
                if rid not in existing["record_ids"] and len(existing["record_ids"]) < MAX_CONFLICT_IDS:
                    existing["record_ids"].append(rid)
                    existing["record_labels"].append(lab)
            for brid in basis_record_ids:
                if brid not in existing["basis_record_ids"]:
                    existing["basis_record_ids"].append(brid)
            return existing

        conf: Dict[str, Any] = {
            "code": code,
            "severity": "error",
            "message": message,
            "record_ids": list(record_ids)[:MAX_CONFLICT_IDS],
            "record_labels": list(record_labels)[:MAX_CONFLICT_IDS],
            "record_count": max(int(record_count), len(record_ids)),
            "basis_record_ids": list(basis_record_ids),
        }
        if extra:
            conf.update(extra)
        self._conflict_map[merge_key] = conf
        self.conflicts.append(conf)
        return conf

    # ------------------------------------------------------------- 逐条整理
    def _vector_of(self, branches: Sequence[str]) -> List[int]:
        q = [0] * self.n
        for b in branches:
            i = self.index.get(b)
            if i is not None:
                q[i] += 1
        return q

    def add_record(self, record: Any) -> None:
        rid: str = record.id
        label: str = getattr(record, "label", "") or rid
        volume = int(record.volume)
        q = self._vector_of(record.branches)
        key = tuple(q)

        # 快路径：完全相同的分馆名单向量（同值抄件的主场景，O(1)）
        seen = self._vectors.get(key)
        if seen is not None:
            if volume == seen.first_volume:
                if seen.basis_seq is not None:
                    status = STATUS_DUPLICATE  # 依据原记录的同式同值抄件
                else:
                    status = STATUS_DUPLICATE  # 已核对相关记录的同值抄件
                self.status_by_record[rid] = status
                self._status_counts[status] += 1
                return
            # 同名单但小计不同：与该向量首次出现的记录矛盾
            self.status_by_record[rid] = STATUS_CONFLICT
            self._status_counts[STATUS_CONFLICT] += 1
            self._mark_conflict_record(rid, CODE_DUP_MISMATCH)
            self._mark_conflict_record(seen.first_record_id, CODE_DUP_MISMATCH)
            self._add_conflict(
                merge_key=f"dup|{key}|{seen.first_volume}|{volume}",
                code=CODE_DUP_MISMATCH,
                message=(
                    f"记录「{label}」（{volume} 册次）与同名单记录「{seen.first_label}」"
                    f"（{seen.first_volume} 册次）的分馆名单完全相同，但旧小计不一致。"
                ),
                record_ids=[seen.first_record_id, rid],
                record_labels=[seen.first_label, label],
                record_count=2,
                basis_record_ids=(
                    [self.basis[seen.basis_seq].record_id]
                    if seen.basis_seq is not None else []
                ),
                extra={"expected_volume": seen.first_volume, "actual_volume": volume,
                       "roster": list(record.branches)},
            )
            return

        # 新向量：判断是否落在当前依据行的有理张成空间
        coeff = solver.express_as_combination(self._basis_vectors, q) if self._basis_vectors else (
            [] if all(v == 0 for v in q) else None
        )

        if coeff is None:
            # 与现有依据线性无关 → 成为一条参算依据（指向本条实际原记录）
            row = BasisRow(
                seq=len(self.basis), record_id=rid, label=label,
                branches=list(record.branches), volume=volume, vector=q,
            )
            self.basis.append(row)
            self._basis_vectors.append(q)
            self._vectors[key] = _VectorInfo(
                key=key, first_record_id=rid, first_label=label,
                first_volume=volume, basis_seq=row.seq,
            )
            self.status_by_record[rid] = STATUS_ADOPTED
            self._status_counts[STATUS_ADOPTED] += 1
            return

        # 相关记录（名单不同但可由依据有理组合表示）：核对右端
        pred = Fraction(0)
        involved_basis_ids: List[str] = []
        involved_basis_labels: List[str] = []
        for j, c in enumerate(coeff):
            if c != 0:
                brow = self.basis[j]
                pred += c * Fraction(brow.volume)
                involved_basis_ids.append(brow.record_id)
                involved_basis_labels.append(brow.label)
        pred_int = pred.numerator if pred.denominator == 1 else None

        info = _VectorInfo(
            key=key, first_record_id=rid, first_label=label,
            first_volume=volume, predicted=pred,
        )
        self._vectors[key] = info

        if Fraction(volume) == pred:
            self.status_by_record[rid] = STATUS_RELATED
            self._status_counts[STATUS_RELATED] += 1
            return

        # 有理关系不成立 → 不同名单记录互相矛盾
        self.status_by_record[rid] = STATUS_CONFLICT
        self._status_counts[STATUS_CONFLICT] += 1
        self._mark_conflict_record(rid, CODE_RELATION_MISMATCH)
        for brid in involved_basis_ids:
            self._mark_conflict_record(brid, CODE_RELATION_MISMATCH)
        relation = _relation_text(coeff, [b.volume for b in self.basis])
        expected_text = str(pred_int) if pred_int is not None else _frac_text(pred)
        self._add_conflict(
            merge_key=f"rel|{key}|{volume}|{pred}",
            code=CODE_RELATION_MISMATCH,
            message=(
                f"记录「{label}」（{volume} 册次，名单：{'；'.join(record.branches)}）"
                f"按整理依据的有理关系应为 {expected_text} 册次（{relation}），"
                "与实际旧小计不符；不同分馆名单的记录之间存在矛盾。"
            ),
            record_ids=[rid],
            record_labels=[label],
            record_count=1,
            basis_record_ids=involved_basis_ids,
            extra={"expected_volume_fraction": _frac_text(pred),
                   "actual_volume": volume, "relation": relation},
        )

    # ------------------------------------------------------------- 终检
    def finalize(self) -> OrganizedArchive:
        # 依据系数行彼此线性无关，理应有理相容；仍显式核对一次并做非负整数可行性。
        if self.basis:
            rows = [r.vector for r in self.basis]
            rhs = [r.volume for r in self.basis]
            rational_ok = solver.rational_consistent(rows, rhs)
            if not rational_ok:
                code = CODE_FEASIBILITY
                ids = [r.record_id for r in self.basis]
                labels = [r.label for r in self.basis]
                for rid in ids:
                    self._mark_conflict_record(rid, code)
                self._add_conflict(
                    merge_key="feasibility|rational",
                    code=code,
                    message="整理依据的等式在有理数层面就互相矛盾，不可能来自同一套分馆册次。",
                    record_ids=ids, record_labels=labels, record_count=len(ids),
                    basis_record_ids=ids,
                    extra={"reason": "有理数层面矛盾"},
                )
            else:
                ok, _witness, reason = solver.find_nonnegative_integer_solution(
                    [(r.vector, r.volume) for r in self.basis], self.n
                )
                if not ok:
                    code = CODE_FEASIBILITY
                    ids = [r.record_id for r in self.basis]
                    labels = [r.label for r in self.basis]
                    for rid in ids:
                        self._mark_conflict_record(rid, code)
                    self._add_conflict(
                        merge_key="feasibility|nonnegative_integer",
                        code=code,
                        message=(
                            "导入核对未通过：各条小计虽可有理组合，但无法同时来自同一套"
                            f"非负整数分馆册次（{reason or '非负整数可行性失败'}）。"
                            "旧档已载入供查阅，相关小计暂停出算，请按实查流程核对回填。"
                        ),
                        record_ids=ids, record_labels=labels, record_count=len(ids),
                        basis_record_ids=ids,
                        extra={"reason": reason or "非负整数可行性失败"},
                    )

        conflict_record_count = len(self._conflict_record_set)
        counts = {
            "raw": sum(self._status_counts.values()),
            "adopted": self._status_counts[STATUS_ADOPTED],
            "duplicate": self._status_counts[STATUS_DUPLICATE],
            "related": self._status_counts[STATUS_RELATED],
            "conflict_records": conflict_record_count,
            "basis": len(self.basis),
            "distinct_rosters": len(self._vectors),
            "conflicts": len(self.conflicts),
        }
        return OrganizedArchive(
            branch_order=list(self.branch_order),
            basis=list(self.basis),
            status_by_record=dict(self.status_by_record),
            codes_by_record={k: list(v) for k, v in self.codes_by_record.items()},
            conflicts=list(self.conflicts),
            conflict_map=dict(self._conflict_map),
            counts=counts,
        )


def organize_archive(
    records: Sequence[Any], branch_order: Sequence[str]
) -> OrganizedArchive:
    """把已解析（并已分配 id）的原记录流式整理为 OrganizedArchive。"""
    org = ArchiveOrganizer(branch_order)
    for rec in records:
        org.add_record(rec)
    return org.finalize()


def _frac_text(f: Fraction) -> str:
    if f.denominator == 1:
        return str(f.numerator)
    return f"{f.numerator}/{f.denominator}"


def _relation_text(coeff: Sequence[Fraction], rhs: Sequence[int]) -> str:
    parts: List[str] = []
    for j, c in enumerate(coeff):
        if c == 0:
            continue
        if c == 1:
            parts.append(f"依据{j + 1}×{rhs[j]}")
        elif c == -1:
            parts.append(f"−依据{j + 1}×{rhs[j]}")
        else:
            parts.append(f"{_frac_text(c)}×依据{j + 1}×{rhs[j]}")
    return " ＋ ".join(parts).replace("＋ −", "− ") or "0"
