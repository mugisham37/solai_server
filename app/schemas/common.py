from pydantic import BaseModel


class ErrorResponse(BaseModel):
    detail: str
    code: str
    retry_after: int | None = None


class MessageResponse(BaseModel):
    message: str
