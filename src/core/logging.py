"""Cấu hình ghi log có cấu trúc, gắn `request_id` theo ngữ cảnh bất đồng bộ và che khóa bí mật.

Sử dụng `contextvars.ContextVar` thay vì biến cục bộ theo luồng (`threading.local`) để khi hệ thống
phục vụ đồng thời nhiều truy vấn bất đồng bộ (FastAPI + SSE streaming), mỗi tác vụ con vẫn giữ đúng
`request_id` riêng biệt. Mọi bản ghi log và stack trace ngoại lệ đều đi qua bộ lọc che `API_KEY`
trước khi xuất ra luồng ghi hoặc bộ thu thập kiểm thử.
"""
from __future__ import annotations

import logging
import os
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Any

REDACTED_TOKEN: str = "[REDACTED]"
DEFAULT_REQUEST_ID: str = "-"
DEFAULT_LOG_FORMAT: str = (
    "%(asctime)s | %(levelname)-8s | %(name)s | [request_id=%(request_id)s] %(message)s"
)
DEFAULT_DATE_FORMAT: str = "%Y-%m-%d %H:%M:%S"

# Biến ngữ cảnh lưu mã định danh truy vấn hiện hành, cô lập an toàn giữa các coroutine đồng thời.
request_id_var: ContextVar[str] = ContextVar("request_id", default=DEFAULT_REQUEST_ID)

_KEY_VALUE_SECRET_RE = re.compile(
    r"""(?ix)
    (
        ["']?
        (?:[a-z0-9_]*api[_-]?key | secret[_-]?key | auth[_-]?token | access[_-]?token)
        ["']?
        \s*[:=]\s*
        ["']?
    )
    (?!\[REDACTED\])
    ([^"'\s,;&}\]]+)
    (["']?)
    """
)
_URL_QUERY_KEY_RE = re.compile(r"(?i)([?&](?:api_)?key=)(?!\[REDACTED\])([^&\s\"']+)")
_BEARER_TOKEN_RE = re.compile(r"(?i)\b(Bearer\s+)(?!\[REDACTED\])([A-Za-z0-9._~+/=-]{8,})")
_PROVIDER_TOKEN_RE = re.compile(
    r"\b(?:AIza[0-9A-Za-z_-]{12,}|sk-(?:proj-|svcacct-)?[0-9A-Za-z_-]{12,}|gsk_[0-9A-Za-z_-]{12,})\b"
)


def get_request_id() -> str:
    """Lấy `request_id` của ngữ cảnh thực thi hiện tại (`'-'` nếu nằm ngoài phạm vi request)."""
    value = request_id_var.get()
    return value if value else DEFAULT_REQUEST_ID


def set_request_id(request_id: str | None = None) -> Token[str]:
    """Gán `request_id` cho ngữ cảnh hiện tại; tự sinh mã ngắn 12 ký tự hex nếu không truyền."""
    clean_id = (request_id or "").strip() or uuid.uuid4().hex[:12]
    return request_id_var.set(clean_id)


@contextmanager
def request_id_context(request_id: str | None = None) -> Iterator[str]:
    """Quản lý vòng đời `request_id` trong khối `with`, tự hoàn trả ngữ cảnh cũ khi thoát khối."""
    token = set_request_id(request_id)
    try:
        yield request_id_var.get()
    finally:
        request_id_var.reset(token)


def redact_secrets(text: str) -> str:
    """Che mọi chuỗi khóa bí mật (`API_KEY`, Bearer token, khóa nhà cung cấp) xuất hiện trong văn bản.

    Kết hợp cả nhận diện theo mẫu cú pháp lẫn đối chiếu giá trị thực của các biến môi trường `*_API_KEY`
    đang nạp trong tiến trình để chặn rò rỉ ngay cả khi lập trình viên vô tình in thẳng giá trị khóa.
    """
    if not text:
        return text

    sanitized = _KEY_VALUE_SECRET_RE.sub(rf"\1{REDACTED_TOKEN}\3", text)
    sanitized = _URL_QUERY_KEY_RE.sub(rf"\1{REDACTED_TOKEN}", sanitized)
    sanitized = _BEARER_TOKEN_RE.sub(rf"\1{REDACTED_TOKEN}", sanitized)
    sanitized = _PROVIDER_TOKEN_RE.sub(REDACTED_TOKEN, sanitized)

    for env_name, env_val in os.environ.items():
        upper_name = env_name.upper()
        if upper_name.endswith("API_KEY") or upper_name in {"API_KEY", "SECRET_KEY", "AUTH_TOKEN"}:
            secret = (env_val or "").strip()
            if len(secret) >= 4 and secret in sanitized:
                sanitized = sanitized.replace(secret, REDACTED_TOKEN)

    return sanitized


def _enrich_and_sanitize_record(record: logging.LogRecord) -> logging.LogRecord:
    """Đính kèm `request_id` từ `ContextVar` và khử khóa bí mật trực tiếp trên `LogRecord`."""
    existing_req_id = getattr(record, "request_id", None)
    if not existing_req_id or existing_req_id == DEFAULT_REQUEST_ID:
        record.request_id = get_request_id()

    try:
        rendered = record.getMessage()
    except Exception:
        rendered = f"{record.msg} {record.args}"

    record.msg = redact_secrets(rendered)
    record.args = ()
    if record.exc_text:
        record.exc_text = redact_secrets(record.exc_text)
    return record


class RequestContextFilter(logging.Filter):
    """Bộ lọc bảo đảm mọi `LogRecord` đi qua handler đều có `request_id` và đã được che khóa."""

    def filter(self, record: logging.LogRecord) -> bool:
        _enrich_and_sanitize_record(record)
        return True


class SafeStructuredFormatter(logging.Formatter):
    """Bộ định dạng log chuẩn hóa trường `request_id` và quét che khóa trên cả traceback ngoại lệ."""

    def format(self, record: logging.LogRecord) -> str:
        if not hasattr(record, "request_id"):
            record.request_id = get_request_id()
        formatted = super().format(record)
        return redact_secrets(formatted)


def _install_record_factory() -> None:
    """Cài đặt nhà máy tạo `LogRecord` một lần duy nhất để hỗ trợ cả các handler ngoài như `pytest caplog`."""
    current_factory = logging.getLogRecordFactory()
    if getattr(current_factory, "_vn_legal_qa_wrapped", False):
        return

    def _safe_record_factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = current_factory(*args, **kwargs)
        return _enrich_and_sanitize_record(record)

    setattr(_safe_record_factory, "_vn_legal_qa_wrapped", True)
    logging.setLogRecordFactory(_safe_record_factory)


def _resolve_level(level: str | int) -> int:
    """Chuyển đổi tên mức log chuỗi hoặc số nguyên sang hằng số chuẩn của `logging`."""
    if isinstance(level, int):
        return level
    normalized = str(level).strip().upper()
    resolved = logging.getLevelName(normalized)
    if isinstance(resolved, int):
        return resolved
    raise ValueError(f"Mức độ ghi log không hợp lệ: {level!r}")


def setup_logging(
    level: str | int = "INFO",
    *,
    stream: Any = None,
    fmt: str = DEFAULT_LOG_FORMAT,
) -> logging.Logger:
    """Thiết lập cấu hình ghi log chuẩn cho toàn ứng dụng một cách lũy đẳng (idempotent).

    Chỉ thay thế handler do chính `vn-legal-qa` quản lý thay vì xóa trắng `root.handlers`,
    nhờ đó không làm mất handler thu thập log của `pytest` (`caplog`) khi gọi trong kiểm thử.

    Args:
        level: Mức độ ghi log tối thiểu (`"DEBUG"`, `"INFO"`, `"WARNING"`, `"ERROR"`, `"CRITICAL"` hoặc `int`).
        stream: Luồng xuất tùy chọn (ví dụ `io.StringIO` khi kiểm thử); mặc định dùng `sys.stderr`.
        fmt: Chuỗi định dạng bản ghi log có chứa `%(request_id)s`.

    Returns:
        Đối tượng root `logging.Logger` đã được cấu hình.
    """
    numeric_level = _resolve_level(level)
    _install_record_factory()

    root_logger = logging.getLogger()
    root_logger.setLevel(numeric_level)

    for existing in list(root_logger.handlers):
        if getattr(existing, "_vn_legal_qa_managed", False):
            root_logger.removeHandler(existing)

    handler = logging.StreamHandler(stream)
    handler.setLevel(numeric_level)
    handler.addFilter(RequestContextFilter())
    handler.setFormatter(SafeStructuredFormatter(fmt=fmt, datefmt=DEFAULT_DATE_FORMAT))
    setattr(handler, "_vn_legal_qa_managed", True)
    root_logger.addHandler(handler)

    return root_logger


__all__ = [
    "REDACTED_TOKEN",
    "DEFAULT_REQUEST_ID",
    "DEFAULT_LOG_FORMAT",
    "request_id_var",
    "get_request_id",
    "set_request_id",
    "request_id_context",
    "redact_secrets",
    "RequestContextFilter",
    "SafeStructuredFormatter",
    "setup_logging",
]
