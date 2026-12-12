"""Bộ lập lịch đồng bộ dữ liệu pháp luật gần thời gian thực (`LegalSyncScheduler` dùng `APScheduler`)."""
from __future__ import annotations

import argparse
import json
import logging
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from src.core.config import get_settings
from src.core.exceptions import SyncConnectorError
from src.data_platform.connectors.base import (
    AntiBotBlockedError,
    LegalSourceConnector,
    RobotsDisallowedError,
)
from src.data_platform.connectors.local_files import LocalFileConnector
from src.data_platform.incremental_indexer import IncrementalIndexer
from src.data_platform.pipeline import LegalDataPipeline
from src.domain.enums import PipelineStage
from src.storage.repositories import LegalRepository, utc_now_iso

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

class LegalSyncScheduler:
    """Quản lý lập lịch đồng bộ định kỳ và ghi vết kiểm toán đầy đủ vào bảng `sync_jobs`."""

    def __init__(
        self,
        repository: LegalRepository,
        pipeline: LegalDataPipeline,
        connectors: Sequence[LegalSourceConnector],
        *,
        indexer: IncrementalIndexer | None = None,
        interval_minutes: int = 60,
    ) -> None:
        self.repository = repository
        self.pipeline = pipeline
        self.connectors = list(connectors)
        self.indexer = indexer or IncrementalIndexer(repository)
        self.interval_minutes = max(1, int(interval_minutes))
        self._scheduler: BackgroundScheduler | None = None

    def run_connector_once(self, connector: LegalSourceConnector) -> SyncRunSummary:
        """Thực thi một lượt đồng bộ cho một connector, ghi nhận kết quả vào bảng `sync_jobs`."""
        started = utc_now_iso()
        scanned = inserted = updated = skipped = failed = embedded = 0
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
            details={"doc_ids": doc_ids, "embedded_chunks": embedded},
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
        )

    def run_sync_once(self) -> list[SyncRunSummary]:
        """Chạy tuần tự toàn bộ các connector đã đăng ký trong một chu kỳ đồng bộ."""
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
    parser = argparse.ArgumentParser(description="Chạy đồng bộ dữ liệu pháp luật vn-legal-qa.")
    parser.add_argument("--once", action="store_true", help="chạy đồng bộ một lượt rồi thoát")
    parser.add_argument("--local-dir", type=Path, help="thư mục chứa file văn bản cục bộ cần nạp")
    parser.add_argument("--db-url", help="chuỗi kết nối cơ sở dữ liệu (mặc định đọc từ Settings)")
    args = parser.parse_args(argv)

    settings = get_settings()
    repo = LegalRepository.from_url(args.db_url or settings.database_url)
    repo.seed_reference_data()
    pipeline = LegalDataPipeline(repo, raw_archive_dir=settings.cache_dir / "raw_archive")

    connectors: list[LegalSourceConnector] = []
    if args.local_dir:
        connectors.append(LocalFileConnector(args.local_dir))

    sched = LegalSyncScheduler(repo, pipeline, connectors, interval_minutes=settings.sync_interval_minutes)
    summaries = sched.run_sync_once()
    print(json.dumps([asdict(s) for s in summaries], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())