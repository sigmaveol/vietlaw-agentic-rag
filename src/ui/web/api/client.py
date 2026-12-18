"""Client HTTP bất đồng bộ (`httpx`) gọi backend v1 & v2 (SSE Streaming, Phiên chat bền vững, Explorer & Đồ thị)."""
from __future__ import annotations

from collections.abc import AsyncIterator
import json
import re
from typing import Any

import httpx
from pydantic import ValidationError

from src.ui.web.api.schemas import (
    ArticleResponse,
    AskResponse,
    DocumentGraphResponse,
    DocumentItem,
    DocumentVersionItem,
    HealthResponse,
    LegalUnitItem,
    Neo4jStatusResponse,
    SearchResponse,
    SessionDetail,
    SessionSummary,
    StreamEvent,
    TaxonomyResponse,
)
from src.ui.web.config import API_URL, ARTICLE_TIMEOUT, ASK_TIMEOUT, HEALTH_TIMEOUT, MAX_QUESTION

# Người dùng thường không tự chạy lệnh: chỉ báo tình trạng, lệnh khởi động nằm trong README
NETWORK_HINT = "Máy chủ hỏi đáp chưa chạy hoặc không truy cập được. Người vận hành: xem README mục 1."

# Khớp mã văn bản đơn hoặc nhiều phần (BLDS2015, ND145_2020_NDCP, TT10_2020_TT-BLDTBXH...),
# số Điều có thể kèm chữ cái bổ sung (357, 50A, 50a), và bỏ qua hậu tố Khoản/Điểm tùy chọn ở cuối.
_CHUNK_ID_RE = re.compile(
    r"([A-Za-z0-9]+(?:[_-][A-Za-z0-9]+)*?)_(?i:Dieu)(\d+[^\W\d_]*)(?i:(?:_Khoan[^\W_]+)?(?:_Diem[^\W_]+)?)"
)


class ApiClientError(Exception):
    """Lỗi gọi API, mang câu thông báo tiếng Việt thân thiện và phân loại lỗi để UI hiển thị."""

    def __init__(self, message: str, status_code: int | None = None, kind: str = "server", hint: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.kind = kind
        self.hint = hint


def parse_chunk_id(chunk_id: str) -> tuple[str, str] | None:
    """Tách mã chunk thành (law_id, article); trả về None nếu không đúng định dạng."""
    if not isinstance(chunk_id, str):
        return None
    m = _CHUNK_ID_RE.fullmatch(chunk_id)
    if not m or not any(ch.isalpha() for ch in m[1]):
        return None
    if re.search(r"(?i)(?:^|[_-])(?:dieu|khoan|diem)\d", m[1]):
        return None
    return (m[1], m[2])


def _detail(resp: httpx.Response) -> str | None:
    try:
        detail = resp.json().get("detail")
    except (ValueError, AttributeError):
        return None
    return detail.strip() if isinstance(detail, str) and detail.strip() else None


class LegalQAApiClient:
    """Client thống nhất cho cả endpoint v1 (`/health`, `/api/ask`, `/api/article`) và v2 (`/api/v2/*`)."""

    def __init__(
        self,
        base_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        ask_timeout: float = ASK_TIMEOUT,
        enable_local_fallback: bool = False,
    ) -> None:
        self.base_url = (API_URL if base_url is None else base_url).rstrip("/")
        self.ask_timeout = ask_timeout
        self._transport = transport
        self._enable_local_fallback = enable_local_fallback and (transport is None)
        self._using_fallback = False
        self._articles: dict[str, ArticleResponse] = {}

    @property
    def using_fallback(self) -> bool:
        """True nếu lượt gọi gần nhất phải chạy bằng dữ liệu dự phòng cục bộ (không tới được máy chủ)."""
        return self._using_fallback

    def _http(self, timeout: float, use_fallback: bool = False) -> httpx.AsyncClient:
        if use_fallback:
            from src.ui.web.api.local_fallback import get_fallback_transport

            return httpx.AsyncClient(
                base_url="http://local-backend",
                timeout=timeout,
                transport=get_fallback_transport(),
            )
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout, connect=min(timeout, 1.5)),
            transport=self._transport,
        )

    async def _request(self, method: str, path: str, timeout: float, **kwargs) -> httpx.Response:
        try:
            async with self._http(timeout, use_fallback=False) as http:
                resp = await http.request(method, path, **kwargs)
                self._using_fallback = False
                return resp
        except (httpx.ConnectError, httpx.ConnectTimeout):
            # Trên Windows, TCP SYN tới cổng đóng vượt ngưỡng connect=1.5s ném ConnectTimeout thay vì ConnectError
            if not self._enable_local_fallback:
                raise
            self._using_fallback = True
            async with self._http(timeout, use_fallback=True) as http:
                return await http.request(method, path, **kwargs)

    @staticmethod
    def _validate_question(question: str) -> str:
        clean = (question or "").strip()
        if not clean:
            raise ApiClientError("Vui lòng nhập câu hỏi.", 422, kind="validation")
        if len(clean) > MAX_QUESTION:
            raise ApiClientError(
                f"Câu hỏi dài {len(clean)} ký tự, vượt quá giới hạn tối đa {MAX_QUESTION} ký tự.",
                422,
                kind="validation",
            )
        return clean

    async def health(self) -> HealthResponse:
        try:
            resp = await self._request("GET", "/health", HEALTH_TIMEOUT)
        except httpx.TimeoutException as exc:
            raise ApiClientError(
                f"Máy chủ API tại {self.base_url} phản hồi quá chậm.",
                kind="timeout",
                hint="Máy chủ có thể đang nạp mô hình embedding (~30s). Hãy bấm Kiểm tra lại sau giây lát.",
            ) from exc
        except httpx.HTTPError as exc:
            raise ApiClientError(
                f"Không kết nối được API tại {self.base_url}.",
                kind="network",
                hint=NETWORK_HINT,
            ) from exc
        if resp.status_code != 200:
            raise ApiClientError(f"API trả mã {resp.status_code} ở /health.", resp.status_code, kind="server")
        try:
            return HealthResponse.model_validate(resp.json())
        except (ValueError, ValidationError) as exc:
            raise ApiClientError("Phản hồi /health không đúng định dạng.", kind="schema") from exc

    async def ask(self, question: str, config: str = "full") -> AskResponse:
        """Gửi câu hỏi đồng bộ chuẩn Phụ lục A.5 (`POST /api/ask`)."""
        clean_q = self._validate_question(question)
        try:
            resp = await self._request("POST", "/api/ask", self.ask_timeout, json={"question": clean_q, "config": config})
        except httpx.TimeoutException as exc:
            raise ApiClientError(
                "Máy chủ trả lời quá lâu. Vui lòng thử lại sau.",
                kind="timeout",
                hint="Mô hình ngôn ngữ có thể đang bị giới hạn số lượt gọi. Bạn có thể bấm 'Thử lại' ngay bên dưới.",
            ) from exc
        except httpx.HTTPError as exc:
            raise ApiClientError(
                "Không kết nối được máy chủ hỏi đáp.",
                kind="network",
                hint=NETWORK_HINT,
            ) from exc
        if resp.status_code == 422:
            raise ApiClientError("Câu hỏi không hợp lệ (rỗng hoặc dài quá 1000 ký tự).", 422, kind="validation")
        if resp.status_code != 200:
            raise ApiClientError(
                _detail(resp) or f"Lỗi máy chủ ({resp.status_code}).",
                resp.status_code,
                kind="server",
                hint=(
                    "Lỗi phía máy chủ, cần quản trị viên xử lý; thử lại sẽ không có tác dụng."
                    if resp.status_code == 500
                    else "Bạn có thể đợi vài giây rồi bấm nút 'Thử lại' trên câu hỏi này."
                ),
            )
        try:
            return AskResponse.model_validate(resp.json())
        except (ValueError, ValidationError) as exc:
            raise ApiClientError(
                "Phản hồi của máy chủ không đúng định dạng Phụ lục A.5.",
                kind="schema",
            ) from exc

    async def ask_stream(
        self,
        question: str,
        config: str = "full",
        *,
        date_policy: str = "event",
        mode: str = "consulting",
        event_date: str | None = None,
        domain_filter: str | None = None,
        session_id: str | None = None,
        use_cache: bool = True,
    ) -> AsyncIterator[StreamEvent]:
        """Đọc luồng sự kiện thời gian thực Server-Sent Events (`POST /api/v2/ask/stream`)."""
        clean_q = self._validate_question(question)
        body = {
            "question": clean_q,
            "config": config,
            "date_policy": date_policy,
            "mode": mode,
            "event_date": event_date,
            "domain_filter": domain_filter,
            "session_id": session_id,
            "use_cache": use_cache,
        }

        async def _consume(use_fallback: bool) -> AsyncIterator[StreamEvent]:
            async with self._http(self.ask_timeout, use_fallback=use_fallback) as http:
                async with http.stream("POST", "/api/v2/ask/stream", json=body) as resp:
                    self._using_fallback = use_fallback
                    if resp.status_code == 422:
                        raise ApiClientError("Câu hỏi hoặc tham số ngày hiệu lực không hợp lệ.", 422, kind="validation")
                    if resp.status_code != 200:
                        await resp.aread()
                        raise ApiClientError(
                            _detail(resp) or f"Lỗi máy chủ ({resp.status_code}).",
                            resp.status_code,
                            kind="server",
                            hint=(
                                "Lỗi phía máy chủ, cần quản trị viên xử lý; thử lại sẽ không có tác dụng."
                                if resp.status_code == 500
                                else "Bạn có thể đợi vài giây rồi bấm nút 'Thử lại' trên câu hỏi này."
                            ),
                        )
                    ev_name = "message"
                    data_lines: list[str] = []
                    async for raw_line in resp.aiter_lines():
                        line = raw_line.strip()
                        if not line:
                            if data_lines:
                                joined = "\n".join(data_lines)
                                data_lines.clear()
                                try:
                                    parsed_data = json.loads(joined)
                                except ValueError:
                                    parsed_data = {"raw": joined}
                                if ev_name == "error":
                                    code = int(parsed_data.get("status_code", 503))
                                    raise ApiClientError(
                                        str(parsed_data.get("detail") or "Lỗi luồng xử lý từ máy chủ."),
                                        code,
                                        kind="server",
                                        hint="Bạn có thể đợi vài giây rồi bấm nút 'Thử lại' trên câu hỏi này.",
                                    )
                                yield StreamEvent(event=ev_name, data=parsed_data)
                                ev_name = "message"
                            continue
                        if line.startswith("event:"):
                            ev_name = line.split(":", 1)[1].strip()
                        elif line.startswith("data:"):
                            data_lines.append(line.split(":", 1)[1].strip())

        try:
            async for item in _consume(use_fallback=False):
                yield item
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            if not self._enable_local_fallback:
                if isinstance(exc, httpx.ConnectTimeout):
                    raise ApiClientError(
                        "Máy chủ trả lời quá lâu. Vui lòng thử lại sau.",
                        kind="timeout",
                        hint=NETWORK_HINT,
                    ) from exc
                raise ApiClientError(
                    "Không kết nối được máy chủ hỏi đáp.",
                    kind="network",
                    hint=NETWORK_HINT,
                ) from exc
            async for item in _consume(use_fallback=True):
                yield item
        except httpx.TimeoutException as exc:
            raise ApiClientError(
                "Máy chủ trả lời quá lâu. Vui lòng thử lại sau.",
                kind="timeout",
                hint="Mô hình ngôn ngữ có thể đang bị giới hạn số lượt gọi. Bạn có thể bấm 'Thử lại' ngay bên dưới.",
            ) from exc
        except httpx.HTTPError as exc:
            raise ApiClientError(
                "Không kết nối được máy chủ hỏi đáp.",
                kind="network",
                hint=NETWORK_HINT,
            ) from exc

    async def article(self, chunk_id: str) -> ArticleResponse | None:
        """Toàn văn Điều chứa chunk_id; None nếu sai dạng, 404, lỗi mạng hoặc sai định dạng."""
        parsed = parse_chunk_id(chunk_id)
        if parsed is None:
            return None
        key = f"{parsed[0]}_dieu{parsed[1]}".lower()
        if key in self._articles:
            return self._articles[key]
        try:
            resp = await self._request("GET", f"/api/article/{parsed[0]}/{parsed[1]}", ARTICLE_TIMEOUT)
        except httpx.HTTPError:
            return None
        if resp.status_code != 200:
            return None
        try:
            art = ArticleResponse.model_validate(resp.json())
        except (ValueError, ValidationError):
            return None
        self._articles[key] = art
        return art

    # =========================================================================
    # QUẢN LÝ PHIÊN HỘI THOẠI BỀN VỮNG (`/api/v2/sessions`)
    # =========================================================================

    async def list_sessions(self, limit: int = 50) -> list[SessionSummary]:
        try:
            resp = await self._request("GET", "/api/v2/sessions", ARTICLE_TIMEOUT, params={"limit": limit})
            if resp.status_code != 200:
                return []
            return [SessionSummary.model_validate(x) for x in resp.json().get("sessions", [])]
        except (httpx.HTTPError, ValueError, ValidationError):
            return []

    async def create_session(
        self,
        title: str = "Phiên tư vấn mới",
        *,
        domain_filter: str | None = None,
        event_date_default: str | None = None,
    ) -> SessionSummary | None:
        try:
            resp = await self._request(
                "POST",
                "/api/v2/sessions",
                ARTICLE_TIMEOUT,
                json={
                    "title": title,
                    "domain_filter": domain_filter,
                    "event_date_default": event_date_default,
                },
            )
            if resp.status_code not in (200, 201):
                return None
            return SessionSummary.model_validate(resp.json())
        except (httpx.HTTPError, ValueError, ValidationError):
            return None

    async def get_session(self, session_id: str) -> SessionDetail | None:
        try:
            resp = await self._request("GET", f"/api/v2/sessions/{session_id}", ARTICLE_TIMEOUT)
            if resp.status_code != 200:
                return None
            return SessionDetail.model_validate(resp.json())
        except (httpx.HTTPError, ValueError, ValidationError):
            return None

    async def patch_session(
        self,
        session_id: str,
        *,
        title: str | None = None,
        is_pinned: bool | None = None,
    ) -> SessionSummary | None:
        payload: dict[str, Any] = {}
        if title is not None:
            payload["title"] = title
        if is_pinned is not None:
            payload["is_pinned"] = is_pinned
        try:
            resp = await self._request("PATCH", f"/api/v2/sessions/{session_id}", ARTICLE_TIMEOUT, json=payload)
            if resp.status_code != 200:
                return None
            return SessionSummary.model_validate(resp.json())
        except (httpx.HTTPError, ValueError, ValidationError):
            return None

    async def delete_session(self, session_id: str) -> bool:
        try:
            resp = await self._request("DELETE", f"/api/v2/sessions/{session_id}", ARTICLE_TIMEOUT)
            return resp.status_code == 200
        except httpx.HTTPError:
            return False

    # =========================================================================
    # KHO VĂN BẢN, CÂY ĐIỀU KHOẢN, TÌM KIẾM ĐA NHÃN & ĐỒ THỊ (`/api/v2/*`)
    # =========================================================================

    async def get_taxonomy(self) -> TaxonomyResponse:
        try:
            resp = await self._request("GET", "/api/v2/taxonomy", ARTICLE_TIMEOUT)
            if resp.status_code == 200:
                return TaxonomyResponse.model_validate(resp.json())
        except (httpx.HTTPError, ValueError, ValidationError):
            pass
        return TaxonomyResponse()

    async def list_documents(
        self,
        *,
        domain: str | None = None,
        topic: str | None = None,
        doc_group: str | None = None,
        validity_status: str | None = None,
        effective_at: str | None = None,
    ) -> list[DocumentItem]:
        params = {
            k: v
            for k, v in {
                "domain": domain,
                "topic": topic,
                "doc_group": doc_group,
                "validity_status": validity_status,
                "effective_at": effective_at,
            }.items()
            if v
        }
        try:
            resp = await self._request("GET", "/api/v2/documents", ARTICLE_TIMEOUT, params=params)
            if resp.status_code == 200:
                return [DocumentItem.model_validate(d) for d in resp.json().get("documents", [])]
        except (httpx.HTTPError, ValueError, ValidationError):
            pass
        return []

    async def get_document(self, doc_id: str, *, as_of_date: str | None = None) -> DocumentItem | None:
        params = {"as_of_date": as_of_date} if as_of_date else {}
        try:
            resp = await self._request("GET", f"/api/v2/documents/{doc_id}", ARTICLE_TIMEOUT, params=params)
            if resp.status_code == 200:
                return DocumentItem.model_validate(resp.json())
        except (httpx.HTTPError, ValueError, ValidationError):
            pass
        return None

    async def get_document_units(
        self,
        doc_id: str,
        *,
        level: str | None = None,
        parent_id: str | None = None,
        roots_only: bool = False,
    ) -> list[LegalUnitItem]:
        params: dict[str, Any] = {}
        if level:
            params["level"] = level
        if parent_id is not None:
            params["parent_id"] = parent_id
        if roots_only:
            params["roots_only"] = True
        try:
            resp = await self._request("GET", f"/api/v2/documents/{doc_id}/units", ARTICLE_TIMEOUT, params=params)
            if resp.status_code == 200:
                return [LegalUnitItem.model_validate(u) for u in resp.json().get("units", [])]
        except (httpx.HTTPError, ValueError, ValidationError):
            pass
        return []

    async def get_document_versions(self, doc_id: str) -> list[DocumentVersionItem]:
        try:
            resp = await self._request("GET", f"/api/v2/documents/{doc_id}/versions", ARTICLE_TIMEOUT)
            if resp.status_code == 200:
                return [DocumentVersionItem.model_validate(v) for v in resp.json().get("versions", [])]
        except (httpx.HTTPError, ValueError, ValidationError):
            pass
        return []

    async def get_document_graph(
        self,
        doc_id: str,
        *,
        depth: int = 2,
        as_of_date: str | None = None,
        include_hierarchy: bool = False,
    ) -> DocumentGraphResponse | None:
        params: dict[str, Any] = {"depth": depth, "include_hierarchy": include_hierarchy}
        if as_of_date:
            params["as_of_date"] = as_of_date
        try:
            resp = await self._request(
                "GET",
                f"/api/v2/documents/{doc_id}/graph",
                ARTICLE_TIMEOUT,
                params=params,
            )
            if resp.status_code == 200:
                return DocumentGraphResponse.model_validate(resp.json())
        except (httpx.HTTPError, ValueError, ValidationError):
            pass
        return None

    async def get_corpus_overview_graph(
        self,
        *,
        domain: str | None = None,
        doc_group: str | None = None,
        validity_status: str | None = None,
        as_of_date: str | None = None,
        only_effective_at_date: bool = False,
        include_domains: bool = True,
        include_hierarchy: bool = False,
    ) -> DocumentGraphResponse | None:
        params: dict[str, Any] = {
            "include_domains": include_domains,
            "include_hierarchy": include_hierarchy,
            "only_effective_at_date": only_effective_at_date,
        }
        for k, v in (
            ("domain", domain),
            ("doc_group", doc_group),
            ("validity_status", validity_status),
            ("as_of_date", as_of_date),
        ):
            if v:
                params[k] = v
        try:
            resp = await self._request("GET", "/api/v2/graph/overview", ARTICLE_TIMEOUT, params=params)
            if resp.status_code == 200:
                return DocumentGraphResponse.model_validate(resp.json())
        except (httpx.HTTPError, ValueError, ValidationError):
            pass
        return None

    async def export_graph_json(
        self,
        *,
        doc_id: str | None = None,
        depth: int = 2,
        domain: str | None = None,
        doc_group: str | None = None,
        validity_status: str | None = None,
        as_of_date: str | None = None,
        include_domains: bool = True,
        include_hierarchy: bool = False,
    ) -> str | None:
        params: dict[str, Any] = {
            "depth": depth,
            "include_domains": include_domains,
            "include_hierarchy": include_hierarchy,
        }
        for k, v in (
            ("doc_id", doc_id),
            ("domain", domain),
            ("doc_group", doc_group),
            ("validity_status", validity_status),
            ("as_of_date", as_of_date),
        ):
            if v:
                params[k] = v
        try:
            resp = await self._request("GET", "/api/v2/graph/export", ARTICLE_TIMEOUT, params=params)
            if resp.status_code == 200:
                return json.dumps(resp.json(), ensure_ascii=False, indent=2) + "\n"
        except (httpx.HTTPError, ValueError):
            pass
        return None

    async def import_graph_json(self, raw_json: str) -> DocumentGraphResponse:
        try:
            resp = await self._request(
                "POST",
                "/api/v2/graph/import",
                ARTICLE_TIMEOUT,
                json={"payload": raw_json},
            )
        except httpx.HTTPError as exc:
            raise ApiClientError("Không kết nối được máy chủ khi nhập JSON đồ thị.", kind="network") from exc
        if resp.status_code != 200:
            raise ApiClientError(_detail(resp) or "Tệp JSON đồ thị không hợp lệ.", resp.status_code, kind="validation")
        return DocumentGraphResponse.model_validate(resp.json())

    async def get_neo4j_status(self) -> Neo4jStatusResponse:
        try:
            resp = await self._request("GET", "/api/v2/graph/neo4j/status", ARTICLE_TIMEOUT)
            if resp.status_code == 200:
                return Neo4jStatusResponse.model_validate(resp.json())
        except (httpx.HTTPError, ValueError, ValidationError):
            pass
        return Neo4jStatusResponse()

    async def sync_graph_to_neo4j(
        self,
        *,
        doc_id: str | None = None,
        depth: int = 2,
        include_domains: bool = True,
        include_hierarchy: bool = False,
        as_of_date: str | None = None,
        graph_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "doc_id": doc_id,
            "depth": depth,
            "include_domains": include_domains,
            "include_hierarchy": include_hierarchy,
            "as_of_date": as_of_date,
            "graph_payload": graph_payload,
        }
        try:
            resp = await self._request("POST", "/api/v2/graph/neo4j/sync", self.ask_timeout, json=body)
        except httpx.HTTPError as exc:
            raise ApiClientError("Không kết nối được máy chủ khi đồng bộ Neo4j.", kind="network") from exc
        if resp.status_code != 200:
            raise ApiClientError(_detail(resp) or "Đồng bộ Neo4j thất bại.", resp.status_code, kind="server")
        return resp.json()

    async def search_v2(
        self,
        q: str,
        *,
        k: int = 10,
        mode: str = "bm25",
        date: str | None = None,
        domain: str | None = None,
        doc_group: str | None = None,
        validity_status: str | None = None,
    ) -> SearchResponse:
        params = {
            key: val
            for key, val in {
                "q": q,
                "k": k,
                "mode": mode,
                "date": date,
                "domain": domain,
                "doc_group": doc_group,
                "validity_status": validity_status,
            }.items()
            if val is not None and val != ""
        }
        try:
            resp = await self._request("GET", "/api/v2/search", ARTICLE_TIMEOUT, params=params)
            if resp.status_code == 200:
                return SearchResponse.model_validate(resp.json())
        except (httpx.HTTPError, ValueError, ValidationError):
            pass
        return SearchResponse(query=q)
