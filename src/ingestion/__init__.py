
"""Module ingestion: phân đoạn văn bản luật và xây dựng chỉ mục vector."""

from src.ingestion.legal_chunker import (
    article_chunks,
    article_key,
    build_all,
    chunk_law,
    fixed_chunk,
    read_jsonl,
    render_text,
    write_jsonl,
)

from src.ingestion.index import (
    build_index,
    chunk_metadata,
    embedding_text,
    make_embedder,
)

__all__ = [
    # Legal chunking
    "article_chunks",
    "article_key",
    "build_all",
    "chunk_law",
    "fixed_chunk",
    "read_jsonl",
    "render_text",
    "write_jsonl",

    # Vector indexing
    "build_index",
    "chunk_metadata",
    "embedding_text",
    "make_embedder",
]
