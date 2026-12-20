# Telegram account linking

The API and bot use a six-digit one-time code. Codes expire after five minutes, are stored as SHA-256 hashes, and can be consumed only once.

## Render API service

Add these environment variables to the existing PeroGram API service:

- `TELEGRAM_BOT_TOKEN`: the token from BotFather. Use the same token configured for the bot worker.
- `TELEGRAM_BOT_USERNAME`: `peronumber` (without the @ sign).

Do not put the bot token in Android code, the repository, or chat messages.

## Render bot worker

Create a **Background Worker** from the same GitHub repository and branch:

- Build command: leave empty (the bot uses only Python's standard library).
- Start command: `python backend/telegram_bot.py`
- Environment variable `TELEGRAM_BOT_TOKEN`: the same BotFather token.
- Environment variable `PEROGRAM_API_BASE_URL`: the public HTTPS URL of the existing PeroGram API, including a trailing slash, for example `https://your-api.onrender.com/`.

The GitHub Actions repository secret is not automatically passed to Render. Configure the token separately in the Render environment for both services.

## API contract

- `POST /auth/telegram/link-code` — requires the signed-in PeroGram user's Bearer access token; returns a six-digit code valid for 300 seconds.
- `GET /auth/telegram/status` — requires the same Bearer access token; returns whether Telegram is linked.
- `POST /internal/telegram/confirm-code` — bot-only endpoint; requires `Authorization: Bearer <TELEGRAM_BOT_TOKEN>`.

The Android UI must call the first two endpoints using the authenticated PeroGram account token. The Telegram bot never requests Telegram login codes, passwords, or two-step verification passwords.
