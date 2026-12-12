"""Lọc đoạn văn bản theo khoảng hiệu lực tại một ngày, dùng chung cho BM25 (Python) và Chroma (where)."""
from datetime import date as _date

from src.ingestion.index import OPEN_END

ANY_DATE = "any"  # RQ4 "không lọc": lấy mọi phiên bản, kể cả văn bản đã hết hoặc chưa có hiệu lực
_INVALID_STATUSES = frozenset({
    "Hết hiệu lực",
    "Chưa có hiệu lực",
    "Ngưng hiệu lực",
    "NOT_YET_EFFECTIVE",
    "EXPIRED",
    "REPEALED",
    "SUSPENDED",
})


def check_date(value):
    """None, ANY_DATE hoặc ngày ISO đã chuẩn hóa; sai định dạng thì ValueError (ngày có thể do LLM trích ra)."""
    if value is None or value == ANY_DATE:
        return value
    return _date.fromisoformat(value).isoformat()


def _resolve_today(today):
    if today is None:
        return _date.today().isoformat()
    if today == ANY_DATE:
        raise ValueError("today phải là ngày ISO YYYY-MM-DD, không nhận 'any'")
    return check_date(today)


def is_valid_at(chunk, date=None, *, today=None):
    """Kiểm tra chunk có hiệu lực tại `date` hay không.

    Args:
        chunk: dict chứa `effective_date`, tùy chọn `expiry_date` và `validity_status`/`status`.
        date: ngày YYYY-MM-DD của sự việc; None kiểm tra hiệu lực hiện hành tại `today`; ANY_DATE nhận mọi phiên bản.
        today: ngày tham chiếu YYYY-MM-DD dùng thay ngày hệ thống khi `date=None` (phục vụ kiểm thử tất định).

    Returns:
        bool cho biết đoạn văn bản có đang có hiệu lực tại thời điểm xét hay không.

    Raises:
        ValueError: nếu `date` hoặc `today` không đúng định dạng ngày ISO.
    """
    if date == ANY_DATE:
        return True
    ref = _resolve_today(today) if date is None else check_date(date)
    # có thể xóa để đồng bộ với Chroma, 
    # nhưng giữ lại để lọc nhanh trên BM25 Python (không cần truy vấn cơ sở dữ liệu)
    if date is None:
        raw_status = chunk.get("validity_status") or chunk.get("status")
        if isinstance(raw_status, str):
            norm_status = raw_status.strip()
            if norm_status in _INVALID_STATUSES or norm_status.upper() in _INVALID_STATUSES:
                return False
    eff = chunk.get("effective_date")
    if not eff:
        return False
    expiry = chunk.get("expiry_date")
    return eff <= ref and (expiry is None or ref < expiry)


def chroma_where(date=None, *, today=None):
    """Điều kiện `where` của Chroma cho khoảng hiệu lực tại `date` (None: hiện hành tại `today`; ANY_DATE: trả None).

    Args:
        date: ngày YYYY-MM-DD; None lọc văn bản đang có hiệu lực tại `today`; ANY_DATE không lọc.
        today: ngày tham chiếu YYYY-MM-DD dùng thay ngày hệ thống khi `date=None`.

    Returns:
        Biểu thức lọc `$and` trên `effective_from`/`effective_to`, hoặc None khi `date == ANY_DATE`.

    Raises:
        ValueError: nếu `date` hoặc `today` không đúng định dạng ngày ISO.
    """
    if date == ANY_DATE:
        return None
    ref = _resolve_today(today) if date is None else check_date(date)
    d = int(ref.replace("-", ""))
    return {"$and": [{"effective_from": {"$lte": d}}, {"effective_to": {"$gt": d}}]}
