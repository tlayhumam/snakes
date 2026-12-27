from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import UUID

from fastapi import Cookie, Depends, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import Integer, case, cast, func, literal_column, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from .admin_activity import router as admin_activity_router
from .admin_reporting import router as admin_reporting_router
from .admin_access import is_admin_host, is_admin_path, request_origin, require_admin_host
from .config import configured_bot_fill, configured_min_round_players, get_settings
from .database import SessionLocal, get_db
from .domain import MICROS_PER_CENT, display_money
from .economy import (
    ARENA_POWER_PRICES_MICROS, ROULETTE_REWARDS, STORE_ITEMS, add_ledger, create_withdrawal, demo_deposit,
    locked_wallet, make_referral_code, purchase_store_item, spin_roulette,
)
from .game import hub
from .models import (
    AppSetting, AuditEvent, Deposit, LedgerEntry, Participant, ReferralReward,
    Round, RouletteReward, Session, SnakeProfile, Tier, User, VsChallenge,
    VsChallengeEntry, Wallet, Withdrawal,
)
from .payment_routes import check_demo_deposit, hosted_balance_payload, router as payment_router
from .payout_routes import router as payout_router
from . import payouts
from .coinpayments_payouts import format_coin_amount
from .schemas import (
    AdminConfigInput, DepositInput, LoginInput, MatchmakingConfigInput, RegisterInput, SettingsInput,
    ShopPurchaseInput, SnakeInput, VsChallengeInput, VsChallengeJoinInput,
    WithdrawalDecision, WithdrawalInput,
)
from .security import (
    COOKIE_NAME, admin_cookie_name, admin_user, clear_session, create_session, current_user,
    hash_password, verify_password, websocket_user,
)
from .round_recovery import recover_interrupted_rounds
from .transactions import run_transaction
from .turnstile import verify_signup_token
from .voice import manager as voice_manager, router as voice_router

settings = get_settings()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await recover_interrupted_rounds()
    await payouts.recover_submitting()
    stop = asyncio.Event()
    task = asyncio.create_task(payouts.worker(stop))
    voice_manager.start()
    try:
        yield
    finally:
        stop.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await voice_manager.shutdown()


app = FastAPI(title="Snakes API", version="0.1.0", docs_url="/api/docs", lifespan=lifespan)
app.include_router(payment_router)
app.include_router(payout_router)
app.include_router(admin_activity_router)
app.include_router(admin_reporting_router)
app.include_router(voice_router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin], allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"], allow_headers=["Content-Type", "X-CSRF-Token"],
)
auth_attempts: dict[str, deque[float]] = defaultdict(deque)


@app.middleware("http")
async def browser_security(request: Request, call_next):
    admin_request = is_admin_path(request.url.path)
    if settings.admin_origin:
        on_admin_host = is_admin_host(request)
        if (admin_request and not on_admin_host) or (on_admin_host and request.url.path.startswith("/api/") and not admin_request):
            return JSONResponse({"detail": "not found"}, status_code=404, headers={"Cache-Control": "no-store"})
        if on_admin_host and request.headers.get("origin") not in {None, settings.admin_origin}:
            return JSONResponse({"detail": "origin not allowed"}, status_code=403, headers={"Cache-Control": "no-store"})
    signed_callbacks = {"/api/deposits/coinpayments/ipn", "/api/deposits/coinpayments/webhook", payouts.IPN_PATH, "/api/voice/webhook"}
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.url.path not in signed_callbacks:
        origin = request.headers.get("origin")
        if origin and origin != request_origin(request):
            return JSONResponse({"detail": "origin not allowed"}, status_code=403)
    if request.url.path in {"/api/auth/register", "/api/auth/login", "/api/admin-auth/login"}:
        key = (request.client.host if request.client else "unknown") + (":admin" if admin_request else ":game")
        now = time.monotonic(); bucket = auth_attempts[key]
        while bucket and now - bucket[0] > 60: bucket.popleft()
        if len(bucket) >= 10: return JSONResponse({"detail": "محاولات كثيرة، حاول بعد دقيقة"}, status_code=429)
        bucket.append(now)
    response = await call_next(request)
    if admin_request or request.url.path.startswith("/api/voice/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "mode": "live" if settings.live_payments_enabled else "demo", "worker_model": "single"}


@app.get("/api/status")
async def public_status(response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return {"mode": "live" if settings.live_payments_enabled else "demo"}


@app.exception_handler(RequestValidationError)
async def auth_validation_error(request: Request, error: RequestValidationError) -> Response:
    if request.url.path not in {"/api/auth/register", "/api/auth/login", "/api/admin-auth/login"}:
        return await request_validation_exception_handler(request, error)
    details = [{key: item[key] for key in ("loc", "msg", "type")} for item in error.errors()]
    return JSONResponse({"detail": details}, status_code=422, headers={"Cache-Control": "no-store"})


@app.get("/api/auth/signup-config")
async def signup_config(response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return {"turnstile_site_key": settings.turnstile_site_key}


@app.post("/api/auth/register", status_code=201)
async def register(payload: RegisterInput, response: Response, db: AsyncSession = Depends(get_db)) -> dict:
    await verify_signup_token(settings, payload.turnstile_token)
    identity_filter = User.email == payload.email if payload.email is not None else User.phone == payload.phone
    if (await db.execute(select(User.id).where(identity_filter))).scalar_one_or_none():
        raise HTTPException(409, "بيانات التسجيل مستخدمة بالفعل")
    referrer = None
    if payload.referral_code:
        referrer = (await db.execute(select(User).where(User.referral_code == payload.referral_code.upper()))).scalar_one_or_none()
        if not referrer:
            raise HTTPException(404, "رمز الإحالة غير صحيح")
    display_name = payload.display_name or (payload.email or "").split("@", 1)[0][:60]
    user = User(
        email=payload.email,
        phone=payload.phone,
        password_hash=hash_password(payload.password),
        display_name=display_name,
        referral_code=make_referral_code(),
        referred_by_id=referrer.id if referrer else None,
    )
    bonus = {"tickets_1": 50, "spins": 3, "speed_boosts": 3, "balance_micros": 0}
    try:
        db.add(user)
        await db.flush()
        db.add_all([Wallet(user_id=user.id, **bonus), SnakeProfile(user_id=user.id)])
        if referrer:
            wallet = await locked_wallet(db, referrer.id)
            wallet.tickets_1 += 3
            wallet.spins += 3
            db.add(ReferralReward(
                referrer_id=referrer.id, referred_id=user.id, kind="registration", milestone_key=f"registration:{user.id}"
            ))
        await create_session(db, user.id, response)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "تعذر إنشاء الحساب ببيانات التسجيل هذه") from None
    return {**identity_payload(user), "bonus": bonus}


@app.post("/api/auth/login")
async def login(payload: LoginInput, response: Response, db: AsyncSession = Depends(get_db)) -> dict:
    identity_filter = User.email == payload.email if payload.email is not None else User.phone == payload.phone
    user = (await db.execute(select(User).where(identity_filter))).scalar_one_or_none()
    if not user or not verify_password(user.password_hash, payload.password):
        raise HTTPException(401, "بيانات الدخول غير صحيحة")
    await create_session(db, user.id, response)
    await db.commit()
    return identity_payload(user)


@app.post("/api/auth/logout", status_code=204)
async def logout(token: str | None = Cookie(default=None, alias=COOKIE_NAME), db: AsyncSession = Depends(get_db)) -> Response:
    response = Response(status_code=204)
    await clear_session(db, response, token)
    await db.commit()
    return response


@app.get("/api/me")
async def me(response: Response, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict:
    response.headers["Cache-Control"] = "no-store"
    wallet = await db.get(Wallet, user.id)
    return user_payload(user, wallet)


@app.post("/api/admin-auth/login")
async def admin_login(payload: LoginInput, request: Request, response: Response, db: AsyncSession = Depends(get_db)) -> dict:
    require_admin_host(request)
    identity_filter = User.email == payload.email if payload.email is not None else User.phone == payload.phone
    user = await db.scalar(select(User).where(identity_filter))
    if not user or not verify_password(user.password_hash, payload.password) or user.role != "admin":
        raise HTTPException(401, "بيانات حساب الإدارة غير صحيحة")
    await create_session(db, user.id, response, admin=True)
    await db.commit()
    return identity_payload(user)


@app.get("/api/admin-auth/me")
async def admin_me(user: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict:
    return user_payload(user, await db.get(Wallet, user.id))


@app.post("/api/admin-auth/logout", status_code=204)
async def admin_logout(request: Request, db: AsyncSession = Depends(get_db)) -> Response:
    require_admin_host(request)
    response = Response(status_code=204)
    await clear_session(db, response, request.cookies.get(admin_cookie_name()), admin=True)
    await db.commit()
    return response


def identity_payload(user: User) -> dict:
    return {
        "id": user.id,
        "snk_id": user.snk_id,
        "email": user.email,
        "phone": user.phone,
        "display_name": user.display_name,
        "role": user.role,
        "has_funded": user.has_funded,
        "referral_code": user.referral_code,
        "mode": "live" if settings.live_payments_enabled else "demo",
    }


def user_payload(user: User, wallet: Wallet) -> dict:
    return {**identity_payload(user), "wallet": wallet_payload(wallet)}


def wallet_payload(wallet: Wallet) -> dict:
    bonus = wallet.bonus_balance_micros
    return {
        "balance_micros": wallet.balance_micros,
        "balance": display_money(wallet.balance_micros),
        "withdrawable_balance_micros": wallet.balance_micros,
        "bonus_balance_micros": bonus,
        "bonus_balance": display_money(bonus),
        "playable_balance_micros": wallet.balance_micros + bonus,
        **hosted_balance_payload(wallet),
        "locked_micros": wallet.locked_micros,
        "tickets": {"1": wallet.tickets_1, "10": wallet.tickets_10, "100": wallet.tickets_100},
        "spins": wallet.spins,
        "store_vouchers": wallet.store_vouchers,
        "permanent_score_micros": wallet.permanent_score_micros,
        "permanent_score": display_money(wallet.permanent_score_micros),
        "snk_coin_micros": wallet.snk_coin_micros,
        "snk_coin_balance": display_money(wallet.snk_coin_micros),
        "inventory": {
            "magnets": wallet.magnets,
            "speed_boosts": wallet.speed_boosts,
            "cameras": wallet.cameras,
            "premium_spins": wallet.premium_spins,
        },
    }


@app.get("/api/lobby")
async def lobby(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict:
    wallet = await db.get(Wallet, user.id)
    tier_rows = (await db.execute(select(Tier).order_by(Tier.cents))).scalars().all()
    core = await db.get(AppSetting, "core")
    return {
        "wallet": wallet_payload(wallet),
        "tiers": [{"cents": t.cents, "label": t.label_ar, "enabled": t.enabled, "eligible": t.cents == 1 or user.has_funded} for t in tier_rows],
        "round_capacity": settings.round_capacity,
        "min_round_players": min(settings.round_capacity, configured_min_round_players(core.value if core else None)),
        "bot_fill_enabled": configured_bot_fill(core.value if core else None),
        "bot_fill_tier_cents": 1,
        "bot_matchmaking_seconds": 15,
        "mode": "live" if settings.live_payments_enabled else "demo",
        "demo_notice": None if settings.live_payments_enabled else "رصيد تجريبي — بلا قيمة نقدية",
    }


@app.get("/api/wallet")
async def wallet_history(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict:
    wallet = await db.get(Wallet, user.id)
    entries = (await db.execute(select(LedgerEntry).where(
        LedgerEntry.user_id == user.id, LedgerEntry.amount_micros != 0,
    ).order_by(LedgerEntry.created_at.desc()).limit(50))).scalars().all()
    return {"wallet": wallet_payload(wallet), "entries": [{
        "id": row.id, "kind": row.kind, "amount_micros": row.amount_micros,
        "bonus_amount_micros": row.bonus_amount_micros,
        "cash_amount_micros": row.amount_micros - row.bonus_amount_micros,
        "balance_type": "cash" if row.bonus_amount_micros == 0 else (
            "bonus" if row.bonus_amount_micros == row.amount_micros else "mixed"
        ),
        "amount": display_money(row.amount_micros), "created_at": row.created_at,
    } for row in entries]}


@app.get("/api/leaderboard")
async def leaderboard(_: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict:
    totals = (
        select(
            Participant.user_id,
            func.sum(Participant.earnings_micros).label("earnings"),
            func.sum(Participant.bonus_earnings_micros).label("bonus_earnings"),
            func.sum(Participant.kills).label("kills"),
            func.sum(case((
                Participant.state.in_(["survived", "cashed_out"]), Participant.round_score_micros,
            ), else_=0)).label("score"),
        )
        .join(Round, Round.id == Participant.round_id)
        .where(Round.state == "complete", Participant.user_id.is_not(None))
        .group_by(Participant.user_id)
        .subquery()
    )
    rows = (await db.execute(
        select(User.snk_id, User.display_name, totals.c.kills, totals.c.earnings,
               totals.c.bonus_earnings, totals.c.score, SnakeProfile)
        .join(totals, totals.c.user_id == User.id)
        .outerjoin(SnakeProfile, SnakeProfile.user_id == User.id)
        .order_by((totals.c.earnings - totals.c.bonus_earnings).desc(), totals.c.kills.desc(), User.id)
        .limit(5)
    )).all()
    return {"rows": [
        {
            "rank": rank, "snk_id": snk_id, "display_name": name, "kills": int(kill_count),
            "earnings_micros": int(total), "round_score_micros": int(banked_score), "snake": snake_payload(profile),
            "bonus_earnings_micros": int(bonus_total), "withdrawable_earnings_micros": int(total - bonus_total),
        }
        for rank, (snk_id, name, kill_count, total, bonus_total, banked_score, profile) in enumerate(rows, start=1)
    ]}


@app.post("/api/deposits/demo", status_code=201)
async def deposit(payload: DepositInput, user: User = Depends(current_user)) -> dict:
    if settings.live_payments_enabled:
        raise HTTPException(503, "الإيداعات التجريبية غير متاحة في هذا الوضع")
    async def work(db: AsyncSession):
        await check_demo_deposit(db, payload.amount_cents, payload.method)
        fresh = await db.get(User, user.id)
        return await demo_deposit(db, fresh, payload.amount_cents, payload.method)
    row = await run_transaction(work)
    return {"id": row.id, "status": row.status, "amount": display_money(row.amount_micros), "has_funded": True}


@app.post("/api/withdrawals", status_code=201)
async def withdraw(payload: WithdrawalInput, user: User = Depends(current_user)) -> dict:
    async def work(db: AsyncSession):
        fresh = await db.get(User, user.id)
        return await create_withdrawal(
            db, fresh, payload.amount_cents, payload.method,
            destination=payload.destination,
            request_key=str(payload.idempotency_key) if payload.idempotency_key else None,
            quote_id=str(payload.quote_id) if payload.quote_id else None,
        )
    row = await run_transaction(work)
    return {
        "id": row.id, "status": row.status, "amount": display_money(row.amount_micros),
        "mode": row.mode, "fee_micros": row.fee_micros,
        "payout_micros": row.amount_micros - row.fee_micros,
        "automation": row.automation,
    }


@app.get("/api/withdrawals")
async def withdrawal_history(
    response: Response, user: User = Depends(current_user), db: AsyncSession = Depends(get_db),
) -> dict:
    response.headers["Cache-Control"] = "no-store"
    rows = (await db.scalars(
        select(Withdrawal).where(Withdrawal.user_id == user.id)
        .order_by(Withdrawal.created_at.desc(), Withdrawal.id.desc()).limit(50)
    )).all()
    return {"withdrawals": [{
        "id": row.id, "amount_micros": row.amount_micros, "status": row.status,
        "fee_micros": row.fee_micros, "payout_micros": row.amount_micros - row.fee_micros,
        "mode": row.mode, "method": row.method, "destination": row.destination,
        "payout_reference": row.payout_reference, "created_at": row.created_at,
        "automation": row.automation, "provider_withdrawal_id": row.provider_withdrawal_id,
        "provider_error": row.provider_error, "payout_currency": row.payout_currency,
        "payout_address": row.payout_address, "payout_tag": row.payout_tag,
        "payout_amount": format_coin_amount(row.payout_amount_units) if row.payout_amount_units is not None else None,
    } for row in rows]}


@app.get("/api/roulette")
async def roulette_catalog(response: Response, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict:
    response.headers["Cache-Control"] = "no-store"
    wallet = await db.get(Wallet, user.id)
    return {
        "rewards": [{"reward_type": kind, "reward_value": value} for kind, value, _ in ROULETTE_REWARDS],
        "spins_remaining": wallet.spins,
    }


@app.post("/api/roulette/spin")
async def roulette(user: User = Depends(current_user)) -> dict:
    async def work(db: AsyncSession):
        fresh = await db.get(User, user.id)
        row = await spin_roulette(db, fresh)
        wallet = await db.get(Wallet, user.id)
        return row, wallet_payload(wallet)
    row, wallet = await run_transaction(work)
    return {
        "id": row.id, "reward_type": row.reward_type, "reward_value": row.reward_value,
        "spins_remaining": wallet["spins"], "wallet": wallet,
    }


@app.get("/api/store")
async def store(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict:
    wallet = await db.get(Wallet, user.id)
    items = [
        {"code": code, "price_micros": item["price_micros"], "price": display_money(int(item["price_micros"])), "units": item["units"]}
        for code, item in STORE_ITEMS.items() if code == "premium_spin"
    ]
    return {"items": items, "wallet": wallet_payload(wallet)}


@app.post("/api/store/purchase", status_code=201)
async def store_purchase(payload: ShopPurchaseInput, user: User = Depends(current_user)) -> dict:
    async def work(db: AsyncSession):
        fresh = await db.get(User, user.id)
        purchase = await purchase_store_item(db, fresh, payload.item_code, payload.quantity)
        wallet = await db.get(Wallet, user.id)
        return purchase, wallet
    purchase, wallet = await run_transaction(work)
    return {"id": purchase.id, "item_code": purchase.item_code, "quantity": purchase.quantity, "wallet": wallet_payload(wallet)}


def require_vs_challenges() -> None:
    if not settings.vs_challenges_enabled:
        raise HTTPException(409, "تحديات المشاهير قادمة قريبًا")


@app.get("/api/vs/challenges")
async def vs_challenges(db: AsyncSession = Depends(get_db)) -> dict:
    if not settings.vs_challenges_enabled:
        return {"status": "coming_soon", "challenges": []}
    rows = (await db.execute(select(VsChallenge).where(VsChallenge.status.in_(["open", "running"])).order_by(VsChallenge.created_at.desc()).limit(20))).scalars().all()
    return {"challenges": [{"id": row.id, "title": row.title, "creator_platform_id": row.creator_platform_id, "reward_micros": row.reward_micros, "reward": display_money(row.reward_micros), "status": row.status, "participants_count": row.participants_count, "capacity": 30, "invite_enabled": row.invite_enabled} for row in rows]}


@app.post("/api/vs/challenges", status_code=201)
async def create_vs_challenge(payload: VsChallengeInput, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict:
    require_vs_challenges()
    row = VsChallenge(creator_user_id=user.id, creator_platform_id=payload.creator_platform_id, title=payload.title, reward_micros=payload.reward_cents * MICROS_PER_CENT, invite_enabled=payload.invite_enabled)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return {"id": row.id, "status": row.status, "capacity": 30, "reward": display_money(row.reward_micros)}


@app.post("/api/vs/challenges/{challenge_id}/join", status_code=201)
async def join_vs_challenge(challenge_id: str, payload: VsChallengeJoinInput, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict:
    require_vs_challenges()
    challenge = (await db.execute(select(VsChallenge).where(VsChallenge.id == challenge_id).with_for_update())).scalar_one_or_none()
    if not challenge or challenge.status != "open":
        raise HTTPException(404, "التحدي غير متاح")
    if challenge.participants_count >= 30:
        raise HTTPException(409, "اكتمل عدد اللاعبين")
    entry = VsChallengeEntry(challenge_id=challenge.id, user_id=user.id, platform_id=payload.platform_id)
    db.add(entry)
    challenge.participants_count += 1
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "انضممت إلى هذا التحدي مسبقاً") from None
    return {"id": entry.id, "challenge_id": challenge.id, "position": challenge.participants_count, "capacity": 30}


@app.get("/api/referrals")
async def referrals(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict:
    referred = (await db.execute(select(User).where(User.referred_by_id == user.id))).scalars().all()
    commission = (await db.execute(select(func.coalesce(func.sum(ReferralReward.amount_micros), 0)).where(ReferralReward.referrer_id == user.id, ReferralReward.kind == "commission"))).scalar_one()
    return {"code": user.referral_code, "total": len(referred), "active": sum(1 for item in referred if item.referral_activated_at),
            "commission_micros": commission, "commission": display_money(commission),
            "bonus_commission_micros": commission, "withdrawable_commission_micros": 0}


def snake_payload(profile: SnakeProfile | None, *, include_design: bool = False) -> dict:
    snake = SnakeInput() if profile is None else SnakeInput(
        primary=profile.primary_color,
        secondary=profile.secondary_color,
        pattern=profile.pattern,
        design=profile.design if include_design else None,
    )
    return snake.model_dump(exclude_none=True)


def round_time_seconds(db: AsyncSession):
    if db.get_bind().dialect.name == "sqlite":
        started = cast(func.strftime("%s", Round.started_at), Integer)
        ended = cast(func.strftime("%s", Round.ended_at), Integer)
        return ended - started
    return func.timestampdiff(literal_column("SECOND"), Round.started_at, Round.ended_at)


@app.get("/api/profile")
async def read_profile(response: Response, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict:
    response.headers["Cache-Control"] = "no-store"
    wallet = await db.get(Wallet, user.id)
    profile = await db.get(SnakeProfile, user.id)
    own_rounds = select().select_from(Participant).join(Round, Round.id == Participant.round_id).where(
        Participant.user_id == user.id, Round.started_at.is_not(None),
    )
    completed = Round.state == "complete"
    round_stats = await db.execute(own_rounds.with_only_columns(
        func.count(Participant.id),
        func.coalesce(func.sum(Participant.kills), 0),
        func.coalesce(func.sum(Participant.earnings_micros), 0),
        func.coalesce(func.sum(Participant.bonus_earnings_micros), 0),
        func.count(case((completed, Participant.id))),
        func.count(case((completed & (Participant.state == "survived"), Participant.id))),
        func.count(case((completed & (Participant.state == "cashed_out"), Participant.id))),
        func.coalesce(func.sum(case((completed, round_time_seconds(db)), else_=0)), 0),
    ))
    rounds_played, kills, earnings_micros, bonus_earnings_micros, completed_rounds, survived_rounds, cashed_out_rounds, elapsed = round_stats.one()
    recent_rounds = (await db.execute(
        own_rounds.with_only_columns(
            Round.id, Round.tier_cents, Round.started_at, Round.ended_at,
            Participant.state, Participant.kills, Participant.round_score_micros, Participant.earnings_micros,
            Participant.bonus_round_score_micros, Participant.bonus_earnings_micros,
        )
        .where(
            Round.state.in_(["complete", "voided"]), Round.ended_at.is_not(None),
            Participant.state.in_(["survived", "eliminated", "cashed_out", "timed_out", "voided"]),
        )
        .order_by(Round.ended_at.desc(), Round.id)
        .limit(20)
    )).all()
    preferences = SettingsInput() if profile is None else SettingsInput.model_validate(profile, from_attributes=True)
    return {
        **user_payload(user, wallet),
        "snake": snake_payload(profile, include_design=True),
        "settings": preferences.model_dump(),
        "stats": {
            "rounds_played": rounds_played,
            "kills": int(kills),
            "earnings_micros": int(earnings_micros),
            "bonus_earnings_micros": int(bonus_earnings_micros),
            "withdrawable_earnings_micros": int(earnings_micros - bonus_earnings_micros),
            "earnings": display_money(int(earnings_micros)),
            "completed_rounds": completed_rounds,
            "survived_rounds": survived_rounds,
            "cashed_out_rounds": cashed_out_rounds,
            "round_time_seconds": max(0, int(elapsed)),
        },
        "recent_rounds": [
            {
                "id": rid, "tier_cents": tier, "started_at": started_at.replace(tzinfo=timezone.utc),
                "ended_at": ended_at.replace(tzinfo=timezone.utc), "outcome": outcome, "kills": kills,
                "round_score_micros": score, "earnings_micros": earnings,
                "bonus_round_score_micros": bonus_score, "bonus_earnings_micros": bonus_earnings,
            }
            for rid, tier, started_at, ended_at, outcome, kills, score, earnings, bonus_score, bonus_earnings in recent_rounds
        ],
    }


@app.patch("/api/profile/snake")
async def save_snake(payload: SnakeInput, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict:
    profile = await db.get(SnakeProfile, user.id) or SnakeProfile(user_id=user.id)
    profile.primary_color = payload.primary
    profile.secondary_color = payload.secondary
    profile.pattern = payload.pattern
    if "design" in payload.model_fields_set:
        profile.design = payload.design.model_dump() if payload.design is not None else None
    db.add(profile)
    await db.commit()
    return {"saved": True, **snake_payload(profile, include_design=True)}


@app.patch("/api/settings")
async def save_settings(payload: SettingsInput, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict:
    profile = await db.get(SnakeProfile, user.id) or SnakeProfile(user_id=user.id)
    for key, value in payload.model_dump().items(): setattr(profile, key, value)
    db.add(profile); await db.commit(); return {"saved": True}


@app.get("/api/admin/metrics")
async def admin_metrics(_: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict:
    rounds_by_tier = (await db.execute(select(Round.tier_cents, func.count(Round.id)).group_by(Round.tier_cents))).all()
    platform = (await db.execute(select(func.coalesce(func.sum(LedgerEntry.amount_micros - LedgerEntry.bonus_amount_micros), 0)).where(LedgerEntry.user_id.is_(None)))).scalar_one()
    payouts = (await db.execute(
        select(func.coalesce(func.sum(LedgerEntry.amount_micros - LedgerEntry.bonus_amount_micros), 0))
        .where(LedgerEntry.kind.in_(["kill_reward", "bot_kill_reward", "round_cashout", "round_winner_payout"]))
    )).scalar_one()
    active = (await db.execute(select(func.count(Round.id)).where(Round.state == "running"))).scalar_one()
    return {"active_rounds": active, "rounds_by_tier": {str(tier): count for tier, count in rounds_by_tier}, "platform_micros": platform, "platform": display_money(platform), "player_payouts_micros": payouts, "player_payouts": display_money(payouts)}


async def update_core_config(db: AsyncSession, admin: User, changes: dict) -> dict:
    row = await db.get(AppSetting, "core", with_for_update=True) or AppSetting(key="core", value={})
    row.value = {**(row.value if isinstance(row.value, dict) else {}), **changes}
    db.add(row)
    db.add(AuditEvent(
        actor_user_id=admin.id, action="config.update", target_type="settings", target_id="core", details=changes,
    ))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "تغيّرت الإعدادات، أعد المحاولة") from None
    return row.value


@app.put("/api/admin/config")
async def admin_config(payload: AdminConfigInput, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict:
    values = await update_core_config(db, admin, payload.model_dump(exclude_none=True))
    return {"saved": True, **values}


@app.get("/api/admin/config/matchmaking")
async def read_matchmaking_config(_: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict:
    row = await db.get(AppSetting, "core")
    values = row.value if row else None
    return {"min_round_players": configured_min_round_players(values), "bot_fill_enabled": configured_bot_fill(values)}


@app.patch("/api/admin/config/matchmaking")
async def update_matchmaking_config(
    payload: MatchmakingConfigInput, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db),
) -> dict:
    values = await update_core_config(db, admin, payload.model_dump(exclude_none=True))
    return {"min_round_players": configured_min_round_players(values), "bot_fill_enabled": configured_bot_fill(values)}


@app.patch("/api/admin/withdrawals/{withdrawal_id}")
async def decide_withdrawal(withdrawal_id: str, payload: WithdrawalDecision, admin: User = Depends(admin_user)) -> dict:
    async def work(db: AsyncSession) -> dict:
        row = await db.get(Withdrawal, withdrawal_id, with_for_update=True)
        if not row:
            raise HTTPException(404, "الطلب غير موجود")
        if row.automation:
            raise HTTPException(409, "تُحدّث حالة هذا السحب تلقائياً من CoinPayments")
        reference = payload.payout_reference if payload.decision == "approved" else None
        if row.mode == "live" and payload.decision == "approved" and not reference:
            raise HTTPException(422, "أكمل التحويل اليدوي وأدخل مرجع الدفع لاعتماد السحب")
        if row.status != "pending":
            if row.status == payload.decision and row.payout_reference == reference:
                return {"id": row.id, "status": row.status}
            raise HTTPException(409, "تمت معالجة الطلب")
        wallet = await locked_wallet(db, row.user_id)
        if wallet.locked_micros < row.amount_micros:
            raise HTTPException(409, "تعذّرت مطابقة الرصيد المحجوز")
        wallet.locked_micros -= row.amount_micros
        if payload.decision == "rejected":
            wallet.balance_micros += row.amount_micros
            add_ledger(
                db, user_id=row.user_id, kind="withdrawal_refund", amount_micros=row.amount_micros,
                key=f"withdrawal-refund:{row.id}", mode=row.mode,
                details={"withdrawal_id": row.id, "reason": "admin_rejected"},
            )
        elif row.fee_micros:
            add_ledger(
                db, user_id=None, kind="withdrawal_fee", amount_micros=row.fee_micros,
                key=f"withdrawal-fee:{row.id}", mode=row.mode,
                details={"withdrawal_id": row.id},
            )
        row.status = payload.decision
        row.payout_reference = reference
        db.add(AuditEvent(
            actor_user_id=admin.id, action=f"withdrawal.{payload.decision}",
            target_type="withdrawal", target_id=row.id,
            details={"amount_micros": row.amount_micros, "mode": row.mode, "payout_reference": reference},
        ))
        return {"id": row.id, "status": row.status}
    return await run_transaction(work)


def arena_request_id(value: object) -> str | None:
    if not isinstance(value, str) or len(value) != 36:
        return None
    try:
        return str(UUID(value))
    except ValueError:
        return None


@app.websocket("/ws/game/{tier_cents}")
async def game_socket(websocket: WebSocket, tier_cents: int) -> None:
    origin = websocket.headers.get("origin")
    if origin and origin != settings.frontend_origin:
        await websocket.close(code=4403)
        return
    await websocket.accept()
    if websocket.query_params.get("mode") == "live" and not settings.live_payments_enabled:
        await websocket.send_json({"type": "error", "code": "live_unavailable", "message": "الجولات النقدية غير متاحة"})
        await websocket.close(code=4403)
        return
    user = await websocket_user(websocket)
    if not user:
        await websocket.send_json({"type": "error", "code": "unauthorized", "message": "يجب تسجيل الدخول"})
        await websocket.close(code=4401)
        return

    participant = None
    room = None
    try:
        room, participant = await hub.join(websocket, user.id, tier_cents)
        while True:
            try:
                event = await websocket.receive_json()
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            event_type = event.get("type")
            if event_type == "input":
                angle, sequence = event.get("angle"), event.get("sequence")
                if isinstance(angle, (int, float)) and type(sequence) is int and 0 < sequence <= 2**53 - 1:
                    try:
                        room.input(participant.id, float(angle), sequence)
                    except OverflowError:
                        pass
            elif event_type == "queue.cancel":
                if await room.cancel(participant.id):
                    await websocket.close()
                    return
                await websocket.send_json({
                    "type": "error", "code": "queue_closed", "message": "الجولة قيد البدء بالفعل",
                })
            elif event_type == "ping":
                await websocket.send_json({"type": "pong", "at": event.get("at")})
            elif event_type == "cashout.request":
                request_id = arena_request_id(event.get("request_id"))
                try:
                    if request_id is None:
                        raise HTTPException(422, "طلب سحب القيمة غير صالح")
                    await websocket.send_json(await room.request_cashout(participant.id, request_id))
                except HTTPException as exc:
                    await websocket.send_json({
                        "type": "error", "code": "cashout_unavailable", "request_id": request_id,
                        "message": exc.detail,
                    })
            elif event_type == "power.activate":
                code = event.get("code")
                request_id = arena_request_id(event.get("request_id"))
                held = event.get("held", False)
                if not isinstance(code, str) or code not in ARENA_POWER_PRICES_MICROS or request_id is None or type(held) is not bool:
                    await websocket.send_json({
                        "type": "error", "code": "power_unavailable", "request_id": request_id,
                        "message": "طلب الميزة غير صالح",
                    })
                    continue
                try:
                    consumed, balance_micros, bonus_balance_micros = await room.activate_power(participant.id, code, request_id, held=held)
                    await websocket.send_json({
                        "type": "power.activated", "code": code, "request_id": request_id, "consumed": consumed,
                        "price_micros": ARENA_POWER_PRICES_MICROS[code], "balance_micros": balance_micros,
                        "bonus_balance_micros": bonus_balance_micros,
                    })
                except HTTPException as exc:
                    await websocket.send_json({
                        "type": "error", "code": "power_unavailable", "power": code, "request_id": request_id,
                        "message": exc.detail,
                    })
                except SQLAlchemyError:
                    logger.exception("Could not purchase arena power for participant %s", participant.id)
                    await websocket.send_json({
                        "type": "error", "code": "power_unavailable", "power": code, "request_id": request_id,
                        "message": "تعذّر تأكيد شراء الميزة الآن",
                    })
            elif event_type == "power.release" and event.get("code") in ("speed", "camera"):
                room.release_power(participant.id, event["code"], arena_request_id(event.get("request_id")))
    except WebSocketDisconnect:
        pass
    except HTTPException as exc:
        await websocket.send_json({"type": "error", "code": "entry_rejected", "message": exc.detail})
        await websocket.close(code=4409)
    finally:
        if room and participant:
            await room.disconnect(participant.id)
