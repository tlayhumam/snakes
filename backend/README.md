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

## Hosted CoinPayments deposits

The provider integration is off by default. It targets the modern CoinPayments hosted invoice API and uses server-side integration credentials. The player's existing demo balance is independent of the hosted deposit balance. Completed hosted deposits cannot fund gameplay, be withdrawn through the prototype, or be changed through the demo wallet adjustment endpoint.

Before enabling, complete merchant onboarding and confirm that the provider allows the business and jurisdictions served. Confirm the use case and account requirements with CoinPayments, and verify an end-to-end invoice and webhook with test credentials before allowing real payments. The [provider onboarding guide](https://docs.coinpayments.net/api/getting-started/) covers account verification. The [user agreement](https://www.coinpayments.net/user-agreement-cp) covers restrictions on gaming payments.

Configure the backend using the following server-only variables:

- `COINPAYMENTS_API_ORIGIN` is the [assigned API origin](https://docs.coinpayments.net/instances/), one of `https://a-api.coinpayments.net`, `https://b-api.coinpayments.net`, or `https://c-api.coinpayments.net`.
- `COINPAYMENTS_CLIENT_ID` and `COINPAYMENTS_CLIENT_SECRET` come from an [API integration](https://docs.coinpayments.net/api/auth/) with permission to create invoices.
- `COINPAYMENTS_USD_CURRENCY_ID` is the [provider currency ID](https://docs.coinpayments.net/api/currencies/) for USD on that instance. Set the merchant's native currency to USD and leave underpayment acceptance disabled.
- `COINPAYMENTS_WEBHOOK_URL` is the exact public HTTPS endpoint ending in `/api/deposits/coinpayments/webhook`. The server subscribes to completion, cancellation, and timeout on each [hosted invoice](https://docs.coinpayments.net/api/invoices/routes/postMerchantInvoicesV2/).
- Set `FRONTEND_ORIGIN` to the canonical HTTPS frontend URL and `SESSION_COOKIE_SECURE=true`.
- `LIVE_PAYMENTS_ENABLED=false` keeps all provider routes unavailable by default. With live mode enabled, the prototype blocks simulated deposits and withdrawals. ShamCash and agent transfers still have no live integration.

The checkout redirect never credits the wallet. A [signed callback](https://docs.coinpayments.net/api/webhooks/authenticating-requests/) must report a [completed invoice](https://docs.coinpayments.net/api/invoices/statuses/), the original exact amount and currency, and a completed payment covering the USD subtotal. Verify the [native-currency fields](https://docs.coinpayments.net/api/webhooks/clients/payload/) with the merchant's test webhook before activation. A signed completion whose amount or paid evidence cannot be reconciled moves to `needs_review` without a credit. The deposit and audit event are committed together before the webhook responds, and a repeat callback cannot credit it again.

A provider timeout can leave a deposit in `creating` or `needs_review`. Look up the deposit ID as the purchase order number in the provider dashboard before directing a player to start a new deposit. Retrying the same idempotency key cannot create a second invoice.
