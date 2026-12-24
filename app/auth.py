from datetime import datetime, timedelta
from typing import Optional
from jose import JWTError, jwt
from passlib.context import CryptContext
from fastapi import Depends, HTTPException, status, Request
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import User, UserSettings

MIN_PASSWORD = 6
RESET_MINUTES = 30

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def session_token(user: User) -> str:
    return create_access_token({"sub": str(user.id), "v": user.prefs.session_version})


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    expire = datetime.utcnow() + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def own_settings(user: User) -> UserSettings:
    if not user.settings:
        user.settings = UserSettings(**UserSettings.DEFAULTS)
    return user.settings


def replace_password(user: User, password: str) -> None:
    """The caller commits. Every session and reset link made before this stops working."""
    user.hashed_password = hash_password(password)
    own_settings(user).session_version += 1


def _reset_key() -> str:
    return settings.SECRET_KEY + ":password-reset"  # another key, so that a reset link is never a session


def reset_token(user: User) -> str:
    expire = datetime.utcnow() + timedelta(minutes=RESET_MINUTES)
    return jwt.encode({"sub": str(user.id), "v": user.prefs.session_version, "exp": expire}, _reset_key(), algorithm=settings.ALGORITHM)


def user_for_reset(db: Session, token: str) -> Optional[User]:
    try:
        payload = jwt.decode(token, _reset_key(), algorithms=[settings.ALGORITHM])
    except JWTError:
        return None
    user = db.get(User, int(payload["sub"]))
    return user if user and payload["v"] == user.prefs.session_version else None


def get_current_user_optional(
    request: Request,
    token: Optional[str] = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> Optional[User]:
    tok = token or request.cookies.get("access_token")
    if not tok:
        return None
    try:
        payload = jwt.decode(tok, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        user_id = payload.get("sub")
        if user_id is None:
            return None
    except JWTError:
        return None
    user = db.query(User).filter(User.id == int(user_id)).first()
    if user and payload.get("v", 0) != user.prefs.session_version:  # the password was changed since
        return None
    return user


def get_current_user(
    request: Request,
    token: Optional[str] = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    user = get_current_user_optional(request, token, db)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    return user
