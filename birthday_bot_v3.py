from playwright.sync_api import sync_playwright
import time
import json
import os
import subprocess
import random
from datetime import date  # дата


# ---------------- MESSAGES ----------------

message_male = """{name}, з твоїм днем 🥳
Бажаю, щоб цей рік приніс більше хороших людей, сильних ідей і саме твоїх моментів 😎
Нехай справи рухаються вперед, а життя не забуває приємно дивувати.
Файного тобі року 🚀"""

message_female = """{name}, з твоїм днем! 🥳
Бажаю, щоб цей рік був про тебе 🦋.
Більше приємних зустрічей, красивих моментів і спонтанних «а чому б і так!» ✨
Нехай буде багато приводів посміхатися і жити так, як тобі подобається ❤️"""


# ---------------- NAME LOGIC ----------------


def transliterate(name):
    mapping = {
        "ya": "я",
        "yu": "ю",
        "ye": "є",
        "yi": "ї",
        "a": "а",
        "b": "б",
        "v": "в",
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
        "h": "х",
        "c": "ц",
        "j": "й",
    }

    name_low = name.lower()
    result = ""
    i = 0

    while i < len(name_low):
        if i + 1 < len(name_low) and name_low[i : i + 2] in mapping:
            result += mapping[name_low[i : i + 2]]
            i += 2
        else:
            result += mapping.get(name_low[i], name_low[i])
            i += 1

    return result.capitalize()


def shorten_name(name):
    diminutives = {
        "Олександр": "Саша",
        "Олексій": "Льоша",
        "Дмитро": "Діма",
        "Микола": "Коля",
        "Михайло": "Міша",
        "Володимир": "Вова",
        "Сергій": "Серьожа",
        "Іван": "Ваня",
        "Роман": "Рома",
        "Максим": "Макс",
        "Євген": "Женя",
        "Юлія": "Юля",
        "Олена": "Лєна",
        "Наталія": "Наташа",
        "Тетяна": "Таня",
        "Катерина": "Катя",
        "Анастасія": "Настя",
        "Марія": "Маша",
        "Надія": "Надя",
        "Ірина": "Іра",
        "Світлана": "Свєта",
    }

    return diminutives.get(name, name)


def vocative(name):
    name = name.strip()

    exceptions = {
        "Катя": "Катю",
        "Юля": "Юлю",
        "Настя": "Настю",
        "Оля": "Олю",
        "Ілля": "Іллею",
    }

    if name in exceptions:
        return exceptions[name]

    if name.endswith("й"):
        return name[:-1] + "ю"

    if name.endswith("а"):
        return name[:-1] + "о"

    if name.endswith("я"):
        return name[:-1] + "є"

    if name.endswith("ь"):
        return name[:-1] + "ю"

    return name


def normalize_name(name):
    dictionary = {
        "Yana": "Яна",
        "Katya": "Катя",
        "Sergey": "Сергій",
        "Alexey": "Олексій",
        "Andrey": "Андрій",
        "Dmitry": "Дмитро",
        "Nikolay": "Миколай",
        "Ivan": "Іван",
        "Maxim": "Максим",
        "Roman": "Роман",
        "Oleg": "Олег",
        "Yulia": "Юлія",
        "Anna": "Анна",
        "Elena": "Олена",
        "Tatyana": "Тетяна",
        "Kateryna": "Катерина",
        "Andrii": "Андрій",
        # твої кейси
        "Kolya": "Коля",
        "Nadia": "Надя",
        "Юлия": "Юля",
    }

    if name in dictionary:
        return dictionary[name]

    return transliterate(name)


def detect_gender(name):
    return "female" if name[-1].lower() in ["а", "я"] else "male"


def copy_to_clipboard(text):
    subprocess.run("pbcopy", text=True, input=text)


# ---------------- STORAGE ----------------

SENT_FILE = "sent_today.json"


def load_sent():
    if not os.path.exists(SENT_FILE):
        return []
    with open(SENT_FILE, "r") as f:
        return json.load(f)


def save_sent(data):
    with open(SENT_FILE, "w") as f:
        json.dump(data, f)


# ---------------- HELPER ----------------


def click_continue_if_exists(page):
    selectors = ["text=Продовжити", "text=Продолжить", "text=Continue"]

    for attempt in range(3):
        for sel in selectors:
            try:
                btn = page.locator(sel)
                if btn.count() > 0:
                    btn.first.wait_for(state="visible", timeout=8000)
                    time.sleep(1)
                    btn.first.click()
                    print("Clicked Continue")
                    return True
            except:
                pass

        print("Retry Continue...")
        time.sleep(1)

    return False


# ---------------- MAIN ----------------


def cleanup_chrome_locks(profile_dir="./fb_profile"):
    """Видаляємо залишкові файли блокування Chrome після некоректного завершення."""
    for lock_file in ["SingletonLock", "SingletonCookie", "SingletonSocket"]:
        path = os.path.join(profile_dir, lock_file)
        if os.path.exists(path):
            os.remove(path)
            print(f"🧹 Видалено блокування: {lock_file}")


cleanup_chrome_locks()

with sync_playwright() as p:

    context = p.chromium.launch_persistent_context(
        user_data_dir="./fb_profile",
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

    page.goto("https://www.facebook.com")
    input("Залогінься і натисни Enter")

    today_str = date.today().strftime("%Y%%2F%m%%2F%d")
    page.goto(
        f"https://www.facebook.com/events/birthdays/?extra_data[start_date]={today_str}&extra_data[notif_type]=birthday_reminder&ref=notif"
    )

    page.wait_for_selector('[data-pagelet="CometBirthdaysToday"]', timeout=15000)

    page.mouse.wheel(0, 3000)
    time.sleep(2)

    print("Парсимо дні народження...")

    container = page.locator('[data-pagelet="CometBirthdaysToday"]')
    links = container.locator('a[href*="facebook.com"]').all()

    people = []

    for link in links:
        try:
            name = link.inner_text().strip()
            url = link.get_attribute("href")

            if not name or not url:
                continue

            if len(name.split()) < 2:
                continue

            if "profile.php" in url:
                continue

            if "?" in url:
                url = url.split("?")[0]

            if "facebook.com" not in url:
                continue

            people.append((name, url))

        except:
            pass

    people = list(dict.fromkeys(people))

    print("Знайдено людей:", len(people))

    sent = load_sent()

    for person, url in people:

        if person in sent:
            continue

        first_raw = person.split()[0]

        ua_name = normalize_name(first_raw)
        short_name = shorten_name(ua_name)  # 🔥 НОВЕ
        voc_name = vocative(short_name)  # 🔥 використовуємо скорочення

        gender = detect_gender(first_raw)

        text = (
            message_female.format(name=voc_name)
            if gender == "female"
            else message_male.format(name=voc_name)
        )

        print("Пишу:", person)

        try:
            username = url.split("facebook.com/")[1]
            chat_url = f"https://www.facebook.com/messages/t/{username}"

            page.goto(chat_url)

            click_continue_if_exists(page)

            page.wait_for_selector('div[role="textbox"]', timeout=10000)

            input_box = page.locator('div[role="textbox"]').last
            input_box.click()

            copy_to_clipboard(text)
            page.keyboard.press("Meta+V")

            time.sleep(1)
            page.keyboard.press("Enter")

            print("OK")

            sent.append(person)
            save_sent(sent)

            time.sleep(random.randint(4, 8))

        except Exception as e:
            print("FAIL:", person, e)

    print("Готово")
    input("Enter для виходу")
