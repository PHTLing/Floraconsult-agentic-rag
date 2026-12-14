from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


class SearchFilters(BaseModel):
    query: str = "hoa"
    flower_type: str | None = None
    arrangement_type: str | None = None
    color: str | None = None
    style: str | None = None
    min_price: int | None = None
    max_price: int | None = None
    include_funeral: bool = False


class FlowerSummary(BaseModel):
    id: str
    name: str
    price: int
    old_price: int = 0
    price_display: str
    image_url: str = ""
    url: str = ""
    description: str = ""
    primary_flower_type: str = ""
    arrangement_type: str = "bouquet"
    color: str = ""
    style: str = ""
    prep_minutes: int = 45
    available_qty: int = 0
    in_stock: bool = True
    score: float = 0.0


class FlowerDetail(FlowerSummary):
    components_text: str = ""
    tags_text: str = ""
    materials: list[dict] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    component_names: list[str] = Field(default_factory=list)

class OrderItemInput(BaseModel):
    flower_id: str
    flower_name: str
    quantity: int = Field(ge=1, default=1)


class OrderDraft(BaseModel):
    customer_name: str | None = None
    phone: str | None = None
    delivery_address: str | None = None
    delivery_date: str | None = None
    delivery_time: str | None = None
    delivery_type: Literal["STANDARD", "EXPRESS"] = "STANDARD"
    payment_method: Literal["VIETQR", "COD"] = "VIETQR"
    card_message: str = ""
    is_preorder: bool = False
    items: list[OrderItemInput] = Field(default_factory=list)

class PreorderImportPlanItem(BaseModel):
    import_by_date: str
    delivery_date: str
    material_code: str
    material_name: str
    unit: str
    total_qty_needed: int
    confirmed_paid_qty: int
    pending_payment_qty: int
    current_free_stock: int
    net_qty_to_import: int
    order_ids: list[str]

class ShippingQuote(BaseModel):
    zone_code: str
    zone_label: str
    delivery_type: Literal["STANDARD", "EXPRESS"]
    base_fee: int
    rush_surcharge: int = 0
    peak_surcharge: int = 0
    discount: int = 0
    final_fee: int
    eta_minutes: int
    note: str = ""
    is_deliverable: bool = True
    reject_reason: str = ""
    needs_address_clarification: bool = False
    formatted_address: str = ""
    distance_km: float | None = None
    provider: str = "offline"


class PaymentInstruction(BaseModel):
    payment_id: str
    order_id: str
    provider: str = "VIETQR"
    amount: int
    transfer_content: str
    qr_url: str
    expires_at: str


# === STRUCTURED OUTPUT SCHEMAS CHO OLLAMA ===
class LLMIntentOutput(BaseModel):
    intent: Literal[
        "search_flower",
        "flower_detail",
        "checkout",
        "order_tracking",
        "customer_profile",
        "smalltalk",
        "fallback",
    ]


class LLMSearchSelectionOutput(BaseModel):
    reply: str = Field(description="Câu tư vấn tự nhiên bằng tiếng Việt, ngắn gọn, thân thiện")
    selected_ids: list[str] = Field(default_factory=list, description="Tối đa 3 ID phù hợp nhất")


class LLMOrderExtractionOutput(BaseModel):
    customer_name: str | None = None
    phone: str | None = None
    delivery_address: str | None = None
    delivery_date: str | None = None
    delivery_time: str | None = None
    delivery_type: Literal["STANDARD", "EXPRESS"] | None = None
    payment_method: Literal["VIETQR", "COD"] | None = None
    card_message: str | None = None
    flower_name: str | None = None
    quantity: int | None = None