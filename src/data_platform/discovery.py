"""Quản lý Khám phá Tự động Đa nguồn (`Auto-Discovery`), Lưu Manifest `ItemID` & Sàng lọc 4 Lĩnh vực (`TASK-019`).

Quy trình chuẩn cho mọi nguồn (`vbpl.vn`, `congbao.chinhphu.vn`, `phapdien.moj.gov.vn`, `local_directory`):
1. `connector.discover()` bóc tách danh sách `DiscoveredItem` (chứa `item_id`, `title`, `official_number`, `detail_url`...).
2. `DiscoveryManifestStore` lưu danh mục phát hiện vào `data/discovery/<portal_slug>/discovered_items.json`.
3. `LegalDiscoveryScreener` chấm điểm phân loại đa nhãn 4 lĩnh vực, loại bỏ văn bản hành chính cá biệt / ngoài phạm vi
   và loại trừ các `ItemID` đã nạp vào CSDL, xuất `accepted_queue.json` & `rejected_items.json`.
4. `connector.fetch_single(item)` tải toàn văn (`.docx`/`.pdf`/`.html` + thuộc tính + lược đồ) lưu vào `data/discovery/<portal_slug>/raw/`.
5. `LegalDataPipeline` & `LegalSyncScheduler` chạy 10 bước chuẩn hóa, gắn cạnh Đồ thị Tri thức và cập nhật FTS5/Vector.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import re
from typing import Any

from sqlalchemy import select

from src.data_platform.cleaner import make_doc_id
from src.domain.enums import DocumentGroup, LegalDomain
from src.nlp.classifier import LegalDocumentClassifier
from src.storage.models import DocumentSourceModel
from src.storage.repositories import LegalRepository, utc_now_iso

FOUR_TARGET_DOMAINS: tuple[str, ...] = (
    LegalDomain.CIVIL_LAW.value,
    LegalDomain.LABOR_LAW.value,
    LegalDomain.COMMERCIAL_LAW.value,
    LegalDomain.ENTERPRISE_LAW.value,
)

# Từ khóa hạt nhân của 4 lĩnh vực dùng để khám phá và tăng độ chính xác sàng lọc tiêu đề ngắn
FOUR_DOMAIN_DISCOVERY_KEYWORDS: tuple[str, ...] = (
    "dân sự",
    "hợp đồng",
    "bồi thường thiệt hại",
    "thừa kế",
    "giao dịch bảo đảm",
    "thế chấp",
    "lao động",
    "tiền lương",
    "thử việc",
    "bảo hiểm xã hội",
    "an toàn vệ sinh lao động",
    "việc làm",
    "công đoàn",
    "thương mại",
    "mua bán hàng hóa",
    "xúc tiến thương mại",
    "khuyến mại",
    "nhượng quyền thương mại",
    "xuất nhập khẩu",
    "logistics",
    "thương mại điện tử",
    "doanh nghiệp",
    "đăng ký doanh nghiệp",
    "hỗ trợ doanh nghiệp",
    "công ty cổ phần",
    "công ty trách nhiệm hữu hạn",
    "hợp tác xã",
    "cổ đông",
    "vốn điều lệ",
    "góp vốn",
    "phá sản",
    "đầu tư",
    "chứng khoán",
    "cạnh tranh",
    "bảo vệ quyền lợi người tiêu dùng",
    "quản lý ngoại thương",
    "trọng tài thương mại",
    "tố tụng dân sự",
    "thi hành án dân sự",
    "đấu thầu",
)

# Các cụm từ chuyên ngành ngoài phạm vi 4 lĩnh vực (y tế kỹ thuật, quốc phòng, giao thông, tần số vô tuyến...)
OUT_OF_SCOPE_TITLE_HINTS: tuple[str, ...] = (
    "quy chuẩn kỹ thuật quốc gia về amoni nitrat",
    "vật liệu nổ công nghiệp",
    "băng tần",
    "tần số vô tuyến điện",
    "an toàn thực phẩm thuộc phạm vi quản lý của ngành y tế",
    "dầu thực vật tinh chế",
    "sản phẩm sữa dạng lỏng",
    "phòng, chống rửa tiền",
    "chức năng, nhiệm vụ, quyền hạn và cơ cấu tổ chức của bộ",
    "bổ nhiệm lại",
    "khen thưởng",
)

_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9._-]+")


def slugify_portal(portal_name: str) -> str:
    """Chuyển tên cổng nguồn (`vbpl.vn`, `congbao.chinhphu.vn`) sang tên thư mục an toàn (`vbpl_vn`...)."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", (portal_name or "unknown").strip().lower()).strip("_")
    return cleaned or "unknown"


def safe_item_filename(item_id: str, ext: str) -> str:
    """Sinh tên tệp lưu trữ thô an toàn từ `item_id` và phần mở rộng."""
    clean_id = _SAFE_ID_RE.sub("_", (item_id or "item").strip()).strip("_.")[:96] or "item"
    clean_ext = ext.lstrip(".").lower() or "html"
    return f"{clean_id}.{clean_ext}"


@dataclass
class DiscoveredItem:
    """Bản ghi một mục văn bản phát hiện từ trang danh sách/tìm kiếm/sitemap trước khi tải toàn văn."""

    portal_name: str
    item_id: str
    title: str
    detail_url: str
    official_number: str = ""
    attributes_url: str | None = None
    diagram_url: str | None = None
    download_url: str | None = None
    issued_date: str | None = None
    effective_date: str | None = None
    expiry_date: str | None = None
    source_status: str = ""
    raw_doc_type: str = ""
    issuing_authority: str = ""
    lastmod: str | None = None
    query_keyword: str = ""
    discovered_at: str = field(default_factory=utc_now_iso)
    expected_doc_id: str = ""
    screening_status: str = "PENDING"
    matched_domains: list[str] = field(default_factory=list)
    matched_topics: list[str] = field(default_factory=list)
    predicted_doc_group: str = ""
    screening_score: float = 0.0
    screening_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> DiscoveredItem:
        allowed = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in raw.items() if k in allowed}
        return cls(**filtered)


class DiscoveryManifestStore:
    """Lưu trữ bền vững danh sách `ItemID` phát hiện, hàng đợi đã lọc và tệp toàn văn thô theo từng nguồn."""

    def __init__(self, base_dir: Path | str = Path("data/discovery")) -> None:
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def portal_dir(self, portal_name: str) -> Path:
        pdir = self.base_dir / slugify_portal(portal_name)
        pdir.mkdir(parents=True, exist_ok=True)
        return pdir

    def raw_dir(self, portal_name: str) -> Path:
        rdir = self.portal_dir(portal_name) / "raw"
        rdir.mkdir(parents=True, exist_ok=True)
        return rdir

    def load_discovered(self, portal_name: str) -> dict[str, DiscoveredItem]:
        """Đọc danh mục `discovered_items.json` đã lưu trước đó của một nguồn (khóa theo `item_id`)."""
        path = self.portal_dir(portal_name) / "discovered_items.json"
        if not path.is_file():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            items = payload.get("items", []) if isinstance(payload, dict) else payload
            return {
                str(x["item_id"]): DiscoveredItem.from_dict(x)
                for x in items
                if isinstance(x, dict) and x.get("item_id")
            }
        except (OSError, ValueError):
            return {}

    def save_stage_manifests(
        self,
        portal_name: str,
        all_items: Sequence[DiscoveredItem],
        accepted_items: Sequence[DiscoveredItem],
        rejected_items: Sequence[DiscoveredItem],
    ) -> dict[str, str]:
        """Ghi đầy đủ 3 tệp manifest (`discovered_items.json`, `accepted_queue.json`, `rejected_items.json`)."""
        pdir = self.portal_dir(portal_name)
        now = utc_now_iso()

        disc_path = pdir / "discovered_items.json"
        acc_path = pdir / "accepted_queue.json"
        rej_path = pdir / "rejected_items.json"

        disc_path.write_text(
            json.dumps(
                {
                    "portal_name": portal_name,
                    "updated_at": now,
                    "total_discovered": len(all_items),
                    "items": [i.to_dict() for i in all_items],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        acc_path.write_text(
            json.dumps(
                {
                    "portal_name": portal_name,
                    "updated_at": now,
                    "accepted_count": len(accepted_items),
                    "items": [i.to_dict() for i in accepted_items],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        rej_path.write_text(
            json.dumps(
                {
                    "portal_name": portal_name,
                    "updated_at": now,
                    "rejected_count": len(rejected_items),
                    "items": [i.to_dict() for i in rejected_items],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        return {
            "discovered_manifest": str(disc_path),
            "accepted_manifest": str(acc_path),
            "rejected_manifest": str(rej_path),
        }

    def save_raw_download(
        self,
        portal_name: str,
        item_id: str,
        raw_bytes: bytes,
        source_format: str,
        metadata: dict[str, Any],
    ) -> Path:
        """Lưu tệp toàn văn tải về cùng sidecar `.meta.json` vào `data/discovery/<portal>/raw/`."""
        rdir = self.raw_dir(portal_name)
        fname = safe_item_filename(item_id, source_format)
        fpath = rdir / fname
        fpath.write_bytes(raw_bytes)
        meta_path = rdir / f"{fpath.stem}.meta.json"
        meta_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return fpath

    def save_global_summary(self, summaries: Sequence[dict[str, Any]]) -> Path:
        """Lưu báo cáo tổng hợp đa nguồn tại `data/discovery/latest_discovery_summary.json`."""
        out = self.base_dir / "latest_discovery_summary.json"
        out.write_text(
            json.dumps(
                {
                    "generated_at": utc_now_iso(),
                    "sources_count": len(summaries),
                    "summaries": list(summaries),
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        return out


class LegalDiscoveryScreener:
    """Bộ sàng lọc danh sách `DiscoveredItem` trước khi tải toàn văn để tiết kiệm băng thông và giữ sạch kho 4 lĩnh vực."""

    def __init__(
        self,
        repository: LegalRepository | None = None,
        *,
        classifier: LegalDocumentClassifier | None = None,
        target_domains: Sequence[str] = FOUR_TARGET_DOMAINS,
        min_domain_confidence: float = 0.25,
        exclude_administrative: bool = True,
        skip_existing: bool = True,
        max_accept_per_source: int = 25,
    ) -> None:
        self.repository = repository
        self.classifier = classifier or LegalDocumentClassifier()
        self.target_domains = frozenset(target_domains)
        self.min_domain_confidence = float(min_domain_confidence)
        self.exclude_administrative = exclude_administrative
        self.skip_existing = skip_existing
        self.max_accept_per_source = max(1, int(max_accept_per_source))

    def _existing_urls_and_ids(self) -> tuple[set[str], set[str], set[str]]:
        if self.repository is None:
            return set(), set(), set()
        docs = self.repository.list_documents()
        doc_ids = {d.doc_id.upper() for d in docs}
        off_nums = {d.official_number.strip().upper() for d in docs if d.official_number}
        urls: set[str] = {d.primary_source_url.strip() for d in docs if d.primary_source_url}
        with self.repository.session() as s:
            for u in s.scalars(select(DocumentSourceModel.source_url)).all():
                if u:
                    urls.add(u.strip())
        return doc_ids, off_nums, urls

    def screen(
        self,
        items: Sequence[DiscoveredItem],
    ) -> tuple[list[DiscoveredItem], list[DiscoveredItem]]:
        """Chấm điểm, gán trạng thái sàng lọc và tách thành `(accepted_queue, rejected_or_skipped)`."""
        existing_ids, existing_nums, existing_urls = (
            self._existing_urls_and_ids() if self.skip_existing else (set(), set(), set())
        )
        candidates: list[DiscoveredItem] = []
        rejected: list[DiscoveredItem] = []
        seen_item_ids: set[str] = set()

        for raw_item in items:
            item = DiscoveredItem.from_dict(raw_item.to_dict())
            if item.item_id in seen_item_ids:
                continue
            seen_item_ids.add(item.item_id)

            prefix = slugify_portal(item.portal_name).split("_", 1)[0].upper()
            item.expected_doc_id = (
                make_doc_id(item.official_number)
                if item.official_number
                else make_doc_id("", f"{prefix}_{item.item_id}")
            )

            # 1. Kiểm tra đã nạp vào CSDL chưa
            if self.skip_existing and (
                item.expected_doc_id.upper() in existing_ids
                or (item.official_number and item.official_number.strip().upper() in existing_nums)
                or (item.detail_url and item.detail_url.strip() in existing_urls)
            ):
                item.screening_status = "SKIPPED_ALREADY_INDEXED"
                item.screening_reason = "Văn bản đã tồn tại trong CSDL quan hệ."
                rejected.append(item)
                continue

            low_title = (item.title or "").lower()
            if any(bad in low_title for bad in OUT_OF_SCOPE_TITLE_HINTS):
                item.screening_status = "SKIPPED_OUT_OF_DOMAIN"
                item.screening_reason = "Tiêu đề thuộc lĩnh vực kỹ thuật chuyên ngành ngoài 4 lĩnh vực mục tiêu."
                rejected.append(item)
                continue

            # 2. Phân loại nhanh bằng tiêu đề + số hiệu + cơ quan ban hành
            cls_res = self.classifier.classify(
                title=item.title,
                official_number=item.official_number,
                issuing_authority=item.issuing_authority,
                metadata={"raw_doc_type": item.raw_doc_type} if item.raw_doc_type else None,
                content=f"{item.title}\n{item.official_number}\n{item.query_keyword}",
            )
            item.predicted_doc_group = cls_res.doc_group.value
            if item.portal_name == "phapdien.moj.gov.vn":
                item.predicted_doc_group = DocumentGroup.HE_THONG_HOA_PHAP_DIEN.value
            elif item.portal_name in {"anle.toaan.gov.vn", "congbobanan.toaan.gov.vn", "dichvucong.gov.vn"}:
                item.predicted_doc_group = DocumentGroup.TAI_LIEU_THAM_KHAO.value

            if (
                self.exclude_administrative
                and item.predicted_doc_group == DocumentGroup.VAN_BAN_HANH_CHINH.value
            ):
                item.screening_status = "SKIPPED_ADMIN_DOC"
                item.screening_reason = "Văn bản hành chính cá biệt, không phải quy phạm chung hoặc hợp nhất."
                rejected.append(item)
                continue

            matched_doms = [
                d.domain.value
                for d in cls_res.domains
                if d.domain.value in self.target_domains and d.confidence >= self.min_domain_confidence
            ]
            kw_hits = sum(1 for kw in FOUR_DOMAIN_DISCOVERY_KEYWORDS if kw in low_title)
            top_conf = max((d.confidence for d in cls_res.domains if d.domain.value in self.target_domains), default=0.0)
            score = round(top_conf + min(0.35, kw_hits * 0.12), 4)
            item.screening_score = score
            item.matched_domains = matched_doms
            item.matched_topics = [t.topic_code for t in cls_res.topics[:4]]

            if not matched_doms and kw_hits == 0:
                item.screening_status = "SKIPPED_OUT_OF_DOMAIN"
                item.screening_reason = "Không khớp từ khóa và ngưỡng tin cậy của 4 lĩnh vực (Dân sự, Lao động, Thương mại, Doanh nghiệp)."
                rejected.append(item)
                continue

            if not item.matched_domains and cls_res.primary_domain is not None:
                item.matched_domains = [cls_res.primary_domain.value]
            item.screening_status = "ACCEPTED"
            item.screening_reason = (
                f"Khớp lĩnh vực {', '.join(item.matched_domains)} (điểm sàng lọc={score:.2f})."
            )
            candidates.append(item)

        # Ưu tiên các văn bản có điểm khớp lĩnh vực cao nhất và mới nhất vào hàng đợi tải toàn văn đợt này
        candidates.sort(key=lambda x: (x.screening_score, x.lastmod or "", x.issued_date or ""), reverse=True)
        accepted = candidates[: self.max_accept_per_source]
        deferred = candidates[self.max_accept_per_source :]
        for d_item in deferred:
            d_item.screening_status = "DEFERRED_BATCH_LIMIT"
            d_item.screening_reason = f"Đạt tiêu chuẩn nhưng hoãn sang chu kỳ sau (giới hạn {self.max_accept_per_source} mục/lượt)."
            rejected.append(d_item)

        return accepted, rejected
