from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import payouts
from .coinpayments import MAX_WEBHOOK_BYTES
from .coinpayments_legacy import authentic_ipn, legacy_merchant_for
from .coinpayments_payouts import PROVIDER_ID_PATTERN
from .config import get_settings
from .database import get_db
from .models import User, Withdrawal
from .schemas import WithdrawalQuoteInput
from .security import current_user

router = APIRouter()


@router.get("/api/withdrawals/options")
async def withdrawal_options(
    response: Response, _: User = Depends(current_user), db: AsyncSession = Depends(get_db),
) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return await payouts.payout_options(db)


@router.post("/api/withdrawals/quote", status_code=201)
async def quote_withdrawal(
    payload: WithdrawalQuoteInput, response: Response,
    user: User = Depends(current_user), db: AsyncSession = Depends(get_db),
) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return await payouts.make_quote(db, user, payload)


@router.post(payouts.IPN_PATH)
async def withdrawal_notification(request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    merchant = legacy_merchant_for(get_settings())
    if merchant is None:
        raise HTTPException(503, "provider unavailable")
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/x-www-form-urlencoded":
        raise HTTPException(415, "notification form required")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_WEBHOOK_BYTES:
            raise HTTPException(413, "notification too large")
        raw.extend(chunk)
    body = bytes(raw)
    if not authentic_ipn(merchant, request.headers.get("HMAC", ""), body):
        raise HTTPException(401, "invalid notification signature")
    try:
        pairs = parse_qsl(body.decode("utf8"), keep_blank_values=True, strict_parsing=True,
                          max_num_fields=50, encoding="utf8", errors="strict")
        data = dict(pairs)
    except (ValueError, UnicodeError):
        raise HTTPException(400, "invalid notification") from None
    if (
        len(data) != len(pairs) or data.get("ipn_mode") != "hmac"
        or data.get("merchant") != merchant.merchant_id or data.get("ipn_type") != "withdrawal"
        or data.get("ipn_version") != "1.0" or not PROVIDER_ID_PATTERN.fullmatch(data.get("id", ""))
    ):
        raise HTTPException(400, "invalid notification")
    identity = await db.scalar(select(Withdrawal.id).where(
        Withdrawal.provider_withdrawal_id == data["id"], Withdrawal.automation.is_(True),
    ))
    if identity:
        await payouts.sync_withdrawal(identity)
    return {"received": True}
