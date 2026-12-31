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
from collections.abc import Sequence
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
from urllib.parse import quote_plus
import zipfile

import birthday_bot_v5 as fb

ROOT = os.path.dirname(os.path.abspath(__file__))
DEFAULT_GREETINGS_FILE = os.path.join(ROOT, "newyear_greetings.txt")
DEFAULT_CSV_FILE = os.path.join(ROOT, "newyear_targets.csv")
DEFAULT_SENT_FILE = os.path.join(ROOT, "newyear_sent.json")
DEFAULT_PROFILES_FILE = os.path.join(ROOT, "newyear_profiles.json")

REQUIRED_POOLS = (
    "ТИ_ЧОЛОВІКИ",
    "ТИ_ЖІНКИ",
    "ВИ_ЧОЛОВІКИ",
    "ВИ_ЖІНКИ",
)

CSV_COLUMNS = [
    "send",
    "tier",
    "source",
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
SKIP_EXPORT_BUCKETS = {"filtered_threads", "message_requests", "spam"}
SKIP_NON_THREAD_FILENAMES = {
    "your_friends.json",
    "secret_conversations.json",
    "support_messages.json",
    "suggested_friends.json",
    "people_you_may_know.json",
    "sent_friend_requests.json",
    "received_friend_requests.json",
    "rejected_friend_requests.json",
    "removed_friends.json",
    "your_post_audiences.json",
    "people_who_followed_you.json",
    "who_you've_followed.json",
    "chat_invites_received.json",
    "information_about_your_devices.json",
    "your_messenger_app_install_information.json",
    "your_chat_settings_on_web.json",
    "export_report.json",
}

BIRTHDAY_RE = re.compile(
    r"(?:"
    r"з\s+днем\s+народження"
    r"|з\s+(?:твоїм|вашим)\s+днем"
    r"|с\s+(?:твоим|вашим)\s+дн[её]м"
    r"|\bз\s+др\b"
    r"|happy\s+birthday"
    r"|с\s+дн[её]м\s+рождения"
    r"|днем\s+народження"
    r"|[зс]\s+днюхо[юй]"
    r"|вітаю\s+з\s+дн"
    r"|привітанн[яям]+\s+з\s+дн"
    r")",
    re.IGNORECASE,
)

BDAY_THANKS_RE = re.compile(
    r"(?:дякую|спасибо|благодарю).{0,40}(?:привітан|поздравлен)",
    re.IGNORECASE,
)

REACTION_MSG_RE = re.compile(
    r"^(?:реагує|реагував|реагувала|reacted|отреагировал|поставил|поставив)\b",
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
    r"|\.(?:com|ua|net|org)\b"
    r"|[\"«»|&]"
    r"|\s-\s"
    r"|\b(?:bot|support|noreply|no-reply|notification|notifications|service|official|helpdesk|admin|marketplace|meta\s+ai)\b"
    r"|\b(?:бот|підтримка|поддержка|магазин|доставка|оплата|служба|сервіс|сервис)\b"
    r"|меблі|мебель|mebli|mebel|sofa|диван|ліжк|крісл|auto|авто|салон|клінік|стоматолог|турагенц|доставк|ремонт|майстерн|бірж|митниц|акумулятор|магазин|студі|studio|home|house|master|market|shop|store|kitchen|кухн|вікон|взутт|одяг|кондитер|mercedes|bmw|audi|vag|lifepo4|join\s+up|укртранс|сховок|plus|lviv|kyiv|київ|тернопіль|харків|закарпаття|франківськ|rivne|бучі|україн"
    r")",
    re.IGNORECASE,
)

BUSINESS_MSG_RE = re.compile(
    r"(?:"
    r"чим\s+(?:ми\s+)?можемо\s+(?:вам\s+)?допомогти"
    r"|чим\s+я\s+можу\s+допомогти"
    r"|how\s+(?:we\s+)?can\s+(?:we\s+)?help"
    r"|let\s+us\s+know\s+how\s+we\s+can\s+help"
    r"|ви\s+відкрили\s+цей\s+чат\s+через\s+оголошення"
    r"|opened\s+this\s+chat\s+from\s+an\s+ad"
    r"|ви\s+взаємодіяли\s+з\s+нашою\s+рекламою"
    r"|follow\s+.+\s+on\s+facebook\?"
    r"|зателефонуйте\s+зараз,\s+щоб\s+вас\s+обслужили"
    r"|позвоните\s+сейчас,\s+чтобы\s+быстрее\s+получить"
    r"|очікує\s+вашої\s+відповіді\s+щодо\s+товару"
    r"|дякую,?\s+що\s+звернулися\s+до\s+нас"
    r"|дякуємо\s+за\s+звернення"
    r"|підберемо\s+авто"
    r"|допоможемо\s+підібрати"
    r"|хочемо\s+дізнатися\s+вашу\s+думку"
    r"|оцініть\s+якість"
    r"|(?:вас\s+цікав(?:ить|лять)|цікавитеся)\s+.+\?"
    r")",
    re.IGNORECASE,
)

MEDIA_ACTIVITY_KEYS = (
    "photos",
    "videos",
    "audio_files",
    "gifs",
    "sticker",
    "files",
    "share",
    "media",
    "reactions",
    "call_duration",
)

URL_RE = re.compile(r"(?:https?://|www\.)", re.IGNORECASE)
NUMERIC_THREAD_URL_RE = re.compile(r"(?:facebook\.com/messages/(?:e2ee/)?t/|/t/)(\d+)", re.IGNORECASE)
COURTESY_WINDOW_MS = 72 * 3600 * 1000
COURTESY_MAX_LEN = 60

TODAY_DIVIDER_RE = re.compile(r"^(?:сьогодні|сегодня|today)\b", re.IGNORECASE)
OUTGOING_PREFIX_RE = re.compile(r"^(?:ви|вы|you)\s*:", re.IGNORECASE)
FRIEND_OR_MSG_CARD_RE = re.compile(
    r"\b(?:друг|друзі|друзья|friend|friends|повідомлення|сообщение|message)\b",
    re.IGNORECASE,
)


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


def _norm_name(name: str) -> str:
    return " ".join((name or "").split()).lower()


def is_birthday_message(text: str) -> bool:
    """Визначає, чи є повідомлення привітанням або подякою за день народження."""
    if not text:
        return False
    return bool(BIRTHDAY_RE.search(text) or BDAY_THANKS_RE.search(text))


def is_courtesy_reply(text: str) -> bool:
    """Коротка ввічлива відповідь (<= 60 символів або самі емодзі)."""
    stripped = (text or "").strip()
    return len(stripped) <= COURTESY_MAX_LEN or is_emoji_only(stripped)


def is_likely_person(
    name: str,
    thread_path: str = "",
    overrides: dict[str, Any] | None = None,
    known_friends: set[str] | None = None,
) -> bool:
    """Відсіює Facebook User, Marketplace, ботів, бізнес-сторінки і службові чати."""
    cleaned = fb.squish(name)
    if not cleaned:
        return False
    lowered = _norm_name(cleaned)
    if known_friends and lowered in known_friends:
        return True
    if lowered in NON_PERSON_NAMES:
        return False
    if " · " in cleaned or cleaned.startswith("Marketplace"):
        return False
    if AUTOMATED_NAME_RE.search(cleaned):
        return False
    if re.fullmatch(r"[\d\W_]+", cleaned):
        return False
    words = cleaned.split()
    if len(words) >= 4:
        return False
    if len(words) == 1:
        greeting = fb.resolve_first(words[0], overrides if overrides is not None else {})
        if greeting is None or greeting.confidence != "sure" or greeting.how == "переклад":
            return False
    tp_lower = (thread_path or "").lower()
    if "marketplace" in tp_lower:
        return False
    return True


def _is_business_thread(messages: list[dict[str, Any]], resolved_me: str) -> bool:
    """Виявляє бізнес-сторінки за типовими автовідповідями у вхідних повідомленнях."""
    for msg in messages:
        sender = fb.squish(fix_fb_text(msg.get("sender_name", "")))
        if sender == resolved_me:
            continue
        text = fix_fb_text(msg.get("content") or "")
        if text and BUSINESS_MSG_RE.search(text):
            return True
    return False


def _extract_thread_bucket_and_dir(rel_parts: tuple[str, ...]) -> tuple[str | None, str]:
    """Знаходить дозволену теку експорту та ключ теки діалогу."""
    for part in rel_parts[:-1]:
        if part in SKIP_EXPORT_BUCKETS:
            return None, "/".join(rel_parts[:-1])
    for part in rel_parts[:-1]:
        if part in ALLOWED_EXPORT_BUCKETS:
            parent_dir = "/".join(rel_parts[: len(rel_parts) - 1])
            return part, parent_dir
    return None, "/".join(rel_parts[:-1])


def _normalize_timestamp_ms(raw_ts: Any) -> int | None:
    if isinstance(raw_ts, bool) or raw_ts is None:
        return None
    if isinstance(raw_ts, (int, float)):
        val = int(raw_ts)
    elif isinstance(raw_ts, str):
        try:
            val = int(float(raw_ts.strip()))
        except ValueError:
            return None
    else:
        return None
    if val <= 0:
        return None
    if val < 10**11:
        return val * 1000
    return val


def _normalize_participants(raw_participants: Any, fallback_title: str = "") -> list[str]:
    participants: list[str] = []
    if isinstance(raw_participants, list):
        for item in raw_participants:
            if isinstance(item, dict):
                raw_name = item.get("name") or item.get("identifier") or ""
            elif isinstance(item, str):
                raw_name = item
            else:
                raw_name = ""
            pname = fb.squish(fix_fb_text(raw_name))
            if pname:
                participants.append(pname)
    if not participants and fallback_title:
        title_clean = fb.squish(fix_fb_text(fallback_title))
        if title_clean:
            participants.append(title_clean)
    return list(dict.fromkeys(participants))


def _normalize_message(raw_msg: Any) -> tuple[dict[str, Any] | None, bool]:
    """Нормалізує повідомлення зі стандартного або E2EE JSON. Повертає (msg, is_e2ee_schema)."""
    if not isinstance(raw_msg, dict):
        return None, False
    is_e2ee_schema = ("senderName" in raw_msg) or ("timestamp" in raw_msg and "timestamp_ms" not in raw_msg)

    raw_sender = raw_msg.get("sender_name")
    if raw_sender is None:
        raw_sender = raw_msg.get("senderName")
    if raw_sender is None:
        raw_sender = raw_msg.get("sender")
    sender_name = fb.squish(fix_fb_text(raw_sender or ""))

    raw_ts = raw_msg.get("timestamp_ms")
    if raw_ts is None:
        raw_ts = raw_msg.get("timestamp")
    ts_ms = _normalize_timestamp_ms(raw_ts)
    if ts_ms is None:
        return None, is_e2ee_schema

    raw_content = raw_msg.get("content")
    if raw_content is None:
        raw_content = raw_msg.get("text")
    content = fix_fb_text(raw_content or "")

    norm: dict[str, Any] = {
        "sender_name": sender_name,
        "timestamp_ms": ts_ms,
        "content": content,
        "type": str(raw_msg.get("type") or ""),
        "is_unsent": bool(raw_msg.get("is_unsent") or raw_msg.get("isUnsent", False)),
    }
    for key in MEDIA_ACTIVITY_KEYS:
        if raw_msg.get(key):
            norm[key] = raw_msg.get(key)
    return norm, is_e2ee_schema


def _should_skip_json_relpath(rel_parts: tuple[str, ...]) -> bool:
    if not rel_parts:
        return True
    lower_parts = tuple(p.lower() for p in rel_parts)
    for part in lower_parts[:-1]:
        if part in SKIP_EXPORT_BUCKETS:
            return True
    filename = lower_parts[-1]
    if filename in SKIP_NON_THREAD_FILENAMES or filename.endswith("_settings.json"):
        return True
    return False


def _extract_friends_from_payload(payload: Any, friends_out: set[str]) -> None:
    if not isinstance(payload, dict):
        return
    for key in ("friends_v2", "friends"):
        items = payload.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict):
                name = fb.squish(fix_fb_text(item.get("name", "")))
                if name:
                    friends_out.add(_norm_name(name))


def _extract_calls_from_payload(
    payload: Any,
    calls_out: list[dict[str, Any]],
    seen_session_ids: set[str],
) -> None:
    if not isinstance(payload, dict):
        return
    sc2 = payload.get("secret_conversations_v2")
    if not isinstance(sc2, dict):
        return
    raw_calls = sc2.get("calls")
    if not isinstance(raw_calls, list):
        return
    for call in raw_calls:
        if not isinstance(call, dict):
            continue
        session_id = str(call.get("session_id") or "")
        if session_id and session_id in seen_session_ids:
            continue
        ts_ms = _normalize_timestamp_ms(call.get("start_time"))
        if ts_ms is None:
            continue
        participants: list[str] = []
        for cp in call.get("call_participants") or []:
            if isinstance(cp, dict):
                ident = fb.squish(fix_fb_text(cp.get("identifier") or cp.get("name") or ""))
                if ident:
                    participants.append(ident)
            elif isinstance(cp, str):
                ident = fb.squish(fix_fb_text(cp))
                if ident:
                    participants.append(ident)
        if not participants:
            continue
        if session_id:
            seen_session_ids.add(session_id)
        calls_out.append(
            {
                "timestamp_ms": ts_ms,
                "participants": list(dict.fromkeys(participants)),
                "duration": max(0, int((call.get("end_time") or 0) - (call.get("start_time") or 0))),
            }
        )


def load_export_bundle(
    export_paths: str | Sequence[str],
) -> tuple[list[dict[str, Any]], set[str], list[dict[str, Any]]]:
    """Зчитує треди (стандартний + E2EE Secure Storage), друзів і дзвінки з одного або кількох шляхів."""
    if isinstance(export_paths, (str, os.PathLike)):
        paths = [str(export_paths)]
    else:
        paths = [str(p) for p in export_paths]
    if not paths:
        raise ValueError("Не вказано жодного шляху до експорту.")

    grouped: dict[str, dict[str, Any]] = {}
    known_friends: set[str] = set()
    calls: list[dict[str, Any]] = []
    seen_session_ids: set[str] = set()

    def add_thread_dict(base_key: str, bucket: str | None, payload: dict[str, Any]) -> None:
        raw_msgs = payload.get("messages")
        if not isinstance(raw_msgs, list):
            return
        raw_parts = payload.get("participants")
        title = payload.get("threadName") or payload.get("title") or ""
        if not isinstance(raw_parts, list) and not title:
            return

        participants = _normalize_participants(raw_parts, fallback_title=str(title or ""))
        norm_msgs: list[dict[str, Any]] = []
        saw_e2ee_schema = False
        for m in raw_msgs:
            nm, is_e2ee_m = _normalize_message(m)
            if is_e2ee_m:
                saw_e2ee_schema = True
            if nm is not None:
                norm_msgs.append(nm)

        raw_tpath = fix_fb_text(payload.get("thread_path") or "")
        if raw_tpath:
            tpath = raw_tpath
        elif bucket is None:
            stem = Path(base_key).stem or "chat"
            tpath = f"e2ee/{stem}"
        else:
            tpath = base_key

        tpath_low = tpath.lower()
        is_e2ee = (
            bucket == "e2ee_cutover"
            or saw_e2ee_schema
            or "e2ee" in tpath_low
            or "encrypted" in tpath_low
            or "secure_storage" in tpath_low
            or bucket is None
        )

        entry = grouped.get(base_key)
        if entry is None:
            grouped[base_key] = {
                "thread_path": tpath,
                "participants": list(dict.fromkeys(participants)),
                "messages": norm_msgs,
                "thread_type": payload.get("thread_type", ""),
                "is_e2ee": is_e2ee,
                "is_standard": bucket == "inbox" or bucket == "archived_threads",
            }
        else:
            existing = set(entry["participants"])
            for p in participants:
                if p not in existing:
                    entry["participants"].append(p)
                    existing.add(p)
            entry["messages"].extend(norm_msgs)
            if not entry["thread_path"] and tpath:
                entry["thread_path"] = tpath
            entry["is_e2ee"] = bool(entry["is_e2ee"] or is_e2ee)
            entry["is_standard"] = bool(entry["is_standard"] or bucket in ("inbox", "archived_threads"))

    def ingest_json_bytes(source_id: str, rel_parts: tuple[str, ...], raw_bytes: bytes) -> None:
        if not rel_parts:
            return
        filename_low = rel_parts[-1].lower()
        if any(p.lower() in SKIP_EXPORT_BUCKETS for p in rel_parts[:-1]):
            return

        if filename_low in ("your_friends.json", "secret_conversations.json"):
            try:
                aux_payload = json.loads(raw_bytes.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return
            if filename_low == "your_friends.json":
                _extract_friends_from_payload(aux_payload, known_friends)
            else:
                _extract_calls_from_payload(aux_payload, calls, seen_session_ids)
            return

        if _should_skip_json_relpath(rel_parts):
            return

        is_std_msg = bool(MESSAGE_FILE_RE.match(rel_parts[-1]))
        bucket, dir_key = _extract_thread_bucket_and_dir(rel_parts)
        if is_std_msg and bucket is None:
            # На випадок message_1.json у нетиповій E2EE теці все одно спробуємо розпарсити нижче,
            # якщо файл не у SKIP_EXPORT_BUCKETS.
            pass

        try:
            payload = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if not isinstance(payload, dict):
            return

        # Формат 1: прямий об'єкт діалогу (стандартний message_*.json або E2EE окремий файл)
        if isinstance(payload.get("messages"), list) and (
            isinstance(payload.get("participants"), list)
            or payload.get("threadName")
            or payload.get("title")
        ):
            key_base = f"{source_id}:{dir_key}" if bucket is not None else f"{source_id}:{'/'.join(rel_parts)}"
            add_thread_dict(key_base, bucket, payload)
            return

        # Формат 2: обгортка зі списком threads або conversations (E2EE Secure Storage)
        for list_key in ("threads", "conversations"):
            items = payload.get(list_key)
            if isinstance(items, list):
                for idx, item in enumerate(items):
                    if not isinstance(item, dict):
                        continue
                    item_key = f"{source_id}:{'/'.join(rel_parts)}#t{idx}"
                    add_thread_dict(item_key, None, item)

    for src_idx, export_path in enumerate(paths):
        if not os.path.exists(export_path):
            raise FileNotFoundError(f"Шлях не існує: {export_path}")
        source_id = f"s{src_idx}"

        if zipfile.is_zipfile(export_path):
            with zipfile.ZipFile(export_path, "r") as zf:
                for info in sorted(zf.infolist(), key=lambda x: x.filename):
                    if info.is_dir():
                        continue
                    parts = tuple(p for p in Path(info.filename).parts if p not in ("", "."))
                    if not parts or not parts[-1].lower().endswith(".json"):
                        continue
                    ingest_json_bytes(source_id, parts, zf.read(info.filename))
        elif os.path.isdir(export_path):
            root_path = Path(export_path)
            for file_path in sorted(root_path.rglob("*.json")):
                if not file_path.is_file():
                    continue
                rel_parts = file_path.relative_to(root_path).parts
                ingest_json_bytes(source_id, rel_parts, file_path.read_bytes())
        elif os.path.isfile(export_path) and export_path.lower().endswith(".json"):
            file_path = Path(export_path)
            ingest_json_bytes(source_id, (file_path.name,), file_path.read_bytes())
        else:
            raise ValueError(f"Очікувався .zip, тека або .json експорту: {export_path}")

    return list(grouped.values()), known_friends, calls


def load_threads_from_export(export_paths: str | Sequence[str]) -> list[dict[str, Any]]:
    """Зворотна сумісність: повертає лише список тредів із load_export_bundle."""
    threads, _friends, _calls = load_export_bundle(export_paths)
    return threads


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


def _is_system_or_empty_noise(
    msg: dict[str, Any],
    text: str,
    allow_empty_without_media: bool = False,
) -> bool:
    if msg.get("is_unsent"):
        return True
    msg_type = str(msg.get("type") or "")
    if msg_type in ("Subscribe", "Unsubscribe"):
        return True
    stripped = text.strip()
    if stripped and (BOILERPLATE_RE.match(stripped) or REACTION_MSG_RE.match(stripped)):
        return True
    has_media = any(bool(msg.get(k)) for k in MEDIA_ACTIVITY_KEYS)
    if not stripped and not has_media:
        return not allow_empty_without_media
    return False


def _resolve_person_greeting(
    full_name: str,
    overrides: dict[str, Any],
) -> fb.Greeting | None:
    """Розв'язує ім'я людини (підтримує зворотний порядок LastName FirstName)."""
    tokens = full_name.split()
    if not tokens:
        return None
    g1 = fb.resolve_first(tokens[0], overrides)
    if len(tokens) >= 2 and (g1 is None or g1.how not in ("словник", "перевизначення")):
        g2 = fb.resolve_first(tokens[1], overrides)
        if g2 is not None and g2.how in ("словник", "перевизначення"):
            return g2
    return g1


def _has_substantive_non_bday_message(raw_msgs: list[dict[str, Any]]) -> bool:
    """Перевіряє, чи є в діалозі хоча б одне не-ДР повідомлення з текстом або медіа."""
    last_bday_ts_ms: int | None = None
    for msg in raw_msgs:
        ts_ms = int(msg["timestamp_ms"])
        text = fix_fb_text(msg.get("content") or "")
        if _is_system_or_empty_noise(msg, text, allow_empty_without_media=False):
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
        return True
    return False


def _ensure_contact(contacts: dict[str, dict[str, Any]], name: str) -> dict[str, Any]:
    bucket = contacts.get(name)
    if bucket is None:
        bucket = {
            "name": name,
            "thread_path": "",
            "max_ts": 0,
            "messages": [],
            "has_1on1_std": False,
            "has_1on1_e2ee": False,
            "has_group": False,
            "group_msgs": 0,
            "group_dates": set(),
            "group_last_date": None,
            "calls_count": 0,
            "last_call_date": None,
        }
        contacts[name] = bucket
    return bucket


def analyze_export(
    export_paths: str | Sequence[str],
    me_name: str | None = None,
    days: int = 365,
    today: date | None = None,
    stats: dict[str, int] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Аналізує експорт(и) повідомлень Facebook і повертає (me_name, відсортовані_рядки)."""
    threads, known_friends, calls = load_export_bundle(export_paths)
    resolved_me = fb.squish(me_name) if me_name else detect_me_name(threads)
    today_date = today or date.today()
    cutoff_date = today_date - timedelta(days=days)
    overrides = fb.load_overrides()

    contacts: dict[str, dict[str, Any]] = {}
    filtered_business = 0

    for thread in threads:
        participants = list(thread.get("participants", []))
        if thread.get("is_e2ee") and len(participants) == 1 and participants[0] != resolved_me:
            participants = [resolved_me, participants[0]]
        if resolved_me not in participants:
            continue
        tpath = thread.get("thread_path", "")
        msgs = thread.get("messages", [])

        # 1-на-1 діалоги
        if len(participants) == 2:
            others = [p for p in participants if p != resolved_me]
            if len(others) != 1:
                continue
            other_name = others[0]
            norm_other = _norm_name(other_name)

            if not is_likely_person(other_name, tpath, overrides=overrides, known_friends=known_friends):
                if norm_other not in NON_PERSON_NAMES and "marketplace" not in tpath.lower():
                    filtered_business += 1
                continue

            if norm_other not in known_friends and _is_business_thread(msgs, resolved_me):
                filtered_business += 1
                continue

            max_ts = max(
                (int(m.get("timestamp_ms", 0)) for m in msgs if isinstance(m.get("timestamp_ms"), (int, float))),
                default=0,
            )

            bucket = _ensure_contact(contacts, other_name)
            bucket["messages"].extend(msgs)
            if thread.get("is_e2ee"):
                bucket["has_1on1_e2ee"] = True
            if thread.get("is_standard") or not thread.get("is_e2ee"):
                bucket["has_1on1_std"] = True
            if max_ts >= bucket["max_ts"] and tpath:
                bucket["max_ts"] = max_ts
                cur_has_num = bool(_extract_numeric_thread_id(bucket["thread_path"]))
                new_has_num = bool(_extract_numeric_thread_id(tpath))
                if not cur_has_num or new_has_num:
                    bucket["thread_path"] = tpath
            continue

        # Активні малі групові чати (3..10 учасників)
        if 3 <= len(participants) <= 10:
            raw_group_msgs = [
                m for m in msgs
                if isinstance(m, dict) and isinstance(m.get("timestamp_ms"), (int, float))
            ]
            raw_group_msgs.sort(key=lambda m: int(m["timestamp_ms"]))
            valid_group_msgs: list[tuple[date, str]] = []
            me_spoke_in_group = False
            seen_gkeys: set[tuple[int, str, str]] = set()
            for msg in raw_group_msgs:
                ts_ms = int(msg["timestamp_ms"])
                sender = fb.squish(fix_fb_text(msg.get("sender_name", "")))
                text = fix_fb_text(msg.get("content") or "")
                gkey = (ts_ms // 1000, _norm_name(sender), text)
                if gkey in seen_gkeys:
                    continue
                seen_gkeys.add(gkey)
                msg_date = datetime.fromtimestamp(ts_ms / 1000.0).date()
                if msg_date < cutoff_date or msg_date > today_date:
                    continue
                if _is_system_or_empty_noise(msg, text, allow_empty_without_media=False):
                    continue
                if is_birthday_message(text):
                    continue
                valid_group_msgs.append((msg_date, sender))
                if sender == resolved_me:
                    me_spoke_in_group = True

            if len(valid_group_msgs) >= 5 and me_spoke_in_group:
                others = [p for p in participants if p != resolved_me]
                for other_name in others:
                    if not is_likely_person(other_name, tpath, overrides=overrides, known_friends=known_friends):
                        continue
                    bucket = _ensure_contact(contacts, other_name)
                    bucket["has_group"] = True
                    person_dates = [d for d, s in valid_group_msgs if s == other_name]
                    if person_dates:
                        bucket["group_msgs"] += len(person_dates)
                        bucket["group_dates"].update(person_dates)
                        latest_pd = max(person_dates)
                        if bucket["group_last_date"] is None or latest_pd > bucket["group_last_date"]:
                            bucket["group_last_date"] = latest_pd

    # E2EE-дзвінки із secret_conversations.json
    for call in calls:
        participants = call.get("participants", [])
        if len(participants) < 2:
            continue
        call_date = datetime.fromtimestamp(int(call["timestamp_ms"]) / 1000.0).date()
        if call_date < cutoff_date or call_date > today_date:
            continue
        others = [p for p in participants if p != resolved_me]
        for other_name in others:
            if not is_likely_person(other_name, "", overrides=overrides, known_friends=known_friends):
                continue
            bucket = _ensure_contact(contacts, other_name)
            bucket["calls_count"] += 1
            if bucket["last_call_date"] is None or call_date > bucket["last_call_date"]:
                bucket["last_call_date"] = call_date

    # Якщо контакт випадково потрапив у групу/дзвінок без 1-на-1, але збігається з відфільтрованим — ок;
    # основні контакти рахуємо нижче.
    rows: list[dict[str, Any]] = []
    for contact in contacts.values():
        other_name = contact["name"]
        raw_msgs = [
            m for m in contact["messages"]
            if isinstance(m, dict) and isinstance(m.get("timestamp_ms"), (int, float))
        ]
        raw_msgs.sort(key=lambda m: int(m["timestamp_ms"]))
        has_other_non_bday = _has_substantive_non_bday_message(raw_msgs)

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

            dedup_key = (ts_ms // 1000, _norm_name(sender), text)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            msg_date = datetime.fromtimestamp(ts_ms / 1000.0).date()
            in_courtesy_window = (
                last_bday_ts_ms is not None
                and 0 <= (ts_ms - last_bday_ts_ms) <= COURTESY_WINDOW_MS
            )

            if sender != resolved_me and msg_date == today_date and not _is_system_or_empty_noise(msg, text, False):
                messaged_today = 1

            if _is_system_or_empty_noise(
                msg,
                text,
                allow_empty_without_media=(has_other_non_bday and not in_courtesy_window),
            ):
                continue

            if is_birthday_message(text):
                last_bday_ts_ms = ts_ms
                continue

            if in_courtesy_window and is_courtesy_reply(text):
                continue

            if msg_date < cutoff_date or msg_date > today_date:
                continue

            active_dates.add(msg_date)
            if sender == resolved_me:
                msgs_out += 1
                out_dates.add(msg_date)
                reactions = msg.get("reactions")
                if isinstance(reactions, list) and reactions:
                    other_reacted = False
                    for rx in reactions:
                        if not isinstance(rx, dict):
                            continue
                        actor = fb.squish(fix_fb_text(rx.get("actor") or ""))
                        if actor and actor != resolved_me:
                            other_reacted = True
                            break
                    if other_reacted:
                        in_dates.add(msg_date)
                        msgs_in += 1
            else:
                msgs_in += 1
                in_dates.add(msg_date)

        two_way_days = len(in_dates & out_dates)
        active_days = len(active_dates)
        total_1on1_msgs = msgs_in + msgs_out
        group_person_days = len(contact["group_dates"])
        group_person_msgs = int(contact["group_msgs"])
        calls_count = int(contact["calls_count"])

        candidate_last_dates = [
            d for d in (
                max(active_dates) if active_dates else None,
                contact["group_last_date"],
                contact["last_call_date"],
            )
            if d is not None
        ]
        last_real_date = max(candidate_last_dates) if candidate_last_dates else None
        last_real_chat = last_real_date.isoformat() if last_real_date else ""

        if two_way_days >= 5 or (two_way_days >= 3 and total_1on1_msgs >= 20):
            tier = "A"
        elif (
            two_way_days >= 2
            or (
                two_way_days >= 1
                and (
                    (last_real_date is not None and (today_date - last_real_date).days <= 90)
                    or total_1on1_msgs >= 6
                )
            )
            or (active_days >= 3 and msgs_in >= 1 and msgs_out >= 1)
            or calls_count >= 1
            or (group_person_days >= 2 and group_person_msgs >= 3)
        ):
            tier = "B"
        else:
            tier = "C"

        src_parts: list[str] = []
        if contact["has_1on1_std"]:
            src_parts.append("1on1")
        if contact["has_1on1_e2ee"] and not contact["has_1on1_std"]:
            src_parts.append("e2ee")
        elif contact["has_1on1_e2ee"] and contact["has_1on1_std"]:
            src_parts.append("e2ee")
        if contact["has_group"]:
            src_parts.append("group")
        if calls_count >= 1:
            src_parts.append("call")
        source = "+".join(src_parts) if src_parts else "1on1"

        greeting = _resolve_person_greeting(other_name, overrides)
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
        tone = "ty"

        rows.append(
            {
                "send": send_flag,
                "tier": tier,
                "source": source,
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
            -int(r["send"]),
            -int(r["two_way_days"]),
            -(int(r["msgs_in"]) + int(r["msgs_out"])),
            -int(r["active_days"]),
            r["name"],
        )
    )

    if stats is not None:
        stats["filtered_business"] = filtered_business
        stats["known_friends"] = len(known_friends)
        stats["calls_count"] = len(calls)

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


def _format_summary(
    me_name: str,
    rows: list[dict[str, Any]],
    stats: dict[str, int] | None = None,
) -> str:
    tier_counts = Counter(r["tier"] for r in rows)
    send_count = sum(1 for r in rows if int(r["send"]) == 1)
    today_count = sum(1 for r in rows if int(r["messaged_today"]) == 1)
    biz_count = (stats or {}).get("filtered_business", 0)
    lines = [
        f"Власник акаунта (--me): {me_name}",
        f"Усього контактів (після фільтрів): {len(rows)} | Відсіяно бізнес-сторінок: {biz_count}",
        f"Тири: A={tier_counts['A']}, B={tier_counts['B']}, C={tier_counts['C']}",
        f"До відправки (send=1): {send_count} | Вже писали сьогодні (messaged_today=1): {today_count}",
        "",
        "Топ-25 кандидатів:",
    ]
    for idx, row in enumerate(rows[:25], start=1):
        lines.append(
            f"  {idx:2d}. [{row['tier']}] {row.get('source', '1on1'):10s} send={row['send']} tone={row['tone']} "
            f"{row['name']} -> {row['vocative'] or '?'} ({row['gender'] or '?'}) | "
            f"2way={row['two_way_days']} act={row['active_days']} "
            f"in/out={row['msgs_in']}/{row['msgs_out']} "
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


def _write_sent_state(path: str, state: dict[str, Any]) -> None:
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def _row_matches_state_item(item: dict[str, Any], row: dict[str, str]) -> bool:
    tpath = (row.get("thread_path") or "").strip()
    name = (row.get("name") or "").strip()
    if tpath and item.get("thread_path") == tpath:
        return True
    if name and item.get("name") == name:
        return True
    return False


def load_sent_state(path: str = DEFAULT_SENT_FILE) -> dict[str, Any]:
    if not os.path.exists(path):
        return {"sent": [], "skipped": []}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("sent"), list):
            skipped = data.get("skipped")
            if not isinstance(skipped, list):
                data["skipped"] = []
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"sent": [], "skipped": []}


def is_already_sent(state: dict[str, Any], row: dict[str, str]) -> bool:
    for item in state.get("sent", []):
        if _row_matches_state_item(item, row):
            return True
    return False


def is_already_skipped(state: dict[str, Any], row: dict[str, str]) -> bool:
    for item in state.get("skipped", []):
        if _row_matches_state_item(item, row):
            return True
    return False


def save_skipped_record(path: str, state: dict[str, Any], row: dict[str, str], reason: str) -> None:
    skipped_list = state.setdefault("skipped", [])
    now_iso = datetime.now().isoformat(timespec="seconds")
    for item in skipped_list:
        if _row_matches_state_item(item, row):
            item["skipped_at"] = now_iso
            item["reason"] = reason
            _write_sent_state(path, state)
            return
    skipped_list.append(
        {
            "key": _target_key(row),
            "name": (row.get("name") or "").strip(),
            "thread_path": (row.get("thread_path") or "").strip(),
            "skipped_at": now_iso,
            "reason": reason,
        }
    )
    _write_sent_state(path, state)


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
    if isinstance(state.get("skipped"), list):
        state["skipped"] = [
            item for item in state["skipped"] if not _row_matches_state_item(item, row)
        ]
    _write_sent_state(path, state)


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


def load_profiles_cache(path: str = DEFAULT_PROFILES_FILE) -> dict[str, str]:
    """Зчитує локальний кеш знайдених профілів {name: profile_url}."""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return {
                str(k): str(v)
                for k, v in data.items()
                if isinstance(k, str) and isinstance(v, str) and v.strip()
            }
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def save_profiles_cache(path: str, cache: dict[str, str]) -> None:
    """Атомарно зберігає кеш профілів у JSON."""
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(cache, fh, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def _pick_profile_from_search_cards(
    cards: list[dict[str, str]],
    display_name: str,
) -> tuple[str, str] | None:
    """Обирає найкращий профіль людини з карток результатів пошуку Facebook."""
    ranked: list[tuple[tuple[int, int, int, int], str, str]] = []
    seen_keys: set[str] = set()
    for idx, card in enumerate(cards):
        href = str(card.get("href") or "")
        parsed = fb.parse_profile(href)
        if parsed is None:
            continue
        clean_url, key = parsed
        if key in seen_keys:
            continue
        link_text = fb.squish(str(card.get("text") or ""))
        card_text = fb.squish(str(card.get("card_text") or ""))
        if not (
            fb.option_matches(link_text, display_name)
            or fb.option_matches(card_text, display_name)
        ):
            continue
        seen_keys.add(key)
        score = (
            0 if FRIEND_OR_MSG_CARD_RE.search(card_text) else 1,
            0 if link_text.lower() == display_name.lower() else 1,
            0 if fb.option_matches(link_text, display_name) else 1,
            idx,
        )
        ranked.append((score, clean_url, key))

    if not ranked:
        return None
    ranked.sort(key=lambda item: item[0])
    return ranked[0][1], ranked[0][2]


def _find_profile_url(page: Any, display_name: str) -> tuple[str, str] | None:
    """Швидко знаходить профіль людини через /search/people/?q=... одним JS-викликом."""
    search_url = f"https://www.facebook.com/search/people/?q={quote_plus(display_name)}"
    fb.goto_page(page, search_url, timeout=45000)
    try:
        page.wait_for_selector('[role="main"]', timeout=10000)
    except Exception:
        pass
    time.sleep(1.0)
    if fb.account_restricted(page):
        return None

    script = """() => {
        const main = document.querySelector('[role="main"]') || document.body;
        const anchors = Array.from(main.querySelectorAll('a[href]'));
        const seen = new Set();
        const out = [];
        for (const a of anchors) {
            if (a.closest('[role="banner"]') || a.closest('[role="navigation"]')) continue;
            const rect = a.getBoundingClientRect();
            if (rect.width < 2 || rect.height < 2) continue;
            const href = a.href || a.getAttribute('href') || '';
            if (!href || seen.has(href)) continue;
            seen.add(href);
            const text = (a.innerText || '').replace(/\\s+/g, ' ').trim();
            let cardText = '';
            const article = a.closest('[role="article"]');
            if (article) {
                cardText = (article.innerText || '').replace(/\\s+/g, ' ').trim();
            } else {
                let node = a.parentElement;
                for (let depth = 0; depth < 6 && node && node !== main; depth++) {
                    const r = node.getBoundingClientRect();
                    const t = (node.innerText || '').replace(/\\s+/g, ' ').trim();
                    if (r.height >= 50 && r.height <= 360 && t.length > 0 && t.length <= 400) {
                        cardText = t;
                        if (t.length >= text.length + 5) break;
                    }
                    node = node.parentElement;
                }
            }
            if (!cardText) cardText = text;
            if (cardText.length > 400) cardText = cardText.slice(0, 400);
            out.push({ href, text, card_text: cardText });
            if (out.length >= 30) break;
        }
        return out;
    }"""
    try:
        cards = page.evaluate(script)
    except Exception:
        return None
    if not isinstance(cards, list):
        return None
    return _pick_profile_from_search_cards(cards, display_name)


def _has_incoming_message_today(
    page: Any,
    display_name: str,
    box: Any | None = None,
) -> bool:
    """Перевіряє у віджеті чату (або DOM Messenger), чи є вхідне повідомлення за сьогодні."""
    if box is not None:
        widget_script = """(el) => {
            const todayRe = /^(сьогодні|сегодня|today)\\b/i;
            const youSentRe = /^(ви надіслали|вы отправили|you sent)/i;
            let container = el.closest('[role="dialog"]');
            if (!container) {
                let node = el.parentElement;
                for (let depth = 0; depth < 8 && node && node !== document.body; depth++) {
                    const r = node.getBoundingClientRect();
                    if (r.height >= 260 && r.width >= 250 && r.width <= 560) {
                        container = node;
                    }
                    node = node.parentElement;
                }
            }
            if (!container) return false;
            const cr = container.getBoundingClientRect();
            const midX = cr.left + cr.width * 0.5;
            let sawToday = false;
            for (const item of container.querySelectorAll('div, span, h3, h4')) {
                const txt = (item.innerText || '').replace(/\\s+/g, ' ').trim();
                if (!txt || txt.length > 300) continue;
                if (todayRe.test(txt)) {
                    sawToday = true;
                    continue;
                }
                if (!sawToday) continue;
                if (item.closest('[contenteditable="true"]')) continue;
                const r = item.getBoundingClientRect();
                if (r.width < 12 || r.height < 12 || r.height > 260) continue;
                if (r.left < midX && r.right < cr.right - 60 && !youSentRe.test(txt)) {
                    if (!/^\\d{1,2}:\\d{2}$/.test(txt)) {
                        return true;
                    }
                }
            }
            return false;
        }"""
        try:
            if box.evaluate(widget_script):
                return True
        except Exception:
            return False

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


def _fresh_composer(page: Any, person: Any = None) -> Any | None:
    """Повертає свіжий локатор поля вводу чату після довантаження сторінки."""
    try:
        composers = fb.find_composers(page)
    except Exception:
        return None
    if not composers:
        return None
    if person is not None:
        for candidate in composers:
            try:
                if fb.composer_ready(page, candidate, person, trust_widget=True):
                    return candidate
            except Exception:
                continue
    return composers[0]


def _type_with_human_cadence(
    page: Any, box: Any, message: str, person: Any = None
) -> tuple[bool, Any]:
    """Набирає текст із живим темпом (з оновленням локатора та фолбеком на put_text)."""
    expected = fb.squish(message)
    active_box = box
    try:
        active_box.click(timeout=5000)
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
        if fb.read_box(active_box) == expected:
            return True, active_box
    except Exception:
        pass

    refreshed = _fresh_composer(page, person)
    if refreshed is not None:
        active_box = refreshed
    try:
        ok = fb.put_text(page, active_box, message)
    except Exception:
        return False, active_box
    return bool(ok), active_box


def cmd_analyze(args: argparse.Namespace) -> int:
    stats: dict[str, int] = {}
    me_name, rows = analyze_export(args.paths, me_name=args.me, days=args.days, stats=stats)
    write_targets_csv(args.out, rows)
    print(_format_summary(me_name, rows, stats=stats))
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
    retry_skipped = bool(getattr(args, "retry_skipped", False))
    already_sent_n = sum(1 for r in valid_rows if is_already_sent(sent_state, r))
    already_skipped_n = sum(
        1
        for r in valid_rows
        if not is_already_sent(sent_state, r) and is_already_skipped(sent_state, r)
    )
    pending = [
        r
        for r in valid_rows
        if not is_already_sent(sent_state, r)
        and (retry_skipped or not is_already_skipped(sent_state, r))
    ]
    if args.limit > 0:
        pending = pending[: args.limit]

    if not pending:
        print(
            f"Усі доступні цілі з send=1 вже оброблені "
            f"(всього send=1: {len(valid_rows)}, відправлено: {already_sent_n}, "
            f"пропущено/недоступні: {already_skipped_n})."
        )
        if already_skipped_n > 0:
            print(
                "Щоб повторити пропущених — додай --retry-skipped; "
                "щоб вітати далі — простав send=1 наступним контактам у newyear_targets.csv."
            )
        return 0

    try:
        from playwright.sync_api import sync_playwright
    except ModuleNotFoundError:
        print("Playwright стоїть у venv, а цей python його не бачить.")
        print("Запусти: ./venv/bin/python newyear_bot.py send ...")
        return 1

    picker = TemplatePicker(pools)
    profiles_cache = load_profiles_cache(DEFAULT_PROFILES_FILE)
    fb.cleanup_chrome_locks()
    os.makedirs(fb.PROFILE_DIR, exist_ok=True)

    print(
        f"Готую розсилку для {len(pending)} контактів "
        f"(dry_run={args.dry_run}; всього send=1: {len(valid_rows)}, "
        f"відправлено: {already_sent_n}, пропущено раніше: {already_skipped_n})."
    )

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
            fb.goto_page(page, "https://www.facebook.com/", timeout=45000)
            time.sleep(1.5)

            if fb.needs_login(page):
                if args.dry_run or not sys.stdin.isatty():
                    print("Потрібен вхід у Facebook. Запусти без --dry-run і залогінься.")
                    return 1
                print("Потрібен вхід у Facebook у вікні Chrome.")
                input("Залогінься і натисни Enter ")
                fb.goto_page(page, "https://www.facebook.com/", timeout=45000)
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

                template = picker.pick(tone, gender)
                message = template.format(name=vocative)
                print(f"\n[{idx}/{len(pending)}] {name} ({tone}, {gender}, «{vocative}»)")

                person = None
                try:
                    cached_url = profiles_cache.get(name, "")
                    parsed = fb.parse_profile(cached_url) if cached_url else None
                    if parsed is None:
                        parsed = _find_profile_url(page, name)
                        if fb.account_restricted(page):
                            print("⛔ ОБМЕЖЕННЯ FACEBOOK: потрібно підтвердити особу. Зупиняюсь.")
                            break
                        if parsed is None:
                            if not args.dry_run:
                                save_skipped_record(
                                    DEFAULT_SENT_FILE,
                                    sent_state,
                                    row,
                                    "не знайшов профіль у пошуку Facebook",
                                )
                                print(
                                    f"  ПРОПУСК (збережено в skipped): "
                                    f"не знайшов профіль у пошуку Facebook: {name}"
                                )
                            else:
                                print(f"  ПРОПУСК: не знайшов профіль у пошуку Facebook: {name}")
                            continue
                        profiles_cache[name] = parsed[0]
                        save_profiles_cache(DEFAULT_PROFILES_FILE, profiles_cache)

                    profile_url, profile_key = parsed
                    person = fb.Person(
                        name=name,
                        first=vocative,
                        profile_url=profile_url,
                        key=profile_key,
                        greeting=fb.Greeting(
                            vocative=vocative,
                            gender=gender,
                            confidence="sure",
                            how="словник",
                        ),
                        fb_gender=gender,
                        fb_gender_note="з CSV",
                    )

                    box, reason = fb.open_composer(page, person)
                    if fb.account_restricted(page) or (reason and "підтвердити особу" in reason.lower()):
                        print("⛔ ОБМЕЖЕННЯ FACEBOOK: потрібно підтвердити особу. Зупиняюсь.")
                        break
                    if reason or box is None:
                        skip_reason = reason or "поле вводу не з'явилось"
                        if not args.dry_run:
                            save_skipped_record(DEFAULT_SENT_FILE, sent_state, row, skip_reason)
                            print(f"  ПРОПУСК (збережено в skipped): {skip_reason}")
                        else:
                            print(f"  ПРОПУСК: {skip_reason}")
                        continue

                    if _has_incoming_message_today(page, name, box=box):
                        if not args.dry_run:
                            save_skipped_record(
                                DEFAULT_SENT_FILE,
                                sent_state,
                                row,
                                "контакт вже написав сьогодні",
                            )
                            print("  ПРОПУСК (збережено в skipped): контакт вже написав сьогодні")
                        else:
                            print("  ПРОПУСК: контакт вже написав сьогодні")
                        continue

                    print(f"  Текст: {message}")
                    if args.dry_run:
                        print("  [DRY-RUN] Поле готове, повідомлення не відправляю.")
                        continue

                    typed_ok, box = _type_with_human_cadence(page, box, message, person=person)
                    if not typed_ok:
                        print("  FAIL: не вдалося ввести текст у поле")
                        fb.shot(page, person)
                        continue

                    time.sleep(random.uniform(0.35, 0.75))
                    if not fb.push_send(page, box, message, person):
                        print("  FAIL: доставка повідомлення не підтверджена")
                        fb.shot(page, person)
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
                        if sent_in_run > 0 and sent_in_run % 25 == 0:
                            extra_break = random.uniform(30.0, 50.0)
                            print(f"  Перерва після 25 відправок: {extra_break:.1f} с...")
                            time.sleep(extra_break)
                except KeyboardInterrupt:
                    raise
                except Exception as exc:
                    print(f"  FAIL: {exc}")
                    if person is not None:
                        fb.shot(page, person)
                    continue
                finally:
                    fb.close_chat(page)
                    fb.close_extra_pages(page)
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

    # 3. Малий активний груповий чат на 3 учасники (має додати активних друзів із source=group)
    group_msgs = [
        make_msg("Ірина Савченко", "Всім привіт у групі!", ts_days_ago(5, 14, 0)),
        make_msg(me_cyr, "Привіт! Збираємось на вихідні?", ts_days_ago(5, 14, 15)),
        make_msg("Ірина Савченко", "Так, давайте в суботу!", ts_days_ago(4, 10, 0)),
        make_msg("Ірина Савченко", "Я забронюю столик.", ts_days_ago(4, 10, 5)),
        make_msg("Тарас Бондар", "Круто, буду!", ts_days_ago(4, 11, 0)),
    ]

    # 4. Активний друг, який вже написав СЬОГОДНІ (messaged_today=1 та send=0)
    friend_today = "Олена Шевченко"
    msgs_today: list[dict[str, Any]] = []
    for d_ago in (15, 30, 45, 60, 90):
        msgs_today.append(make_msg(friend_today, "Зустрінемося на каву?", ts_days_ago(d_ago, 15, 0)))
        msgs_today.append(make_msg(me_cyr, "Так, звісно, давай о 17:00!", ts_days_ago(d_ago, 15, 20)))
    msgs_today.append(make_msg(friend_today, "Як ти сьогодні?", ts_days_ago(0, 9, 10)))

    # 5. Бізнес-сторінки (за назвою та за автовідповіддю)
    biz_by_name_1 = "Омелян Меблі Київ"
    biz_by_name_2 = "Mebleton"
    biz_by_msg = "Петро Іваненко"
    msgs_biz_msg = [
        make_msg(me_cyr, "Доброго дня, яка ціна?", ts_days_ago(20, 10, 0)),
        make_msg(biz_by_msg, "Вітаємо! Чим ми можемо вам допомогти?", ts_days_ago(20, 10, 1)),
    ]

    # 6. Реакції, "з вашим днем" і "дякую за привітання" (все має відсіюватись)
    bday_v2 = "Костянтин Сімфоров"
    msgs_bday_v2 = [
        make_msg(me_cyr, "Костянтин, з вашим днем! Успіхів!", ts_days_ago(12, 9, 0)),
        make_msg(bday_v2, "Реагує ❤ на ваше повідомлення «»", ts_days_ago(12, 9, 30)),
        make_msg(bday_v2, "Дякую за привітання!", ts_days_ago(12, 10, 0)),
    ]

    # 7. Глибока одноденна розмова (>90 днів тому, >=6 повідомлень) -> Tier B
    deep_1day = "Дмитро Тітов"
    msgs_deep = [
        make_msg(me_cyr, "Привіт, як проєкт?", ts_days_ago(180, 10, 0)),
        make_msg(deep_1day, "Працюємо, скоро реліз!", ts_days_ago(180, 10, 5)),
        make_msg(me_cyr, "Супер, скинеш деталі?", ts_days_ago(180, 10, 10)),
        make_msg(deep_1day, "Ось посилання і нотатки по етапах.", ts_days_ago(180, 10, 15)),
        make_msg(me_cyr, "Глянув, вогонь!", ts_days_ago(180, 10, 20)),
        make_msg(deep_1day, "Домовились, зідзвонимось.", ts_days_ago(180, 10, 25)),
    ]

    # 8. E2EE Secure Storage JSON (participants: ["..."], senderName, timestamp у секундах, text)
    e2ee_friend = "Alyona Bereza"
    e2ee_payload = {
        "threadName": e2ee_friend,
        "participants": [me_cyr, e2ee_friend],
        "messages": [
            {
                "senderName": e2ee_friend,
                "timestamp": int(ts_days_ago(14, 12, 0) / 1000),
                "text": "Привіт, як справи перед Новим роком?",
            },
            {
                "senderName": me_cyr,
                "timestamp": int(ts_days_ago(14, 12, 10) / 1000),
                "text": "Привіт! Все супер, готуємось!",
            },
            {
                "senderName": e2ee_friend,
                "timestamp": int(ts_days_ago(7, 15, 0) / 1000),
                "text": "Клас, набери завтра!",
            },
            {
                "senderName": me_cyr,
                "timestamp": int(ts_days_ago(7, 15, 5) / 1000),
                "text": "Обов'язково!",
            },
        ],
    }

    # 9. Дзвінок у secret_conversations.json
    caller_name = "Anastasiia Patalakha"
    sc_payload = {
        "secret_conversations_v2": {
            "calls": [
                {
                    "start_time": int(ts_days_ago(2, 16, 0) / 1000),
                    "end_time": int(ts_days_ago(2, 16, 5) / 1000),
                    "session_id": 999111222,
                    "call_participants": [
                        {"identifier": encode_fb_mojibake(me_cyr)},
                        {"identifier": encode_fb_mojibake(caller_name)},
                    ],
                }
            ]
        }
    }

    # Перевірка Alyona, Natali, Nataly та зворотного порядку LastName FirstName
    alyona_g = fb.resolve_first("Alyona", {})
    assert alyona_g is not None and alyona_g.vocative == "Альона" and alyona_g.gender == "female" and alyona_g.confidence == "sure", (
        f"Очікували Alyona -> Альона (female, sure), отримали {alyona_g}"
    )
    natali_g = _resolve_person_greeting("Natali Koscheyeva", {})
    assert natali_g is not None and natali_g.vocative == "Наталі" and natali_g.gender == "female", f"Natali: {natali_g}"
    nataly_g = _resolve_person_greeting("Nataly Zabarna", {})
    assert nataly_g is not None and nataly_g.vocative == "Наташа" and nataly_g.gender == "female", f"Nataly: {nataly_g}"
    rev_g = _resolve_person_greeting("Lytvynenko Dmytro", {})
    assert rev_g is not None and rev_g.vocative == "Діма" and rev_g.gender == "male", f"Reversed: {rev_g}"

    # 10. Реакції на вихідні не-ДР повідомлення, isUnsent та export_report.json
    react_buddy = "Roman Khorolskyi"
    react_payload = {
        "threadName": "Roman Khorolskyi_382",
        "participants": [me_cyr, react_buddy],
        "messages": [
            {
                "senderName": me_cyr,
                "timestamp": ts_days_ago(50, 10, 0),
                "text": "Ромо, з твоїм днем!",
                "reactions": [{"actor": react_buddy, "reaction": "❤"}],
                "isUnsent": False,
            },
            {
                "senderName": react_buddy,
                "timestamp": ts_days_ago(30, 11, 0),
                "text": "Це повідомлення видалено",
                "isUnsent": True,
            },
        ] + [
            {
                "senderName": me_cyr,
                "timestamp": ts_days_ago(d_ago, 14, 0),
                "text": f"https://example.com/reel/{d_ago}",
                "reactions": [{"actor": react_buddy, "reaction": "😆"}],
                "isUnsent": False,
            }
            for d_ago in (5, 10, 15, 20, 25)
        ],
    }

    with tempfile.TemporaryDirectory() as tmpdir:
        zip_path = os.path.join(tmpdir, "fb_export.zip")
        e2ee_zip_path = os.path.join(tmpdir, "e2ee_export.zip")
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
            zf.writestr(
                "inbox/omelan_mebli/message_1.json",
                json.dumps(
                    make_thread([me_cyr, biz_by_name_1], "inbox/omelan_mebli", msgs_a),
                    ensure_ascii=True,
                ),
            )
            zf.writestr(
                "inbox/mebleton/message_1.json",
                json.dumps(
                    make_thread([me_cyr, biz_by_name_2], "inbox/mebleton", msgs_a),
                    ensure_ascii=True,
                ),
            )
            zf.writestr(
                "inbox/petro_biz/message_1.json",
                json.dumps(
                    make_thread([me_cyr, biz_by_msg], "inbox/petro_biz", msgs_biz_msg),
                    ensure_ascii=True,
                ),
            )
            zf.writestr(
                "inbox/kostyantyn_bday/message_1.json",
                json.dumps(
                    make_thread([me_cyr, bday_v2], "inbox/kostyantyn_bday", msgs_bday_v2),
                    ensure_ascii=True,
                ),
            )
            zf.writestr(
                "e2ee_cutover/dmytro_deep/message_1.json",
                json.dumps(
                    make_thread([me_cyr, deep_1day], "e2ee_cutover/dmytro_deep", msgs_deep),
                    ensure_ascii=True,
                ),
            )
            zf.writestr(
                "your_facebook_activity/messages/secret_conversations.json",
                json.dumps(sc_payload, ensure_ascii=True),
            )

        with zipfile.ZipFile(e2ee_zip_path, "w") as zf2:
            zf2.writestr(
                "messages/alyona_bereza.json",
                json.dumps(e2ee_payload, ensure_ascii=False),
            )
            zf2.writestr(
                "messages/roman_khorolskyi.json",
                json.dumps(react_payload, ensure_ascii=False),
            )
            zf2.writestr(
                "messages/export_report.json",
                json.dumps({"threads": {"exported": 2}, "messages": {"written": 10}}, ensure_ascii=False),
            )

        stats: dict[str, int] = {}
        detected_me, rows = analyze_export(
            [zip_path, e2ee_zip_path],
            me_name=None,
            days=365,
            today=today_fixed,
            stats=stats,
        )
        assert detected_me == me_cyr, f"Очікували me={me_cyr!r}, отримали {detected_me!r}"
        assert stats.get("filtered_business", 0) == 3, f"Очікували 3 відсіяні бізнес-сторінки: {stats}"

        by_name = {r["name"]: r for r in rows}
        assert biz_by_name_1 not in by_name
        assert biz_by_name_2 not in by_name
        assert biz_by_msg not in by_name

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

        row_bday2 = by_name[bday_v2]
        assert row_bday2["tier"] == "C" and row_bday2["active_days"] == 0, f"Реакції/ДН не відфільтровано: {row_bday2}"

        row_today = by_name[friend_today]
        assert row_today["messaged_today"] == 1, f"Очікували messaged_today=1: {row_today}"
        assert row_today["send"] == 0, f"Очікували send=0 коли вже писав сьогодні: {row_today}"

        row_deep = by_name[deep_1day]
        assert row_deep["tier"] == "B" and row_deep["send"] == 1, f"Глибока 1-денна розмова має бути Tier B: {row_deep}"

        row_e2ee = by_name[e2ee_friend]
        assert row_e2ee["tier"] == "B" and row_e2ee["send"] == 1, f"E2EE-контакт має бути Tier B: {row_e2ee}"
        assert row_e2ee["vocative"] == "Альона" and row_e2ee["source"] == "e2ee", f"E2EE row mismatch: {row_e2ee}"

        row_grp = by_name["Ірина Савченко"]
        assert row_grp["tier"] == "B" and row_grp["source"] == "group" and row_grp["send"] == 1, f"Group row: {row_grp}"

        row_grp_quiet = by_name["Тарас Бондар"]
        assert row_grp_quiet["tier"] == "C" and row_grp_quiet["source"] == "group", f"Quiet group row: {row_grp_quiet}"

        row_call = by_name[caller_name]
        assert row_call["tier"] == "B" and row_call["source"] == "call" and row_call["send"] == 1, f"Call row: {row_call}"

        row_react = by_name[react_buddy]
        assert row_react["tier"] == "A" and row_react["two_way_days"] == 5 and row_react["msgs_in"] == 5 and row_react["send"] == 1, (
            f"Reaction buddy mismatch (bday reaction/isUnsent leaked or reactions missed): {row_react}"
        )

        write_targets_csv(csv_path, rows)
        with open(csv_path, "rb") as bf:
            raw_head = bf.read(3)
        assert raw_head == b"\xef\xbb\xbf", "CSV має починатися з UTF-8 BOM"

        loaded_rows = read_targets_csv(csv_path)
        assert len(loaded_rows) == len(rows)
        assert loaded_rows[0]["name"] == friend_a
        assert "source" in loaded_rows[0]

    # Перевірка вибору профілю з результатів пошуку та кешу профілів
    sample_cards = [
        {"href": "https://www.facebook.com/groups/123456", "text": "Anastasiia Patalakha Group", "card_text": "Anastasiia Patalakha Group"},
        {"href": "https://www.facebook.com/search/people/?q=Anastasiia", "text": "Anastasiia Patalakha", "card_text": "Search"},
        {"href": "https://www.facebook.com/random.anastasiia", "text": "Anastasiia Patalakha", "card_text": "Anastasiia Patalakha Київ"},
        {"href": "https://www.facebook.com/anastasiia.real", "text": "Anastasiia Patalakha", "card_text": "Anastasiia Patalakha · Друг · Повідомлення"},
    ]
    picked = _pick_profile_from_search_cards(sample_cards, "Anastasiia Patalakha")
    assert picked == ("https://www.facebook.com/anastasiia.real", "user:anastasiia.real"), f"Picked wrong profile: {picked}"

    with tempfile.TemporaryDirectory() as cache_dir:
        cache_path = os.path.join(cache_dir, "profiles.json")
        save_profiles_cache(cache_path, {"Anastasiia Patalakha": "https://www.facebook.com/anastasiia.real"})
        loaded_cache = load_profiles_cache(cache_path)
        assert loaded_cache == {"Anastasiia Patalakha": "https://www.facebook.com/anastasiia.real"}

        sent_path = os.path.join(cache_dir, "sent.json")
        with open(sent_path, "w", encoding="utf-8") as sf:
            json.dump({"sent": []}, sf)
        st = load_sent_state(sent_path)
        assert st == {"sent": [], "skipped": []}, f"Старий формат має додавати skipped: {st}"

        test_row = {"name": "Test User", "thread_path": "inbox/test_1"}
        save_skipped_record(sent_path, st, test_row, "чат недоступний")
        st2 = load_sent_state(sent_path)
        assert is_already_skipped(st2, test_row), "skipped контакт не знайдено"
        assert len(st2["skipped"]) == 1 and st2["skipped"][0]["reason"] == "чат недоступний"

        save_skipped_record(sent_path, st2, test_row, "поле вводу не з'явилось")
        st3 = load_sent_state(sent_path)
        assert len(st3["skipped"]) == 1 and st3["skipped"][0]["reason"] == "поле вводу не з'явилось"

        save_sent_record(sent_path, st3, test_row, "Привіт, Тесте!")
        st4 = load_sent_state(sent_path)
        assert is_already_sent(st4, test_row), "sent контакт не знайдено"
        assert not is_already_skipped(st4, test_row), "sent контакт має зникати зі skipped"
        assert len(st4["skipped"]) == 0 and len(st4["sent"]) == 1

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

    p_analyze = subparsers.add_parser("analyze", help="Проаналізувати Facebook Messages експорт(и)")
    p_analyze.add_argument(
        "paths",
        nargs="+",
        help="Один або кілька шляхів до .zip, розпакованої теки чи .json (стандартний та/або E2EE експорт)",
    )
    p_analyze.add_argument("--me", default=None, help='Ваше ім\'я у Facebook (напр. "Олег Нагорний")')
    p_analyze.add_argument("--days", type=int, default=365, help="Вікно аналізу в днях (типово 365)")
    p_analyze.add_argument("--out", default=DEFAULT_CSV_FILE, help="Вихідний CSV файл")

    p_preview = subparsers.add_parser("preview", help="Переглянути підготовлені привітання з CSV")
    p_preview.add_argument("--csv", default=DEFAULT_CSV_FILE, help="Шлях до CSV-файлу")
    p_preview.add_argument("--greetings", default=DEFAULT_GREETINGS_FILE, help="Шлях до файлу шаблонів")

    p_send = subparsers.add_parser("send", help="Надіслати привітання через Messenger")
    p_send.add_argument("--csv", default=DEFAULT_CSV_FILE, help="Шлях до CSV-файлу")
    p_send.add_argument("--greetings", default=DEFAULT_GREETINGS_FILE, help="Шлях до файлу шаблонів")
    p_send.add_argument("--limit", type=int, default=30, help="Максимум відправок за запуск (типово 30; 0 = без ліміту)")
    p_send.add_argument("--dry-run", action="store_true", help="Відкрити чати і перевірити план без відправки")
    p_send.add_argument("--min-delay", type=float, default=8.0, help="Мін. пауза між відправками в сек (типово 8)")
    p_send.add_argument("--max-delay", type=float, default=12.0, help="Макс. пауза між відправками в сек (типово 12)")
    p_send.add_argument(
        "--retry-skipped",
        action="store_true",
        help="Повторно спробувати раніше пропущені/недоступні контакти зі skipped",
    )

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
