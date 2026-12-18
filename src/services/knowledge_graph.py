"""Dịch vụ Đồ thị Tri thức Pháp luật (`KnowledgeGraphService` — `TASK-011`, mở rộng `TASK-020`).

Cung cấp:
1. Trích xuất và lưu trữ các cạnh quan hệ cấp Văn bản & Điều/Khoản vào `LegalRepository`.
2. **Đồ thị Tri thức Tổng quan Toàn kho (`get_corpus_overview_graph`)**: Hợp nhất toàn bộ văn bản trong CSDL,
   4 nút trụ cột Lĩnh vực (`DOMAIN`), các cạnh quan hệ liên văn bản, cấu trúc phân cấp tùy chọn và đánh giá động
   trạng thái hiệu lực theo thời điểm `as_of_date`.
3. Truy vấn đồ thị con đa bước (`get_document_subgraph`, `get_provision_neighborhood`) chống chu trình lặp,
   hỗ trợ mở rộng cấu trúc phân cấp (`Văn bản -> Phần/Chương/Mục -> Điều -> Khoản`) và lọc hiệu lực `as_of_date`.
4. Mở rộng và làm giàu ngữ cảnh truy xuất cho Graph-Enhanced RAG (`expand_rag_evidence`) theo mốc ngày `event_date`.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy import select

from src.domain.enums import DocumentGroup, LegalDomain, RelationType, ValidityStatus
from src.domain.taxonomy import DOMAIN_CATALOG
from src.nlp.relation_extractor import LegalRelationExtractor, RelationExtractionResult
from src.nlp.validity_engine import ValidityEngine
from src.storage.models import DocumentRelationModel, ProvisionRelationModel
from src.storage.repositories import LegalRepository


@dataclass(frozen=True)
class GraphNode:
    """Một đỉnh trong Đồ thị Tri thức Pháp luật (`DOCUMENT`, `PROVISION`, hoặc `DOMAIN`)."""

    id: str
    label: str
    node_kind: str  # "DOCUMENT" | "PROVISION" | "DOMAIN"
    official_number: str = ""
    doc_group: str = "VBQPPL"
    validity_status: str = "EFFECTIVE"
    effective_date: str | None = None
    expiry_date: str | None = None
    is_center: bool = False
    doc_type: str = "LAW"
    is_normative: bool = True
    issued_date: str | None = None
    unit_level: str | None = None
    parent_doc_id: str | None = None
    primary_domain: str | None = None


@dataclass(frozen=True)
class GraphEdge:
    """Một cạnh có hướng thể hiện quan hệ pháp lý, phân cấp (`HAS_UNIT`) hoặc phân loại (`BELONGS_TO_DOMAIN`)."""

    source: str
    target: str
    relation_type: str
    effective_date: str | None = None
    description: str = ""


@dataclass(frozen=True)
class SubgraphResult:
    """Kết quả truy vấn đồ thị tổng quan hoặc đồ thị con phục vụ API `/api/v2/*` và trực quan hóa PyVis/SVG."""

    center_id: str
    depth: int
    nodes: list[GraphNode] = field(default_factory=list)
    edges: list[GraphEdge] = field(default_factory=list)
    as_of_date: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "center_id": self.center_id,
            "depth": self.depth,
            "as_of_date": self.as_of_date,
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

    def _build_doc_node(
        self,
        doc: Any,
        *,
        is_center: bool = False,
        as_of_date: str | None = None,
        primary_domain: str | None = None,
    ) -> GraphNode:
        """Dựng `GraphNode` cho một văn bản kèm đánh giá hiệu lực động tại mốc `as_of_date` (nếu có)."""
        status_str = doc.validity_status
        if as_of_date:
            eval_res = self.validity_engine.evaluate_document_validity(doc, event_date=as_of_date)
            status_str = eval_res.status.value
        p_dom = primary_domain
        if p_dom is None:
            dom_rows = self.repository.get_document_domains(doc.doc_id)
            p_dom = next(
                (d.domain_code for d in dom_rows if d.is_primary),
                dom_rows[0].domain_code if dom_rows else None,
            )
        return GraphNode(
            id=doc.doc_id,
            label=doc.title,
            node_kind="DOCUMENT",
            official_number=doc.official_number or "",
            doc_group=doc.doc_group,
            validity_status=status_str,
            effective_date=doc.effective_date,
            expiry_date=doc.expiry_date,
            is_center=is_center,
            doc_type=doc.doc_type,
            is_normative=bool(doc.is_normative),
            issued_date=doc.issued_date,
            primary_domain=p_dom,
        )

    def _attach_hierarchy_and_provision_edges(
        self,
        doc_ids: Sequence[str],
        nodes_map: dict[str, GraphNode],
        edges_map: dict[tuple[str, str, str], GraphEdge],
        *,
        max_units_per_doc: int = 24,
        as_of_date: str | None = None,
    ) -> None:
        """Gắn thêm các đỉnh cấu trúc phân cấp (`Phần/Chương/Mục/Điều/Khoản`) và cạnh quan hệ cấp Điều/Khoản."""
        for doc_id in doc_ids:
            doc_node = nodes_map.get(doc_id)
            if doc_node is None:
                continue
            units = self.repository.get_document_units(doc_id)
            if not units:
                continue

            # Ưu tiên giữ các cấp khung (PART, CHAPTER, SECTION) và các ARTICLE đầu/có liên kết quan hệ
            structural = [u for u in units if u.level in {"PART", "CHAPTER", "SECTION"}]
            articles = [u for u in units if u.level == "ARTICLE"]
            selected_units = (structural[: max(4, max_units_per_doc // 2)] + articles)[:max_units_per_doc]
            selected_ids = {u.unit_id for u in selected_units}

            for u in selected_units:
                u_status = u.validity_status
                if as_of_date:
                    eff_from = u.effective_from or doc_node.effective_date
                    eff_to = u.effective_to or doc_node.expiry_date
                    if eff_from and as_of_date < eff_from:
                        u_status = ValidityStatus.NOT_YET_EFFECTIVE.value
                    elif eff_to and as_of_date >= eff_to:
                        u_status = ValidityStatus.EXPIRED.value
                    else:
                        u_status = doc_node.validity_status

                lbl_prefix = {
                    "PART": "Phần",
                    "CHAPTER": "Chương",
                    "SECTION": "Mục",
                    "SUBSECTION": "Tiểu mục",
                    "ARTICLE": "Điều",
                    "CLAUSE": "Khoản",
                    "POINT": "Điểm",
                }.get(u.level, u.level)
                u_label = f"{lbl_prefix} {u.number}" + (f": {u.title}" if u.title else "")
                nodes_map[u.unit_id] = GraphNode(
                    id=u.unit_id,
                    label=u_label,
                    node_kind="PROVISION",
                    official_number=doc_node.official_number,
                    doc_group=doc_node.doc_group,
                    validity_status=u_status,
                    effective_date=u.effective_from or doc_node.effective_date,
                    expiry_date=u.effective_to or doc_node.expiry_date,
                    is_center=False,
                    doc_type=doc_node.doc_type,
                    is_normative=doc_node.is_normative,
                    issued_date=doc_node.issued_date,
                    unit_level=u.level,
                    parent_doc_id=doc_id,
                    primary_domain=doc_node.primary_domain,
                )
                parent_target = u.parent_id if (u.parent_id and u.parent_id in selected_ids) else doc_id
                ekey = (parent_target, u.unit_id, "HAS_UNIT")
                edges_map[ekey] = GraphEdge(
                    source=parent_target,
                    target=u.unit_id,
                    relation_type="HAS_UNIT",
                    effective_date=u.effective_from or doc_node.effective_date,
                    description=f"Cấu trúc phân cấp ({lbl_prefix} {u.number})",
                )

            # Bổ sung các cạnh quan hệ cấp Điều/Khoản liên quan trực tiếp tới các đơn vị của văn bản
            with self.repository.session() as session:
                all_unit_ids = [u.unit_id for u in units[:250]]
                if all_unit_ids:
                    prels = list(
                        session.scalars(
                            select(ProvisionRelationModel)
                            .where(
                                (ProvisionRelationModel.source_unit_id.in_(all_unit_ids))
                                | (ProvisionRelationModel.target_unit_id.in_(all_unit_ids))
                            )
                            .limit(25)
                        ).all()
                    )
                else:
                    prels = []

            for pr in prels:
                for endpoint_uid in (pr.source_unit_id, pr.target_unit_id):
                    if endpoint_uid not in nodes_map:
                        eu = self.repository.get_unit(endpoint_uid)
                        if eu is None:
                            continue
                        edoc = self.repository.get_document(eu.doc_id)
                        if edoc is not None and edoc.doc_id not in nodes_map:
                            nodes_map[edoc.doc_id] = self._build_doc_node(edoc, as_of_date=as_of_date)
                        nodes_map[endpoint_uid] = GraphNode(
                            id=endpoint_uid,
                            label=f"Điều/Khoản {eu.number}" + (f": {eu.title}" if eu.title else ""),
                            node_kind="PROVISION",
                            official_number=edoc.official_number if edoc else "",
                            doc_group=edoc.doc_group if edoc else "VBQPPL",
                            validity_status=eu.validity_status,
                            effective_date=eu.effective_from or (edoc.effective_date if edoc else None),
                            expiry_date=eu.effective_to or (edoc.expiry_date if edoc else None),
                            is_normative=bool(edoc.is_normative) if edoc else True,
                            unit_level=eu.level,
                            parent_doc_id=eu.doc_id,
                        )
                        if eu.doc_id in nodes_map:
                            hkey = (eu.doc_id, endpoint_uid, "HAS_UNIT")
                            edges_map.setdefault(
                                hkey,
                                GraphEdge(
                                    source=eu.doc_id,
                                    target=endpoint_uid,
                                    relation_type="HAS_UNIT",
                                    description="Thuộc văn bản",
                                ),
                            )
                if pr.source_unit_id in nodes_map and pr.target_unit_id in nodes_map:
                    pkey = (pr.source_unit_id, pr.target_unit_id, pr.relation_type)
                    edges_map[pkey] = GraphEdge(
                        source=pr.source_unit_id,
                        target=pr.target_unit_id,
                        relation_type=pr.relation_type,
                        effective_date=pr.effective_date,
                        description=pr.evidence_text or "",
                    )

    def get_corpus_overview_graph(
        self,
        *,
        domain: str | None = None,
        doc_group: str | None = None,
        validity_status: str | None = None,
        as_of_date: str | None = None,
        only_effective_at_date: bool = False,
        include_domains: bool = True,
        include_hierarchy: bool = False,
        max_units_per_doc: int = 5,
    ) -> SubgraphResult:
        """Xây dựng Đồ thị Tri thức Tổng quan cho TOÀN BỘ văn bản pháp luật trong kho (`CORPUS_OVERVIEW`).

        Kết hợp:
        - Toàn bộ các đỉnh Văn bản (`DOCUMENT`) khớp bộ lọc, đánh giá động trạng thái hiệu lực theo `as_of_date`.
        - Toàn bộ các cạnh quan hệ pháp lý liên văn bản (`AMENDS`, `REPLACES`, `REPEALS`, `IMPLEMENTS`, `GUIDES`, `CONSOLIDATES`...).
        - 4 đỉnh trụ cột Lĩnh vực (`DOMAIN:CIVIL_LAW`, `DOMAIN:LABOR_LAW`, `DOMAIN:COMMERCIAL_LAW`, `DOMAIN:ENTERPRISE_LAW`)
          nối với các văn bản qua cạnh `BELONGS_TO_DOMAIN` khi `include_domains=True`, giúp hiển thị rõ cấu trúc cụm
          và các đạo luật đa lĩnh vực mà không có văn bản nào bị trôi rời rạc.
        - Tùy chọn mở rộng các nút cấu trúc phân cấp & cạnh cấp Điều/Khoản khi `include_hierarchy=True`.
        """
        eff_filter = as_of_date if (as_of_date and only_effective_at_date) else None
        docs = self.repository.list_documents(
            domain=domain or None,
            doc_group=doc_group or None,
            validity_status=validity_status if not as_of_date else None,
            effective_at=eff_filter,
        )

        nodes_map: dict[str, GraphNode] = {}
        edges_map: dict[tuple[str, str, str], GraphEdge] = {}
        doc_domains_cache: dict[str, list[Any]] = {}

        for doc in docs:
            dom_rows = self.repository.get_document_domains(doc.doc_id)
            doc_domains_cache[doc.doc_id] = dom_rows
            p_dom = next(
                (d.domain_code for d in dom_rows if d.is_primary),
                dom_rows[0].domain_code if dom_rows else None,
            )
            d_node = self._build_doc_node(doc, is_center=False, as_of_date=as_of_date, primary_domain=p_dom)
            if as_of_date and validity_status and d_node.validity_status != validity_status:
                continue
            nodes_map[doc.doc_id] = d_node

        # 1. Nạp toàn bộ các cạnh quan hệ liên văn bản trong kho
        with self.repository.session() as session:
            all_doc_rels = list(session.scalars(select(DocumentRelationModel)).all())

        for rel in all_doc_rels:
            # Nếu một đầu cạnh thuộc tập đang lọc, nạp thêm đầu bên kia để không đứt mạch quan hệ sửa đổi/thay thế
            if rel.source_doc_id not in nodes_map and rel.target_doc_id not in nodes_map:
                continue
            for endpoint_id in (rel.source_doc_id, rel.target_doc_id):
                if endpoint_id not in nodes_map:
                    other_doc = self.repository.get_document(endpoint_id)
                    if other_doc is not None:
                        nodes_map[endpoint_id] = self._build_doc_node(other_doc, as_of_date=as_of_date)
                        doc_domains_cache[endpoint_id] = self.repository.get_document_domains(endpoint_id)
            if rel.source_doc_id in nodes_map and rel.target_doc_id in nodes_map:
                ekey = (rel.source_doc_id, rel.target_doc_id, rel.relation_type)
                edges_map[ekey] = GraphEdge(
                    source=rel.source_doc_id,
                    target=rel.target_doc_id,
                    relation_type=rel.relation_type,
                    effective_date=rel.effective_date,
                    description=rel.description or rel.evidence_text or "",
                )

        # 2. Gắn 4 nút trụ cột Lĩnh vực pháp luật (`DOMAIN:*`) để gom cụm trực quan toàn bộ kho văn bản
        if include_domains:
            active_domain_codes: set[str] = set()
            for did in list(nodes_map.keys()):
                for drow in doc_domains_cache.get(did, ()):
                    if domain and drow.domain_code != domain:
                        continue
                    active_domain_codes.add(drow.domain_code)

            for dom_enum, spec in DOMAIN_CATALOG.items():
                if dom_enum.value not in active_domain_codes:
                    continue
                hub_id = f"DOMAIN:{dom_enum.value}"
                nodes_map[hub_id] = GraphNode(
                    id=hub_id,
                    label=spec.name_vi,
                    node_kind="DOMAIN",
                    official_number=dom_enum.value,
                    doc_group="DOMAIN_HUB",
                    validity_status="EFFECTIVE",
                    is_center=False,
                    doc_type="DOMAIN",
                    is_normative=True,
                    primary_domain=dom_enum.value,
                )

            for did, drows in doc_domains_cache.items():
                if did not in nodes_map:
                    continue
                for drow in drows:
                    hub_id = f"DOMAIN:{drow.domain_code}"
                    if hub_id in nodes_map:
                        ekey = (did, hub_id, "BELONGS_TO_DOMAIN")
                        edges_map[ekey] = GraphEdge(
                            source=did,
                            target=hub_id,
                            relation_type="BELONGS_TO_DOMAIN",
                            description=f"Thuộc lĩnh vực (độ tin cậy {drow.confidence:.2f})",
                        )

        # 3. Tùy chọn mở rộng cấu trúc phân cấp & các cạnh quan hệ cấp Điều/Khoản
        if include_hierarchy:
            target_doc_ids = [n.id for n in nodes_map.values() if n.node_kind == "DOCUMENT"]
            self._attach_hierarchy_and_provision_edges(
                target_doc_ids,
                nodes_map,
                edges_map,
                max_units_per_doc=max(2, int(max_units_per_doc)),
                as_of_date=as_of_date,
            )

        return SubgraphResult(
            center_id="CORPUS_OVERVIEW",
            depth=1,
            nodes=list(nodes_map.values()),
            edges=list(edges_map.values()),
            as_of_date=as_of_date,
        )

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
        as_of_date: str | None = None,
        include_hierarchy: bool = False,
        max_hierarchy_units: int = 24,
    ) -> SubgraphResult:
        """Duyệt đồ thị theo chiều rộng (BFS) tối đa `depth` bước quanh `center_doc_id`, hỗ trợ phân cấp & `as_of_date`."""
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
            visited_docs[cur_id] = self._build_doc_node(
                doc,
                is_center=(cur_id == center_doc_id),
                as_of_date=as_of_date,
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

        if include_hierarchy and center_doc_id in visited_docs:
            self._attach_hierarchy_and_provision_edges(
                [center_doc_id],
                visited_docs,
                seen_edges,
                max_units_per_doc=max(4, int(max_hierarchy_units)),
                as_of_date=as_of_date,
            )

        return SubgraphResult(
            center_id=center_doc_id,
            depth=max_depth,
            nodes=list(visited_docs.values()),
            edges=list(seen_edges.values()),
            as_of_date=as_of_date,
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
        """Làm giàu danh sách bằng chứng truy xuất bằng Đồ thị Tri thức tại mốc thời gian `event_date`."""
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
                item["normative_citations"] = [c.to_dict() for c in cites]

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
