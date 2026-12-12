"""Gói nền tảng cốt lõi `src.core` cung cấp cấu hình, ghi log an toàn, ngoại lệ và sao lưu toàn vẹn."""
from __future__ import annotations

from src.core.backup import MANIFEST_FILENAME, backup_files, compute_sha256, restore_backup
from src.core.config import ENV_FILE, PROJECT_ROOT, REDACTED_MASK, Settings, get_settings
from src.core.exceptions import (
    ConfigurationError,
    CorpusNotReadyError,
    InvalidLegalDateError,
    LegalPlatformError,
    SyncConnectorError,
    UpstreamLLMError,
    ValidationGateError,
)
from src.core.logging import (
    DEFAULT_REQUEST_ID,
    REDACTED_TOKEN,
    RequestContextFilter,
    SafeStructuredFormatter,
    get_request_id,
    redact_secrets,
    request_id_context,
    request_id_var,
    set_request_id,
    setup_logging,
)

__all__ = [
    "PROJECT_ROOT",
    "ENV_FILE",
    "REDACTED_MASK",
    "Settings",
    "get_settings",
    "LegalPlatformError",
    "ConfigurationError",
    "CorpusNotReadyError",
    "InvalidLegalDateError",
    "UpstreamLLMError",
    "ValidationGateError",
    "SyncConnectorError",
    "DEFAULT_REQUEST_ID",
    "REDACTED_TOKEN",
    "request_id_var",
    "get_request_id",
    "set_request_id",
    "request_id_context",
    "redact_secrets",
    "RequestContextFilter",
    "SafeStructuredFormatter",
    "setup_logging",
    "MANIFEST_FILENAME",
    "compute_sha256",
    "backup_files",
    "restore_backup",
]
