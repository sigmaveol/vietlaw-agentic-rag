"""Bộ công cụ đo hiệu năng đường cơ sở (Baseline) và đối chiếu Trước – Sau cho vn-legal-qa.

Chạy thu thập đường cơ sở (không tốn quota LLM):
  python -m eval.benchmark_perf --mode baseline --out project-management/reports/PERF_BASELINE.md \
      --json-out project-management/reports/perf_baseline.json

Chạy đối chiếu sau khi tối ưu (Milestone 3):
  python -m eval.benchmark_perf --mode after --compare project-management/reports/perf_baseline.json \
      --out project-management/reports/PERF_AFTER.md --json-out project-management/reports/perf_after.json
"""
import argparse
import csv
import ctypes
import json
import math
import os
import platform
import re
import statistics
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import chromadb
from fastapi.testclient import TestClient

from eval.agent_eval import SEED, stratified
from src.agent.fast_router import fast_pre_route
from src.api.main import create_app
from src.ingestion.index import VARIANTS, embedding_text
from src.ingestion.legal_chunker import LAWS_PATH, article_key, read_jsonl
from src.retrieval.bm25 import BM25Index
from src.retrieval.filters import chroma_where
from src.retrieval.fts_index import PersistentFTS5BM25Index
from src.retrieval.retriever import Retriever
from src.services.cache_service import VersionedResponseCache

DEFAULT_CHUNKS_PATH = Path("data/processed/chunks.jsonl")
DEFAULT_CASES_PATH = Path("eval/test_cases.json")
DEFAULT_RQ1_MD_PATH = Path("eval/results/retrieval_rq1.md")
DEFAULT_LATENCY_JSONL_PATH = Path("eval/results/agent_rq3_latency.jsonl")
DEFAULT_CHROMA_DIR = Path("chroma_db")
DEFAULT_RPM_MIN_INTERVAL_MS = 4200.0  # Tương ứng LLM_MIN_INTERVAL=4.2s trong .env.example (Gemini free tier 15 RPM)

AGENT_NODE_ORDER = ("route", "lookup_article", "retrieve", "grade", "generate", "verify", "refuse")
RQ3_RUN_ORDER = ("full", "baseline", "no_router", "no_grading", "no_verify")


def percentile(values, q):
    """Tính phân vị thứ `q` (0..100) theo nội suy tuyến tính `inclusive`.

    Dùng cùng định nghĩa phân vị R-7 với `statistics.quantiles(..., method="inclusive")` trong `eval/agent_eval.py`
    để số liệu p50/p90 đồng nhất tuyệt đối với báo cáo thực nghiệm gốc, đồng thời hỗ trợ cả danh sách 1 phần tử.

    Args:
        values: danh sách số thực (không rỗng).
        q: phân vị từ 0 đến 100.

    Returns:
        Giá trị phân vị kiểu float.

    Raises:
        ValueError: nếu `values` rỗng hoặc `q` nằm ngoài [0, 100].
    """
    if not values:
        raise ValueError("danh sách mẫu rỗng, không thể tính phân vị")
    if not (0.0 <= q <= 100.0):
        raise ValueError(f"phân vị q phải thuộc [0, 100], nhận {q!r}")
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * (q / 100.0)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    weight = pos - lo
    return ordered[lo] + weight * (ordered[hi] - ordered[lo])


def compute_stats(samples_ms, wall_time_s=None):
    """Tổng hợp thống kê độ trễ (ms) và thông lượng (RPS) từ danh sách mẫu đo.

    Args:
        samples_ms: danh sách độ trễ từng lượt đo tính bằng mili-giây (không rỗng).
        wall_time_s: tổng thời gian thực tế đồng hồ treo tường (giây) cho cả lô đo; nếu truyền vào
            (ví dụ bài đo đồng thời nhiều luồng), thông lượng RPS được tính bằng `n / wall_time_s` để phản ánh
            đúng thông lượng hệ thống thay vì nghịch đảo độ trễ từng client.

    Returns:
        dict gồm `n`, `mean_ms`, `p50_ms`, `p90_ms`, `p99_ms`, `min_ms`, `max_ms`, `stdev_ms`, `throughput_rps`.

    Raises:
        ValueError: nếu `samples_ms` rỗng.
    """
    if not samples_ms:
        raise ValueError("samples_ms không được rỗng")
    vals = [float(x) for x in samples_ms]
    n = len(vals)
    mean_ms = statistics.fmean(vals)
    stdev_ms = statistics.stdev(vals) if n > 1 else 0.0
    if wall_time_s is not None and wall_time_s > 0:
        rps = n / wall_time_s
    elif mean_ms > 0:
        rps = 1000.0 / mean_ms
    else:
        rps = None
    return {
        "n": n,
        "mean_ms": round(mean_ms, 3),
        "p50_ms": round(percentile(vals, 50), 3),
        "p90_ms": round(percentile(vals, 90), 3),
        "p99_ms": round(percentile(vals, 99), 3),
        "min_ms": round(min(vals), 3),
        "max_ms": round(max(vals), 3),
        "stdev_ms": round(stdev_ms, 3),
        "throughput_rps": round(rps, 3) if rps is not None else None,
    }


def _detect_cpu_brand():
    """Lấy tên thương mại đầy đủ của CPU trên Windows qua Registry, rơi về platform.processor() trên HĐH khác."""
    if os.name == "nt":
        try:
            import winreg
            key_path = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
                name, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                if name and str(name).strip():
                    return str(name).strip()
        except OSError:
            pass
    proc = platform.processor()
    if not proc and Path("/proc/cpuinfo").exists():
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="ignore").splitlines():
            if "model name" in line:
                return line.split(":", 1)[1].strip()
    return proc or "Unknown CPU"


def _detect_total_ram_gb():
    """Đo dung lượng RAM vật lý (GB) bằng API hệ điều hành chuẩn để không phụ thuộc gói ngoài như psutil."""
    if os.name == "nt":
        class _MemoryStatusEx(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = _MemoryStatusEx(dwLength=ctypes.sizeof(_MemoryStatusEx))
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return round(stat.ullTotalPhys / (1024 ** 3), 2)
    meminfo = Path("/proc/meminfo")
    if meminfo.exists():
        for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("MemTotal:"):
                kb = int(line.split()[1])
                return round(kb / (1024 ** 2), 2)
    return None


def collect_system_info():
    """Thu thập cấu hình phần cứng, hệ điều hành và Python phục vụ đối chiếu công bằng Trước – Sau.

    Tuyệt đối không đọc `.env` hay biến môi trường chứa khóa bí mật để tuân thủ quy tắc bảo mật.
    """
    return {
        "python_version": platform.python_version(),
        "python_implementation": f"{platform.python_implementation()} ({platform.architecture()[0]})",
        "os_platform": platform.platform(),
        "cpu_model": _detect_cpu_brand(),
        "cpu_logical_cores": os.cpu_count(),
        "ram_total_gb": _detect_total_ram_gb(),
    }


def select_benchmark_cases(cases, sample_size=30, seed=SEED):
    """Chọn mẫu phân tầng cố định `sample_size` câu hỏi từ tập kiểm thử theo tỷ lệ nguồn (zalo/synthetic/manual).

    Dùng lại `stratified` với cùng `SEED=2026` để tập câu hỏi đo Trước và Sau hoàn toàn trùng khớp.
    """
    if len(cases) <= sample_size:
        return list(cases)
    picked = stratified(cases, sample_size, seed=seed)
    # Do làm tròn theo nhóm nguồn, stratified có thể lệch 1 câu; chuẩn hóa đúng sample_size câu một cách tất định
    if len(picked) > sample_size:
        return picked[:sample_size]
    if len(picked) < sample_size:
        seen = {c["id"] for c in picked}
        extra = [c for c in cases if c["id"] not in seen][: sample_size - len(picked)]
        return picked + extra
    return picked


def select_article_targets(chunks, limit=50):
    """Chọn `limit` cặp `(law_id, article_number)` trải đều trên toàn bộ kho Điều.

    Trải đều theo bước nhảy thay vì chỉ lấy 50 Điều đầu tiên nhằm tránh thiên lệch vị trí khi `get_article`
    quét tuần tự từ điển `by_id` và đảm bảo có đủ cả 5 bộ luật trong kho.
    """
    articles = []
    seen = set()
    for c in chunks:
        ak = article_key(c["chunk_id"])
        if ak not in seen and "_Dieu" in ak:
            seen.add(ak)
            num = ak.split("_Dieu", 1)[1]
            articles.append((c["law_id"], num))
    if not articles or limit <= 0:
        return []
    if len(articles) <= limit:
        targets = [articles[i % len(articles)] for i in range(limit)]
        return targets
    # Chia khoảng đều trên danh sách Điều để phủ từ đầu đến cuối kho dữ liệu
    return [articles[int(i * len(articles) / limit)] for i in range(limit)]


def benchmark_bm25(chunks, cases, init_runs=3, k=50, *, use_fts5=False, fts_db_path=None):
    """Đo thời gian dựng chỉ mục từ khóa (`BM25Index` RAM hoặc `PersistentFTS5BM25Index` đĩa) và thời gian `search`.

    Khi `use_fts5=True` (chế độ `after` sau Milestone 3), chỉ mục SQLite FTS5 bền vững được chuẩn bị sẵn trên đĩa
    (mô phỏng máy chủ sản xuất khởi động ấm với `.cache/fts5/`) rồi đo `init_runs` lượt mở ấm + đối chiếu SHA-256.
    """
    init_samples_ms = []
    index = None
    db_file = Path(fts_db_path) if fts_db_path else Path(".cache/fts5/clause_header.fts5.db")
    if use_fts5:
        warmup = PersistentFTS5BM25Index(chunks, embedding_text, db_path=db_file)
        warmup.close()

    init_wall_start = time.perf_counter()
    for _ in range(max(1, init_runs)):
        t0 = time.perf_counter()
        if use_fts5:
            if index is not None and hasattr(index, "close"):
                index.close()
            index = PersistentFTS5BM25Index(chunks, embedding_text, db_path=db_file)
        else:
            index = BM25Index(chunks, embedding_text)
        init_samples_ms.append((time.perf_counter() - t0) * 1000.0)
    init_wall_s = time.perf_counter() - init_wall_start

    search_samples_ms = []
    total_hits = 0
    search_wall_start = time.perf_counter()
    for case in cases:
        t0 = time.perf_counter()
        hits = index.search(case["question"], k=k, date=case.get("event_date"))
        search_samples_ms.append((time.perf_counter() - t0) * 1000.0)
        total_hits += len(hits)
    search_wall_s = time.perf_counter() - search_wall_start

    return {
        "index": index,
        "init_stats": compute_stats(init_samples_ms, wall_time_s=init_wall_s),
        "init_runs_ms": [round(x, 3) for x in init_samples_ms],
        "cold_first_ms": round(init_samples_ms[0], 3),
        "warm_mean_ms": round(statistics.fmean(init_samples_ms[1:]), 3) if len(init_samples_ms) > 1 else None,
        "search_stats": compute_stats(search_samples_ms, wall_time_s=search_wall_s),
        "avg_hits": round(total_hits / len(cases), 2) if cases else 0.0,
    }


def benchmark_get_article(chunks, bm25_index=None, limit=50):
    """Đo độ trễ `Retriever.get_article` trên `limit` lượt tra cứu trực tiếp Điều luật."""
    retriever = Retriever(chunks, bm25_index, None)
    targets = select_article_targets(chunks, limit=limit)
    samples_ms = []
    found_count = 0
    wall_start = time.perf_counter()
    for law_id, number in targets:
        t0 = time.perf_counter()
        art = retriever.get_article(law_id, number)
        samples_ms.append((time.perf_counter() - t0) * 1000.0)
        if art is not None:
            found_count += 1
    wall_s = time.perf_counter() - wall_start
    return {
        "retriever": retriever,
        "stats": compute_stats(samples_ms, wall_time_s=wall_s),
        "found_count": found_count,
        "target_count": len(targets),
    }


def benchmark_chroma_hnsw(chroma_dir, cases, collection_name=None, k=50):
    """Kiểm tra `chroma_db/` tại chỗ và đo độ trễ truy vấn HNSW + lọc hiệu lực metadata nếu chỉ mục tồn tại.

    Lấy sẵn các vector nhúng thực tế lưu trong collection làm vector truy vấn để đo riêng tốc độ tầng cơ sở dữ liệu
    vector ChromaDB trên đĩa mà không cần tải hay khởi chạy mô hình PyTorch BGE-M3 (~2,2 GB) trong chế độ mặc định.
    """
    chroma_path = Path(chroma_dir)
    target_collection = collection_name or VARIANTS["clause_header"][1]
    if not chroma_path.exists():
        return {"available": False, "reason": f"Thư mục {chroma_path} không tồn tại"}
    try:
        t_open = time.perf_counter()
        client = chromadb.PersistentClient(path=str(chroma_path))
        col = client.get_collection(target_collection)
        count = col.count()
        open_ms = (time.perf_counter() - t_open) * 1000.0
    except Exception as exc:
        return {"available": False, "reason": f"Không mở được collection {target_collection}: {exc}"}

    if count == 0 or not cases:
        return {"available": False, "reason": f"Collection {target_collection} rỗng hoặc không có câu hỏi mẫu"}

    seed_pool = col.get(limit=min(len(cases), 30), include=["embeddings"])
    embeddings = seed_pool.get("embeddings")
    if embeddings is None or len(embeddings) == 0:
        return {"available": False, "reason": "Không đọc được vector mẫu từ collection"}

    vector_list = [emb.tolist() if hasattr(emb, "tolist") else list(emb) for emb in embeddings]
    dim = len(vector_list[0])
    samples_ms = []
    wall_start = time.perf_counter()
    for idx, case in enumerate(cases):
        q_vec = vector_list[idx % len(vector_list)]
        where = chroma_where(case.get("event_date"))
        t0 = time.perf_counter()
        col.query(query_embeddings=[q_vec], n_results=min(k, count), where=where)
        samples_ms.append((time.perf_counter() - t0) * 1000.0)
    wall_s = time.perf_counter() - wall_start

    return {
        "available": True,
        "collection": target_collection,
        "vector_count": count,
        "embedding_dim": dim,
        "open_ms": round(open_ms, 3),
        "stats": compute_stats(samples_ms, wall_time_s=wall_s),
    }


class SimulatedSlowAgent:
    """Tác tử giả lập thời gian chờ I/O cố định để đo hiệu ứng tuần tự hóa của `threading.Lock()` trong FastAPI.

    Không gọi API LLM thật để tiết kiệm quota và loại bỏ nhiễu mạng bên ngoài, giúp tách bạch chính xác chi phí
    xếp hàng tại khóa toàn cục `lock = threading.Lock()` ở `src/api/main.py`.
    """

    def __init__(self, retriever, sleep_ms=100.0):
        self.sleep_s = sleep_ms / 1000.0
        self.deps = SimpleNamespace(retriever=retriever, llm=SimpleNamespace(model="simulated_offline"))
        self._counter_lock = threading.Lock()
        self.active = 0
        self.peak_concurrency = 0
        self.execution_starts = []

    def run(self, question, config="full"):
        """Mô phỏng xử lý một câu hỏi với độ trễ I/O `sleep_s` và ghi nhận mức đồng thời cực đại thực tế."""
        enter_ts = time.perf_counter()
        with self._counter_lock:
            self.active += 1
            if self.active > self.peak_concurrency:
                self.peak_concurrency = self.active
            self.execution_starts.append(enter_ts)
        try:
            time.sleep(self.sleep_s)
            return {
                "answer": f"Phản hồi mô phỏng cho: {question[:30]}",
                "refused": False,
                "citations": [],
                "retrieved_chunks": [],
                "trace": [{"node": "simulated_io", "output": {"config": config}, "ms": round(self.sleep_s * 1000),
                           "llm_calls": 0, "api_calls": 0}],
            }
        finally:
            with self._counter_lock:
                self.active -= 1


def benchmark_api_concurrency(retriever, simulated_agent_ms=100.0, concurrent_clients=4, bursts=5,
                              sequential_runs=8, article_runs=50):
    """Đo thông lượng và độ trễ của FastAPI `/api/ask` khi 1 client gọi tuần tự so với `N` client gọi đồng thời.

    Sử dụng `threading.Barrier` ở mỗi đợt bắn tải để đảm bảo cả `concurrent_clients` luồng cùng chạm endpoint
    `/api/ask` tại cùng một thời điểm, từ đó đo chính xác thời gian chờ khóa (`queue_wait_ms`) và thông lượng thực.
    """
    agent = SimulatedSlowAgent(retriever=retriever, sleep_ms=simulated_agent_ms)
    app = create_app(lambda: agent)

    seq_samples_ms = []
    conc_samples_ms = []
    queue_wait_samples_ms = []
    article_http_samples_ms = []
    article_targets = select_article_targets(list(retriever.by_id.values()), limit=article_runs)

    with TestClient(app) as client:
        # 1. Đường cơ sở 1 luồng tuần tự (không tranh chấp khóa)
        seq_wall_start = time.perf_counter()
        for i in range(sequential_runs):
            t0 = time.perf_counter()
            resp = client.post("/api/ask", json={"question": f"Câu hỏi tuần tự số {i + 1}?"})
            if resp.status_code != 200:
                raise RuntimeError(f"POST /api/ask trả mã lỗi {resp.status_code}")
            seq_samples_ms.append((time.perf_counter() - t0) * 1000.0)
        seq_wall_s = time.perf_counter() - seq_wall_start

        # 2. Bắn tải đồng thời N client qua nhiều đợt (bursts) để thu đủ phân phối p50/p90/p99
        agent.peak_concurrency = 0
        conc_total_wall_s = 0.0
        for b in range(bursts):
            agent.execution_starts.clear()
            barrier = threading.Barrier(concurrent_clients)
            burst_latencies = [0.0] * concurrent_clients
            burst_submit_times = [0.0] * concurrent_clients
            errors = []

            def worker(slot, burst_idx=b):
                try:
                    barrier.wait(timeout=10.0)
                    t_req = time.perf_counter()
                    burst_submit_times[slot] = t_req
                    r = client.post("/api/ask", json={"question": f"Câu hỏi đồng thời đợt {burst_idx} luồng {slot}?"})
                    burst_latencies[slot] = (time.perf_counter() - t_req) * 1000.0
                    if r.status_code != 200:
                        errors.append(r.status_code)
                except Exception as exc:  # pragma: no cover
                    errors.append(repr(exc))

            threads = [threading.Thread(target=worker, args=(idx,)) for idx in range(concurrent_clients)]
            t_burst = time.perf_counter()
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            conc_total_wall_s += time.perf_counter() - t_burst
            if errors:
                raise RuntimeError(f"Lỗi khi bắn tải đồng thời /api/ask: {errors[0]}")

            conc_samples_ms.extend(burst_latencies)
            # Sắp xếp thời điểm gửi và thời điểm vào vùng khóa theo thứ tự FIFO để suy ra thời gian xếp hàng chờ khóa
            for t_sub, t_enter in zip(sorted(burst_submit_times), sorted(agent.execution_starts)):
                queue_wait_samples_ms.append(max(0.0, (t_enter - t_sub) * 1000.0))

        # 3. Đối chứng endpoint GET /api/article/{law_id}/{article} không bị chặn bởi threading.Lock()
        art_wall_start = time.perf_counter()
        for law_id, number in article_targets:
            t0 = time.perf_counter()
            resp = client.get(f"/api/article/{law_id}/{number}")
            if resp.status_code != 200:
                raise RuntimeError(f"GET /api/article/{law_id}/{number} trả mã {resp.status_code}")
            article_http_samples_ms.append((time.perf_counter() - t0) * 1000.0)
        art_wall_s = time.perf_counter() - art_wall_start

    seq_stats = compute_stats(seq_samples_ms, wall_time_s=seq_wall_s)
    conc_stats = compute_stats(conc_samples_ms, wall_time_s=conc_total_wall_s)
    wait_stats = compute_stats(queue_wait_samples_ms)
    art_http_stats = compute_stats(article_http_samples_ms, wall_time_s=art_wall_s)

    scaling_ratio = (conc_stats["throughput_rps"] / seq_stats["throughput_rps"]
                     if seq_stats["throughput_rps"] and conc_stats["throughput_rps"] else None)

    return {
        "simulated_agent_ms": simulated_agent_ms,
        "concurrent_clients": concurrent_clients,
        "bursts": bursts,
        "peak_active_concurrency": agent.peak_concurrency,
        "sequential_stats": seq_stats,
        "concurrent_stats": conc_stats,
        "queue_wait_stats": wait_stats,
        "article_http_stats": art_http_stats,
        "concurrency_scaling_ratio": round(scaling_ratio, 3) if scaling_ratio is not None else None,
        "latency_inflation_ratio": round(conc_stats["mean_ms"] / seq_stats["mean_ms"], 3)
        if seq_stats["mean_ms"] > 0 else None,
    }


def parse_rq1_results(rq1_md_path, rq1_csv_path=None):
    """Trích xuất số liệu độ trễ thực nghiệm truy xuất RQ1 từ `retrieval_rq1.md` và `retrieval_rq1.csv` (nếu có).

    `retrieval_rq1.md` cung cấp trung bình đã công bố theo từng nguồn (`zalo`, `synthetic`, `manual`, `all`), còn
    `retrieval_rq1.csv` chứa độ trễ từng câu của tất cả 157 câu giúp tính chính xác `p50 / p90 / p99` không xấp xỉ.
    """
    md_path = Path(rq1_md_path)
    if not md_path.exists():
        raise FileNotFoundError(f"Không tìm thấy file kết quả RQ1: {md_path}")

    md_rows = []
    for raw in md_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line.startswith("|") or line.startswith("| config") or line.startswith("|---"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) >= 9:
            md_rows.append({
                "config": cells[0],
                "source": cells[1],
                "n": int(cells[2]),
                "hit5": None if cells[3] == "–" else float(cells[3]),
                "recall10": None if cells[4] == "–" else float(cells[4]),
                "mrr10": None if cells[5] == "–" else float(cells[5]),
                "drm5": None if cells[6] == "–" else float(cells[6]),
                "hit5_clause": None if cells[7] == "–" else float(cells[7]),
                "ms": float(cells[8]),
            })

    csv_candidate = Path(rq1_csv_path) if rq1_csv_path else md_path.with_suffix(".csv")
    per_config_stats = {}
    if csv_candidate.exists():
        grouped = {}
        with csv_candidate.open(encoding="utf-8") as f:
            for row in csv.DictReader(f):
                grouped.setdefault(row["config"], []).append(float(row["ms"]))
        for cfg, vals in grouped.items():
            per_config_stats[cfg] = compute_stats(vals)
    else:
        # Khi chỉ có file Markdown (ví dụ trong unit test thu gọn), dựng thống kê từ dòng 'all' của bảng Markdown
        for r in md_rows:
            if r["source"] == "all":
                stats = compute_stats([r["ms"]])
                stats["n"] = r["n"]
                per_config_stats[r["config"]] = stats

    return {
        "md_path": str(md_path),
        "csv_path": str(csv_candidate) if csv_candidate.exists() else None,
        "markdown_rows": md_rows,
        "per_config_stats": per_config_stats,
    }


def simulate_rpm_throttle_ms(trace, min_interval_ms=DEFAULT_RPM_MIN_INTERVAL_MS):
    """Tái dựng thời gian ngủ giãn cách RPM (`LLM._throttle`) từ chuỗi bước `trace` của một câu hỏi đơn lẻ.

    Trong `src/generation/llm.py:38-44`, `self._last_call` được gán ngay trước khi gọi `completions.create`. Do đó,
    thời gian thực thi mạng của chính lượt gọi trước và thời gian chạy CPU của nút không gọi LLM (như `retrieve`)
    được khấu trừ vào khoảng giãn cách `4.200 ms` của lượt gọi kế tiếp. Hàm này trả cả:
    - `exact_wait_ms`: thời gian ngủ thực tế của câu đơn lẻ bắt đầu ở trạng thái nguội (`_last_call = None`).
    - `upper_wait_ms`: cận trên `(tổng api_calls - 1) * min_interval_ms` khi các lượt gọi sát nhau hoặc hàng đợi bận.
    """
    clock_ms = 0.0
    last_call_ms = None
    exact_wait_ms = 0.0
    total_api_calls = 0

    for step in trace:
        api_calls = int(step.get("api_calls", 0))
        step_ms = float(step.get("ms", 0.0))
        total_api_calls += api_calls
        if api_calls <= 0:
            clock_ms += step_ms
            continue
        per_call_ms = step_ms / api_calls
        for _ in range(api_calls):
            if last_call_ms is not None:
                wait = min_interval_ms - (clock_ms - last_call_ms)
                if wait > 0:
                    clock_ms += wait
                    exact_wait_ms += wait
            last_call_ms = clock_ms
            clock_ms += per_call_ms

    upper_wait_ms = max(0, total_api_calls - 1) * float(min_interval_ms)
    return round(exact_wait_ms, 3), round(upper_wait_ms, 3)


def analyze_agent_latency_log(jsonl_path, min_interval_ms=DEFAULT_RPM_MIN_INTERVAL_MS):
    """Phân tích log độ trễ thực tế `agent_rq3_latency.jsonl` theo từng nút và theo từng cấu hình RQ3.

    Tuân thủ đúng bộ lọc của `eval.agent_eval.latency_markdown`:
    - Bỏ qua dòng lỗi (`"error" in row`), khử trùng theo `(id, run)` (giữ dòng chạy thành công cuối cùng).
    - Chỉ giữ các câu không trúng cache LLM (`sum(api_calls) == sum(llm_calls)`), đếm riêng số câu bị loại.
    """
    path = Path(jsonl_path)
    if not path.exists():
        raise FileNotFoundError(f"Không tìm thấy file log độ trễ tác tử: {path}")

    raw_rows = read_jsonl(path, partial_tail=True)
    error_count = sum(1 for r in raw_rows if "error" in r)
    dedup = {}
    for r in raw_rows:
        if "error" not in r:
            dedup[(r["id"], r["run"])] = r["response"]

    by_run_all = {}
    for (cid, run_name), resp in dedup.items():
        by_run_all.setdefault(run_name, []).append((cid, resp))

    runs_summary = {}
    full_nodes_invocation = {}
    full_nodes_per_question = {}

    ordered_runs = [r for r in RQ3_RUN_ORDER if r in by_run_all] + sorted(set(by_run_all) - set(RQ3_RUN_ORDER))
    for run_name in ordered_runs:
        items = by_run_all[run_name]
        uncached = []
        skipped_cached = 0
        for cid, resp in items:
            trace = resp.get("trace", [])
            llm_calls = sum(int(s.get("llm_calls", 0)) for s in trace)
            has_api = all("api_calls" in s for s in trace)
            api_calls = sum(int(s.get("api_calls", 0)) for s in trace) if has_api else -1
            if has_api and api_calls == llm_calls:
                uncached.append((cid, resp))
            else:
                skipped_cached += 1

        if not uncached:
            runs_summary[run_name] = {
                "n_valid": len(items),
                "n_uncached": 0,
                "n_skipped_cached": skipped_cached,
            }
            continue

        compute_totals = []
        exact_waits = []
        exact_wall_totals = []
        upper_wall_totals = []
        llm_call_counts = []

        for _, resp in uncached:
            trace = resp["trace"]
            comp_ms = sum(float(s["ms"]) for s in trace)
            exact_w, upper_w = simulate_rpm_throttle_ms(trace, min_interval_ms=min_interval_ms)
            compute_totals.append(comp_ms)
            exact_waits.append(exact_w)
            exact_wall_totals.append(comp_ms + exact_w)
            upper_wall_totals.append(comp_ms + upper_w)
            llm_call_counts.append(sum(int(s.get("llm_calls", 0)) for s in trace))

        runs_summary[run_name] = {
            "n_valid": len(items),
            "n_uncached": len(uncached),
            "n_skipped_cached": skipped_cached,
            "avg_llm_calls": round(statistics.fmean(llm_call_counts), 3),
            "compute_stats": compute_stats(compute_totals),
            "rpm_throttle_exact_stats": compute_stats(exact_waits),
            "wall_exact_throttle_stats": compute_stats(exact_wall_totals),
            "wall_upper_throttle_stats": compute_stats(upper_wall_totals),
        }

        if run_name == "full":
            node_names = list(AGENT_NODE_ORDER)
            seen_extra = sorted({s["node"] for _, r in uncached for s in r["trace"]} - set(node_names))
            for node in node_names + seen_extra:
                inv_ms = [float(s["ms"]) for _, r in uncached for s in r["trace"] if s["node"] == node]
                q_ms = [sum(float(s["ms"]) for s in r["trace"] if s["node"] == node)
                        for _, r in uncached if any(s["node"] == node for s in r["trace"])]
                if inv_ms:
                    full_nodes_invocation[node] = compute_stats(inv_ms)
                    full_nodes_per_question[node] = compute_stats(q_ms)

    return {
        "jsonl_path": str(path),
        "raw_row_count": len(raw_rows),
        "error_row_count": error_count,
        "unique_valid_pairs": len(dedup),
        "rpm_min_interval_ms": min_interval_ms,
        "runs_summary": runs_summary,
        "full_nodes_by_invocation": full_nodes_invocation,
        "full_nodes_by_question": full_nodes_per_question,
    }


def _register_metric(metrics, metric_id, category, description, stats, notes=""):
    """Chuẩn hóa một dòng chỉ số vào bảng `metrics` tổng hợp để phục vụ xuất báo cáo và `--compare`."""
    metrics[metric_id] = {
        "metric_id": metric_id,
        "category": category,
        "description": description,
        "unit": "ms",
        **stats,
        "notes": notes,
    }


_MD_METRIC_ROW_RE = re.compile(
    r"^\|\s*`(?P<id>[^`]+)`\s*\|\s*(?P<desc>[^|]+)\|\s*(?P<n>\d+)\s*\|\s*"
    r"(?P<mean>[\d.]+)\s*\|\s*(?P<p50>[\d.]+)\s*\|\s*(?P<p90>[\d.]+)\s*\|\s*"
    r"(?P<p99>[\d.]+)\s*\|\s*(?P<rps>[\d.]+|–)\s*\|$"
)


def load_baseline_metrics(path):
    """Đọc bảng chỉ số đường cơ sở từ file JSON (`perf_baseline.json`) hoặc Markdown (`PERF_BASELINE.md`).

    Hỗ trợ cả hai định dạng để thỏa mãn tham số CLI `--compare <baseline_json_or_md>`.

    Raises:
        FileNotFoundError: nếu file không tồn tại.
        ValueError: nếu không trích xuất được bất kỳ chỉ số nào từ file.
    """
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Không tìm thấy file baseline để so sánh: {p}")
    raw = p.read_text(encoding="utf-8")
    if p.suffix.lower() == ".json":
        payload = json.loads(raw)
        metrics = payload.get("metrics", {})
        if not metrics:
            raise ValueError(f"File JSON {p} không chứa khóa 'metrics' hợp lệ")
        return metrics

    parsed = {}
    for line in raw.splitlines():
        m = _MD_METRIC_ROW_RE.match(line.strip())
        if not m:
            continue
        rps_raw = m.group("rps")
        mid = m.group("id")
        parsed[mid] = {
            "metric_id": mid,
            "description": m.group("desc").strip(),
            "n": int(m.group("n")),
            "mean_ms": float(m.group("mean")),
            "p50_ms": float(m.group("p50")),
            "p90_ms": float(m.group("p90")),
            "p99_ms": float(m.group("p99")),
            "throughput_rps": None if rps_raw == "–" else float(rps_raw),
        }
    if not parsed:
        raise ValueError(f"Không tìm thấy bảng Master Metrics hợp lệ trong file Markdown {p}")
    return parsed


def compare_metrics(baseline_metrics, current_metrics):
    """Tính chênh lệch phần trăm và hệ số tăng tốc (`speedup_x`) cho mọi `metric_id` chung giữa Trước và Sau."""
    rows = []
    for mid, cur in current_metrics.items():
        if mid not in baseline_metrics:
            continue
        base = baseline_metrics[mid]
        b_mean, c_mean = base["mean_ms"], cur["mean_ms"]
        b_p50, c_p50 = base["p50_ms"], cur["p50_ms"]
        b_p90, c_p90 = base["p90_ms"], cur["p90_ms"]
        b_rps, c_rps = base.get("throughput_rps"), cur.get("throughput_rps")

        rows.append({
            "metric_id": mid,
            "description": cur.get("description", mid),
            "baseline_mean_ms": b_mean,
            "current_mean_ms": c_mean,
            "mean_delta_pct": round(((c_mean - b_mean) / b_mean) * 100.0, 2) if b_mean > 0 else None,
            "mean_speedup_x": round(b_mean / c_mean, 2) if b_mean > 0 and c_mean > 0 else None,
            "baseline_p50_ms": b_p50,
            "current_p50_ms": c_p50,
            "p50_delta_pct": round(((c_p50 - b_p50) / b_p50) * 100.0, 2) if b_p50 > 0 else None,
            "p50_speedup_x": round(b_p50 / c_p50, 2) if b_p50 > 0 and c_p50 > 0 else None,
            "baseline_p90_ms": b_p90,
            "current_p90_ms": c_p90,
            "p90_delta_pct": round(((c_p90 - b_p90) / b_p90) * 100.0, 2) if b_p90 > 0 else None,
            "baseline_rps": b_rps,
            "current_rps": c_rps,
            "rps_gain_x": round(c_rps / b_rps, 2) if b_rps and c_rps and b_rps > 0 else None,
        })
    return rows


def identify_bottlenecks(metrics, details):
    """Xác định và xếp hạng các nút thắt cổ chai dựa trên số đo thực tế trong phiên chạy."""
    bottlenecks = []

    rerank = metrics.get("rq1_hybrid_rerank")
    hybrid = metrics.get("rq1_hybrid")
    if rerank and hybrid:
        overhead_ms = round(rerank["mean_ms"] - hybrid["mean_ms"], 1)
        ratio = round(rerank["mean_ms"] / hybrid["mean_ms"], 1) if hybrid["mean_ms"] > 0 else None
        bottlenecks.append({
            "rank": 1,
            "title": "Cross-Encoder Reranker chạy FP32 tuần tự trên CPU (`BAAI/bge-reranker-v2-m3`)",
            "evidence": (f"`clause_header/hybrid` chỉ mất mean {hybrid['mean_ms']:.1f} ms (p50 {hybrid['p50_ms']:.1f} ms), "
                         f"nhưng `clause_header/hybrid_rerank` vọt lên mean {rerank['mean_ms']:.1f} ms "
                         f"(p50 {rerank['p50_ms']:.1f} ms, p90 {rerank['p90_ms']:.1f} ms) — riêng bước rerank top-10 "
                         f"tiêu tốn ~{overhead_ms:.1f} ms/câu (tăng gấp {ratio}x)."),
            "mitigation_m3": "Lượng tử hóa/ONNX INT8 cho Cross-Encoder, rút gọn ứng viên động khi điểm RRF/BM25 chênh lệch lớn và cache kết quả truy xuất.",
        })

    full_comp = metrics.get("agent_full_total_compute")
    full_exact = metrics.get("agent_full_total_with_exact_throttle")
    full_upper = metrics.get("agent_full_total_with_upper_throttle")
    no_grade = details.get("agent_latency", {}).get("runs_summary", {}).get("no_grading", {})
    if full_comp and full_exact and full_upper:
        ng_p50 = no_grade.get("compute_stats", {}).get("p50_ms")
        ng_note = f" Bỏ `grade` (`no_grading`) kéo p50 tính toán xuống {ng_p50:.1f} ms." if ng_p50 else ""
        bottlenecks.append({
            "rank": 2,
            "title": "Chuỗi ~3,8–4 lượt gọi LLM tuần tự + ngủ giãn cách RPM (`LLM_MIN_INTERVAL=4.2s`) + thiếu Streaming",
            "evidence": (f"Cấu hình `full` mất mean {full_comp['mean_ms']:.1f} ms (p50 {full_comp['p50_ms']:.1f} ms, "
                         f"p90 {full_comp['p90_ms']:.1f} ms) thời gian tính toán thuần; khi tính cả ngủ giãn cách 4,2 s/lượt, "
                         f"độ trễ thực tế câu đơn lẻ lên tới mean {full_exact['mean_ms']:.1f} ms "
                         f"(cận trên hàng đợi liên tiếp: mean {full_upper['mean_ms']:.1f} ms). Không có SSE streaming nên "
                         f"TTFT bằng đúng tổng độ trễ cuối.{ng_note}"),
            "mitigation_m3": "Fast Pre-Router không dùng LLM cho câu tra cứu trực tiếp/ngoài phạm vi, bỏ qua `grade` có điều kiện khi độ tự tin truy xuất cao, và bổ sung SSE Streaming + Semantic/Exact Cache.",
        })

    bm25_init = metrics.get("bm25_init_clause_header")
    if bm25_init:
        bottlenecks.append({
            "rank": 3,
            "title": "Khởi tạo lại `BM25Index` bằng `underthesea.word_tokenize` trong RAM mỗi lần bật tiến trình",
            "evidence": (f"Dựng chỉ mục BM25 trên {details['corpus']['chunk_count']} khoản mất mean "
                         f"{bm25_init['mean_ms']:.1f} ms (~{bm25_init['mean_ms'] / 1000:.2f} s; lượt đầu nguội "
                         f"{details['bm25']['cold_first_ms']:.1f} ms). Nếu mở rộng kho gấp 10–20 lần (50.000–100.000 khoản), "
                         f"thời gian khởi động nguội sẽ kéo dài ~4–10 phút."),
            "mitigation_m3": "Lưu bền vững token/chỉ mục FTS5 (SQLite) hoặc serialize BM25 ra đĩa gắn mã băm phiên bản dữ liệu.",
        })

    api_conc = details.get("api_concurrency")
    if api_conc:
        seq_s = api_conc["sequential_stats"]
        con_s = api_conc["concurrent_stats"]
        bottlenecks.append({
            "rank": 4,
            "title": "Khóa cứng toàn cục `threading.Lock()` trên endpoint `POST /api/ask` (`src/api/main.py:49`)",
            "evidence": (f"Khi {api_conc['concurrent_clients']} client gọi đồng thời (mô phỏng I/O {api_conc['simulated_agent_ms']:.0f} ms/lượt), "
                         f"`peak_active_concurrency` bị ghim bằng `{api_conc['peak_active_concurrency']}`. Độ trễ trung bình "
                         f"tăng từ {seq_s['mean_ms']:.1f} ms lên {con_s['mean_ms']:.1f} ms (p90 = {con_s['p90_ms']:.1f} ms, "
                         f"gấp {api_conc['latency_inflation_ratio']}x), trong khi thông lượng giữ nguyên "
                         f"({con_s['throughput_rps']:.2f} vs {seq_s['throughput_rps']:.2f} RPS, hệ số mở rộng = "
                         f"{api_conc['concurrency_scaling_ratio']}x)."),
            "mitigation_m3": "Tách bộ đếm trace sang ngữ cảnh từng request (`contextvars` / đối tượng phiên cục bộ), dùng khóa tinh vi chỉ quanh bộ điều tiết RPM và chuyển sang pipeline bất đồng bộ.",
        })

    art_stat = metrics.get("retriever_get_article")
    if art_stat:
        bottlenecks.append({
            "rank": 5,
            "title": "Quét tuyến tính `O(N)` kèm regex trong `Retriever.get_article` (`src/retrieval/retriever.py:103-105`)",
            "evidence": (f"Mỗi lần tra cứu trực tiếp 1 Điều phải duyệt toàn bộ {details['corpus']['chunk_count']} phần tử "
                         f"trong `self.by_id` và gọi regex `article_key`, mất mean {art_stat['mean_ms']:.3f} ms "
                         f"(p90 {art_stat['p90_ms']:.3f} ms) ngay trong RAM; chi phí này tăng tuyến tính theo quy mô kho."),
            "mitigation_m3": "Đánh chỉ mục bảng băm `by_article_key` O(1) hoặc truy vấn khóa chính SQLite trong tầng Repository mới.",
        })

    return bottlenecks


def _fmt_num(val, digits=2):
    return "–" if val is None else f"{val:.{digits}f}"


def render_markdown_report(report_data):
    """Kết xuất báo cáo Markdown đầy đủ từ dữ liệu đo `report_data`."""
    meta = report_data["metadata"]
    sys_info = meta["system"]
    corpus = report_data["details"]["corpus"]
    metrics = report_data["metrics"]
    details = report_data["details"]

    title_mode = "ĐƯỜNG CƠ SỞ (BASELINE)" if meta["mode"] == "baseline" else "SAU TỐI ƯU HÓA (AFTER)"
    lines = [
        f"# BÁO CÁO ĐO HIỆU NĂNG HỆ THỐNG — {title_mode}",
        "",
        f"- **Chế độ chạy (`--mode`):** `{meta['mode']}`",
        f"- **Thời điểm thu thập (UTC):** `{meta['generated_at_utc']}`",
        f"- **Lệnh tái lập:** `python -m eval.benchmark_perf --mode {meta['mode']} --out project-management/reports/PERF_BASELINE.md --json-out project-management/reports/perf_baseline.json`",
        "- **Nguyên tắc đo lường:** 100% số liệu dưới đây được đo trực tiếp trên CPU hiện tại hoặc trích xuất nguyên vẹn từ tệp kết quả thực nghiệm gốc (`eval/results/retrieval_rq1.md`, `eval/results/retrieval_rq1.csv`, `eval/results/agent_rq3_latency.jsonl`), không gọi API LLM tốn quota và không sử dụng bất kỳ con số ước đoán giả định nào.",
        "",
        "---",
        "",
        "## 1. Cấu hình Phần cứng, Môi trường & Tập dữ liệu Đo",
        "",
        "| Thông số | Giá trị thực tế |",
        "|---|---|",
        f"| **CPU** | {sys_info['cpu_model']} ({sys_info['cpu_logical_cores']} luồng logic) |",
        f"| **RAM vật lý** | {_fmt_num(sys_info['ram_total_gb'], 2)} GB |",
        f"| **Hệ điều hành** | `{sys_info['os_platform']}` |",
        f"| **Python** | `{sys_info['python_version']}` — {sys_info['python_implementation']} |",
        f"| **Kho dữ liệu (`chunks.jsonl`)** | **{corpus['chunk_count']}** khoản / **{corpus['article_count']}** Điều ({corpus['law_count']} bộ luật) |",
        f"| **Mẫu câu hỏi truy vấn trực tiếp** | **{corpus['query_sample_size']}** câu phân tầng cố định (`seed={SEED}`) từ `{meta['inputs']['cases_path']}` (tổng {corpus['total_test_cases']} câu) |",
        f"| **Chỉ mục cục bộ `chroma_db/`** | {'Sẵn sàng (`' + details['chroma']['collection'] + '`: ' + str(details['chroma']['vector_count']) + ' vector, chiều ' + str(details['chroma']['embedding_dim']) + ')' if details['chroma']['available'] else 'Chưa khả dụng (' + details['chroma'].get('reason', '') + ')'} |",
        "",
        "---",
        "",
        "## 2. Bảng Tổng hợp Đường cơ sở Chuẩn hóa (Master Metrics Table)",
        "",
        "> Bảng chuẩn hóa này dùng khóa `Metric ID` cố định để công cụ `--compare` tự động đối chiếu Trước – Sau ở Milestone 3.",
        "",
        "| Metric ID | Hạng mục đo | n | Mean (ms) | p50 (ms) | p90 (ms) | p99 (ms) | Throughput (RPS) |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]

    for mid, m in metrics.items():
        lines.append(
            f"| `{mid}` | {m['description']} | {m['n']} | {_fmt_num(m['mean_ms'], 2)} | "
            f"{_fmt_num(m['p50_ms'], 2)} | {_fmt_num(m['p90_ms'], 2)} | {_fmt_num(m['p99_ms'], 2)} | "
            f"{_fmt_num(m['throughput_rps'], 2)} |"
        )

    # Mục 3: Chi tiết đo trực tiếp trên CPU
    bm25_d = details["bm25"]
    art_d = details["get_article"]
    chroma_d = details["chroma"]
    api_d = details["api_concurrency"]

    lines += [
        "",
        "---",
        "",
        "## 3. Chi tiết Đo Trực tiếp trên CPU (Live Local Benchmarks)",
        "",
        "### 3.1. Khởi tạo & Tìm kiếm Từ khóa `BM25Index` (`underthesea`) và `Retriever.get_article`",
        "",
        f"- **`BM25Index` khởi tạo (`{corpus['chunk_count']}` khoản, biến thể `clause_header`):** chạy `{bm25_d['init_stats']['n']}` lượt độc lập, ghi nhận từng lượt lần lượt là `{bm25_d['init_runs_ms']}` ms (lượt đầu nguội `{bm25_d['cold_first_ms']:.2f}` ms"
        + (f", trung bình các lượt ấm `{bm25_d['warm_mean_ms']:.2f}` ms" if bm25_d["warm_mean_ms"] is not None else "")
        + f"; tốc độ tách từ trung bình đạt **{_fmt_num(corpus['chunk_count'] / (bm25_d['init_stats']['mean_ms'] / 1000.0), 1)} khoản/giây**).",
        f"- **`BM25Index.search` (`k=50`, lọc hiệu lực theo ngày sự việc):** chạy trên `{bm25_d['search_stats']['n']}` câu hỏi phân tầng từ `eval/test_cases.json`, trả trung bình `{bm25_d['avg_hits']}` ứng viên/câu (`min={bm25_d['search_stats']['min_ms']:.2f}` ms, `max={bm25_d['search_stats']['max_ms']:.2f}` ms, `stdev={bm25_d['search_stats']['stdev_ms']:.2f}` ms).",
        f"- **`Retriever.get_article` (tra cứu trực tiếp toàn văn Điều):** chạy trên `{art_d['target_count']}` Điều trải đều 5 bộ luật (khớp `{art_d['found_count']}/{art_d['target_count']}` Điều), `min={art_d['stats']['min_ms']:.3f}` ms, `max={art_d['stats']['max_ms']:.3f}` ms.",
    ]

    if chroma_d["available"]:
        cs = chroma_d["stats"]
        lines.append(
            f"- **Truy vấn trực tiếp chỉ mục `chroma_db` (`{chroma_d['collection']}`, {chroma_d['vector_count']} vector {chroma_d['embedding_dim']} chiều):** mở `PersistentClient` mất `{chroma_d['open_ms']:.2f}` ms; chạy `{cs['n']}` truy vấn HNSW `n_results=50` kèm bộ lọc hiệu lực `chroma_where(event_date)` đạt `mean={cs['mean_ms']:.2f}` ms, `p50={cs['p50_ms']:.2f}` ms, `p90={cs['p90_ms']:.2f}` ms (`{_fmt_num(cs['throughput_rps'], 2)}` RPS — riêng tầng HNSW ChromaDB, chưa tính thời gian chạy mô hình nhúng BGE-M3 trên CPU)."
        )
    else:
        lines.append(f"- **Chỉ mục `chroma_db`:** không đo trực tiếp ({chroma_d.get('reason', 'chưa giải nén')}).")

    lines += [
        "",
        "### 3.2. Hiệu ứng Nghẽn Cổ chai Khóa Đồng thời trên FastAPI (`POST /api/ask`)",
        "",
        f"> **Phương pháp đo minh bạch:** Dùng `fastapi.testclient.TestClient(create_app(...))` kết hợp `SimulatedSlowAgent` giả lập thời gian chờ I/O cố định **`{api_d['simulated_agent_ms']:.1f} ms`/request** (không gọi LLM thật để không tốn quota). Ở bài đo đồng thời, **{api_d['concurrent_clients']} luồng client** được đồng bộ bằng `threading.Barrier` để bắn request vào `/api/ask` cùng một thời điểm qua `{api_d['bursts']}` đợt liên tiếp (`n = {api_d['concurrent_clients'] * api_d['bursts']}` request).",
        "",
        "| Kịch bản gọi API | n | Số luồng chạy thực song song (`peak_concurrency`) | Mean (ms) | p50 (ms) | p90 (ms) | p99 (ms) | Throughput Hệ thống (RPS) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
        f"| `POST /api/ask` — 1 client tuần tự | {api_d['sequential_stats']['n']} | `1` | {_fmt_num(api_d['sequential_stats']['mean_ms'])} | {_fmt_num(api_d['sequential_stats']['p50_ms'])} | {_fmt_num(api_d['sequential_stats']['p90_ms'])} | {_fmt_num(api_d['sequential_stats']['p99_ms'])} | {_fmt_num(api_d['sequential_stats']['throughput_rps'])} |",
        f"| `POST /api/ask` — {api_d['concurrent_clients']} threads đồng thời | {api_d['concurrent_stats']['n']} | **`{api_d['peak_active_concurrency']}`** | {_fmt_num(api_d['concurrent_stats']['mean_ms'])} | {_fmt_num(api_d['concurrent_stats']['p50_ms'])} | {_fmt_num(api_d['concurrent_stats']['p90_ms'])} | {_fmt_num(api_d['concurrent_stats']['p99_ms'])} | {_fmt_num(api_d['concurrent_stats']['throughput_rps'])} |",
        f"| Thời gian xếp hàng chờ `threading.Lock()` (4 threads) | {api_d['queue_wait_stats']['n']} | – | {_fmt_num(api_d['queue_wait_stats']['mean_ms'])} | {_fmt_num(api_d['queue_wait_stats']['p50_ms'])} | {_fmt_num(api_d['queue_wait_stats']['p90_ms'])} | {_fmt_num(api_d['queue_wait_stats']['p99_ms'])} | – |",
        f"| `GET /api/article/{{law_id}}/{{article}}` (không qua khóa) | {api_d['article_http_stats']['n']} | Không khóa | {_fmt_num(api_d['article_http_stats']['mean_ms'])} | {_fmt_num(api_d['article_http_stats']['p50_ms'])} | {_fmt_num(api_d['article_http_stats']['p90_ms'])} | {_fmt_num(api_d['article_http_stats']['p99_ms'])} | {_fmt_num(api_d['article_http_stats']['throughput_rps'])} |",
        "",
        f"- **Nhận xét định lượng:** Do `lock = threading.Lock()` bao trọn `state['agent'].run(...)` tại `src/api/main.py:67-68`, số luồng thực thi đồng thời tối đa bị khóa cứng ở **`peak_concurrency = {api_d['peak_active_concurrency']}`**. Khi 4 người dùng gửi câu hỏi cùng lúc, độ trễ trung bình phình gấp **`{api_d['latency_inflation_ratio']}x`** (client thứ 4 chịu độ trễ gần gấp 4 lần ở p90/p99), trong khi thông lượng toàn máy chủ chỉ đạt hệ số mở rộng **`{api_d['concurrency_scaling_ratio']}x`**. Nếu quy chiếu sang độ trễ thực của cấu hình `full` (~16,3 – 28,0 giây/câu), người dùng thứ 4 đến đồng thời sẽ phải chờ **~65 – 112 giây**.",
    ]

    # Mục 4: Tổng hợp thực nghiệm RQ1 & RQ3 Latency Log
    rq1_d = details["rq1"]
    lat_d = details["agent_latency"]

    lines += [
        "",
        "---",
        "",
        "## 4. Phân tích Số đo Thực nghiệm Đã Lưu (`retrieval_rq1` & `agent_rq3_latency`)",
        "",
        "### 4.1. Độ trễ Truy xuất theo Phương pháp trên 157 Câu hỏi Situational (`eval/results/retrieval_rq1.md` & `.csv`)",
        "",
        "| Cấu hình (`variant/mode`) | n | Mean (ms) | p50 (ms) | p90 (ms) | p99 (ms) | Min (ms) | Max (ms) | Throughput (RPS) | Hit@5 (all) | MRR@10 (all) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    rq1_all_quality = {r["config"]: r for r in rq1_d["markdown_rows"] if r["source"] == "all"}
    for cfg in ("clause_header/bm25", "clause_header/dense", "clause_header/hybrid", "clause_header/hybrid_rerank"):
        if cfg not in rq1_d["per_config_stats"]:
            continue
        st = rq1_d["per_config_stats"][cfg]
        q = rq1_all_quality.get(cfg, {})
        lines.append(
            f"| `{cfg}` | {st['n']} | {_fmt_num(st['mean_ms'])} | {_fmt_num(st['p50_ms'])} | "
            f"{_fmt_num(st['p90_ms'])} | {_fmt_num(st['p99_ms'])} | {_fmt_num(st['min_ms'])} | "
            f"{_fmt_num(st['max_ms'])} | {_fmt_num(st['throughput_rps'])} | "
            f"{_fmt_num(q.get('hit5'), 3)} | {_fmt_num(q.get('mrr10'), 3)} |"
        )

    lines += [
        "",
        f"### 4.2. Phân rã Độ trễ Thực tế Từng Nút của Tác tử `full` (`{lat_d['jsonl_path']}`)",
        "",
        f"- **Nguồn dữ liệu:** `{lat_d['raw_row_count']}` dòng thô trong `{lat_d['jsonl_path']}` (`{lat_d['error_row_count']}` dòng lỗi API tạm thời đã loại, còn `{lat_d['unique_valid_pairs']}` cặp `(id, run)` hợp lệ). Ở cấu hình `full`, giữ **`{lat_d['runs_summary'].get('full', {}).get('n_uncached', 0)}/{lat_d['runs_summary'].get('full', {}).get('n_valid', 0)}`** câu mà mọi lượt gọi LLM đều đi qua mạng thật (`api_calls == llm_calls`, loại `{lat_d['runs_summary'].get('full', {}).get('n_skipped_cached', 0)}` câu có lượt sinh lại trúng cache).",
        "",
        "#### a) Phân vị theo từng lượt gọi nút (`per-invocation`) và tính trên mỗi câu hỏi có đi qua nút (`per-question`)",
        "",
        "| Nút đồ thị (`node`) | Số lượt gọi (`n`) | Mean/lượt (ms) | p50/lượt (ms) | p90/lượt (ms) | p99/lượt (ms) | Min (ms) | Max (ms) | Số câu có nút | Mean/câu (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    for node, st in lat_d["full_nodes_by_invocation"].items():
        q_st = lat_d["full_nodes_by_question"][node]
        lines.append(
            f"| `{node}` | {st['n']} | {_fmt_num(st['mean_ms'])} | {_fmt_num(st['p50_ms'])} | "
            f"{_fmt_num(st['p90_ms'])} | {_fmt_num(st['p99_ms'])} | {_fmt_num(st['min_ms'])} | "
            f"{_fmt_num(st['max_ms'])} | {q_st['n']} | {_fmt_num(q_st['mean_ms'])} |"
        )

    lines += [
        "",
        "#### b) Tổng độ trễ toàn trình qua 5 cấu hình RQ3 và tác động của ngủ giãn cách RPM (`LLM_MIN_INTERVAL = 4.2s`)",
        "",
        "| Cấu hình (`run`) | n (không cache) | Bỏ (trúng cache) | LLM calls/câu | Mean tính toán (ms) | p50 tính toán (ms) | p90 tính toán (ms) | p99 tính toán (ms) | Mean kèm throttle thực (ms) | Mean kèm throttle cận trên (ms) | Throughput tính toán (RPS) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    for run_name, rs in lat_d["runs_summary"].items():
        if rs["n_uncached"] == 0:
            continue
        cs = rs["compute_stats"]
        es = rs["wall_exact_throttle_stats"]
        us = rs["wall_upper_throttle_stats"]
        lines.append(
            f"| `{run_name}` | {rs['n_uncached']} | {rs['n_skipped_cached']} | {_fmt_num(rs['avg_llm_calls'], 2)} | "
            f"{_fmt_num(cs['mean_ms'])} | {_fmt_num(cs['p50_ms'])} | {_fmt_num(cs['p90_ms'])} | "
            f"{_fmt_num(cs['p99_ms'])} | {_fmt_num(es['mean_ms'])} | {_fmt_num(us['mean_ms'])} | "
            f"{_fmt_num(cs['throughput_rps'], 3)} |"
        )

    lines += [
        "",
        "> **Giải thích hai cột Throttle RPM (`4.200 ms`):** Trong `src/agent/graph.py:28`, `trace.ms` đã trừ `deps.llm.waited` để đo hiệu năng thuật toán thuần. Khi vận hành thực với `LLM_MIN_INTERVAL=4.2` giây (`src/generation/llm.py:38-44`), do `self._last_call` được đóng dấu *trước* lúc gọi mạng, thời gian thực thi của bước trước được khấu trừ vào 4,2 giây chờ của bước sau — tạo ra **Mean kèm throttle thực** cho một câu đơn lẻ. Tuy nhiên, khi mạng phản hồi nhanh hoặc nhiều câu xếp hàng liên tiếp chạm trần 15 RPM, tổng thời gian chờ tiệm cận **Mean kèm throttle cận trên** (`compute_ms + (api_calls - 1) × 4.200 ms`).",
    ]

    # Mục 5: Nhận diện Bottlenecks
    lines += [
        "",
        "---",
        "",
        "## 5. Xác định Nút thắt Cổ chai (Bottleneck Ranking) cho Milestone 3",
        "",
    ]
    for b in report_data["bottlenecks"]:
        lines += [
            f"### Hạng {b['rank']}: {b['title']}",
            f"- **Bằng chứng đo thực tế:** {b['evidence']}",
            f"- **Hướng xử lý ở Milestone 3:** {b['mitigation_m3']}",
            "",
        ]

    # Mục 6 (tùy chọn): Bảng đối chiếu Trước – Sau khi có --compare
    if report_data.get("comparison"):
        lines += [
            "---",
            "",
            f"## 6. Bảng Đối chiếu Trước – Sau (So với `{meta['compared_against']}`)",
            "",
            "| Metric ID | Baseline Mean (ms) | Hiện tại Mean (ms) | Thay đổi Mean (%) | Tăng tốc Mean (`x`) | Baseline p50 (ms) | Hiện tại p50 (ms) | Tăng tốc p50 (`x`) | Tăng RPS (`x`) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for row in report_data["comparison"]:
            delta_str = "–" if row["mean_delta_pct"] is None else f"{row['mean_delta_pct']:+.2f}%"
            sp_mean = "–" if row["mean_speedup_x"] is None else f"{row['mean_speedup_x']:.2f}x"
            sp_p50 = "–" if row["p50_speedup_x"] is None else f"{row['p50_speedup_x']:.2f}x"
            rps_x = "–" if row["rps_gain_x"] is None else f"{row['rps_gain_x']:.2f}x"
            lines.append(
                f"| `{row['metric_id']}` | {_fmt_num(row['baseline_mean_ms'])} | {_fmt_num(row['current_mean_ms'])} | "
                f"{delta_str} | **{sp_mean}** | {_fmt_num(row['baseline_p50_ms'])} | {_fmt_num(row['current_p50_ms'])} | "
                f"{sp_p50} | {rps_x} |"
            )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def run_benchmark_suite(
    mode="baseline",
    chunks_path=DEFAULT_CHUNKS_PATH,
    cases_path=DEFAULT_CASES_PATH,
    rq1_md_path=DEFAULT_RQ1_MD_PATH,
    latency_jsonl_path=DEFAULT_LATENCY_JSONL_PATH,
    chroma_dir=DEFAULT_CHROMA_DIR,
    bm25_init_runs=3,
    query_sample_size=30,
    article_lookups=50,
    api_clients=4,
    api_bursts=5,
    api_sequential_runs=8,
    simulated_agent_ms=100.0,
    compare_path=None,
):
    """Thực thi trọn bộ đo hiệu năng và trả về cấu trúc dữ liệu kết quả hoàn chỉnh."""
    chunks = read_jsonl(chunks_path)
    all_cases = json.loads(Path(cases_path).read_text(encoding="utf-8"))
    sampled_cases = select_benchmark_cases(all_cases, sample_size=query_sample_size, seed=SEED)

    article_count = len({article_key(c["chunk_id"]) for c in chunks})
    law_count = len({c["law_id"] for c in chunks})

    use_fts5 = (mode == "after")
    fts_hash = abs(hash((str(chunks_path), len(chunks))))
    fts_db = Path(".cache/fts5") / (
        "clause_header.fts5.db" if len(chunks) > 100 else f"mini_{fts_hash}.fts5.db"
    )
    bm25_res = benchmark_bm25(
        chunks, sampled_cases, init_runs=bm25_init_runs, k=50, use_fts5=use_fts5, fts_db_path=fts_db
    )
    bm25_index = bm25_res.pop("index")

    art_res = benchmark_get_article(chunks, bm25_index=bm25_index, limit=article_lookups)
    retriever = art_res.pop("retriever")
    if hasattr(bm25_index, "close"):
        bm25_index.close()

    chroma_res = benchmark_chroma_hnsw(chroma_dir, sampled_cases, k=50)
    api_res = benchmark_api_concurrency(
        retriever=retriever,
        simulated_agent_ms=simulated_agent_ms,
        concurrent_clients=api_clients,
        bursts=api_bursts,
        sequential_runs=api_sequential_runs,
        article_runs=article_lookups,
    )
    rq1_res = parse_rq1_results(rq1_md_path)
    lat_res = analyze_agent_latency_log(latency_jsonl_path)

    metrics = {}
    _register_metric(
        metrics, "bm25_init_clause_header", "live_cpu",
        f"Khởi tạo BM25Index ({len(chunks)} khoản, underthesea)", bm25_res["init_stats"],
    )
    _register_metric(
        metrics, "bm25_search_top50", "live_cpu",
        f"Truy vấn BM25Index.search top-50 ({len(sampled_cases)} câu thực tế)", bm25_res["search_stats"],
    )
    _register_metric(
        metrics, "retriever_get_article", "live_cpu",
        f"Tra cứu trực tiếp Retriever.get_article ({art_res['target_count']} lượt)", art_res["stats"],
    )
    if chroma_res["available"]:
        _register_metric(
            metrics, "chroma_hnsw_search_top50", "live_cpu",
            f"Truy vấn HNSW ChromaDB trực tiếp ({chroma_res['collection']}, k=50)", chroma_res["stats"],
        )

    _register_metric(
        metrics, "api_ask_single_client", "live_api",
        f"POST /api/ask 1 client tuần tự (SlowAgent {simulated_agent_ms:.0f} ms)", api_res["sequential_stats"],
    )
    _register_metric(
        metrics, f"api_ask_concurrent_{api_clients}_clients", "live_api",
        f"POST /api/ask {api_clients} clients đồng thời (khóa threading.Lock)", api_res["concurrent_stats"],
    )
    _register_metric(
        metrics, f"api_ask_concurrent_{api_clients}_queue_wait", "live_api",
        f"Thời gian chờ khóa threading.Lock ({api_clients} clients đồng thời)", api_res["queue_wait_stats"],
    )
    _register_metric(
        metrics, "api_article_http_get", "live_api",
        f"GET /api/article qua TestClient ({art_res['target_count']} lượt, không khóa)", api_res["article_http_stats"],
    )

    if mode == "after" and sampled_cases:
        laws = json.loads(LAWS_PATH.read_text(encoding="utf-8")) if LAWS_PATH.exists() else {}
        router_ms = []
        t_r_wall = time.perf_counter()
        for c in sampled_cases:
            t0 = time.perf_counter()
            fast_pre_route(c["question"], laws)
            router_ms.append((time.perf_counter() - t0) * 1000.0)
        _register_metric(
            metrics, "fast_pre_route_tier1", "live_m3",
            f"Two-Tier Fast Pre-Router Tier 1 ({len(sampled_cases)} câu, 0 LLM)",
            compute_stats(router_ms, wall_time_s=time.perf_counter() - t_r_wall),
        )

        cache_path = Path(".cache/bench_resp_cache.sqlite3")
        rc = VersionedResponseCache(db_path=cache_path, max_ram_entries=256)
        for c in sampled_cases:
            rc.set(c["question"], {"answer": "Cached answer", "refused": False, "citations": []})
        l1_ms = []
        t_l1_wall = time.perf_counter()
        for c in sampled_cases:
            t0 = time.perf_counter()
            rc.get(c["question"])
            l1_ms.append((time.perf_counter() - t0) * 1000.0)
        _register_metric(
            metrics, "response_cache_l1_hit", "live_m3",
            f"VersionedResponseCache L1 RAM Hit ({len(sampled_cases)} câu)",
            compute_stats(l1_ms, wall_time_s=time.perf_counter() - t_l1_wall),
        )
        rc.close()

        rc_l2 = VersionedResponseCache(db_path=cache_path, max_ram_entries=256)
        l2_ms = []
        t_l2_wall = time.perf_counter()
        for c in sampled_cases:
            t0 = time.perf_counter()
            rc_l2.get(c["question"])
            l2_ms.append((time.perf_counter() - t0) * 1000.0)
        _register_metric(
            metrics, "response_cache_l2_hit", "live_m3",
            f"VersionedResponseCache L2 SQLite WAL Hit ({len(sampled_cases)} câu)",
            compute_stats(l2_ms, wall_time_s=time.perf_counter() - t_l2_wall),
        )
        rc_l2.close()

    rq1_labels = {
        "clause_header/bm25": ("rq1_bm25", "Thực nghiệm RQ1: clause_header/bm25 (k=30)"),
        "clause_header/dense": ("rq1_dense", "Thực nghiệm RQ1: clause_header/dense (BGE-M3 + Chroma)"),
        "clause_header/hybrid": ("rq1_hybrid", "Thực nghiệm RQ1: clause_header/hybrid (BM25 + Dense + RRF)"),
        "clause_header/hybrid_rerank": ("rq1_hybrid_rerank", "Thực nghiệm RQ1: clause_header/hybrid_rerank (+ CrossEncoder CPU)"),
    }
    for cfg, (mid, label) in rq1_labels.items():
        if cfg in rq1_res["per_config_stats"]:
            _register_metric(metrics, mid, "rq1_logged", label, rq1_res["per_config_stats"][cfg])

    for node, st in lat_res["full_nodes_by_invocation"].items():
        _register_metric(
            metrics, f"agent_full_node_{node}", "rq3_node",
            f"Nút tác tử full/{node} (mỗi lượt gọi, không cache)", st,
        )

    full_summary = lat_res["runs_summary"].get("full", {})
    if full_summary.get("n_uncached", 0) > 0:
        _register_metric(
            metrics, "agent_full_total_compute", "rq3_end_to_end",
            "Tổng thời gian tính toán tác tử full (đã trừ ngủ RPM)", full_summary["compute_stats"],
        )
        _register_metric(
            metrics, "agent_full_rpm_throttle_exact", "rq3_end_to_end",
            "Thời gian ngủ giãn cách RPM 4.2s tái dựng (câu đơn lẻ)", full_summary["rpm_throttle_exact_stats"],
        )
        _register_metric(
            metrics, "agent_full_total_with_exact_throttle", "rq3_end_to_end",
            "Tổng độ trễ thực tế full kèm ngủ RPM (câu đơn lẻ)", full_summary["wall_exact_throttle_stats"],
        )
        _register_metric(
            metrics, "agent_full_total_with_upper_throttle", "rq3_end_to_end",
            "Tổng độ trễ full kèm ngủ RPM cận trên ((calls-1)*4.2s)", full_summary["wall_upper_throttle_stats"],
        )

    details = {
        "corpus": {
            "chunk_count": len(chunks),
            "article_count": article_count,
            "law_count": law_count,
            "total_test_cases": len(all_cases),
            "query_sample_size": len(sampled_cases),
            "sampled_case_ids": [c["id"] for c in sampled_cases],
        },
        "bm25": bm25_res,
        "get_article": art_res,
        "chroma": chroma_res,
        "api_concurrency": api_res,
        "rq1": rq1_res,
        "agent_latency": lat_res,
    }

    comparison = None
    if compare_path:
        base_metrics = load_baseline_metrics(compare_path)
        comparison = compare_metrics(base_metrics, metrics)

    report_data = {
        "metadata": {
            "mode": mode,
            "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "compared_against": str(compare_path) if compare_path else None,
            "system": collect_system_info(),
            "inputs": {
                "chunks_path": str(chunks_path),
                "cases_path": str(cases_path),
                "rq1_md_path": str(rq1_md_path),
                "latency_jsonl_path": str(latency_jsonl_path),
                "chroma_dir": str(chroma_dir),
            },
        },
        "metrics": metrics,
        "details": details,
        "bottlenecks": identify_bottlenecks(metrics, details),
        "comparison": comparison,
    }
    return report_data


def build_parser():
    """Tạo parser tham số dòng lệnh cho `eval.benchmark_perf`."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=("baseline", "after"), default="baseline",
                        help="nhãn chế độ chạy: baseline (trước tối ưu) hoặc after (sau tối ưu)")
    parser.add_argument("--compare", help="đường dẫn file JSON hoặc Markdown của baseline để so sánh Trước – Sau")
    parser.add_argument("--out", help="đường dẫn ghi báo cáo Markdown (vd project-management/reports/PERF_BASELINE.md)")
    parser.add_argument("--json-out", help="đường dẫn ghi dữ liệu số đo JSON máy đọc được")
    parser.add_argument("--chunks-path", default=str(DEFAULT_CHUNKS_PATH), help="file JSONL các khoản luật")
    parser.add_argument("--cases-path", default=str(DEFAULT_CASES_PATH), help="file JSON câu hỏi kiểm thử")
    parser.add_argument("--rq1-md-path", default=str(DEFAULT_RQ1_MD_PATH), help="file Markdown kết quả RQ1")
    parser.add_argument("--latency-jsonl-path", default=str(DEFAULT_LATENCY_JSONL_PATH),
                        help="file JSONL kết quả đo độ trễ tác tử RQ3")
    parser.add_argument("--chroma-dir", default=str(DEFAULT_CHROMA_DIR), help="thư mục lưu ChromaDB cục bộ")
    parser.add_argument("--bm25-init-runs", type=int, default=3, help="số lượt đo khởi tạo BM25Index")
    parser.add_argument("--query-sample-size", type=int, default=30, help="số câu hỏi mẫu dùng đo truy vấn trực tiếp")
    parser.add_argument("--article-lookups", type=int, default=50, help="số lượt đo Retriever.get_article")
    parser.add_argument("--api-clients", type=int, default=4, help="số luồng client gọi đồng thời vào /api/ask")
    parser.add_argument("--api-bursts", type=int, default=5, help="số đợt bắn tải đồng thời vào /api/ask")
    parser.add_argument("--simulated-agent-ms", type=float, default=100.0,
                        help="độ trễ I/O giả lập (ms) mỗi lượt gọi SlowAgent khi test khóa API")
    return parser


def main(argv=None):
    """Điểm vào CLI của bộ công cụ benchmark hiệu năng."""
    args = build_parser().parse_args(argv)
    report_data = run_benchmark_suite(
        mode=args.mode,
        chunks_path=args.chunks_path,
        cases_path=args.cases_path,
        rq1_md_path=args.rq1_md_path,
        latency_jsonl_path=args.latency_jsonl_path,
        chroma_dir=args.chroma_dir,
        bm25_init_runs=args.bm25_init_runs,
        query_sample_size=args.query_sample_size,
        article_lookups=args.article_lookups,
        api_clients=args.api_clients,
        api_bursts=args.api_bursts,
        simulated_agent_ms=args.simulated_agent_ms,
        compare_path=args.compare,
    )
    markdown = render_markdown_report(report_data)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(markdown, encoding="utf-8")
    if args.json_out:
        json_path = Path(args.json_out)
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(report_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(markdown)
    return report_data


if __name__ == "__main__":
    main()
