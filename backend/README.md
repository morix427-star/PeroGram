# PeroGram API

Backend for PeroGram-owned accounts. It does not create, delete, or modify Telegram accounts and does not grant official Telegram Premium or Telegram Stars. The `gram_balance` and `premium` fields are internal PeroGram features.

## Deploy on Render

1. Push this repository to GitHub.
2. In Render, create a PostgreSQL database and copy its Internal Database URL.
3. Create a Web Service from this repository. Set **Root Directory** to `backend`, **Runtime** to Python, **Build Command** to `pip install -r requirements.txt`, and **Start Command** to `uvicorn main:app --host 0.0.0.0 --port $PORT`.
4. Add environment variables:
   - `DATABASE_URL`: the PostgreSQL Internal Database URL
   - `ADMIN_API_KEY`: a long random secret (at least 32 characters). Keep it private; never put it in the Android app or GitHub.
5. Deploy. Check `/health` and open `/docs`.

## API

- `POST /auth/register` — create a PeroGram account (username and password).
- `POST /auth/login` — sign in and receive a bearer token.
- `GET /me` — current PeroGram account.
- Admin endpoints require header `X-Admin-Key: <ADMIN_API_KEY>`:
  - `GET /admin/users?username=name`
  - `GET /admin/users/{id}`
  - `PATCH /admin/users/{id}` with JSON such as `{"premium":true,"gram_delta":100}`
  - `DELETE /admin/users/{id}` disables the PeroGram account; it does not delete a Telegram account.

This is the initial API foundation. Connect the Android client only after deployment and testing. For production, add rate limiting, email/phone verification, audit logs, backups, and a proper admin web interface before opening registration broadly.
