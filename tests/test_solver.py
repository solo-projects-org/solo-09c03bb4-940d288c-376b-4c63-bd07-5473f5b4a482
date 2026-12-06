"""solver.py 的精确数学测试。"""
import unittest
from fractions import Fraction

from app.solver import (
    express_as_combination,
    find_nonnegative_integer_solution,
    minimum_check_subset,
    rational_consistent,
    groups_currently_computable,
    _cp_exact,
    _cp_greedy,
    _static_upper,
    _rref_parameter_solve,
    _ilp_feasible,
)


class TestLinearCombo(unittest.TestCase):
    def test_fractional_coefficients_triangle(self):
        # A+B=10, B+C=10, A+C=10 => A=C? 目标 e_A = (r1 + r3 - r2) / 2
        rows = [[1, 1, 0], [0, 1, 1], [1, 0, 1]]
        coeff = express_as_combination(rows, [1, 0, 0])
        self.assertIsNotNone(coeff)
        self.assertEqual(coeff[0], Fraction(1, 2))
        self.assertEqual(coeff[1], Fraction(-1, 2))
        self.assertEqual(coeff[2], Fraction(1, 2))
        # 用右端 10 计算 A 的小计 = 5
        rhs = [10, 10, 10]
        value = sum(coeff[e] * rhs[e] for e in range(3))
        self.assertEqual(value, 5)

    def test_target_outside_span(self):
        rows = [[1, 1, 0]]  # 只知道 A+B
        self.assertIsNone(express_as_combination(rows, [1, 0]))

    def test_rational_conflict(self):
        self.assertFalse(rational_consistent([[1, 1], [1, 1]], [1, 2]))
        self.assertTrue(rational_consistent([[1, 1], [1, 0]], [5, 3]))

    def test_groups_currently_computable_flags(self):
        rows = [[1, 1, 0], [0, 1, 1]]
        flags = groups_currently_computable(rows, [[1, 1, 0], [1, 0, 0], [0, 0, 1]])
        self.assertEqual(flags, [True, False, False])


class TestIntegerFeasibility(unittest.TestCase):
    def test_triangle_half_rhs_has_no_integer_solution(self):
        eqs = [
            (([1, 1, 0], 1)),
            (([0, 1, 1], 1)),
            (([1, 0, 1], 1)),
        ]
        ok, witness, reason = find_nonnegative_integer_solution(eqs, 3)
        self.assertFalse(ok)
        self.assertIsNone(witness)
        self.assertTrue(reason)

    def test_triangle_tens_has_integer_witness(self):
        eqs = [
            (([1, 1, 0], 10)),
            (([0, 1, 1], 10)),
            (([1, 0, 1], 10)),
        ]
        ok, witness, _ = find_nonnegative_integer_solution(eqs, 3)
        self.assertTrue(ok, "应存在非负整数解")
        self.assertEqual(witness, [5, 5, 5])

    def test_chain_with_unit_equation(self):
        eqs = [
            (([1, 1, 0], 10)),  # A+B=10
            (([0, 1, 1], 7)),   # B+C=7
            (([0, 0, 1], 3)),   # C=3
        ]
        ok, witness, _ = find_nonnegative_integer_solution(eqs, 3)
        self.assertTrue(ok)
        self.assertEqual(witness, [6, 4, 3])

    def test_conflicting_unit_values(self):
        eqs = [(([1, 1], 10)), (([1, 0], 999)), (([0, 1], 1))]
        ok, _w, _r = find_nonnegative_integer_solution(eqs, 2)
        self.assertFalse(ok)

    def test_loose_single_sum_finds_witness_fast(self):
        # 6 馆共享一条 100000 的和式；存在显然解，求解器应快速找到
        eqs = [(([1, 1, 1, 1, 1, 1], 100000))]
        ok, witness, _ = find_nonnegative_integer_solution(eqs, 6)
        self.assertTrue(ok)
        self.assertEqual(sum(witness), 100000)
        self.assertTrue(all(v >= 0 for v in witness))

    def test_negative_rhs_rejected(self):
        ok, _, reason = find_nonnegative_integer_solution([(([1, 0], -1))], 2)
        self.assertFalse(ok)
        self.assertIn("负", reason)


class TestMinimumPlan(unittest.TestCase):
    SAMPLE_ROWS = [
        [1, 1, 0, 0, 0, 0, 0, 0],  # OLD-01 东+西
        [0, 0, 1, 1, 0, 0, 0, 0],  # OLD-02 南+北
        [0, 0, 0, 0, 1, 1, 0, 0],  # OLD-03 中心+少儿
        [0, 0, 0, 0, 0, 0, 1, 1],  # OLD-04 开发+城郊
        [1, 0, 1, 0, 1, 0, 0, 0],  # OLD-05 东+南+中心
        [0, 1, 0, 1, 0, 1, 0, 0],  # OLD-06 西+北+少儿
    ]
    GROUPS = [
        [1, 1, 0, 0, 0, 0, 0, 0],
        [0, 0, 0, 0, 0, 0, 1, 1],
        [1, 0, 1, 0, 1, 0, 0, 0],
        [0, 1, 0, 1, 0, 1, 0, 0],
        [1, 1, 1, 0, 1, 0, 0, 0],   # 中心城区总组 C+D+X+N
        [0, 1, 0, 1, 0, 0, 0, 1],   # 城北生活组 B+X+J
        [0, 0, 0, 0, 0, 1, 0, 0],   # 少儿专架
        [0, 0, 0, 0, 0, 0, 1, 0],   # 开发区专馆
    ]

    def test_sample_available_plan_is_three(self):
        # 勾选：东(0) 北(3) 开发(6) 少儿(5)；字典序第一个最小解为 东+北+开发
        plan = minimum_check_subset(self.SAMPLE_ROWS, self.GROUPS, [0, 3, 5, 6], 8)
        self.assertEqual(plan, [0, 3, 6])

    def test_sample_ideal_plan(self):
        plan = minimum_check_subset(self.SAMPLE_ROWS, self.GROUPS, list(range(8)), 8)
        self.assertEqual(plan, [0, 2, 6])  # 东 + 南 + 开发

    def test_empty_plan_when_all_covered(self):
        rows = self.SAMPLE_ROWS + self.GROUPS  # 组向量本身都成为已知行
        plan = minimum_check_subset(rows, self.GROUPS, list(range(8)), 8)
        self.assertEqual(plan, [])

    def test_no_candidate_blocks(self):
        # 没有任何可查馆，而组未被覆盖 -> None
        plan = minimum_check_subset(self.SAMPLE_ROWS, self.GROUPS[4:5], [], 8)
        self.assertIsNone(plan)


class TestStdlibFallbackEngines(unittest.TestCase):
    """不依赖 PuLP 的纯标准库引擎也必须给出正确结论（Docker 外/求解器缺失时使用）。"""

    def test_cp_exact_chain_and_loose_sum(self):
        eqs = [([1, 1, 0], 10), ([0, 1, 1], 7), ([0, 0, 1], 3)]
        upper = _static_upper(eqs, 3)
        w = _cp_exact(eqs, 3, upper)
        self.assertEqual(w, [6, 4, 3])

        loose = [([1, 1, 1, 1, 1, 1], 100000)]
        upper6 = _static_upper(loose, 6)
        w2 = _cp_greedy(loose, 6, upper6)
        self.assertIsNotNone(w2)
        self.assertEqual(sum(w2), 100000)
        w3 = _cp_exact(loose, 6, upper6)
        self.assertIsNotNone(w3)
        self.assertEqual(sum(w3), 100000)

    def test_rref_engine_triangle(self):
        bad = [([1, 1, 0], 1), ([0, 1, 1], 1), ([1, 0, 1], 1)]
        ok, w, _ = _rref_parameter_solve(bad, 3)
        self.assertFalse(ok)
        good = [([1, 1, 0], 10), ([0, 1, 1], 10), ([1, 0, 1], 10)]
        ok2, w2, _ = _rref_parameter_solve(good, 3)
        self.assertTrue(ok2)
        self.assertEqual(w2, [5, 5, 5])

    def test_ilp_backend_matches(self):
        result = _ilp_feasible([([1, 1, 0], 1), ([0, 1, 1], 1), ([1, 0, 1], 1)], 3)
        if result is None:
            self.skipTest("PuLP/CBC 不可用")
        ok, _w, _r = result
        self.assertFalse(ok)
        result2 = _ilp_feasible([([1, 1], 10), ([0, 1], 4)], 2)
        self.assertIsNotNone(result2)
        ok3, w3, _ = result2
        self.assertTrue(ok3)
        self.assertEqual(w3, [6, 4])


if __name__ == "__main__":
    unittest.main(verbosity=2)
