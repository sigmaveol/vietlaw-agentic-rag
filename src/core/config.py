"""Quản lý cấu hình tập trung, an toàn kiểu dữ liệu cho cả nền tảng v1 và v2.

Tách biệt việc nạp biến môi trường/file `.env` khỏi việc kiểm tra khóa xác thực bắt buộc:
khi khởi tạo `Settings()`, `llm_api_key` và `judge_api_key` được phép để trống để toàn bộ
bộ kiểm thử ngoại tuyến (`pytest`), truy xuất cục bộ và chế độ dự phòng giao diện (`UI fallback`)
luôn hoạt động không cần khóa. Chỉ khi thực sự kích hoạt client gọi LLM, tầng dịch vụ mới gọi
`settings.require_llm_credentials(prefix)` để kiểm tra chặt và ném `ConfigurationError` rõ nghĩa.
"""
from __future__ import annotations

import os
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.core.exceptions import ConfigurationError

PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]
ENV_FILE: Path = PROJECT_ROOT / ".env"
REDACTED_MASK: str = "***REDACTED***"
_SECRET_FIELD_NAMES: frozenset[str] = frozenset({"llm_api_key", "judge_api_key", "neo4j_password"})


class Settings(BaseSettings):
    """Cấu hình hợp nhất của hệ thống `vn-legal-qa` đọc từ biến môi trường và `.env` gốc dự án."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Đường dẫn & lưu trữ cốt lõi
    project_root: Path = Field(default=PROJECT_ROOT)
    database_url: str = Field(default="sqlite:///data/legal_platform.db")
    chroma_dir: Path = Field(default=PROJECT_ROOT / "chroma_db")
    cache_dir: Path = Field(default=PROJECT_ROOT / ".cache")

    # Cấu hình LLM cho tác tử hỏi đáp (mặc định tương thích Gemini OpenAI-compatible endpoint)
    llm_base_url: str = Field(default="https://generativelanguage.googleapis.com/v1beta/openai/")
    llm_api_key: str = Field(default="")
    llm_model: str = Field(default="gemini-3.1-flash-lite")
    llm_min_interval: float = Field(default=0.5, ge=0.0)
    llm_max_retries: int = Field(default=8, ge=0)

    # Cấu hình LLM độc lập cho bộ chấm đánh giá (Groq / nhà cung cấp thứ hai)
    judge_base_url: str = Field(default="https://api.groq.com/openai/v1")
    judge_api_key: str = Field(default="")
    judge_model: str = Field(default="openai/gpt-oss-120b")
    judge_min_interval: float = Field(default=12.0, ge=0.0)

    # Cấu hình giao vận API & giao diện người dùng NiceGUI
    api_url: str = Field(default="http://localhost:8000")
    frontend_host: str = Field(default="127.0.0.1")
    frontend_port: int = Field(default=8080, ge=1, le=65535)
    api_timeout: float = Field(default=180.0, gt=0.0)
    ui_local_fallback: bool = Field(default=True)

    # Tham số vận hành tự động & tối ưu suy luận v2
    sync_interval_minutes: int = Field(default=60, ge=1)
    grade_skip_threshold: float = Field(default=0.85, ge=0.0, le=1.0)

    # Cấu hình tùy chọn kết nối Neo4j (Aura hoặc Local) lưu trữ Đồ thị Tri thức
    neo4j_uri: str = Field(default="")
    neo4j_username: str = Field(default="")
    neo4j_password: str = Field(default="")
    neo4j_database: str = Field(default="neo4j")

    @field_validator("api_url", mode="before")
    @classmethod
    def _normalize_api_url(cls, value: Any) -> Any:
        """Chuẩn hóa URL máy chủ API bỏ dấu `/` cuối để ghép đường dẫn endpoint nhất quán."""
        if isinstance(value, str):
            return value.strip().rstrip("/")
        return value

    def __repr_args__(self) -> Iterable[tuple[str | None, Any]]:
        """Che giá trị khóa bí mật khi in `repr(settings)` hoặc `str(settings)` vào log."""
        for name, value in super().__repr_args__():
            if name in _SECRET_FIELD_NAMES and value:
                yield name, REDACTED_MASK
            else:
                yield name, value

    def require_llm_credentials(self, prefix: str = "LLM") -> dict[str, str]:
        """Xác minh bộ ba thông tin kết nối (`BASE_URL`, `API_KEY`, `MODEL`) khi thực sự gọi LLM.

        Args:
            prefix: Tiền tố cấu hình (`"LLM"` cho tác tử chính, `"JUDGE"` cho bộ chấm, hoặc tiền tố tùy chỉnh).

        Returns:
            Từ điển `{"base_url": ..., "api_key": ..., "model": ...}` đã cắt khoảng trắng thừa.

        Raises:
            ConfigurationError: Nếu thiếu bất kỳ trường nào trong `BASE_URL`, `API_KEY`, `MODEL`.
        """
        norm_prefix = (prefix or "").strip().upper()
        if not norm_prefix:
            raise ConfigurationError("Tiền tố cấu hình LLM không được để trống.")

        if norm_prefix == "LLM":
            raw_values = {
                "BASE_URL": self.llm_base_url,
                "API_KEY": self.llm_api_key,
                "MODEL": self.llm_model,
            }
        elif norm_prefix == "JUDGE":
            raw_values = {
                "BASE_URL": self.judge_base_url,
                "API_KEY": self.judge_api_key,
                "MODEL": self.judge_model,
            }
        else:
            raw_values = {
                suffix: os.environ.get(f"{norm_prefix}_{suffix}", "")
                for suffix in ("BASE_URL", "API_KEY", "MODEL")
            }

        cleaned = {suffix: (val or "").strip() for suffix, val in raw_values.items()}
        missing = [f"{norm_prefix}_{suffix}" for suffix, val in cleaned.items() if not val]
        if missing:
            raise ConfigurationError(
                f"Thiếu cấu hình bắt buộc cho {norm_prefix}: {', '.join(missing)} (xem .env.example).",
                details={"prefix": norm_prefix, "missing": missing},
            )

        return {
            "base_url": cleaned["BASE_URL"],
            "api_key": cleaned["API_KEY"],
            "model": cleaned["MODEL"],
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Trả về thể hiện `Settings` dùng chung đã lưu đệm; gọi `get_settings.cache_clear()` trong test khi đổi env."""
    return Settings()


__all__ = [
    "PROJECT_ROOT",
    "ENV_FILE",
    "REDACTED_MASK",
    "Settings",
    "get_settings",
]
