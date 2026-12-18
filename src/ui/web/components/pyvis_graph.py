"""Bộ dựng Đồ thị Tri thức Pháp luật tương tác bằng PyVis sinh HTML trong bộ nhớ (`TASK-020`).

Kế thừa kiến trúc `build_graph_html` in-memory + bố cục lực `forceAtlas2Based` từ
`mcikalmerdeka/graph-rag-knowledge-visualizer/graphrag/visualization.py` và chuyên biệt hóa cho
**VietLaw Agentic-RAG**:
- Hỗ trợ cả **Đồ thị Tri thức Tổng quan Toàn kho (`CORPUS_OVERVIEW`)** lẫn **Đồ thị Chi tiết Phân cấp**.
- Mã hóa trực quan ngữ nghĩa pháp lý:
  - `DOMAIN` (Trụ cột 4 lĩnh vực): hình thoi (`diamond`), màu định danh từng lĩnh vực.
  - `DOCUMENT` (Văn bản pháp luật): kích thước tỷ lệ theo bậc kết nối; màu theo **7 trạng thái hiệu lực**
    (`EFFECTIVE` xanh ngọc, `NOT_YET_EFFECTIVE` vàng hổ phách, `EXPIRED`/`REPEALED` đỏ, `PARTIALLY_EFFECTIVE` cam);
    viền nét đứt màu tím cho **Văn bản hợp nhất (`VAN_BAN_HOP_NHAT`, `is_normative=False`)**.
  - `PROVISION` (Phần/Chương/Mục/Điều/Khoản): đỉnh con phân cấp nối bằng cạnh nét đứt `HAS_UNIT`.
"""
from __future__ import annotations

from collections import Counter
import json
from typing import Any

from src.ui.web.api.schemas import DocumentGraphResponse, GraphEdgeItem, GraphNodeItem

_LIGHT = {
    "bgcolor": "#F8FAFC",
    "font_color": "#0F172A",
    "muted_edge": "#CBD5E1",
    "hierarchy_edge": "#94A3B8",
}

_DARK = {
    "bgcolor": "#0B1220",
    "font_color": "#E2E8F0",
    "muted_edge": "#334155",
    "hierarchy_edge": "#64748B",
}

THEME_CONFIGS: dict[str, dict[str, str]] = {"light": _LIGHT, "dark": _DARK}

DOMAIN_COLORS: dict[str, str] = {
    "CIVIL_LAW": "#1D4ED8",
    "LABOR_LAW": "#047857",
    "COMMERCIAL_LAW": "#B45309",
    "ENTERPRISE_LAW": "#6D28D9",
}

VALIDITY_STATUS_VI: dict[str, str] = {
    "EFFECTIVE": "Còn hiệu lực",
    "PARTIALLY_EFFECTIVE": "Hiệu lực một phần",
    "NOT_YET_EFFECTIVE": "Chưa có hiệu lực",
    "EXPIRED": "Hết hiệu lực",
    "REPEALED": "Đã bị bãi bỏ",
    "SUSPENDED": "Đang ngưng hiệu lực",
    "UNKNOWN": "Chưa xác định",
}

RELATION_VISUALS: dict[str, tuple[str, str, float, bool]] = {
    "AMENDS": ("Sửa đổi", "#D97706", 2.5, False),
    "SUPPLEMENTS": ("Bổ sung", "#0284C7", 2.2, False),
    "REPLACES": ("Thay thế", "#DC2626", 2.8, False),
    "REPEALS": ("Bãi bỏ", "#991B1B", 2.8, False),
    "SUSPENDS": ("Đình chỉ", "#EA580C", 2.2, True),
    "GUIDES": ("Hướng dẫn", "#059669", 2.1, False),
    "CONSOLIDATES": ("Hợp nhất", "#7C3AED", 2.1, True),
    "IMPLEMENTS": ("Quy định chi tiết", "#2563EB", 2.1, False),
    "REFERENCES": ("Dẫn chiếu", "#64748B", 1.5, True),
    "RELATED_TO": ("Liên quan", "#475569", 1.5, True),
    "HAS_UNIT": ("", "#94A3B8", 1.2, True),
    "BELONGS_TO_DOMAIN": ("", "#CBD5E1", 1.0, True),
}


def node_size(degree: int, *, node_kind: str = "DOCUMENT", is_center: bool = False) -> int:
    """Tính kích thước đỉnh theo bậc kết nối và phân cấp pháp lý (giới hạn ngưỡng dễ đọc)."""
    if node_kind == "DOMAIN":
        return min(26 + max(degree, 0), 38)
    if node_kind == "PROVISION":
        return min(9 + max(degree, 0) * 2, 16)
    base = 22 if is_center else 15
    return min(base + max(degree, 0) * 2, 36)


def _short_node_label(node: GraphNodeItem) -> str:
    if node.node_kind == "DOMAIN":
        return node.label
    if node.node_kind == "PROVISION":
        lbl = node.label or node.id
        return lbl if len(lbl) <= 26 else lbl[:25] + "…"
    title = node.label or node.id
    short_t = title if len(title) <= 28 else title[:27] + "…"
    if node.id.startswith("PHAPDIEN_") or node.doc_group == "HE_THONG_HOA_PHAP_DIEN":
        return f"Pháp điển:\n{short_t}"
    code = node.official_number or node.id
    if code and code != title and code not in short_t:
        return f"{code}\n{short_t}"
    return short_t


def _node_tooltip(node: GraphNodeItem, degree: int) -> str:
    if node.node_kind == "DOMAIN":
        return (
            f"Trụ cột lĩnh vực: {node.label}\n"
            f"Mã lĩnh vực: {node.official_number or node.id}\n"
            f"Số văn bản kết nối: {degree}"
        )
    kind_vi = "Đơn vị điều khoản (Phân cấp)" if node.node_kind == "PROVISION" else "Văn bản pháp luật"
    group_vi = (
        "Văn bản hợp nhất (Tài liệu tham chiếu - không phải VBQPPL độc lập)"
        if (not node.is_normative or node.doc_group == "VAN_BAN_HOP_NHAT")
        else f"{node.doc_group} ({node.doc_type})"
    )
    status_vi = VALIDITY_STATUS_VI.get(node.validity_status, node.validity_status)
    lines = [
        f"{node.label}",
        f"Mã: {node.id}" + (f" | Số hiệu: {node.official_number}" if node.official_number else ""),
        f"Phân loại: {kind_vi} · {group_vi}",
        f"Hiệu lực: {status_vi}",
        f"Ban hành: {node.issued_date or '—'} | Có hiệu lực: {node.effective_date or '—'} | Hết hiệu lực: {node.expiry_date or 'Đang mở'}",
        f"Số cạnh liên kết: {degree}",
    ]
    if node.parent_doc_id:
        lines.append(f"Thuộc văn bản: {node.parent_doc_id} (Cấp: {node.unit_level or 'ARTICLE'})")
    return "\n".join(lines)


def _node_visual_style(node: GraphNodeItem, theme: str) -> tuple[str, dict[str, Any], int, bool]:
    """Trả về `(shape, color_dict, border_width, dashed_border)` theo loại đỉnh và trạng thái hiệu lực."""
    dark = theme == "dark"
    if node.node_kind == "DOMAIN":
        dom_key = (node.official_number or node.primary_domain or "").upper()
        bg = DOMAIN_COLORS.get(dom_key, "#1E40AF")
        return (
            "diamond",
            {"background": bg, "border": "#FFFFFF" if dark else "#1E293B", "highlight": {"background": bg, "border": "#F59E0B"}},
            2,
            False,
        )

    if node.node_kind == "PROVISION":
        is_struct = (node.unit_level or "") in {"PART", "CHAPTER", "SECTION"}
        shape = "triangle" if is_struct else "dot"
        if node.validity_status in {"EXPIRED", "REPEALED"}:
            bg, border = ("#FB7185", "#881337") if dark else ("#FCA5A5", "#DC2626")
        elif node.validity_status == "NOT_YET_EFFECTIVE":
            bg, border = ("#FDE047", "#854D0E") if dark else ("#FDE68A", "#D97706")
        else:
            bg, border = ("#38BDF8", "#0284C7") if dark else ("#BAE6FD", "#0284C7")
        return (
            shape,
            {"background": bg, "border": border, "highlight": {"background": bg, "border": "#1D4ED8"}},
            1,
            False,
        )

    # Đỉnh DOCUMENT: ưu tiên nhận diện Văn bản hợp nhất (viền tím nét đứt) và 7 trạng thái hiệu lực
    is_vbhn = (not node.is_normative) or node.doc_group == "VAN_BAN_HOP_NHAT"
    if is_vbhn:
        bg, border = ("#A78BFA", "#DDD6FE") if dark else ("#EDE9FE", "#7C3AED")
        return (
            "dot",
            {"background": bg, "border": border, "highlight": {"background": "#C4B5FD", "border": "#5B21B6"}},
            3 if node.is_center else 2,
            True,
        )

    if node.validity_status in {"EXPIRED", "REPEALED"}:
        bg, border = ("#FB7185", "#FECDD3") if dark else ("#FEE2E2", "#DC2626")
        dashed = False
    elif node.validity_status == "NOT_YET_EFFECTIVE":
        bg, border = ("#FACC15", "#FEF08A") if dark else ("#FEF3C7", "#D97706")
        dashed = True
    elif node.validity_status == "PARTIALLY_EFFECTIVE":
        bg, border = ("#FBBF24", "#FDE68A") if dark else ("#FFEDD5", "#EA580C")
        dashed = False
    elif node.is_center:
        bg, border = ("#60A5FA", "#DBEAFE") if dark else ("#DBEAFE", "#1D4ED8")
        dashed = False
    else:
        bg, border = ("#34D399", "#A7F3D0") if dark else ("#D1FAE5", "#059669")
        dashed = False

    return (
        "dot",
        {"background": bg, "border": border, "highlight": {"background": bg, "border": "#1E3A8A"}},
        3 if node.is_center else 2,
        dashed,
    )


def build_pyvis_html(
    graph: DocumentGraphResponse | dict[str, Any],
    *,
    theme: str = "light",
    height: int = 560,
) -> str:
    """Sinh tài liệu HTML đồ thị tương tác PyVis hoàn chỉnh ngay trong bộ nhớ (không tạo file tạm trên đĩa)."""
    parsed = graph if isinstance(graph, DocumentGraphResponse) else DocumentGraphResponse.model_validate(graph)
    t_cfg = THEME_CONFIGS.get(theme, _LIGHT)

    if not parsed.nodes:
        return (
            f"<!DOCTYPE html><html><body style='margin:0;background:{t_cfg['bgcolor']};"
            f"color:{t_cfg['font_color']};font-family:sans-serif;display:flex;align-items:center;"
            f"justify-content:center;height:{height}px;font-size:14px;'>"
            "Chưa có đỉnh hoặc cạnh quan hệ pháp lý nào khớp bộ lọc hiện tại."
            "</body></html>"
        )

    from pyvis.network import Network

    degrees: Counter[str] = Counter()
    legal_degrees: Counter[str] = Counter()
    for edge in parsed.edges:
        degrees[edge.source] += 1
        degrees[edge.target] += 1
        if edge.relation_type != "BELONGS_TO_DOMAIN":
            legal_degrees[edge.source] += 1
            legal_degrees[edge.target] += 1

    network = Network(
        height=f"{height}px",
        width="100%",
        directed=True,
        notebook=False,
        bgcolor=t_cfg["bgcolor"],
        font_color=t_cfg["font_color"],
        cdn_resources="remote",
    )

    is_large = len(parsed.nodes) > 30
    network.set_options(
        json.dumps(
            {
                "physics": {
                    "forceAtlas2Based": {
                        "gravitationalConstant": -110 if is_large else -90,
                        "centralGravity": 0.012,
                        "springLength": 165 if is_large else 180,
                        "springConstant": 0.07,
                        "avoidOverlap": 0.65,
                    },
                    "minVelocity": 0.75,
                    "solver": "forceAtlas2Based",
                    "stabilization": {"enabled": True, "iterations": 160},
                },
                "edges": {
                    "smooth": {"type": "dynamic"},
                    "arrows": {"to": {"enabled": True, "scaleFactor": 0.65}},
                    "font": {"size": 10, "align": "middle", "strokeWidth": 2, "strokeColor": t_cfg["bgcolor"]},
                },
                "nodes": {
                    "font": {"size": 12, "face": "Inter, system-ui, sans-serif", "multi": False},
                },
                "interaction": {
                    "hover": True,
                    "tooltipDelay": 120,
                    "navigationButtons": True,
                    "keyboard": True,
                },
            }
        )
    )

    existing_ids: set[str] = set()
    for node in parsed.nodes:
        existing_ids.add(node.id)
        deg = degrees.get(node.id, 0)
        eff_deg = deg if node.node_kind == "DOMAIN" else legal_degrees.get(node.id, deg)
        shape, color_cfg, b_width, is_dashed = _node_visual_style(node, theme)
        node_kwargs: dict[str, Any] = {
            "label": _short_node_label(node),
            "title": _node_tooltip(node, deg),
            "group": node.node_kind,
            "shape": shape,
            "color": color_cfg,
            "borderWidth": b_width,
            "size": node_size(eff_deg, node_kind=node.node_kind, is_center=node.is_center),
        }
        if is_dashed:
            node_kwargs["shapeProperties"] = {"borderDashes": [5, 4]}
        network.add_node(node.id, **node_kwargs)

    for edge in parsed.edges:
        if edge.source not in existing_ids or edge.target not in existing_ids:
            continue
        rel_vi, color_hex, width, dashed = RELATION_VISUALS.get(
            edge.relation_type, (edge.relation_type, "#64748B", 1.6, False)
        )
        if edge.relation_type == "BELONGS_TO_DOMAIN":
            color_hex = t_cfg["muted_edge"]
        elif edge.relation_type == "HAS_UNIT":
            color_hex = t_cfg["hierarchy_edge"]

        tip_parts = [f"Quan hệ: {rel_vi or edge.relation_type} ({edge.relation_type})"]
        tip_parts.append(f"{edge.source} -> {edge.target}")
        if edge.effective_date:
            tip_parts.append(f"Ngày hiệu lực cạnh: {edge.effective_date}")
        if edge.description:
            tip_parts.append(f"Chi tiết: {edge.description}")

        network.add_edge(
            edge.source,
            edge.target,
            label=rel_vi,
            title="\n".join(tip_parts),
            color={"color": color_hex, "opacity": 0.42 if edge.relation_type == "BELONGS_TO_DOMAIN" else 0.85},
            width=width,
            dashes=dashed,
        )

    raw_html = network.generate_html()
    # Tối ưu khung nhúng iframe không viền thừa và tràn khít chiều cao
    clean_style = (
        "<style>"
        "html, body { margin: 0 !important; padding: 0 !important; overflow: hidden !important; background: transparent; }"
        ".card { border: none !important; margin: 0 !important; }"
        "#mynetwork { border: none !important; outline: none !important; }"
        "center > h1 { display: none !important; }"
        "</style></head>"
    )
    click_nav_script = (
        "<script type=\"text/javascript\">"
        "window.addEventListener('load', function() {"
        "  if (typeof network !== 'undefined') {"
        "    network.on('doubleClick', function(params) {"
        "      if (params.nodes && params.nodes.length > 0) {"
        "        var nid = String(params.nodes[0]);"
        "        if (!nid.startsWith('DOMAIN:')) {"
        "          var docId = nid.split('_Dieu')[0].split('_Chuong')[0].split('_Phan')[0];"
        "          window.top.location.href = '/explorer?doc=' + encodeURIComponent(docId);"
        "        }"
        "      }"
        "    });"
        "  }"
        "});"
        "</script></body>"
    )
    return raw_html.replace("</head>", clean_style, 1).replace("</body>", click_nav_script, 1)
