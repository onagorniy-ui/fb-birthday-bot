#!/usr/bin/env python3
"""Telegram-інтерфейс для ручного керування ботом привітань у Facebook."""

from __future__ import annotations

import argparse
import ast
import asyncio
import concurrent.futures
from datetime import date
import html
import logging
import os
from pathlib import Path
import re
import sys
import threading
from types import SimpleNamespace
from typing import Any, Callable

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

ENV_FILE = BASE_DIR / ".env"

# Кнопки головного меню (ReplyKeyboardMarkup)
BTN_GREET_NOW = "🚀 Привітати зараз"
BTN_WHO_TODAY = "👀 Хто сьогодні іменинник?"
BTN_CURRENT_TEXTS = "📝 Поточні тексти"
BTN_SERVER_STATUS = "📊 Статус сервера"
BTN_EDIT_MALE = "✏️ Змінити [ЧОЛОВІКИ]"
BTN_EDIT_FEMALE = "✏️ Змінити [ЖІНКИ]"
BTN_CANCEL = "❌ Скасувати"

CB_RUN_GREET_NOW = "run_greet_now"

UNAUTHORIZED_MSG = "⛔ Доступ заборонено. Ваш ID не у списку дозволених."
VNC_LOGIN_HINT = "bash ~/fb-birthday-bot/telegram-cloud/start_vnc_login.sh"
PIN_PROMPT_CAPTION = (
    "🔐 Messenger просить PIN-код шифрування чатів.\n"
    "Надішліть 6 цифр вашого PIN-коду повідомленням у відповідь "
    "(очікую 2 хвилини) або натисніть /cancel_pin:"
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
# Приховуємо службові запити httpx/httpcore, щоб токен бота не світився в journalctl
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger("telegram_bot")


def _h(value: Any) -> str:
    """Екранує спецсимволи для безпечного HTML-форматування в Telegram."""
    return html.escape(str(value), quote=False)


def parse_env_lines(text: str) -> dict[str, str]:
    """Простий парсер .env-файлу (fallback без python-dotenv)."""
    parsed: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if not key:
            continue
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        elif " #" in val:
            val = val.split(" #", 1)[0].rstrip()
        parsed[key] = val
    return parsed


def load_env_file(env_path: Path = ENV_FILE) -> None:
    """Підвантажує змінні з .env через python-dotenv або вбудований парсер."""
    if not env_path.is_file():
        return
    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(dotenv_path=env_path, override=False)
        return
    except ImportError:
        pass

    try:
        content = env_path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning("Не вдалося прочитати %s: %s", env_path, exc)
        return

    for key, val in parse_env_lines(content).items():
        os.environ.setdefault(key, val)


def load_config(env_path: Path = ENV_FILE) -> tuple[str, int]:
    """Читає та валідує TELEGRAM_BOT_TOKEN і TELEGRAM_ALLOWED_USER_ID."""
    load_env_file(env_path)
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError(
            "Не задано TELEGRAM_BOT_TOKEN. Додайте його у .env або змінні середовища."
        )

    raw_uid = os.environ.get("TELEGRAM_ALLOWED_USER_ID", "").strip()
    if not raw_uid:
        raise RuntimeError(
            "Не задано TELEGRAM_ALLOWED_USER_ID. Додайте числовий Telegram ID власника у .env."
        )
    try:
        allowed_uid = int(raw_uid)
    except ValueError as exc:
        raise RuntimeError(
            f"TELEGRAM_ALLOWED_USER_ID має бути цілим числом, отримано: {raw_uid!r}"
        ) from exc

    return token, allowed_uid


def parse_meminfo_text(text: str) -> dict[str, int]:
    """Парсить /proc/meminfo і повертає значення у КБ."""
    metrics: dict[str, int] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        match = re.search(r"(\d+)", rest)
        if match:
            metrics[key.strip()] = int(match.group(1))
    if "MemAvailable" not in metrics and "MemFree" in metrics:
        metrics["MemAvailable"] = metrics["MemFree"]
    return {
        "MemTotal": metrics.get("MemTotal", 0),
        "MemAvailable": metrics.get("MemAvailable", 0),
        "SwapTotal": metrics.get("SwapTotal", 0),
        "SwapFree": metrics.get("SwapFree", 0),
    }


def read_linux_meminfo(path: Path = Path("/proc/meminfo")) -> dict[str, int] | None:
    """Читає стан RAM і Swap з /proc/meminfo на Linux (без зовнішніх бібліотек)."""
    if not path.is_file():
        return None
    try:
        return parse_meminfo_text(path.read_text(encoding="utf-8"))
    except OSError:
        return None


def extract_pin_digits(text: str) -> str | None:
    """Повертає 4–8 цифр PIN-коду, якщо повідомлення містить лише PIN."""
    stripped = (text or "").strip()
    if not stripped or not re.fullmatch(r"[\d\s\-]{4,16}", stripped):
        return None
    digits = re.sub(r"\D", "", stripped)
    if 4 <= len(digits) <= 8:
        return digits
    return None


def split_message(text: str, max_len: int = 4000) -> list[str]:
    """Розбиває довгий текст на частини в межах ліміту Telegram (4096 символів)."""
    if len(text) <= max_len:
        return [text]
    chunks: list[str] = []
    current_lines: list[str] = []
    current_len = 0
    for line in text.splitlines(keepends=True):
        if len(line) > max_len:
            if current_lines:
                chunks.append("".join(current_lines).rstrip("\n"))
                current_lines = []
                current_len = 0
            for start in range(0, len(line), max_len):
                chunks.append(line[start : start + max_len])
            continue
        if current_len + len(line) > max_len and current_lines:
            chunks.append("".join(current_lines).rstrip("\n"))
            current_lines = [line]
            current_len = len(line)
        else:
            current_lines.append(line)
            current_len += len(line)
    if current_lines:
        chunks.append("".join(current_lines).rstrip("\n"))
    return chunks or [text[:max_len]]


def _gender_label(gender: str) -> str:
    return "жін." if gender == "female" else "чол."


def format_greetings_text(male_tpl: str, female_tpl: str) -> str:
    """Форматує поточні чоловічий і жіночий шаблони привітань."""
    return (
        "📝 <b>Поточні шаблони привітань</b>\n\n"
        f"👨 <b>Чоловічий:</b>\n<code>{_h(male_tpl)}</code>\n\n"
        f"👩 <b>Жіночий:</b>\n<code>{_h(female_tpl)}</code>"
    )


def format_login_needed_text(error: str = "") -> str:
    """Повідомлення про необхідність одноразового входу у Facebook через VNC."""
    lines = [
        "🔐 <b>Потрібен вхід у Facebook</b>",
        "",
        "Збережена сесія браузера відсутня або потребує повторної авторизації.",
        "Щоб увійти один раз через VNC на сервері, виконайте:",
        f"<code>{_h(VNC_LOGIN_HINT)}</code>",
    ]
    if error:
        lines.extend(["", f"<i>Деталі: {_h(error)}</i>"])
    return "\n".join(lines)


def _collect_skipped_lines(report: Any) -> list[str]:
    lines: list[str] = []
    seen_names: set[str] = set()
    for res in getattr(report, "results", []) or []:
        if getattr(res, "status", "") == "skipped":
            name = getattr(res, "name", "")
            reason = getattr(res, "reason", "")
            seen_names.add(name)
            if reason:
                lines.append(f"• {_h(name)} — {_h(reason)}")
            else:
                lines.append(f"• {_h(name)}")
    for name in getattr(report, "skipped_names", []) or []:
        if name not in seen_names:
            lines.append(f"• {_h(name)}")
    return lines


def format_dry_run_report(report: Any) -> tuple[str, bool]:
    """Форматує звіт dry_run=True і повертає (html_text, has_ready_people)."""
    if getattr(report, "needs_login", False):
        return format_login_needed_text(getattr(report, "error", "")), False

    results = getattr(report, "results", []) or []
    ready = [r for r in results if getattr(r, "status", "") == "preview"]
    failed = [r for r in results if getattr(r, "status", "") == "failed"]
    skipped_lines = _collect_skipped_lines(report)

    total_found = getattr(report, "total_found", 0)
    already_sent = getattr(report, "already_sent_count", 0)
    duration_sec = getattr(report, "duration_sec", 0)

    lines = [
        "👀 <b>Іменинники сьогодні</b>",
        "",
        f"🎂 Знайдено всього: <b>{total_found}</b>",
        f"✅ Вже привітано сьогодні: <b>{already_sent}</b>",
    ]

    if ready:
        lines.append("")
        lines.append(f"📋 <b>Готові до привітання ({len(ready)}):</b>")
        for idx, person in enumerate(ready, start=1):
            g_label = _gender_label(getattr(person, "gender", "male"))
            note = getattr(person, "gender_note", "") or getattr(person, "how", "")
            meta = f"{g_label}, {note}" if note else g_label
            conf_mark = " ⚠️" if getattr(person, "confidence", "") == "check" else ""
            lines.append(
                f"{idx}. <b>{_h(person.name)}</b> → «{_h(person.vocative)}» "
                f"({_h(meta)}){conf_mark}"
            )
    elif getattr(report, "ok", True):
        lines.append("")
        if total_found == 0:
            lines.append("🎉 Сьогодні у друзів немає днів народження.")
        elif already_sent > 0 and not skipped_lines and not failed:
            lines.append("🎉 Усіх сьогоднішніх іменинників вже привітано!")
        else:
            lines.append("ℹ️ Немає нових іменинників для привітання.")

    if skipped_lines:
        lines.append("")
        lines.append(f"⏭ <b>Пропущені ({len(skipped_lines)}):</b>")
        lines.extend(skipped_lines)

    if failed:
        lines.append("")
        lines.append(f"❌ <b>Помилки ({len(failed)}):</b>")
        for person in failed:
            reason = getattr(person, "reason", "") or "невідома помилка"
            lines.append(f"• <b>{_h(person.name)}</b> — {_h(reason)}")

    error_text = getattr(report, "error", "")
    if not getattr(report, "ok", True) and error_text:
        lines.append("")
        lines.append(f"⚠️ <b>Помилка:</b> {_h(error_text)}")

    lines.append("")
    lines.append(f"⏱ Перевірено за <b>{duration_sec} с</b>")
    return "\n".join(lines), bool(ready)


def format_run_report(report: Any) -> str:
    """Форматує фінальний звіт після розсилки привітань (dry_run=False)."""
    if getattr(report, "needs_login", False):
        return format_login_needed_text(getattr(report, "error", ""))

    results = getattr(report, "results", []) or []
    sent = [r for r in results if getattr(r, "status", "") == "sent"]
    failed = [r for r in results if getattr(r, "status", "") == "failed"]
    skipped_lines = _collect_skipped_lines(report)

    ok = getattr(report, "ok", True)
    failed_count = getattr(report, "failed_count", len(failed))
    header = (
        "🎉 <b>Привітання завершено</b>"
        if ok and failed_count == 0
        else "⚠️ <b>Привітання завершено з помилками</b>"
    )

    lines = [
        header,
        "",
        f"🎂 Знайдено іменинників: <b>{getattr(report, 'total_found', 0)}</b>",
        f"✅ Привітано зараз: <b>{getattr(report, 'sent_count', len(sent))}</b>",
        f"📌 Вже було привітано раніше: <b>{getattr(report, 'already_sent_count', 0)}</b>",
        f"❌ Помилок: <b>{failed_count}</b>",
        f"⏱ Час виконання: <b>{getattr(report, 'duration_sec', 0)} с</b>",
    ]

    if sent:
        lines.append("")
        lines.append(f"✅ <b>Успішно привітані ({len(sent)}):</b>")
        for idx, person in enumerate(sent, start=1):
            g_label = _gender_label(getattr(person, "gender", "male"))
            lines.append(
                f"{idx}. <b>{_h(person.name)}</b> → «{_h(person.vocative)}» ({g_label})"
            )

    if skipped_lines:
        lines.append("")
        lines.append(f"⏭ <b>Пропущені ({len(skipped_lines)}):</b>")
        lines.extend(skipped_lines)

    if failed:
        lines.append("")
        lines.append(f"❌ <b>Не вдалося привітати ({len(failed)}):</b>")
        for idx, person in enumerate(failed, start=1):
            reason = getattr(person, "reason", "") or "невідома помилка"
            lines.append(f"{idx}. <b>{_h(person.name)}</b> — {_h(reason)}")

    error_text = getattr(report, "error", "")
    if not ok and error_text:
        lines.append("")
        lines.append(f"⚠️ <b>Деталі помилки:</b> {_h(error_text)}")

    return "\n".join(lines)


def format_status_text(
    profile_dir: Path,
    sent_data: dict[str, Any],
    meminfo: dict[str, int] | None,
    is_busy: bool,
    today_iso: str | None = None,
) -> str:
    """Форматує повідомлення статусу сервера для iPhone."""
    today = today_iso or date.today().isoformat()
    has_profile = profile_dir.is_dir() and any(profile_dir.iterdir())
    profile_line = (
        f"✅ Збережена (<code>{_h(profile_dir)}</code>)"
        if has_profile
        else f"⚠️ Відсутня або порожня (<code>{_h(profile_dir)}</code>)"
    )

    sent_date = sent_data.get("date", "") if isinstance(sent_data, dict) else ""
    sent_items = sent_data.get("sent", []) if isinstance(sent_data, dict) else []
    if sent_date == today:
        sent_line = f"<b>{len(sent_items)}</b> (за {_h(today)})"
    elif sent_date:
        sent_line = f"<b>0</b> за сьогодні (останній запуск: {_h(sent_date)}, {len(sent_items)} шт.)"
    else:
        sent_line = "<b>0</b>"

    if meminfo is not None:
        mem_total_mb = meminfo["MemTotal"] // 1024
        mem_avail_mb = meminfo["MemAvailable"] // 1024
        mem_used_mb = max(0, mem_total_mb - mem_avail_mb)
        swap_total_mb = meminfo["SwapTotal"] // 1024
        swap_free_mb = meminfo["SwapFree"] // 1024
        swap_used_mb = max(0, swap_total_mb - swap_free_mb)
        mem_block = (
            f"• RAM: <b>{mem_used_mb} / {mem_total_mb} МБ</b> (вільно {mem_avail_mb} МБ)\n"
            f"• Swap: <b>{swap_used_mb} / {swap_total_mb} МБ</b> (вільно {swap_free_mb} МБ)"
        )
    else:
        mem_block = "• ℹ️ <code>/proc/meminfo</code> доступний лише на Linux-сервері"

    browser_line = (
        "🔄 Зайнятий (виконується завдання у Facebook)"
        if is_busy
        else "🟢 Вільний"
    )

    return (
        "📊 <b>Статус сервера</b>\n\n"
        f"🔐 <b>Сесія fb_profile:</b> {profile_line}\n"
        f"🎂 <b>Привітано сьогодні:</b> {sent_line}\n"
        f"🌐 <b>Браузер:</b> {browser_line}\n\n"
        f"🧠 <b>Пам'ять сервера:</b>\n{mem_block}"
    )


class BotRuntimeState:
    """Потокобезпечний стан бота: блокування браузера й очікування PIN-коду."""

    def __init__(self) -> None:
        self.job_lock = asyncio.Lock()
        self._pin_lock = threading.Lock()
        self._pending_pin_future: concurrent.futures.Future[str | None] | None = None

    def set_pending_pin(self, fut: concurrent.futures.Future[str | None]) -> None:
        with self._pin_lock:
            self._pending_pin_future = fut

    def clear_pending_pin(self, fut: concurrent.futures.Future[str | None]) -> None:
        with self._pin_lock:
            if self._pending_pin_future is fut:
                self._pending_pin_future = None

    def has_pending_pin(self) -> bool:
        with self._pin_lock:
            return (
                self._pending_pin_future is not None
                and not self._pending_pin_future.done()
            )

    def resolve_pending_pin(self, value: str | None) -> bool:
        with self._pin_lock:
            fut = self._pending_pin_future
            if fut is None or fut.done():
                return False
            try:
                fut.set_result(value)
                return True
            except concurrent.futures.InvalidStateError:
                return False


def build_application(token: str, allowed_user_id: int) -> Any:
    """Створює і налаштовує Telegram Application (PTB v21+)."""
    from telegram import (
        InlineKeyboardButton,
        InlineKeyboardMarkup,
        ReplyKeyboardMarkup,
        Update,
    )
    from telegram.constants import ParseMode
    from telegram.error import BadRequest, RetryAfter, TelegramError, TimedOut
    from telegram.ext import (
        Application,
        CallbackQueryHandler,
        CommandHandler,
        ContextTypes,
        MessageHandler,
        filters,
    )

    import birthday_bot_cloud as cloud

    main_keyboard = ReplyKeyboardMarkup(
        [
            [BTN_GREET_NOW, BTN_WHO_TODAY],
            [BTN_CURRENT_TEXTS, BTN_SERVER_STATUS],
            [BTN_EDIT_MALE, BTN_EDIT_FEMALE],
        ],
        resize_keyboard=True,
    )
    cancel_keyboard = ReplyKeyboardMarkup([[BTN_CANCEL]], resize_keyboard=True)
    state = BotRuntimeState()

    def is_authorized(update: Update) -> bool:
        user = update.effective_user
        return user is not None and user.id == allowed_user_id

    async def reject_unauthorized(update: Update) -> None:
        if update.callback_query is not None:
            try:
                await update.callback_query.answer(UNAUTHORIZED_MSG, show_alert=True)
            except TelegramError:
                pass
            return
        if update.effective_message is not None:
            await update.effective_message.reply_text(UNAUTHORIZED_MSG)

    async def send_html_chunks(
        chat: Any,
        text: str,
        reply_markup: Any = None,
    ) -> None:
        chunks = split_message(text)
        for idx, chunk in enumerate(chunks):
            markup = reply_markup if idx == len(chunks) - 1 else None
            await chat.send_message(
                chunk,
                parse_mode=ParseMode.HTML,
                reply_markup=markup,
            )

    def make_progress_callback(
        loop: asyncio.AbstractEventLoop,
        status_msg: Any,
        header: str,
    ) -> Callable[[str], None]:
        last_rendered = [""]
        text_lock = threading.Lock()

        async def _edit_status(rendered: str) -> None:
            try:
                await status_msg.edit_text(rendered, parse_mode=ParseMode.HTML)
            except BadRequest as exc:
                if "message is not modified" in str(exc).lower():
                    return
                logger.debug("Progress BadRequest: %s", exc)
            except (RetryAfter, TimedOut, TelegramError) as exc:
                logger.debug("Progress Telegram error: %s", exc)

        def _schedule(rendered: str) -> None:
            loop.create_task(_edit_status(rendered))

        def on_progress(stage: str) -> None:
            clean = (stage or "").strip()
            if not clean:
                return
            rendered = f"{header}\n\n⏳ <i>{_h(clean)}</i>"
            with text_lock:
                if rendered == last_rendered[0]:
                    return
                last_rendered[0] = rendered
            try:
                loop.call_soon_threadsafe(_schedule, rendered)
            except RuntimeError:
                pass

        return on_progress

    async def _send_pin_prompt(bot: Any, chat_id: int, screenshot_path: str) -> None:
        shot = Path(screenshot_path) if screenshot_path else None
        if shot is not None and shot.is_file():
            with shot.open("rb") as fh:
                await bot.send_photo(
                    chat_id=chat_id,
                    photo=fh,
                    caption=PIN_PROMPT_CAPTION,
                )
        else:
            await bot.send_message(chat_id=chat_id, text=PIN_PROMPT_CAPTION)

    async def _safe_send_text(bot: Any, chat_id: int, text: str) -> None:
        try:
            await bot.send_message(chat_id=chat_id, text=text)
        except TelegramError as exc:
            logger.warning("Не вдалося надіслати повідомлення: %s", exc)

    def make_pin_callback(
        bot: Any,
        chat_id: int,
        loop: asyncio.AbstractEventLoop,
    ) -> Callable[[str], str | None]:
        def pin_callback(screenshot_path: str) -> str | None:
            fut: concurrent.futures.Future[str | None] = concurrent.futures.Future()
            state.set_pending_pin(fut)
            try:
                send_fut = asyncio.run_coroutine_threadsafe(
                    _send_pin_prompt(bot, chat_id, screenshot_path),
                    loop,
                )
                try:
                    send_fut.result(timeout=20)
                except Exception as exc:
                    logger.warning("Не вдалося надіслати запит PIN-коду: %s", exc)
                return fut.result(timeout=120)
            except concurrent.futures.TimeoutError:
                asyncio.run_coroutine_threadsafe(
                    _safe_send_text(
                        bot,
                        chat_id,
                        "⏰ Час очікування PIN-коду (2 хв) вичерпано.",
                    ),
                    loop,
                )
                return None
            except concurrent.futures.CancelledError:
                return None
            finally:
                state.clear_pending_pin(fut)

        return pin_callback

    async def send_photo_safe(
        chat: Any,
        photo_path: str,
        caption: str = "",
    ) -> None:
        if not photo_path:
            return
        shot = Path(photo_path)
        if not shot.is_file():
            return
        try:
            with shot.open("rb") as fh:
                await chat.send_photo(
                    photo=fh,
                    caption=caption[:1024] if caption else None,
                )
        except TelegramError as exc:
            logger.warning("Не вдалося надіслати фото %s: %s", shot, exc)

    async def run_job(
        chat: Any,
        bot: Any,
        *,
        dry_run: bool,
    ) -> None:
        if state.job_lock.locked():
            await chat.send_message(
                "⏳ Бот зараз вже виконує завдання у Facebook, зачекайте...",
                reply_markup=main_keyboard,
            )
            return

        async with state.job_lock:
            start_text = (
                "🔍 Відкриваю Facebook і перевіряю сьогоднішніх іменинників..."
                if dry_run
                else "🚀 Запускаю Facebook і готую вітання для сьогоднішніх іменинників..."
            )
            status_msg = await chat.send_message(start_text)
            loop = asyncio.get_running_loop()
            on_progress = make_progress_callback(loop, status_msg, start_text)
            pin_cb = (
                None
                if dry_run
                else make_pin_callback(bot, chat.id, loop)
            )

            try:
                report = await asyncio.to_thread(
                    cloud.run_birthday_job,
                    dry_run=dry_run,
                    on_progress=on_progress,
                    pin_callback=pin_cb,
                )
            except Exception as exc:
                logger.exception("Помилка виконання run_birthday_job")
                await chat.send_message(
                    f"❌ Сталася непередбачена помилка: {_h(exc)}",
                    parse_mode=ParseMode.HTML,
                    reply_markup=main_keyboard,
                )
                return

            if getattr(report, "needs_login", False):
                await send_photo_safe(
                    chat,
                    getattr(report, "login_screenshot", ""),
                    caption="🔐 Потрібен вхід у Facebook (див. інструкцію нижче).",
                )
                await send_html_chunks(
                    chat,
                    format_login_needed_text(getattr(report, "error", "")),
                    reply_markup=main_keyboard,
                )
                return

            if dry_run:
                report_text, has_ready = format_dry_run_report(report)
                inline_markup = (
                    InlineKeyboardMarkup(
                        [
                            [
                                InlineKeyboardButton(
                                    "🚀 Привітати цей список зараз",
                                    callback_data=CB_RUN_GREET_NOW,
                                )
                            ]
                        ]
                    )
                    if has_ready
                    else None
                )
                await send_html_chunks(chat, report_text, reply_markup=inline_markup)
                return

            report_text = format_run_report(report)
            await send_html_chunks(chat, report_text, reply_markup=main_keyboard)

            for person in getattr(report, "results", []) or []:
                if getattr(person, "status", "") == "failed" and getattr(
                    person, "screenshot_path", ""
                ):
                    reason = getattr(person, "reason", "") or "помилка"
                    await send_photo_safe(
                        chat,
                        person.screenshot_path,
                        caption=f"❌ {person.name}: {reason}",
                    )

    async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not is_authorized(update):
            await reject_unauthorized(update)
            return
        context.user_data.pop("editing_gender", None)
        welcome = (
            "👋 <b>Бот привітань Facebook готовий до роботи</b>\n\n"
            "Запуск відбувається виключно вручну з цього меню:\n"
            f"• <b>{_h(BTN_GREET_NOW)}</b> — перевірити й одразу привітати іменинників\n"
            f"• <b>{_h(BTN_WHO_TODAY)}</b> — лише показати список на сьогодні (без відправки)\n"
            f"• <b>{_h(BTN_CURRENT_TEXTS)}</b> — переглянути збережені шаблони\n"
            f"• <b>{_h(BTN_SERVER_STATUS)}</b> — стан сесії, пам'яті та лічильника\n"
            f"• <b>{_h(BTN_EDIT_MALE)}</b> / <b>{_h(BTN_EDIT_FEMALE)}</b> — оновити текст привітання"
        )
        await update.effective_message.reply_text(
            welcome,
            parse_mode=ParseMode.HTML,
            reply_markup=main_keyboard,
        )

    async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not is_authorized(update):
            await reject_unauthorized(update)
            return
        cancelled_pin = state.resolve_pending_pin(None)
        was_editing = context.user_data.pop("editing_gender", None) is not None
        if cancelled_pin:
            await update.effective_message.reply_text(
                "❌ Введення PIN-коду скасовано.",
                reply_markup=main_keyboard,
            )
        elif was_editing:
            await update.effective_message.reply_text(
                "Редагування скасовано. Повертаю головне меню.",
                reply_markup=main_keyboard,
            )
        else:
            await update.effective_message.reply_text(
                "Немає активної дії для скасування.",
                reply_markup=main_keyboard,
            )

    async def cmd_cancel_pin(
        update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        if not is_authorized(update):
            await reject_unauthorized(update)
            return
        if state.resolve_pending_pin(None):
            await update.effective_message.reply_text(
                "❌ Введення PIN-коду скасовано."
            )
        else:
            await update.effective_message.reply_text(
                "Зараз бот не очікує PIN-код."
            )

    async def show_current_texts(update: Update) -> None:
        male_tpl, female_tpl = cloud.load_greetings(cloud.GREETINGS_FILE)
        inline = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        "🚀 Привітати цими текстами",
                        callback_data=CB_RUN_GREET_NOW,
                    )
                ]
            ]
        )
        await update.effective_message.reply_text(
            format_greetings_text(male_tpl, female_tpl),
            parse_mode=ParseMode.HTML,
            reply_markup=inline,
        )

    async def show_server_status(update: Update) -> None:
        sent_data = cloud.load_sent()
        meminfo = read_linux_meminfo()
        text = format_status_text(
            profile_dir=Path(cloud.PROFILE_DIR),
            sent_data=sent_data,
            meminfo=meminfo,
            is_busy=state.job_lock.locked(),
        )
        await update.effective_message.reply_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=main_keyboard,
        )

    async def start_edit_template(
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
        gender: str,
    ) -> None:
        male_tpl, female_tpl = cloud.load_greetings(cloud.GREETINGS_FILE)
        current_tpl = male_tpl if gender == "male" else female_tpl
        label = "ЧОЛОВІКИ" if gender == "male" else "ЖІНКИ"
        sample = "{name}, з твоїм днем 🥳"
        context.user_data["editing_gender"] = gender
        await update.effective_message.reply_text(
            f"✏️ <b>Редагування шаблону [{label}]</b>\n\n"
            f"Поточний текст:\n<code>{_h(current_tpl)}</code>\n\n"
            f"Надішліть новий текст одним повідомленням. Обов'язково залиште "
            f"<code>{{name}}</code> (наприклад: <code>{_h(sample)}</code>).",
            parse_mode=ParseMode.HTML,
            reply_markup=cancel_keyboard,
        )

    async def save_edited_template(
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
        gender: str,
        new_text: str,
    ) -> None:
        if new_text == BTN_CANCEL:
            context.user_data.pop("editing_gender", None)
            await update.effective_message.reply_text(
                "Редагування скасовано.",
                reply_markup=main_keyboard,
            )
            return

        cur_male, cur_female = cloud.load_greetings(cloud.GREETINGS_FILE)
        new_male = new_text if gender == "male" else cur_male
        new_female = new_text if gender == "female" else cur_female

        try:
            saved_male, saved_female = cloud.save_greetings(
                new_male, new_female, cloud.GREETINGS_FILE
            )
        except ValueError as exc:
            await update.effective_message.reply_text(
                f"❌ {_h(exc)}\n\n"
                "Надішліть виправлений текст із <code>{name}</code> або натисніть «❌ Скасувати».",
                parse_mode=ParseMode.HTML,
                reply_markup=cancel_keyboard,
            )
            return

        context.user_data.pop("editing_gender", None)
        label = "ЧОЛОВІКИ" if gender == "male" else "ЖІНКИ"
        sample_first = "Олег" if gender == "male" else "Настя"
        fallback_vocative = "Олегу" if gender == "male" else "Настю"

        greeting_obj = cloud.resolve_first(sample_first)
        if greeting_obj is not None:
            try:
                example = cloud.render(
                    greeting_obj,
                    gender=gender,
                    templates=(saved_male, saved_female),
                )
            except Exception:
                tpl = saved_male if gender == "male" else saved_female
                example = tpl.format(name=fallback_vocative)
        else:
            tpl = saved_male if gender == "male" else saved_female
            example = tpl.format(name=fallback_vocative)

        await update.effective_message.reply_text(
            f"✅ Шаблон <b>[{label}]</b> збережено!",
            parse_mode=ParseMode.HTML,
            reply_markup=main_keyboard,
        )
        inline = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        BTN_GREET_NOW,
                        callback_data=CB_RUN_GREET_NOW,
                    )
                ]
            ]
        )
        await update.effective_message.reply_text(
            f"Приклад готового привітання:\n«{_h(example)}»",
            parse_mode=ParseMode.HTML,
            reply_markup=inline,
        )

    async def handle_callback(
        update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        if not is_authorized(update):
            await reject_unauthorized(update)
            return
        query = update.callback_query
        if query is None:
            return
        await query.answer()
        if query.data == CB_RUN_GREET_NOW and query.message is not None:
            context.user_data.pop("editing_gender", None)
            await run_job(query.message.chat, context.bot, dry_run=False)

    async def handle_message(
        update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        if not is_authorized(update):
            await reject_unauthorized(update)
            return
        message = update.effective_message
        if message is None:
            return

        text = (message.text or "").strip()

        # 1. Пріоритет — активний запит PIN-коду Messenger
        if state.has_pending_pin():
            if text == BTN_CANCEL:
                state.resolve_pending_pin(None)
                await message.reply_text("❌ Введення PIN-коду скасовано.")
                return
            digits = extract_pin_digits(text)
            if digits is not None and state.resolve_pending_pin(digits):
                try:
                    await message.delete()
                except Exception:
                    pass
                await update.effective_chat.send_message(
                    "🔑 PIN отримано, вводжу в браузер..."
                )
                return
            await message.reply_text(
                "⚠️ Зараз очікується PIN-код (4–8 цифр). Надішліть цифри або натисніть /cancel_pin."
            )
            return

        # 2. Режим редагування шаблону привітання
        editing_gender = context.user_data.get("editing_gender")
        if editing_gender in ("male", "female"):
            if not text:
                await message.reply_text(
                    "Будь ласка, надішліть текстове повідомлення з <code>{name}</code> або натисніть «❌ Скасувати».",
                    parse_mode=ParseMode.HTML,
                    reply_markup=cancel_keyboard,
                )
                return
            await save_edited_template(update, context, editing_gender, text)
            return

        # 3. Кнопки головного меню
        if text == BTN_CURRENT_TEXTS:
            await show_current_texts(update)
        elif text == BTN_EDIT_MALE:
            await start_edit_template(update, context, "male")
        elif text == BTN_EDIT_FEMALE:
            await start_edit_template(update, context, "female")
        elif text == BTN_WHO_TODAY:
            await run_job(update.effective_chat, context.bot, dry_run=True)
        elif text == BTN_GREET_NOW:
            await run_job(update.effective_chat, context.bot, dry_run=False)
        elif text == BTN_SERVER_STATUS:
            await show_server_status(update)
        elif text == BTN_CANCEL:
            await message.reply_text("Головне меню:", reply_markup=main_keyboard)
        else:
            await message.reply_text(
                "Оберіть дію на клавіатурі нижче або надішліть /help.",
                reply_markup=main_keyboard,
            )

    application = Application.builder().token(token).build()
    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("help", cmd_start))
    application.add_handler(CommandHandler("cancel", cmd_cancel))
    application.add_handler(CommandHandler("cancel_pin", cmd_cancel_pin))
    application.add_handler(CallbackQueryHandler(handle_callback))
    application.add_handler(MessageHandler(filters.ALL, handle_message))
    return application


def run_self_check() -> int:
    """Самоперевірка синтаксису, імпортів і чистих функцій (--check)."""
    src = Path(__file__).read_text(encoding="utf-8")
    ast.parse(src, filename=__file__)
    print("[OK] Синтаксис telegram_bot.py коректний.")

    # Перевірка .env парсера
    parsed_env = parse_env_lines(
        "# comment\nTELEGRAM_BOT_TOKEN='abc:123'\nexport TELEGRAM_ALLOWED_USER_ID=42 # inline\n"
    )
    assert parsed_env["TELEGRAM_BOT_TOKEN"] == "abc:123", parsed_env
    assert parsed_env["TELEGRAM_ALLOWED_USER_ID"] == "42", parsed_env
    print("[OK] Парсер .env працює коректно.")

    # Перевірка /proc/meminfo парсера
    sample_meminfo = (
        "MemTotal:        2048000 kB\n"
        "MemFree:          256000 kB\n"
        "MemAvailable:    1024000 kB\n"
        "SwapTotal:       2097152 kB\n"
        "SwapFree:        1048576 kB\n"
    )
    parsed_mem = parse_meminfo_text(sample_meminfo)
    assert parsed_mem["MemTotal"] == 2048000
    assert parsed_mem["MemAvailable"] == 1024000
    assert parsed_mem["SwapTotal"] == 2097152
    assert parsed_mem["SwapFree"] == 1048576
    _ = read_linux_meminfo()
    print("[OK] Читання та парсинг /proc/meminfo працює коректно.")

    # Перевірка PIN-валідатора і сплітера повідомлень
    assert extract_pin_digits("123456") == "123456"
    assert extract_pin_digits("12 34 56") == "123456"
    assert extract_pin_digits("12") is None
    assert extract_pin_digits("abc1234") is None
    assert len(split_message("рядок\n" * 1000, max_len=500)) > 1
    print("[OK] Перевірка PIN-коду та розбиття довгих повідомлень пройшла.")

    # Перевірка форматерів звітів
    mock_results = [
        SimpleNamespace(
            name="Сергій Коваленко",
            vocative="Серьожо",
            gender="male",
            gender_note="з профілю",
            how="словник",
            confidence="sure",
            status="preview",
            reason="",
            screenshot_path="",
        ),
        SimpleNamespace(
            name="Олена Бондар",
            vocative="Оленко",
            gender="female",
            gender_note="ім'я",
            how="словник",
            confidence="check",
            status="skipped",
            reason="вже привітано",
            screenshot_path="",
        ),
    ]
    dry_report = SimpleNamespace(
        ok=True,
        needs_login=False,
        login_screenshot="",
        error="",
        total_found=2,
        already_sent_count=1,
        sent_count=0,
        failed_count=0,
        skipped_names=["Олена Бондар"],
        results=mock_results,
        duration_sec=4,
    )
    dry_text, has_ready = format_dry_run_report(dry_report)
    assert has_ready is True
    assert "Сергій Коваленко" in dry_text and "Серьожо" in dry_text

    login_report = SimpleNamespace(
        ok=False,
        needs_login=True,
        login_screenshot="/tmp/login.png",
        error="Session expired",
        total_found=0,
        already_sent_count=0,
        sent_count=0,
        failed_count=0,
        skipped_names=[],
        results=[],
        duration_sec=2,
    )
    login_text, has_ready_login = format_dry_run_report(login_report)
    assert has_ready_login is False
    assert "start_vnc_login.sh" in login_text

    run_report = SimpleNamespace(
        ok=True,
        needs_login=False,
        login_screenshot="",
        error="",
        total_found=1,
        already_sent_count=0,
        sent_count=1,
        failed_count=0,
        skipped_names=[],
        results=[
            SimpleNamespace(
                name="Сергій Коваленко",
                vocative="Серьожо",
                gender="male",
                gender_note="з профілю",
                how="словник",
                confidence="sure",
                status="sent",
                reason="",
                screenshot_path="",
            )
        ],
        duration_sec=11,
    )
    run_text = format_run_report(run_report)
    assert "Сергій Коваленко" in run_text

    status_text = format_status_text(
        profile_dir=BASE_DIR / "fb_profile_nonexistent",
        sent_data={"date": date.today().isoformat(), "sent": [{"key": "1", "name": "Test"}]},
        meminfo=parsed_mem,
        is_busy=False,
    )
    assert "1000 МБ" in status_text and "1024 / 2048 МБ" in status_text
    print("[OK] Форматування звітів і статусу працює коректно.")

    # Перевірка зовнішніх модулів (не падаємо, якщо на Mac ще не встановлено)
    try:
        import telegram  # type: ignore

        print(f"[OK] python-telegram-bot імпортовано (версія {getattr(telegram, '__version__', '?')}).")
    except ImportError:
        print("[WARN] python-telegram-bot не встановлено в цьому середовищі — пропущено.")

    try:
        import birthday_bot_cloud as cloud  # type: ignore

        required = (
            "GREETINGS_FILE",
            "SENT_FILE",
            "PROFILE_DIR",
            "load_greetings",
            "save_greetings",
            "load_sent",
            "resolve_first",
            "render",
            "run_birthday_job",
        )
        missing = [name for name in required if not hasattr(cloud, name)]
        if missing:
            print(f"[FAIL] У birthday_bot_cloud відсутні символи: {missing}", file=sys.stderr)
            return 1
        print("[OK] birthday_bot_cloud і весь контракт імпорту перевірено.")
    except ImportError:
        print("[WARN] birthday_bot_cloud ще не знайдено поруч — пропущено перевірку модуля.")

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Telegram-бот керування fb-birthday-bot")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Виконати самоперевірку синтаксису, імпортів і допоміжних функцій",
    )
    args = parser.parse_args()

    if args.check:
        return run_self_check()

    token, allowed_user_id = load_config()
    application = build_application(token, allowed_user_id)
    logger.info("Telegram-бот запущено (allowed_user_id=%s)", allowed_user_id)
    application.run_polling()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
