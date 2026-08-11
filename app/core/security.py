import hashlib
import hmac
import secrets
from uuid import uuid4


def new_id() -> str:
    """URL-safe opaque id (nanoid-like length)."""
    return secrets.token_urlsafe(16)


def new_uuid_str() -> str:
    return str(uuid4())


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def mint_session_token() -> str:
    return secrets.token_urlsafe(32)


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))
