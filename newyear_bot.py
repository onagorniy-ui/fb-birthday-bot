#!/usr/bin/env python3
"""Новорічні вітання друзям і знайомим у Facebook Messenger.

Інструмент складається з:
- analyze: аналізує Facebook JSON-експорт (.zip або теку), відсіює групові чати,
  ботів і разові привітання з днем народження, формує CSV із тирами A/B/C.
- preview: перевіряє CSV і показує приклади підготовлених привітань.
- send: відкриває Messenger через Playwright у профілі birthday_bot_v5,
  перевіряє отримувача, уникає повторних відправок і лімітує темп.
- --check: повний офлайн-самотест парсингу привітань, фіксу mojibake,
  фільтрації днів народження, групових чатів та запису/читання CSV.
"""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import random
import re
import sys
import tempfile
import time
from typing import Any
import unicodedata
import zipfile

import birthday_bot_v5 as fb

ROOT = os.path.dirname(os.path.abspath(__file__))
DEFAULT_GREETINGS_FILE = os.path.join(ROOT, "newyear_greetings.txt")
DEFAULT_CSV_FILE = os.path.join(ROOT, "newyear_targets.csv")
DEFAULT_SENT_FILE = os.path.join(ROOT, "newyear_sent.json")

REQUIRED_POOLS = (
    "ТИ_ЧОЛОВІКИ",
    "ТИ_ЖІНКИ",
    "ВИ_ЧОЛОВІКИ",
    "ВИ_ЖІНКИ",
)

CSV_COLUMNS = [
    "send",
    "tier",
    "tone",
    "name",
    "vocative",
    "gender",
    "two_way_days",
    "active_days",
    "msgs_in",
    "msgs_out",
    "last_real_chat",
    "messaged_today",
    "thread_path",
]

MESSAGE_FILE_RE = re.compile(r"^message_\d+\.json$", re.IGNORECASE)
ALLOWED_EXPORT_BUCKETS = {"inbox", "e2ee_cutover", "archived_threads"}

BIRTHDAY_RE = re.compile(
    r"(?:"
    r"з\s+днем\s+народження"
    r"|з\s+твоїм\s+днем"
    r"|\bз\s+др\b"
    r"|happy\s+birthday"
    r"|с\s+дн[её]м\s+рождения"
    r"|днем\s+народження"
    r"|[зс]\s+днюхо[юй]"
    r"|вітаю\s+з\s+днем"
    r")",
    re.IGNORECASE,
)

BOILERPLATE_RE = re.compile(
    r"^(?:"
    r"you are now connected on messenger"
    r"|ви тепер на зв'язку в messenger"
    r"|вы теперь на связи в messenger"
    r"|say hi to your new facebook friend"
    r"|привітайтеся зі своїм новим другом"
    r"|поприветствуйте нового друга"
    r")[\s.!]*$",
    re.IGNORECASE,
)

NON_PERSON_NAMES = {
    "facebook user",
    "користувач facebook",
    "пользователь facebook",
    "meta ai",
    "facebook",
    "messenger",
    "instagram",
    "whatsapp",
    "marketplace",
}

AUTOMATED_NAME_RE = re.compile(
    r"(?:"
    r"https?://"
    r"|www\."
    r"|@"
    r"|\b(?:bot|support|noreply|no-reply|notification|notifications|service|official|helpdesk|admin|marketplace|meta\s+ai)\b"
    r"|\b(?:бот|підтримка|поддержка|магазин|доставка|оплата|служба|сервіс|сервис)\b"
    r")",
    re.IGNORECASE,
)

URL_RE = re.compile(r"(?:https?://|www\.)", re.IGNORECASE)
NUMERIC_THREAD_URL_RE = re.compile(r"(?:facebook\.com/messages/(?:e2ee/)?t/|/t/)(\d+)", re.IGNORECASE)
COURTESY_WINDOW_MS = 48 * 3600 * 1000
COURTESY_MAX_LEN = 60

TODAY_DIVIDER_RE = re.compile(r"^(?:сьогодні|сегодня|today)\b", re.IGNORECASE)
OUTGOING_PREFIX_RE = re.compile(r"^(?:ви|вы|you)\s*:", re.IGNORECASE)


def fix_fb_text(s: Any) -> str:
    """Виправляє подвійне кодування Facebook JSON (latin1 -> utf-8)."""
    if not isinstance(s, str):
        return ""
    try:
        return s.encode("latin1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return s


def encode_fb_mojibake(s: str) -> str:
    """Кодує UTF-8 текст у Facebook mojibake-формат (для тестів)."""
    return s.encode("utf-8").decode("latin1")


def load_greetings(path: str = DEFAULT_GREETINGS_FILE) -> dict[str, list[str]]:
    """Зчитує та розбирає секції шаблонів привітань із текстового файлу."""
    if not os.path.exists(path):
        raise FileNotFoundError(f"Не знайдено файл привітань: {path}")

    with open(path, "r", encoding="utf-8") as fh:
        raw_lines = fh.read().splitlines()

    sections: dict[str, list[str]] = {}
    current_section: str | None = None
    buffer: list[str] = []

    def flush_buffer() -> None:
        if current_section is None:
            return
        text = "\n".join(buffer).strip()
        buffer.clear()
        if text:
            sections.setdefault(current_section, []).append(text)

    for line in raw_lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]") and len(stripped) > 2:
            flush_buffer()
            current_section = stripped[1:-1].strip()
            sections.setdefault(current_section, [])
            continue
        if stripped == "---":
            flush_buffer()
            continue
        if current_section is not None:
            buffer.append(line)

    flush_buffer()
    return sections


def validate_greetings(pools: dict[str, list[str]]) -> list[str]:
    """Перевіряє наявність усіх 4 пулів, унікальність, {name} та відсутність URL."""
    errors: list[str] = []
    for pool_name in REQUIRED_POOLS:
        msgs = pools.get(pool_name, [])
        if len(msgs) < 5:
            errors.append(f"Секція [{pool_name}] має {len(msgs)} повідомлень, потрібно щонайменше 5.")
        unique_msgs = set(msgs)
        if len(unique_msgs) != len(msgs):
            errors.append(f"Секція [{pool_name}] містить дублікати повідомлень.")
        for idx, msg in enumerate(msgs, start=1):
            if "{name}" not in msg:
                errors.append(f"[{pool_name}] #{idx} не містить плейсхолдер {{name}}.")
            if URL_RE.search(msg):
                errors.append(f"[{pool_name}] #{idx} містить URL (http/www).")
    return errors


def pool_key_for(tone: str, gender: str) -> str:
    """Повертає ключ секції привітань для тону (ty/vy) та статі (male/female)."""
    tone_norm = (tone or "").strip().lower()
    gender_norm = (gender or "").strip().lower()
    prefix = "ТИ" if tone_norm == "ty" else "ВИ"
    suffix = "ЖІНКИ" if gender_norm == "female" else "ЧОЛОВІКИ"
    return f"{prefix}_{suffix}"


def is_emoji_only(text: str) -> bool:
    """Повертає True, якщо в тексті немає жодної літери чи цифри (лише емодзі/знаки)."""
    cleaned = (text or "").strip()
    if not cleaned:
        return True
    for ch in cleaned:
        if ch.isspace():
            continue
        cat = unicodedata.category(ch)
        if cat[0] in ("L", "N"):
            return False
    return True


def is_birthday_message(text: str) -> bool:
    """Визначає, чи є повідомлення привітанням із днем народження."""
    if not text:
        return False
    return bool(BIRTHDAY_RE.search(text))


def is_courtesy_reply(text: str) -> bool:
    """Коротка ввічлива відповідь (<= 60 символів або самі емодзі)."""
    stripped = (text or "").strip()
    return len(stripped) <= COURTESY_MAX_LEN or is_emoji_only(stripped)


def is_likely_person(name: str, thread_path: str = "") -> bool:
    """Відсіює Facebook User, Marketplace, ботів і службові чати."""
    cleaned = fb.squish(name)
    if not cleaned:
        return False
    lowered = cleaned.lower()
    if lowered in NON_PERSON_NAMES:
        return False
    if " · " in cleaned or cleaned.startswith("Marketplace"):
        return False
    if AUTOMATED_NAME_RE.search(cleaned):
        return False
    if re.fullmatch(r"[\d\W_]+", cleaned):
        return False
    tp_lower = (thread_path or "").lower()
    if "marketplace" in tp_lower:
        return False
    return True


def _extract_thread_bucket_and_dir(rel_parts: tuple[str, ...]) -> tuple[str | None, str]:
    """Знаходить дозволену теку експорту та ключ теки діалогу."""
    for idx, part in enumerate(rel_parts[:-1]):
        if part in ALLOWED_EXPORT_BUCKETS:
            parent_dir = "/".join(rel_parts[: len(rel_parts) - 1])
            return part, parent_dir
    return None, "/".join(rel_parts[:-1])


def load_threads_from_export(export_path: str) -> list[dict[str, Any]]:
    """Зчитує та об'єднує message_*.json із ZIP-архіву або розпакованої теки."""
    if not os.path.exists(export_path):
        raise FileNotFoundError(f"Шлях не існує: {export_path}")

    grouped: dict[str, dict[str, Any]] = {}

    def ingest_payload(dir_key: str, raw_bytes: bytes) -> None:
        try:
            payload = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if not isinstance(payload, dict):
            return

        participants_raw = payload.get("participants") or []
        participants: list[str] = []
        for item in participants_raw:
            if isinstance(item, dict):
                pname = fb.squish(fix_fb_text(item.get("name", "")))
                if pname:
                    participants.append(pname)

        tpath = fix_fb_text(payload.get("thread_path") or "") or dir_key
        msgs = payload.get("messages") or []
        if not isinstance(msgs, list):
            msgs = []

        entry = grouped.get(dir_key)
        if entry is None:
            grouped[dir_key] = {
                "thread_path": tpath,
                "participants": list(dict.fromkeys(participants)),
                "messages": list(msgs),
                "thread_type": payload.get("thread_type", ""),
            }
        else:
            existing = set(entry["participants"])
            for p in participants:
                if p not in existing:
                    entry["participants"].append(p)
                    existing.add(p)
            entry["messages"].extend(msgs)
            if not entry["thread_path"] and tpath:
                entry["thread_path"] = tpath

    if zipfile.is_zipfile(export_path):
        with zipfile.ZipFile(export_path, "r") as zf:
            for info in sorted(zf.infolist(), key=lambda x: x.filename):
                if info.is_dir():
                    continue
                parts = tuple(p for p in Path(info.filename).parts if p not in ("", "."))
                if not parts or not MESSAGE_FILE_RE.match(parts[-1]):
                    continue
                bucket, dir_key = _extract_thread_bucket_and_dir(parts)
                if bucket is None:
                    continue
                ingest_payload(dir_key, zf.read(info.filename))
    elif os.path.isdir(export_path):
        root_path = Path(export_path)
        for file_path in sorted(root_path.rglob("message_*.json")):
            if not file_path.is_file() or not MESSAGE_FILE_RE.match(file_path.name):
                continue
            rel_parts = file_path.relative_to(root_path).parts
            bucket, dir_key = _extract_thread_bucket_and_dir(rel_parts)
            if bucket is None:
                continue
            ingest_payload(dir_key, file_path.read_bytes())
    else:
        raise ValueError(f"Очікувався .zip або тека з повідомленнями: {export_path}")

    return list(grouped.values())


def detect_me_name(threads: list[dict[str, Any]]) -> str:
    """Автоматично визначає ім'я власника акаунта за частотою в 1-на-1 діалогах."""
    counts_1on1: Counter[str] = Counter()
    counts_all: Counter[str] = Counter()

    for thread in threads:
        participants = [p for p in thread.get("participants", []) if p.lower() not in NON_PERSON_NAMES]
        for p in participants:
            counts_all[p] += 1
        if len(thread.get("participants", [])) == 2:
            for p in participants:
                counts_1on1[p] += 1

    source = counts_1on1 or counts_all
    if not source:
        raise ValueError("Не вдалося автовизначити ваше ім'я. Вкажіть --me \"Ім'я Прізвище\".")
    # Детермінований вибір при рівній кількості: найчастіше, потім за алфавітом.
    best_name, _ = sorted(source.items(), key=lambda kv: (-kv[1], kv[0]))[0]
    return best_name


def _is_system_or_empty_noise(msg: dict[str, Any], text: str) -> bool:
    msg_type = str(msg.get("type") or "")
    if msg_type in ("Subscribe", "Unsubscribe"):
        return True
    if text and BOILERPLATE_RE.match(text.strip()):
        return True
    has_media = any(
        bool(msg.get(k))
        for k in ("photos", "videos", "audio_files", "gifs", "sticker", "files", "share")
    )
    if not text.strip() and not has_media:
        return True
    return False


def analyze_export(
    export_path: str,
    me_name: str | None = None,
    days: int = 365,
    today: date | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Аналізує експорт повідомлень Facebook і повертає (me_name, відсортовані_рядки)."""
    threads = load_threads_from_export(export_path)
    resolved_me = fb.squish(me_name) if me_name else detect_me_name(threads)
    today_date = today or date.today()
    cutoff_date = today_date - timedelta(days=days)
    overrides = fb.load_overrides()

    # Об'єднуємо можливі дублікати (наприклад inbox + e2ee_cutover) за іменем співрозмовника.
    contacts: dict[str, dict[str, Any]] = {}

    for thread in threads:
        participants = thread.get("participants", [])
        if len(participants) != 2:
            continue
        if resolved_me not in participants:
            continue

        others = [p for p in participants if p != resolved_me]
        if len(others) != 1:
            continue
        other_name = others[0]
        tpath = thread.get("thread_path", "")
        if not is_likely_person(other_name, tpath):
            continue

        msgs = thread.get("messages", [])
        max_ts = max(
            (int(m.get("timestamp_ms", 0)) for m in msgs if isinstance(m.get("timestamp_ms"), (int, float))),
            default=0,
        )

        bucket = contacts.get(other_name)
        if bucket is None:
            contacts[other_name] = {
                "name": other_name,
                "thread_path": tpath,
                "max_ts": max_ts,
                "messages": list(msgs),
            }
        else:
            bucket["messages"].extend(msgs)
            if max_ts > bucket["max_ts"] and tpath:
                bucket["max_ts"] = max_ts
                bucket["thread_path"] = tpath

    rows: list[dict[str, Any]] = []
    for contact in contacts.values():
        other_name = contact["name"]
        raw_msgs = [
            m for m in contact["messages"]
            if isinstance(m, dict) and isinstance(m.get("timestamp_ms"), (int, float))
        ]
        # Сортуємо хронологічно (від найстаріших до найновіших) для коректного 48-год вікна ДН.
        raw_msgs.sort(key=lambda m: int(m["timestamp_ms"]))

        messaged_today = 0
        in_dates: set[date] = set()
        out_dates: set[date] = set()
        active_dates: set[date] = set()
        msgs_in = 0
        msgs_out = 0
        last_bday_ts_ms: int | None = None
        seen_keys: set[tuple[int, str, str]] = set()

        for msg in raw_msgs:
            ts_ms = int(msg["timestamp_ms"])
            sender = fb.squish(fix_fb_text(msg.get("sender_name", "")))
            text = fix_fb_text(msg.get("content") or "")

            dedup_key = (ts_ms, sender, text)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            msg_date = datetime.fromtimestamp(ts_ms / 1000.0).date()
            if sender != resolved_me and msg_date == today_date:
                messaged_today = 1

            if _is_system_or_empty_noise(msg, text):
                continue

            if is_birthday_message(text):
                last_bday_ts_ms = ts_ms
                continue

            if (
                last_bday_ts_ms is not None
                and 0 <= (ts_ms - last_bday_ts_ms) <= COURTESY_WINDOW_MS
                and is_courtesy_reply(text)
            ):
                continue

            if msg_date < cutoff_date or msg_date > today_date:
                continue

            active_dates.add(msg_date)
            if sender == resolved_me:
                msgs_out += 1
                out_dates.add(msg_date)
            else:
                msgs_in += 1
                in_dates.add(msg_date)

        two_way_days = len(in_dates & out_dates)
        active_days = len(active_dates)
        last_real_date = max(active_dates) if active_dates else None
        last_real_chat = last_real_date.isoformat() if last_real_date else ""

        if two_way_days >= 5:
            tier = "A"
        elif two_way_days >= 2 or (
            two_way_days >= 1
            and last_real_date is not None
            and (today_date - last_real_date).days <= 90
        ):
            tier = "B"
        else:
            tier = "C"

        first_token = other_name.split()[0] if other_name.split() else ""
        greeting = fb.resolve_first(first_token, overrides) if first_token else None
        vocative = greeting.vocative if greeting else ""
        gender = greeting.gender if greeting else ""

        send_flag = (
            1
            if tier in ("A", "B")
            and messaged_today == 0
            and bool(vocative)
            and fb.is_cyrillic_name(vocative)
            else 0
        )
        tone = "ty" if tier == "A" else "vy"

        rows.append(
            {
                "send": send_flag,
                "tier": tier,
                "tone": tone,
                "name": other_name,
                "vocative": vocative,
                "gender": gender,
                "two_way_days": two_way_days,
                "active_days": active_days,
                "msgs_in": msgs_in,
                "msgs_out": msgs_out,
                "last_real_chat": last_real_chat,
                "messaged_today": messaged_today,
                "thread_path": contact["thread_path"],
            }
        )

    rows.sort(
        key=lambda r: (
            r["tier"],
            -int(r["two_way_days"]),
            -int(r["active_days"]),
            r["name"],
        )
    )
    return resolved_me, rows


def write_targets_csv(path: str, rows: list[dict[str, Any]]) -> None:
    """Записує таблицю контактів у CSV з UTF-8 BOM для Excel/Numbers."""
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow({col: row.get(col, "") for col in CSV_COLUMNS})
    os.replace(tmp_path, path)


def read_targets_csv(path: str) -> list[dict[str, str]]:
    """Зчитує CSV із цілями привітання."""
    if not os.path.exists(path):
        raise FileNotFoundError(f"Не знайдено CSV-файл: {path}")
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        return list(reader)


def _format_summary(me_name: str, rows: list[dict[str, Any]]) -> str:
    tier_counts = Counter(r["tier"] for r in rows)
    send_count = sum(1 for r in rows if int(r["send"]) == 1)
    today_count = sum(1 for r in rows if int(r["messaged_today"]) == 1)
    lines = [
        f"Власник акаунта (--me): {me_name}",
        f"Усього 1-на-1 контактів: {len(rows)}",
        f"Тири: A={tier_counts['A']}, B={tier_counts['B']}, C={tier_counts['C']}",
        f"До відправки (send=1): {send_count} | Вже писали сьогодні (messaged_today=1): {today_count}",
        "",
        "Топ-20 кандидатів:",
    ]
    for idx, row in enumerate(rows[:20], start=1):
        lines.append(
            f"  {idx:2d}. [{row['tier']}] send={row['send']} tone={row['tone']} "
            f"{row['name']} -> {row['vocative'] or '?'} ({row['gender'] or '?'}) | "
            f"2way={row['two_way_days']} act={row['active_days']} "
            f"last={row['last_real_chat'] or '-'} today={row['messaged_today']}"
        )
    return "\n".join(lines)


def _validate_sendable_row(row: dict[str, str]) -> str | None:
    name = (row.get("name") or "").strip()
    vocative = (row.get("vocative") or "").strip()
    gender = (row.get("gender") or "").strip().lower()
    tone = (row.get("tone") or "").strip().lower()

    if not name:
        return "порожнє поле name"
    if not vocative or not fb.is_cyrillic_name(vocative):
        return f"некоректне звертання vocative={vocative!r} (має бути кирилиця)"
    if gender not in ("male", "female"):
        return f"некоректна стать gender={gender!r} (очікується male/female)"
    if tone not in ("ty", "vy"):
        return f"некоректний тон tone={tone!r} (очікується ty/vy)"
    return None


class TemplatePicker:
    """Обирає шаблони із пулу без повторення одного й того ж підряд."""

    def __init__(self, pools: dict[str, list[str]]) -> None:
        self.pools = pools
        self._last_idx: dict[str, int] = {}

    def pick(self, tone: str, gender: str) -> str:
        key = pool_key_for(tone, gender)
        pool = self.pools[key]
        if len(pool) == 1:
            return pool[0]
        last = self._last_idx.get(key)
        candidates = [i for i in range(len(pool)) if i != last]
        chosen = random.choice(candidates)
        self._last_idx[key] = chosen
        return pool[chosen]


def _target_key(row: dict[str, str]) -> str:
    tpath = (row.get("thread_path") or "").strip()
    name = (row.get("name") or "").strip()
    return tpath or f"name:{name}"


def load_sent_state(path: str = DEFAULT_SENT_FILE) -> dict[str, Any]:
    if not os.path.exists(path):
        return {"sent": []}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("sent"), list):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"sent": []}


def is_already_sent(state: dict[str, Any], row: dict[str, str]) -> bool:
    tpath = (row.get("thread_path") or "").strip()
    name = (row.get("name") or "").strip()
    for item in state.get("sent", []):
        if tpath and item.get("thread_path") == tpath:
            return True
        if name and item.get("name") == name:
            return True
    return False


def save_sent_record(path: str, state: dict[str, Any], row: dict[str, str], message: str) -> None:
    state.setdefault("sent", []).append(
        {
            "key": _target_key(row),
            "name": (row.get("name") or "").strip(),
            "thread_path": (row.get("thread_path") or "").strip(),
            "sent_at": datetime.now().isoformat(timespec="seconds"),
            "preview": fb.outgoing_marker(message),
        }
    )
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def _extract_numeric_thread_id(thread_path: str) -> str | None:
    raw = (thread_path or "").strip()
    if not raw:
        return None
    if raw.isdigit():
        return raw
    m = NUMERIC_THREAD_URL_RE.search(raw)
    if m:
        return m.group(1)
    return None


def _find_messenger_search_input(page: Any) -> Any | None:
    for frame in fb.main_frames(page):
        for sel in (
            'input[type="search"]',
            'input[aria-label]',
            'input[placeholder]',
        ):
            loc = frame.locator(sel)
            try:
                count = loc.count()
            except Exception:
                continue
            for i in range(min(count, 12)):
                el = loc.nth(i)
                try:
                    if not el.is_visible():
                        continue
                    label = " ".join(
                        filter(
                            None,
                            [
                                el.get_attribute("aria-label"),
                                el.get_attribute("placeholder"),
                            ],
                        )
                    )
                    if fb.SEARCH_RE.search(label) or el.get_attribute("type") == "search":
                        return el
                except Exception:
                    continue
    return None


def _click_search_result(page: Any, display_name: str) -> bool:
    candidates: list[tuple[Any, str]] = []
    for frame in fb.main_frames(page):
        for role in ("option", "row", "link"):
            loc = frame.get_by_role(role)
            try:
                count = loc.count()
            except Exception:
                continue
            for i in range(min(count, 20)):
                el = loc.nth(i)
                try:
                    if not el.is_visible():
                        continue
                    txt = fb.squish(el.inner_text() or "")
                    if not txt or len(txt) > 160:
                        continue
                    if fb.option_matches(txt, display_name):
                        candidates.append((el, txt))
                except Exception:
                    continue

    # Перевагу віддаємо точному або найкоротшому збігу (щоб не обрати груповий чат).
    exact = [pair for pair in candidates if pair[1].lower() == display_name.lower()]
    pool = exact if exact else sorted(candidates, key=lambda pair: len(pair[1]))
    for el, _txt in pool:
        try:
            el.click()
            return True
        except Exception:
            continue
    return False


def _open_messenger_thread(page: Any, name: str, thread_path: str) -> tuple[Any | None, str | None]:
    numeric_id = _extract_numeric_thread_id(thread_path)
    if numeric_id:
        fb.goto_page(page, f"https://www.facebook.com/messages/t/{numeric_id}", timeout=45000)
        time.sleep(1.0)
        if fb.account_restricted(page):
            return None, "ОБМЕЖЕННЯ FACEBOOK: потрібно підтвердити особу"
        fb.click_gate(page)
        box = fb.wait_composer(page, timeout=22)
        if box:
            return box, None

    if "/messages" not in (page.url or ""):
        fb.goto_page(page, "https://www.facebook.com/messages/", timeout=45000)
        time.sleep(1.2)
    else:
        fb.goto_page(page, "https://www.facebook.com/messages/", timeout=45000)
        time.sleep(1.0)

    if fb.account_restricted(page):
        return None, "ОБМЕЖЕННЯ FACEBOOK: потрібно підтвердити особу"

    search_input = _find_messenger_search_input(page)
    if search_input is None:
        return None, "не знайшов поле пошуку в Messenger"

    search_input.click()
    time.sleep(0.2)
    page.keyboard.press("Meta+A")
    page.keyboard.press("Backspace")
    page.keyboard.type(name, delay=random.randint(25, 55))
    time.sleep(1.6)

    if not _click_search_result(page, name):
        return None, f"не знайшов контакт у пошуку Messenger: {name}"

    time.sleep(0.9)
    if fb.account_restricted(page):
        return None, "ОБМЕЖЕННЯ FACEBOOK: потрібно підтвердити особу"

    fb.click_gate(page)
    box = fb.wait_composer(page, timeout=25)
    if box is None:
        if fb.account_restricted(page):
            return None, "ОБМЕЖЕННЯ FACEBOOK: потрібно підтвердити особу"
        return None, "поле вводу повідомлення не з'явилось"
    return box, None


def _has_incoming_message_today(page: Any, display_name: str) -> bool:
    """Перевіряє в DOM Messenger, чи є вхідне повідомлення від контакта за сьогодні."""
    script = """(displayName) => {
        const todayRe = /^(сьогодні|сегодня|today)\\b/i;
        const outgoingRe = /^(ви|вы|you)\\s*:/i;
        const youSentRe = /^(ви надіслали|вы отправили|you sent)/i;

        // 1. Перевіряємо активний чат в основній області [role="main"]
        const main = document.querySelector('[role="main"]');
        if (main) {
            const mr = main.getBoundingClientRect();
            const midX = mr.left + mr.width * 0.5;
            const nodes = Array.from(main.querySelectorAll('div, span, h3, h4'));
            let sawToday = false;
            for (const el of nodes) {
                const txt = (el.innerText || '').replace(/\\s+/g, ' ').trim();
                if (!txt || txt.length > 300) continue;
                if (todayRe.test(txt)) {
                    sawToday = true;
                    continue;
                }
                if (!sawToday) continue;
                if (el.closest('[contenteditable="true"]')) continue;
                const r = el.getBoundingClientRect();
                if (r.width < 12 || r.height < 12 || r.height > 260) continue;
                // Вхідні бульбашки знаходяться ліворуч від центру області чату.
                if (r.left < midX && r.right < mr.right - 80 && !youSentRe.test(txt)) {
                    // Ігноруємо прості позначки часу (12:34)
                    if (!/^\\d{1,2}:\\d{2}$/.test(txt)) {
                        return true;
                    }
                }
            }
        }

        // 2. Перевіряємо рядок у списку чатів зліва (чи останнє повідомлення сьогодні не "Ви:")
        const tokens = (displayName || '').toLowerCase().split(/\\s+/).filter(t => t.length > 2);
        const maxX = (window.innerWidth || 1200) * 0.45;
        for (const el of document.querySelectorAll("a, div, [role='row'], [role='link']")) {
            const r = el.getBoundingClientRect();
            if (r.width < 80 || r.height < 40 || r.height > 140 || r.right > maxX) continue;
            const txt = (el.innerText || '').replace(/\\s+/g, ' ').trim();
            if (!txt || txt.length > 280) continue;
            const low = txt.toLowerCase();
            if (!tokens.every(t => low.includes(t))) continue;
            if (/(?:^|\\s)(?:щойно|хв|год|сьогодні|сегодня|today|just now|\\d+\\s*[mh])(?:\\s|$)/i.test(txt)) {
                const lines = (el.innerText || '').split(/\\n+/).map(s => s.trim()).filter(Boolean);
                const previewLine = lines[1] || '';
                if (previewLine && !outgoingRe.test(previewLine)) {
                    return true;
                }
            }
        }
        return false;
    }"""
    for frame in fb.main_frames(page):
        try:
            if frame.evaluate(script, display_name):
                return True
        except Exception:
            continue
    return False


def _type_with_human_cadence(page: Any, box: Any, message: str) -> bool:
    """Набирає текст із живим темпом (з фолбеком на put_text)."""
    expected = fb.squish(message)
    try:
        box.click()
        time.sleep(0.25)
        page.keyboard.press("Meta+A")
        page.keyboard.press("Backspace")
        time.sleep(0.15)
        lines = message.split("\n")
        for idx, line in enumerate(lines):
            if line:
                page.keyboard.type(line, delay=random.randint(25, 65))
            if idx != len(lines) - 1:
                page.keyboard.press("Shift+Enter")
                time.sleep(random.uniform(0.15, 0.35))
        time.sleep(0.35)
        if fb.read_box(box) == expected:
            return True
    except Exception:
        pass
    return fb.put_text(page, box, message)


def cmd_analyze(args: argparse.Namespace) -> int:
    me_name, rows = analyze_export(args.path, me_name=args.me, days=args.days)
    write_targets_csv(args.out, rows)
    print(_format_summary(me_name, rows))
    print(f"\nЗбережено у {args.out}")
    return 0


def cmd_preview(args: argparse.Namespace) -> int:
    pools = load_greetings(args.greetings)
    errors = validate_greetings(pools)
    if errors:
        print("Помилки у файлі привітань:")
        for err in errors:
            print(f"  - {err}")
        return 1

    rows = read_targets_csv(args.csv)
    sendable = [r for r in rows if (r.get("send") or "").strip() == "1"]
    if not sendable:
        print(f"У {args.csv} немає рядків із send=1.")
        return 0

    picker = TemplatePicker(pools)
    invalid_count = 0
    print(f"Знайдено рядків із send=1: {len(sendable)}\n")
    for idx, row in enumerate(sendable, start=1):
        err = _validate_sendable_row(row)
        if err:
            invalid_count += 1
            print(f"{idx:2d}. [INVALID] {row.get('name', '?')}: {err}")
            continue
        template = picker.pick(row["tone"], row["gender"])
        rendered = template.format(name=row["vocative"].strip())
        print(
            f"{idx:2d}. [{row.get('tier', '?')}] tone={row['tone']} "
            f"gender={row['gender']} | {row['name']} ({row['vocative']})"
        )
        print(f"    {rendered}\n")

    if invalid_count:
        print(f"Увага: {invalid_count} рядків мають помилки валідації.")
        return 1
    return 0


def cmd_send(args: argparse.Namespace) -> int:
    if args.min_delay < 0 or args.max_delay < args.min_delay:
        print("Некоректні межі затримки: потрібно 0 <= min-delay <= max-delay.")
        return 1

    pools = load_greetings(args.greetings)
    errors = validate_greetings(pools)
    if errors:
        print("Помилки у файлі привітань:")
        for err in errors:
            print(f"  - {err}")
        return 1

    rows = read_targets_csv(args.csv)
    send_rows = [r for r in rows if (r.get("send") or "").strip() == "1"]
    if not send_rows:
        print(f"У {args.csv} немає рядків із send=1.")
        return 0

    valid_rows: list[dict[str, str]] = []
    for row in send_rows:
        err = _validate_sendable_row(row)
        if err:
            print(f"Пропуск {row.get('name', '?')}: {err}")
            continue
        valid_rows.append(row)

    sent_state = load_sent_state(DEFAULT_SENT_FILE)
    pending = [r for r in valid_rows if not is_already_sent(sent_state, r)]
    if args.limit > 0:
        pending = pending[: args.limit]

    if not pending:
        print("Усі валідні цілі зі списку вже отримали привітання (newyear_sent.json).")
        return 0

    try:
        from playwright.sync_api import sync_playwright
    except ModuleNotFoundError:
        print("Playwright стоїть у venv, а цей python його не бачить.")
        print("Запусти: ./venv/bin/python newyear_bot.py send ...")
        return 1

    picker = TemplatePicker(pools)
    fb.cleanup_chrome_locks()
    os.makedirs(fb.PROFILE_DIR, exist_ok=True)

    print(f"Готую розсилку для {len(pending)} контактів (dry_run={args.dry_run}).")

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=fb.PROFILE_DIR,
            channel="chrome",
            headless=False,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-default-apps",
            ],
            ignore_default_args=["--enable-automation"],
        )
        try:
            page = fb.get_single_page(context)
            page.set_default_timeout(20000)
            fb.goto_page(page, "https://www.facebook.com/messages/", timeout=45000)
            time.sleep(1.5)

            if fb.needs_login(page):
                if args.dry_run or not sys.stdin.isatty():
                    print("Потрібен вхід у Facebook. Запусти без --dry-run і залогінься.")
                    return 1
                print("Потрібен вхід у Facebook у вікні Chrome.")
                input("Залогінься і натисни Enter ")
                fb.goto_page(page, "https://www.facebook.com/messages/", timeout=45000)
                time.sleep(1.5)

            fb.close_extra_pages(page)
            if fb.account_restricted(page):
                print("⛔ ОБМЕЖЕННЯ FACEBOOK: потрібно підтвердити особу. Зупиняюсь.")
                return 1

            sent_in_run = 0
            for idx, row in enumerate(pending, start=1):
                name = row["name"].strip()
                vocative = row["vocative"].strip()
                gender = row["gender"].strip().lower()
                tone = row["tone"].strip().lower()
                thread_path = (row.get("thread_path") or "").strip()

                template = picker.pick(tone, gender)
                message = template.format(name=vocative)
                print(f"\n[{idx}/{len(pending)}] {name} ({tone}, {gender}, «{vocative}»)")

                box, reason = _open_messenger_thread(page, name, thread_path)
                if fb.account_restricted(page):
                    print("⛔ ОБМЕЖЕННЯ FACEBOOK: потрібно підтвердити особу. Зупиняюсь.")
                    break
                if reason or box is None:
                    print(f"  ПРОПУСК: {reason or 'чат не відкрився'}")
                    continue

                match_status = fb.recipient_matches(page, name)
                if match_status == "mismatch":
                    print(f"  ПРОПУСК: заголовок чату не збігається з {name} ({page.title()})")
                    continue
                if match_status == "unknown" and not fb.option_matches(page.title() or "", name):
                    print(f"  ПРОПУСК: не вдалося підтвердити отримувача {name} ({page.title()})")
                    continue

                if _has_incoming_message_today(page, name):
                    print("  ПРОПУСК: контакт вже написав сьогодні")
                    continue

                print(f"  Текст: {message}")
                if args.dry_run:
                    print("  [DRY-RUN] Поле готове, повідомлення не відправляю.")
                    continue

                if not _type_with_human_cadence(page, box, message):
                    print("  FAIL: не вдалося ввести текст у поле")
                    fb.shot(page, fb.Person(name=name, first=vocative, profile_url="", key=""))
                    continue

                person_stub = fb.Person(name=name, first=vocative, profile_url="", key="")
                time.sleep(random.uniform(0.4, 0.9))
                if not fb.push_send(page, box, message, person_stub):
                    print("  FAIL: доставка повідомлення не підтверджена")
                    fb.shot(page, person_stub)
                    continue

                marker = fb.outgoing_marker(message)
                try:
                    current_box = fb.read_box(box)
                except Exception:
                    current_box = ""
                chat_has_outgoing = (
                    fb.sidebar_has_outgoing(page, name, marker)
                    or fb.bubble_has_marker(page, marker)
                )
                if not fb.delivery_confirmed(current_box, message, chat_has_outgoing, on_thread=True):
                    print("  FAIL: delivery_confirmed повернув False")
                    fb.shot(page, person_stub)
                    continue

                fb.wait_send_settled(page)
                save_sent_record(DEFAULT_SENT_FILE, sent_state, row, message)
                sent_in_run += 1
                print("  ВІДПРАВЛЕНО й збережено у newyear_sent.json")

                if fb.account_restricted(page):
                    print("⛔ ОБМЕЖЕННЯ FACEBOOK: потрібно підтвердити особу. Зупиняюсь.")
                    break

                if idx < len(pending):
                    delay = random.uniform(args.min_delay, args.max_delay)
                    print(f"  Пауза {delay:.1f} с...")
                    time.sleep(delay)
                    if sent_in_run > 0 and sent_in_run % 10 == 0:
                        extra_break = random.uniform(180.0, 300.0)
                        print(f"  Перерва після 10 відправок: {extra_break:.1f} с...")
                        time.sleep(extra_break)
        finally:
            context.close()

    return 0


def run_self_check() -> int:
    """Повний офлайн-самотест без Playwright і мережі."""
    pools = load_greetings(DEFAULT_GREETINGS_FILE)
    errors = validate_greetings(pools)
    assert not errors, f"Помилки у newyear_greetings.txt: {errors}"

    today_fixed = date.today()
    me_cyr = "Олег Нагорний"

    def ts_days_ago(days_ago: int, hour: int = 12, minute: int = 0) -> int:
        dt = datetime.combine(today_fixed - timedelta(days=days_ago), datetime.min.time())
        dt = dt.replace(hour=hour, minute=minute)
        return int(dt.timestamp() * 1000)

    def make_msg(sender: str, content: str, ts_ms: int) -> dict[str, Any]:
        return {
            "sender_name": encode_fb_mojibake(sender),
            "timestamp_ms": ts_ms,
            "content": encode_fb_mojibake(content),
            "type": "Generic",
        }

    def make_thread(participants: list[str], thread_path: str, msgs: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "participants": [{"name": encode_fb_mojibake(p)} for p in participants],
            "messages": list(reversed(msgs)),  # FB зберігає від нових до старих
            "thread_path": thread_path,
        }

    # 1. Tier A близький друг (6 різних днів двостороннього спілкування, НЕ сьогодні)
    friend_a = "Андрій Коваленко"
    msgs_a: list[dict[str, Any]] = []
    for d_ago in (10, 25, 40, 70, 120, 180):
        msgs_a.append(make_msg(friend_a, "Привіт! Як просуваються справи?", ts_days_ago(d_ago, 11, 0)))
        msgs_a.append(make_msg(me_cyr, "Привіт! Все чудово, працюю над новим проєктом.", ts_days_ago(d_ago, 11, 30)))

    # 2. Знайомий лише з днем народження (отримав привітання, через 2 год відповів "Дякую!")
    bday_only = "Максим Петренко"
    msgs_bday = [
        make_msg(me_cyr, "Максиме, з днем народження! Бажаю всього найкращого!", ts_days_ago(50, 10, 0)),
        make_msg(bday_only, "Дякую!", ts_days_ago(50, 12, 0)),
    ]

    # 3. Груповий чат на 3 учасники (має бути проігнорований)
    group_msgs = [
        make_msg("Ірина Савченко", "Всім привіт у групі!", ts_days_ago(5, 14, 0)),
        make_msg(me_cyr, "Привіт!", ts_days_ago(5, 14, 15)),
    ]

    # 4. Активний друг, який вже написав СЬОГОДНІ (messaged_today=1 та send=0)
    friend_today = "Олена Шевченко"
    msgs_today: list[dict[str, Any]] = []
    for d_ago in (15, 30, 45, 60, 90):
        msgs_today.append(make_msg(friend_today, "Зустрінемося на каву?", ts_days_ago(d_ago, 15, 0)))
        msgs_today.append(make_msg(me_cyr, "Так, звісно, давай о 17:00!", ts_days_ago(d_ago, 15, 20)))
    msgs_today.append(make_msg(friend_today, "Як ти сьогодні?", ts_days_ago(0, 9, 10)))

    with tempfile.TemporaryDirectory() as tmpdir:
        zip_path = os.path.join(tmpdir, "fb_export.zip")
        csv_path = os.path.join(tmpdir, "out.csv")

        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr(
                "inbox/andrij_1/message_1.json",
                json.dumps(
                    make_thread([me_cyr, friend_a], "inbox/andrij_1", msgs_a),
                    ensure_ascii=True,
                ),
            )
            zf.writestr(
                "inbox/maksym_2/message_1.json",
                json.dumps(
                    make_thread([me_cyr, bday_only], "inbox/maksym_2", msgs_bday),
                    ensure_ascii=True,
                ),
            )
            zf.writestr(
                "inbox/group_3/message_1.json",
                json.dumps(
                    make_thread([me_cyr, "Ірина Савченко", "Тарас Бондар"], "inbox/group_3", group_msgs),
                    ensure_ascii=True,
                ),
            )
            zf.writestr(
                "e2ee_cutover/olena_4/message_1.json",
                json.dumps(
                    make_thread([me_cyr, friend_today], "e2ee_cutover/olena_4", msgs_today),
                    ensure_ascii=True,
                ),
            )

        detected_me, rows = analyze_export(zip_path, me_name=None, days=365, today=today_fixed)
        assert detected_me == me_cyr, f"Очікували me={me_cyr!r}, отримали {detected_me!r}"

        by_name = {r["name"]: r for r in rows}
        assert len(by_name) == 3, f"Очікували 3 контакти (група ігнорується), отримали: {list(by_name)}"
        assert "Ірина Савченко" not in by_name
        assert "Тарас Бондар" not in by_name

        row_a = by_name[friend_a]
        assert row_a["tier"] == "A", f"Очікували Tier A: {row_a}"
        assert row_a["two_way_days"] == 6, f"Очікували two_way_days=6: {row_a}"
        assert row_a["messaged_today"] == 0, f"Очікували messaged_today=0: {row_a}"
        assert row_a["send"] == 1, f"Очікували send=1: {row_a}"
        assert row_a["tone"] == "ty", f"Очікували tone=ty: {row_a}"
        assert row_a["gender"] == "male" and fb.is_cyrillic_name(row_a["vocative"])

        row_bday = by_name[bday_only]
        assert row_bday["tier"] == "C", f"ДН-знайомий має бути в Tier C: {row_bday}"
        assert row_bday["two_way_days"] == 0 and row_bday["active_days"] == 0, f"ДН не відфільтровано: {row_bday}"
        assert row_bday["send"] == 0, f"Очікували send=0 для ДН-знайомого: {row_bday}"

        row_today = by_name[friend_today]
        assert row_today["messaged_today"] == 1, f"Очікували messaged_today=1: {row_today}"
        assert row_today["send"] == 0, f"Очікували send=0 коли вже писав сьогодні: {row_today}"

        write_targets_csv(csv_path, rows)
        with open(csv_path, "rb") as bf:
            raw_head = bf.read(3)
        assert raw_head == b"\xef\xbb\xbf", "CSV має починатися з UTF-8 BOM"

        loaded_rows = read_targets_csv(csv_path)
        assert len(loaded_rows) == 3
        assert loaded_rows[0]["name"] == friend_a

    print("ok")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Новорічні привітання у Facebook Messenger на базі birthday_bot_v5."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Запустити повний офлайн-самотест без Playwright",
    )

    subparsers = parser.add_subparsers(dest="command")

    p_analyze = subparsers.add_parser("analyze", help="Проаналізувати Facebook Messages експорт")
    p_analyze.add_argument("path", help="Шлях до .zip архіву або розпакованої теки експорту")
    p_analyze.add_argument("--me", default=None, help='Ваше ім\'я у Facebook (напр. "Олег Нагорний")')
    p_analyze.add_argument("--days", type=int, default=365, help="Вікно аналізу в днях (типово 365)")
    p_analyze.add_argument("--out", default=DEFAULT_CSV_FILE, help="Вихідний CSV файл")

    p_preview = subparsers.add_parser("preview", help="Переглянути підготовлені привітання з CSV")
    p_preview.add_argument("--csv", default=DEFAULT_CSV_FILE, help="Шлях до CSV-файлу")
    p_preview.add_argument("--greetings", default=DEFAULT_GREETINGS_FILE, help="Шлях до файлу шаблонів")

    p_send = subparsers.add_parser("send", help="Надіслати привітання через Messenger")
    p_send.add_argument("--csv", default=DEFAULT_CSV_FILE, help="Шлях до CSV-файлу")
    p_send.add_argument("--greetings", default=DEFAULT_GREETINGS_FILE, help="Шлях до файлу шаблонів")
    p_send.add_argument("--limit", type=int, default=30, help="Максимум відправок за запуск (типово 30)")
    p_send.add_argument("--dry-run", action="store_true", help="Відкрити чати і перевірити план без відправки")
    p_send.add_argument("--min-delay", type=float, default=45.0, help="Мін. пауза між відправками (сек)")
    p_send.add_argument("--max-delay", type=float, default=110.0, help="Макс. пауза між відправками (сек)")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.check:
        return run_self_check()
    if args.command == "analyze":
        return cmd_analyze(args)
    if args.command == "preview":
        return cmd_preview(args)
    if args.command == "send":
        return cmd_send(args)

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
