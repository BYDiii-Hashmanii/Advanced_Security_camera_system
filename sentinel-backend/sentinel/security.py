import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, Request, Response
from sqlalchemy import select

from .database import Account, AccountSession, SessionLocal


SESSION_COOKIE = 'sentinel_session'


def now():
    return datetime.now(timezone.utc)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def password_hash(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    key = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=32768, r=8, p=1, maxmem=64 * 1024 * 1024)
    return f'{salt}:{key.hex()}'


def password_matches(password: str, stored: str) -> bool:
    return hmac.compare_digest(password_hash(password, stored.split(':', 1)[0]), stored)


def start_session(db, account_id: str, response: Response, request: Request, remember: bool = False):
    token = secrets.token_urlsafe(32)
    duration = timedelta(days=30) if remember else timedelta(hours=12)
    db.add(AccountSession(token_hash=digest(token), account_id=account_id, expires_at=now() + duration))
    response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite='strict', secure=request.url.scheme == 'https',
                        max_age=int(duration.total_seconds()) if remember else None)


def session_account(token: str | None) -> Account | None:
    if not token:
        return None
    with SessionLocal() as db:
        return db.scalar(select(Account).join(AccountSession).where(
            AccountSession.token_hash == digest(token), AccountSession.expires_at > now(),
        ))


def current_account(token: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None) -> Account:
    account = session_account(token)
    if account is None:
        raise HTTPException(401, 'Sign in to continue.')
    return account


def require_admin(account: Annotated[Account, Depends(current_account)]) -> Account:
    if account.role != 'admin':
        raise HTTPException(403, 'Administrator access is required.')
    return account


CurrentAccount = Annotated[Account, Depends(current_account)]
AdminAccount = Annotated[Account, Depends(require_admin)]
