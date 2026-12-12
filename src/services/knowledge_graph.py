"""Dịch vụ Đồ thị Tri thức Pháp luật (`KnowledgeGraphService` — `TASK-011`).

Cung cấp:
1. Trích xuất và lưu trữ các cạnh quan hệ cấp Văn bản & Điều/Khoản vào `LegalRepository`.
2. Truy vấn đồ thị con đa bước (`get_document_subgraph`, `get_provision_neighborhood`) chống chu trình lặp.
3. Mở rộng và làm giàu ngữ cảnh truy xuất cho Graph-Enhanced RAG (`expand_rag_evidence`) theo mốc ngày `event_date`.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from src.domain.enums import DocumentGroup, RelationType, ValidityStatus
from src.nlp.relation_extractor import LegalRelationExtractor, RelationExtractionResult
from src.nlp.validity_engine import ValidityEngine
from src.storage.repositories import LegalRepository


@dataclass(frozen=True)
class GraphNode:
    """Một đỉnh trong Đồ thị Tri thức Pháp luật (Văn bản hoặc Điều/Khoản)."""

    id: str
    label: str
    node_kind: str  # "DOCUMENT" | "PROVISION"
    official_number: str = ""
    doc_group: str = "VBQPPL"
    validity_status: str = "EFFECTIVE"
    effective_date: str | None = None
    expiry_date: str | None = None
    is_center: bool = False


@dataclass(frozen=True)
class GraphEdge:
    """Một cạnh có hướng thể hiện quan hệ pháp lý giữa hai đỉnh."""

    source: str
    target: str
    relation_type: str
    effective_date: str | None = None
    description: str = ""


@dataclass(frozen=True)
class SubgraphResult:
    """Kết quả truy vấn đồ thị con phục vụ API `/api/v2/documents/{doc_id}/graph` và trực quan hóa UI."""

    center_id: str
    depth: int
    nodes: list[GraphNode] = field(default_factory=list)
    edges: list[GraphEdge] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "center_id": self.center_id,
            "depth": self.depth,
            "node_count": len(self.nodes),
            "edge_count": len(self.edges),
            "nodes": [asdict(n) for n in self.nodes],
            "edges": [asdict(e) for e in self.edges],
        }


class KnowledgeGraphService:
    """Điều phối Đồ thị Tri thức Pháp luật trên tầng lưu trữ quan hệ và động cơ hiệu lực."""

    def __init__(
        self,
        repository: LegalRepository,
        *,
        validity_engine: ValidityEngine | None = None,
        relation_extractor: LegalRelationExtractor | None = None,
    ) -> None:
        self.repository = repository
        self.validity_engine = validity_engine or ValidityEngine(repository)
        self._extractor = relation_extractor

    @property
    def extractor(self) -> LegalRelationExtractor:
        if self._extractor is None:
            aliases: dict[str, str] = {}
            for doc in self.repository.list_documents():
                aliases[doc.title] = doc.doc_id
                if doc.official_number:
                    aliases[doc.official_number] = doc.doc_id
            self._extractor = LegalRelationExtractor(aliases)
        return self._extractor

    def extract_and_persist(
        self,
        doc_id: str,
        text: str,
        *,
        effective_date: str | None = None,
    ) -> RelationExtractionResult:
        """Trích xuất các cạnh từ `text` và ghi vào bảng `document_relations` / `legal_provisions_relations`."""
        doc = self.repository.get_document(doc_id)
        eff = effective_date or (doc.effective_date if doc else None)
        extracted = self.extractor.extract(text, source_doc_id=doc_id, effective_date=eff)

        for drel in extracted.document_relations:
            if (
                self.repository.get_document(drel.source_doc_id) is not None
                and self.repository.get_document(drel.target_doc_id) is not None
            ):
                desc = "Bãi bỏ một phần" if (drel.relation_type is RelationType.REPEALS and drel.is_partial) else None
                self.repository.add_document_relation(
                    source_doc_id=drel.source_doc_id,
                    target_doc_id=drel.target_doc_id,
                    relation_type=drel.relation_type,
                    effective_date=drel.effective_date,
                    description=desc,
                    evidence_text=drel.evidence_text,
                    confidence=drel.confidence,
                )

        for prel in extracted.provision_relations:
            if (
                self.repository.get_unit(prel.source_unit_id) is not None
                and self.repository.get_unit(prel.target_unit_id) is not None
            ):
                self.repository.add_provision_relation(
                    source_unit_id=prel.source_unit_id,
                    target_unit_id=prel.target_unit_id,
                    relation_type=prel.relation_type,
                    effective_date=prel.effective_date,
                    evidence_text=prel.evidence_text,
                    confidence=prel.confidence,
                )
        return extracted

    def get_document_subgraph(
        self,
        center_doc_id: str,
        *,
        depth: int = 2,
        relation_types: Sequence[RelationType | str] | None = None,
    ) -> SubgraphResult:
        """Duyệt đồ thị theo chiều rộng (BFS) tối đa `depth` bước quanh `center_doc_id`, chống lặp chu trình."""
        max_depth = max(1, min(int(depth), 4))
        allowed = {RelationType(str(r)).value for r in relation_types} if relation_types else None

        visited_docs: dict[str, GraphNode] = {}
        seen_edges: dict[tuple[str, str, str], GraphEdge] = {}
        queue: deque[tuple[str, int]] = deque([(center_doc_id, 0)])

        while queue:
            cur_id, cur_d = queue.popleft()
            if cur_id in visited_docs:
                continue
            doc = self.repository.get_document(cur_id)
            if doc is None:
                continue
            visited_docs[cur_id] = GraphNode(
                id=doc.doc_id,
                label=doc.title,
                node_kind="DOCUMENT",
                official_number=doc.official_number,
                doc_group=doc.doc_group,
                validity_status=doc.validity_status,
                effective_date=doc.effective_date,
                expiry_date=doc.expiry_date,
                is_center=(cur_id == center_doc_id),
            )
            if cur_d >= max_depth:
                continue

            for rel in self.repository.get_document_relations(cur_id, direction="both"):
                if allowed is not None and rel.relation_type not in allowed:
                    continue
                ekey = (rel.source_doc_id, rel.target_doc_id, rel.relation_type)
                if ekey not in seen_edges:
                    seen_edges[ekey] = GraphEdge(
                        source=rel.source_doc_id,
                        target=rel.target_doc_id,
                        relation_type=rel.relation_type,
                        effective_date=rel.effective_date,
                        description=rel.description or rel.evidence_text or "",
                    )
                neighbor = rel.target_doc_id if rel.source_doc_id == cur_id else rel.source_doc_id
                if neighbor not in visited_docs:
                    queue.append((neighbor, cur_d + 1))

        return SubgraphResult(
            center_id=center_doc_id,
            depth=max_depth,
            nodes=list(visited_docs.values()),
            edges=list(seen_edges.values()),
        )

    def get_provision_neighborhood(self, unit_id: str) -> dict[str, Any]:
        """Lấy toàn bộ cạnh tác động vào hoặc dẫn chiếu đi từ một đơn vị Điều/Khoản."""
        unit = self.repository.get_unit(unit_id)
        if unit is None:
            return {"unit_id": unit_id, "exists": False, "incoming": [], "outgoing": []}
        incoming = self.repository.get_provision_relations(unit_id, direction="incoming")
        outgoing = self.repository.get_provision_relations(unit_id, direction="outgoing")
        return {
            "unit_id": unit_id,
            "exists": True,
            "doc_id": unit.doc_id,
            "number": unit.number,
            "title": unit.title,
            "incoming": [
                {
                    "source_unit_id": r.source_unit_id,
                    "relation_type": r.relation_type,
                    "effective_date": r.effective_date,
                    "evidence_text": r.evidence_text,
                }
                for r in incoming
            ],
            "outgoing": [
                {
                    "target_unit_id": r.target_unit_id,
                    "relation_type": r.relation_type,
                    "effective_date": r.effective_date,
                    "evidence_text": r.evidence_text,
                }
                for r in outgoing
            ],
        }

    def expand_rag_evidence(
        self,
        chunks: Sequence[dict[str, Any]],
        *,
        event_date: str | None = None,
        max_extra: int = 3,
    ) -> list[dict[str, Any]]:
        """Làm giàu danh sách bằng chứng truy xuất bằng Đồ thị Tri thức tại mốc thời gian `event_date`.

        - Loại bỏ điều khoản đã bị `REPEALS` / `SUSPENDS` có hiệu lực `<= event_date`.
        - Đính kèm thêm tối đa `max_extra` đoạn luật sửa đổi (`AMENDS`, `SUPPLEMENTS`) hoặc hướng dẫn (`GUIDES`)
          đang có hiệu lực tại `event_date`.
        - Gắn `normative_citations` quy chiếu về VBQPPL gốc + sửa đổi nếu chunk đến từ Văn bản hợp nhất (`VBHN`).
        """
        enriched: list[dict[str, Any]] = []
        extra_chunks: list[dict[str, Any]] = []
        seen_ids: set[str] = {c["chunk_id"] for c in chunks if "chunk_id" in c}
        ref_date, is_current = self.validity_engine._resolve_ref_date(event_date, None)

        for chunk in chunks:
            cid = chunk.get("chunk_id", "")
            doc_id = chunk.get("doc_id") or chunk.get("law_id") or (cid.split("_Dieu", 1)[0] if "_Dieu" in cid else "")
            item = dict(chunk)

            doc_obj = self.repository.get_document(doc_id) if doc_id else None
            if doc_obj is not None and doc_obj.doc_group == DocumentGroup.VAN_BAN_HOP_NHAT.value:
                cites = self.validity_engine.resolve_normative_citations(doc_id, event_date=ref_date)
                item["is_consolidated"] = True
                item["normative_citations"] = [c.citation_label or c.official_number for c in cites]

            # Kiểm tra các cạnh tác động trực tiếp lên điều khoản (cả mã Khoản lẫn mã Điều cha)
            candidate_unit_ids = [cid]
            if "_Khoan" in cid:
                candidate_unit_ids.append(cid.split("_Khoan", 1)[0])

            is_inactive_provision = False
            amendment_notes: list[str] = []
            for uid in candidate_unit_ids:
                for rel in self.repository.get_provision_relations(uid, direction="incoming"):
                    rel_active = (rel.effective_date is None) or (rel.effective_date <= ref_date)
                    if not rel_active:
                        continue
                    if rel.relation_type in {RelationType.REPEALS.value, RelationType.SUSPENDS.value}:
                        if is_current or (rel.effective_date and rel.effective_date <= ref_date):
                            is_inactive_provision = True
                            break
                    if rel.relation_type in {
                        RelationType.AMENDS.value,
                        RelationType.SUPPLEMENTS.value,
                        RelationType.GUIDES.value,
                    }:
                        src_unit = self.repository.get_unit(rel.source_unit_id)
                        if src_unit is not None:
                            src_doc = self.repository.get_document(src_unit.doc_id)
                            src_status = (
                                self.validity_engine.evaluate_document_validity(src_doc, event_date=ref_date).status
                                if src_doc is not None
                                else ValidityStatus.EFFECTIVE
                            )
                            if src_status in {ValidityStatus.EFFECTIVE, ValidityStatus.PARTIALLY_EFFECTIVE}:
                                amendment_notes.append(f"{rel.relation_type}:{rel.source_unit_id}")
                                if (
                                    len(extra_chunks) < max_extra
                                    and src_unit.unit_id not in seen_ids
                                    and src_unit.text
                                ):
                                    seen_ids.add(src_unit.unit_id)
                                    extra_chunks.append(
                                        {
                                            "chunk_id": src_unit.unit_id,
                                            "law_id": src_unit.doc_id,
                                            "doc_id": src_unit.doc_id,
                                            "document": src_doc.title if src_doc else src_unit.doc_id,
                                            "article": f"Điều {src_unit.number}",
                                            "article_title": src_unit.title,
                                            "clause": None,
                                            "effective_date": src_unit.effective_from or (src_doc.effective_date if src_doc else None),
                                            "expiry_date": src_unit.effective_to,
                                            "status": "Còn hiệu lực",
                                            "content": src_unit.text,
                                            "kg_relation": rel.relation_type,
                                            "kg_target": uid,
                                        }
                                    )
                if is_inactive_provision:
                    break

            if is_inactive_provision:
                continue
            if amendment_notes:
                item["kg_notes"] = amendment_notes
            enriched.append(item)

        return enriched + extra_chunks
