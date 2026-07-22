from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models.user import User
from app.models.workspace import TeamRole, Workspace, WorkspaceMembership


async def test_duplicate_workspace_membership_rejected(db_session: AsyncSession) -> None:
    workspace = Workspace(name="Constraint Test Workspace")
    user = User(
        email="constraint-test@example.com",
        full_name="Constraint Test",
        password_hash=hash_password("Correct-Horse-99!"),
    )
    db_session.add(workspace)
    db_session.add(user)
    await db_session.flush()
    user_id = user.id

    db_session.add(
        WorkspaceMembership(workspace_id=workspace.id, user_id=user_id, role=TeamRole.Owner)
    )
    await db_session.flush()

    db_session.add(
        WorkspaceMembership(workspace_id=workspace.id, user_id=user_id, role=TeamRole.Owner)
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()
