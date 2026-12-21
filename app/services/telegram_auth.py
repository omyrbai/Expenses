import hashlib, hmac, json, time
from urllib.parse import parse_qsl
from fastapi import HTTPException
from sqlalchemy.orm import Session
from app.core.config import settings
from app.db.models import User

def get_current_user(db: Session, init_data: str | None) -> User:
    if not settings.telegram_bot_token:
        raise HTTPException(503, "Telegram bot is not configured.")
    if not init_data:
        raise HTTPException(401, "Open this app from the Telegram bot.")
    data = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = data.pop("hash", None)
    if not received_hash:
        raise HTTPException(401, "Missing Telegram authentication hash.")
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", settings.telegram_bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received_hash):
        raise HTTPException(401, "Invalid Telegram authentication data.")
    try:
        if time.time() - int(data["auth_date"]) > 86400:
            raise HTTPException(401, "Telegram authentication data expired.")
        telegram_user = json.loads(data["user"])
    except (KeyError, ValueError, json.JSONDecodeError):
        raise HTTPException(401, "Invalid Telegram user data.")
    user = db.query(User).filter(User.telegram_id == int(telegram_user["id"])).first()
    if not user or not user.is_active:
        raise HTTPException(403, "Your Telegram account is not authorized.")
    return user
