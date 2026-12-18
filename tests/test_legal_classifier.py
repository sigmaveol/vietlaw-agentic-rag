"""Kiểm thử toàn diện Bộ Phân loại Đa nhãn Văn bản Pháp luật (`TASK-006`)."""
from __future__ import annotations

import pytest

from src.domain.enums import DocumentGroup, DocumentType, LegalDomain
from src.domain.taxonomy import AUTHORITY_CATALOG, DOMAIN_CATALOG, TOPIC_CATALOG
from src.nlp.classifier import (
    ClassificationResult,
    DomainPrediction,
    LegalDocumentClassifier,
    TopicPrediction,
)
from src.nlp.taxonomy_rules import (
    analyze_official_number,
    compute_term_specificity_weight,
)


@pytest.fixture()
def classifier() -> LegalDocumentClassifier:
    """Thể hiện mặc định của `LegalDocumentClassifier` không dùng mô hình nhúng ngoài."""
    return LegalDocumentClassifier()


# =============================================================================
# 1. KIỂM THỬ NHÓM VĂN BẢN (VBQPPL vs VBHN vs PHÁP ĐIỂN vs HÀNH CHÍNH)
# =============================================================================


@pytest.mark.parametrize(
    ("title", "official_number", "issuing_authority", "expected_type", "expected_auth", "expected_domain"),
    [
        (
            "Bộ luật Dân sự",
            "91/2015/QH13",
            "Quốc hội",
            DocumentType.CODE,
            "QUOC_HOI",
            LegalDomain.CIVIL_LAW,
        ),
        (
            "Bộ luật Lao động",
            "45/2019/QH14",
            "Quốc hội",
            DocumentType.CODE,
            "QUOC_HOI",
            LegalDomain.LABOR_LAW,
        ),
        (
            "Luật Doanh nghiệp",
            "59/2020/QH14",
            "Quốc hội",
            DocumentType.LAW,
            "QUOC_HOI",
            LegalDomain.ENTERPRISE_LAW,
        ),
        (
            "Luật Thương mại",
            "36/2005/QH11",
            "Quốc hội",
            DocumentType.LAW,
            "QUOC_HOI",
            LegalDomain.COMMERCIAL_LAW,
        ),
        (
            "Nghị định quy định chi tiết và hướng dẫn thi hành một số điều của Bộ luật Lao động về điều kiện lao động và quan hệ lao động",
            "145/2020/NĐ-CP",
            "Chính phủ",
            DocumentType.DECREE,
            "CHINH_PHU",
            LegalDomain.LABOR_LAW,
        ),
        (
            "Thông tư quy định chi tiết và hướng dẫn thi hành một số điều của Bộ luật Lao động về nội dung của hợp đồng lao động, Hội đồng thương lượng tập thể",
            "10/2020/TT-BLĐTBXH",
            "Bộ Lao động - Thương binh và Xã hội",
            DocumentType.CIRCULAR,
            "BO_LAO_DONG_TBXH",
            LegalDomain.LABOR_LAW,
        ),
        (
            "Thông tư liên tịch hướng dẫn việc đăng ký thế chấp quyền sử dụng đất, tài sản gắn liền với đất",
            "09/2016/TTLT-BTP-BTNMT",
            "Bộ Tư pháp",
            DocumentType.JOINT_CIRCULAR,
            "BO_TU_PHAP",
            LegalDomain.CIVIL_LAW,
        ),
    ],
)
def test_classify_standard_vbqppl_documents(
    classifier: LegalDocumentClassifier,
    title: str,
    official_number: str,
    issuing_authority: str,
    expected_type: DocumentType,
    expected_auth: str,
    expected_domain: LegalDomain,
) -> None:
    """Các loại hình VBQPPL chuẩn phải nhận `VBQPPL`, `is_normative=True` và đúng thẩm quyền."""
    res = classifier.classify(
        title=title,
        official_number=official_number,
        issuing_authority=issuing_authority,
    )
    assert isinstance(res, ClassificationResult)
    assert res.doc_group is DocumentGroup.VBQPPL
    assert res.doc_type is expected_type
    assert res.is_normative is True
    assert res.authority_code == expected_auth
    assert res.authority_code in AUTHORITY_CATALOG
    assert res.primary_domain is expected_domain
    assert res.reasoning


@pytest.mark.parametrize(
    ("title", "official_number", "content", "issuing_authority", "expected_auth"),
    [
        (
            "Luật Doanh nghiệp",
            "08/VBHN-VPQH",
            "Luật Doanh nghiệp số 59/2020/QH14 được sửa đổi, bổ sung bởi Luật số 03/2022/QH15.",
            "",
            "VAN_PHONG_QUOC_HOI",
        ),
        (
            "Nghị định quy định chi tiết Luật Thương mại về hoạt động xúc tiến thương mại",
            "15/VBHN-BCT",
            "Xác thực văn bản hợp nhất. Hợp nhất từ Nghị định 81/2018/NĐ-CP và Nghị định 128/2024/NĐ-CP.",
            "Bộ Công Thương",
            "BO_CONG_THUONG",
        ),
        (
            "Văn bản hợp nhất Bộ luật Dân sự",
            "",
            "Văn bản này hợp nhất các quy định về giao dịch dân sự và thừa kế.",
            "Văn phòng Quốc hội",
            "VAN_PHONG_QUOC_HOI",
        ),
    ],
)
def test_consolidated_documents_never_treated_as_normative_vbqppl(
    classifier: LegalDocumentClassifier,
    title: str,
    official_number: str,
    content: str,
    issuing_authority: str,
    expected_auth: str,
) -> None:
    """Văn bản hợp nhất (`VBHN`) bắt buộc thuộc `VAN_BAN_HOP_NHAT`, `CONSOLIDATED_DOC`, `is_normative=False`."""
    res = classifier.classify(
        title=title,
        official_number=official_number,
        content=content,
        issuing_authority=issuing_authority,
    )
    assert res.doc_group is DocumentGroup.VAN_BAN_HOP_NHAT
    assert res.doc_type is DocumentType.CONSOLIDATED_DOC
    assert res.is_normative is False
    assert res.authority_code == expected_auth
    assert "VAN_BAN_HOP_NHAT" in res.reasoning


def test_ordinance_about_consolidation_remains_vbqppl(classifier: LegalDocumentClassifier) -> None:
    """Pháp lệnh quy định về công tác hợp nhất (có số hiệu QPPL 01/2012/UBTVQH13) vẫn là VBQPPL."""
    res = classifier.classify(
        title="Pháp lệnh Hợp nhất văn bản quy phạm pháp luật",
        official_number="01/2012/UBTVQH13",
        issuing_authority="Ủy ban Thường vụ Quốc hội",
        content="Điều 1. Phạm vi điều chỉnh. Pháp lệnh này quy định về việc hợp nhất văn bản.",
    )
    assert res.doc_group is DocumentGroup.VBQPPL
    assert res.doc_type is DocumentType.ORDINANCE
    assert res.is_normative is True
    assert res.authority_code == "UBTVQH"


def test_codification_and_systematization_documents(classifier: LegalDocumentClassifier) -> None:
    """Đề mục Bộ Pháp điển và Quyết định công bố hệ thống hóa thuộc `HE_THONG_HOA_PHAP_DIEN`, `is_normative=False`."""
    res_phap_dien = classifier.classify(
        title="Đề mục số 5: Doanh nghiệp thuộc Chủ đề Doanh nghiệp trong Bộ Pháp điển Việt Nam",
        official_number="",
        issuing_authority="Bộ Tư pháp",
        content="Kết quả pháp điển hệ thống quy phạm pháp luật về thành lập và quản trị doanh nghiệp.",
    )
    assert res_phap_dien.doc_group is DocumentGroup.HE_THONG_HOA_PHAP_DIEN
    assert res_phap_dien.is_normative is False
    assert res_phap_dien.primary_domain is LegalDomain.ENTERPRISE_LAW

    res_sys = classifier.classify(
        title="Quyết định công bố kết quả hệ thống hóa văn bản quy phạm pháp luật thuộc lĩnh vực quản lý nhà nước của Bộ Công Thương",
        official_number="385/QĐ-BCT",
        issuing_authority="Bộ Công Thương",
        content="Ban hành kèm theo Quyết định này Danh mục văn bản quy phạm pháp luật hết hiệu lực về thương mại.",
    )
    assert res_sys.doc_group is DocumentGroup.HE_THONG_HOA_PHAP_DIEN
    assert res_sys.doc_type is DocumentType.ADMIN_DECISION
    assert res_sys.is_normative is False
    assert res_sys.authority_code == "BO_CONG_THUONG"


# =============================================================================
# 2. KIỂM THỬ BẪY TIÊU ĐỀ "QUYẾT ĐỊNH", "CHỈ THỊ", "NGHỊ QUYẾT", "CÔNG VĂN"
# =============================================================================


def test_decision_trap_normative_pm_vs_individual_admin_pm(
    classifier: LegalDocumentClassifier,
) -> None:
    """Cùng bắt đầu bằng chữ 'Quyết định' của Thủ tướng: phải tách chính xác QPPL vs Hành chính cá biệt."""
    # 1. Quyết định QPPL của Thủ tướng (có /2020/QĐ-TTg + cấu trúc quy phạm chung)
    qppl_pm = classifier.classify(
        title="Quyết định quy định về việc thực hiện các chính sách hỗ trợ người lao động và người sử dụng lao động gặp khó khăn do đại dịch COVID-19",
        official_number="15/2020/QĐ-TTg",
        issuing_authority="Thủ tướng Chính phủ",
        content=(
            "Căn cứ Luật Tổ chức Chính phủ ngày 19 tháng 6 năm 2015; "
            "Điều 1. Phạm vi điều chỉnh và đối tượng áp dụng. Quyết định này quy định điều kiện, "
            "hồ sơ, trình tự hỗ trợ người lao động tạm hoãn thực hiện hợp đồng lao động."
        ),
    )
    assert qppl_pm.doc_group is DocumentGroup.VBQPPL
    assert qppl_pm.doc_type is DocumentType.PM_DECISION
    assert qppl_pm.is_normative is True
    assert qppl_pm.authority_code == "THU_TUONG_CHINH_PHU"
    assert qppl_pm.primary_domain is LegalDomain.LABOR_LAW

    # 2. Quyết định cá biệt của Thủ tướng (1234/QĐ-TTg không có /năm/, nội dung bổ nhiệm nhân sự)
    admin_pm = classifier.classify(
        title="Quyết định về việc bổ nhiệm ông Nguyễn Văn A giữ chức Thứ trưởng Bộ Công Thương",
        official_number="1234/QĐ-TTg",
        issuing_authority="Thủ tướng Chính phủ",
        content=(
            "Căn cứ Luật Tổ chức Chính phủ; Xét tờ trình của Bộ Công Thương; "
            "Điều 1. Bổ nhiệm có thời hạn ông Nguyễn Văn A giữ chức Thứ trưởng Bộ Công Thương."
        ),
    )
    assert admin_pm.doc_group is DocumentGroup.VAN_BAN_HANH_CHINH
    assert admin_pm.doc_type is DocumentType.ADMIN_DECISION
    assert admin_pm.is_normative is False
    assert admin_pm.authority_code == "THU_TUONG_CHINH_PHU"


def test_decision_trap_without_official_number_and_non_competent_authorities(
    classifier: LegalDocumentClassifier,
) -> None:
    """Kiểm tra bẫy 'Quyết định' khi thiếu số hiệu, sai thẩm quyền Bộ trưởng hoặc đơn vị trực thuộc."""
    # Thiếu số hiệu và không có cấu trúc quy phạm -> tuyệt đối không đoán mò là VBQPPL từ chữ đầu "Quyết định"
    bare_decision = classifier.classify(
        title="Quyết định phê duyệt kế hoạch công tác năm 2025 về xúc tiến thương mại",
        official_number="",
        issuing_authority="Thủ tướng Chính phủ",
        content="Điều 1. Phê duyệt danh sách các đề án xúc tiến thương mại quốc gia năm 2025.",
    )
    assert bare_decision.doc_group is DocumentGroup.VAN_BAN_HANH_CHINH
    assert bare_decision.doc_type is DocumentType.ADMIN_DECISION
    assert bare_decision.is_normative is False

    # Bộ trưởng ban hành Quyết định năm 2024 -> theo Luật BHVBQPPL hiện hành không phải VBQPPL
    minister_decision = classifier.classify(
        title="Quyết định ban hành Quy chế quản lý hoạt động thương mại điện tử nội bộ",
        official_number="18/2024/QĐ-BCT",
        issuing_authority="Bộ Công Thương",
        content="Điều 1. Phạm vi điều chỉnh.",
    )
    assert minister_decision.doc_group is DocumentGroup.VAN_BAN_HANH_CHINH
    assert minister_decision.doc_type is DocumentType.ADMIN_DECISION
    assert minister_decision.is_normative is False
    assert minister_decision.authority_code == "BO_CONG_THUONG"

    # Cục trực thuộc Bộ không có thẩm quyền ban hành VBQPPL (can_issue_normative=False)
    sub_agency_decision = classifier.classify(
        title="Quyết định quy định về kiểm tra xuất xứ hàng hóa xuất khẩu",
        official_number="05/2024/QĐ-XNK",
        issuing_authority="Cục Xuất nhập khẩu - Bộ Công Thương",
        content="Điều 1. Phạm vi điều chỉnh và đối tượng áp dụng đối với thương nhân xuất khẩu.",
    )
    assert sub_agency_decision.doc_group is DocumentGroup.VAN_BAN_HANH_CHINH
    assert sub_agency_decision.doc_type is DocumentType.ADMIN_DECISION
    assert sub_agency_decision.is_normative is False
    assert sub_agency_decision.authority_code == "CO_QUAN_KHAC"

    # UBND cấp tỉnh ban hành Quyết định QPPL (có /2024/QĐ-UBND) vs Quyết định cá biệt (không có /năm/)
    ubnd_qppl = classifier.classify(
        title="Quyết định ban hành Quy định về quản lý hoạt động đấu giá hàng hóa trên địa bàn tỉnh",
        official_number="18/2024/QĐ-UBND",
        issuing_authority="Ủy ban nhân dân tỉnh Bình Dương",
        content="Căn cứ Luật Ban hành văn bản quy phạm pháp luật; Điều 1. Phạm vi điều chỉnh.",
    )
    assert ubnd_qppl.doc_group is DocumentGroup.VBQPPL
    assert ubnd_qppl.is_normative is True
    assert ubnd_qppl.authority_code == "UBND_CAP_TINH"

    ubnd_admin = classifier.classify(
        title="Quyết định về việc xử phạt vi phạm hành chính đối với Công ty TNHH MTV Hoàng Minh",
        official_number="2345/QĐ-UBND",
        issuing_authority="Ủy ban nhân dân tỉnh Bình Dương",
    )
    assert ubnd_admin.doc_group is DocumentGroup.VAN_BAN_HANH_CHINH
    assert ubnd_admin.doc_type is DocumentType.ADMIN_DECISION
    assert ubnd_admin.is_normative is False


def test_directive_resolution_and_official_letter_traps(
    classifier: LegalDocumentClassifier,
) -> None:
    """Kiểm tra bẫy 'Chỉ thị', 'Nghị quyết' (QPPL vs điều hành/doanh nghiệp) và 'Công văn'."""
    # Chỉ thị của Thủ tướng không phải là VBQPPL
    directive = classifier.classify(
        title="Chỉ thị về việc tăng cường công tác an toàn, vệ sinh lao động trong tình hình mới",
        official_number="16/CT-TTg",
        issuing_authority="Thủ tướng Chính phủ",
    )
    assert directive.doc_group is DocumentGroup.VAN_BAN_HANH_CHINH
    assert directive.is_normative is False
    assert directive.authority_code == "THU_TUONG_CHINH_PHU"

    # Nghị quyết của Hội đồng Thẩm phán TAND tối cao (01/2019/NQ-HĐTP) -> VBQPPL
    tandtc_res = classifier.classify(
        title="Nghị quyết hướng dẫn áp dụng một số quy định của pháp luật về lãi, lãi suất, phạt vi phạm",
        official_number="01/2019/NQ-HĐTP",
        issuing_authority="Hội đồng Thẩm phán Tòa án nhân dân tối cao",
        content="Điều 1. Phạm vi điều chỉnh đối với hợp đồng vay tài sản trong Bộ luật Dân sự.",
    )
    assert tandtc_res.doc_group is DocumentGroup.VBQPPL
    assert tandtc_res.doc_type is DocumentType.RESOLUTION
    assert tandtc_res.is_normative is True
    assert tandtc_res.authority_code == "TAND_TOI_CAO"

    # Nghị quyết phiên họp thường kỳ của Chính phủ (105/NQ-CP không có /năm/) -> Hành chính
    cp_admin_res = classifier.classify(
        title="Nghị quyết phiên họp Chính phủ thường kỳ tháng 6 năm 2024",
        official_number="105/NQ-CP",
        issuing_authority="Chính phủ",
    )
    assert cp_admin_res.doc_group is DocumentGroup.VAN_BAN_HANH_CHINH
    assert cp_admin_res.doc_type is DocumentType.RESOLUTION
    assert cp_admin_res.is_normative is False

    # Nghị quyết Hội đồng quản trị công ty cổ phần -> CO_QUAN_KHAC, không phải VBQPPL
    corp_res = classifier.classify(
        title="Nghị quyết thông qua phương án chào bán cổ phần riêng lẻ năm 2024",
        official_number="02/2024/NQ-HĐQT",
        issuing_authority="Hội đồng quản trị Công ty cổ phần Sao Mai",
    )
    assert corp_res.doc_group is DocumentGroup.VAN_BAN_HANH_CHINH
    assert corp_res.is_normative is False
    assert corp_res.authority_code == "CO_QUAN_KHAC"

    # Công văn không ghi chữ "Công văn" ở đầu tiêu đề nhưng có số hiệu 123/BCT-XNK
    official_letter = classifier.classify(
        title="V/v hướng dẫn thủ tục cấp Giấy chứng nhận xuất xứ hàng hóa và tạm nhập tái xuất",
        official_number="123/BCT-XNK",
        content="Kính gửi: Hiệp hội Doanh nghiệp dịch vụ Logistics Việt Nam. Bộ Công Thương có ý kiến như sau...",
    )
    assert official_letter.doc_group is DocumentGroup.VAN_BAN_HANH_CHINH
    assert official_letter.doc_type is DocumentType.OFFICIAL_LETTER
    assert official_letter.is_normative is False
    assert official_letter.authority_code == "BO_CONG_THUONG"


# =============================================================================
# 3. KIỂM THỬ PHÂN LOẠI ĐA NHÃN 4 LĨNH VỰC & 47 CHỦ ĐỀ, TRỌNG SỐ & EMBEDDING
# =============================================================================


@pytest.mark.parametrize(
    ("title", "content", "expected_domain", "expected_topics"),
    [
        (
            "Nghị quyết hướng dẫn về thừa kế theo di chúc và phân chia di sản thừa kế",
            "Quy định về thời điểm mở thừa kế, hàng thừa kế, thừa kế thế vị và người thừa kế không phụ thuộc vào nội dung của di chúc.",
            LegalDomain.CIVIL_LAW,
            {"INHERITANCE"},
        ),
        (
            "Nghị định quy định về bảo đảm thực hiện nghĩa vụ dân sự và bồi thường thiệt hại ngoài hợp đồng",
            "Áp dụng đối với cầm cố tài sản, thế chấp tài sản, đặt cọc, bảo lãnh và thiệt hại do nguồn nguy hiểm cao độ gây ra.",
            LegalDomain.CIVIL_LAW,
            {"OBLIGATION", "COMPENSATION"},
        ),
        (
            "Nghị định quy định mức lương tối thiểu và chế độ tiền lương làm thêm giờ",
            "Quy định thang lương, bảng lương, phụ cấp lương, giờ làm việc ban đêm, số giờ làm thêm và nghỉ phép hằng năm.",
            LegalDomain.LABOR_LAW,
            {"WAGES", "WORKING_TIME", "REST_TIME"},
        ),
        (
            "Nghị định quy định về người lao động nước ngoài làm việc tại Việt Nam",
            "Trình tự cấp giấy phép lao động, miễn giấy phép lao động đối với chuyên gia nước ngoài.",
            LegalDomain.LABOR_LAW,
            {"FOREIGN_WORKER"},
        ),
        (
            "Nghị định quy định chi tiết Luật Thương mại về hoạt động xúc tiến thương mại và nhượng quyền thương mại",
            "Quy định các hình thức khuyến mại, hạn mức khuyến mại, quảng cáo thương mại, hội chợ triển lãm thương mại, bên nhượng quyền và bên nhận quyền.",
            LegalDomain.COMMERCIAL_LAW,
            {"PROMOTION", "COMMERCIAL_CONTRACT"},
        ),
        (
            "Nghị định về kinh doanh dịch vụ logistics và giải quyết tranh chấp bằng trọng tài thương mại",
            "Giới hạn trách nhiệm của thương nhân kinh doanh dịch vụ logistics, cầm giữ và định đoạt hàng hóa, thỏa thuận trọng tài và thời hạn khiếu nại.",
            LegalDomain.COMMERCIAL_LAW,
            {"LOGISTICS", "COMMERCIAL_DISPUTE"},
        ),
        (
            "Nghị định về đăng ký doanh nghiệp, góp vốn điều lệ và tổ chức lại doanh nghiệp",
            "Hồ sơ đăng ký doanh nghiệp, giấy chứng nhận đăng ký doanh nghiệp, thời hạn góp vốn 90 ngày, định giá tài sản góp vốn, chia công ty, sáp nhập công ty và giải thể doanh nghiệp.",
            LegalDomain.ENTERPRISE_LAW,
            {
                "BUSINESS_REGISTRATION",
                "CHARTER_CAPITAL",
                "ENTERPRISE_RESTRUCTURING",
                "MERGER_ACQUISITION",
                "DISSOLUTION",
            },
        ),
    ],
)
def test_single_domain_and_multi_topic_classification(
    classifier: LegalDocumentClassifier,
    title: str,
    content: str,
    expected_domain: LegalDomain,
    expected_topics: set[str],
) -> None:
    """Phân loại chính xác đơn lĩnh vực và đa chủ đề trong 47 chủ đề chuẩn."""
    res = classifier.classify(title=title, official_number="10/2023/NĐ-CP", content=content)
    assert res.primary_domain is expected_domain
    assert len(res.domains) == 1
    assert res.domains[0].is_primary is True
    assert len(res.domains[0].matched_terms) > 0

    predicted_topic_codes = {t.topic_code for t in res.topics}
    assert expected_topics.issubset(predicted_topic_codes)
    for tp in res.topics:
        assert tp.topic_code in TOPIC_CATALOG
        assert tp.domain in DOMAIN_CATALOG
        assert 0.0 < tp.confidence <= 1.0


def test_cross_domain_multilabel_classification_labor_and_enterprise(
    classifier: LegalDocumentClassifier,
) -> None:
    """Văn bản giao thoa Lao động & Doanh nghiệp phải nhận đồng thời cả 2 nhãn lĩnh vực."""
    res = classifier.classify(
        title=(
            "Nghị định quy định về quản trị doanh nghiệp, người đại diện theo pháp luật và "
            "chế độ tiền lương, tiền thưởng, hợp đồng lao động trong công ty trách nhiệm hữu hạn "
            "một thành viên do Nhà nước nắm giữ 100% vốn điều lệ"
        ),
        official_number="150/2024/NĐ-CP",
        issuing_authority="Chính phủ",
        content=(
            "Điều 1. Phạm vi điều chỉnh. Nghị định này quy định về Hội đồng thành viên, Kiểm soát viên, "
            "người đại diện theo pháp luật của doanh nghiệp, tuyển dụng lao động, giao kết hợp đồng lao động, "
            "thang lương, bảng lương và tiền thưởng đối với người lao động và người quản lý doanh nghiệp."
        ),
    )
    assert res.doc_group is DocumentGroup.VBQPPL
    domain_codes = {d.domain for d in res.domains}
    assert LegalDomain.LABOR_LAW in domain_codes
    assert LegalDomain.ENTERPRISE_LAW in domain_codes
    assert sum(1 for d in res.domains if d.is_primary) == 1

    topic_domains = {t.domain for t in res.topics}
    assert LegalDomain.LABOR_LAW in topic_domains
    assert LegalDomain.ENTERPRISE_LAW in topic_domains
    topic_codes = {t.topic_code for t in res.topics}
    assert {"CORPORATE_GOVERNANCE", "WAGES", "LABOR_CONTRACT"}.issubset(topic_codes)


def test_cross_domain_multilabel_commercial_and_civil(
    classifier: LegalDocumentClassifier,
) -> None:
    """Văn bản giao thoa Thương mại & Dân sự (hợp đồng mua bán hàng hóa + thế chấp bảo đảm + phạt 8%)."""
    res = classifier.classify(
        title="Nghị quyết hướng dẫn giải quyết tranh chấp hợp đồng mua bán hàng hóa và biện pháp thế chấp tài sản bảo đảm nghĩa vụ",
        official_number="02/2023/NQ-HĐTP",
        issuing_authority="Hội đồng Thẩm phán Tòa án nhân dân tối cao",
        content=(
            "Hướng dẫn áp dụng chế tài phạt vi phạm tối đa 8% trong thương mại, bồi thường thiệt hại trong thương mại "
            "và xử lý tài sản thế chấp tài sản, cầm cố tài sản, bảo lãnh để bảo đảm thực hiện nghĩa vụ dân sự."
        ),
    )
    domain_codes = {d.domain for d in res.domains}
    assert LegalDomain.COMMERCIAL_LAW in domain_codes
    assert LegalDomain.CIVIL_LAW in domain_codes
    topic_codes = {t.topic_code for t in res.topics}
    assert "COMMERCIAL_PENALTY" in topic_codes
    assert "OBLIGATION" in topic_codes


def test_shadowing_blocks_false_positive_short_polysemous_words(
    classifier: LegalDocumentClassifier,
) -> None:
    """Cụm 'trách nhiệm vật chất' và 'thời hạn xử lý kỷ luật' không được gây nhiễu sang Dân sự ('vật', 'thời hạn')."""
    res = classifier.classify(
        title="Thông tư hướng dẫn về kỷ luật lao động và trách nhiệm vật chất của người lao động",
        official_number="11/2021/TT-BLĐTBXH",
        issuing_authority="Bộ Lao động - Thương binh và Xã hội",
        content=(
            "Người lao động làm hư hỏng dụng cụ phải chịu trách nhiệm vật chất. "
            "Việc sa thải phải tuân thủ thời hiệu xử lý kỷ luật và thời hạn báo trước của tổ chức đại diện người lao động."
        ),
    )
    assert [d.domain for d in res.domains] == [LegalDomain.LABOR_LAW]
    topic_codes = {t.topic_code for t in res.topics}
    assert "DISCIPLINE" in topic_codes
    assert "PROPERTY" not in topic_codes
    assert "CIVIL_LIMITATION" not in topic_codes


def test_title_weight_and_compound_phrase_weight_ordering(
    classifier: LegalDocumentClassifier,
) -> None:
    """Tiêu đề có trọng số cao hơn thân bài và cụm từ ghép dài có trọng số cao hơn từ đơn."""
    assert compute_term_specificity_weight("bồi thường thiệt hại ngoài hợp đồng") > compute_term_specificity_weight("thừa kế")
    assert compute_term_specificity_weight("hợp đồng lao động") > compute_term_specificity_weight("lao động")

    in_title = classifier.classify(
        title="Quy định về nhượng quyền thương mại",
        official_number="35/2006/NĐ-CP",
        content="Các điều khoản thi hành chung.",
    )
    in_body_only = classifier.classify(
        title="Quy định một số điều khoản thi hành chung",
        official_number="35/2006/NĐ-CP",
        content="Áp dụng cho hoạt động nhượng quyền thương mại.",
    )
    title_topic_conf = next(t.confidence for t in in_title.topics if t.topic_code == "COMMERCIAL_CONTRACT")
    body_topic_conf = next(t.confidence for t in in_body_only.topics if t.topic_code == "COMMERCIAL_CONTRACT")
    assert title_topic_conf > body_topic_conf


def test_optional_embed_fn_semantic_rescue_and_prototype_caching() -> None:
    """Hỗ trợ `embed_fn` tùy chọn: cứu trường hợp diễn đạt đồng nghĩa gián tiếp và cache vector mẫu."""
    call_batches: list[int] = []

    def mock_embed_fn(texts: list[str]) -> list[list[float]]:
        call_batches.append(len(texts))
        out: list[list[float]] = []
        for t in texts:
            low = t.lower()
            # Vector 4 chiều đại diện ngữ nghĩa [LABOR/WAGES, ENTERPRISE, COMMERCIAL, CIVIL]
            if any(k in low for k in ("tiền lương", "lương", "thù lao công nhân", "đãi ngộ phân xưởng", "lao động")):
                vec = [0.98, 0.05, 0.02, 0.02]
            elif any(k in low for k in ("cổ đông", "doanh nghiệp", "vốn điều lệ")):
                vec = [0.04, 0.96, 0.05, 0.02]
            elif any(k in low for k in ("thương mại", "hàng hóa", "khuyến mại")):
                vec = [0.03, 0.05, 0.95, 0.02]
            elif any(k in low for k in ("dân sự", "di chúc", "thừa kế")):
                vec = [0.02, 0.02, 0.02, 0.95]
            else:
                vec = [0.1, 0.1, 0.1, 0.1]
            out.append(vec)
        return out

    clf = LegalDocumentClassifier(embed_fn=mock_embed_fn)
    # Văn bản cố tình dùng cách diễn đạt bình dân không trùng bất kỳ từ khóa cứng nào của WAGES
    res1 = clf.classify(
        title="Nghị định về chế độ đãi ngộ phân xưởng và thù lao công nhân",
        official_number="20/2024/NĐ-CP",
        content="Áp dụng mức chi trả thù lao công nhân theo ca kíp tại nhà máy.",
    )
    assert res1.primary_domain is LegalDomain.LABOR_LAW
    assert any(t.domain is LegalDomain.LABOR_LAW for t in res1.topics)
    assert "embed_fn" in res1.reasoning

    # Lượt gọi thứ 2 chỉ nhúng 1 văn bản truy vấn, KHÔNG nhúng lại 51 mẫu (4 lĩnh vực + 47 chủ đề)
    _ = clf.classify(
        title="Nghị định về chế độ đãi ngộ phân xưởng lần hai",
        official_number="21/2024/NĐ-CP",
        content="Chi trả thù lao công nhân.",
    )
    assert call_batches == [1, 51, 1]

    # Hàm embed_fn hằng số (không phân biệt) không được gây dương tính giả tràn lan
    constant_clf = LegalDocumentClassifier(embed_fn=lambda texts: [[1.0, 1.0, 1.0] for _ in texts])
    res_const = constant_clf.classify(
        title="Thông báo lịch tiếp công dân định kỳ của Văn phòng",
        official_number="12/TB-VPCP",
        content="Lịch làm việc hành chính tuần tới.",
    )
    assert res_const.domains == []
    assert res_const.topics == []


def test_official_number_analyzer_patterns() -> None:
    """Kiểm tra chi tiết bộ phân tích số hiệu văn bản cho các mẫu thực tế."""
    n_qppl = analyze_official_number("Số: 15/2020/QĐ-TTg")
    assert n_qppl.is_normative_pattern is True
    assert n_qppl.year == 2020
    assert n_qppl.inferred_type is DocumentType.PM_DECISION

    n_admin = analyze_official_number("1234/QĐ-TTg")
    assert n_admin.is_normative_pattern is False
    assert n_admin.is_admin_pattern is True
    assert n_admin.inferred_type is DocumentType.ADMIN_DECISION

    n_vbhn = analyze_official_number("01/VBHN-VPQH")
    assert n_vbhn.is_consolidated is True
    assert n_vbhn.inferred_group is DocumentGroup.VAN_BAN_HOP_NHAT

    n_cv = analyze_official_number("123/BCT-XNK")
    assert n_cv.is_official_letter_pattern is True
    assert n_cv.inferred_type is DocumentType.OFFICIAL_LETTER
