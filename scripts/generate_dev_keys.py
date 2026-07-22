#!/usr/bin/env python3
"""Generate development JWT Ed25519 keys and Fernet encryption key."""

from __future__ import annotations

import base64

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519


def main() -> None:
    private_key = ed25519.Ed25519PrivateKey.generate()
    public_key = private_key.public_key()

    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
    public_pem = public_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode()
    fernet_key = Fernet.generate_key().decode()

    print(f"JWT_PRIVATE_KEY_PEM={_single_line_pem(private_pem)}")
    print(f"JWT_PUBLIC_KEY_PEM={_single_line_pem(public_pem)}")
    print("JWT_KID=solai-key-1")
    print(f"FIELD_ENCRYPTION_KEY={fernet_key}")


def _single_line_pem(pem: str) -> str:
    return base64.b64encode(pem.encode()).decode()


if __name__ == "__main__":
    main()
