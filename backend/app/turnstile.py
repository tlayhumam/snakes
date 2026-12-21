"""Verify the signup challenge with Cloudflare before creating an account."""

import asyncio
from collections import OrderedDict
from hashlib import sha256
from time import monotonic
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

from .config import Settings

SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
VERIFY_TIMEOUT_SECONDS = 5.0
TOKEN_LIFETIME_SECONDS = 300
TOKEN_TRACKING_LIMIT = 16_384
INVALID_CHALLENGE = "أكمل التحقق الأمني مجدداً للمتابعة."
VERIFY_UNAVAILABLE = "خدمة التحقق غير متاحة مؤقتاً. حاول مجدداً."

# Siteverify's reuse checks can be eventually consistent. Keep accepted digests
# through the token's lifetime, even when submissions arrive sequentially.
_accepted_tokens: OrderedDict[bytes, float] = OrderedDict()
_inflight_tokens: set[bytes] = set()


async def verify_signup_token(settings: Settings, token: str | None) -> None:
    secret_key = settings.turnstile_secret_key
    if secret_key is None:
        return

    token = token.strip() if token else ""
    if not token:
        raise HTTPException(400, INVALID_CHALLENGE)
    try:
        digest = sha256(token.encode()).digest()
    except UnicodeEncodeError:
        raise HTTPException(400, INVALID_CHALLENGE) from None

    now = monotonic()
    while _accepted_tokens and next(iter(_accepted_tokens.values())) <= now:
        _accepted_tokens.popitem(last=False)
    if digest in _inflight_tokens or digest in _accepted_tokens:
        raise HTTPException(400, INVALID_CHALLENGE)
    # Keep memory bounded without evicting any token that may still be valid.
    if len(_accepted_tokens) + len(_inflight_tokens) >= TOKEN_TRACKING_LIMIT:
        raise HTTPException(503, VERIFY_UNAVAILABLE)

    hostname = urlsplit(settings.frontend_origin).hostname
    _inflight_tokens.add(digest)
    try:
        async with asyncio.timeout(VERIFY_TIMEOUT_SECONDS):
            async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as client:
                response = await client.post(SITEVERIFY_URL, data={
                    "secret": secret_key.get_secret_value(), "response": token,
                })
                response.raise_for_status()
                result = response.json()
        if not isinstance(result, dict):
            raise HTTPException(503, VERIFY_UNAVAILABLE)
        if result.get("success") is not True or result.get("hostname") != hostname or result.get("action") != "signup":
            raise HTTPException(400, INVALID_CHALLENGE)
        _accepted_tokens[digest] = monotonic() + TOKEN_LIFETIME_SECONDS
    except (TimeoutError, httpx.HTTPError, ValueError):
        raise HTTPException(503, VERIFY_UNAVAILABLE) from None
    finally:
        _inflight_tokens.discard(digest)
