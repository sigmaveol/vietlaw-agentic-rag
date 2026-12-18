"""Bộ định tuyến hai tầng (Two-Tier Fast Router) giảm lượt gọi LLM và chống Prompt Stuffing (`TASK-014`).

- **Tier 1 (`fast_pre_route`)**: nhận diện tất định trong `< 1 ms` (0 lượt gọi LLM) các câu hỏi tra cứu
  đích danh Điều + Văn bản (`direct`) hoặc nằm ngoài 4 lĩnh vực hỗ trợ một cách rõ ràng (`out_of_scope`),
  đồng thời trích xuất mốc ngày sự việc chuẩn ISO `YYYY-MM-DD`. Khi câu hỏi mơ hồ, trả `None` để chuyển sang Tier 2.
- **Tier 2 (`select_candidate_laws`)**: khi danh mục văn bản mở rộng vượt quá `max_laws` (ví dụ hàng trăm Nghị định/Thông tư),
  lọc giữ các bộ luật nền tảng cùng top văn bản khớp từ khóa nhất trước khi truyền vào `prompts.route_messages`,
  giải quyết triệt để `DEBT-02` mà **không sửa đổi file đóng băng `src/generation/prompts.py`**.
"""
from __future__ import annotations

from datetime import date
import re
import unicodedata
from typing import Any

_WORD_RE = re.compile(r"\w+", re.UNICODE)
_ARTICLE_RE = re.compile(r"\bđiều\s+(\d+[a-z]?)\b", re.IGNORECASE)
_ISO_DATE_RE = re.compile(r"\b(19\d{2}|20\d{2})-(\d{1,2})-(\d{1,2})\b")
_DMY_SLASH_RE = re.compile(r"(?:\bngày\s+)?(\d{1,2})[/-](\d{1,2})[/-](19\d{2}|20\d{2})\b", re.IGNORECASE)
_DMY_TEXT_RE = re.compile(
    r"\bngày\s+(\d{1,2})\s+tháng\s+(\d{1,2})\s+năm\s+(19\d{2}|20\d{2})\b",
    re.IGNORECASE,
)
_MY_RE = re.compile(r"\btháng\s+(\d{1,2})(?:\s+năm|\s*[/-]\s*)(19\d{2}|20\d{2})\b", re.IGNORECASE)
_BARE_YEAR_EVENT_RE = re.compile(
    r"\b(?:vào\s+năm|trong\s+năm|hồi\s+năm|cuối\s+năm|đầu\s+năm|trước\s+năm|thời\s+điểm\s+năm|năm\s+ngoái)\s*(19\d{2}|20\d{2})?\b",
    re.IGNORECASE,
)

_CORE_LAW_IDS = frozenset({"BLDS2015", "BLLD2019", "BLLD2012", "LDN2020", "LTM2005"})

_LAW_SYNONYMS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("BLDS2015", ("bộ luật dân sự 2015", "blds 2015", "blds2015", "91/2015/qh13")),
    ("BLLD2019", ("bộ luật lao động 2019", "bllđ 2019", "blld 2019", "blld2019", "45/2019/qh14")),
    ("BLLD2012", ("bộ luật lao động 2012", "bllđ 2012", "blld 2012", "blld2012", "10/2012/qh13")),
    ("LDN2020", ("luật doanh nghiệp 2020", "ldn 2020", "ldn2020", "59/2020/qh14")),
    ("LTM2005", ("luật thương mại 2005", "ltm 2005", "ltm2005", "36/2005/qh11")),
)

_OUT_OF_SCOPE_PHRASES: tuple[str, ...] = (
    "bộ luật hình sự",
    "tội giết người",
    "tội trộm cắp",
    "tội cướp giật",
    "tội đánh bạc",
    "đi tù bao nhiêu năm",
    "án tù chung thân",
    "vượt đèn đỏ phạt",
    "nồng độ cồn xe máy",
    "tước bằng lái xe",
    "luật giao thông đường bộ",
    "luật hôn nhân và gia đình",
    "giành quyền nuôi con khi ly hôn",
    "thủ tục ly hôn đơn phương",
)

_IN_SCOPE_GUARDS: tuple[str, ...] = (
    "dân sự",
    "hợp đồng",
    "bồi thường",
    "thừa kế",
    "ủy quyền",
    "chậm trả",
    "lãi suất",
    "đặt cọc",
    "thế chấp",
    "cầm cố",
    "bảo lãnh",
    "thời hiệu",
    "lao động",
    "tiền lương",
    "thử việc",
    "nghỉ hằng năm",
    "nghỉ phép",
    "làm thêm giờ",
    "thai sản",
    "sa thải",
    "đơn phương chấm dứt",
    "trợ cấp thôi việc",
    "bảo hiểm xã hội",
    "doanh nghiệp",
    "công ty",
    "cổ phần",
    "cổ đông",
    "vốn điều lệ",
    "thành viên góp vốn",
    "giải thể",
    "thương mại",
    "nhượng quyền",
    "khuyến mại",
    "đại lý",
    "mua bán hàng hóa",
    "môi giới",
    "ủy thác",
    "đấu giá",
    "giám định",
)


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").strip().lower().split())


def _valid_iso(year: int, month: int, day: int) -> str | None:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def extract_vietnamese_event_date(question: str) -> str | None:
    """Trích xuất ngày sự việc rõ ràng từ câu hỏi tiếng Việt sang chuẩn `YYYY-MM-DD`."""
    norm = _norm(question)
    if m := _ISO_DATE_RE.search(norm):
        return _valid_iso(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    if m := _DMY_TEXT_RE.search(norm):
        return _valid_iso(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    if m := _DMY_SLASH_RE.search(norm):
        return _valid_iso(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    if m := _MY_RE.search(norm):
        return _valid_iso(int(m.group(2)), int(m.group(1)), 1)
    return None


def _match_explicit_law_id(norm_q: str, laws: dict[str, Any]) -> str | None:
    compact_q = re.sub(r"[\s\-_.]", "", norm_q).upper().replace("Đ", "D")
    for law_id, patterns in _LAW_SYNONYMS:
        if law_id in laws and any(p in norm_q for p in patterns):
            return law_id
    for law_id, meta in laws.items():
        clean_key = re.sub(r"[\s\-_.]", "", str(law_id)).upper().replace("Đ", "D")
        if len(clean_key) >= 5 and clean_key in compact_q:
            return law_id
        doc_title = _norm(str(meta.get("document") or meta.get("title") or ""))
        if doc_title and len(doc_title) >= 10 and doc_title in norm_q:
            return law_id
    return None


def fast_pre_route(question: str, laws: dict[str, Any]) -> dict[str, Any] | None:
    """Định tuyến nhanh không cần LLM cho các câu hỏi `direct` hoặc `out_of_scope` rõ ràng (< 1 ms).

    Returns:
        Từ điển `{"route_type", "event_date", "direct_ref"}` nếu đạt độ chắc chắn cao;
        `None` nếu câu hỏi tình huống hoặc có yếu tố thời gian mơ hồ cần LLM phân tích.
    """
    norm_q = _norm(question)
    if not norm_q:
        return None

    # 1. Phát hiện câu hỏi chắc chắn ngoài phạm vi 4 lĩnh vực (Hình sự / Giao thông / Hôn nhân gia đình thuần túy)
    if any(p in norm_q for p in _OUT_OF_SCOPE_PHRASES) and not any(g in norm_q for g in _IN_SCOPE_GUARDS):
        return {"route_type": "out_of_scope", "event_date": None, "direct_ref": None}

    # 2. Phát hiện câu hỏi tra cứu trực tiếp Điều + mã/tên Văn bản cụ thể có trong kho
    art_matches = list(_ARTICLE_RE.finditer(norm_q))
    if len(art_matches) == 1 and not _BARE_YEAR_EVENT_RE.search(norm_q):
        law_id = _match_explicit_law_id(norm_q, laws)
        if law_id is not None:
            article_num = art_matches[0].group(1).lower()
            event_date = extract_vietnamese_event_date(norm_q)
            return {
                "route_type": "direct",
                "event_date": event_date,
                "direct_ref": {"law_id": law_id, "article": article_num},
            }

    # 3. Câu hỏi tình huống rõ ràng thuộc 4 lĩnh vực hỗ trợ và không có mốc thời gian/Điều mơ hồ -> 0 LLM (< 1 ms)
    if not art_matches and not _BARE_YEAR_EVENT_RE.search(norm_q):
        has_domain_signal = any(g in norm_q for g in _IN_SCOPE_GUARDS) or (_match_explicit_law_id(norm_q, laws) is not None)
        if has_domain_signal:
            return {
                "route_type": "situational",
                "event_date": extract_vietnamese_event_date(norm_q),
                "direct_ref": None,
            }

    return None


def select_candidate_laws(
    question: str,
    laws: dict[str, Any],
    *,
    max_laws: int = 15,
) -> dict[str, Any]:
    """Chọn tập văn bản ứng viên gọn nhất truyền vào `prompts.route_messages` khi kho mở rộng > `max_laws`."""
    if len(laws) <= max_laws:
        return laws

    q_words = {w.lower() for w in _WORD_RE.findall(question or "") if len(w) > 1}
    scored: list[tuple[int, str]] = []
    for law_id, meta in laws.items():
        is_core = 1000 if law_id in _CORE_LAW_IDS else 0
        haystack = f"{law_id} {meta.get('document', '')} {meta.get('title', '')} {meta.get('scope', '')}".lower()
        doc_words = set(_WORD_RE.findall(haystack))
        overlap = len(q_words & doc_words)
        scored.append((is_core + overlap, law_id))

    scored.sort(key=lambda item: (-item[0], item[1]))
    chosen_ids = {law_id for _, law_id in scored[:max_laws]}
    # Giữ nguyên thứ tự khóa gốc trong `laws` để prompt ổn định, tối ưu tỷ lệ trúng cache đĩa của LLM
    return {k: v for k, v in laws.items() if k in chosen_ids}
