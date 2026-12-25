#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ "${EUID:-$(id -u)}" -eq 0 ]; then
    echo "[ПОМИЛКА] Запускайте цей скрипт БЕЗ sudo:"
    echo "  bash $SCRIPT_DIR/setup_ubuntu.sh"
    exit 1
fi
if [ "$(dpkg --print-architecture)" != "amd64" ]; then
    echo "[ПОМИЛКА] Потрібна архітектура x86_64 (amd64) для офіційного Google Chrome."
    echo "При створенні VM у Google Cloud оберіть Ubuntu 24.04 LTS (x86/64, amd64)."
    exit 1
fi
CURRENT_USER="$USER"
CURRENT_GROUP="$(id -gn "$CURRENT_USER")"

echo "============================================================"
echo "  Налаштування FB Birthday Bot (Ubuntu 22.04 / 24.04 LTS)"
echo "============================================================"

# Часовий пояс України (щоб дати іменинників завжди збігалися з Києвом, навіть на VM у США)
sudo timedatectl set-timezone Europe/Sofia || true

# Фіксуємо NOPASSWD sudo для поточного користувача (щоб Google Cloud Browser SSH не забирав sudo після закінчення 5-хв тимчасового ключа)
if [ ! -f "/etc/sudoers.d/99-$CURRENT_USER" ]; then
    echo "$CURRENT_USER ALL=(ALL:ALL) NOPASSWD: ALL" | sudo tee "/etc/sudoers.d/99-$CURRENT_USER" >/dev/null
    sudo chmod 440 "/etc/sudoers.d/99-$CURRENT_USER"
fi

# 1. Налаштування 3 ГБ Swap на SSD (/swapfile)
echo "[1/6] Перевірка та налаштування 3 ГБ Swap (/swapfile)..."
if swapon --show=NAME --noheadings | grep -qx "/swapfile"; then
    echo "  -> /swapfile вже активний."
else
    if [ ! -f /swapfile ]; then
        sudo fallocate -l 3G /swapfile
        sudo chmod 600 /swapfile
        sudo mkswap /swapfile
    else
        sudo chmod 600 /swapfile
    fi
    sudo swapon /swapfile
fi

if ! grep -qE '^/swapfile\s' /etc/fstab; then
    echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
    echo "  -> Додано /swapfile до /etc/fstab."
fi

if [ ! -f /etc/sysctl.d/99-swappiness.conf ] || ! grep -q '^vm.swappiness=15$' /etc/sysctl.d/99-swappiness.conf; then
    echo 'vm.swappiness=15' | sudo tee /etc/sysctl.d/99-swappiness.conf >/dev/null
    sudo sysctl -p /etc/sysctl.d/99-swappiness.conf >/dev/null
    echo "  -> Встановлено vm.swappiness=15."
fi

# 2. Системні пакети та шрифти (зокрема кирилиця та емодзі)
echo "[2/6] Встановлення системних пакетів і шрифтів..."
sudo apt-get update
sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y \
    xvfb \
    x11vnc \
    novnc \
    websockify \
    openbox \
    python3-venv \
    python3-pip \
    curl \
    wget \
    gnupg \
    ca-certificates \
    fonts-noto-color-emoji \
    fonts-dejavu-core \
    fonts-liberation

# 3. Google Chrome Stable
echo "[3/6] Перевірка Google Chrome Stable..."
if command -v google-chrome-stable >/dev/null 2>&1; then
    echo "  -> Google Chrome Stable вже встановлено: $(google-chrome-stable --version)"
else
    CHROME_DEB="/tmp/google-chrome-stable_current_amd64.deb"
    wget -q -O "$CHROME_DEB" "https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb"
    sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y "$CHROME_DEB"
    rm -f "$CHROME_DEB"
    echo "  -> Google Chrome Stable встановлено."
fi

# 4. Віртуальне середовище Python
echo "[4/6] Налаштування Python .venv та залежностей..."
if [ ! -d "$SCRIPT_DIR/.venv" ]; then
    python3 -m venv "$SCRIPT_DIR/.venv"
fi
"$SCRIPT_DIR/.venv/bin/pip" install --upgrade pip
"$SCRIPT_DIR/.venv/bin/pip" install -r "$SCRIPT_DIR/requirements.txt"

# 5. Інтерактивне створення .env
echo "[5/6] Перевірка файлу секретів .env..."
ENV_FILE="$SCRIPT_DIR/.env"
if [ -f "$ENV_FILE" ]; then
    echo "  -> Файл $ENV_FILE вже існує. Пропускаємо створення."
else
    echo ""
    echo "Введіть дані для Telegram-бота (вони збережуться лише локально у .env):"
    TELEGRAM_BOT_TOKEN=""
    while [ -z "$TELEGRAM_BOT_TOKEN" ]; do
        read -r -p "  TELEGRAM_BOT_TOKEN (від @BotFather): " TELEGRAM_BOT_TOKEN
    done

    TELEGRAM_ALLOWED_USER_ID=""
    while [ -z "$TELEGRAM_ALLOWED_USER_ID" ]; do
        read -r -p "  TELEGRAM_ALLOWED_USER_ID (ваш числовий ID від @userinfobot): " TELEGRAM_ALLOWED_USER_ID
    done

    cat > "$ENV_FILE" <<EOF
TELEGRAM_BOT_TOKEN=$TELEGRAM_BOT_TOKEN
TELEGRAM_ALLOWED_USER_ID=$TELEGRAM_ALLOWED_USER_ID
EOF
    echo "  -> Файл .env створено."
fi
chmod 600 "$ENV_FILE"

# 6. Налаштування двох systemd сервісів для роботи 24/7
echo "[6/6] Налаштування systemd сервісів (fb-xvfb та fb-birthday-tg)..."

sudo tee /etc/systemd/system/fb-xvfb.service >/dev/null <<'EOF'
[Unit]
Description=Xvfb Virtual Display :99 for FB Birthday Bot
After=network.target

[Service]
Type=simple
ExecStart=/usr/bin/Xvfb :99 -screen 0 1280x900x24 -ac +extension GLX +render -noreset
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

sudo tee /etc/systemd/system/fb-birthday-tg.service >/dev/null <<EOF
[Unit]
Description=FB Birthday Bot Telegram Control Daemon
After=network-online.target fb-xvfb.service
Wants=network-online.target
Requires=fb-xvfb.service

[Service]
Type=simple
User=$CURRENT_USER
Group=$CURRENT_GROUP
WorkingDirectory=$SCRIPT_DIR
Environment=DISPLAY=:99
Environment=PYTHONUNBUFFERED=1
ExecStart=$SCRIPT_DIR/.venv/bin/python $SCRIPT_DIR/telegram_bot.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now fb-xvfb.service fb-birthday-tg.service

echo ""
echo "============================================================"
echo "  Готово! Обидва сервіси запущено."
echo "============================================================"
echo ""
echo "Наступні кроки:"
echo "1. Виконайте одноразовий вхід у Facebook (і введіть PIN Messenger):"
echo "     bash $SCRIPT_DIR/start_vnc_login.sh"
echo ""
echo "2. Відкрийте свого бота у Telegram на iPhone та надішліть /start,"
echo "   щоб перевірити іменинників, змінити тексти або запустити привітання."
echo ""
echo "Корисна перевірка стану сервісу:"
echo "  sudo systemctl status fb-birthday-tg.service"
echo ""
