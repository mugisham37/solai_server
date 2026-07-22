from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import string
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote
from uuid import UUID, uuid4

import jwt
import pyotp
import zxcvbn
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import Settings, get_settings
from app.core.exceptions import ValidationAppError

_password_hasher = PasswordHasher()
RECOVERY_CODE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
DUMMY_PASSWORD_HASH = _password_hasher.hash("dummy-password-for-timing")


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _password_hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False


def dummy_password_verify() -> None:
    try:
        _password_hasher.verify(DUMMY_PASSWORD_HASH, "wrong-password")
    except VerifyMismatchError:
        return


def hash_recovery_code(code: str) -> str:
    return _password_hasher.hash(code)


def verify_recovery_code(code_hash: str, code: str) -> bool:
    try:
        return _password_hasher.verify(code_hash, code)
    except VerifyMismatchError:
        return False


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def constant_time_compare(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def generate_opaque_token() -> str:
    return secrets.token_urlsafe(32)


def generate_numeric_code(length: int = 6) -> str:
    return "".join(secrets.choice(string.digits) for _ in range(length))


def generate_recovery_codes(count: int = 10) -> list[str]:
    codes: list[str] = []
    for _ in range(count):
        left = "".join(secrets.choice(RECOVERY_CODE_CHARS) for _ in range(4))
        right = "".join(secrets.choice(RECOVERY_CODE_CHARS) for _ in range(4))
        codes.append(f"{left}-{right}")
    return codes


def validate_password_strength(password: str, min_score: int = 2) -> None:
    if len(password) < 8 or len(password) > 64:
        raise ValidationAppError(
            "Password must be between 8 and 64 characters.", "auth.weak_password"
        )
    result = zxcvbn.zxcvbn(password)
    if result["score"] < min_score:
        raise ValidationAppError("Choose a stronger password.", "auth.weak_password")


def get_fernet(settings: Settings | None = None) -> Fernet:
    settings = settings or get_settings()
    if not settings.field_encryption_key:
        raise RuntimeError("FIELD_ENCRYPTION_KEY is not configured")
    return Fernet(settings.field_encryption_key.encode())


def encrypt_value(value: str, settings: Settings | None = None) -> str:
    return get_fernet(settings).encrypt(value.encode()).decode()


def decrypt_value(value: str, settings: Settings | None = None) -> str:
    try:
        return get_fernet(settings).decrypt(value.encode()).decode()
    except InvalidToken as exc:
        raise RuntimeError("Failed to decrypt value") from exc


def normalize_phone(raw: str, default_country: str = "+250") -> str:
    digits = re.sub(r"\D", "", raw)
    if raw.strip().startswith("+"):
        return f"+{digits}"
    if digits.startswith("250"):
        return f"+{digits}"
    return f"{default_country}{digits.lstrip('0')}"


def generate_totp_secret() -> str:
    return pyotp.random_base32()


def build_totp_provisioning_uri(email: str, secret: str) -> str:
    return f"otpauth://totp/SolAI:{quote(email)}?secret={secret}&issuer=SolAI"


def verify_totp_code(secret: str, code: str) -> bool:
    totp = pyotp.TOTP(secret)
    return totp.verify(code, valid_window=1)


def create_access_token(
    user_id: UUID,
    email: str,
    settings: Settings | None = None,
) -> tuple[str, datetime]:
    settings = settings or get_settings()
    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=settings.access_token_ttl_minutes)
    payload = {
        "sub": str(user_id),
        "email": email,
        "jti": str(uuid4()),
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "kid": settings.jwt_kid,
    }
    token = jwt.encode(
        payload,
        settings.jwt_private_key_pem_decoded,
        algorithm="EdDSA",
        headers={"kid": settings.jwt_kid},
    )
    return token, expires_at


def decode_access_token(token: str, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    keys: dict[str, str] = {settings.jwt_kid: settings.jwt_public_key_pem_decoded}
    if settings.jwt_previous_kid and settings.jwt_previous_public_key_pem_decoded:
        keys[settings.jwt_previous_kid] = settings.jwt_previous_public_key_pem_decoded

    token_kid = jwt.get_unverified_header(token).get("kid")
    public_key = keys.get(token_kid) if token_kid else None
    if not public_key:
        public_key = settings.jwt_public_key_pem_decoded
    if not public_key:
        raise jwt.InvalidTokenError("Invalid token")

    return jwt.decode(
        token,
        public_key,
        algorithms=["EdDSA"],
        options={"require": ["exp", "sub", "jti"]},
    )
