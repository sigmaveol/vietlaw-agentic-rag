"""Bước 3 & 4 của Pipeline 10 bước: Làm sạch Unicode NFC và bóc tách siêu dữ liệu pháp quy cơ bản."""
from __future__ import annotations

import re
import unicodedata
from typing import Any

_HEADING_RE = re.compile(r"^\s*#{1,6}\s*")
_ANCHOR_RE = re.compile(r"^\s*<a\b[^>]*>\s*</a>\s*$", re.IGNORECASE)
_PAGE_COMMENT_RE = re.compile(r"^\s*<!--\s*page\s+\d+(?:\s+of\s+\d+)?\s*-->\s*$", re.IGNORECASE)
_PAGE_FOOTER_RE = re.compile(r"^\s*(?:Trang|Page)\s+\d+\s*(?:/\s*\d+)?\s*$", re.IGNORECASE)
_DECORATION_RE = re.compile(r"^[\\_\-=*.\s]{3,}$")
_MULTI_SPACE_RE = re.compile(r"[ \t\u00a0]+")

_OFFICIAL_NUMBER_RE = re.compile(
    r"(?:(?:Bộ\s+)?Luật\s+số|Nghị\s+định\s+số|Thông\s+tư\s+số|Số)\s*:\s*"
    r"([0-9]+(?:/[0-9]{4})?/[A-ZĐa-zđ0-9\-]+)",
    re.IGNORECASE,
)
_ISSUED_DATE_RE = re.compile(
    r"(?:Hà\s+Nội|TP\.?\s*Hồ\s+Chí\s+Minh|[A-ZÀ-Ỹ][\wÀ-ỹ\s]+)?,?\s*"
    r"ngày\s+(\d{1,2})\s+tháng\s+(\d{1,2})\s+năm\s+(\d{4})",
    re.IGNORECASE,
)
_EFFECTIVE_DATE_RE = re.compile(
    r"có\s+hiệu\s+lực\s+(?:thi\s+hành\s+)?(?:kể\s+)?từ\s+ngày\s+(\d{1,2})\s+tháng\s+(\d{1,2})\s+năm\s+(\d{4})",
    re.IGNORECASE,
)
_EFFECTIVE_SLASH_RE = re.compile(
    r"có\s+hiệu\s+lực\s+(?:thi\s+hành\s+)?(?:kể\s+)?từ\s+ngày\s+(\d{1,2})/(\d{1,2})/(\d{4})",
    re.IGNORECASE,
)
_TITLE_HEAD_RE = re.compile(
    r"^(BỘ\s+LUẬT|LUẬT|PHÁP\s+LỆNH|NGHỊ\s+QUYẾT|NGHỊ\s+ĐỊNH|THÔNG\s+TƯ(?:\s+LIÊN\s+TỊCH)?|QUYẾT\s+ĐỊNH|VĂN\s+BẢN\s+HỢP\s+NHẤT)\b(.*)$",
    re.IGNORECASE,
)
_AUTHORITY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("QUỐC HỘI", re.compile(r"\bQUỐC\s+HỘI\b", re.IGNORECASE)),
    ("ỦY BAN THƯỜNG VỤ QUỐC HỘI", re.compile(r"\bỦY\s+BAN\s+THƯỜNG\s+VỤ\s+QUỐC\s+HỘI\b", re.IGNORECASE)),
    ("CHÍNH PHỦ", re.compile(r"\bCHÍNH\s+PHỦ\b", re.IGNORECASE)),
    ("THỦ TƯỚNG CHÍNH PHỦ", re.compile(r"\bTHỦ\s+TƯỚNG\s+CHÍNH\s+PHỦ\b", re.IGNORECASE)),
    ("BỘ LAO ĐỘNG - THƯƠNG BINH VÀ XÃ HỘI", re.compile(r"\bBỘ\s+LAO\s+ĐỘNG\s*[-–]\s*THƯƠNG\s+BINH\s+VÀ\s+XÃ\s+HỘI\b", re.IGNORECASE)),
    ("BỘ CÔNG THƯƠNG", re.compile(r"\bBỘ\s+CÔNG\s+THƯƠNG\b", re.IGNORECASE)),
    ("BỘ KẾ HOẠCH VÀ ĐẦU TƯ", re.compile(r"\bBỘ\s+KẾ\s+HOẠCH\s+VÀ\s+ĐẦU\s+TƯ\b", re.IGNORECASE)),
    ("BỘ TƯ PHÁP", re.compile(r"\bBỘ\s+TƯ\s+PHÁP\b", re.IGNORECASE)),
    ("BỘ TÀI CHÍNH", re.compile(r"\bBỘ\s+TÀI\s+CHÍNH\b", re.IGNORECASE)),
    ("NGÂN HÀNG NHÀ NƯỚC VIỆT NAM", re.compile(r"\bNGÂN\s+HÀNG\s+NHÀ\s+NƯỚC\b", re.IGNORECASE)),
    ("TÒA ÁN NHÂN DÂN TỐI CAO", re.compile(r"\bTÒA\s+ÁN\s+NHÂN\s+DÂN\s+TỐI\s+CAO\b", re.IGNORECASE)),
    ("VĂN PHÒNG QUỐC HỘI", re.compile(r"\bVĂN\s+PHÒNG\s+QUỐC\s+HỘI\b", re.IGNORECASE)),
)


def clean_legal_line(raw_line: str) -> str:
    """Làm sạch một dòng văn bản pháp luật, giữ nguyên ký hiệu phân cấp và cặp ngoặc kép trích dẫn."""
    norm = unicodedata.normalize("NFC", raw_line or "").replace("\ufeff", "")
    stripped = norm.strip()
    if not stripped:
        return ""
    if _PAGE_COMMENT_RE.match(stripped) or _ANCHOR_RE.match(stripped) or _DECORATION_RE.match(stripped):
        return ""
    if _PAGE_FOOTER_RE.match(stripped):
        return ""
    # Giữ hàng bảng Markdown nếu bắt đầu bằng '|'
    if stripped.startswith("|") and stripped.endswith("|"):
        return _MULTI_SPACE_RE.sub(" ", stripped)
    line = _HEADING_RE.sub("", stripped)
    line = line.replace("\\*\\*", "").replace("**", "").replace("__", "")
    return _MULTI_SPACE_RE.sub(" ", line).strip()


def clean_legal_text(raw_text: str) -> str:
    """Chuẩn hóa toàn bộ văn bản pháp luật sang Unicode NFC, loại bỏ dòng nhiễu bố cục."""
    cleaned_lines: list[str] = []
    for raw in unicodedata.normalize("NFC", raw_text or "").splitlines():
        cleaned = clean_legal_line(raw)
        if cleaned:
            cleaned_lines.append(cleaned)
    return "\n".join(cleaned_lines)


def _to_iso(day: str, month: str, year: str) -> str | None:
    d, m, y = int(day), int(month), int(year)
    if not (1945 <= y <= 2100 and 1 <= m <= 12 and 1 <= d <= 31):
        return None
    return f"{y:04d}-{m:02d}-{d:02d}"


def make_doc_id(official_number: str, fallback_name: str = "DOC") -> str:
    """Sinh mã `doc_id` chuẩn, an toàn cho URL/chunk_id từ số hiệu pháp quy (vd `145/2020/NĐ-CP` -> `NDCP_2020_145`)."""
    cleaned = unicodedata.normalize("NFC", official_number or "").strip().upper().replace("Đ", "D")
    cleaned = unicodedata.normalize("NFKD", cleaned).encode("ascii", "ignore").decode("ascii")
    tokens = [t for t in re.split(r"[^A-Z0-9]+", cleaned) if t]
    if len(tokens) >= 3 and tokens[0].isdigit() and len(tokens[1]) == 4 and tokens[1].isdigit():
        num, year, suffix = tokens[0], tokens[1], "_".join(tokens[2:])
        return f"{suffix}_{year}_{num}"
    if tokens:
        joined = "_".join(tokens)
        return joined if any(c.isalpha() for c in joined) else f"DOC_{joined}"
    fb = unicodedata.normalize("NFKD", (fallback_name or "DOC").upper().replace("Đ", "D"))
    fb_ascii = re.sub(r"[^A-Z0-9]+", "_", fb.encode("ascii", "ignore").decode("ascii")).strip("_")
    return fb_ascii or "DOC_UNKNOWN"


def extract_basic_metadata(cleaned_text: str, *, fallback_title: str = "") -> dict[str, Any]:
    """Trích xuất số hiệu, ngày ban hành, ngày có hiệu lực, cơ quan ban hành và tiêu đề từ văn bản đã làm sạch."""
    lines = [ln.strip() for ln in (cleaned_text or "").splitlines() if ln.strip()]
    header_window = "\n".join(lines[:40])
    tail_window = "\n".join(lines[-45:])

    official_number = ""
    if m_num := _OFFICIAL_NUMBER_RE.search(header_window):
        official_number = m_num.group(1).strip()

    issued_date: str | None = None
    if m_iss := _ISSUED_DATE_RE.search(header_window):
        issued_date = _to_iso(m_iss.group(1), m_iss.group(2), m_iss.group(3))

    effective_date: str | None = None
    for window in (tail_window, cleaned_text):
        if m_eff := _EFFECTIVE_DATE_RE.search(window):
            effective_date = _to_iso(m_eff.group(1), m_eff.group(2), m_eff.group(3))
            break
        if m_eff_s := _EFFECTIVE_SLASH_RE.search(window):
            effective_date = _to_iso(m_eff_s.group(1), m_eff_s.group(2), m_eff_s.group(3))
            break

    issuing_authority = ""
    for auth_name, pattern in _AUTHORITY_PATTERNS:
        if pattern.search(header_window):
            issuing_authority = auth_name
            break

    title = ""
    for idx, ln in enumerate(lines[:35]):
        if m_title := _TITLE_HEAD_RE.match(ln):
            head_kind = m_title.group(1).strip()
            rest = m_title.group(2).strip()
            if rest and not rest.startswith(":"):
                title = f"{head_kind} {rest}".strip()
            elif idx + 1 < len(lines) and not lines[idx + 1].upper().startswith(("CĂN CỨ", "CHƯƠNG ", "PHẦN ", "ĐIỀU ")):
                title = f"{head_kind} {lines[idx + 1]}".strip()
            else:
                title = head_kind
            break

    return {
        "official_number": official_number,
        "title": title or fallback_title or "Văn bản pháp luật",
        "issuing_authority": issuing_authority,
        "issued_date": issued_date,
        "effective_date": effective_date,
    }
