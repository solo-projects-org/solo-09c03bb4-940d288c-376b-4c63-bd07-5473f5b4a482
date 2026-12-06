"""服务端状态、业务动作与分析编排（单进程、内存态、线程安全）。

v2：导入时先经 :mod:`app.organize` 把全部原档整理成「条数 ≤ 分馆数」的
核算依据（极大线性无关组，每条依据行指向一条实际采用的旧档原记录）。
原档全量保留供查阅；算小计、求最少补查名单、校验回填都只直接使用整理好的
依据等式，旧小计参与条数最多等于分馆数，不随同值抄件数增长。

导入有两种结果：

* 格式/馆数不合规（解析失败、超 14 馆等）→ 抛错由路由映射 400，
  **现档原档与已收回填原样继续使用**；
* 格式与馆数合规但核对出冲突 → 仍 200 载入：原档与依据一起换档、
  旧回填照常清空，state 标明冲突并暂停旧档出小计，转入实查回填路径。
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import solver
from .csvio import CSVImportError, parse_old_csv
from .organize import OrganizedArchive, organize_archive

MAX_BRANCHES = 14

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"
SAMPLE_CSV_PATH = SAMPLES_DIR / "old_subtotals_sample.csv"

# 内置补查样例：8 馆、6 条旧小计（旧档系数秩为 5，留有 3 个不确定方向）。
SAMPLE_CSV_FALLBACK = """记录编号,旧小计册次,所含分馆
OLD-01,580,东区分馆;西区分馆
OLD-02,590,南区分馆;北区分馆
OLD-03,800,中心分馆;少儿馆
OLD-04,390,开发区馆;城郊馆
OLD-05,1230,东区分馆;南区分馆;中心分馆
OLD-06,740,西区分馆;北区分馆;少儿馆
"""

SAMPLE_GROUPS: List[Dict[str, Any]] = [
    {"name": "城东片年报组", "branches": ["东区分馆", "西区分馆"]},
    {"name": "开发城郊片组", "branches": ["开发区馆", "城郊馆"]},
    {"name": "城区核心组", "branches": ["东区分馆", "南区分馆", "中心分馆"]},
    {"name": "城北少儿组", "branches": ["西区分馆", "北区分馆", "少儿馆"]},
    {"name": "中心城区总组", "branches": ["中心分馆", "东区分馆", "西区分馆", "南区分馆"]},
    {"name": "城北生活组", "branches": ["北区分馆", "西区分馆", "城郊馆"]},
    {"name": "少儿专架组", "branches": ["少儿馆"]},
    {"name": "开发区专馆组", "branches": ["开发区馆"]},
]
SAMPLE_CHECKABLE = ["东区分馆", "北区分馆", "开发区馆", "少儿馆"]
# 最少补查方案（枚举按馆序取到的第一个基数最小解）
SAMPLE_PLAN = ["东区分馆", "北区分馆", "开发区馆"]
SAMPLE_VALUES = {"东区分馆": 320, "北区分馆": 180, "开发区馆": 240}
SAMPLE_CONFLICT_VALUE = {"branch": "开发区馆", "value": 999}


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


@dataclass
class OldRecord:
    """一条原档记录（抄件也逐条保留，供馆员查阅全部原档）。"""

    id: str
    label: str
    branches: List[str]
    volume: int
    # 整理核对结论：adopted / duplicate / related / conflict
    status: str = "adopted"
    conflict_codes: List[str] = field(default_factory=list)

    @property
    def has_conflict(self) -> bool:
        return bool(self.conflict_codes)


@dataclass
class Group:
    id: str
    name: str
    branches: List[str]


@dataclass
class Entry:
    branch: str
    value: int
    accepted_at: float = field(default_factory=time.time)


class StateError(ValueError):
    """业务校验错误（路由层映射为 400）。"""


class EntryRejected(StateError):
    """录入因无法通过同一套非负整数一致性校验而被退回（路由映射为 409）。"""


class Store:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.old_records: List[OldRecord] = []
        self.groups: List[Group] = []
        self.checkable: List[str] = []
        self.entries: Dict[str, Entry] = {}
        self.import_note: Optional[str] = None
        # 整理好的核算依据（≤ n 条旧小计行 + 冲突汇总）；与 old_records 同档切换
        self.archive: Optional[OrganizedArchive] = None
        # 当前等式集（整理依据+已录）的已验证非负整数见证解（馆名->册次）。
        # 仅在等式集合变化时重新求解；录入值与见证坐标一致时可 O(1) 收下。
        self.witness_map: Dict[str, int] = {}
        self.equation_issue: Optional[str] = None

    # ------------------------------------------------------------------ 基础
    def branch_universe(self) -> List[str]:
        """馆名按“旧档首次出现、再按新组首次出现”排序去重。"""
        seen: Dict[str, None] = {}
        order: List[str] = []
        for rec in self.old_records:
            for b in rec.branches:
                if b not in seen:
                    seen[b] = None
                    order.append(b)
        for g in self.groups:
            for b in g.branches:
                if b not in seen:
                    seen[b] = None
                    order.append(b)
        return order

    def _check_capacity(self, extra: int = 0) -> None:
        n = len(self.branch_universe()) + extra
        if n > MAX_BRANCHES:
            raise StateError(f"本年报最多涉及 {MAX_BRANCHES} 个分馆，当前将达到 {n} 馆")

    @staticmethod
    def _csv_branch_order(records: List[Any]) -> List[str]:
        order: List[str] = []
        seen = set()
        for r in records:
            for b in r.branches:
                if b not in seen:
                    seen.add(b)
                    order.append(b)
        return order

    def _organization_order_locked(self, csv_order: List[str]) -> List[str]:
        """整理向量的馆序：新档馆序 + 现有新年报组中尚未出现的馆。"""
        order = list(csv_order)
        seen = set(order)
        for g in self.groups:
            for b in g.branches:
                if b not in seen:
                    seen.add(b)
                    order.append(b)
        return order

    def _apply_archive_annotation(self, archive: OrganizedArchive) -> None:
        """把逐条核对结论挂回原档对象（状态属于原档展示信息）。"""
        for rec in self.old_records:
            rec.status = archive.status_by_record.get(rec.id, "adopted")
            rec.conflict_codes = list(archive.codes_by_record.get(rec.id, []))

    def _commit_archive_locked(
        self,
        records: List[OldRecord],
        archive: OrganizedArchive,
        note: str,
    ) -> None:
        """换档提交：原档与核算依据在同一临界区一起换，旧回填清空。

        调用方必须已在锁内且已完成全部解析/整理（可能抛错的步骤都在提交前），
        因此被拒导入不会走到这里，现档与已收回填保持不变。
        """
        self.old_records = records
        self.archive = archive
        self._apply_archive_annotation(archive)
        # 旧回填是按旧档校验收下的，换档后不再可信，照常清空
        self.entries = {}
        self.import_note = note
        self.witness_map = {}
        self.equation_issue = None
        self._revalidate_locked()

    # ------------------------------------------------------------------ 动作
    def reset(self) -> None:
        with self._lock:
            self.old_records = []
            self.groups = []
            self.checkable = []
            self.entries = {}
            self.import_note = None
            self.archive = None
            self.witness_map = {}
            self.equation_issue = None

    def _compact_equation_sources_locked(
        self, branches: List[str], idx: Dict[str, int]
    ) -> Tuple[List[List[int]], List[int], List[Dict[str, Any]]]:
        """把「整理好的依据 + 已收实查」展开为当前馆序下的等式与逐项元数据。

        旧小计只来自 archive.basis，条数 ≤ 分馆数；绝不遍历全部原档抄件。
        """
        n = len(branches)
        rows: List[List[int]] = []
        rhs: List[int] = []
        meta: List[Dict[str, Any]] = []

        if self.archive is not None:
            record_by_id = {r.id: r for r in self.old_records}
            for brow in self.archive.basis:
                q = [0] * n
                for b in brow.branches:
                    q[idx[b]] += 1
                live = record_by_id.get(brow.record_id)
                label = live.label if live is not None else brow.label
                rows.append(q)
                rhs.append(brow.volume)
                meta.append({
                    "kind": "old",
                    "ref": brow.record_id,
                    "record_id": brow.record_id,
                    "source_type": "old_record",
                    "basis_seq": brow.seq,
                    "label": label,
                    "detail": "＋".join(brow.branches),
                    "amount": brow.volume,
                })

        for b in sorted(self.entries.keys()):
            e = self.entries[b]
            q = [0] * n
            q[idx[b]] = 1
            rows.append(q)
            rhs.append(e.value)
            meta.append({
                "kind": "checked",
                "ref": f"ENTRY-{b}",
                "record_id": None,
                "entry_branch": b,
                "source_type": "checked_entry",
                "label": f"查回·{b}",
                "detail": f"{b} 原账册次（已收实查）",
                "amount": e.value,
            })
        return rows, rhs, meta

    def _revalidate_locked(self) -> None:
        """对当前 整理依据+已录 等式集做一次非负整数一致性求解，更新缓存见证/问题。"""
        branches = self.branch_universe()
        idx = {b: i for i, b in enumerate(branches)}
        n = len(branches)
        equations: List[Tuple[List[int], int]] = []
        if self.archive is not None:
            for brow in self.archive.basis:
                q = [0] * n
                for b in brow.branches:
                    q[idx[b]] += 1
                equations.append((q, brow.volume))
        for b, e in self.entries.items():
            q = [0] * n
            q[idx[b]] = 1
            equations.append((q, e.value))
        if not equations:
            self.witness_map = {}
            self.equation_issue = None
            return
        ok, witness, reason = solver.find_nonnegative_integer_solution(equations, n)
        if ok and witness is not None:
            self.witness_map = {b: int(witness[i]) for i, b in enumerate(branches)}
            self.equation_issue = None
        else:
            self.witness_map = {}
            self.equation_issue = reason or "现有数据无法对应同一套非负整数分馆册次。"

    def import_csv(self, raw: bytes | str, filename: str = "") -> Dict[str, Any]:
        with self._lock:
            # 1) 解析（纯函数；格式错误在此抛出，状态尚未改动 → 导入被拒）
            records_in = parse_old_csv(raw)
            csv_order = self._csv_branch_order(records_in)

            # 2) 馆数合规：CSV 馆与现有分组并集 ≤ 14（不合规 → 400，状态不动）
            group_branches = {b for g in self.groups for b in g.branches}
            union_count = len(set(csv_order) | group_branches)
            if union_count > MAX_BRANCHES:
                raise StateError(
                    f"CSV 涉及 {len(csv_order)} 馆，与现有新年报组合并后共 "
                    f"{union_count} 馆，超过上限 {MAX_BRANCHES}"
                )

            # 3) 建原档对象（全量保留）并流式整理出核算依据（不触碰现态）
            records = [
                OldRecord(id=new_id("OLD"), label=r.label, branches=list(r.branches),
                          volume=r.volume)
                for r in records_in
            ]
            org_order = self._organization_order_locked(csv_order)
            archive = organize_archive(records, org_order)

            # 4) 提交换档：原档 + 依据一起换，旧回填清空
            note = self._build_import_note(len(records), len(csv_order), archive, filename)
            self._commit_archive_locked(records, archive, note)
            return self.snapshot()

    @staticmethod
    def _build_import_note(raw_count: int, branch_count: int,
                           archive: OrganizedArchive, filename: str) -> str:
        c = archive.counts
        parts = [
            f"已导入 {raw_count} 条原档、{branch_count} 个分馆"
            + (f"（来源 {filename}）" if filename else ""),
            f"整理出 {archive.basis_count} 条参算依据（≤ {branch_count} 馆）",
        ]
        if c.get("duplicate"):
            parts.append(f"{c['duplicate']} 条同值/重复抄件不重复参算")
        if c.get("related"):
            parts.append(f"{c['related']} 条不同名单相关记录已按有理关系核对一致")
        note = "；".join(parts) + "。"
        if archive.status == "conflict":
            note += (
                f"核对发现 {len(archive.conflicts)} 类冲突（涉及 "
                f"{c.get('conflict_records', 0)} 条原档）：旧档已全部载入并标注，"
                "已暂停由旧小计出算，请查阅冲突并按实查流程回填册次；此前录入已清空。"
            )
        else:
            note += "已清空此前录入的册次，请重新查回录入。"
        return note

    def load_sample(self) -> Dict[str, Any]:
        with self._lock:
            csv_text = SAMPLE_CSV_PATH.read_text(encoding="utf-8") if SAMPLE_CSV_PATH.exists() \
                else SAMPLE_CSV_FALLBACK
            records_in = parse_old_csv(csv_text)
            records = [
                OldRecord(id=f"OLD-S{i + 1:02d}", label=r.label, branches=list(r.branches),
                          volume=r.volume)
                for i, r in enumerate(records_in)
            ]
            # 样例同时替换分组与勾选；整理馆序以样例旧档为准（样例组名单均在其中）
            self.groups = [
                Group(id=f"GRP-S{i + 1:02d}", name=g["name"], branches=list(g["branches"]))
                for i, g in enumerate(SAMPLE_GROUPS)
            ]
            self.checkable = list(SAMPLE_CHECKABLE)
            csv_order = self._csv_branch_order(records_in)
            org_order = self._organization_order_locked(csv_order)
            archive = organize_archive(records, org_order)
            note = (
                f"已载入“补查样例”：{len(records)} 条原档、{len(csv_order)} 馆；"
                f"整理出 {archive.basis_count} 条参算依据（系数秩 5，"
                f"OLD-06 为一致相关抄件）、8 个新年报组；"
                "请勾选/确认可查账分馆并执行补查录入。"
            )
            self._commit_archive_locked(records, archive, note)
            return self.snapshot()

    def upsert_group(self, name: str, branches: List[str], gid: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            name = (name or "").strip()
            if not name:
                raise StateError("新年报组名称不能为空")
            clean: List[str] = []
            seen = set()
            for b in branches or []:
                b = (b or "").strip()
                if b and b not in seen:
                    seen.add(b)
                    clean.append(b)
            if not clean:
                raise StateError("每个新年报组至少要填写一个分馆")
            if gid:
                g = next((x for x in self.groups if x.id == gid), None)
                if g is None:
                    raise StateError("要修改的年报组不存在")
                old_set = set(g.branches)
                g.name = name
                g.branches = clean
            else:
                g = Group(id=new_id("GRP"), name=name, branches=clean)
                self.groups.append(g)
            self._check_capacity()
            return self.snapshot()

    def delete_group(self, gid: str) -> Dict[str, Any]:
        with self._lock:
            before = len(self.groups)
            self.groups = [g for g in self.groups if g.id != gid]
            if len(self.groups) == before:
                raise StateError("要删除的年报组不存在")
            return self.snapshot()

    def set_checkable(self, names: List[str]) -> Dict[str, Any]:
        with self._lock:
            universe = set(self.branch_universe())
            clean: List[str] = []
            seen = set()
            for n in names or []:
                n = (n or "").strip()
                if not n:
                    continue
                if n not in universe:
                    raise StateError(f"分馆 {n!r} 不在当前旧档/名单中，不能标记为可查账")
                if n not in seen:
                    seen.add(n)
                    clean.append(n)
            self.checkable = clean
            # 取消勾选的馆若已有录入，保留录入还是清除？录入代表已查回的真实数；
            # 勾选只表示“还能查账”。已收下的数据继续参与计算，但不允许再录新值。
            return self.snapshot()

    def enter_value(self, branch: str, value: Any) -> Dict[str, Any]:
        """录入一个查回册次；必须通过同一套非负整数一致性校验。

        校验直接使用整理好的依据等式（≤ n 条旧小计）+ 既有录入；
        校验失败时不修改任何状态（退回本次录入），返回带诊断的异常。
        """
        with self._lock:
            branch = (branch or "").strip()
            if not branch:
                raise StateError("缺少分馆名称")
            universe = self.branch_universe()
            if branch not in universe:
                raise StateError(f"分馆 {branch!r} 不在当前名单中")
            if branch not in self.checkable:
                raise StateError(
                    f"分馆「{branch}」尚未勾选为“能查账”，请先在第 3 步勾选后再录入"
                )
            try:
                if isinstance(value, bool):
                    raise ValueError
                if isinstance(value, int):
                    v = value
                else:
                    s = str(value).strip().replace(",", "").replace("，", "")
                    if not s.isdigit():
                        raise ValueError
                    v = int(s)
            except (ValueError, TypeError):
                raise StateError(f"册次必须是非负整数，收到：{value!r}")
            if v < 0:
                raise StateError("册次不能为负数")

            # 快路径：已缓存的见证解本就满足“该馆册次=v”，则新单位等式直接成立
            if branch not in self.entries and self.witness_map.get(branch) == v \
                    and not self.equation_issue:
                self.entries[branch] = Entry(branch=branch, value=v)
                return self.snapshot()

            # 构造校验用等式：整理依据 + 既有录入（同馆旧值被本次替换）+ 本次录入
            branches = self.branch_universe()
            idx = {b: i for i, b in enumerate(branches)}
            n = len(branches)
            equations: List[Tuple[List[int], int]] = []
            if self.archive is not None:
                for brow in self.archive.basis:
                    q = [0] * n
                    for b in brow.branches:
                        q[idx[b]] += 1
                    equations.append((q, brow.volume))
            for b, e in self.entries.items():
                if b == branch:
                    continue  # 同馆已有录入时，以本次新值为准
                q = [0] * n
                q[idx[b]] = 1
                equations.append((q, e.value))
            q_new = [0] * n
            q_new[idx[branch]] = 1
            equations.append((q_new, v))

            rational_ok = solver.rational_consistent(
                [c for c, _b in equations], [b for _c, b in equations]
            )
            ok, witness, reason = solver.find_nonnegative_integer_solution(
                equations, n
            )
            if not rational_ok:
                raise EntryRejected(
                    "录入被退回：整理依据与该实查数在有理数层面就互相矛盾，"
                    "不可能来自同一套分馆册次。请核对 CSV 旧档或录入数字。"
                )
            if not ok:
                raise EntryRejected(
                    f"录入被退回：{reason}。"
                    "整理依据与实查数无法同时来自同一套非负整数的分馆册次，本次录入未收下。"
                )
            self.entries[branch] = Entry(branch=branch, value=v)
            if witness is not None:
                self.witness_map = {b: int(witness[i]) for i, b in enumerate(branches)}
            self.equation_issue = None
            return self.snapshot()

    def remove_entry(self, branch: str) -> Dict[str, Any]:
        with self._lock:
            branch = (branch or "").strip()
            if branch not in self.entries:
                raise StateError("该分馆没有已收下的录入")
            del self.entries[branch]
            # 撤销一条单位等式后，既有见证仍满足更少的约束，无需重算
            return self.snapshot()

    # ------------------------------------------------------------------ 分析
    def _entry_term(self, branch: str, value: int) -> Dict[str, Any]:
        return {
            "coefficient": "1",
            "coefficient_num": 1,
            "coefficient_den": 1,
            "label": f"查回·{branch}",
            "kind": "checked",
            "source_type": "checked_entry",
            "record_id": None,
            "entry_branch": branch,
            "ref": f"ENTRY-{branch}",
            "detail": f"{branch} 原账册次（已收实查）",
            "amount": value,
            "product": str(value),
        }

    def analyze(self) -> Dict[str, Any]:
        with self._lock:
            branches = self.branch_universe()
            n = len(branches)
            idx = {b: i for i, b in enumerate(branches)}

            # 正式等式：整理依据（≤ n 条旧小计原记录）+ 已收实查单位等式
            eq_rows, eq_rhs, eq_meta = self._compact_equation_sources_locked(branches, idx)

            archive_conflict = self.archive is not None and self.archive.status == "conflict"
            conflicts = self.archive.public_conflicts() if self.archive else []

            issues: List[Dict[str, str]] = []
            if archive_conflict:
                for cf in conflicts:
                    issues.append({
                        "level": "error",
                        "code": cf.get("code", "archive_conflict"),
                        "message": cf["message"],
                    })
            elif self.equation_issue:
                issues.append({
                    "level": "error", "code": "integer_infeasible",
                    "message": self.equation_issue,
                })

            # 新组目标向量
            group_targets: List[List[int]] = []
            for g in self.groups:
                q = [0] * n
                for b in g.branches:
                    q[idx[b]] += 1
                group_targets.append(q)

            computable_flags = (
                solver.groups_currently_computable(eq_rows, group_targets)
                if eq_rows and self.groups else [False] * len(self.groups)
            )

            entered_map = {b: e.value for b, e in self.entries.items()}
            group_results: List[Dict[str, Any]] = []
            for g, q, comp in zip(self.groups, group_targets, computable_flags):
                item: Dict[str, Any] = {
                    "id": g.id, "name": g.name, "branches": list(g.branches),
                    "computable": bool(comp), "value": None,
                    "value_fraction": None, "terms": [], "formula_text": "",
                    "paused": False, "mode": "linear", "missing_branches": [],
                }

                if archive_conflict:
                    # 冲突旧档：暂停由旧小计出算，退回实查。
                    # 若该组名单的每个馆都已有已收实查，则可直接用实查数求和给出。
                    missing = [b for b in g.branches if b not in entered_map]
                    if not missing:
                        terms = [self._entry_term(b, entered_map[b]) for b in g.branches]
                        total = Fraction(sum(entered_map[b] for b in g.branches))
                        item.update({
                            "computable": True,
                            "value": int(total),
                            "value_fraction": _frac_text(total),
                            "terms": terms,
                            "formula_text": _formula_text(terms, total),
                            "paused": False,
                            "mode": "direct_check",
                        })
                    else:
                        item.update({
                            "computable": False,
                            "paused": True,
                            "mode": "conflict_paused",
                            "missing_branches": missing,
                            "pause_reason": (
                                f"旧档存在 {len(conflicts)} 类核对冲突，按规暂停旧档推导；"
                                f"请实查回填：{'、'.join(missing)}"
                            ),
                        })
                    group_results.append(item)
                    continue

                if comp and not any(i["code"] in ("rational_conflict", "integer_infeasible")
                                    for i in issues):
                    coeff = solver.express_as_combination(eq_rows, q)
                    if coeff is not None:
                        total = Fraction(0)
                        terms: List[Dict[str, Any]] = []
                        for e, c in enumerate(coeff):
                            if c == 0:
                                continue
                            amount = Fraction(eq_rhs[e])
                            product = c * amount
                            total += product
                            m = eq_meta[e]
                            terms.append({
                                "coefficient": _frac_text(c),
                                "coefficient_num": c.numerator,
                                "coefficient_den": c.denominator,
                                "label": m["label"],
                                "kind": m["kind"],
                                "source_type": m.get("source_type", m["kind"]),
                                "record_id": m.get("record_id"),
                                "entry_branch": m.get("entry_branch"),
                                "ref": m["ref"],
                                "basis_seq": m.get("basis_seq"),
                                "detail": m["detail"],
                                "amount": eq_rhs[e],
                                "product": _frac_text(product),
                            })
                        item["terms"] = terms
                        item["value_fraction"] = _frac_text(total)
                        item["value"] = total.numerator // total.denominator \
                            if total.denominator == 1 else None
                        item["formula_text"] = _formula_text(terms, total)
                group_results.append(item)

            # 补查名单：在“勾选可查账且尚未录入”的馆中求最小子集
            entered = set(self.entries.keys())
            checkable_set = set(self.checkable)
            avail_candidates = [
                i for i, b in enumerate(branches)
                if b in checkable_set and b not in entered
            ]
            all_candidates = [i for i, b in enumerate(branches) if b not in entered]

            plan_avail_idx: Optional[List[int]] = None
            plan_ideal_idx: Optional[List[int]] = None
            if self.groups:
                plan_avail_idx = solver.minimum_check_subset(
                    eq_rows, group_targets, avail_candidates, n
                )
                plan_ideal_idx = solver.minimum_check_subset(
                    eq_rows, group_targets, all_candidates, n
                )

            plan_avail = None
            if plan_avail_idx is not None:
                plan_avail = {
                    "branches": [branches[i] for i in plan_avail_idx],
                    "size": len(plan_avail_idx),
                    "feasible": True,
                }
            else:
                plan_avail = {"branches": [], "size": None, "feasible": False}

            plan_ideal = None
            if plan_ideal_idx is not None:
                plan_ideal = {
                    "branches": [branches[i] for i in plan_ideal_idx],
                    "size": len(plan_ideal_idx),
                }

            unsupported_groups = [
                {"id": g.id, "name": g.name, "branches": list(g.branches)}
                for g, comp in zip(self.groups, computable_flags) if not comp
            ]

            # 若勾选集合不足以覆盖，指出理想方案中未被勾选的馆
            missing_checkable: List[str] = []
            if plan_avail_idx is None and plan_ideal_idx is not None:
                ticked = set(self.checkable)
                missing_checkable = [b for b in plan_ideal["branches"] if b not in ticked]

            raw_count = len(self.old_records)
            basis_count = len(self.archive.basis) if self.archive else 0
            org_public = self.archive.to_public() if self.archive else {
                "status": "empty", "raw_count": 0, "basis_count": 0,
                "participating_count": 0, "max_basis_rows": n, "counts": {},
                "basis": [], "conflicts": [], "subtotals_paused": False,
            }

            pause_message = None
            if archive_conflict:
                pause_message = (
                    f"旧档核对发现 {len(conflicts)} 类冲突（已在原档表逐条标注）；"
                    "系统暂停由旧小计推导新组小计，改为按第 3、5 步实查回填："
                    "组名单馆次全部查回后即给出实查合计，补查名单与回填校验仍基于整理依据。"
                )

            return {
                "branches": branches,
                "max_branches": MAX_BRANCHES,
                "branch_count": n,
                # 原档条数（全部抄件，逐条可查）与参算条数（整理依据，≤ 馆数）
                "raw_record_count": raw_count,
                "original_record_count": raw_count,
                "record_count": raw_count,
                "basis_count": basis_count,
                "participating_count": basis_count,
                "computation_record_count": basis_count,
                "basis": org_public["basis"],
                "basis_rows": org_public["basis"],
                "counts": org_public["counts"],
                "organization": org_public,
                "archive": org_public,
                "conflicts": conflicts,
                "old_records": [
                    {
                        "id": r.id, "label": r.label, "branches": list(r.branches),
                        "volume": r.volume, "status": r.status,
                        "conflict_codes": list(r.conflict_codes),
                        "conflict": r.has_conflict,
                    }
                    for r in self.old_records
                ],
                "groups": group_results,
                "checkable": list(self.checkable),
                "entries": [
                    {"branch": b, "value": e.value,
                     "accepted_at": int(e.accepted_at * 1000)}
                    for b, e in sorted(self.entries.items())
                ],
                "issues": issues,
                "import_note": self.import_note,
                "archive_status": org_public["status"],
                "subtotals_paused": archive_conflict,
                "analysis": {
                    "computable_count": sum(1 for g in group_results if g["computable"]
                                            and g["value"] is not None),
                    "total_group_count": len(group_results),
                    "unsupported_groups": unsupported_groups,
                    "plan_available": plan_avail,
                    "plan_ideal": plan_ideal,
                    "missing_checkable": missing_checkable,
                    "subtotals_paused": archive_conflict,
                    "paused": archive_conflict,
                    "conflicts": conflicts,
                    "pause_message": pause_message,
                    "old_basis_row_limit": n,
                    "old_basis_rows_used": basis_count,
                },
            }

    def snapshot(self) -> Dict[str, Any]:
        return self.analyze()


def _frac_text(f: Fraction) -> str:
    if f.denominator == 1:
        return str(f.numerator)
    return f"{f.numerator}/{f.denominator}"


def _formula_text(terms: List[Dict[str, Any]], total: Fraction) -> str:
    if not terms:
        return "0"
    signed = []
    for t in terms:
        c = Fraction(t["coefficient_num"], t["coefficient_den"])
        sign = "−" if c < 0 else "＋"
        abs_c = _frac_text(abs(c))
        if abs_c == "1":
            body = f"{t['label']} 小计 {t['amount']}"
        else:
            body = f"有理数倍数 {abs_c} × {t['label']} 小计 {t['amount']}"
        signed.append(f"{sign} {body}")
    text = " ".join(signed).lstrip("＋ ").strip()
    return f"{text} ＝ {_frac_text(total)}"
