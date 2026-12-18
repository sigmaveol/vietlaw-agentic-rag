"""Kiểm thử Connectors nguồn chính thống, IncrementalIndexer & LegalSyncScheduler (`TASK-009`)."""
from __future__ import annotations

from pathlib import Path

import httpx

from src.data_platform import (
    CongBaoConnector,
    IncrementalIndexer,
    LegalDataPipeline,
    LegalSyncScheduler,
    LocalFileConnector,
    VBPLConnector,
)
from src.domain.enums import RelationType, ValidityStatus
from src.storage.repositories import LegalRepository


def _setup_platform(tmp_path: Path) -> tuple[LegalRepository, LegalDataPipeline]:
    repo = LegalRepository.from_url(f"sqlite:///{(tmp_path / 'sync.db').as_posix()}")
    repo.seed_reference_data()
    pipeline = LegalDataPipeline(repo, raw_archive_dir=tmp_path / "raw", default_today="2026-12-08")
    return repo, pipeline


def test_vbpl_connector_parses_fulltext_attributes_diagram_and_links_relations(tmp_path: Path) -> None:
    """VBPLConnector đọc đủ 3 trang Toàn văn + Thuộc tính + Lược đồ qua MockTransport và nối cạnh quan hệ trong DB."""
    repo, pipeline = _setup_platform(tmp_path)

    # Nạp sẵn văn bản gốc LDN2020 để kiểm chứng nối cạnh AMENDS từ Luật sửa đổi 03/2022/QH15
    pipeline.process(
        (
            "QUỐC HỘI\nLuật số: 59/2020/QH14\nLUẬT DOANH NGHIỆP\n"
            "Điều 1. Phạm vi điều chỉnh\nLuật này quy định về thành lập, quản trị doanh nghiệp."
        ).encode("utf-8"),
        filename="ldn2020.md",
        doc_id="QH14_2020_59",
        source_url="https://vbpl.vn/TW/Pages/vbpq-toanvan.aspx?ItemID=143615",
        metadata_overrides={"issued_date": "2020-06-17", "effective_date": "2021-01-01"},
    )

    routes = {
        "https://vbpl.vn/robots.txt": httpx.Response(200, text="User-agent: *\nAllow: /\n"),
        "https://vbpl.vn/TW/Pages/vbpq-toanvan.aspx?ItemID=152000": httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=(
                "<html><body><div id='toanvancontent'>"
                "<p>LUẬT SỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA LUẬT DOANH NGHIỆP</p>"
                "<p>Điều 1. Sửa đổi một số điều về vốn điều lệ và cổ đông doanh nghiệp</p>"
                "<p>1. Quy định mới về triệu tập họp Đại hội đồng cổ đông.</p>"
                "<p>Điều 2. Hiệu lực thi hành</p>"
                "<p>Luật này có hiệu lực thi hành từ ngày 01/03/2022.</p>"
                "</div></body></html>"
            ),
        ),
        "https://vbpl.vn/TW/Pages/vbpq-thuoctinh.aspx?ItemID=152000": httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=(
                "<table>"
                "<tr><td>Số ký hiệu</td><td>03/2022/QH15</td></tr>"
                "<tr><td>Loại văn bản</td><td>Luật</td></tr>"
                "<tr><td>Cơ quan ban hành</td><td>Quốc hội</td></tr>"
                "<tr><td>Ngày ban hành</td><td>11/01/2022</td></tr>"
                "<tr><td>Ngày có hiệu lực</td><td>01/03/2022</td></tr>"
                "<tr><td>Tình trạng hiệu lực</td><td>Còn hiệu lực</td></tr>"
                "</table>"
            ),
        ),
        "https://vbpl.vn/TW/Pages/vbpq-luocdo.aspx?ItemID=152000": httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=(
                "<div><h4>Văn bản bị sửa đổi, bổ sung</h4>"
                "<a href='?ItemID=143615'>Luật Doanh nghiệp số 59/2020/QH14</a></div>"
            ),
        ),
    }

    transport = httpx.MockTransport(lambda req: routes[str(req.url)])
    connector = VBPLConnector(["152000"], min_delay_seconds=0.0, transport=transport)

    embed_calls: list[list[str]] = []
    indexer = IncrementalIndexer(
        repo,
        embed_fn=lambda texts: (embed_calls.append(list(texts)) or [[0.1, 0.2] for _ in texts]),
    )
    scheduler = LegalSyncScheduler(repo, pipeline, [connector], indexer=indexer)

    summaries = scheduler.run_sync_once()
    assert len(summaries) == 1
    s = summaries[0]
    assert s.status == "SUCCESS"
    assert s.inserted_count == 1
    assert s.embedded_chunks >= 2

    saved_doc = repo.get_document("QH15_2022_03")
    assert saved_doc is not None
    assert saved_doc.official_number == "03/2022/QH15"
    assert saved_doc.issued_date == "2022-01-11"
    assert saved_doc.effective_date == "2022-03-01"
    assert saved_doc.validity_status == ValidityStatus.EFFECTIVE.value

    rels = repo.get_document_relations("QH15_2022_03", direction="outgoing")
    assert any(r.target_doc_id == "QH14_2020_59" and r.relation_type == RelationType.AMENDS.value for r in rels)

    # Đồng bộ lại lần 2 không có thay đổi -> skipped_count = 1 và KHÔNG gọi lại embed_fn (0 duplicate embedding!)
    calls_before = len(embed_calls)
    s2 = scheduler.run_sync_once()[0]
    assert s2.skipped_count == 1
    assert s2.embedded_chunks == 0
    assert len(embed_calls) == calls_before


def test_antibot_and_robots_txt_halt_immediately_and_record_sync_job(tmp_path: Path) -> None:
    """Khi gặp trang CAPTCHA/Turnstile hoặc robots.txt cấm, connector dừng ngay lập tức và ghi vết vào sync_jobs."""
    repo, pipeline = _setup_platform(tmp_path)

    # 1. Cổng bật Cloudflare Turnstile CAPTCHA -> dừng ngay, status = BLOCKED_ANTIBOT
    cf_transport = httpx.MockTransport(
        lambda req: httpx.Response(200, text="User-agent: *\nAllow: /\n")
        if str(req.url).endswith("/robots.txt")
        else httpx.Response(
            403,
            headers={"content-type": "text/html"},
            text="<html><title>Just a moment...</title><div class='cf-turnstile'>Verify you are human</div></html>",
        )
    )
    cf_conn = CongBaoConnector(["https://congbao.chinhphu.vn/moi"], min_delay_seconds=0.0, transport=cf_transport)

    # 2. Cổng cấm trong robots.txt -> dừng ngay, status = DISALLOWED_ROBOTS
    robots_transport = httpx.MockTransport(
        lambda req: httpx.Response(200, text="User-agent: *\nDisallow: /TW/\n")
    )
    rb_conn = VBPLConnector(["999"], min_delay_seconds=0.0, transport=robots_transport)

    sched = LegalSyncScheduler(repo, pipeline, [cf_conn, rb_conn])
    results = sched.run_sync_once()
    assert [r.status for r in results] == ["BLOCKED_ANTIBOT", "DISALLOWED_ROBOTS"]

    jobs = repo.list_sync_jobs()
    recorded_statuses = {j.status for j in jobs}
    assert "BLOCKED_ANTIBOT" in recorded_statuses
    assert "DISALLOWED_ROBOTS" in recorded_statuses


def test_local_file_connector_and_background_scheduler_lifecycle(tmp_path: Path) -> None:
    """LocalFileConnector nạp văn bản chưa có hiệu lực (NOT_YET_EFFECTIVE) kèm sidecar meta.json; APScheduler bật/tắt an toàn."""
    repo, pipeline = _setup_platform(tmp_path)
    inbox = tmp_path / "inbox"
    inbox.mkdir()

    (inbox / "luat_viec_lam_2025.md").write_text(
        "QUỐC HỘI\nLuật số: 74/2025/QH15\nLUẬT VIỆC LÀM\n"
        "Điều 1. Phạm vi điều chỉnh\nLuật này quy định về chính sách hỗ trợ tạo việc làm và bảo hiểm thất nghiệp.",
        encoding="utf-8",
    )
    (inbox / "luat_viec_lam_2025.meta.json").write_text(
        '{"doc_id": "LVIECLAM2025", "issued_date": "2025-11-20", "effective_date": "2027-07-01", '
        '"source_url": "https://congbao.chinhphu.vn/luat-74-2025"}',
        encoding="utf-8",
    )

    local_conn = LocalFileConnector(inbox)
    sched = LegalSyncScheduler(repo, pipeline, [local_conn], interval_minutes=30)
    sched.start()
    assert sched.is_running is True
    summary = sched.run_sync_once()[0]
    sched.shutdown(wait=False)
    assert sched.is_running is False

    assert summary.status == "SUCCESS"
    assert summary.inserted_count == 1
    doc = repo.get_document("LVIECLAM2025")
    assert doc is not None
    assert doc.validity_status == ValidityStatus.NOT_YET_EFFECTIVE.value
