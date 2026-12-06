"""整理层（抄件压缩 / 冲突载入 / 换档原子性 / 计数与来源）的 HTTP 契约测试。"""
import json
import unittest

from app.server import create_app
from app.store import Store


SAMPLE_CSV = (
    "记录编号,旧小计册次,所含分馆\n"
    "OLD-01,580,东区分馆;西区分馆\n"
    "OLD-02,590,南区分馆;北区分馆\n"
    "OLD-03,800,中心分馆;少儿馆\n"
    "OLD-04,390,开发区馆;城郊馆\n"
    "OLD-05,1230,东区分馆;南区分馆;中心分馆\n"
    "OLD-06,740,西区分馆;北区分馆;少儿馆\n"
)
SAMPLE_GROUPS = [
    ("城东片年报组", ["东区分馆", "西区分馆"]),
    ("开发城郊片组", ["开发区馆", "城郊馆"]),
    ("城区核心组", ["东区分馆", "南区分馆", "中心分馆"]),
    ("城北少儿组", ["西区分馆", "北区分馆", "少儿馆"]),
    ("中心城区总组", ["中心分馆", "东区分馆", "西区分馆", "南区分馆"]),
    ("城北生活组", ["北区分馆", "西区分馆", "城郊馆"]),
    ("少儿专架组", ["少儿馆"]),
    ("开发区专馆组", ["开发区馆"]),
]
ENTRY_SEQ = [("东区分馆", 320), ("北区分馆", 180), ("开发区馆", 240)]
EXPECTED_VALUES = {
    "城东片年报组": 580, "开发城郊片组": 390, "城区核心组": 1230,
    "城北少儿组": 740, "中心城区总组": 1490, "城北生活组": 590,
    "少儿专架组": 300, "开发区专馆组": 240,
}


class CompactionApiTest(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.app = create_app(self.store)
        self.client = self.app.test_client()

    def jpost(self, path, body):
        return self.client.post(path, data=json.dumps(body),
                                content_type="application/json")

    def load_sample_full(self):
        r = self.jpost("/api/sample", {})
        self.assertEqual(r.status_code, 200, r.data)
        for name, branches in SAMPLE_GROUPS:
            # 样例已自带分组；这里不重复创建
            pass
        return r.get_json()["state"]

    def test_sample_reports_raw_and_participating_counts(self):
        st = self.load_sample_full()
        self.assertEqual(st["raw_record_count"], 6)
        self.assertEqual(st["original_record_count"], 6)
        self.assertEqual(st["basis_count"], 5)
        self.assertEqual(st["participating_count"], 5)
        self.assertEqual(st["analysis"]["old_basis_rows_used"], 5)
        self.assertLessEqual(st["basis_count"], st["branch_count"])
        self.assertEqual(st["archive"]["status"], "ready")
        self.assertEqual(len(st["archive"]["conflicts"]), 0)
        # 参算依据逐条指向实际原档
        record_ids = {r["id"] for r in st["old_records"]}
        basis_ids = {b["record_id"] for b in st["basis"]}
        self.assertTrue(basis_ids.issubset(record_ids))
        self.assertEqual([r["status"] for r in st["old_records"]
                          if r["label"] == "OLD-06"], ["related"])
        # 页面脚本包含“原档条数 / 参算条数”展示
        js_resp = self.client.get("/static/app.js")
        try:
            js = js_resp.get_data(as_text=True)
        finally:
            js_resp.close()
        self.assertIn("原档条数", js)
        self.assertIn("参算条数", js)

    def test_duplicate_flood_uses_basis_and_keeps_all_originals(self):
        lines = ["记录编号,旧小计册次,所含分馆"]
        uniq = [
            (580, "东区分馆;西区分馆"), (590, "南区分馆;北区分馆"),
            (800, "中心分馆;少儿馆"), (390, "开发区馆;城郊馆"),
            (1230, "东区分馆;南区分馆;中心分馆"), (740, "西区分馆;北区分馆;少儿馆"),
        ]
        for k in range(300):  # 1800 条（6 式 × 300 份）
            for i, (v, br) in enumerate(uniq):
                lines.append(f"CP-{k:04d}-{i+1},{v},{br}")
        r = self.jpost("/api/import", {"csv_text": "\n".join(lines)})
        self.assertEqual(r.status_code, 200, r.data)
        st = r.get_json()["state"]
        self.assertEqual(st["raw_record_count"], 1800)  # 全部原档保留
        self.assertEqual(len(st["old_records"]), 1800)
        self.assertEqual(st["basis_count"], 5)           # 参算条数 ≤ 馆数
        self.assertLessEqual(st["basis_count"], st["branch_count"])
        self.assertEqual(st["organization"]["counts"]["duplicate"], 1794)

        # 补建样例分组与勾选，走完整录入流程，结果与干净样例一致
        for name, branches in SAMPLE_GROUPS:
            rr = self.jpost("/api/groups", {"name": name, "branches": branches})
            self.assertEqual(rr.status_code, 200, rr.data)
        rr = self.jpost("/api/checkable",
                        {"branches": ["东区分馆", "北区分馆", "开发区馆", "少儿馆"]})
        self.assertEqual(rr.status_code, 200, rr.data)
        st = self.client.get("/api/state").get_json()["state"]
        self.assertEqual(st["analysis"]["plan_available"]["branches"],
                         ["东区分馆", "北区分馆", "开发区馆"])
        for branch, value in ENTRY_SEQ:
            rr = self.jpost("/api/entries", {"branch": branch, "value": value})
            self.assertEqual(rr.status_code, 200, rr.data)
        st = self.client.get("/api/state").get_json()["state"]
        self.assertEqual(st["analysis"]["computable_count"], 8)
        values = {g["name"]: g["value"] for g in st["groups"]}
        self.assertEqual(values, EXPECTED_VALUES)
        # 推导式逐项来源都落在采用依据或已收实查上
        basis_ids = {b["record_id"] for b in st["basis"]}
        entry_branches = {e["branch"] for e in st["entries"]}
        for g in st["groups"]:
            for t in g["terms"]:
                if t["source_type"] == "old_record":
                    self.assertIn(t["record_id"], basis_ids, g["name"])
                elif t["source_type"] == "checked_entry":
                    self.assertIn(t["entry_branch"], entry_branches, g["name"])

    def test_conflicted_compliant_archive_loads_marks_and_pauses(self):
        # 先载入干净样例并收下一条回填，验证冲突换档会清空旧回填
        self.load_sample_full()
        r = self.jpost("/api/entries", {"branch": "东区分馆", "value": 320})
        self.assertEqual(r.status_code, 200, r.data)

        conflict_csv = (
            "记录编号,旧小计册次,所含分馆\n"
            "X1,100,甲馆;乙馆\n"
            "X2,200,甲馆;乙馆\n"
            "X3,100,甲馆;乙馆\n"
        )
        r = self.jpost("/api/import", {"csv_text": conflict_csv, "filename": "conflict.csv"})
        self.assertEqual(r.status_code, 200, r.data)  # 合规但冲突：仍载入
        body = r.get_json()
        st = body["state"]
        self.assertEqual(st["archive_status"], "conflict")
        self.assertTrue(st["subtotals_paused"])
        self.assertTrue(st["analysis"]["subtotals_paused"])
        self.assertEqual(len(st["old_records"]), 3)  # 原档全部可查
        self.assertTrue(st["conflicts"])
        codes = {c["code"] for c in st["conflicts"]}
        self.assertIn("duplicate_value_mismatch", codes)
        flagged = {r["label"]: r for r in st["old_records"]}
        self.assertTrue(flagged["X2"]["conflict"])
        self.assertIn("duplicate_value_mismatch", flagged["X1"]["conflict_codes"])
        self.assertEqual(flagged["X3"]["status"], "duplicate")
        # 换档成功：旧回填照常清空，依据一起换成新档
        self.assertEqual(st["entries"], [])
        self.assertEqual(st["basis_count"], 1)
        self.assertEqual(st["basis"][0]["label"], "X1")
        # 建一个组：冲突模式下暂停出小计
        rr = self.jpost("/api/groups", {"name": "甲乙组", "branches": ["甲馆", "乙馆"]})
        self.assertEqual(rr.status_code, 200, rr.data)
        st = self.client.get("/api/state").get_json()["state"]
        g = [x for x in st["groups"] if x["name"] == "甲乙组"][0]
        self.assertTrue(g["paused"])
        self.assertEqual(g["mode"], "conflict_paused")
        self.assertIsNone(g["value"])
        self.assertEqual(g["missing_branches"], ["甲馆", "乙馆"])
        # 页面分析区给出暂停说明
        self.assertIn("暂停", st["analysis"]["pause_message"])

    def test_different_roster_conflict_detected_via_api(self):
        csv_text = (
            "记录编号,旧小计册次,所含分馆\n"
            "B1,10,甲馆;乙馆\n"
            "B2,20,丙馆;丁馆\n"
            "B3,99,甲馆;乙馆;丙馆;丁馆\n"
        )
        r = self.jpost("/api/import", {"csv_text": csv_text})
        self.assertEqual(r.status_code, 200, r.data)
        st = r.get_json()["state"]
        self.assertEqual(st["archive_status"], "conflict")
        rel = [c for c in st["conflicts"] if c["code"] == "relation_mismatch"]
        self.assertEqual(len(rel), 1)
        self.assertEqual(rel[0]["record_labels"], ["B3"])
        self.assertEqual(rel[0]["expected_volume_fraction"], "30")

    def test_rejected_import_keeps_originals_and_entries(self):
        self.load_sample_full()
        r = self.jpost("/api/entries", {"branch": "东区分馆", "value": 320})
        self.assertEqual(r.status_code, 200, r.data)

        # 格式不合规：坏数字 → 400 csv_parse
        bad = "记录编号,旧小计册次,所含分馆\nX,不是数字,甲馆\n"
        r = self.jpost("/api/import", {"csv_text": bad})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["code"], "csv_parse")
        st = self.client.get("/api/state").get_json()["state"]
        self.assertEqual(len(st["old_records"]), 6)
        self.assertEqual(st["basis_count"], 5)
        self.assertEqual([e["branch"] for e in st["entries"]], ["东区分馆"])
        self.assertEqual(st["entries"][0]["value"], 320)

        # 馆数不合规：15 馆 → 400 capacity，现档与录入仍在
        big = "编号,小计,分馆\nBIG,1000," + "、".join(f"馆{i:02d}" for i in range(15)) + "\n"
        r = self.jpost("/api/import", {"csv_text": big})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["code"], "capacity")
        st = self.client.get("/api/state").get_json()["state"]
        self.assertEqual(len(st["old_records"]), 6)
        self.assertEqual([e["branch"] for e in st["entries"]], ["东区分馆"])

    def test_clean_reimport_clears_conflict_mode_and_entries(self):
        conflict_csv = "编号,旧小计册次,所含分馆\nR1,100,甲;乙\nR2,200,甲;乙\n"
        r = self.jpost("/api/import", {"csv_text": conflict_csv})
        self.assertEqual(r.get_json()["state"]["archive_status"], "conflict")
        # 再导入合规无冲突新档 → 换档恢复 ready
        clean = "编号,旧小计册次,所含分馆\nN1,10,甲;乙\nN2,60,甲;丙\n"
        r = self.jpost("/api/import", {"csv_text": clean})
        self.assertEqual(r.status_code, 200, r.data)
        st = r.get_json()["state"]
        self.assertEqual(st["archive_status"], "ready")
        self.assertFalse(st["subtotals_paused"])
        self.assertEqual(st["conflicts"], [])
        self.assertEqual(st["raw_record_count"], 2)
        self.assertEqual(st["basis_count"], 2)
        self.assertEqual(st["entries"], [])

    def test_conflict_mode_direct_check_after_all_roster_entered(self):
        # 单组单馆冲突档（依据本身可行：X1 甲=100 与 X2 甲=200 冲突，依据取 X1）
        csv_text = "编号,旧小计册次,所含分馆\nX1,100,甲馆\nX2,200,甲馆\n"
        self.jpost("/api/import", {"csv_text": csv_text})
        self.jpost("/api/groups", {"name": "甲馆组", "branches": ["甲馆"]})
        self.jpost("/api/checkable", {"branches": ["甲馆"]})
        # 与所选依据 X1 一致的实查值可收下
        r = self.jpost("/api/entries", {"branch": "甲馆", "value": 100})
        self.assertEqual(r.status_code, 200, r.data)
        st = r.get_json()["state"]
        g = [x for x in st["groups"] if x["name"] == "甲馆组"][0]
        self.assertEqual(g["mode"], "direct_check")
        self.assertEqual(g["value"], 100)
        self.assertTrue(all(t["source_type"] == "checked_entry" for t in g["terms"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
