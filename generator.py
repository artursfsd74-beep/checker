import itertools
import random
import re

# Суффиксы: цифры и короткие буквенные комбо (не более 3 символов, без _)
DIGIT_SUFFIXES = [str(i) for i in range(0, 1000)]  # 0..999
LETTER_SUFFIXES = [
    "x", "xx", "xxx",
    "v", "vv",
    "i", "ii", "iii",
    "a", "aa",
    "o", "oo",
    "s", "ss",
    "z", "zz",
    "pro", "vip", "top", "one", "two", "the",
    "me", "my", "its", "new", "old",
    "xo", "ox", "io", "ai",
    "tv", "hq", "og",
]

# Префиксы (ставятся перед словом)
PREFIXES = [
    "", "x", "xx", "i", "the", "its", "my", "real",
    "get", "hey", "hi", "mr", "ms", "dr",
]


def is_valid(username: str) -> bool:
    """Валидный телеграм-юзернейм: 5-32 символа, буквы/цифры/_, начинается с буквы."""
    return bool(re.match(r"^[a-zA-Z][a-zA-Z0-9_]{4,31}$", username))


def generate_variants(word: str, limit: int = 600) -> list[str]:
    """
    Генерирует варианты юзернеймов на основе слова.
    Правила:
    - Только латиница (кириллица транслитерируется)
    - Не более 3 букв суффикса/префикса
    - Без _ (underscore запрещён в генерации)
    - Валидный формат Telegram
    """
    word = transliterate(word.lower().strip())
    # убираем всё кроме букв и цифр
    word = re.sub(r"[^a-z0-9]", "", word)

    if not word:
        return []

    seen = set()
    results = []

    def add(u: str):
        u = u.lower()
        if u not in seen and is_valid(u):
            seen.add(u)
            results.append(u)

    # 1. Само слово
    add(word)

    # 2. Слово + цифровые суффиксы
    for s in DIGIT_SUFFIXES:
        add(word + s)
        if len(results) >= limit:
            return results

    # 3. Слово + буквенные суффиксы
    for s in LETTER_SUFFIXES:
        add(word + s)
        if len(results) >= limit:
            return results

    # 4. Префикс + слово
    for p in PREFIXES:
        if p:
            add(p + word)
        if len(results) >= limit:
            return results

    # 5. Префикс + слово + цифра (1-99)
    for p in PREFIXES:
        if not p:
            continue
        for n in range(1, 100):
            add(p + word + str(n))
            if len(results) >= limit:
                return results

    # 6. Слово + двузначные буквенные комбо из алфавита
    alpha = "abcdefghijklmnopqrstuvwxyz"
    for c in alpha:
        add(word + c)
        if len(results) >= limit:
            return results

    for c1 in alpha:
        for c2 in alpha:
            add(word + c1 + c2)
            if len(results) >= limit:
                return results

    return results


# ─── Транслитерация кириллицы ─────────────────────────────────────────────────

TRANSLIT_MAP = {
    'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd',
    'е': 'e', 'ё': 'yo', 'ж': 'zh', 'з': 'z', 'и': 'i',
    'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm', 'н': 'n',
    'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't',
    'у': 'u', 'ф': 'f', 'х': 'kh', 'ц': 'ts', 'ч': 'ch',
    'ш': 'sh', 'щ': 'sch', 'ъ': '', 'ы': 'y', 'ь': '',
    'э': 'e', 'ю': 'yu', 'я': 'ya',
}


def transliterate(text: str) -> str:
    result = []
    for ch in text.lower():
        result.append(TRANSLIT_MAP.get(ch, ch))
    return "".join(result)
