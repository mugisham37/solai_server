from datetime import datetime, timezone
from pathlib import Path

from app.core.errors import NotFoundError, UnauthorizedError, ValidationAppError
from app.core.security import hash_token, mint_session_token, new_id
from app.core.settings import Settings
from app.models.draft import DraftRow
from app.repositories.draft import DraftRepository
from app.schemas.draft import (
    ALLOWED_UPLOAD_CONTENT_TYPES,
    ALLOWED_UPLOAD_EXTENSIONS,
    Draft,
    UploadUrlResponse,
    draft_from_payload,
    draft_to_payload,
    empty_draft_skeleton,
)
from app.storage.s3 import S3StorageClient, draft_object_key, guess_content_type


class DraftService:
    def __init__(
        self,
        repo: DraftRepository,
        storage: S3StorageClient,
        settings: Settings,
    ) -> None:
        self._repo = repo
        self._storage = storage
        self._settings = settings

    async def create_draft(self, *, hint: str | None = None) -> tuple[str, str, Draft]:
        """Create anonymous draft. Returns (draft_id, raw_session_token, draft)."""
        draft_id = new_id()
        raw_token = mint_session_token()
        draft = empty_draft_skeleton(draft_id)
        row = DraftRow(
            id=draft_id,
            session_token_hash=hash_token(raw_token),
            shop_id=None,
            payload=draft.model_dump(mode="json"),
            hint=hint,
        )
        await self._repo.create(row)
        return draft_id, raw_token, draft

    async def get_draft(self, draft_id: str, *, session_token: str) -> Draft:
        row = await self._require_owned(draft_id, session_token)
        return draft_from_payload(row.payload)

    async def put_draft(self, draft_id: str, draft: Draft, *, session_token: str) -> None:
        row = await self._require_owned(draft_id, session_token)
        if draft.id != draft_id:
            raise ValidationAppError("ID mismatch", code="id_mismatch")
        if draft.images.original.locked is not True:
            raise ValidationAppError("Original must stay locked", code="original_unlocked")

        existing = draft_from_payload(row.payload)
        # Provenance: original image identity cannot be swapped by a buggy/malicious client.
        if draft.images.original.id != existing.images.original.id:
            raise ValidationAppError(
                "Original image cannot be replaced",
                code="original_replaced",
            )

        total_originals = draft.images.original_count
        if total_originals > self._settings.draft_max_images:
            raise ValidationAppError(
                f"At most {self._settings.draft_max_images} original images",
                code="too_many_images",
            )

        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        updated = draft.model_copy(update={"updatedAt": now, "createdAt": existing.createdAt})
        row.payload = draft_to_payload(updated, existing=row.payload)
        await self._repo.save(row)

    async def create_upload_url(
        self,
        draft_id: str,
        *,
        session_token: str,
        file_name: str | None,
        content_type: str | None,
        file_size: int | None,
    ) -> UploadUrlResponse:
        await self._require_owned(draft_id, session_token)
        # Image-count enforcement happens on PUT (draft payload). Presign only
        # validates type/size so Capture can upload then attach via autosave.

        name = file_name or "upload.jpg"
        ext = Path(name).suffix.lower()
        if ext and ext not in ALLOWED_UPLOAD_EXTENSIONS:
            raise ValidationAppError(
                "Unsupported file type",
                code="unsupported_type",
            )

        ctype = guess_content_type(name, content_type)
        if ctype not in ALLOWED_UPLOAD_CONTENT_TYPES and ext not in ALLOWED_UPLOAD_EXTENSIONS:
            raise ValidationAppError(
                "Unsupported content type",
                code="unsupported_type",
            )

        if file_size is not None and file_size > self._settings.draft_max_upload_bytes:
            raise ValidationAppError(
                "File too large",
                code="file_too_large",
            )

        key = draft_object_key(draft_id, name)
        upload_url = self._storage.presign_upload(key=key, content_type=ctype)
        public_url = self._storage.public_url(key)
        return UploadUrlResponse(uploadUrl=upload_url, publicUrl=public_url)

    async def _require_owned(self, draft_id: str, session_token: str) -> DraftRow:
        if not session_token:
            raise UnauthorizedError("Missing draft session")
        row = await self._repo.get_by_id_and_token_hash(draft_id, hash_token(session_token))
        if row is None:
            # Distinguish missing draft vs wrong token without leaking ownership.
            exists = await self._repo.get_by_id(draft_id)
            if exists is None:
                raise NotFoundError("Not found")
            raise UnauthorizedError("Draft session does not own this draft")
        return row
