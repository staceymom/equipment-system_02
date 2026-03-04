import os
from datetime import datetime, timedelta, timezone
from typing import Optional

from jose import jwt
from passlib.context import CryptContext

DEFAULT_SECRET_KEY = "supersecretkey_please_change_in_production"
SECRET_KEY = os.getenv("SECRET_KEY", DEFAULT_SECRET_KEY)
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "30"))
APP_ENV = os.getenv("APP_ENV", "development").strip().lower()

# Using passlib for password hashing, even though scanning might be passwordless, 
# it's best practice to have it available for manual admin creation if needed.
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def _validate_security_settings():
    if ACCESS_TOKEN_EXPIRE_MINUTES <= 0:
        raise RuntimeError("ACCESS_TOKEN_EXPIRE_MINUTES must be greater than 0")
    if ACCESS_TOKEN_EXPIRE_MINUTES > 1440:
        raise RuntimeError("ACCESS_TOKEN_EXPIRE_MINUTES is too large (max 1440)")

    is_production = APP_ENV in {"prod", "production"}
    if is_production:
        if SECRET_KEY == DEFAULT_SECRET_KEY:
            raise RuntimeError("SECRET_KEY must be changed in production")
        if len(SECRET_KEY) < 64:
            raise RuntimeError("SECRET_KEY must be at least 64 characters in production")


_validate_security_settings()

def get_password_hash(password: str) -> str:
    return pwd_context.hash(password)

def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt
