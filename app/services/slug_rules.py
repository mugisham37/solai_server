"""Server-only reserved slug list — never expose to the browser."""

from __future__ import annotations

PLATFORM_ROUTES = frozenset(
    {
        "about",
        "admin",
        "api",
        "app",
        "auth",
        "blog",
        "build",
        "buy",
        "cart",
        "checkout",
        "contact",
        "dashboard",
        "docs",
        "help",
        "home",
        "legal",
        "live",
        "login",
        "logout",
        "me",
        "new",
        "order",
        "orders",
        "pay",
        "payment",
        "press",
        "pricing",
        "privacy",
        "profile",
        "register",
        "root",
        "search",
        "seller",
        "sellers",
        "settings",
        "share",
        "shop",
        "shops",
        "signin",
        "signup",
        "solai",
        "static",
        "status",
        "store",
        "support",
        "terms",
        "test",
        "user",
        "users",
        "www",
    }
)

PROTECTED_BRANDS = frozenset(
    {
        "adidas",
        "airtel",
        "amazon",
        "apple",
        "bralirwa",
        "cocacola",
        "equity",
        "facebook",
        "google",
        "gucci",
        "instagram",
        "mpesa",
        "mtn",
        "nike",
        "puma",
        "samsung",
        "tiktok",
        "visa",
        "whatsapp",
        "youtube",
    }
)

PROFANITY = frozenset(
    {
        "arse",
        "bitch",
        "cunt",
        "fuck",
        "shit",
        "slut",
        "whore",
        "merde",
        "putain",
        "salope",
        "connard",
        "malaya",
        "mkundu",
        "kuma",
        "mavi",
        "igishegabo",
        "umumaraya",
        "igicucu",
        "ikimasa",
    }
)

RESERVED = PLATFORM_ROUTES | PROTECTED_BRANDS | PROFANITY

_LOOKALIKE = str.maketrans(
    {
        "0": "o",
        "1": "l",
        "|": "l",
        "3": "e",
        "4": "a",
        "5": "s",
        "7": "t",
    }
)


def fold_lookalikes(slug: str) -> str:
    return slug.replace("-", "").translate(_LOOKALIKE)


def is_reserved_slug(slug: str) -> bool:
    normalised = slug.lower()
    if normalised in RESERVED:
        return True
    folded = fold_lookalikes(normalised)
    if folded in RESERVED:
        return True
    return any(
        folded == brand or folded.startswith(brand) or folded.endswith(brand)
        for brand in PROTECTED_BRANDS
    )
