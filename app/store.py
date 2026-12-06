"""服务端状态、业务动作与分析编排（单进程、内存态、线程安全）。"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import solver
from .csvio import CSVImportError, parse_old_csv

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
    id: str
    label: str
    branches: List[str]
    volume: int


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
        # 当前等式集（旧档+已录）的已验证非负整数见证解（馆名->册次）。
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

    # ------------------------------------------------------------------ 动作
    def reset(self) -> None:
        with self._lock:
            self.old_records = []
            self.groups = []
            self.checkable = []
            self.entries = {}
            self.import_note = None
            self.witness_map = {}
            self.equation_issue = None

    def _revalidate_locked(self) -> None:
        """对当前 旧档+已录 等式集做一次非负整数一致性求解，更新缓存见证/问题。"""
        branches = self.branch_universe()
        idx = {b: i for i, b in enumerate(branches)}
        n = len(branches)
        equations: List[tuple] = []
        for rec in self.old_records:
            q = [0] * n
            for b in rec.branches:
                q[idx[b]] += 1
            equations.append((q, rec.volume))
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
            records = parse_old_csv(raw)
            new_branches = []
            seen = set()
            for r in records:
                for b in r.branches:
                    if b not in seen:
                        seen.add(b)
                        new_branches.append(b)
            # 容量按“新旧档 + 现有分组”的并集估算
            group_branches = {b for g in self.groups for b in g.branches}
            union_count = len(set(new_branches) | group_branches)
            if union_count > MAX_BRANCHES:
                raise StateError(
                    f"CSV 涉及 {len(new_branches)} 馆，与现有新年报组合并后共 "
                    f"{union_count} 馆，超过上限 {MAX_BRANCHES}"
                )
            self.old_records = [
                OldRecord(id=new_id("OLD"), label=r.label, branches=list(r.branches),
                          volume=r.volume)
                for r in records
            ]
            # 旧档替换后，此前按旧档校验收下的录入不再可信，清空并提示
            self.entries = {}
            self.import_note = (
                f"已导入 {len(records)} 条旧小计、{len(new_branches)} 个分馆"
                + (f"（来源 {filename}）" if filename else "")
                + "；已清空此前录入的册次，请重新查回录入。"
            )
            self._revalidate_locked()
            return self.snapshot()

    def load_sample(self) -> Dict[str, Any]:
        with self._lock:
            csv_text = SAMPLE_CSV_PATH.read_text(encoding="utf-8") if SAMPLE_CSV_PATH.exists() \
                else SAMPLE_CSV_FALLBACK
            records = parse_old_csv(csv_text)
            self.old_records = [
                OldRecord(id=f"OLD-S{i+1:02d}", label=r.label, branches=list(r.branches),
                          volume=r.volume)
                for i, r in enumerate(records)
            ]
            self.groups = [
                Group(id=f"GRP-S{i+1:02d}", name=g["name"], branches=list(g["branches"]))
                for i, g in enumerate(SAMPLE_GROUPS)
            ]
            self.checkable = list(SAMPLE_CHECKABLE)
            self.entries = {}
            self.import_note = "已载入“补查样例”：8 馆、6 条旧小计、8 个新年报组；请勾选/确认可查账分馆并执行补查录入。"
            self._revalidate_locked()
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
        """录入一个查回册次；必须通过同一套非负整数分馆册次的一致性校验。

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

            # 构造校验用等式：旧小计 + 既有录入（同馆旧值被本次替换）+ 本次录入
            branches = self.branch_universe()
            idx = {b: i for i, b in enumerate(branches)}
            n = len(branches)
            equations: List[tuple] = []
            for rec in self.old_records:
                q = [0] * n
                for b in rec.branches:
                    q[idx[b]] += 1
                equations.append((q, rec.volume))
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
                    "录入被退回：旧小计与该实查数在有理数层面就互相矛盾，"
                    "不可能来自同一套分馆册次。请核对 CSV 旧档或录入数字。"
                )
            if not ok:
                raise EntryRejected(
                    f"录入被退回：{reason}。"
                    "旧小计与实查数无法同时来自同一套非负整数的分馆册次，本次录入未收下。"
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
    def analyze(self) -> Dict[str, Any]:
        with self._lock:
            branches = self.branch_universe()
            n = len(branches)
            idx = {b: i for i, b in enumerate(branches)}

            # 正式等式（不含候选）
            eq_rows: List[List[int]] = []
            eq_rhs: List[int] = []
            eq_meta: List[Dict[str, Any]] = []
            for rec in self.old_records:
                q = [0] * n
                for b in rec.branches:
                    q[idx[b]] += 1
                eq_rows.append(q)
                eq_rhs.append(rec.volume)
                eq_meta.append({
                    "kind": "old", "ref": rec.id, "label": rec.label,
                    "detail": "＋".join(rec.branches), "amount": rec.volume,
                })
            for b in sorted(self.entries.keys()):
                e = self.entries[b]
                q = [0] * n
                q[idx[b]] = 1
                eq_rows.append(q)
                eq_rhs.append(e.value)
                eq_meta.append({
                    "kind": "checked", "ref": f"ENTRY-{b}", "label": f"查回·{b}",
                    "detail": f"{b} 原账册次", "amount": e.value,
                })

            issues: List[Dict[str, str]] = []
            if self.equation_issue:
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

            group_results: List[Dict[str, Any]] = []
            for g, q, comp in zip(self.groups, group_targets, computable_flags):
                item: Dict[str, Any] = {
                    "id": g.id, "name": g.name, "branches": list(g.branches),
                    "computable": bool(comp), "value": None,
                    "value_fraction": None, "terms": [], "formula_text": "",
                }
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
                            terms.append({
                                "coefficient": _frac_text(c),
                                "coefficient_num": c.numerator,
                                "coefficient_den": c.denominator,
                                "label": eq_meta[e]["label"],
                                "kind": eq_meta[e]["kind"],
                                "detail": eq_meta[e]["detail"],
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

            return {
                "branches": branches,
                "max_branches": MAX_BRANCHES,
                "branch_count": n,
                "old_records": [
                    {"id": r.id, "label": r.label, "branches": list(r.branches),
                     "volume": r.volume}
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
                "analysis": {
                    "computable_count": sum(1 for g in group_results if g["computable"]
                                            and g["value"] is not None),
                    "total_group_count": len(group_results),
                    "unsupported_groups": unsupported_groups,
                    "plan_available": plan_avail,
                    "plan_ideal": plan_ideal,
                    "missing_checkable": missing_checkable,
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
