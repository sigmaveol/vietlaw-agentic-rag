"""Phân cấp ngoại lệ nghiệp vụ thống nhất cho nền tảng hỏi đáp pháp luật `vn-legal-qa`.

Thiết kế một cây ngoại lệ gốc `LegalPlatformError` giúp tầng giao vận (FastAPI REST/SSE,
NiceGUI client) và tiến trình nền bắt lỗi đa hình theo ngữ nghĩa nghiệp vụ thay vì để lọt
ngoại lệ hạ tầng thô ra phía người dùng, đồng thời đính kèm mã lỗi chuẩn hóa (`code`) và
ngữ cảnh có cấu trúc (`details`) phục vụ ghi log truy vết an toàn.
"""
from __future__ import annotations

from typing import Any


class LegalPlatformError(Exception):
    """Ngoại lệ cơ sở cho mọi lỗi nghiệp vụ và hạ tầng có kiểm soát của nền tảng."""

    default_code: str = "LEGAL_PLATFORM_ERROR"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Khởi tạo ngoại lệ nền tảng kèm mã định danh và ngữ cảnh bổ trợ.

        Args:
            message: Thông báo lỗi tiếng Việt rõ nghĩa để ghi log hoặc chuyển đổi sang phản hồi API.
            code: Mã lỗi định danh ổn định cho máy đọc; mặc định lấy `default_code` của lớp con.
            details: Từ điển ngữ cảnh bổ sung (tuyệt đối không truyền khóa bí mật vào đây).
        """
        super().__init__(message)
        self.message: str = message
        self.code: str = code or self.default_code
        self.details: dict[str, Any] = dict(details) if details else {}


class ConfigurationError(LegalPlatformError):
    """Thiếu hoặc sai cấu hình môi trường bắt buộc khi kích hoạt thành phần cần xác thực."""

    default_code: str = "CONFIGURATION_ERROR"


class CorpusNotReadyError(LegalPlatformError):
    """Kho văn bản hoặc chỉ mục truy xuất chưa được khởi tạo hoặc lệch phiên bản với dữ liệu gốc."""

    default_code: str = "CORPUS_NOT_READY"


class InvalidLegalDateError(LegalPlatformError):
    """Mốc thời gian pháp lý sai định dạng chuẩn ISO YYYY-MM-DD hoặc khoảng hiệu lực mâu thuẫn."""

    default_code: str = "INVALID_LEGAL_DATE"


class UpstreamLLMError(LegalPlatformError):
    """Dịch vụ mô hình ngôn ngữ phía trên quá tải, hết hạn mức hoặc trả phản hồi không hợp lệ."""

    default_code: str = "UPSTREAM_LLM_ERROR"


class ValidationGateError(LegalPlatformError):
    """Văn bản hoặc đơn vị pháp lý không vượt qua cổng kiểm định chất lượng trước khi nạp chỉ mục."""

    default_code: str = "VALIDATION_GATE_FAILED"


class SyncConnectorError(LegalPlatformError):
    """Lỗi thu thập, bóc tách hoặc đối chiếu toàn vẹn từ nguồn dữ liệu pháp luật chính thống."""

    default_code: str = "SYNC_CONNECTOR_ERROR"


__all__ = [
    "LegalPlatformError",
    "ConfigurationError",
    "CorpusNotReadyError",
    "InvalidLegalDateError",
    "UpstreamLLMError",
    "ValidationGateError",
    "SyncConnectorError",
]
