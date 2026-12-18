"""Bước 1 & 2 của Pipeline 10 bước: Lưu trữ nguyên bản dữ liệu thô & bóc tách đa định dạng (HTML, DOCX, PDF, MD, JSON)."""
from __future__ import annotations

import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset({".html", ".htm", ".docx", ".pdf", ".md", ".txt", ".json"})


@dataclass(frozen=True)
class ExtractedContent:
    """Kết quả bóc tách văn bản thô, giữ tách biệt bản lưu trữ gốc với chuỗi văn bản trích xuất."""

    raw_sha256: str
    text: str
    source_format: str
    tables: list[list[list[str]]] = field(default_factory=list)
    raw_archive_path: str | None = None
    metadata_hints: dict[str, Any] = field(default_factory=dict)


def _archive_raw_bytes(raw_bytes: bytes, sha256_hex: str, filename: str, archive_dir: Path | str | None) -> str | None:
    """Lưu bản sao nguyên trạng bất biến của tài liệu gốc theo mã SHA-256 tách rời dữ liệu chế biến."""
    if archive_dir is None:
        return None
    target_dir = Path(archive_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename or "document.bin").name)
    archive_file = target_dir / f"{sha256_hex[:16]}_{safe_name}"
    if not archive_file.exists():
        archive_file.write_bytes(raw_bytes)
    return archive_file.as_posix()


def _table_to_markdown(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    padded = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(cell.replace("\n", " ").strip() for cell in padded[0]) + " |"]
    lines.append("| " + " | ".join(["---"] * width) + " |")
    for row in padded[1:]:
        lines.append("| " + " | ".join(cell.replace("\n", " ").strip() for cell in row) + " |")
    return "\n".join(lines)


def _extract_html(raw_bytes: bytes) -> tuple[str, list[list[list[str]]], dict[str, Any]]:
    html_str = raw_bytes.decode("utf-8", errors="replace")
    soup = BeautifulSoup(html_str, "html.parser")
    for noisy in soup(["script", "style", "noscript", "nav", "footer"]):
        noisy.decompose()

    hints: dict[str, Any] = {}
    if soup.title and soup.title.string:
        hints["html_title"] = soup.title.string.strip()

    # Ưu tiên vùng toàn văn của cổng VBPL / Công báo nếu có
    container = (
        soup.select_one("#toanvancontent")
        or soup.select_one(".toanvancontent")
        or soup.select_one(".fulltext")
        or soup.body
        or soup
    )

    tables: list[list[list[str]]] = []
    for tbl in list(container.find_all("table")):
        matrix: list[list[str]] = []
        for tr in tbl.find_all("tr"):
            cells = [" ".join(td.get_text(" ", strip=True).split()) for td in tr.find_all(["th", "td"])]
            if any(cells):
                matrix.append(cells)
        if matrix:
            tables.append(matrix)
            tbl.replace_with(soup.new_string("\n" + _table_to_markdown(matrix) + "\n"))

    for br in container.find_all(["br", "p", "div", "li", "h1", "h2", "h3", "h4"]):
        br.insert_before("\n")

    text = container.get_text()
    return text, tables, hints


def _extract_docx(raw_bytes: bytes) -> tuple[str, list[list[list[str]]]]:
    from docx import Document

    doc = Document(io.BytesIO(raw_bytes))
    parts: list[str] = [p.text for p in doc.paragraphs if p.text and p.text.strip()]
    tables: list[list[list[str]]] = []
    for tbl in doc.tables:
        matrix = [
            [" ".join(cell.text.split()) for cell in row.cells]
            for row in tbl.rows
            if any(cell.text.strip() for cell in row.cells)
        ]
        if matrix:
            tables.append(matrix)
            parts.append(_table_to_markdown(matrix))
    return "\n".join(parts), tables


def _extract_pdf(raw_bytes: bytes) -> tuple[str, list[list[list[str]]]]:
    import pymupdf

    parts: list[str] = []
    tables: list[list[list[str]]] = []
    with pymupdf.open(stream=raw_bytes, filetype="pdf") as pdf:
        for page in pdf:
            parts.append(page.get_text("text"))
            if hasattr(page, "find_tables"):
                try:
                    found = page.find_tables()
                    for t in getattr(found, "tables", ()):
                        extracted = [
                            [(cell or "").strip() for cell in row]
                            for row in t.extract()
                            if row and any((cell or "").strip() for cell in row)
                        ]
                        if extracted:
                            tables.append(extracted)
                except Exception:
                    pass
    return "\n".join(parts), tables


def _render_structured_json(payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Đọc định dạng cây JSON có sẵn trong `data/structured/*.json` không làm rơi cấp Phần hay Điểm."""
    lines: list[str] = []
    if payload.get("name"):
        lines.append(str(payload["name"]))
    if payload.get("law_number"):
        lines.append(f"Luật số: {payload['law_number']}")

    def _emit_articles(articles: list[dict[str, Any]]) -> None:
        for art in articles:
            lines.append(f"Điều {art['number']}. {art.get('title', '')}".strip())
            if art.get("text"):
                lines.append(str(art["text"]))
            for cl in art.get("clauses", ()):
                lines.append(f"{cl['number']}. {cl.get('text', '')}".strip())
                for pt in cl.get("points", ()):
                    lines.append(f"{pt['number']}) {pt.get('text', '')}".strip())

    def _emit_chapters(chapters: list[dict[str, Any]]) -> None:
        for ch in chapters:
            lines.append(f"Chương {ch['number']}")
            if ch.get("title"):
                lines.append(str(ch["title"]))
            _emit_articles(ch.get("articles", []))
            for sec in ch.get("sections", []):
                lines.append(f"Mục {sec['number']}. {sec.get('title', '')}".strip())
                _emit_articles(sec.get("articles", []))

    _emit_articles(payload.get("articles", []))
    for part in payload.get("parts", []):
        lines.append(f"Phần {part['number']}. {part.get('title', '')}".strip())
        _emit_articles(part.get("articles", []))
        _emit_chapters(part.get("chapters", []))
    _emit_chapters(payload.get("chapters", []))

    hints = {"official_number": payload.get("law_number") or "", "title": payload.get("name") or ""}
    return "\n".join(lines), hints


def extract_document(
    source: Path | str | bytes,
    *,
    filename: str = "",
    source_format: str | None = None,
    raw_archive_dir: Path | str | None = None,
) -> ExtractedContent:
    """Bóc tách nội dung từ đường dẫn file hoặc mảng bytes cho HTML, DOCX, PDF, Markdown/TXT, JSON."""
    if isinstance(source, (Path, str)):
        path = Path(source)
        raw_bytes = path.read_bytes()
        effective_name = filename or path.name
        ext = (source_format or path.suffix).lower()
    else:
        raw_bytes = bytes(source)
        effective_name = filename or "memory_input.txt"
        ext = (source_format or Path(effective_name).suffix or ".txt").lower()

    if not ext.startswith("."):
        ext = f".{ext}"
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Định dạng tài liệu chưa được hỗ trợ: {ext!r} (hỗ trợ: {sorted(SUPPORTED_EXTENSIONS)})")

    sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
    archive_path = _archive_raw_bytes(raw_bytes, sha256_hex, effective_name, raw_archive_dir)

    hints: dict[str, Any] = {}
    tables: list[list[list[str]]] = []
    if ext in {".html", ".htm"}:
        text, tables, hints = _extract_html(raw_bytes)
    elif ext == ".docx":
        text, tables = _extract_docx(raw_bytes)
    elif ext == ".pdf":
        text, tables = _extract_pdf(raw_bytes)
    elif ext == ".json":
        payload = json.loads(raw_bytes.decode("utf-8"))
        text, hints = _render_structured_json(payload)
    else:
        text = raw_bytes.decode("utf-8", errors="replace")

    return ExtractedContent(
        raw_sha256=sha256_hex,
        text=text,
        source_format=ext.lstrip("."),
        tables=tables,
        raw_archive_path=archive_path,
        metadata_hints=hints,
    )
