from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.routes import audit, auth, email_verification, health, sessions, two_factor
from app.api.v1.routes.users import users_router

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(email_verification.router)
api_router.include_router(two_factor.router)
api_router.include_router(two_factor.challenge_router)
api_router.include_router(sessions.router)
api_router.include_router(users_router)
api_router.include_router(audit.router)
