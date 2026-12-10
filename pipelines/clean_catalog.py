from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from backend.domain.constants import (
    ARRANGEMENT_ALIASES,
    COLOR_ALIASES,
    FLOWER_TYPE_ALIASES,
    FUNERAL_KEYWORDS,
    STYLE_ALIASES,
)

FLOWER_TYPE_WEIGHTS = {
    "name": 5,
    "tags": 3,
    "components": 1,
    "description": 1,
}

PREP_MINUTES_BY_ARRANGEMENT = {
    "bouquet": 30,
    "basket": 60,
    "box": 60,
    "pot": 60,
    "stand": 90,
}


def normalize_text(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", str(text).lower().strip())


def parse_vnd_price(raw_price: str | int | None) -> int:
    if not raw_price:
        return 0
    s = str(raw_price).lower().strip()
    if "k" in s:
        nums = re.findall(r"\d+", s)
        return int(nums[0]) * 1000 if nums else 0
    digits = re.sub(r"\D", "", s)
    return int(digits) if digits else 0


def parse_recipe_components(raw_components: list[str] | None) -> list[dict]:
    parsed: dict[str, dict] = {}
    for line in raw_components or []:
        clean_line = str(line).strip()
        if not clean_line:
            continue

        match = re.match(r"^(.+?)\s*:\s*(\d+)\s*$", clean_line)
        if match:
            material_name = " ".join(match.group(1).strip().split())
            qty = max(1, int(match.group(2)))
        else:
            material_name = " ".join(clean_line.split())
            qty = 1

        norm_key = normalize_text(material_name)
        if not norm_key or norm_key in {"0", "hoa tươi hỗn hợp"}:
            continue

        code = "MAT-" + hashlib.md5(norm_key.encode("utf-8")).hexdigest()[:8].upper()
        if code in parsed:
            parsed[code]["qty_required"] += qty
        else:
            parsed[code] = {
                "material_code": code,
                "material_name": material_name,
                "qty_required": qty,
            }
    return list(parsed.values())


def detect_funeral(raw_item: dict) -> bool:
    blob = normalize_text(
        " ".join(
            [
                raw_item.get("ten_hoa", ""),
                " ".join(raw_item.get("tags", []) or []),
                raw_item.get("mo_ta", ""),
            ]
        )
    )
    return any(kw in blob for kw in FUNERAL_KEYWORDS)


def detect_first_alias(text: str, alias_map: dict[str, list[str]], default: str = "") -> str:
    norm = normalize_text(text)
    for canonical, aliases in alias_map.items():
        if any(alias in norm for alias in aliases):
            return canonical
    return default


def infer_primary_flower_type(raw_item: dict) -> str:
    sources = {
        "name": raw_item.get("ten_hoa", ""),
        "tags": " ".join(raw_item.get("tags", []) or []),
        "components": " ".join(raw_item.get("thanh_phan", []) or []),
        "description": raw_item.get("mo_ta", ""),
    }
    scores: dict[str, int] = {}
    for field, content in sources.items():
        norm = normalize_text(content)
        if not norm:
            continue
        weight = FLOWER_TYPE_WEIGHTS[field]
        for canonical, aliases in FLOWER_TYPE_ALIASES.items():
            if any(alias in norm for alias in aliases):
                scores[canonical] = scores.get(canonical, 0) + weight
    if not scores:
        return ""
    return max(scores.items(), key=lambda x: x[1])[0]


def clean_catalog_file(raw_path: Path) -> tuple[list[dict], dict[str, dict]]:
    with open(raw_path, "r", encoding="utf-8") as f:
        raw_items = json.load(f)

    cleaned_flowers: list[dict] = []
    materials_catalog: dict[str, dict] = {}
    seen_ids: set[str] = set()

    for raw in raw_items:
        fid = str(raw.get("id") or "").strip()
        if not fid or fid in seen_ids:
            continue
        seen_ids.add(fid)

        name = " ".join(str(raw.get("ten_hoa", "")).strip().split())
        old_price = parse_vnd_price(raw.get("gia_cu"))
        price = parse_vnd_price(raw.get("gia_moi")) or old_price
        has_price = 1 if price > 0 else 0

        raw_components = raw.get("thanh_phan") or []
        tags = [str(t).strip() for t in (raw.get("tags") or []) if str(t).strip()]
        recipes = parse_recipe_components(raw_components)

        if not recipes:
            fallback_code = f"MAT-PROD-{fid}"
            recipes = [
                {
                    "material_code": fallback_code,
                    "material_name": f"Set hoa {name or fid}",
                    "qty_required": 1,
                }
            ]

        for rec in recipes:
            code = rec["material_code"]
            if code not in materials_catalog:
                materials_catalog[code] = {
                    "material_code": code,
                    "material_name": rec["material_name"],
                    "initial_stock": 80,
                }

        description = str(raw.get("mo_ta", "")).strip()
        title_and_tags = " ".join([name, " ".join(tags)])
        full_text = " ".join([title_and_tags, " ".join(raw_components), description])

        primary_type = infer_primary_flower_type(raw)
        arrangement_type = detect_first_alias(title_and_tags, ARRANGEMENT_ALIASES, default="bouquet")
        prep_minutes = PREP_MINUTES_BY_ARRANGEMENT.get(arrangement_type, 45)
        color = detect_first_alias(full_text, COLOR_ALIASES)
        style = detect_first_alias(full_text, STYLE_ALIASES)
        is_funeral = 1 if detect_funeral(raw) else 0

        components_text = ", ".join(raw_components) if raw_components else "Hoa tươi thiết kế theo mẫu"
        tags_text = ", ".join(tags)

        search_document = (
            f"Sản phẩm: {name}. "
            f"Quy cách: {arrangement_type}. "
            f"Loại hoa chính: {primary_type}. "
            f"Thành phần: {components_text}. "
            f"Dịp tặng và đặc điểm: {tags_text}. "
            f"Màu sắc: {color}. Phong cách: {style}. "
            f"Mô tả: {description}"
        )

        cleaned_flowers.append(
            {
                "id": fid,
                "name": name,
                "old_price": old_price,
                "price": price,
                "has_price": has_price,
                "url": str(raw.get("url", "")).strip(),
                "image_url": str(raw.get("hinh_anh", "")).strip(),
                "description": description,
                "components_text": components_text,
                "tags_text": tags_text,
                "primary_flower_type": primary_type,
                "arrangement_type": arrangement_type,
                "color": color,
                "style": style,
                "is_funeral": is_funeral,
                "prep_minutes": prep_minutes,
                "recipes": recipes,
                "search_document": search_document,
            }
        )

    return cleaned_flowers, materials_catalog