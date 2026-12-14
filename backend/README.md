# Snakes API

FastAPI is the authoritative source for accounts, wallets, roulette, referrals, matchmaking, and game simulation. MySQL stores durable events and balances; live positions stay in a single process.

## Run locally

From the project root:

```bash
docker compose up --build
```

The API is available at `http://localhost:8010`, documentation at `/api/docs`, and MySQL on local port `3307`.

Docker Compose builds the frontend with the local API URL. For development outside Compose, set `NEXT_PUBLIC_API_URL=http://localhost:8010` before starting the frontend and `FRONTEND_ORIGIN=http://localhost:5173` on the API.

Game balances are simulated. Internally, balances use integer millionths of a dollar so a $0.01 entry can be split into exact $0.005 shares.

Rounds seat up to 30 human players. Matchmaking waits for at least five players of the same tier by default, then starts the countdown. A full room starts immediately. Administrators can adjust the minimum in the matchmaking settings.

Players bank collected stars by surviving the five-second cash-out or becoming the last survivor before the round expires. At round closure, the game fund receives the portion of the bounty pool that was never banked.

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

Players submit a withdrawal destination and amount. The server reserves the amount in the wallet and applies the configured minimum and fee. An administrator records the external payout reference to approve a live withdrawal. Rejection returns the reserved amount. Administrators can also record a manual credit or debit with a mandatory reason. Every adjustment has an idempotency key and an audit record.

ShamCash and agent options retain their existing demo behavior until corresponding live integrations are configured.
