"""Connector đồng bộ có kiểm soát từ CSDL Quốc gia về Văn bản pháp luật (`vbpl.vn`).

Hỗ trợ bóc tách bộ 3 trang chuẩn cho mỗi `ItemID`:
1. `vbpq-toanvan.aspx` (Toàn văn văn bản)
2. `vbpq-thuoctinh.aspx` (Bảng thuộc tính pháp lý chính thức: Số ký hiệu, Ngày ban hành, Ngày có hiệu lực, Tình trạng hiệu lực...)
3. `vbpq-luocdo.aspx` (Lược đồ quan hệ sửa đổi, bổ sung, thay thế, bãi bỏ, hướng dẫn, hợp nhất)
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from bs4 import BeautifulSoup

from src.data_platform.cleaner import make_doc_id
from src.data_platform.connectors.base import FetchedDocumentItem, PoliteHttpConnector
from src.domain.enums import RelationType
from src.storage.repositories import utc_now_iso

_DATE_DMY_RE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
_NUMBER_IN_TEXT_RE = re.compile(r"\b([0-9]+(?:/[0-9]{4})?/[A-ZĐa-zđ0-9\-]+)\b")

_DIAGRAM_SECTION_MAP: tuple[tuple[str, RelationType, str], ...] = (
    ("văn bản bị sửa đổi", RelationType.AMENDS, "outgoing"),
    ("văn bản sửa đổi, bổ sung", RelationType.AMENDS, "incoming"),
    ("văn bản bị thay thế", RelationType.REPLACES, "outgoing"),
    ("văn bản thay thế", RelationType.REPLACES, "incoming"),
    ("văn bản bị bãi bỏ", RelationType.REPEALS, "outgoing"),
    ("văn bản bãi bỏ", RelationType.REPEALS, "incoming"),
    ("văn bản quy định chi tiết", RelationType.GUIDES, "incoming"),
    ("văn bản được hướng dẫn", RelationType.GUIDES, "outgoing"),
    ("văn bản hợp nhất", RelationType.CONSOLIDATES, "incoming"),
    ("văn bản được hợp nhất", RelationType.CONSOLIDATES, "outgoing"),
)

def _dmy_to_iso(raw: str) -> str | None:
    m = _DATE_DMY_RE.search(raw or "")
    if not m:
        return None
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return f"{y:04d}-{mo:02d}-{d:02d}"


def parse_vbpl_attributes_html(html: str) -> dict[str, Any]:
    """Bóc tách bảng thuộc tính chính thức trên trang `vbpq-thuoctinh.aspx` của VBPL."""
    soup = BeautifulSoup(html or "", "html.parser")
    meta: dict[str, Any] = {}
    cells = [" ".join(td.get_text(" ", strip=True).split()) for td in soup.find_all(["td", "th"])]
    for idx, label in enumerate(cells[:-1]):
        low = label.lower().rstrip(":")
        val = cells[idx + 1].strip()
        if not val:
            continue
        if "số ký hiệu" in low and "official_number" not in meta:
            meta["official_number"] = val
        elif "loại văn bản" in low and "raw_doc_type" not in meta:
            meta["raw_doc_type"] = val
        elif "cơ quan ban hành" in low and "issuing_authority" not in meta:
            meta["issuing_authority"] = val
        elif "người ký" in low and "signer_name" not in meta:
            meta["signer_name"] = val
        elif "ngày ban hành" in low and "issued_date" not in meta:
            if iso := _dmy_to_iso(val):
                meta["issued_date"] = iso
        elif "ngày có hiệu lực" in low and "effective_date" not in meta:
            if iso := _dmy_to_iso(val):
                meta["effective_date"] = iso
        elif "ngày hết hiệu lực" in low and "expiry_date" not in meta:
            if iso := _dmy_to_iso(val):
                meta["expiry_date"] = iso
        elif ("tình trạng hiệu lực" in low or low == "tình trạng") and "source_status" not in meta:
            meta["source_status"] = val.removeprefix("Tình trạng hiệu lực:").strip()
        elif "trích yếu" in low and "title" not in meta:
            meta["title"] = val
    return meta


def parse_vbpl_diagram_html(html: str, current_doc_id: str) -> list[dict[str, str]]:
    """Bóc tách các mục quan hệ văn bản trên trang `vbpq-luocdo.aspx` của VBPL."""
    soup = BeautifulSoup(html or "", "html.parser")
    relations: list[dict[str, str]] = []
    for block in soup.find_all(["div", "section", "tr", "li"]):
        heading_el = block.find(["h3", "h4", "strong", "b", "span", "td"])
        if not heading_el:
            continue
        heading_txt = " ".join(heading_el.get_text(" ", strip=True).lower().split())
        matched_rule = next((r for r in _DIAGRAM_SECTION_MAP if r[0] in heading_txt), None)
        if matched_rule is None:
            continue
        _, rel_type, direction = matched_rule
        for anchor in block.find_all("a"):
            link_txt = " ".join(anchor.get_text(" ", strip=True).split())
            m_num = _NUMBER_IN_TEXT_RE.search(link_txt)
            if not m_num:
                continue
            other_num = m_num.group(1)
            other_id = make_doc_id(other_num)
            if other_id == current_doc_id:
                continue
            src_id, tgt_id = (current_doc_id, other_id) if direction == "outgoing" else (other_id, current_doc_id)
            entry = {
                "source_doc_id": src_id,
                "target_doc_id": tgt_id,
                "relation_type": rel_type.value,
                "target_official_number": other_num,
                "evidence_text": link_txt[:240],
            }
            if entry not in relations:
                relations.append(entry)
    return relations


class VBPLConnector(PoliteHttpConnector):
    """Đồng bộ danh sách `item_ids` được chỉ định từ cổng `vbpl.vn`."""

    portal_name = "vbpl.vn"

    def __init__(
        self,
        item_ids: Sequence[str | int],
        *,
        base_url: str = "https://vbpl.vn/TW/Pages",
        fetch_attributes: bool = True,
        fetch_diagram: bool = True,
        doc_id_overrides: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.item_ids = [str(i).strip() for i in item_ids if str(i).strip()]
        self.base_url = base_url.rstrip("/")
        self.fetch_attributes = fetch_attributes
        self.fetch_diagram = fetch_diagram
        self.doc_id_overrides = dict(doc_id_overrides or {})

    def fetch_items(self) -> list[FetchedDocumentItem]:
        items: list[FetchedDocumentItem] = []
        with self._open_client() as client:
            for item_id in self.item_ids:
                full_url = f"{self.base_url}/vbpq-toanvan.aspx?ItemID={item_id}"
                full_resp = self._get(client, full_url)

                meta: dict[str, Any] = {"vbpl_item_id": item_id}
                if self.fetch_attributes:
                    attr_url = f"{self.base_url}/vbpq-thuoctinh.aspx?ItemID={item_id}"
                    attr_resp = self._get(client, attr_url)
                    meta.update(parse_vbpl_attributes_html(attr_resp.text))

                doc_id = self.doc_id_overrides.get(item_id) or (
                    make_doc_id(meta["official_number"]) if meta.get("official_number") else f"VBPL_{item_id}"
                )

                relations: list[dict[str, str]] = []
                if self.fetch_diagram:
                    diag_url = f"{self.base_url}/vbpq-luocdo.aspx?ItemID={item_id}"
                    diag_resp = self._get(client, diag_url)
                    relations = parse_vbpl_diagram_html(diag_resp.text, doc_id)

                items.append(
                    FetchedDocumentItem(
                        source_url=full_url,
                        source_portal=self.portal_name,
                        raw_bytes=full_resp.content,
                        filename=f"vbpl_{item_id}.html",
                        source_format="html",
                        doc_id=doc_id,
                        metadata=meta,
                        relations=relations,
                        collected_at=utc_now_iso(),
                    )
                )
        return items