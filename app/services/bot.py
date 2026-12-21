import httpx
from app.core.config import settings

async def tg(method: str, payload: dict):
    if not settings.telegram_bot_token:
        raise RuntimeError("Telegram bot token is missing.")
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.post(f"https://api.telegram.org/bot{settings.telegram_bot_token}/{method}", json=payload)
        r.raise_for_status()
        body = r.json()
        if not body.get("ok"):
            raise RuntimeError(str(body))
        return body.get("result")

async def handle_update(update: dict, db):
    message = update.get("message")
    if not message:
        return
    chat_id = message["chat"]["id"]
    sender = message.get("from", {})
    if message.get("text", "").startswith("/start"):
        await tg("sendMessage", {"chat_id": chat_id, "text": "Welcome to Expenses. Share your own phone number to verify access.", "reply_markup": {"keyboard": [[{"text": "Share phone number", "request_contact": True}]], "resize_keyboard": True, "one_time_keyboard": True}})
        return
    contact = message.get("contact")
    if not contact:
        return
    if contact.get("user_id") != sender.get("id"):
        await tg("sendMessage", {"chat_id": chat_id, "text": "Please share your own contact using the button."})
        return
    phone = contact.get("phone_number", "").replace(" ", "")
    if not phone.startswith("+"):
        phone = "+" + phone
    if phone not in settings.allowed_phones:
        await tg("sendMessage", {"chat_id": chat_id, "text": "This phone number is not authorized."})
        return
    from app.db.models import User
    user = db.query(User).filter(User.telegram_id == sender["id"]).first() or db.query(User).filter(User.phone_number == phone).first()
    if user:
        user.telegram_id, user.phone_number = sender["id"], phone
        user.first_name = sender.get("first_name", "User")
        user.last_name = sender.get("last_name")
        user.is_active = True
    else:
        user = User(telegram_id=sender["id"], phone_number=phone, first_name=sender.get("first_name", "User"), last_name=sender.get("last_name"), role="owner" if db.query(User).count() == 0 else "member")
        db.add(user)
    db.commit()
    if settings.telegram_webapp_url:
        markup = {"keyboard": [[{"text": "Open Expenses", "web_app": {"url": settings.telegram_webapp_url}}]], "resize_keyboard": True}
        text = "Your phone number is verified. Open Expenses:"
    else:
        markup, text = {"remove_keyboard": True}, "Your phone number is verified. Mini App URL is not configured yet."
    await tg("sendMessage", {"chat_id": chat_id, "text": text, "reply_markup": markup})
