from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime
from typing import Literal
from urllib.parse import quote

from backend.core.config import settings
from backend.domain.constants import FREE_SHIPPING_THRESHOLD, SHIPPING_ZONES
from backend.domain.parsers_vi import normalize_text
from backend.domain.schemas import PaymentInstruction, ShippingQuote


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
    zone_code, zone_cfg = detect_shipping_zone(address)
    is_express = delivery_type == "EXPRESS"

    base_fee = zone_cfg["express_fee"] if is_express else zone_cfg["standard_fee"]
    eta_minutes = (
        max(max_prep_minutes + 30, int(zone_cfg["eta_minutes"] * 0.65))
        if is_express
        else max_prep_minutes + zone_cfg["eta_minutes"]
    )

    notes: list[str] = [
        f"{zone_cfg['label']} ({'Hỏa tốc' if is_express else 'Tiêu chuẩn'})"
    ]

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
        # Miễn phí ship tiêu chuẩn; nếu giao hỏa tốc thì giảm bằng mức phí tiêu chuẩn
        discount = min(base_fee, zone_cfg["standard_fee"])

    final_fee = max(0, base_fee + peak_surcharge - discount)

    if discount > 0:
        if final_fee == 0:
            notes.append("Miễn phí vận chuyển")
        else:
            discount_fmt = f"{discount:,}".replace(",", ".")
            notes.append(f"Hỗ trợ phí ship -{discount_fmt}đ")

    shipping_note = " • ".join(notes)

    return ShippingQuote(
        zone_code=zone_code,
        zone_label=zone_cfg["label"],
        delivery_type=delivery_type,
        base_fee=base_fee,
        rush_surcharge=0,
        peak_surcharge=peak_surcharge,
        discount=discount,
        final_fee=final_fee,
        eta_minutes=eta_minutes,
        note=shipping_note,
    )

def create_vietqr_payment(
    conn: sqlite3.Connection,
    order_id: str,
    amount: int,
    expires_at: str,
) -> PaymentInstruction:
    payment_id = f"PAY-{uuid.uuid4().hex[:10].upper()}"
    transfer_content = f"FLORA {order_id}"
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