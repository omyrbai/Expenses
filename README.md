# Expenses — household finance MVP

FastAPI + SQLAlchemy 2.0 + MariaDB + Telegram Mini App + optional OpenAI receipt extraction.

## Features in this first complete MVP
- Telegram `/start` authorization using the database
- Backend verification of Telegram Mini App `initData`
- Household users and Telegram identities managed separately
- Shared household financial records, with `created_by`
- Income/expense records, categories, subcategories, cash registers and tags
- Dashboard totals and recent records
- Receipt image extraction in memory; no image is saved by this app

## Local setup (Windows / PyCharm)

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env
```

Edit `.env` with your MariaDB connection, Telegram bot token, public Mini App URL, webhook secret and optional OpenAI API key. Never commit `.env`.

Telegram user authorization is managed through the `users` and `identities` database tables. No Telegram ID or phone-number allowlist is required in `.env`.

Example database URL:
`mysql+pymysql://expenses_user:YOUR_PASSWORD@127.0.0.1:3306/expenses_db?charset=utf8mb4`

If MariaDB is on your VPS, connect from the laptop through an SSH tunnel. Do not expose port 3306 publicly.

## Run locally

```powershell
uvicorn app.main:app --reload
```

API docs: `http://127.0.0.1:8000/docs`. The web interface is at `/`; authenticated access must be opened inside Telegram.

## Telegram setup and deployment

1. Create a bot with BotFather.
2. Set `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBAPP_URL` and a strong `TELEGRAM_WEBHOOK_SECRET` in `.env`.
3. Deploy behind HTTPS, then register the webhook using Telegram's `setWebhook` API with URL `https://YOUR_DOMAIN/api/telegram/webhook` and `secret_token` equal to `TELEGRAM_WEBHOOK_SECRET`.

### User and Telegram Identity Setup

Household users and Telegram identities are managed directly in the database.

1. Insert each household member into the `users` table.
2. Insert each authorized Telegram account into the `identities` table.
3. Link each Telegram identity to its household member using `user_id`.

The bot does not automatically register users or create identities.

Only Telegram accounts with an active identity linked to an active household user can access the Mini App.

## AI receipt privacy

Set `OPENAI_API_KEY` to enable extraction. The app reads the uploaded image into memory and does not save it. The image is transmitted to the AI provider for processing; review the provider's current data handling terms. The first version returns extracted JSON for human review and does not automatically save line items.

## Database

On startup, SQLAlchemy creates missing tables: `users`, `cash_registers`, `categories`, `expenses`. Existing tables are not altered by `create_all`; make sure they match `app/db/models.py`. Add Alembic migrations before changing a live schema.

Example starter data (run once after creating household users and identities):
```sql
INSERT INTO cash_registers (name,currency_code) VALUES ('Cash','UZS'),('Bank card','UZS');
INSERT INTO categories (name,type) VALUES ('Food','outcome'),('Transport','outcome'),('Utilities','outcome'),('Salary','income'),('Other income','income');
```

## Git

`.gitignore` excludes dotfiles/folders except itself and `.env.example`, plus secrets, caches and virtual environments.

```powershell
git add .
git status
git commit -m "Build Expenses MVP"
git push
```

## Important limitations before real household use
- This is an MVP foundation, not a security-audited financial system.
- No edit UI yet; record creation, listing and deletion are implemented.
- Totals currently sum raw amounts and do not convert currencies. Avoid mixed-currency summaries.
- Admin-only permissions for creating categories/cash registers should be added before broader use.
- Receipt extraction is review-only; it does not yet create one record per receipt item.
- Add tests, Alembic migrations, backups, restore testing, rate limits and production monitoring before relying on it for important records.
