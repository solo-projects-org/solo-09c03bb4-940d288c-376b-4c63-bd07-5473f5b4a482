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

    print(f"\n[smoke] PASS={PASS} FAIL={FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
