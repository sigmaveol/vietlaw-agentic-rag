"""Bộ lập lịch & điều phối đồng bộ tự động đa nguồn (`LegalSyncScheduler` dùng `APScheduler`).

Hỗ trợ cả 2 chế độ vận hành:
1. **Chuỗi 5 pha tự động đa nguồn (`--auto-discover` / `run_discovery_sync_once`)**:
   - Pha 1 (`discover`): Tự cào danh sách `ItemID` từ `vbpl.vn`, `congbao.chinhphu.vn`, `phapdien.moj.gov.vn`, `local_directory`.
   - Pha 2 (`DiscoveryManifestStore`): Lưu `discovered_items.json`, `accepted_queue.json`, `rejected_items.json` vào `data/discovery/<portal>/`.
   - Pha 3 (`LegalDiscoveryScreener`): Sàng lọc 4 lĩnh vực mục tiêu, loại bỏ văn bản hành chính cá biệt & mục đã nạp.
   - Pha 4 (`fetch_single`): Chỉ tải toàn văn (`.docx`/`.pdf`/`.html`) cho các mục `ACCEPTED` và lưu vào `data/discovery/<portal>/raw/`.
   - Pha 5 (`LegalDataPipeline` + `IncrementalIndexer` + `FTS5`): Nạp CSDL ACID, nối Đồ thị Tri thức và cập nhật chỉ mục FTS5 gia tăng.
2. **Đồng bộ trực tiếp tương thích ngược (`run_sync_once`)**: Gọi `connector.fetch_items()` truyền thống.
"""
from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
import json
import logging
from pathlib import Path
import sys
import time
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from src.core.config import get_settings
from src.core.exceptions import SyncConnectorError
from src.data_platform.connectors import build_default_connectors
from src.data_platform.connectors.base import (
    AntiBotBlockedError,
    LegalSourceConnector,
    RobotsDisallowedError,
)
from src.data_platform.connectors.local_files import LocalFileConnector
from src.data_platform.discovery import (
    DiscoveredItem,
    DiscoveryManifestStore,
    LegalDiscoveryScreener,
)
from src.data_platform.incremental_indexer import IncrementalIndexer
from src.data_platform.pipeline import LegalDataPipeline
from src.domain.enums import PipelineStage, RelationType
from src.retrieval.fts_index import PersistentFTS5BM25Index
from src.storage.repositories import ChunkRecord, LegalRepository, utc_now_iso

log = logging.getLogger("vn_legal_qa.sync_scheduler")


@dataclass(frozen=True)
class SyncRunSummary:
    """Báo cáo tổng kết một đợt chạy đồng bộ qua một connector."""

    connector_name: str
    status: str
    started_at: str
    finished_at: str
    scanned_count: int = 0
    inserted_count: int = 0
    updated_count: int = 0
    skipped_count: int = 0
    failed_count: int = 0
    embedded_chunks: int = 0
    error_message: str | None = None
    doc_ids: list[str] = field(default_factory=list)
    discovered_count: int = 0
    accepted_count: int = 0
    rejected_count: int = 0
    fts_upserted_chunks: int = 0
    manifest_dir: str | None = None


def _chunk_records_to_fts_dicts(chunks: Sequence[ChunkRecord], doc_title: str) -> list[dict[str, Any]]:
    """Chuyển danh sách `ChunkRecord` (`clause_header`) sang dict chuẩn của `PersistentFTS5BM25Index`."""
    payload: list[dict[str, Any]] = []
    for ch in chunks:
        if ch.chunk_variant != "clause_header":
            continue
        payload.append(
            {
                "chunk_id": ch.chunk_id,
                "document": doc_title,
                "article": ch.article_label or "",
                "article_title": ch.article_title or "",
                "clause": ch.clause_label or "",
                "content": ch.contextualized_content or ch.content,
                "effective_date": ch.effective_date,
                "expiry_date": ch.expiry_date,
                "validity_status": ch.validity_status.value
                if hasattr(ch.validity_status, "value")
                else str(ch.validity_status),
            }
        )
    return payload


class LegalSyncScheduler:
    """Quản lý lập lịch đồng bộ định kỳ, điều phối khám phá - sàng lọc đa nguồn và ghi vết vào bảng `sync_jobs`."""

    def __init__(
        self,
        repository: LegalRepository,
        pipeline: LegalDataPipeline,
        connectors: Sequence[LegalSourceConnector],
        *,
        indexer: IncrementalIndexer | None = None,
        interval_minutes: int = 60,
        manifest_store: DiscoveryManifestStore | None = None,
        screener: LegalDiscoveryScreener | None = None,
        fts_db_path: Path | str | None = None,
        use_discovery: bool = False,
    ) -> None:
        self.repository = repository
        self.pipeline = pipeline
        self.connectors = list(connectors)
        self.indexer = indexer or IncrementalIndexer(repository)
        self.interval_minutes = max(1, int(interval_minutes))
        self.manifest_store = manifest_store
        self.screener = screener
        self.fts_db_path = Path(fts_db_path) if fts_db_path is not None else None
        self.use_discovery = bool(use_discovery)
        self._scheduler: BackgroundScheduler | None = None

    def _upsert_fts_chunks(self, chunks: Sequence[ChunkRecord], doc_title: str) -> int:
        if self.fts_db_path is None:
            return 0
        fts_dicts = _chunk_records_to_fts_dicts(chunks, doc_title)
        if not fts_dicts:
            return 0
        fts_idx = PersistentFTS5BM25Index.open_incremental(
            self.fts_db_path,
            text_fn=lambda c: c["content"],
        )
        try:
            return fts_idx.upsert_chunks(fts_dicts)
        finally:
            fts_idx.close()

    def run_connector_once(self, connector: LegalSourceConnector) -> SyncRunSummary:
        """Thực thi một lượt đồng bộ trực tiếp (`fetch_items`) cho một connector và ghi vào `sync_jobs`."""
        started = utc_now_iso()
        scanned = inserted = updated = skipped = failed = embedded = fts_count = 0
        doc_ids: list[str] = []
        status = "SUCCESS"
        err_msg: str | None = None

        try:
            items = connector.fetch_items()
        except AntiBotBlockedError as exc:
            finished = utc_now_iso()
            self.repository.record_sync_job(
                connector_name=connector.portal_name,
                status="BLOCKED_ANTIBOT",
                started_at=started,
                finished_at=finished,
                failed_count=1,
                error_message=exc.message,
                details=exc.details,
            )
            return SyncRunSummary(
                connector_name=connector.portal_name,
                status="BLOCKED_ANTIBOT",
                started_at=started,
                finished_at=finished,
                failed_count=1,
                error_message=exc.message,
            )
        except (RobotsDisallowedError, SyncConnectorError) as exc:
            finished = utc_now_iso()
            st_code = "DISALLOWED_ROBOTS" if isinstance(exc, RobotsDisallowedError) else "FAILED"
            self.repository.record_sync_job(
                connector_name=connector.portal_name,
                status=st_code,
                started_at=started,
                finished_at=finished,
                failed_count=1,
                error_message=exc.message,
                details=exc.details,
            )
            return SyncRunSummary(
                connector_name=connector.portal_name,
                status=st_code,
                started_at=started,
                finished_at=finished,
                failed_count=1,
                error_message=exc.message,
            )

        for item in items:
            scanned += 1
            existed_before = (
                self.repository.get_document(item.doc_id) is not None if item.doc_id else False
            )
            try:
                res = self.pipeline.process(
                    item.raw_bytes,
                    filename=item.filename,
                    source_format=item.source_format,
                    source_url=item.source_url,
                    source_portal=item.source_portal,
                    doc_id=item.doc_id,
                    metadata_overrides=item.metadata,
                    explicit_relations=item.relations,
                    collected_at=item.collected_at,
                )
            except Exception as exc:
                log.exception("Lỗi xử lý mục %s từ %s", item.source_url, connector.portal_name)
                failed += 1
                err_msg = str(exc)
                continue

            if res.stage is PipelineStage.REJECTED:
                failed += 1
                err_msg = "; ".join(res.validation.errors)
                continue

            doc_ids.append(res.doc_id)
            if res.deduplicated:
                skipped += 1
            else:
                if existed_before or res.version_id.endswith("_v2") or not res.version_id.endswith("_v1"):
                    updated += 1
                else:
                    inserted += 1
                idx_stats = self.indexer.sync_document_chunks(res.doc_id, res.chunks, doc_title=res.title)
                embedded += idx_stats.embedded_count
                fts_count += self._upsert_fts_chunks(res.chunks, res.title)

            # Chuỗi Pháp điển -> VBPL: nếu Đề mục Pháp điển có liên kết sang vbpl.vn thì tự động tải toàn bộ văn bản mới & kiểm tra hiệu lực từ VBPL
            linked_vbpl = list((item.metadata or {}).get("linked_vbpl_urls") or ())
            if linked_vbpl and connector.portal_name == "phapdien.moj.gov.vn":
                from src.data_platform.connectors.vbpl import VBPLConnector

                existing_urls = {d.primary_source_url.strip() for d in self.repository.list_documents() if d.primary_source_url}
                pending_vbpl = [u for u in linked_vbpl if u.strip() not in existing_urls]
                if pending_vbpl:
                    vbpl_kwargs: dict[str, Any] = {"min_delay_seconds": getattr(connector, "min_delay_seconds", 1.0)}
                    if getattr(connector, "_transport", None) is not None:
                        vbpl_kwargs["transport"] = connector._transport
                    linked_items = VBPLConnector(item_ids=pending_vbpl, **vbpl_kwargs).fetch_items()
                else:
                    linked_items = []
                for l_item in linked_items:
                    try:
                        l_res = self.pipeline.process(
                            l_item.raw_bytes,
                            filename=l_item.filename,
                            source_format=l_item.source_format,
                            source_url=l_item.source_url,
                            source_portal=l_item.source_portal,
                            doc_id=l_item.doc_id,
                            metadata_overrides=l_item.metadata,
                            explicit_relations=l_item.relations,
                            collected_at=l_item.collected_at,
                        )
                        if l_res.stage is not PipelineStage.REJECTED:
                            if not l_res.deduplicated:
                                doc_ids.append(l_res.doc_id)
                                inserted += 1
                                l_idx = self.indexer.sync_document_chunks(l_res.doc_id, l_res.chunks, doc_title=l_res.title)
                                embedded += l_idx.embedded_count
                                fts_count += self._upsert_fts_chunks(l_res.chunks, l_res.title)
                            if l_res.doc_id != res.doc_id:
                                self.repository.add_document_relation(
                                    source_doc_id=res.doc_id,
                                    target_doc_id=l_res.doc_id,
                                    relation_type=RelationType.CONSOLIDATES,
                                    effective_date=l_res.validity.effective_date,
                                    description=f"Pháp điển hóa liên kết tới {l_res.official_number or l_res.doc_id}",
                                )
                    except Exception:
                        log.exception("Lỗi đồng bộ văn bản VBPL liên kết từ Pháp điển: %s", l_item.source_url)

        if failed > 0 and (inserted + updated + skipped) > 0:
            status = "PARTIAL_SUCCESS"
        elif failed > 0:
            status = "FAILED"

        finished = utc_now_iso()
        self.repository.record_sync_job(
            connector_name=connector.portal_name,
            status=status,
            started_at=started,
            finished_at=finished,
            scanned_count=scanned,
            inserted_count=inserted,
            updated_count=updated,
            skipped_count=skipped,
            failed_count=failed,
            error_message=err_msg,
            details={"doc_ids": doc_ids, "embedded_chunks": embedded, "fts_upserted_chunks": fts_count},
        )
        return SyncRunSummary(
            connector_name=connector.portal_name,
            status=status,
            started_at=started,
            finished_at=finished,
            scanned_count=scanned,
            inserted_count=inserted,
            updated_count=updated,
            skipped_count=skipped,
            failed_count=failed,
            embedded_chunks=embedded,
            error_message=err_msg,
            doc_ids=doc_ids,
            fts_upserted_chunks=fts_count,
        )

    def run_discovery_connector_once(self, connector: LegalSourceConnector) -> SyncRunSummary:
        """Thực thi trọn vẹn 5 pha (Khám phá ItemID -> Lưu Manifest -> Sàng lọc 4 lĩnh vực -> Tải toàn văn -> Nạp DB & FTS5)."""
        store = self.manifest_store or DiscoveryManifestStore()
        screener = self.screener or LegalDiscoveryScreener(self.repository)
        portal_dir_str = str(store.portal_dir(connector.portal_name))
        started = utc_now_iso()

        try:
            fresh_discovered = connector.discover()
        except AntiBotBlockedError as exc:
            finished = utc_now_iso()
            self.repository.record_sync_job(
                connector_name=connector.portal_name,
                status="BLOCKED_ANTIBOT",
                started_at=started,
                finished_at=finished,
                failed_count=1,
                error_message=exc.message,
                details={**exc.details, "manifest_dir": portal_dir_str},
            )
            return SyncRunSummary(
                connector_name=connector.portal_name,
                status="BLOCKED_ANTIBOT",
                started_at=started,
                finished_at=finished,
                failed_count=1,
                error_message=exc.message,
                manifest_dir=portal_dir_str,
            )
        except (RobotsDisallowedError, SyncConnectorError) as exc:
            finished = utc_now_iso()
            st_code = "DISALLOWED_ROBOTS" if isinstance(exc, RobotsDisallowedError) else "FAILED"
            self.repository.record_sync_job(
                connector_name=connector.portal_name,
                status=st_code,
                started_at=started,
                finished_at=finished,
                failed_count=1,
                error_message=exc.message,
                details={**exc.details, "manifest_dir": portal_dir_str},
            )
            return SyncRunSummary(
                connector_name=connector.portal_name,
                status=st_code,
                started_at=started,
                finished_at=finished,
                failed_count=1,
                error_message=exc.message,
                manifest_dir=portal_dir_str,
            )

        # Hợp nhất với danh mục ItemID đã phát hiện ở các chu kỳ trước trong data/discovery/<portal>/
        cached_map = store.load_discovered(connector.portal_name)
        merged_list: list[DiscoveredItem] = list(fresh_discovered)
        fresh_ids = {it.item_id for it in fresh_discovered}
        for old_id, old_item in cached_map.items():
            if old_id not in fresh_ids:
                merged_list.append(old_item)

        accepted, rejected = screener.screen(merged_list)
        all_screened = list(accepted) + list(rejected)
        sys.stderr.write(
            f"[Sync:{connector.portal_name}] Đã phát hiện {len(all_screened)} mục -> "
            f"đạt chuẩn {len(accepted)} mục (loại/bỏ qua {len(rejected)} mục).\n"
        )
        sys.stderr.flush()
        manifest_paths = store.save_stage_manifests(
            connector.portal_name,
            all_items=all_screened,
            accepted_items=accepted,
            rejected_items=rejected,
        )

        scanned = inserted = updated = skipped = failed = embedded = fts_count = 0
        doc_ids: list[str] = []
        status = "SUCCESS"
        err_msg: str | None = None

        for idx, disc_item in enumerate(accepted, start=1):
            scanned += 1
            sys.stderr.write(
                f"[Sync:{connector.portal_name}] [{idx}/{len(accepted)}] Đang tải & xử lý: {disc_item.title[:65]}...\n"
            )
            sys.stderr.flush()
            try:
                fetched = connector.fetch_single(disc_item)
            except AntiBotBlockedError as exc:
                status = "BLOCKED_ANTIBOT"
                failed += 1
                err_msg = exc.message
                break
            except (RobotsDisallowedError, SyncConnectorError, OSError) as exc:
                failed += 1
                err_msg = getattr(exc, "message", str(exc))
                continue

            store.save_raw_download(
                connector.portal_name,
                disc_item.item_id,
                fetched.raw_bytes,
                fetched.source_format,
                {
                    "item_id": disc_item.item_id,
                    "source_url": fetched.source_url,
                    "source_portal": fetched.source_portal,
                    "source_format": fetched.source_format,
                    "matched_domains": disc_item.matched_domains,
                    "screening_score": disc_item.screening_score,
                    "collected_at": fetched.collected_at,
                    "metadata": fetched.metadata,
                },
            )

            probe_id = fetched.doc_id or disc_item.expected_doc_id
            existed_before = (
                self.repository.get_document(probe_id) is not None if probe_id else False
            )
            try:
                res = self.pipeline.process(
                    fetched.raw_bytes,
                    filename=fetched.filename,
                    source_format=fetched.source_format,
                    source_url=fetched.source_url,
                    source_portal=fetched.source_portal,
                    doc_id=fetched.doc_id,
                    metadata_overrides=fetched.metadata,
                    explicit_relations=fetched.relations,
                    collected_at=fetched.collected_at,
                )
            except Exception as exc:
                log.exception("Lỗi chuẩn hóa mục %s từ %s", fetched.source_url, connector.portal_name)
                failed += 1
                err_msg = str(exc)
                continue

            if res.stage is PipelineStage.REJECTED:
                failed += 1
                err_msg = "; ".join(res.validation.errors)
                continue

            doc_ids.append(res.doc_id)
            if res.deduplicated:
                skipped += 1
            else:
                if existed_before or res.version_id.endswith("_v2") or not res.version_id.endswith("_v1"):
                    updated += 1
                else:
                    inserted += 1
                idx_stats = self.indexer.sync_document_chunks(res.doc_id, res.chunks, doc_title=res.title)
                embedded += idx_stats.embedded_count
                fts_count += self._upsert_fts_chunks(res.chunks, res.title)

            # Chuỗi Pháp điển -> VBPL: nếu Đề mục Pháp điển có liên kết sang vbpl.vn thì tự động tải toàn bộ văn bản mới & kiểm tra hiệu lực từ VBPL
            linked_vbpl = list((fetched.metadata or {}).get("linked_vbpl_urls") or ())
            if linked_vbpl and connector.portal_name == "phapdien.moj.gov.vn":
                from src.data_platform.connectors.vbpl import VBPLConnector

                existing_urls = {d.primary_source_url.strip() for d in self.repository.list_documents() if d.primary_source_url}
                pending_vbpl = [u for u in linked_vbpl if u.strip() not in existing_urls]
                if pending_vbpl:
                    sys.stderr.write(
                        f"[PhapDien->VBPL] Đang tải {len(pending_vbpl)}/{len(linked_vbpl)} văn bản liên kết mới từ vbpl.vn...\n"
                    )
                    sys.stderr.flush()
                    vbpl_kwargs: dict[str, Any] = {"min_delay_seconds": getattr(connector, "min_delay_seconds", 1.0)}
                    if getattr(connector, "_transport", None) is not None:
                        vbpl_kwargs["transport"] = connector._transport
                    linked_items = VBPLConnector(item_ids=pending_vbpl, **vbpl_kwargs).fetch_items()
                else:
                    linked_items = []
                for l_item in linked_items:
                    try:
                        l_res = self.pipeline.process(
                            l_item.raw_bytes,
                            filename=l_item.filename,
                            source_format=l_item.source_format,
                            source_url=l_item.source_url,
                            source_portal=l_item.source_portal,
                            doc_id=l_item.doc_id,
                            metadata_overrides=l_item.metadata,
                            explicit_relations=l_item.relations,
                            collected_at=l_item.collected_at,
                        )
                        if l_res.stage is not PipelineStage.REJECTED:
                            if not l_res.deduplicated:
                                doc_ids.append(l_res.doc_id)
                                inserted += 1
                                l_idx = self.indexer.sync_document_chunks(l_res.doc_id, l_res.chunks, doc_title=l_res.title)
                                embedded += l_idx.embedded_count
                                fts_count += self._upsert_fts_chunks(l_res.chunks, l_res.title)
                            if l_res.doc_id != res.doc_id:
                                self.repository.add_document_relation(
                                    source_doc_id=res.doc_id,
                                    target_doc_id=l_res.doc_id,
                                    relation_type=RelationType.CONSOLIDATES,
                                    effective_date=l_res.validity.effective_date,
                                    description=f"Pháp điển hóa liên kết tới {l_res.official_number or l_res.doc_id}",
                                )
                    except Exception:
                        log.exception("Lỗi đồng bộ văn bản VBPL liên kết từ Pháp điển: %s", l_item.source_url)

        if status != "BLOCKED_ANTIBOT":
            if failed > 0 and (inserted + updated + skipped) > 0:
                status = "PARTIAL_SUCCESS"
            elif failed > 0:
                status = "FAILED"

        finished = utc_now_iso()
        self.repository.record_sync_job(
            connector_name=connector.portal_name,
            status=status,
            started_at=started,
            finished_at=finished,
            scanned_count=scanned,
            inserted_count=inserted,
            updated_count=updated,
            skipped_count=skipped,
            failed_count=failed,
            error_message=err_msg,
            details={
                "mode": "auto_discovery",
                "discovered_count": len(all_screened),
                "accepted_count": len(accepted),
                "rejected_count": len(rejected),
                "doc_ids": doc_ids,
                "embedded_chunks": embedded,
                "fts_upserted_chunks": fts_count,
                **manifest_paths,
            },
        )
        return SyncRunSummary(
            connector_name=connector.portal_name,
            status=status,
            started_at=started,
            finished_at=finished,
            scanned_count=scanned,
            inserted_count=inserted,
            updated_count=updated,
            skipped_count=skipped,
            failed_count=failed,
            embedded_chunks=embedded,
            error_message=err_msg,
            doc_ids=doc_ids,
            discovered_count=len(all_screened),
            accepted_count=len(accepted),
            rejected_count=len(rejected),
            fts_upserted_chunks=fts_count,
            manifest_dir=portal_dir_str,
        )

    def run_discovery_sync_once(self) -> list[SyncRunSummary]:
        """Chạy tuần tự chuỗi 5 pha tự động khám phá -> lưu manifest -> sàng lọc -> tải toàn văn cho mọi nguồn."""
        store = self.manifest_store or DiscoveryManifestStore()
        summaries = [self.run_discovery_connector_once(c) for c in self.connectors]
        store.save_global_summary([asdict(s) for s in summaries])
        return summaries

    def run_sync_once(self) -> list[SyncRunSummary]:
        """Chạy một chu kỳ đồng bộ qua tất cả connector (tự chọn chế độ khám phá 5 pha khi `use_discovery=True`)."""
        if self.use_discovery:
            return self.run_discovery_sync_once()
        return [self.run_connector_once(c) for c in self.connectors]

    def start(self) -> None:
        """Khởi động bộ lập lịch chạy nền `APScheduler` theo chu kỳ `interval_minutes`."""
        if self._scheduler is not None and self._scheduler.running:
            return
        scheduler = BackgroundScheduler()
        scheduler.add_job(
            self.run_sync_once,
            trigger=IntervalTrigger(minutes=self.interval_minutes),
            id="legal_near_realtime_sync",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.start()
        self._scheduler = scheduler

    def shutdown(self, *, wait: bool = False) -> None:
        """Dừng an toàn bộ lập lịch chạy nền."""
        if self._scheduler is not None:
            if self._scheduler.running:
                self._scheduler.shutdown(wait=wait)
            self._scheduler = None

    @property
    def is_running(self) -> bool:
        return bool(self._scheduler is not None and self._scheduler.running)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chạy tự động khám phá, sàng lọc và đồng bộ dữ liệu pháp luật đa nguồn.")
    parser.add_argument("--once", action="store_true", help="chạy đồng bộ một lượt rồi thoát")
    parser.add_argument("--daemon", action="store_true", help="giữ bộ lập lịch chạy nền liên tục theo chu kỳ")
    parser.add_argument(
        "--auto-discover",
        action="store_true",
        help="kích hoạt tự động khám phá danh sách ItemID, lưu vào data/discovery/, sàng lọc 4 lĩnh vực và tải toàn văn",
    )
    parser.add_argument(
        "--sources",
        default="all",
        help="danh sách nguồn phân cách dấu phẩy: vbpl,congbao,phapdien,local hoặc all (mặc định: all)",
    )
    parser.add_argument(
        "--max-per-source",
        type=int,
        default=5,
        help="số lượng văn bản đạt chuẩn tối đa tải toàn văn trên mỗi nguồn mỗi chu kỳ (mặc định: 5)",
    )
    parser.add_argument(
        "--max-discover",
        type=int,
        default=40,
        help="số lượng ItemID tối đa bóc tách ở pha khám phá trên mỗi nguồn (mặc định: 40)",
    )
    parser.add_argument(
        "--discovery-dir",
        type=Path,
        default=Path("data/discovery"),
        help="thư mục lưu trữ danh sách ItemID phát hiện, hàng đợi lọc và tệp thô tải về",
    )
    parser.add_argument(
        "--allow-public-export",
        action="store_true",
        help="cho phép PhapDienConnector tải gói ZIP công khai export/all (khi chủ dự án chủ động kích hoạt)",
    )
    parser.add_argument("--local-dir", type=Path, help="thư mục chứa file văn bản cục bộ cần nạp")
    parser.add_argument(
        "--fts-db",
        type=Path,
        default=Path(".cache/fts5/synced_v2.fts5.db"),
        help="đường dẫn cơ sở dữ liệu FTS5 gia tăng cho các văn bản đồng bộ mới",
    )
    parser.add_argument("--interval-minutes", type=int, help="chu kỳ chạy lặp tính bằng phút khi bật --daemon")
    parser.add_argument("--db-url", help="chuỗi kết nối cơ sở dữ liệu (mặc định đọc từ Settings)")
    args = parser.parse_args(argv)

    settings = get_settings()
    repo = LegalRepository.from_url(args.db_url or settings.database_url)
    repo.seed_reference_data()
    pipeline = LegalDataPipeline(repo, raw_archive_dir=settings.cache_dir / "raw_archive")

    if args.auto_discover:
        connectors = build_default_connectors(
            sources=[args.sources],
            local_dir=args.local_dir or Path("data/sync_inbox"),
            max_discover_per_source=args.max_discover,
        )
        if args.allow_public_export:
            from src.data_platform.connectors.phapdien import PhapDienConnector

            connectors = [
                PhapDienConnector(
                    use_public_export=True,
                    respect_robots=False,
                    timeout_seconds=600.0,
                    max_items=args.max_discover,
                )
                if isinstance(c, PhapDienConnector)
                else c
                for c in connectors
            ]
        store = DiscoveryManifestStore(args.discovery_dir)
        screener = LegalDiscoveryScreener(
            repo,
            max_accept_per_source=args.max_per_source,
        )
        sched = LegalSyncScheduler(
            repo,
            pipeline,
            connectors,
            interval_minutes=args.interval_minutes or settings.sync_interval_minutes,
            manifest_store=store,
            screener=screener,
            fts_db_path=args.fts_db,
            use_discovery=True,
        )
    else:
        connectors = []
        if args.local_dir:
            connectors.append(LocalFileConnector(args.local_dir))
        sched = LegalSyncScheduler(
            repo,
            pipeline,
            connectors,
            interval_minutes=args.interval_minutes or settings.sync_interval_minutes,
            fts_db_path=args.fts_db,
        )

    summaries = sched.run_sync_once()
    print(json.dumps([asdict(s) for s in summaries], ensure_ascii=False, indent=2))

    if args.daemon:
        sched.start()
        try:
            while True:
                time.sleep(1.0)
        except KeyboardInterrupt:
            sched.shutdown(wait=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
