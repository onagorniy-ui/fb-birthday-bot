"""Вітання з днем народження у Facebook (хмарна версія для Linux + Xvfb + Telegram).

Звертання завжди кирилицею. Відоме ім'я береться зі словника
вже в кличному відмінку. Латиницю, якої немає в словнику,
перекладаємо українською і теж вітаємо.
Текст чоловічий чи жіночий береться зі статі в профілі Facebook,
а шаблони завантажуються з файлу greetings.txt поруч із програмою.
Якщо стать не вказана, береться стать зі словника/імені (а для двостатевих імен типу Женя/Саша — чоловіче привітання).
У чат Enter натискається лише після того, як текст прочитано з поля.
Успіхом вважається лише повідомлення, яке вже видно у відкритій переписці.
"""

from __future__ import annotations

import json
import os
import random
import re
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Callable
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))

GREETINGS_FILE = os.path.join(ROOT, "greetings.txt")
SENT_FILE = os.path.join(ROOT, "sent_today.json")
OVERRIDES_FILE = os.path.join(ROOT, "name_overrides.json")
PROFILE_DIR = os.path.join(ROOT, "fb_profile")
FAIL_DIR = os.path.join(ROOT, "fail_shots")

SELECT_ALL_KEY = "Meta+A" if sys.platform == "darwin" else "Control+A"

DEFAULT_MESSAGE_MALE = """{name}, з твоїм днем 🥳
Бажаю, щоб цей рік приніс більше хороших людей, сильних ідей і саме твоїх моментів 😎
Нехай справи рухаються вперед, а життя не забуває приємно дивувати.
Файного тобі року 🚀"""

DEFAULT_MESSAGE_FEMALE = """{name}, з твоїм днем! 🥳
Бажаю, щоб цей рік був про тебе 🦋.
Більше приємних зустрічей, красивих моментів і спонтанних «а чому б і так!» ✨
Нехай буде багато приводів посміхатися і жити так, як тобі подобається ❤️"""

MALE_SECTION_RE = re.compile(r"^\s*\[\s*чоловіки\s*\]\s*$", re.I)
FEMALE_SECTION_RE = re.compile(r"^\s*\[\s*жінки\s*\]\s*$", re.I)


def setup_console():
    """Налаштовує UTF-8 у потоках виводу, щоб кирилиця та емодзі не падали."""
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def parse_greetings_text(raw_text: str) -> tuple[str, str]:
    """Розбирає текст із секціями [ЧОЛОВІКИ] та [ЖІНКИ] і перевіряє шаблони."""
    normalized = (raw_text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    sections = {}
    current_key = None

    for line in normalized.split("\n"):
        if MALE_SECTION_RE.match(line):
            if "male" in sections:
                raise ValueError("У файлі привітань знайдено дублікат секції [ЧОЛОВІКИ].")
            current_key = "male"
            sections[current_key] = []
            continue
        if FEMALE_SECTION_RE.match(line):
            if "female" in sections:
                raise ValueError("У файлі привітань знайдено дублікат секції [ЖІНКИ].")
            current_key = "female"
            sections[current_key] = []
            continue
        if current_key is None:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            raise ValueError(
                "У файлі привітань знайдено текст до першої секції [ЧОЛОВІКИ] або [ЖІНКИ]."
            )
        sections[current_key].append(line)

    if "male" not in sections or "female" not in sections:
        missing = []
        if "male" not in sections:
            missing.append("[ЧОЛОВІКИ]")
        if "female" not in sections:
            missing.append("[ЖІНКИ]")
        raise ValueError(
            f"У файлі привітань бракує обов'язкової секції: {', '.join(missing)}."
        )

    male_tpl = "\n".join(sections["male"]).strip()
    female_tpl = "\n".join(sections["female"]).strip()

    for label, tpl in (("[ЧОЛОВІКИ]", male_tpl), ("[ЖІНКИ]", female_tpl)):
        if not tpl:
            raise ValueError(f"Текст у секції {label} порожній.")
        if "{name}" not in tpl:
            raise ValueError(f"У тексті секції {label} обов'язково має бути {{name}}.")
        try:
            tpl.format(name="Тесте")
        except (KeyError, ValueError, IndexError) as exc:
            raise ValueError(
                f"Некоректні фігурні дужки або плейсхолдер у секції {label}: {exc}"
            ) from exc

    return male_tpl, female_tpl


def load_greetings(path=GREETINGS_FILE) -> tuple[str, str]:
    """Завантажує та валідує шаблони привітань з файлу greetings.txt."""
    if not os.path.exists(path):
        raise FileNotFoundError(
            f"Не знайдено файл привітань: {path}\n"
            f"Створіть файл greetings.txt поруч із програмою ({os.path.dirname(path)})."
        )
    with open(path, encoding="utf-8-sig") as fh:
        raw_text = fh.read()
    return parse_greetings_text(raw_text)


def save_greetings(
    male_text: str, female_text: str, path: str = GREETINGS_FILE
) -> tuple[str, str]:
    """Валідує чоловічий і жіночий шаблони та атомарно записує їх у greetings.txt."""
    male_clean = (male_text or "").strip()
    female_clean = (female_text or "").strip()
    formatted = f"[ЧОЛОВІКИ]\n{male_clean}\n\n[ЖІНКИ]\n{female_clean}\n"
    male_tpl, female_tpl = parse_greetings_text(formatted)

    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{path}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            fh.write(formatted)
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
    return male_tpl, female_tpl


CHOICE_RE = re.compile(r"^([+-])(\d+)([mfMF])?$")

RESERVED_PATHS = {
    "events",
    "messages",
    "photo",
    "photos",
    "stories",
    "watch",
    "groups",
    "hashtag",
    "friends",
    "birthdays",
    "help",
    "settings",
    "privacy",
    "pages",
    "gaming",
    "marketplace",
    "reel",
    "reels",
    "notifications",
    "search",
    "share",
    "dialog",
    "login",
    "recover",
    "home",
    "me",
    "bookmarks",
    "memories",
    "l.php",
    "flx",
    "ajax",
    "checkpoint",
    "watch",
    "stories",
    "pages",
}

BAD_LINK_TEXT = re.compile(
    r"mutual|спільн|общи|birthday|народжен|рождени|повідом|message|сообщен|написат|see all|інші|others|wrote|story|історі|истори",
    re.I,
)
GATE_RE = re.compile(
    r"продовжити|продолжить|\bcontinue\b|відкрити чат|открыть чат|open chat|почати чат|начать чат",
    re.I,
)
LOCKED_RE = re.compile(
    r"can.?t access this chat yet|не може отримати доступ до цього чату|"
    r"не может получить доступ к этому чату|"
    r"ще не має доступу до цього чату|next logs into Messenger|"
    r"коли .+ зайде в Messenger|когда .+ зайдет в Messenger",
    re.I,
)
RESTRICTED_RE = re.compile(
    r"подтвердить личность|как подтвердить личность|"
    r"підтвердити особу|підтвердьте особу|confirm your identity|"
    r"действия ограничены из-за подозрительной активности|"
    r"дії обмежено через підозрілу активність",
    re.I,
)
PIN_RE = re.compile(r"PIN-код|пін-код|пин-код|Enter your PIN|введіть PIN|введи PIN|введите PIN", re.I)
SEARCH_RE = re.compile(r"пошук|поиск|search|шукати|искать", re.I)
TO_RE = re.compile(r"кому|^to\b|отримувач|recipient", re.I)
SEND_RE = re.compile(
    r"надіслати|відправити|отправить|^send$|press enter to send|enter, щоб надіслати|enter, чтобы отправить",
    re.I,
)
LIKE_RE = re.compile(r"вподобай|подобай|лайк|нравится|\blike\b|thumb", re.I)
SENDING_STATUS_RE = re.compile(r"\b(надсилання|отправка|sending)\b", re.I)
COMPOSER_SELECTORS = [
    'div[aria-label="Повідомлення"][contenteditable="true"]',
    'div[aria-label="Сообщение"][contenteditable="true"]',
    'div[aria-label="Message"][contenteditable="true"]',
    'div[aria-label="Написать сообщение"][contenteditable="true"]',
    'div[aria-label="Надіслати повідомлення"][contenteditable="true"]',
    'div[aria-placeholder="Aa"][contenteditable="true"]',
    'div[contenteditable="true"][role="textbox"]',
]
BAD_COMPOSER_RE = re.compile(
    r"комент|коммент|comment|відповід|ответ|reply|"
    r"що у вас на думці|о чем вы думаете|what.?s on your mind",
    re.I,
)
GOOD_COMPOSER_RE = re.compile(
    r"повідомлен|сообщен|message|написать|напишіть|напишите|\baa\b",
    re.I,
)
HEADER_GENERIC = {
    "messenger",
    "facebook",
    "чати",
    "chats",
    "повідомлення",
    "сообщения",
    "messages",
    "вхідні",
    "входящие",
    "inbox",
    "переписка",
}




@dataclass
class Greeting:
    vocative: str
    gender: str
    confidence: str
    how: str


@dataclass
class Person:
    name: str
    first: str
    profile_url: str
    key: str
    greeting: Greeting | None = None
    fb_gender: str = "male"
    fb_gender_note: str = "не вказана"


@dataclass
class PersonResult:
    name: str
    vocative: str
    gender: str          # "male" | "female"
    gender_note: str     # "з профілю" | "не вказана"
    how: str             # "словник" | "переклад" | "правило" | "запам'ятано"
    confidence: str      # "sure" | "check"
    status: str          # "sent" | "preview" | "failed" | "skipped"
    reason: str = ""
    screenshot_path: str = ""


@dataclass
class BotRunReport:
    ok: bool
    needs_login: bool = False
    login_screenshot: str = ""
    error: str = ""
    total_found: int = 0
    already_sent_count: int = 0
    sent_count: int = 0
    failed_count: int = 0
    skipped_names: list[str] = field(default_factory=list)
    results: list[PersonResult] = field(default_factory=list)
    duration_sec: int = 0


# === CANONICAL UKRAINIAN NAME ENGINE (synced) ===
# lemma: (стать, літературне звертання, None)
LEXICON: dict[str, tuple[str, str, str | None]] = {
    # Чоловічі імена
    "олександр": ("male", "Олександре", "Саша"),
    "олексій": ("male", "Олексію", "Олексій"),
    "андрій": ("male", "Андрію", "Андрій"),
    "дмитро": ("male", "Дмитре", "Діма"),
    "микола": ("male", "Миколо", "Коля"),
    "михайло": ("male", "Михайле", "Міша"),
    "володимир": ("male", "Володимире", "Володя"),
    "сергій": ("male", "Сергію", "Сергій"),
    "іван": ("male", "Іване", None),
    "роман": ("male", "Романе", "Рома"),
    "максим": ("male", "Максиме", "Макс"),
    "євген": ("male", "Євгене", "Женя"),
    "олег": ("male", "Олеже", None),
    "петро": ("male", "Петре", None),
    "василь": ("male", "Василю", None),
    "ігор": ("male", "Ігорю", "Ігор"),
    "тарас": ("male", "Тарасе", None),
    "богдан": ("male", "Богдане", None),
    "назар": ("male", "Назаре", None),
    "артем": ("male", "Артеме", None),
    "денис": ("male", "Денисе", None),
    "віталій": ("male", "Віталію", "Віталій"),
    "юрій": ("male", "Юрію", None),
    "павло": ("male", "Павле", "Паша"),
    "анатолій": ("male", "Анатолію", None),
    "валентин": ("male", "Валентине", None),
    "григорій": ("male", "Григорію", None),
    "костянтин": ("male", "Костянтине", "Костя"),
    "станіслав": ("male", "Станіславе", "Стас"),
    "руслан": ("male", "Руслане", None),
    "вадим": ("male", "Вадиме", None),
    "кирило": ("male", "Кириле", None),
    "остап": ("male", "Остапе", None),
    "лев": ("male", "Леве", None),
    "ілля": ("male", "Ілле", None),
    "микита": ("male", "Микито", None),
    "данило": ("male", "Даниле", None),
    "федір": ("male", "Федоре", None),
    "степан": ("male", "Степане", None),
    "ярослав": ("male", "Ярославе", None),
    "владислав": ("male", "Владиславе", "Влад"),
    "борис": ("male", "Борисе", None),
    "гліб": ("male", "Глібе", None),
    "тимофій": ("male", "Тимофію", None),
    "захар": ("male", "Захаре", None),
    "пилип": ("male", "Пилипе", None),
    "семен": ("male", "Семене", None),
    "марко": ("male", "Марку", None),
    "валерій": ("male", "Валерію", None),
    "віктор": ("male", "Вікторе", None),
    "геннадій": ("male", "Геннадію", None),
    "едуард": ("male", "Едуарде", None),
    "в'ячеслав": ("male", "В'ячеславе", "Слава"),
    "святослав": ("male", "Святославе", None),
    "ростислав": ("male", "Ростиславе", None),
    "мирослав": ("male", "Мирославе", None),
    "борислав": ("male", "Бориславе", None),
    "мстислав": ("male", "Мстиславе", None),
    "леонід": ("male", "Леоніде", None),
    "георгій": ("male", "Георгію", None),
    "єгор": ("male", "Єгоре", None),
    "арсен": ("male", "Арсене", None),
    "арсеній": ("male", "Арсенію", None),
    "матвій": ("male", "Матвію", None),
    "орест": ("male", "Оресте", None),
    "любомир": ("male", "Любомире", None),
    "назарій": ("male", "Назарію", None),
    "давид": ("male", "Давиде", None),
    "тимур": ("male", "Тимуре", None),
    "артур": ("male", "Артуре", None),
    "марк": ("male", "Марку", None),
    "яків": ("male", "Якове", None),
    "юхим": ("male", "Юхиме", None),
    "клим": ("male", "Климе", None),
    "омелян": ("male", "Омеляне", None),
    "родіон": ("male", "Родіоне", None),
    "даниїл": ("male", "Даниїле", None),
    "альберт": ("male", "Альберте", None),
    "роберт": ("male", "Роберте", None),
    "юліан": ("male", "Юліане", None),
    "ян": ("male", "Яне", None),
    "тиміш": ("male", "Тимоше", None),
    "лукаш": ("male", "Лукаше", None),
    "хома": ("male", "Хомо", None),
    "іраклій": ("male", "Іраклію", None),
    "інокентій": ("male", "Інокентію", None),
    "захарій": ("male", "Захарію", None),
    "лука": ("male", "Луко", None),
    "кузьма": ("male", "Кузьмо", None),
    "сава": ("male", "Саво", None),
    "адам": ("male", "Адаме", None),
    "ерік": ("male", "Еріку", None),
    "ноа": ("male", "Ноа", None),
    # Жіночі імена
    "юлія": ("female", "Юліє", "Юля"),
    "олена": ("female", "Олено", "Олена"),
    "альона": ("female", "Альоно", "Альона"),
    "наталія": ("female", "Наталіє", "Наташа"),
    "наталя": ("female", "Наталю", "Наташа"),
    "наталі": ("female", "Наталі", None),
    "марго": ("female", "Марго", None),
    "неллі": ("female", "Неллі", None),
    "валері": ("female", "Валері", None),
    "марі": ("female", "Марі", None),
    "софі": ("female", "Софі", None),
    "вікі": ("female", "Вікі", None),
    "маріанна": ("female", "Маріанно", None),
    "альбіна": ("female", "Альбіно", None),
    "валентина": ("female", "Валентино", None),
    "зоя": ("female", "Зоє", None),
    "антон": ("male", "Антоне", None),
    "тетяна": ("female", "Тетяно", "Таня"),
    "катерина": ("female", "Катерино", "Катя"),
    "анастасія": ("female", "Анастасіє", "Настя"),
    "марія": ("female", "Маріє", "Маша"),
    "надія": ("female", "Надіє", None),
    "ірина": ("female", "Ірино", "Іра"),
    "світлана": ("female", "Світлано", "Свєта"),
    "анна": ("female", "Анно", "Аня"),
    "ганна": ("female", "Ганно", "Аня"),
    "яна": ("female", "Яно", None),
    "ольга": ("female", "Ольго", "Оля"),
    "оксана": ("female", "Оксано", None),
    "дарія": ("female", "Даріє", "Даша"),
    "дар'я": ("female", "Дар'є", "Даша"),
    "софія": ("female", "Софіє", None),
    "вікторія": ("female", "Вікторіє", "Віка"),
    "аліна": ("female", "Аліно", None),
    "поліна": ("female", "Поліно", None),
    "крістіна": ("female", "Крістіно", None),
    "христина": ("female", "Христино", None),
    "аліса": ("female", "Алісо", None),
    "валерія": ("female", "Валеріє", None),
    "євгенія": ("female", "Євгеніє", None),
    "галина": ("female", "Галино", None),
    "людмила": ("female", "Людмило", "Люда"),
    "лариса": ("female", "Ларисо", None),
    "олеся": ("female", "Олесю", None),
    "діана": ("female", "Діано", None),
    "вероніка": ("female", "Вероніко", None),
    "каріна": ("female", "Каріно", None),
    "ангеліна": ("female", "Ангеліно", None),
    "злата": ("female", "Злато", None),
    "соломія": ("female", "Соломіє", None),
    "мілана": ("female", "Мілано", None),
    "таїсія": ("female", "Таїсіє", None),
    "уляна": ("female", "Уляно", None),
    "богдана": ("female", "Богдано", None),
    "влада": ("female", "Владо", None),
    "віра": ("female", "Віро", None),
    "любов": ("female", "Любове", None),
    "ніна": ("female", "Ніно", None),
    "тамара": ("female", "Тамаро", None),
    "жанна": ("female", "Жанно", None),
    "інна": ("female", "Інно", None),
    "ярослава": ("female", "Ярославо", None),
    "маргарита": ("female", "Маргарито", None),
    "олександра": ("female", "Олександро", "Саша"),
    "дарина": ("female", "Дарино", None),
    "антоніна": ("female", "Антоніно", None),
    "зоряна": ("female", "Зоряно", None),
    "лілія": ("female", "Ліліє", None),
    "марина": ("female", "Марино", None),
    "сніжана": ("female", "Сніжано", None),
    "ксенія": ("female", "Ксеніє", None),
    "емілія": ("female", "Еміліє", None),
    "руслана": ("female", "Руслано", None),
    "єлизавета": ("female", "Єлизавето", None),
    "леся": ("female", "Лесю", None),
    "іванна": ("female", "Іванно", None),
    "мар'яна": ("female", "Мар'яно", None),
    "марта": ("female", "Марто", None),
    "ярина": ("female", "Ярино", None),
    "роксолана": ("female", "Роксолано", None),
    "божена": ("female", "Божено", None),
    "стефанія": ("female", "Стефаніє", None),
    "єва": ("female", "Єво", None),
    "алла": ("female", "Алло", None),
    "неля": ("female", "Нелю", None),
    "лідія": ("female", "Лідіє", None),
    "зінаїда": ("female", "Зінаїдо", None),
    "раїса": ("female", "Раїсо", None),
    "клавдія": ("female", "Клавдіє", None),
    "лада": ("female", "Ладо", None),
    "майя": ("female", "Майє", None),
    "мирослава": ("female", "Мирославо", None),
    "владислава": ("female", "Владиславо", None),
    "станіслава": ("female", "Станіславо", None),
    "святослава": ("female", "Святославо", None),
    "юліана": ("female", "Юліано", None),
    "ліана": ("female", "Ліано", None),
    "віолетта": ("female", "Віолетто", None),
    "інеса": ("female", "Інесо", None),
    "нонна": ("female", "Нонно", None),
    "еліна": ("female", "Еліно", None),
    "аміна": ("female", "Аміно", None),
    "каміла": ("female", "Каміло", None),
    "евеліна": ("female", "Евеліно", None),
    "ніколь": ("female", "Ніколь", None),
    "адель": ("female", "Адель", None),
    "мішель": ("female", "Мішель", None),
    "нінель": ("female", "Нінель", None),
    "белла": ("female", "Белло", None),
}

# Короткі / зменшувальні форми, якими люди підписані у Facebook (перевіряються ДО ALIASES).
SHORT_FORMS: dict[str, tuple[str, str]] = {
    # Чоловічі короткі форми
    "слава": ("male", "Слава"),
    "slava": ("male", "Слава"),
    "діма": ("male", "Діма"),
    "дима": ("male", "Діма"),
    "dima": ("male", "Діма"),
    "влад": ("male", "Влад"),
    "vlad": ("male", "Влад"),
    "макс": ("male", "Макс"),
    "max": ("male", "Макс"),
    "рома": ("male", "Рома"),
    "roma": ("male", "Рома"),
    "юра": ("male", "Юро"),
    "yura": ("male", "Юро"),
    "паша": ("male", "Паша"),
    "pasha": ("male", "Паша"),
    "коля": ("male", "Коля"),
    "kolya": ("male", "Коля"),
    "міша": ("male", "Міша"),
    "миша": ("male", "Міша"),
    "misha": ("male", "Міша"),
    "вова": ("male", "Вово"),
    "vova": ("male", "Вово"),
    "володя": ("male", "Володя"),
    "стас": ("male", "Стас"),
    "stas": ("male", "Стас"),
    "костя": ("male", "Костя"),
    "kostya": ("male", "Костя"),
    "толя": ("male", "Толю"),
    "tolya": ("male", "Толю"),
    "гриша": ("male", "Гришо"),
    "grisha": ("male", "Гришо"),
    "гена": ("male", "Гено"),
    "gena": ("male", "Гено"),
    "ваня": ("male", "Ваню"),
    "vanya": ("male", "Ваню"),
    "вася": ("male", "Васю"),
    "vasya": ("male", "Васю"),
    "андрюша": ("male", "Андрюшо"),
    "тіма": ("male", "Тімо"),
    "тима": ("male", "Тімо"),
    "льоша": ("male", "Льошо"),
    "леша": ("male", "Льошо"),
    "лёша": ("male", "Льошо"),
    "lesha": ("male", "Льошо"),
    "серьожа": ("male", "Серьожо"),
    "сережа": ("male", "Серьожо"),
    "серёжа": ("male", "Серьожо"),
    "serezha": ("male", "Серьожо"),
    "віталік": ("male", "Віталіку"),
    "vitalik": ("male", "Віталіку"),
    "костік": ("male", "Костіку"),
    "kostik": ("male", "Костіку"),
    "сашко": ("male", "Сашку"),
    "sashko": ("male", "Сашку"),
    "юрко": ("male", "Юрку"),
    "yurko": ("male", "Юрку"),
    "іванко": ("male", "Іванку"),
    # Жіночі короткі форми
    "катя": ("female", "Катя"),
    "katya": ("female", "Катя"),
    "katia": ("female", "Катя"),
    "таня": ("female", "Таня"),
    "tanya": ("female", "Таня"),
    "tania": ("female", "Таня"),
    "оля": ("female", "Оля"),
    "olya": ("female", "Оля"),
    "olia": ("female", "Оля"),
    "юля": ("female", "Юля"),
    "yulya": ("female", "Юля"),
    "іра": ("female", "Іра"),
    "ира": ("female", "Іра"),
    "ira": ("female", "Іра"),
    "віка": ("female", "Віка"),
    "вика": ("female", "Віка"),
    "vika": ("female", "Віка"),
    "ліза": ("female", "Лізо"),
    "лиза": ("female", "Лізо"),
    "liza": ("female", "Лізо"),
    "настя": ("female", "Настя"),
    "nastya": ("female", "Настя"),
    "nastia": ("female", "Настя"),
    "маша": ("female", "Маша"),
    "masha": ("female", "Маша"),
    "даша": ("female", "Даша"),
    "dasha": ("female", "Даша"),
    "аня": ("female", "Аня"),
    "anya": ("female", "Аня"),
    "ania": ("female", "Аня"),
    "галя": ("female", "Галю"),
    "galya": ("female", "Галю"),
    "надя": ("female", "Надю"),
    "nadya": ("female", "Надю"),
    "люда": ("female", "Люда"),
    "lyuda": ("female", "Люда"),
    "luda": ("female", "Люда"),
    "наташа": ("female", "Наташа"),
    "natasha": ("female", "Наташа"),
    "наталка": ("female", "Наталко"),
    "natalka": ("female", "Наталко"),
    "лєна": ("female", "Олена"),
    "лена": ("female", "Олена"),
    "lena": ("female", "Олена"),
    "свєта": ("female", "Свєта"),
    "света": ("female", "Свєта"),
    "sveta": ("female", "Свєта"),
    "лера": ("female", "Леро"),
    "лєра": ("female", "Леро"),
    "lera": ("female", "Леро"),
    "зіна": ("female", "Зіно"),
    "зина": ("female", "Зіно"),
    "zina": ("female", "Зіно"),
    "рая": ("female", "Раю"),
    "raya": ("female", "Раю"),
    "тоня": ("female", "Тоню"),
    "tonya": ("female", "Тоню"),
    "соня": ("female", "Соню"),
    "sonya": ("female", "Соню"),
    "тася": ("female", "Тасю"),
    "ася": ("female", "Асю"),
    "леся": ("female", "Лесю"),
    "lesya": ("female", "Лесю"),
    "lesia": ("female", "Лесю"),
    "неля": ("female", "Нелю"),
    "nelia": ("female", "Нелю"),
    "nelya": ("female", "Нелю"),
    # Двостатеві короткі форми (позначаються confidence="check", стать береться з профілю)
    "саша": ("female", "Саша"),
    "sasha": ("female", "Саша"),
    "katy": ("female", "Катя"),
    "kathy": ("female", "Катя"),
    "tany": ("female", "Таня"),
    "viky": ("female", "Віка"),
    "vicky": ("female", "Віка"),
    "yuly": ("female", "Юля"),
    "anny": ("female", "Аня"),
    "nelly": ("female", "Неллі"),
    "люба": ("female", "Любо"),
    "luba": ("female", "Любо"),
    "lyuba": ("female", "Любо"),
    "tonia": ("female", "Тоню"),
    "sonia": ("female", "Соню"),
    "ксюша": ("female", "Ксюшо"),
    "ksyusha": ("female", "Ксюшо"),
    "ріта": ("female", "Ріто"),
    "rita": ("female", "Ріто"),
    "ніка": ("female", "Ніко"),
    "nika": ("female", "Ніко"),
    "полі": ("female", "Полі"),
    "polly": ("female", "Полі"),
    "juli": ("female", "Джулі"),
    "lilya": ("female", "Лілю"),
    "lili": ("female", "Лілі"),
    "serg": ("male", "Сергій"),
    "женя": ("female", "Женя"),
    "zhenya": ("female", "Женя"),
    "валя": ("female", "Валю"),
    "valya": ("female", "Валю"),
    "шура": ("female", "Шуро"),
    "alex": ("male", "Саша"),
}

# Латиниця та російське/варіантне написання повних імен.
ALIAS_GROUPS: dict[str, list[str]] = {
    "олександр": ["oleksandr", "oleksander", "alexander", "alexandr", "александр", "olexander"],
    "сергій": ["sergey", "serhii", "serhiy", "sergiy", "sergei", "сергей"],
    "олексій": ["alexey", "alexei", "aleksey", "aleksei", "oleksii", "oleksiy", "алексей", "olexiy"],
    "андрій": ["andrey", "andrei", "andrii", "andriy", "андрей"],
    "дмитро": ["dmitry", "dmitri", "dmytro", "dmitriy", "дмитрий"],
    "микола": ["nikolay", "nikolai", "mykola", "миколай", "николай", "nickolay"],
    "михайло": ["mykhailo", "mikhail", "michael", "михаил"],
    "володимир": ["volodymyr", "vladimir", "volodimir", "владимир"],
    "іван": ["ivan"],
    "роман": ["roman"],
    "максим": ["maxim", "maksym", "maksim"],
    "євген": ["yevhen", "yevhenii", "yevheniy", "evgen", "evgeny", "evgeniy", "eugene", "евгений"],
    "євгенія": ["yevheniia", "yevheniya", "evgenia", "evgeniia", "evgeniya", "евгения"],
    "олег": ["oleg", "oleh"],
    "петро": ["petro", "petr", "пётр", "петр"],
    "василь": ["vasyl", "vasiliy", "vasily", "василий"],
    "ігор": ["igor", "ihor", "игорь"],
    "тарас": ["taras"],
    "богдан": ["bohdan", "bogdan"],
    "назар": ["nazar"],
    "артем": ["artem", "artyom", "артём"],
    "денис": ["denys", "denis"],
    "віталій": ["vitalii", "vitaliy", "vitaly", "виталий"],
    "юрій": ["yuriy", "yuri", "yurii", "юрий", "yury"],
    "павло": ["pavlo", "pavel"],
    "анатолій": ["anatoliy", "anatolii", "анатолий", "anatoly"],
    "валентин": ["valentyn", "valentin"],
    "григорій": ["hryhorii", "hryhoriy", "grigory", "grigoriy", "григорий"],
    "костянтин": ["kostiantyn", "konstantin", "константин", "constantin"],
    "станіслав": ["stanislav"],
    "руслан": ["ruslan"],
    "вадим": ["vadym", "vadim"],
    "кирило": ["kyrylo", "kirill", "кирилл", "kyryl"],
    "остап": ["ostap"],
    "лев": ["lev"],
    "ілля": ["ilya", "illia", "илья"],
    "микита": ["mykyta", "nikita", "никита"],
    "данило": ["danylo", "danilo", "данила"],
    "федір": ["fedor", "fedir", "фёдор", "федор"],
    "степан": ["stepan"],
    "ярослав": ["yaroslav"],
    "владислав": ["vladyslav", "vladislav"],
    "борис": ["borys", "boris"],
    "гліб": ["hlib", "gleb"],
    "тимофій": ["tymofii", "tymofiy", "timofey", "тимофей"],
    "захар": ["zakhar"],
    "пилип": ["pylyp", "filipp", "филипп"],
    "семен": ["semen", "semyon", "семён"],
    "марко": ["marko"],
    "валерій": ["valerii", "valeriy", "valery", "валерий"],
    "віктор": ["viktor", "victor", "виктор"],
    "геннадій": ["hennadii", "hennadiy", "gennady", "gennadiy", "геннадий"],
    "едуард": ["eduard", "эдуард"],
    "в'ячеслав": ["vyacheslav", "viacheslav", "вячеслав"],
    "святослав": ["svyatoslav", "sviatoslav"],
    "ростислав": ["rostyslav", "rostislav"],
    "мирослав": ["myroslav", "miroslav"],
    "борислав": ["boryslav", "borislav"],
    "мстислав": ["mstyslav", "mstislav"],
    "леонід": ["leonid", "леонид"],
    "георгій": ["georgiy", "georgii", "georgy", "heorhii", "heorhiy", "георгий"],
    "єгор": ["yegor", "yehor", "egor", "егор"],
    "арсен": ["arsen"],
    "арсеній": ["arsenii", "arseniy", "arseny", "арсений"],
    "матвій": ["matvii", "matviy", "matvey", "матвей"],
    "орест": ["orest"],
    "любомир": ["liubomyr", "lyubomyr", "lubomyr"],
    "назарій": ["nazarii", "nazariy", "назарий"],
    "давид": ["davyd"],
    "тимур": ["timur", "tymur"],
    "артур": ["artur", "arthur"],
    "марк": ["mark"],
    "яків": ["yakiv", "yakov", "яков"],
    "юхим": ["yukhym", "efim", "ефим"],
    "клим": ["klym", "klim"],
    "омелян": ["omelian", "omelyan", "емельян"],
    "родіон": ["rodion"],
    "даниїл": ["danyil", "daniil", "даниил"],
    "альберт": ["albert"],
    "юліан": ["yulian", "julian"],
    "ян": ["yan"],
    "тиміш": ["tymish"],
    "лукаш": ["lukash"],
    "хома": ["khoma", "foma", "фома"],
    "іраклій": ["iraklii", "irakliy", "ираклий"],
    "інокентій": ["inokentii", "innokentiy", "иннокентий"],
    "захарій": ["zakharii", "zakhariy", "захарий"],
    "лука": ["luka"],
    "кузьма": ["kuzma"],
    "сава": ["sava", "savva", "савва"],
    "адам": ["adam"],
    "ерік": ["erik", "eric"],
    "ноа": ["noah"],
    "юлія": ["yulia", "yuliia", "yuliya", "julia", "юлия", "yuli"],
    "олена": ["elena", "olena", "yelena", "елена", "алёна", "алена", "helen"],
    "альона": ["alyona", "alona"],
    "наталія": ["natalia", "nataliya", "nataliia", "natalya", "наталья", "наталия"],
    "тетяна": ["tatyana", "tetiana", "tetyana", "татьяна", "tatiana"],
    "катерина": ["kateryna", "katerina", "ekaterina", "catherine", "екатерина"],
    "анастасія": ["anastasia", "anastasiia", "anastasiya", "анастасия"],
    "марія": ["maria", "mariia", "mariya", "мария", "marya"],
    "надія": ["nadia", "nadiya", "nadiia", "надежда"],
    "ірина": ["iryna", "irina", "ирина"],
    "світлана": ["svitlana", "svetlana", "светлана"],
    "анна": ["anna"],
    "ганна": ["hanna"],
    "яна": ["yana"],
    "ольга": ["olha", "olga"],
    "оксана": ["oksana"],
    "дарія": ["daria", "dariia", "dariya"],
    "дар'я": ["darya", "дарья"],
    "софія": ["sofia", "sofiia", "sofiya", "sophia", "софия"],
    "вікторія": ["victoria", "viktoriia", "viktoria", "viktoriya", "виктория"],
    "аліна": ["alina"],
    "поліна": ["polina"],
    "крістіна": ["christina", "kristina", "кристина"],
    "христина": ["khrystyna", "chrystyna", "krystina"],
    "аліса": ["alisa", "alice", "алиса"],
    "валерія": ["valeria", "valeriya", "валерия"],
    "галина": ["halyna", "galina"],
    "людмила": ["liudmyla", "lyudmila", "ludmila", "liudmila"],
    "лариса": ["larysa", "larisa"],
    "олеся": ["olesia", "olesya"],
    "діана": ["diana"],
    "вероніка": ["veronika"],
    "каріна": ["karina", "karyna"],
    "ангеліна": ["angelina"],
    "злата": ["zlata"],
    "соломія": ["solomiia", "solomiya"],
    "мілана": ["milana"],
    "таїсія": ["taisiia", "taisiya", "taisia", "таисия"],
    "уляна": ["uliana", "ulyana"],
    "богдана": ["bohdana"],
    "влада": ["vlada"],
    "віра": ["vira"],
    "любов": ["liubov", "lyubov", "lubov"],
    "ніна": ["nina"],
    "тамара": ["tamara"],
    "жанна": ["zhanna", "janna"],
    "інна": ["inna"],
    "ярослава": ["yaroslava"],
    "маргарита": ["margarita"],
    "олександра": ["oleksandra", "alexandra", "александра"],
    "дарина": ["darina", "daryna"],
    "антоніна": ["antonina"],
    "зоряна": ["zoriana"],
    "лілія": ["liliia", "liliya", "lilia", "лилия"],
    "марина": ["maryna", "marina"],
    "сніжана": ["snizhana", "snezhana", "снежана"],
    "ксенія": ["kseniia", "ksenia", "ксения"],
    "емілія": ["emiliia", "emilia"],
    "руслана": ["ruslana"],
    "єлизавета": ["yelyzaveta", "elizaveta", "елизавета"],
    "іванна": ["ivanna"],
    "мар'яна": ["maryana", "mariana"],
    "марта": ["marta", "martha"],
    "ярина": ["yaryna"],
    "роксолана": ["roksolana"],
    "божена": ["bozhena"],
    "стефанія": ["stefaniia", "stefaniya", "stefania"],
    "єва": ["eva", "yeva"],
    "алла": ["alla"],
    "лідія": ["lidiia", "lidia", "lidiya", "лидия"],
    "зінаїда": ["zinaida"],
    "раїса": ["raisa"],
    "клавдія": ["klavdiia", "klavdiya"],
    "лада": ["lada"],
    "майя": ["maia", "maya", "майа", "maiia"],
    "наталя": ["nataly"],
    "наталі": ["natali", "natalie"],
    "марго": ["margo", "margaux"],
    "неллі": ["nelli"],
    "валері": ["valeri", "valerie"],
    "марі": ["mari", "marie"],
    "софі": ["sophie"],
    "вікі": ["viki"],
    "маріанна": ["marianna"],
    "альбіна": ["albina"],
    "валентина": ["valentyna"],
    "зоя": ["zoya"],
    "антон": ["anton"],
    "мирослава": ["myroslava", "miroslava"],
    "владислава": ["vladyslava", "vladislava"],
    "станіслава": ["stanislava"],
    "святослава": ["sviatoslava", "svyatoslava"],
    "юліана": ["yuliana", "juliana"],
    "ліана": ["liana"],
    "віолетта": ["violetta", "violeta"],
    "інеса": ["inesa", "inessa"],
    "нонна": ["nonna"],
    "еліна": ["elina"],
    "аміна": ["amina"],
    "каміла": ["kamila", "camila"],
    "евеліна": ["evelina"],
    "адель": ["adele", "adelle"],
    "нінель": ["ninel"],
    "белла": ["bella"],
}

# Двостатеві імена, за якими стать не визначається без профілю.
UNSURE_FIRST: set[str] = {
    "женя",
    "саша",
    "валя",
    "шура",
    "alex",
    "sasha",
    "zhenya",
    "valya",
}

MASCULINE_A_YA: set[str] = {
    "микола",
    "кузьма",
    "лука",
    "сава",
    "фома",
    "хома",
    "микита",
    "никита",
    "данила",
    "ілля",
    "илья",
    "слава",
    "вася",
    "андрюша",
    "ноа",
}

FEMALE_INDECLINABLE_CYR: set[str] = {
    "мері",
    "емілі",
    "кейт",
    "рейчел",
    "ніколь",
    "мішель",
    "адель",
    "нінель",
    "грейс",
    "карен",
    "сьюзан",
    "елізабет",
    "дженніфер",
    "джейн",
    "ненсі",
    "клої",
    "люсі",
    "лілі",
    "ешлі",
    "джулі",
    "стефані",
    "кейті",
    "наталі",
    "марго",
    "неллі",
    "валері",
    "марі",
    "софі",
    "вікі",
    "полі",
    "юлі",
}

MALE_INDECLINABLE_O: set[str] = {
    "джо",
    "лео",
    "бруно",
    "матео",
    "ніко",
    "уго",
    "отто",
    "паоло",
}

CYR_RE = re.compile(r"^[А-Яа-яІіЇїЄєҐґ'’ʼ\-]+$")
LAT_RE = re.compile(r"[A-Za-z]")

MULTI: list[tuple[str, str]] = [
    ("shch", "щ"),
    ("zgh", "зг"),
    ("iia", "ія"),
    ("zh", "ж"),
    ("kh", "х"),
    ("ts", "ц"),
    ("ch", "ч"),
    ("sh", "ш"),
    ("yu", "ю"),
    ("ya", "я"),
    ("ye", "є"),
    ("yi", "ї"),
    ("iu", "ю"),
    ("ia", "я"),
    ("ie", "є"),
]
SINGLES: dict[str, str] = {
    "a": "а",
    "b": "б",
    "v": "в",
    "h": "г",
    "g": "г",
    "d": "д",
    "e": "е",
    "z": "з",
    "y": "и",
    "i": "і",
    "k": "к",
    "l": "л",
    "m": "м",
    "n": "н",
    "o": "о",
    "p": "п",
    "r": "р",
    "s": "с",
    "t": "т",
    "u": "у",
    "f": "ф",
    "'": "",
    "’": "",
    "ʼ": "",
}


def _aliases() -> dict[str, str]:
    out: dict[str, str] = {}
    for lemma, names in ALIAS_GROUPS.items():
        out[lemma] = lemma
        for name in names:
            out[name.lower()] = lemma
    for lemma in LEXICON:
        out.setdefault(lemma, lemma)
    return out


ALIASES: dict[str, str] = _aliases()


def cap_name(name: str) -> str:
    parts = []
    for chunk in name.split("-"):
        if not chunk:
            parts.append(chunk)
            continue
        parts.append(chunk[0].upper() + chunk[1:])
    return "-".join(parts)


def is_cyrillic_name(name: str) -> bool:
    return bool(name) and bool(CYR_RE.fullmatch(name)) and not LAT_RE.search(name)


def spoken_form(entry: tuple[str, str, str | None]) -> str:
    _gender, formal, friendly = entry
    return friendly or formal


def guess_gender(name: str) -> str:
    key = name.lower().replace("’", "'").replace("ʼ", "'")
    if key in FEMALE_INDECLINABLE_CYR:
        return "female"
    if key in MASCULINE_A_YA:
        return "male"
    if key.endswith(("а", "я")):
        return "female"
    return "male"


def vocative_by_rules(name: str, gender: str) -> str:
    if not name:
        return name
    key = name.lower().replace("’", "'").replace("ʼ", "'")
    if (
        key in FEMALE_INDECLINABLE_CYR
        or key in MALE_INDECLINABLE_O
        or key == "ноа"
        or key.endswith(("і", "ї", "у", "ю", "е", "є"))
    ):
        return name
    if gender == "female":
        if key == "любов":
            return "Любове"
        if key.endswith("ія"):
            return name[:-2] + "іє"
        if (
            key.endswith("я")
            and 2 <= len(name) <= 6
            and name[-2].lower() not in "аеєиіїоуюя'’ʼ"
        ):
            return name[:-1] + "ю"
        if key.endswith("я") and len(name) >= 2 and name[-2].lower() in "аеєиіїоуюя'’ʼ":
            return name[:-1] + "є"
        if key.endswith("я"):
            return name[:-1] + "е"
        if key.endswith("а"):
            return name[:-1] + "о"
        return name
    if key.endswith("й"):
        return name[:-1] + "ю"
    if key.endswith("ь"):
        return name[:-1] + "ю"
    if key.endswith("я"):
        return name[:-1] + "е"
    if key.endswith("а"):
        return name[:-1] + "о"
    if key.endswith("о"):
        if len(name) >= 2 and name[-2].lower() in "гкх":
            return name[:-1] + "у"
        return name[:-1] + "е"
    if key.endswith("ів") and len(name) >= 4 and key not in {"стів"}:
        return name[:-2] + "ове"
    if key.endswith("іш") and len(name) >= 4 and key not in {"кріш"}:
        return name[:-2] + "оше"
    if name[-1].lower() in "гкх":
        return name + "у"
    return name + "е"


def grammar_greeting(
    name: str, how: str, gender: str | None = None, confidence: str = "check"
) -> Greeting | None:
    pretty = cap_name(name)
    gender = gender or guess_gender(pretty)
    vocative = vocative_by_rules(pretty, gender)
    if not is_cyrillic_name(vocative):
        return None
    if pretty.lower().replace("’", "'").replace("ʼ", "'") in UNSURE_FIRST:
        confidence = "check"
    return Greeting(vocative, gender, confidence, how)


# Англійські імена, які ліпше перекласти готовим українським відповідником.
EN_NAMES: dict[str, str] = {
    "john": "Джон",
    "johnny": "Джонні",
    "jane": "Джейн",
    "james": "Джеймс",
    "george": "Джордж",
    "william": "Вільям",
    "charles": "Чарльз",
    "thomas": "Томас",
    "richard": "Річард",
    "joseph": "Джозеф",
    "joe": "Джо",
    "christopher": "Крістофер",
    "chris": "Кріс",
    "david": "Девід",
    "robert": "Роберт",
    "bob": "Боб",
    "paul": "Пол",
    "mark": "Марк",
    "patrick": "Патрік",
    "jack": "Джек",
    "jacob": "Джейкоб",
    "jason": "Джейсон",
    "jeffrey": "Джеффрі",
    "jeff": "Джеф",
    "ryan": "Раян",
    "kevin": "Кевін",
    "brian": "Браян",
    "edward": "Едвард",
    "henry": "Генрі",
    "harry": "Гаррі",
    "peter": "Пітер",
    "andrew": "Ендрю",
    "jonathan": "Джонатан",
    "nathan": "Нейтан",
    "nicholas": "Ніколас",
    "nick": "Нік",
    "benjamin": "Бенджамін",
    "ben": "Бен",
    "samuel": "Семюел",
    "sam": "Сем",
    "eric": "Ерік",
    "aaron": "Аарон",
    "adam": "Адам",
    "noah": "Ноа",
    "ethan": "Ітан",
    "tyler": "Тайлер",
    "jordan": "Джордан",
    "sean": "Шон",
    "shawn": "Шон",
    "luke": "Люк",
    "liam": "Ліам",
    "oliver": "Олівер",
    "oscar": "Оскар",
    "philip": "Філіп",
    "phillip": "Філіп",
    "frank": "Френк",
    "walter": "Волтер",
    "hugh": "Г'ю",
    "lee": "Лі",
    "kate": "Кейт",
    "katie": "Кейті",
    "sarah": "Сара",
    "sara": "Сара",
    "mary": "Мері",
    "emily": "Емілі",
    "emma": "Емма",
    "elizabeth": "Елізабет",
    "lisa": "Ліза",
    "laura": "Лора",
    "linda": "Лінда",
    "susan": "Сьюзан",
    "karen": "Карен",
    "nancy": "Ненсі",
    "ashley": "Ешлі",
    "amanda": "Аманда",
    "melissa": "Мелісса",
    "stephanie": "Стефані",
    "rebecca": "Ребекка",
    "rachel": "Рейчел",
    "nicole": "Ніколь",
    "samantha": "Саманта",
    "michelle": "Мішель",
    "jennifer": "Дженніфер",
    "jessica": "Джессіка",
    "angela": "Анджела",
    "grace": "Грейс",
    "hannah": "Ганна",
    "chloe": "Клої",
    "ann": "Анна",
    "anne": "Анна",
    "christine": "Крістіна",
    "julie": "Джулі",
    "lucy": "Люсі",
    "lily": "Лілі",
    "alice": "Аліса",
}

FEMALE_LATIN: set[str] = {
    "kate",
    "katie",
    "jane",
    "mary",
    "emily",
    "emma",
    "sarah",
    "sara",
    "lucy",
    "lily",
    "grace",
    "hannah",
    "chloe",
    "nicole",
    "rachel",
    "christine",
    "jennifer",
    "jessica",
    "elizabeth",
    "lisa",
    "laura",
    "linda",
    "susan",
    "karen",
    "nancy",
    "ashley",
    "amanda",
    "melissa",
    "stephanie",
    "rebecca",
    "samantha",
    "michelle",
    "angela",
    "alice",
    "ann",
    "anne",
    "julie",
}

EN_MULTI: list[tuple[str, str]] = [
    ("shch", "щ"),
    ("tch", "ч"),
    ("sch", "ш"),
    ("chr", "кр"),
    ("ch", "ч"),
    ("sh", "ш"),
    ("zh", "ж"),
    ("kh", "х"),
    ("th", "т"),
    ("ph", "ф"),
    ("wh", "в"),
    ("ck", "к"),
    ("qu", "кв"),
    ("gh", "г"),
    ("oo", "у"),
    ("ee", "і"),
    ("ea", "і"),
    ("ay", "ей"),
    ("ai", "ей"),
    ("ey", "і"),
    ("oy", "ой"),
    ("oi", "ой"),
    ("au", "о"),
    ("aw", "о"),
    ("ou", "ау"),
    ("ow", "ау"),
    ("oh", "о"),
    ("ah", "а"),
    ("yo", "йо"),
    ("ya", "я"),
    ("ye", "є"),
    ("yi", "ї"),
    ("yu", "ю"),
]
EN_SINGLE: dict[str, str] = {
    "a": "а",
    "b": "б",
    "d": "д",
    "e": "е",
    "f": "ф",
    "h": "г",
    "i": "і",
    "k": "к",
    "l": "л",
    "m": "м",
    "n": "н",
    "o": "о",
    "p": "п",
    "q": "к",
    "r": "р",
    "s": "с",
    "t": "т",
    "u": "у",
    "v": "в",
    "w": "в",
    "x": "кс",
    "y": "і",
    "z": "з",
}


def latin_gender(name: str) -> str:
    key = name.lower()
    if key in FEMALE_LATIN or key.endswith(("a", "ia", "ie")):
        return "female"
    return "male"


def translate_latin(name: str) -> str | None:
    key = name.lower().replace("’", "'").replace("ʼ", "'").replace("'", "")
    if key in EN_NAMES:
        return EN_NAMES[key]
    raw = key
    if len(raw) > 2 and raw.endswith("h") and raw[-2] in "aeiou":
        raw = raw[:-1]
    out = []
    i = 0
    while i < len(raw):
        matched = False
        for lat, cyr in EN_MULTI:
            if raw.startswith(lat, i):
                out.append(cyr)
                i += len(lat)
                matched = True
                break
        if matched:
            continue
        ch = raw[i]
        nxt = raw[i + 1] if i + 1 < len(raw) else ""
        if ch == "j":
            out.append("дж" if nxt in "aeiouy" or nxt == "" else "й")
            i += 1
            continue
        if ch == "c":
            out.append("с" if nxt in "eiy" else "к")
            i += 1
            continue
        if ch == "g":
            out.append("дж" if nxt in "eiy" else "г")
            i += 1
            continue
        if ch in EN_SINGLE:
            out.append(EN_SINGLE[ch])
            i += 1
            continue
        if ch == "-":
            out.append("-")
            i += 1
            continue
        i += 1
    result = "".join(out)
    if not is_cyrillic_name(result):
        return None
    return cap_name(result)


def greeting_from_ukrainian(
    name: str, how: str, gender: str | None = None, confidence: str = "sure"
) -> Greeting | None:
    key = name.lower().replace("’", "'").replace("ʼ", "'")
    if key in SHORT_FORMS:
        short_gender, short_voc = SHORT_FORMS[key]
        if is_cyrillic_name(short_voc):
            conf = "check" if key in UNSURE_FIRST else "sure"
            return Greeting(short_voc, short_gender, conf, "словник")
    lemma = ALIASES.get(key)
    if lemma is None and key in LEXICON:
        lemma = key
    if lemma in LEXICON:
        lex_gender, formal, friendly = LEXICON[lemma]
        said = friendly or formal
        if is_cyrillic_name(said):
            conf = "check" if key in UNSURE_FIRST else "sure"
            return Greeting(said, lex_gender, conf, "словник")
    return grammar_greeting(name, how, gender=gender, confidence=confidence)


def latin_to_cyr(name: str) -> str | None:
    raw = name.lower().replace("’", "'").replace("ʼ", "'").replace("'", "")
    if (
        len(raw) >= 5
        and raw.endswith("ia")
        and not raw.endswith("iia")
        and not raw.endswith(("sia", "lia", "nya", "sya", "lya", "tya", "dya"))
    ):
        raw = raw[:-2] + "iia"
    out = []
    i = 0
    while i < len(raw):
        if raw.startswith("ii", i) and i + 2 == len(raw):
            out.append("ій")
            i += 2
            continue
        if i == len(raw) - 1 and raw[i] == "y":
            out.append("й")
            i += 1
            continue
        matched = False
        for lat, cyr in MULTI:
            if raw.startswith(lat, i):
                out.append(cyr)
                i += len(lat)
                matched = True
                break
        if matched:
            continue
        ch = raw[i]
        if ch in SINGLES:
            out.append(SINGLES[ch])
            i += 1
            continue
        if ch == "-":
            out.append(ch)
            i += 1
            continue
        return None
    result = "".join(out)
    if not is_cyrillic_name(result):
        return None
    return cap_name(result)


def resolve_first(first: str, overrides: dict[str, dict[str, str]] | None = None) -> Greeting | None:
    raw = first.strip(".,!?:;«»\"'").replace("’", "'").replace("ʼ", "'")
    key = raw.lower()
    learned = overrides if overrides is not None else {}
    if key in learned:
        item = learned[key]
        return Greeting(item["vocative"], item["gender"], "sure", "запам'ятано")

    if key in SHORT_FORMS:
        short_gender, short_voc = SHORT_FORMS[key]
        if is_cyrillic_name(short_voc):
            conf = "check" if key in UNSURE_FIRST else "sure"
            return Greeting(short_voc, short_gender, conf, "словник")

    lemma = ALIASES.get(key)
    cyr_guess = None
    if lemma is None and is_cyrillic_name(key):
        lemma = key if key in LEXICON else None
        if lemma is None:
            greeting = grammar_greeting(key, "правило")
            if greeting and key in UNSURE_FIRST:
                greeting.confidence = "check"
            return greeting
    if lemma is None and LAT_RE.search(key):
        english = key in EN_NAMES or bool(re.search(r"[jwxqc]|ck|th|ph", key))
        if not english:
            cyr_guess = latin_to_cyr(raw)
            if cyr_guess:
                lk = cyr_guess.lower()
                if lk in SHORT_FORMS:
                    short_gender, short_voc = SHORT_FORMS[lk]
                    if is_cyrillic_name(short_voc):
                        conf = "check" if (key in UNSURE_FIRST or lk in UNSURE_FIRST) else "sure"
                        return Greeting(short_voc, short_gender, conf, "словник")
                lemma = ALIASES.get(lk)
                if lemma is None and lk in LEXICON:
                    lemma = lk
                if lemma is None:
                    inferred_gender = (
                        "female" if lk in FEMALE_INDECLINABLE_CYR else latin_gender(key)
                    )
                    return greeting_from_ukrainian(
                        cyr_guess, "переклад", gender=inferred_gender, confidence="sure"
                    )
        if lemma is None:
            translated = translate_latin(raw)
            if translated:
                inferred_gender = (
                    "female"
                    if translated.lower() in FEMALE_INDECLINABLE_CYR
                    else latin_gender(key)
                )
                return greeting_from_ukrainian(
                    translated, "переклад", gender=inferred_gender, confidence="sure"
                )
    if lemma in LEXICON:
        gender, formal, friendly = LEXICON[lemma]
        said = friendly or formal
        if not is_cyrillic_name(said):
            return None
        confidence = "check" if key in UNSURE_FIRST else "sure"
        return Greeting(said, gender, confidence, "словник")
    return None
# === END CANONICAL UKRAINIAN NAME ENGINE ===


def load_overrides():
    if not os.path.exists(OVERRIDES_FILE):
        return {}
    try:
        with open(OVERRIDES_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return {}
    clean = {}
    for key, item in data.items():
        vocative = item.get("vocative", "")
        gender = item.get("gender", "")
        if gender in ("male", "female") and is_cyrillic_name(vocative):
            clean[key.lower()] = {"vocative": vocative, "gender": gender}
    return clean


def save_override(first, vocative, gender):
    data = {}
    if os.path.exists(OVERRIDES_FILE):
        try:
            with open(OVERRIDES_FILE, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            data = {}
    data[first.lower()] = {"vocative": vocative, "gender": gender}
    with open(OVERRIDES_FILE, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)



def render(greeting, gender=None, templates=None):
    if not is_cyrillic_name(greeting.vocative):
        raise RuntimeError(f"звертання не кирилицею: {greeting.vocative}")
    chosen = greeting.gender if gender is None else gender
    male_tpl, female_tpl = templates if templates is not None else (
        DEFAULT_MESSAGE_MALE,
        DEFAULT_MESSAGE_FEMALE,
    )
    template = female_tpl if chosen == "female" else male_tpl
    return template.format(name=greeting.vocative)


def classify_gender_value(value):
    if re.search(r"жін|female|женщин|женск", value, re.I):
        return "female"
    if re.search(r"чолов|мужчин|мужск|(?<![a-z])male\b", value, re.I):
        return "male"
    return None


def parse_gender_from_about(text):
    """Стать лише з рядка поля профілю. Інший текст сторінки не враховується."""
    lines = [re.sub(r"\s+", " ", line).strip() for line in (text or "").splitlines()]
    lines = [line for line in lines if line]
    label = re.compile(r"^(стать|gender|пол)\b[:\s·\-–]*(.*)$", re.I)
    for i, line in enumerate(lines):
        if len(line) > 80:
            continue
        match = label.match(line)
        if not match:
            continue
        inline = classify_gender_value(match.group(2) or "")
        if inline:
            return inline
        if i + 1 < len(lines):
            nxt = classify_gender_value(lines[i + 1])
            if nxt:
                return nxt
    return None


def profile_url_matches(url, person):
    """profile.php?id=...&sk=about Facebook відчиняє на залогіненому користувачі."""
    hay = (url or "").lower()
    if person.key.startswith("id:"):
        return person.key[3:] in hay
    if person.key.startswith("user:"):
        return person.key.split(":", 1)[1].lower() in hay
    return False


def about_url(person):
    if person.key.startswith("id:"):
        return f"https://www.facebook.com/profile.php?id={person.key[3:]}"
    username = person.profile_url.rstrip("/").split("/")[-1]
    return f"https://www.facebook.com/{username}/about_contact_and_basic_info"


def canonical_profile_url(person):
    if person.key.startswith("id:"):
        return f"https://www.facebook.com/profile.php?id={person.key[3:]}"
    return f"https://www.facebook.com/{person.key.split(':', 1)[1]}"


def fallback_gender(person):
    """Якщо стать у профілі прихована — беремо зі словника/імені, а для двостатевих — чоловічу."""
    first_clean = (person.first or "").strip(".,!?:;«»\"'").replace("’", "'").lower()
    if person.greeting is not None and first_clean not in UNSURE_FIRST:
        return person.greeting.gender, f"за ім'ям ({person.greeting.how})"
    return "male", "не вказана"


def apply_gender_from_page(page, person):
    """Читає стать з профілю; якщо прихована — бере зі словника/імені."""
    text = ""
    try:
        mains = page.locator('[role="main"]')
        count = mains.count()
        if count > 0:
            text = mains.nth(count - 1).inner_text(timeout=3000)
    except Exception:
        text = ""
    found = parse_gender_from_about(text)
    if found in ("female", "male"):
        person.fb_gender, person.fb_gender_note = found, "з профілю"
    else:
        person.fb_gender, person.fb_gender_note = fallback_gender(person)


BIRTHDAYS_URL = "https://www.facebook.com/events/birthdays/"
PAGE_UNAVAILABLE_RE = re.compile(
    r"ця сторінка недоступна|эта страница недоступна|this page isn.?t available|content isn.?t available",
    re.I,
)
BIRTHDAYS_LINK_RE = re.compile(
    r"дні народження|дни рождения|birthdays",
    re.I,
)
LOGIN_URL_RE = re.compile(
    r"login|checkpoint|two_step_verification|two_factor|auth_platform|recover",
    re.I,
)


def needs_login(page):
    if LOGIN_URL_RE.search(page.url or ""):
        return True
    try:
        if page.locator('input[name="email"], input[name="pass"], input[name="approvals_code"]').count() > 0:
            return True
    except Exception:
        return False
    return False


def load_sent():
    today = date.today().isoformat()
    empty = {"date": today, "sent": []}
    if not os.path.exists(SENT_FILE):
        return empty
    try:
        with open(SENT_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return empty
    if isinstance(data, list):
        modified = date.fromtimestamp(os.path.getmtime(SENT_FILE))
        if modified == date.today():
            return {
                "date": today,
                "sent": [{"key": "", "name": name} for name in data],
            }
        return empty
    if data.get("date") != today:
        return empty
    return {"date": today, "sent": data.get("sent", [])}


def already_sent(state, person):
    for item in state["sent"]:
        if person.key and item.get("key") == person.key:
            return True
        if item.get("name") == person.name:
            return True
    return False


def remember_sent(state, person):
    state["sent"].append({"key": person.key, "name": person.name})
    tmp_path = f"{SENT_FILE}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)
    os.replace(tmp_path, SENT_FILE)


def cleanup_chrome_locks(profile_dir=PROFILE_DIR):
    warned = False
    for lock_file in ["SingletonLock", "SingletonCookie", "SingletonSocket", "lockfile"]:
        path = os.path.join(profile_dir, lock_file)
        if os.path.exists(path):
            try:
                os.remove(path)
                print(f"прибрав блокування браузера: {lock_file}")
            except OSError:
                if not warned:
                    print(
                        "Увага: профіль браузера зайнятий іншим вікном. "
                        "Якщо браузер не відкриється — закрийте вікна Chrome/Chromium цього профілю."
                    )
                    warned = True


def launch_browser_context(playwright_instance):
    """Запускає Chrome/Chromium під Ubuntu Linux + Xvfb (:99) з прапорцями для 1 ГБ RAM."""
    os.makedirs(PROFILE_DIR, exist_ok=True)
    launch_kwargs = {
        "user_data_dir": PROFILE_DIR,
        "headless": False,
        "args": [
            "--disable-blink-features=AutomationControlled",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-default-apps",
            "--disable-dev-shm-usage",
            "--disable-gpu",
            "--disable-extensions",
            "--mute-audio",
            "--window-size=1280,900",
        ],
        "ignore_default_args": ["--enable-automation"],
    }
    try:
        return playwright_instance.chromium.launch_persistent_context(
            channel="chrome", **launch_kwargs
        )
    except Exception:
        try:
            print("Google Chrome не знайдено, запускаю Chromium...")
            return playwright_instance.chromium.launch_persistent_context(
                channel="chromium", **launch_kwargs
            )
        except Exception:
            print("Channel chromium не знайдено, запускаю стандартний Chromium Playwright...")
            return playwright_instance.chromium.launch_persistent_context(**launch_kwargs)


def parse_profile(href):
    if not href:
        return None
    if href.startswith("/"):
        href = "https://www.facebook.com" + href
    parsed = urlparse(href.split("#")[0])
    host = parsed.netloc.lower()
    if host.startswith("m."):
        host = host[2:]
    if not host.endswith("facebook.com"):
        return None
    parts = [part for part in parsed.path.split("/") if part]
    if not parts:
        return None
    if parts[0] == "profile.php":
        pid = (parse_qs(parsed.query).get("id") or [None])[0]
        if not pid or not str(pid).isdigit():
            return None
        return f"https://www.facebook.com/profile.php?id={pid}", f"id:{pid}"
    if parts[0] == "people" and len(parts) >= 3 and parts[2].isdigit():
        pid = parts[2]
        return f"https://www.facebook.com/people/{parts[1]}/{pid}", f"id:{pid}"
    if len(parts) == 1 and parts[0].lower() not in RESERVED_PATHS:
        username = parts[0]
        return f"https://www.facebook.com/{username}", f"user:{username.lower()}"
    return None


def good_display_name(text):
    text = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    if not text or len(text) > 60 or BAD_LINK_TEXT.search(text):
        return None
    if re.search(r"\b(та|and)\b", text, re.I):
        return None
    parts = [part for part in text.split() if part[0].isalpha()]
    if not 2 <= len(parts) <= 4:
        return None
    return " ".join(parts)


def looks_like_mutual(item):
    parent = item.get("parentText") or ""
    if re.search(r"спільн|mutual| and \d| та \d+| та інші| and others| та ще", parent, re.I):
        return True
    if item.get("siblingLinks", 1) >= 2 and len(parent) < 120 and re.search(r"\b(та|and)\b", parent, re.I):
        return True
    return False


_FIND_TODAY_BIRTHDAYS_JS = """
function findTodayBirthdaysRoot() {
  const direct = document.querySelector('[data-pagelet="CometBirthdaysToday"]');
  if (direct) return direct;
  const scope = document.querySelector('[role="main"]') || document.body;
  if (!scope) return null;
  const headingRe = /^(сьогоднішні дні народження|сегодняшние дни рождения|today['’]?s birthdays)$/i;
  const otherRe = /недавні дні народження|недавние дни рождения|recent birthdays|найближчі дні народження|предстоящие дни рождения|upcoming birthdays/i;
  for (const el of scope.querySelectorAll("h1, h2, h3, h4, span")) {
    const txt = (el.innerText || "").replace(/\\s+/g, " ").trim();
    if (!txt || !headingRe.test(txt)) continue;
    let cur = el.parentElement;
    let best = null;
    for (let depth = 0; depth < 8 && cur && cur !== scope && cur !== document.body; depth++) {
      const curText = (cur.innerText || "").replace(/\\s+/g, " ").trim();
      if (otherRe.test(curText)) break;
      if (cur.querySelectorAll("a[href]").length > 0) best = cur;
      cur = cur.parentElement;
    }
    if (best) return best;
  }
  return null;
}
"""

BIRTHDAYS_STATE_JS = f"""
() => {{
  {_FIND_TODAY_BIRTHDAYS_JS}
  const hasToday = Boolean(findTodayBirthdaysRoot());
  const url = window.location.href || "";
  const bodyText = (document.body && document.body.innerText) || "";
  const otherSectionRe = /недавні дні народження|недавние дни рождения|recent birthdays|найближчі дні народження|предстоящие дни рождения|upcoming birthdays|сьогодні немає днів народження|сегодня нет дней рождения|no birthdays today/i;
  const otherPagelet = Array.from(document.querySelectorAll('[data-pagelet*="Birthdays"]')).some(
    (el) => el.getAttribute("data-pagelet") !== "CometBirthdaysToday"
  );
  const hasOtherBirthdays = url.includes("/events/birthdays") && (otherPagelet || otherSectionRe.test(bodyText));
  const pagelets = Array.from(document.querySelectorAll("[data-pagelet]"))
    .map((el) => el.getAttribute("data-pagelet"))
    .filter(Boolean)
    .slice(0, 15);
  return {{ hasToday, hasOtherBirthdays, pagelets }};
}}
"""

EXTRACT_JS = f"""
() => {{
  {_FIND_TODAY_BIRTHDAYS_JS}
  const root = findTodayBirthdaysRoot();
  if (!root) return [];
  const out = [];
  for (const a of root.querySelectorAll("a[href]")) {{
    const href = a.href || a.getAttribute("href") || "";
    let text = (a.innerText || "").replace(/\\s+/g, " ").trim();
    if (!text) text = (a.getAttribute("aria-label") || "").replace(/\\s+/g, " ").trim();
    const parent = a.parentElement;
    const parentText = parent ? (parent.innerText || "").replace(/\\s+/g, " ").trim() : "";
    const siblingLinks = parent ? parent.querySelectorAll("a[href]").length : 1;
    out.push({{ href, text, parentText, siblingLinks }});
  }}
  return out;
}}
"""


def collect_people(page):
    deadline = time.time() + 25.0
    other_since = None
    last_state = {"hasToday": False, "hasOtherBirthdays": False, "pagelets": []}
    while time.time() < deadline:
        try:
            last_state = page.evaluate(BIRTHDAYS_STATE_JS)
        except Exception:
            time.sleep(0.5)
            continue
        if last_state.get("hasToday"):
            break
        if last_state.get("hasOtherBirthdays"):
            if other_since is None:
                other_since = time.time()
            elif time.time() - other_since >= 3.0:
                print("Сьогодні іменинників немає.")
                return []
        else:
            other_since = None
        time.sleep(0.5)

    if not last_state.get("hasToday"):
        os.makedirs(FAIL_DIR, exist_ok=True)
        debug_shot = os.path.join(FAIL_DIR, "birthdays_debug.png")
        try:
            page.screenshot(path=debug_shot)
        except Exception:
            debug_shot = "(не вдалося зберегти скрін)"
        try:
            title = page.title()
        except Exception:
            title = ""
        pagelets = last_state.get("pagelets") or []
        print(f"  Діагностика: URL={page.url}")
        print(f"  Title={title}")
        print(f"  data-pagelet={pagelets}")
        print(f"  Скрін: {debug_shot}")
        raise RuntimeError(f"не бачу блок іменинників (URL={page.url}, скрін: {debug_shot})")

    found = {}
    stagnant = 0
    for _ in range(8):
        before = len(found)
        for item in page.evaluate(EXTRACT_JS):
            if looks_like_mutual(item):
                continue
            name = good_display_name(item.get("text"))
            parsed = parse_profile(item.get("href"))
            if not name or not parsed:
                continue
            url, key = parsed
            found.setdefault(key, Person(name=name, first=name.split()[0], profile_url=url, key=key))
        if len(found) == before:
            stagnant += 1
            if stagnant >= 2:
                break
        else:
            stagnant = 0
        page.mouse.wheel(0, 1400)
        time.sleep(0.7)
    return list(found.values())


def thread_url(person):
    if person.key.startswith("id:"):
        return f"https://www.facebook.com/messages/t/{person.key[3:]}"
    if person.key.startswith("user:"):
        return f"https://www.facebook.com/messages/t/{person.profile_url.rstrip('/').split('/')[-1]}"
    return None


MESSAGE_BUTTON_NAMES = (
    "Повідомлення",
    "Сообщение",
    "Message",
    "Написать",
    "Надіслати повідомлення",
    "Написати повідомлення",
    "Отправить сообщение",
    "Send message",
)


def get_single_page(context):
    """Використовує одну-єдину вкладку браузера і закриває зайві, щоб не росла пам'ять."""
    if context.pages:
        primary = context.pages[0]
        for extra in list(context.pages[1:]):
            try:
                extra.close()
            except Exception:
                pass
        return primary
    return context.new_page()


def close_extra_pages(page):
    """Закриває будь-які побічні вкладки, залишаючи тільки поточну."""
    try:
        for extra in list(page.context.pages):
            if extra is not page:
                try:
                    extra.close()
                except Exception:
                    pass
    except Exception:
        pass


OPEN_CHAT_CLOSE_CSS = (
    '[aria-label*="Закрыть чат" i], '
    '[aria-label*="Закрити чат" i], '
    '[aria-label*="Close chat" i]'
)
CLOSE_CHAT_CSS = (
    OPEN_CHAT_CLOSE_CSS
    + ', [aria-label*="Закрыть вкладку" i]'
    + ', [aria-label*="Закрити вкладку" i]'
    + ', [aria-label*="Close tab" i]'
)
CLOSE_CHAT_RE = re.compile(
    r"закрити чат|закрыть чат|close chat|закрити вкладку|закрыть вкладку|close tab",
    re.I,
)
SENDING_STATUS_CSS = (
    '[aria-label*="Надсилання" i], '
    '[aria-label*="Отправка" i], '
    '[aria-label*="Sending" i]'
)


def chat_widget_open(page) -> bool:
    try:
        loc = page.main_frame.locator(OPEN_CHAT_CLOSE_CSS)
        count = loc.count()
        for i in range(min(count, 4)):
            if loc.nth(i).is_visible():
                return True
    except Exception:
        pass
    return False


def goto_page(page, url, timeout=45000):
    """Відкриває URL у тій самій вкладці; якщо domcontentloaded затримався, але сторінка вже є — продовжує."""
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=timeout)
    except Exception:
        try:
            page.wait_for_selector(
                '[role="main"], [contenteditable="true"], input[name="email"]',
                timeout=12000,
            )
            print("  сторінка вже відобразилась, продовжую без очікування фонових скриптів")
            return
        except Exception:
            pass
        raise


def click_message_button(page, attempts=6):
    if chat_widget_open(page):
        return True
    try:
        page.evaluate("window.scrollTo(0, 0)")
    except Exception:
        pass
    for _ in range(attempts):
        if chat_widget_open(page):
            return True
        root = page
        try:
            mains = page.locator('[role="main"]')
            mcount = mains.count()
            if mcount > 0:
                root = mains.nth(mcount - 1)
        except Exception:
            pass

        for role in ("button", "link"):
            for name in MESSAGE_BUTTON_NAMES:
                loc = root.get_by_role(role, name=name, exact=True)
                try:
                    count = loc.count()
                except Exception:
                    continue
                for i in range(min(count, 6)):
                    el = loc.nth(i)
                    try:
                        if el.is_visible():
                            el.click(timeout=1800)
                            return True
                    except Exception:
                        continue
        time.sleep(0.5)
    return False


def main_frames(page):
    return (page.main_frame,)


def find_composers(page):
    main = page.main_frame
    try:
        has_any = main.evaluate("() => document.querySelectorAll('[contenteditable=\"true\"]').length > 0")
        if not has_any:
            return []
    except Exception:
        return []
    labeled = []
    other = []
    seen = set()
    loc = main.locator('[contenteditable="true"]')
    try:
        count = loc.count()
    except Exception:
        return []
    for i in range(count):
        el = loc.nth(i)
        try:
            if not el.is_visible():
                continue
            label = " ".join(
                filter(
                    None,
                    [
                        el.get_attribute("aria-label"),
                        el.get_attribute("aria-placeholder"),
                    ],
                )
            )
            if (
                SEARCH_RE.search(label or "")
                or TO_RE.search(label or "")
                or BAD_COMPOSER_RE.search(label or "")
            ):
                continue
            box = el.bounding_box()
            key = (
                (round(box["x"]), round(box["y"]), round(box["width"]))
                if box
                else ("ce", i, main.url)
            )
            if key in seen:
                continue
            seen.add(key)
            if GOOD_COMPOSER_RE.search(label or ""):
                labeled.append(el)
            else:
                other.append(el)
        except Exception:
            continue
    return list(reversed(labeled)) + list(reversed(other))


def find_composer(page):
    candidates = find_composers(page)
    return candidates[0] if candidates else None


def frames_body_text(page) -> str:
    parts = []
    for frame in main_frames(page):
        try:
            txt = frame.evaluate("() => (document.body && document.body.innerText) || ''")
            if txt:
                parts.append(txt)
        except Exception:
            continue
    return "\n".join(parts)


def click_gate(page):
    for frame in main_frames(page):
        buttons = frame.get_by_role("button", name=GATE_RE)
        try:
            count = buttons.count()
        except Exception:
            continue
        for i in range(count):
            btn = buttons.nth(i)
            try:
                if not btn.is_visible():
                    continue
                name = btn.inner_text() or ""
                if re.search(r"\bas\b| як ", name, re.I):
                    continue
                btn.click()
                print("  закрив проміжний екран чату")
                return True
            except Exception:
                continue
    return False


def is_locked_banner(text):
    return bool(LOCKED_RE.search(text or ""))


def is_restricted_banner(text) -> bool:
    return bool(RESTRICTED_RE.search(text or ""))


def account_restricted(page) -> bool:
    return is_restricted_banner(frames_body_text(page))


def chat_locked(page):
    """Після «Продовжити» Facebook ховає поле, доки людина сама не відкриє Messenger."""
    for frame in main_frames(page):
        try:
            loc = frame.get_by_text(LOCKED_RE)
            if loc.count() > 0 and loc.first.is_visible():
                return True
        except Exception:
            continue
    return False


def pin_blocked(page):
    for frame in main_frames(page):
        try:
            loc = frame.get_by_text(PIN_RE)
            if loc.count() > 0 and loc.first.is_visible():
                return True
        except Exception:
            continue
    return False


def try_submit_pin(page, pin_code: str) -> bool:
    """Вводить PIN-код E2EE Messenger у видиме поле (або 6 клітинок) і тисне Enter."""
    digits = re.sub(r"\D+", "", pin_code or "")
    if not digits or page is None:
        return False

    pin_selectors = (
        'input[type="password"]',
        'input[autocomplete="one-time-code"]',
        'input[inputmode="numeric"]',
        'input[type="tel"]',
        'input[type="text"]',
    )
    found_inputs = []
    seen = set()
    for frame in main_frames(page):
        for sel in pin_selectors:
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
                    if SEARCH_RE.search(label):
                        continue
                    box = el.bounding_box()
                    key = (
                        (round(box["x"]), round(box["y"]), round(box["width"]))
                        if box
                        else (sel, i, frame.url)
                    )
                    if key in seen:
                        continue
                    seen.add(key)
                    order_key = (round(box["y"]), round(box["x"])) if box else (0, i)
                    found_inputs.append((order_key, el))
                except Exception:
                    continue

    found_inputs.sort(key=lambda item: item[0])
    try:
        if len(found_inputs) == 1:
            field = found_inputs[0][1]
            field.click()
            time.sleep(0.1)
            page.keyboard.press(SELECT_ALL_KEY)
            page.keyboard.press("Backspace")
            page.keyboard.type(digits, delay=60)
        elif len(found_inputs) > 1:
            first_cell = found_inputs[0][1]
            first_cell.click()
            time.sleep(0.1)
            page.keyboard.type(digits, delay=60)
        else:
            for frame in main_frames(page):
                dialog = frame.locator('[role="dialog"]')
                try:
                    if dialog.count() > 0 and dialog.first.is_visible():
                        dialog.first.click()
                        break
                except Exception:
                    continue
            time.sleep(0.1)
            page.keyboard.type(digits, delay=60)

        time.sleep(0.2)
        page.keyboard.press("Enter")
        time.sleep(2.0)
        return True
    except Exception:
        return False


def wait_composer(page, timeout=32, person=None, trust_widget=False, pin_callback=None, reclick_fn=None):
    started_wait = time.time()
    deadline = started_wait + timeout
    pin_announced = False
    e2ee_announced = False
    picked_recipient = False
    drift_returns = 0
    gate_clicks = 0
    reclicks_done = 0
    while time.time() < deadline:
        if "e2ee" in page.url and not e2ee_announced:
            print("  шифрований чат, чекаю поле")
            e2ee_announced = True
        if (
            person
            and person.key.startswith("id:")
            and "/messages/" in page.url
            and person.key[3:] not in page.url
            and drift_returns < 2
        ):
            drift_returns += 1
            print("  повернувся в чат за id")
            goto_page(page, thread_url(person), timeout=45000)
            time.sleep(1)
            continue
        candidates = find_composers(page)
        for cand in candidates:
            if person is None or composer_ready(page, cand, person, trust_widget):
                return cand
        if (
            candidates
            and person
            and on_thread(page)
            and recipient_matches(page, person.name) == "mismatch"
        ):
            print("  відкрився інший чат")
            return None

        body_text = frames_body_text(page)
        if person and (
            "/messages/new" in page.url
            or (
                re.search(r"(?:^|\n)\s*(?:Кому|To):?\s*(?:\n|$)", body_text)
                and new_message_open(page)
            )
        ):
            if not picked_recipient:
                picked_recipient = True
                if not pick_recipient(page, person.name):
                    return None
                time.sleep(0.6)
                page.keyboard.press("Escape")
                time.sleep(0.4)
            box = find_composer(page)
            if box and option_matches(composer_label(box), person.name):
                return box
            return None
        if is_locked_banner(body_text) and chat_locked(page):
            print("  чат недоступний: людина ще не заходила в Messenger")
            return None
        if is_restricted_banner(body_text):
            print("  ОБМЕЖЕННЯ FACEBOOK: потрібно підтвердити особу («Подтвердить личность»)")
            return None
        if gate_clicks < 2 and GATE_RE.search(body_text) and click_gate(page):
            gate_clicks += 1
            time.sleep(1)
            continue
        if not pin_announced and PIN_RE.search(body_text) and pin_blocked(page):
            pin_announced = True
            if pin_callback is not None:
                os.makedirs(FAIL_DIR, exist_ok=True)
                pin_shot_path = os.path.join(FAIL_DIR, "pin_prompt.png")
                try:
                    page.screenshot(path=pin_shot_path)
                except Exception:
                    pin_shot_path = ""
                pin = pin_callback(pin_shot_path)
                digits = re.sub(r"\D+", "", pin or "")
                if digits:
                    print("  отримав PIN із Telegram, вводжу...")
                    try_submit_pin(page, digits)
                    deadline = max(deadline, time.time() + 25)
                    continue
            else:
                print("  чат просить PIN — введи його у вікні браузера, я почекаю")
                deadline = max(deadline, time.time() + 90)
        elapsed = time.time() - started_wait
        if (
            reclick_fn is not None
            and trust_widget
            and person is not None
            and profile_url_matches(page.url, person)
            and reclicks_done == 0
            and elapsed >= 8.0
            and not chat_widget_open(page)
        ):
            reclicks_done += 1
            print("  повторний клік «Повідомлення» після довантаження профілю")
            reclick_fn()
        time.sleep(0.9)
    return None


def recipient_matches(page, display_name):
    tokens = [part.lower() for part in display_name.split() if len(part) > 2]
    blobs = [page.title()]
    for frame in main_frames(page):
        for sel in ("h1", "h2"):
            try:
                blobs.extend(frame.locator(sel).all_inner_texts())
            except Exception:
                continue
    hay = " ".join(blobs).lower()
    if any(token in hay for token in tokens):
        return "ok"
    words = set(re.findall(r"[0-9A-Za-zА-Яа-яІіЇїЄєҐґ']+", hay))
    meaningful = {word for word in words if word not in HEADER_GENERIC and len(word) > 2}
    if len(meaningful) <= 1:
        return "unknown"
    return "mismatch"


def squish(text):
    text = (text or "").replace("\u200b", "").replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def read_box(box):
    return squish(box.inner_text(timeout=2000) or "")


def messages_match(composer_text, message):
    """Поле ще тримає привітання, включно з зайвим переносом після Enter."""
    left = squish(composer_text)
    right = squish(message)
    if not left or not right:
        return False
    return left == right or left.startswith(right)


def outgoing_marker(text):
    first = squish((text or "").split("\n")[0])
    return re.sub(r"[\s!.,:;🥳🎉✨❤️😎🚀🦋]+$", "", first).strip()


def delivery_confirmed(composer_text, message, chat_row_has_outgoing, on_thread=True):
    """Успіх — рядок «Ви:» у списку чатів. Чернетка в полі ним не є."""
    del on_thread
    if messages_match(composer_text, message):
        return False
    return bool(chat_row_has_outgoing)


def on_thread(page):
    url = page.url or ""
    if "/messages/new" in url:
        return False
    return "/messages/t/" in url or "/messages/e2ee/t/" in url


def composer_label(box):
    try:
        return squish(
            " ".join(
                filter(
                    None,
                    [box.get_attribute("aria-label"), box.get_attribute("aria-placeholder")],
                )
            )
        )
    except Exception:
        return ""


def unique_match(texts, display_name):
    """Одне повне збігання. Кілька людей з тим самим ім'ям — не вибираємо навмання."""
    hits = [text for text in texts if option_matches(text, display_name)]
    if len(hits) == 1:
        return hits[0]
    return None


def composer_ready(page, box, person, trust_widget=False):
    """Поле цієї людини. Віджет на її сторінці теж підходить, екран «Кому» — ні."""
    if "/messages/new" in (page.url or ""):
        return False
    label = composer_label(box)
    if BAD_COMPOSER_RE.search(label):
        return False
    if option_matches(label, person.name):
        return True
    if trust_widget and profile_url_matches(page.url, person):
        return bool(GOOD_COMPOSER_RE.search(label))
    if not on_thread(page):
        return False
    if person.key.startswith("id:") and person.key[3:] not in (page.url or ""):
        return False
    surname = person.name.split()[-1]
    return bool(surname) and conversation_has_marker(page, surname)


def name_tokens(display_name):
    return [part.lower() for part in display_name.split() if len(part) > 2]


def option_matches(text, display_name):
    hay = squish(text).lower()
    tokens = name_tokens(display_name)
    return bool(tokens) and all(token in hay for token in tokens)


def put_text(page, box, text):
    expected = squish(text)

    def matches():
        try:
            return read_box(box) == expected
        except Exception:
            return False

    box.click()
    time.sleep(0.2)
    box.evaluate(
        """(el, text) => {
            el.focus();
            const sel = window.getSelection();
            const range = document.createRange();
            range.selectNodeContents(el);
            sel.removeAllRanges();
            sel.addRange(range);
            const data = new DataTransfer();
            data.setData("text/plain", text);
            const ev = new ClipboardEvent("paste", { bubbles: true, cancelable: true });
            Object.defineProperty(ev, "clipboardData", { value: data });
            el.dispatchEvent(ev);
        }""",
        text,
    )
    time.sleep(0.5)
    if matches():
        return True

    box.click()
    page.keyboard.press(SELECT_ALL_KEY)
    page.keyboard.press("Backspace")
    page.keyboard.insert_text(text)
    time.sleep(0.4)
    if matches():
        return True

    box.click()
    page.keyboard.press(SELECT_ALL_KEY)
    page.keyboard.press("Backspace")
    lines = text.split("\n")
    for i, line in enumerate(lines):
        page.keyboard.type(line, delay=8)
        if i != len(lines) - 1:
            page.keyboard.press("Shift+Enter")
    time.sleep(0.4)
    return matches()


def shot(page, person) -> str:
    os.makedirs(FAIL_DIR, exist_ok=True)
    safe = re.sub(r"[^\w\-]+", "_", person.name, flags=re.UNICODE)[:40] or "person"
    path = os.path.join(FAIL_DIR, f"{safe}.png")
    try:
        page.screenshot(path=path)
        print(f"  скрін: {path}")
        return path
    except Exception:
        return ""


def thread_link_from_profile(page):
    """Лише посилання в тілі профілю або числовий ID власника профілю."""
    try:
        return page.evaluate(
            """() => {
                const root = document.querySelector('[role="main"]');
                if (root) {
                    const anchors = root.querySelectorAll('a[href*="/messages/t/"]');
                    for (const a of anchors) {
                        const href = a.href || "";
                        if (/\\/messages\\/t\\/\\d+/.test(href)) return href.split("?")[0];
                    }
                }
                const html = document.documentElement ? document.documentElement.innerHTML : "";
                const m = html.match(/"(?:profile_owner|delegate_page)"\\s*:\\s*\\{\\s*"id"\\s*:\\s*"(\\d+)"/);
                if (m) return "https://www.facebook.com/messages/t/" + m[1];
                return null;
            }"""
        )
    except Exception:
        return None


def new_message_open(page):
    if "/messages/new" in page.url:
        return True
    for frame in main_frames(page):
        try:
            loc = frame.get_by_text(re.compile(r"^Кому:?$|^To:?$"))
            count = loc.count()
        except Exception:
            continue
        for i in range(min(count, 5)):
            el = loc.nth(i)
            try:
                if not el.is_visible():
                    continue
                box = el.bounding_box()
                if box and box["x"] > 280 and box["y"] < 420:
                    return True
            except Exception:
                continue
    return False


def pick_recipient(page, display_name):
    print(f"  обираю в полі «Кому»: {display_name}")
    field = None
    for frame in main_frames(page):
        for role in ("combobox", "textbox"):
            loc = frame.get_by_role(role, name=re.compile(r"Кому|^To", re.I))
            try:
                if loc.count() > 0 and loc.first.is_visible():
                    field = loc.first
                    break
            except Exception:
                continue
        if field:
            break
    try:
        if field:
            field.click()
        page.keyboard.type(display_name, delay=20)
    except Exception:
        print("  не зміг ввести ім'я в «Кому»")
        return False
    time.sleep(1.4)
    visible = []
    for frame in main_frames(page):
        options = frame.get_by_role("option")
        try:
            count = options.count()
        except Exception:
            count = 0
        for i in range(min(count, 8)):
            opt = options.nth(i)
            try:
                if opt.is_visible():
                    visible.append((opt, opt.inner_text() or ""))
            except Exception:
                continue
    chosen = unique_match([text for _, text in visible], display_name)
    if chosen is None and len([text for _, text in visible if option_matches(text, display_name)]) > 1:
        print("  кілька людей з таким ім'ям, зі списку не вибираю")
        return False
    for opt, text in visible:
        if text == chosen:
            try:
                opt.click()
                print("  обрав людину зі списку")
                return True
            except Exception:
                continue
    print("  не знайшов людину в полі «Кому»")
    return False


def conversation_has_marker(page, marker):
    if not marker:
        return False
    script = """(marker) => {
        const width = window.innerWidth || 1200;
        const minX = width * 0.36;
        const parts = [];
        for (const el of document.querySelectorAll("div, span, p")) {
            if (el.closest('[contenteditable="true"]')) continue;
            const r = el.getBoundingClientRect();
            if (r.left < minX || r.width < 2 || r.height < 2) continue;
            if (r.bottom < 0 || r.top > (window.innerHeight || 800)) continue;
            const own = Array.from(el.childNodes)
                .filter((node) => node.nodeType === 3)
                .map((node) => node.textContent || "")
                .join(" ")
                .replace(/\\s+/g, " ")
                .trim();
            if (own) parts.push(own);
        }
        return parts.join(" ").includes(marker);
    }"""
    for frame in main_frames(page):
        try:
            if frame.evaluate(script, marker):
                return True
        except Exception:
            continue
    return False


def is_send_button(label):
    if not label or LIKE_RE.search(label):
        return False
    return bool(SEND_RE.search(label))


def click_send_button(page, box, text):
    try:
        if not messages_match(read_box(box), text):
            return False
    except Exception:
        return False
    best = None
    best_y = -1
    for frame in main_frames(page):
        buttons = frame.get_by_role("button")
        try:
            count = buttons.count()
        except Exception:
            continue
        for i in range(min(count, 50)):
            btn = buttons.nth(i)
            try:
                if not btn.is_visible():
                    continue
                label = " ".join(
                    filter(None, [btn.get_attribute("aria-label"), btn.inner_text()])
                )
                if not is_send_button(label):
                    continue
                bounds = btn.bounding_box()
                if not bounds or bounds["y"] < best_y:
                    continue
                best = btn
                best_y = bounds["y"]
            except Exception:
                continue
    if not best:
        return False
    best.click()
    print("  натиснув «Надіслати»")
    return True


def close_chat(page):
    closed = False
    for _ in range(10):
        button = None
        for frame in main_frames(page):
            loc = frame.locator(CLOSE_CHAT_CSS)
            try:
                count = loc.count()
            except Exception:
                continue
            for i in range(min(count, 6)):
                btn = loc.nth(i)
                try:
                    if btn.is_visible():
                        button = btn
                        break
                except Exception:
                    continue
            if button:
                break
        if not button:
            for frame in main_frames(page):
                buttons = frame.get_by_role("button", name=CLOSE_CHAT_RE)
                try:
                    count = buttons.count()
                except Exception:
                    continue
                for i in range(min(count, 6)):
                    btn = buttons.nth(i)
                    try:
                        if btn.is_visible():
                            button = btn
                            break
                    except Exception:
                        continue
                if button:
                    break
        if not button:
            break
        try:
            button.click(timeout=2000)
            closed = True
            time.sleep(0.3)
        except Exception:
            break
    if closed:
        print("  закрив чат")


def sidebar_has_outgoing(page, display_name, marker):
    surname = (display_name or "").split()[-1]
    if not surname or not marker:
        return False
    script = """([surname, marker]) => {
        const maxX = (window.innerWidth || 1200) * 0.45;
        for (const el of document.querySelectorAll("a, div, [role='row'], [role='link']")) {
            const r = el.getBoundingClientRect();
            if (r.width < 80 || r.height < 40 || r.height > 140) continue;
            if (r.left > 30 || r.right > maxX) continue;
            const text = (el.innerText || "").replace(/\\s+/g, " ").trim();
            if (!text || text.length > 280) continue;
            const hasYou = text.includes("Ви:") || text.includes("Вы:") || text.includes("You:");
            if (text.includes(surname) && hasYou && text.includes(marker)) return true;
        }
        return false;
    }"""
    for frame in main_frames(page):
        try:
            if frame.evaluate(script, [surname, marker]):
                return True
        except Exception:
            continue
    return False


def wait_delivered(page, box, text, person, timeout):
    marker = outgoing_marker(text)
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            current = read_box(box)
        except Exception:
            current = ""
        if delivery_confirmed(
            current,
            text,
            sidebar_has_outgoing(page, person.name, marker) or bubble_has_marker(page, marker),
            on_thread(page),
        ):
            return True
        time.sleep(0.4)
    return False


def bubble_has_marker(page, marker):
    """Текст уже в бульбашці чату, включно з віджетом, а не в полі вводу."""
    if not marker:
        return False
    script = """(marker) => {
        for (const el of document.querySelectorAll("div, span")) {
            if (el.closest('[contenteditable="true"]')) continue;
            const text = (el.innerText || "").replace(/\\s+/g, " ").trim();
            if (!text || text.length > 500 || !text.includes(marker)) continue;
            const r = el.getBoundingClientRect();
            if (r.width < 8 || r.height < 8 || r.height > 420) continue;
            return true;
        }
        return false;
    }"""
    for frame in main_frames(page):
        try:
            if frame.evaluate(script, marker):
                return True
        except Exception:
            continue
    return False


def _has_sending_indicator(page):
    """Перевіряє, чи видно індикатор надсилання в головному фреймі сторінки."""
    frame = page.main_frame
    try:
        loc = frame.locator(SENDING_STATUS_CSS)
        count = loc.count()
        for i in range(min(count, 6)):
            if loc.nth(i).is_visible():
                return True
    except Exception:
        pass
    try:
        text = frame.evaluate(
            """() => {
                const width = window.innerWidth || 1200;
                const minX = width * 0.36;
                const parts = [];
                for (const el of document.querySelectorAll("div, span")) {
                    if (el.closest('[contenteditable="true"]')) continue;
                    const r = el.getBoundingClientRect();
                    if (r.left < minX || r.width < 2 || r.height < 2) continue;
                    if (r.bottom < 0 || r.top > (window.innerHeight || 800)) continue;
                    const own = Array.from(el.childNodes)
                        .filter((node) => node.nodeType === 3)
                        .map((node) => node.textContent || "")
                        .join(" ")
                        .replace(/\\s+/g, " ")
                        .trim();
                    if (own) parts.push(own);
                }
                return parts.join(" ");
            }"""
        )
        if text and SENDING_STATUS_RE.search(text):
            return True
    except Exception:
        pass
    return False


def wait_send_settled(page, min_wait=3.5, max_wait=10.0):
    """Чекає завершення фонової E2EE-відправки перед закриттям чату."""
    start = time.time()
    time.sleep(min_wait)
    deadline = start + max_wait
    while time.time() < deadline:
        if not _has_sending_indicator(page):
            return
        time.sleep(0.5)


def push_send(page, box, text, person):
    try:
        box.click()
        time.sleep(0.2)
        box.press("Enter")
    except Exception:
        pass
    if wait_delivered(page, box, text, person, timeout=5):
        return True
    if click_send_button(page, box, text) and wait_delivered(page, box, text, person, timeout=8):
        return True
    return False


def replace_with_typing(page, box, text):
    try:
        box.click()
        page.keyboard.press(SELECT_ALL_KEY)
        page.keyboard.press("Backspace")
        time.sleep(0.2)
        lines = text.split("\n")
        for i, line in enumerate(lines):
            page.keyboard.type(line, delay=6)
            if i != len(lines) - 1:
                page.keyboard.press("Shift+Enter")
        time.sleep(0.3)
        return read_box(box) == squish(text)
    except Exception:
        return False


def open_profile(page, person):
    print("  відкриваю профіль")
    first_clean = (person.first or "").strip(".,!?:;«»\"'").replace("’", "'").lower()
    gender_known_from_name = (
        person.greeting is not None
        and person.greeting.how in ("словник", "запам'ятано")
        and first_clean not in UNSURE_FIRST
    )
    start_url = canonical_profile_url(person) if gender_known_from_name else about_url(person)
    goto_page(page, start_url, timeout=50000)
    try:
        page.wait_for_selector('[role="main"]', timeout=8000)
    except Exception:
        pass
    time.sleep(1.5)
    if not profile_url_matches(page.url, person):
        print("  відкрилась не та сторінка, повертаюсь")
        goto_page(page, canonical_profile_url(person), timeout=50000)
        time.sleep(1.5)
    if not profile_url_matches(page.url, person):
        person.fb_gender, person.fb_gender_note = fallback_gender(person)
        print("  не зміг відкрити сторінку людини, визначаю стать за запасною логікою")
        print(f"  {gender_source_label(person)}")
        return
    apply_gender_from_page(page, person)
    if person.fb_gender_note != "з профілю" and not gender_known_from_name:
        for label in ("Інформація", "Информация", "About", "Особиста інформація", "Контактная и основная информация", "Про себе", "Contact and basic info"):
            if not profile_url_matches(page.url, person):
                break
            link = page.get_by_role("tab", name=label, exact=True)
            try:
                if link.count() > 0 and link.first.is_visible():
                    link.first.click(timeout=3000)
                    time.sleep(0.6)
                    if not profile_url_matches(page.url, person):
                        person.fb_gender, person.fb_gender_note = fallback_gender(person)
                        print("  вкладка відкрила іншу сторінку, стать з неї не беру")
                        break
                    apply_gender_from_page(page, person)
                    if person.fb_gender_note == "з профілю":
                        break
            except Exception:
                continue
    print(f"  {gender_source_label(person)}")


def chat_matches_person(page, person):
    if profile_url_matches(page.url, person):
        return True
    if option_matches(page.title() or "", person.name):
        return True
    surname = person.name.split()[-1]
    if surname and conversation_has_marker(page, surname):
        return True
    return recipient_matches(page, person.name) == "ok"


def open_chat(page, person, pin_callback=None):
    direct = thread_link_from_profile(page)
    if person.key.startswith("id:") and direct and person.key[3:] not in direct:
        direct = None
    box = None
    if click_message_button(page):
        print("  відкриваю чат")
        box = wait_composer(
            page,
            timeout=35,
            person=person,
            trust_widget=True,
            pin_callback=pin_callback,
            reclick_fn=lambda: click_message_button(page, attempts=1),
        )
    if box and not chat_matches_person(page, person):
        print("  відкрився інший чат")
        close_chat(page)
        box = None
    if not box and account_restricted(page):
        return None
    if not box:
        fallback = direct or (thread_url(person) if person.key.startswith("id:") else None)
        if not fallback:
            return None
        print("  відкриваю чат за посиланням")
        goto_page(page, fallback, timeout=45000)
        box = wait_composer(page, timeout=30, person=person, pin_callback=pin_callback)
        if box and not chat_matches_person(page, person):
            print("  відкрився інший чат")
            return None
    return box


def open_composer(page, person, pin_callback=None):
    close_chat(page)
    open_profile(page, person)
    close_chat(page)
    box = open_chat(page, person, pin_callback=pin_callback)
    if not box and account_restricted(page):
        return None, "Facebook просить підтвердити особу («Подтвердить личность») — розсилку зупинено для безпеки акаунта"
    if not box:
        print("  повертаюсь на сторінку людини")
        goto_page(page, canonical_profile_url(person), timeout=45000)
        time.sleep(0.6)
        box = open_chat(page, person, pin_callback=pin_callback)
    if not box:
        if account_restricted(page):
            return None, "Facebook просить підтвердити особу («Подтвердить личность») — розсилку зупинено для безпеки акаунта"
        if chat_locked(page):
            return None, "чат недоступний, людина ще не заходила в Messenger"
        return None, "поле вводу не з'явилось"
    match = recipient_matches(page, person.name)
    if match == "mismatch":
        return None, f"у шапці інше ім'я ({page.title()})"
    if match == "unknown":
        print(f"  не звірив ім'я в шапці ({page.title()}), пишу в відкритий чат")
    return box, None


def send_one_detailed(
    page, person, dry_run=False, templates=None, pin_callback=None
) -> tuple[bool, str, str]:
    """Відправляє привітання і повертає (ok, reason, screenshot_path)."""
    try:
        close_extra_pages(page)
        box, reason = open_composer(page, person, pin_callback=pin_callback)
        text = render(person.greeting, person.fb_gender, templates=templates)
        print(" ", text.split("\n")[0])
        if reason:
            print("  FAIL:", reason)
            shot_path = shot(page, person)
            return False, reason, shot_path
        if dry_run:
            print("  поле є, повідомлення не відправляю")
            return True, "", ""
        if not put_text(page, box, text):
            msg = "текст не ліг у поле, Enter не тисну"
            print(f"  FAIL: {msg}")
            shot_path = shot(page, person)
            return False, msg, shot_path
        time.sleep(0.4)
        if push_send(page, box, text, person):
            wait_send_settled(page)
            print("  підтверджено в чаті")
            return True, "", ""
        try:
            still_there = messages_match(read_box(box), text)
        except Exception:
            still_there = False
        if still_there:
            print("  текст лишився в полі, набираю ще раз")
            if replace_with_typing(page, box, text) and push_send(page, box, text, person):
                wait_send_settled(page)
                print("  підтверджено в чаті")
                return True, "", ""
        msg = "у відкритому чаті цього повідомлення немає"
        print(f"  FAIL: {msg}")
        shot_path = shot(page, person)
        return False, msg, shot_path
    except Exception as exc:
        print("  FAIL:", exc)
        shot_path = shot(page, person)
        return False, str(exc), shot_path
    finally:
        close_chat(page)
        close_extra_pages(page)
        try:
            page.goto("about:blank", timeout=5000)
        except Exception:
            pass


def send_one(page, person, dry_run=False, templates=None, pin_callback=None) -> bool:
    ok, _reason, _shot_path = send_one_detailed(
        page,
        person,
        dry_run=dry_run,
        templates=templates,
        pin_callback=pin_callback,
    )
    return ok


def gender_word(gender):
    return "жіноче" if gender == "female" else "чоловіче"


def gender_source_label(person):
    word = "жіноче" if person.fb_gender == "female" else "чоловіче"
    if person.fb_gender_note == "з профілю":
        return f"{word}, з профілю"
    if person.fb_gender_note.startswith("за ім'ям"):
        return f"{word}, {person.fb_gender_note}"
    return f"{word}, стать не вказана"


def show_plan(sendable, skipped):
    sure = [item for item in sendable if item[1].greeting.confidence == "sure"]
    check = [item for item in sendable if item[1].greeting.confidence != "sure"]
    print()
    if sure:
        print("Впевнені, зараз вітаю:")
        for idx, person in sure:
            source = " · переклад" if person.greeting.how == "переклад" else ""
            print(f"  {idx}. {person.name} → {person.greeting.vocative}{source}")
    if check:
        print()
        print("Теж вітаю, ім'я зібране за правилом:")
        for idx, person in check:
            print(
                f"  {idx}. {person.name} → {person.greeting.vocative} · {person.greeting.how}"
            )
    if skipped:
        print()
        print("Без кириличного імені, пропускаю:")
        for person in skipped:
            print(f"  — {person.name}")
    print()


def ensure_logged_in(page, dry_run=False):
    while needs_login(page):
        if dry_run or not (sys.stdin and sys.stdin.isatty()):
            print("Потрібен вхід у Facebook (або 2FA). Запусти скрипт без --dry-run і залогінься один раз.")
            return False
        print("Потрібен вхід у Facebook / підтвердження (2FA) у вікні браузера.")
        input("Заверши вхід і 2FA у браузері (не поспішай), потім натисни Enter ")
        time.sleep(1.5)
    return True


def _click_birthdays_link_from_home(page):
    try:
        links = page.main_frame.locator('a[href*="/events/birthdays"]')
        count = links.count()
        for i in range(min(count, 6)):
            el = links.nth(i)
            if el.is_visible():
                el.click(timeout=4000)
                return True
    except Exception:
        pass
    try:
        links = page.main_frame.get_by_role("link", name=BIRTHDAYS_LINK_RE)
        count = links.count()
        for i in range(min(count, 6)):
            el = links.nth(i)
            if el.is_visible():
                el.click(timeout=4000)
                return True
    except Exception:
        pass
    return False


def open_birthdays_page(page, dry_run=False):
    goto_page(page, BIRTHDAYS_URL, timeout=45000)
    time.sleep(1.5)
    if needs_login(page):
        if not ensure_logged_in(page, dry_run):
            return False
        close_extra_pages(page)
        goto_page(page, BIRTHDAYS_URL, timeout=45000)
        time.sleep(1.5)
    url = page.url or ""
    if "/events/discovery" in url or PAGE_UNAVAILABLE_RE.search(frames_body_text(page)):
        print("  пряме посилання на дні народження недоступне, шукаю через головну сторінку...")
        goto_page(page, "https://www.facebook.com/", timeout=45000)
        time.sleep(2.0)
        if _click_birthdays_link_from_home(page):
            time.sleep(2.0)
        if needs_login(page):
            if not ensure_logged_in(page, dry_run):
                return False
            close_extra_pages(page)
            if _click_birthdays_link_from_home(page):
                time.sleep(2.0)
    return True


def run_birthday_job(
    dry_run: bool = False,
    on_progress: Callable[[str], None] | None = None,
    pin_callback: Callable[[str], str | None] | None = None,
) -> BotRunReport:
    """Головна функція запуску для Telegram-бота (preview або відправка привітань)."""
    started = time.time()

    def notify(msg: str) -> None:
        if on_progress is not None:
            try:
                on_progress(msg)
            except Exception:
                pass

    try:
        templates = load_greetings(GREETINGS_FILE)
    except Exception as exc:
        return BotRunReport(
            ok=False,
            error=str(exc),
            duration_sec=int(time.time() - started),
        )

    try:
        from playwright.sync_api import sync_playwright
    except ModuleNotFoundError:
        return BotRunReport(
            ok=False,
            error="Playwright не знайдено в поточному Python.",
            duration_sec=int(time.time() - started),
        )

    cleanup_chrome_locks()
    overrides = load_overrides()

    pin_asked = False

    def single_pin_callback(shot_path: str) -> str | None:
        nonlocal pin_asked
        if pin_asked or pin_callback is None:
            return None
        pin_asked = True
        return pin_callback(shot_path)

    effective_pin_cb = single_pin_callback if pin_callback is not None else None

    notify("🔍 Перевіряю іменинників у Facebook...")
    with sync_playwright() as p:
        context = launch_browser_context(p)
        try:
            page = get_single_page(context)
            page.set_default_timeout(20000)
            goto_page(page, BIRTHDAYS_URL, timeout=45000)
            time.sleep(1.5)
            if needs_login(page):
                os.makedirs(FAIL_DIR, exist_ok=True)
                login_shot = os.path.join(FAIL_DIR, "login_required.png")
                try:
                    page.screenshot(path=login_shot)
                except Exception:
                    login_shot = ""
                return BotRunReport(
                    ok=False,
                    needs_login=True,
                    login_screenshot=login_shot,
                    error="Сесія Facebook не активна. Виконайте вхід через start_vnc_login.sh.",
                    duration_sec=int(time.time() - started),
                )

            if "/events/discovery" in (page.url or "") or PAGE_UNAVAILABLE_RE.search(frames_body_text(page)):
                print("  пряме посилання на дні народження недоступне, шукаю через головну сторінку...")
                goto_page(page, "https://www.facebook.com/", timeout=45000)
                time.sleep(2.0)
                if _click_birthdays_link_from_home(page):
                    time.sleep(2.0)
                if needs_login(page):
                    os.makedirs(FAIL_DIR, exist_ok=True)
                    login_shot = os.path.join(FAIL_DIR, "login_required.png")
                    try:
                        page.screenshot(path=login_shot)
                    except Exception:
                        login_shot = ""
                    return BotRunReport(
                        ok=False,
                        needs_login=True,
                        login_screenshot=login_shot,
                        error="Сесія Facebook не активна. Виконайте вхід через start_vnc_login.sh.",
                        duration_sec=int(time.time() - started),
                    )

            try:
                people = collect_people(page)
            except Exception as exc:
                return BotRunReport(
                    ok=False,
                    error=f"Не бачу список іменинників на сьогодні: {exc}",
                    duration_sec=int(time.time() - started),
                )

            state = load_sent()
            total_found = len(people)
            already_sent_count = 0
            pending: list[Person] = []
            skipped_names: list[str] = []
            results: list[PersonResult] = []

            for person in people:
                if already_sent(state, person):
                    already_sent_count += 1
                    continue
                person.greeting = resolve_first(person.first, overrides)
                if person.greeting is None:
                    skipped_names.append(person.name)
                    results.append(
                        PersonResult(
                            name=person.name,
                            vocative="",
                            gender="male",
                            gender_note="не вказана",
                            how="",
                            confidence="check",
                            status="skipped",
                            reason="без кириличного імені",
                        )
                    )
                else:
                    pending.append(person)

            notify(
                f"📋 Знайдено сьогодні: {total_found} "
                f"(вже привітано: {already_sent_count}, до роботи: {len(pending)})"
            )

            if not pending:
                return BotRunReport(
                    ok=True,
                    total_found=total_found,
                    already_sent_count=already_sent_count,
                    sent_count=0,
                    failed_count=0,
                    skipped_names=skipped_names,
                    results=results,
                    duration_sec=int(time.time() - started),
                )

            if dry_run:
                # Як у v4 show_plan: беремо весь список одразу зі сторінки іменинників без обходу профілів
                for person in pending:
                    results.append(
                        PersonResult(
                            name=person.name,
                            vocative=person.greeting.vocative,
                            gender=person.greeting.gender,
                            gender_note=person.greeting.how,
                            how=person.greeting.how,
                            confidence=person.greeting.confidence,
                            status="preview",
                        )
                    )
                return BotRunReport(
                    ok=True,
                    total_found=total_found,
                    already_sent_count=already_sent_count,
                    sent_count=0,
                    failed_count=0,
                    skipped_names=skipped_names,
                    results=results,
                    duration_sec=int(time.time() - started),
                )

            try:
                page.goto("about:blank", timeout=5000)
                time.sleep(2.5)
            except Exception:
                pass

            sent_count = 0
            failed_count = 0
            restricted_error = ""
            for idx, person in enumerate(pending, start=1):
                notify(
                    f"✍️ Вітаю {idx}/{len(pending)}: {person.name} "
                    f"({person.greeting.vocative})..."
                )
                sent_ok, reason, shot_path = send_one_detailed(
                    page,
                    person,
                    dry_run=False,
                    templates=templates,
                    pin_callback=effective_pin_cb,
                )
                if sent_ok:
                    remember_sent(state, person)
                    sent_count += 1
                    results.append(
                        PersonResult(
                            name=person.name,
                            vocative=person.greeting.vocative,
                            gender=person.fb_gender,
                            gender_note=person.fb_gender_note,
                            how=person.greeting.how,
                            confidence=person.greeting.confidence,
                            status="sent",
                        )
                    )
                else:
                    failed_count += 1
                    results.append(
                        PersonResult(
                            name=person.name,
                            vocative=person.greeting.vocative,
                            gender=person.fb_gender,
                            gender_note=person.fb_gender_note,
                            how=person.greeting.how,
                            confidence=person.greeting.confidence,
                            status="failed",
                            reason=reason,
                            screenshot_path=shot_path,
                        )
                    )
                    if "підтвердити особу" in (reason or "").lower():
                        restricted_error = reason
                        notify("⛔ Facebook попросив підтвердити особу — зупиняю розсилку для безпеки акаунта!")
                        break
                if idx < len(pending):
                    time.sleep(random.randint(6, 11))

            return BotRunReport(
                ok=not bool(restricted_error),
                error=restricted_error,
                total_found=total_found,
                already_sent_count=already_sent_count,
                sent_count=sent_count,
                failed_count=failed_count,
                skipped_names=skipped_names,
                results=results,
                duration_sec=int(time.time() - started),
            )
        finally:
            context.close()


def main(dry_run=False):
    templates = load_greetings(GREETINGS_FILE)
    print("Шаблони привітань завантажено з greetings.txt")

    try:
        from playwright.sync_api import sync_playwright
    except ModuleNotFoundError:
        print("Playwright не знайдено в поточному Python.")
        print("Встановіть playwright або запустіть з віртуального середовища.")
        return

    cleanup_chrome_locks()
    overrides = load_overrides()

    with sync_playwright() as p:
        context = launch_browser_context(p)
        try:
            page = get_single_page(context)
            page.set_default_timeout(20000)
            goto_page(page, "https://www.facebook.com", timeout=45000)
            time.sleep(1.5)
            if needs_login(page):
                if not ensure_logged_in(page, dry_run):
                    return
            else:
                print("Сесія Facebook вже є, продовжую.")
            close_extra_pages(page)
            if dry_run:
                print("Перевірка: повідомлення не відправляються.")

            if not open_birthdays_page(page, dry_run):
                return
            try:
                people = collect_people(page)
            except Exception as exc:
                if needs_login(page):
                    if not ensure_logged_in(page, dry_run):
                        return
                    close_extra_pages(page)
                    if not open_birthdays_page(page, dry_run):
                        return
                    try:
                        people = collect_people(page)
                    except Exception as exc2:
                        print("Не бачу список іменинників на сьогодні:", exc2)
                        return
                else:
                    print("Не бачу список іменинників на сьогодні:", exc)
                    return
            state = load_sent()
            pending = []
            skipped = []
            for person in people:
                if already_sent(state, person):
                    continue
                person.greeting = resolve_first(person.first, overrides)
                if person.greeting is None:
                    skipped.append(person)
                else:
                    pending.append(person)

            print(f"Знайдено сьогодні: {len(people)}. Ще не вітав: {len(pending) + len(skipped)}.")
            sendable = list(enumerate(pending, start=1))
            show_plan(sendable, skipped)
            targets = [person for _idx, person in sendable]
            if not targets:
                print("Нікого вітати.")
                return

            started = time.time()
            for idx, person in enumerate(targets, start=1):
                print(f"Пишу: {person.name}")
                sent_ok = send_one(page, person, dry_run=dry_run, templates=templates)
                if sent_ok and not dry_run:
                    remember_sent(state, person)
                if idx < len(targets):
                    time.sleep(random.randint(3, 5))
            spent = int(time.time() - started)
            print(f"Готово за {spent} с")
        finally:
            context.close()


def check_names():
    fails = 0

    def expect(first, vocative, gender, confidence):
        nonlocal fails
        greeting = resolve_first(first, {})
        if greeting is None:
            print(f"FAIL {first}: немає звертання")
            fails += 1
            return
        if greeting.vocative != vocative or greeting.gender != gender or greeting.confidence != confidence:
            print(
                f"FAIL {first}: {greeting.vocative}/{greeting.gender}/{greeting.confidence}"
                f" != {vocative}/{gender}/{confidence}"
            )
            fails += 1
        if LAT_RE.search(greeting.vocative) or LAT_RE.search(render(greeting)):
            print(f"FAIL {first}: латиниця в тексті")
            fails += 1

    cases = [
        ("Sergey", "Сергій", "male", "sure"),
        ("Serhii", "Сергій", "male", "sure"),
        ("Анастасія", "Настя", "female", "sure"),
        ("Anastasia", "Настя", "female", "sure"),
        ("Anastasiia", "Настя", "female", "sure"),
        ("Настя", "Настя", "female", "sure"),
        ("Yulia", "Юля", "female", "sure"),
        ("Юлия", "Юля", "female", "sure"),
        ("Юля", "Юля", "female", "sure"),
        ("Alexander", "Саша", "male", "sure"),
        ("Oleksandr", "Саша", "male", "sure"),
        ("Michael", "Міша", "male", "sure"),
        ("Christina", "Крістіно", "female", "sure"),
        ("Khrystyna", "Христино", "female", "sure"),
        ("Mykola", "Коля", "male", "sure"),
        ("Коля", "Коля", "male", "sure"),
        ("Ivan", "Іване", "male", "sure"),
        ("Nadia", "Надіє", "female", "sure"),
        ("Natalia", "Наташа", "female", "sure"),
        ("Oksana", "Оксано", "female", "sure"),
        ("Тетяна", "Таня", "female", "sure"),
        ("Олена", "Олена", "female", "sure"),
        ("Альона", "Альона", "female", "sure"),
        ("Alyona", "Альона", "female", "sure"),
        ("Nataly", "Наташа", "female", "sure"),
        ("Natali", "Наталі", "female", "sure"),
        ("Наталі", "Наталі", "female", "sure"),
        ("Natalie", "Наталі", "female", "sure"),
        ("Tatiana", "Таня", "female", "sure"),
        ("Constantin", "Костя", "male", "sure"),
        ("Nelly", "Неллі", "female", "sure"),
        ("Helen", "Олена", "female", "sure"),
        ("Margo", "Марго", "female", "sure"),
        ("Lili", "Лілі", "female", "sure"),
        ("Світлана", "Свєта", "female", "sure"),
        ("Ілля", "Ілле", "male", "sure"),
        ("Микита", "Микито", "male", "sure"),
        ("Марія", "Маша", "female", "sure"),
        ("Євген", "Женя", "male", "sure"),
        ("Софія", "Софіє", "female", "sure"),
        ("Вікторія", "Віка", "female", "sure"),
        ("Олег", "Олеже", "male", "sure"),
        ("Ігор", "Ігор", "male", "sure"),
        ("Петро", "Петре", "male", "sure"),
        ("Андрій", "Андрій", "male", "sure"),
        ("Andrii", "Андрій", "male", "sure"),
        ("Зеновій", "Зеновію", "male", "check"),
        ("Женя", "Женя", "female", "check"),
        ("Саша", "Саша", "female", "check"),
        ("John", "Джоне", "male", "sure"),
        ("Sarah", "Саро", "female", "sure"),
        ("James", "Джеймсе", "male", "sure"),
        ("David", "Девіде", "male", "sure"),
        ("Kate", "Кейт", "female", "sure"),
        ("Christopher", "Крістофере", "male", "sure"),
        ("Ann", "Аня", "female", "sure"),
        ("Ира", "Іра", "female", "sure"),
        ("Ira", "Іра", "female", "sure"),
        ("Валерій", "Валерію", "male", "sure"),
        ("Дима", "Діма", "male", "sure"),
        ("Вика", "Віка", "female", "sure"),
        ("Света", "Свєта", "female", "sure"),
        ("Катя", "Катя", "female", "sure"),
        # Regression cases for all 7 linguistic bug classes
        ("Слава", "Слава", "male", "sure"),
        ("Slava", "Слава", "male", "sure"),
        ("В'ячеслав", "Слава", "male", "sure"),
        ("Viacheslav", "Слава", "male", "sure"),
        ("Дар'я", "Даша", "female", "sure"),
        ("Дарʼя", "Даша", "female", "sure"),
        ("Яків", "Якове", "male", "sure"),
        ("Тиміш", "Тимоше", "male", "sure"),
        ("Сніжана", "Сніжано", "female", "sure"),
        ("Снежана", "Сніжано", "female", "sure"),
        ("Джо", "Джо", "male", "check"),
        ("Генрі", "Генрі", "male", "check"),
        ("Мері", "Мері", "female", "check"),
        ("Ніколь", "Ніколь", "female", "sure"),
        ("Yegor", "Єгоре", "male", "sure"),
        ("Georgiy", "Георгію", "male", "sure"),
        ("Lesia", "Лесю", "female", "sure"),
        ("Хома", "Хомо", "male", "sure"),
        ("Вася", "Васю", "male", "sure"),
        ("Ноа", "Ноа", "male", "sure"),
    ]
    for first, vocative, gender, confidence in cases:
        expect(first, vocative, gender, confidence)

    quinn = resolve_first("Quinn", {})
    if quinn is None or not is_cyrillic_name(quinn.vocative) or quinn.confidence != "sure":
        print(f"FAIL Quinn: {quinn}")
        fails += 1
    if resolve_first("Christina", {}).gender != "female":
        fails += 1

    for lemma, entry in LEXICON.items():
        said = spoken_form(entry)
        if not is_cyrillic_name(said):
            print(f"FAIL словник {lemma}: {said}")
            fails += 1
    for src, lemma in ALIASES.items():
        if lemma not in LEXICON:
            print(f"FAIL alias {src} → {lemma}")
            fails += 1

    male = render(resolve_first("Sergey", {}))
    female = render(resolve_first("Анастасія", {}))
    if not male.startswith("Сергій, з твоїм днем "):
        print("FAIL чоловічий текст")
        fails += 1
    if not female.startswith("Настя, з твоїм днем!"):
        print("FAIL жіночий текст")
        fails += 1
    anastasia = resolve_first("Анастасія", {})
    if "з твоїм днем!" in render(anastasia, "male").split("\n")[0]:
        print("FAIL без статі в профілі має йти чоловічий текст")
        fails += 1
    if not render(anastasia, "female").startswith("Настя, з твоїм днем!"):
        print("FAIL жіноча стать з профілю")
        fails += 1

    yulia = Person(
        name="Юлия Николаева",
        first="Юлия",
        profile_url="https://www.facebook.com/yulia.nikolaeva",
        key="user:yulia.nikolaeva",
        greeting=resolve_first("Юлия", {}),
    )
    if fallback_gender(yulia) != ("female", "за ім'ям (словник)"):
        print("FAIL fallback_gender Юлия")
        fails += 1
    ira = Person(
        name="Ира Григорецкая",
        first="Ира",
        profile_url="https://www.facebook.com/ira.grigoretskaya",
        key="user:ira.grigoretskaya",
        greeting=resolve_first("Ира", {}),
    )
    if fallback_gender(ira) != ("female", "за ім'ям (словник)"):
        print("FAIL fallback_gender Ира")
        fails += 1
    zhenya = Person(
        name="Женя Коваль",
        first="Женя",
        profile_url="https://www.facebook.com/zhenya.koval",
        key="user:zhenya.koval",
        greeting=resolve_first("Женя", {}),
    )
    if fallback_gender(zhenya) != ("male", "не вказана"):
        print("FAIL fallback_gender Женя")
        fails += 1

    # Перевірки parse_greetings_text та load_greetings
    valid_raw = (
        "# Коментар до першої секції\n\n"
        "[ЧОЛОВІКИ]\n"
        "Привіт, {name}!\n"
        "Чоловічий текст.\n\n"
        "[ЖІНКИ]\n"
        "Вітаю, {name}!\n"
        "Жіночий текст.\n"
    )
    m_tpl, f_tpl = parse_greetings_text(valid_raw)
    if m_tpl != "Привіт, {name}!\nЧоловічий текст." or f_tpl != "Вітаю, {name}!\nЖіночий текст.":
        print("FAIL parse_greetings_text валідний файл")
        fails += 1

    bom_crlf_raw = (
        "\ufeff  [ чоловіки ]  \r\n"
        "Привіт, {name}!\r\n"
        "\r\n"
        "  [ жінки ]  \r\n"
        "Вітаю, {name}!\r\n"
    )
    m_bom, f_bom = parse_greetings_text(bom_crlf_raw)
    if m_bom != "Привіт, {name}!" or f_bom != "Вітаю, {name}!":
        print("FAIL parse_greetings_text BOM та CRLF")
        fails += 1

    reversed_raw = "[ЖІНКИ]\nЖіночий {name}\n\n[ЧОЛОВІКИ]\nЧоловічий {name}\n"
    m_rev, f_rev = parse_greetings_text(reversed_raw)
    if m_rev != "Чоловічий {name}" or f_rev != "Жіночий {name}":
        print("FAIL parse_greetings_text зворотний порядок секцій")
        fails += 1

    invalid_cases = [
        ("без {name}", "[ЧОЛОВІКИ]\nБез імені\n[ЖІНКИ]\nВітаю, {name}\n"),
        ("без [ЖІНКИ]", "[ЧОЛОВІКИ]\nВітаю, {name}\n"),
        ("дублікат [ЧОЛОВІКИ]", "[ЧОЛОВІКИ]\nА {name}\n[ЧОЛОВІКИ]\nБ {name}\n[ЖІНКИ]\nВ {name}\n"),
        ("невідомий плейсхолдер", "[ЧОЛОВІКИ]\n{name} {wrong}\n[ЖІНКИ]\n{name}\n"),
    ]
    for label, bad_raw in invalid_cases:
        try:
            parse_greetings_text(bad_raw)
            print(f"FAIL parse_greetings_text не впіймав помилку: {label}")
            fails += 1
        except ValueError:
            pass

    try:
        loaded_templates = load_greetings(GREETINGS_FILE)
        rendered_m = render(resolve_first("Sergey", {}), "male", templates=loaded_templates)
        rendered_f = render(resolve_first("Анастасія", {}), "female", templates=loaded_templates)
        if not rendered_m.startswith("Сергій, з твоїм днем "):
            print("FAIL load_greetings чоловічий рендер")
            fails += 1
        if not rendered_f.startswith("Настя, з твоїм днем!"):
            print("FAIL load_greetings жіночий рендер")
            fails += 1
    except Exception as exc:
        print(f"FAIL load_greetings({GREETINGS_FILE}): {exc}")
        fails += 1

    # Перевірки save_greetings (у тимчасовий файл у /tmp)
    tmp_root = "/tmp" if os.path.isdir("/tmp") else tempfile.gettempdir()
    with tempfile.TemporaryDirectory(dir=tmp_root) as tmp_dir:
        tmp_greetings = os.path.join(tmp_dir, "greetings.txt")
        saved_m, saved_f = save_greetings(
            "  Привіт, {name}!\nГарного дня!  ",
            "  Вітаю, {name}!\nКвітни!  ",
            path=tmp_greetings,
        )
        if saved_m != "Привіт, {name}!\nГарного дня!" or saved_f != "Вітаю, {name}!\nКвітни!":
            print("FAIL save_greetings повернув некоректні шаблони")
            fails += 1
        if os.path.exists(tmp_greetings + ".tmp"):
            print("FAIL save_greetings лишив тимчасовий файл .tmp")
            fails += 1
        reloaded_m, reloaded_f = load_greetings(tmp_greetings)
        if (reloaded_m, reloaded_f) != (saved_m, saved_f):
            print("FAIL save_greetings / load_greetings не збігаються")
            fails += 1

        for bad_label, bad_male, bad_female in (
            ("порожній чоловічий", "   ", "Вітаю, {name}!"),
            ("немає {name}", "Привіт!", "Вітаю, {name}!"),
            ("биті дужки", "Привіт, {name} {foo}!", "Вітаю, {name}!"),
        ):
            try:
                save_greetings(bad_male, bad_female, path=tmp_greetings)
                print(f"FAIL save_greetings пропустив помилку: {bad_label}")
                fails += 1
            except ValueError:
                pass
        after_bad_m, after_bad_f = load_greetings(tmp_greetings)
        if (after_bad_m, after_bad_f) != (saved_m, saved_f):
            print("FAIL save_greetings зіпсував файл при невалідних даних")
            fails += 1

    # Перевірки BotRunReport та PersonResult
    p_res = PersonResult(
        name="Сергій Коваленко",
        vocative="Серьожо",
        gender="male",
        gender_note="з профілю",
        how="словник",
        confidence="sure",
        status="sent",
    )
    if p_res.reason != "" or p_res.screenshot_path != "":
        print("FAIL PersonResult дефолтні поля")
        fails += 1
    rep_a = BotRunReport(ok=True, total_found=2, sent_count=1, results=[p_res], skipped_names=["John"])
    rep_b = BotRunReport(ok=False, needs_login=True, error="login")
    if rep_a.results is rep_b.results or rep_a.skipped_names is rep_b.skipped_names:
        print("FAIL BotRunReport спільні default_factory списки")
        fails += 1
    if rep_b.results or rep_b.skipped_names or not rep_b.needs_login:
        print("FAIL BotRunReport початкові значення")
        fails += 1
    if try_submit_pin(None, "abc"):
        print("FAIL try_submit_pin прийняв нецифровий рядок")
        fails += 1

    gender_samples = [
        ("Стать\nЖінка", "female"),
        ("Gender\nFemale", "female"),
        ("Gender: Female", "female"),
        ("Пол\nЖенщина", "female"),
        ("Стать\nЧоловік", "male"),
        ("Стать\nЧоловіча", "male"),
        ("Стать\nЖіноча", "female"),
        ("Gender\nMale", "male"),
        ("Пол\nМужчина", "male"),
        ("Стать\nНебінарна", None),
        ("Про себе\nлюблю слово стать у тексті", None),
        ("", None),
    ]
    for sample, expected in gender_samples:
        got = parse_gender_from_about(sample)
        if got != expected:
            print(f"FAIL стать {sample!r}: {got} != {expected}")
            fails += 1

    samples = [
        ("https://www.facebook.com/sergey.kovalenko?ref=1", "user:sergey.kovalenko"),
        ("/profile.php?id=643316551912794", "id:643316551912794"),
        ("https://www.facebook.com/people/Anastasia-Khalevska/100001/", "id:100001"),
        ("https://www.facebook.com/messages/t/123", None),
        ("https://www.facebook.com/events/birthdays/", None),
    ]
    for href, key in samples:
        parsed = parse_profile(href)
        got = parsed[1] if parsed else None
        if got != key:
            print(f"FAIL url {href}: {got} != {key}")
            fails += 1

    dasha = Person(
        name="Даша Панченко",
        first="Даша",
        profile_url="https://www.facebook.com/profile.php?id=100022766205271",
        key="id:100022766205271",
    )
    if "sk=" in about_url(dasha) or "100022766205271" not in about_url(dasha):
        print("FAIL about id веде на вкладку залогіненого")
        fails += 1
    if profile_url_matches("https://www.facebook.com/O.Nagorniy/directory_personal_details", dasha):
        print("FAIL моя сторінка збіглась із Дашею")
        fails += 1
    if not profile_url_matches("https://www.facebook.com/profile.php?id=100022766205271", dasha):
        print("FAIL чистий id Даші не збігся")
        fails += 1
    nastya = Person(
        name="Настя Рейн",
        first="Настя",
        profile_url="https://www.facebook.com/NansyRein",
        key="user:nansyrein",
    )
    if not profile_url_matches("https://www.facebook.com/NansyRein/directory_contact_info", nastya):
        print("FAIL сторінка Насті не збіглась")
        fails += 1

    held = "Настю, з твоїм днем! 🥳\nБажаю, щоб цей рік був про тебе"
    if outgoing_marker(held) != "Настю, з твоїм днем":
        print("FAIL маркер Анастасії", outgoing_marker(held))
        fails += 1
    dasha_text = "Дашо, з твоїм днем 🥳\nБажаю, щоб цей рік приніс більше хороших людей"
    if outgoing_marker(dasha_text) != "Дашо, з твоїм днем":
        print("FAIL маркер Даші", outgoing_marker(dasha_text))
        fails += 1
    if delivery_confirmed(held, held, True):
        print("FAIL текст ще в полі, а відправка вже підтверджена")
        fails += 1
    if delivery_confirmed(held + "\n", held, True):
        print("FAIL зайвий перенос після Enter прийнято за відправку")
        fails += 1
    if delivery_confirmed("", held, False):
        print("FAIL порожнє поле без рядка в списку чатів")
        fails += 1
    if not delivery_confirmed("Aa", held, True):
        print("FAIL очищене поле і рядок у списку чатів")
        fails += 1
    if not delivery_confirmed("Aa", held, True, on_thread=False):
        print("FAIL рядок у списку чатів не підтвердив віджет")
        fails += 1
    namesakes = [
        "Андрій Литовченко\nandrijlitovcenko",
        "Андрій Литовченко\nЖиве у Київ",
        "Андрій Литовченко\nНавчався у КНУТД",
    ]
    if unique_match(namesakes, "Андрій Литовченко") is not None:
        print("FAIL кілька Андріїв прийнято за одну людину")
        fails += 1
    if not is_locked_banner("Andrew can't access this chat yet"):
        print("FAIL не впізнав заблокований чат")
        fails += 1
    if not is_locked_banner("Irina can't access this chat yet. You'll be able to send messages when Irina next logs into Messenger."):
        print("FAIL не впізнав чат Ірини")
        fails += 1
    if is_locked_banner("Лєно, з твоїм днем"):
        print("FAIL привітання прийняте за заблокований чат")
        fails += 1
    if not is_restricted_banner("Подтвердить личность, чтобы отправлять сообщения"):
        print("FAIL не впізнав обмеження підтвердження особи")
        fails += 1
    if unique_match(["Андрій Литовченко"], "Андрій Литовченко") != "Андрій Литовченко":
        print("FAIL єдиний збіг у «Кому» відкинуто")
        fails += 1
    if is_send_button("Надіслати вподобайку") or is_send_button("Send a like"):
        print("FAIL лайк прийнято за кнопку відправки")
        fails += 1
    if not is_send_button("Надіслати"):
        print("FAIL кнопка «Надіслати» відкинута")
        fails += 1
    if not is_send_button("Отправить") or is_send_button("Нравится"):
        print("FAIL російські кнопки відправки/лайку")
        fails += 1
    if not SEARCH_RE.search("Поиск на Facebook"):
        print("FAIL російський пошук")
        fails += 1
    if "Сообщение" not in MESSAGE_BUTTON_NAMES:
        print("FAIL відсутня кнопка «Сообщение»")
        fails += 1
    if not GOOD_COMPOSER_RE.search("Сообщение") or not GOOD_COMPOSER_RE.search("Сообщение Aa"):
        print("FAIL GOOD_COMPOSER_RE не розпізнав Сообщение")
        fails += 1
    if not BAD_COMPOSER_RE.search("Напишите комментарий…") or not BAD_COMPOSER_RE.search("Напишіть коментар..."):
        print("FAIL BAD_COMPOSER_RE не відсіяв поле коментарів")
        fails += 1
    if not BAD_COMPOSER_RE.search("Комментировать как Anastasiia Patalakha") or not BAD_COMPOSER_RE.search("Коментувати як Олена"):
        print("FAIL BAD_COMPOSER_RE не відсіяв Комментировать/Коментувати")
        fails += 1
    if option_matches("Даша", "Даша Панченко"):
        print("FAIL у «Кому» вистачило самого імені")
        fails += 1
    if not option_matches("Даша Панченко", "Даша Панченко"):
        print("FAIL повне ім'я не збіглось у «Кому»")
        fails += 1
    if not option_matches("Анастасія Терещук", "Анастасія Терещук"):
        print("FAIL Анастасія не збіглась у «Кому»")
        fails += 1

    if good_display_name("Написати повідомлення"):
        print("FAIL кнопка пройшла як ім'я")
        fails += 1
    if not good_display_name("Анастасія Халецька"):
        print("FAIL нормальне ім'я відсіяне")
        fails += 1
    for status_word in ("Отправка", "Надсилання", "Sending"):
        if not SENDING_STATUS_RE.search(status_word):
            print(f"FAIL SENDING_STATUS_RE не впізнав {status_word}")
            fails += 1
    if SENDING_STATUS_RE.search("Настю, з твоїм днем! Бажаю гарного дня"):
        print("FAIL SENDING_STATUS_RE спрацював на звичайному тексті")
        fails += 1
    for close_label in (
        "Закрити чат",
        "Закрыть чат",
        "Close chat",
        "Закрити вкладку",
        "Закрыть вкладку",
        "Close tab",
    ):
        if not CLOSE_CHAT_RE.search(close_label):
            print(f"FAIL CLOSE_CHAT_RE не впізнав {close_label}")
            fails += 1
    if CLOSE_CHAT_RE.search("Закрити"):
        print("FAIL CLOSE_CHAT_RE спрацював на загальному «Закрити»")
        fails += 1
    for login_url in (
        "https://www.facebook.com/login/?next=%2Fevents%2F",
        "https://www.facebook.com/two_step_verification/two_factor/?encrypted_context=ABC",
        "https://www.facebook.com/checkpoint/",
    ):
        if not LOGIN_URL_RE.search(login_url):
            print(f"FAIL LOGIN_URL_RE не впізнав {login_url}")
            fails += 1
    if LOGIN_URL_RE.search("https://www.facebook.com/events/birthdays/"):
        print("FAIL LOGIN_URL_RE спрацював на сторінці іменинників")
        fails += 1
    for unavail_txt in ("Ця сторінка недоступна", "This page isn't available"):
        if not PAGE_UNAVAILABLE_RE.search(unavail_txt):
            print(f"FAIL PAGE_UNAVAILABLE_RE не впізнав {unavail_txt}")
            fails += 1
    if PAGE_UNAVAILABLE_RE.search("Сьогоднішні дні народження"):
        print("FAIL PAGE_UNAVAILABLE_RE спрацював на нормальному заголовку")
        fails += 1

    if fails:
        print(f"{fails} failed")
        return 1
    print(f"ok, {len(cases)} імен")
    return 0


if __name__ == "__main__":
    setup_console()
    if "--check" in sys.argv:
        raise SystemExit(check_names())
    exit_code = 0
    try:
        main(dry_run="--dry-run" in sys.argv)
    except Exception as exc:
        print(f"\nПомилка: {exc}")
        exit_code = 1
    if exit_code:
        raise SystemExit(exit_code)
