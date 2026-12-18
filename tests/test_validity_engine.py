"""Kiểm thử động cơ quản lý hiệu lực thời gian 7 trạng thái, lịch sử phiên bản và quy chiếu VBHN (`TASK-007`)."""
from __future__ import annotations

from pathlib import Path

import pytest

from src.domain.enums import (
    DocumentGroup,
    DocumentType,
    LegalDomain,
    RelationType,
    UnitLevel,
    ValidityStatus,
)
from src.nlp import ValidityEngine, extract_temporal_metadata
from src.storage.database import create_db_engine, init_db
from src.storage.repositories import LegalRepository


def test_never_infers_validity_solely_from_issued_date_and_preserves_four_timestamps() -> None:
    """Phân biệt rõ 4 mốc thời gian; chỉ có issued_date mà thiếu effective_date/status phải trả UNKNOWN."""
    doc = {
        "doc_id": "DOC_ONLY_ISSUED",
        "title": "Nghị định thử nghiệm chưa rõ ngày hiệu lực",
        "official_number": "99/2025/NĐ-CP",
        "issued_date": "2025-01-10",
        "effective_date": None,
        "expiry_date": None,
        "collected_at": "2026-12-07T10:00:00Z",
        "updated_at": "2026-12-08T12:00:00Z",
    }
    meta = extract_temporal_metadata(doc)
    assert meta.issued_date == "2025-01-10"
    assert meta.effective_date is None
    assert meta.collected_at == "2026-12-07T10:00:00Z"
    assert meta.updated_at == "2026-12-08T12:00:00Z"

    engine = ValidityEngine(default_today="2026-12-08")
    res = engine.evaluate_document_validity(doc)
    assert res.status is ValidityStatus.UNKNOWN
    assert res.is_active is False
    assert res.notice is not None and "không tự suy đoán" in res.notice


def test_all_seven_validity_statuses_evaluated_accurately() -> None:
    """Kiểm chứng đủ cả 7 trạng thái hiệu lực chuẩn tại ngày tham chiếu."""
    engine = ValidityEngine(default_today="2026-06-01")

    # 1. EFFECTIVE
    eff_doc = {"doc_id": "D1", "title": "Luật A", "effective_date": "2021-01-01", "expiry_date": None}
    assert engine.evaluate_document_validity(eff_doc).status is ValidityStatus.EFFECTIVE

    # 2. NOT_YET_EFFECTIVE
    future_doc = {"doc_id": "D2", "title": "Luật Việc làm 2025", "effective_date": "2027-01-01", "expiry_date": None}
    r_future = engine.evaluate_document_validity(future_doc)
    assert r_future.status is ValidityStatus.NOT_YET_EFFECTIVE
    assert r_future.is_active is False
    assert r_future.notice is not None and "chưa có hiệu lực" in r_future.notice.lower()

    # 3. EXPIRED (hết hiệu lực theo expiry_date / bị thay thế)
    exp_doc = {"doc_id": "BLLD2012", "title": "BLLĐ 2012", "effective_date": "2013-05-01", "expiry_date": "2021-01-01"}
    assert engine.evaluate_document_validity(exp_doc).status is ValidityStatus.EXPIRED
    # Nhưng tra cứu lịch sử tại năm 2019 thì vẫn đang EFFECTIVE!
    assert engine.evaluate_document_validity(exp_doc, event_date="2019-07-01").status is ValidityStatus.EFFECTIVE

    # 4. REPEALED (bị bãi bỏ toàn bộ bởi văn bản khác)
    rep_doc = {"doc_id": "D4", "title": "Thông tư cũ", "effective_date": "2018-01-01"}
    rep_rel = [{"source_doc_id": "TT_MOI", "target_doc_id": "D4", "relation_type": "REPEALS", "effective_date": "2024-01-01"}]
    assert engine.evaluate_document_validity(rep_doc, relations=rep_rel).status is ValidityStatus.REPEALED

    # 5. SUSPENDED (đang bị đình chỉ thi hành)
    susp_doc = {"doc_id": "D5", "title": "Thông tư X", "effective_date": "2023-01-01"}
    susp_rel = [{"source_doc_id": "ND_NGUNG", "target_doc_id": "D5", "relation_type": "SUSPENDS", "effective_date": "2025-01-01"}]
    r_susp = engine.evaluate_document_validity(susp_doc, relations=susp_rel)
    assert r_susp.status is ValidityStatus.SUSPENDED
    assert r_susp.is_active is False

    # 6. PARTIALLY_EFFECTIVE (có văn bản sửa đổi, bổ sung một số điều)
    part_doc = {"doc_id": "LDN2020", "title": "Luật Doanh nghiệp 2020", "effective_date": "2021-01-01"}
    amend_rel = [{"source_doc_id": "L03_2022", "target_doc_id": "LDN2020", "relation_type": "AMENDS", "effective_date": "2022-03-01"}]
    r_part = engine.evaluate_document_validity(part_doc, relations=amend_rel)
    assert r_part.status is ValidityStatus.PARTIALLY_EFFECTIVE
    assert r_part.is_active is True
    assert r_part.notice is not None and "một phần" in r_part.notice.lower()
    # Trước ngày luật sửa đổi có hiệu lực (2021-06-01), LDN2020 vẫn là EFFECTIVE toàn phần
    assert engine.evaluate_document_validity(part_doc, relations=amend_rel, event_date="2021-06-01").status is ValidityStatus.EFFECTIVE

    # 7. UNKNOWN (khoảng ngày mâu thuẫn effective_date > expiry_date)
    bad_doc = {"doc_id": "D7", "title": "Lỗi dữ liệu", "effective_date": "2025-01-01", "expiry_date": "2020-01-01"}
    assert engine.evaluate_document_validity(bad_doc).status is ValidityStatus.UNKNOWN


def test_repository_backed_provision_version_history_and_vbhn_citation_resolution(tmp_path: Path) -> None:
    """Kiểm thử trên SQLite WAL thật: phân giải phiên bản Điều theo ngày sửa đổi & quy chiếu VBHN về VBQPPL gốc + sửa đổi."""
    engine_db = create_db_engine(f"sqlite:///{(tmp_path / 'validity.db').as_posix()}")
    init_db(engine_db)
    repo = LegalRepository(engine_db)
    repo.seed_reference_data()

    # 1. Nạp Luật sửa đổi 03/2022/QH15 trước để khóa ngoại amended_by_doc_id tham chiếu hợp lệ
    repo.upsert_document_bundle(
        doc_id="L03_2022_QH15",
        official_number="03/2022/QH15",
        title="Luật sửa đổi, bổ sung một số điều của Luật Đầu tư công, Luật Đầu tư, Luật Doanh nghiệp...",
        doc_group=DocumentGroup.VBQPPL,
        doc_type=DocumentType.LAW,
        issued_date="2022-01-11",
        effective_date="2022-03-01",
        validity_status=ValidityStatus.EFFECTIVE,
        domains=[(LegalDomain.ENTERPRISE_LAW, 0.9, True)],
    )

    # 2. Nạp Luật gốc LDN2020 (hiệu lực 2021-01-01) với Điều 49 bản gốc (effective_to = 2022-03-01) và bản sửa đổi (effective_from = 2022-03-01)
    repo.upsert_document_bundle(
        doc_id="LDN2020",
        official_number="59/2020/QH14",
        title="Luật Doanh nghiệp 2020",
        doc_group=DocumentGroup.VBQPPL,
        doc_type=DocumentType.LAW,
        issued_date="2020-06-17",
        effective_date="2021-01-01",
        validity_status=ValidityStatus.PARTIALLY_EFFECTIVE,
        domains=[(LegalDomain.ENTERPRISE_LAW, 1.0, True)],
        units=[
            {
                "unit_id": "LDN2020_v1_Dieu49",
                "level": UnitLevel.ARTICLE,
                "number": "49",
                "title": "Quyền của thành viên Hội đồng thành viên",
                "text": "Nội dung Điều 49 bản gốc năm 2020.",
                "order_index": 1,
                "effective_from": "2021-01-01",
                "effective_to": "2022-03-01",
                "validity_status": ValidityStatus.EXPIRED,
            },
            {
                "unit_id": "LDN2020_v2_Dieu49",
                "level": UnitLevel.ARTICLE,
                "number": "49",
                "title": "Quyền của thành viên Hội đồng thành viên",
                "text": "Nội dung Điều 49 đã sửa đổi theo Luật 03/2022/QH15.",
                "order_index": 2,
                "effective_from": "2022-03-01",
                "effective_to": None,
                "validity_status": ValidityStatus.EFFECTIVE,
                "amended_by_doc_id": "L03_2022_QH15",
            },
        ],
    )
    repo.add_document_relation(
        source_doc_id="L03_2022_QH15",
        target_doc_id="LDN2020",
        relation_type=RelationType.AMENDS,
        effective_date="2022-03-01",
    )

    # 3. Nạp Văn bản hợp nhất VBHN_LDN_2022 (is_normative = False) hợp nhất LDN2020 và L03_2022_QH15
    repo.upsert_document_bundle(
        doc_id="VBHN_LDN_2022",
        official_number="08/VBHN-VPQH",
        title="Văn bản hợp nhất Luật Doanh nghiệp",
        doc_group=DocumentGroup.VAN_BAN_HOP_NHAT,
        doc_type=DocumentType.CONSOLIDATED_DOC,
        issued_date="2022-04-05",
        effective_date="2022-03-01",
        validity_status=ValidityStatus.EFFECTIVE,
    )
    repo.add_document_relation("VBHN_LDN_2022", "LDN2020", RelationType.CONSOLIDATES, effective_date="2022-04-05")
    repo.add_document_relation("VBHN_LDN_2022", "L03_2022_QH15", RelationType.CONSOLIDATES, effective_date="2022-04-05")

    ve = ValidityEngine(repo, default_today="2026-12-08")

    # Sự việc xảy ra ngày 2021-08-15 -> phải lấy đúng bản gốc v1
    v_2021 = ve.resolve_unit_at_date(doc_id="LDN2020", article="49", event_date="2021-08-15")
    assert v_2021 is not None
    assert "bản gốc năm 2020" in v_2021.text
    assert v_2021.status is ValidityStatus.EFFECTIVE

    # Sự việc xảy ra ngày 2023-05-01 -> phải lấy đúng bản sửa đổi v2 kèm mã văn bản sửa đổi
    v_2023 = ve.resolve_unit_at_date(doc_id="LDN2020", article="49", event_date="2023-05-01")
    assert v_2023 is not None
    assert "Luật 03/2022/QH15" in v_2023.text
    assert v_2023.amended_by_doc_id == "L03_2022_QH15"
    assert v_2023.status is ValidityStatus.EFFECTIVE

    # Quy chiếu căn cứ pháp lý từ Văn bản hợp nhất -> trả về cả LDN2020 (ORIGINAL) và L03_2022_QH15 (AMENDMENT), KHÔNG trả VBHN!
    normative_cites = ve.resolve_normative_citations("VBHN_LDN_2022", event_date="2023-05-01")
    cite_ids = [c.doc_id for c in normative_cites]
    assert "VBHN_LDN_2022" not in cite_ids
    assert "LDN2020" in cite_ids and "L03_2022_QH15" in cite_ids
    roles = {c.doc_id: c.citation_role for c in normative_cites}
    assert roles["LDN2020"] == "ORIGINAL"
    assert roles["L03_2022_QH15"] == "AMENDMENT"
    assert all(c.is_normative for c in normative_cites)
