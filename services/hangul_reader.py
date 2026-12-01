"""한글 공문서(HWP/HWPX)와 PDF에서 본문·표를 읽는다.

kordoc 4.22.13과 같이 표를 셀 단위로 살려, PDF 붙여쓰기보다 출장자·일정을
정확하게 읽는다. Streamlit Cloud는 Node가 없어 Python으로 동일 결과를 만든다.
"""

from __future__ import annotations

import re
import struct
import zipfile
import zlib
from dataclasses import dataclass, field
from io import BytesIO
from xml.etree import ElementTree as ET

HWPTAG_PARA_TEXT = 67
HWPTAG_CTRL_HEADER = 71
HWPTAG_LIST_HEADER = 72
HWPTAG_TABLE = 77

_CTRL_NOISE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]|氠瑢")


@dataclass(frozen=True)
class HangulTable:
    rows: tuple[tuple[str, ...], ...]
    n_cols: int = 0


@dataclass(frozen=True)
class HangulExtract:
    text: str
    markdown: str = ""
    tables: tuple[HangulTable, ...] = ()
    source: str = ""
    raw_text: str = field(default="", repr=False)


def extract_document(data: bytes, filename: str = "") -> HangulExtract:
    kind = detect_kind(data, filename)
    if kind == "hwp":
        return _extract_hwp(data)
    if kind == "hwpx":
        return _extract_hwpx(data)
    if kind == "pdf":
        return _extract_pdf(data)
    text = data.decode("utf-8", errors="replace")
    return HangulExtract(text=text, markdown=text, source="text", raw_text=text)


def detect_kind(data: bytes, filename: str = "") -> str:
    name = (filename or "").lower()
    head = data[:8]
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"PK"):
        return "hwpx"
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return "hwp"
    if name.endswith(".pdf"):
        return "pdf"
    if name.endswith(".hwpx"):
        return "hwpx"
    if name.endswith(".hwp"):
        return "hwp"
    return "text"


def _extract_pdf(data: bytes) -> HangulExtract:
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(data))
    text = "\n".join((page.extract_text() or "") for page in reader.pages)
    return HangulExtract(text=text, markdown=text, source="pdf", raw_text=text)


def _extract_hwp(data: bytes) -> HangulExtract:
    import olefile

    ole = olefile.OleFileIO(BytesIO(data))
    preview = ""
    if ole.exists("PrvText"):
        preview = ole.openstream("PrvText").read().decode("utf-16le", errors="replace")
    sections: list[str] = []
    tables: list[HangulTable] = []
    for name in ole.listdir():
        path = "/".join(name)
        if not path.startswith("BodyText/Section"):
            continue
        raw = ole.openstream(path).read()
        body = _decompress(raw)
        sections.append(_hwp_plain(body))
        tables.extend(_hwp_tables(body))
    ole.close()
    body_text = "\n".join(part for part in sections if part)
    text = "\n".join(part for part in (preview, body_text) if part.strip())
    markdown = _tables_to_markdown(tables)
    if markdown:
        text = f"{text}\n\n{markdown}"
    return HangulExtract(text=text, markdown=markdown or text, tables=tuple(tables), source="hwp", raw_text=text)


def _extract_hwpx(data: bytes) -> HangulExtract:
    texts: list[str] = []
    tables: list[HangulTable] = []
    with zipfile.ZipFile(BytesIO(data)) as zf:
        names = [item for item in zf.namelist() if "section" in item.lower() and item.endswith(".xml")]
        if not names:
            names = [item for item in zf.namelist() if item.endswith(".xml")]
        for name in names:
            root = ET.fromstring(zf.read(name))
            texts.extend(_xml_texts(root))
            tables.extend(_xml_tables(root))
    text = "\n".join(item for item in texts if item.strip())
    markdown = _tables_to_markdown(tables)
    if markdown:
        text = f"{text}\n\n{markdown}"
    return HangulExtract(text=text, markdown=markdown or text, tables=tuple(tables), source="hwpx", raw_text=text)


def _decompress(raw: bytes) -> bytes:
    for wbits in (-15, 15, zlib.MAX_WBITS):
        try:
            return zlib.decompress(raw, wbits)
        except zlib.error:
            continue
    return raw


def _iter_records(data: bytes):
    pos = 0
    while pos + 4 <= len(data):
        header = struct.unpack_from("<I", data, pos)[0]
        tag = header & 0x3FF
        level = (header >> 10) & 0x3FF
        size = (header >> 20) & 0xFFF
        pos += 4
        if size == 0xFFF:
            size = struct.unpack_from("<I", data, pos)[0]
            pos += 4
        payload = data[pos : pos + size]
        pos += size
        yield tag, level, payload


def _ctrl_id(payload: bytes) -> str:
    if len(payload) < 4:
        return ""
    return payload[:4][::-1].decode("latin-1", errors="replace")


def _clean_cell(value: str) -> str:
    text = _CTRL_NOISE.sub("", value or "")
    return re.sub(r"[ \t]+", " ", text).strip()


def _visible_text(payload: bytes) -> str:
    chars: list[str] = []
    i = 0
    while i + 1 < len(payload):
        code = struct.unpack_from("<H", payload, i)[0]
        if 1 <= code <= 8 or code == 11:
            i += 16
            continue
        if code in (0, 13):
            i += 2
            continue
        if code == 10:
            chars.append("\n")
            i += 2
            continue
        chars.append(chr(code))
        i += 2
    return "".join(chars)


def _hwp_plain(body: bytes) -> str:
    lines: list[str] = []
    for tag, _level, payload in _iter_records(body):
        if tag != HWPTAG_PARA_TEXT:
            continue
        value = _clean_cell(_visible_text(payload))
        if value:
            lines.append(value)
    return "\n".join(lines)


def _hwp_tables(body: bytes) -> list[HangulTable]:
    records = list(_iter_records(body))
    tables: list[HangulTable] = []
    for index, (tag, level, payload) in enumerate(records):
        if tag != HWPTAG_CTRL_HEADER or _ctrl_id(payload) != "tbl ":
            continue
        n_rows, n_cols = _peek_table_size(records, index + 1)
        cells, _ = _collect_cells(records, index + 1, level)
        if cells and n_cols:
            tables.append(_shape_table(cells, n_cols, n_rows))
    return tables


def _peek_table_size(records: list[tuple[int, int, bytes]], start: int) -> tuple[int, int]:
    for tag, _level, payload in records[start : start + 12]:
        if tag == HWPTAG_TABLE and len(payload) >= 8:
            _prop, n_rows, n_cols = struct.unpack_from("<IHH", payload)
            if 1 <= n_cols <= 20 and 1 <= n_rows <= 80:
                return n_rows, n_cols
    return 0, 0


def _collect_cells(
    records: list[tuple[int, int, bytes]], start: int, table_level: int
) -> tuple[list[str], int]:
    list_level = table_level + 1
    text_level = table_level + 2
    cells: list[str] = []
    current: list[str] = []
    started = False
    i = start
    while i < len(records):
        tag, level, payload = records[i]
        if tag == HWPTAG_CTRL_HEADER and _ctrl_id(payload) == "tbl " and level <= table_level and i > start:
            break
        if tag == HWPTAG_PARA_TEXT and level <= table_level and started:
            break
        if tag == HWPTAG_LIST_HEADER and level == list_level:
            if started:
                cells.append("\n".join(current))
                current = []
            started = True
        elif tag == HWPTAG_PARA_TEXT and level == text_level:
            value = _clean_cell(_visible_text(payload))
            if value:
                current.append(value)
                started = True
        i += 1
    if current or (started and cells):
        cells.append("\n".join(current))
    return cells, i


def _shape_table(cells: list[str], n_cols: int, n_rows: int) -> HangulTable:
    if n_cols < 1:
        n_cols = 1
    rows: list[tuple[str, ...]] = []
    for index in range(0, len(cells), n_cols):
        chunk = cells[index : index + n_cols]
        if len(chunk) < n_cols:
            chunk.extend([""] * (n_cols - len(chunk)))
        rows.append(tuple(chunk))
        if n_rows and len(rows) >= n_rows:
            break
    leftover = cells[len(rows) * n_cols :]
    if leftover:
        rows.append(tuple(leftover))
    return HangulTable(rows=tuple(rows), n_cols=n_cols)


def _xml_texts(root: ET.Element) -> list[str]:
    lines: list[str] = []
    for node in root.iter():
        if _local(node.tag) != "t" or node.text is None:
            continue
        value = _clean_cell(node.text)
        if value:
            lines.append(value)
    return lines


def _xml_tables(root: ET.Element) -> list[HangulTable]:
    tables: list[HangulTable] = []
    for node in root.iter():
        if _local(node.tag) != "tbl":
            continue
        rows: list[tuple[str, ...]] = []
        for row in node:
            if _local(row.tag) != "tr":
                continue
            cells = [_cell_xml_text(cell) for cell in row if _local(cell.tag) == "tc"]
            if cells:
                rows.append(tuple(cells))
        if rows:
            tables.append(HangulTable(rows=tuple(rows), n_cols=max(len(row) for row in rows)))
    return tables


def _cell_xml_text(cell: ET.Element) -> str:
    parts = [_clean_cell(node.text or "") for node in cell.iter() if _local(node.tag) == "t"]
    return "\n".join(part for part in parts if part)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _tables_to_markdown(tables: list[HangulTable]) -> str:
    blocks: list[str] = []
    for table in tables:
        if not table.rows:
            continue
        width = max(len(row) for row in table.rows)
        lines = []
        for index, row in enumerate(table.rows):
            padded = list(row) + [""] * (width - len(row))
            lines.append("| " + " | ".join(item.replace("\n", " ") for item in padded) + " |")
            if index == 0:
                lines.append("| " + " | ".join("---" for _ in padded) + " |")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)
