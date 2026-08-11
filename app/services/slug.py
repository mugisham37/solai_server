from __future__ import annotations

import re

from app.schemas.publish import SLUG_MAX_LENGTH, SLUG_MIN_LENGTH
from app.services.slug_rules import is_reserved_slug

_SLUG_CLEAN = re.compile(r"[^a-z0-9-]+")


def sanitise_slug(input_value: str) -> str:
    value = input_value.lower()
    value = _SLUG_CLEAN.sub("-", value)
    value = re.sub(r"-{2,}", "-", value)
    value = value.strip("-")
    return value[:SLUG_MAX_LENGTH]


def slug_too_short(slug: str) -> bool:
    return len(slug) < SLUG_MIN_LENGTH


def slug_too_long(slug: str) -> bool:
    return len(slug) > SLUG_MAX_LENGTH


def derive_slug_suggestions(
    shop_name: str,
    city: str | None = "kigali",
    taken: list[str] | None = None,
) -> list[str]:
    base = sanitise_slug(shop_name)
    if not base:
        return []
    head = base.split("-")[0] or base
    city_part = sanitise_slug(city) if city else ""
    candidates = [
        base,
        head,
        f"{head}-{city_part}" if city_part else "",
        f"{head}-shop",
        f"shop-{head}",
        base.replace("-", "") if "-" in base else f"{head}-official",
    ]
    seen = set(taken or [])
    out: list[str] = []
    for candidate in candidates:
        slug = sanitise_slug(candidate)
        if not slug or slug_too_short(slug) or slug in seen or is_reserved_slug(slug):
            continue
        seen.add(slug)
        out.append(slug)
        if len(out) == 4:
            break
    return out
