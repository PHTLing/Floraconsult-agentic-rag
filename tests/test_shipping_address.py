from __future__ import annotations

import argparse
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

# Tự động nhận diện thư mục gốc dự án (dù đặt ở root hay thư mục tests/)
_CUR = Path(__file__).resolve().parent
ROOT_DIR = _CUR if (_CUR / "backend").exists() else _CUR.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.agent.nodes.checkout import _merge_address_edit
from backend.core.config import settings
from backend.db.sqlite import db_session
from backend.domain.parsers_vi import format_vnd
from backend.services.shipping_payment_service import (
    _normalize_address_cache_key,
    calculate_shipping_quote,
)

EXPECTED_SHOP_ADDRESS = "2/24F Đường Cao Thắng, Phường 5, Quận 3, TP. Hồ Chí Minh"
EXPECTED_SHOP_LAT = 10.769300
EXPECTED_SHOP_LNG = 106.683650
LOG_DIR = ROOT_DIR / "logs" / "dia_chi"


class TeeLogger:
    """Ghi song song toàn bộ output ra terminal và file log trong logs/dia_chi/."""

    def __init__(self, log_path: Path) -> None:
        self.terminal = sys.stdout
        self.log_path = log_path
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log_file = open(log_path, "w", encoding="utf-8")

    def write(self, message: str) -> None:
        self.terminal.write(message)
        self.log_file.write(message)
        self.log_file.flush()

    def flush(self) -> None:
        self.terminal.flush()
        self.log_file.flush()

    def write_file_only(self, message: str) -> None:
        self.log_file.write(message)
        self.log_file.flush()

    def close(self) -> None:
        self.log_file.close()


@dataclass
class ShippingTestCase:
    tc_id: str
    group: str
    description: str
    address: str
    delivery_type: str = "STANDARD"
    delivery_time: str = "10:00"
    subtotal: int = 500_000
    expect_deliverable: bool = True
    expect_clarification: bool = False
    expect_cached: bool = False
    min_km: float | None = None
    max_km: float | None = None
    expect_peak: int | None = None
    expect_discount_gt_zero: bool = False


TEST_CASES: list[ShippingTestCase] = [
    # --- NHÓM A: PRE-FILTER (0ms, 0 API CALL) ---
    ShippingTestCase(
        tc_id="TC-01",
        group="Pre-filter",
        description="Địa chỉ tỉnh xa ngoài TP.HCM (Cà Mau)",
        address="32 Lãnh Binh Thái, Cà Mau",
        expect_deliverable=False,
    ),
    ShippingTestCase(
        tc_id="TC-02",
        group="Pre-filter",
        description="Địa chỉ tỉnh giáp ranh (Bình Dương)",
        address="45 Đại lộ Bình Dương, Thủ Dầu Một, Bình Dương",
        expect_deliverable=False,
    ),
    ShippingTestCase(
        tc_id="TC-03",
        group="Pre-filter",
        description="Thiếu Phường/Quận trên đường dài (Nguyễn Đình Chiểu)",
        address="29 Nguyễn Đình Chiểu",
        expect_deliverable=True,
        expect_clarification=True,
    ),
    ShippingTestCase(
        tc_id="TC-04",
        group="Pre-filter",
        description="Địa chỉ quá ngắn / chung chung",
        address="15 Cao Thắng",
        expect_deliverable=True,
        expect_clarification=True,
    ),
    # --- NHÓM B: TÍNH PHÍ THEO KM THỰC TẾ TỪ 2/24F CAO THẮNG, P.5, Q.3 ---
    ShippingTestCase(
        tc_id="TC-05",
        group="Distance",
        description="Nội thành gần (<= 3 km) — Q.3",
        address="120 Nguyễn Đình Chiểu, Phường 6, Quận 3",
        expect_deliverable=True,
        min_km=0.3,
        max_km=3.0,
    ),
    ShippingTestCase(
        tc_id="TC-06",
        group="Distance",
        description="Nội thành tầm trung (3 - 7 km) — Bình Thạnh",
        address="215 Điện Biên Phủ, Phường 15, Bình Thạnh",
        expect_deliverable=True,
        min_km=3.0,
        max_km=7.0,
    ),
    ShippingTestCase(
        tc_id="TC-07",
        group="Distance",
        description="Nội thành mở rộng (7 - 15 km) — Quận 7",
        address="101 Tôn Dật Tiên, Phường Tân Phú, Quận 7",
        expect_deliverable=True,
        min_km=7.0,
        max_km=15.0,
    ),
    ShippingTestCase(
        tc_id="TC-08",
        group="Distance",
        description="Ngoại thành TP.HCM (15 - 25 km) — Thủ Đức",
        address="Trường Đại học Nông Lâm TP. Hồ Chí Minh, Khu Phố 9, Linh Xuân, Hồ Chí Minh, Việt Nam",
        expect_deliverable=True,
        min_km=15.0,
        max_km=25.0,
    ),
    ShippingTestCase(
        tc_id="TC-09",
        group="Distance",
        description="Thuộc TP.HCM nhưng vượt bán kính 25 km (Cần Giờ)",
        address="150 Đường Rừng Sác, Huyện Cần Giờ, TP. Hồ Chí Minh",
        expect_deliverable=False,
        min_km=25.01,
    ),
    # --- NHÓM C: CACHE SQLITE, SỬA ĐỊA CHỈ & PHỤ PHÍ NGHIỆP VỤ ---
    ShippingTestCase(
        tc_id="TC-10",
        group="Cache & Edit",
        description="Cache Hit khi viết không dấu & viết tắt (p6 q3)",
        address="120 nguyen dinh chieu p6 q3",
        expect_deliverable=True,
        expect_cached=True,
        min_km=0.3,
        max_km=3.0,
    ),
    ShippingTestCase(
        tc_id="TC-11",
        group="Cache & Edit",
        description="Sửa số nhà trên cùng đường ('số 150')",
        address=_merge_address_edit("120 Nguyễn Đình Chiểu, Phường 6, Quận 3", "số 150"),
        expect_deliverable=True,
        min_km=0.3,
        max_km=3.0,
    ),
    ShippingTestCase(
        tc_id="TC-12",
        group="Surcharge",
        description="Giao Hỏa tốc + Giờ cao điểm 17:30 (từ Cache)",
        address="120 Nguyễn Đình Chiểu, Phường 6, Quận 3",
        delivery_type="EXPRESS",
        delivery_time="17:30",
        expect_deliverable=True,
        expect_cached=True,
        expect_peak=15_000,
    ),
    ShippingTestCase(
        tc_id="TC-13",
        group="Freeship",
        description="Đơn >= ngưỡng Freeship (3.600.000đ) — Bình Thạnh",
        address="215 Điện Biên Phủ, Phường 15, Bình Thạnh",
        subtotal=3_600_000,
        expect_deliverable=True,
        expect_cached=True,
        expect_discount_gt_zero=True,
    ),
]


def _build_log_path(tag: str = "") -> Path:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    provider_tag = (getattr(settings, "map_provider", "auto") or "auto").strip().lower()
    raw_suffix = f"{provider_tag}_{tag}".strip("_") if tag else provider_tag
    safe_suffix = re.sub(r"[^a-zA-Z0-9_\-]+", "_", raw_suffix).strip("_")
    return LOG_DIR / f"shipping_test_{ts}_{safe_suffix}.log"


def _ensure_shop_origin() -> None:
    if (
        abs(settings.shop_lat - EXPECTED_SHOP_LAT) > 1e-4
        or abs(settings.shop_lng - EXPECTED_SHOP_LNG) > 1e-4
    ):
        print(
            "[WARN] settings.shop_lat/shop_lng trong config.py chưa cập nhật sang Cao Thắng Q.3.\n"
            "       Script sẽ tạm ghi đè trong RAM để chạy test chuẩn xác."
        )
        settings.shop_address = EXPECTED_SHOP_ADDRESS
        settings.shop_lat = EXPECTED_SHOP_LAT
        settings.shop_lng = EXPECTED_SHOP_LNG


def _clear_test_cache_keys() -> int:
    keys = {_normalize_address_cache_key(tc.address) for tc in TEST_CASES}
    keys.discard("")
    if not keys:
        return 0
    try:
        with db_session(immediate=True) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS shipping_geocode_cache (
                    address_key       TEXT PRIMARY KEY,
                    raw_address       TEXT NOT NULL,
                    formatted_address TEXT NOT NULL,
                    lat               REAL NOT NULL,
                    lng               REAL NOT NULL,
                    distance_km       REAL NOT NULL,
                    duration_minutes  INTEGER NOT NULL,
                    provider          TEXT NOT NULL,
                    created_at        TEXT NOT NULL
                )
                """
            )
            placeholders = ",".join("?" for _ in keys)
            cur = conn.execute(
                f"DELETE FROM shipping_geocode_cache WHERE address_key IN ({placeholders})",
                tuple(keys),
            )
            return cur.rowcount or 0
    except Exception as exc:
        print(f"[WARN] Không thể dọn cache test: {exc}")
        return 0


def _evaluate_case(tc: ShippingTestCase) -> tuple[bool, list[str], float, object]:
    t0 = time.perf_counter()
    quote = calculate_shipping_quote(
        address=tc.address,
        delivery_type=tc.delivery_type,  # type: ignore[arg-type]
        delivery_time=tc.delivery_time,
        subtotal=tc.subtotal,
        max_prep_minutes=45,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    errors: list[str] = []
    if quote.is_deliverable != tc.expect_deliverable:
        errors.append(
            f"is_deliverable={quote.is_deliverable} (kỳ vọng {tc.expect_deliverable})"
        )
    if quote.needs_address_clarification != tc.expect_clarification:
        errors.append(
            f"needs_address_clarification={quote.needs_address_clarification} "
            f"(kỳ vọng {tc.expect_clarification})"
        )
    if tc.expect_cached and not str(quote.provider).startswith("cache:"):
        errors.append(f"provider='{quote.provider}' (kỳ vọng bắt đầu bằng 'cache:')")

    if tc.min_km is not None:
        if quote.distance_km is None or quote.distance_km < tc.min_km:
            errors.append(f"distance_km={quote.distance_km} < min_km={tc.min_km}")
    if tc.max_km is not None:
        if quote.distance_km is None or quote.distance_km > tc.max_km:
            errors.append(f"distance_km={quote.distance_km} > max_km={tc.max_km}")

    if tc.expect_peak is not None and quote.peak_surcharge != tc.expect_peak:
        errors.append(f"peak_surcharge={quote.peak_surcharge} (kỳ vọng {tc.expect_peak})")

    if tc.expect_discount_gt_zero and quote.discount <= 0:
        errors.append(f"discount={quote.discount} (kỳ vọng > 0)")

    return len(errors) == 0, errors, elapsed_ms, quote


def run_suite(log_path: Path, keep_cache: bool = False) -> int:
    _ensure_shop_origin()
    started_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rel_log = log_path.relative_to(ROOT_DIR) if log_path.is_relative_to(ROOT_DIR) else log_path

    print("=" * 78)
    print("FLORACONSULT — KIỂM THỬ ĐỊA CHỈ, BỘ LỌC, CACHE & TÍNH PHÍ SHIP THỰC TẾ")
    print("=" * 78)
    print(f"Started At         : {started_str}")
    print(f"Log File           : {rel_log}")
    print(f"Cửa hàng xuất phát : {settings.shop_address}")
    print(f"Tọa độ gốc         : ({settings.shop_lat}, {settings.shop_lng})")
    print(f"Bán kính tối đa    : {settings.max_delivery_km} km")
    print(f"Map Provider mode  : {getattr(settings, 'map_provider', 'auto')}")
    if not keep_cache:
        deleted = _clear_test_cache_keys()
        print(f"Cache Reset        : Đã xóa {deleted} bản ghi cũ để đo chính xác Cache Miss -> Hit")
    print("=" * 78)

    passed = 0
    total_ms = 0.0
    for tc in TEST_CASES:
        ok, errors, elapsed_ms, q = _evaluate_case(tc)
        total_ms += elapsed_ms
        if ok:
            passed += 1
        status_tag = "PASS" if ok else "FAIL"
        dist_str = f"{q.distance_km:.2f} km" if q.distance_km is not None else "N/A"
        print(f"\n[{status_tag}] {tc.tc_id} ({tc.group}) — {tc.description}")
        print(f"  Input     : {tc.address} ({tc.delivery_type} @ {tc.delivery_time})")
        print(
            f"  Result    : deliverable={q.is_deliverable} | clarify={q.needs_address_clarification} "
            f"| dist={dist_str} | fee={format_vnd(q.final_fee)} | ETA={q.eta_minutes}p"
        )
        print(f"  Provider  : {q.provider} | Latency={elapsed_ms:.1f}ms")
        if q.formatted_address and q.formatted_address != tc.address:
            print(f"  Resolved  : {q.formatted_address}")
        if not q.is_deliverable or q.needs_address_clarification:
            print(f"  Bot Msg   : {q.note}")
        if errors:
            for err in errors:
                print(f"  [ERROR]   : {err}")

    avg_ms = total_ms / len(TEST_CASES) if TEST_CASES else 0.0
    print("\n" + "=" * 78)
    print(f"TỔNG KẾT: {passed}/{len(TEST_CASES)} TEST CASES ĐẠT | Avg Latency: {avg_ms:.1f} ms")
    print("=" * 78)

    try:
        with db_session(immediate=False) as conn:
            rows = conn.execute(
                """
                SELECT address_key, distance_km, duration_minutes, provider, created_at
                FROM shipping_geocode_cache
                ORDER BY created_at DESC
                LIMIT 10
                """
            ).fetchall()
            print(f"\n[SQLite] Bản ghi trong bảng shipping_geocode_cache ({len(rows)} dòng gần nhất):")
            for r in rows:
                print(
                    f"  - key='{r['address_key']}' | {r['distance_km']} km | "
                    f"{r['duration_minutes']}p | provider={r['provider']} | {r['created_at']}"
                )
    except Exception as exc:
        print(f"[WARN] Không đọc được bảng cache: {exc}")

    return 0 if passed == len(TEST_CASES) else 1


def _prompt_and_log(tee: TeeLogger, prompt: str) -> str:
    val = input(prompt).strip()
    tee.write_file_only(f"{val}\n")
    return val


def interactive_loop(tee: TeeLogger) -> None:
    _ensure_shop_origin()
    print("\n=== CHẾ ĐỘ TEST ĐỊA CHỈ TƯƠNG TÁC (gõ 'exit' để thoát) ===")
    turn = 0
    while True:
        try:
            addr = _prompt_and_log(tee, "\nNhập địa chỉ giao hàng: ")
        except (EOFError, KeyboardInterrupt):
            print("\n[Đã dừng chế độ nhập tay]")
            break
        if not addr or addr.lower() in {"exit", "quit", "q"}:
            break

        mode = _prompt_and_log(tee, "Hình thức (1=Tiêu chuẩn [mặc định], 2=Hỏa tốc): ")
        delivery_type = "EXPRESS" if mode == "2" else "STANDARD"
        delivery_time = (
            _prompt_and_log(tee, "Giờ giao (VD 10:00 hoặc 17:30, Enter=10:00): ") or "10:00"
        )

        turn += 1
        t0 = time.perf_counter()
        q = calculate_shipping_quote(
            address=addr,
            delivery_type=delivery_type,  # type: ignore[arg-type]
            delivery_time=delivery_time,
            subtotal=500_000,
            max_prep_minutes=45,
        )
        ms = (time.perf_counter() - t0) * 1000.0
        print(f"  [Interactive #{turn:02d} @ {datetime.now().strftime('%H:%M:%S')}]")
        print(f"  -> Deliverable : {q.is_deliverable} (Clarify={q.needs_address_clarification})")
        print(f"  -> Provider    : {q.provider} ({ms:.1f} ms)")
        print(f"  -> Resolved    : {q.formatted_address or 'N/A'}")
        print(f"  -> Distance    : {q.distance_km if q.distance_km is not None else 'N/A'} km")
        print(f"  -> Final Fee   : {format_vnd(q.final_fee)} | ETA: {q.eta_minutes} phút")
        print(f"  -> Note        : {q.note}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Test độc lập module địa chỉ & phí ship")
    parser.add_argument(
        "--keep-cache",
        action="store_true",
        help="Không xóa cache cũ trước khi chạy suite",
    )
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="Mở chế độ nhập địa chỉ thủ công sau khi chạy xong suite",
    )
    parser.add_argument(
        "--tag",
        type=str,
        default="",
        help="Nhãn gắn thêm vào tên file log (VD: --tag osm hoặc --tag goong)",
    )
    args = parser.parse_args()

    log_file_path = _build_log_path(tag=args.tag)
    tee = TeeLogger(log_file_path)
    sys.stdout = tee
    try:
        exit_code = run_suite(log_path=log_file_path, keep_cache=args.keep_cache)
        if args.interactive:
            interactive_loop(tee)
        print(f"\n[LOG SAVED] Đã ghi toàn bộ log test tại: {log_file_path}")
    finally:
        sys.stdout = tee.terminal
        tee.close()

    sys.exit(exit_code)