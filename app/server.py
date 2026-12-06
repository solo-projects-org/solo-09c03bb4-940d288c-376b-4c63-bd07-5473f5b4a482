"""Flask 路由：网页 + JSON API。"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Optional

from flask import (
    Flask, jsonify, render_template, request, send_file, Response,
)

from .csvio import CSVImportError, TEMPLATE_CSV, template_bytes
from .store import SAMPLE_CSV_PATH, SAMPLE_CSV_FALLBACK, EntryRejected, StateError, Store


def create_app(store: Optional[Store] = None) -> Flask:
    app = Flask(
        __name__,
        template_folder=str(Path(__file__).resolve().parent / "templates"),
        static_folder=str(Path(__file__).resolve().parent / "static"),
    )
    app.config["JSON_AS_ASCII"] = False
    app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 * 1024  # CSV 上限 4MB
    store = store or Store()
    app.extensions["library_store"] = store

    def get_store() -> Store:
        return app.extensions["library_store"]

    def ok(payload: dict, status: int = 200):
        return jsonify({"ok": True, **payload}), status

    def fail(message: str, status: int = 400, code: str = "bad_request"):
        return jsonify({"ok": False, "error": message, "code": code}), status

    # ------------------------------------------------------------- 页面
    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/health")
    def health():
        return jsonify({"ok": True, "service": "library-annual-report", "version": "1.1.0"})

    @app.get("/favicon.ico")
    def favicon():
        return Response(status=204)

    # ------------------------------------------------------------- 状态
    @app.get("/api/state")
    def get_state():
        return ok({"state": get_store().snapshot()})

    @app.post("/api/reset")
    def reset():
        get_store().reset()
        return ok({"state": get_store().snapshot(), "message": "已清空全部数据"})

    @app.post("/api/sample")
    def load_sample():
        state = get_store().load_sample()
        return ok({"state": state, "message": "已载入补查样例"})

    # ------------------------------------------------------------- CSV
    @app.get("/api/template.csv")
    def download_template():
        return send_file(
            io.BytesIO(template_bytes()),
            mimetype="text/csv; charset=utf-8",
            as_attachment=True,
            download_name="旧档CSV模板.csv",
        )

    @app.get("/api/sample.csv")
    def download_sample():
        if SAMPLE_CSV_PATH.exists():
            data = SAMPLE_CSV_PATH.read_bytes()
        else:
            data = SAMPLE_CSV_FALLBACK.encode("utf-8-sig")
        return send_file(
            io.BytesIO(data),
            mimetype="text/csv; charset=utf-8",
            as_attachment=True,
            download_name="补查样例_旧小计.csv",
        )

    @app.post("/api/import")
    def import_csv():
        raw: Optional[bytes] = None
        filename = ""
        if request.files and "csv" in request.files:
            f = request.files["csv"]
            filename = f.filename or ""
            raw = f.read()
        else:
            body = request.get_json(silent=True) or {}
            text = body.get("csv_text")
            if isinstance(text, str):
                raw = text.encode("utf-8")
                filename = body.get("filename") or "粘贴CSV"
            elif request.data:
                raw = request.data
        if not raw:
            return fail("没有收到 CSV 内容（请上传文件或粘贴 CSV 文本）")
        try:
            state = get_store().import_csv(raw, filename=filename)
        except CSVImportError as e:
            return fail(f"CSV 解析失败：{e}", status=400, code="csv_parse")
        except StateError as e:
            return fail(str(e), status=400, code="capacity")
        if state.get("archive_status") == "conflict":
            message = (
                f"CSV 已载入查阅，但核对出 {len(state.get('conflicts', []))} 类冲突；"
                "已标注冲突并暂停旧档小计，请按实查回填。"
            )
        else:
            message = f"CSV 整理导入成功：{state['import_note']}"
        return ok({"state": state, "message": message})

    # ------------------------------------------------------------- 分组
    @app.post("/api/groups")
    def create_group():
        body = request.get_json(silent=True) or {}
        try:
            state = get_store().upsert_group(
                name=body.get("name", ""),
                branches=body.get("branches", []),
            )
        except StateError as e:
            return fail(str(e))
        return ok({"state": state, "message": "新年报组已创建"})

    @app.put("/api/groups/<gid>")
    def update_group(gid: str):
        body = request.get_json(silent=True) or {}
        try:
            state = get_store().upsert_group(
                name=body.get("name", ""),
                branches=body.get("branches", []),
                gid=gid,
            )
        except StateError as e:
            return fail(str(e))
        return ok({"state": state, "message": "年报组已更新"})

    @app.delete("/api/groups/<gid>")
    def delete_group(gid: str):
        try:
            state = get_store().delete_group(gid)
        except StateError as e:
            return fail(str(e), status=404)
        return ok({"state": state, "message": "年报组已删除"})

    # ------------------------------------------------------------- 可查账勾选
    @app.post("/api/checkable")
    def set_checkable():
        body = request.get_json(silent=True) or {}
        try:
            state = get_store().set_checkable(body.get("branches", []))
        except StateError as e:
            return fail(str(e))
        return ok({"state": state, "message": "可查账分馆勾选已保存"})

    # ------------------------------------------------------------- 查回录入
    @app.post("/api/entries")
    def create_entry():
        body = request.get_json(silent=True) or {}
        try:
            state = get_store().enter_value(
                branch=body.get("branch", ""), value=body.get("value")
            )
        except EntryRejected as e:
            # 录入未通过同一套非负整数一致性校验：409，且状态未改变
            return fail(str(e), status=409, code="entry_rejected")
        except StateError as e:
            return fail(str(e), status=400, code="bad_entry")
        return ok({"state": state, "message": "查回册次已收下并纳入计算"})

    @app.delete("/api/entries/<path:branch>")
    def delete_entry(branch: str):
        try:
            state = get_store().remove_entry(branch)
        except StateError as e:
            return fail(str(e), status=404)
        return ok({"state": state, "message": f"已撤销 {branch} 的录入"})

    # ------------------------------------------------------------- 错误
    @app.errorhandler(413)
    def too_large(_e):
        return fail("上传内容超过 4MB 限制", status=413, code="too_large")

    @app.errorhandler(500)
    def internal(e):  # pragma: no cover - 兜底
        app.logger.exception("server error: %s", e)
        return fail("服务器内部错误，请查看容器日志", status=500, code="internal")

    return app
