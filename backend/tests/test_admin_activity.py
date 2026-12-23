from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session as FixtureSession

from app.admin_activity import router
from app.database import Base, get_db
from app.models import Deposit, LedgerEntry, Participant, Round, Session, User, Wallet, Withdrawal
from app.security import COOKIE_NAME, hash_token


@pytest.fixture
def activity_app():
    app = FastAPI()
    app.include_router(router)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with FixtureSession(engine, expire_on_commit=False) as database:
        db = AsyncMock(spec=AsyncSession, wraps=database)

        async def test_database():
            return db

        app.dependency_overrides[get_db] = test_database
        now = datetime.now(timezone.utc)
        starts_at = now - timedelta(minutes=10)
        database.add_all([
            User(
                id="player", display_name="Match Player", email="player@example.com", snk_id="SNK-PLAYER",
                password_hash="keep-password-hash-private", referral_code="PLAYER", has_funded=True,
            ),
            User(id="ops", display_name="Operator", password_hash="hash", referral_code="OPS", role="admin"),
            User(
                id="referral", display_name="Second Player", password_hash="hash", referral_code="REF",
                referred_by_id="player", referral_activated_at=starts_at,
            ),
            Session(user_id="player", token_hash=hash_token("test-player-token"), expires_at=now + timedelta(hours=1)),
            Session(user_id="ops", token_hash=hash_token("test-admin-token"), expires_at=now + timedelta(hours=1)),
            Wallet(user_id="player", balance_micros=7_000_123, locked_micros=5_000_000,
                   bonus_balance_micros=250_003, hosted_deposit_micros=20_000_000),
            Deposit(
                id="demo-pay", user_id="player", method="agent", status="completed", mode="demo", amount_micros=10_000_000,
                created_at=starts_at,
            ),
            Deposit(
                id="live-pay", user_id="player", method="coinpayments", status="completed", mode="live", amount_micros=20_000_000,
                checkout_url="https://example.com/keep-checkout-token-private", provider_invoice_id="keep-invoice-reference-private",
                created_at=starts_at + timedelta(seconds=1),
            ),
            Deposit(
                id="live-pending", user_id="player", method="coinpayments", status="pending", mode="live", amount_micros=40_000_000,
                created_at=starts_at + timedelta(seconds=2),
            ),
            Withdrawal(id="pending-cash", user_id="player", method="agent", status="pending", amount_micros=5_000_000, created_at=starts_at + timedelta(seconds=3)),
            Withdrawal(id="completed-cash", user_id="player", method="agent", status="approved", amount_micros=6_000_000, fee_micros=12_345, created_at=starts_at + timedelta(seconds=4)),
            Withdrawal(id="rejected-cash", user_id="player", method="agent", status="rejected", amount_micros=9_000_000, created_at=starts_at + timedelta(seconds=5)),
            LedgerEntry(id="mirror-pay", user_id="player", kind="demo_deposit", idempotency_key="deposit:demo-pay", amount_micros=10_000_000, created_at=starts_at),
            LedgerEntry(id="mirror-hold", user_id="player", kind="withdrawal_hold", idempotency_key="withdrawal:pending-cash", amount_micros=-5_000_000, created_at=starts_at),
            LedgerEntry(id="orphan", user_id="player", kind="demo_deposit", idempotency_key="deposit:old-pay", amount_micros=1_000_000, created_at=starts_at),
            LedgerEntry(
                id="credit", user_id="player", kind="admin_wallet_adjustment", idempotency_key="credit-once",
                amount_micros=3_000_000, details={"reason": "Manual credit", "secret": "keep-unlisted-details-private"},
                created_at=starts_at + timedelta(seconds=6),
            ),
            LedgerEntry(
                id="debit", user_id="player", kind="admin_wallet_adjustment", idempotency_key="debit-once",
                amount_micros=-1_000_000, bonus_amount_micros=-250_000,
                details={"reason": "Manual debit"}, created_at=starts_at + timedelta(seconds=7),
            ),
            LedgerEntry(id="winner", user_id="player", kind="round_winner_payout", idempotency_key="winner-once",
                        amount_micros=567_890, bonus_amount_micros=67_890,
                        round_id="round-id", created_at=starts_at + timedelta(seconds=8)),
            LedgerEntry(id="game-fund", kind="round_fund", idempotency_key="fund-once", amount_micros=250_000, round_id="round-id", created_at=starts_at + timedelta(seconds=9)),
            Round(id="round-id", tier_cents=10, started_at=starts_at, state="complete"),
            Participant(round_id="round-id", user_id="player", display_name="Match Player", bounty_micros=50_000, platform_micros=50_000, state="survived", kills=2),
        ])
        database.commit()
        yield app
    engine.dispose()


@pytest.mark.parametrize("route", ["/api/admin/transactions", "/api/admin/users/player"])
async def test_admin_activity_requires_staff_session(activity_app, route):
    transport = httpx.ASGITransport(app=activity_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        assert (await client.get(route)).status_code == 401
        client.cookies.set(COOKIE_NAME, "test-player-token")
        denied = await client.get(route)
        assert denied.status_code == 403
        assert "player@example.com" not in denied.text


async def test_unified_activity_deduplicates_and_supports_filtered_pagination(activity_app):
    transport = httpx.ASGITransport(app=activity_app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver", cookies={COOKIE_NAME: "test-admin-token"},
    ) as client:
        path = "/api/admin/transactions"
        result = await client.get(path)
        assert result.status_code == 200
        assert result.headers["Cache-Control"] == "no-store"
        assert "keep-checkout-token-private" not in result.text
        assert "keep-invoice-reference-private" not in result.text
        assert "keep-unlisted-details-private" not in result.text
        assert "keep-password-hash-private" not in result.text
        page = result.json()
        assert page["total"] == 11
        by_id = {row["id"]: row for row in page["transactions"]}
        assert set(by_id) == {
            "demo-pay", "live-pay", "live-pending", "pending-cash", "completed-cash",
            "rejected-cash", "orphan", "credit", "debit", "winner", "game-fund",
        }
        assert by_id["credit"]["reason"] == "Manual credit"
        assert by_id["debit"]["balance_type"] == "mixed"
        assert by_id["debit"]["cash_amount_micros"] == -750_000
        assert by_id["debit"]["bonus_amount_micros"] == -250_000
        assert by_id["live-pay"]["balance_type"] == "cash"
        assert by_id["live-pay"]["cash_amount_micros"] == 20_000_000
        assert by_id["live-pay"]["bonus_amount_micros"] == 0
        assert by_id["completed-cash"]["amount_micros"] == -6_000_000
        assert by_id["completed-cash"]["cash_amount_micros"] == -6_000_000
        assert by_id["completed-cash"]["bonus_amount_micros"] == 0
        assert by_id["completed-cash"]["fee_micros"] == 12_345
        assert by_id["winner"]["round_id"] == "round-id"
        assert by_id["game-fund"]["user_id"] is None
        assert by_id["demo-pay"]["created_at"].endswith("Z") or by_id["demo-pay"]["created_at"].endswith("+00:00")
        assert (await client.get(path, params={"mode": "live", "status": "pending"})).json() == {
            "transactions": [by_id["live-pending"]], "total": 1,
        }
        assert (await client.get(path, params={"source": "withdrawal", "mode": "live"})).json() == {
            "transactions": [], "total": 0,
        }
        selected = (await client.get(path, params={"source": "withdrawal", "q": "SNK-PLAYER", "limit": 1, "offset": 1})).json()
        assert selected == {"transactions": [by_id["completed-cash"]], "total": 3}
        assert (await client.get(path, params={"q": "%"})).json()["total"] == 0
        assert (await client.get(path, params={"q": "player@example.com"})).json()["total"] == 10
        assert (await client.get(path, params={"user_id": "referral"})).json()["total"] == 0
        assert (await client.get(path, params={"limit": 101})).status_code == 422


async def test_admin_user_detail_reports_balances_and_lifetime_activity(activity_app):
    transport = httpx.ASGITransport(app=activity_app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver", cookies={COOKIE_NAME: "test-admin-token"},
    ) as client:
        response = await client.get("/api/admin/users/player")
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        assert "keep-" not in response.text
        detail = response.json()
        assert detail["user"]["snk_id"] == "SNK-PLAYER"
        assert detail["user"]["has_funded"] is True
        assert detail["wallet"]["balance_micros"] == 7_000_123
        assert detail["wallet"]["bonus_balance_micros"] == 250_003
        assert detail["wallet"]["locked_micros"] == 5_000_000
        assert detail["wallet"]["hosted_deposit_micros"] == 20_000_000
        assert detail["stats"] == {
            "demo_deposits_micros": 10_000_000,
            "hosted_deposits_micros": 20_000_000,
            "approved_withdrawals_micros": 6_000_000,
            "pending_withdrawals_micros": 5_000_000,
            "manual_credits_micros": 3_000_000,
            "manual_debits_micros": 750_000,
            "player_payouts_micros": 500_000,
            "promo_manual_credits_micros": 0,
            "promo_manual_debits_micros": 250_000,
            "promo_player_payouts_micros": 67_890,
            "rounds_played": 1, "kills": 2, "rounds_won": 1,
            "referred_accounts": 1, "active_referrals": 1,
        }
        assert len(detail["recent_transactions"]) == 10
        assert all(row["user_id"] == "player" for row in detail["recent_transactions"])
        assert (await client.get("/api/admin/users/nonexistent")).status_code == 404


async def test_transaction_history_omits_zero_records_and_preserves_micro_amounts(activity_app):
    db = await activity_app.dependency_overrides[get_db]()
    now = datetime.now(timezone.utc)
    db.add_all([
        Deposit(id="zero-deposit", user_id="referral", method="coinpayments", mode="live",
                status="pending", amount_micros=0, created_at=now),
        Withdrawal(id="zero-withdrawal", user_id="referral", method="coinpayments", mode="live",
                   status="pending", amount_micros=0, created_at=now),
        LedgerEntry(id="zero-reward", user_id="referral", mode="live", kind="registration_bonus",
                    amount_micros=0, idempotency_key="zero-reward", created_at=now),
        LedgerEntry(id="micro-credit", user_id="referral", mode="live", kind="admin_wallet_adjustment",
                    amount_micros=1, bonus_amount_micros=1, idempotency_key="micro-credit", created_at=now),
        LedgerEntry(id="micro-debit", user_id="referral", mode="live", kind="admin_wallet_adjustment",
                    amount_micros=-1, idempotency_key="micro-debit", created_at=now),
    ])
    await db.flush()
    transport = httpx.ASGITransport(app=activity_app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver", cookies={COOKIE_NAME: "test-admin-token"},
    ) as client:
        path = "/api/admin/transactions"
        filters = {"user_id": "referral", "mode": "live"}
        result = (await client.get(path, params=filters)).json()
        assert result["total"] == 2
        assert {row["id"]: row["amount_micros"] for row in result["transactions"]} == {
            "micro-credit": 1, "micro-debit": -1,
        }
        promo_credit = next(row for row in result["transactions"] if row["id"] == "micro-credit")
        assert (promo_credit["balance_type"], promo_credit["cash_amount_micros"], promo_credit["bonus_amount_micros"]) == ("bonus", 0, 1)
        for source in ("deposit", "withdrawal"):
            assert (await client.get(path, params={**filters, "source": source})).json() == {
                "transactions": [], "total": 0,
            }
        paged = (await client.get(path, params={**filters, "source": "ledger", "limit": 1})).json()
        assert paged["total"] == 2 and len(paged["transactions"]) == 1
        detail = (await client.get("/api/admin/users/referral")).json()
        assert {row["id"] for row in detail["recent_transactions"]} == {"micro-credit", "micro-debit"}
