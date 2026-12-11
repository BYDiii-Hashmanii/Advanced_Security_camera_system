import secrets
import uuid
from datetime import timedelta

import cv2
from fastapi import APIRouter, Cookie, File, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.exc import IntegrityError

from ..database import Account, AccountInvite, AccountSession, SessionLocal
from ..recognition import MAX_IMAGE_BYTES, FaceInputError, decode_image
from ..security import AdminAccount, CurrentAccount, SESSION_COOKIE, digest, now, password_hash, password_matches, start_session
from ..shared import AVATAR_DIR
from .alerts import get_recipient


router = APIRouter(prefix='/api/account', tags=['accounts'])
dummy_hash = password_hash(secrets.token_urlsafe(24))


class Credentials(BaseModel):
    identity: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=128)
    remember: bool = False


class Signup(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=3, max_length=200)
    phone: str = Field(default='', max_length=40)
    password: str = Field(min_length=10, max_length=128)
    invite: str = Field(default='', max_length=120)


class Profile(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=3, max_length=200)


class PasswordChange(BaseModel):
    current: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=10, max_length=128)


class Recovery(BaseModel):
    identity: str = Field(min_length=1, max_length=200)
    code: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=10, max_length=128)


class Invite(BaseModel):
    recipient: str = Field(min_length=1, max_length=120)


def public_account(account: Account) -> dict:
    return {'id': account.id, 'name': account.name, 'email': account.email, 'role': account.role, 'avatar': account.avatar}


def normalize_email(email: str) -> str:
    email = email.strip().lower()
    if email.count('@') != 1 or any(c.isspace() for c in email) or not all(email.split('@')):
        raise HTTPException(422, 'Enter a valid email address.')
    return email


def identify(db, identity: str):
    identity = identity.strip().lower()
    return db.scalar(select(Account).where(or_(Account.email == identity, Account.phone == identity)))


@router.get('/setup')
def setup_status():
    with SessionLocal() as db:
        return {'needs_admin': db.scalar(select(func.count()).select_from(Account)) == 0}


@router.post('/signup')
def signup(payload: Signup, request: Request, response: Response):
    name, email = payload.name.strip(), normalize_email(payload.email)
    if not name:
        raise HTTPException(422, 'Enter a name.')
    recovery = secrets.token_urlsafe(24)
    hashed_password = password_hash(payload.password)
    try:
        with SessionLocal.begin() as db:
            db.execute(text('SELECT pg_advisory_xact_lock(107031)'))
            if db.scalar(select(func.count()).select_from(Account)) == 0:
                if not request.client or request.client.host not in {'127.0.0.1', '::1'}:
                    raise HTTPException(403, 'Create the first administrator from the server computer.')
                role, recipient_id = 'admin', None
            else:
                invite = db.get(AccountInvite, digest(payload.invite.strip()), with_for_update=True)
                if invite is None or invite.expires_at <= now():
                    raise HTTPException(403, 'A valid administrator invitation is required.')
                role, recipient_id = 'recipient', invite.recipient_id
                db.delete(invite)
            account = Account(
                id=uuid.uuid4().hex, name=name, email=email, phone=payload.phone.strip() or None,
                role=role, recipient_id=recipient_id, password_hash=hashed_password, recovery_hash=digest(recovery),
            )
            db.add(account)
            db.flush()
            start_session(db, account.id, response, request)
            return {'account': public_account(account), 'recovery_code': recovery}
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.orig, 'diag', None), 'constraint_name', None)
        messages = {
            'accounts_email_key': 'This email address already has an account. Sign in or reset your password.',
            'accounts_phone_key': 'This phone number is already in use. Enter a different number or leave it blank.',
            'accounts_recipient_id_key': 'This invitation is for a recipient who already has an account.',
        }
        raise HTTPException(409, messages.get(constraint, 'An account already exists with these details.')) from exc


@router.post('/login')
def login(payload: Credentials, request: Request, response: Response):
    with SessionLocal.begin() as db:
        account = identify(db, payload.identity)
        matches = password_matches(payload.password, account.password_hash if account else dummy_hash)
        if account is None or not matches:
            raise HTTPException(401, 'Incorrect email, phone number, or password.')
        start_session(db, account.id, response, request, payload.remember)
        return public_account(account)


@router.post('/logout')
def logout(response: Response, sentinel_session: str | None = Cookie(default=None)):
    if sentinel_session:
        with SessionLocal.begin() as db:
            db.execute(delete(AccountSession).where(AccountSession.token_hash == digest(sentinel_session)))
    response.delete_cookie(SESSION_COOKIE)
    return {'ok': True}


@router.get('/me')
def me(account: CurrentAccount):
    return public_account(account)


@router.patch('/me')
def update_profile(payload: Profile, account: CurrentAccount):
    name, email = payload.name.strip(), normalize_email(payload.email)
    if not name:
        raise HTTPException(422, 'Enter a name.')
    try:
        with SessionLocal.begin() as db:
            current = db.get(Account, account.id)
            current.name, current.email = name, email
            return public_account(current)
    except IntegrityError as exc:
        raise HTTPException(409, 'This email address is already in use.') from exc


@router.post('/avatar')
def update_avatar(account: CurrentAccount, file: UploadFile = File(...)):
    try:
        image = decode_image(file.file.read(MAX_IMAGE_BYTES + 1))
    except FaceInputError as exc:
        raise HTTPException(422, str(exc)) from exc
    image = cv2.resize(image, (192, 192), interpolation=cv2.INTER_AREA)
    ok, jpeg = cv2.imencode('.jpg', image)
    if not ok:
        raise HTTPException(422, 'The image could not be saved.')
    avatar = f'account-{account.id}.jpg'
    path = AVATAR_DIR / avatar
    pending = path.with_suffix(f'.{uuid.uuid4().hex}.tmp')
    with SessionLocal.begin() as db:
        current = db.get(Account, account.id, with_for_update=True)
        try:
            pending.write_bytes(jpeg.tobytes())
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)
        current.avatar = f'/avatars/{avatar}'
        return public_account(current)


@router.post('/password')
def change_password(payload: PasswordChange, account: CurrentAccount, request: Request, response: Response):
    with SessionLocal.begin() as db:
        current = db.get(Account, account.id, with_for_update=True)
        if not password_matches(payload.current, current.password_hash):
            raise HTTPException(422, 'The current password is incorrect.')
        current.password_hash = password_hash(payload.password)
        db.execute(delete(AccountSession).where(AccountSession.account_id == current.id))
        start_session(db, current.id, response, request)
    return {'ok': True}


@router.post('/recover')
def recover(payload: Recovery):
    with SessionLocal.begin() as db:
        account = identify(db, payload.identity)
        if account is None:
            raise HTTPException(422, 'Invalid identity or recovery code.')
        account = db.get(Account, account.id, with_for_update=True, populate_existing=True)
        if not secrets.compare_digest(account.recovery_hash, digest(payload.code.strip())):
            raise HTTPException(422, 'Invalid identity or recovery code.')
        code = secrets.token_urlsafe(24)
        account.password_hash = password_hash(payload.password)
        account.recovery_hash = digest(code)
        db.execute(delete(AccountSession).where(AccountSession.account_id == account.id))
        return {'recovery_code': code}


@router.post('/invite')
def create_invite(payload: Invite, account: AdminAccount):
    token = secrets.token_urlsafe(24)
    with SessionLocal.begin() as db:
        recipient_id = get_recipient(db, payload.recipient)
        if db.scalar(select(Account.id).where(Account.recipient_id == recipient_id)):
            raise HTTPException(409, 'This recipient already has an account.')
        db.execute(delete(AccountInvite).where(AccountInvite.recipient_id == recipient_id))
        db.add(AccountInvite(token_hash=digest(token), recipient_id=recipient_id, expires_at=now() + timedelta(hours=24)))
    return {'invite': token}
