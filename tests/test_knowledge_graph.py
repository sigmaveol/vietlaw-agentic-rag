"""Kiểm thử Dịch vụ Đồ thị Tri thức Pháp luật & Graph-Enhanced RAG (`TASK-011`)."""
from __future__ import annotations

from pathlib import Path

from src.domain.enums import DocumentGroup, DocumentType, RelationType, UnitLevel, ValidityStatus
from src.services import KnowledgeGraphService
from src.storage.repositories import LegalRepository


def test_knowledge_graph_bfs_cycle_safe_and_temporal_rag_expansion(tmp_path: Path) -> None:
    """Truy vấn BFS không lặp vô hạn khi có cạnh hai chiều; expand_rag_evidence lọc/bổ sung đúng theo event_date."""
    repo = LegalRepository.from_url(f"sqlite:///{(tmp_path / 'kg.db').as_posix()}")
    repo.seed_reference_data()

    # 1. Nạp LDN2020 (Điều 49 gốc và Điều 50 bị bãi bỏ từ 2022-03-01)
    repo.upsert_document_bundle(
        doc_id="LDN2020",
        official_number="59/2020/QH14",
        title="Luật Doanh nghiệp 2020",
        effective_date="2021-01-01",
        validity_status=ValidityStatus.PARTIALLY_EFFECTIVE,
        units=[
            {"unit_id": "LDN2020_Dieu49", "level": UnitLevel.ARTICLE, "number": "49", "title": "Quyền thành viên", "text": "Bản gốc Điều 49."},
            {"unit_id": "LDN2020_Dieu50", "level": UnitLevel.ARTICLE, "number": "50", "title": "Nghĩa vụ cũ", "text": "Bản gốc Điều 50."},
        ],
    )

    # 2. Nạp Luật sửa đổi L03_2022 (có hiệu lực 2022-03-01) sửa Điều 49 và bãi bỏ Điều 50
    repo.upsert_document_bundle(
        doc_id="L03_2022",
        official_number="03/2022/QH15",
        title="Luật sửa đổi Luật Doanh nghiệp 2022",
        effective_date="2022-03-01",
        validity_status=ValidityStatus.EFFECTIVE,
        units=[
            {"unit_id": "L03_2022_Dieu7", "level": UnitLevel.ARTICLE, "number": "7", "title": "Sửa đổi LDN", "text": "Sửa đổi khoản 2 Điều 49 của Luật số 59/2020/QH14; bãi bỏ Điều 50 của Luật số 59/2020/QH14."},
        ],
    )

    # 3. Nạp Văn bản hợp nhất VBHN_LDN hợp nhất cả hai + thêm cạnh tham chiếu ngược để tạo chu trình đồ thị
    repo.upsert_document_bundle(
        doc_id="VBHN_LDN",
        official_number="08/VBHN-VPQH",
        title="Văn bản hợp nhất Luật Doanh nghiệp",
        doc_group=DocumentGroup.VAN_BAN_HOP_NHAT,
        doc_type=DocumentType.CONSOLIDATED_DOC,
        effective_date="2022-04-05",
        validity_status=ValidityStatus.EFFECTIVE,
    )
    repo.add_document_relation("VBHN_LDN", "LDN2020", RelationType.CONSOLIDATES, effective_date="2022-04-05")
    repo.add_document_relation("VBHN_LDN", "L03_2022", RelationType.CONSOLIDATES, effective_date="2022-04-05")
    repo.add_document_relation("LDN2020", "L03_2022", RelationType.RELATED_TO)

    kg = KnowledgeGraphService(repo)
    kg.extract_and_persist(
        "L03_2022",
        "Điều 7. Sửa đổi LDN\nSửa đổi Điều 49 của Luật số 59/2020/QH14.\nBãi bỏ Điều 50 của Luật số 59/2020/QH14.",
        effective_date="2022-03-01",
    )

    subgraph = kg.get_document_subgraph("LDN2020", depth=2).to_dict()
    assert subgraph["node_count"] == 3
    assert subgraph["edge_count"] >= 3

    neighborhood = kg.get_provision_neighborhood("LDN2020_Dieu49")
    assert neighborhood["exists"] is True
    assert any(r["relation_type"] == "AMENDS" for r in neighborhood["incoming"])

    raw_chunks = [
        {"chunk_id": "LDN2020_Dieu49", "law_id": "LDN2020", "content": "Bản gốc Điều 49."},
        {"chunk_id": "LDN2020_Dieu50", "law_id": "LDN2020", "content": "Bản gốc Điều 50."},
        {"chunk_id": "VBHN_LDN_Dieu1", "law_id": "VBHN_LDN", "content": "Nội dung hợp nhất."},
    ]

    # Tại năm 2021 (trước khi L03_2022 có hiệu lực): Điều 50 vẫn còn hiệu lực, chưa kèm L03_2022_Dieu7
    ev_2021 = kg.expand_rag_evidence(raw_chunks[:2], event_date="2021-06-01")
    ids_2021 = [c["chunk_id"] for c in ev_2021]
    assert "LDN2020_Dieu50" in ids_2021
    assert "L03_2022_Dieu7" not in ids_2021

    # Tại năm 2023 (sau khi L03_2022 có hiệu lực): Điều 50 bị loại do đã REPEALED, L03_2022_Dieu7 tự động được đính kèm,
    # và chunk từ VBHN_LDN được gắn normative_citations trỏ về LDN2020 + L03_2022!
    ev_2023 = kg.expand_rag_evidence(raw_chunks, event_date="2023-06-01")
    ids_2023 = [c["chunk_id"] for c in ev_2023]
    assert "LDN2020_Dieu50" not in ids_2023
    assert "LDN2020_Dieu49" in ids_2023
    assert "L03_2022_Dieu7" in ids_2023
    vbhn_item = next(c for c in ev_2023 if c["chunk_id"] == "VBHN_LDN_Dieu1")
    assert vbhn_item["is_consolidated"] is True
    assert len(vbhn_item["normative_citations"]) == 2
