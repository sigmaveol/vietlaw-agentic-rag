"""Kiểm thử gói nền tảng `src.core`: Settings, Structured Logging/Redaction, Exceptions và Backup/Restore."""
from __future__ import annotations

import io
import json
import logging
from pathlib import Path

import pytest

from src.core import (
    ConfigurationError,
    CorpusNotReadyError,
    InvalidLegalDateError,
    LegalPlatformError,
    MANIFEST_FILENAME,
    REDACTED_MASK,
    REDACTED_TOKEN,
    Settings,
    SyncConnectorError,
    UpstreamLLMError,
    ValidationGateError,
    backup_files,
    compute_sha256,
    get_request_id,
    get_settings,
    redact_secrets,
    request_id_context,
    restore_backup,
    setup_logging,
)


def test_settings_defaults_allow_offline_init_and_mask_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings khởi tạo không cần API key và luôn che khóa khi in repr/str."""
    monkeypatch.setenv("LLM_API_KEY", "sk-super-secret-key-123456")
    monkeypatch.setenv("JUDGE_API_KEY", "gsk_judge_secret_token_999999")
    monkeypatch.setenv("API_URL", "http://localhost:8000///")
    get_settings.cache_clear()

    s = Settings(_env_file=None)
    assert s.api_url == "http://localhost:8000"
    assert s.database_url == "sqlite:///data/legal_platform.db"
    rendered = repr(s)
    assert "sk-super-secret-key-123456" not in rendered
    assert "gsk_judge_secret_token_999999" not in rendered
    assert REDACTED_MASK in rendered

    creds = s.require_llm_credentials("LLM")
    assert creds["api_key"] == "sk-super-secret-key-123456"
    get_settings.cache_clear()


def test_require_llm_credentials_raises_configuration_error_when_missing() -> None:
    """Khi thiếu khóa mà gọi require_llm_credentials phải ném ConfigurationError có danh sách biến thiếu."""
    s = Settings(_env_file=None, llm_api_key="", judge_api_key="")
    with pytest.raises(ConfigurationError) as exc_info:
        s.require_llm_credentials("LLM")
    assert "LLM_API_KEY" in exc_info.value.message
    assert exc_info.value.code == "CONFIGURATION_ERROR"
    assert exc_info.value.details["missing"] == ["LLM_API_KEY"]


def test_exception_hierarchy_inherits_from_legal_platform_error() -> None:
    """Mọi ngoại lệ nghiệp vụ kế thừa từ LegalPlatformError kèm mã code định danh ổn định."""
    subclasses = [
        ConfigurationError,
        CorpusNotReadyError,
        InvalidLegalDateError,
        UpstreamLLMError,
        ValidationGateError,
        SyncConnectorError,
    ]
    for cls in subclasses:
        err = cls("Thông báo lỗi thử nghiệm", details={"step": "unit"})
        assert isinstance(err, LegalPlatformError)
        assert err.code == cls.default_code
        assert err.details == {"step": "unit"}


def test_structured_logging_injects_request_id_and_redacts_api_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bản ghi log tự đính request_id từ ContextVar và che mọi dạng khóa bí mật."""
    monkeypatch.setenv("CUSTOM_API_KEY", "my_env_secret_value_7890")
    buf = io.StringIO()
    setup_logging("INFO", stream=buf)
    logger = logging.getLogger("vn_legal_qa.test_core")

    with request_id_context("req-abc-001"):
        assert get_request_id() == "req-abc-001"
        logger.info(
            "Gọi upstream với api_key=AIzaSySecretKey1234567890 và Bearer tok_9876543210, env=my_env_secret_value_7890"
        )

    assert get_request_id() == "-"
    output = buf.getvalue()
    assert "[request_id=req-abc-001]" in output
    assert "AIzaSySecretKey1234567890" not in output
    assert "tok_9876543210" not in output
    assert "my_env_secret_value_7890" not in output
    assert REDACTED_TOKEN in output
    assert redact_secrets("https://x.test?key=abc123456") == f"https://x.test?key={REDACTED_TOKEN}"


def test_backup_and_restore_roundtrip_verifies_sha256(tmp_path: Path) -> None:
    """Chu trình backup_files -> sửa/xóa -> restore_backup khôi phục đúng bit-for-bit và phát hiện hỏng SHA-256."""
    f1 = tmp_path / "src" / "mod.py"
    f2 = tmp_path / "data" / "note.txt"
    f1.parent.mkdir(parents=True)
    f2.parent.mkdir(parents=True)
    f1.write_bytes(b"print('hello')\r\n")
    f2.write_text("Nội dung tiếng Việt", encoding="utf-8")

    sha1 = compute_sha256(f1)
    sha2 = compute_sha256(f2)

    bdir = backup_files("TASK-TEST", ["src/mod.py", "data/note.txt"], root=tmp_path, timestamp="20261207_0600")
    manifest = json.loads((bdir / MANIFEST_FILENAME).read_text(encoding="utf-8"))
    assert manifest["file_count"] == 2

    # Giả lập xóa file f2 và ghi đè file f1
    f1.write_text("corrupted", encoding="utf-8")
    f2.unlink()

    restored = restore_backup(bdir, root=tmp_path)
    assert len(restored) == 2
    assert compute_sha256(f1) == sha1
    assert compute_sha256(f2) == sha2

    # Giả lập bản sao lưu bị sửa đổi lệch kích thước -> restore_backup từ chối ngay ở bước kiểm tra size
    (bdir / "src" / "mod.py").write_text("tampered", encoding="utf-8")
    with pytest.raises(ValueError, match="MANIFEST"):
        restore_backup(bdir, root=tmp_path)

    # Giả lập sửa đổi đúng 16 bytes như bản gốc nhưng khác nội dung -> restore_backup bắt đúng lỗi SHA-256
    (bdir / "src" / "mod.py").write_bytes(b"print('hellX')\r\n")
    with pytest.raises(ValueError, match="SHA-256"):
        restore_backup(bdir, root=tmp_path)
