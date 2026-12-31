import base64
import hashlib
import hmac
import json
import os
import time
from typing import Optional
from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import AdminUser, Student


def hash_password(password: str, salt: Optional[str] = None) -> str:
    salt_hex = salt or os.urandom(16).hex()
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_hex.encode("utf-8"), 120_000)
    return f"{salt_hex}${dk.hex()}"


def verify_password(password: str, stored_hash: Optional[str]) -> bool:
    if not stored_hash or "$" not in stored_hash:
        return False
    salt_hex, expected_hex = stored_hash.split("$", 1)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_hex.encode("utf-8"), 120_000)
    return hmac.compare_digest(dk.hex(), expected_hex)


def create_access_token(sub: str, role: str, user_id: int, ttl_seconds: int = 86400 * 7) -> str:
    """Create a custom HMAC-SHA256 signed bearer token (base64url JSON payload + hex digest; not RFC 7519 JWT)."""
    payload = {
        "sub": sub,
        "role": role,
        "user_id": user_id,
        "exp": int(time.time()) + ttl_seconds,
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("utf-8").rstrip("=")
    sig = hmac.new(settings.SECRET_KEY.encode("utf-8"), b64.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def decode_access_token(token: str) -> Optional[dict]:
    """Verify and decode a custom HMAC-SHA256 bearer token created by create_access_token()."""
    if not token or "." not in token:
        return None
    b64, sig = token.split(".", 1)
    expected_sig = hmac.new(settings.SECRET_KEY.encode("utf-8"), b64.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None
    padded = b64 + "=" * (-len(b64) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("utf-8")).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def ensure_default_admin(db: Session):
    existing = db.query(AdminUser).filter(AdminUser.username == settings.ADMIN_USERNAME).first()
    if not existing:
        admin = AdminUser(
            username=settings.ADMIN_USERNAME,
            full_name="Platform Administrator",
            password_hash=hash_password(settings.ADMIN_DEFAULT_PASSWORD),
        )
        db.add(admin)
        db.commit()


def require_admin(
    authorization: Optional[str] = Header(default=None),
    x_admin_key: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """
    Protect admin routes strictly:
    - Accept valid configured X-Admin-Key header.
    - Accept valid custom HMAC-SHA256 Bearer token with role == 'admin' belonging to an existing AdminUser.
    - Reject unauthenticated requests and student tokens.
    """
    if settings.ADMIN_API_KEY and x_admin_key and hmac.compare_digest(x_admin_key, settings.ADMIN_API_KEY):
        return {"role": "admin", "sub": "api_key"}

    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
        payload = decode_access_token(token)
        if not payload:
            raise HTTPException(status_code=401, detail="Invalid or expired authentication token.")
        if payload.get("role") != "admin":
            raise HTTPException(status_code=403, detail="Admin access required. Students cannot access admin functions.")
        admin = db.query(AdminUser).filter(AdminUser.id == payload.get("user_id")).first()
        if not admin:
            raise HTTPException(status_code=401, detail="Admin account not found.")
        return payload

    raise HTTPException(status_code=401, detail="Admin authentication is required.")


def get_optional_student(
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
) -> Optional[Student]:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    token = authorization.split(" ", 1)[1].strip()
    payload = decode_access_token(token)
    if not payload or payload.get("role") != "student":
        return None
    return db.query(Student).filter(Student.id == payload.get("user_id")).first()


def require_student(
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
) -> Student:
    """Strict student authentication dependency using SmartLearn's custom HMAC-SHA256 bearer token."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Student authentication is required.")
    token = authorization.split(" ", 1)[1].strip()
    payload = decode_access_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired authentication token.")
    if payload.get("role") != "student":
        raise HTTPException(status_code=403, detail="Student account required.")
    student = db.query(Student).filter(Student.id == payload.get("user_id")).first()
    if not student:
        raise HTTPException(status_code=401, detail="Student account not found.")
    return student
