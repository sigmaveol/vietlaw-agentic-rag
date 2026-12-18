"""Định tuyến `/api/v2/*`: Hỏi đáp có cache, SSE Streaming, Tìm kiếm lai, Hồ sơ văn bản, Đồ thị, Phiên chat & Sync."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import asdict
import json
from pathlib import Path
import re
import time
from typing import Any

import openai
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from src.agent.run import compute_token_usage
from src.api.v2.schemas import (
    AdminSyncRequest,
    AskV2Request,
    GraphImportRequest,
    Neo4jSyncRequest,
    SessionCreateRequest,
    SessionPatchRequest,
)
from src.core.exceptions import InvalidLegalDateError
from src.data_platform.connectors import build_default_connectors
from src.data_platform.connectors.local_files import LocalFileConnector
from src.data_platform.discovery import DiscoveryManifestStore, LegalDiscoveryScreener
from src.data_platform.pipeline import LegalDataPipeline
from src.data_platform.scheduler import LegalSyncScheduler
from src.domain.enums import RelationType
from src.nlp.validity_engine import ValidityEngine
from src.retrieval.fts_index import PersistentFTS5BM25Index
from src.services.graph_io import (
    GraphLoadError,
    compute_graph_stats,
    graph_from_dict,
    graph_from_json,
    graph_to_export_dict,
)
from src.services.knowledge_graph import KnowledgeGraphService
from src.services.neo4j_store import Neo4jSyncError, get_neo4j_status, save_subgraph_to_neo4j
from src.storage.models import ChunkModel
from src.storage.repositories import validate_iso_date

_LAW_PREFIX_RE = re.compile(r"^(.+?)_(?:Dieu|fixed)", re.IGNORECASE)
LLM_OVERLOAD_DETAIL = (
    "Dịch vụ mô hình ngôn ngữ đang quá tải hoặc tạm thời không khả dụng. Vui lòng thử lại sau ít phút."
)


def _format_sse(event: str, data: dict[str, Any]) -> str:
    """Đóng gói một gói tin chuẩn giao thức Server-Sent Events (`event` + `data` JSON một dòng)."""
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"


def _doc_id_from_chunk_id(chunk_id: str) -> str:
    m = _LAW_PREFIX_RE.match(chunk_id or "")
    return m.group(1) if m else (chunk_id or "").split("_", 1)[0]


def _search_synced_fts_chunks(
    q: str,
    *,
    k: int,
    date: str | None,
    repo: Any | None,
    fts_path: Path = Path(".cache/fts5/synced_v2.fts5.db"),
) -> list[dict[str, Any]]:
    """Tìm kiếm trên chỉ mục FTS5 gia tăng của các văn bản mới đồng bộ từ các nguồn chính thống."""
    if repo is None or not fts_path.is_file():
        return []
    fts_idx = PersistentFTS5BM25Index.open_incremental(fts_path)
    try:
        hits = fts_idx.search(q, k=k, date=date)
    except Exception:
        return []
    finally:
        fts_idx.close()

    if not hits:
        return []
    hit_ids = [cid for cid, _ in hits]
    with repo.session() as session:
        rows = {
            row.chunk_id: row
            for row in session.scalars(select(ChunkModel).where(ChunkModel.chunk_id.in_(hit_ids))).all()
        }
    results: list[dict[str, Any]] = []
    for cid, score in hits:
        ch = rows.get(cid)
        if ch is None:
            continue
        doc = repo.get_document(ch.doc_id)
        results.append(
            {
                "chunk_id": ch.chunk_id,
                "law_id": ch.doc_id,
                "document": doc.title if doc is not None else ch.doc_id,
                "article": ch.article_label or "",
                "article_title": ch.article_title or "",
                "clause": ch.clause_label or "",
                "content": ch.content,
                "effective_date": ch.effective_date,
                "expiry_date": ch.expiry_date,
                "score": round(float(score), 4),
            }
        )
    return results


def _serialize_document(doc: Any, repo: Any | None = None, *, include_labels: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {
        "doc_id": doc.doc_id,
        "official_number": doc.official_number,
        "title": doc.title,
        "doc_group": doc.doc_group,
        "doc_type": doc.doc_type,
        "is_normative": bool(doc.is_normative),
        "authority_id": doc.authority_id,
        "signer_name": doc.signer_name,
        "issued_date": doc.issued_date,
        "effective_date": doc.effective_date,
        "expiry_date": doc.expiry_date,
        "validity_status": doc.validity_status,
        "pipeline_stage": doc.pipeline_stage,
        "primary_source_url": doc.primary_source_url,
        "collected_at": doc.collected_at,
        "updated_at": doc.updated_at,
        "content_sha256": doc.content_sha256,
    }
    if include_labels and repo is not None:
        out["domains"] = [
            {"domain_code": d.domain_code, "confidence": d.confidence, "is_primary": bool(d.is_primary)}
            for d in repo.get_document_domains(doc.doc_id)
        ]
        out["topics"] = [
            {"topic_code": t.topic_code, "confidence": t.confidence}
            for t in repo.get_document_topics(doc.doc_id)
        ]
    return out


def _enrich_citations_and_notices(
    citations: list[dict[str, Any]],
    repo: Any | None,
    *,
    event_date: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Bổ sung đầy đủ 4 mốc thời gian, nhóm văn bản, URL gốc và cảnh báo hiệu lực cho danh sách trích dẫn."""
    if not citations:
        return [], []
    if repo is None:
        return [dict(c) for c in citations], []

    engine = ValidityEngine(repo)
    kg = KnowledgeGraphService(repo)
    doc_cache: dict[str, Any] = {}
    enriched: list[dict[str, Any]] = []
    notices: list[dict[str, Any]] = []
    seen_notice_docs: set[str] = set()

    for raw in citations:
        item = dict(raw)
        cid = str(item.get("chunk_id") or "")
        doc_id = str(item.get("law_id") or _doc_id_from_chunk_id(cid))
        if doc_id not in doc_cache:
            doc_cache[doc_id] = repo.get_document(doc_id)
        doc = doc_cache[doc_id]

        if doc is not None:
            eval_res = engine.evaluate_document_validity(doc, event_date=event_date)
            amending_ids = [
                r.source_id
                for r in eval_res.affecting_relations
                if r.relation_type in {RelationType.AMENDS, RelationType.SUPPLEMENTS}
            ]
            replacing_id = next(
                (
                    r.source_id
                    for r in eval_res.affecting_relations
                    if r.relation_type in {RelationType.REPLACES, RelationType.REPEALS} and not r.is_partial
                ),
                None,
            )
            item.update(
                {
                    "doc_id": doc.doc_id,
                    "official_number": doc.official_number,
                    "doc_group": doc.doc_group,
                    "doc_type": doc.doc_type,
                    "is_normative": bool(doc.is_normative),
                    "issued_date": doc.issued_date,
                    "effective_date": doc.effective_date,
                    "expiry_date": doc.expiry_date,
                    "collected_at": doc.collected_at,
                    "updated_at": doc.updated_at,
                    "source_url": doc.primary_source_url,
                    "validity_status": eval_res.status.value,
                }
            )
            if not doc.is_normative:
                item["normative_citations"] = [
                    nc.to_dict() for nc in engine.resolve_normative_citations(doc.doc_id, event_date=event_date)
                ]

            if doc.doc_id not in seen_notice_docs and (
                eval_res.status.value != "EFFECTIVE" or not doc.is_normative or amending_ids
            ):
                seen_notice_docs.add(doc.doc_id)
                notices.append(
                    {
                        "doc_id": doc.doc_id,
                        "title": doc.title,
                        "status": eval_res.status.value,
                        "is_normative": bool(doc.is_normative),
                        "notice": eval_res.notice or engine.build_validity_notice(eval_res),
                        "amending_doc_ids": amending_ids,
                        "replacing_doc_id": replacing_id,
                    }
                )
        enriched.append(item)

    return enriched, notices


def _persist_qa_turns(
    repo: Any | None,
    session_id: str | None,
    *,
    question: str,
    event_date: str | None,
    answer: str,
    citations: list[dict[str, Any]],
    validity_notices: list[dict[str, Any]],
    trace: list[dict[str, Any]],
    latency_ms: float,
) -> None:
    if repo is None or not session_id:
        return
    if repo.get_session(session_id) is None:
        return
    repo.add_turn(session_id, "user", question, event_date=event_date)
    repo.add_turn(
        session_id,
        "assistant",
        answer,
        event_date=event_date,
        citations=citations,
        validity_notices=validity_notices,
        trace={"steps": trace},
        latency_ms=latency_ms,
    )


def _call_agent_run(agent: Any, question: str, config: str, date_policy: str, mode: str = "benchmark") -> dict[str, Any]:
    """Gọi `agent.run` an toàn cho cả `Agent` đầy đủ 3 tham số lẫn tác tử giả 2 tham số trong test."""
    try:
        return agent.run(question, config, date_policy, mode)
    except TypeError:
        pass
    try:
        return agent.run(question, config, date_policy)
    except TypeError:
        return agent.run(question, config)


def _call_agent_stream(agent: Any, question: str, config: str, date_policy: str, mode: str):
    """Gọi `agent.stream` truyền `mode`; tác tử giả trong test chưa nhận tham số này thì gọi bản 3 tham số."""
    try:
        return agent.stream(question, config, date_policy, mode)
    except TypeError:
        return agent.stream(question, config, date_policy)


def _cache_config(req: Any) -> str:
    """Khóa cache theo cấu hình và chế độ trả lời, khớp với `Agent` để hai chế độ không lẫn câu trả lời."""
    return req.config if req.mode == "benchmark" else f"{req.config}+{req.mode}"


def create_v2_router(
    *,
    get_agent: Callable[[], Any],
    get_repo: Callable[[], Any],
    get_cache: Callable[[], Any],
    semaphore: Any,
) -> APIRouter:
    """Khởi tạo bộ định tuyến `/api/v2/*` gắn kết chặt với Agent, LegalRepository và VersionedResponseCache."""
    router = APIRouter(prefix="/api/v2", tags=["v2"])

    @router.post("/ask")
    def ask_v2(req: AskV2Request) -> dict[str, Any]:
        """Hỏi đáp pháp luật v2: kiểm tra cache theo phiên bản kho, bổ sung 4 mốc ngày & lưu lịch sử phiên chat."""
        t0 = time.perf_counter()
        repo = get_repo()
        cache = get_cache() if req.use_cache else None

        if cache is not None:
            cached = cache.get(
                req.question,
                config=_cache_config(req),
                date_policy=req.date_policy,
                event_date=req.event_date,
                domain_filter=req.domain_filter,
            )
            if cached is not None:
                latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                out = {**cached, "cache_hit": True, "latency_ms": latency_ms}
                _persist_qa_turns(
                    repo,
                    req.session_id,
                    question=req.question,
                    event_date=req.event_date,
                    answer=out["answer"],
                    citations=out.get("citations", []),
                    validity_notices=out.get("validity_notices", []),
                    trace=out.get("trace", []),
                    latency_ms=latency_ms,
                )
                return out

        try:
            agent = get_agent()
            with semaphore:
                raw_out = _call_agent_run(agent, req.question, req.config, req.date_policy, req.mode)
        except openai.APIError as exc:
            raise HTTPException(status_code=503, detail=LLM_OVERLOAD_DETAIL) from exc

        enriched_citations, notices = _enrich_citations_and_notices(
            raw_out.get("citations", []),
            repo,
            event_date=req.event_date,
        )
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        response_payload = {
            **raw_out,
            "citations": enriched_citations,
            "validity_notices": notices,
            "cache_hit": False,
            "latency_ms": latency_ms,
            "token_usage": compute_token_usage(raw_out.get("trace")),
            "corpus_version": repo.get_corpus_version_hash() if repo is not None else "v1",
        }
        if cache is not None:
            cache.set(
                req.question,
                response_payload,
                config=_cache_config(req),
                date_policy=req.date_policy,
                event_date=req.event_date,
                domain_filter=req.domain_filter,
            )
        _persist_qa_turns(
            repo,
            req.session_id,
            question=req.question,
            event_date=req.event_date,
            answer=response_payload["answer"],
            citations=enriched_citations,
            validity_notices=notices,
            trace=response_payload.get("trace", []),
            latency_ms=latency_ms,
        )
        return response_payload

    @router.post("/ask/stream")
    def ask_stream_v2(req: AskV2Request) -> StreamingResponse:
        """Phát luồng câu trả lời theo thời gian thực qua giao thức Server-Sent Events (SSE)."""
        repo = get_repo()
        cache = get_cache() if req.use_cache else None
        agent = get_agent()

        def event_generator() -> Iterator[str]:
            t0 = time.perf_counter()
            if cache is not None:
                cached = cache.get(
                    req.question,
                    config=_cache_config(req),
                    date_policy=req.date_policy,
                    event_date=req.event_date,
                    domain_filter=req.domain_filter,
                )
                if cached is not None:
                    yield _format_sse("step", {"node": "cache", "status": "hit", "ms": 0})
                    ans = cached.get("answer", "")
                    for i in range(0, len(ans), 32):
                        yield _format_sse("token", {"delta": ans[i : i + 32]})
                    yield _format_sse("citations", {"citations": cached.get("citations", []), "validity_notices": cached.get("validity_notices", [])})
                    yield _format_sse(
                        "verification",
                        {"verified": True, "cache_hit": True, "regenerated": False, "removed": [], "final_answer": ans},
                    )
                    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    done_resp = {**cached, "cache_hit": True, "latency_ms": latency_ms}
                    _persist_qa_turns(
                        repo,
                        req.session_id,
                        question=req.question,
                        event_date=req.event_date,
                        answer=ans,
                        citations=done_resp.get("citations", []),
                        validity_notices=done_resp.get("validity_notices", []),
                        trace=done_resp.get("trace", []),
                        latency_ms=latency_ms,
                    )
                    yield _format_sse("done", {"cache_hit": True, "response": done_resp})
                    return

            try:
                with semaphore:
                    if hasattr(agent, "stream"):
                        for ev in _call_agent_stream(agent, req.question, req.config, req.date_policy, req.mode):
                            ev_type = ev.get("event", "step")
                            if ev_type == "citations":
                                enriched_c, notices = _enrich_citations_and_notices(
                                    ev.get("citations", []),
                                    repo,
                                    event_date=req.event_date,
                                )
                                yield _format_sse(
                                    "citations",
                                    {"citations": enriched_c, "validity_notices": notices},
                                )
                            elif ev_type == "done":
                                raw_resp = ev.get("response", {})
                                enriched_c, notices = _enrich_citations_and_notices(
                                    raw_resp.get("citations", []),
                                    repo,
                                    event_date=req.event_date,
                                )
                                latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                                full_resp = {
                                    **raw_resp,
                                    "citations": enriched_c,
                                    "validity_notices": notices,
                                    "cache_hit": bool(ev.get("cache_hit", False)),
                                    "latency_ms": latency_ms,
                                    "token_usage": raw_resp.get("token_usage")
                                    or compute_token_usage(raw_resp.get("trace")),
                                    "corpus_version": repo.get_corpus_version_hash() if repo is not None else "v1",
                                }
                                if cache is not None and not full_resp["cache_hit"]:
                                    cache.set(
                                        req.question,
                                        full_resp,
                                        config=_cache_config(req),
                                        date_policy=req.date_policy,
                                        event_date=req.event_date,
                                        domain_filter=req.domain_filter,
                                    )
                                _persist_qa_turns(
                                    repo,
                                    req.session_id,
                                    question=req.question,
                                    event_date=req.event_date,
                                    answer=full_resp.get("answer", ""),
                                    citations=enriched_c,
                                    validity_notices=notices,
                                    trace=full_resp.get("trace", []),
                                    latency_ms=latency_ms,
                                )
                                yield _format_sse("done", {"cache_hit": full_resp["cache_hit"], "response": full_resp})
                            else:
                                payload = {k: v for k, v in ev.items() if k != "event"}
                                yield _format_sse(ev_type, payload)
                    else:
                        # Fallback cho tác tử giả chỉ cài đặt `.run()`
                        raw_resp = _call_agent_run(agent, req.question, req.config, req.date_policy, req.mode)
                        for st in raw_resp.get("trace", []):
                            yield _format_sse("step", {"status": "done", **st})
                        ans = raw_resp.get("answer", "")
                        for i in range(0, len(ans), 32):
                            yield _format_sse("token", {"delta": ans[i : i + 32]})
                        enriched_c, notices = _enrich_citations_and_notices(
                            raw_resp.get("citations", []),
                            repo,
                            event_date=req.event_date,
                        )
                        yield _format_sse("citations", {"citations": enriched_c, "validity_notices": notices})
                        yield _format_sse(
                            "verification",
                            {"verified": True, "cache_hit": False, "regenerated": False, "removed": [], "final_answer": ans},
                        )
                        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                        full_resp = {
                            **raw_resp,
                            "citations": enriched_c,
                            "validity_notices": notices,
                            "cache_hit": False,
                            "latency_ms": latency_ms,
                        }
                        yield _format_sse("done", {"cache_hit": False, "response": full_resp})
            except openai.APIError:
                yield _format_sse("error", {"status_code": 503, "detail": LLM_OVERLOAD_DETAIL})

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.get("/search")
    def search_v2(
        q: str = Query(..., min_length=1, max_length=500),
        k: int = Query(default=10, ge=1, le=50),
        mode: str = Query(default="hybrid_rerank"),
        date: str | None = Query(default=None),
        domain: str | None = Query(default=None),
        doc_group: str | None = Query(default=None),
        validity_status: str | None = Query(default=None),
    ) -> dict[str, Any]:
        """Tìm kiếm điều khoản pháp luật kết hợp bộ lọc đa nhãn lĩnh vực, nhóm văn bản và ngày hiệu lực."""
        agent = get_agent()
        repo = get_repo()
        retriever = getattr(getattr(agent, "deps", None), "retriever", None)
        if retriever is None or not hasattr(retriever, "search"):
            raise HTTPException(status_code=503, detail="Bộ truy xuất chưa sẵn sàng.")

        try:
            fetch_k = min(50, k * 3) if (domain or doc_group or validity_status) else k
            raw_hits = list(retriever.search(q, k=fetch_k, date=date, mode=mode))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RuntimeError:
            raw_hits = list(retriever.search(q, k=fetch_k, date=date, mode="bm25"))

        seen_cids = {str(h.get("chunk_id") or "") for h in raw_hits}
        for synced_hit in _search_synced_fts_chunks(q, k=fetch_k, date=date, repo=repo):
            if synced_hit["chunk_id"] not in seen_cids:
                seen_cids.add(synced_hit["chunk_id"])
                raw_hits.append(synced_hit)

        allowed_docs: set[str] | None = None
        if repo is not None and (domain or doc_group or validity_status):
            matched_docs = repo.list_documents(
                domain=domain,
                doc_group=doc_group,
                validity_status=validity_status,
            )
            allowed_docs = {d.doc_id for d in matched_docs}

        results: list[dict[str, Any]] = []
        for hit in raw_hits:
            doc_id = str(hit.get("law_id") or _doc_id_from_chunk_id(hit.get("chunk_id", "")))
            if allowed_docs is not None and doc_id not in allowed_docs:
                continue
            enriched_list, _ = _enrich_citations_and_notices([hit], repo, event_date=date)
            results.append(enriched_list[0])
            if len(results) >= k:
                break

        return {"query": q, "count": len(results), "results": results}

    @router.get("/taxonomy")
    def get_taxonomy() -> dict[str, Any]:
        """Lấy toàn bộ danh mục 4 lĩnh vực, 47 chủ đề chuẩn và 16 cơ quan ban hành."""
        repo = get_repo()
        return {
            "domains": [
                {
                    "domain_code": d.domain_code,
                    "v1_code": d.v1_code,
                    "name_vi": d.name_vi,
                    "description_vi": d.description_vi,
                }
                for d in repo.list_domains()
            ],
            "topics": [
                {
                    "topic_code": t.topic_code,
                    "domain_code": t.domain_code,
                    "name_vi": t.name_vi,
                    "description_vi": t.description_vi,
                }
                for t in repo.list_topics()
            ],
            "authorities": [
                {
                    "authority_id": a.authority_id,
                    "name_vi": a.name_vi,
                    "short_code": a.short_code,
                    "level": a.level,
                    "can_issue_normative": bool(a.can_issue_normative),
                }
                for a in repo.list_authorities()
            ],
        }

    @router.get("/documents")
    def list_documents_v2(
        domain: str | None = None,
        topic: str | None = None,
        doc_group: str | None = None,
        doc_type: str | None = None,
        validity_status: str | None = None,
        effective_at: str | None = None,
        is_normative: bool | None = None,
    ) -> dict[str, Any]:
        """Tra cứu danh sách văn bản pháp luật theo bộ lọc đa nhãn và mốc thời gian hiệu lực."""
        repo = get_repo()
        try:
            docs = repo.list_documents(
                domain=domain,
                topic=topic,
                doc_group=doc_group,
                doc_type=doc_type,
                validity_status=validity_status,
                effective_at=effective_at,
                is_normative=is_normative,
            )
        except (InvalidLegalDateError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        items = [_serialize_document(d, repo, include_labels=True) for d in docs]
        return {"count": len(items), "documents": items}

    @router.get("/documents/{doc_id}")
    def get_document_detail(doc_id: str, as_of_date: str | None = None) -> dict[str, Any]:
        """Lấy hồ sơ chi tiết của một văn bản kèm nguồn gốc, phiên bản và kết quả xét hiệu lực."""
        repo = get_repo()
        doc = repo.get_document(doc_id)
        if doc is None:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy văn bản {doc_id!r}")
        engine = ValidityEngine(repo)
        eval_res = engine.evaluate_document_validity(doc, event_date=as_of_date)
        amending_ids = [
            r.source_id
            for r in eval_res.affecting_relations
            if r.relation_type in {RelationType.AMENDS, RelationType.SUPPLEMENTS}
        ]
        replacing_id = next(
            (
                r.source_id
                for r in eval_res.affecting_relations
                if r.relation_type in {RelationType.REPLACES, RelationType.REPEALS} and not r.is_partial
            ),
            None,
        )
        data = _serialize_document(doc, repo, include_labels=True)
        data["sources"] = [
            {
                "source_url": s.source_url,
                "source_portal": s.source_portal,
                "published_at": s.published_at,
                "collected_at": s.collected_at,
                "raw_sha256": s.raw_sha256,
            }
            for s in repo.get_document_sources(doc.doc_id)
        ]
        data["validity_evaluation"] = {
            "status": eval_res.status.value,
            "is_valid_at_date": eval_res.is_active,
            "notice": eval_res.notice or engine.build_validity_notice(eval_res),
            "amending_doc_ids": amending_ids,
            "replacing_doc_id": replacing_id,
        }
        return data

    @router.get("/documents/{doc_id}/units")
    def get_document_units(
        doc_id: str,
        level: str | None = None,
        parent_id: str | None = None,
        roots_only: bool = False,
    ) -> dict[str, Any]:
        """Duyệt cây cấu trúc đơn vị pháp lý (`Phần -> Chương -> Mục -> Điều -> Khoản -> Điểm`)."""
        repo = get_repo()
        doc = repo.get_document(doc_id)
        if doc is None:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy văn bản {doc_id!r}")
        kwargs: dict[str, Any] = {"level": level}
        if roots_only:
            kwargs["parent_id"] = None
        elif parent_id is not None:
            kwargs["parent_id"] = parent_id
        units = repo.get_document_units(doc.doc_id, **kwargs)
        return {
            "doc_id": doc.doc_id,
            "count": len(units),
            "units": [
                {
                    "unit_id": u.unit_id,
                    "parent_id": u.parent_id,
                    "level": u.level,
                    "number": u.number,
                    "title": u.title,
                    "text": u.text,
                    "order_index": u.order_index,
                    "effective_from": u.effective_from,
                    "effective_to": u.effective_to,
                    "validity_status": u.validity_status,
                    "amended_by_doc_id": u.amended_by_doc_id,
                }
                for u in units
            ],
        }

    @router.get("/documents/{doc_id}/versions")
    def get_document_versions(doc_id: str) -> dict[str, Any]:
        """Lấy lịch sử phiên bản và các mốc thay đổi chế độ pháp lý của một văn bản."""
        repo = get_repo()
        doc = repo.get_document(doc_id)
        if doc is None:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy văn bản {doc_id!r}")
        versions = repo.get_document_versions(doc.doc_id)
        return {
            "doc_id": doc.doc_id,
            "count": len(versions),
            "versions": [
                {
                    "version_id": v.version_id,
                    "version_label": v.version_label,
                    "valid_from": v.valid_from,
                    "valid_to": v.valid_to,
                    "validity_status": v.validity_status,
                    "legal_regime": v.legal_regime,
                    "amended_by_doc_id": v.amended_by_doc_id,
                    "text_sha256": v.text_sha256,
                }
                for v in versions
            ],
        }

    @router.get("/documents/{doc_id}/graph")
    def get_document_graph(
        doc_id: str,
        depth: int = Query(default=2, ge=1, le=4),
        as_of_date: str | None = None,
        include_hierarchy: bool = False,
        max_hierarchy_units: int = Query(default=20, ge=2, le=60),
    ) -> dict[str, Any]:
        """Trích xuất đồ thị tri thức quan hệ pháp lý xung quanh `doc_id` (hỗ trợ phân cấp & kiểm tra hiệu lực theo ngày)."""
        repo = get_repo()
        if repo.get_document(doc_id) is None:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy văn bản {doc_id!r}")
        try:
            clean_date = validate_iso_date(as_of_date, field_name="as_of_date")
        except InvalidLegalDateError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        kg = KnowledgeGraphService(repo)
        sub = kg.get_document_subgraph(
            doc_id,
            depth=depth,
            as_of_date=clean_date,
            include_hierarchy=include_hierarchy,
            max_hierarchy_units=max_hierarchy_units,
        )
        return {**sub.to_dict(), "stats": compute_graph_stats(sub)}

    @router.get("/graph/overview")
    def get_corpus_overview_graph(
        domain: str | None = None,
        doc_group: str | None = None,
        validity_status: str | None = None,
        as_of_date: str | None = None,
        only_effective_at_date: bool = False,
        include_domains: bool = True,
        include_hierarchy: bool = False,
        max_units_per_doc: int = Query(default=4, ge=1, le=20),
    ) -> dict[str, Any]:
        """Trả về Đồ thị Tri thức Tổng quan cho TOÀN BỘ văn bản pháp luật trong kho (`CORPUS_OVERVIEW`)."""
        repo = get_repo()
        try:
            clean_date = validate_iso_date(as_of_date, field_name="as_of_date")
            kg = KnowledgeGraphService(repo)
            sub = kg.get_corpus_overview_graph(
                domain=domain,
                doc_group=doc_group,
                validity_status=validity_status,
                as_of_date=clean_date,
                only_effective_at_date=only_effective_at_date,
                include_domains=include_domains,
                include_hierarchy=include_hierarchy,
                max_units_per_doc=max_units_per_doc,
            )
        except (InvalidLegalDateError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {**sub.to_dict(), "stats": compute_graph_stats(sub)}

    @router.get("/graph/export")
    def export_knowledge_graph_json(
        doc_id: str | None = None,
        depth: int = Query(default=2, ge=1, le=4),
        domain: str | None = None,
        doc_group: str | None = None,
        validity_status: str | None = None,
        as_of_date: str | None = None,
        include_domains: bool = True,
        include_hierarchy: bool = False,
    ) -> dict[str, Any]:
        """Xuất Đồ thị Tri thức (Tổng quan toàn kho hoặc theo `doc_id`) ra JSON chuẩn `GRAPH_JSON_VERSION = 1`."""
        repo = get_repo()
        try:
            clean_date = validate_iso_date(as_of_date, field_name="as_of_date")
        except InvalidLegalDateError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        kg = KnowledgeGraphService(repo)
        if doc_id:
            if repo.get_document(doc_id) is None:
                raise HTTPException(status_code=404, detail=f"Không tìm thấy văn bản {doc_id!r}")
            sub = kg.get_document_subgraph(
                doc_id,
                depth=depth,
                as_of_date=clean_date,
                include_hierarchy=include_hierarchy,
            )
        else:
            sub = kg.get_corpus_overview_graph(
                domain=domain,
                doc_group=doc_group,
                validity_status=validity_status,
                as_of_date=clean_date,
                include_domains=include_domains,
                include_hierarchy=include_hierarchy,
            )
        return graph_to_export_dict(
            sub,
            source_meta={"scope": "document" if doc_id else "corpus_overview", "domain": domain},
        )

    @router.post("/graph/import")
    def import_knowledge_graph_json(req: GraphImportRequest) -> dict[str, Any]:
        """Nhập và kiểm định tệp JSON Đồ thị Tri thức tải lên từ người dùng."""
        try:
            loaded = (
                graph_from_json(req.payload)
                if isinstance(req.payload, str)
                else graph_from_dict(req.payload)
            )
        except GraphLoadError as exc:
            raise HTTPException(status_code=422, detail=exc.message) from exc
        return {
            **loaded.graph.to_dict(),
            "source_meta": loaded.source_meta,
            "stats": compute_graph_stats(loaded.graph),
        }

    @router.get("/graph/neo4j/status")
    def check_neo4j_status() -> dict[str, Any]:
        """Kiểm tra trạng thái cấu hình Neo4j tùy chọn (không bao giờ làm lộ mật khẩu)."""
        return get_neo4j_status()

    @router.post("/graph/neo4j/sync")
    def sync_graph_to_neo4j_endpoint(req: Neo4jSyncRequest) -> dict[str, Any]:
        """Đồng bộ Đồ thị Tri thức đang chọn (Tổng quan toàn kho, theo văn bản hoặc JSON đã nhập) lên Neo4j."""
        repo = get_repo()
        try:
            clean_date = validate_iso_date(req.as_of_date, field_name="as_of_date")
        except InvalidLegalDateError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        if req.graph_payload is not None:
            try:
                target_graph = graph_from_dict(req.graph_payload).graph
            except GraphLoadError as exc:
                raise HTTPException(status_code=422, detail=exc.message) from exc
        else:
            kg = KnowledgeGraphService(repo)
            if req.doc_id:
                if repo.get_document(req.doc_id) is None:
                    raise HTTPException(status_code=404, detail=f"Không tìm thấy văn bản {req.doc_id!r}")
                target_graph = kg.get_document_subgraph(
                    req.doc_id,
                    depth=req.depth,
                    as_of_date=clean_date,
                    include_hierarchy=req.include_hierarchy,
                )
            else:
                target_graph = kg.get_corpus_overview_graph(
                    as_of_date=clean_date,
                    include_domains=req.include_domains,
                    include_hierarchy=req.include_hierarchy,
                )

        try:
            return save_subgraph_to_neo4j(target_graph)
        except Neo4jSyncError as exc:
            status_code = 400 if "chưa được cấu hình" in exc.message.lower() else 502
            raise HTTPException(status_code=status_code, detail=exc.message) from exc

    # =========================================================================
    # QUẢN LÝ PHIÊN HỘI THOẠI BỀN VỮNG (PERSISTENT CHAT SESSIONS)
    # =========================================================================

    @router.get("/sessions")
    def list_sessions(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
        repo = get_repo()
        rows = repo.list_sessions(limit=limit)
        return {
            "count": len(rows),
            "sessions": [
                {
                    "session_id": s.session_id,
                    "title": s.title,
                    "is_pinned": bool(s.is_pinned),
                    "domain_filter": s.domain_filter,
                    "event_date_default": s.event_date_default,
                    "created_at": s.created_at,
                    "updated_at": s.updated_at,
                }
                for s in rows
            ],
        }

    @router.post("/sessions", status_code=201)
    def create_session(req: SessionCreateRequest) -> dict[str, Any]:
        repo = get_repo()
        try:
            s = repo.create_session(
                req.title,
                domain_filter=req.domain_filter,
                event_date_default=req.event_date_default,
            )
        except (InvalidLegalDateError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "session_id": s.session_id,
            "title": s.title,
            "is_pinned": bool(s.is_pinned),
            "domain_filter": s.domain_filter,
            "event_date_default": s.event_date_default,
            "created_at": s.created_at,
            "updated_at": s.updated_at,
        }

    @router.get("/sessions/{session_id}")
    def get_session_detail(session_id: str) -> dict[str, Any]:
        repo = get_repo()
        s = repo.get_session(session_id)
        if s is None:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy phiên hội thoại {session_id!r}")
        turns = repo.list_turns(session_id)
        return {
            "session_id": s.session_id,
            "title": s.title,
            "is_pinned": bool(s.is_pinned),
            "domain_filter": s.domain_filter,
            "event_date_default": s.event_date_default,
            "created_at": s.created_at,
            "updated_at": s.updated_at,
            "turns": [
                {
                    "turn_id": t.turn_id,
                    "turn_index": t.turn_index,
                    "role": t.role,
                    "content": t.content,
                    "event_date": t.event_date,
                    "citations": t.citations_json,
                    "validity_notices": t.validity_notices_json,
                    "trace": t.trace_json,
                    "latency_ms": t.latency_ms,
                    "created_at": t.created_at,
                }
                for t in turns
            ],
        }

    @router.patch("/sessions/{session_id}")
    def patch_session(session_id: str, req: SessionPatchRequest) -> dict[str, Any]:
        repo = get_repo()
        if repo.get_session(session_id) is None:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy phiên hội thoại {session_id!r}")
        s = None
        if req.title is not None:
            s = repo.rename_session(session_id, req.title)
        if req.is_pinned is not None:
            s = repo.toggle_pin_session(session_id, pinned=req.is_pinned)
        if s is None:
            s = repo.get_session(session_id)
        return {
            "session_id": s.session_id,
            "title": s.title,
            "is_pinned": bool(s.is_pinned),
            "updated_at": s.updated_at,
        }

    @router.delete("/sessions/{session_id}")
    def delete_session(session_id: str) -> dict[str, Any]:
        repo = get_repo()
        deleted = repo.delete_session(session_id)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy phiên hội thoại {session_id!r}")
        return {"deleted": True, "session_id": session_id}

    # =========================================================================
    # ĐỒNG BỘ DỮ LIỆU GẦN THỜI GIAN THỰC & NHẬT KÝ KIỂM TOÁN (ADMIN SYNC)
    # =========================================================================

    @router.post("/admin/sync")
    def trigger_admin_sync(req: AdminSyncRequest) -> dict[str, Any]:
        repo = get_repo()
        pipeline = LegalDataPipeline(repo)
        fts_path = Path(".cache/fts5/synced_v2.fts5.db")
        if req.auto_discover:
            connectors = build_default_connectors(
                sources=req.sources,
                local_dir=req.local_dir or "data/sync_inbox",
                max_discover_per_source=req.max_discover,
            )
            store = DiscoveryManifestStore(req.discovery_dir)
            screener = LegalDiscoveryScreener(repo, max_accept_per_source=req.max_per_source)
            scheduler = LegalSyncScheduler(
                repo,
                pipeline,
                connectors,
                manifest_store=store,
                screener=screener,
                fts_db_path=fts_path,
                use_discovery=True,
            )
            summaries = [asdict(s) for s in scheduler.run_discovery_sync_once()]
            return {
                "mode": "auto_discover",
                "discovery_dir": str(store.base_dir),
                "synced_connectors": len(summaries),
                "corpus_version": repo.get_corpus_version_hash(),
                "summaries": summaries,
            }

        connectors = []
        if req.local_dir:
            target_dir = Path(req.local_dir)
            if not target_dir.exists():
                raise HTTPException(status_code=400, detail=f"Thư mục nguồn không tồn tại: {req.local_dir}")
            connectors.append(LocalFileConnector(target_dir))
        scheduler = LegalSyncScheduler(repo, pipeline, connectors, fts_db_path=fts_path)
        summaries = [asdict(s) for s in scheduler.run_sync_once()]
        return {
            "mode": "direct",
            "synced_connectors": len(summaries),
            "corpus_version": repo.get_corpus_version_hash(),
            "summaries": summaries,
        }

    @router.get("/admin/sync/discovery")
    def get_latest_discovery_report(discovery_dir: str = Query(default="data/discovery")) -> dict[str, Any]:
        """Đọc báo cáo tổng hợp danh sách `ItemID` đã khám phá và sàng lọc gần nhất từ `data/discovery/`."""
        summary_file = Path(discovery_dir) / "latest_discovery_summary.json"
        if not summary_file.is_file():
            return {"exists": False, "discovery_dir": discovery_dir, "summaries": []}
        return {"exists": True, **json.loads(summary_file.read_text(encoding="utf-8"))}

    @router.get("/admin/sync/jobs")
    def list_sync_jobs(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
        repo = get_repo()
        jobs = repo.list_sync_jobs(limit=limit)
        return {
            "corpus_version": repo.get_corpus_version_hash(),
            "count": len(jobs),
            "jobs": [
                {
                    "job_id": j.job_id,
                    "connector_name": j.connector_name,
                    "status": j.status,
                    "started_at": j.started_at,
                    "finished_at": j.finished_at,
                    "scanned_count": j.scanned_count,
                    "inserted_count": j.inserted_count,
                    "updated_count": j.updated_count,
                    "skipped_count": j.skipped_count,
                    "failed_count": j.failed_count,
                    "error_message": j.error_message,
                }
                for j in jobs
            ],
        }

    return router
