from fastapi import APIRouter, Request, Response
from pydantic import TypeAdapter

from app.api.deps import AppSettings, DbSession, DraftToken
from app.core.errors import UnauthorizedError
from app.core.security import hash_token
from app.core.settings import Settings
from app.models.draft import DraftRow
from app.otp.fallback import FallbackOtpProvider
from app.otp.providers.africas_talking import AfricasTalkingOtpProvider
from app.otp.providers.twilio import TwilioOtpProvider
from app.otp.service import OtpService
from app.payments.provider import get_payment_provider
from app.schemas.payout import (
    AccountOk,
    AccountResult,
    CheckPhoneResponse,
    CreateAccountParams,
    HolderInfo,
    NameEnquiryInput,
    SendOtpRequest,
    SendOtpResult,
    SignInOk,
    SignInRequest,
    SignInResult,
    VerifyOtpRequest,
    VerifyOtpResult,
)
from app.services.payout import PayoutService

router = APIRouter(prefix="/v1/payout", tags=["payout"])

_account_adapter: TypeAdapter[AccountResult] = TypeAdapter(AccountResult)
_send_adapter: TypeAdapter[SendOtpResult] = TypeAdapter(SendOtpResult)
_verify_adapter: TypeAdapter[VerifyOtpResult] = TypeAdapter(VerifyOtpResult)
_signin_adapter: TypeAdapter[SignInResult] = TypeAdapter(SignInResult)


def _set_shop_session_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(
        key="solai_shop_session",
        value=token,
        httponly=True,
        samesite="lax",
        path="/",
        max_age=60 * 60 * 24 * 30,
        secure=settings.is_production,
    )
    response.headers["X-Solai-Shop-Session"] = token


def _otp_service(request: Request, settings: AppSettings) -> OtpService:
    redis = request.app.state.redis
    use_dev = settings.app_env != "production"
    provider = None
    if settings.otp_provider_mode == "live":
        provider = FallbackOtpProvider(
            [
                ("africas-talking", AfricasTalkingOtpProvider(settings)),
                ("twilio", TwilioOtpProvider(settings)),
            ]
        )
    return OtpService(redis, provider, use_dev_code=use_dev)


def _payout_service(session: DbSession, request: Request, settings: AppSettings) -> PayoutService:
    return PayoutService(session, _otp_service(request, settings), get_payment_provider())


@router.get("/phone/{phone_e164}", response_model=CheckPhoneResponse)
async def check_phone(
    phone_e164: str,
    session: DbSession,
    request: Request,
    settings: AppSettings,
) -> CheckPhoneResponse:
    return await _payout_service(session, request, settings).check_phone_registered(phone_e164)


@router.post("/otp/send")
async def send_otp(
    body: SendOtpRequest,
    session: DbSession,
    request: Request,
    settings: AppSettings,
) -> SendOtpResult:
    ip = request.client.host if request.client else None
    result = await _payout_service(session, request, settings).send_otp(
        body.phoneE164, body.channel, ip=ip, purpose=body.purpose
    )
    return _send_adapter.validate_python(result.model_dump())


@router.post("/otp/verify")
async def verify_otp(
    body: VerifyOtpRequest,
    session: DbSession,
    request: Request,
    settings: AppSettings,
) -> VerifyOtpResult:
    result = await _payout_service(session, request, settings).verify_otp(
        body.phoneE164, body.code
    )
    return _verify_adapter.validate_python(result.model_dump())


@router.post("/name-enquiry", response_model=HolderInfo)
async def name_enquiry(
    body: NameEnquiryInput,
    session: DbSession,
    request: Request,
    settings: AppSettings,
) -> HolderInfo:
    return await _payout_service(session, request, settings).name_enquiry(body)


@router.post("/account")
async def create_account(
    body: CreateAccountParams,
    response: Response,
    session: DbSession,
    request: Request,
    settings: AppSettings,
    token: DraftToken,
) -> AccountResult:
    # Ensure the draft session owns the draft being migrated.
    draft = await session.get(DraftRow, body.draftId)
    if draft is None or draft.session_token_hash != hash_token(token):
        raise UnauthorizedError("Draft session does not own this draft")

    result = await _payout_service(session, request, settings).create_account(body)
    if isinstance(result, AccountOk) and result.sessionToken:
        _set_shop_session_cookie(response, settings, result.sessionToken)
    return _account_adapter.validate_python(result.model_dump(mode="json"))


@router.post("/session")
async def create_session(
    body: SignInRequest,
    response: Response,
    session: DbSession,
    request: Request,
    settings: AppSettings,
) -> SignInResult:
    result = await _payout_service(session, request, settings).sign_in(body.phoneE164, body.code)
    if isinstance(result, SignInOk):
        _set_shop_session_cookie(response, settings, result.sessionToken)
    return _signin_adapter.validate_python(result.model_dump(mode="json"))
