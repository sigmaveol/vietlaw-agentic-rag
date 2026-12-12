"""Di chuyển không mất mát (lossless & idempotent migration) toàn bộ kho 5 bộ luật v1 sang CSDL v2.

Đọc trực tiếp:
1. `data/raw/laws.json` (siêu dữ liệu 5 bộ luật: số hiệu, `issued_date`, `effective_date`,
   `expiry_date`, tình trạng hiệu lực, lĩnh vực, `source_url`),
2. `data/structured/*.json` (cây cấu trúc đầy đủ `Part -> Chapter -> Section -> Article -> Clause -> Point`),
3. `data/processed/chunks.jsonl` (4.853 phân đoạn `clause_header`),

và nạp nguyên tử vào `LegalRepository` kèm cạnh đồ thị lịch sử `BLLD2019 REPLACES BLLD2012`
(có hiệu lực từ `2021-01-01`). Chạy lặp nhiều lần hoàn toàn lũy đẳng, không nhân đôi bản ghi.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from src.core.config import PROJECT_ROOT
from src.core.exceptions import CorpusNotReadyError
from src.domain.enums import (
    DocumentGroup,
    DocumentType,
    LegalDomain,
    PipelineStage,
    RelationType,
    UnitLevel,
    ValidityStatus,
)
from src.domain.taxonomy import (
    get_topics_by_domain,
    resolve_authority_from_number,
)
from src.storage.repositories import (
    ChunkRecord,
    DomainAssignment,
    LegalRepository,
    SourceRecord,
    TopicAssignment,
    UnitRecord,
    VersionRecord,
    utc_now_iso,
)

DEFAULT_LAWS_PATH: Path = PROJECT_ROOT / "data" / "raw" / "laws.json"
DEFAULT_STRUCTURED_DIR: Path = PROJECT_ROOT / "data" / "structured"
DEFAULT_CHUNKS_PATH: Path = PROJECT_ROOT / "data" / "processed" / "chunks.jsonl"


@dataclass(frozen=True)
class MigrationSummary:
    """Thống kê định lượng kết quả quá trình di chuyển kho dữ liệu v1 sang CSDL v2."""

    documents_count: int
    units_count: int
    parts_count: int
    chapters_count: int
    sections_count: int
    articles_count: int
    clauses_count: int
    points_count: int
    chunks_count: int
    relations_count: int
    corpus_version_hash: str

    def to_dict(self) -> dict[str, Any]:
        """Chuyển đổi sang từ điển tuần tự hóa JSON."""
        return asdict(self)


def _infer_doc_type(title: str) -> DocumentType:
    """Phân biệt `Bộ luật` (`CODE`) và `Luật` (`LAW`) từ tiêu đề chính thức của văn bản."""
    normalized = (title or "").strip().lower()
    if normalized.startswith("bộ luật"):
        return DocumentType.CODE
    if normalized.startswith("luật"):
        return DocumentType.LAW
    return DocumentType.OTHER


def _build_contextualized_header(chunk_row: dict[str, Any], doc_title: str) -> str:
    """Tạo nội dung đính kèm ngữ cảnh phân cấp (`clause_header`) nhất quán với chỉ mục vector."""
    head_parts = [
        chunk_row.get("document") or doc_title,
        chunk_row.get("article"),
        chunk_row.get("article_title"),
        chunk_row.get("clause"),
    ]
    head = " - ".join(str(p).strip() for p in head_parts if p and str(p).strip())
    content = str(chunk_row["content"])
    return f"{head}\n{content}" if head else content


def _extract_tree_units(
    doc_id: str,
    structured_law: dict[str, Any],
    *,
    version_id: str,
    effective_from: str | None,
    effective_to: str | None,
    validity_status: ValidityStatus,
) -> list[UnitRecord]:
    """Duyệt tiền thứ tự (pre-order) toàn bộ cây JSON luật thành danh sách phẳng `UnitRecord`.

    Bảo toàn đầy đủ 7 cấp từ `Part` (như 6 Phần của `BLDS2015`) xuống `Point`, đảm bảo cha luôn
    có `order_index` nhỏ hơn con và khóa `unit_id` tất định 100% qua mọi lần chạy lại.
    """
    units: list[UnitRecord] = []
    seen_chapter_ids: set[str] = set()
    order_counter = 0

    def next_order() -> int:
        nonlocal order_counter
        current = order_counter
        order_counter += 1
        return current

    def walk_articles(articles: list[dict[str, Any]], parent_id: str | None) -> None:
        for art in articles:
            art_num = str(art.get("number", "")).strip()
            art_unit_id = f"{doc_id}_Dieu{art_num}"
            art_title = (art.get("title") or "").strip() or None
            art_text = (art.get("text") or "").strip()
            units.append(
                UnitRecord(
                    unit_id=art_unit_id,
                    level=UnitLevel.ARTICLE,
                    number=art_num,
                    title=art_title,
                    text=art_text,
                    parent_id=parent_id,
                    version_id=version_id,
                    order_index=next_order(),
                    effective_from=effective_from,
                    effective_to=effective_to,
                    validity_status=validity_status,
                )
            )
            for clause in art.get("clauses", []):
                cl_num = str(clause.get("number", "")).strip()
                cl_unit_id = f"{art_unit_id}_Khoan{cl_num}"
                cl_text = (clause.get("text") or "").strip()
                units.append(
                    UnitRecord(
                        unit_id=cl_unit_id,
                        level=UnitLevel.CLAUSE,
                        number=cl_num,
                        title=None,
                        text=cl_text,
                        parent_id=art_unit_id,
                        version_id=version_id,
                        order_index=next_order(),
                        effective_from=effective_from,
                        effective_to=effective_to,
                        validity_status=validity_status,
                    )
                )
                for point in clause.get("points", []):
                    pt_num = str(point.get("number", "")).strip()
                    pt_unit_id = f"{cl_unit_id}_Diem{pt_num}"
                    pt_text = (point.get("text") or "").strip()
                    units.append(
                        UnitRecord(
                            unit_id=pt_unit_id,
                            level=UnitLevel.POINT,
                            number=pt_num,
                            title=None,
                            text=pt_text,
                            parent_id=cl_unit_id,
                            version_id=version_id,
                            order_index=next_order(),
                            effective_from=effective_from,
                            effective_to=effective_to,
                            validity_status=validity_status,
                        )
                    )

    def walk_sections(sections: list[dict[str, Any]], chapter_unit_id: str) -> None:
        for s_idx, sec in enumerate(sections, start=1):
            sec_num = str(sec.get("number", "")).strip()
            # Dùng chỉ số thứ tự s_idx kết hợp số Mục để tránh xung đột khi parser v1
            # đặt Tiểu mục cùng mảng sections của Chương (ví dụ Chương XIII, XV, XVI BLDS 2015).
            sec_unit_id = f"{chapter_unit_id}_Muc{s_idx}_{sec_num}"
            sec_title = (sec.get("title") or "").strip() or None
            units.append(
                UnitRecord(
                    unit_id=sec_unit_id,
                    level=UnitLevel.SECTION,
                    number=sec_num,
                    title=sec_title,
                    text="",
                    parent_id=chapter_unit_id,
                    version_id=version_id,
                    order_index=next_order(),
                    effective_from=effective_from,
                    effective_to=effective_to,
                    validity_status=validity_status,
                )
            )
            walk_articles(sec.get("articles", []), sec_unit_id)
            for sub_idx, sub in enumerate(sec.get("subsections", []), start=1):
                sub_num = str(sub.get("number", "")).strip()
                sub_unit_id = f"{sec_unit_id}_TieuMuc{sub_idx}_{sub_num}"
                sub_title = (sub.get("title") or "").strip() or None
                units.append(
                    UnitRecord(
                        unit_id=sub_unit_id,
                        level=UnitLevel.SUBSECTION,
                        number=sub_num,
                        title=sub_title,
                        text="",
                        parent_id=sec_unit_id,
                        version_id=version_id,
                        order_index=next_order(),
                        effective_from=effective_from,
                        effective_to=effective_to,
                        validity_status=validity_status,
                    )
                )
                walk_articles(sub.get("articles", []), sub_unit_id)

    def walk_chapters(chapters: list[dict[str, Any]], parent_id: str | None) -> None:
        for c_idx, ch in enumerate(chapters, start=1):
            ch_num = str(ch.get("number", "")).strip()
            candidate_id = f"{doc_id}_Chuong{ch_num}"
            if candidate_id in seen_chapter_ids:
                candidate_id = f"{doc_id}_Chuong{c_idx}_{ch_num}"
            seen_chapter_ids.add(candidate_id)
            ch_title = (ch.get("title") or "").strip() or None
            units.append(
                UnitRecord(
                    unit_id=candidate_id,
                    level=UnitLevel.CHAPTER,
                    number=ch_num,
                    title=ch_title,
                    text="",
                    parent_id=parent_id,
                    version_id=version_id,
                    order_index=next_order(),
                    effective_from=effective_from,
                    effective_to=effective_to,
                    validity_status=validity_status,
                )
            )
            walk_articles(ch.get("articles", []), candidate_id)
            walk_sections(ch.get("sections", []), candidate_id)

    # 1. Các Điều nằm trực tiếp ở cấp gốc văn bản (nếu có)
    walk_articles(structured_law.get("articles", []), None)

    # 2. Các Phần (ví dụ 6 Phần của Bộ luật Dân sự 2015)
    for p_idx, part in enumerate(structured_law.get("parts", []), start=1):
        part_num = str(part.get("number", "")).strip()
        part_unit_id = f"{doc_id}_Phan{p_idx}"
        part_title = (part.get("title") or "").strip() or None
        units.append(
            UnitRecord(
                unit_id=part_unit_id,
                level=UnitLevel.PART,
                number=part_num,
                title=part_title,
                text="",
                parent_id=None,
                version_id=version_id,
                order_index=next_order(),
                effective_from=effective_from,
                effective_to=effective_to,
                validity_status=validity_status,
            )
        )
        walk_articles(part.get("articles", []), part_unit_id)
        walk_chapters(part.get("chapters", []), part_unit_id)

    # 3. Các Chương nằm trực tiếp ở cấp gốc văn bản (4 bộ luật không chia Phần)
    walk_chapters(structured_law.get("chapters", []), None)

    return units


def _assign_topics_for_core_law(
    domain: LegalDomain,
    units: list[UnitRecord],
) -> list[TopicAssignment]:
    """Gán đa nhãn chủ đề cho bộ luật hạt nhân dựa trên đối sánh tiêu đề Chương/Mục/Điều với Taxonomy."""
    heading_corpus = " \n ".join(
        (u.title or "").lower()
        for u in units
        if u.title and u.level in (UnitLevel.CHAPTER, UnitLevel.SECTION, UnitLevel.ARTICLE)
    )
    assignments: list[TopicAssignment] = []
    for spec in get_topics_by_domain(domain):
        if spec.code.endswith("_GENERAL"):
            assignments.append(TopicAssignment(topic_code=spec.code, confidence=1.0))
            continue
        matched = sum(1 for kw in spec.keywords if kw.lower() in heading_corpus)
        if matched > 0:
            conf = min(1.0, round(0.6 + 0.1 * matched, 2))
            assignments.append(TopicAssignment(topic_code=spec.code, confidence=conf))
    return assignments


def _read_chunks_grouped(chunks_path: Path) -> dict[str, list[dict[str, Any]]]:
    """Đọc file `chunks.jsonl` và nhóm danh sách phân đoạn theo `law_id`."""
    if not chunks_path.is_file():
        raise CorpusNotReadyError(
            f"Không tìm thấy file phân đoạn đầu vào: {chunks_path}",
            details={"chunks_path": str(chunks_path)},
        )
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for line_no, raw_line in enumerate(chunks_path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        row = json.loads(stripped)
        law_id = row.get("law_id")
        if not law_id:
            raise CorpusNotReadyError(
                f"Dòng {line_no} trong {chunks_path} thiếu trường law_id.",
                details={"line": line_no},
            )
        grouped[str(law_id)].append(row)
    return grouped


def migrate_v1_corpus(
    repo: LegalRepository,
    *,
    laws_path: Path | str = DEFAULT_LAWS_PATH,
    structured_dir: Path | str = DEFAULT_STRUCTURED_DIR,
    chunks_path: Path | str = DEFAULT_CHUNKS_PATH,
    migrated_at: str | None = None,
) -> MigrationSummary:
    """Thực thi di chuyển trọn vẹn 5 bộ luật v1 vào `LegalRepository` một cách lũy đẳng.

    Args:
        repo: Thể hiện `LegalRepository` đích đã khởi tạo schema.
        laws_path: Đường dẫn tới `data/raw/laws.json`.
        structured_dir: Thư mục chứa 5 file JSON cấu trúc luật `data/structured/`.
        chunks_path: Đường dẫn tới `data/processed/chunks.jsonl`.
        migrated_at: Mốc thời gian ISO-8601 tùy chọn phục vụ kiểm thử tất định.

    Returns:
        `MigrationSummary` chứa số liệu kiểm định văn bản, đơn vị pháp lý, Điều, chunk và quan hệ.

    Raises:
        CorpusNotReadyError: Nếu thiếu file cấu hình, thiếu JSON cấu trúc hoặc lệch số hiệu luật.
    """
    laws_file = Path(laws_path)
    struct_folder = Path(structured_dir)
    chunks_file = Path(chunks_path)

    if not laws_file.is_file():
        raise CorpusNotReadyError(
            f"Không tìm thấy danh mục luật gốc: {laws_file}",
            details={"laws_path": str(laws_file)},
        )
    if not struct_folder.is_dir():
        raise CorpusNotReadyError(
            f"Không tìm thấy thư mục cấu trúc luật: {struct_folder}",
            details={"structured_dir": str(struct_folder)},
        )

    repo.seed_reference_data()
    timestamp = (migrated_at or "").strip() or utc_now_iso()

    laws_meta: dict[str, dict[str, Any]] = json.loads(laws_file.read_text(encoding="utf-8"))
    chunks_by_law = _read_chunks_grouped(chunks_file)

    structured_by_number: dict[str, tuple[Path, dict[str, Any], str]] = {}
    for json_path in sorted(struct_folder.glob("*.json")):
        raw_bytes = json_path.read_bytes()
        file_sha = hashlib.sha256(raw_bytes).hexdigest()
        payload = json.loads(raw_bytes.decode("utf-8"))
        law_num = (payload.get("law_number") or "").strip().upper()
        if law_num:
            structured_by_number[law_num] = (json_path, payload, file_sha)

    missing_laws = [
        f"{doc_id} ({info.get('number')})"
        for doc_id, info in laws_meta.items()
        if str(info.get("number", "")).strip().upper() not in structured_by_number
    ]
    if missing_laws:
        raise CorpusNotReadyError(
            f"Thiếu file JSON cấu trúc cho các bộ luật: {', '.join(missing_laws)}",
            details={"missing_laws": missing_laws},
        )

    # Nạp văn bản còn hiệu lực trước, văn bản hết hiệu lực sau để khóa ngoại amended_by_doc_id
    # (ví dụ BLLD2012 -> BLLD2019) luôn tham chiếu tới bản ghi đã có sẵn.
    ordered_doc_ids = sorted(
        laws_meta.keys(),
        key=lambda k: (1 if laws_meta[k].get("expiry_date") else 0, k),
    )

    level_totals: dict[UnitLevel, int] = defaultdict(int)
    total_units = 0
    total_chunks = 0

    for doc_id in ordered_doc_ids:
        meta = laws_meta[doc_id]
        official_number = str(meta["number"]).strip()
        title = str(meta["document"]).strip()
        issued_date = meta.get("issued_date")
        effective_date = meta.get("effective_date")
        expiry_date = meta.get("expiry_date")
        source_url = str(meta.get("source") or "").strip() or None
        validity = ValidityStatus.from_source_label(meta.get("status"))
        domain = LegalDomain.from_v1(str(meta["domain"]))
        doc_type = _infer_doc_type(title)
        authority_spec = resolve_authority_from_number(official_number)
        authority_id = authority_spec.authority_id if authority_spec else "QUOC_HOI"

        json_path, structured_payload, raw_sha256 = structured_by_number[official_number.upper()]
        version_id = f"{doc_id}_v1"

        units = _extract_tree_units(
            doc_id,
            structured_payload,
            version_id=version_id,
            effective_from=effective_date,
            effective_to=expiry_date,
            validity_status=validity,
        )
        unit_id_set = {u.unit_id for u in units}
        for u in units:
            level_totals[UnitLevel(str(u.level))] += 1

        chunk_records: list[ChunkRecord] = []
        for row in chunks_by_law.get(doc_id, []):
            cid = str(row["chunk_id"]).strip()
            c_status = ValidityStatus.from_source_label(row.get("status") or meta.get("status"))
            ctx_text = _build_contextualized_header(row, title)
            chunk_records.append(
                ChunkRecord(
                    chunk_id=cid,
                    content=str(row["content"]),
                    contextualized_content=ctx_text,
                    unit_id=cid if cid in unit_id_set else None,
                    version_id=version_id,
                    chunk_variant="clause_header",
                    chapter_label=row.get("chapter"),
                    section_label=row.get("section"),
                    article_label=row.get("article"),
                    article_title=row.get("article_title"),
                    clause_label=row.get("clause"),
                    point_label=row.get("point"),
                    official_number=official_number,
                    issued_date=issued_date,
                    effective_date=row.get("effective_date") or effective_date,
                    expiry_date=row.get("expiry_date") if "expiry_date" in row else expiry_date,
                    validity_status=c_status,
                    source_url=source_url,
                    collected_at=timestamp,
                    updated_at=timestamp,
                )
            )

        topic_assignments = _assign_topics_for_core_law(domain, units)
        amended_by = "BLLD2019" if doc_id == "BLLD2012" and "BLLD2019" in laws_meta else None

        repo.upsert_document_bundle(
            doc_id=doc_id,
            official_number=official_number,
            title=title,
            doc_group=DocumentGroup.VBQPPL,
            doc_type=doc_type,
            is_normative=True,
            authority_id=authority_id,
            issued_date=issued_date,
            effective_date=effective_date,
            expiry_date=expiry_date,
            validity_status=validity,
            pipeline_stage=PipelineStage.INDEXED,
            primary_source_url=source_url,
            updated_at=timestamp,
            content_sha256=raw_sha256,
            extra_metadata={"source_structured_file": json_path.name, "v1_domain": meta["domain"]},
            sources=[
                SourceRecord(
                    source_url=source_url or f"local://{json_path.name}",
                    source_portal="vbpl.vn",
                    published_at=issued_date,
                    collected_at=timestamp,
                    raw_sha256=raw_sha256,
                    raw_archive_path=str(json_path.relative_to(PROJECT_ROOT))
                    if json_path.is_relative_to(PROJECT_ROOT)
                    else str(json_path),
                )
            ],
            version=VersionRecord(
                version_id=version_id,
                version_label="Bản gốc ban hành",
                valid_from=effective_date,
                valid_to=expiry_date,
                validity_status=validity,
                text_sha256=raw_sha256,
                amended_by_doc_id=amended_by,
            ),
            domains=[DomainAssignment(domain_code=domain, confidence=1.0, is_primary=True)],
            topics=topic_assignments,
            units=units,
            chunks=chunk_records,
            rotate_hash=False,
        )

        total_units += len(units)
        total_chunks += len(chunk_records)

    relations_count = 0
    if "BLLD2019" in laws_meta and "BLLD2012" in laws_meta:
        repo.add_document_relation(
            source_doc_id="BLLD2019",
            target_doc_id="BLLD2012",
            relation_type=RelationType.REPLACES,
            effective_date="2021-01-01",
            description=(
                "Bộ luật Lao động 2019 (45/2019/QH14) thay thế toàn bộ "
                "Bộ luật Lao động 2012 (10/2012/QH13) kể từ ngày 01/01/2021."
            ),
            evidence_text=(
                "Khoản 1 Điều 220 Bộ luật Lao động 2019: Bộ luật này có hiệu lực thi hành "
                "từ ngày 01 tháng 01 năm 2021. Bộ luật Lao động số 10/2012/QH13 hết hiệu lực "
                "kể từ ngày Bộ luật này có hiệu lực."
            ),
            confidence=1.0,
        )
        relations_count += 1

    new_hash = repo.rotate_corpus_version_hash(reason="migrate_v1_corpus")
    summary = MigrationSummary(
        documents_count=len(ordered_doc_ids),
        units_count=total_units,
        parts_count=level_totals[UnitLevel.PART],
        chapters_count=level_totals[UnitLevel.CHAPTER],
        sections_count=level_totals[UnitLevel.SECTION],
        articles_count=level_totals[UnitLevel.ARTICLE],
        clauses_count=level_totals[UnitLevel.CLAUSE],
        points_count=level_totals[UnitLevel.POINT],
        chunks_count=total_chunks,
        relations_count=relations_count,
        corpus_version_hash=new_hash,
    )

    repo.record_sync_job(
        connector_name="migrate_v1",
        status="COMPLETED",
        job_id="migrate_v1_corpus",
        started_at=timestamp,
        finished_at=utc_now_iso(),
        scanned_count=summary.documents_count,
        inserted_count=summary.documents_count,
        updated_count=0,
        skipped_count=0,
        failed_count=0,
        details=summary.to_dict(),
    )
    return summary


def build_arg_parser() -> argparse.ArgumentParser:
    """Khởi tạo bộ phân tích tham số dòng lệnh cho công cụ migration v1 -> v2."""
    parser = argparse.ArgumentParser(
        description="Di chuyển 5 bộ luật v1 (laws.json + structured/*.json + chunks.jsonl) sang CSDL v2."
    )
    parser.add_argument(
        "--db-url",
        required=True,
        help="Chuỗi kết nối SQLAlchemy đích (ví dụ: sqlite:///data/legal_platform.db).",
    )
    parser.add_argument(
        "--laws-path",
        type=Path,
        default=DEFAULT_LAWS_PATH,
        help="Đường dẫn tới data/raw/laws.json.",
    )
    parser.add_argument(
        "--structured-dir",
        type=Path,
        default=DEFAULT_STRUCTURED_DIR,
        help="Thư mục chứa 5 file JSON cấu trúc luật data/structured/.",
    )
    parser.add_argument(
        "--chunks-path",
        type=Path,
        default=DEFAULT_CHUNKS_PATH,
        help="Đường dẫn tới data/processed/chunks.jsonl.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Điểm vào CLI: chỉ ghi dữ liệu vào đúng `--db-url` được chỉ định tường minh."""
    args = build_arg_parser().parse_args(argv)
    repo = LegalRepository.from_url(args.db_url, init_schema=True)
    try:
        summary = migrate_v1_corpus(
            repo,
            laws_path=args.laws_path,
            structured_dir=args.structured_dir,
            chunks_path=args.chunks_path,
        )
    finally:
        repo.engine.dispose()

    print(
        f"[OK] Đã nạp {summary.documents_count} bộ luật, "
        f"{summary.articles_count} Điều ({summary.units_count} đơn vị pháp lý), "
        f"{summary.chunks_count} chunk, {summary.relations_count} quan hệ. "
        f"corpus_version_hash={summary.corpus_version_hash[:12]}..."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
