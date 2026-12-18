"""Kiểm thử bộ công cụ đo hiệu năng `eval.benchmark_perf`: phân vị, thống kê, chạy mẫu nhỏ và đối chiếu Trước-Sau."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from eval.benchmark_perf import (
    compare_metrics,
    compute_stats,
    load_baseline_metrics,
    main,
    percentile,
    simulate_rpm_throttle_ms,
)


def test_percentile_and_compute_stats_accuracy() -> None:
    """Kiểm tra nội suy phân vị R-7 và tính toán RPS chuẩn xác."""
    assert percentile([42.0], 50) == 42.0
    assert percentile([10.0, 20.0, 30.0, 40.0, 50.0], 50) == 30.0
    assert percentile([10.0, 20.0, 30.0, 40.0, 50.0], 90) == 46.0

    with pytest.raises(ValueError):
        percentile([], 50)

    stats = compute_stats([100.0, 200.0, 300.0], wall_time_s=0.5)
    assert stats["n"] == 3
    assert stats["mean_ms"] == 200.0
    assert stats["p50_ms"] == 200.0
    assert stats["throughput_rps"] == 6.0


def test_simulate_rpm_throttle_discounts_intermediate_cpu_steps() -> None:
    """Thời gian chạy CPU của nút retrieve được khấu trừ đúng vào khoảng chờ RPM giữa route và grade."""
    trace = [
        {"node": "route", "ms": 1000, "api_calls": 1},
        {"node": "retrieve", "ms": 3500, "api_calls": 0},
        {"node": "grade", "ms": 1000, "api_calls": 1},
    ]
    exact_ms, upper_ms = simulate_rpm_throttle_ms(trace, min_interval_ms=4200.0)
    # Từ đầu lượt gọi 1 (t=0) tới đầu lượt gọi 2 đã trôi qua 1000 + 3500 = 4500ms >= 4200ms -> không phải ngủ thêm
    assert exact_ms == 0.0
    assert upper_ms == 4200.0


def test_cli_baseline_and_after_comparison_end_to_end(tmp_path: Path) -> None:
    """Chạy thử CLI trên mẫu nhỏ (mini corpus) để kiểm chứng tạo báo cáo Markdown/JSON và so sánh --compare."""
    chunks_file = tmp_path / "chunks.jsonl"
    chunks = [
        {
            "chunk_id": "BLDS2015_Dieu357_Khoan1",
            "law_id": "BLDS2015",
            "document": "Bộ luật Dân sự 2015",
            "chapter": "Chương XV",
            "section": "Mục 3",
            "article": "Điều 357",
            "article_title": "Trách nhiệm do chậm thực hiện nghĩa vụ trả tiền",
            "clause": "Khoản 1",
            "effective_date": "2017-01-01",
            "expiry_date": None,
            "status": "Còn hiệu lực",
            "content": "Trường hợp bên có nghĩa vụ chậm trả tiền thì bên đó phải trả lãi đối với số tiền chậm trả.",
        },
        {
            "chunk_id": "BLLD2019_Dieu35_Khoan1",
            "law_id": "BLLD2019",
            "document": "Bộ luật Lao động 2019",
            "chapter": "Chương III",
            "section": "Mục 3",
            "article": "Điều 35",
            "article_title": "Quyền đơn phương chấm dứt hợp đồng lao động",
            "clause": "Khoản 1",
            "effective_date": "2021-01-01",
            "expiry_date": None,
            "status": "Còn hiệu lực",
            "content": "Người lao động có quyền đơn phương chấm dứt hợp đồng lao động nhưng phải báo trước.",
        },
    ]
    chunks_file.write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in chunks) + "\n", encoding="utf-8")

    cases_file = tmp_path / "cases.json"
    cases_file.write_text(
        json.dumps(
            [
                {
                    "id": "C1",
                    "question": "Chậm trả tiền có phải trả lãi không?",
                    "type": "situational",
                    "domain": "dan_su",
                    "event_date": None,
                    "gold_citations": ["BLDS2015_Dieu357_Khoan1"],
                    "reference_answer": "Có.",
                    "source": "manual",
                    "checked_by": "test",
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    base_md = tmp_path / "PERF_BASELINE.md"
    base_json = tmp_path / "perf_baseline.json"
    main(
        [
            "--mode",
            "baseline",
            "--chunks-path",
            str(chunks_file),
            "--cases-path",
            str(cases_file),
            "--chroma-dir",
            str(tmp_path / "no_chroma"),
            "--bm25-init-runs",
            "1",
            "--query-sample-size",
            "1",
            "--article-lookups",
            "4",
            "--api-clients",
            "2",
            "--api-bursts",
            "1",
            "--simulated-agent-ms",
            "10",
            "--out",
            str(base_md),
            "--json-out",
            str(base_json),
        ]
    )

    assert base_md.is_file()
    assert base_json.is_file()
    loaded_from_md = load_baseline_metrics(base_md)
    loaded_from_json = load_baseline_metrics(base_json)
    assert "bm25_init_clause_header" in loaded_from_md
    assert set(loaded_from_md) == set(loaded_from_json)

    after_md = tmp_path / "PERF_AFTER.md"
    report_after = main(
        [
            "--mode",
            "after",
            "--compare",
            str(base_md),
            "--chunks-path",
            str(chunks_file),
            "--cases-path",
            str(cases_file),
            "--chroma-dir",
            str(tmp_path / "no_chroma"),
            "--bm25-init-runs",
            "1",
            "--query-sample-size",
            "1",
            "--article-lookups",
            "4",
            "--api-clients",
            "2",
            "--api-bursts",
            "1",
            "--simulated-agent-ms",
            "5",
            "--out",
            str(after_md),
        ]
    )
    assert report_after["comparison"] is not None
    assert len(report_after["comparison"]) >= 5
    diff = compare_metrics(
        {"m1": {"mean_ms": 1000.0, "p50_ms": 800.0, "p90_ms": 1200.0, "throughput_rps": 1.0}},
        {"m1": {"description": "Test", "mean_ms": 100.0, "p50_ms": 80.0, "p90_ms": 120.0, "throughput_rps": 10.0}},
    )
    assert diff[0]["mean_speedup_x"] == 10.0
    assert diff[0]["rps_gain_x"] == 10.0
