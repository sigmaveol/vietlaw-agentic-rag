"""Kết nối và đồng bộ Đồ thị Tri thức Pháp luật sang Neo4j tùy chọn (`TASK-020`).

Tái sử dụng triết lý nạp lười (lazy optional persistence) từ `mcikalmerdeka/graph-rag-knowledge-visualizer`:
- Không bao giờ bắt buộc phải có Neo4j khi khởi động ứng dụng hoặc chạy kiểm thử.
- Dùng trực tiếp driver `neo4j` chính thức với các truy vấn Cypher `MERGE` lũy đẳng, bảo toàn trọn vẹn
  nhãn phân cấp (`:LegalDocument`, `:LegalProvision`, `:LegalDomain`) và siêu dữ liệu kiểm tra hiệu lực theo thời gian
  (`issued_date`, `effective_date`, `expiry_date`, `validity_status`, `is_normative`, `doc_group`).
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import os
import re
from typing import Any

from src.core.config import REDACTED_MASK, Settings, get_settings
from src.core.exceptions import LegalPlatformError
from src.services.graph_io import _coerce_subgraph
from src.services.knowledge_graph import SubgraphResult

_SAFE_CYPHER_LABEL_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,40}$")

_NODE_KIND_TO_LABEL: dict[str, str] = {
    "DOCUMENT": "LegalDocument",
    "PROVISION": "LegalProvision",
    "DOMAIN": "LegalDomain",
}


class Neo4jSyncError(LegalPlatformError):
    """Ném ra khi chưa cấu hình thông tin xác thực Neo4j hoặc kết nối/ghi dữ liệu Neo4j thất bại."""

    default_code: str = "NEO4J_SYNC_ERROR"


@dataclass(frozen=True)
class Neo4jConfig:
    """Thông tin kết nối tới Neo4j Aura hoặc máy chủ Neo4j cục bộ (tự động che mật khẩu khi in log)."""

    uri: str
    username: str
    password: str
    database: str = "neo4j"

    def __repr__(self) -> str:
        return (
            f"Neo4jConfig(uri={self.uri!r}, username={self.username!r}, "
            f"password={REDACTED_MASK!r}, database={self.database!r})"
        )


def is_neo4j_driver_installed() -> bool:
    """Kiểm tra gói `neo4j` đã được cài đặt trong môi trường Python hay chưa."""
    try:
        import neo4j  # noqa: F401

        return True
    except ImportError:
        return False


def get_neo4j_config(settings: Settings | None = None) -> Neo4jConfig | None:
    """Đọc cấu hình Neo4j từ biến môi trường hoặc `Settings`; trả về `None` nếu chưa khai báo đủ."""
    cfg = settings or get_settings()
    uri = (os.environ.get("NEO4J_URI") or cfg.neo4j_uri or "").strip()
    username = (os.environ.get("NEO4J_USERNAME") or cfg.neo4j_username or "").strip()
    password = (os.environ.get("NEO4J_PASSWORD") or cfg.neo4j_password or "").strip()
    database = (os.environ.get("NEO4J_DATABASE") or cfg.neo4j_database or "neo4j").strip() or "neo4j"

    if not (uri and username and password):
        return None
    return Neo4jConfig(uri=uri, username=username, password=password, database=database)


def is_neo4j_configured(settings: Settings | None = None) -> bool:
    """Trả về `True` khi người dùng đã cấu hình đủ `NEO4J_URI`, `NEO4J_USERNAME` và `NEO4J_PASSWORD`."""
    return get_neo4j_config(settings) is not None


def get_neo4j_status(settings: Settings | None = None) -> dict[str, Any]:
    """Trả về trạng thái cấu hình Neo4j an toàn (không bao giờ lộ mật khẩu) để hiển thị trên giao diện."""
    conf = get_neo4j_config(settings)
    return {
        "configured": conf is not None,
        "driver_installed": is_neo4j_driver_installed(),
        "uri": conf.uri if conf is not None else None,
        "database": conf.database if conf is not None else "neo4j",
    }


def _sanitize_rel_type(raw_rel: str) -> str:
    cleaned = re.sub(r"[^A-Z0-9_]+", "_", (raw_rel or "RELATED_TO").strip().upper()).strip("_")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"REL_{cleaned}" if cleaned else "RELATED_TO"
    cleaned = cleaned[:40]
    return cleaned if _SAFE_CYPHER_LABEL_RE.match(cleaned) else "RELATED_TO"


def save_subgraph_to_neo4j(
    graph: SubgraphResult | dict[str, Any],
    *,
    config: Neo4jConfig | None = None,
    driver_factory: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Đồng bộ lũy đẳng đồ thị pháp luật lên Neo4j bằng Cypher `MERGE` và luôn đóng driver an toàn.

    Args:
        graph: Đối tượng `SubgraphResult` hoặc dict đồ thị (tổng quan toàn kho hoặc chi tiết văn bản).
        config: Cấu hình kết nối Neo4j; mặc định đọc từ `get_neo4j_config()`.
        driver_factory: Hàm tạo driver tùy chọn (phục vụ kiểm thử đơn vị không cần mạng).

    Returns:
        Từ điển thống kê số lượng đỉnh và cạnh đã đồng bộ sang Neo4j.

    Raises:
        Neo4jSyncError: Nếu thiếu cấu hình `NEO4J_*`, chưa cài gói `neo4j` hoặc kết nối/truy vấn thất bại.
    """
    resolved_config = config or get_neo4j_config()
    if resolved_config is None:
        raise Neo4jSyncError(
            "Neo4j chưa được cấu hình. Vui lòng khai báo NEO4J_URI, NEO4J_USERNAME và NEO4J_PASSWORD trong tệp .env."
        )

    sub = _coerce_subgraph(graph)

    if driver_factory is None:
        try:
            from neo4j import GraphDatabase
        except ImportError as exc:
            raise Neo4jSyncError("Chưa cài đặt thư viện 'neo4j'. Chạy: pip install neo4j") from exc
        factory = GraphDatabase.driver
    else:
        factory = driver_factory

    nodes_by_label: dict[str, list[dict[str, Any]]] = {}
    for node in sub.nodes:
        neo_label = _NODE_KIND_TO_LABEL.get(node.node_kind, "LegalEntity")
        props = {
            "label": node.label,
            "node_kind": node.node_kind,
            "official_number": node.official_number,
            "doc_group": node.doc_group,
            "doc_type": node.doc_type,
            "is_normative": bool(node.is_normative),
            "validity_status": node.validity_status,
            "issued_date": node.issued_date or "",
            "effective_date": node.effective_date or "",
            "expiry_date": node.expiry_date or "",
            "unit_level": node.unit_level or "",
            "parent_doc_id": node.parent_doc_id or "",
            "primary_domain": node.primary_domain or "",
        }
        nodes_by_label.setdefault(neo_label, []).append({"id": node.id, "props": props})

    edges_by_type: dict[str, list[dict[str, Any]]] = {}
    for edge in sub.edges:
        rel_label = _sanitize_rel_type(edge.relation_type)
        e_props = {
            "relation_type": edge.relation_type,
            "effective_date": edge.effective_date or "",
            "description": edge.description or "",
        }
        edges_by_type.setdefault(rel_label, []).append(
            {"source": edge.source, "target": edge.target, "props": e_props}
        )

    driver = None
    try:
        driver = factory(resolved_config.uri, auth=(resolved_config.username, resolved_config.password))
        with driver.session(database=resolved_config.database) as session:
            for neo_label, batch in nodes_by_label.items():
                cypher_nodes = (
                    f"UNWIND $batch AS row "
                    f"MERGE (n:VietLawNode:{neo_label} {{id: row.id}}) "
                    f"SET n += row.props"
                )
                session.run(cypher_nodes, batch=batch)

            for rel_label, batch in edges_by_type.items():
                cypher_edges = (
                    f"UNWIND $batch AS row "
                    f"MATCH (s:VietLawNode {{id: row.source}}) "
                    f"MATCH (t:VietLawNode {{id: row.target}}) "
                    f"MERGE (s)-[r:{rel_label}]->(t) "
                    f"SET r += row.props"
                )
                session.run(cypher_edges, batch=batch)

        return {
            "synced": True,
            "database": resolved_config.database,
            "uri": resolved_config.uri,
            "nodes_synced": len(sub.nodes),
            "edges_synced": len(sub.edges),
        }
    except Neo4jSyncError:
        raise
    except Exception as exc:
        raise Neo4jSyncError(
            f"Không thể lưu đồ thị lên Neo4j ({type(exc).__name__}). Kiểm tra NEO4J_URI, tài khoản và kết nối mạng.",
            details={"uri": resolved_config.uri, "database": resolved_config.database},
        ) from exc
    finally:
        if driver is not None:
            try:
                driver.close()
            except Exception:
                pass
