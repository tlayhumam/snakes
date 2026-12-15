import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Cookie, Depends, HTTPException, Request, Response, WebSocket
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from .admin_access import is_admin_host, is_admin_path, require_admin_host
from .database import SessionLocal, get_db
from .models import Session, User

password_hasher = PasswordHasher()
COOKIE_NAME = "snakes_session"
ADMIN_COOKIE_NAME = "__Host-snickz_admin_session"


def admin_cookie_name() -> str:
    return ADMIN_COOKIE_NAME if get_settings().session_cookie_secure else "snickz_admin_session"


def session_hash(token: str, *, admin: bool = False) -> str:
    return hash_token("admin:" + token if admin else token)


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return password_hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def create_session(db: AsyncSession, user_id: str, response: Response, *, admin: bool = False) -> None:
    settings = get_settings()
    token = secrets.token_urlsafe(48)
    expires = datetime.now(timezone.utc) + timedelta(hours=settings.session_ttl_hours)
    db.add(Session(token_hash=session_hash(token, admin=admin), user_id=user_id, expires_at=expires))
    await db.flush()
    response.set_cookie(
        admin_cookie_name() if admin else COOKIE_NAME, token, max_age=settings.session_ttl_hours * 3600,
        httponly=True, secure=settings.session_cookie_secure, samesite="strict" if admin else "lax", path="/",
    )


async def current_user(
    request: Request,
    token: str | None = Cookie(default=None, alias=COOKIE_NAME),
    db: AsyncSession = Depends(get_db),
) -> User:
    admin_scope = request.url.path.startswith("/api/admin-auth/") or (
        is_admin_path(request.url.path) and (is_admin_host(request) or admin_cookie_name() in request.cookies)
    )
    if admin_scope:
        require_admin_host(request)
        token = request.cookies.get(admin_cookie_name())
    if not token:
        raise HTTPException(401, "يجب تسجيل الدخول")
    result = await db.execute(
        select(User).join(Session, Session.user_id == User.id).where(
            Session.token_hash == session_hash(token, admin=admin_scope), Session.expires_at > datetime.now(timezone.utc)
        )
    )
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(401, "انتهت الجلسة")
    return user


async def admin_user(request: Request, user: User = Depends(current_user)) -> User:
    require_admin_host(request)
    if user.role != "admin":
        raise HTTPException(403, "صلاحية الإدارة مطلوبة")
    return user


async def websocket_user(websocket: WebSocket) -> User | None:
    token = websocket.cookies.get(COOKIE_NAME)
    if not token:
        return None
    async with SessionLocal() as db:
        result = await db.execute(
            select(User).join(Session, Session.user_id == User.id).where(
                Session.token_hash == hash_token(token), Session.expires_at > datetime.now(timezone.utc)
            )
        )
        return result.scalar_one_or_none()


async def clear_session(db: AsyncSession, response: Response, token: str | None, *, admin: bool = False) -> None:
    if token:
        await db.execute(delete(Session).where(Session.token_hash == session_hash(token, admin=admin)))
    response.delete_cookie(admin_cookie_name() if admin else COOKIE_NAME, path="/",
                          secure=get_settings().session_cookie_secure,
                          httponly=True, samesite="strict" if admin else "lax")
