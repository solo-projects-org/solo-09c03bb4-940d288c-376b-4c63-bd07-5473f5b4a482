"""随机性质测试：可行生成系统必须有解且见证可验；小尺度系统与穷举交叉验证。"""
import itertools
import random
import unittest

from app.solver import find_nonnegative_integer_solution


class TestProperties(unittest.TestCase):
    def test_generated_feasible_systems_always_solved(self):
        rng = random.Random(20261205)
        for trial in range(40):
            n = rng.randint(1, 12)
            x = [rng.randint(0, 400) for _ in range(n)]
            eqs = []
            for _ in range(rng.randint(1, 12)):
                k = rng.randint(1, min(n, 5))
                c = [0] * n
                for i in rng.sample(range(n), k):
                    c[i] = 1
                eqs.append((c, sum(x[i] for i in range(n) if c[i])))
            ok, witness, reason = find_nonnegative_integer_solution(eqs, n)
            self.assertTrue(ok, f"trial {trial} 应可行：{reason}\neqs={eqs}")
            self.assertIsNotNone(witness)
            self.assertTrue(all(v >= 0 for v in witness))
            for c, b in eqs:
                self.assertEqual(sum(c[i] * witness[i] for i in range(n)), b,
                                 f"trial {trial} 见证不满足等式")

    def test_small_systems_match_exhaustive_search(self):
        rng = random.Random(777)
        for trial in range(80):
            n = rng.randint(1, 3)
            eqs = []
            max_b = 0
            for _ in range(rng.randint(1, 5)):
                c = [rng.randint(0, 1) for _ in range(n)]
                if not any(c):
                    continue
                b = rng.randint(0, 5)
                eqs.append((c, b))
                max_b = max(max_b, b)
            if not eqs:
                continue
            exhaustive = any(
                all(sum(c[i] * vals[i] for i in range(n)) == b for c, b in eqs)
                for vals in itertools.product(range(max_b + 1), repeat=n)
            )
            ok, _w, _r = find_nonnegative_integer_solution(eqs, n)
            self.assertEqual(ok, exhaustive,
                             f"trial {trial} 判定不一致 eqs={eqs} exhaustive={exhaustive}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
