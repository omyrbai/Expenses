import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import Identity, User


def get_current_identity(db: Session, init_data: str | None) -> Identity:
    if not settings.telegram_bot_token:
        raise HTTPException(503, "Telegram bot is not configured.")

    if not init_data:
        raise HTTPException(401, "Open this app from the Telegram bot.")

    parsed_data = parse_qsl(init_data, keep_blank_values=True)

    if len(parsed_data) != len({key for key, _ in parsed_data}):
        raise HTTPException(401, "Duplicate Telegram authentication parameters.")

    data = dict(parsed_data)

    received_hash = data.pop("hash", None)
    if not received_hash:
        raise HTTPException(401, "Missing Telegram authentication hash.")

    check = "\n".join(
        f"{key}={value}"
        for key, value in sorted(data.items())
    )

    secret = hmac.new(
        b"WebAppData",
        settings.telegram_bot_token.encode(),
        hashlib.sha256,
    ).digest()

    expected = hmac.new(
        secret,
        check.encode(),
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(expected, received_hash):
        raise HTTPException(401, "Invalid Telegram authentication data.")

    try:
        auth_date = int(data["auth_date"])

        if auth_date > time.time():
            raise HTTPException(401, "Invalid Telegram authentication date.")

        if time.time() - auth_date > 86400:
            raise HTTPException(401, "Telegram authentication data expired.")

        telegram_user = json.loads(data["user"])
        telegram_id = int(telegram_user["id"])

    except (KeyError, ValueError, json.JSONDecodeError):
        raise HTTPException(401, "Invalid Telegram user data.")

    identity = (
        db.query(Identity)
        .filter(Identity.telegram_id == telegram_id)
        .first()
    )

    if not identity or not identity.is_active:
        raise HTTPException(403, "Your Telegram account is not authorized.")

    user = identity.user

    if not user or not user.is_active:
        raise HTTPException(403, "Your Telegram account is not authorized.")

    return identity

def get_current_user(db: Session, init_data: str | None) -> User:
    identity = get_current_identity(db, init_data)
    return identity.user