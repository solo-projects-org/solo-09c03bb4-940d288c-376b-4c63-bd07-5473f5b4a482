"""核心数学工具：有理数线性组合、非负整数可行性、最少补查子集。

只依赖 Python 标准库（fractions / math / itertools）。

模型
----
* 每个分馆 i 有一个未知的非负整数册次 x_i（最多 14 馆）。
* 一条旧小计是若干分馆册次之和：  r_j · x = b_j，其中 r_j 是 0/1 关联向量。
* 一次查回录入等价于增加一条单位向量等式：e_k · x = v。
* 新年报组 g 的小计是 q_g · x，q_g 为 0/1 向量。

判定新组能否“只靠旧小计与已录馆册次，用加减或有理数倍数算出”，
等价于判定 q_g 是否落在已有等式系数行的有理线性张成空间中。

非负整数可行性采用双引擎：
* 先做无回溯的求和传播贪心构造（欠约束系统通常立即得到见证）；
* 再按 RREF 自由维数选择精确引擎：自由维小用 RREF 参数化 + 同余/区间传播 DFS；
  自由维大用原等式的约束传播 + MRV 分支完备 DFS。
两条精确路径都枚举所有未被逻辑排除的取值，判定完备。
"""

from __future__ import annotations

from fractions import Fraction
from itertools import combinations
from math import gcd
from typing import List, Optional, Sequence, Tuple

Number = int | Fraction


# ---------------------------------------------------------------------------
# 高斯消元（有理数，用于求系数式与 RREF 参数化）
# ---------------------------------------------------------------------------

def rref(matrix: Sequence[Sequence[Number]]) -> Tuple[List[List[Fraction]], List[int], int]:
    """返回 (最简行阶梯形, 主元列号列表, 秩)。"""
    mat = [[Fraction(v) for v in row] for row in matrix]
    if not mat:
        return [], [], 0
    rows = len(mat)
    cols = len(mat[0])
    pivot_cols: List[int] = []
    r = 0
    for c in range(cols):
        piv = None
        for i in range(r, rows):
            if mat[i][c] != 0:
                piv = i
                break
        if piv is None:
            continue
        mat[r], mat[piv] = mat[piv], mat[r]
        pv = mat[r][c]
        mat[r] = [v / pv for v in mat[r]]
        for i in range(rows):
            if i != r and mat[i][c] != 0:
                factor = mat[i][c]
                mat[i] = [a - factor * b for a, b in zip(mat[i], mat[r])]
        pivot_cols.append(c)
        r += 1
        if r == rows:
            break
    return mat, pivot_cols, r


def rank_of(matrix: Sequence[Sequence[Number]]) -> int:
    if not matrix:
        return 0
    return rref(matrix)[2]


def rank_int(matrix: Sequence[Sequence[int]]) -> int:
    """整数矩阵在有理数域上的秩（交叉相乘消元 + 每行约 gcd，精确且控膨胀）。"""
    a = [list(map(int, row)) for row in matrix]
    if not a:
        return 0
    m, n = len(a), len(a[0])
    rank = 0
    for c in range(n):
        piv = next((i for i in range(rank, m) if a[i][c] != 0), None)
        if piv is None:
            continue
        a[rank], a[piv] = a[piv], a[rank]
        pc = a[rank][c]
        for i in range(rank + 1, m):
            if a[i][c] == 0:
                continue
            ic = a[i][c]
            new_row = [pc * a[i][j] - ic * a[rank][j] for j in range(n)]
            g = 0
            for v in new_row:
                g = gcd(g, abs(v))
            if g > 1:
                new_row = [v // g for v in new_row]
            a[i] = new_row
        rank += 1
        if rank == m:
            break
    return rank


def rational_consistent(rows: Sequence[Sequence[int]], rhs: Sequence[int]) -> bool:
    """线性方程组 R x = b 在有理数域上是否相容。"""
    if not rows:
        return True
    aug = [list(map(int, row)) + [int(b)] for row, b in zip(rows, rhs)]
    mat, _pivots, _r = rref(aug)
    width = len(rows[0])
    for row in mat:
        if all(v == 0 for v in row[:width]) and row[width] != 0:
            return False
    return True


def express_as_combination(
    rows: Sequence[Sequence[int]], target: Sequence[int]
) -> Optional[List[Fraction]]:
    """把 target 表示为 rows 各行的有理线性组合（自由系数取 0 的特解）。"""
    m = len(rows)
    n = len(target)
    if m == 0:
        return [Fraction(0)] * m if all(int(v) == 0 for v in target) else None
    system = [
        [int(rows[e][i]) for e in range(m)] + [int(target[i])]
        for i in range(n)
    ]
    mat, pivot_cols, _rank = rref(system)
    for row in mat:
        if all(v == 0 for v in row[:m]) and row[m] != 0:
            return None
    coeff = [Fraction(0)] * m
    for k, p in enumerate(pivot_cols):
        if p < m:
            coeff[p] = mat[k][m]
    return coeff


def nullspace_basis(rows: Sequence[Sequence[int]], n: Optional[int] = None) -> List[List[Fraction]]:
    """返回 R 的零空间有理基，每行一个基向量 z（满足 R z = 0）。"""
    if not rows:
        if n is None:
            return []
        return [
            [Fraction(1) if j == i else Fraction(0) for j in range(n)]
            for i in range(n)
        ]
    n = len(rows[0])
    aug = [list(map(int, row)) + [0] for row in rows]
    mat, pivot_cols, _r = rref(aug)
    pivot_set = set(pivot_cols)
    free_cols = [c for c in range(n) if c not in pivot_set]
    basis: List[List[Fraction]] = []
    for f in free_cols:
        z = [Fraction(0)] * n
        z[f] = Fraction(1)
        for k, p in enumerate(pivot_cols):
            if p >= n:
                continue
            z[p] = -mat[k][f]
        basis.append(z)
    return basis


def integer_nullspace_basis(rows: Sequence[Sequence[int]], n: int) -> List[List[int]]:
    """零空间基的整数版本（乘分母 LCM 并约 gcd）；可逆对角缩放不改变张成判定。"""
    out: List[List[int]] = []
    for z in nullspace_basis(rows, n):
        lcm_den = 1
        for f in z:
            lcm_den = lcm_den // gcd(lcm_den, f.denominator) * f.denominator
        iz = [int(f * lcm_den) for f in z]
        g = 0
        for v in iz:
            g = gcd(g, abs(v))
        if g > 1:
            iz = [v // g for v in iz]
        out.append(iz)
    return out


# ---------------------------------------------------------------------------
# 非负整数可行性
# ---------------------------------------------------------------------------

def _static_upper(eqs: Sequence[Tuple[List[int], int]], n: int) -> List[Optional[int]]:
    upper: List[Optional[int]] = [None] * n
    for c, b in eqs:
        for i, a in enumerate(c):
            if a > 0:
                bound = b // a
                upper[i] = bound if upper[i] is None else min(upper[i], bound)
    return upper


def _cp_propagate(state: List[int], eqs: Sequence[Tuple[List[int], int]],
                  upper: Sequence[Optional[int]]) -> Optional[str]:
    """原等式求和传播：残差剪枝、残差归零强制、单变量强制。原地修改 state。"""
    n = len(state)
    changed = True
    while changed:
        changed = False
        for c, b in eqs:
            assigned_sum = sum(c[i] * state[i] for i in range(n) if state[i] >= 0)
            resid = b - assigned_sum
            un = [i for i in range(n) if state[i] < 0 and c[i] > 0]
            if resid < 0:
                return "已有分馆册次之和超过旧小计"
            if not un:
                if resid != 0:
                    return "等式两端无法配平"
                continue
            max_rest = sum(c[i] * (upper[i] or 0) for i in un)
            if resid > max_rest:
                return "剩余分馆上界之和不足以配平小计"
            if resid == 0:
                for i in un:
                    state[i] = 0
                changed = True
                continue
            if len(un) == 1:
                i = un[0]
                a = c[i]
                if resid % a != 0:
                    return "等式要求某馆册次为非整数"
                val = resid // a
                if upper[i] is not None and val > upper[i]:
                    return "单变量强制值超过其上界"
                state[i] = val
                changed = True
    return None


def _cp_domains(state: List[int], eqs: Sequence[Tuple[List[int], int]],
                upper: Sequence[Optional[int]]) -> Tuple[List[int], List[int]]:
    n = len(state)
    lo = [0] * n
    hi = [upper[i] if upper[i] is not None else 0 for i in range(n)]
    for c, b in eqs:
        assigned_sum = sum(c[i] * state[i] for i in range(n) if state[i] >= 0)
        resid = b - assigned_sum
        un = [i for i in range(n) if state[i] < 0 and c[i] > 0]
        if not un:
            continue
        for i in un:
            a = c[i]
            hi[i] = min(hi[i], resid // a)
            others_max = sum(c[j] * (upper[j] or 0) for j in un if j != i)
            need = resid - others_max
            if need > 0:
                lo[i] = max(lo[i], (need + a - 1) // a)
    return lo, hi


def _cp_score(i: int, lo: List[int], hi: List[int], eqs) -> Tuple[int, int]:
    domain = hi[i] - lo[i] + 1
    occur = sum(1 for c, _b in eqs if c[i] > 0)
    return (domain, -occur)


def _cp_greedy(eqs: Sequence[Tuple[List[int], int]], n: int,
               upper: Sequence[Optional[int]]) -> Optional[List[int]]:
    """无回溯贪心构造：MRV 选变量、从大到小取值、传播强制。仅用于快速找见证。"""
    state = [-1] * n
    for i in range(n):
        if upper[i] is None:
            state[i] = 0
    for _ in range(n + 2):
        if _cp_propagate(state, eqs, upper) is not None:
            return None
        un = [i for i in range(n) if state[i] < 0]
        if not un:
            return state[:]
        lo, hi = _cp_domains(state, eqs, upper)
        for i in un:
            if lo[i] > hi[i]:
                return None
        i = min(un, key=lambda x: _cp_score(x, lo, hi, eqs))
        state[i] = hi[i]  #  descending 首值
    return None


def _cp_exact(eqs: Sequence[Tuple[List[int], int]], n: int,
              upper: Sequence[Optional[int]]) -> Optional[List[int]]:
    """完备 CP/DFS：传播 + 域界 + MRV + 全枚举。"""
    assign = [-1] * n
    for i in range(n):
        if upper[i] is None:
            assign[i] = 0

    def dfs(state: List[int]) -> Optional[List[int]]:
        if _cp_propagate(state, eqs, upper) is not None:
            return None
        un = [i for i in range(n) if state[i] < 0]
        if not un:
            return state[:]
        lo, hi = _cp_domains(state, eqs, upper)
        for i in un:
            if lo[i] > hi[i]:
                return None
        i = min(un, key=lambda x: _cp_score(x, lo, hi, eqs))
        for v in range(hi[i], lo[i] - 1, -1):
            child = state[:]
            child[i] = v
            witness = dfs(child)
            if witness is not None:
                return witness
        return None

    return dfs(assign)


def _ceil_fraction(f: Fraction) -> int:
    return -((-f.numerator) // f.denominator)


def _ilp_feasible(
    eqs: Sequence[Tuple[List[int], int]], n: int
) -> Optional[Tuple[bool, Optional[List[int]], Optional[str]]]:
    """用 PuLP + 自带 CBC 求解非负整数可行性（14 变量规模下毫秒级且结论可靠）。

    返回与 find_nonnegative_integer_solution 相同的三元组；
    若环境没有 PuLP/CBC 或求解器异常/数值可疑，返回 None 交由纯标准库引擎。
    """
    try:
        import pulp  # type: ignore
    except Exception:
        return None
    try:
        prob = pulp.LpProblem("branch_volumes", pulp.LpMinimize)
        x = [pulp.LpVariable(f"x_{i}", lowBound=0, cat=pulp.LpInteger) for i in range(n)]
        prob += 0  # 只判可行性，目标为常数
        for c, b in eqs:
            prob += pulp.lpSum(int(c[i]) * x[i] for i in range(n) if c[i] != 0) == int(b)
        solver = pulp.PULP_CBC_CMD(msg=0, timeLimit=20)
        prob.solve(solver)
        status = pulp.LpStatus[prob.status]
        if status == "Optimal":
            w: List[int] = []
            for var in x:
                val = var.value()
                if val is None:
                    return None
                iv = int(round(val))
                if abs(float(val) - iv) > 1e-6:  # 数值可疑，回退精确引擎
                    return None
                w.append(iv)
            for c, b in eqs:  # 精确整数终检
                if any(v < 0 for v in w) or sum(c[i] * w[i] for i in range(n)) != b:
                    return None
            return True, w, None
        if status == "Infeasible":
            return False, None, "不存在同时满足全部旧小计与实查数的非负整数分馆册次"
        return None  # Not Solved / 超时 / 其它：回退
    except Exception:
        return None


def _rref_parameter_solve(eqs: Sequence[Tuple[List[int], int]], n: int
                          ) -> Tuple[bool, Optional[List[int]], Optional[str]]:
    """RREF 参数化 + 自由变量区间/同余传播 DFS（自由维较小时极快且完备）。"""
    mat, pivot_cols_all, _rank = rref([c + [b] for c, b in eqs])
    for row in mat:
        if all(v == 0 for v in row[:n]) and row[n] != 0:
            return False, None, "等式之间存在有理数层面的矛盾"
    pivot_cols = [p for p in pivot_cols_all if p < n]
    pivot_set = set(pivot_cols)
    free_cols = [c for c in range(n) if c not in pivot_set]
    fcount = len(free_cols)

    if fcount == 0:
        x = [0] * n
        for k, p in enumerate(pivot_cols):
            val = mat[k][n]
            if val.denominator != 1 or val < 0:
                return False, None, "旧小计组合要求某些馆册次为分数或负数"
            x[p] = int(val)
        return True, x, None

    upper = _static_upper(eqs, n)
    init_lo = [0] * fcount
    init_hi = [upper[free_cols[j]] if upper[free_cols[j]] is not None else 0
               for j in range(fcount)]
    assign = [-1] * fcount

    def propagate(t: List[int], lo: List[int], hi: List[int]) -> Optional[str]:
        changed = True
        while changed:
            changed = False
            for k, p in enumerate(pivot_cols):
                d = mat[k][n]
                coefs = [mat[k][free_cols[j]] for j in range(fcount)]
                rval = d
                for j in range(fcount):
                    if t[j] >= 0:
                        rval -= coefs[j] * t[j]
                un = [j for j in range(fcount) if t[j] < 0]
                if not un:
                    xp = rval
                    if xp < 0:
                        return "某分馆册次被约束为负数"
                    if xp.denominator != 1:
                        return "等式要求某馆册次为非整数"
                    continue

                max_xp = rval
                for j in un:
                    cj = coefs[j]
                    if cj >= 0:
                        max_xp -= cj * lo[j]
                    else:
                        max_xp -= cj * hi[j]
                if max_xp < 0:
                    return "剩余取值无法保证所有分馆册次非负"

                for j in un:
                    cj = coefs[j]
                    if cj == 0:
                        continue
                    min_others = Fraction(0)
                    for l in un:
                        if l == j:
                            continue
                        cl = coefs[l]
                        if cl >= 0:
                            min_others += cl * lo[l]
                        else:
                            min_others += cl * hi[l]
                    bound_const = rval - min_others
                    if cj > 0:
                        q = bound_const / cj
                        new_hi = q.numerator // q.denominator
                        if new_hi < hi[j]:
                            hi[j] = new_hi
                            changed = True
                    else:
                        q = bound_const / cj
                        new_lo = _ceil_fraction(q)
                        if new_lo > lo[j]:
                            lo[j] = new_lo
                            changed = True
                    if lo[j] > hi[j]:
                        return "某个自由分馆的取值区间被约束为空"

                if len(un) == 1:
                    j = un[0]
                    cj = coefs[j]
                    if cj == 0:
                        if rval < 0 or rval.denominator != 1:
                            return "等式要求某馆册次为非负整数"
                        continue
                    den = rval.denominator * cj.denominator // \
                        gcd(rval.denominator, cj.denominator)
                    b_int = int(rval * den)
                    a_int = int(cj * den)
                    g = gcd(abs(a_int), den)
                    if b_int % g != 0:
                        return "线性关系要求册次满足不可能的整数同余"
                    dp = den // g
                    ap = a_int // g
                    bp = b_int // g
                    if dp > 1:
                        inv = pow(ap % dp, -1, dp)
                        residue = (bp * inv) % dp
                        first = lo[j] + ((residue - lo[j]) % dp)
                        if first > hi[j]:
                            return "同余约束下没有可行整数取值"
                        last = first + ((hi[j] - first) // dp) * dp
                        if first == last:
                            t[j] = first
                            lo[j] = hi[j] = first
                            changed = True
                        else:
                            if lo[j] != first:
                                lo[j] = first
                                changed = True
                            if hi[j] != last:
                                hi[j] = last
                                changed = True
        return None

    def dfs(t: List[int], lo: List[int], hi: List[int]) -> Optional[List[int]]:
        if propagate(t, lo, hi) is not None:
            return None
        un = [j for j in range(fcount) if t[j] < 0]
        if not un:
            x = [0] * n
            for j in range(fcount):
                x[free_cols[j]] = t[j]
            for k, p in enumerate(pivot_cols):
                xp = mat[k][n] - sum(mat[k][free_cols[j]] * t[j]
                                     for j in range(fcount))
                if xp < 0 or xp.denominator != 1:
                    return None
                x[p] = int(xp)
            for c, b in eqs:
                if sum(c[i] * x[i] for i in range(n)) != b:
                    return None
            return x

        def score(j: int):
            width = hi[j] - lo[j] + 1
            mass = sum(abs(mat[k][free_cols[j]]) for k in range(len(pivot_cols)))
            return (width, -mass)

        j = min(un, key=score)
        for v in range(hi[j], lo[j] - 1, -1):
            ct, clo, chi = t[:], lo[:], hi[:]
            ct[j] = v
            witness = dfs(ct, clo, chi)
            if witness is not None:
                return witness
        return None

    witness = dfs(assign[:], init_lo[:], init_hi[:])
    if witness is None:
        return False, None, "不存在同时满足全部旧小计与实查数的非负整数分馆册次"
    return True, witness, None


def find_nonnegative_integer_solution(
    equations: Sequence[Tuple[Sequence[int], int]],
    n: int,
) -> Tuple[bool, Optional[List[int]], Optional[str]]:
    """判定是否存在 x ∈ Z_{\ge0}^n 满足全部等式；可行时返回一个见证解。"""
    eqs: List[Tuple[List[int], int]] = []
    for coeff, rhs in equations:
        c = [int(v) for v in coeff]
        b = int(rhs)
        if len(c) != n:
            return False, None, "系数维度与分馆数不一致"
        if any(v < 0 for v in c):
            return False, None, "本工具只处理非负关联系数"
        if b < 0:
            return False, None, "小计/册次不能为负数"
        eqs.append((c, b))

    for c, b in eqs:
        if all(v == 0 for v in c) and b != 0:
            return False, None, "存在不含任何分馆的等式却要求非零小计"

    if not eqs:
        return True, [0] * n, None

    # 优先使用专业 ILP 求解器（Docker 镜像内含 PuLP+CBC）；不可用时回退纯标准库引擎
    ilp_result = _ilp_feasible(eqs, n)
    if ilp_result is not None:
        return ilp_result

    upper = _static_upper(eqs, n)

    # 1) 无回溯贪心：欠约束的真实旧档通常一步构造出见证
    greedy = _cp_greedy(eqs, n, upper)
    if greedy is not None:
        for c, b in eqs:  # 终检
            if sum(c[i] * greedy[i] for i in range(n)) != b:
                greedy = None
                break
    if greedy is not None:
        return True, greedy, None

    # 2) 精确判定：先看 RREF 自由维，选合适引擎
    mat, pivot_cols_all, _rank = rref([c + [b] for c, b in eqs])
    for row in mat:
        if all(v == 0 for v in row[:n]) and row[n] != 0:
            return False, None, "等式之间存在有理数层面的矛盾"
    pivot_cols = [p for p in pivot_cols_all if p < n]
    fcount = n - len(pivot_cols)

    if fcount <= 6:
        return _rref_parameter_solve(eqs, n)
    # 自由维大（等式少、结构松）：原等式求和传播 CP 完备 DFS 更稳健
    witness = _cp_exact(eqs, n, upper)
    if witness is None:
        return False, None, "不存在同时满足全部旧小计与实查数的非负整数分馆册次"
    for c, b in eqs:
        if sum(c[i] * witness[i] for i in range(n)) != b:
            return False, None, "求解器内部校验失败"
    return True, witness, None


# ---------------------------------------------------------------------------
# 最少补查分馆子集
# ---------------------------------------------------------------------------

def minimum_check_subset(
    base_rows: Sequence[Sequence[int]],
    group_targets: Sequence[Sequence[int]],
    candidate_indices: Sequence[int],
    n: int,
) -> Optional[List[int]]:
    """在 candidate_indices 中找最小子集 Q，使每个新组向量都落在
    base_rows 与单位向量 e_i(i∈Q) 的行空间内（按基数从小到大枚举，精确最小）。"""
    candidates = sorted(set(candidate_indices))
    z_basis = integer_nullspace_basis(base_rows, n)
    d = len(z_basis)

    def signature(vec: Sequence[int]) -> List[int]:
        return [sum(z_basis[k][j] * int(vec[j]) for j in range(n)) for k in range(d)]

    target_sigs = [signature(q) for q in group_targets]
    branch_sigs = {i: [z_basis[k][i] for k in range(d)] for i in candidates}

    def covers(qset: Sequence[int]) -> bool:
        cand = [branch_sigs[i] for i in qset]
        if d == 0:
            return True
        return rank_int(cand) == rank_int(cand + [list(t) for t in target_sigs])

    if covers([]):
        return []
    for size in range(1, len(candidates) + 1):
        for combo in combinations(candidates, size):
            if covers(combo):
                return list(combo)
    return None


def groups_currently_computable(
    base_rows: Sequence[Sequence[int]], group_targets: Sequence[Sequence[int]]
) -> List[bool]:
    """逐个判定组向量是否已在 base_rows 行空间中（等价于 Z q = 0）。"""
    n = len(group_targets[0]) if group_targets else (len(base_rows[0]) if base_rows else 0)
    z_basis = integer_nullspace_basis(base_rows, n)
    d = len(z_basis)
    result = []
    for q in group_targets:
        if d == 0:
            result.append(True)
            continue
        sig_zero = all(
            sum(z_basis[k][j] * int(q[j]) for j in range(len(q))) == 0
            for k in range(d)
        )
        result.append(sig_zero)
    return result
