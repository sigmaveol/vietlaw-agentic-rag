"""Kiểm thử toàn diện nhóm REST & SSE API v2 (`/api/v2/*`) (`TASK-015`)."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from src.agent.nodes import Deps
from src.agent.run import Agent
from src.api.main import create_app
from src.domain.enums import DocumentGroup, DocumentType, LegalDomain, RelationType, UnitLevel, ValidityStatus
from src.generation.llm import LLM
from src.services.cache_service import VersionedResponseCache
from src.storage.repositories import LegalRepository, SourceRecord, VersionRecord
from tests.agent_fakes import LAWS
from tests.test_async_agent import ConcurrentFakeClient, ThreadSafeRetriever


def _parse_sse_stream(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        ev_name = "message"
        data_obj = {}
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_obj = json.loads(line.split(":", 1)[1].strip())
        events.append((ev_name, data_obj))
    return events


def _build_v2_test_stack(tmp_path: Path):
    repo = LegalRepository.from_url(f"sqlite:///{(tmp_path / 'v2.db').as_posix()}")
    repo.seed_reference_data()
    repo.upsert_document_bundle(
        doc_id="BLDS2015",
        official_number="91/2015/QH13",
        title="Bộ luật Dân sự 2015",
        doc_group=DocumentGroup.VBQPPL,
        doc_type=DocumentType.LAW,
        issued_date="2015-11-24",
        effective_date="2017-01-01",
        expiry_date=None,
        validity_status=ValidityStatus.PARTIALLY_EFFECTIVE,
        primary_source_url="https://vbpl.vn/TW/Pages/vbpq-toanvan.aspx?ItemID=95942",
        collected_at="2026-12-01T08:00:00+00:00",
        updated_at="2026-12-08T08:00:00+00:00",
        domains=[(LegalDomain.CIVIL_LAW.value, 1.0, True)],
        topics=[("CIVIL_GENERAL", 0.95)],
        sources=[
            SourceRecord(
                source_url="https://vbpl.vn/TW/Pages/vbpq-toanvan.aspx?ItemID=95942",
                source_portal="vbpl.vn",
                published_at="2015-11-24",
                collected_at="2026-12-01T08:00:00+00:00",
                raw_sha256="a" * 64,
            )
        ],
        version=VersionRecord(
            version_id="BLDS2015_v1",
            version_label="Bản gốc 2015",
            valid_from="2017-01-01",
            validity_status=ValidityStatus.PARTIALLY_EFFECTIVE,
        ),
        units=[
            {
                "unit_id": "BLDS2015_Dieu357",
                "level": UnitLevel.ARTICLE,
                "number": "357",
                "title": "Trách nhiệm do chậm thực hiện nghĩa vụ trả tiền",
                "text": "1. Trường hợp bên có nghĩa vụ chậm trả tiền thì phải trả lãi.",
            }
        ],
    )
    repo.upsert_document_bundle(
        doc_id="L_SUA_BLDS_2024",
        official_number="15/2024/QH15",
        title="Luật sửa đổi một số điều liên quan dân sự",
        issued_date="2024-06-01",
        effective_date="2024-09-01",
        validity_status=ValidityStatus.EFFECTIVE,
    )
    repo.add_document_relation("L_SUA_BLDS_2024", "BLDS2015", RelationType.AMENDS, effective_date="2024-09-01")

    cache = VersionedResponseCache(db_path=tmp_path / "api_cache.sqlite3", repo=repo)
    llm = LLM(ConcurrentFakeClient(delay_s=0.0), "fake-v2", tmp_path / "llm_cache")
    agent = Agent(Deps(llm=llm, retriever=ThreadSafeRetriever(), laws=LAWS, use_fast_router=True))
    app = create_app(lambda: agent, repo=repo, response_cache=cache)
    return app, repo, cache


def test_v2_sessions_sse_streaming_4_timestamps_and_cache_invalidation(tmp_path: Path) -> None:
    """Kiểm thử trọn luồng `/api/v2/sessions`, `/api/v2/ask/stream` SSE, 4 mốc thời gian và vô hiệu hóa cache khi sync."""
    app, repo, cache = _build_v2_test_stack(tmp_path)
    with TestClient(app) as client:
        # 1. Tạo phiên hội thoại bền vững, ghim và đổi tên
        created = client.post(
            "/api/v2/sessions",
            json={"title": "Tư vấn lãi chậm trả", "domain_filter": "CIVIL_LAW", "event_date_default": "2025-01-10"},
        )
        assert created.status_code == 201
        sid = created.json()["session_id"]

        patched = client.patch(f"/api/v2/sessions/{sid}", json={"title": "Hợp đồng vay chậm trả", "is_pinned": True})
        assert patched.status_code == 200 and patched.json()["is_pinned"] is True

        # 2. Gọi SSE streaming gắn với session_id
        with client.stream(
            "POST",
            "/api/v2/ask/stream",
            json={"question": "Chậm trả tiền hợp đồng vay xử lý thế nào?", "session_id": sid},
        ) as stream_resp:
            assert stream_resp.status_code == 200
            assert "text/event-stream" in stream_resp.headers["content-type"]
            raw_sse = "".join(stream_resp.iter_text())

        sse_events = _parse_sse_stream(raw_sse)
        names = [n for n, _ in sse_events]
        assert "step" in names and "token" in names and "citations" in names and "verification" in names
        assert names[-1] == "done"

        done_data = sse_events[-1][1]["response"]
        assert done_data["cache_hit"] is False
        cit = done_data["citations"][0]
        # Bắt buộc có đủ 4 nhóm mốc thời gian & nguồn gốc pháp lý
        assert cit["issued_date"] == "2015-11-24"
        assert cit["effective_date"] == "2017-01-01"
        assert "expiry_date" in cit
        assert cit["collected_at"] == "2026-12-01T08:00:00+00:00"
        assert cit["updated_at"] == "2026-12-08T08:00:00+00:00"
        assert cit["source_url"].startswith("https://vbpl.vn/")
        assert cit["doc_group"] == "VBQPPL"
        assert len(done_data["validity_notices"]) == 1

        # 3. Kiểm tra lịch sử lượt hỏi/đáp đã được lưu bền vững vào session trên CSDL
        sess_detail = client.get(f"/api/v2/sessions/{sid}")
        assert sess_detail.status_code == 200
        assert len(sess_detail.json()["turns"]) == 2
        assert sess_detail.json()["turns"][1]["citations"][0]["official_number"] == "91/2015/QH13"

        # 4. Gọi POST /api/v2/ask lặp lại câu hỏi -> trúng VersionedResponseCache
        cached_ask = client.post("/api/v2/ask", json={"question": "  chậm trả tiền hợp đồng vay xử lý thế nào? "})
        assert cached_ask.status_code == 200
        assert cached_ask.json()["cache_hit"] is True

        # 5. Đồng bộ 1 văn bản mới qua /api/v2/admin/sync -> xoay corpus_version_hash và làm miss cache cũ!
        inbox = tmp_path / "sync_inbox"
        inbox.mkdir()
        (inbox / "nd_moi.txt").write_text(
            "NGHỊ ĐỊNH\nSố: 99/2025/NĐ-CP\nBan hành ngày 10/01/2025\nCó hiệu lực từ ngày 01/03/2025\n"
            "Điều 1. Phạm vi điều chỉnh\n1. Hướng dẫn hợp đồng lao động và tiền lương.",
            encoding="utf-8",
        )
        sync_res = client.post("/api/v2/admin/sync", json={"local_dir": str(inbox)})
        assert sync_res.status_code == 200
        assert sync_res.json()["summaries"][0]["inserted_count"] == 1

        jobs_res = client.get("/api/v2/admin/sync/jobs")
        assert jobs_res.status_code == 200 and jobs_res.json()["count"] >= 1

        after_sync_ask = client.post("/api/v2/ask", json={"question": "Chậm trả tiền hợp đồng vay xử lý thế nào?"})
        assert after_sync_ask.status_code == 200
        assert after_sync_ask.json()["cache_hit"] is False

        assert client.delete(f"/api/v2/sessions/{sid}").status_code == 200
    cache.close()


def test_v2_taxonomy_documents_units_versions_graph_and_search(tmp_path: Path) -> None:
    """Kiểm thử đầy đủ nhóm tra cứu danh mục, hồ sơ văn bản, cây điều khoản, phiên bản, đồ thị & tìm kiếm."""
    app, _, cache = _build_v2_test_stack(tmp_path)
    with TestClient(app) as client:
        tax = client.get("/api/v2/taxonomy").json()
        assert len(tax["domains"]) == 4
        assert len(tax["topics"]) == 47
        assert len(tax["authorities"]) == 16

        docs = client.get("/api/v2/documents", params={"domain": "CIVIL_LAW"}).json()
        assert docs["count"] == 1 and docs["documents"][0]["doc_id"] == "BLDS2015"

        detail = client.get("/api/v2/documents/BLDS2015").json()
        assert detail["validity_evaluation"]["status"] == "PARTIALLY_EFFECTIVE"
        assert "L_SUA_BLDS_2024" in detail["validity_evaluation"]["amending_doc_ids"]

        units = client.get("/api/v2/documents/BLDS2015/units").json()
        assert units["count"] == 1 and units["units"][0]["unit_id"] == "BLDS2015_Dieu357"

        versions = client.get("/api/v2/documents/BLDS2015/versions").json()
        assert versions["count"] == 1 and versions["versions"][0]["version_id"] == "BLDS2015_v1"

        graph = client.get("/api/v2/documents/BLDS2015/graph", params={"depth": 2}).json()
        assert graph["node_count"] == 2 and graph["edge_count"] == 1

        search = client.get("/api/v2/search", params={"q": "chậm trả tiền", "domain": "CIVIL_LAW"}).json()
        assert search["count"] == 1
        assert search["results"][0]["official_number"] == "91/2015/QH13"
    cache.close()
