from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import AuthMfa, User
from app.schemas import UserStatusDto
from app.security import get_current_user
from app.serializers import to_dict, to_dict_list

router = APIRouter(prefix="/users", tags=["users"])


@router.get("")
def get_users(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    users = db.scalars(select(User)).all()
    return {"data": to_dict_list(list(users)), "message": "findAll"}


@router.get("/{user_id}")
def get_user_by_id(user_id: int, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=409, detail="user doesn't exist")
    return {"data": to_dict(user), "message": "findOne"}


@router.put("/{user_id}/status")
def update_user_status(
    user_id: int, status: UserStatusDto, db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if user_id == current_user.id and not status.is_active:
        raise HTTPException(status_code=403, detail="Der angemeldete Benutzer kann nicht deaktiviert werden.")
    user = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None:
        raise HTTPException(status_code=404, detail="Benutzer nicht gefunden.")
    if user.is_active and not status.is_active:
        user.token_version += 1
        state = db.get(AuthMfa, user.id)
        if state is not None:
            state.challenge_hash = None
            state.challenge_expires = None
            state.challenge_context = None
            state.challenge_stage = None
            state.email_code_hash = None
            state.pending_secret = None
    user.is_active = status.is_active
    db.commit()
    return {"data": {"id": user.id, "is_active": user.is_active}, "message": "status updated"}
