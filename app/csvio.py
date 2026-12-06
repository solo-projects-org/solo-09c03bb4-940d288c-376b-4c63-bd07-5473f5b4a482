"""旧档 CSV 导入与模板生成。

约定的长表格式（推荐，附模板与样例）：

    记录编号,旧小计册次,所含分馆
    O1,580,东区分馆;西区分馆
    O2,1230,东区分馆、南区分馆、中心分馆

所含分馆字段可用 ; ； | ｜ 、 , ， / + ＋ & ＆ 或换行分隔。
也兼容宽表：一个“旧小计册次”列 + 若干以分馆命名的列，单元格用
1/0、√/×、是/否、含/空 等标记该馆是否属于此条组合。
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

VOLUME_HEADERS = {
    "小计册次", "旧小计册次", "旧小计", "小计", "小计册数", "册次", "册数",
    "借阅册次", "借阅册数", "volume", "volumes", "subtotal", "count", "num",
}
MEMBERS_HEADERS = {
    "所含分馆", "包含分馆", "所含馆", "分馆名单", "分馆组合", "组合分馆",
    "涉及分馆", "分馆", "馆名单", "branches", "members", "branch", "branches_list",
    "branch_list", "member_branches",
}
LABEL_HEADERS = {
    "记录编号", "编号", "档号", "旧档编号", "记录名称", "名称", "标签", "记录",
    "id", "label", "name", "record", "record_id",
}

_MEMBER_SPLIT = re.compile(r"[;；|｜、,，/\\+＋&＆\n\r\t]+")
_TRUTHY = {"1", "true", "t", "yes", "y", "是", "含", "有", "√", "✓", "对", "x"}
_FALSY = {"0", "false", "f", "no", "n", "否", "无", "×", "✗", "x", ""}


class CSVImportError(ValueError):
    """CSV 内容无法解析为旧档。"""


@dataclass
class OldRecordInput:
    label: str
    volume: int
    branches: List[str]


def decode_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "big5"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _norm_header(h: str) -> str:
    return (h or "").strip().lower().replace(" ", "").replace("　", "")


def parse_volume(text: str, row_hint: str = "") -> int:
    s = (text or "").strip()
    if not s:
        raise CSVImportError(f"第 {row_hint} 行缺少小计册次")
    cleaned = s.replace(",", "").replace("，", "").replace(" ", "")
    try:
        if re.fullmatch(r"\d+", cleaned):
            value = int(cleaned)
        elif re.fullmatch(r"\d+\.0+", cleaned):
            value = int(cleaned.split(".")[0])
        else:
            raise ValueError
    except ValueError:
        raise CSVImportError(f"第 {row_hint} 行的小计册次不是非负整数：{s!r}")
    if value < 0:
        raise CSVImportError(f"第 {row_hint} 行的小计册次为负数：{value}")
    return value


def split_members(text: str) -> List[str]:
    parts = [p.strip() for p in _MEMBER_SPLIT.split(text or "")]
    seen = set()
    out: List[str] = []
    for p in parts:
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _map_headers(fieldnames: List[str]) -> Dict[str, Optional[str]]:
    """返回 role -> 原始列名。"""
    role_map: Dict[str, Optional[str]] = {"volume": None, "members": None, "label": None}
    normalized = {_norm_header(h): h for h in fieldnames if h is not None}
    for role, aliases in (
        ("volume", VOLUME_HEADERS),
        ("members", MEMBERS_HEADERS),
        ("label", LABEL_HEADERS),
    ):
        for alias in aliases:
            key = _norm_header(alias)
            if key in normalized:
                role_map[role] = normalized[key]
                break
    return role_map


def parse_old_csv(raw: bytes | str) -> List[OldRecordInput]:
    if isinstance(raw, bytes):
        text = decode_bytes(raw)
    else:
        text = raw
    if not text.strip():
        raise CSVImportError("CSV 文件为空")

    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise CSVImportError("CSV 缺少表头行")
    fieldnames = [h.strip() if h else h for h in reader.fieldnames]
    roles = _map_headers(fieldnames)

    rows = list(reader)
    if not rows:
        raise CSVImportError("CSV 只有表头，没有数据行")
    if roles["volume"] is None:
        raise CSVImportError(
            "找不到小计册次列（表头需包含“小计册次/旧小计/册次/volume”等）"
        )

    records: List[OldRecordInput] = []

    if roles["members"] is not None:
        # ---- 长表 ----
        for idx, row in enumerate(rows, start=2):  # 含表头，数据从第 2 行起
            hint = str(idx)
            volume = parse_volume(row.get(roles["volume"], ""), hint)
            members = split_members(row.get(roles["members"], "") or "")
            if not members:
                raise CSVImportError(f"第 {hint} 行“所含分馆”为空")
            label = (row.get(roles["label"]) or "").strip() if roles["label"] else ""
            if not label:
                label = f"旧档{len(records) + 1:02d}"
            records.append(OldRecordInput(label=label, volume=volume, branches=members))
    else:
        # ---- 宽表：除册次/编号外的列都是分馆列 ----
        fixed = {roles["volume"], roles["label"]}
        branch_cols = [h for h in fieldnames if h not in fixed and h is not None and h.strip()]
        if len(branch_cols) < 1:
            raise CSVImportError(
                "既没有“所含分馆”列，也没有可识别的分馆宽表列；请使用标准长表模板"
            )
        marker_seen = False
        for idx, row in enumerate(rows, start=2):
            volume = parse_volume(row.get(roles["volume"], ""), str(idx))
            members: List[str] = []
            for col in branch_cols:
                cell = (row.get(col) or "").strip()
                norm = cell.lower()
                if norm in _TRUTHY or cell in {"√", "✓", "是", "含"}:
                    members.append(col.strip())
                    marker_seen = True
                elif cell == "":
                    continue
                elif norm in _FALSY:
                    continue
                else:
                    # 宽表单元格若不是标记，可能是误把数值列当分馆列
                    raise CSVImportError(
                        f"第 {idx} 行分馆列 {col!r} 的值 {cell!r} 不是成员标记"
                        "（宽表请用 1/0 或 √/×）"
                    )
            if not members:
                raise CSVImportError(f"第 {idx} 行没有标记任何所含分馆")
            label = (row.get(roles["label"]) or "").strip() if roles["label"] else ""
            if not label:
                label = f"旧档{len(records) + 1:02d}"
            records.append(OldRecordInput(label=label, volume=volume, branches=members))
        if not marker_seen and records:
            raise CSVImportError("宽表中没有任何分馆成员标记（1/√/是）")

    if not records:
        raise CSVImportError("未解析到任何旧档记录")
    return records


TEMPLATE_CSV = (
    "记录编号,旧小计册次,所含分馆\n"
    "O-001,580,东区分馆;西区分馆\n"
    "O-002,1230,东区分馆、南区分馆、中心分馆\n"
    "O-003,800,中心分馆;少儿馆\n"
)


def template_bytes() -> bytes:
    return TEMPLATE_CSV.encode("utf-8-sig")
