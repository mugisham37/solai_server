from __future__ import annotations

import pytest

from app.core.exceptions import ValidationAppError
from app.core.security import (
    generate_recovery_codes,
    hash_recovery_code,
    validate_password_strength,
    verify_recovery_code,
)


def test_validate_password_strength_rejects_weak_password() -> None:
    with pytest.raises(ValidationAppError):
        validate_password_strength("password")


def test_recovery_code_single_use_hashing() -> None:
    code = generate_recovery_codes(1)[0]
    code_hash = hash_recovery_code(code)
    assert verify_recovery_code(code_hash, code)
    assert not verify_recovery_code(code_hash, "AAAA-BBBB")
