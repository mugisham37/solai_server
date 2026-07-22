from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from app.schemas.user import UserProfileResponse
from app.schemas.workspace import WorkspaceResponse


class SessionResponse(BaseModel):
    access_token: str
    access_token_expires_at: datetime
    user: UserProfileResponse
    workspace: WorkspaceResponse


class TwoFactorRequiredResponse(BaseModel):
    status: str = "mfa_required"
    challenge_token: str
    methods: list[str]


class ActiveSessionResponse(BaseModel):
    id: UUID
    device_label: str | None
    ip_address: str | None
    user_agent: str | None
    created_at: datetime
    last_used_at: datetime | None
    is_current: bool
