#!/usr/bin/env python3
"""对已启动的网页做关键操作冒烟测试（仅用标准库）。

用法：
    python3 scripts/smoke_test.py [BASE_URL]
默认 http://127.0.0.1:8000 。建议先 `docker compose up --build` 或 `python3 run.py`。

覆盖：健康检查 → 载入补查样例 → 最少补查名单 → 冲突录入被 409 退回且状态不变
→ 按名单逐馆录入 → 名单收缩为 0 且 8 个新组小计全部正确 → 全秩后错误更新被拒
→ CSV 模板/样例下载。
"""
import json
import sys
import urllib.error
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
PASS = 0
FAIL = 0


def call(method, path, body=None, raw=None, ctype="application/json"):
    url = BASE + path
    data = None
    headers = {}
    if raw is not None:
        data = raw
        headers["Content-Type"] = ctype
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            text = resp.read().decode("utf-8")
            return resp.status, (json.loads(text) if text else {})
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8")
        try:
            return e.code, json.loads(text)
        except json.JSONDecodeError:
            return e.code, {"error": text}


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def main():
    print(f"[smoke] target {BASE}")

    status, health = call("GET", "/api/health")
    check("GET /api/health 200", status == 200 and health.get("ok") is True, (status, health))

    status, _ = call("POST", "/api/reset", {})
    check("POST /api/reset", status == 200, status)

    status, payload = call("POST", "/api/sample", {})
    check("POST /api/sample 200", status == 200, (status, payload))
    st = payload.get("state", {})
    a = st.get("analysis", {})
    check("样例涉及 8 馆", st.get("branch_count") == 8, st.get("branch_count"))
    check("样例有 8 个新年报组", len(st.get("groups", [])) == 8, len(st.get("groups", [])))
    plan = a.get("plan_available", {}).get("branches")
    check("初始最少补查名单=东/北/开发",
          plan == ["东区分馆", "北区分馆", "开发区馆"], plan)
    check("初始 4/8 组可算", a.get("computable_count") == 4, a.get("computable_count"))

    # 冲突录入必须被退回（409），且状态不变
    status, rej = call("POST", "/api/entries", {"branch": "开发区馆", "value": 999})
    check("冲突录入返回 409", status == 409 and rej.get("code") == "entry_rejected",
          (status, rej))
    check("退回信息含“退回”", "退回" in rej.get("error", ""), rej.get("error"))
    status, state = call("GET", "/api/state")
    check("冲突后无任何已收录入", state["state"]["entries"] == [], state["state"]["entries"])

    expected = {
        "城东片年报组": 580, "开发城郊片组": 390, "城区核心组": 1230,
        "城北少儿组": 740, "中心城区总组": 1490, "城北生活组": 590,
        "少儿专架组": 300, "开发区专馆组": 240,
    }
    seq = [("东区分馆", 320, 2), ("北区分馆", 180, 1), ("开发区馆", 240, 0)]
    for branch, value, plan_size in seq:
        status, p = call("POST", "/api/entries", {"branch": branch, "value": value})
        check(f"录入 {branch}={value} 接受(200)", status == 200, (status, p))
        ps = p.get("state", {}).get("analysis", {}).get("plan_available", {}).get("size")
        check(f"录入后补查名单长度={plan_size}", ps == plan_size, ps)

    status, state = call("GET", "/api/state")
    st = state["state"]
    check("最终 8/8 组可算", st["analysis"]["computable_count"] == 8,
          st["analysis"]["computable_count"])
    check("最终补查名单为空", st["analysis"]["plan_available"]["branches"] == [],
          st["analysis"]["plan_available"])
    values = {g["name"]: g.get("value") for g in st["groups"]}
    check("8 个新组小计全部正确", values == expected, values)
    formulas = all(g.get("formula_text") and "＝" in g["formula_text"] for g in st["groups"])
    check("每组都给出加减/有理倍数推导式", formulas)

    # 全秩后错误更新必须被拒
    status, rej2 = call("POST", "/api/entries", {"branch": "少儿馆", "value": 301})
    check("全秩后错误更新返回 409", status == 409, (status, rej2))

    # 未勾选馆不能录入
    status, rej3 = call("POST", "/api/entries", {"branch": "中心分馆", "value": 500})
    check("未勾选馆录入返回 400", status == 400, (status, rej3))

    # CSV 下载
    for path in ("/api/template.csv", "/api/sample.csv"):
        try:
            with urllib.request.urlopen(BASE + path, timeout=10) as resp:
                data = resp.read()
                check(f"下载 {path} 200 且非空", resp.status == 200 and len(data) > 50,
                      resp.status)
        except urllib.error.HTTPError as e:
            check(f"下载 {path}", False, e.code)

    compaction_checks()

    print(f"\n[smoke] PASS={PASS} FAIL={FAIL}")
    return 1 if FAIL else 0


def compaction_checks():
    """整理层新契约：原档/参算条数、抄件压缩、冲突载入暂停、拒入保态、换档清空。"""
    print("\n[smoke] -- 旧档整理（抄件压缩 / 冲突 / 原子换档） --")

    # 1) 样例：原档 6 条、参算依据 5 条（≤ 8 馆），OLD-06 为一致相关记录
    call("POST", "/api/reset", {})
    status, payload = call("POST", "/api/sample", {})
    check("整理：载入样例 200", status == 200, (status, payload))
    st = payload.get("state", {})
    check("整理：原档条数=6", st.get("raw_record_count") == 6, st.get("raw_record_count"))
    check("整理：参算条数=5", st.get("basis_count") == 5, st.get("basis_count"))
    check("整理：participating_count=5", st.get("participating_count") == 5,
          st.get("participating_count"))
    check("整理：参算条数 ≤ 分馆数(8)", st.get("basis_count", 99) <= st.get("branch_count", 0),
          (st.get("basis_count"), st.get("branch_count")))
    basis_labels = [b.get("label") for b in st.get("basis", [])]
    check("整理：依据指向 OLD-01..OLD-05 实际原记录",
          basis_labels == ["OLD-01", "OLD-02", "OLD-03", "OLD-04", "OLD-05"], basis_labels)
    old6 = [r for r in st.get("old_records", []) if r.get("label") == "OLD-06"]
    check("整理：OLD-06 标为 related（不同名单一致相关）",
          bool(old6) and old6[0].get("status") == "related", old6)

    # 2) 大批同值抄件：1800 条原档 → 仍只 5 条依据，原档全量保留
    uniq = [
        (580, "东区分馆;西区分馆"), (590, "南区分馆;北区分馆"),
        (800, "中心分馆;少儿馆"), (390, "开发区馆;城郊馆"),
        (1230, "东区分馆;南区分馆;中心分馆"), (740, "西区分馆;北区分馆;少儿馆"),
    ]
    lines = ["记录编号,旧小计册次,所含分馆"]
    for k in range(300):
        for i, (v, br) in enumerate(uniq):
            lines.append(f"CP-{k:04d}-{i + 1},{v},{br}")
    status, payload = call("POST", "/api/import", {"csv_text": "\n".join(lines)})
    check("抄件洪峰：导入 200", status == 200, (status, payload.get("error")))
    st = payload.get("state", {})
    check("抄件洪峰：原档条数=1800 全保留", st.get("raw_record_count") == 1800
          and len(st.get("old_records", [])) == 1800, st.get("raw_record_count"))
    check("抄件洪峰：参算依据仍=5", st.get("basis_count") == 5, st.get("basis_count"))
    check("抄件洪峰：重复计数=1794",
          (st.get("organization", {}).get("counts", {}) or {}).get("duplicate") == 1794,
          st.get("organization", {}).get("counts"))

    # 3) 合规但冲突的旧档：200 载入、标明冲突、暂停出小计
    conflict_csv = (
        "记录编号,旧小计册次,所含分馆\n"
        "X1,100,甲馆;乙馆\nX2,200,甲馆;乙馆\nX3,100,甲馆;乙馆\n"
    )
    status, payload = call("POST", "/api/import", {"csv_text": conflict_csv})
    check("冲突档：仍返回 200 载入", status == 200, (status, payload))
    st = payload.get("state", {})
    check("冲突档：archive_status=conflict", st.get("archive_status") == "conflict",
          st.get("archive_status"))
    check("冲突档：subtotals_paused=true", st.get("analysis", {}).get("subtotals_paused") is True,
          st.get("analysis", {}).get("subtotals_paused"))
    codes = {c.get("code") for c in st.get("conflicts", [])}
    check("冲突档：识别同名单异值冲突", "duplicate_value_mismatch" in codes, codes)
    x2 = [r for r in st.get("old_records", []) if r.get("label") == "X2"]
    check("冲突档：冲突原记录带标记", bool(x2) and x2[0].get("conflict") is True, x2)
    status, payload = call("POST", "/api/groups",
                          {"name": "甲乙冲突组", "branches": ["甲馆", "乙馆"]})
    check("冲突档：建组 200", status == 200, (status, payload))
    st = payload.get("state", {})
    g = [x for x in st.get("groups", []) if x.get("name") == "甲乙冲突组"]
    check("冲突档：新组处于 conflict_paused 且无小计",
          bool(g) and g[0].get("paused") is True and g[0].get("mode") == "conflict_paused"
          and g[0].get("value") is None, g)

    # 4) 导入被拒：原档与已收回填继续使用
    call("POST", "/api/reset", {})
    call("POST", "/api/sample", {})
    status, _ = call("POST", "/api/entries", {"branch": "东区分馆", "value": 320})
    check("保态：先收下 东区分馆=320", status == 200, status)
    bad_csv = "记录编号,旧小计册次,所含分馆\nX,不是数字,甲馆\n"
    status, rej = call("POST", "/api/import", {"csv_text": bad_csv})
    check("保态：坏格式导入 400 csv_parse",
          status == 400 and rej.get("code") == "csv_parse", (status, rej))
    status, state = call("GET", "/api/state")
    st = state.get("state", {})
    check("保态：被拒后样例 6 条原档仍在", len(st.get("old_records", [])) == 6,
          len(st.get("old_records", [])))
    check("保态：被拒后已收回填仍在",
          [e.get("branch") for e in st.get("entries", [])] == ["东区分馆"]
          and st["entries"][0].get("value") == 320, st.get("entries"))
    big_csv = "编号,小计,分馆\nBIG,1000," + "、".join(f"馆{i:02d}" for i in range(15)) + "\n"
    status, rej = call("POST", "/api/import", {"csv_text": big_csv})
    check("保态：超 14 馆导入 400 capacity",
          status == 400 and rej.get("code") == "capacity", (status, rej))
    status, state = call("GET", "/api/state")
    st = state.get("state", {})
    check("保态：容量拒绝后原档与回填仍在",
          len(st.get("old_records", [])) == 6 and len(st.get("entries", [])) == 1,
          (len(st.get("old_records", [])), st.get("entries")))

    # 5) 换档成功：原档与依据一起换，旧回填清空（冲突档也算成功载入）
    status, payload = call("POST", "/api/import", {"csv_text": conflict_csv})
    check("换档：冲突档载入 200", status == 200, (status, payload))
    st = payload.get("state", {})
    check("换档：旧回填已清空", st.get("entries") == [], st.get("entries"))
    check("换档：依据随原档一起换成 1 条(X1)",
          st.get("basis_count") == 1 and st.get("basis", [{}])[0].get("label") == "X1",
          st.get("basis"))

    # 6) 不同名单矛盾（关系型）也能识别
    rel_csv = (
        "记录编号,旧小计册次,所含分馆\n"
        "B1,10,甲馆;乙馆\nB2,20,丙馆;丁馆\nB3,99,甲馆;乙馆;丙馆;丁馆\n"
    )
    status, payload = call("POST", "/api/import", {"csv_text": rel_csv})
    codes = {c.get("code") for c in payload.get("state", {}).get("conflicts", [])}
    check("矛盾识别：不同名单关系矛盾", status == 200 and "relation_mismatch" in codes,
          (status, codes))


if __name__ == "__main__":
    sys.exit(main())
