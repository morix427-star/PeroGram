#!/usr/bin/env sh
set -eu

: "${TELEGRAM_BOT_TOKEN:?Set TELEGRAM_BOT_TOKEN in the H1Cloud environment}"
: "${PEROGRAM_API_BASE_URL:?Set PEROGRAM_API_BASE_URL to the public HTTPS API URL}"

case "$PEROGRAM_API_BASE_URL" in
  https://*) ;;
  *) echo "PEROGRAM_API_BASE_URL must start with https://" >&2; exit 1 ;;
esac

exec python3 "$(dirname "$0")/telegram_bot.py"
