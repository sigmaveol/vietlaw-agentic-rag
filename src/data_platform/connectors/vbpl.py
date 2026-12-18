"""Connector tự động khám phá & đồng bộ có kiểm soát từ CSDL Quốc gia về Văn bản pháp luật (`vbpl.vn`).

Hỗ trợ song song 2 chế độ tương thích hoàn toàn:
1. **Chế độ tự động khám phá 2026 (`Auto-Discovery`, tuân thủ `vbpl.vn/robots.txt`)**:
   - Đọc `Sitemap` chính thức được khai báo trong `robots.txt` (`https://vbpl.vn/sitemap/1.xml` — văn bản Trung ương)
     hoặc các trang danh mục HTML công khai (`/van-ban/...`), bóc tách danh sách `ItemID` + tiêu đề + số hiệu.
   - Bóc tách toàn văn HTML ngữ nghĩa (`<p class="prov-article">`, `<p class="prov-clause">`, bảng biểu) và siêu dữ liệu
     Schema.org `Legislation` (`JSON-LD`) từ luồng Next.js App Router SSR tại `/van-ban/chi-tiet/<slug>--<uuid>`
     mà tuyệt đối không gọi các đường dẫn bị `robots.txt` từ chối (`/api/`, `/Pages/`).
2. **Chế độ truyền thống theo `item_ids` chỉ định (`vbpq-toanvan.aspx`, `vbpq-thuoctinh.aspx`, `vbpq-luocdo.aspx`)**:
   - Phục vụ đồng bộ theo mã số cũ và giữ tương thích ngược 100% với các bộ kiểm thử hiện có.
"""
from __future__ import annotations

from collections.abc import Sequence
import json
import re
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from src.data_platform.cleaner import make_doc_id
from src.data_platform.connectors.base import FetchedDocumentItem, PoliteHttpConnector
from src.data_platform.discovery import DiscoveredItem
from src.domain.enums import RelationType
from src.storage.repositories import utc_now_iso

DEFAULT_VBPL_SITEMAP_URLS: tuple[str, ...] = (
    "https://vbpl.vn/sitemap/1.xml",
)

_DATE_DMY_RE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
_DATE_ISO_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_NUMBER_IN_TEXT_RE = re.compile(r"\b([0-9]+(?:/[0-9]{4})?/[A-ZĐa-zđ0-9\-]+)\b")
_LEGACY_ITEM_ID_URL_RE = re.compile(r"[?&]ItemID=(\d+)", re.IGNORECASE)
_MODERN_CHI_TIET_RE = re.compile(r"/van-ban/chi-tiet/([^/?#]+)", re.IGNORECASE)
_SLUG_SO_YEAR_RE = re.compile(r"(?:^|-)so-(\d+)-(\d{4})-([a-z0-9-]+)$", re.IGNORECASE)
_SLUG_SO_NOYEAR_RE = re.compile(r"(?:^|-)so-(\d+)-([a-z0-9-]+)$", re.IGNORECASE)
_SITEMAP_URL_BLOCK_RE = re.compile(
    r"<url>\s*<loc>([^<]+)</loc>(?:\s*<lastmod>([^<]+)</lastmod>)?",
    re.IGNORECASE,
)
_NEXT_F_PUSH_RE = re.compile(r"self\.__next_f\.push\(\[\d+,\s*(\"(?:\\.|[^\"\\])*\")\]\)", re.DOTALL)

# Bảng khôi phục dấu tiếng Việt cho các cụm từ pháp lý chuẩn trong URL slug của Sitemap VBPL
_SLUG_PHRASE_RESTORATIONS: tuple[tuple[str, str], ...] = (
    ("van-ban-hop-nhat", "Văn bản hợp nhất"),
    ("nghi-dinh", "Nghị định"),
    ("thong-tu-lien-tich", "Thông tư liên tịch"),
    ("thong-tu", "Thông tư"),
    ("quyet-dinh", "Quyết định"),
    ("nghi-quyet", "Nghị quyết"),
    ("phap-lenh", "Pháp lệnh"),
    ("bo-luat-dan-su", "Bộ luật Dân sự"),
    ("bo-luat-lao-dong", "Bộ luật Lao động"),
    ("luat-doanh-nghiep", "Luật Doanh nghiệp"),
    ("luat-thuong-mai", "Luật Thương mại"),
    ("bo-luat", "Bộ luật"),
    ("an-toan-ve-sinh-lao-dong", "an toàn vệ sinh lao động"),
    ("bao-hiem-xa-hoi", "bảo hiểm xã hội"),
    ("bao-hiem-that-nghiep", "bảo hiểm thất nghiệp"),
    ("hop-dong-lao-dong", "hợp đồng lao động"),
    ("giao-dich-bao-dam", "giao dịch bảo đảm"),
    ("boi-thuong-thiet-hai", "bồi thường thiệt hại"),
    ("xuc-tien-thuong-mai", "xúc tiến thương mại"),
    ("nhuong-quyen-thuong-mai", "nhượng quyền thương mại"),
    ("thuong-mai-dien-tu", "thương mại điện tử"),
    ("mua-ban-hang-hoa", "mua bán hàng hóa"),
    ("xuat-nhap-khau", "xuất nhập khẩu"),
    ("dang-ky-doanh-nghiep", "đăng ký doanh nghiệp"),
    ("cong-ty-co-phan", "công ty cổ phần"),
    ("cong-ty-trach-nhiem-huu-han", "công ty trách nhiệm hữu hạn"),
    ("von-dieu-le", "vốn điều lệ"),
    ("bo-cong-thuong", "Bộ Công Thương"),
    ("bo-lao-dong", "Bộ Lao động"),
    ("bo-ke-hoach-va-dau-tu", "Bộ Kế hoạch và Đầu tư"),
    ("bo-tai-chinh", "Bộ Tài chính"),
    ("bo-tu-phap", "Bộ Tư pháp"),
    ("chinh-phu", "Chính phủ"),
    ("quoc-hoi", "Quốc hội"),
    ("dan-su", "dân sự"),
    ("hop-dong", "hợp đồng"),
    ("thua-ke", "thừa kế"),
    ("the-chap", "thế chấp"),
    ("lao-dong", "lao động"),
    ("tien-luong", "tiền lương"),
    ("thu-viec", "thử việc"),
    ("viec-lam", "việc làm"),
    ("cong-doan", "công đoàn"),
    ("thuong-mai", "thương mại"),
    ("hang-hoa", "hàng hóa"),
    ("khuyen-mai", "khuyến mại"),
    ("xuat-khau", "xuất khẩu"),
    ("nhap-khau", "nhập khẩu"),
    ("doanh-nghiep", "doanh nghiệp"),
    ("co-dong", "cổ đông"),
    ("gop-von", "góp vốn"),
    ("pha-san", "phá sản"),
    ("dau-tu", "đầu tư"),
    ("quy-chuan-ky-thuat-quoc-gia", "quy chuẩn kỹ thuật quốc gia"),
    ("amoni-nitrat", "amoni nitrat"),
    ("vat-lieu-no-cong-nghiep", "vật liệu nổ công nghiệp"),
    ("bang-tan", "băng tần"),
    ("tan-so-vo-tuyen-dien", "tần số vô tuyến điện"),
    ("san-pham-sua-dang-long", "sản phẩm sữa dạng lỏng"),
    ("dau-thuc-vat-tinh-che", "dầu thực vật tinh chế"),
    ("phong-chong-rua-tien", "phòng, chống rửa tiền"),
)

_SLUG_4DOMAIN_TOKENS: tuple[str, ...] = (
    "dan-su",
    "hop-dong",
    "boi-thuong-thiet-hai",
    "thua-ke",
    "giao-dich-bao-dam",
    "lao-dong",
    "tien-luong",
    "viec-lam",
    "bao-hiem-xa-hoi",
    "cong-doan",
    "thuong-mai",
    "mua-ban-hang-hoa",
    "hang-hoa",
    "xuc-tien-thuong-mai",
    "khuyen-mai",
    "xuat-nhap-khau",
    "logistics",
    "doanh-nghiep",
    "dang-ky-doanh-nghiep",
    "cong-ty-co-phan",
    "co-dong",
    "von-dieu-le",
    "gop-von",
    "pha-san",
)

_SLUG_NOISE_TOKENS: tuple[str, ...] = (
    "quy-chuan-ky-thuat-quoc-gia",
    "amoni-nitrat",
    "vat-lieu-no",
    "bang-tan",
    "tan-so-vo-tuyen",
    "san-pham-sua",
    "dau-thuc-vat",
    "an-toan-thuc-pham-thuoc-pham-vi-quan-ly-cua-nganh-y-te",
)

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
        m_iso = _DATE_ISO_RE.search(raw or "")
        return m_iso.group(1) if m_iso else None
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return f"{y:04d}-{mo:02d}-{d:02d}"


def _format_agency_code(raw_code: str) -> str:
    code = raw_code.upper()
    code = re.sub(r"\bND-CP\b", "NĐ-CP", code)
    code = re.sub(r"\bQD-", "QĐ-", code)
    code = re.sub(r"-TTG\b", "-TTg", code)
    return code


def reconstruct_hint_from_vbpl_slug(detail_url: str) -> tuple[str, str, str, bool]:
    """Khôi phục `(item_id, title_hint, official_number, has_domain_hint)` từ URL `/van-ban/chi-tiet/<slug>--<uuid>`."""
    parsed = urlparse(detail_url)
    tail = parsed.path.rstrip("/").rsplit("/", 1)[-1]
    if "--" in tail:
        slug_part, item_id = tail.rsplit("--", 1)
    else:
        slug_part, item_id = tail, tail

    low_slug = slug_part.lower()
    official_number = ""
    if m_yr := _SLUG_SO_YEAR_RE.search(low_slug):
        official_number = f"{m_yr.group(1)}/{m_yr.group(2)}/{_format_agency_code(m_yr.group(3))}"
    elif m_no := _SLUG_SO_NOYEAR_RE.search(low_slug):
        official_number = f"{m_no.group(1)}/{_format_agency_code(m_no.group(2))}"

    restored = low_slug
    for ascii_tok, vi_phrase in _SLUG_PHRASE_RESTORATIONS:
        restored = re.sub(rf"(?:^|(?<=-)){re.escape(ascii_tok)}(?=-|$)", vi_phrase, restored)
    title_hint = " ".join(restored.replace("-", " ").split())
    if official_number and official_number.lower() not in title_hint.lower():
        title_hint = f"{title_hint} số {official_number}".strip()

    has_domain = any(tok in low_slug for tok in _SLUG_4DOMAIN_TOKENS) and not any(
        bad in low_slug for bad in _SLUG_NOISE_TOKENS
    )
    return item_id, title_hint, official_number, has_domain


def parse_vbpl_sitemap_xml(
    xml_text: str,
    *,
    portal_name: str = "vbpl.vn",
    max_items: int = 60,
) -> list[DiscoveredItem]:
    """Đọc `sitemap/*.xml` của VBPL, ưu tiên các URL khớp tín hiệu 4 lĩnh vực và mới cập nhật nhất."""
    domain_hits: list[DiscoveredItem] = []
    other_hits: list[DiscoveredItem] = []
    seen_ids: set[str] = set()
    now_ts = utc_now_iso()

    for m in _SITEMAP_URL_BLOCK_RE.finditer(xml_text or ""):
        loc = m.group(1).strip()
        lastmod = (m.group(2) or "").strip() or None
        if "/van-ban/chi-tiet/" not in loc:
            continue
        item_id, title_hint, official_num, has_domain = reconstruct_hint_from_vbpl_slug(loc)
        if not item_id or item_id in seen_ids:
            continue
        seen_ids.add(item_id)
        disc = DiscoveredItem(
            portal_name=portal_name,
            item_id=item_id,
            title=title_hint,
            official_number=official_num,
            detail_url=loc,
            lastmod=lastmod,
            discovered_at=now_ts,
        )
        if has_domain:
            domain_hits.append(disc)
        elif len(other_hits) < max_items:
            other_hits.append(disc)

    domain_hits.sort(key=lambda x: x.lastmod or "", reverse=True)
    other_hits.sort(key=lambda x: x.lastmod or "", reverse=True)

    domain_quota = max(1, int(max_items * 0.75))
    selected = domain_hits[:domain_quota]
    remaining = max(0, max_items - len(selected))
    selected.extend(other_hits[:remaining])
    if len(selected) < max_items and len(domain_hits) > domain_quota:
        selected.extend(domain_hits[domain_quota : domain_quota + (max_items - len(selected))])
    return selected[:max_items]


def parse_vbpl_listing_html(
    html: str,
    base_url: str,
    *,
    portal_name: str = "vbpl.vn",
    legacy_pages_base: str = "https://vbpl.vn/TW/Pages",
    max_items: int = 60,
) -> list[DiscoveredItem]:
    """Bóc tách danh sách `DiscoveredItem` từ trang danh mục/tìm kiếm HTML của VBPL (cả URL mới lẫn `ItemID=` cũ)."""
    soup = BeautifulSoup(html or "", "html.parser")
    results: list[DiscoveredItem] = []
    seen_ids: set[str] = set()
    now_ts = utc_now_iso()

    for anchor in soup.find_all("a", href=True):
        if len(results) >= max_items:
            break
        href = anchor["href"].strip()
        full_url = urljoin(base_url, href)
        anchor_text = " ".join(anchor.get_text(" ", strip=True).split())

        if m_legacy := _LEGACY_ITEM_ID_URL_RE.search(full_url):
            item_id = m_legacy.group(1)
            if item_id in seen_ids or len(anchor_text) < 6:
                continue
            seen_ids.add(item_id)
            m_num = _NUMBER_IN_TEXT_RE.search(anchor_text)
            results.append(
                DiscoveredItem(
                    portal_name=portal_name,
                    item_id=item_id,
                    title=anchor_text,
                    official_number=m_num.group(1) if m_num else "",
                    detail_url=f"{legacy_pages_base.rstrip('/')}/vbpq-toanvan.aspx?ItemID={item_id}",
                    attributes_url=f"{legacy_pages_base.rstrip('/')}/vbpq-thuoctinh.aspx?ItemID={item_id}",
                    diagram_url=f"{legacy_pages_base.rstrip('/')}/vbpq-luocdo.aspx?ItemID={item_id}",
                    discovered_at=now_ts,
                )
            )
        elif _MODERN_CHI_TIET_RE.search(full_url):
            item_id, slug_title, slug_num, _ = reconstruct_hint_from_vbpl_slug(full_url)
            if not item_id or item_id in seen_ids:
                continue
            seen_ids.add(item_id)
            title = anchor_text if len(anchor_text) >= 10 else slug_title
            m_num = _NUMBER_IN_TEXT_RE.search(title)
            results.append(
                DiscoveredItem(
                    portal_name=portal_name,
                    item_id=item_id,
                    title=title,
                    official_number=m_num.group(1) if m_num else slug_num,
                    detail_url=full_url,
                    discovered_at=now_ts,
                )
            )
    return results


def parse_vbpl_nextjs_ssr(raw_html: str, *, fallback_title: str = "") -> tuple[bytes, dict[str, Any]]:
    """Giải mã trang chi tiết Next.js App Router SSR của `vbpl.vn` thành HTML `#toanvancontent` sạch và siêu dữ liệu."""
    meta: dict[str, Any] = {}
    soup = BeautifulSoup(raw_html or "", "html.parser")

    # 1. Đọc Schema.org Legislation JSON-LD từ DOM ngoài (nếu có)
    jsonld_candidates: list[str] = [
        sc.get_text(strip=True)
        for sc in soup.find_all("script", attrs={"type": "application/ld+json"})
        if sc.get_text(strip=True)
    ]

    # 2. Giải mã toàn bộ các mảnh chuỗi RSC `self.__next_f.push([1, "..."])`
    decoded_chunks: list[str] = []
    for m in _NEXT_F_PUSH_RE.finditer(raw_html or ""):
        try:
            chunk_str = json.loads(m.group(1))
            if isinstance(chunk_str, str):
                decoded_chunks.append(chunk_str)
        except ValueError:
            continue
    decoded_rsc = "".join(decoded_chunks)

    # Tìm thêm chuỗi JSON-LD Legislation nhúng bên trong payload RSC
    for m_ld in re.finditer(r"\{\"@context\":\"https://schema\.org\",\"@type\":\"Legislation\".*?\}(?=\"\})", decoded_rsc):
        jsonld_candidates.append(m_ld.group(0))
    for m_ld2 in re.finditer(r"\{\"@context\":\"https://schema\.org\",\"@type\":\"Legislation\"[^<>]+?\}\}", decoded_rsc):
        jsonld_candidates.append(m_ld2.group(0))

    for raw_ld in jsonld_candidates:
        try:
            ld = json.loads(raw_ld)
        except ValueError:
            continue
        if not isinstance(ld, dict) or ld.get("@type") != "Legislation":
            continue
        if ld.get("name") and not meta.get("title"):
            meta["title"] = " ".join(str(ld["name"]).split())
        if ld.get("legislationIdentifier") and not meta.get("official_number"):
            meta["official_number"] = str(ld["legislationIdentifier"]).strip()
        if ld.get("legislationType") and not meta.get("raw_doc_type"):
            meta["raw_doc_type"] = str(ld["legislationType"]).strip()
        if ld.get("legislationDate") and not meta.get("issued_date"):
            if iso_d := _dmy_to_iso(str(ld["legislationDate"])):
                meta["issued_date"] = iso_d
        force = str(ld.get("legislationLegalForce") or "").strip()
        if force and not meta.get("source_status"):
            if force == "InForce":
                meta["source_status"] = "Còn hiệu lực"
            elif force == "NotInForce":
                meta["source_status"] = "Hết hiệu lực"
            elif force == "PartiallyInForce":
                meta["source_status"] = "Hết hiệu lực một phần"
        passed_by = ld.get("legislationPassedBy")
        if isinstance(passed_by, dict) and passed_by.get("name") and not meta.get("issuing_authority"):
            meta["issuing_authority"] = str(passed_by["name"]).strip()

    if not meta.get("title") and soup.title and soup.title.string:
        raw_t = " ".join(soup.title.string.split())
        meta["title"] = raw_t.split("|")[0].strip()

    # 3. Quét thêm ngày có hiệu lực / ngày hết hiệu lực nếu xuất hiện tường minh trong dữ liệu SSR
    for key_pat, target_field in (
        (r"(?:\"effectiveDate\"|\"ngayCoHieuLuc\"|Ngày có hiệu lực)\s*:?\s*\"?([0-9]{1,2}/[0-9]{1,2}/[0-9]{4}|[0-9]{4}-[0-9]{2}-[0-9]{2})", "effective_date"),
        (r"(?:\"expiryDate\"|\"ngayHetHieuLuc\"|Ngày hết hiệu lực)\s*:?\s*\"?([0-9]{1,2}/[0-9]{1,2}/[0-9]{4}|[0-9]{4}-[0-9]{2}-[0-9]{2})", "expiry_date"),
        (r"(?:\"issuedDate\"|\"ngayBanHanh\"|Ngày ban hành)\s*:?\s*\"?([0-9]{1,2}/[0-9]{1,2}/[0-9]{4}|[0-9]{4}-[0-9]{2}-[0-9]{2})", "issued_date"),
    ):
        if not meta.get(target_field):
            m_dt = re.search(key_pat, decoded_rsc or raw_html, flags=re.IGNORECASE)
            if m_dt:
                if iso_val := _dmy_to_iso(m_dt.group(1)):
                    meta[target_field] = iso_val

    # 4. Bóc tách vùng HTML toàn văn pháp luật từ luồng RSC (chứa <body...>...</body> hoặc <p class="prov-...">)
    if soup.select_one("#toanvancontent") is not None:
        return (raw_html or "").encode("utf-8"), meta

    body_html = ""
    for chunk_str in decoded_chunks:
        if ("prov-article" in chunk_str or "Điều 1" in chunk_str) and ("<p" in chunk_str or "<body" in chunk_str):
            inner_soup = BeautifulSoup(chunk_str, "html.parser")
            body_el = inner_soup.body or inner_soup
            candidate = body_el.decode_contents().strip()
            if len(candidate) > len(body_html):
                body_html = candidate

    if not body_html and decoded_rsc:
        m_body = re.search(r"<body[^>]*>(.*?)</body>", decoded_rsc, flags=re.IGNORECASE | re.DOTALL)
        if m_body and ("Điều " in m_body.group(1) or "prov-" in m_body.group(1)):
            body_html = m_body.group(1).strip()

    if not body_html:
        prov_tags = re.findall(r"<p\s+class=\"prov-[^\"]+\"[^>]*>.*?</p>", decoded_rsc, flags=re.DOTALL)
        if prov_tags:
            body_html = "\n".join(prov_tags)

    if not body_html:
        return (raw_html or "").encode("utf-8"), meta

    safe_title = meta.get("title") or fallback_title
    clean_doc = (
        "<!DOCTYPE html>\n"
        "<html lang=\"vi\">\n"
        "<head><meta charset=\"utf-8\"><title>"
        f"{safe_title}"
        "</title></head>\n"
        "<body>\n"
        "<div id=\"toanvancontent\">\n"
        f"{body_html}\n"
        "</div>\n"
        "</body>\n"
        "</html>\n"
    )
    return clean_doc.encode("utf-8"), meta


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
    """Tự động khám phá danh sách `ItemID` từ Sitemap/Danh mục VBPL hoặc đồng bộ danh sách `item_ids` chỉ định."""

    portal_name = "vbpl.vn"

    def __init__(
        self,
        item_ids: Sequence[str | int] = (),
        *,
        sitemap_urls: Sequence[str] = DEFAULT_VBPL_SITEMAP_URLS,
        listing_urls: Sequence[str] = (),
        base_url: str = "https://vbpl.vn/TW/Pages",
        fetch_attributes: bool = True,
        fetch_diagram: bool = True,
        doc_id_overrides: dict[str, str] | None = None,
        max_items: int = 60,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.item_ids = [str(i).strip() for i in item_ids if str(i).strip()]
        self.sitemap_urls = [u.strip() for u in sitemap_urls if u.strip()]
        self.listing_urls = [u.strip() for u in listing_urls if u.strip()]
        self.base_url = base_url.rstrip("/")
        self.fetch_attributes = fetch_attributes
        self.fetch_diagram = fetch_diagram
        self.doc_id_overrides = dict(doc_id_overrides or {})
        self.max_items = max(1, int(max_items))

    def _item_from_explicit_id(self, raw_id: str) -> DiscoveredItem:
        if raw_id.startswith(("http://", "https://")):
            uid, title_hint, off_num, _ = reconstruct_hint_from_vbpl_slug(raw_id)
            return DiscoveredItem(
                portal_name=self.portal_name,
                item_id=uid,
                title=title_hint,
                official_number=off_num,
                detail_url=raw_id,
                discovered_at=utc_now_iso(),
            )
        if "--" in raw_id:
            url = f"https://vbpl.vn/van-ban/chi-tiet/{raw_id.lstrip('/')}"
            uid, title_hint, off_num, _ = reconstruct_hint_from_vbpl_slug(url)
            return DiscoveredItem(
                portal_name=self.portal_name,
                item_id=uid,
                title=title_hint,
                official_number=off_num,
                detail_url=url,
                discovered_at=utc_now_iso(),
            )
        return DiscoveredItem(
            portal_name=self.portal_name,
            item_id=raw_id,
            title=f"VBPL ItemID {raw_id}",
            detail_url=f"{self.base_url}/vbpq-toanvan.aspx?ItemID={raw_id}",
            attributes_url=f"{self.base_url}/vbpq-thuoctinh.aspx?ItemID={raw_id}" if self.fetch_attributes else None,
            diagram_url=f"{self.base_url}/vbpq-luocdo.aspx?ItemID={raw_id}" if self.fetch_diagram else None,
            discovered_at=utc_now_iso(),
        )

    def discover(self) -> list[DiscoveredItem]:
        """Tự động khám phá danh sách `DiscoveredItem` từ `listing_urls` và `sitemap_urls` (hoặc từ `item_ids`)."""
        if self.item_ids:
            return [self._item_from_explicit_id(i) for i in self.item_ids]

        discovered: list[DiscoveredItem] = []
        seen_ids: set[str] = set()
        with self._open_client() as client:
            for list_url in self.listing_urls:
                if len(discovered) >= self.max_items:
                    return discovered[: self.max_items]
                resp = self._get(client, list_url)
                for it in parse_vbpl_listing_html(
                    resp.text,
                    list_url,
                    portal_name=self.portal_name,
                    legacy_pages_base=self.base_url,
                    max_items=self.max_items - len(discovered),
                ):
                    if it.item_id not in seen_ids:
                        seen_ids.add(it.item_id)
                        discovered.append(it)

            for sm_url in self.sitemap_urls:
                if len(discovered) >= self.max_items:
                    break
                resp = self._get(client, sm_url)
                for it in parse_vbpl_sitemap_xml(
                    resp.text,
                    portal_name=self.portal_name,
                    max_items=self.max_items - len(discovered),
                ):
                    if it.item_id not in seen_ids:
                        seen_ids.add(it.item_id)
                        discovered.append(it)

        return discovered[: self.max_items]

    def _fetch_single_with_client(self, client: Any, item: DiscoveredItem) -> FetchedDocumentItem:
        is_legacy = "vbpq-toanvan.aspx" in item.detail_url or (
            item.item_id.isdigit() and "/van-ban/chi-tiet/" not in item.detail_url
        )
        if is_legacy:
            full_url = item.detail_url or f"{self.base_url}/vbpq-toanvan.aspx?ItemID={item.item_id}"
            full_resp = self._get(client, full_url)
            meta: dict[str, Any] = {"vbpl_item_id": item.item_id}
            if item.title and not item.title.startswith("VBPL ItemID "):
                meta["title"] = item.title
            if self.fetch_attributes:
                attr_url = item.attributes_url or f"{self.base_url}/vbpq-thuoctinh.aspx?ItemID={item.item_id}"
                attr_resp = self._get(client, attr_url)
                meta.update(parse_vbpl_attributes_html(attr_resp.text))

            doc_id = self.doc_id_overrides.get(item.item_id) or (
                make_doc_id(meta["official_number"]) if meta.get("official_number") else f"VBPL_{item.item_id}"
            )

            relations: list[dict[str, str]] = []
            if self.fetch_diagram:
                diag_url = item.diagram_url or f"{self.base_url}/vbpq-luocdo.aspx?ItemID={item.item_id}"
                diag_resp = self._get(client, diag_url)
                relations = parse_vbpl_diagram_html(diag_resp.text, doc_id)

            return FetchedDocumentItem(
                source_url=full_url,
                source_portal=self.portal_name,
                raw_bytes=full_resp.content,
                filename=f"vbpl_{item.item_id}.html",
                source_format="html",
                doc_id=doc_id,
                metadata=meta,
                relations=relations,
                collected_at=utc_now_iso(),
            )

        # Giao diện SSR hiện đại `/van-ban/chi-tiet/<slug>--<uuid>` (tuân thủ tuyệt đối robots.txt)
        full_resp = self._get(client, item.detail_url)
        clean_bytes, ssr_meta = parse_vbpl_nextjs_ssr(full_resp.text, fallback_title=item.title)
        merged_meta: dict[str, Any] = {
            "vbpl_item_id": item.item_id,
            "title": ssr_meta.get("title") or item.title,
            **ssr_meta,
        }
        if item.official_number and not merged_meta.get("official_number"):
            merged_meta["official_number"] = item.official_number

        doc_id = self.doc_id_overrides.get(item.item_id) or (
            make_doc_id(merged_meta["official_number"])
            if merged_meta.get("official_number")
            else make_doc_id("", f"VBPL_{item.item_id[:12]}")
        )
        return FetchedDocumentItem(
            source_url=item.detail_url,
            source_portal=self.portal_name,
            raw_bytes=clean_bytes,
            filename=f"vbpl_{item.item_id}.html",
            source_format="html",
            doc_id=doc_id,
            metadata=merged_meta,
            relations=[],
            collected_at=utc_now_iso(),
        )

    def fetch_single(self, item: DiscoveredItem) -> FetchedDocumentItem:
        """Tải toàn văn và siêu dữ liệu cho một mục `DiscoveredItem` đã vượt qua bước sàng lọc."""
        with self._open_client() as client:
            return self._fetch_single_with_client(client, item)

    def fetch_items(self) -> list[FetchedDocumentItem]:
        """Thu thập danh sách tài liệu (giữ tương thích ngược 100% khi khởi tạo với `item_ids`)."""
        discovered = self.discover()
        with self._open_client() as client:
            return [self._fetch_single_with_client(client, it) for it in discovered]
