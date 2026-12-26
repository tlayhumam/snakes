# Snakes API

FastAPI is the authoritative source for accounts, wallets, roulette, referrals, matchmaking, and game simulation. MySQL stores durable events and balances; live positions stay in a single process.

## Run locally

From the project root:

```bash
docker compose up --build
```

The API is available at `http://localhost:8010`, documentation at `/api/docs`, and MySQL on local port `3307`.

Docker Compose builds the frontend with the local API URL. For development outside Compose, set `NEXT_PUBLIC_API_URL=http://localhost:8010` before starting the frontend and `FRONTEND_ORIGIN=http://localhost:5173` on the API.

Local development uses simulated balances by default. Production selects the real wallet with `LIVE_PAYMENTS_ENABLED=true`. Internally, balances use integer millionths of a dollar so a $0.01 entry can be split into exact $0.005 shares.

Rounds seat up to 30 snakes. Administrators configure the starting minimum in the matchmaking settings. Human-only rooms wait until that minimum is met before starting their ordinary countdown. A full room starts immediately.

## One-cent bot pilot

The matchmaking administration page can enable `bot_fill_enabled` for $0.01 rooms. `BOT_FILL_ENABLED` supplies the default when no persisted setting exists; it defaults to false. A new enabled room captures the admin minimum and starts a fixed 15-second joining window with its first real player. Arrivals and departures do not restart the window while a human remains. At its deadline, revalidate real entrants and add `max(0, minimum - eligible_humans)` bots. An empty or wholly ineligible queue creates no charged round. Other tiers retain human-only matchmaking. Changes affect newly created queues; existing queues retain their displayed policy.

Bots are visibly labeled and have no user accounts or wallets. Each stable participant receives a single $0.005 cash bounty sponsored by the operator, with no daily prize cap. Only explicitly funded pilot seats enter the cash prize pool. Human charges, funded bot seats and round creation commit together. Bot deaths re-drop bounty and carried stars under the ordinary rules. A successful bot cash-out records zero player earnings and leaves the value in the single residual fund settlement. Unclaimed sponsorship offsets its original expense, so it does not manufacture revenue. Recovery closes walletless bot seats without refunds while preserving completed human payouts.

The controlled-aggression controller uses common delayed observations, a bounded local view and normal movement/collision geometry. It plans side cutoffs and wall-side pressure with an escape route, without power-ups, hidden financial information or future inputs. Bots can collect cash stars but leave hourly SNK inventory coins to humans. Mixed rooms award contested pickups from post-movement positions by distance, with stable type-neutral ties; entirely human rooms retain their existing collection path.

Bots can attempt the ordinary five-second steering-locked cash-out while continuing to move. The arena draws its server countdown above the bot even when names are hidden. They remain opponents for the last-survivor rule: being the only human does not end a mixed match. A surviving human receives the ten-second collection window only after all other snakes exit or die. Once no active humans remain after disconnect grace, close without paying a bot.

Round results explicitly identify the sole surviving snake as the winner, including a bot. Match victory and wallet payout are separate: a bot winner receives no wallet credit, while its retained value remains in the fund. If multiple bots remain when the final human exits, the result reports no human survivor without declaring an individual winner. A podium placement alone does not imply victory, and ordinary timer expiry declares no winner.

Run the controller and financial/lifecycle tests with `.venv/bin/python -m pytest tests/test_bot_ai.py tests/test_bot_economy.py tests/test_bot_game.py`. From `backend`, `PYTHONPATH=. .venv/bin/python tests/bench_bot_rooms.py --bots 29 --seconds 8` profiles real room simulation with 30 ASGI WebSocket consumers and concurrent HTTP requests. It uses fake persistence and no provider calls; use separate database checks for row-lock and recovery behavior. Difficulty claims require measured matches, not a forced win rate.

Players bank collected stars by surviving the five-second cash-out or becoming the last survivor before the round expires. The last survivor receives a ten-second collection countdown with normal movement and existing wall/disconnect rules. This countdown can extend beyond the normal round timer; completion banks only the stars actually collected. Pre-existing cash-outs finish through their original five-second path. At round closure, the game fund receives the portion of the bounty pool that was never banked.

## Cash and play-only credit

`wallets.balance_micros` is withdrawable cash, including confirmed deposits and banked cash-star prizes. `bonus_balance_micros` is promotional credit usable for entries and purchases. Roulette currency prizes, welcome tickets and referral rewards cannot be withdrawn directly. Withdrawal quotes and reservations use only cash; the server never uses promotional credit to make up a withdrawal shortfall.

Entries consume tickets first, then promotional credit, then cash. New rounds use `cash_star_rewards=True`: every dropped star has withdrawable cash value, including the 50% bounty from a ticket or promotional entry. The entry's original cash/credit split remains recorded for accounting. Collection and subsequent deaths preserve the cash prize value and exact integer remainders. Only a completed five-second cash-out or last-survivor settlement banks these stars; death and ordinary timer expiry forfeit unsettled value.

The operator funds promotional entry bounties as cash prize expense. Ticket entries record a cash bounty allocation; paid promotional entry portions record both cash sponsorship and retirement of the spent promotional bounty. Unclaimed cash prizes return to the game fund, so an unclaimed promotional bounty does not manufacture cash profit. Interrupted-round refunds restore the original entry and power-purchase types. Promotional face values remain separate from cash revenue and payouts. Admin wallet adjustments select `balance_type: cash | bonus`; promotional adjustments do not activate deposit-only tiers.

Migration `0010_cash_star_prizes` tags existing rounds as the historical source-preserving policy. New application-created rounds explicitly select cash stars. Existing wallet credit, completed promotional winnings and old round history are not converted. Preserve the round policy when recovering interrupted rounds or reading historical results; the legacy wallet backfill refuses to reclassify cash-star rounds.

Migration `0009_play_credit` adds zero-valued source columns without reclassifying money. The explicit one-time legacy backfill is intended only for the reviewed launch state where the confirmed depositors have not spent their deposits. Stop the API and payout worker, verify a database backup, and make sure no rounds or withdrawal holds remain before running it. The command rejects unknown or inconsistent financial history.

```bash
python -m app.play_credit_migration plan --expected-cash-micros 10000000
python -m app.play_credit_migration apply --expected-cash-micros 10000000 --digest REVIEWED_PLAN_DIGEST --backup-ref VERIFIED_BACKUP_REFERENCE
```

The backfill verifies provider deposit records against their ledger and settlement audits, reconciles every wallet, and preserves only verified unspent deposits as cash. It classifies other legacy funds and arena value as promotional credit, normalizes deposit-only tier eligibility, and records the reviewed digest and backup reference. Retries are idempotent. Complete the backfill before accepting traffic with the new application. After any promotional activity, do not roll back to application code that treats all game value as cash or drop the provenance columns.

## Signup verification

Create a Cloudflare Turnstile widget for the hostname in `FRONTEND_ORIGIN`. Set `TURNSTILE_SITE_KEY` and `TURNSTILE_SECRET_KEY` together in the API environment, then restart the API. The signup form uses the `signup` action. The API verifies that action and hostname with Siteverify before it creates an account or grants any rewards. Keep the secret key on the server. Leave both keys unset for local development without verification.

## CoinPayments deposits

The production wallet accepts confirmed CoinPayments deposits and uses that balance for game entries, purchases, and withdrawal requests. All monetary values use integer millionths of a dollar. The dashboard identifies each transaction as live or demo.

### Legacy checkout

CoinPayments Legacy uses the [advanced payment button](https://legacy.coinpayments.net/merchant-tools-buttons) and authenticated [IPN callbacks](https://legacy.coinpayments.net/merchant-tools-ipn). Configure these server-only variables:

- `COINPAYMENTS_MERCHANT_ID` is the 32-character merchant identifier from the Legacy account settings.
- `COINPAYMENTS_IPN_SECRET` must match the IPN Secret configured in the Legacy merchant settings.
- `FRONTEND_ORIGIN` is the canonical HTTPS origin, such as `https://snakesgo.com`.
- `SESSION_COOKIE_SECURE=true` enables secure browser sessions.
- `LIVE_PAYMENTS_ENABLED=true` selects the live wallet and disables simulated deposits.

The callback URL is derived from the frontend origin and ends in `/api/deposits/coinpayments/ipn`. Each deposit request reserves its own reference and returns an authenticated checkout URL. That page posts the server-stored amount to CoinPayments. The browser receives the public merchant ID, deposit reference, and order token. The IPN Secret remains on the server.

An authenticated IPN must match the merchant, order token, original USD amount, subtotal, unit amount, and quantity. A completed payment has provider status `2` or at least `100`. When the provider includes the received crypto amount, it must cover the expected crypto amount. The first valid completion credits the spending wallet, records the deposit ledger entry, and activates the funding/referral milestone in one transaction. Duplicate notifications and transaction references cannot credit the wallet twice. A reported reversal enters administrative review.

A successful checkout redirect returns the player to the wallet. Wallet credit follows the authenticated completion callback. Test the actual callback and exact amount in the merchant account during deployment.

### Modern hosted invoices

The newer CoinPayments API remains available through the existing hosted invoice integration. It uses server-only integration credentials:

- `COINPAYMENTS_API_ORIGIN` is the assigned API origin, such as `https://a-api.coinpayments.net`.
- `COINPAYMENTS_CLIENT_ID` and `COINPAYMENTS_CLIENT_SECRET` identify the API integration.
- `COINPAYMENTS_USD_CURRENCY_ID` identifies USD on the selected instance.
- `COINPAYMENTS_WEBHOOK_URL` is the exact public HTTPS endpoint ending in `/api/deposits/coinpayments/webhook`.

The same secure-session and live-mode settings apply. Complete Legacy credentials select Legacy checkout for new deposits. The modern webhook validates the signed invoice reference, original amount, currency, and completed payment before crediting the spending wallet. See the [provider authentication guide](https://docs.coinpayments.net/api/auth/).

### Withdrawals and manual funding

Automatic withdrawals use the [CoinPayments Legacy withdrawal API](https://legacy.coinpayments.net/apidoc-create-withdrawal). Apply migrations before starting the single-worker API. Configure server-only `COINPAYMENTS_PUBLIC_KEY`, `COINPAYMENTS_PRIVATE_KEY`, and `AUTO_WITHDRAWALS_ENABLED=true`, alongside the live-mode, HTTPS origin, secure-cookie and Legacy IPN settings above. Keep credentials outside Git. The same merchant account must own checkout and payout credentials. Required key permissions are `get_basic_info`, `rates`, `balances`, `get_withdrawal_info`, `get_withdrawal_history`, and `create_withdrawal`, with automatic confirmation permitted.

The player chooses a funded mainnet currency/network and destination. The server issues a quote valid for 120 seconds using provider rates no older than one hour. The review shows the exact coin amount, platform fee, network fee and net received. Network fees are deducted from the coins received (`add_tx_fee=0`). Rates use integer coin units and Decimal arithmetic.

Confirmation locks the owned quote and wallet in a transaction, reserving only the available balance. A request key and a unique quote prevent duplicate holds and payouts. The worker commits `submitting` before its sole external create request. Confirmed completion releases the hold; explicit rejection or cancellation refunds it once. Timeouts and uncertain outcomes stay reserved and reconcile against provider history using the unique withdrawal note; they are never automatically sent a second time. Restart recovery and signed callbacks at `/api/withdrawals/coinpayments/ipn` use authenticated provider status checks. Unresolved payments appear as needing review in the admin transactions page. Reconcile them against CoinPayments before any separate financial adjustment.

Existing manual withdrawal requests retain their original workflow: an administrator records the external payout reference to approve, or rejects to return the hold. Automatic requests cannot be manually approved or refunded through that workflow. Administrators can record a separate manual credit or debit with a mandatory reason. Every adjustment has an idempotency key and an audit record.

ShamCash and agent options retain their existing demo behavior until corresponding live integrations are configured.

## Dedicated administration domain

Production sets `ADMIN_ORIGIN=https://admin.snakesgo.com` while retaining `FRONTEND_ORIGIN=https://snakesgo.com` for the game and payment callbacks. The administrator signs in at `https://admin.snakesgo.com/admin-login`; the admin host root redirects to `/admin`.

The admin portal calls its own origin through `/api/admin-auth/login`, `/api/admin-auth/me`, `/api/admin-auth/logout`, and `/api/admin/*`. Production admin sessions use a separate Secure, HttpOnly, SameSite=Strict, host-only `__Host-snickz_admin_session` cookie and a namespaced session hash. Game sessions cannot authenticate admin requests, and admin sessions cannot authenticate game requests. Admin APIs verify the configured host and reject cross-origin requests for all methods. CORS remains restricted to the game origin.

Nginx configuration templates are in `deploy/nginx/`: install `admin.snakesgo.com.conf` after issuing that host's certificate with the existing webroot, and include `game-admin-blocks.conf` in the game's HTTPS server before the game proxy snippet. The admin host allows only admin pages, admin APIs, and frontend assets. It rejects game routes, game WebSockets, and payment callbacks; the game host returns 404 for admin pages and APIs. Game PWA registration and caching are disabled on admin pages. Database administration at `db.snakesgo.com` keeps its existing separate protection.
