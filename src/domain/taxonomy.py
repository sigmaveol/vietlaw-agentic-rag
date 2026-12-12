"""Hệ phân loại (Taxonomy) thống nhất gồm 4 lĩnh vực pháp luật, 47 chủ đề chuẩn và cơ quan ban hành.

Toàn bộ danh mục được mô hình hóa bằng các `dataclass(frozen=True)` bất biến, làm nguồn sự thật
duy nhất (Single Source of Truth) cho tầng cơ sở dữ liệu (`seed_reference_data`), bộ phân loại
văn bản đa nhãn (`TASK-006`) và giao diện lọc theo chủ đề của nền tảng.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from src.domain.enums import LegalDomain


@dataclass(frozen=True)
class DomainSpec:
    """Đặc tả chuẩn của một lĩnh vực pháp luật trong hệ thống."""

    code: LegalDomain
    v1_code: str
    name_vi: str
    description_vi: str
    keywords: tuple[str, ...]


@dataclass(frozen=True)
class TopicSpec:
    """Đặc tả chuẩn của một chủ đề pháp lý con thuộc một trong 4 lĩnh vực."""

    code: str
    domain: LegalDomain
    name_vi: str
    description_vi: str
    keywords: tuple[str, ...]


@dataclass(frozen=True)
class AuthoritySpec:
    """Đặc tả cơ quan/chủ thể ban hành văn bản kèm thẩm quyền ban hành VBQPPL."""

    authority_id: str
    name_vi: str
    short_code: str
    level: str
    can_issue_normative: bool
    description_vi: str
    aliases: tuple[str, ...] = ()


DOMAIN_CATALOG: dict[LegalDomain, DomainSpec] = {
    LegalDomain.CIVIL_LAW: DomainSpec(
        code=LegalDomain.CIVIL_LAW,
        v1_code=LegalDomain.CIVIL_LAW.v1_code,
        name_vi="Pháp luật Dân sự",
        description_vi=(
            "Quan hệ nhân thân và tài sản hình thành trên cơ sở bình đẳng, tự do ý chí, "
            "độc lập về tài sản và tự chịu trách nhiệm."
        ),
        keywords=(
            "dân sự",
            "bộ luật dân sự",
            "quyền nhân thân",
            "quyền sở hữu",
            "giao dịch dân sự",
            "nghĩa vụ dân sự",
            "hợp đồng dân sự",
            "bồi thường thiệt hại ngoài hợp đồng",
            "thừa kế",
            "di chúc",
            "thời hiệu khởi kiện",
        ),
    ),
    LegalDomain.LABOR_LAW: DomainSpec(
        code=LegalDomain.LABOR_LAW,
        v1_code=LegalDomain.LABOR_LAW.v1_code,
        name_vi="Pháp luật Lao động",
        description_vi=(
            "Tiêu chuẩn lao động; quyền, nghĩa vụ và trách nhiệm của người lao động, "
            "người sử dụng lao động và tổ chức đại diện trong quan hệ lao động."
        ),
        keywords=(
            "lao động",
            "bộ luật lao động",
            "người lao động",
            "người sử dụng lao động",
            "hợp đồng lao động",
            "tiền lương",
            "thời giờ làm việc",
            "kỷ luật lao động",
            "sa thải",
            "an toàn vệ sinh lao động",
            "thỏa ước lao động tập thể",
            "tranh chấp lao động",
        ),
    ),
    LegalDomain.COMMERCIAL_LAW: DomainSpec(
        code=LegalDomain.COMMERCIAL_LAW,
        v1_code=LegalDomain.COMMERCIAL_LAW.v1_code,
        name_vi="Pháp luật Thương mại",
        description_vi=(
            "Hoạt động thương mại nhằm mục đích sinh lợi bao gồm mua bán hàng hóa, "
            "cung ứng dịch vụ, đầu tư, xúc tiến thương mại và trung gian thương mại."
        ),
        keywords=(
            "thương mại",
            "luật thương mại",
            "thương nhân",
            "mua bán hàng hóa",
            "cung ứng dịch vụ",
            "khuyến mại",
            "quảng cáo thương mại",
            "đại lý thương mại",
            "môi giới thương mại",
            "logistics",
            "nhượng quyền thương mại",
            "ngoại thương",
            "phạt vi phạm thương mại",
        ),
    ),
    LegalDomain.ENTERPRISE_LAW: DomainSpec(
        code=LegalDomain.ENTERPRISE_LAW,
        v1_code=LegalDomain.ENTERPRISE_LAW.v1_code,
        name_vi="Pháp luật Doanh nghiệp",
        description_vi=(
            "Việc thành lập, tổ chức quản lý, tổ chức lại, giải thể và hoạt động có liên quan "
            "của doanh nghiệp."
        ),
        keywords=(
            "doanh nghiệp",
            "luật doanh nghiệp",
            "đăng ký doanh nghiệp",
            "công ty trách nhiệm hữu hạn",
            "công ty cổ phần",
            "công ty hợp danh",
            "doanh nghiệp tư nhân",
            "vốn điều lệ",
            "cổ đông",
            "hội đồng quản trị",
            "hội đồng thành viên",
            "người đại diện theo pháp luật",
            "giải thể doanh nghiệp",
        ),
    ),
}


TOPIC_LIST: tuple[TopicSpec, ...] = (
    # =========================================================================
    # 1. PHÁP LUẬT DÂN SỰ (CIVIL_LAW) — 11 chủ đề
    # =========================================================================
    TopicSpec(
        code="CIVIL_GENERAL",
        domain=LegalDomain.CIVIL_LAW,
        name_vi="Quy định chung về pháp luật dân sự",
        description_vi="Nguyên tắc cơ bản, áp dụng tập quán, tương tự pháp luật, lẽ công bằng và xác lập quyền dân sự.",
        keywords=(
            "nguyên tắc cơ bản của pháp luật dân sự",
            "quan hệ dân sự",
            "áp dụng tập quán",
            "áp dụng tương tự pháp luật",
            "án lệ",
            "lẽ công bằng",
            "thiện chí",
            "trung thực",
            "bảo vệ quyền dân sự",
        ),
    ),
    TopicSpec(
        code="PERSON",
        domain=LegalDomain.CIVIL_LAW,
        name_vi="Cá nhân và năng lực chủ thể dân sự",
        description_vi="Năng lực pháp luật dân sự, năng lực hành vi dân sự, quyền nhân thân, giám hộ, tuyên bố mất tích hoặc chết.",
        keywords=(
            "năng lực pháp luật dân sự",
            "năng lực hành vi dân sự",
            "người chưa thành niên",
            "mất năng lực hành vi dân sự",
            "hạn chế năng lực hành vi dân sự",
            "giám hộ",
            "người giám hộ",
            "quyền nhân thân",
            "nơi cư trú",
            "tuyên bố mất tích",
            "tuyên bố chết",
        ),
    ),
    TopicSpec(
        code="LEGAL_ENTITY",
        domain=LegalDomain.CIVIL_LAW,
        name_vi="Pháp nhân trong quan hệ dân sự",
        description_vi="Điều kiện công nhận pháp nhân, pháp nhân thương mại, pháp nhân phi thương mại, điều lệ và trách nhiệm tài sản.",
        keywords=(
            "pháp nhân",
            "pháp nhân thương mại",
            "pháp nhân phi thương mại",
            "năng lực pháp luật dân sự của pháp nhân",
            "cơ quan điều hành của pháp nhân",
            "chi nhánh văn phòng đại diện của pháp nhân",
            "hợp nhất pháp nhân",
            "sáp nhập pháp nhân",
            "chấm dứt tồn tại pháp nhân",
        ),
    ),
    TopicSpec(
        code="PROPERTY",
        domain=LegalDomain.CIVIL_LAW,
        name_vi="Tài sản, quyền sở hữu và quyền khác đối với tài sản",
        description_vi="Phân loại tài sản, quyền chiếm hữu, quyền sử dụng, quyền định đoạt, hình thức sở hữu và quyền đối với bất động sản liền kề.",
        keywords=(
            "tài sản",
            "vật",
            "bất động sản",
            "động sản",
            "hoa lợi",
            "lợi tức",
            "quyền sở hữu",
            "quyền chiếm hữu",
            "quyền sử dụng",
            "quyền định đoạt",
            "sở hữu chung",
            "sở hữu riêng",
            "bất động sản liền kề",
            "quyền hưởng dụng",
            "quyền bề mặt",
        ),
    ),
    TopicSpec(
        code="CIVIL_TRANSACTION",
        domain=LegalDomain.CIVIL_LAW,
        name_vi="Giao dịch dân sự và hiệu lực giao dịch",
        description_vi="Điều kiện có hiệu lực của giao dịch dân sự, hành vi pháp lý đơn phương và hậu quả giao dịch dân sự vô hiệu.",
        keywords=(
            "giao dịch dân sự",
            "điều kiện có hiệu lực của giao dịch",
            "giao dịch dân sự vô hiệu",
            "vô hiệu do giả tạo",
            "vô hiệu do nhầm lẫn",
            "vô hiệu do bị lừa dối",
            "đe dọa cưỡng ép",
            "hậu quả pháp lý của giao dịch dân sự vô hiệu",
            "bảo vệ người thứ ba ngay tình",
        ),
    ),
    TopicSpec(
        code="CONTRACT",
        domain=LegalDomain.CIVIL_LAW,
        name_vi="Hợp đồng dân sự thông dụng",
        description_vi="Giao kết, thực hiện, sửa đổi, chấm dứt hợp đồng dân sự và các hợp đồng thông dụng (mua bán, vay, thuê, tặng cho, ủy quyền).",
        keywords=(
            "hợp đồng dân sự",
            "đề nghị giao kết hợp đồng",
            "chấp nhận đề nghị giao kết",
            "phụ lục hợp đồng",
            "điều kiện giao dịch chung",
            "hợp đồng vay tài sản",
            "lãi suất vay",
            "hợp đồng tặng cho",
            "hợp đồng thuê tài sản",
            "hợp đồng mượn tài sản",
            "hợp đồng ủy quyền",
            "đơn phương chấm dứt thực hiện hợp đồng",
        ),
    ),
    TopicSpec(
        code="OBLIGATION",
        domain=LegalDomain.CIVIL_LAW,
        name_vi="Nghĩa vụ dân sự và biện pháp bảo đảm",
        description_vi="Căn cứ phát sinh, chuyển giao, chấm dứt nghĩa vụ và 9 biện pháp bảo đảm thực hiện nghĩa vụ (cầm cố, thế chấp, đặt cọc, bảo lãnh...).",
        keywords=(
            "nghĩa vụ dân sự",
            "thực hiện nghĩa vụ",
            "chuyển giao quyền yêu cầu",
            "chuyển giao nghĩa vụ",
            "bảo đảm thực hiện nghĩa vụ",
            "cầm cố tài sản",
            "thế chấp tài sản",
            "đặt cọc",
            "ký cược",
            "ký quỹ",
            "bảo lãnh",
            "tín chấp",
            "cầm giữ tài sản",
            "chậm trả tiền",
        ),
    ),
    TopicSpec(
        code="COMPENSATION",
        domain=LegalDomain.CIVIL_LAW,
        name_vi="Trách nhiệm bồi thường thiệt hại ngoài hợp đồng",
        description_vi="Căn cứ phát sinh trách nhiệm bồi thường, xác định thiệt hại về tài sản, sức khỏe, tính mạng, danh dự và nguồn nguy hiểm cao độ.",
        keywords=(
            "bồi thường thiệt hại ngoài hợp đồng",
            "thiệt hại do tài sản bị xâm phạm",
            "thiệt hại do sức khỏe bị xâm phạm",
            "thiệt hại do tính mạng bị xâm phạm",
            "danh dự nhân phẩm uy tín",
            "tổn thất tinh thần",
            "nguồn nguy hiểm cao độ",
            "vượt quá giới hạn phòng vệ chính đáng",
        ),
    ),
    TopicSpec(
        code="INHERITANCE",
        domain=LegalDomain.CIVIL_LAW,
        name_vi="Thừa kế theo di chúc và theo pháp luật",
        description_vi="Di sản thừa kế, người thừa kế, lập di chúc, người thừa kế không phụ thuộc nội dung di chúc, hàng thừa kế và phân chia di sản.",
        keywords=(
            "thừa kế",
            "di sản",
            "di chúc",
            "thừa kế theo di chúc",
            "thừa kế theo pháp luật",
            "hàng thừa kế",
            "thừa kế thế vị",
            "người thừa kế không phụ thuộc vào nội dung của di chúc",
            "từ chối nhận di sản",
            "phân chia di sản",
            "thời điểm mở thừa kế",
        ),
    ),
    TopicSpec(
        code="CIVIL_REPRESENTATION",
        domain=LegalDomain.CIVIL_LAW,
        name_vi="Đại diện trong quan hệ dân sự",
        description_vi="Đại diện theo pháp luật, đại diện theo ủy quyền, phạm vi đại diện và hậu quả giao dịch không có hoặc vượt quá phạm vi đại diện.",
        keywords=(
            "đại diện",
            "người đại diện",
            "người được đại diện",
            "đại diện theo pháp luật",
            "đại diện theo ủy quyền",
            "phạm vi đại diện",
            "thời hạn đại diện",
            "không có quyền đại diện",
            "vượt quá phạm vi đại diện",
        ),
    ),
    TopicSpec(
        code="CIVIL_LIMITATION",
        domain=LegalDomain.CIVIL_LAW,
        name_vi="Thời hạn và thời hiệu dân sự",
        description_vi="Cách tính thời hạn, thời hiệu hưởng quyền dân sự, miễn trừ nghĩa vụ, thời hiệu khởi kiện và thời gian không tính vào thời hiệu.",
        keywords=(
            "thời hạn",
            "thời hiệu",
            "cách tính thời hạn",
            "thời hiệu khởi kiện",
            "thời hiệu hưởng quyền dân sự",
            "thời hiệu miễn trừ nghĩa vụ",
            "không áp dụng thời hiệu khởi kiện",
            "bắt đầu lại thời hiệu khởi kiện",
        ),
    ),
    # =========================================================================
    # 2. PHÁP LUẬT LAO ĐỘNG (LABOR_LAW) — 12 chủ đề
    # =========================================================================
    TopicSpec(
        code="LABOR_GENERAL",
        domain=LegalDomain.LABOR_LAW,
        name_vi="Quy định chung về lao động và việc làm",
        description_vi="Phạm vi điều chỉnh, quyền và nghĩa vụ của người lao động, người sử dụng lao động, các hành vi bị nghiêm cấm trong lĩnh vực lao động.",
        keywords=(
            "quan hệ lao động",
            "người lao động",
            "người sử dụng lao động",
            "hành vi bị nghiêm cấm trong lĩnh vực lao động",
            "cưỡng bức lao động",
            "phân biệt đối xử trong lao động",
            "quấy rối tình dục tại nơi làm việc",
            "chính sách của nhà nước về lao động",
        ),
    ),
    TopicSpec(
        code="LABOR_CONTRACT",
        domain=LegalDomain.LABOR_LAW,
        name_vi="Hợp đồng lao động và thử việc",
        description_vi="Giao kết, loại hợp đồng lao động, nội dung bắt buộc, thử việc, phụ lục, tạm hoãn và điều chuyển người lao động.",
        keywords=(
            "hợp đồng lao động",
            "giao kết hợp đồng lao động",
            "hợp đồng lao động không xác định thời hạn",
            "hợp đồng lao động xác định thời hạn",
            "thử việc",
            "thời gian thử việc",
            "tiền lương thử việc",
            "phụ lục hợp đồng lao động",
            "tạm hoãn thực hiện hợp đồng lao động",
            "chuyển người lao động làm công việc khác",
            "cho thuê lại lao động",
        ),
    ),
    TopicSpec(
        code="RECRUITMENT",
        domain=LegalDomain.LABOR_LAW,
        name_vi="Tuyển dụng, đào tạo nghề và quản lý lao động",
        description_vi="Tuyển dụng lao động, học nghề, tập nghề, hợp đồng đào tạo nghề, hoàn trả chi phí đào tạo và sổ quản lý lao động.",
        keywords=(
            "tuyển dụng lao động",
            "quản lý lao động",
            "học nghề",
            "tập nghề",
            "đào tạo nghề",
            "hợp đồng đào tạo",
            "chi phí đào tạo",
            "khai trình sử dụng lao động",
            "dịch vụ việc làm",
        ),
    ),
    TopicSpec(
        code="WAGES",
        domain=LegalDomain.LABOR_LAW,
        name_vi="Tiền lương, thưởng và chế độ phụ cấp",
        description_vi="Mức lương tối thiểu, thang lương, bảng lương, hình thức trả lương, lương làm thêm giờ, làm việc ban đêm, khấu trừ lương và thưởng.",
        keywords=(
            "tiền lương",
            "mức lương tối thiểu",
            "thang lương",
            "bảng lương",
            "định mức lao động",
            "trả lương",
            "tiền lương làm thêm giờ",
            "làm việc vào ban đêm",
            "tiền lương ngừng việc",
            "tạm ứng tiền lương",
            "khấu trừ tiền lương",
            "tiền thưởng",
            "phụ cấp lương",
        ),
    ),
    TopicSpec(
        code="WORKING_TIME",
        domain=LegalDomain.LABOR_LAW,
        name_vi="Thời giờ làm việc và làm thêm giờ",
        description_vi="Thời giờ làm việc bình thường theo ngày/tuần, giờ làm việc ban đêm và giới hạn trần số giờ làm thêm theo ngày, tháng, năm.",
        keywords=(
            "thời giờ làm việc",
            "thời giờ làm việc bình thường",
            "giờ làm việc ban đêm",
            "làm thêm giờ",
            "số giờ làm thêm",
            "làm thêm giờ trong trường hợp đặc biệt",
            "ca làm việc",
        ),
    ),
    TopicSpec(
        code="REST_TIME",
        domain=LegalDomain.LABOR_LAW,
        name_vi="Thời giờ nghỉ ngơi, nghỉ lễ, nghỉ phép và thai sản",
        description_vi="Nghỉ trong giờ làm việc, nghỉ chuyển ca, nghỉ hằng tuần, nghỉ lễ tết, nghỉ hằng năm, nghỉ việc riêng và nghỉ thai sản.",
        keywords=(
            "thời giờ nghỉ ngơi",
            "nghỉ trong giờ làm việc",
            "nghỉ chuyển ca",
            "nghỉ hằng tuần",
            "nghỉ lễ",
            "nghỉ tết",
            "nghỉ hằng năm",
            "ngày nghỉ phép năm",
            "nghỉ việc riêng",
            "nghỉ không hưởng lương",
            "nghỉ thai sản",
            "lao động nữ",
        ),
    ),
    TopicSpec(
        code="DISCIPLINE",
        domain=LegalDomain.LABOR_LAW,
        name_vi="Kỷ luật lao động và trách nhiệm vật chất",
        description_vi="Nội quy lao động, trình tự và thời hiệu xử lý kỷ luật lao động, các hình thức kỷ luật (khiển trách, sa thải) và bồi thường thiệt hại dụng cụ.",
        keywords=(
            "kỷ luật lao động",
            "nội quy lao động",
            "đăng ký nội quy lao động",
            "xử lý kỷ luật lao động",
            "thời hiệu xử lý kỷ luật",
            "khiển trách",
            "kéo dài thời hạn nâng lương",
            "cách chức",
            "sa thải",
            "tạm đình chỉ công việc",
            "trách nhiệm vật chất",
        ),
    ),
    TopicSpec(
        code="TERMINATION",
        domain=LegalDomain.LABOR_LAW,
        name_vi="Chấm dứt hợp đồng lao động, thôi việc và mất việc làm",
        description_vi="Căn cứ chấm dứt HĐLĐ, quyền đơn phương chấm dứt, thời hạn báo trước, đơn phương trái pháp luật, trợ cấp thôi việc và trợ cấp mất việc làm.",
        keywords=(
            "chấm dứt hợp đồng lao động",
            "đơn phương chấm dứt hợp đồng lao động",
            "thời hạn báo trước",
            "đơn phương chấm dứt hợp đồng lao động trái pháp luật",
            "trợ cấp thôi việc",
            "trợ cấp mất việc làm",
            "thay đổi cơ cấu công nghệ",
            "phương án sử dụng lao động",
            "thanh toán khi chấm dứt hợp đồng",
        ),
    ),
    TopicSpec(
        code="LABOR_SAFETY",
        domain=LegalDomain.LABOR_LAW,
        name_vi="An toàn, vệ sinh lao động và tai nạn lao động",
        description_vi="Bảo đảm an toàn, vệ sinh lao động tại nơi làm việc, phòng chống bệnh nghề nghiệp, chế độ tai nạn lao động và trang cấp bảo hộ.",
        keywords=(
            "an toàn vệ sinh lao động",
            "an toàn lao động",
            "vệ sinh lao động",
            "tai nạn lao động",
            "bệnh nghề nghiệp",
            "phương tiện bảo vệ cá nhân",
            "khám sức khỏe định kỳ",
            "nghề công việc nặng nhọc độc hại nguy hiểm",
        ),
    ),
    TopicSpec(
        code="COLLECTIVE_BARGAINING",
        domain=LegalDomain.LABOR_LAW,
        name_vi="Đối thoại, thương lượng tập thể và thỏa ước lao động",
        description_vi="Tổ chức đại diện người lao động tại cơ sở, công đoàn, đối thoại tại nơi làm việc, thương lượng tập thể và thỏa ước lao động tập thể.",
        keywords=(
            "đối thoại tại nơi làm việc",
            "thương lượng tập thể",
            "thỏa ước lao động tập thể",
            "tổ chức đại diện người lao động",
            "công đoàn cơ sở",
            "quy chế dân chủ ở cơ sở tại nơi làm việc",
        ),
    ),
    TopicSpec(
        code="LABOR_DISPUTE",
        domain=LegalDomain.LABOR_LAW,
        name_vi="Giải quyết tranh chấp lao động và đình công",
        description_vi="Tranh chấp lao động cá nhân, tranh chấp tập thể về quyền/lợi ích, hòa giải viên lao động, Hội đồng trọng tài lao động và đình công.",
        keywords=(
            "tranh chấp lao động",
            "tranh chấp lao động cá nhân",
            "tranh chấp lao động tập thể",
            "hòa giải viên lao động",
            "hội đồng trọng tài lao động",
            "thời hiệu yêu cầu giải quyết tranh chấp lao động",
            "đình công",
            "đình công bất hợp pháp",
        ),
    ),
    TopicSpec(
        code="FOREIGN_WORKER",
        domain=LegalDomain.LABOR_LAW,
        name_vi="Lao động nước ngoài tại Việt Nam và lao động Việt Nam ở nước ngoài",
        description_vi="Điều kiện tuyển dụng người lao động nước ngoài, giấy phép lao động, miễn giấy phép lao động và đưa người lao động đi làm việc ở nước ngoài.",
        keywords=(
            "người lao động nước ngoài",
            "lao động là công dân nước ngoài",
            "giấy phép lao động",
            "miễn giấy phép lao động",
            "chuyên gia nước ngoài",
            "lao động kỹ thuật nước ngoài",
            "người lao động việt nam đi làm việc ở nước ngoài",
        ),
    ),
    # =========================================================================
    # 3. PHÁP LUẬT THƯƠNG MẠI (COMMERCIAL_LAW) — 12 chủ đề
    # =========================================================================
    TopicSpec(
        code="COMMERCIAL_GENERAL",
        domain=LegalDomain.COMMERCIAL_LAW,
        name_vi="Quy định chung về hoạt động thương mại và thương nhân",
        description_vi="Khái niệm hoạt động thương mại, thương nhân, thương nhân nước ngoài, văn phòng đại diện, chi nhánh và nguyên tắc trong thương mại.",
        keywords=(
            "hoạt động thương mại",
            "thương nhân",
            "thương nhân nước ngoài",
            "văn phòng đại diện của thương nhân nước ngoài",
            "chi nhánh của thương nhân nước ngoài",
            "thói quen trong hoạt động thương mại",
            "tập quán thương mại",
        ),
    ),
    TopicSpec(
        code="GOODS_SALE",
        domain=LegalDomain.COMMERCIAL_LAW,
        name_vi="Mua bán hàng hóa trong thương mại",
        description_vi="Giao nhận hàng hóa, chứng từ hàng hóa, kiểm tra hàng hóa, chuyển quyền sở hữu, chuyển rủi ro và mua bán qua Sở giao dịch hàng hóa.",
        keywords=(
            "mua bán hàng hóa",
            "giao hàng",
            "địa điểm giao hàng",
            "chứng từ liên quan đến hàng hóa",
            "kiểm tra hàng hóa trước khi giao",
            "chuyển rủi ro",
            "chuyển quyền sở hữu hàng hóa",
            "bảo hành hàng hóa",
            "sở giao dịch hàng hóa",
        ),
    ),
    TopicSpec(
        code="SERVICE_PROVISION",
        domain=LegalDomain.COMMERCIAL_LAW,
        name_vi="Cung ứng dịch vụ thương mại",
        description_vi="Quyền và nghĩa vụ của bên cung ứng dịch vụ, bên khách hàng, thời hạn hoàn thành dịch vụ và thanh toán giá dịch vụ.",
        keywords=(
            "cung ứng dịch vụ",
            "hợp đồng dịch vụ thương mại",
            "bên cung ứng dịch vụ",
            "khách hàng sử dụng dịch vụ",
            "giá dịch vụ",
            "thời hạn hoàn thành dịch vụ",
        ),
    ),
    TopicSpec(
        code="COMMERCIAL_AGENCY",
        domain=LegalDomain.COMMERCIAL_LAW,
        name_vi="Đại lý thương mại và đại diện cho thương nhân",
        description_vi="Hợp đồng đại lý mua bán hàng hóa/cung ứng dịch vụ, các hình thức đại lý (bao tiêu, độc quyền, tổng đại lý), thù lao đại lý và đại diện cho thương nhân.",
        keywords=(
            "đại lý thương mại",
            "bên giao đại lý",
            "bên đại lý",
            "hợp đồng đại lý",
            "đại lý bao tiêu",
            "đại lý độc quyền",
            "tổng đại lý",
            "thù lao đại lý",
            "đại diện cho thương nhân",
        ),
    ),
    TopicSpec(
        code="COMMERCIAL_BROKERAGE",
        domain=LegalDomain.COMMERCIAL_LAW,
        name_vi="Môi giới thương mại và ủy thác mua bán hàng hóa",
        description_vi="Hoạt động môi giới thương mại, thù lao môi giới, ủy thác mua bán hàng hóa và gia công trong thương mại.",
        keywords=(
            "môi giới thương mại",
            "bên môi giới",
            "bên được môi giới",
            "thù lao môi giới",
            "ủy thác mua bán hàng hóa",
            "bên ủy thác",
            "bên nhận ủy thác",
            "gia công trong thương mại",
        ),
    ),
    TopicSpec(
        code="PROMOTION",
        domain=LegalDomain.COMMERCIAL_LAW,
        name_vi="Xúc tiến thương mại, khuyến mại và quảng cáo",
        description_vi="Các hình thức khuyến mại, hạn mức khuyến mại, quảng cáo thương mại, trưng bày giới thiệu hàng hóa và hội chợ, triển lãm thương mại.",
        keywords=(
            "xúc tiến thương mại",
            "khuyến mại",
            "hình thức khuyến mại",
            "hàng mẫu",
            "phiếu mua hàng",
            "chương trình mang tính may rủi",
            "quảng cáo thương mại",
            "sản phẩm quảng cáo thương mại",
            "trưng bày giới thiệu hàng hóa",
            "hội chợ triển lãm thương mại",
        ),
    ),
    TopicSpec(
        code="COMMERCIAL_AUCTION",
        domain=LegalDomain.COMMERCIAL_LAW,
        name_vi="Đấu giá hàng hóa và đấu thầu hàng hóa, dịch vụ",
        description_vi="Tổ chức đấu giá hàng hóa, người điều hành đấu giá, trình tự trả giá và đấu thầu hàng hóa, dịch vụ trong thương mại.",
        keywords=(
            "đấu giá hàng hóa",
            "người tổ chức đấu giá",
            "người bán hàng đấu giá",
            "giá khởi điểm",
            "đấu thầu hàng hóa dịch vụ",
            "hồ sơ mời thầu",
            "hồ sơ dự thầu",
            "bảo đảm dự thầu",
        ),
    ),
    TopicSpec(
        code="LOGISTICS",
        domain=LegalDomain.COMMERCIAL_LAW,
        name_vi="Dịch vụ logistics, quá cảnh, cho thuê và giám định",
        description_vi="Kinh doanh dịch vụ logistics, giới hạn trách nhiệm, quyền cầm giữ hàng hóa, quá cảnh hàng hóa, dịch vụ giám định và cho thuê hàng hóa.",
        keywords=(
            "dịch vụ logistics",
            "thương nhân kinh doanh dịch vụ logistics",
            "cầm giữ và định đoạt hàng hóa",
            "quá cảnh hàng hóa",
            "dịch vụ quá cảnh",
            "giám định thương mại",
            "chứng thư giám định",
            "cho thuê hàng hóa",
        ),
    ),
    TopicSpec(
        code="INTERNATIONAL_TRADE",
        domain=LegalDomain.COMMERCIAL_LAW,
        name_vi="Thương mại quốc tế và quản lý ngoại thương",
        description_vi="Mua bán hàng hóa quốc tế (xuất khẩu, nhập khẩu, tạm nhập tái xuất, tạm xuất tái nhập, chuyển khẩu), hạn ngạch và phòng vệ thương mại.",
        keywords=(
            "mua bán hàng hóa quốc tế",
            "quản lý ngoại thương",
            "xuất khẩu",
            "nhập khẩu",
            "tạm nhập tái xuất",
            "tạm xuất tái nhập",
            "chuyển khẩu",
            "xuất xứ hàng hóa",
            "phòng vệ thương mại",
            "hạn ngạch thuế quan",
        ),
    ),
    TopicSpec(
        code="COMMERCIAL_CONTRACT",
        domain=LegalDomain.COMMERCIAL_LAW,
        name_vi="Hợp đồng thương mại và nhượng quyền thương mại",
        description_vi="Hình thức, giao kết và thực hiện hợp đồng thương mại, hợp đồng nhượng quyền thương mại (franchise), bên nhượng quyền và bên nhận quyền.",
        keywords=(
            "hợp đồng mua bán hàng hóa",
            "hợp đồng thương mại",
            "thông điệp dữ liệu tương đương văn bản",
            "nhượng quyền thương mại",
            "quyền thương mại",
            "bên nhượng quyền",
            "bên nhận quyền",
            "đăng ký nhượng quyền thương mại",
        ),
    ),
    TopicSpec(
        code="COMMERCIAL_PENALTY",
        domain=LegalDomain.COMMERCIAL_LAW,
        name_vi="Chế tài thương mại, phạt vi phạm và miễn trách nhiệm",
        description_vi="Buộc thực hiện đúng hợp đồng, phạt vi phạm tối đa 8%, bồi thường thiệt hại, tạm ngừng, đình chỉ, hủy bỏ hợp đồng và các trường hợp miễn trách nhiệm.",
        keywords=(
            "chế tài trong thương mại",
            "buộc thực hiện đúng hợp đồng",
            "phạt vi phạm",
            "mức phạt đối với vi phạm nghĩa vụ hợp đồng",
            "tám phần trăm",
            "8%",
            "bồi thường thiệt hại trong thương mại",
            "tạm ngừng thực hiện hợp đồng",
            "đình chỉ thực hiện hợp đồng",
            "hủy bỏ hợp đồng",
            "trường hợp miễn trách nhiệm",
            "vi phạm cơ bản",
        ),
    ),
    TopicSpec(
        code="COMMERCIAL_DISPUTE",
        domain=LegalDomain.COMMERCIAL_LAW,
        name_vi="Giải quyết tranh chấp và trọng tài thương mại",
        description_vi="Hình thức giải quyết tranh chấp thương mại (thương lượng, hòa giải, trọng tài, tòa án), thời hạn khiếu nại và thời hiệu khởi kiện thương mại.",
        keywords=(
            "giải quyết tranh chấp trong thương mại",
            "tranh chấp thương mại",
            "trọng tài thương mại",
            "hòa giải thương mại",
            "thời hạn khiếu nại",
            "thời hiệu khởi kiện vụ tranh chấp thương mại",
        ),
    ),
    # =========================================================================
    # 4. PHÁP LUẬT DOANH NGHIỆP (ENTERPRISE_LAW) — 12 chủ đề
    # =========================================================================
    TopicSpec(
        code="ENTERPRISE_GENERAL",
        domain=LegalDomain.ENTERPRISE_LAW,
        name_vi="Quy định chung về doanh nghiệp",
        description_vi="Quyền và nghĩa vụ của doanh nghiệp, ngành nghề cấm đầu tư kinh doanh, kinh doanh có điều kiện, tên doanh nghiệp, trụ sở và con dấu.",
        keywords=(
            "quyền của doanh nghiệp",
            "nghĩa vụ của doanh nghiệp",
            "tên doanh nghiệp",
            "tên doanh nghiệp trùng và gây nhầm lẫn",
            "trụ sở chính của doanh nghiệp",
            "dấu của doanh nghiệp",
            "chi nhánh văn phòng đại diện địa điểm kinh doanh",
            "doanh nghiệp xã hội",
        ),
    ),
    TopicSpec(
        code="BUSINESS_REGISTRATION",
        domain=LegalDomain.ENTERPRISE_LAW,
        name_vi="Thành lập và đăng ký doanh nghiệp",
        description_vi="Quyền thành lập doanh nghiệp, đối tượng bị cấm thành lập, hồ sơ, trình tự đăng ký doanh nghiệp, Giấy chứng nhận ĐKDN và công bố nội dung.",
        keywords=(
            "thành lập doanh nghiệp",
            "đăng ký doanh nghiệp",
            "hồ sơ đăng ký doanh nghiệp",
            "giấy chứng nhận đăng ký doanh nghiệp",
            "mã số doanh nghiệp",
            "cổng thông tin quốc gia về đăng ký doanh nghiệp",
            "thông báo thay đổi nội dung đăng ký doanh nghiệp",
            "hợp đồng trước đăng ký doanh nghiệp",
        ),
    ),
    TopicSpec(
        code="ENTERPRISE_TYPES",
        domain=LegalDomain.ENTERPRISE_LAW,
        name_vi="Các loại hình doanh nghiệp",
        description_vi="Đặc điểm pháp lý của công ty TNHH một thành viên, TNHH hai thành viên trở lên, công ty cổ phần, công ty hợp danh, doanh nghiệp tư nhân và DNNN.",
        keywords=(
            "công ty trách nhiệm hữu hạn một thành viên",
            "công ty trách nhiệm hữu hạn hai thành viên trở lên",
            "công ty cổ phần",
            "công ty hợp danh",
            "doanh nghiệp tư nhân",
            "chủ doanh nghiệp tư nhân",
            "doanh nghiệp nhà nước",
            "nhóm công ty",
            "công ty mẹ",
            "công ty con",
        ),
    ),
    TopicSpec(
        code="CHARTER_CAPITAL",
        domain=LegalDomain.ENTERPRISE_LAW,
        name_vi="Vốn điều lệ, góp vốn và định giá tài sản góp vốn",
        description_vi="Tài sản góp vốn, chuyển quyền sở hữu tài sản góp vốn, định giá tài sản góp vốn, thời hạn góp vốn 90 ngày và tăng, giảm vốn điều lệ.",
        keywords=(
            "vốn điều lệ",
            "tài sản góp vốn",
            "định giá tài sản góp vốn",
            "chuyển quyền sở hữu tài sản góp vốn",
            "thời hạn góp vốn",
            "90 ngày",
            "tăng vốn điều lệ",
            "giảm vốn điều lệ",
            "phần vốn góp",
        ),
    ),
    TopicSpec(
        code="SHAREHOLDER",
        domain=LegalDomain.ENTERPRISE_LAW,
        name_vi="Cổ đông, cổ phần, cổ phiếu và trái phiếu",
        description_vi="Các loại cổ phần (phổ thông, ưu đãi biểu quyết, cổ tức, hoàn lại), quyền cổ đông/nhóm cổ đông, chào bán, chuyển nhượng, mua lại cổ phần và trả cổ tức.",
        keywords=(
            "cổ đông",
            "cổ đông sáng lập",
            "cổ đông phổ thông",
            "cổ phần",
            "cổ phần ưu đãi",
            "cổ phiếu",
            "sổ đăng ký cổ đông",
            "chào bán cổ phần",
            "chuyển nhượng cổ phần",
            "mua lại cổ phần",
            "trả cổ tức",
            "chào bán trái phiếu riêng lẻ",
        ),
    ),
    TopicSpec(
        code="MEMBER",
        domain=LegalDomain.ENTERPRISE_LAW,
        name_vi="Thành viên công ty TNHH và thành viên hợp danh",
        description_vi="Quyền và nghĩa vụ của thành viên công ty TNHH, mua lại và chuyển nhượng phần vốn góp, thành viên hợp danh và thành viên góp vốn.",
        keywords=(
            "thành viên công ty",
            "sổ đăng ký thành viên",
            "mua lại phần vốn góp",
            "chuyển nhượng phần vốn góp",
            "thành viên hợp danh",
            "thành viên góp vốn",
            "chấm dứt tư cách thành viên hợp danh",
            "hạn chế quyền đối với thành viên hợp danh",
        ),
    ),
    TopicSpec(
        code="CORPORATE_GOVERNANCE",
        domain=LegalDomain.ENTERPRISE_LAW,
        name_vi="Quản trị và điều hành doanh nghiệp",
        description_vi="Cơ cấu tổ chức, cuộc họp và nghị quyết của HĐTV, Đại hội đồng cổ đông, HĐQT, Giám đốc/Tổng giám đốc, Ban kiểm soát và giao dịch người có liên quan.",
        keywords=(
            "cơ cấu tổ chức quản lý",
            "hội đồng thành viên",
            "đại hội đồng cổ đông",
            "hội đồng quản trị",
            "chủ tịch hội đồng quản trị",
            "giám đốc hoặc tổng giám đốc",
            "ban kiểm soát",
            "kiểm soát viên",
            "ủy ban kiểm toán",
            "nghị quyết đại hội đồng cổ đông",
            "hợp đồng giao dịch phải được chấp thuận",
            "người có liên quan",
        ),
    ),
    TopicSpec(
        code="LEGAL_REPRESENTATIVE",
        domain=LegalDomain.ENTERPRISE_LAW,
        name_vi="Người đại diện theo pháp luật của doanh nghiệp",
        description_vi="Số lượng, chức danh, trách nhiệm của người đại diện theo pháp luật và người đại diện theo ủy quyền của chủ sở hữu/thành viên/cổ đông tổ chức.",
        keywords=(
            "người đại diện theo pháp luật của doanh nghiệp",
            "trách nhiệm của người đại diện theo pháp luật",
            "người đại diện theo ủy quyền của chủ sở hữu",
            "cư trú tại việt nam",
            "thay đổi người đại diện theo pháp luật",
        ),
    ),
    TopicSpec(
        code="ENTERPRISE_RESTRUCTURING",
        domain=LegalDomain.ENTERPRISE_LAW,
        name_vi="Tổ chức lại và chuyển đổi loại hình doanh nghiệp",
        description_vi="Chia công ty, tách công ty và chuyển đổi loại hình giữa công ty TNHH, công ty cổ phần và doanh nghiệp tư nhân.",
        keywords=(
            "tổ chức lại doanh nghiệp",
            "chia công ty",
            "tách công ty",
            "chuyển đổi công ty trách nhiệm hữu hạn thành công ty cổ phần",
            "chuyển đổi công ty cổ phần thành công ty trách nhiệm hữu hạn",
            "chuyển đổi doanh nghiệp tư nhân",
        ),
    ),
    TopicSpec(
        code="MERGER_ACQUISITION",
        domain=LegalDomain.ENTERPRISE_LAW,
        name_vi="Hợp nhất, sáp nhập và mua bán doanh nghiệp",
        description_vi="Thủ tục hợp nhất công ty, sáp nhập công ty, hợp đồng hợp nhất/sáp nhập, kế thừa quyền nghĩa vụ và bán doanh nghiệp tư nhân.",
        keywords=(
            "hợp nhất công ty",
            "sáp nhập công ty",
            "công ty nhận sáp nhập",
            "công ty bị sáp nhập",
            "công ty hợp nhất",
            "bán doanh nghiệp tư nhân",
            "mua bán sáp nhập doanh nghiệp",
        ),
    ),
    TopicSpec(
        code="DISSOLUTION",
        domain=LegalDomain.ENTERPRISE_LAW,
        name_vi="Tạm ngừng kinh doanh, giải thể và thu hồi đăng ký",
        description_vi="Tạm ngừng kinh doanh, các trường hợp và trình tự giải thể doanh nghiệp, hành vi bị cấm kể từ khi có quyết định giải thể và thu hồi GCN ĐKDN.",
        keywords=(
            "tạm ngừng kinh doanh",
            "đình chỉ hoạt động",
            "giải thể doanh nghiệp",
            "trình tự thủ tục giải thể",
            "thu hồi giấy chứng nhận đăng ký doanh nghiệp",
            "thanh lý tài sản doanh nghiệp",
        ),
    ),
    TopicSpec(
        code="BANKRUPTCY",
        domain=LegalDomain.ENTERPRISE_LAW,
        name_vi="Phá sản và phục hồi hoạt động kinh doanh",
        description_vi="Mất khả năng thanh toán, nộp đơn yêu cầu mở thủ tục phá sản, quản tài viên, hội nghị chủ nợ, phục hồi hoạt động kinh doanh và thứ tự phân chia tài sản.",
        keywords=(
            "phá sản",
            "mất khả năng thanh toán",
            "mở thủ tục phá sản",
            "quản tài viên",
            "hội nghị chủ nợ",
            "phục hồi hoạt động kinh doanh",
            "tuyên bố doanh nghiệp phá sản",
            "thứ tự phân chia tài sản",
        ),
    ),
)

TOPIC_CATALOG: dict[str, TopicSpec] = {topic.code: topic for topic in TOPIC_LIST}


AUTHORITY_LIST: tuple[AuthoritySpec, ...] = (
    AuthoritySpec(
        authority_id="QUOC_HOI",
        name_vi="Quốc hội",
        short_code="QH",
        level="CENTRAL",
        can_issue_normative=True,
        description_vi="Cơ quan quyền lực nhà nước cao nhất, ban hành Hiến pháp, Bộ luật, Luật, Nghị quyết.",
        aliases=("Quốc hội", "QH"),
    ),
    AuthoritySpec(
        authority_id="UBTVQH",
        name_vi="Ủy ban Thường vụ Quốc hội",
        short_code="UBTVQH",
        level="CENTRAL",
        can_issue_normative=True,
        description_vi="Cơ quan thường trực của Quốc hội, ban hành Pháp lệnh, Nghị quyết.",
        aliases=("Ủy ban Thường vụ Quốc hội", "UBTVQH"),
    ),
    AuthoritySpec(
        authority_id="CHU_TICH_NUOC",
        name_vi="Chủ tịch nước",
        short_code="CTN",
        level="CENTRAL",
        can_issue_normative=True,
        description_vi="Nguyên thủ quốc gia, ban hành Lệnh, Quyết định.",
        aliases=("Chủ tịch nước", "CTN", "L-CTN"),
    ),
    AuthoritySpec(
        authority_id="CHINH_PHU",
        name_vi="Chính phủ",
        short_code="CP",
        level="CENTRAL",
        can_issue_normative=True,
        description_vi="Cơ quan hành chính nhà nước cao nhất, ban hành Nghị định, Nghị quyết liên tịch.",
        aliases=("Chính phủ", "CP", "NĐ-CP", "NQ-CP"),
    ),
    AuthoritySpec(
        authority_id="THU_TUONG_CHINH_PHU",
        name_vi="Thủ tướng Chính phủ",
        short_code="TTg",
        level="CENTRAL",
        can_issue_normative=True,
        description_vi="Người đứng đầu Chính phủ, ban hành Quyết định quy phạm pháp luật và quyết định hành chính.",
        aliases=("Thủ tướng Chính phủ", "Thủ tướng", "TTg", "QĐ-TTg", "CT-TTg"),
    ),
    AuthoritySpec(
        authority_id="BO_TU_PHAP",
        name_vi="Bộ Tư pháp",
        short_code="BTP",
        level="CENTRAL",
        can_issue_normative=True,
        description_vi="Bộ quản lý nhà nước về công tác xây dựng và thi hành pháp luật, pháp điển.",
        aliases=("Bộ Tư pháp", "Bộ trưởng Bộ Tư pháp", "BTP", "TT-BTP"),
    ),
    AuthoritySpec(
        authority_id="BO_LAO_DONG_TBXH",
        name_vi="Bộ Lao động - Thương binh và Xã hội",
        short_code="BLĐTBXH",
        level="CENTRAL",
        can_issue_normative=True,
        description_vi="Bộ quản lý nhà nước về lao động, việc làm, an toàn vệ sinh lao động.",
        aliases=(
            "Bộ Lao động - Thương binh và Xã hội",
            "Bộ trưởng Bộ Lao động - Thương binh và Xã hội",
            "BLĐTBXH",
            "BLDTBXH",
            "TT-BLĐTBXH",
        ),
    ),
    AuthoritySpec(
        authority_id="BO_CONG_THUONG",
        name_vi="Bộ Công Thương",
        short_code="BCT",
        level="CENTRAL",
        can_issue_normative=True,
        description_vi="Bộ quản lý nhà nước về công nghiệp và thương mại trong nước, ngoại thương.",
        aliases=("Bộ Công Thương", "Bộ trưởng Bộ Công Thương", "BCT", "TT-BCT"),
    ),
    AuthoritySpec(
        authority_id="BO_KE_HOACH_DAU_TU",
        name_vi="Bộ Kế hoạch và Đầu tư",
        short_code="BKHĐT",
        level="CENTRAL",
        can_issue_normative=True,
        description_vi="Bộ quản lý nhà nước về kế hoạch, đầu tư và đăng ký doanh nghiệp.",
        aliases=("Bộ Kế hoạch và Đầu tư", "Bộ trưởng Bộ Kế hoạch và Đầu tư", "BKHĐT", "BKHDT", "TT-BKHĐT"),
    ),
    AuthoritySpec(
        authority_id="BO_TAI_CHINH",
        name_vi="Bộ Tài chính",
        short_code="BTC",
        level="CENTRAL",
        can_issue_normative=True,
        description_vi="Bộ quản lý nhà nước về tài chính, ngân sách, thuế, kế toán doanh nghiệp.",
        aliases=("Bộ Tài chính", "Bộ trưởng Bộ Tài chính", "BTC", "TT-BTC"),
    ),
    AuthoritySpec(
        authority_id="NGAN_HANG_NHA_NUOC",
        name_vi="Ngân hàng Nhà nước Việt Nam",
        short_code="NHNN",
        level="CENTRAL",
        can_issue_normative=True,
        description_vi="Cơ quan ngang bộ quản lý nhà nước về tiền tệ, hoạt động ngân hàng và ngoại hối.",
        aliases=("Ngân hàng Nhà nước Việt Nam", "Thống đốc Ngân hàng Nhà nước", "NHNN", "TT-NHNN"),
    ),
    AuthoritySpec(
        authority_id="TAND_TOI_CAO",
        name_vi="Tòa án nhân dân tối cao",
        short_code="TANDTC",
        level="CENTRAL",
        can_issue_normative=True,
        description_vi="Hội đồng Thẩm phán và Chánh án TAND tối cao ban hành Nghị quyết, Thông tư hướng dẫn xét xử.",
        aliases=("Tòa án nhân dân tối cao", "Hội đồng Thẩm phán Tòa án nhân dân tối cao", "TANDTC", "NQ-HĐTP"),
    ),
    AuthoritySpec(
        authority_id="VKSND_TOI_CAO",
        name_vi="Viện kiểm sát nhân dân tối cao",
        short_code="VKSNDTC",
        level="CENTRAL",
        can_issue_normative=True,
        description_vi="Viện trưởng VKSND tối cao ban hành Thông tư, Thông tư liên tịch.",
        aliases=("Viện kiểm sát nhân dân tối cao", "VKSNDTC", "VKSTC"),
    ),
    AuthoritySpec(
        authority_id="VAN_PHONG_QUOC_HOI",
        name_vi="Văn phòng Quốc hội",
        short_code="VPQH",
        level="CENTRAL",
        can_issue_normative=False,
        description_vi="Cơ quan tham mưu, giúp việc Quốc hội; thực hiện ký xác thực Văn bản hợp nhất của Luật/Pháp lệnh (không ban hành VBQPPL độc lập).",
        aliases=("Văn phòng Quốc hội", "Chủ nhiệm Văn phòng Quốc hội", "VPQH", "VBHN-VPQH"),
    ),
    AuthoritySpec(
        authority_id="UBND_CAP_TINH",
        name_vi="Ủy ban nhân dân cấp tỉnh",
        short_code="UBND",
        level="LOCAL",
        can_issue_normative=True,
        description_vi="Cơ quan hành chính nhà nước ở địa phương, ban hành Quyết định QPPL và quyết định hành chính.",
        aliases=("Ủy ban nhân dân", "UBND", "QĐ-UBND"),
    ),
    AuthoritySpec(
        authority_id="CO_QUAN_KHAC",
        name_vi="Cơ quan / Tổ chức khác",
        short_code="OTHER",
        level="OTHER",
        can_issue_normative=False,
        description_vi="Các đơn vị trực thuộc, cục, vụ, sở hoặc tổ chức không có thẩm quyền ban hành VBQPPL độc lập.",
        aliases=("Cơ quan khác",),
    ),
)

AUTHORITY_CATALOG: dict[str, AuthoritySpec] = {
    spec.authority_id: spec for spec in AUTHORITY_LIST
}

_QH_SUFFIX_RE = re.compile(r"/QH\d+\b", re.IGNORECASE)


def get_domain(domain: LegalDomain | str) -> DomainSpec:
    """Lấy đặc tả `DomainSpec` từ `LegalDomain` hoặc chuỗi mã v1/v2."""
    resolved = domain if isinstance(domain, LegalDomain) else LegalDomain.from_v1(domain)
    return DOMAIN_CATALOG[resolved]


def get_topic(topic_code: str) -> TopicSpec:
    """Tra cứu `TopicSpec` theo mã chủ đề chuẩn (không phân biệt hoa/thường).

    Raises:
        KeyError: Nếu mã chủ đề không nằm trong 47 chủ đề chuẩn.
    """
    key = (topic_code or "").strip().upper()
    if key not in TOPIC_CATALOG:
        raise KeyError(f"Mã chủ đề không thuộc 47 chủ đề chuẩn: {topic_code!r}")
    return TOPIC_CATALOG[key]


def get_topics_by_domain(domain: LegalDomain | str) -> list[TopicSpec]:
    """Liệt kê toàn bộ các chủ đề con thuộc một lĩnh vực theo đúng thứ tự khai báo chuẩn."""
    resolved = domain if isinstance(domain, LegalDomain) else LegalDomain.from_v1(domain)
    return [spec for spec in TOPIC_LIST if spec.domain is resolved]


def resolve_authority_from_number(official_number: str | None) -> AuthoritySpec | None:
    """Nhận diện cơ quan ban hành/xác thực từ thể thức số, ký hiệu văn bản Việt Nam.

    Ví dụ:
        - `91/2015/QH13` -> `QUOC_HOI`
        - `145/2020/NĐ-CP` -> `CHINH_PHU`
        - `10/2020/TT-BLĐTBXH` -> `BO_LAO_DONG_TBXH`
        - `01/VBHN-VPQH` -> `VAN_PHONG_QUOC_HOI`
    """
    if not official_number:
        return None
    norm = official_number.strip().upper()
    if not norm:
        return None

    if "VBHN-VPQH" in norm or norm.endswith("/VPQH") or norm.endswith("-VPQH"):
        return AUTHORITY_CATALOG["VAN_PHONG_QUOC_HOI"]
    if _QH_SUFFIX_RE.search(norm):
        return AUTHORITY_CATALOG["QUOC_HOI"]
    if "UBTVQH" in norm:
        return AUTHORITY_CATALOG["UBTVQH"]
    if "NĐ-CP" in norm or "ND-CP" in norm or "NQ-CP" in norm:
        return AUTHORITY_CATALOG["CHINH_PHU"]
    if "TTG" in norm:
        return AUTHORITY_CATALOG["THU_TUONG_CHINH_PHU"]
    if "BLĐTBXH" in norm or "BLDTBXH" in norm:
        return AUTHORITY_CATALOG["BO_LAO_DONG_TBXH"]
    if "BKHĐT" in norm or "BKHDT" in norm:
        return AUTHORITY_CATALOG["BO_KE_HOACH_DAU_TU"]
    if "-BCT" in norm or "/BCT" in norm:
        return AUTHORITY_CATALOG["BO_CONG_THUONG"]
    if "-BTP" in norm or "/BTP" in norm:
        return AUTHORITY_CATALOG["BO_TU_PHAP"]
    if "-BTC" in norm or "/BTC" in norm:
        return AUTHORITY_CATALOG["BO_TAI_CHINH"]
    if "NHNN" in norm:
        return AUTHORITY_CATALOG["NGAN_HANG_NHA_NUOC"]
    if "TANDTC" in norm or "HĐTP" in norm or "HDTP" in norm:
        return AUTHORITY_CATALOG["TAND_TOI_CAO"]
    if "VKSNDTC" in norm or "VKSTC" in norm:
        return AUTHORITY_CATALOG["VKSND_TOI_CAO"]
    if "CTN" in norm:
        return AUTHORITY_CATALOG["CHU_TICH_NUOC"]
    if "UBND" in norm:
        return AUTHORITY_CATALOG["UBND_CAP_TINH"]
    return None


__all__ = [
    "AUTHORITY_CATALOG",
    "AUTHORITY_LIST",
    "DOMAIN_CATALOG",
    "TOPIC_CATALOG",
    "TOPIC_LIST",
    "AuthoritySpec",
    "DomainSpec",
    "TopicSpec",
    "get_domain",
    "get_topic",
    "get_topics_by_domain",
    "resolve_authority_from_number",
]
