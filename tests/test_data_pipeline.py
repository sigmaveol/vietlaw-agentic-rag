"""Kiểm thử Data Pipeline 10 bước (`TASK-008`): đa định dạng HTML/DOCX/PDF/MD, NFC, điều lồng, Dedup SHA-256 & ValidationGate."""
from __future__ import annotations

from pathlib import Path

import pymupdf
from docx import Document

from src.data_platform import LegalDataPipeline, ValidationGate, extract_document
from src.domain.enums import DocumentGroup, LegalDomain, PipelineStage, UnitLevel, ValidityStatus
from src.storage.repositories import LegalRepository


def _make_repo(tmp_path: Path) -> LegalRepository:
    repo = LegalRepository.from_url(f"sqlite:///{(tmp_path / 'pipeline.db').as_posix()}")
    repo.seed_reference_data()
    return repo


def test_multiformat_extraction_html_docx_pdf_and_raw_archival(tmp_path: Path) -> None:
    """Bóc tách chuẩn xác HTML (có bảng), DOCX (có bảng) và PDF tạo thật bằng PyMuPDF, lưu bản gốc tách biệt."""
    archive_dir = tmp_path / "raw_archive"

    # 1. HTML
    html_bytes = (
        "<html><body><div id='toanvancontent'><h2>NGHỊ ĐỊNH</h2>"
        "<p>Số: 145/2020/NĐ-CP</p><p>Điều 1. Phạm vi điều chỉnh</p>"
        "<table><tr><th>Loại</th><th>Mức</th></tr><tr><td>Ca đêm</td><td>30%</td></tr></table>"
        "</div></body></html>"
    ).encode("utf-8")
    ex_html = extract_document(html_bytes, filename="nd145.html", raw_archive_dir=archive_dir)
    assert "Điều 1. Phạm vi điều chỉnh" in ex_html.text
    assert "| Ca đêm | 30% |" in ex_html.text
    assert ex_html.raw_archive_path is not None and Path(ex_html.raw_archive_path).is_file()

    # 2. DOCX
    docx_path = tmp_path / "sample.docx"
    doc = Document()
    doc.add_paragraph("LUẬT THỬ NGHIỆM")
    doc.add_paragraph("Điều 1. Quy định chung")
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text, tbl.cell(0, 1).text = "Cột A", "Cột B"
    tbl.cell(1, 0).text, tbl.cell(1, 1).text = "Giá trị 1", "Giá trị 2"
    doc.save(docx_path)
    ex_docx = extract_document(docx_path, raw_archive_dir=archive_dir)
    assert "Điều 1. Quy định chung" in ex_docx.text
    assert "Giá trị 1" in ex_docx.text

    # 3. PDF (sinh động bằng pymupdf)
    pdf_path = tmp_path / "sample.pdf"
    with pymupdf.open() as pdf_doc:
        page = pdf_doc.new_page()
        page.insert_text((72, 72), "NGHI DINH 88/2021/ND-CP\nDieu 1. Pham vi")
        pdf_doc.save(pdf_path)
    ex_pdf = extract_document(pdf_path, raw_archive_dir=archive_dir)
    assert "88/2021/ND-CP" in ex_pdf.text


def test_10_step_pipeline_preserves_nested_quotes_metadata_and_deduplicates(tmp_path: Path) -> None:
    """Pipeline 10 bước: giữ nguyên điều lồng trong “...”, bảo toàn 4 mốc ngày + URL, khử trùng SHA-256 và tạo v2 khi sửa đổi."""
    repo = _make_repo(tmp_path)
    pipeline = LegalDataPipeline(repo, raw_archive_dir=tmp_path / "archive", default_today="2026-12-08")

    law_md = """
    CHÍNH PHỦ
    Số: 145/2020/NĐ-CP
    Hà Nội, ngày 14 tháng 12 năm 2020
    NGHỊ ĐỊNH
    Quy định chi tiết và hướng dẫn thi hành một số điều của Bộ luật Lao động về điều kiện lao động và quan hệ lao động

    Chương I
    NHỮNG QUY ĐỊNH CHUNG
    Điều 1. Phạm vi điều chỉnh
    Nghị định này quy định chi tiết một số điều của Bộ luật Lao động số 45/2019/QH14 về hợp đồng lao động và tiền lương.
    Điều 2. Sửa đổi dẫn chiếu lồng
    1. Sửa đổi quy định mẫu như sau:
    “Điều 99. Quy định mẫu trong ngoặc kép
    1. Khoản lồng bên trong ngoặc kép không được tách thành Điều 99 độc lập.”
    2. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 02 năm 2021.
    """

    r1 = pipeline.process(
        law_md.encode("utf-8"),
        filename="nd145.md",
        source_url="https://vbpl.vn/TW/Pages/vbpq-toanvan.aspx?ItemID=145",
        source_portal="vbpl.vn",
    )
    assert r1.stage is PipelineStage.INDEXED
    assert r1.deduplicated is False
    assert r1.version_created is True
    assert r1.official_number == "145/2020/NĐ-CP"
    assert r1.validity.status is ValidityStatus.EFFECTIVE
    assert r1.validity.issued_date == "2020-12-14"
    assert r1.validity.effective_date == "2021-02-01"
    assert any(d.domain is LegalDomain.LABOR_LAW for d in r1.classification.domains)

    # Kiểm tra Điều 99 nằm trong ngoặc kép KHÔNG bị tách thành một ARTICLE riêng
    art_units = repo.get_document_units(r1.doc_id, level=UnitLevel.ARTICLE)
    assert [u.number for u in art_units] == ["1", "2"]

    # Kiểm tra mọi chunk đều giữ nguyên official_number, issued_date, effective_date, source_url (xóa bỏ DEBT-01)
    saved_chunks = repo.get_document_chunks(r1.doc_id, chunk_variant="clause_header")
    assert len(saved_chunks) >= 3
    assert all(c.official_number == "145/2020/NĐ-CP" for c in saved_chunks)
    assert all(c.issued_date == "2020-12-14" for c in saved_chunks)
    assert all(c.source_url == "https://vbpl.vn/TW/Pages/vbpq-toanvan.aspx?ItemID=145" for c in saved_chunks)

    # Chạy lại cùng tài liệu -> khử trùng SHA-256 (deduplicated=True, không tạo version mới)
    r_dup = pipeline.process(
        law_md.encode("utf-8"),
        filename="nd145.md",
        source_url="https://vbpl.vn/TW/Pages/vbpq-toanvan.aspx?ItemID=145",
    )
    assert r_dup.deduplicated is True
    assert r_dup.version_created is False
    assert len(repo.get_document_versions(r1.doc_id)) == 1

    # Khi nội dung được cập nhật đính chính -> tạo version v2 mới
    updated_md = law_md + "\nĐiều 3. Điều khoản thi hành bổ sung\nCác Bộ trưởng chịu trách nhiệm thi hành."
    r_v2 = pipeline.process(
        updated_md.encode("utf-8"),
        filename="nd145_v2.md",
        source_url="https://vbpl.vn/TW/Pages/vbpq-toanvan.aspx?ItemID=145",
    )
    assert r_v2.deduplicated is False
    assert r_v2.version_created is True
    assert r_v2.version_id.endswith("_v2")
    assert len(repo.get_document_versions(r1.doc_id)) == 2


def test_validation_gate_rejects_corrupted_or_conflicting_documents(tmp_path: Path) -> None:
    """ValidationGate chặn văn bản QPPL không có Điều nào hoặc có ngày hiệu lực > ngày hết hiệu lực (REJECTED)."""
    repo = _make_repo(tmp_path)
    pipeline = LegalDataPipeline(
        repo,
        validator=ValidationGate(require_source_url=True),
        default_today="2026-12-08",
    )
    corrupted = "NGHỊ ĐỊNH\nSố: 01/2025/NĐ-CP\nVăn bản bị lỗi bóc tách không có bất kỳ điều khoản nào."
    res = pipeline.process(
        corrupted.encode("utf-8"),
        filename="broken.txt",
        metadata_overrides={
            "doc_group": DocumentGroup.VBQPPL.value,
            "effective_date": "2026-01-01",
            "expiry_date": "2025-01-01",
        },
    )
    assert res.stage is PipelineStage.REJECTED
    assert res.version_created is False
    assert repo.get_document(res.doc_id) is None
    assert len(res.validation.errors) >= 2
