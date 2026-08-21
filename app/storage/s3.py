from pathlib import Path
from typing import Protocol
from urllib.parse import quote
from uuid import uuid4

import boto3
from botocore.client import Config

from app.core.settings import Settings


class StorageClient(Protocol):
    def presign_upload(
        self,
        *,
        key: str,
        content_type: str,
        expires_in: int = 900,
    ) -> str: ...

    def public_url(self, key: str) -> str: ...


class S3StorageClient:
    """Thin S3-compatible client (MinIO locally, Cloudflare R2 in production)."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            aws_access_key_id=settings.s3_access_key_id,
            aws_secret_access_key=settings.s3_secret_access_key,
            region_name=settings.s3_region,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path" if settings.s3_force_path_style else "auto"},
            ),
        )
        self._bucket = settings.s3_bucket

    def ensure_bucket(self) -> None:
        try:
            self._client.head_bucket(Bucket=self._bucket)
        except Exception:
            self._client.create_bucket(Bucket=self._bucket)

    def presign_upload(
        self,
        *,
        key: str,
        content_type: str,
        expires_in: int = 900,
    ) -> str:
        return self._client.generate_presigned_url(
            "put_object",
            Params={
                "Bucket": self._bucket,
                "Key": key,
                "ContentType": content_type,
            },
            ExpiresIn=expires_in,
        )

    def public_url(self, key: str) -> str:
        base = self._settings.s3_public_base_url.rstrip("/")
        return f"{base}/{quote(key, safe='/')}"

    def upload_bytes(self, *, key: str, data: bytes, content_type: str) -> str:
        """Server-side write (e.g. an AI-generated image) — returns the public URL."""
        self._client.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
        )
        return self.public_url(key)

    def delete_prefix(self, prefix: str) -> int:
        """Deletes every object under `prefix` (e.g. an expired draft's
        `drafts/{draft_id}/` uploads). Paginated + batched since a draft
        can hold more than one photo. Returns the number of objects removed."""
        paginator = self._client.get_paginator("list_objects_v2")
        deleted = 0
        for page in paginator.paginate(Bucket=self._bucket, Prefix=prefix):
            keys = [{"Key": obj["Key"]} for obj in page.get("Contents", [])]
            if not keys:
                continue
            self._client.delete_objects(Bucket=self._bucket, Delete={"Objects": keys})
            deleted += len(keys)
        return deleted


def draft_object_key(draft_id: str, file_name: str) -> str:
    suffix = Path(file_name).suffix.lower() or ".bin"
    return f"drafts/{draft_id}/{uuid4().hex}{suffix}"


def generated_scene_object_key(scene_style: str, *, suffix: str = ".png") -> str:
    return f"generated/{scene_style}/{uuid4().hex}{suffix}"


def guess_content_type(file_name: str, explicit: str | None = None) -> str:
    if explicit:
        return explicit
    ext = Path(file_name).suffix.lower()
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".heic": "image/heic",
        ".heif": "image/heif",
    }.get(ext, "application/octet-stream")
