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
_SECRET_FIELD_NAMES: frozenset[str] = frozenset({"llm_api_key", "judge_api_key"})

class Base(DeclarativeBase):
    """Lớp cơ sở khai báo ORM SQLAlchemy 2.0 cho toàn bộ bảng dữ liệu nền tảng."""


def is_sqlite_url(database_url: str) -> bool:
    """Kiểm tra chuỗi kết nối có thuộc họ dialect SQLite hay không."""
    url = make_url(database_url)
    return url.get_backend_name() == "sqlite"


def is_memory_sqlite_url(database_url: str) -> bool:
    """Kiểm tra chuỗi kết nối SQLite có chạy thuần trên RAM (`:memory:`) hay không."""
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite":
        return False
    db_path = url.database
    if not db_path or db_path == ":memory:":
        return True
    return url.query.get("mode") == "memory"


def _ensure_sqlite_parent_dir(database_url: str) -> None:
    """Tạo trước thư mục cha cho file SQLite trên đĩa để tránh lỗi mở file lần đầu."""
    if is_memory_sqlite_url(database_url):
        return
    url = make_url(database_url)
    if url.database:
        parent = Path(url.database).expanduser().resolve().parent
        parent.mkdir(parents=True, exist_ok=True)


def create_db_engine(database_url: str | None = None, *, echo: bool = False) -> Engine:
    """Khởi tạo SQLAlchemy `Engine` cấu hình tối ưu theo loại cơ sở dữ liệu đích.

    Args:
        database_url: Chuỗi kết nối SQLAlchemy; nếu `None` sẽ đọc từ `get_settings().database_url`.
        echo: Bật/tắt in câu lệnh SQL phục vụ gỡ lỗi (tuyệt đối không in khóa bí mật).

    Returns:
        Đối tượng `sqlalchemy.Engine` sẵn sàng cấp phát kết nối.
    """
    resolved_url = (database_url or get_settings().database_url).strip()

    if is_sqlite_url(resolved_url):
        in_memory = is_memory_sqlite_url(resolved_url)
        engine_kwargs: dict[str, Any] = {"echo": echo}
        if in_memory:
            # Dùng chung một kết nối bộ nhớ xuyên suốt vòng đời Engine trong bài kiểm thử
            engine_kwargs["connect_args"] = {"check_same_thread": False}
            engine_kwargs["poolclass"] = StaticPool
        else:
            _ensure_sqlite_parent_dir(resolved_url)
            engine_kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30.0}

        engine = create_engine(resolved_url, **engine_kwargs)

        @event.listens_for(engine, "connect")
        def _configure_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON;")
                if not in_memory:
                    cursor.execute("PRAGMA journal_mode=WAL;")
                    cursor.execute("PRAGMA synchronous=NORMAL;")
                    cursor.execute("PRAGMA busy_timeout=5000;")
            finally:
                cursor.close()

        return engine

    # Nhánh PostgreSQL và các RDBMS chuẩn khác
    return create_engine(resolved_url, echo=echo, pool_pre_ping=True)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Tạo nhà máy cấp phát `Session` với `expire_on_commit=False` cho tầng Repository."""
    return sessionmaker(
        bind=engine,
        class_=Session,
        autoflush=False,
        expire_on_commit=False,
    )


@contextmanager
def session_scope(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    """Quản lý phạm vi giao dịch ACID: tự động `commit`, `rollback` khi lỗi và đóng `Session`."""
    session = session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_db(engine: Engine) -> None:
    """Đăng ký đầy đủ các lớp ORM và khởi tạo toàn bộ bảng chưa tồn tại (idempotent)."""
    import src.storage.models  # noqa: F401 — nạp đăng ký metadata trước khi create_all

    Base.metadata.create_all(bind=engine)


__all__ = [
    "Base",
    "create_db_engine",
    "create_session_factory",
    "init_db",
    "is_memory_sqlite_url",
    "is_sqlite_url",
    "session_scope",
]
