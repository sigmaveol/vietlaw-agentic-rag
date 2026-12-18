"""Kiểm thử toàn diện Domain Taxonomy, ORM Schema SQLAlchemy 2.0, LegalRepository và Migration v1."""
from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select, text

from src.core.exceptions import InvalidLegalDateError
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
    AUTHORITY_LIST,
    DOMAIN_CATALOG,
    TOPIC_CATALOG,
    get_topics_by_domain,
    resolve_authority_from_number,
)
from src.storage.database import create_db_engine, init_db
from src.storage.migrate_v1 import main as migrate_cli_main, migrate_v1_corpus
from src.storage.models import ChatTurnModel, ChunkModel, DocumentRelationModel
from src.storage.repositories import (
    ChunkRecord,
    DomainAssignment,
    LegalRepository,
    SourceRecord,
    TopicAssignment,
    UnitRecord,
    VersionRecord,
)

EXPECTED_TOPICS_BY_DOMAIN: dict[LegalDomain, set[str]] = {
    LegalDomain.CIVIL_LAW: {
        "CIVIL_GENERAL",
        "PERSON",
        "LEGAL_ENTITY",
        "PROPERTY",
        "CIVIL_TRANSACTION",
        "CONTRACT",
        "OBLIGATION",
        "COMPENSATION",
        "INHERITANCE",
        "CIVIL_REPRESENTATION",
        "CIVIL_LIMITATION",
    },
    LegalDomain.LABOR_LAW: {
        "LABOR_GENERAL",
        "LABOR_CONTRACT",
        "RECRUITMENT",
        "WAGES",
        "WORKING_TIME",
        "REST_TIME",
        "DISCIPLINE",
        "TERMINATION",
        "LABOR_SAFETY",
        "COLLECTIVE_BARGAINING",
        "LABOR_DISPUTE",
        "FOREIGN_WORKER",
    },
    LegalDomain.COMMERCIAL_LAW: {
        "COMMERCIAL_GENERAL",
        "GOODS_SALE",
        "SERVICE_PROVISION",
        "COMMERCIAL_AGENCY",
        "COMMERCIAL_BROKERAGE",
        "PROMOTION",
        "COMMERCIAL_AUCTION",
        "LOGISTICS",
        "INTERNATIONAL_TRADE",
        "COMMERCIAL_CONTRACT",
        "COMMERCIAL_PENALTY",
        "COMMERCIAL_DISPUTE",
    },
    LegalDomain.ENTERPRISE_LAW: {
        "ENTERPRISE_GENERAL",
        "BUSINESS_REGISTRATION",
        "ENTERPRISE_TYPES",
        "CHARTER_CAPITAL",
        "SHAREHOLDER",
        "MEMBER",
        "CORPORATE_GOVERNANCE",
        "LEGAL_REPRESENTATIVE",
        "ENTERPRISE_RESTRUCTURING",
        "MERGER_ACQUISITION",
        "DISSOLUTION",
        "BANKRUPTCY",
    },
}


@pytest.fixture()
def sqlite_repo(tmp_path: Path):
    """Tạo `LegalRepository` trên file SQLite tạm và giải phóng kết nối sạch sau bài test."""
    db_file = tmp_path / "unit_storage.db"
    repo = LegalRepository.from_url(f"sqlite:///{db_file.as_posix()}", init_schema=True)
    try:
        yield repo
    finally:
        repo.engine.dispose()


def test_domain_enums_and_normative_invariants() -> None:
    """Kiểm tra ánh xạ v1 <-> v2 của LegalDomain và quy chế tính quy phạm của DocumentGroup."""
    assert LegalDomain.from_v1("dan_su") is LegalDomain.CIVIL_LAW
    assert LegalDomain.from_v1("LAO_DONG") is LegalDomain.LABOR_LAW
    assert LegalDomain.from_v1("thuong_mai") is LegalDomain.COMMERCIAL_LAW
    assert LegalDomain.from_v1("doanh_nghiep") is LegalDomain.ENTERPRISE_LAW
    assert LegalDomain.from_v1("ENTERPRISE_LAW") is LegalDomain.ENTERPRISE_LAW
    assert LegalDomain.to_v1(LegalDomain.LABOR_LAW) == "lao_dong"

    with pytest.raises(ValueError):
        LegalDomain.from_v1("hinh_su")

    assert DocumentGroup.VBQPPL.is_normative is True
    assert DocumentGroup.VAN_BAN_HOP_NHAT.is_normative is False
    assert DocumentGroup.HE_THONG_HOA_PHAP_DIEN.is_normative is False
    assert DocumentGroup.VAN_BAN_HANH_CHINH.is_normative is False
    assert DocumentGroup.DIEU_UOC_QUOC_TE.is_normative is False
    assert DocumentGroup.TAI_LIEU_THAM_KHAO.is_normative is False

    assert len(ValidityStatus) == 7
    assert ValidityStatus.from_source_label("Còn hiệu lực") is ValidityStatus.EFFECTIVE
    assert ValidityStatus.from_source_label("Hết hiệu lực một phần") is ValidityStatus.PARTIALLY_EFFECTIVE
    assert ValidityStatus.from_source_label("Chưa có hiệu lực") is ValidityStatus.NOT_YET_EFFECTIVE
    assert ValidityStatus.from_source_label("Hết hiệu lực") is ValidityStatus.EXPIRED
    assert ValidityStatus.from_source_label("Đã bị bãi bỏ") is ValidityStatus.REPEALED
    assert ValidityStatus.from_source_label("Ngưng hiệu lực") is ValidityStatus.SUSPENDED
    assert ValidityStatus.from_source_label(None) is ValidityStatus.UNKNOWN
    assert ValidityStatus.EFFECTIVE.label_vi == "Còn hiệu lực"

    assert len(DocumentType) == 13
    assert len(RelationType) == 10
    assert len(UnitLevel) == 7
    assert len(PipelineStage) == 7
    assert RelationType.REPLACES.affects_validity is True
    assert RelationType.REFERENCES.affects_validity is False


def test_taxonomy_catalog_exact_4_domains_47_topics() -> None:
    """Xác minh danh mục chuẩn gồm đúng 4 lĩnh vực và 47 chủ đề khớp PROJECT_BRIEF.md."""
    assert len(DOMAIN_CATALOG) == 4
    assert len(TOPIC_CATALOG) == 47

    expected_counts = {
        LegalDomain.CIVIL_LAW: 11,
        LegalDomain.LABOR_LAW: 12,
        LegalDomain.COMMERCIAL_LAW: 12,
        LegalDomain.ENTERPRISE_LAW: 12,
    }
    for domain, count in expected_counts.items():
        topics = get_topics_by_domain(domain)
        assert len(topics) == count
        assert {t.code for t in topics} == EXPECTED_TOPICS_BY_DOMAIN[domain]
        for topic in topics:
            assert topic.name_vi.strip()
            assert len(topic.keywords) >= 4
            assert all(kw.strip() for kw in topic.keywords)

    assert resolve_authority_from_number("91/2015/QH13").authority_id == "QUOC_HOI"
    assert resolve_authority_from_number("145/2020/NĐ-CP").authority_id == "CHINH_PHU"
    assert resolve_authority_from_number("10/2020/TT-BLĐTBXH").authority_id == "BO_LAO_DONG_TBXH"
    vbhn_auth = resolve_authority_from_number("01/VBHN-VPQH")
    assert vbhn_auth is not None
    assert vbhn_auth.authority_id == "VAN_PHONG_QUOC_HOI"
    assert vbhn_auth.can_issue_normative is False


def test_sqlite_wal_and_memory_engine_pragmas(tmp_path: Path) -> None:
    """Kiểm tra PRAGMA WAL + foreign_keys trên file SQLite và StaticPool trên :memory:."""
    wal_db = tmp_path / "nested" / "pragma_wal.db"
    file_engine = create_db_engine(f"sqlite:///{wal_db.as_posix()}")
    try:
        init_db(file_engine)
        with file_engine.connect() as conn:
            journal_mode = str(conn.execute(text("PRAGMA journal_mode;")).scalar()).lower()
            fk_enabled = int(conn.execute(text("PRAGMA foreign_keys;")).scalar())
        assert journal_mode == "wal"
        assert fk_enabled == 1
    finally:
        file_engine.dispose()

    mem_repo = LegalRepository.from_url("sqlite:///:memory:", init_schema=True)
    try:
        with mem_repo.engine.connect() as conn:
            fk_mem = int(conn.execute(text("PRAGMA foreign_keys;")).scalar())
        assert fk_mem == 1
        stats = mem_repo.seed_reference_data()
        assert stats["domains"] == 4
        assert stats["topics"] == 47
    finally:
        mem_repo.engine.dispose()


def test_seed_reference_data_idempotent(sqlite_repo: LegalRepository) -> None:
    """Chạy seed_reference_data nhiều lần liên tiếp không gây trùng lặp hay lỗi khóa."""
    first = sqlite_repo.seed_reference_data()
    second = sqlite_repo.seed_reference_data()

    assert first == {"domains": 4, "topics": 47, "authorities": len(AUTHORITY_LIST)}
    assert second == first
    assert len(sqlite_repo.list_domains()) == 4
    assert len(sqlite_repo.list_topics()) == 47
    assert len(sqlite_repo.list_topics(domain="lao_dong")) == 12
    assert len(sqlite_repo.list_authorities()) == len(AUTHORITY_LIST)


def test_upsert_document_bundle_multilabel_vbhn_guard_and_dates(
    sqlite_repo: LegalRepository,
) -> None:
    """Kiểm tra chặn VBHN gắn is_normative=True, kiểm định ngày, lọc đa nhãn và xoay hash."""
    sqlite_repo.seed_reference_data()
    initial_hash = sqlite_repo.get_corpus_version_hash()

    # Cấm gán is_normative=True cho Văn bản hợp nhất
    with pytest.raises(ValueError, match="VAN_BAN_HOP_NHAT"):
        sqlite_repo.upsert_document_bundle(
            doc_id="VBHN_01",
            official_number="01/VBHN-VPQH",
            title="Văn bản hợp nhất Luật Doanh nghiệp",
            doc_group=DocumentGroup.VAN_BAN_HOP_NHAT,
            doc_type=DocumentType.CONSOLIDATED_DOC,
            is_normative=True,
        )

    # Cấm ngày sai định dạng hoặc expiry_date < effective_date
    with pytest.raises(InvalidLegalDateError):
        sqlite_repo.upsert_document_bundle(
            doc_id="BAD_DATE_1",
            official_number="99/2024/NĐ-CP",
            title="Nghị định ngày lỗi",
            issued_date="2024-02-30",
        )

    with pytest.raises(InvalidLegalDateError):
        sqlite_repo.upsert_document_bundle(
            doc_id="BAD_DATE_2",
            official_number="98/2024/NĐ-CP",
            title="Nghị định mâu thuẫn khoảng hiệu lực",
            effective_date="2025-01-01",
            expiry_date="2024-01-01",
        )

    # Nạp Văn bản hợp nhất hợp lệ (tự suy is_normative=False)
    vbhn_doc = sqlite_repo.upsert_document_bundle(
        doc_id="VBHN_LDN_01",
        official_number="01/VBHN-VPQH",
        title="Văn bản hợp nhất Luật Doanh nghiệp",
        doc_group=DocumentGroup.VAN_BAN_HOP_NHAT,
        doc_type=DocumentType.CONSOLIDATED_DOC,
        issued_date="2022-03-10",
        effective_date="2022-03-01",
        validity_status=ValidityStatus.EFFECTIVE,
        domains=[LegalDomain.ENTERPRISE_LAW],
        topics=["ENTERPRISE_GENERAL", "CORPORATE_GOVERNANCE"],
    )
    assert vbhn_doc.is_normative is False
    after_first_hash = sqlite_repo.get_corpus_version_hash()
    assert after_first_hash != initial_hash

    # Nạp Nghị định giao thoa liên lĩnh vực Lao động & Doanh nghiệp
    sqlite_repo.upsert_document_bundle(
        doc_id="ND145_2020_NDCP",
        official_number="145/2020/NĐ-CP",
        title="Nghị định 145/2020/NĐ-CP hướng dẫn Bộ luật Lao động về điều kiện lao động",
        doc_group=DocumentGroup.VBQPPL,
        doc_type=DocumentType.DECREE,
        issued_date="2020-12-14",
        effective_date="2021-02-01",
        validity_status=ValidityStatus.EFFECTIVE,
        primary_source_url="https://vbpl.vn/TW/Pages/vbpq-toanvan.aspx?ItemID=146055",
        sources=[SourceRecord(source_url="https://vbpl.vn/TW/Pages/vbpq-toanvan.aspx?ItemID=146055")],
        version=VersionRecord(
            version_id="ND145_2020_NDCP_v1",
            valid_from="2021-02-01",
            validity_status=ValidityStatus.EFFECTIVE,
        ),
        domains=[
            DomainAssignment(LegalDomain.LABOR_LAW, confidence=0.95, is_primary=True),
            DomainAssignment(LegalDomain.ENTERPRISE_LAW, confidence=0.72, is_primary=False),
        ],
        topics=[
            TopicAssignment("LABOR_CONTRACT", confidence=0.92),
            TopicAssignment("CORPORATE_GOVERNANCE", confidence=0.70),
        ],
        units=[
            UnitRecord(
                unit_id="ND145_2020_NDCP_Dieu50A",
                level=UnitLevel.ARTICLE,
                number="50A",
                title="Điều khoản bổ sung thử nghiệm",
                text="Nội dung điều 50A.",
                order_index=0,
            ),
            UnitRecord(
                unit_id="ND145_2020_NDCP_Dieu50A_Khoan1",
                level=UnitLevel.CLAUSE,
                number="1",
                text="Nội dung khoản 1 điều 50A.",
                parent_id="ND145_2020_NDCP_Dieu50A",
                order_index=1,
            ),
        ],
        chunks=[
            ChunkRecord(
                chunk_id="ND145_2020_NDCP_Dieu50A_Khoan1",
                unit_id="ND145_2020_NDCP_Dieu50A_Khoan1",
                content="Nội dung khoản 1 điều 50A.",
                contextualized_content="Nghị định 145 - Điều 50A - Khoản 1\nNội dung khoản 1 điều 50A.",
            )
        ],
    )

    # Kiểm tra tra cứu đa nhãn không nhân đôi dòng và tra Điều có chữ cái không phân biệt hoa/thường
    ent_docs = sqlite_repo.list_documents(domain="doanh_nghiep")
    assert [d.doc_id for d in ent_docs] == ["ND145_2020_NDCP", "VBHN_LDN_01"]

    normative_ent = sqlite_repo.list_documents(
        domain=LegalDomain.ENTERPRISE_LAW,
        doc_group=DocumentGroup.VBQPPL,
    )
    assert [d.doc_id for d in normative_ent] == ["ND145_2020_NDCP"]

    gov_docs = sqlite_repo.list_documents(topic="corporate_governance")
    assert len(gov_docs) == 2

    art_50a = sqlite_repo.get_unit_by_article("nd145_2020_ndcp", "Điều 50a")
    assert art_50a is not None
    assert art_50a.unit_id == "ND145_2020_NDCP_Dieu50A"


def test_relations_concepts_and_sync_jobs(sqlite_repo: LegalRepository) -> None:
    """Kiểm tra đồ thị quan hệ cấp Văn bản & Điều/Khoản, khái niệm pháp lý và nhật ký sync_jobs."""
    sqlite_repo.seed_reference_data()
    for did, num, title in (
        ("DOC_OLD", "10/2020/QH14", "Luật Cũ"),
        ("DOC_NEW", "20/2024/QH15", "Luật Sửa đổi"),
    ):
        sqlite_repo.upsert_document_bundle(
            doc_id=did,
            official_number=num,
            title=title,
            effective_date="2021-01-01",
            validity_status=ValidityStatus.EFFECTIVE,
            units=[
                UnitRecord(
                    unit_id=f"{did}_Dieu1",
                    level=UnitLevel.ARTICLE,
                    number="1",
                    title="Phạm vi",
                    text="Nội dung",
                )
            ],
        )

    # Thêm cạnh 2 lần phải lũy đẳng
    sqlite_repo.add_document_relation(
        "DOC_NEW",
        "DOC_OLD",
        RelationType.AMENDS,
        effective_date="2025-01-01",
        description="Sửa đổi một số điều",
    )
    sqlite_repo.add_document_relation(
        "DOC_NEW",
        "DOC_OLD",
        RelationType.AMENDS,
        effective_date="2025-01-01",
        description="Sửa đổi một số điều (cập nhật)",
    )
    outgoing = sqlite_repo.get_document_relations("DOC_NEW", direction="outgoing")
    incoming = sqlite_repo.get_document_relations("DOC_OLD", direction="incoming")
    assert len(outgoing) == 1
    assert len(incoming) == 1
    assert outgoing[0].description == "Sửa đổi một số điều (cập nhật)"

    sqlite_repo.add_provision_relation(
        "DOC_NEW_Dieu1",
        "DOC_OLD_Dieu1",
        RelationType.AMENDS,
        effective_date="2025-01-01",
    )
    sqlite_repo.add_provision_relation(
        "DOC_NEW_Dieu1",
        "DOC_OLD_Dieu1",
        RelationType.AMENDS,
        effective_date="2025-01-01",
    )
    prov_rels = sqlite_repo.get_provision_relations(
        "DOC_OLD_Dieu1",
        direction="incoming",
        relation_type=RelationType.AMENDS,
    )
    assert len(prov_rels) == 1

    concept = sqlite_repo.upsert_legal_concept(
        "CONCEPT_HOP_DONG",
        "Hợp đồng dân sự",
        domain_code=LegalDomain.CIVIL_LAW,
        definition_text="Sự thỏa thuận giữa các bên về việc xác lập, thay đổi hoặc chấm dứt quyền, nghĩa vụ.",
        defining_unit_id="DOC_OLD_Dieu1",
        aliases=["Hợp đồng"],
        linked_unit_ids=[("DOC_OLD_Dieu1", 1.0)],
    )
    assert concept.concept_id == "CONCEPT_HOP_DONG"

    job = sqlite_repo.record_sync_job(
        "vbpl_connector",
        "COMPLETED",
        job_id="job_test_01",
        scanned_count=10,
        inserted_count=2,
        skipped_count=8,
    )
    assert job.inserted_count == 2
    assert len(sqlite_repo.list_sync_jobs(connector_name="vbpl_connector")) == 1


def test_chat_session_and_turn_crud_cascade(sqlite_repo: LegalRepository) -> None:
    """Kiểm tra trọn vẹn vòng đời phiên hội thoại: tạo, thêm lượt, đổi tên, ghim và xóa cascade."""
    s1 = sqlite_repo.create_session("Hỏi về thời gian thử việc", domain_filter="lao_dong")
    s2 = sqlite_repo.create_session("Hỏi về vốn điều lệ CTCP", domain_filter=LegalDomain.ENTERPRISE_LAW)

    t0 = sqlite_repo.add_turn(s1.session_id, "user", "Thử việc tối đa bao nhiêu ngày?")
    t1 = sqlite_repo.add_turn(
        s1.session_id,
        "assistant",
        "Không quá 60 ngày đối với công việc cần trình độ cao đẳng trở lên [BLLD2019_Dieu25_Khoan1].",
        event_date="2024-05-01",
        citations=["BLLD2019_Dieu25_Khoan1"],
        validity_notices=[{"doc_id": "BLLD2019", "status": "EFFECTIVE"}],
        latency_ms=142.5,
    )
    assert t0.turn_index == 0
    assert t1.turn_index == 1
    assert len(sqlite_repo.list_turns(s1.session_id)) == 2

    renamed = sqlite_repo.rename_session(s1.session_id, "Thời gian thử việc BLLĐ 2019")
    assert renamed.title == "Thời gian thử việc BLLĐ 2019"

    pinned = sqlite_repo.toggle_pin_session(s1.session_id)
    assert pinned.is_pinned is True

    ordered = sqlite_repo.list_sessions(pinned_first=True)
    assert [s.session_id for s in ordered] == [s1.session_id, s2.session_id]

    unpinned = sqlite_repo.toggle_pin_session(s1.session_id)
    assert unpinned.is_pinned is False

    assert sqlite_repo.delete_session(s1.session_id) is True
    assert sqlite_repo.delete_session(s1.session_id) is False
    assert sqlite_repo.get_session(s1.session_id) is None

    with sqlite_repo.session() as session:
        remaining_turns = session.scalars(
            select(ChatTurnModel).where(ChatTurnModel.session_id == s1.session_id)
        ).all()
    assert remaining_turns == []


def test_acid_transaction_rollback_on_mid_bundle_failure(sqlite_repo: LegalRepository) -> None:
    """Chứng minh tính nguyên tử ACID: lỗi ở phần tử con cuối bundle phải rollback toàn bộ văn bản."""
    sqlite_repo.seed_reference_data()
    hash_before = sqlite_repo.get_corpus_version_hash()

    with pytest.raises(InvalidLegalDateError):
        sqlite_repo.upsert_document_bundle(
            doc_id="ATOMIC_ROLLBACK_DOC",
            official_number="77/2024/QH15",
            title="Luật Kiểm tra Giao dịch Nguyên tử",
            issued_date="2024-06-01",
            effective_date="2025-01-01",
            validity_status=ValidityStatus.NOT_YET_EFFECTIVE,
            domains=[LegalDomain.CIVIL_LAW],
            units=[
                UnitRecord(
                    unit_id="ATOMIC_ROLLBACK_DOC_Dieu1",
                    level=UnitLevel.ARTICLE,
                    number="1",
                    title="Điều hợp lệ",
                    text="Nội dung hợp lệ",
                    order_index=0,
                ),
                UnitRecord(
                    unit_id="ATOMIC_ROLLBACK_DOC_Dieu2",
                    level=UnitLevel.ARTICLE,
                    number="2",
                    title="Điều có ngày hiệu lực lỗi",
                    text="Nội dung gây lỗi rollback",
                    effective_from="2025-99-99",
                    order_index=1,
                ),
            ],
        )

    assert sqlite_repo.get_document("ATOMIC_ROLLBACK_DOC") is None
    assert sqlite_repo.get_unit("ATOMIC_ROLLBACK_DOC_Dieu1") is None
    assert sqlite_repo.get_corpus_version_hash() == hash_before


def test_migrate_v1_corpus_real_5_laws_lossless_and_idempotent(tmp_path: Path) -> None:
    """Chạy migration thật cả 5 bộ luật trên tmp_path/test_legal.db và kiểm định lũy đẳng 100%."""
    db_file = tmp_path / "test_legal.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    repo = LegalRepository.from_url(db_url, init_schema=True)
    try:
        summary1 = migrate_v1_corpus(repo, migrated_at="2026-12-07T07:00:00+00:00")

        assert summary1.documents_count == 5
        assert summary1.articles_count == 1693
        assert summary1.chunks_count == 4853
        assert summary1.parts_count == 6
        assert summary1.relations_count == 1

        # Xác nhận số Điều từng bộ luật khớp kho gốc
        expected_articles = {
            "BLDS2015": 689,
            "LTM2005": 324,
            "BLLD2012": 242,
            "BLLD2019": 220,
            "LDN2020": 218,
        }
        for doc_id, exp_art_cnt in expected_articles.items():
            doc = repo.get_document(doc_id)
            assert doc is not None
            assert doc.issued_date is not None
            assert doc.official_number
            assert doc.primary_source_url and doc.primary_source_url.startswith("https://vbpl.vn/")
            assert repo.count_units(doc_id=doc_id, level=UnitLevel.ARTICLE) == exp_art_cnt

        # Xác nhận BLDS2015 giữ đúng cây Part -> Chapter
        blds_parts = repo.get_document_units("BLDS2015", level=UnitLevel.PART)
        assert len(blds_parts) == 6
        blds_part1_chapters = repo.get_document_units(
            "BLDS2015",
            level=UnitLevel.CHAPTER,
            parent_id=blds_parts[0].unit_id,
        )
        assert len(blds_part1_chapters) >= 1

        # Xác nhận toàn bộ 4.853 chunk clause_header bảo toàn đủ metadata và neo vào legal_units
        with repo.session() as session:
            all_chunks = session.scalars(select(ChunkModel)).all()
        assert len(all_chunks) == 4853
        for ch in all_chunks:
            assert ch.chunk_variant == "clause_header"
            assert ch.unit_id is not None
            assert ch.official_number
            assert ch.issued_date is not None
            assert ch.effective_date is not None
            assert ch.source_url and ch.source_url.startswith("https://vbpl.vn/")
            assert ch.collected_at
            assert ch.updated_at
            assert "\n" in ch.contextualized_content

        # Xác nhận lọc hiệu lực thời gian RQ4 trên BLLD2012 vs BLLD2019
        labor_2018 = repo.list_documents(domain="LABOR_LAW", effective_at="2018-06-01")
        assert [d.doc_id for d in labor_2018] == ["BLLD2012"]

        labor_2023 = repo.list_documents(domain="LABOR_LAW", effective_at="2023-06-01")
        assert [d.doc_id for d in labor_2023] == ["BLLD2019"]

        # Xác nhận cạnh quan hệ lịch sử BLLD2019 REPLACES BLLD2012 (2021-01-01)
        rels = repo.get_document_relations(
            "BLLD2012",
            direction="incoming",
            relation_type=RelationType.REPLACES,
        )
        assert len(rels) == 1
        assert rels[0].source_doc_id == "BLLD2019"
        assert rels[0].target_doc_id == "BLLD2012"
        assert rels[0].effective_date == "2021-01-01"

        first_collected = repo.get_document("BLDS2015").collected_at

        # Chạy lần 2 liên tiếp (và lần 3 qua CLI) -> Lũy đẳng 100%, không nhân đôi bản ghi!
        summary2 = migrate_v1_corpus(repo, migrated_at="2026-12-07T08:00:00+00:00")
        assert summary2.documents_count == 5
        assert summary2.units_count == summary1.units_count
        assert summary2.articles_count == 1693
        assert summary2.chunks_count == 4853

        exit_code = migrate_cli_main(["--db-url", db_url])
        assert exit_code == 0

        assert len(repo.list_documents()) == 5
        assert repo.count_units() == summary1.units_count
        assert repo.count_units(level=UnitLevel.ARTICLE) == 1693
        assert repo.count_chunks(chunk_variant="clause_header") == 4853
        assert repo.get_document("BLDS2015").collected_at == first_collected

        with repo.session() as session:
            rel_total = len(session.scalars(select(DocumentRelationModel)).all())
        assert rel_total == 1
    finally:
        repo.engine.dispose()
