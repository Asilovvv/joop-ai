#!/bin/bash
# The whole product on one computer, for a demo without a server. macOS: double-click in Finder; Linux: bash demo.command
#
# First run (about 3 minutes, needs the internet): installs the dependencies into .venv, writes .env with a session
# secret, asks for a demo password and for the model key, and creates the clinic «Демо Стоматология» (login demo)
# ready to be shown: its example confirmed as its own data and its booking page open (create-business --showcase).
# Every run: the site, the panel, the founder console and Telegram polling (python -m joop dev) on this computer and
# on its Wi-Fi address, so a phone in the same network opens the booking page from the QR code and the app signs in
# through «Другой сервер».
#
# Not for real customers: plain http, an address that changes with the network, no backups. A server:
# deploy/setup.sh and docs/deploy.md.
#
# For scripts and tests: JOOP_PYTHON (use this interpreter and install nothing), DEMO_PASSWORD (no question),
# DEMO_MODEL_KEY (the model key, no question), DEMO_PREPARE_ONLY=1 (stop before the server starts), PORT (8000).

cd "$(dirname "$0")" || exit 1

stop() {
  echo
  echo "$1"
  if [ -t 0 ]; then read -r -p "Нажмите Enter, чтобы закрыть."; fi
  exit 1
}

# --- Python and the dependencies -------------------------------------------------------------------------------
if [ -n "$JOOP_PYTHON" ]; then
  PY="$JOOP_PYTHON"
else
  # Finder starts this file without the shell's own settings, so the python3 found first may be the system's old one
  # while Anaconda, Homebrew or python.org has a newer one: take the first 3.11 or newer.
  BASE=""
  for candidate in python3.14 python3.13 python3.12 python3.11 python3 \
      /opt/anaconda3/bin/python3 "$HOME/anaconda3/bin/python3" /opt/miniconda3/bin/python3 "$HOME/miniconda3/bin/python3" \
      /opt/homebrew/bin/python3 /usr/local/bin/python3 /Library/Frameworks/Python.framework/Versions/3.*/bin/python3; do
    if command -v "$candidate" >/dev/null 2>&1 \
        && "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      BASE="$candidate"
      break
    fi
  done
  if [ ! -x .venv/bin/python ]; then
    [ -n "$BASE" ] || stop "Нужен Python 3.11 или новее, он не найден: https://www.python.org/downloads/ — установите и запустите снова."
    echo "Первый запуск: создаю окружение .venv ($("$BASE" --version 2>&1))…"
    "$BASE" -m venv .venv || stop "Не удалось создать окружение .venv."
  fi
  PY=.venv/bin/python
  if [ ! -f .venv/.joop-installed ] || [ requirements.txt -nt .venv/.joop-installed ]; then
    echo "Ставлю зависимости (2–3 минуты, нужен интернет)…"
    "$PY" -m pip install -q --disable-pip-version-check -r requirements.txt \
      || stop "Зависимости не установились: проверьте интернет и запустите ещё раз."
    touch .venv/.joop-installed
  fi
fi

# --- .env: values are written through stdin, never through a command line ----------------------------------------
env_has() {  # a key of .env with a value that is not empty
  "$PY" - "$1" <<'PYTHON'
import sys
from pathlib import Path

path = Path(".env")
lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
found = [line.split("=", 1)[1].strip().strip("\"'") for line in lines if line.strip().startswith(sys.argv[1] + "=")]
sys.exit(0 if found and found[-1] else 1)
PYTHON
}

env_put() {  # the key is $1, the value is read from stdin
  "$PY" -c '
import os
import sys
from pathlib import Path

key, value = sys.argv[1], sys.stdin.read().strip()
path = Path(".env")
lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
kept = [line for line in lines if not line.strip().startswith(key + "=")]
handle = os.open(".env.new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(handle, "w", encoding="utf-8") as out:
    out.write("\n".join([*kept, f"{key}={value}"]) + "\n")
os.replace(".env.new", ".env")
' "$1"
}

if [ ! -f .env ]; then
  (umask 077; echo "# Written by demo.command: a demo on this computer. Never commit this file." > .env)
fi
env_has SESSION_SECRET || "$PY" -c 'import secrets; print(secrets.token_urlsafe(48))' | env_put SESSION_SECRET

# What a server's .env may say must not reach a demo over plain http: the environment wins over the file.
export SECURE_COOKIES=false PUBLIC_BASE_URL=""

# --- the database and the clinic -------------------------------------------------------------------------------
"$PY" -m joop migrate > /dev/null 2>&1 || "$PY" -m joop migrate || stop "База данных не создана: текст ошибки выше."

demo_exists() {
  "$PY" - <<'PYTHON' 2>/dev/null
import sys

from sqlmodel import select

from joop.db import new_session
from joop.models import Business

with new_session() as s:
    sys.exit(0 if s.exec(select(Business).where(Business.slug == "demo")).first() else 1)
PYTHON
}

if ! demo_exists; then
  PASS="$DEMO_PASSWORD"
  if [ -z "$PASS" ]; then
    [ -t 0 ] || stop "Нет терминала для ввода пароля: задайте DEMO_PASSWORD."
    echo
    echo "Придумайте пароль для показа, не короче 12 символов. Им открываются панель клиники (логин demo)"
    echo "и консоль основателя (/owner). При вводе символы не показываются."
    while :; do
      read -r -s -p "Пароль: " PASS; echo
      if [ ${#PASS} -lt 12 ]; then echo "Короче 12 символов — ещё раз."; continue; fi
      read -r -s -p "Ещё раз: " AGAIN; echo
      if [ "$PASS" = "$AGAIN" ]; then break; fi
      echo "Не совпали — ещё раз."
    done
  fi
  [ ${#PASS} -ge 12 ] || stop "Пароль для показа короче 12 символов."
  env_has OWNER_PASSWORD || printf '%s' "$PASS" | env_put OWNER_PASSWORD
  # The password goes in through the environment of this one command: a command line is readable in «ps».
  JOOP_DEMO_PASSWORD="$PASS" "$PY" -c '
import os
import sys

from joop.__main__ import main

sys.exit(main(["create-business", "--slug", "demo", "--name", "Демо Стоматология", "--niche", "dental", "--demo",
               "--showcase", "--password", os.environ.pop("JOOP_DEMO_PASSWORD")]))
' || stop "Клиника не создана: текст ошибки выше."
  unset PASS AGAIN
fi

# --- the model key -----------------------------------------------------------------------------------------------
has_key() { env_has ANTHROPIC_API_KEY || env_has LLM_API_KEY || [ -n "$ANTHROPIC_API_KEY" ] || [ -n "$LLM_API_KEY" ]; }

put_key() {  # the key from stdin, with the provider its beginning names: Anthropic sk-ant-…, Google Gemini AIza…
  "$PY" -c '
import os
import sys
from pathlib import Path

key = sys.stdin.read().strip()
gemini = key.startswith("AIza")  # as deploy/setup.sh tells them; its free tier needs no card (docs/model-providers.md)
values = ({"LLM_PROVIDER": "openai", "LLM_BASE_URL": "https://generativelanguage.googleapis.com/v1beta/openai",
           "LLM_API_KEY": key, "JOOP_MODEL": "gemini-3.8-flash"} if gemini else {"ANTHROPIC_API_KEY": key})
gone = {"ANTHROPIC_API_KEY", "LLM_PROVIDER", "LLM_BASE_URL", "LLM_API_KEY", "JOOP_MODEL"}  # the other provider too
path = Path(".env")
lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
kept = [line for line in lines if line.split("=", 1)[0].strip() not in gone]
handle = os.open(".env.new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(handle, "w", encoding="utf-8") as out:
    out.write("\n".join([*kept, *(f"{k}={v}" for k, v in values.items())]) + "\n")
os.replace(".env.new", ".env")
print("Ключ Google Gemini: отвечает модель gemini-3.8-flash." if gemini else "Ключ Anthropic.")
'
}

ask_key() {
  read -r -s -p "Ключ: " KEY; echo
  KEY=$(printf '%s' "$KEY" | tr -d '[:space:]')
  if [ -n "$KEY" ]; then printf '%s' "$KEY" | put_key; fi
  unset KEY
}

model_answers() {  # one short question to the model, as «python -m joop check --live» asks it
  "$PY" - <<'PYTHON'
import sys

from joop.config import get_settings
from joop.ops import live_model_check

problem = live_model_check(get_settings())
if problem is None:
    print("Модель отвечает: ИИ в чате работает.")
    sys.exit(0)
print(f"Модель НЕ отвечает: {problem}")
sys.exit(1)
PYTHON
}

if ! has_key && [ -n "$DEMO_MODEL_KEY" ]; then
  printf '%s' "$DEMO_MODEL_KEY" | put_key
fi
if ! has_key && [ -t 0 ]; then
  echo
  echo "Ключ модели: Anthropic (platform.claude.com → API keys, начинается с sk-ant-) или бесплатный Google Gemini"
  echo "(aistudio.google.com → Get API key, начинается с AIza). Вставьте его и нажмите Enter: на экране он не"
  echo "показывается и остаётся только в файле .env на этом компьютере."
  echo "Без ключа — просто Enter: всё работает, кроме ответов ИИ в чате."
  ask_key
fi
if has_key; then
  echo "Проверяю ключ модели одним коротким вопросом…"
  if ! model_answers && [ -t 0 ]; then
    echo "Вставьте другой ключ, или просто Enter — показ пойдёт без ответов ИИ."
    ask_key
    model_answers
  fi
else
  echo "Ключа модели нет: ИИ в чате не отвечает, остальное работает."
fi

# --- where it listens --------------------------------------------------------------------------------------------
PORT="${PORT:-8000}"
"$PY" -c 'import socket, sys; sys.exit(0 if socket.socket().connect_ex(("127.0.0.1", int(sys.argv[1]))) else 1)' "$PORT" \
  || stop "Порт $PORT занят: закройте прежнее окно показа (Ctrl+C в нём) или запустите так: PORT=8010 bash demo.command"

ADDRESS=""
for device in en0 en1 en2; do
  ADDRESS=$(ipconfig getifaddr "$device" 2>/dev/null) && [ -n "$ADDRESS" ] && break
done
[ -n "$ADDRESS" ] || ADDRESS=$(hostname -I 2>/dev/null | awk '{print $1}')
SITE="http://${ADDRESS:-127.0.0.1}:$PORT"

echo
echo "Сайт и регистрация:   $SITE/"
echo "Панель клиники:       $SITE/login    логин demo, пароль для показа"
echo "Страница записи:      $SITE/m/demo   QR-код: в панели «Табличка на стойку» → «Запись онлайн»"
echo "Консоль основателя:   $SITE/owner    тот же пароль (OWNER_PASSWORD в .env)"
echo "Приложение:           «Другой сервер» → $SITE"
if [ -n "$ADDRESS" ]; then
  echo "Телефон должен быть в той же сети Wi-Fi, что и этот компьютер. Сеть сменилась — запустите заново:"
  echo "адрес и QR-код станут новыми, а клиника и записи останутся."
else
  echo "Сети нет: страницы открываются только на этом компьютере."
fi
echo "Остановить: Ctrl+C в этом окне."
echo

if [ -n "$DEMO_PREPARE_ONLY" ]; then
  echo "Клиника готова к показу; сервер не запущен (DEMO_PREPARE_ONLY)."
  exit 0
fi

(sleep 4; open "$SITE/login" || xdg-open "$SITE/login") > /dev/null 2>&1 &
"$PY" -m joop dev --slug demo --host 0.0.0.0 --port "$PORT"
code=$?
echo
echo "Сервер остановлен."
if [ -t 0 ]; then read -r -p "Нажмите Enter, чтобы закрыть."; fi
exit $code
