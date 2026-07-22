from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class AppError(Exception):
    detail: str
    code: str
    status_code: int = 400
    retry_after: int | None = None


class AuthenticationError(AppError):
    def __init__(
        self, detail: str = "Authentication required.", code: str = "auth.unauthenticated"
    ) -> None:
        super().__init__(detail=detail, code=code, status_code=401)


class AuthorizationError(AppError):
    def __init__(self, detail: str = "Forbidden.", code: str = "auth.forbidden") -> None:
        super().__init__(detail=detail, code=code, status_code=403)


class NotFoundError(AppError):
    def __init__(self, detail: str = "Not found.", code: str = "resource.not_found") -> None:
        super().__init__(detail=detail, code=code, status_code=404)


class ConflictError(AppError):
    def __init__(self, detail: str, code: str = "resource.conflict") -> None:
        super().__init__(detail=detail, code=code, status_code=409)


class RateLimitError(AppError):
    def __init__(self, detail: str, retry_after: int, code: str = "auth.rate_limited") -> None:
        super().__init__(detail=detail, code=code, status_code=429, retry_after=retry_after)


class ValidationAppError(AppError):
    def __init__(self, detail: str, code: str = "validation.failed") -> None:
        super().__init__(detail=detail, code=code, status_code=422)
