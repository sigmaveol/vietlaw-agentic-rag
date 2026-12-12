"""Bước 10 của Pipeline 10 bước: Cổng kiểm định chất lượng dữ liệu (`ValidationGate`) trước khi nạp chỉ mục."""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from src.core.exceptions import InvalidLegalDateError
from src.domain.enums import DocumentGroup, PipelineStage, UnitLevel, ValidityStatus
from src.storage.repositories import ChunkRecord, UnitRecord, validate_iso_date

_LEAD_NUM_RE = re.compile(r"^(\d+)")


@dataclass(frozen=True)
class ValidationReport:
    """Kết quả thẩm định chất lượng tài liệu tại cổng `ValidationGate`."""

    stage: PipelineStage
    is_valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class ValidationGate:
    """Kiểm định tính toàn vẹn cấu trúc, mốc thời gian và nguồn gốc trước khi cho phép chuyển sang `INDEXED`."""

    def __init__(
        self,
        *,
        require_source_url: bool = False,
        route_warnings_to_review: bool = False,
        allow_retroactive_effective_date: bool = False,
    ) -> None:
        self.require_source_url = require_source_url
        self.route_warnings_to_review = route_warnings_to_review
        self.allow_retroactive_effective_date = allow_retroactive_effective_date

    def validate(
        self,
        *,
        doc_id: str,
        title: str,
        official_number: str,
        doc_group: DocumentGroup,
        units: Sequence[UnitRecord],
        chunks: Sequence[ChunkRecord],
        issued_date: str | None = None,
        effective_date: str | None = None,
        expiry_date: str | None = None,
        validity_status: ValidityStatus = ValidityStatus.UNKNOWN,
        source_url: str | None = None,
    ) -> ValidationReport:
        errors: list[str] = []
        warnings: list[str] = []

        if not (doc_id or "").strip():
            errors.append("Thiếu mã định danh văn bản doc_id.")
        if not (title or "").strip():
            errors.append("Thiếu tiêu đề văn bản.")

        # 1. Kiểm định định dạng và quan hệ thứ tự giữa các mốc ngày
        norm_issued = norm_effective = norm_expiry = None
        for label, raw_val in (("issued_date", issued_date), ("effective_date", effective_date), ("expiry_date", expiry_date)):
            try:
                checked = validate_iso_date(raw_val, field_name=label)
                if label == "issued_date":
                    norm_issued = checked
                elif label == "effective_date":
                    norm_effective = checked
                else:
                    norm_expiry = checked
            except InvalidLegalDateError as exc:
                errors.append(exc.message)

        if norm_effective and norm_expiry and norm_effective > norm_expiry:
            errors.append(f"Khoảng hiệu lực mâu thuẫn: effective_date ({norm_effective}) > expiry_date ({norm_expiry}).")
        if norm_issued and norm_effective and norm_issued > norm_effective and not self.allow_retroactive_effective_date:
            warnings.append(
                f"Ngày có hiệu lực ({norm_effective}) sớm hơn ngày ban hành ({norm_issued}) — cần kiểm tra hiệu lực trở về trước."
            )

        # 2. Kiểm định cây đơn vị pháp lý và phân đoạn
        articles = [u for u in units if UnitLevel(u.level) is UnitLevel.ARTICLE]
        if doc_group in {DocumentGroup.VBQPPL, DocumentGroup.VAN_BAN_HOP_NHAT} and not articles:
            errors.append("Văn bản quy phạm / hợp nhất không trích xuất được bất kỳ 'Điều' nào.")
        elif not units and not chunks:
            errors.append("Không có đơn vị nội dung hoặc phân đoạn nào được tạo ra.")

        unit_ids = [u.unit_id for u in units]
        if len(unit_ids) != len(set(unit_ids)):
            dupes = sorted({uid for uid in unit_ids if unit_ids.count(uid) > 1})
            errors.append(f"Trùng mã định danh đơn vị pháp lý unit_id: {dupes[:5]}")

        chunk_ids = [c.chunk_id for c in chunks]
        if len(chunk_ids) != len(set(chunk_ids)):
            dupes = sorted({cid for cid in chunk_ids if chunk_ids.count(cid) > 1})
            errors.append(f"Trùng mã phân đoạn chunk_id: {dupes[:5]}")

        if any(not (c.content or "").strip() for c in chunks):
            errors.append("Phát hiện chunk có nội dung rỗng.")

        # 3. Kiểm tra tính liên tục của số thứ tự Điều để cảnh báo đứt gãy OCR/bóc tách
        base_nums: list[int] = []
        for art in articles:
            if m := _LEAD_NUM_RE.match(art.number):
                n = int(m.group(1))
                if not base_nums or base_nums[-1] != n:
                    base_nums.append(n)
        for prev_n, next_n in zip(base_nums, base_nums[1:]):
            if next_n != prev_n + 1:
                warnings.append(f"Số thứ tự Điều nhảy từ Điều {prev_n} sang Điều {next_n}.")
                break

        # 4. Kiểm tra nguồn gốc và độ rõ ràng hiệu lực
        if not (source_url or "").strip():
            if self.require_source_url:
                errors.append("Thiếu đường dẫn nguồn gốc source_url.")
            else:
                warnings.append("Chưa gắn URL nguồn thu thập chính thức (source_url).")
        if not (official_number or "").strip():
            warnings.append("Chưa trích xuất được số hiệu văn bản chính thức.")
        if validity_status is ValidityStatus.UNKNOWN:
            warnings.append("Trạng thái hiệu lực đang là UNKNOWN — cần rà soát bổ sung ngày hiệu lực.")

        if errors:
            return ValidationReport(stage=PipelineStage.REJECTED, is_valid=False, errors=errors, warnings=warnings)
        if warnings and self.route_warnings_to_review:
            return ValidationReport(stage=PipelineStage.NEEDS_REVIEW, is_valid=True, errors=[], warnings=warnings)
        return ValidationReport(stage=PipelineStage.VALIDATED, is_valid=True, errors=[], warnings=warnings)
