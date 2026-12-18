"""Nhóm endpoint REST & Server-Sent Events (SSE) thế hệ v2 (`/api/v2/*`) cho nền tảng LegalTech."""
from src.api.v2.router import create_v2_router

__all__ = ["create_v2_router"]
