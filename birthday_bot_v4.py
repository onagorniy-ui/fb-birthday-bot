"""Вітання з днем народження у Facebook.

Звертання завжди кирилицею. Відоме ім'я береться зі словника
вже в кличному відмінку. Латиницю, якої немає в словнику,
перекладаємо українською і теж вітаємо.
Текст чоловічий чи жіночий береться зі статі в профілі Facebook.
Якщо стать не вказана, йде чоловіче привітання.
У чат Enter натискається лише після того, як текст прочитано з поля.
"""

import json
import os
import random
import re
import sys
import time
from dataclasses import dataclass
from datetime import date
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))
SENT_FILE = os.path.join(ROOT, "sent_today.json")
OVERRIDES_FILE = os.path.join(ROOT, "name_overrides.json")
PROFILE_DIR = os.path.join(ROOT, "fb_profile")
FAIL_DIR = os.path.join(ROOT, "fail_shots")

message_male = """{name}, з твоїм днем 🥳
Бажаю, щоб цей рік приніс більше хороших людей, сильних ідей і саме твоїх моментів 😎
Нехай справи рухаються вперед, а життя не забуває приємно дивувати.
Файного тобі року 🚀"""

message_female = """{name}, з твоїм днем! 🥳
Бажаю, щоб цей рік був про тебе 🦋.
Більше приємних зустрічей, красивих моментів і спонтанних «а чому б і так!» ✨
Нехай буде багато приводів посміхатися і жити так, як тобі подобається ❤️"""

# lemma: (стать, офіційне звертання, дружнє або None)
# У текст іде дружнє, якщо воно є. Обидва варіанти — кирилиця.
LEXICON = {
    "олександр": ("male", "Олександре", "Сашо"),
    "олексій": ("male", "Олексію", "Льошо"),
    "андрій": ("male", "Андрію", None),
    "дмитро": ("male", "Дмитре", "Дімо"),
    "микола": ("male", "Миколо", "Колю"),
    "михайло": ("male", "Михайле", "Мішо"),
    "володимир": ("male", "Володимире", "Вово"),
    "сергій": ("male", "Сергію", "Серьожо"),
    "іван": ("male", "Іване", "Ваню"),
    "роман": ("male", "Романе", "Ромо"),
    "максим": ("male", "Максиме", "Максе"),
    "євген": ("male", "Євгене", "Женю"),
    "олег": ("male", "Олегу", None),
    "петро": ("male", "Петре", None),
    "василь": ("male", "Василю", None),
    "ігор": ("male", "Ігоре", None),
    "тарас": ("male", "Тарасе", None),
    "богдан": ("male", "Богдане", None),
    "назар": ("male", "Назаре", None),
    "артем": ("male", "Артеме", None),
    "денис": ("male", "Денисе", None),
    "віталій": ("male", "Віталію", None),
    "юрій": ("male", "Юрію", "Юро"),
    "павло": ("male", "Павле", "Пашо"),
    "анатолій": ("male", "Анатолію", "Толю"),
    "валентин": ("male", "Валентине", None),
    "григорій": ("male", "Григорію", "Гришо"),
    "костянтин": ("male", "Костянтине", "Костю"),
    "станіслав": ("male", "Станіславе", "Стасе"),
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
    "владислав": ("male", "Владиславе", None),
    "борис": ("male", "Борисе", None),
    "гліб": ("male", "Глібе", None),
    "тимофій": ("male", "Тимофію", "Тимо"),
    "захар": ("male", "Захаре", None),
    "пилип": ("male", "Пилипе", None),
    "семен": ("male", "Семене", None),
    "марко": ("male", "Марку", None),
    "юлія": ("female", "Юліє", "Юлю"),
    "олена": ("female", "Олено", "Лєно"),
    "наталія": ("female", "Наталіє", "Наташо"),
    "наталя": ("female", "Наталю", None),
    "тетяна": ("female", "Тетяно", "Таню"),
    "катерина": ("female", "Катерино", "Катю"),
    "анастасія": ("female", "Анастасіє", "Настю"),
    "марія": ("female", "Маріє", "Машо"),
    "надія": ("female", "Надіє", "Надю"),
    "ірина": ("female", "Ірино", "Іро"),
    "світлана": ("female", "Світлано", "Свєто"),
    "анна": ("female", "Анно", "Аню"),
    "ганна": ("female", "Ганно", None),
    "яна": ("female", "Яно", None),
    "ольга": ("female", "Ольго", "Олю"),
    "оксана": ("female", "Оксано", None),
    "дарія": ("female", "Даріє", "Дашо"),
    "софія": ("female", "Софіє", None),
    "вікторія": ("female", "Вікторіє", "Віко"),
    "аліна": ("female", "Аліно", None),
    "поліна": ("female", "Поліно", None),
    "крістіна": ("female", "Крістіно", None),
    "христина": ("female", "Христино", None),
    "аліса": ("female", "Алісо", None),
    "валерія": ("female", "Валеріє", "Леро"),
    "євгенія": ("female", "Євгеніє", "Женю"),
    "галина": ("female", "Галино", "Галю"),
    "людмила": ("female", "Людмило", "Людо"),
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
    "олександра": ("female", "Олександро", "Сашо"),
    "дарина": ("female", "Дарино", None),
    "антоніна": ("female", "Антоніно", None),
    "зоряна": ("female", "Зоряно", None),
    "лілія": ("female", "Ліліє", None),
    "марина": ("female", "Марино", None),
    "снежана": ("female", "Снежано", None),
    "ксенія": ("female", "Ксеніє", None),
    "емілія": ("female", "Еміліє", None),
}

# Латиниця, російське написання і зменшувальні, якими люди підписані у Facebook.
ALIAS_GROUPS = {
    "олександр": ["oleksandr", "oleksander", "alexander", "alexandr", "александр"],
    "сергій": ["sergey", "serhii", "sergiy", "sergei", "сергей"],
    "олексій": ["alexey", "alexei", "oleksii", "oleksiy", "алексей", "льоша"],
    "андрій": ["andrey", "andrei", "andrii", "andriy", "андрей"],
    "дмитро": ["dmitry", "dmitri", "dmytro", "dmitriy", "дмитрий", "діма"],
    "микола": ["nikolay", "nikolai", "mykola", "миколай", "николай", "коля"],
    "михайло": ["mykhailo", "mikhail", "michael", "михаил", "міша"],
    "володимир": ["volodymyr", "vladimir", "volodimir", "владимир", "вова"],
    "іван": ["ivan", "ваня"],
    "роман": ["roman", "рома"],
    "максим": ["maxim", "maksym", "maksim", "макс"],
    "євген": ["yevhen", "evgen", "evgeny", "евгений"],
    "євгенія": ["yevheniia", "evgenia", "евгения"],
    "олег": ["oleg", "oleh"],
    "петро": ["petro", "petr", "пётр", "петр"],
    "василь": ["vasyl", "vasiliy", "vasily", "василий"],
    "ігор": ["igor", "ihor"],
    "тарас": ["taras"],
    "богдан": ["bohdan", "bogdan"],
    "назар": ["nazar"],
    "артем": ["artem", "artyom", "артём"],
    "денис": ["denys", "denis"],
    "віталій": ["vitalii", "vitaliy", "vitaly", "виталий"],
    "юрій": ["yuriy", "yuri", "yurii", "юра"],
    "павло": ["pavlo", "pavel", "паша"],
    "анатолій": ["anatoliy", "anatolii", "анатолий", "толя"],
    "григорій": ["hryhorii", "grigory", "григорий", "гриша"],
    "костянтин": ["kostiantyn", "konstantin", "константин", "костя"],
    "станіслав": ["stanislav", "стас"],
    "руслан": ["ruslan"],
    "вадим": ["vadym", "vadim"],
    "кирило": ["kyrylo", "kirill", "кирилл"],
    "остап": ["ostap"],
    "ілля": ["ilya", "illia", "илья"],
    "микита": ["mykyta", "nikita", "никита"],
    "данило": ["danylo", "danilo", "данила"],
    "федір": ["fedor", "fedir", "фёдор", "федор"],
    "степан": ["stepan"],
    "ярослав": ["yaroslav"],
    "владислав": ["vladyslav", "vladislav"],
    "борис": ["borys", "boris"],
    "гліб": ["hlib", "gleb"],
    "тимофій": ["tymofii", "timofey", "тима"],
    "захар": ["zakhar"],
    "пилип": ["pylyp", "filipp"],
    "семен": ["semen"],
    "марко": ["marko"],
    "юлія": ["yulia", "yuliia", "yuliya", "julia", "юлия", "юля"],
    "олена": ["elena", "olena", "yelena", "елена", "алёна", "алена", "лєна", "лена"],
    "наталія": ["natalia", "nataliya", "nataliia", "natalya", "наталья", "наталия"],
    "наталя": ["natalka"],
    "тетяна": ["tatyana", "tetiana", "tetyana", "татьяна", "таня"],
    "катерина": ["kateryna", "katerina", "ekaterina", "catherine", "екатерина", "катя", "katya", "katia"],
    "анастасія": ["anastasia", "anastasiia", "anastasiya", "анастасия", "настя", "nastya", "nastia"],
    "марія": ["maria", "mariia", "mariya", "мария", "маша"],
    "надія": ["nadia", "nadya", "nadiya", "nadiia", "надя"],
    "ірина": ["iryna", "irina", "ирина", "іра"],
    "світлана": ["svitlana", "svetlana", "светлана", "свєта"],
    "анна": ["anna", "аня"],
    "ганна": ["hanna"],
    "яна": ["yana"],
    "ольга": ["olha", "olga", "оля"],
    "оксана": ["oksana"],
    "дарія": ["daria", "dariia", "dariya", "darya", "дарья", "даша"],
    "софія": ["sofia", "sofiia", "sophia", "софия"],
    "вікторія": ["victoria", "viktoriia", "viktoria", "viktoriya", "виктория", "віка"],
    "аліна": ["alina"],
    "поліна": ["polina"],
    "крістіна": ["christina", "kristina"],
    "христина": ["khrystyna", "chrystyna"],
    "аліса": ["alisa", "alice"],
    "валерія": ["valeria", "valeriya", "лера"],
    "галина": ["halyna", "galina", "галя"],
    "людмила": ["liudmyla", "lyudmila", "ludmila", "люда"],
    "лариса": ["larysa", "larisa"],
    "олеся": ["olesia", "olesya"],
    "діана": ["diana"],
    "вероніка": ["veronika"],
    "каріна": ["karina"],
    "ангеліна": ["angelina"],
    "злата": ["zlata"],
    "соломія": ["solomiia", "solomiya"],
    "мілана": ["milana"],
    "уляна": ["uliana", "ulyana"],
    "богдана": ["bohdana"],
    "влада": ["vlada"],
    "віра": ["vira"],
    "любов": ["liubov", "lyubov"],
    "ніна": ["nina"],
    "тамара": ["tamara"],
    "жанна": ["zhanna"],
    "інна": ["inna"],
    "ярослава": ["yaroslava"],
    "маргарита": ["margarita"],
    "олександра": ["oleksandra", "alexandra"],
    "дарина": ["darina", "daryna"],
    "антоніна": ["antonina"],
    "зоряна": ["zoriana"],
    "лілія": ["liliia", "liliya"],
    "марина": ["maryna", "marina"],
    "снежана": ["snezhana"],
    "ксенія": ["kseniia", "ksenia", "ксения"],
    "емілія": ["emiliia", "emilia"],
}

# Короткі імена, з яких не визначити стать. Самі не відправляються.
UNSURE_FIRST = {"женя", "саша", "валя", "шура"}

MASCULINE_A_YA = {
    "микола",
    "кузьма",
    "лука",
    "сава",
    "фома",
    "микита",
    "никита",
    "данила",
    "ілля",
    "илья",
}

CYR_RE = re.compile(r"^[А-Яа-яІіЇїЄєҐґ'’\-]+$")
LAT_RE = re.compile(r"[A-Za-z]")
CHOICE_RE = re.compile(r"^([+-])(\d+)([mfMF])?$")

MULTI = [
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
SINGLES = {
    "a": "а",
    "b": "б",
    "v": "в",
    "h": "г",
    "g": "ґ",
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
}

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
    r"mutual|спільн|birthday|народжен|повідом|message|написат|see all|інші|others|wrote|story|історі",
    re.I,
)
GATE_RE = re.compile(
    r"продовжити|продолжить|\bcontinue\b|відкрити чат|open chat|почати чат",
    re.I,
)
PIN_RE = re.compile(r"PIN-код|пін-код|Enter your PIN|введіть PIN|введи PIN", re.I)
SEARCH_RE = re.compile(r"пошук|search|шукати", re.I)
COMPOSER_SELECTORS = [
    'div[aria-label="Повідомлення"][contenteditable="true"]',
    'div[aria-label="Message"][contenteditable="true"]',
    'div[aria-label="Написать сообщение"][contenteditable="true"]',
    'div[aria-placeholder="Aa"][contenteditable="true"]',
    'div[contenteditable="true"][role="textbox"]',
]
HEADER_GENERIC = {
    "messenger",
    "facebook",
    "чати",
    "chats",
    "повідомлення",
    "messages",
    "вхідні",
    "inbox",
    "переписка",
}


def _aliases():
    out = {}
    for lemma, names in ALIAS_GROUPS.items():
        out[lemma] = lemma
        for name in names:
            out[name.lower()] = lemma
    return out


ALIASES = _aliases()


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


def cap_name(name):
    parts = []
    for chunk in name.split("-"):
        if not chunk:
            parts.append(chunk)
            continue
        parts.append(chunk[0].upper() + chunk[1:])
    return "-".join(parts)


def is_cyrillic_name(name):
    return bool(name) and bool(CYR_RE.fullmatch(name)) and not LAT_RE.search(name)


def spoken_form(entry):
    _gender, formal, friendly = entry
    return friendly or formal


def guess_gender(name):
    key = name.lower()
    if key in MASCULINE_A_YA:
        return "male"
    if key.endswith(("а", "я")):
        return "female"
    return "male"


def vocative_by_rules(name, gender):
    if gender == "female":
        if name.endswith("ія"):
            return name[:-2] + "іє"
        if (
            name.endswith("я")
            and len(name) >= 2
            and len(name) <= 6
            and name[-2].lower() not in "аеєиіїоуюя"
        ):
            return name[:-1] + "ю"
        if name.endswith("я"):
            return name[:-1] + "е"
        if name.endswith("а"):
            return name[:-1] + "о"
        if name.lower() == "любов":
            return "Любове"
        return name
    if name.endswith("й"):
        return name[:-1] + "ю"
    if name.endswith("ь"):
        return name[:-1] + "ю"
    if name.endswith("я"):
        return name[:-1] + "е"
    if name.endswith("а"):
        return name[:-1] + "о"
    if name.endswith("о"):
        if len(name) >= 2 and name[-2].lower() in "гкх":
            return name[:-1] + "у"
        return name[:-1] + "е"
    if name[-1].lower() in "гкх":
        return name + "у"
    return name + "е"


def grammar_greeting(name, how, gender=None, confidence="check"):
    pretty = cap_name(name)
    gender = gender or guess_gender(pretty)
    vocative = vocative_by_rules(pretty, gender)
    if not is_cyrillic_name(vocative):
        return None
    if pretty.lower() in UNSURE_FIRST:
        confidence = "check"
    return Greeting(vocative, gender, confidence, how)


# Англійські імена, які ліпше перекласти готовим українським відповідником.
EN_NAMES = {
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

FEMALE_LATIN = {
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

EN_MULTI = [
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
EN_SINGLE = {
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


def latin_gender(name):
    key = name.lower()
    if key in FEMALE_LATIN or key.endswith(("a", "ia", "ie")):
        return "female"
    return "male"


def translate_latin(name):
    key = name.lower().replace("’", "'").replace("'", "")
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


def greeting_from_ukrainian(name, how, gender=None, confidence="sure"):
    lemma = ALIASES.get(name.lower())
    if lemma is None and name.lower() in LEXICON:
        lemma = name.lower()
    if lemma in LEXICON:
        lex_gender, formal, friendly = LEXICON[lemma]
        said = friendly or formal
        if is_cyrillic_name(said):
            return Greeting(said, lex_gender, "sure", "словник")
    return grammar_greeting(name, how, gender=gender, confidence=confidence)


def latin_to_cyr(name):
    raw = name.lower().replace("’", "'").replace("'", "")
    if raw.endswith("ia") and not raw.endswith("iia"):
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


def resolve_first(first, overrides=None):
    raw = first.strip(".,!?:;«»\"'").replace("’", "'")
    key = raw.lower()
    learned = overrides if overrides is not None else {}
    if key in learned:
        item = learned[key]
        return Greeting(item["vocative"], item["gender"], "sure", "запам'ятано")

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
        english = key in EN_NAMES or re.search(r"[jwxqc]|ck|th|ph", key)
        if not english:
            cyr_guess = latin_to_cyr(raw)
            if cyr_guess:
                lk = cyr_guess.lower()
                lemma = ALIASES.get(lk)
                if lemma is None and lk in LEXICON:
                    lemma = lk
                if lemma is None:
                    return greeting_from_ukrainian(
                        cyr_guess, "переклад", gender=latin_gender(key), confidence="sure"
                    )
        if lemma is None:
            translated = translate_latin(raw)
            if translated:
                return greeting_from_ukrainian(
                    translated, "переклад", gender=latin_gender(key), confidence="sure"
                )
    if lemma in LEXICON:
        gender, formal, friendly = LEXICON[lemma]
        said = friendly or formal
        if not is_cyrillic_name(said):
            return None
        confidence = "check" if key in UNSURE_FIRST else "sure"
        return Greeting(said, gender, confidence, "словник")
    return None


def render(greeting, gender=None):
    if not is_cyrillic_name(greeting.vocative):
        raise RuntimeError(f"звертання не кирилицею: {greeting.vocative}")
    chosen = greeting.gender if gender is None else gender
    template = message_female if chosen == "female" else message_male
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


def about_url(person):
    if person.key.startswith("id:"):
        return (
            "https://www.facebook.com/profile.php?id="
            f"{person.key[3:]}&sk=about_contact_and_basic_info"
        )
    username = person.profile_url.rstrip("/").split("/")[-1]
    return f"https://www.facebook.com/{username}/about_contact_and_basic_info"


def apply_gender_from_page(page, person):
    """Читає стать з уже відкритої сторінки профілю. Якщо поля немає — чоловіче."""
    try:
        text = page.locator('[role="main"]').inner_text(timeout=5000)
    except Exception:
        text = ""
    found = parse_gender_from_about(text)
    if found in ("female", "male"):
        person.fb_gender, person.fb_gender_note = found, "з профілю"
    else:
        person.fb_gender, person.fb_gender_note = "male", "не вказана"


def needs_login(page):
    if re.search(r"login|checkpoint", page.url):
        return True
    try:
        if page.locator('input[name="email"]').count() > 0:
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
    with open(SENT_FILE, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)


def cleanup_chrome_locks(profile_dir=PROFILE_DIR):
    for lock_file in ["SingletonLock", "SingletonCookie", "SingletonSocket"]:
        path = os.path.join(profile_dir, lock_file)
        if os.path.exists(path):
            os.remove(path)
            print(f"прибрав блокування Chrome: {lock_file}")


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


EXTRACT_JS = """
() => {
  const root = document.querySelector('[data-pagelet="CometBirthdaysToday"]');
  if (!root) return [];
  const out = [];
  for (const a of root.querySelectorAll("a[href]")) {
    const href = a.href || a.getAttribute("href") || "";
    let text = (a.innerText || "").replace(/\\s+/g, " ").trim();
    if (!text) text = (a.getAttribute("aria-label") || "").replace(/\\s+/g, " ").trim();
    const parent = a.parentElement;
    const parentText = parent ? (parent.innerText || "").replace(/\\s+/g, " ").trim() : "";
    const siblingLinks = parent ? parent.querySelectorAll("a[href]").length : 1;
    out.push({ href, text, parentText, siblingLinks });
  }
  return out;
}
"""


def collect_people(page):
    page.wait_for_selector('[data-pagelet="CometBirthdaysToday"]', timeout=30000)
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


def click_message_button(page):
    # Рядок, не регулярка: у браузері прапорець i не розрізняє «П» і «п».
    # exact, щоб не влучити в іконку Messenger.
    for _ in range(5):
        for name in ("Повідомлення", "Message", "Написать"):
            loc = page.get_by_role("button", name=name, exact=True)
            try:
                if loc.count() > 0 and loc.first.is_visible():
                    loc.first.click()
                    return True
            except Exception:
                continue
        time.sleep(0.4)
    return False


def find_composer(page):
    labeled = []
    other = []
    seen = set()
    for frame in page.frames:
        for sel in COMPOSER_SELECTORS:
            loc = frame.locator(sel)
            try:
                count = loc.count()
            except Exception:
                continue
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
                    if SEARCH_RE.search(label or ""):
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
                    if re.search(r"повідомлен|message|написать|^aa$", label or "", re.I):
                        labeled.append(el)
                    else:
                        other.append(el)
                except Exception:
                    continue
    if labeled:
        return labeled[-1]
    if other:
        return other[-1]
    return None


def click_gate(page):
    for frame in page.frames:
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


def pin_blocked(page):
    for frame in page.frames:
        try:
            loc = frame.get_by_text(PIN_RE)
            if loc.count() > 0 and loc.first.is_visible():
                return True
        except Exception:
            continue
    return False


def wait_composer(page, timeout=40):
    deadline = time.time() + timeout
    pin_announced = False
    e2ee_announced = False
    while time.time() < deadline:
        if "e2ee" in page.url and not e2ee_announced:
            print("  шифрований чат, чекаю поле")
            e2ee_announced = True
        box = find_composer(page)
        if box:
            return box
        if click_gate(page):
            time.sleep(1)
            continue
        if pin_blocked(page) and not pin_announced:
            print("  чат просить PIN — введи його у вікні Chrome, я почекаю")
            deadline = max(deadline, time.time() + 90)
            pin_announced = True
        time.sleep(0.5)
    return None


def recipient_matches(page, display_name):
    tokens = [part.lower() for part in display_name.split() if len(part) > 2]
    blobs = [page.title()]
    for frame in page.frames:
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


def read_box(box):
    raw = box.inner_text(timeout=2000) or ""
    raw = raw.replace("\u200b", "").replace("\xa0", " ")
    return re.sub(r"\s+", " ", raw).strip()


def put_text(page, box, text):
    expected = re.sub(r"\s+", " ", text).strip()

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
    page.keyboard.press("Meta+A")
    page.keyboard.press("Backspace")
    page.keyboard.insert_text(text)
    time.sleep(0.4)
    if matches():
        return True

    box.click()
    page.keyboard.press("Meta+A")
    page.keyboard.press("Backspace")
    lines = text.split("\n")
    for i, line in enumerate(lines):
        page.keyboard.type(line, delay=8)
        if i != len(lines) - 1:
            page.keyboard.press("Shift+Enter")
    time.sleep(0.4)
    return matches()


def shot(page, person):
    os.makedirs(FAIL_DIR, exist_ok=True)
    safe = re.sub(r"[^\w\-]+", "_", person.name, flags=re.UNICODE)[:40] or "person"
    path = os.path.join(FAIL_DIR, f"{safe}.png")
    try:
        page.screenshot(path=path)
        print(f"  скрін: {path}")
    except Exception:
        pass


def open_profile(page, person):
    print("  відкриваю профіль")
    page.goto(about_url(person), wait_until="domcontentloaded", timeout=45000)
    try:
        page.wait_for_selector('[role="main"]', timeout=20000)
    except Exception:
        pass
    time.sleep(0.6)
    apply_gender_from_page(page, person)
    if person.fb_gender_note != "з профілю":
        for label in ("Особиста інформація", "Про себе", "Contact and basic info"):
            link = page.get_by_role("tab", name=label, exact=True)
            try:
                if link.count() > 0 and link.first.is_visible():
                    link.first.click()
                    time.sleep(0.8)
                    apply_gender_from_page(page, person)
                    if person.fb_gender_note == "з профілю":
                        break
            except Exception:
                continue
    print(f"  {gender_source_label(person)}")


def open_composer(page, person):
    open_profile(page, person)
    box = None
    if click_message_button(page):
        print("  відкриваю чат")
        box = wait_composer(page, timeout=12)
    if not box:
        fallback = thread_url(person)
        if not fallback:
            return None, "немає кнопки «Повідомлення»"
        print("  відкриваю чат за посиланням")
        page.goto(fallback, wait_until="domcontentloaded", timeout=45000)
        box = wait_composer(page, timeout=25)
    if not box:
        return None, "поле вводу не з'явилось"
    match = recipient_matches(page, person.name)
    if match == "mismatch":
        return None, f"у шапці інше ім'я ({page.title()})"
    if match == "unknown":
        print(f"  не звірив ім'я в шапці ({page.title()}), пишу в відкритий чат")
    return box, None


def send_one(page, person, dry_run=False):
    try:
        box, reason = open_composer(page, person)
        text = render(person.greeting, person.fb_gender)
        print(" ", text.split("\n")[0])
        if reason:
            print("  FAIL:", reason)
            shot(page, person)
            return False
        if dry_run:
            print("  поле є, повідомлення не відправляю")
            return True
        if not put_text(page, box, text):
            print("  FAIL: текст не ліг у поле, Enter не тисну")
            shot(page, person)
            return False
        box.click()
        time.sleep(0.2)
        box.press("Enter")
        print("  надіслано")
        return True
    except Exception as exc:
        print("  FAIL:", exc)
        shot(page, person)
        return False


def gender_word(gender):
    return "жіноче" if gender == "female" else "чоловіче"


def gender_source_label(person):
    if person.fb_gender == "female":
        return "жіноче, з профілю"
    if person.fb_gender_note == "з профілю":
        return "чоловіче, з профілю"
    return "чоловіче, стать не вказана"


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


def main(dry_run=False):
    from playwright.sync_api import sync_playwright

    cleanup_chrome_locks()
    overrides = load_overrides()
    today_str = date.today().strftime("%Y%%2F%m%%2F%d")
    birthday_url = (
        "https://www.facebook.com/events/birthdays/"
        f"?extra_data[start_date]={today_str}&extra_data[notif_type]=birthday_reminder&ref=notif"
    )

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=PROFILE_DIR,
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
        page = context.new_page()
        page.set_default_timeout(20000)
        page.goto("https://www.facebook.com", wait_until="domcontentloaded")
        time.sleep(1.5)
        if needs_login(page):
            if dry_run or not sys.stdin.isatty():
                print("Потрібен вхід у Facebook. Запусти скрипт і залогінься один раз.")
                return
            print("Потрібен вхід у Facebook у вікні Chrome.")
            input("Залогінься і натисни Enter ")
        else:
            print("Сесія Facebook вже є, продовжую.")
        if dry_run:
            print("Перевірка: повідомлення не відправляються.")

        page.goto(birthday_url, wait_until="domcontentloaded", timeout=45000)
        try:
            people = collect_people(page)
        except Exception as exc:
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
        for person in targets:
            print(f"Пишу: {person.name}")
            sent_ok = send_one(page, person, dry_run=dry_run)
            if sent_ok and not dry_run:
                remember_sent(state, person)
            time.sleep(random.randint(3, 5))
        spent = int(time.time() - started)
        print(f"Готово за {spent} с")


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
        ("Sergey", "Серьожо", "male", "sure"),
        ("Serhii", "Серьожо", "male", "sure"),
        ("Анастасія", "Настю", "female", "sure"),
        ("Anastasia", "Настю", "female", "sure"),
        ("Anastasiia", "Настю", "female", "sure"),
        ("Yulia", "Юлю", "female", "sure"),
        ("Юлия", "Юлю", "female", "sure"),
        ("Alexander", "Сашо", "male", "sure"),
        ("Oleksandr", "Сашо", "male", "sure"),
        ("Michael", "Мішо", "male", "sure"),
        ("Christina", "Крістіно", "female", "sure"),
        ("Khrystyna", "Христино", "female", "sure"),
        ("Mykola", "Колю", "male", "sure"),
        ("Коля", "Колю", "male", "sure"),
        ("Ivan", "Ваню", "male", "sure"),
        ("Nadia", "Надю", "female", "sure"),
        ("Natalia", "Наташо", "female", "sure"),
        ("Oksana", "Оксано", "female", "sure"),
        ("Тетяна", "Таню", "female", "sure"),
        ("Ілля", "Ілле", "male", "sure"),
        ("Микита", "Микито", "male", "sure"),
        ("Марія", "Машо", "female", "sure"),
        ("Євген", "Женю", "male", "sure"),
        ("Софія", "Софіє", "female", "sure"),
        ("Вікторія", "Віко", "female", "sure"),
        ("Олег", "Олегу", "male", "sure"),
        ("Петро", "Петре", "male", "sure"),
        ("Андрій", "Андрію", "male", "sure"),
        ("Andrii", "Андрію", "male", "sure"),
        ("Зеновій", "Зеновію", "male", "check"),
        ("Женя", "Женю", "female", "check"),
        ("Саша", "Сашо", "female", "check"),
        ("John", "Джоне", "male", "sure"),
        ("Sarah", "Саро", "female", "sure"),
        ("James", "Джеймсе", "male", "sure"),
        ("David", "Девіде", "male", "sure"),
        ("Kate", "Кейт", "female", "sure"),
        ("Christopher", "Крістофере", "male", "sure"),
        ("Ann", "Аню", "female", "sure"),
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
    if not male.startswith("Серьожо, з твоїм днем "):
        print("FAIL чоловічий текст")
        fails += 1
    if not female.startswith("Настю, з твоїм днем!"):
        print("FAIL жіночий текст")
        fails += 1
    anastasia = resolve_first("Анастасія", {})
    if "з твоїм днем!" in render(anastasia, "male").split("\n")[0]:
        print("FAIL без статі в профілі має йти чоловічий текст")
        fails += 1
    if not render(anastasia, "female").startswith("Настю, з твоїм днем!"):
        print("FAIL жіноча стать з профілю")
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

    if good_display_name("Написати повідомлення"):
        print("FAIL кнопка пройшла як ім'я")
        fails += 1
    if not good_display_name("Анастасія Халецька"):
        print("FAIL нормальне ім'я відсіяне")
        fails += 1

    if fails:
        print(f"{fails} failed")
        return 1
    print(f"ok, {len(cases)} імен")
    return 0


if __name__ == "__main__":
    if "--check" in sys.argv:
        raise SystemExit(check_names())
    main(dry_run="--dry-run" in sys.argv)
