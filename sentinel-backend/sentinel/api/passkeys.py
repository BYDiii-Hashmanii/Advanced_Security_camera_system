import json
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import delete
from webauthn import (generate_authentication_options, generate_registration_options, options_to_json,
                      verify_authentication_response, verify_registration_response)
from webauthn.helpers import bytes_to_base64url
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import AuthenticatorSelectionCriteria, ResidentKeyRequirement, UserVerificationRequirement

from ..database import Account, Passkey, PasskeyChallenge, SessionLocal
from ..security import CurrentAccount, now, start_session
from .accounts import public_account


router = APIRouter(prefix='/api/passkeys', tags=['accounts'])
REQUIRED = UserVerificationRequirement.REQUIRED


class CredentialResponse(BaseModel):
    request_id: str
    credential: dict


def request_origin(request: Request) -> tuple[str, str]:
    origin = request.headers.get('origin') or str(request.base_url).rstrip('/')
    address = urlsplit(origin)
    if not address.hostname or (address.scheme != 'https' and address.hostname not in {'localhost', '127.0.0.1', '::1'}):
        raise HTTPException(400, 'Passkeys require localhost or a trusted HTTPS address.')
    return origin, address.hostname


def persist_options(options, request, purpose, account_id=None):
    origin, _ = request_origin(request)
    key = secrets.token_urlsafe(24)
    with SessionLocal.begin() as db:
        db.execute(delete(PasskeyChallenge).where(PasskeyChallenge.expires_at <= now()))
        db.add(PasskeyChallenge(id=key, account_id=account_id, challenge=options.challenge,
                                 purpose=purpose, origin=origin, expires_at=now() + timedelta(minutes=5)))
    return {'request_id': key, 'options': json.loads(options_to_json(options))}


def take_challenge(db, request_id, request, purpose, account_id=None):
    origin, host = request_origin(request)
    challenge = db.get(PasskeyChallenge, request_id, with_for_update=True)
    if (challenge is None or challenge.expires_at <= now() or challenge.origin != origin
            or challenge.purpose != purpose or challenge.account_id != account_id):
        raise HTTPException(400, 'The passkey request expired. Try again.')
    db.delete(challenge)
    return challenge.challenge, origin, host


@router.post('/register/options')
def register_options(request: Request, account: CurrentAccount):
    _, host = request_origin(request)
    options = generate_registration_options(
        rp_id=host, rp_name='Intelligent Sentinel', user_id=account.id.encode(),
        user_name=account.email, user_display_name=account.name,
        authenticator_selection=AuthenticatorSelectionCriteria(resident_key=ResidentKeyRequirement.REQUIRED,
                                                                 user_verification=REQUIRED),
    )
    return persist_options(options, request, 'register', account.id)


@router.post('/register/verify')
def register_verify(payload: CredentialResponse, request: Request, account: CurrentAccount):
    with SessionLocal.begin() as db:
        challenge, origin, host = take_challenge(db, payload.request_id, request, 'register', account.id)
        try:
            result = verify_registration_response(
                credential=payload.credential, expected_challenge=challenge, expected_rp_id=host,
                expected_origin=origin, require_user_verification=True,
            )
        except (WebAuthnException, ValueError) as exc:
            raise HTTPException(400, 'Could not verify the device passkey.') from exc
        credential_id = bytes_to_base64url(result.credential_id)
        if db.get(Passkey, credential_id):
            raise HTTPException(409, 'This passkey is already registered.')
        db.add(Passkey(credential_id=credential_id, account_id=account.id,
                       public_key=result.credential_public_key, sign_count=result.sign_count))
    return {'ok': True}


@router.post('/login/options')
def login_options(request: Request):
    _, host = request_origin(request)
    options = generate_authentication_options(rp_id=host, user_verification=REQUIRED)
    return persist_options(options, request, 'login')


@router.post('/login/verify')
def login_verify(payload: CredentialResponse, request: Request, response: Response):
    with SessionLocal.begin() as db:
        challenge, origin, host = take_challenge(db, payload.request_id, request, 'login')
        raw_id = payload.credential.get('id')
        if not isinstance(raw_id, str) or len(raw_id) > 1400:
            raise HTTPException(401, 'Invalid passkey.')
        key = db.get(Passkey, raw_id, with_for_update=True)
        if key is None:
            raise HTTPException(401, 'Invalid passkey.')
        account = db.get(Account, key.account_id)
        try:
            result = verify_authentication_response(
                credential=payload.credential, expected_challenge=challenge, expected_rp_id=host,
                expected_origin=origin, credential_public_key=key.public_key,
                credential_current_sign_count=key.sign_count, require_user_verification=True,
            )
        except (WebAuthnException, ValueError) as exc:
            raise HTTPException(401, 'Invalid passkey.') from exc
        key.sign_count = result.new_sign_count
        start_session(db, account.id, response, request)
        return public_account(account)
