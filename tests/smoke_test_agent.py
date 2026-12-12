from __future__ import annotations

import json
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from langchain_core.messages import HumanMessage
from langchain_ollama import ChatOllama

from backend.agent import agent_graph
from backend.core.config import settings

LOG_DIR = Path("logs/tests")


@dataclass
class TurnMetric:
    turn_index: int
    mode: str  # automated | interactive
    timestamp: str
    user_text: str
    intent: str
    checkout_stage: str
    total_ms: float
    llm_ms: float
    system_ms: float
    llm_calls: int
    cards_count: int
    has_qr: bool
    bot_reply: str


@dataclass
class BenchmarkRecorder:
    session_id: str
    model_name: str
    started_at: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    turns: list[TurnMetric] = field(default_factory=list)
    _active_llm_ms: float = 0.0
    _active_llm_calls: int = 0

    def reset_turn_counters(self) -> None:
        self._active_llm_ms = 0.0
        self._active_llm_calls = 0

    def record_llm_call(self, duration_ms: float) -> None:
        self._active_llm_ms += duration_ms
        self._active_llm_calls += 1

    @staticmethod
    def _percentile(values: list[float], p: float) -> float:
        if not values:
            return 0.0
        ordered = sorted(values)
        idx = min(len(ordered) - 1, max(0, int(round((p / 100.0) * (len(ordered) - 1)))))
        return round(ordered[idx], 2)

    def build_summary(self) -> dict:
        if not self.turns:
            return {}

        totals = [t.total_ms for t in self.turns]
        llms = [t.llm_ms for t in self.turns]
        systems = [t.system_ms for t in self.turns]
        zero_llm_turns = sum(1 for t in self.turns if t.llm_calls == 0)

        by_intent: dict[str, list[float]] = {}
        for t in self.turns:
            by_intent.setdefault(t.intent, []).append(t.total_ms)

        intent_avg = {
            intent: {
                "count": len(vals),
                "avg_total_ms": round(sum(vals) / len(vals), 2),
                "max_total_ms": round(max(vals), 2),
            }
            for intent, vals in by_intent.items()
        }

        return {
            "total_turns": len(self.turns),
            "zero_llm_turns": zero_llm_turns,
            "zero_llm_ratio_pct": round((zero_llm_turns / len(self.turns)) * 100, 1),
            "total_llm_calls": sum(t.llm_calls for t in self.turns),
            "latency_ms": {
                "total_avg": round(sum(totals) / len(totals), 2),
                "total_min": round(min(totals), 2),
                "total_max": round(max(totals), 2),
                "total_p95": self._percentile(totals, 95),
                "llm_avg": round(sum(llms) / len(llms), 2),
                "system_avg": round(sum(systems) / len(systems), 2),
            },
            "by_intent": intent_avg,
        }


@contextmanager
def instrument_ollama(recorder: BenchmarkRecorder):
    """Hook tạm thời vào ChatOllama.invoke để đo chính xác thời gian GPU và số lần gọi LLM."""
    original_invoke = ChatOllama.invoke

    def timed_invoke(self, *args, **kwargs):
        t0 = time.perf_counter()
        try:
            return original_invoke(self, *args, **kwargs)
        finally:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            recorder.record_llm_call(elapsed_ms)

    ChatOllama.invoke = timed_invoke  # type: ignore[method-assign]
    try:
        yield
    finally:
        ChatOllama.invoke = original_invoke  # type: ignore[method-assign]


class TestLogger:
    def __init__(self, recorder: BenchmarkRecorder) -> None:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.txt_path = LOG_DIR / f"smoke_{stamp}.log"
        self.json_path = LOG_DIR / f"smoke_{stamp}.json"
        self.recorder = recorder
        self._file = open(self.txt_path, "w", encoding="utf-8")

        header = (
            f"=== FLORACONSULT AGENT BENCHMARK & TEST LOG ===\n"
            f"Started At : {recorder.started_at}\n"
            f"Session ID : {recorder.session_id}\n"
            f"Ollama LLM : {recorder.model_name} (num_ctx={settings.ollama_num_ctx})\n"
            f"Embed CPU  : {settings.embed_model}\n"
            f"{'=' * 50}\n"
        )
        print(header)
        self._file.write(header + "\n")
        self._file.flush()

    def write_line(self, text: str = "") -> None:
        print(text)
        self._file.write(text + "\n")
        self._file.flush()

    def log_turn(self, metric: TurnMetric, cards: list[dict], qr: dict | None) -> None:
        self.recorder.turns.append(metric)
        lines = [
            f"\n[Turn #{metric.turn_index:02d} | {metric.mode.upper()} | {metric.timestamp}]",
            f"🧑 KHÁCH: {metric.user_text}",
            (
                f"⏱️  LATENCY: Total={metric.total_ms:.1f}ms | "
                f"GPU/LLM={metric.llm_ms:.1f}ms ({metric.llm_calls} call) | "
                f"DB/Logic={metric.system_ms:.1f}ms"
            ),
            f"🧭 STATE  : intent={metric.intent} | checkout_stage={metric.checkout_stage}",
            f"🤖 BOT    :\n{metric.bot_reply}",
        ]
        if cards:
            card_names = [f"{c['name']} (ID:{c['id']})" for c in cards]
            lines.append(f"🃏 CARDS  : {len(cards)} thẻ -> {card_names}")
        if qr:
            lines.append(
                f"💳 VIETQR : {qr['transfer_content']} | Amount={qr['amount']} | URL={qr['qr_url'][:65]}..."
            )
        lines.append("-" * 60)
        self.write_line("\n".join(lines))

    def finalize(self) -> None:
        summary = self.recorder.build_summary()
        if summary:
            lat = summary["latency_ms"]
            report_lines = [
                "\n" + "=" * 60,
                "📊 TỔNG KẾT HIỆU NĂNG PHẢN HỒI (BENCHMARK SUMMARY)",
                "=" * 60,
                f"- Tổng số lượt test       : {summary['total_turns']} lượt",
                f"- Lượt xử lý 0-LLM (CPU)  : {summary['zero_llm_turns']}/{summary['total_turns']} ({summary['zero_llm_ratio_pct']}%)",
                f"- Tổng số lần gọi GPU LLM : {summary['total_llm_calls']} lần",
                f"- Độ trễ trung bình (Avg) : {lat['total_avg']} ms (LLM: {lat['llm_avg']} ms | DB/Logic: {lat['system_avg']} ms)",
                f"- Nhanh nhất / Chậm nhất  : {lat['total_min']} ms / {lat['total_max']} ms",
                f"- P95 Latency             : {lat['total_p95']} ms",
                "\nChi tiết độ trễ trung bình theo Intent:",
            ]
            for intent_name, stat in summary["by_intent"].items():
                report_lines.append(
                    f"  * {intent_name:<18}: {stat['avg_total_ms']:>7.1f} ms (max={stat['max_total_ms']:.1f} ms, n={stat['count']})"
                )
            report_lines.append("=" * 60)
            self.write_line("\n".join(report_lines))

        payload = {
            "metadata": {
                "session_id": self.recorder.session_id,
                "started_at": self.recorder.started_at,
                "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "ollama_model": self.recorder.model_name,
                "ollama_num_ctx": settings.ollama_num_ctx,
                "embed_model": settings.embed_model,
            },
            "summary": summary,
            "turns": [asdict(t) for t in self.recorder.turns],
        }
        with open(self.json_path, "w", encoding="utf-8") as jf:
            json.dump(payload, jf, ensure_ascii=False, indent=2)

        print(f"\n✅ Đã lưu log hội thoại tại : {self.txt_path}")
        print(f"✅ Đã lưu metrics JSON tại : {self.json_path}")
        self._file.close()


def send_turn(
    session_id: str,
    user_text: str,
    recorder: BenchmarkRecorder,
    logger_ui: TestLogger,
    mode: str = "automated",
) -> dict:
    recorder.reset_turn_counters()
    t0 = time.perf_counter()

    state = agent_graph.invoke(
        {"messages": [HumanMessage(content=user_text)], "session_id": session_id},
        config={"configurable": {"thread_id": session_id}},
    )

    total_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    llm_ms = round(recorder._active_llm_ms, 2)
    system_ms = round(max(0.0, total_ms - llm_ms), 2)

    ai_msg = state["messages"][-1].content
    cards = state.get("frontend_cards") or []
    qr = state.get("payment_qr")

    metric = TurnMetric(
        turn_index=len(recorder.turns) + 1,
        mode=mode,
        timestamp=datetime.now().strftime("%H:%M:%S"),
        user_text=user_text,
        intent=state.get("current_intent") or "unknown",
        checkout_stage=state.get("checkout_stage") or "IDLE",
        total_ms=total_ms,
        llm_ms=llm_ms,
        system_ms=system_ms,
        llm_calls=recorder._active_llm_calls,
        cards_count=len(cards),
        has_qr=qr is not None,
        bot_reply=ai_msg,
    )
    logger_ui.log_turn(metric, cards, qr)
    return state


def run_automated_scenarios(session_id: str, recorder: BenchmarkRecorder, logger_ui: TestLogger) -> None:
    # 1. Tìm hoa sinh nhật dưới 700k (Hybrid Search + lọc bỏ hoa tang lễ)
    send_turn(session_id, "Tìm giúp mình bó hoa hồng tặng sinh nhật dưới 700k", recorder, logger_ui)

    # 2. Tham chiếu thứ tự ("mẫu thứ 2") -> Detail + tồn kho (0-LLM)
    send_turn(session_id, "Cho xem chi tiết mẫu thứ 2", recorder, logger_ui)

    # 3. Kiểm tra mẫu hết hàng (ID 10267) (0-LLM)
    send_turn(session_id, "Kiểm tra giúp mình mẫu mã 10267 còn hàng không", recorder, logger_ui)

    # 4. Bắt đầu đặt mẫu đầu tiên -> thiếu thông tin (stage -> COLLECTING)
    send_turn(session_id, "Vậy đặt cho mình 1 bó mẫu đầu tiên nhé", recorder, logger_ui)

    # 5. Cung cấp đủ thông tin giao hỏa tốc (stage -> REVIEWING)
    send_turn(
        session_id,
        "Người nhận Minh Anh, SĐT 0909123456, giao tới 45 Lê Lợi Quận 1 lúc 17h ngày mai, giao hỏa tốc",
        recorder,
        logger_ui,
    )

    # 6. Chốt đơn -> giữ kho + sinh VietQR (stage -> CONFIRMED, 0-LLM)
    final_state = send_turn(
        session_id,
        "Thông tin chuẩn rồi, xác nhận chốt đơn giúp mình",
        recorder,
        logger_ui,
    )

    # 7. Tra cứu đơn vừa đặt & kiểm tra hồ sơ CRM (0-LLM)
    order_id = (final_state.get("last_order") or {}).get("order_id")
    if order_id:
        send_turn(session_id, f"Kiểm tra tình trạng đơn {order_id}", recorder, logger_ui)
    send_turn(session_id, "Xem hồ sơ thành viên của SĐT 0909123456", recorder, logger_ui)


def run_interactive_cli(session_id: str, recorder: BenchmarkRecorder, logger_ui: TestLogger) -> None:
    logger_ui.write_line(
        f"\n=== CHẾ ĐỘ CHAT THỬ NGHIỆM (gõ 'exit' để thoát & xuất báo cáo | session={session_id}) ==="
    )
    while True:
        try:
            text = input("\nBạn: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not text or text.lower() in {"exit", "quit"}:
            break
        send_turn(session_id, text, recorder, logger_ui, mode="interactive")


if __name__ == "__main__":
    sid = f"smoke-{uuid.uuid4().hex[:6]}"
    rec = BenchmarkRecorder(session_id=sid, model_name=settings.ollama_model)
    log_ui = TestLogger(rec)

    try:
        with instrument_ollama(rec):
            # run_automated_scenarios(sid, rec, log_ui)
            run_interactive_cli(sid, rec, log_ui)
    finally:
        log_ui.finalize()