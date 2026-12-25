#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROFILE_DIR="$SCRIPT_DIR/fb_profile"

OPENBOX_PID=""
CHROME_PID=""
X11VNC_PID=""
WEBSOCKIFY_PID=""
CLEANED_UP=0

cleanup() {
    if [ "$CLEANED_UP" -eq 1 ]; then
        return
    fi
    CLEANED_UP=1

    echo ""
    echo "[*] Завершення VNC-сеансу та повернення бота до роботи 24/7..."

    for pid in "$WEBSOCKIFY_PID" "$X11VNC_PID" "$CHROME_PID" "$OPENBOX_PID"; do
        if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
            kill "$pid" 2>/dev/null || true
        fi
    done

    sleep 1

    for pid in "$WEBSOCKIFY_PID" "$X11VNC_PID" "$CHROME_PID" "$OPENBOX_PID"; do
        if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
            kill -9 "$pid" 2>/dev/null || true
        fi
    done

    rm -f \
        "$PROFILE_DIR/SingletonLock" \
        "$PROFILE_DIR/SingletonSocket" \
        "$PROFILE_DIR/SingletonCookie" 2>/dev/null || true

    sudo systemctl start fb-birthday-tg.service
    echo "[+] Telegram-бота знову запущено (fb-birthday-tg.service)."
}

trap cleanup EXIT INT TERM

echo "[*] Тимчасово зупиняємо fb-birthday-tg.service, щоб безпечно відкрити fb_profile..."
sudo systemctl stop fb-birthday-tg.service || true

echo "[*] Перевіряємо, що віртуальний екран fb-xvfb.service працює..."
sudo systemctl start fb-xvfb.service

mkdir -p "$PROFILE_DIR"
rm -f \
    "$PROFILE_DIR/SingletonLock" \
    "$PROFILE_DIR/SingletonSocket" \
    "$PROFILE_DIR/SingletonCookie" 2>/dev/null || true

echo "[*] Запускаємо Openbox, Google Chrome, x11vnc та noVNC (лише на 127.0.0.1)..."
DISPLAY=:99 openbox >/dev/null 2>&1 &
OPENBOX_PID=$!

DISPLAY=:99 google-chrome-stable \
    --user-data-dir="$PROFILE_DIR" \
    --no-first-run \
    --no-default-browser-check \
    --disable-dev-shm-usage \
    --window-size=1280,900 \
    "https://www.facebook.com/messages" >/dev/null 2>&1 &
CHROME_PID=$!

x11vnc -display :99 -localhost -nopw -forever -shared -quiet >/dev/null 2>&1 &
X11VNC_PID=$!

websockify --web=/usr/share/novnc/ 127.0.0.1:6080 127.0.0.1:5900 >/dev/null 2>&1 &
WEBSOCKIFY_PID=$!

cat <<'EOF'

========================================================================
  Захищений екран для входу у Facebook готовий!
========================================================================

1. Відкрийте НОВЕ вікно Терміналу на вашому Mac і прокиньте SSH-тунель
   (оберіть один із двох варіантів):

   Варіант А (через gcloud CLI):
     gcloud compute ssh fb-bot-vm --zone=us-central1-a -- -L 6080:localhost:6080

   Варіант Б (звичайний SSH, якщо налаштовано ключ):
     ssh -L 6080:localhost:6080 ВАШ_USER@ЗОВНІШНІЙ_IP_СЕРВЕРА

2. У браузері на вашому Mac відкрийте адресу:
     http://localhost:6080/vnc.html

3. Натисніть кнопку "Connect".
   - Увійдіть у свій акаунт Facebook (логін, пароль, 2FA).
   - Відкрийте будь-який зашифрований чат у Messenger, введіть PIN-код
     (якщо запитає) та поставте галочку "Запам'ятати браузер".

4. Коли вхід успішно завершено — поверніться в ЦЕЙ термінал і натисніть:
     Ctrl+C

   Скрипт сам акуратно закриє браузер і VNC та запустить Telegram-бота 24/7.
========================================================================
EOF

wait "$WEBSOCKIFY_PID"
