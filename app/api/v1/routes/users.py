from app.api.v1.routes.sessions import router as sessions_router
from app.api.v1.routes.sessions import users_router

router = sessions_router

__all__ = ["router", "users_router"]
