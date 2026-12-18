"""Client LLM chuẩn OpenAI (Gemini/Groq đổi bằng .env), cache xuống đĩa, đếm lượt gọi an toàn đa luồng & streaming."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import threading
import time

try:
    import openai
except ImportError:  # fallback nếu môi trường test không cài sẵn gói openai cấp top-level
    openai = None  # type: ignore[assignment]

ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = ROOT / ".env"  # gốc repo: chạy lệnh từ thư mục nào (vd src/ui) cũng nạp đúng .env
CACHE_DIR = ROOT / ".cache" / "llm"
DEFAULT_MAX_RETRIES = 8  # SDK openai tự chờ lũy tiến và thử lại khi gặp 429/5xx
JSON_RETRY_HINT = "Chỉ trả về một đối tượng JSON hợp lệ, không kèm giải thích."
_DECODER = json.JSONDecoder()

@dataclass
class TraceCounters:
    """Bộ đếm cục bộ theo ngữ cảnh thực thi (`ContextVar`) để các luồng song song không trộn số liệu `trace`."""

    requests: int = 0
    calls: int = 0
    waited: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0


_TRACE_VAR: ContextVar[TraceCounters | None] = ContextVar("llm_trace_counters", default=None)


@contextmanager
def llm_trace_scope(counters: TraceCounters | None = None) -> Iterator[TraceCounters]:
    """Mở phạm vi đo lường LLM cô lập cho một bước đồ thị trên luồng hoặc coroutine hiện tại."""
    active = counters if counters is not None else TraceCounters()
    token = _TRACE_VAR.set(active)
    try:
        yield active
    finally:
        _TRACE_VAR.reset(token)


class LLM:
    """Client LLM chuẩn OpenAI: cache kết quả xuống đĩa, đếm lượt gọi, giãn cách giữa các lượt gọi thật và phát stream.

    Thuộc tính `calls` đếm tổng lượt gọi API thật; `requests` đếm tổng lượt gọi logic (kể cả trúng cache).
    Khi chạy bên trong `llm_trace_scope()`, số đếm từng bước được tách riêng qua `ContextVar` an toàn đa luồng.
    """

    _uses_trace_scope = True

    def __init__(self, client, model, cache_dir=CACHE_DIR, base_url="", min_interval=0.0):
        self.client = client
        self.model = model
        self.cache_dir = Path(cache_dir)
        self.base_url = base_url
        self.min_interval = min_interval  # giây tối thiểu giữa 2 lượt gọi thật; Gemini free tier 15 RPM → 4.2
        self.calls = 0
        self.waited = 0.0  # tổng giây đã ngủ để giãn cách; trace trừ phần này ra khỏi thời gian của nút
        self.requests = 0  # "lượt gọi LLM/câu" của RQ3 không phụ thuộc cache nên đếm cả lượt trúng cache
        self.input_tokens = 0
        self.output_tokens = 0
        self._last_call = None
        self._counter_lock = threading.Lock()
        self._throttle_lock = threading.Lock()
        self._cache_io_lock = threading.Lock()

    def _inc_requests(self) -> None:
        with self._counter_lock:
            self.requests += 1
        ctx = _TRACE_VAR.get()
        if ctx is not None:
            ctx.requests += 1

    def _inc_calls(self) -> None:
        with self._counter_lock:
            self.calls += 1
        ctx = _TRACE_VAR.get()
        if ctx is not None:
            ctx.calls += 1

    def _add_waited(self, seconds: float) -> None:
        with self._counter_lock:
            self.waited += seconds
        ctx = _TRACE_VAR.get()
        if ctx is not None:
            ctx.waited += seconds

    def _add_tokens(self, input_tokens: int, output_tokens: int) -> None:
        if input_tokens <= 0 and output_tokens <= 0:
            return
        with self._counter_lock:
            self.input_tokens += input_tokens
            self.output_tokens += output_tokens
        ctx = _TRACE_VAR.get()
        if ctx is not None:
            ctx.input_tokens += input_tokens
            ctx.output_tokens += output_tokens

    def _cache_path(self, messages, params):
        raw = json.dumps(
            {"base_url": self.base_url, "model": self.model, "messages": messages, "params": params},
            ensure_ascii=False,
            sort_keys=True,
        )
        return self.cache_dir / f"{hashlib.sha256(raw.encode()).hexdigest()}.json"

    @staticmethod
    def _estimate_tokens(messages, content: str) -> tuple[int, int]:
        prompt_chars = sum(len(str(m.get("content", ""))) for m in (messages or []) if isinstance(m, dict))
        est_in = max(1, prompt_chars // 4) if prompt_chars > 0 else 0
        est_out = max(1, len(content) // 4) if content else 0
        return est_in, est_out

    def _record_cached_tokens(self, data: dict, messages, content: str) -> None:
        in_tok = int(data.get("input_tokens") or 0)
        out_tok = int(data.get("output_tokens") or 0)
        if in_tok <= 0 and out_tok <= 0 and content:
            in_tok, out_tok = self._estimate_tokens(messages, content)
        self._add_tokens(in_tok, out_tok)

    def _write_cache_atomic(
        self,
        path: Path,
        content: str,
        *,
        input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> None:
        if not content:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        # Gắn cả PID và thread ident để nhiều luồng cùng tiến trình không ghi đè file tạm của nhau;
        # trên Windows NTFS, MoveFileExW ném WinError 5 nếu hai luồng replace cùng đích nên khóa ghi + dọn file tạm an toàn
        tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        payload: dict[str, object] = {"content": content}
        if input_tokens > 0 or output_tokens > 0:
            payload["input_tokens"] = input_tokens
            payload["output_tokens"] = output_tokens
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        with self._cache_io_lock:
            try:
                tmp.replace(path)
            except PermissionError:
                tmp.unlink(missing_ok=True)

    def _throttle(self):
        with self._throttle_lock:
            if self._last_call is not None:
                wait = self.min_interval - (time.monotonic() - self._last_call)
                if wait > 0:
                    time.sleep(wait)
                    self._add_waited(wait)
            self._last_call = time.monotonic()

    def chat(self, messages, temperature=0.0, **params):
        """Gọi LLM một lượt hội thoại, ưu tiên lấy từ cache đĩa.

        Args:
            messages: danh sách {"role", "content"} theo chuẩn OpenAI.
            temperature: mặc định 0 để kết quả lặp lại được và cache có tác dụng.
            **params: tham số khác chuyển thẳng cho API (đều nằm trong khóa cache).

        Returns:
            Nội dung trả lời; chuỗi rỗng nếu API không trả nội dung (phản hồi rỗng không được cache).
        """
        self._inc_requests()
        call_params = {"temperature": temperature, **params}
        path = self._cache_path(messages, call_params)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            cached_content = data["content"]
            self._record_cached_tokens(data, messages, cached_content)
            return cached_content
        except (FileNotFoundError, json.JSONDecodeError, KeyError):
            pass  # chưa có hoặc file cache hỏng: gọi API
        self._throttle()
        resp = self.client.chat.completions.create(model=self.model, messages=messages, **call_params)
        self._inc_calls()
        content = (resp.choices[0].message.content if resp.choices else None) or ""
        usage = getattr(resp, "usage", None)
        in_tok = 0
        out_tok = 0
        if usage is not None:
            in_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
            out_tok = int(getattr(usage, "completion_tokens", 0) or 0)
        elif content:
            in_tok, out_tok = self._estimate_tokens(messages, content)
        self._add_tokens(in_tok, out_tok)
        if content:  # không cache phản hồi rỗng (bị chặn, lỗi tạm) để lần sau còn gọi lại
            self._write_cache_atomic(path, content, input_tokens=in_tok, output_tokens=out_tok)
        return content

    def stream_chat(self, messages, temperature=0.0, **params) -> Iterator[str]:
        """Gọi LLM chế độ phát luồng token (`stream=True`), tương thích với cả cache đĩa và `ScriptedClient` giả lập.

        Khi trúng cache đĩa, nội dung được chia thành các cụm từ ngắn để giao diện nhận luồng mượt mà;
        khi gọi API thật, từng mảnh `delta.content` được phát ngay khi nhận và toàn văn được ghi nguyên tử vào cache.
        """
        self._inc_requests()
        call_params = {"temperature": temperature, **params}
        path = self._cache_path(messages, call_params)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            cached = data["content"]
            self._record_cached_tokens(data, messages, cached)
            for i in range(0, len(cached), 24):
                yield cached[i : i + 24]
            return
        except (FileNotFoundError, json.JSONDecodeError, KeyError):
            pass

        self._throttle()
        try:
            resp = self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                stream=True,
                stream_options={"include_usage": True},
                **call_params,
            )
        except TypeError:
            resp = self.client.chat.completions.create(model=self.model, messages=messages, stream=True, **call_params)
        except openai.BadRequestError as exc:
            if "stream_options" not in str(exc):
                raise
            resp = self.client.chat.completions.create(model=self.model, messages=messages, stream=True, **call_params)
        self._inc_calls()

        # Hỗ trợ tương thích ngược với FakeClient/ScriptedClient trong test chỉ trả object `choices[0].message.content`
        if hasattr(resp, "choices") and not hasattr(resp, "__iter__"):
            usage = getattr(resp, "usage", None)
            full = (resp.choices[0].message.content if resp.choices else None) or ""
            in_tok, out_tok = 0, 0
            if usage is not None:
                in_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
                out_tok = int(getattr(usage, "completion_tokens", 0) or 0)
            elif full:
                in_tok, out_tok = self._estimate_tokens(messages, full)
            self._add_tokens(in_tok, out_tok)
            if full:
                self._write_cache_atomic(path, full, input_tokens=in_tok, output_tokens=out_tok)
                for i in range(0, len(full), 24):
                    yield full[i : i + 24]
            return

        pieces: list[str] = []
        stream_in_tok = 0
        stream_out_tok = 0
        got_usage = False
        for event in resp:
            usage = getattr(event, "usage", None)
            if usage is not None:
                stream_in_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
                stream_out_tok = int(getattr(usage, "completion_tokens", 0) or 0)
                got_usage = True
            choices = getattr(event, "choices", None) or []
            if not choices:
                continue
            delta = getattr(choices[0], "delta", None)
            piece = getattr(delta, "content", None) if delta is not None else None
            if piece is None and hasattr(choices[0], "message"):
                piece = getattr(choices[0].message, "content", None)
            if piece:
                pieces.append(piece)
                yield piece

        full_text = "".join(pieces)
        if not got_usage and full_text:
            stream_in_tok, stream_out_tok = self._estimate_tokens(messages, full_text)
        self._add_tokens(stream_in_tok, stream_out_tok)
        if full_text:
            self._write_cache_atomic(path, full_text, input_tokens=stream_in_tok, output_tokens=stream_out_tok)

    def chat_json(self, messages, temperature=0.0, **params):
        """Gọi LLM và đọc kết quả thành dict JSON; thử lại 1 lần kèm lời nhắc chỉ trả JSON.

        Args:
            messages, temperature, **params: như `chat`.

        Returns:
            dict đọc từ phản hồi.

        Raises:
            ValueError: sau 2 lần vẫn không có JSON hợp lệ; nút gọi tự dùng giá trị mặc định.
        """
        retry = messages + [{"role": "user", "content": JSON_RETRY_HINT}]
        for attempt in (messages, retry):
            parsed = parse_json(self.chat(attempt, temperature, **params))
            if parsed is not None:
                return parsed
            # bỏ bản cache hỏng: lần chạy sau gọi lại API thay vì lặp lại đúng câu trả lời hỏng
            self._cache_path(attempt, {"temperature": temperature, **params}).unlink(missing_ok=True)
        raise ValueError("LLM không trả về JSON hợp lệ sau 2 lần")


def parse_json(text):
    """Lấy đối tượng JSON hợp lệ đầu tiên trong `text` (bỏ ```json, lời dẫn, ngoặc nhọn lạc).

    Returns:
        dict; None nếu không có đối tượng JSON nào.
    """
    text = text or ""
    for start, ch in enumerate(text):
        if ch != "{":
            continue
        try:
            value, _ = _DECODER.raw_decode(text, start)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def _load_env_file(path=ENV_PATH):
    """Nạp KEY=VALUE từ .env, không ghi đè biến đã có trong shell."""
    # shortcut: không hỗ trợ export, giá trị nhiều dòng, comment cuối dòng; đổi sang python-dotenv nếu .env phức tạp hơn
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def from_env(prefix="LLM", cache_dir=CACHE_DIR, env_path=ENV_PATH, max_retries=None, timeout=None):
    """Dựng LLM từ biến môi trường hoặc file .env.

    Args:
        prefix: "LLM" cho tác tử, "JUDGE" cho bộ chấm. Đọc <prefix>_BASE_URL, _API_KEY, _MODEL
            (bắt buộc) và _MIN_INTERVAL, _MAX_RETRIES (tùy chọn).
        cache_dir: thư mục cache.
        env_path: đường dẫn file .env (mặc định ở gốc repo).
        max_retries: số lần SDK thử lại khi gặp 429/5xx; None thì đọc <prefix>_MAX_RETRIES (mặc định 8).
        timeout: giây chờ tối đa mỗi lượt gọi; None dùng mặc định của SDK (600 s).

    Raises:
        RuntimeError: thiếu biến bắt buộc.
    """
    from openai import OpenAI

    _load_env_file(env_path)
    missing = [f"{prefix}_{k}" for k in ("BASE_URL", "API_KEY", "MODEL") if not os.environ.get(f"{prefix}_{k}")]
    if missing:
        raise RuntimeError(f"thiếu biến môi trường: {', '.join(missing)} (xem .env.example)")
    base_url = os.environ[f"{prefix}_BASE_URL"]
    extra = {} if timeout is None else {"timeout": timeout}
    client = OpenAI(
        base_url=base_url,
        api_key=os.environ[f"{prefix}_API_KEY"],
        **extra,
        max_retries=(
            max_retries
            if max_retries is not None
            else int(os.environ.get(f"{prefix}_MAX_RETRIES", DEFAULT_MAX_RETRIES))
        ),
    )
    return LLM(
        client,
        os.environ[f"{prefix}_MODEL"],
        cache_dir,
        base_url,
        float(os.environ.get(f"{prefix}_MIN_INTERVAL", 0)),
    )
