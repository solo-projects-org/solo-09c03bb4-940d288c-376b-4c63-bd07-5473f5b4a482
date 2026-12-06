#!/usr/bin/env python3
"""旧档抄件洪峰压测：核对整理层的条数上界与耗时不随抄件数失控。

用法：
    python3 scripts/stress_duplicates.py [每式抄件份数]
默认 4000 份 × 6 式 = 24000 条原档。仅依赖项目代码（Flask 非必需）。

断言/打印：
* 原档条数 == 6 × 份数（全部保留）；
* 参算依据条数 == 5（样例 6 式系数秩为 5），且 ≤ 分馆数 8；
* 导入整理与带 8 个新组的分析耗时；
* 按最少名单录入后 8 组小计与样例底牌一致。
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.store import Store, SAMPLE_GROUPS  # noqa: E402

UNIQ = [
    (580, "东区分馆;西区分馆"),
    (590, "南区分馆;北区分馆"),
    (800, "中心分馆;少儿馆"),
    (390, "开发区馆;城郊馆"),
    (1230, "东区分馆;南区分馆;中心分馆"),
    (740, "西区分馆;北区分馆;少儿馆"),
]
EXPECTED = {
    "城东片年报组": 580, "开发城郊片组": 390, "城区核心组": 1230,
    "城北少儿组": 740, "中心城区总组": 1490, "城北生活组": 590,
    "少儿专架组": 300, "开发区专馆组": 240,
}


def main(copies: int) -> int:
    lines = ["记录编号,旧小计册次,所含分馆"]
    total = 0
    for k in range(copies):
        for i, (volume, roster) in enumerate(UNIQ):
            lines.append(f"COPY-{k:05d}-{i + 1:02d},{volume},{roster}")
            total += 1
    csv_text = "\n".join(lines)
    print(f"[stress] 生成原档 {total} 条，CSV {len(csv_text.encode('utf-8')) / 1e6:.2f} MB")

    store = Store()
    t0 = time.perf_counter()
    snap = store.import_csv(csv_text, filename="stress.csv")
    t_import = time.perf_counter() - t0
    print(f"[stress] 导入+整理: {t_import:.3f}s | 原档={snap['raw_record_count']} "
          f"参算依据={snap['basis_count']} 状态={snap['archive_status']}")

    for g in SAMPLE_GROUPS:
        store.upsert_group(g["name"], g["branches"])
    store.set_checkable(["东区分馆", "北区分馆", "开发区馆", "少儿馆"])

    t0 = time.perf_counter()
    snap = store.snapshot()
    t_analyze = time.perf_counter() - t0
    print(f"[stress] 首次分析(8 组): {t_analyze:.4f}s | 初始可算={snap['analysis']['computable_count']} "
          f"名单={snap['analysis']['plan_available']['branches']}")

    for branch, value in [("东区分馆", 320), ("北区分馆", 180), ("开发区馆", 240)]:
        store.enter_value(branch, value)
    t0 = time.perf_counter()
    snap = store.snapshot()
    t_analyze2 = time.perf_counter() - t0
    values = {g["name"]: g["value"] for g in snap["groups"]}
    ok = values == EXPECTED
    print(f"[stress] 录入后分析: {t_analyze2:.4f}s | 8 组值正确={ok}")
    print(f"[stress] 参算旧小计条数={snap['analysis']['old_basis_rows_used']} "
          f"≤ 分馆数={snap['branch_count']}")

    assert snap["raw_record_count"] == total
    assert snap["basis_count"] == 5 <= snap["branch_count"] == 8
    assert ok
    print("[stress] PASS：抄件洪峰下依据条数有界、结果与干净样例一致")
    return 0


if __name__ == "__main__":
    copies = int(sys.argv[1]) if len(sys.argv) > 1 else 4000
    sys.exit(main(copies))
