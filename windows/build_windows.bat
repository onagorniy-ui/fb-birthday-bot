@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul

echo === Локальна збірка FB Birthday Bot для Windows 11 ===

where python >nul 2>&1
if errorlevel 1 (
    echo [ПОМИЛКА] Python не знайдено в PATH. Встановіть Python 3.12+ з python.org.
    pause
    exit /b 1
)

if not exist ".venv_build" (
    echo Створення віртуального середовища .venv_build...
    python -m venv .venv_build
    if errorlevel 1 (
        echo [ПОМИЛКА] Не вдалося створити .venv_build.
        pause
        exit /b 1
    )
)

call ".venv_build\Scripts\activate.bat"
if errorlevel 1 (
    echo [ПОМИЛКА] Не вдалося активувати .venv_build.
    pause
    exit /b 1
)

echo Встановлення залежностей з requirements.txt...
python -m pip install --upgrade pip
pip install -r requirements.txt
if errorlevel 1 (
    echo [ПОМИЛКА] Не вдалося встановити залежності.
    pause
    exit /b 1
)

echo Запуск самоперевірки вихідного коду (--check)...
python birthday_bot_win.py --check
if errorlevel 1 (
    echo [ПОМИЛКА] Самоперевірка birthday_bot_win.py --check не пройдена.
    pause
    exit /b 1
)

echo Компіляція birthday_bot.exe через PyInstaller...
pyinstaller --noconfirm --clean --onefile --console --name birthday_bot --collect-all playwright birthday_bot_win.py
if errorlevel 1 (
    echo [ПОМИЛКА] Помилка компіляції PyInstaller.
    pause
    exit /b 1
)

echo Формування релізної папки dist\FB_Birthday_Bot_Win11\...
if not exist "dist\FB_Birthday_Bot_Win11" mkdir "dist\FB_Birthday_Bot_Win11"
copy /Y "dist\birthday_bot.exe" "dist\FB_Birthday_Bot_Win11\birthday_bot.exe" >nul
copy /Y "greetings.txt" "dist\FB_Birthday_Bot_Win11\greetings.txt" >nul
copy /Y "README_WIN.txt" "dist\FB_Birthday_Bot_Win11\README_WIN.txt" >nul

echo Smoke-тест зібраного birthday_bot.exe (--check)...
"dist\FB_Birthday_Bot_Win11\birthday_bot.exe" --check
if errorlevel 1 (
    echo [ПОМИЛКА] Smoke-тест birthday_bot.exe --check не пройдено.
    pause
    exit /b 1
)

echo.
echo [ГОТОВО] Релізна папка зібрана: "%~dp0dist\FB_Birthday_Bot_Win11"
pause
