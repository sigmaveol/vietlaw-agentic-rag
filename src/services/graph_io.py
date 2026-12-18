"""Xuất / Nhập JSON có phiên bản và Thống kê Đồ thị Tri thức Pháp luật (`TASK-020`).

Tái sử dụng và tương thích hai chiều với định dạng `GRAPH_JSON_VERSION = 1` của
`mcikalmerdeka/graph-rag-knowledge-visualizer` (`version`, `nodes`, `relationships`, `source_meta`),
đồng thời bảo toàn trọn vẹn các trường đặc thù của pháp luật Việt Nam:
- Cấu trúc phân cấp (`DOCUMENT`, `PROVISION`, `DOMAIN`, `unit_level`, `parent_doc_id`).
- Nhóm văn bản & tính quy phạm (`VBQPPL` vs `VAN_BAN_HOP_NHAT`, `is_normative`).
- Kiểm tra hiệu lực theo thời gian (`validity_status`, `issued_date`, `effective_date`, `expiry_date`, `as_of_date`).
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
import json
from typing import Any

import networkx as nx

from src.core.exceptions import LegalPlatformError
from src.services.knowledge_graph import GraphEdge, GraphNode, SubgraphResult
from src.storage.repositories import utc_now_iso

GRAPH_JSON_VERSION = 1


class GraphLoadError(LegalPlatformError):
    """Ném ra khi tệp JSON đồ thị tải lên bị hỏng, sai phiên bản hoặc thiếu khóa bắt buộc."""

    default_code: str = "GRAPH_JSON_LOAD_ERROR"


@dataclass(frozen=True)
class LoadedLegalGraph:
    """Kết quả khôi phục đồ thị từ tệp JSON kèm siêu dữ liệu nguồn gốc."""

    graph: SubgraphResult
    source_meta: dict[str, Any]


def _coerce_subgraph(graph: SubgraphResult | dict[str, Any]) -> SubgraphResult:
    if isinstance(graph, SubgraphResult):
        return graph
    if not isinstance(graph, dict):
        raise GraphLoadError("Dữ liệu đồ thị phải là SubgraphResult hoặc dict.")
    raw_nodes = graph.get("nodes", [])
    raw_edges = graph.get("edges", [])
    nodes = [
        n
        if isinstance(n, GraphNode)
        else GraphNode(
            id=str(n["id"]),
            label=str(n.get("label") or n["id"]),
            node_kind=str(n.get("node_kind") or "DOCUMENT"),
            official_number=str(n.get("official_number") or ""),
            doc_group=str(n.get("doc_group") or "VBQPPL"),
            validity_status=str(n.get("validity_status") or "EFFECTIVE"),
            effective_date=n.get("effective_date"),
            expiry_date=n.get("expiry_date"),
            is_center=bool(n.get("is_center", False)),
            doc_type=str(n.get("doc_type") or "LAW"),
            is_normative=bool(n.get("is_normative", n.get("doc_group") != "VAN_BAN_HOP_NHAT")),
            issued_date=n.get("issued_date"),
            unit_level=n.get("unit_level"),
            parent_doc_id=n.get("parent_doc_id"),
            primary_domain=n.get("primary_domain"),
        )
        for n in raw_nodes
    ]
    edges = [
        e
        if isinstance(e, GraphEdge)
        else GraphEdge(
            source=str(e["source"]),
            target=str(e["target"]),
            relation_type=str(e.get("relation_type") or e.get("type") or "RELATED_TO"),
            effective_date=e.get("effective_date"),
            description=str(e.get("description") or ""),
        )
        for e in raw_edges
    ]
    return SubgraphResult(
        center_id=str(graph.get("center_id") or "CORPUS_OVERVIEW"),
        depth=int(graph.get("depth") or 1),
        nodes=nodes,
        edges=edges,
        as_of_date=graph.get("as_of_date"),
    )


def compute_graph_stats(graph: SubgraphResult | dict[str, Any]) -> dict[str, Any]:
    """Tính thống kê toàn diện trên đồ thị (số đỉnh theo loại, phân bố hiệu lực, phân bố quan hệ, thành phần liên thông)."""
    sub = _coerce_subgraph(graph)
    nx_g = nx.DiGraph()
    kind_counts: Counter[str] = Counter()
    validity_counts: Counter[str] = Counter()
    relation_counts: Counter[str] = Counter()

    for node in sub.nodes:
        nx_g.add_node(node.id)
        kind_counts[node.node_kind] += 1
        if node.node_kind == "DOCUMENT":
            validity_counts[node.validity_status] += 1

    for edge in sub.edges:
        nx_g.add_edge(edge.source, edge.target, relation_type=edge.relation_type)
        relation_counts[edge.relation_type] += 1

    components = nx.number_weakly_connected_components(nx_g) if nx_g.number_of_nodes() > 0 else 0
    return {
        "center_id": sub.center_id,
        "as_of_date": sub.as_of_date,
        "node_count": len(sub.nodes),
        "edge_count": len(sub.edges),
        "document_count": kind_counts.get("DOCUMENT", 0),
        "provision_count": kind_counts.get("PROVISION", 0),
        "domain_count": kind_counts.get("DOMAIN", 0),
        "connected_components": components,
        "validity_breakdown": dict(validity_counts),
        "relation_breakdown": dict(relation_counts),
    }


def graph_to_export_dict(
    graph: SubgraphResult | dict[str, Any],
    *,
    source_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Đóng gói đồ thị sang cấu trúc JSON chuẩn `GRAPH_JSON_VERSION = 1` (tương thích `graph-rag-knowledge-visualizer`)."""
    sub = _coerce_subgraph(graph)
    nodes_payload: list[dict[str, Any]] = []
    for n in sub.nodes:
        props = {
            k: v
            for k, v in asdict(n).items()
            if k != "id" and v is not None and v != ""
        }
        nodes_payload.append(
            {
                "id": n.id,
                "type": n.node_kind,
                "properties": props,
            }
        )

    relationships_payload: list[dict[str, Any]] = []
    for e in sub.edges:
        e_props: dict[str, Any] = {}
        if e.effective_date:
            e_props["effective_date"] = e.effective_date
        if e.description:
            e_props["description"] = e.description
        relationships_payload.append(
            {
                "source": e.source,
                "target": e.target,
                "type": e.relation_type,
                "properties": e_props,
            }
        )

    meta = {
        "generator": "vietlaw-agentic-rag-v2",
        "created_at": utc_now_iso(),
        "center_id": sub.center_id,
        "depth": sub.depth,
        "as_of_date": sub.as_of_date,
        **(source_meta or {}),
    }
    return {
        "version": GRAPH_JSON_VERSION,
        "created_at": meta["created_at"],
        "source_meta": meta,
        "stats": compute_graph_stats(sub),
        "nodes": nodes_payload,
        "relationships": relationships_payload,
    }


def graph_to_json(
    graph: SubgraphResult | dict[str, Any],
    *,
    source_meta: dict[str, Any] | None = None,
) -> str:
    """Tuần tự hóa đồ thị thành chuỗi JSON UTF-8 định dạng đẹp để tải xuống hoặc lưu trữ."""
    payload = graph_to_export_dict(graph, source_meta=source_meta)
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def graph_from_dict(payload: Any) -> LoadedLegalGraph:
    """Đọc và kiểm định đồ thị từ dict JSON (hỗ trợ cả chuẩn `relationships` v1 lẫn chuẩn `/api/v2` `edges`)."""
    if not isinstance(payload, dict):
        raise GraphLoadError("Tệp JSON đồ thị phải là một đối tượng JSON (object) ở cấp gốc.")

    version = payload.get("version", GRAPH_JSON_VERSION)
    if version != GRAPH_JSON_VERSION:
        raise GraphLoadError(
            f"Phiên bản JSON đồ thị không được hỗ trợ: {version!r} (chỉ hỗ trợ version={GRAPH_JSON_VERSION})."
        )

    raw_nodes = payload.get("nodes")
    if not isinstance(raw_nodes, list):
        raise GraphLoadError("Tệp JSON đồ thị thiếu danh sách 'nodes' hợp lệ.")

    raw_rels = payload.get("relationships")
    if raw_rels is None:
        raw_rels = payload.get("edges")
    if not isinstance(raw_rels, list):
        raise GraphLoadError("Tệp JSON đồ thị thiếu danh sách 'relationships' hoặc 'edges' hợp lệ.")

    nodes_by_id: dict[str, GraphNode] = {}
    for idx, item in enumerate(raw_nodes):
        if not isinstance(item, dict) or not str(item.get("id") or "").strip():
            raise GraphLoadError(f"Phần tử node thứ {idx} thiếu trường 'id' hợp lệ.")
        nid = str(item["id"]).strip()
        props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        merged = {**props, **{k: v for k, v in item.items() if k not in {"properties", "type"}}}
        node_kind = str(merged.get("node_kind") or item.get("type") or "DOCUMENT").upper()
        if node_kind not in {"DOCUMENT", "PROVISION", "DOMAIN"}:
            # Đồ thị nhập từ graph-rag-knowledge-visualizer có thể mang nhãn thực thể tự do (Organization, Law...)
            raw_entity_type = str(item.get("type") or "ENTITY")
            node_kind = "PROVISION" if "dieu" in nid.lower() or "clause" in raw_entity_type.lower() else "DOCUMENT"
            merged.setdefault("doc_type", raw_entity_type)

        doc_group = str(merged.get("doc_group") or "VBQPPL")
        is_norm = bool(merged.get("is_normative", doc_group not in {"VAN_BAN_HOP_NHAT", "HE_THONG_HOA_PHAP_DIEN"}))
        nodes_by_id[nid] = GraphNode(
            id=nid,
            label=str(merged.get("label") or merged.get("name") or nid),
            node_kind=node_kind,
            official_number=str(merged.get("official_number") or ""),
            doc_group=doc_group,
            validity_status=str(merged.get("validity_status") or "EFFECTIVE"),
            effective_date=merged.get("effective_date"),
            expiry_date=merged.get("expiry_date"),
            is_center=bool(merged.get("is_center", False)),
            doc_type=str(merged.get("doc_type") or "LAW"),
            is_normative=is_norm,
            issued_date=merged.get("issued_date"),
            unit_level=merged.get("unit_level"),
            parent_doc_id=merged.get("parent_doc_id"),
            primary_domain=merged.get("primary_domain"),
        )

    edges: list[GraphEdge] = []
    for idx, rel in enumerate(raw_rels):
        if not isinstance(rel, dict):
            raise GraphLoadError(f"Phần tử relationship thứ {idx} không phải object hợp lệ.")
        raw_src = rel.get("source")
        raw_tgt = rel.get("target")
        src_id = str(raw_src.get("id") if isinstance(raw_src, dict) else (raw_src or "")).strip()
        tgt_id = str(raw_tgt.get("id") if isinstance(raw_tgt, dict) else (raw_tgt or "")).strip()
        if not src_id or not tgt_id:
            raise GraphLoadError(f"Phần tử relationship thứ {idx} thiếu 'source' hoặc 'target'.")

        # Tự bổ sung đỉnh stub nếu tệp JSON từ bên ngoài tham chiếu đỉnh chưa khai báo tường minh trong nodes
        for ep_id, raw_ep in ((src_id, raw_src), (tgt_id, raw_tgt)):
            if ep_id not in nodes_by_id:
                ep_type = str(raw_ep.get("type") if isinstance(raw_ep, dict) else "DOCUMENT")
                nodes_by_id[ep_id] = GraphNode(id=ep_id, label=ep_id, node_kind="DOCUMENT", doc_type=ep_type)

        r_props = rel.get("properties") if isinstance(rel.get("properties"), dict) else {}
        rel_type = str(rel.get("relation_type") or rel.get("type") or "RELATED_TO").strip().upper()
        edges.append(
            GraphEdge(
                source=src_id,
                target=tgt_id,
                relation_type=rel_type,
                effective_date=rel.get("effective_date") or r_props.get("effective_date"),
                description=str(rel.get("description") or r_props.get("description") or ""),
            )
        )

    raw_meta = payload.get("source_meta") if isinstance(payload.get("source_meta"), dict) else {}
    center_id = str(payload.get("center_id") or raw_meta.get("center_id") or "IMPORTED_GRAPH")
    depth = int(payload.get("depth") or raw_meta.get("depth") or 1)
    as_of_date = payload.get("as_of_date") or raw_meta.get("as_of_date")

    subgraph = SubgraphResult(
        center_id=center_id,
        depth=depth,
        nodes=list(nodes_by_id.values()),
        edges=edges,
        as_of_date=as_of_date,
    )
    meta_out = {
        **raw_meta,
        "created_at": payload.get("created_at") or raw_meta.get("created_at"),
        "center_id": center_id,
    }
    return LoadedLegalGraph(graph=subgraph, source_meta=meta_out)


def graph_from_json(raw_text: str) -> LoadedLegalGraph:
    """Phân tích và xác thực đồ thị pháp luật từ chuỗi JSON."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise GraphLoadError("Nội dung tệp JSON đồ thị đang rỗng.")
    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise GraphLoadError(f"Cú pháp JSON không hợp lệ tại dòng {exc.lineno}: {exc.msg}") from exc
    return graph_from_dict(payload)
