"""Bộ đánh chỉ mục tăng trưởng (`IncrementalIndexer`): chỉ tính lại embedding cho chunk mới hoặc thay đổi."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from src.ingestion.index import OPEN_END
from src.storage.models import ChunkModel
from src.storage.repositories import ChunkRecord, LegalRepository, sha256_text


def _date_to_int(iso_date: str | None) -> int:
    return int(iso_date.replace("-", "")) if iso_date else OPEN_END


@dataclass(frozen=True)
class IncrementalIndexStats:
    """Thống kê một đợt cập nhật chỉ mục tăng trưởng theo SHA-256."""

    total_candidates: int
    embedded_count: int
    metadata_only_count: int
    skipped_unchanged_count: int
    deleted_count: int
    corpus_version_hash: str
    embedded_ids: list[str] = field(default_factory=list)


class IncrementalIndexer:
    """So khớp `content_sha256` & siêu dữ liệu hiệu lực để tái sử dụng vector đã tính, tránh nhúng trùng lặp."""

    def __init__(
        self,
        repository: LegalRepository,
        *,
        embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
        vector_collection: Any | None = None,
        chunk_variant: str = "clause_header",
    ) -> None:
        self.repository = repository
        self.embed_fn = embed_fn
        self.vector_collection = vector_collection
        self.chunk_variant = chunk_variant
        # Trạng thái đã nạp lên vector store: chunk_id -> (text_hash, meta_fingerprint, cached_vector)
        self._indexed_state: dict[str, tuple[str, str, list[float] | None]] = {}

    @staticmethod
    def _text_for_embed(chunk: ChunkRecord | ChunkModel) -> str:
        ctx = getattr(chunk, "contextualized_content", None)
        return (ctx or chunk.content).strip()

    @staticmethod
    def _meta_dict(chunk: ChunkRecord | ChunkModel, doc_id: str, doc_title: str = "") -> dict[str, Any]:
        eff = chunk.effective_date
        exp = chunk.expiry_date
        meta: dict[str, Any] = {
            "law_id": doc_id,
            "doc_id": doc_id,
            "document": doc_title or doc_id,
            "official_number": chunk.official_number or "",
            "article": getattr(chunk, "article_label", None) or "",
            "article_title": getattr(chunk, "article_title", None) or "",
            "clause": getattr(chunk, "clause_label", None) or "",
            "issued_date": chunk.issued_date or "",
            "effective_date": eff or "",
            "effective_from": _date_to_int(eff),
            "effective_to": _date_to_int(exp),
            "validity_status": str(getattr(chunk, "validity_status", "EFFECTIVE")),
            "source_url": chunk.source_url or "",
        }
        if exp:
            meta["expiry_date"] = exp
        return {k: v for k, v in meta.items() if v != ""}

    def sync_document_chunks(
        self,
        doc_id: str,
        chunks: Sequence[ChunkRecord | ChunkModel] | None = None,
        *,
        doc_title: str = "",
    ) -> IncrementalIndexStats:
        """Đồng bộ tăng trưởng các chunk của `doc_id` sang Vector Store mà không tính lại vector không đổi."""
        target_chunks = list(
            chunks
            if chunks is not None
            else self.repository.get_document_chunks(doc_id, chunk_variant=self.chunk_variant)
        )
        filtered = [c for c in target_chunks if getattr(c, "chunk_variant", self.chunk_variant) == self.chunk_variant]

        if not doc_title:
            doc_obj = self.repository.get_document(doc_id)
            doc_title = doc_obj.title if doc_obj is not None else doc_id

        to_embed: list[tuple[ChunkRecord | ChunkModel, str, dict[str, Any], str, str]] = []
        meta_only: list[tuple[ChunkRecord | ChunkModel, dict[str, Any], str, str, list[float]]] = []
        unchanged = 0
        current_ids = {c.chunk_id for c in filtered}

        # Phát hiện chunk cũ của cùng doc_id đã bị xóa ở phiên bản mới
        prefix = f"{doc_id}_"
        stale_ids = [cid for cid in list(self._indexed_state) if cid.startswith(prefix) and cid not in current_ids]
        for cid in stale_ids:
            del self._indexed_state[cid]
        if stale_ids and self.vector_collection is not None:
            self.vector_collection.delete(ids=stale_ids)

        for ch in filtered:
            embed_txt = self._text_for_embed(ch)
            txt_hash = sha256_text(embed_txt)
            meta = self._meta_dict(ch, doc_id, doc_title)
            meta_fp = sha256_text(repr(sorted(meta.items())))

            prev = self._indexed_state.get(ch.chunk_id)
            if prev is not None and prev[0] == txt_hash and prev[1] == meta_fp:
                unchanged += 1
                continue
            if prev is not None and prev[0] == txt_hash and prev[2] is not None:
                # Văn bản không đổi, chỉ đổi metadata hiệu lực -> tái sử dụng ngay vector cũ, 0 lượt gọi embed!
                meta_only.append((ch, meta, txt_hash, meta_fp, prev[2]))
            else:
                to_embed.append((ch, embed_txt, meta, txt_hash, meta_fp))

        embedded_ids: list[str] = []
        if to_embed:
            vectors: list[list[float] | None]
            if self.embed_fn is not None:
                vectors = self.embed_fn([item[1] for item in to_embed])
            else:
                vectors = [None] * len(to_embed)

            if self.vector_collection is not None and self.embed_fn is not None:
                ids = [item[0].chunk_id for item in to_embed]
                self.vector_collection.delete(ids=ids)
                self.vector_collection.upsert(
                    ids=ids,
                    embeddings=vectors,
                    documents=[item[0].content for item in to_embed],
                    metadatas=[item[2] for item in to_embed],
                )

            for (ch, _, _, t_hash, m_fp), vec in zip(to_embed, vectors):
                self._indexed_state[ch.chunk_id] = (t_hash, m_fp, vec)
                embedded_ids.append(ch.chunk_id)

        if meta_only:
            if self.vector_collection is not None:
                ids_m = [item[0].chunk_id for item in meta_only]
                self.vector_collection.delete(ids=ids_m)
                self.vector_collection.upsert(
                    ids=ids_m,
                    embeddings=[item[4] for item in meta_only],
                    documents=[item[0].content for item in meta_only],
                    metadatas=[item[1] for item in meta_only],
                )
            for ch, _, t_hash, m_fp, cached_vec in meta_only:
                self._indexed_state[ch.chunk_id] = (t_hash, m_fp, cached_vec)

        if to_embed or meta_only or stale_ids:
            version_hash = self.repository.rotate_corpus_version_hash(reason=f"incremental_sync:{doc_id}")
        else:
            version_hash = self.repository.get_corpus_version_hash()

        return IncrementalIndexStats(
            total_candidates=len(filtered),
            embedded_count=len(to_embed),
            metadata_only_count=len(meta_only),
            skipped_unchanged_count=unchanged,
            deleted_count=len(stale_ids),
            corpus_version_hash=version_hash,
            embedded_ids=embedded_ids,
        )
