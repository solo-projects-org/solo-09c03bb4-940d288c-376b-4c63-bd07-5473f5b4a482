"""通过 Flask 测试客户端验证 HTTP API 与关键业务操作。"""
import io
import json
import unittest

from app.server import create_app
from app.store import Store, SAMPLE_VALUES


class ApiWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.app = create_app(self.store)
        self.client = self.app.test_client()

    def jpost(self, path, body):
        return self.client.post(path, data=json.dumps(body),
                                content_type="application/json")

    def test_health_and_index(self):
        r = self.client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["ok"])
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("借阅年报重编", r.get_data(as_text=True))
        r = self.client.get("/static/app.js")
        self.assertEqual(r.status_code, 200)
        r.close()

    def test_sample_csv_download(self):
        r = self.client.get("/api/sample.csv")
        self.assertEqual(r.status_code, 200)
        text = r.data.decode("utf-8-sig")
        self.assertIn("OLD-01", text)
        self.assertIn("东区分馆;西区分馆", text)

    def test_full_sample_walkthrough_with_conflict_rejection(self):
        # 1. 载入样例
        r = self.jpost("/api/sample", {})
        self.assertEqual(r.status_code, 200, r.data)
        state = r.get_json()["state"]
        self.assertEqual(state["branch_count"], 8)
        self.assertEqual(len(state["groups"]), 8)
        self.assertEqual(state["analysis"]["plan_available"]["branches"],
                         ["东区分馆", "北区分馆", "开发区馆"])
        self.assertEqual(state["analysis"]["computable_count"], 4)

        # 2. 冲突录入（开发区馆=999 超过 OLD-04 的 390 上界）必须 409 退回
        r = self.jpost("/api/entries", {"branch": "开发区馆", "value": 999})
        self.assertEqual(r.status_code, 409)
        body = r.get_json()
        self.assertFalse(body["ok"])
        self.assertEqual(body["code"], "entry_rejected")
        self.assertIn("退回", body["error"])
        # 状态未改变：没有任何已收录入
        r = self.client.get("/api/state")
        self.assertEqual(r.get_json()["state"]["entries"], [])

        # 3. 按最少名单依次录入
        expected = {
            "城东片年报组": 580,
            "开发城郊片组": 390,
            "城区核心组": 1230,
            "城北少儿组": 740,
            "中心城区总组": 1490,
            "城北生活组": 590,
            "少儿专架组": 300,
            "开发区专馆组": 240,
        }
        seq = [("东区分馆", 320, 2), ("北区分馆", 180, 1), ("开发区馆", 240, 0)]
        for branch, value, plan_size in seq:
            r = self.jpost("/api/entries", {"branch": branch, "value": value})
            self.assertEqual(r.status_code, 200, r.data)
            st = r.get_json()["state"]
            self.assertEqual(st["analysis"]["plan_available"]["size"], plan_size,
                             f"{branch} 录入后名单长度不符")

        st = self.client.get("/api/state").get_json()["state"]
        self.assertEqual(st["analysis"]["computable_count"], 8)
        self.assertEqual(st["analysis"]["plan_available"]["branches"], [])
        values = {g["name"]: g["value"] for g in st["groups"]}
        self.assertEqual(values, expected)
        # 每条可算组都给出了公式
        for g in st["groups"]:
            self.assertTrue(g["formula_text"], g["name"])
            self.assertIn("＝", g["formula_text"])

        # 4. 全秩后错误更新（少儿=301）必须被拒
        r = self.jpost("/api/entries", {"branch": "少儿馆", "value": 301})
        self.assertEqual(r.status_code, 409)
        st = self.client.get("/api/state").get_json()["state"]
        self.assertNotIn("少儿馆", [e["branch"] for e in st["entries"]])

        # 5. 撤销一条录入后，名单重新出现
        r = self.client.delete("/api/entries/开发区馆")
        self.assertEqual(r.status_code, 200)
        st = r.get_json()["state"]
        self.assertGreaterEqual(st["analysis"]["plan_available"]["size"], 1)

    def test_entry_requires_checkable_tick(self):
        self.jpost("/api/sample", {})
        # 中心分馆不在样例勾选集合中
        r = self.jpost("/api/entries", {"branch": "中心分馆", "value": 500})
        self.assertEqual(r.status_code, 400)
        self.assertIn("勾选", r.get_json()["error"])

    def test_csv_paste_import_group_and_entry(self):
        csv_text = (
            "记录编号,旧小计册次,所含分馆\n"
            "A1,100,甲馆;乙馆\n"
            "A2,60,甲馆;丙馆\n"
        )
        r = self.jpost("/api/import", {"csv_text": csv_text, "filename": "paste.csv"})
        self.assertEqual(r.status_code, 200, r.data)
        st = r.get_json()["state"]
        self.assertEqual([r["label"] for r in st["old_records"]], ["A1", "A2"])
        self.assertEqual(st["branches"], ["甲馆", "乙馆", "丙馆"])

        # 建一个可直接由 A1 算出的组
        r = self.jpost("/api/groups", {"name": "甲乙组", "branches": ["甲馆", "乙馆"]})
        self.assertEqual(r.status_code, 200, r.data)
        # 勾选甲、乙
        r = self.jpost("/api/checkable", {"branches": ["甲馆", "乙馆"]})
        self.assertEqual(r.status_code, 200)
        # 甲组已可由 A1 直接算出
        st = self.client.get("/api/state").get_json()["state"]
        g = [x for x in st["groups"] if x["name"] == "甲乙组"][0]
        self.assertTrue(g["computable"])
        self.assertEqual(g["value"], 100)

    def test_csv_parse_error_does_not_replace_state(self):
        self.jpost("/api/sample", {})
        bad = "记录编号,旧小计册次,所含分馆\nX,不是数字,甲馆\n"
        r = self.jpost("/api/import", {"csv_text": bad})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["code"], "csv_parse")
        st = self.client.get("/api/state").get_json()["state"]
        self.assertEqual(len(st["old_records"]), 6)  # 样例仍在

    def test_csv_capacity_limit_14(self):
        branches = [f"馆{i:02d}" for i in range(15)]
        row = "、".join(branches)
        csv_text = f"编号,小计,分馆\nBIG,1000,{row}\n"
        r = self.jpost("/api/import", {"csv_text": csv_text})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["code"], "capacity")

    def test_multipart_file_import(self):
        csv_bytes = "编号,旧小计册次,所含分馆\nF1,42,文件馆A;文件馆B\n".encode("utf-8-sig")
        r = self.client.post(
            "/api/import",
            data={"csv": (io.BytesIO(csv_bytes), "upload.csv")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r.status_code, 200, r.data)
        st = r.get_json()["state"]
        self.assertEqual(st["old_records"][0]["volume"], 42)
        self.assertEqual(st["old_records"][0]["branches"], ["文件馆A", "文件馆B"])

    def test_group_crud_and_validation(self):
        self.jpost("/api/import", {"csv_text": "编号,小计,分馆\nO1,10,甲;乙\n"})
        r = self.jpost("/api/groups", {"name": "", "branches": ["甲"]})
        self.assertEqual(r.status_code, 400)
        r = self.jpost("/api/groups", {"name": "空组", "branches": []})
        self.assertEqual(r.status_code, 400)
        r = self.jpost("/api/groups", {"name": "一组", "branches": ["甲"]})
        self.assertEqual(r.status_code, 200)
        gid = r.get_json()["state"]["groups"][0]["id"]
        r = self.client.put(f"/api/groups/{gid}", data=json.dumps(
            {"name": "一组改", "branches": ["甲", "乙"]}),
            content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["state"]["groups"][0]["name"], "一组改")
        r = self.client.delete(f"/api/groups/{gid}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["state"]["groups"], [])

    def test_checkable_unknown_branch_rejected(self):
        self.jpost("/api/sample", {})
        r = self.jpost("/api/checkable", {"branches": ["不存在的馆"]})
        self.assertEqual(r.status_code, 400)

    def test_reset(self):
        self.jpost("/api/sample", {})
        r = self.jpost("/api/reset", {})
        self.assertEqual(r.status_code, 200)
        st = r.get_json()["state"]
        self.assertEqual(st["old_records"], [])
        self.assertEqual(st["groups"], [])
        self.assertEqual(st["entries"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
