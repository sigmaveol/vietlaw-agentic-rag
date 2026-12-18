"""Kiểm thử bộ trích xuất 10 loại quan hệ pháp lý (`TASK-010`)."""
from __future__ import annotations

from src.domain.enums import RelationType
from src.nlp import LegalRelationExtractor


def test_extracts_all_major_document_and_provision_relations() -> None:
    """Nhận diện đầy đủ các loại quan hệ cấp văn bản và điều khoản, tách biệt bãi bỏ một phần vs toàn bộ."""
    sample_text = """
    Căn cứ Bộ luật Lao động số 45/2019/QH14;
    Nghị định này quy định chi tiết một số điều của Bộ luật Lao động số 45/2019/QH14.
    Điều 1. Sửa đổi, bổ sung và dẫn chiếu
    1. Sửa đổi, bổ sung khoản 2 Điều 49 của Luật Doanh nghiệp số 59/2020/QH14 về quyền thành viên.
    2. Bổ sung Điều 50a vào sau Điều 50 của Luật số 59/2020/QH14.
    3. Lãi suất chậm trả áp dụng theo quy định tại khoản 1 Điều 468 của Bộ luật Dân sự và theo quy định tại Điều 2 của Nghị định này.
    Điều 2. Hiệu lực thi hành
    1. Bãi bỏ khoản 3 Điều 10 của Nghị định số 05/2015/NĐ-CP.
    2. Bãi bỏ toàn bộ Thông tư số 17/2015/TT-BLĐTBXH.
    3. Tạm ngưng hiệu lực Điều 4 của Thông tư số 10/2020/TT-BLĐTBXH.
    4. Nghị định này thay thế Nghị định số 148/2018/NĐ-CP và hợp nhất Nghị định số 44/2013/NĐ-CP, có liên quan trực tiếp đến Luật số 36/2005/QH11.
    """
    extractor = LegalRelationExtractor()
    result = extractor.extract(sample_text, source_doc_id="ND145_2020_NDCP", effective_date="2021-02-01")

    doc_types = {(r.target_doc_id, r.relation_type): r for r in result.document_relations}
    assert ("BLLD2019", RelationType.IMPLEMENTS) in doc_types
    assert ("BLLD2019", RelationType.GUIDES) in doc_types
    assert ("LDN2020", RelationType.AMENDS) in doc_types
    assert ("LDN2020", RelationType.SUPPLEMENTS) in doc_types
    assert ("ND_CP_2015_05", RelationType.REPEALS) in doc_types
    assert doc_types[("ND_CP_2015_05", RelationType.REPEALS)].is_partial is True
    assert ("TT_BLDTBXH_2015_17", RelationType.REPEALS) in doc_types
    assert doc_types[("TT_BLDTBXH_2015_17", RelationType.REPEALS)].is_partial is False
    assert ("TT_BLDTBXH_2020_10", RelationType.SUSPENDS) in doc_types
    assert ("ND_CP_2018_148", RelationType.REPLACES) in doc_types
    assert ("ND_CP_2013_44", RelationType.CONSOLIDATES) in doc_types
    assert ("LTM2005", RelationType.RELATED_TO) in doc_types

    prov_targets = {(p.source_unit_id, p.target_unit_id, p.relation_type) for p in result.provision_relations}
    assert ("ND145_2020_NDCP_Dieu1", "LDN2020_Dieu49_Khoan2", RelationType.AMENDS) in prov_targets
    assert ("ND145_2020_NDCP_Dieu1", "LDN2020_Dieu50a", RelationType.SUPPLEMENTS) in prov_targets
    assert ("ND145_2020_NDCP_Dieu1", "BLDS2015_Dieu468_Khoan1", RelationType.REFERENCES) in prov_targets
    # Tham chiếu nội bộ ("Điều 2 của Nghị định này") phải trỏ đúng về cùng source_doc_id
    assert ("ND145_2020_NDCP_Dieu1", "ND145_2020_NDCP_Dieu2", RelationType.REFERENCES) in prov_targets
    assert ("ND145_2020_NDCP_Dieu2", "ND_CP_2015_05_Dieu10_Khoan3", RelationType.REPEALS) in prov_targets
