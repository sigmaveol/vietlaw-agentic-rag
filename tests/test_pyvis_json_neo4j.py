"""Kiểm thử toàn diện Đồ thị Tri thức Tổng quan Toàn kho, Trực quan hóa PyVis, Xuất/Nhập JSON & Neo4j Tùy chọn (`TASK-020`)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import threading
from typing import Any

from fastapi import FastAPI
import httpx
import pytest

from src.api.v2.router import create_v2_router
from src.core.config import REDACTED_MASK, Settings
from src.data_platform import LegalDataPipeline
from src.domain.enums import DocumentGroup, RelationType
from src.services.graph_io import (
    GRAPH_JSON_VERSION,
    GraphLoadError,
    compute_graph_stats,
    graph_from_json,
    graph_to_json,
)
from src.services.knowledge_graph import KnowledgeGraphService
from src.services.neo4j_store import (
    Neo4jConfig,
    Neo4jSyncError,
    get_neo4j_status,
    is_neo4j_configured,
    save_subgraph_to_neo4j,
)
from src.storage.repositories import LegalRepository
from src.ui.web.api.client import LegalQAApiClient
from src.ui.web.components.pyvis_graph import build_pyvis_html


def _seed_temporal_and_hierarchical_corpus(tmp_path: Path) -> LegalRepository:
    repo = LegalRepository.from_url(f"sqlite:///{(tmp_path / 'kg_overview.db').as_posix()}")
    repo.seed_reference_data()
    pipeline = LegalDataPipeline(repo, raw_archive_dir=tmp_path / "raw", default_today="2026-12-14")

    # 1. Bộ luật Lao động 2012 (hết hiệu lực từ 01/01/2021)
    pipeline.process(
        (
            "QUỐC HỘI\nLuật số: 10/2012/QH13\nBỘ LUẬT LAO ĐỘNG 2012\n"
            "Chương I\nQUY ĐỊNH CHUNG\n"
            "Điều 1. Phạm vi điều chỉnh\nBộ luật này quy định về hợp đồng lao động và tiền lương."
        ).encode("utf-8"),
        filename="blld2012.md",
        doc_id="BLLD2012",
        metadata_overrides={
            "official_number": "10/2012/QH13",
            "issued_date": "2012-06-18",
            "effective_date": "2013-05-01",
            "expiry_date": "2021-01-01",
        },
    )

    # 2. Bộ luật Lao động 2019 (thay thế BLLĐ 2012 từ 01/01/2021)
    pipeline.process(
        (
            "QUỐC HỘI\nLuật số: 45/2019/QH14\nBỘ LUẬT LAO ĐỘNG 2019\n"
            "Chương I\nNHỮNG QUY ĐỊNH CHUNG\n"
            "Điều 1. Phạm vi điều chỉnh\nBộ luật Lao động quy định tiêu chuẩn lao động và quan hệ lao động.\n"
            "Điều 220. Hiệu lực thi hành\n1. Bộ luật này có hiệu lực thi hành từ ngày 01/01/2021 và thay thế Bộ luật Lao động số 10/2012/QH13."
        ).encode("utf-8"),
        filename="blld2019.md",
        doc_id="BLLD2019",
        metadata_overrides={
            "official_number": "45/2019/QH14",
            "issued_date": "2019-11-20",
            "effective_date": "2021-01-01",
        },
    )

    # 3. Văn bản hợp nhất Thương mại (VAN_BAN_HOP_NHAT, is_normative=False)
    pipeline.process(
        (
            "BỘ CÔNG THƯƠNG\nSố: 142/2026/VBHN-TT-BCT\nVĂN BẢN HỢP NHẤT VỀ MUA BÁN HÀNG HÓA VÀ THƯƠNG MẠI\n"
            "Điều 1. Quản lý chất lượng hàng hóa thương mại\n1. Áp dụng cho thương nhân xuất nhập khẩu hàng hóa."
        ).encode("utf-8"),
        filename="vbhn142.md",
        doc_id="VBHN_BCT_2026_142",
        metadata_overrides={
            "official_number": "142/2026/VBHN-TT-BCT",
            "doc_group": DocumentGroup.VAN_BAN_HOP_NHAT.value,
            "issued_date": "2026-12-12",
            "source_status": "Còn hiệu lực",
        },
    )

    # 4. Luật sửa đổi tương lai chưa có hiệu lực (effective_date = 2027-07-01)
    pipeline.process(
        (
            "QUỐC HỘI\nLuật số: 52/2026/QH16\nLUẬT SỬA ĐỔI BỘ LUẬT LAO ĐỘNG VỀ TIỀN LƯƠNG\n"
            "Điều 1. Sửa đổi, bổ sung một số điều của Bộ luật Lao động số 45/2019/QH14\n"
            "1. Sửa đổi Điều 1 của Bộ luật Lao động số 45/2019/QH14."
        ).encode("utf-8"),
        filename="qh16_52.md",
        doc_id="QH16_2026_52",
        metadata_overrides={
            "official_number": "52/2026/QH16",
            "issued_date": "2026-11-25",
            "effective_date": "2027-07-01",
        },
    )
    return repo


def test_global_overview_graph_temporal_validity_hierarchy_and_pyvis_html(tmp_path: Path) -> None:
    """Đồ thị Tổng quan Toàn kho chứa đủ mọi văn bản + trụ cột lĩnh vực, đổi trạng thái theo as_of_date và sinh PyVis HTML chuẩn."""
    repo = _seed_temporal_and_hierarchical_corpus(tmp_path)
    kg = KnowledgeGraphService(repo)

    # 1. Tại mốc lịch sử 2018-06-01: BLLD2012 đang EFFECTIVE, còn BLLD2019 là NOT_YET_EFFECTIVE!
    ov_2018 = kg.get_corpus_overview_graph(as_of_date="2018-06-01", include_domains=True, include_hierarchy=True)
    assert ov_2018.center_id == "CORPUS_OVERVIEW"
    by_id_2018 = {n.id: n for n in ov_2018.nodes}
    assert {"BLLD2012", "BLLD2019", "VBHN_BCT_2026_142", "QH16_2026_52"}.issubset(by_id_2018.keys())
    assert any(n.node_kind == "DOMAIN" for n in ov_2018.nodes)
    assert any(n.node_kind == "PROVISION" for n in ov_2018.nodes)
    assert by_id_2018["BLLD2012"].validity_status == "EFFECTIVE"
    assert by_id_2018["BLLD2019"].validity_status == "NOT_YET_EFFECTIVE"

    # 2. Tại mốc hiện tại 2026-12-14: BLLD2012 chuyển thành EXPIRED, BLLD2019 là EFFECTIVE, QH16_2026_52 là NOT_YET_EFFECTIVE
    ov_2026 = kg.get_corpus_overview_graph(as_of_date="2026-12-14", include_domains=True, include_hierarchy=False)
    by_id_2026 = {n.id: n for n in ov_2026.nodes}
    assert by_id_2026["BLLD2012"].validity_status == "EXPIRED"
    assert by_id_2026["BLLD2019"].validity_status == "EFFECTIVE"
    assert by_id_2026["QH16_2026_52"].validity_status == "NOT_YET_EFFECTIVE"
    assert by_id_2026["VBHN_BCT_2026_142"].is_normative is False

    # Kiểm chứng các cạnh quan hệ REPLACES và AMENDS có mặt trên Đồ thị Tổng quan
    rel_pairs = {(e.source, e.relation_type, e.target) for e in ov_2026.edges}
    assert ("BLLD2019", RelationType.REPLACES.value, "BLLD2012") in rel_pairs
    assert ("QH16_2026_52", RelationType.AMENDS.value, "BLLD2019") in rel_pairs

    # 3. Sinh PyVis HTML in-memory cho cả giao diện Sáng và Tối
    html_light = build_pyvis_html(ov_2018.to_dict(), theme="light", height=560)
    html_dark = build_pyvis_html(ov_2026.to_dict(), theme="dark", height=560)
    assert "forceAtlas2Based" in html_light
    assert "BLLD2019" in html_light and "borderDashes" in html_light
    assert "#0B1220" in html_dark


def test_json_export_import_roundtrip_and_external_visualizer_compatibility(tmp_path: Path) -> None:
    """Xuất/Nhập JSON giữ nguyên 100% siêu dữ liệu pháp luật Việt Nam và đọc được cả JSON từ graph-rag-knowledge-visualizer."""
    repo = _seed_temporal_and_hierarchical_corpus(tmp_path)
    kg = KnowledgeGraphService(repo)
    original = kg.get_document_subgraph("BLLD2019", depth=2, as_of_date="2026-12-14", include_hierarchy=True)

    exported_json = graph_to_json(original, source_meta={"exported_by": "pytest"})
    raw_obj = json.loads(exported_json)
    assert raw_obj["version"] == GRAPH_JSON_VERSION
    assert len(raw_obj["nodes"]) == len(original.nodes)
    assert len(raw_obj["relationships"]) == len(original.edges)

    restored = graph_from_json(exported_json)
    assert restored.graph.center_id == "BLLD2019"
    assert restored.graph.as_of_date == "2026-12-14"
    assert len(restored.graph.nodes) == len(original.nodes)
    assert len(restored.graph.edges) == len(original.edges)
    stats = compute_graph_stats(restored.graph)
    assert stats["document_count"] >= 3
    assert stats["provision_count"] >= 1

    # Tương thích tệp JSON xuất trực tiếp từ mcikalmerdeka/graph-rag-knowledge-visualizer
    external_json = json.dumps(
        {
            "version": 1,
            "created_at": "2026-12-14T10:00:00",
            "nodes": [
                {"id": "Bộ luật Dân sự 2015", "type": "Law", "properties": {"official_number": "91/2015/QH13"}},
                {"id": "Điều 357", "type": "Clause", "properties": {}},
            ],
            "relationships": [
                {
                    "source": {"id": "Bộ luật Dân sự 2015", "type": "Law"},
                    "target": {"id": "Điều 357", "type": "Clause"},
                    "type": "HAS_PROVISION",
                }
            ],
        },
        ensure_ascii=False,
    )
    ext_loaded = graph_from_json(external_json)
    assert len(ext_loaded.graph.nodes) == 2
    assert ext_loaded.graph.edges[0].relation_type == "HAS_PROVISION"

    with pytest.raises(GraphLoadError):
        graph_from_json('{"version": 99, "nodes": [], "relationships": []}')


def test_optional_neo4j_store_secret_masking_and_mock_driver_merge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Neo4j tùy chọn che mật khẩu an toàn, không bắt buộc khi khởi động và thực thi Cypher MERGE + đóng driver trong finally."""
    monkeypatch.delenv("NEO4J_URI", raising=False)
    monkeypatch.delenv("NEO4J_USERNAME", raising=False)
    monkeypatch.delenv("NEO4J_PASSWORD", raising=False)

    empty_settings = Settings(_env_file=None, neo4j_uri="", neo4j_username="", neo4j_password="")
    assert is_neo4j_configured(empty_settings) is False
    st = get_neo4j_status(empty_settings)
    assert st["configured"] is False

    # Kiểm chứng che mật khẩu trong cả Settings lẫn Neo4jConfig
    sec_settings = Settings(
        _env_file=None,
        neo4j_uri="neo4j+s://demo.databases.neo4j.io",
        neo4j_username="neo4j",
        neo4j_password="super-secret-neo4j-password",
    )
    assert "super-secret-neo4j-password" not in repr(sec_settings)
    assert REDACTED_MASK in repr(sec_settings)

    cfg = Neo4jConfig("bolt://localhost:7687", "neo4j", "top-secret-pw", "vietlaw")
    assert "top-secret-pw" not in repr(cfg)

    repo = _seed_temporal_and_hierarchical_corpus(tmp_path)
    overview = KnowledgeGraphService(repo).get_corpus_overview_graph(include_domains=True, include_hierarchy=True)

    with pytest.raises(Neo4jSyncError):
        save_subgraph_to_neo4j(overview, config=None)

    executed_cyphers: list[tuple[str, int]] = []
    closed_flag = {"closed": False}

    class _FakeSession:
        def __enter__(self) -> _FakeSession:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def run(self, query: str, batch: list[dict[str, Any]]) -> None:
            executed_cyphers.append((query, len(batch)))

    class _FakeDriver:
        def session(self, database: str = "neo4j") -> _FakeSession:
            assert database == "vietlaw"
            return _FakeSession()

        def close(self) -> None:
            closed_flag["closed"] = True

    res = save_subgraph_to_neo4j(
        overview,
        config=cfg,
        driver_factory=lambda uri, auth: _FakeDriver(),
    )
    assert res["synced"] is True
    assert res["nodes_synced"] == len(overview.nodes)
    assert res["edges_synced"] == len(overview.edges)
    assert closed_flag["closed"] is True
    assert any("MERGE (n:VietLawNode:LegalDocument" in q for q, _ in executed_cyphers)
    assert any("MERGE (n:VietLawNode:LegalDomain" in q for q, _ in executed_cyphers)


def test_api_v2_and_ui_client_overview_export_import_and_live_db_smoke(tmp_path: Path) -> None:
    """Kiểm chứng chuỗi endpoint /api/v2/graph/* qua LegalQAApiClient và smoke-test trên kho data/legal_platform.db thật."""
    repo = _seed_temporal_and_hierarchical_corpus(tmp_path)

    class _StubAgent:
        deps = None

    app = FastAPI()
    app.include_router(
        create_v2_router(
            get_agent=lambda: _StubAgent(),
            get_repo=lambda: repo,
            get_cache=lambda: None,
            semaphore=threading.BoundedSemaphore(4),
        )
    )

    async def _flow() -> None:
        transport = httpx.ASGITransport(app=app)
        client = LegalQAApiClient(base_url="http://graph-test", transport=transport)

        ov = await client.get_corpus_overview_graph(as_of_date="2026-12-14", include_domains=True)
        assert ov is not None
        assert ov.center_id == "CORPUS_OVERVIEW"
        assert ov.node_count >= 6

        exported = await client.export_graph_json(include_domains=True)
        assert exported is not None and '"version": 1' in exported

        imported = await client.import_graph_json(exported)
        assert imported.node_count == ov.node_count
        assert imported.edge_count == ov.edge_count

        neo_st = await client.get_neo4j_status()
        assert isinstance(neo_st.configured, bool)

    asyncio.run(_flow())

    # Smoke-test trực tiếp trên CSDL thực tế data/legal_platform.db (nếu có trên đĩa)
    live_db = Path("data/legal_platform.db")
    if live_db.is_file():
        live_repo = LegalRepository.from_url(f"sqlite:///{live_db.as_posix()}")
        live_ov = KnowledgeGraphService(live_repo).get_corpus_overview_graph(include_domains=True)
        assert len(live_ov.nodes) >= 15
        live_html = build_pyvis_html(live_ov.to_dict(), height=560)
        assert "BLDS2015" in live_html and "BLLD2019" in live_html
