# ModelsLab Telegram Bot (Railway Ready)

Production-ready Telegram bot built with Python, persistent SQL database, and full ModelsLab tool integration.

## Features

- Telegram bot with inline keyboard tool grid (no menu system).
- **No access code system**.
- New users get **2 free image-generation trials**.
- After trials are exhausted, users must **buy plan** or **redeem key**.
- Single admin support:
  - Username: `@honeyhoney`
  - Telegram ID: `7872634386`
- Admin can:
  - Generate redeem keys
  - Assign plan duration/limits to keys
  - Manually grant plans
  - View users/keys/usage
- Redeem system validates key expiry and usage limits.
- Usage logging and per-tool usage summary.
- Optional in-memory per-user rate limiting.
- Railway-ready startup (`Procfile`) and environment configuration.

---

## Project Structure

```text
.
├── bot
│   ├── __init__.py
│   ├── config.py
│   ├── database.py
│   ├── logging_config.py
│   ├── main.py
│   ├── models.py
│   ├── telegram_bot.py
│   ├── tool_catalog.py
│   ├── handlers/
│   │   └── __init__.py
│   └── services/
│       ├── __init__.py
│       ├── modelslab_client.py
│       ├── rate_limiter.py
│       └── user_service.py
├── data/
├── .env.example
├── .gitignore
├── Procfile
├── requirements.txt
└── runtime.txt
```

---

## Environment Variables

Copy `.env.example` and set values:

- `TELEGRAM_BOT_TOKEN` (required)
- `MODELSLAB_API_KEY` (required)
- `DATABASE_URL` (default: `sqlite:///data/bot.db`)
- `ADMIN_ID` (default: `7872634386`)
- `ADMIN_USERNAME` (default: `honeyhoney`)
- `BUY_PLAN_URL` (Buy Plan button URL)
- `REQUEST_TIMEOUT_SECONDS` (default: `90`)
- `FETCH_POLL_INTERVAL_SECONDS` (default: `3`)
- `FETCH_POLL_ATTEMPTS` (default: `20`)
- `RATE_LIMIT_PER_MINUTE` (default: `20`)

---

## Install and Run Locally

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m bot.main
```

---

## Database Persistence

This bot uses SQLAlchemy with a persistent SQL database (`DATABASE_URL`).

Stored data includes:

- `user_id`
- `username`
- `trial_used`
- `remaining_trials`
- `plan_status`
- `plan_expiry`
- `redeemed_keys`
- key metadata (`duration_days`, `usage_limit`, `used_count`, `expires_at`, etc.)

### Railway persistence recommendation

For permanent persistence on Railway, set `DATABASE_URL` to a **managed PostgreSQL** instance.

SQLite works for local testing, but Railway redeploys can reset ephemeral filesystem state if no volume is mounted.

---

## Telegram Flow

### `/start`

- New user sees: `You have 2 free image generations.`
- If user has trials or active plan: all ModelsLab tools shown as inline buttons in a grid.
- If no trials and no active plan: blocked with buttons:
  - **Buy Plan**
  - **Redeem Key**

### Tool usage

- User taps a tool button.
- Bot dynamically asks for required fields.
- Bot sends `Processing...` during API execution.
- Bot returns images/text/video/audio based on tool output.
- Trial decrements only when an image tool runs successfully without active plan.

---

## Admin Commands (Only @honeyhoney / 7872634386)

- `/admin` - show admin help
- `/genkey <duration_days> <usage_limit> [expiry_yyyy-mm-dd|none]`
  - Generates redeem key
  - Example: `/genkey 30 100 2026-12-31`
- `/grant <telegram_user_id> <duration_days>`
  - Manually activates plan for a user
- `/users` - list all users and trial/plan status
- `/keys` - list all redeem keys and usage stats
- `/usage` - tool usage counts

---

## Redeem Flow

- User runs `/redeem <KEY>` or taps **Redeem Key** and sends key text.
- Validation checks:
  - Key exists
  - Key active
  - Not expired
  - `used_count < usage_limit`
  - Not previously redeemed by same user
- On success, user plan is activated for key duration.

---

## ModelsLab Tools Included

Inline keyboard includes the available tool set implemented in `bot/tool_catalog.py`, covering:

- Image generation/editing (text2img, img2img, inpaint, outpaint, controlnet, etc.)
- Video APIs
- Voice/audio APIs
- Face swap APIs
- 3D APIs
- Interior APIs

You can expand/adjust per-endpoint required fields in `tool_catalog.py` without changing handler flow.

---

## Railway Deployment Steps

1. Push this repository to GitHub.
2. In Railway, create a new project from the repo.
3. Add environment variables from `.env.example`.
4. Add PostgreSQL service and set `DATABASE_URL` to its connection string.
5. Ensure the start command is:
   - `python -m bot.main`
   (Procfile already provides this for worker process)
6. Deploy.

---

## Notes

- Logging is enabled via Python logging module.
- Error handling is implemented for Telegram handlers and ModelsLab API failures.
- Rate limiting is in-memory by default and resets on restart (optional enhancement requirement).
