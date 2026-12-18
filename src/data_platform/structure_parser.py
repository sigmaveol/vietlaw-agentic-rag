"""Bước 6 & 9 của Pipeline 10 bước: Phân tích cây cấu trúc pháp quy trực tiếp & sinh Unit/Chunk neo định danh.

Loại bỏ triệt để nợ kỹ thuật `DEBT-01` của v1: không bao giờ ép phẳng cây cấu trúc về chuỗi văn bản rồi
parse lại bằng regex. Duyệt trực tiếp cây AST `Part -> Chapter -> Section -> Subsection -> Article -> Clause -> Point`
để sinh `UnitRecord` và `ChunkRecord` bảo toàn đầy đủ siêu dữ liệu 4 mốc thời gian, số hiệu và URL nguồn.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from src.domain.enums import UnitLevel, ValidityStatus
from src.storage.repositories import ChunkRecord, UnitRecord, sha256_text

_PART_RE = re.compile(r"^Phần\s+(thứ\s+[a-zà-ỹ]+|[IVXLCDM]+|\d+)\b[.:–\-]?\s*(.*)$", re.IGNORECASE)
_CHAPTER_RE = re.compile(r"^Chương\s+([IVXLCDM]+|\d+)\b[.:–\-]?\s*(.*)$", re.IGNORECASE)
_SECTION_RE = re.compile(r"^Mục\s+([IVXLCDM]+|\d+[a-zđ]?)\b[.:–\-]?\s*(.*)$", re.IGNORECASE)
_SUBSECTION_RE = re.compile(r"^Tiểu\s+mục\s+([IVXLCDM]+|\d+[a-zđ]?)\b[.:–\-]?\s*(.*)$", re.IGNORECASE)
_ARTICLE_RE = re.compile(r"^Điều\s+(\d+[a-zA-ZđĐ]?)\.\s*(.*)$", re.IGNORECASE)
_CLAUSE_RE = re.compile(r"^(\d+[a-zA-ZđĐ]?)\.\s+(.+)$")
_POINT_RE = re.compile(r"^([a-zA-ZđĐ])\)\s+(.+)$")
_CLOSING_SIG_RE = re.compile(
    r"^(?:Bộ\s+luật|Luật|Pháp\s+lệnh|Nghị\s+quyết)\s+này\s+(?:đã\s+)?được\s+Quốc\s+hội\b",
    re.IGNORECASE,
)

_OPEN_QUOTES = ("“", '"')
_CLOSE_QUOTES = ("”", '"')


@dataclass
class ParsedNode:
    """Nút cấu trúc trong cây AST của một văn bản pháp luật."""

    level: UnitLevel
    number: str
    title: str = ""
    text: str = ""
    children: list[ParsedNode] = field(default_factory=list)


@dataclass
class ParsedLaw:
    """Cây cấu trúc hoàn chỉnh của văn bản pháp luật sau bước phân tích cú pháp."""

    roots: list[ParsedNode] = field(default_factory=list)
    article_count: int = 0


def _join(existing: str, extra: str) -> str:
    return extra if not existing else f"{existing}\n{extra}"


class DirectLegalStructureParser:
    """Bộ phân tích cú pháp văn bản pháp quy tiếng Việt có nhận thức trạng thái trích dẫn ngoặc kép `“...”`."""

    def parse(self, cleaned_text: str) -> ParsedLaw:
        roots: list[ParsedNode] = []
        part: ParsedNode | None = None
        chapter: ParsedNode | None = None
        section: ParsedNode | None = None
        subsection: ParsedNode | None = None
        article: ParsedNode | None = None
        clause: ParsedNode | None = None
        point: ParsedNode | None = None

        pending_heading: ParsedNode | None = None
        quote_depth = 0
        article_count = 0

        def _append_body(line: str) -> None:
            target = point or clause or article
            if target is not None:
                target.text = _join(target.text, line)

        def _update_quotes(segment: str) -> int:
            # Đếm ngoặc kép cong “ ” chuẩn văn bản luật Việt Nam để không cắt nhầm điều khoản sửa đổi lồng bên trong.
            opens = segment.count("“")
            closes = segment.count("”")
            return opens - closes

        for raw in (cleaned_text or "").splitlines():
            line = raw.strip()
            if not line:
                continue
            if quote_depth <= 0 and article is not None and _CLOSING_SIG_RE.match(line):
                break

            if quote_depth > 0:
                _append_body(line)
                quote_depth = max(0, quote_depth + _update_quotes(line))
                continue

            if m := _PART_RE.match(line):
                part = ParsedNode(UnitLevel.PART, m.group(1).strip(), m.group(2).strip())
                roots.append(part)
                chapter = section = subsection = article = clause = point = None
                pending_heading = part if not part.title else None
                continue

            if m := _CHAPTER_RE.match(line):
                chapter = ParsedNode(UnitLevel.CHAPTER, m.group(1).upper(), m.group(2).strip())
                (part.children if part is not None else roots).append(chapter)
                section = subsection = article = clause = point = None
                pending_heading = chapter if not chapter.title else None
                continue

            if m := _SECTION_RE.match(line):
                section = ParsedNode(UnitLevel.SECTION, m.group(1), m.group(2).strip())
                parent_list = chapter.children if chapter is not None else (part.children if part is not None else roots)
                parent_list.append(section)
                subsection = article = clause = point = None
                pending_heading = section if not section.title else None
                continue

            if m := _SUBSECTION_RE.match(line):
                subsection = ParsedNode(UnitLevel.SUBSECTION, m.group(1), m.group(2).strip())
                parent_list = (
                    section.children
                    if section is not None
                    else (chapter.children if chapter is not None else roots)
                )
                parent_list.append(subsection)
                article = clause = point = None
                pending_heading = subsection if not subsection.title else None
                continue

            if m := _ARTICLE_RE.match(line):
                pending_heading = None
                article = ParsedNode(UnitLevel.ARTICLE, m.group(1).strip(), m.group(2).strip())
                article_count += 1
                container = subsection or section or chapter or part
                (container.children if container is not None else roots).append(article)
                clause = point = None
                quote_depth = max(0, quote_depth + _update_quotes(article.title))
                continue

            if pending_heading is not None and article is None:
                pending_heading.title = line
                pending_heading = None
                continue

            if article is None:
                continue

            if m := _CLAUSE_RE.match(line):
                clause = ParsedNode(UnitLevel.CLAUSE, m.group(1).strip(), text=m.group(2).strip())
                article.children.append(clause)
                point = None
                quote_depth = max(0, quote_depth + _update_quotes(clause.text))
                continue

            if m := _POINT_RE.match(line):
                point = ParsedNode(UnitLevel.POINT, m.group(1).strip(), text=m.group(2).strip())
                (clause.children if clause is not None else article.children).append(point)
                quote_depth = max(0, quote_depth + _update_quotes(point.text))
                continue

            _append_body(line)
            quote_depth = max(0, quote_depth + _update_quotes(line))

        return ParsedLaw(roots=roots, article_count=article_count)


def build_units_and_chunks(
    parsed: ParsedLaw,
    *,
    doc_id: str,
    doc_title: str,
    official_number: str = "",
    version_id: str | None = None,
    issued_date: str | None = None,
    effective_date: str | None = None,
    expiry_date: str | None = None,
    validity_status: ValidityStatus = ValidityStatus.EFFECTIVE,
    source_url: str | None = None,
    collected_at: str | None = None,
    updated_at: str | None = None,
) -> tuple[list[UnitRecord], list[ChunkRecord]]:
    """Duyệt trực tiếp cây AST `ParsedLaw` để xuất `UnitRecord` (7 cấp) và `ChunkRecord` (`clause_header`, `article`)."""
    units: list[UnitRecord] = []
    chunks: list[ChunkRecord] = []
    order_counter = 0
    if not version_id or version_id in {"v1", f"{doc_id}_v1"}:
        v_prefix = doc_id
    elif version_id.startswith(f"{doc_id}_"):
        v_prefix = version_id
    else:
        v_prefix = f"{doc_id}_{version_id}"

    seen_uids: dict[str, int] = {}
    seen_cids: dict[str, int] = {}
    node_uid_map: dict[int, str] = {}

    def _unique_uid(base: str) -> str:
        cnt = seen_uids.get(base, 0) + 1
        seen_uids[base] = cnt
        return base if cnt == 1 else f"{base}_pl{cnt}"

    def _unique_cid(base: str) -> str:
        cnt = seen_cids.get(base, 0) + 1
        seen_cids[base] = cnt
        return base if cnt == 1 else f"{base}_pl{cnt}"

    def _slug(val: str) -> str:
        return re.sub(r"\s+", "_", val.strip())

    def _walk(
        nodes: list[ParsedNode],
        parent_id: str | None,
        chapter_lbl: str | None,
        section_lbl: str | None,
        article_node: ParsedNode | None,
        article_uid: str | None,
    ) -> None:
        nonlocal order_counter
        for idx, node in enumerate(nodes, start=1):
            order_counter += 1
            cur_chapter = chapter_lbl
            cur_section = section_lbl
            cur_article = article_node
            cur_article_uid = article_uid

            if node.level is UnitLevel.PART:
                uid = _unique_uid(f"{v_prefix}_Phan{_slug(node.number)}_{idx}")
            elif node.level is UnitLevel.CHAPTER:
                uid = _unique_uid(f"{v_prefix}_Chuong{_slug(node.number)}")
                cur_chapter = f"Chương {node.number}" + (f" ({node.title})" if node.title else "")
            elif node.level is UnitLevel.SECTION:
                base = parent_id or v_prefix
                uid = _unique_uid(f"{base}_Muc{_slug(node.number)}")
                cur_section = f"Mục {node.number}" + (f" ({node.title})" if node.title else "")
            elif node.level is UnitLevel.SUBSECTION:
                base = parent_id or v_prefix
                uid = _unique_uid(f"{base}_TieuMuc{_slug(node.number)}")
            elif node.level is UnitLevel.ARTICLE:
                uid = _unique_uid(f"{v_prefix}_Dieu{_slug(node.number)}")
                cur_article = node
                cur_article_uid = uid
            elif node.level is UnitLevel.CLAUSE:
                uid = _unique_uid(f"{article_uid}_Khoan{_slug(node.number)}")
            else:
                uid = _unique_uid(f"{parent_id}_Diem{_slug(node.number)}")

            node_uid_map[id(node)] = uid

            body_for_hash = f"{node.title}\n{node.text}".strip()
            units.append(
                UnitRecord(
                    unit_id=uid,
                    level=node.level,
                    number=node.number,
                    title=node.title or None,
                    text=node.text,
                    parent_id=parent_id,
                    version_id=version_id,
                    order_index=order_counter,
                    effective_from=effective_date,
                    effective_to=expiry_date,
                    validity_status=validity_status,
                    content_sha256=sha256_text(body_for_hash or uid),
                )
            )

            _walk(node.children, uid, cur_chapter, cur_section, cur_article, cur_article_uid)

            if node.level is UnitLevel.ARTICLE:
                art_label = f"Điều {node.number}"
                clause_nodes = [c for c in node.children if c.level is UnitLevel.CLAUSE]
                direct_points = [p for p in node.children if p.level is UnitLevel.POINT]

                preamble_lines: list[str] = []
                if node.text:
                    preamble_lines.append(node.text)
                for pt in direct_points:
                    preamble_lines.append(f"{pt.number}) {pt.text}")
                preamble_text = "\n".join(preamble_lines).strip() or (node.title if not clause_nodes else "")

                full_article_pieces: list[str] = []
                if preamble_text:
                    full_article_pieces.append(preamble_text)
                    head = " - ".join(p for p in (doc_title, art_label, node.title or None) if p)
                    chunks.append(
                        ChunkRecord(
                            chunk_id=_unique_cid(f"{doc_id}_Dieu{_slug(node.number)}"),
                            content=preamble_text,
                            contextualized_content=f"{head}\n{preamble_text}",
                            unit_id=uid,
                            version_id=version_id,
                            chunk_variant="clause_header",
                            chapter_label=cur_chapter,
                            section_label=cur_section,
                            article_label=art_label,
                            article_title=node.title or None,
                            official_number=official_number,
                            issued_date=issued_date,
                            effective_date=effective_date,
                            expiry_date=expiry_date,
                            validity_status=validity_status,
                            source_url=source_url,
                            collected_at=collected_at,
                            updated_at=updated_at,
                            content_sha256=sha256_text(preamble_text),
                        )
                    )

                for cl in clause_nodes:
                    cl_uid = node_uid_map.get(id(cl), f"{uid}_Khoan{_slug(cl.number)}")
                    cl_lines = [cl.text] if cl.text else []
                    for pt in cl.children:
                        if pt.level is UnitLevel.POINT:
                            cl_lines.append(f"{pt.number}) {pt.text}")
                    cl_content = "\n".join(cl_lines).strip()
                    if not cl_content:
                        continue
                    full_article_pieces.append(f"{cl.number}. {cl_content}")
                    cl_label = f"Khoản {cl.number}"
                    head = " - ".join(p for p in (doc_title, art_label, node.title or None, cl_label) if p)
                    chunks.append(
                        ChunkRecord(
                            chunk_id=_unique_cid(f"{doc_id}_Dieu{_slug(node.number)}_Khoan{_slug(cl.number)}"),
                            content=cl_content,
                            contextualized_content=f"{head}\n{cl_content}",
                            unit_id=cl_uid,
                            version_id=version_id,
                            chunk_variant="clause_header",
                            chapter_label=cur_chapter,
                            section_label=cur_section,
                            article_label=art_label,
                            article_title=node.title or None,
                            clause_label=cl_label,
                            official_number=official_number,
                            issued_date=issued_date,
                            effective_date=effective_date,
                            expiry_date=expiry_date,
                            validity_status=validity_status,
                            source_url=source_url,
                            collected_at=collected_at,
                            updated_at=updated_at,
                            content_sha256=sha256_text(cl_content),
                        )
                    )

                full_text = "\n".join(full_article_pieces).strip()
                if full_text:
                    head_art = " - ".join(p for p in (doc_title, art_label, node.title or None) if p)
                    chunks.append(
                        ChunkRecord(
                            chunk_id=_unique_cid(f"{doc_id}_Dieu{_slug(node.number)}__article"),
                            content=full_text,
                            contextualized_content=f"{head_art}\n{full_text}",
                            unit_id=uid,
                            version_id=version_id,
                            chunk_variant="article",
                            chapter_label=cur_chapter,
                            section_label=cur_section,
                            article_label=art_label,
                            article_title=node.title or None,
                            official_number=official_number,
                            issued_date=issued_date,
                            effective_date=effective_date,
                            expiry_date=expiry_date,
                            validity_status=validity_status,
                            source_url=source_url,
                            collected_at=collected_at,
                            updated_at=updated_at,
                            content_sha256=sha256_text(full_text),
                        )
                    )

    _walk(parsed.roots, None, None, None, None, None)
    return units, chunks
