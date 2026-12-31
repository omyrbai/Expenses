
import httpx
from app.core.config import settings
# from import_legacy_data import handle_import_update


async def tg(method: str, payload: dict):
    if not settings.telegram_bot_token:
        raise RuntimeError("Telegram bot token is missing.")

    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.post(
            f"https://api.telegram.org/bot{settings.telegram_bot_token}/{method}",
            json=payload,
        )
        r.raise_for_status()
        body = r.json()

        if not body.get("ok"):
            raise RuntimeError(str(body))

        return body.get("result")


async def send_notification(telegram_id: int, message: str):
    await tg(
        "sendMessage",
        {
            "chat_id": telegram_id,
            "text": message,
            "parse_mode": "HTML",
        },
    )

async def notify_recipients(telegram_ids: list[int], message: str):
    for telegram_id in telegram_ids:
        try:
            await send_notification(telegram_id, message)
        except Exception:
            import logging
            logging.exception(
                "Failed to send notification to Telegram ID %s",
                telegram_id,
            )


async def handle_update(update: dict, db):
    message = update.get("message")
    if not message:
        return

    if message.get("chat", {}).get("type") != "private":
        return

    # if await handle_import_update(update, db):
    #     return

    # Only handle /start commands
    if not message.get("text", "").startswith("/start"):
        return

    chat_id = message["chat"]["id"]
    sender = message.get("from", {})
    telegram_id = sender.get("id")

    if not telegram_id:
        return

    from app.db.models import Identity

    # Find the Telegram identity and its linked household user
    identity = (
        db.query(Identity)
        .filter(Identity.telegram_id == telegram_id)
        .first()
    )

    if not identity or not identity.is_active:
        await tg(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": "Your Telegram account is not authorized to use Expenses.",
                "reply_markup": {"remove_keyboard": True},
            },
        )
        return

    user = identity.user

    if not user or not user.is_active:
        await tg(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": "Your Telegram account is not authorized to use Expenses.",
                "reply_markup": {"remove_keyboard": True},
            },
        )
        return

    # Authorized user: provide Mini App access
    if settings.telegram_webapp_url:
        markup = {
            "inline_keyboard": [
                [
                    {
                        "text": "Open Expenses",
                        "web_app": {
                            "url": settings.telegram_webapp_url
                        },
                    }
                ]
            ]
        }

        text = "Welcome to Expenses. Open the app below:"
    else:
        markup = None
        text = "Mini App URL is not configured yet."

    # Remove the old reply keyboard
    await tg(
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": text,
            "reply_markup": {"remove_keyboard": True},
        },
    )

    # Send the inline Web App button
    if markup:
        await tg(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": "Open Expenses:",
                "reply_markup": markup,
            },
        )