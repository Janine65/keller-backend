from datetime import datetime, timedelta, timezone
import os

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.config import JWT_EXPIRES_IN, get_settings
from app.database import get_db
from app.models import AuthMfa, User


def is_development() -> bool:
    return os.environ.get("NODE_ENV") == "development" and os.environ.get("APP_ENV") != "production"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=10)).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:
        return False


def create_token(user_id: int, token_version: int = 0) -> str:
    payload = {
        "id": user_id,
        "token_version": token_version,
        "exp": datetime.now(timezone.utc) + timedelta(seconds=JWT_EXPIRES_IN),
        **({"development_login": True} if is_development() else {"mfa": True}),
    }
    return jwt.encode(payload, get_settings().jwt_key, algorithm="HS256")


def create_cookie(token: str) -> str:
    return f"Authorization={token}; HttpOnly; Max-Age={JWT_EXPIRES_IN}; Path=/;"


def _extract_token(request: Request) -> str | None:
    cookie_token = request.cookies.get("Authorization")
    if cookie_token:
        return cookie_token
    header = request.headers.get("Authorization")
    if header and "Bearer " in header:
        return header.split("Bearer ")[1]
    return None


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = _extract_token(request)
    if not token:
        raise HTTPException(status_code=404, detail="Authentication token missing")
    try:
        payload = jwt.decode(token, get_settings().jwt_key, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Wrong authentication token")
    development_token = payload.get("development_login") is True and is_development()
    if payload.get("mfa") is not True and not development_token:
        raise HTTPException(status_code=401, detail="Two-factor authentication required")
    user = db.get(User, payload.get("id"))
    if not user or not user.is_active or payload.get("token_version", 0) != user.token_version:
        raise HTTPException(status_code=401, detail="Wrong authentication token")
    if not development_token:
        state = db.get(AuthMfa, user.id)
        if state is None or not state.secret:
            raise HTTPException(status_code=401, detail="Two-factor authentication required")
    return user
