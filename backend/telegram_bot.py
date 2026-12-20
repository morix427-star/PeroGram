"""PeroGram Telegram account-linking bot.

Run as a Render Background Worker:
  python backend/telegram_bot.py

Required environment:
  TELEGRAM_BOT_TOKEN   BotFather token (also configured on the API service)
  PEROGRAM_API_BASE_URL  Public base URL of the PeroGram API, e.g. https://example.onrender.com/
"""
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
API_BASE = os.getenv("PEROGRAM_API_BASE_URL", "").strip().rstrip("/") + "/"
if not TOKEN:
    raise RuntimeError("TELEGRAM_BOT_TOKEN is required")
if not API_BASE.startswith("https://"):
    raise RuntimeError("PEROGRAM_API_BASE_URL must be an HTTPS URL")

BOT_API = f"https://api.telegram.org/bot{TOKEN}/"


def telegram(method, payload=None, timeout=40):
    data = urllib.parse.urlencode(payload or {}).encode()
    request = urllib.request.Request(BOT_API + method, data=data)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not result.get("ok"):
        raise RuntimeError(f"Telegram API error in {method}")
    return result["result"]


def confirm_code(code, telegram_user_id, telegram_username):
    payload = json.dumps({
        "code": code,
        "telegram_user_id": telegram_user_id,
        "telegram_username": telegram_username,
    }).encode("utf-8")
    request = urllib.request.Request(
        API_BASE + "internal/telegram/confirm-code",
        data=payload,
        headers={
            "Authorization": "Bearer " + TOKEN,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        try:
            body = json.loads(error.read().decode("utf-8"))
        except Exception:
            body = {}
        return error.code, body


def reply(chat_id, text):
    telegram("sendMessage", {"chat_id": chat_id, "text": text})


def handle_update(update):
    message = update.get("message") or update.get("edited_message")
    if not message or not message.get("from") or not message.get("chat"):
        return
    chat = message["chat"]
    if chat.get("type") != "private":
        return
    chat_id = chat["id"]
    sender = message["from"]
    text = (message.get("text") or "").strip()

    if text.startswith("/start") or text.startswith("/help"):
        reply(chat_id,
              "Привязка Telegram к PeroGram.\n\n"
              "1. Открой PeroGram и выбери «Привязать аккаунт».\n"
              "2. Получи одноразовый код.\n"
              "3. Отправь сюда только этот 6-значный код.\n\n"
              "Код действует 5 минут и используется один раз. "
              "Никогда не отправляй сюда пароль или код входа в Telegram.")
        return

    if not re.fullmatch(r"[0-9]{6}", text):
        reply(chat_id, "Отправь 6-значный одноразовый код из приложения PeroGram.")
        return

    status, body = confirm_code(text, int(sender["id"]), sender.get("username"))
    if status == 200 and body.get("ok"):
        reply(chat_id, "Готово! Telegram успешно привязан к аккаунту PeroGram @" +
              str(body.get("username", "")) + ".")
    elif status == 409:
        reply(chat_id, "Этот аккаунт PeroGram или Telegram уже привязан к другой учётной записи.")
    elif status == 400:
        reply(chat_id, "Код неверный, уже использован или истёк. Создай новый код в PeroGram.")
    elif status == 404:
        reply(chat_id, "Аккаунт PeroGram недоступен. Создай новый код и попробуй снова.")
    else:
        reply(chat_id, "Не удалось подтвердить код. Попробуй позже.")


def main():
    print("PeroGram linking bot started", flush=True)
    offset = None
    while True:
        try:
            params = {"timeout": 30, "allowed_updates": json.dumps(["message"])}
            if offset is not None:
                params["offset"] = offset
            updates = telegram("getUpdates", params, timeout=40)
            for update in updates:
                offset = int(update["update_id"]) + 1
                try:
                    handle_update(update)
                except Exception as error:
                    print(f"Update handling failed: {type(error).__name__}", flush=True)
        except Exception as error:
            print(f"Polling failed: {type(error).__name__}", flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
