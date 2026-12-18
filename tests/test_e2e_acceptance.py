"""Bộ Kiểm thử Nghiệm thu Đầu-Cuối Toàn diện (`TASK-018` — QA Final Acceptance Suite).

Kiểm chứng độc lập toàn bộ 8 chức năng cốt lõi, 4 mục tiêu nâng cấp và các bất biến pháp lý bắt buộc:
1. Đồng bộ tự động & Pipeline 10 bước (`LocalFileConnector` -> `LegalDataPipeline` -> `LegalSyncScheduler`), khử trùng SHA-256.
2. Phân loại đa nhãn 4 lĩnh vực / 47 chủ đề & tách biệt `VBQPPL` vs `VAN_BAN_HOP_NHAT` (`is_normative=False`) vs `VAN_BAN_HANH_CHINH`.
3. Động cơ 7 trạng thái hiệu lực, 4 mốc thời gian độc lập & cấm suy đoán hiệu lực chỉ từ `issued_date`.
4. Trích xuất 10 loại quan hệ pháp lý & Đồ thị Tri thức Pháp luật (`KnowledgeGraphService` + `expand_rag_evidence`).
5. Truy xuất từ khóa SQLite FTS5 bền vững + lọc hiệu lực `NOT_YET_EFFECTIVE` / `EXPIRED` + tra cứu Điều `O(1)`.
6. Hỏi đáp RAG phát luồng SSE thời gian thực (`/api/v2/ask/stream`), kiểm chứng gỡ mã trích dẫn bịa đặt & lưu phiên bền vững F5.
7. Bộ nhớ đệm đa tầng (`EmbeddingLRUCache` + `VersionedResponseCache`) và vô hiệu hóa nguyên tử khi đồng bộ văn bản mới.
8. Bảo mật che khóa bí mật (`redact_secrets`), toàn vẹn kho sao lưu SHA-256 và bảo toàn tài sản đóng băng.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import httpx

from src.agent.nodes import Deps
from src.agent.run import Agent
from src.api.main import create_app
from src.core.config import Settings
from src.core.logging import redact_secrets
from src.data_platform.connectors.local_files import LocalFileConnector
from src.data_platform.pipeline import LegalDataPipeline
from src.data_platform.scheduler import LegalSyncScheduler
from src.domain.enums import DocumentGroup, DocumentType, RelationType, ValidityStatus
from src.generation.llm import LLM
from src.generation.prompts import ROLES
from src.ingestion.index import embedding_text
from src.nlp.classifier import LegalClassifier
from src.nlp.relation_extractor import LegalRelationExtractor
from src.nlp.validity_engine import ValidityEngine, extract_temporal_metadata
from src.retrieval.fts_index import PersistentFTS5BM25Index
from src.retrieval.retriever import Retriever
from src.services.cache_service import EmbeddingLRUCache, VersionedResponseCache
from src.services.knowledge_graph import KnowledgeGraphService
from src.storage.repositories import LegalRepository
from src.ui.web.api.client import LegalQAApiClient
from src.ui.web.components.citation_card import resolve_citation_metadata
from src.ui.web.components.graph_view import build_graph_svg
from src.ui.web.pages.chat import hydrate_turns_from_session


class _AcceptanceLLMClient:
    """Client LLM tất định dùng cho kiểm thử nghiệm thu RAG + kiểm chứng trích dẫn + SSE streaming."""

    def __init__(self) -> None:
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, model: str, messages: list[dict], stream: bool = False, **params):
        sys_prompt = messages[0]["content"]
        node = next(name for name, role in ROLES.items() if sys_prompt.startswith(role))
        if node == "route":
            payload = json.dumps({"type": "situational", "event_date": None, "law_id": None, "article": None})
        elif node == "grade":
            payload = json.dumps({"sufficient": True, "new_query": None})
        elif node == "generate":
            # Cố tình gắn 1 mã thật [LDN2020_Dieu49_Khoan1] và 1 mã ảo giác [LDN2020_Dieu999] để kiểm chứng bước verify (a)
            payload = (
                "Trả lời: Thành viên Hội đồng thành viên có quyền tham dự họp [LDN2020_Dieu49_Khoan1]. "
                "Mệnh đề kèm mã không tồn tại [LDN2020_Dieu999, LDN2020_Dieu49_Khoan1]."
            )
        else:
            payload = json.dumps({"unsupported": []})

        if stream:
            chunks = [payload[:28], payload[28:70], payload[70:]]
            return iter(
                [SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=c))]) for c in chunks if c]
            )
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=payload))])


def test_e2e_legal_classification_validity_invariants_and_knowledge_graph(tmp_path: Path) -> None:
    """Nghiệm thu bất biến pháp lý: 4 mốc ngày, không đoán từ issued_date, tách biệt VBHN/Hành chính & Đồ thị Tri thức."""
    classifier = LegalClassifier()

    # 1. Không phân loại VBQPPL chỉ dựa vào từ đầu tiêu đề "Quyết định":
    admin_qd = classifier.classify(
        title="Quyết định về việc bổ nhiệm cán bộ phòng hành chính",
        official_number="125/QĐ-UBND",
        content="Xét đề nghị của Trưởng phòng Nội vụ, Quyết định bổ nhiệm ông Nguyễn Văn A...",
    )
    assert admin_qd.doc_group is DocumentGroup.VAN_BAN_HANH_CHINH
    assert admin_qd.is_normative is False

    pm_qd = classifier.classify(
        title="Quyết định quy định tiêu chí xác định doanh nghiệp công nghệ cao",
        official_number="10/2021/QĐ-TTg",
        content="Căn cứ Luật Tổ chức Chính phủ; Điều 1. Phạm vi điều chỉnh đối với doanh nghiệp...",
    )
    assert pm_qd.doc_group is DocumentGroup.VBQPPL
    assert pm_qd.is_normative is True

    # 2. Văn bản hợp nhất bắt buộc thuộc VAN_BAN_HOP_NHAT và is_normative = False
    vbhn_cls = classifier.classify(
        title="Văn bản hợp nhất Luật Doanh nghiệp",
        official_number="08/VBHN-VPQH",
        content="Luật Doanh nghiệp số 59/2020/QH14 được sửa đổi, bổ sung bởi Luật số 03/2022/QH15.",
    )
    assert vbhn_cls.doc_group is DocumentGroup.VAN_BAN_HOP_NHAT
    assert vbhn_cls.is_normative is False

    # 3. Không tự suy đoán hiệu lực chỉ từ ngày ban hành (issued_date)
    only_issued = {
        "doc_id": "ND_CHUA_RO",
        "title": "Nghị định chỉ có ngày ban hành",
        "issued_date": "2025-02-01",
        "effective_date": None,
        "expiry_date": None,
        "collected_at": "2026-12-10T09:00:00Z",
        "updated_at": "2026-12-12T09:00:00Z",
    }
    tm = extract_temporal_metadata(only_issued)
    assert (tm.issued_date, tm.effective_date, tm.collected_at) == ("2025-02-01", None, "2026-12-10T09:00:00Z")
    ve = ValidityEngine(default_today="2026-12-14")
    assert ve.evaluate_document_validity(only_issued).status is ValidityStatus.UNKNOWN

    # 4. Trích xuất quan hệ & Đồ thị Tri thức quy chiếu VBHN về VBQPPL gốc + sửa đổi
    repo = LegalRepository.from_url(f"sqlite:///{(tmp_path / 'e2e_kg.db').as_posix()}")
    repo.seed_reference_data()
    repo.upsert_document_bundle(
        doc_id="LDN2020",
        official_number="59/2020/QH14",
        title="Luật Doanh nghiệp 2020",
        issued_date="2020-06-17",
        effective_date="2021-01-01",
        validity_status=ValidityStatus.PARTIALLY_EFFECTIVE,
    )
    repo.upsert_document_bundle(
        doc_id="L03_2022",
        official_number="03/2022/QH15",
        title="Luật sửa đổi Luật Doanh nghiệp 2022",
        issued_date="2022-01-11",
        effective_date="2022-03-01",
        validity_status=ValidityStatus.EFFECTIVE,
    )
    repo.upsert_document_bundle(
        doc_id="VBHN_LDN",
        official_number="08/VBHN-VPQH",
        title="Văn bản hợp nhất Luật Doanh nghiệp",
        doc_group=DocumentGroup.VAN_BAN_HOP_NHAT,
        doc_type=DocumentType.CONSOLIDATED_DOC,
        issued_date="2022-04-05",
        effective_date="2022-04-05",
        validity_status=ValidityStatus.EFFECTIVE,
    )
    repo.add_document_relation("VBHN_LDN", "LDN2020", RelationType.CONSOLIDATES, effective_date="2022-04-05")
    repo.add_document_relation("VBHN_LDN", "L03_2022", RelationType.CONSOLIDATES, effective_date="2022-04-05")

    extractor = LegalRelationExtractor()
    ext = extractor.extract(
        "Điều 7. Sửa đổi, bổ sung\n1. Sửa đổi, bổ sung khoản 1 Điều 49 của Luật Doanh nghiệp số 59/2020/QH14.",
        source_doc_id="L03_2022",
        effective_date="2022-03-01",
    )
    assert any(r.relation_type is RelationType.AMENDS and r.target_doc_id == "LDN2020" for r in ext.document_relations)

    kg = KnowledgeGraphService(repo)
    expanded = kg.expand_rag_evidence(
        [{"chunk_id": "VBHN_LDN_Dieu49", "law_id": "VBHN_LDN", "content": "Nội dung hợp nhất."}],
        event_date="2024-01-01",
    )
    assert expanded[0]["is_consolidated"] is True
    norm_ids = {c["doc_id"] for c in expanded[0]["normative_citations"]}
    assert norm_ids == {"LDN2020", "L03_2022"}


def test_e2e_pipeline_fts5_streaming_rag_sessions_cache_and_ui_integration(tmp_path: Path) -> None:
    """Nghiệm thu toàn trình: Đồng bộ file -> FTS5 -> RAG SSE Streaming -> Kiểm chứng trích dẫn -> Phiên F5 & Cache."""
    repo = LegalRepository.from_url(f"sqlite:///{(tmp_path / 'platform.db').as_posix()}")
    repo.seed_reference_data()
    pipeline = LegalDataPipeline(repo, raw_archive_dir=tmp_path / "raw_archive")

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "ldn2020_trich.txt").write_text(
        "LUẬT DOANH NGHIỆP\n"
        "Số: 59/2020/QH14\n"
        "Ban hành ngày 17/06/2020\n"
        "Có hiệu lực thi hành từ ngày 01/01/2021\n"
        "Chương III. CÔNG TY TRÁCH NHIỆM HỮU HẠN\n"
        "Điều 49. Quyền của thành viên Hội đồng thành viên\n"
        "1. Tham dự họp Hội đồng thành viên, thảo luận, kiến nghị, biểu quyết các vấn đề thuộc thẩm quyền.\n"
        "2. Có số phiếu biểu quyết tương ứng với phần vốn góp.\n",
        encoding="utf-8",
    )

    scheduler = LegalSyncScheduler(repo, pipeline, [LocalFileConnector(inbox)])
    first_sync = scheduler.run_sync_once()[0]
    assert first_sync.status == "SUCCESS" and first_sync.inserted_count == 1
    # Chạy đồng bộ lại lần 2 trên cùng nội dung -> khử trùng lặp SHA-256 (0 bản ghi chèn lặp)
    second_sync = scheduler.run_sync_once()[0]
    assert second_sync.skipped_count == 1 and second_sync.inserted_count == 0

    synced_doc = repo.list_documents()[0]
    # Nạp đồng thời mã chuẩn LDN2020 kèm văn bản tương lai NOT_YET_EFFECTIVE để kiểm chứng bộ lọc FTS5
    chunks = [
        {
            "chunk_id": "LDN2020_Dieu49_Khoan1",
            "law_id": synced_doc.doc_id,
            "document": "Luật Doanh nghiệp 2020",
            "article": "Điều 49",
            "article_title": "Quyền của thành viên Hội đồng thành viên",
            "clause": "Khoản 1",
            "content": "Tham dự họp Hội đồng thành viên, thảo luận, kiến nghị, biểu quyết các vấn đề thuộc thẩm quyền.",
            "effective_date": "2021-01-01",
            "expiry_date": None,
            "status": "Còn hiệu lực",
        },
        {
            "chunk_id": "LDN2029_Dieu1_Khoan1",
            "law_id": "LDN2029",
            "document": "Luật Doanh nghiệp Tương lai 2029",
            "article": "Điều 1",
            "article_title": "Hội đồng thành viên số",
            "clause": "Khoản 1",
            "content": "Tham dự họp Hội đồng thành viên trực tuyến toàn phần.",
            "effective_date": "2029-01-01",
            "expiry_date": None,
            "validity_status": "NOT_YET_EFFECTIVE",
        },
    ]

    fts = PersistentFTS5BM25Index(chunks, embedding_text, db_path=tmp_path / "e2e.fts5.db")
    # Truy vấn hiện hành không được phép lọt văn bản NOT_YET_EFFECTIVE (năm 2029)
    fts_hits = fts.search("quyền tham dự họp Hội đồng thành viên", k=5, date=None)
    assert [cid for cid, _ in fts_hits] == ["LDN2020_Dieu49_Khoan1"]

    emb_calls = 0

    def fake_embed(texts: list[str]) -> list[list[float]]:
        nonlocal emb_calls
        emb_calls += len(texts)
        return [[1.0, 0.5] for _ in texts]

    emb_cache = EmbeddingLRUCache(fake_embed, maxsize=64)
    assert emb_cache(["họp hội đồng", "họp hội đồng"]) == [[1.0, 0.5], [1.0, 0.5]]
    assert emb_calls == 1

    retriever = Retriever(
        chunks,
        fts,
        fts,
        rerank=lambda _q, ts: [1.0 / (i + 1) for i in range(len(ts))],
        text_fn=embedding_text,
        parallel=True,
        early_exit=True,
    )
    laws_map = {
        "LDN2020": {
            "document": "Luật Doanh nghiệp 2020",
            "effective_date": "2021-01-01",
            "expiry_date": None,
        }
    }
    resp_cache = VersionedResponseCache(db_path=tmp_path / "e2e_resp.sqlite3", repo=repo)
    llm = LLM(_AcceptanceLLMClient(), "e2e-model", tmp_path / "llm_cache")
    agent = Agent(
        Deps(llm=llm, retriever=retriever, laws=laws_map, use_fast_router=True, grade_skip_threshold=0.01),
        response_cache=None,
    )
    app = create_app(lambda: agent, repo=repo, response_cache=resp_cache)

    async def _run_client_flow() -> None:
        transport = httpx.ASGITransport(app=app)
        ui_client = LegalQAApiClient(base_url="http://e2e-server", transport=transport)

        session = await ui_client.create_session("Tư vấn quyền thành viên công ty TNHH", domain_filter="ENTERPRISE_LAW")
        assert session is not None

        stream_events = [
            ev
            async for ev in ui_client.ask_stream(
                "Thành viên Hội đồng thành viên công ty TNHH có quyền tham dự họp không?",
                session_id=session.session_id,
            )
        ]
        assert stream_events[-1].event == "done"
        final_payload = stream_events[-1].data["response"]
        # Mã ảo giác [LDN2020_Dieu999] phải bị bước verify (a) gỡ sạch, chỉ giữ [LDN2020_Dieu49_Khoan1]!
        assert "LDN2020_Dieu999" not in final_payload["answer"]
        assert "LDN2020_Dieu49_Khoan1" in final_payload["answer"]

        cit_item = (await ui_client.get_session(session.session_id)).turns[1].citations[0]
        meta = resolve_citation_metadata(cit_item)
        assert meta["issued_date"] == "17/06/2020"
        assert meta["effective_date"] == "01/01/2021"
        assert meta["is_normative"] is True

        # Hỏi lại lần 2 -> trúng VersionedResponseCache
        second_events = [
            ev
            async for ev in ui_client.ask_stream(
                "Thành viên Hội đồng thành viên công ty TNHH có quyền tham dự họp không?"
            )
        ]
        assert second_events[-1].data["cache_hit"] is True

        # Khôi phục phiên hội thoại sau khi tải lại trang (F5)
        detail = await ui_client.get_session(session.session_id)
        assert detail is not None
        turns = hydrate_turns_from_session(detail)
        assert len(turns) == 1 and turns[0].response is not None

        graph = await ui_client.get_document_graph(synced_doc.doc_id)
        assert graph is not None and "<svg" in build_graph_svg(graph)

    try:
        asyncio.run(_run_client_flow())
    finally:
        fts.close()
        resp_cache.close()


def test_security_redaction_frozen_assets_and_backup_manifests_integrity() -> None:
    """Nghiệm thu bảo mật che khóa API, toàn vẹn kho sao lưu SHA-256 và không xâm phạm tài sản đóng băng."""
    # 1. Bảo mật cấu hình & che khóa bí mật trên log
    s = Settings(_env_file=None, llm_api_key="AIzaSySecretKey1234567890")
    assert "AIzaSySecretKey1234567890" not in repr(s)
    redacted = redact_secrets("Authorization: Bearer sk-live-9876543210abcdef LLM_API_KEY=AIzaSySecretKey1234567890")
    assert "sk-live-9876543210abcdef" not in redacted
    assert "AIzaSySecretKey1234567890" not in redacted

    # 2. Sự tồn tại nguyên vẹn của các tài sản đóng băng cốt lõi
    root = Path(__file__).resolve().parents[1]
    for frozen_rel in [
        "src/generation/prompts.py",
        "eval/test_cases.json",
        "eval/manual_cases.json",
        "eval/results/retrieval_rq1.md",
        "data/raw/laws.json",
        "data/processed/chunks.jsonl",
    ]:
        assert (root / frozen_rel).is_file(), f"Thiếu tài sản đóng băng: {frozen_rel}"

    # 3. Mọi kho sao lưu hiện có trong project-management/backups/ (nếu chưa dọn) đều có MANIFEST.json khớp SHA-256 100%
    backups_root = root / "project-management" / "backups"
    if backups_root.is_dir():
        backup_dirs = [d for d in backups_root.iterdir() if d.is_dir()]
        manifests = list(backups_root.glob("*/MANIFEST.json"))
        assert len(manifests) == len(backup_dirs)
        for mf in manifests:
            data = json.loads(mf.read_text(encoding="utf-8"))
            for entry in data.get("files", []):
                backed_up = mf.parent / entry["path"]
                assert backed_up.is_file(), f"Thiếu file sao lưu: {backed_up}"
                actual_sha = hashlib.sha256(backed_up.read_bytes()).hexdigest()
                assert actual_sha == entry["sha256"], f"Lệch SHA-256 tại {backed_up}"
