from __future__ import annotations

import json
import math
import re
import sqlite3
import unicodedata
import uuid
from datetime import datetime, timedelta
from typing import Literal
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from backend.core.config import settings
from backend.core.logging import logger
from backend.db.sqlite import db_session
from backend.domain.constants import FREE_SHIPPING_THRESHOLD, SHIPPING_ZONES
from backend.domain.parsers_vi import normalize_text
from backend.domain.schemas import PaymentInstruction, ShippingQuote
from backend.domain.constants import OUTSIDE_PROVINCES_ASCII, HCMC_DISTRICT_CITY_ASCII, HCMC_AREA_MARKERS_ASCII 

def _to_ascii(text: str) -> str:
    nfc = unicodedata.normalize("NFC", text or "").lower().replace("đ", "d")
    nfd = unicodedata.normalize("NFD", nfc)
    stripped = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", stripped).strip()


def _expand_admin_abbr_ascii(ascii_text: str) -> str:
    s = re.sub(r"\bq\.?\s*(\d{1,2})\b", r"quan \1", ascii_text)
    s = re.sub(r"\bp\.?\s*(\d{1,2})\b", r"phuong \1", s)
    return s


def _normalize_address_cache_key(address: str) -> str:
    """Chuẩn hóa địa chỉ thành khóa duy nhất để tối đa tỷ lệ Cache Hit."""
    s = _to_ascii(address)
    s = re.sub(r"[,.;\-_/]+", " ", s)
    s = _expand_admin_abbr_ascii(s)
    s = re.sub(r"\b(?:so nha|so|duong|tp hcm|tphcm|ho chi minh|viet nam)\b", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s

def _prefilter_address(address: str) -> tuple[str, str]:
    """
    Bộ lọc địa lý trước khi gọi Map API (0ms):
    Trả về (status, message):
      - ('OK', '')
      - ('OUT_OF_ZONE', lý do từ chối)
      - ('NEED_CLARIFICATION', yêu cầu bổ sung Quận/Phường)
    """
    clean = (address or "").strip()
    ascii_addr = _expand_admin_abbr_ascii(_to_ascii(clean))

    # Kiểm tra xem địa chỉ đã nêu rõ Quận/Huyện nội-ngoại thành TP.HCM chưa
    has_hcmc_district = any(
        re.search(rf"(?<!\w){re.escape(m)}(?!\w)", ascii_addr)
        for m in HCMC_DISTRICT_CITY_ASCII
    )

    # 1. Chỉ chặn tỉnh ngoài nếu không có Quận/TP.HCM (tránh nhầm đường Điện Biên Phủ, Nguyễn Huệ...)
    if not has_hcmc_district:
        # Loại bỏ các tên đường dễ trùng tên tỉnh trước khi so khớp
        sanitized_for_prov = re.sub(
            r"\b(?:dien bien phu|nguyen hue|vinh vien|vinh hoi|vinh khanh)\b",
            " ",
            ascii_addr,
        )
        for prov in OUTSIDE_PROVINCES_ASCII:
            if re.search(rf"(?<!\w){re.escape(prov)}(?!\w)", sanitized_for_prov):
                return (
                    "OUT_OF_ZONE",
                    (
                        f"Dạ hiện tiệm chỉ nhận giao hoa tươi nội thành **{settings.shop_city}** "
                        f"(bán kính tối đa **{int(settings.max_delivery_km)} km** từ cửa hàng) để đảm bảo hoa luôn tươi đẹp, "
                        "nên chưa hỗ trợ giao đi tỉnh/thành khác ạ 🌷 Anh/chị nhập địa chỉ nhận tại TP.HCM giúp em nhé!"
                    ),
                )

    # 2. Kiểm tra địa chỉ quá ngắn hoặc thiếu Quận/Phường
    has_area_marker = any(
        re.search(rf"(?<!\w){re.escape(m.strip())}(?!\w)", ascii_addr)
        for m in HCMC_AREA_MARKERS_ASCII
    )
    has_comma_parts = len([p for p in clean.split(",") if p.strip()]) >= 2

    if len(clean.split()) < 3 or (not has_area_marker and not has_comma_parts):
        return (
            "NEED_CLARIFICATION",
            (
                f"Để kiểm tra đúng tuyến đường và tính phí giao hàng chính xác, anh/chị bổ sung giúp em "
                f"**Phường/Quận** cho địa chỉ **{clean}** nhé ạ! *(Ví dụ: {clean}, Quận 3)*"
            ),
        )

    return "OK", ""

def _ensure_shipping_cache_table(conn: sqlite3.Connection) -> None:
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


def _get_cached_route(address_key: str) -> dict | None:
    if not address_key:
        return None
    try:
        with db_session(immediate=False) as conn:
            _ensure_shipping_cache_table(conn)
            row = conn.execute(
                """
                SELECT address_key, formatted_address, lat, lng, distance_km,
                       duration_minutes, provider, created_at
                FROM shipping_geocode_cache
                WHERE address_key = ?
                """,
                (address_key,),
            ).fetchone()
            if not row:
                return None

            created_dt = datetime.strptime(row["created_at"], "%Y-%m-%d %H:%M:%S")
            if datetime.now() - created_dt > timedelta(days=settings.shipping_cache_ttl_days):
                return None

            return dict(row)
    except Exception as exc:
        logger.warning(f"[ShippingCache] Read error: {exc}")
        return None


def _save_cached_route(
    address_key: str,
    raw_address: str,
    formatted_address: str,
    lat: float,
    lng: float,
    distance_km: float,
    duration_minutes: int,
    provider: str,
) -> None:
    if not address_key or provider == "offline":
        return
    try:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with db_session(immediate=True) as conn:
            _ensure_shipping_cache_table(conn)
            conn.execute(
                """
                INSERT INTO shipping_geocode_cache (
                    address_key, raw_address, formatted_address, lat, lng,
                    distance_km, duration_minutes, provider, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(address_key) DO UPDATE SET
                    formatted_address = excluded.formatted_address,
                    lat = excluded.lat,
                    lng = excluded.lng,
                    distance_km = excluded.distance_km,
                    duration_minutes = excluded.duration_minutes,
                    provider = excluded.provider,
                    created_at = excluded.created_at
                """,
                (
                    address_key,
                    raw_address,
                    formatted_address,
                    float(lat),
                    float(lng),
                    round(float(distance_km), 2),
                    int(duration_minutes),
                    provider,
                    now_str,
                ),
            )
    except Exception as exc:
        logger.warning(f"[ShippingCache] Write error: {exc}")


def _http_get_json(url: str, headers: dict[str, str] | None = None) -> dict | list | None:
    req_headers = {"User-Agent": "FloraConsult-FlowerShop/1.0"}
    if headers:
        req_headers.update(headers)
    req = Request(url, headers=req_headers)
    with urlopen(req, timeout=settings.map_api_timeout_sec) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw)


def _haversine_road_estimate(lat1: float, lng1: float, lat2: float, lng2: float) -> tuple[float, int]:
    """Ước lượng quãng đường chạy xe đô thị (hệ số uốn lượn 1.28) nếu routing API lỗi."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    straight_km = 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    road_km = round(max(0.5, straight_km * 1.28), 2)
    duration_min = max(8, int(round((road_km / 24.0) * 60)))
    return road_km, duration_min


def _build_osm_query_candidates(address: str) -> list[str]:
    """Tạo danh sách truy vấn từ chi tiết đến rút gọn (tới cấp Quận/Huyện) để tránh Nominatim trả về rỗng."""
    expanded = re.sub(r"\bq\.?\s*(\d{1,2})\b", r"Quận \1", address.strip(), flags=re.IGNORECASE)
    expanded = re.sub(r"\bp\.?\s*(\d{1,2})\b", r"Phường \1", expanded, flags=re.IGNORECASE)

    has_city = any(k in _to_ascii(expanded) for k in ["ho chi minh", "tp hcm", "tphcm"])
    suffix = "" if has_city else ", Ho Chi Minh City, Vietnam"

    candidates: list[str] = [f"{expanded}{suffix}"]

    # Mức 2: Bỏ tên Phường/Xã
    no_ward = re.sub(
        r",?\s*\b(?:phường|xã|thị\s*trấn)\s+[^,]+",
        "",
        expanded,
        flags=re.IGNORECASE,
    ).strip(" ,")
    if no_ward and no_ward != expanded:
        candidates.append(f"{no_ward}{suffix}")

    # Mức 3: Bỏ số nhà đầu chuỗi (lấy theo Đường + Quận/Huyện)
    no_house = re.sub(r"^(?:số\s*)?\d+[a-zA-Z0-9/\-]*\s+", "", no_ward, flags=re.IGNORECASE).strip(" ,")
    if no_house and no_house != no_ward:
        candidates.append(f"{no_house}{suffix}")

    # Mức 4: Lấy phần Quận/Huyện cuối cùng nếu đường nông thôn chưa có trên OSM (VD: Huyện Cần Giờ)
    parts = [p.strip() for p in no_house.split(",") if p.strip()]
    if len(parts) >= 2:
        district_part = parts[-2] if any(k in _to_ascii(parts[-1]) for k in ["ho chi minh", "tp hcm", "tphcm"]) else parts[-1]
        if district_part:
            candidates.append(f"{district_part}, Ho Chi Minh City, Vietnam")

    seen: set[str] = set()
    unique: list[str] = []
    for c in candidates:
        key = c.lower()
        if key not in seen:
            seen.add(key)
            unique.append(c)
    return unique


def _query_osm_maps(address: str) -> dict | None:
    """Ưu tiên 2: OpenStreetMap (Nominatim Geocode nhiều nấc + OSRM Route) miễn phí 0-key."""
    try:
        top = None
        used_query = address
        for query_str in _build_osm_query_candidates(address):
            nom_qs = urlencode(
                {
                    "q": query_str,
                    "format": "jsonv2",
                    "limit": 1,
                    "countrycodes": "vn",
                    "accept-language": "vi",
                }
            )
            nom_data = _http_get_json(
                f"https://nominatim.openstreetmap.org/search?{nom_qs}",
                headers={"User-Agent": "FloraConsult-StudentProject/1.0 (contact@floraconsult.local)"},
            )
            if isinstance(nom_data, list) and nom_data:
                top = nom_data[0]
                used_query = query_str
                break

        if not top:
            return None

        lat, lng = float(top["lat"]), float(top["lon"])
        formatted_addr = top.get("display_name") or used_query

        osrm_url = (
            f"https://router.project-osrm.org/route/v1/driving/"
            f"{settings.shop_lng},{settings.shop_lat};{lng},{lat}?overview=false"
        )
        osrm_data = _http_get_json(osrm_url)
        routes = (osrm_data or {}).get("routes") or []
        if routes:
            dist_km = round(float(routes[0]["distance"]) / 1000.0, 2)
            dur_min = max(8, int(round(float(routes[0]["duration"]) / 60.0)))
        else:
            dist_km, dur_min = _haversine_road_estimate(settings.shop_lat, settings.shop_lng, lat, lng)

        return {
            "formatted_address": formatted_addr,
            "lat": lat,
            "lng": lng,
            "distance_km": dist_km,
            "duration_minutes": dur_min,
            "provider": "osm",
        }
    except Exception as exc:
        logger.warning(f"[OpenStreetMap] Fallback triggered due to error: {exc}")
        return None

def _query_goong_maps(address: str) -> dict | None:
    """Ưu tiên 1: Gọi Goong Geocode + Goong Distance Matrix (vehicle=bike)."""
    api_key = (settings.goong_api_key or "").strip()
    if not api_key:
        return None

    full_query = address if "hồ chí minh" in _to_ascii(address) or "hcm" in _to_ascii(address) else f"{address}, TP. Hồ Chí Minh"
    try:
        geo_qs = urlencode({"address": full_query, "api_key": api_key})
        geo_data = _http_get_json(f"https://rsapi.goong.io/geocode?{geo_qs}")
        results = (geo_data or {}).get("results") or []
        if not results:
            return None

        top = results[0]
        loc = (top.get("geometry") or {}).get("location") or {}
        lat, lng = loc.get("lat"), loc.get("lng")
        if lat is None or lng is None:
            return None

        formatted_addr = top.get("formatted_address") or full_query

        # Tính khoảng cách xe máy thực tế từ cửa hàng
        dm_qs = urlencode(
            {
                "origins": f"{settings.shop_lat},{settings.shop_lng}",
                "destinations": f"{lat},{lng}",
                "vehicle": "bike",
                "api_key": api_key,
            }
        )
        dm_data = _http_get_json(f"https://rsapi.goong.io/distancematrix?{dm_qs}")
        rows = (dm_data or {}).get("rows") or []
        elements = (rows[0].get("elements") or []) if rows else []
        elem = elements[0] if elements else {}

        if elem.get("status") == "OK" and elem.get("distance") and elem.get("duration"):
            dist_km = round(float(elem["distance"]["value"]) / 1000.0, 2)
            dur_min = max(8, int(round(float(elem["duration"]["value"]) / 60.0)))
        else:
            dist_km, dur_min = _haversine_road_estimate(settings.shop_lat, settings.shop_lng, float(lat), float(lng))

        return {
            "formatted_address": formatted_addr,
            "lat": float(lat),
            "lng": float(lng),
            "distance_km": dist_km,
            "duration_minutes": dur_min,
            "provider": "goong",
        }
    except Exception as exc:
        logger.warning(f"[GoongMaps] Fallback triggered due to error: {exc}")
        return None



def _resolve_route_with_cache(address: str) -> dict | None:
    cache_key = _normalize_address_cache_key(address)
    cached = _get_cached_route(cache_key)
    if cached:
        return {
            **cached,
            "provider": f"cache:{cached['provider']}",
        }

    # Thử Goong Maps trước -> sau đó OpenStreetMap
    route = _query_goong_maps(address) or _query_osm_maps(address)
    if route:
        _save_cached_route(
            address_key=cache_key,
            raw_address=address,
            formatted_address=route["formatted_address"],
            lat=route["lat"],
            lng=route["lng"],
            distance_km=route["distance_km"],
            duration_minutes=route["duration_minutes"],
            provider=route["provider"],
        )
    return route


def _compute_distance_fee(distance_km: float, is_express: bool) -> tuple[str, str, int]:
    """Tính biểu phí theo km thực tế từ cửa hàng."""
    if distance_km <= 3.0:
        zone_code = "dist_under_3km"
        zone_label = f"Nội thành gần ({distance_km:.1f} km)"
        std_fee = 25_000
    elif distance_km <= 7.0:
        extra_km = math.ceil(distance_km - 3.0)
        zone_code = "dist_3_7km"
        zone_label = f"Nội thành ({distance_km:.1f} km)"
        std_fee = 25_000 + extra_km * 5_000
    elif distance_km <= 15.0:
        extra_km = math.ceil(distance_km - 7.0)
        zone_code = "dist_7_15km"
        zone_label = f"Nội thành mở rộng ({distance_km:.1f} km)"
        std_fee = 45_000 + extra_km * 5_000
    else:
        extra_km = math.ceil(distance_km - 15.0)
        zone_code = "dist_15_25km"
        zone_label = f"Ngoại thành TP.HCM ({distance_km:.1f} km)"
        std_fee = 85_000 + extra_km * 6_000

    base_fee = std_fee + 20_000 if is_express else std_fee
    return zone_code, zone_label, base_fee

def detect_shipping_zone(address: str) -> tuple[str, dict]:
    norm = normalize_text(address)
    for zone_code, zone_cfg in SHIPPING_ZONES.items():
        if any(kw in norm for kw in zone_cfg["keywords"]):
            return zone_code, zone_cfg
    # Mặc định nội thành mở rộng nếu khách chưa ghi rõ quận
    return "inner_outer", SHIPPING_ZONES["inner_outer"]


def calculate_shipping_quote(
    address: str,
    delivery_type: Literal["STANDARD", "EXPRESS"] = "STANDARD",
    delivery_time: str = "10:00",
    subtotal: int = 0,
    max_prep_minutes: int = 45,
) -> ShippingQuote:
    is_express = delivery_type == "EXPRESS"

    # Bước 1: Pre-filter địa lý (chặn ngoài TP.HCM & kiểm tra thiếu Quận/Phường)
    pre_status, pre_msg = _prefilter_address(address)
    if pre_status == "OUT_OF_ZONE":
        return ShippingQuote(
            zone_code="out_of_zone",
            zone_label="Ngoài khu vực giao hàng",
            delivery_type=delivery_type,
            base_fee=0,
            final_fee=0,
            eta_minutes=0,
            note=pre_msg,
            is_deliverable=False,
            reject_reason=pre_msg,
            provider="prefilter",
        )

    if pre_status == "NEED_CLARIFICATION":
        return ShippingQuote(
            zone_code="need_clarification",
            zone_label="Cần bổ sung Phường/Quận",
            delivery_type=delivery_type,
            base_fee=0,
            final_fee=0,
            eta_minutes=0,
            note=pre_msg,
            is_deliverable=True,
            needs_address_clarification=True,
            provider="prefilter",
        )

    # Bước 2 & 3: Tra Cache SQLite -> Goong Maps -> OpenStreetMap
    route = None if settings.space_demo else _resolve_route_with_cache(address)
    if route:
        dist_km = float(route["distance_km"])
        travel_min = int(route["duration_minutes"])
        formatted_addr = route.get("formatted_address") or address
        provider = route.get("provider") or "map"

        # Kiểm tra nếu tọa độ thực tế vượt quá bán kính phục vụ (VD: > 25 km)
        if dist_km > settings.max_delivery_km:
            reject_msg = (
                f"Địa chỉ **{formatted_addr}** cách cửa hàng khoảng **{dist_km:.1f} km**, "
                f"vượt quá bán kính giao hoa tươi tối đa **{int(settings.max_delivery_km)} km** của tiệm ạ 🌷 "
                "Anh/chị đổi sang địa chỉ nhận gần hơn giúp em nhé!"
            )
            return ShippingQuote(
                zone_code="out_of_radius",
                zone_label=f"Ngoài bán kính ({dist_km:.1f} km)",
                delivery_type=delivery_type,
                base_fee=0,
                final_fee=0,
                eta_minutes=0,
                note=reject_msg,
                is_deliverable=False,
                reject_reason=reject_msg,
                formatted_address=formatted_addr,
                distance_km=dist_km,
                provider=provider,
            )

        zone_code, zone_label, base_fee = _compute_distance_fee(dist_km, is_express)
        standard_equiv_fee = base_fee - 20_000 if is_express else base_fee
        eta_minutes = (
            max(max_prep_minutes + 25, max_prep_minutes + travel_min)
            if is_express
            else max(max_prep_minutes + 45, max_prep_minutes + travel_min + 25)
        )
    else:
        # Bước 4: Offline fallback theo Quận nếu mất mạng / API timeout
        ascii_addr = _to_ascii(address)
        far_suburbs = {
            "can gio": "Huyện Cần Giờ",
            "cu chi": "Huyện Củ Chi",
            "hoc mon": "Huyện Hóc Môn",
            "nha be": "Huyện Nhà Bè",
        }
        matched_far = next((label for kw, label in far_suburbs.items() if kw in ascii_addr), None)
        if matched_far:
            reject_msg = (
                f"Khu vực **{matched_far}** nằm ngoài bán kính giao hoa tươi tối đa "
                f"**{int(settings.max_delivery_km)} km** từ cửa hàng tại Quận 3 ạ 🌷 "
                "Anh/chị đổi sang địa chỉ nhận gần trung tâm hơn giúp em nhé!"
            )
            return ShippingQuote(
                zone_code="out_of_radius_offline",
                zone_label=f"Ngoài bán kính ({matched_far})",
                delivery_type=delivery_type,
                base_fee=0,
                final_fee=0,
                eta_minutes=0,
                note=reject_msg,
                is_deliverable=False,
                reject_reason=reject_msg,
                provider="offline",
            )
        
        zone_code, zone_cfg = detect_shipping_zone(address)
        zone_label = zone_cfg["label"]
        base_fee = zone_cfg["express_fee"] if is_express else zone_cfg["standard_fee"]
        standard_equiv_fee = zone_cfg["standard_fee"]
        eta_minutes = (
            max(max_prep_minutes + 30, int(zone_cfg["eta_minutes"] * 0.65))
            if is_express
            else max_prep_minutes + zone_cfg["eta_minutes"]
        )
        dist_km = None
        formatted_addr = address
        provider = "offline"

    notes: list[str] = [f"{zone_label} ({'Hỏa tốc' if is_express else 'Tiêu chuẩn'})"]

    # Phụ phí giờ cao điểm (11:00-13:00 và 17:00-19:30)
    peak_surcharge = 0
    try:
        hour, minute = [int(x) for x in delivery_time.split(":")]
        total_mins = hour * 60 + minute
        if (660 <= total_mins <= 780) or (1020 <= total_mins <= 1170):
            peak_surcharge = 15_000
            notes.append("Phụ phí giờ cao điểm +15.000đ")
    except Exception:
        pass

    discount = 0
    if subtotal >= FREE_SHIPPING_THRESHOLD:
        discount = min(base_fee, standard_equiv_fee)

    final_fee = max(0, base_fee + peak_surcharge - discount)

    if discount > 0:
        if final_fee == 0:
            notes.append("Miễn phí vận chuyển")
        else:
            discount_fmt = f"{discount:,}".replace(",", ".")
            notes.append(f"Hỗ trợ phí ship -{discount_fmt}đ")

    return ShippingQuote(
        zone_code=zone_code,
        zone_label=zone_label,
        delivery_type=delivery_type,
        base_fee=base_fee,
        rush_surcharge=0,
        peak_surcharge=peak_surcharge,
        discount=discount,
        final_fee=final_fee,
        eta_minutes=eta_minutes,
        note=" • ".join(notes),
        is_deliverable=True,
        formatted_address=formatted_addr,
        distance_km=dist_km,
        provider=provider,
    )

def _build_mock_vietqr_svg_data_uri(
    order_id: str,
    amount: int,
    transfer_content: str,
    expires_at: str,
) -> str:
    """Sinh ảnh SVG mã QR ảo (Sandbox) dạng Data URI, không gọi mạng ngoài."""
    seed = sum(ord(c) for c in order_id)
    size = 15
    cell = 10
    offset_x, offset_y = 65, 58
    rects: list[str] = []

    for r in range(size):
        for c in range(size):
            # 3 góc định vị chuẩn QR
            in_tl = r < 4 and c < 4
            in_tr = r < 4 and c >= size - 4
            in_bl = r >= size - 4 and c < 4
            if in_tl or in_tr or in_bl:
                is_border = (
                    (r in {0, 3} and c < 4)
                    or (c in {0, 3} and r < 4)
                    or (r in {0, 3} and c >= size - 4)
                    or (c in {size - 4, size - 1} and r < 4)
                    or (r in {size - 4, size - 1} and c < 4)
                    or (c in {0, 3} and r >= size - 4)
                )
                is_center = (
                    (1 <= r <= 2 and 1 <= c <= 2)
                    or (1 <= r <= 2 and size - 3 <= c <= size - 2)
                    or (size - 3 <= r <= size - 2 and 1 <= c <= 2)
                )
                fill = is_border or is_center
            else:
                fill = ((r * 31 + c * 17 + seed) % 5) in {0, 2}

            if fill:
                rects.append(
                    f'<rect x="{offset_x + c * cell}" y="{offset_y + r * cell}" '
                    f'width="{cell - 1}" height="{cell - 1}" rx="1.5" fill="#1e293b"/>'
                )

    amount_fmt = f"{int(amount):,}".replace(",", ".") + " VND"
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="280" height="320" viewBox="0 0 280 320">'
        '<rect width="280" height="320" rx="16" fill="#ffffff" stroke="#e2e8f0" stroke-width="2"/>'
        '<rect x="16" y="14" width="248" height="30" rx="8" fill="#fef2f2"/>'
        '<text x="140" y="34" font-family="Arial,sans-serif" font-size="12" font-weight="bold" '
        'fill="#e11d48" text-anchor="middle">DEMO VIETQR (SANDBOX)</text>'
        f'{"".join(rects)}'
        f'<text x="140" y="232" font-family="Arial,sans-serif" font-size="15" font-weight="bold" '
        f'fill="#0f172a" text-anchor="middle">{amount_fmt}</text>'
        f'<text x="140" y="254" font-family="monospace" font-size="12" font-weight="bold" '
        f'fill="#0284c7" text-anchor="middle">{transfer_content}</text>'
        f'<text x="140" y="275" font-family="Arial,sans-serif" font-size="11" '
        f'fill="#64748b" text-anchor="middle">{settings.vietqr_bank_id} • {settings.vietqr_account_name}</text>'
        f'<text x="140" y="296" font-family="Arial,sans-serif" font-size="10" '
        f'fill="#94a3b8" text-anchor="middle">Giữ đơn đến: {expires_at}</text>'
        "</svg>"
    )
    return "data:image/svg+xml;utf8," + quote(svg)

def create_vietqr_payment(
    conn: sqlite3.Connection,
    order_id: str,
    amount: int,
    expires_at: str,
) -> PaymentInstruction:
    payment_id = f"PAY-{uuid.uuid4().hex[:10].upper()}"
    transfer_content = f"FLORA {order_id}"

    if settings.vietqr_mock_mode:
        qr_url = _build_mock_vietqr_svg_data_uri(
            order_id=order_id,
            amount=amount,
            transfer_content=transfer_content,
            expires_at=expires_at,
        )
    else:
        encoded_info = quote(transfer_content)
        encoded_name = quote(settings.vietqr_account_name)

        qr_url = (
            f"https://img.vietqr.io/image/"
            f"{settings.vietqr_bank_id}-{settings.vietqr_account_no}-{settings.vietqr_template}.png"
            f"?amount={amount}&addInfo={encoded_info}&accountName={encoded_name}"
        )

    conn.execute(
        """
        INSERT INTO payments (payment_id, order_id, provider, amount, transfer_content, qr_url, status)
        VALUES (?, ?, 'VIETQR', ?, ?, ?, 'PENDING')
        """,
        (payment_id, order_id, amount, transfer_content, qr_url),
    )

    return PaymentInstruction(
        payment_id=payment_id,
        order_id=order_id,
        amount=amount,
        transfer_content=transfer_content,
        qr_url=qr_url,
        expires_at=expires_at,
    )