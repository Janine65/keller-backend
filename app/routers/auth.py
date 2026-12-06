import hmac
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app import mfa, turnstile
from app.mail import send_enrolment_code
from app.models import AuthMfa, User
from app.schemas import AuthenticateUserDto, CreateUserDto, MfaCodeDto
from app.security import create_cookie, create_token, get_current_user, hash_password, is_development, verify_password
from app.serializers import to_dict

router = APIRouter(tags=["auth"])


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _context(user: User) -> str:
    return mfa.digest(f"{user.id}\0{user.email}\0{user.password}")


def _check_lock(state: AuthMfa, now: datetime) -> None:
    if state.locked_until is not None:
        if _utc(state.locked_until) > now:
            raise HTTPException(status_code=429, detail="Zu viele Versuche. Bitte später erneut versuchen.")
        state.locked_until = None
        state.failed_attempts = 0


def _wrong_code(state: AuthMfa, db: Session, now: datetime) -> None:
    state.failed_attempts += 1
    if state.failed_attempts >= 5:
        state.locked_until = now + timedelta(minutes=15)
    db.commit()
    raise HTTPException(status_code=400, detail="Der Code ist ungültig oder wurde bereits verwendet.")


def _login_result(user: User, response: Response, backup_codes: list[str] | None = None):
    cookie = create_cookie(create_token(user.id, user.token_version))
    response.headers["Set-Cookie"] = cookie
    data = to_dict(user)
    if data is not None:
        data.pop("password", None)
    return {"data": data, "cookie": cookie, "message": "login", "backup_codes": backup_codes}


@router.get("/auth/turnstile")
def turnstile_configuration(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"site_key": turnstile.site_key()}


@router.post("/signup", status_code=201)
def sign_up(user_data: CreateUserDto, db: Session = Depends(get_db)):
    existing = db.scalar(select(User).where(User.login == user_data.login.lower()))
    if existing:
        raise HTTPException(status_code=409, detail=f"This login {user_data.login} already exists")

    user = User(
        login=user_data.login,
        password=hash_password(user_data.password),
        name=user_data.name,
        email=user_data.email,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"data": to_dict(user), "message": "signup"}


@router.post("/login")
def log_in(user_data: AuthenticateUserDto, response: Response, db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    turnstile.verify(user_data.turnstile_token)
    user = db.scalar(select(User).where(User.login == user_data.login.lower()).with_for_update())
    if not user or not user.is_active or not verify_password(user_data.password, user.password):
        raise HTTPException(status_code=401, detail="Login oder Passwort ist falsch.")
    if is_development():
        return _login_result(user, response)
    mfa.validate_configuration()
    state = db.get(AuthMfa, user.id)
    if state is None:
        state = AuthMfa(user_id=user.id, backup_hashes=[], failed_attempts=0)
        db.add(state)
    now = datetime.now(timezone.utc)
    _check_lock(state, now)
    challenge = mfa.challenge_token()
    state.challenge_hash = mfa.digest(challenge)
    state.challenge_expires = now + timedelta(minutes=10)
    state.challenge_context = _context(user)
    state.pending_secret = None
    state.email_code_hash = None
    if state.secret:
        state.challenge_stage = "totp"
    else:
        if state.last_email_at and _utc(state.last_email_at) > now - timedelta(minutes=1):
            raise HTTPException(status_code=429, detail="Bitte vor einer neuen E-Mail eine Minute warten.")
        code = mfa.email_code()
        state.challenge_stage = "email"
        state.email_code_hash = mfa.digest(f"{challenge}:{code}")
        state.last_email_at = now
        send_enrolment_code(user.email, code)
    db.commit()
    return {"stage": state.challenge_stage, "challenge": challenge}


@router.post("/auth/verify")
def verify_mfa(body: MfaCodeDto, response: Response, db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    challenge_hash = mfa.digest(body.challenge)
    user_id = db.scalar(select(AuthMfa.user_id).where(AuthMfa.challenge_hash == challenge_hash))
    if user_id is None:
        raise HTTPException(status_code=401, detail="Anmeldung abgelaufen. Bitte erneut anmelden.")
    user = db.scalar(select(User).where(User.id == user_id).with_for_update())
    state = db.get(AuthMfa, user_id)
    now = datetime.now(timezone.utc)
    if (
        user is None or not user.is_active or state is None or state.challenge_hash != challenge_hash
        or state.challenge_expires is None or _utc(state.challenge_expires) <= now
        or state.challenge_context != _context(user)
    ):
        raise HTTPException(status_code=401, detail="Anmeldung abgelaufen. Bitte erneut anmelden.")
    _check_lock(state, now)
    if state.challenge_stage == "email":
        supplied = mfa.digest(f"{body.challenge}:{body.code}")
        if state.email_code_hash is None or not hmac.compare_digest(state.email_code_hash, supplied):
            _wrong_code(state, db, now)
        secret = mfa.new_secret()
        state.pending_secret = mfa.encrypt_secret(secret)
        state.email_code_hash = None
        state.challenge_stage = "setup"
        db.commit()
        return {"stage": "setup", "challenge": body.challenge, "secret": secret, "uri": mfa.authenticator_uri(secret, user.login)}
    if state.challenge_stage not in ("setup", "totp"):
        raise HTTPException(status_code=401, detail="Anmeldung abgelaufen. Bitte erneut anmelden.")
    encrypted = state.pending_secret if state.challenge_stage == "setup" else state.secret
    if not encrypted:
        raise HTTPException(status_code=401, detail="Anmeldung abgelaufen. Bitte erneut anmelden.")
    step = mfa.verify_totp(mfa.decrypt_secret(encrypted), body.code, now, state.last_step)
    remaining = None if state.challenge_stage == "setup" else mfa.consume_backup_code(body.code, state.backup_hashes)
    if step is None and remaining is None:
        _wrong_code(state, db, now)
    backup_codes = None
    if state.challenge_stage == "setup":
        backup_codes, state.backup_hashes = mfa.create_backup_codes()
        state.secret = encrypted
    elif remaining is not None:
        state.backup_hashes = remaining
    if step is not None:
        state.last_step = step
    state.failed_attempts = 0
    state.locked_until = None
    state.challenge_hash = None
    state.challenge_expires = None
    state.challenge_context = None
    state.challenge_stage = None
    state.pending_secret = None
    db.commit()
    return _login_result(user, response, backup_codes)


@router.post("/refreshToken")
def refresh_token(response: Response, user: User = Depends(get_current_user)):
    cookie = create_cookie(create_token(user.id, user.token_version))
    response.headers["Set-Cookie"] = cookie
    return {"data": to_dict(user), "cookie": cookie, "message": "refresh"}


@router.post("/logout")
def log_out(response: Response, user: User = Depends(get_current_user)):
    response.headers["Set-Cookie"] = "Authorization=; Max-age=0; Path=/"
    return {"data": to_dict(user), "message": "logout"}
