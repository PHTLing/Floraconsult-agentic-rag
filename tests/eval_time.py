from __future__ import annotations

import argparse
import json
import statistics
import time
import uuid
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

from langchain_core.messages import HumanMessage
from langchain_ollama import ChatOllama

from backend.agent import agent_graph
from backend.core.config import settings
from smoke_test_agent import (
    LOG_DIR,
    BenchmarkRecorder,
    TurnMetric,
    instrument_ollama,
)

# 3 kịch bản kiểm thử toàn diện: Happy-path Checkout, Lọc/Cache/Đổi mẫu, và 0-LLM Fast-path
BENCHMARK_SCENARIOS: list[tuple[str, list[str]]] = [
    (
        "S1_Happy_Path_Checkout",
        [
            "Tìm giúp mình bó hoa hồng tặng sinh nhật dưới 700k",
            "Cho xem chi tiết mẫu thứ 2",
            "Kiểm tra giúp mình mẫu mã 10267 còn hàng không",
            "Vậy đặt cho mình 1 bó mẫu đầu tiên nhé",
            "Người nhận Minh Anh, SĐT 0909123456, giao tới 45 Lê Lợi Quận 1 lúc 17h ngày mai, giao hỏa tốc",
            "Thông tin chuẩn rồi, xác nhận chốt đơn giúp mình",
            "Xem hồ sơ thành viên của SĐT 0909123456",
        ],
    ),
    (
        "S2_Refinement_Cache_And_MidCheckout_Edit",
        [
            "Gợi ý hoa khai trương tầm 1 triệu",
            "Dưới 800k thôi",
            "Xem thêm mẫu khác đi shop",
            "Mẫu đầu tiên gồm những hoa gì vậy?",
            "Mình hỏi thôi chứ chưa đặt đâu nhé",
            "Giờ chốt đặt mẫu thứ 2 nhé",
            "Đổi sang mẫu đầu tiên đi, giao cho Lan 0912345678 ở 120 Nguyễn Đình Chiểu Quận 3 lúc 10h ngày mai",
            "Hủy đơn nháp này giúp mình",
        ],
    ),
    (
        "S3_Zero_LLM_FAQ_And_Handoff",
        [
            "Xin chào shop",
            "Phí ship giao nội thành tính thế nào vậy?",
            "Mình muốn thiết kế bó hoa cắm theo yêu cầu riêng giống ảnh",
        ],
    ),
]


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((p / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


def _stats_block(values: list[float]) -> dict[str, float]:
    if not values:
        return {"count": 0, "mean": 0.0, "p50": 0.0, "p90": 0.0, "p95": 0.0, "min": 0.0, "max": 0.0}
    return {
        "count": len(values),
        "mean": round(statistics.mean(values), 2),
        "p50": round(statistics.median(values), 2),
        "p90": _percentile(values, 90),
        "p95": _percentile(values, 95),
        "min": round(min(values), 2),
        "max": round(max(values), 2),
    }


def run_benchmark_suite(num_runs: int = 1, log_dir: Path = LOG_DIR) -> list[Path]:
    """Chạy bộ benchmark đa kịch bản và lưu file JSON cùng định dạng smoke_test_agent.py."""
    log_dir.mkdir(parents=True, exist_ok=True)
    saved_files: list[Path] = []
    process_first_turn = True

    for run_idx in range(1, num_runs + 1):
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        recorder = BenchmarkRecorder(
            session_id=f"eval-r{run_idx}-{uuid.uuid4().hex[:6]}",
            model_name=settings.ollama_model,
        )
        turn_cold_flags: dict[int, bool] = {}

        print(f"\n🚀 Đang chạy Benchmark Suite (Lần {run_idx}/{num_runs})...")
        with instrument_ollama(recorder):
            for scenario_name, prompts in BENCHMARK_SCENARIOS:
                thread_id = f"{recorder.session_id}-{scenario_name}"
                last_order_id: str | None = None

                for prompt in prompts:
                    recorder.reset_turn_counters()
                    t0 = time.perf_counter()

                    state = agent_graph.invoke(
                        {"messages": [HumanMessage(content=prompt)], "session_id": thread_id},
                        config={"configurable": {"thread_id": thread_id}},
                    )

                    total_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    llm_ms = round(recorder._active_llm_ms, 2)
                    system_ms = round(max(0.0, total_ms - llm_ms), 2)

                    if state.get("last_order") and state["last_order"].get("order_id"):
                        last_order_id = str(state["last_order"]["order_id"])

                    turn_idx = len(recorder.turns) + 1
                    turn_cold_flags[turn_idx] = process_first_turn
                    process_first_turn = False

                    metric = TurnMetric(
                        turn_index=turn_idx,
                        mode=scenario_name,
                        timestamp=datetime.now().strftime("%H:%M:%S"),
                        user_text=prompt,
                        intent=state.get("current_intent") or "unknown",
                        checkout_stage=state.get("checkout_stage") or "IDLE",
                        total_ms=total_ms,
                        llm_ms=llm_ms,
                        system_ms=system_ms,
                        llm_calls=recorder._active_llm_calls,
                        cards_count=len(state.get("frontend_cards") or []),
                        has_qr=state.get("payment_qr") is not None,
                        bot_reply=state["messages"][-1].content,
                    )
                    recorder.turns.append(metric)
                    print(
                        f"  [{scenario_name} | T{turn_idx:02d}] "
                        f"Total={total_ms:7.1f}ms | LLM={llm_ms:7.1f}ms ({metric.llm_calls} call) | "
                        f"Sys={system_ms:6.1f}ms | intent={metric.intent}"
                    )

                # Nếu kịch bản có tạo đơn thành công, chạy thêm 1 lượt tra cứu đơn (0-LLM)
                if last_order_id:
                    track_prompt = f"Kiểm tra tình trạng đơn {last_order_id}"
                    recorder.reset_turn_counters()
                    t0 = time.perf_counter()
                    state = agent_graph.invoke(
                        {"messages": [HumanMessage(content=track_prompt)], "session_id": thread_id},
                        config={"configurable": {"thread_id": thread_id}},
                    )
                    total_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    llm_ms = round(recorder._active_llm_ms, 2)
                    system_ms = round(max(0.0, total_ms - llm_ms), 2)
                    turn_idx = len(recorder.turns) + 1
                    turn_cold_flags[turn_idx] = False
                    recorder.turns.append(
                        TurnMetric(
                            turn_index=turn_idx,
                            mode=scenario_name,
                            timestamp=datetime.now().strftime("%H:%M:%S"),
                            user_text=track_prompt,
                            intent=state.get("current_intent") or "order_tracking",
                            checkout_stage=state.get("checkout_stage") or "CONFIRMED",
                            total_ms=total_ms,
                            llm_ms=llm_ms,
                            system_ms=system_ms,
                            llm_calls=recorder._active_llm_calls,
                            cards_count=0,
                            has_qr=False,
                            bot_reply=state["messages"][-1].content,
                        )
                    )

        out_path = log_dir / f"eval_run_{stamp}_r{run_idx}.json"
        turns_payload = []
        for t in recorder.turns:
            d = asdict(t)
            d["is_cold_start"] = turn_cold_flags.get(t.turn_index, False)
            turns_payload.append(d)

        payload = {
            "metadata": {
                "session_id": recorder.session_id,
                "started_at": recorder.started_at,
                "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "ollama_model": recorder.model_name,
                "ollama_num_ctx": settings.ollama_num_ctx,
                "embed_model": settings.embed_model,
            },
            "summary": recorder.build_summary(),
            "turns": turns_payload,
        }
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        saved_files.append(out_path)
        print(f"✅ Đã lưu kết quả run {run_idx}: {out_path}")

    return saved_files


def evaluate_logs(log_dir: Path = LOG_DIR, pattern: str = "*.json") -> dict[str, Any]:
    """Tổng hợp toàn bộ file log JSON (smoke_*.json & eval_run_*.json) và tính chỉ số hiệu năng."""
    files = sorted(
        p for p in log_dir.glob(pattern) if not p.name.startswith("eval_report_")
    )
    if not files:
        print(f"⚠️ Không tìm thấy file log nào trong '{log_dir}' khớp '{pattern}'.")
        return {}

    all_turns: list[dict[str, Any]] = []
    models_seen: set[str] = set()

    for fp in files:
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"⚠️ Bỏ qua file lỗi {fp.name}: {exc}")
            continue

        turns = data.get("turns") or []
        if not turns:
            continue

        meta = data.get("metadata") or {}
        if meta.get("ollama_model"):
            models_seen.add(str(meta["ollama_model"]))

        for idx, t in enumerate(turns):
            item = dict(t)
            item["_source_file"] = fp.name
            # Nếu file cũ từ smoke_test_agent.py chưa gắn cờ is_cold_start, coi turn đầu tiên của file là cold-start
            if "is_cold_start" not in item:
                item["is_cold_start"] = idx == 0
            all_turns.append(item)

    if not all_turns:
        print("⚠️ Các file log không chứa dữ liệu turn hợp lệ.")
        return {}

    warm_turns = [t for t in all_turns if not t.get("is_cold_start")]
    cold_turns = [t for t in all_turns if t.get("is_cold_start")]

    # Phân nhóm trên tập Warm Turns để đo đúng hiệu năng vận hành thực tế (không bị nhiễu bởi lần load model đầu tiên)
    eval_pool = warm_turns if warm_turns else all_turns
    zero_llm_turns = [t for t in eval_pool if int(t.get("llm_calls", 0)) == 0]
    llm_turns = [t for t in eval_pool if int(t.get("llm_calls", 0)) > 0]

    zero_llm_totals = [float(t["total_ms"]) for t in zero_llm_turns]
    llm_totals = [float(t["total_ms"]) for t in llm_turns]
    all_totals = [float(t["total_ms"]) for t in eval_pool]
    all_sys_ms = [float(t["system_ms"]) for t in eval_pool]
    all_llm_ms = [float(t["llm_ms"]) for t in llm_turns]

    zero_stats = _stats_block(zero_llm_totals)
    llm_stats = _stats_block(llm_totals)
    overall_stats = _stats_block(all_totals)
    sys_stats = _stats_block(all_sys_ms)
    gpu_only_stats = _stats_block(all_llm_ms)

    # Tính hệ số tăng tốc (Speedup) & tỷ lệ tiết kiệm LLM call
    speedup_mean = (
        round(llm_stats["mean"] / zero_stats["mean"], 1)
        if zero_stats["mean"] > 0 and llm_stats["mean"] > 0
        else 0.0
    )
    speedup_p50 = (
        round(llm_stats["p50"] / zero_stats["p50"], 1)
        if zero_stats["p50"] > 0 and llm_stats["p50"] > 0
        else 0.0
    )

    total_pool_turns = len(eval_pool)
    zero_llm_turn_pct = round((len(zero_llm_turns) / total_pool_turns) * 100, 1)

    # So với kiến trúc ReAct/Agent cơ bản (tối thiểu 2 LLM calls/turn: 1 Router + 1 Response/Tool)
    actual_llm_calls = sum(int(t.get("llm_calls", 0)) for t in eval_pool)
    naive_baseline_calls = total_pool_turns * 2
    llm_call_reduction_pct = round(
        max(0.0, (1.0 - (actual_llm_calls / naive_baseline_calls)) * 100), 1
    )

    # Thống kê theo từng Intent
    by_intent: dict[str, list[dict[str, Any]]] = {}
    for t in eval_pool:
        by_intent.setdefault(str(t.get("intent") or "unknown"), []).append(t)

    intent_breakdown: dict[str, dict[str, Any]] = {}
    for intent_name, group in sorted(by_intent.items(), key=lambda x: len(x[1]), reverse=True):
        g_totals = [float(x["total_ms"]) for x in group]
        g_sys = [float(x["system_ms"]) for x in group]
        g_llm = [float(x["llm_ms"]) for x in group]
        g_zero = sum(1 for x in group if int(x.get("llm_calls", 0)) == 0)
        intent_breakdown[intent_name] = {
            "turns": len(group),
            "zero_llm_pct": round((g_zero / len(group)) * 100, 1),
            "avg_total_ms": round(statistics.mean(g_totals), 2),
            "p50_total_ms": round(statistics.median(g_totals), 2),
            "p95_total_ms": _percentile(g_totals, 95),
            "avg_llm_ms": round(statistics.mean(g_llm), 2),
            "avg_system_ms": round(statistics.mean(g_sys), 2),
        }

    # Mẫu câu sẵn sàng đưa vào CV
    avg_llm_sec = round(llm_stats["mean"] / 1000.0, 2)
    cv_bullet = (
        f"Accelerated inference by {speedup_mean}x ({zero_stats['mean']:.0f}ms vs. {avg_llm_sec:.2f}s on full LLM turns) "
        f"and cut redundant LLM calls by {llm_call_reduction_pct:.0f}% ({zero_llm_turn_pct:.0f}% 0-LLM turns) "
        f"via a deterministic fast-path router, rule-based shipping/inventory calculation, and state caching."
    )

    report = {
        "evaluated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "log_files_count": len(files),
        "models": sorted(models_seen),
        "sample_counts": {
            "total_turns_all": len(all_turns),
            "cold_start_turns": len(cold_turns),
            "warm_turns": len(warm_turns),
            "zero_llm_warm_turns": len(zero_llm_turns),
            "llm_warm_turns": len(llm_turns),
        },
        "headline_metrics": {
            "speedup_mean_x": speedup_mean,
            "speedup_p50_x": speedup_p50,
            "zero_llm_avg_ms": zero_stats["mean"],
            "zero_llm_p50_ms": zero_stats["p50"],
            "llm_turn_avg_ms": llm_stats["mean"],
            "llm_turn_avg_sec": avg_llm_sec,
            "llm_turn_p50_ms": llm_stats["p50"],
            "zero_llm_turn_share_pct": zero_llm_turn_pct,
            "llm_call_reduction_vs_naive_pct": llm_call_reduction_pct,
            "actual_llm_calls": actual_llm_calls,
            "naive_baseline_calls": naive_baseline_calls,
        },
        "latency_distributions_ms": {
            "overall_warm": overall_stats,
            "zero_llm_fast_path": zero_stats,
            "llm_invoked_turns": llm_stats,
            "gpu_inference_only": gpu_only_stats,
            "cpu_db_and_logic_only": sys_stats,
            "cold_start_first_turn": _stats_block([float(t["total_ms"]) for t in cold_turns]),
        },
        "by_intent": intent_breakdown,
        "cv_ready_bullet": cv_bullet,
    }

    report_path = log_dir / f"eval_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    # In báo cáo trực quan ra terminal
    print("\n" + "=" * 72)
    print("📊 BÁO CÁO ĐÁNH GIÁ ĐỘ TRỄ & HIỆU NĂNG HỆ THỐNG (EVAL_TIME)")
    print("=" * 72)
    print(f"• Số file log tổng hợp : {len(files)} file | Tổng lượt đo: {len(all_turns)} (Warm: {len(warm_turns)}, Cold: {len(cold_turns)})")
    print(f"• Model LLM cấu hình   : {', '.join(models_seen) or settings.ollama_model}")
    print("-" * 72)
    print("1. SO SÁNH NHÁNH 0-LLM (SEARCH/CACHE/RULE) VS. NHÁNH GỌI LLM (WARM)")
    print(
        f"   - Nhánh 0-LLM ({len(zero_llm_turns)} lượt | {zero_llm_turn_pct}%): "
        f"Avg = {zero_stats['mean']} ms | P50 = {zero_stats['p50']} ms | P95 = {zero_stats['p95']} ms"
    )
    print(
        f"   - Nhánh gọi LLM ({len(llm_turns)} lượt | {round(100 - zero_llm_turn_pct, 1)}%): "
        f"Avg = {llm_stats['mean']} ms ({avg_llm_sec} s) | P50 = {llm_stats['p50']} ms | P95 = {llm_stats['p95']} ms"
    )
    print(f"   - Hệ số tăng tốc (Speedup)   : {speedup_mean}x (theo Mean) | {speedup_p50}x (theo P50)")
    print(
        f"   - Tiết kiệm số lần gọi LLM   : Giảm {llm_call_reduction_pct}% "
        f"({actual_llm_calls} calls thực tế vs {naive_baseline_calls} calls kiến trúc 2-step chuẩn)"
    )
    print("-" * 72)
    print("2. PHÂN RÃ THỜI GIAN XỬ LÝ (CPU/DB/CACHE VS. GPU LLM)")
    print(f"   - Tổng thể Warm (All turns)  : Avg = {overall_stats['mean']} ms | P50 = {overall_stats['p50']} ms | P95 = {overall_stats['p95']} ms")
    print(f"   - Chỉ tính CPU/SQLite/Cache  : Avg = {sys_stats['mean']} ms | P50 = {sys_stats['p50']} ms | P95 = {sys_stats['p95']} ms")
    print(f"   - Chỉ tính GPU LLM Inference : Avg = {gpu_only_stats['mean']} ms | P50 = {gpu_only_stats['p50']} ms")
    if cold_turns:
        cs = report["latency_distributions_ms"]["cold_start_first_turn"]
        print(f"   - Cold-start (Turn 1 nạp model): Avg = {cs['mean']} ms | Max = {cs['max']} ms")
    print("-" * 72)
    print("3. HIỆU NĂNG CHI TIẾT THEO TỪNG INTENT")
    for intent_name, st in intent_breakdown.items():
        print(
            f"   * {intent_name:<18} | n={st['turns']:<2} | 0-LLM={st['zero_llm_pct']:>5.1f}% | "
            f"Avg={st['avg_total_ms']:>7.1f}ms | P50={st['p50_total_ms']:>7.1f}ms | "
            f"Sys={st['avg_system_ms']:>6.1f}ms | LLM={st['avg_llm_ms']:>7.1f}ms"
        )
    print("-" * 72)
    print("4. DÒNG CHỈ SỐ SẴN SÀNG COPY VÀO CV:")
    print(f"   {cv_bullet}")
    print("=" * 72)
    print(f"💾 Đã xuất báo cáo chi tiết tại: {report_path}\n")

    return report


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Thu thập và đánh giá độ trễ / hiệu năng cho Flora-Agent."
    )
    parser.add_argument(
        "--run",
        action="store_true",
        help="Chạy mới bộ 3 kịch bản benchmark qua agent_graph trước khi tổng hợp báo cáo.",
    )
    parser.add_argument(
        "--runs",
        type=int,
        default=1,
        help="Số vòng lặp chạy benchmark khi bật cờ --run (mặc định: 1).",
    )
    parser.add_argument(
        "--log-dir",
        type=str,
        default=str(LOG_DIR),
        help="Thư mục chứa các file log JSON (mặc định: logs/tests).",
    )
    args = parser.parse_args()
    target_dir = Path(args.log_dir)

    if args.run:
        run_benchmark_suite(num_runs=max(1, args.runs), log_dir=target_dir)

    evaluate_logs(log_dir=target_dir)


if __name__ == "__main__":
    main()