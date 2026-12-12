"""Tiện ích sao lưu và khôi phục file an toàn kèm kiểm tra toàn vẹn SHA-256.

Trong quy chế không dùng Git (`No-Git Policy`), module này đóng vai trò lưới an toàn bắt buộc
trước mọi thao tác sửa hoặc xóa file hiện có: sao lưu nguyên trạng bit-for-bit kèm `MANIFEST.json`
và kiểm tra mã băm SHA-256 ở cả hai chiều (sau khi sao lưu và trước/sau khi khôi phục) để ngăn
tình trạng bản sao lưu hỏng ghi đè dở dang lên workspace.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]
MANIFEST_FILENAME: str = "MANIFEST.json"
_HASH_CHUNK_SIZE: int = 65536


def compute_sha256(path: Path | str) -> str:
    """Tính mã băm SHA-256 theo luồng nhị phân để giữ nguyên tuyệt đối kiểu xuống dòng CRLF/LF.

    Args:
        path: Đường dẫn tới file cần tính mã băm.

    Returns:
        Chuỗi hex SHA-256 dài 64 ký tự chữ thường.

    Raises:
        FileNotFoundError: Nếu file không tồn tại.
        IsADirectoryError: Nếu đường dẫn trỏ tới thư mục thay vì file.
    """
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"Không tìm thấy file để tính SHA-256: {file_path}")
    if not file_path.is_file():
        raise IsADirectoryError(f"Đường dẫn không phải là file hợp lệ: {file_path}")

    digest = hashlib.sha256()
    with file_path.open("rb") as stream:
        while chunk := stream.read(_HASH_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_task_id(task_id: str) -> str:
    """Làm sạch và chặn ký tự điều hướng đường dẫn trong `task_id`."""
    cleaned = (task_id or "").strip()
    if not cleaned:
        raise ValueError("task_id không được để trống.")
    if any(sep in cleaned for sep in ("/", "\\", "..", ":")):
        raise ValueError(f"task_id chứa ký tự đường dẫn không an toàn: {task_id!r}")
    return cleaned


def _ensure_within_directory(target: Path, base_dir: Path, context_label: str) -> Path:
    """Đảm bảo đường dẫn đích nằm trọn bên trong thư mục gốc cho phép (chống path traversal)."""
    resolved_base = base_dir.resolve()
    resolved_target = target.resolve()
    if resolved_target == resolved_base or not resolved_target.is_relative_to(resolved_base):
        raise ValueError(
            f"Đường dẫn {resolved_target} vượt ra ngoài phạm vi {context_label} ({resolved_base})."
        )
    return resolved_target


def backup_files(
    task_id: str,
    paths: Iterable[Path | str],
    root: Path | str = PROJECT_ROOT,
    *,
    timestamp: str | None = None,
) -> Path:
    """Sao lưu danh sách file nguyên trạng vào `project-management/backups/<YYYYMMDD_HHMM>_<TASK_ID>/`.

    Toàn bộ file đầu vào được xác minh sự tồn tại và phạm vi hợp lệ trước khi bắt đầu sao chép
    nhằm tránh tạo ra thư mục sao lưu dở dang khi truyền nhầm đường dẫn.

    Args:
        task_id: Mã định danh công việc (ví dụ `"TASK-002"`).
        paths: Danh sách đường dẫn tương đối (so với `root`) hoặc tuyệt đối nằm trong `root`.
        root: Thư mục gốc workspace (mặc định là gốc dự án `vn-legal-qa`).
        timestamp: Nhãn thời gian tùy chọn dạng `YYYYMMDD_HHMM`; mặc định lấy giờ hệ thống hiện tại.

    Returns:
        Đường dẫn `Path` trỏ tới thư mục sao lưu vừa tạo (chứa các file sao lưu và `MANIFEST.json`).

    Raises:
        ValueError: Nếu `task_id` không hợp lệ, danh sách rỗng hoặc có file nằm ngoài `root`.
        FileNotFoundError: Nếu bất kỳ file nào trong `paths` không tồn tại.
        RuntimeError: Nếu kiểm tra đối chiếu SHA-256 sau khi chép phát hiện sai lệch.
    """
    clean_task_id = _validate_task_id(task_id)
    root_path = Path(root).resolve()

    # Pha 1: Kiểm tra trước toàn bộ đường dẫn nguồn và khử trùng lặp giữ nguyên thứ tự.
    source_items: list[tuple[Path, str]] = []
    seen_rel_paths: set[str] = set()
    for raw_path in paths:
        candidate = Path(raw_path)
        full_candidate = candidate if candidate.is_absolute() else (root_path / candidate)
        if not full_candidate.exists():
            raise FileNotFoundError(f"File cần sao lưu không tồn tại: {raw_path}")
        resolved_src = _ensure_within_directory(full_candidate, root_path, "workspace root")
        if not resolved_src.is_file():
            raise ValueError(f"Chỉ hỗ trợ sao lưu file thường, không phải thư mục: {resolved_src}")
        rel_posix = resolved_src.relative_to(root_path).as_posix()
        if rel_posix == MANIFEST_FILENAME:
            raise ValueError(f"Không được sao lưu file trùng tên {MANIFEST_FILENAME} ở gốc.")
        if rel_posix not in seen_rel_paths:
            seen_rel_paths.add(rel_posix)
            source_items.append((resolved_src, rel_posix))

    if not source_items:
        raise ValueError("Danh sách file cần sao lưu không được rỗng.")

    ts_label = timestamp or datetime.now().strftime("%Y%m%d_%H%M")
    backup_dir = root_path / "project-management" / "backups" / f"{ts_label}_{clean_task_id}"
    backup_dir.mkdir(parents=True, exist_ok=True)

    # Pha 2: Sao chép nhị phân nguyên bản và đối chiếu SHA-256 ngay lập tức.
    manifest_entries: list[dict[str, Any]] = []
    for src_file, rel_posix in source_items:
        src_sha256 = compute_sha256(src_file)
        src_size = src_file.stat().st_size

        dst_file = _ensure_within_directory(backup_dir / rel_posix, backup_dir, "backup directory")
        dst_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, dst_file)

        dst_sha256 = compute_sha256(dst_file)
        if dst_sha256 != src_sha256:
            raise RuntimeError(
                f"Lỗi toàn vẹn khi sao lưu {rel_posix}: SHA-256 nguồn ({src_sha256}) != đích ({dst_sha256})."
            )

        manifest_entries.append(
            {
                "path": rel_posix,
                "size_bytes": src_size,
                "sha256": src_sha256,
            }
        )

    rel_backup_dir = backup_dir.relative_to(root_path).as_posix()
    manifest_payload: dict[str, Any] = {
        "task_id": clean_task_id,
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "root": root_path.as_posix(),
        "backup_dir": rel_backup_dir,
        "restore_command": (
            f'python -c "from src.core.backup import restore_backup; '
            f"restore_backup('{rel_backup_dir}')\""
        ),
        "file_count": len(manifest_entries),
        "files": manifest_entries,
    }

    manifest_path = backup_dir / MANIFEST_FILENAME
    tmp_manifest = manifest_path.with_suffix(f".{os.getpid()}.tmp")
    tmp_manifest.write_text(
        json.dumps(manifest_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp_manifest.replace(manifest_path)
    return backup_dir


def restore_backup(
    backup_dir: Path | str,
    root: Path | str = PROJECT_ROOT,
) -> list[Path]:
    """Khôi phục nguyên trạng toàn bộ file từ thư mục sao lưu sau khi xác minh SHA-256.

    Thực hiện kiểm tra hai pha: xác minh toàn vẹn SHA-256 của *tất cả* file trong bản sao lưu
    khớp với `MANIFEST.json` trước khi ghi đè bất kỳ file nào trong `root`, đảm bảo không bao giờ
    khôi phục dở dang từ một bản sao lưu bị hỏng.

    Args:
        backup_dir: Đường dẫn tới thư mục sao lưu (tuyệt đối hoặc tương đối theo CWD / `root`).
        root: Thư mục gốc workspace nhận file khôi phục (mặc định là gốc dự án).

    Returns:
        Danh sách đường dẫn tuyệt đối của các file đã khôi phục thành công.

    Raises:
        FileNotFoundError: Nếu thư mục sao lưu, `MANIFEST.json` hoặc file sao lưu bị thiếu.
        ValueError: Nếu `MANIFEST.json` sai cấu trúc, đường dẫn không an toàn hoặc lệch SHA-256.
        RuntimeError: Nếu file sau khi khôi phục không khớp SHA-256 kỳ vọng.
    """
    root_path = Path(root).resolve()
    raw_bdir = Path(backup_dir)
    if not raw_bdir.is_absolute() and not raw_bdir.exists() and (root_path / raw_bdir).exists():
        resolved_bdir = (root_path / raw_bdir).resolve()
    else:
        resolved_bdir = raw_bdir.resolve()

    if not resolved_bdir.exists() or not resolved_bdir.is_dir():
        raise FileNotFoundError(f"Thư mục sao lưu không tồn tại: {backup_dir}")

    manifest_path = resolved_bdir / MANIFEST_FILENAME
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Thiếu file {MANIFEST_FILENAME} trong thư mục sao lưu: {resolved_bdir}")

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"File {MANIFEST_FILENAME} không phải JSON hợp lệ: {exc}") from exc

    files_meta = manifest.get("files")
    if not isinstance(files_meta, list) or not files_meta:
        raise ValueError(f"{MANIFEST_FILENAME} thiếu danh sách 'files' hợp lệ.")

    # Pha 1: Xác minh toàn vẹn toàn bộ file trong kho sao lưu trước khi chạm vào workspace.
    verified_plan: list[tuple[Path, Path, str]] = []
    for entry in files_meta:
        if not isinstance(entry, dict):
            raise ValueError(f"Mục khai báo file không hợp lệ trong {MANIFEST_FILENAME}: {entry!r}")
        rel_path = entry.get("path")
        expected_sha256 = (entry.get("sha256") or "").strip().lower()
        expected_size = entry.get("size_bytes")
        if not isinstance(rel_path, str) or not rel_path.strip() or len(expected_sha256) != 64:
            raise ValueError(f"Thiếu 'path' hoặc 'sha256' hợp lệ trong {MANIFEST_FILENAME}: {entry!r}")

        backup_file = _ensure_within_directory(resolved_bdir / rel_path, resolved_bdir, "backup directory")
        target_file = _ensure_within_directory(root_path / rel_path, root_path, "workspace root")

        if not backup_file.is_file():
            raise FileNotFoundError(f"Thiếu file dữ liệu trong bản sao lưu: {backup_file}")

        if expected_size is not None and backup_file.stat().st_size != int(expected_size):
            raise ValueError(
                f"Kích thước bản sao lưu {rel_path} ({backup_file.stat().st_size} bytes) "
                f"lệch với MANIFEST ({expected_size} bytes)."
            )

        actual_sha256 = compute_sha256(backup_file)
        if actual_sha256 != expected_sha256:
            raise ValueError(
                f"Phát hiện hỏng dữ liệu sao lưu tại {rel_path}: "
                f"SHA-256 thực tế ({actual_sha256}) != MANIFEST ({expected_sha256})."
            )

        verified_plan.append((backup_file, target_file, expected_sha256))

    # Pha 2: Khôi phục nguyên tử qua file tạm cùng thư mục và kiểm tra lại SHA-256 đích.
    restored_paths: list[Path] = []
    for backup_file, target_file, expected_sha256 in verified_plan:
        target_file.parent.mkdir(parents=True, exist_ok=True)
        tmp_target = target_file.with_name(f".{target_file.name}.{os.getpid()}.restore.tmp")
        try:
            shutil.copy2(backup_file, tmp_target)
            restored_sha256 = compute_sha256(tmp_target)
            if restored_sha256 != expected_sha256:
                raise RuntimeError(
                    f"Lỗi toàn vẹn khi ghi khôi phục {target_file}: "
                    f"SHA-256 ({restored_sha256}) != kỳ vọng ({expected_sha256})."
                )
            tmp_target.replace(target_file)
        finally:
            if tmp_target.exists():
                tmp_target.unlink(missing_ok=True)
        restored_paths.append(target_file)

    return restored_paths


__all__ = [
    "PROJECT_ROOT",
    "MANIFEST_FILENAME",
    "compute_sha256",
    "backup_files",
    "restore_backup",
]
