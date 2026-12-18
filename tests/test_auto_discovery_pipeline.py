"""Kiểm thử toàn diện chuỗi 5 pha Tự động khám phá ItemID -> Lưu Manifest -> Sàng lọc 4 lĩnh vực -> Tải toàn văn -> Nạp DB, Đồ thị & FTS5 (`TASK-019`)."""
from __future__ import annotations

import io
import json
from pathlib import Path

from docx import Document as DocxDocument
from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx

from src.api.v2.router import create_v2_router
from src.data_platform import (
    CongBaoConnector,
    DiscoveryManifestStore,
    LegalDataPipeline,
    LegalDiscoveryScreener,
    LegalSyncScheduler,
    LocalFileConnector,
    PhapDienConnector,
    VBPLConnector,
)
from src.domain.enums import DocumentGroup, LegalDomain, RelationType, ValidityStatus
from src.retrieval.fts_index import PersistentFTS5BM25Index
from src.storage.repositories import LegalRepository


def _make_docx_bytes(paragraphs: list[str]) -> bytes:
    doc = DocxDocument()
    for p in paragraphs:
        doc.add_paragraph(p)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _setup_repo_with_seed_laws(tmp_path: Path) -> tuple[LegalRepository, LegalDataPipeline]:
    repo = LegalRepository.from_url(f"sqlite:///{(tmp_path / 'auto_sync.db').as_posix()}")
    repo.seed_reference_data()
    pipeline = LegalDataPipeline(repo, raw_archive_dir=tmp_path / "raw_archive", default_today="2026-12-14")

    # Nạp sẵn Bộ luật Lao động 2019 (45/2019/QH14) với mã doc_id chuẩn 'BLLD2019' để kiểm chứng liên kết Đồ thị Tri thức
    pipeline.process(
        (
            "QUỐC HỘI\nLuật số: 45/2019/QH14\nBỘ LUẬT LAO ĐỘNG\n"
            "Điều 1. Phạm vi điều chỉnh\nBộ luật Lao động quy định tiêu chuẩn lao động, hợp đồng lao động và tiền lương.\n"
            "Điều 90. Tiền lương\n1. Tiền lương là số tiền mà người sử dụng lao động trả cho người lao động."
        ).encode("utf-8"),
        filename="blld2019.md",
        doc_id="BLLD2019",
        source_url="https://vbpl.vn/TW/Pages/vbpq-toanvan.aspx?ItemID=138816",
        metadata_overrides={
            "official_number": "45/2019/QH14",
            "issued_date": "2019-11-20",
            "effective_date": "2021-01-01",
        },
    )
    return repo, pipeline


def test_four_sources_auto_discover_manifest_screening_fulltext_kg_and_fts5(tmp_path: Path) -> None:
    """Cả 4 nguồn tự cào danh sách ItemID vào folder data/discovery/, sàng lọc 4 lĩnh vực, chỉ tải mục đạt chuẩn, nối KG và nạp FTS5."""
    repo, pipeline = _setup_repo_with_seed_laws(tmp_path)
    discovery_dir = tmp_path / "discovery"
    fts_path = tmp_path / "fts5" / "synced_v2.fts5.db"

    # 1. Mock VBPL 2026 (Sitemap + Next.js SSR __next_f + Schema.org Legislation JSON-LD)
    vbpl_good_url = (
        "https://vbpl.vn/van-ban/chi-tiet/"
        "nghi-dinh-quy-dinh-chi-tiet-mot-so-dieu-cua-bo-luat-lao-dong-ve-tien-luong-so-145-2020-nd-cp"
        "--11111111-2222-3333-4444-555555555555"
    )
    vbpl_noise_url = (
        "https://vbpl.vn/van-ban/chi-tiet/"
        "thong-tu-ban-hanh-quy-chuan-ky-thuat-quoc-gia-ve-amoni-nitrat-so-09-2026-tt-bct"
        "--99999999-8888-7777-6666-555555555555"
    )
    ssr_inner_html = (
        "<html><body>"
        "<p class=\"prov-chapter\">Chương I. QUY ĐỊNH CHUNG</p>"
        "<p class=\"prov-article\">Điều 1. Phạm vi điều chỉnh</p>"
        "<p class=\"prov-content\">Nghị định này quy định chi tiết một số điều của Bộ luật Lao động số 45/2019/QH14 về tiền lương và điều kiện lao động.</p>"
        "<p class=\"prov-article\">Điều 2. Hiệu lực thi hành</p>"
        "<p class=\"prov-clause\">1. Nghị định này có hiệu lực thi hành từ ngày 01/02/2021 và hướng dẫn Điều 90 của Bộ luật Lao động.</p>"
        "</body></html>"
    )
    json_ld = json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "Legislation",
            "name": "Nghị định quy định chi tiết một số điều của Bộ luật Lao động về tiền lương số 145/2020/NĐ-CP",
            "legislationIdentifier": "145/2020/NĐ-CP",
            "legislationType": "Nghị định",
            "legislationDate": "2020-12-14T00:00:00",
            "legislationLegalForce": "InForce",
            "legislationPassedBy": {"@type": "Organization", "name": "Chính phủ"},
        },
        ensure_ascii=False,
    )
    ssr_page = (
        "<!DOCTYPE html><html><head><title>Nghị định 145/2020/NĐ-CP | VBPL</title>"
        f"<script type=\"application/ld+json\">{json_ld}</script></head><body>"
        f"<script>self.__next_f.push([1, {json.dumps(ssr_inner_html, ensure_ascii=False)}])</script>"
        "<script>self.__next_f.push([1, \"{\\\"effectiveDate\\\":\\\"2021-02-01\\\"}\"])</script>"
        "</body></html>"
    )

    vbpl_hits: list[str] = []

    def _vbpl_handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        vbpl_hits.append(url)
        if url.endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nAllow: /\nDisallow: /api/\nDisallow: /Pages/\n")
        if url.endswith("/sitemap/1.xml"):
            xml = (
                "<?xml version='1.0' encoding='UTF-8'?><urlset>"
                f"<url><loc>{vbpl_good_url}</loc><lastmod>2026-12-13</lastmod></url>"
                f"<url><loc>{vbpl_noise_url}</loc><lastmod>2026-12-13</lastmod></url>"
                "</urlset>"
            )
            return httpx.Response(200, text=xml)
        if url == vbpl_good_url:
            return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=ssr_page)
        raise AssertionError(f"Không được phép tải URL ngoài phạm vi sàng lọc: {url}")

    vbpl_conn = VBPLConnector(
        sitemap_urls=["https://vbpl.vn/sitemap/1.xml"],
        min_delay_seconds=0.0,
        transport=httpx.MockTransport(_vbpl_handler),
    )

    # 2. Mock Công báo (Trang danh sách + Trang chi tiết + Tải tệp đính kèm .docx nguyên bản)
    docx_bytes = _make_docx_bytes(
        [
            "CHÍNH PHỦ",
            "Số: 88/2026/NĐ-CP",
            "NGHỊ ĐỊNH VỀ ĐĂNG KÝ DOANH NGHIỆP VÀ GÓP VỐN CỔ ĐÔNG",
            "Điều 1. Phạm vi điều chỉnh",
            "Nghị định này quy định hồ sơ, trình tự đăng ký doanh nghiệp và góp vốn vào công ty cổ phần.",
            "Điều 2. Hiệu lực thi hành",
            "Nghị định này có hiệu lực thi hành kể từ ngày 01/11/2026.",
        ]
    )
    cb_routes = {
        "https://congbao.chinhphu.vn/robots.txt": httpx.Response(200, text="User-agent: *\nAllow: /\n"),
        "https://congbao.chinhphu.vn/van-ban-dang-cong-bao.htm": httpx.Response(
            200,
            text=(
                "<html><body>"
                "<a href='/van-ban/nghi-dinh-so-88-2026-nd-cp-ve-dang-ky-doanh-nghiep-472058.htm'>"
                "Nghị định số 88/2026/NĐ-CP về đăng ký doanh nghiệp và góp vốn cổ đông</a>"
                "<a href='/van-ban/quyet-dinh-khen-thuong-ca-nhan-472099.htm'>"
                "Quyết định số 999/QĐ-TTg về việc khen thưởng cá nhân</a>"
                "</body></html>"
            ),
        ),
        "https://congbao.chinhphu.vn/van-ban/nghi-dinh-so-88-2026-nd-cp-ve-dang-ky-doanh-nghiep-472058.htm": httpx.Response(
            200,
            text=(
                "<html><head><title>Nghị định số 88/2026/NĐ-CP về đăng ký doanh nghiệp</title></head>"
                "<body><div>Ban hành: 15/09/2026 - Hiệu lực: 01/11/2026</div>"
                "<a href='https://g7.cdnchinhphu.vn/download?file_name=88_2026_ND_CP.docx'>Tải DOCX</a>"
                "</body></html>"
            ),
        ),
        "https://g7.cdnchinhphu.vn/robots.txt": httpx.Response(200, text="User-agent: *\nAllow: /\n"),
        "https://g7.cdnchinhphu.vn/download?file_name=88_2026_ND_CP.docx": httpx.Response(
            200,
            headers={"content-type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"},
            content=docx_bytes,
        ),
    }
    cb_conn = CongBaoConnector(
        feed_urls=["https://congbao.chinhphu.vn/van-ban-dang-cong-bao.htm"],
        min_delay_seconds=0.0,
        transport=httpx.MockTransport(lambda req: cb_routes[str(req.url)]),
    )

    # 3. Mock Bộ Pháp điển (Trang mục lục đề mục -> chỉ tải đề mục Thương mại, loại đề mục Tần số vô tuyến)
    pd_routes = {
        "https://phapdien.moj.gov.vn/robots.txt": httpx.Response(200, text="User-agent: *\nAllow: /\n"),
        "https://phapdien.moj.gov.vn/ket-qua-phap-dien-da-tham-dinh": httpx.Response(
            200,
            text=(
                "<html><body>"
                "<a href='ChiTietDeMuc.aspx?DEMUC_ID=TM01'>Đề mục Thương mại và mua bán hàng hóa</a>"
                "<a href='ChiTietDeMuc.aspx?DEMUC_ID=VT99'>Đề mục Tần số vô tuyến điện quốc gia</a>"
                "</body></html>"
            ),
        ),
        "https://phapdien.moj.gov.vn/": httpx.Response(200, text="<html><body></body></html>"),
        "https://phapdien.moj.gov.vn/ChiTietDeMuc.aspx?DEMUC_ID=TM01": httpx.Response(
            200,
            text=(
                "<html><body><div id='toanvancontent'>"
                "<p>ĐỀ MỤC THƯƠNG MẠI VÀ MUA BÁN HÀNG HÓA</p>"
                "<p>Điều 1. Quy định hệ thống hóa về hợp đồng mua bán hàng hóa và xúc tiến thương mại</p>"
                "<p>1. Thương nhân có quyền ký kết hợp đồng mua bán hàng hóa quốc tế và trong nước.</p>"
                "</div></body></html>"
            ),
        ),
    }
    pd_conn = PhapDienConnector(
        min_delay_seconds=0.0,
        transport=httpx.MockTransport(lambda req: pd_routes[str(req.url)]),
    )

    # 4. Nguồn thư mục cục bộ (1 văn bản Dân sự hợp lệ + 1 công văn hành chính bị loại ở pha sàng lọc)
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "vbhn_dan_su_the_chap.md").write_text(
        "VĂN PHÒNG QUỐC HỘI\nSố: 12/VBHN-VPQH\n"
        "VĂN BẢN HỢP NHẤT VỀ GIAO DỊCH BẢO ĐẢM VÀ THẾ CHẤP DÂN SỰ\n"
        "Điều 1. Giao dịch bảo đảm và thế chấp tài sản trong giao dịch dân sự\n"
        "1. Bên thế chấp dùng tài sản thuộc sở hữu của mình để bảo đảm thực hiện nghĩa vụ dân sự.",
        encoding="utf-8",
    )
    (inbox / "cong_van_bo_nhiem.md").write_text(
        "Số: 123/CV-BNV\nCÔNG VĂN VỀ VIỆC BỔ NHIỆM LẠI CÁN BỘ\nNội dung hành chính cá biệt.",
        encoding="utf-8",
    )
    local_conn = LocalFileConnector(inbox)

    store = DiscoveryManifestStore(discovery_dir)
    screener = LegalDiscoveryScreener(repo, max_accept_per_source=5)
    scheduler = LegalSyncScheduler(
        repo,
        pipeline,
        [vbpl_conn, cb_conn, pd_conn, local_conn],
        manifest_store=store,
        screener=screener,
        fts_db_path=fts_path,
        use_discovery=True,
    )

    summaries = scheduler.run_sync_once()
    assert len(summaries) == 4
    assert all(s.status == "SUCCESS" for s in summaries)
    assert [s.discovered_count for s in summaries] == [2, 2, 2, 2]
    assert [s.accepted_count for s in summaries] == [1, 1, 1, 1]
    assert [s.inserted_count for s in summaries] == [1, 1, 1, 1]

    # Kiểm chứng URL ngoài lĩnh vực trên VBPL tuyệt đối không bị tải toàn văn
    assert vbpl_noise_url not in vbpl_hits

    # Kiểm chứng thư mục data/discovery/<portal>/ lưu đầy đủ 3 tệp manifest + tệp thô trong raw/
    assert (discovery_dir / "latest_discovery_summary.json").is_file()
    for portal_slug in ("vbpl_vn", "congbao_chinhphu_vn", "phapdien_moj_gov_vn", "local_directory"):
        pdir = discovery_dir / portal_slug
        assert (pdir / "discovered_items.json").is_file()
        assert (pdir / "accepted_queue.json").is_file()
        assert (pdir / "rejected_items.json").is_file()
        raw_files = [p for p in (pdir / "raw").iterdir() if not p.name.endswith(".meta.json")]
        assert len(raw_files) == 1

    # Kiểm chứng tệp .docx gốc được tải về từ Công báo vào data/discovery/congbao_chinhphu_vn/raw/
    assert (discovery_dir / "congbao_chinhphu_vn" / "raw" / "472058.docx").is_file()

    # Kiểm chứng Nghị định 145/2020/NĐ-CP từ VBPL SSR được phân loại đúng LABOR_LAW và nối cạnh GUIDES tới BLLD2019!
    nd145 = repo.get_document("ND_CP_2020_145")
    assert nd145 is not None
    assert nd145.effective_date == "2021-02-01"
    assert nd145.validity_status == ValidityStatus.EFFECTIVE.value
    doms_145 = {d.domain_code for d in repo.get_document_domains("ND_CP_2020_145")}
    assert LegalDomain.LABOR_LAW.value in doms_145

    rels_145 = repo.get_document_relations("ND_CP_2020_145", direction="outgoing")
    assert any(r.target_doc_id == "BLLD2019" and r.relation_type == RelationType.GUIDES.value for r in rels_145)
    art2_unit = repo.get_unit_by_article("ND_CP_2020_145", "2")
    art90_unit = repo.get_unit_by_article("BLLD2019", "90")
    assert art2_unit is not None and art90_unit is not None
    prov_rels = repo.get_provision_relations(art2_unit.unit_id, direction="outgoing")
    assert any(pr.target_unit_id == art90_unit.unit_id for pr in prov_rels)

    # Kiểm chứng Bộ Pháp điển được gắn đúng nhóm HE_THONG_HOA_PHAP_DIEN (is_normative=False)
    pd_docs = repo.list_documents(doc_group=DocumentGroup.HE_THONG_HOA_PHAP_DIEN.value)
    assert len(pd_docs) == 1
    assert pd_docs[0].is_normative is False

    # Kiểm chứng chỉ mục FTS5 gia tăng tìm thấy ngay các văn bản mới đồng bộ
    fts_idx = PersistentFTS5BM25Index.open_incremental(fts_path)
    try:
        hits = fts_idx.search("góp vốn công ty cổ phần", k=5)
        assert any("ND_CP_2026_88" in cid for cid, _ in hits)
    finally:
        fts_idx.close()

    # Chạy lại chu kỳ đồng bộ lần 2: cả 4 mục đã nạp phải được sàng lọc SKIPPED_ALREADY_INDEXED (0 lượt tải lại toàn văn!)
    vbpl_hits.clear()
    summaries_round2 = scheduler.run_sync_once()
    assert [s.accepted_count for s in summaries_round2] == [0, 0, 0, 0]
    assert [s.inserted_count for s in summaries_round2] == [0, 0, 0, 0]
    assert vbpl_good_url not in vbpl_hits


def test_api_v2_admin_sync_auto_discover_and_discovery_report_endpoint(tmp_path: Path) -> None:
    """API POST /api/v2/admin/sync hỗ trợ auto_discover=True và GET /api/v2/admin/sync/discovery trả báo cáo manifest."""
    repo, _ = _setup_repo_with_seed_laws(tmp_path)
    inbox = tmp_path / "sync_inbox"
    inbox.mkdir()
    (inbox / "nghi_dinh_thuong_mai_dien_tu.md").write_text(
        "CHÍNH PHỦ\nSố: 52/2026/NĐ-CP\nNGHỊ ĐỊNH VỀ THƯƠNG MẠI ĐIỆN TỬ\n"
        "Điều 1. Hoạt động thương mại điện tử và mua bán hàng hóa trực tuyến\n"
        "1. Thương nhân thiết lập sàn giao dịch thương mại điện tử phải đăng ký với Bộ Công Thương.",
        encoding="utf-8",
    )
    disc_dir = tmp_path / "api_discovery"

    class _DummyRetriever:
        def search(self, q: str, k: int = 10, date: str | None = None, mode: str = "hybrid_rerank") -> list[dict]:
            return []

    class _DummyDeps:
        retriever = _DummyRetriever()

    class _DummyAgent:
        deps = _DummyDeps()

    import threading

    app = FastAPI()
    app.include_router(
        create_v2_router(
            get_agent=lambda: _DummyAgent(),
            get_repo=lambda: repo,
            get_cache=lambda: None,
            semaphore=threading.BoundedSemaphore(4),
        )
    )
    client = TestClient(app)

    resp = client.post(
        "/api/v2/admin/sync",
        json={
            "auto_discover": True,
            "sources": ["local"],
            "local_dir": str(inbox),
            "discovery_dir": str(disc_dir),
            "max_per_source": 3,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["mode"] == "auto_discover"
    assert body["summaries"][0]["accepted_count"] == 1
    assert body["summaries"][0]["inserted_count"] == 1

    rep = client.get("/api/v2/admin/sync/discovery", params={"discovery_dir": str(disc_dir)})
    assert rep.status_code == 200
    assert rep.json()["exists"] is True
    assert rep.json()["sources_count"] == 1
