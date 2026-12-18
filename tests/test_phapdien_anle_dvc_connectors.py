"""Kiểm thử chuỗi Pháp điển -> VBPL -> Hiệu lực và 2 nguồn mở rộng AnLeConnector, DichVuCongConnector (`TASK-021`)."""
from __future__ import annotations

import json
from pathlib import Path

import httpx

from src.data_platform import (
    AnLeConnector,
    DichVuCongConnector,
    DiscoveryManifestStore,
    LegalDataPipeline,
    LegalDiscoveryScreener,
    LegalSyncScheduler,
    PhapDienConnector,
    build_default_connectors,
)
from src.domain.enums import DocumentGroup, RelationType, ValidityStatus
from src.storage.repositories import LegalRepository


def test_phapdien_to_vbpl_chain_resolves_linked_law_and_validity(tmp_path: Path) -> None:
    """PhapDienConnector trích xuất link vbpl.vn trong Đề mục và Scheduler tự động tải văn bản + kiểm tra hiệu lực từ VBPL."""
    repo = LegalRepository.from_url(f"sqlite:///{(tmp_path / 'pd_vbpl.db').as_posix()}")
    repo.seed_reference_data()
    pipeline = LegalDataPipeline(repo, raw_archive_dir=tmp_path / "raw", default_today="2026-12-15")

    vbpl_url = (
        "https://vbpl.vn/van-ban/chi-tiet/"
        "nghi-dinh-huong-dan-lao-dong-tien-luong-so-145-2020-nd-cp"
        "--aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    )
    ssr_inner = (
        "<html><body>"
        "<p class=\"prov-article\">Điều 1. Phạm vi điều chỉnh</p>"
        "<p class=\"prov-content\">Nghị định quy định chi tiết Bộ luật Lao động về tiền lương và hợp đồng lao động.</p>"
        "</body></html>"
    )
    json_ld = json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "Legislation",
            "name": "Nghị định 145/2020/NĐ-CP hướng dẫn lao động tiền lương",
            "legislationIdentifier": "145/2020/NĐ-CP",
            "legislationType": "Nghị định",
            "legislationDate": "2020-12-14T00:00:00",
            "legislationLegalForce": "InForce",
        },
        ensure_ascii=False,
    )
    ssr_page = (
        f"<html><head><script type=\"application/ld+json\">{json_ld}</script></head><body>"
        f"<script>self.__next_f.push([1, {json.dumps(ssr_inner, ensure_ascii=False)}])</script>"
        "<script>self.__next_f.push([1, \"{\\\"effectiveDate\\\":\\\"2021-02-01\\\"}\"])</script>"
        "</body></html>"
    )

    routes = {
        "https://phapdien.moj.gov.vn/robots.txt": httpx.Response(200, text="User-agent: *\nAllow: /\n"),
        "https://vbpl.vn/robots.txt": httpx.Response(200, text="User-agent: *\nAllow: /\n"),
        "https://phapdien.moj.gov.vn/ket-qua-phap-dien-da-tham-dinh": httpx.Response(
            200,
            text="<a href='ChiTietDeMuc.aspx?DEMUC_ID=LD01'>Đề mục Lao động và Tiền lương</a>",
        ),
        "https://phapdien.moj.gov.vn/": httpx.Response(200, text="<html><body></body></html>"),
        "https://phapdien.moj.gov.vn/ChiTietDeMuc.aspx?DEMUC_ID=LD01": httpx.Response(
            200,
            text=(
                "<html><body><div id='toanvancontent'>"
                "<p>ĐỀ MỤC LAO ĐỘNG VÀ TIỀN LƯƠNG</p>"
                "<p>Điều 1. Quy định pháp điển về tiền lương và hợp đồng lao động</p>"
                f"<p>Văn bản liên quan: <a href='{vbpl_url}'>Nghị định số 145/2020/NĐ-CP</a></p>"
                "</div></body></html>"
            ),
        ),
        vbpl_url: httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=ssr_page),
    }
    transport = httpx.MockTransport(lambda req: routes[str(req.url)])

    pd_conn = PhapDienConnector(min_delay_seconds=0.0, transport=transport)
    sched = LegalSyncScheduler(
        repo,
        pipeline,
        [pd_conn],
        manifest_store=DiscoveryManifestStore(tmp_path / "disc"),
        screener=LegalDiscoveryScreener(repo, max_accept_per_source=5),
        use_discovery=True,
    )
    summaries = sched.run_sync_once()
    assert summaries[0].status == "SUCCESS"
    assert summaries[0].inserted_count == 2  # 1 Đề mục Pháp điển + 1 Nghị định 145/2020/NĐ-CP tải tự động từ vbpl.vn

    nd145 = repo.get_document("ND_CP_2020_145")
    assert nd145 is not None
    assert nd145.effective_date == "2021-02-01"
    assert nd145.validity_status == ValidityStatus.EFFECTIVE.value

    pd_doc = repo.get_document("PHAPDIEN_LD01")
    assert pd_doc is not None and pd_doc.doc_group == DocumentGroup.HE_THONG_HOA_PHAP_DIEN.value
    rels = repo.get_document_relations("PHAPDIEN_LD01", direction="outgoing")
    assert any(r.target_doc_id == "ND_CP_2020_145" and r.relation_type == RelationType.CONSOLIDATES.value for r in rels)


def test_anle_and_dichvucong_connectors_discover_and_ingest(tmp_path: Path) -> None:
    """AnLeConnector và DichVuCongConnector thu thập Án lệ & Thủ tục hành chính, gắn đúng nhóm TAI_LIEU_THAM_KHAO."""
    repo = LegalRepository.from_url(f"sqlite:///{(tmp_path / 'ext.db').as_posix()}")
    repo.seed_reference_data()
    pipeline = LegalDataPipeline(repo, raw_archive_dir=tmp_path / "raw", default_today="2026-12-15")

    routes = {
        "https://anle.toaan.gov.vn/robots.txt": httpx.Response(200, text="User-agent: *\nAllow: /\n"),
        "https://anle.toaan.gov.vn/webcenter/portal/anle/anle": httpx.Response(
            200,
            text="<a href='/anle?id=AL43'>Án lệ số 43/2021/AL về hợp đồng đặt cọc dân sự</a>",
        ),
        "https://anle.toaan.gov.vn/anle?id=AL43": httpx.Response(
            200,
            text=(
                "<html><body><div id='toanvancontent'>"
                "<p>ÁN LỆ SỐ 43/2021/AL</p>"
                "<p>Điều 1. Khái quát nội dung án lệ về hợp đồng đặt cọc và bồi thường thiệt hại dân sự.</p>"
                "</div></body></html>"
            ),
        ),
        "https://dichvucong.gov.vn/robots.txt": httpx.Response(200, text="User-agent: *\nAllow: /\n"),
        "https://dichvucong.gov.vn/p/home/dvc-tthc-thu-tuc-hanh-chinh.html": httpx.Response(
            200,
            text="<a href='/p/home/dvc-chi-tiet-tthc.html?maTTHC=1.002345'>Thủ tục đăng ký thành lập doanh nghiệp cổ phần</a>",
        ),
        "https://dichvucong.gov.vn/p/home/dvc-chi-tiet-tthc.html?maTTHC=1.002345": httpx.Response(
            200,
            text=(
                "<html><body><div id='toanvancontent'>"
                "<p>THỦ TỤC ĐĂNG KÝ THÀNH LẬP DOANH NGHIỆP CỔ PHẦN</p>"
                "<p>Điều 1. Thành phần hồ sơ, trình tự thực hiện và lệ phí đăng ký doanh nghiệp.</p>"
                "</div></body></html>"
            ),
        ),
    }
    transport = httpx.MockTransport(lambda req: routes[str(req.url)])

    al_conn = AnLeConnector(feed_urls=["https://anle.toaan.gov.vn/webcenter/portal/anle/anle"], min_delay_seconds=0.0, transport=transport)
    dvc_conn = DichVuCongConnector(min_delay_seconds=0.0, transport=transport)

    sched = LegalSyncScheduler(
        repo,
        pipeline,
        [al_conn, dvc_conn],
        manifest_store=DiscoveryManifestStore(tmp_path / "disc"),
        screener=LegalDiscoveryScreener(repo, max_accept_per_source=5),
        use_discovery=True,
    )
    summaries = sched.run_sync_once()
    assert [s.status for s in summaries] == ["SUCCESS", "SUCCESS"]
    assert [s.inserted_count for s in summaries] == [1, 1]

    ref_docs = repo.list_documents(doc_group=DocumentGroup.TAI_LIEU_THAM_KHAO.value)
    assert len(ref_docs) == 2
    assert all(d.is_normative is False for d in ref_docs)

    built = build_default_connectors(sources=["anle", "dichvucong"])
    assert len(built) == 2


def test_phapdien_public_zip_export_downloads_extracts_and_ingests(tmp_path: Path) -> None:
    """PhapDienConnector(use_public_export=True) tải gói ZIP export/all, giải nén an toàn và nạp đề mục 4 lĩnh vực."""
    import io
    import zipfile

    repo = LegalRepository.from_url(f"sqlite:///{(tmp_path / 'pd_zip.db').as_posix()}")
    repo.seed_reference_data()
    pipeline = LegalDataPipeline(repo, raw_archive_dir=tmp_path / "raw", default_today="2026-12-15")

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as zf:
        zf.writestr(
            "chu_de_lao_dong/demuc_ld01.html",
            "<html><head><title>Đề mục Hợp đồng lao động và Tiền lương</title></head>"
            "<body><div id='toanvancontent'>"
            "<p>Điều 1. Giao kết hợp đồng lao động và tiền lương tối thiểu</p>"
            "<p>1. Người lao động và người sử dụng lao động giao kết hợp đồng lao động bằng văn bản.</p>"
            "</div></body></html>",
        )
        zf.writestr(
            "chu_de_khac/demuc_vt01.html",
            "<html><head><title>Đề mục Tần số vô tuyến điện quốc gia</title></head>"
            "<body><p>Điều 1. Quy hoạch băng tần vô tuyến.</p></body></html>",
        )
    zip_bytes = zip_buf.getvalue()

    transport = httpx.MockTransport(
        lambda req: httpx.Response(200, content=zip_bytes, headers={"content-type": "application/zip"})
    )
    pd_conn = PhapDienConnector(
        use_public_export=True,
        respect_robots=False,
        export_extract_dir=tmp_path / "disc" / "phapdien_moj_gov_vn" / "extracted",
        min_delay_seconds=0.0,
        transport=transport,
    )
    sched = LegalSyncScheduler(
        repo,
        pipeline,
        [pd_conn],
        manifest_store=DiscoveryManifestStore(tmp_path / "disc"),
        screener=LegalDiscoveryScreener(repo, max_accept_per_source=5),
        use_discovery=True,
    )
    summaries = sched.run_sync_once()
    assert summaries[0].status == "SUCCESS"
    assert summaries[0].discovered_count == 2
    assert summaries[0].accepted_count == 1
    assert summaries[0].inserted_count == 1
    assert (tmp_path / "disc" / "phapdien_moj_gov_vn" / "raw" / "BoPhapDien_latest.zip").is_file()


def test_anle_and_dichvucong_playwright_fallback_and_real_chromium() -> None:
    """AnLeConnector (ReadTimeout) và DichVuCongConnector (0 link tĩnh) tự động fallback sang Playwright headless."""
    from src.data_platform.connectors.browser_render import fetch_rendered_html

    # 1. Kiểm chứng DichVuCongConnector khi HTML tĩnh rỗng (render JS) -> gọi render_fn
    dvc_routes = {
        "https://dichvucong.gov.vn/robots.txt": httpx.Response(200, text="User-agent: *\nAllow: /\n"),
        "https://dichvucong.gov.vn/p/home/dvc-tthc-thu-tuc-hanh-chinh.html": httpx.Response(
            200, text="<html><body><div id='app'>Loading...</div></body></html>"
        ),
    }
    dvc = DichVuCongConnector(
        min_delay_seconds=0.0,
        transport=httpx.MockTransport(lambda req: dvc_routes[str(req.url)]),
        render_fn=lambda url: "<a href='/p/home/dvc-chi-tiet-tthc.html?maTTHC=1.0001'>Thủ tục đăng ký doanh nghiệp</a>",
    )
    dvc_items = dvc.discover()
    assert len(dvc_items) == 1 and dvc_items[0].item_id == "1.0001"

    # 2. Kiểm chứng AnLeConnector khi httpx gặp ReadTimeout -> tự fallback sang render_fn
    def _anle_timeout(req: httpx.Request) -> httpx.Response:
        if str(req.url).endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        raise httpx.ReadTimeout("timeout")

    anle = AnLeConnector(
        feed_urls=["https://anle.toaan.gov.vn/webcenter/portal/anle/home"],
        min_delay_seconds=0.0,
        transport=httpx.MockTransport(_anle_timeout),
        render_fn=lambda url: "<a href='/anle?id=AL50'>Án lệ số 50/2021/AL về quyền khởi kiện</a>",
    )
    al_items = anle.discover()
    assert len(al_items) == 1 and al_items[0].item_id == "AL50"

    # 3. Kiểm chứng Playwright Chromium thật khởi chạy và render DOM thành công
    rendered = fetch_rendered_html(
        "data:text/html,<html><body><div id='ok'>VietLaw Playwright Ready</div></body></html>",
        wait_ms=100,
    )
    assert "VietLaw Playwright Ready" in rendered
