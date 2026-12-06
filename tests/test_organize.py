"""整理层 app.organize 的精确测试：抄件去重、依据条数上界、冲突识别。"""
import random
import time
import unittest

from app.organize import (
    CODE_DUP_MISMATCH,
    CODE_FEASIBILITY,
    CODE_RELATION_MISMATCH,
    organize_archive,
)
from app.solver import find_nonnegative_integer_solution
from app.store import OldRecord


def rec(rid, label, volume, branches):
    return OldRecord(id=rid, label=label, volume=volume, branches=list(branches))


SAMPLE_ROWS = [
    ("OLD-01", 580, ["东区分馆", "西区分馆"]),
    ("OLD-02", 590, ["南区分馆", "北区分馆"]),
    ("OLD-03", 800, ["中心分馆", "少儿馆"]),
    ("OLD-04", 390, ["开发区馆", "城郊馆"]),
    ("OLD-05", 1230, ["东区分馆", "南区分馆", "中心分馆"]),
    ("OLD-06", 740, ["西区分馆", "北区分馆", "少儿馆"]),
]
SAMPLE_ORDER = ["东区分馆", "西区分馆", "南区分馆", "北区分馆",
                "中心分馆", "少儿馆", "开发区馆", "城郊馆"]


class TestOrganizeSample(unittest.TestCase):
    def setUp(self):
        self.records = [rec(f"ID-{lab}", lab, v, br) for lab, v, br in SAMPLE_ROWS]
        self.org = organize_archive(self.records, SAMPLE_ORDER)

    def test_basis_is_max_independent_subset_at_most_branch_count(self):
        self.assertEqual(self.org.status, "ready")
        self.assertEqual(len(self.org.basis), 5)  # 6 行系数秩为 5
        self.assertLessEqual(len(self.org.basis), len(SAMPLE_ORDER))
        # 每条依据都指向一条真实原记录
        record_ids = {r.id for r in self.records}
        for row in self.org.basis:
            self.assertIn(row.record_id, record_ids)
            self.assertEqual(row.volume, next(r.volume for r in self.records if r.id == row.record_id))

    def test_relation_record_marked_related_consistent(self):
        # OLD-06 = OLD-01 + OLD-02 + OLD-03 - OLD-05，右端 740 恰好一致
        self.assertEqual(self.org.status_by_record["ID-OLD-06"], "related")
        self.assertEqual(self.org.status_by_record["ID-OLD-01"], "adopted")
        self.assertEqual(self.org.counts["related"], 1)
        self.assertEqual(self.org.counts["adopted"], 5)
        self.assertEqual(self.org.conflicts, [])

    def test_basis_equations_usable_for_solver(self):
        eqs = self.org.basis_equations()
        self.assertEqual(len(eqs), 5)
        # 依据欠定（秩 5/8），求解器返回任意非负整数见证即可
        ok, witness, _ = find_nonnegative_integer_solution(eqs, 8)
        self.assertTrue(ok)
        self.assertIsNotNone(witness)
        self.assertTrue(all(v >= 0 for v in witness))
        for c, b in eqs:
            self.assertEqual(sum(c[i] * witness[i] for i in range(8)), b)
        # 样例底牌真解当然满足全部依据（整理没有改变等式含义）
        true_x = {"东区分馆": 320, "西区分馆": 260, "南区分馆": 410, "北区分馆": 180,
                  "中心分馆": 500, "少儿馆": 300, "开发区馆": 240, "城郊馆": 150}
        tx = [true_x[b] for b in SAMPLE_ORDER]
        for c, b in eqs:
            self.assertEqual(sum(c[i] * tx[i] for i in range(8)), b)


class TestDuplicateFloodBounded(unittest.TestCase):
    def _flood(self, copies_per_unique):
        records = []
        rid = 0
        for k in range(copies_per_unique):
            for lab, v, br in SAMPLE_ROWS:
                rid += 1
                records.append(rec(f"COPY-{rid}", f"{lab}-抄件{k}", v, br))
        return records

    def test_many_same_value_copies_collapse_to_basis(self):
        records = self._flood(500)  # 3000 条原档
        org = organize_archive(records, SAMPLE_ORDER)
        self.assertEqual(org.raw_count, 3000)
        self.assertEqual(len(org.basis), 5)  # 不随抄件数增长
        self.assertLessEqual(len(org.basis), 8)
        self.assertEqual(org.counts["duplicate"], 2994)  # 6 个首次 + 2994 重复
        self.assertEqual(org.counts["distinct_rosters"], 6)
        self.assertEqual(org.status, "ready")

    def test_computation_structures_bounded_independent_of_copy_count(self):
        small = organize_archive(self._flood(10), SAMPLE_ORDER)
        big = organize_archive(self._flood(4000), SAMPLE_ORDER)  # 24000 条
        self.assertEqual(len(small.basis), len(big.basis))
        self.assertEqual(big.counts["distinct_rosters"], small.counts["distinct_rosters"])
        self.assertLessEqual(len(big.basis), len(SAMPLE_ORDER))
        # 整理耗时在本环境应保持在秒级以内（主要是解析外的整理与一次 CBC）
        t0 = time.perf_counter()
        organize_archive(self._flood(2000), SAMPLE_ORDER)  # 12000 条
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 5.0, f"整理 12000 抄件耗时过长：{elapsed:.2f}s")

    def test_conflicting_copy_flood_aggregates_one_conflict(self):
        records = [rec("R1", "R1", 100, ["甲馆", "乙馆"])]
        for k in range(3000):
            records.append(rec(f"BAD-{k}", f"坏抄件{k}", 200, ["甲馆", "乙馆"]))
        org = organize_archive(records, ["甲馆", "乙馆"])
        self.assertEqual(org.status, "conflict")
        self.assertEqual(len(org.conflicts), 1)
        c = org.conflicts[0]
        self.assertEqual(c["code"], CODE_DUP_MISMATCH)
        self.assertEqual(c["record_count"], 3001)  # 代表记录 + 3000 冲突抄件
        self.assertLessEqual(len(c["record_ids"]), 8)
        self.assertIn("R1", c["record_ids"])


class TestConflictDetection(unittest.TestCase):
    def test_same_roster_different_values(self):
        records = [
            rec("R1", "R1", 100, ["甲馆", "乙馆"]),
            rec("R2", "R2", 200, ["甲馆", "乙馆"]),
            rec("R3", "R3", 100, ["甲馆", "乙馆"]),  # R1 的同值抄件
        ]
        org = organize_archive(records, ["甲馆", "乙馆"])
        self.assertEqual(org.status, "conflict")
        codes = {c["code"] for c in org.conflicts}
        self.assertIn(CODE_DUP_MISMATCH, codes)
        self.assertEqual(org.status_by_record["R3"], "duplicate")
        self.assertTrue(org.codes_by_record["R2"])
        self.assertIn(CODE_DUP_MISMATCH, org.codes_by_record["R1"])

    def test_different_rosters_relation_contradiction(self):
        # B3 的名单 = B1 ∪ B2，线性上 B3 小计应 = 10 + 20 = 30，却报 99
        records = [
            rec("B1", "B1", 10, ["甲馆", "乙馆"]),
            rec("B2", "B2", 20, ["丙馆", "丁馆"]),
            rec("B3", "B3", 99, ["甲馆", "乙馆", "丙馆", "丁馆"]),
        ]
        order = ["甲馆", "乙馆", "丙馆", "丁馆"]
        org = organize_archive(records, order)
        self.assertEqual(org.status, "conflict")
        rel = [c for c in org.conflicts if c["code"] == CODE_RELATION_MISMATCH]
        self.assertEqual(len(rel), 1)
        self.assertEqual(rel[0]["record_ids"], ["B3"])
        self.assertEqual(set(rel[0]["basis_record_ids"]), {"B1", "B2"})
        self.assertEqual(rel[0]["expected_volume_fraction"], "30")

    def test_negative_forcing_different_rosters(self):
        # 甲=100；甲+乙=50 ⇒ 乙=-50：有理数相容但非负整数不可行
        records = [
            rec("C1", "C1", 100, ["甲馆"]),
            rec("C2", "C2", 50, ["甲馆", "乙馆"]),
        ]
        org = organize_archive(records, ["甲馆", "乙馆"])
        self.assertEqual(org.status, "conflict")
        self.assertTrue(any(c["code"] == CODE_FEASIBILITY for c in org.conflicts))

    def test_triangle_half_rhs_integer_conflict(self):
        records = [
            rec("T1", "T1", 1, ["甲馆", "乙馆"]),
            rec("T2", "T2", 1, ["乙馆", "丙馆"]),
            rec("T3", "T3", 1, ["甲馆", "丙馆"]),
        ]
        org = organize_archive(records, ["甲馆", "乙馆", "丙馆"])
        self.assertEqual(len(org.basis), 3)  # 系数行满秩，三条都是实际依据
        self.assertEqual(org.status, "conflict")
        self.assertTrue(any(c["code"] == CODE_FEASIBILITY for c in org.conflicts))

    def test_generated_feasible_flood_is_clean(self):
        rng = random.Random(20261206)
        order = [f"馆{i}" for i in range(10)]
        x = [rng.randint(0, 500) for _ in range(10)]
        records = []
        for k in range(120):
            members = [order[i] for i in rng.sample(range(10), rng.randint(1, 5))]
            records.append(rec(f"G{k}", f"G{k}", sum(x[order.index(b)] for b in members), members))
        # 再撒一批同值抄件
        base = records[:6]
        for k in range(2000):
            src = base[k % len(base)]
            records.append(OldRecord(id=f"CP{k}", label=f"CP{k}", volume=src.volume,
                                    branches=list(src.branches)))
        org = organize_archive(records, order)
        self.assertEqual(org.status, "ready", org.conflicts)
        self.assertLessEqual(len(org.basis), 10)
        self.assertEqual(org.counts["raw"], 2120)


if __name__ == "__main__":
    unittest.main(verbosity=2)
