import aiohttp
import asyncio
import re

from config import BOT_TOKEN

FRAGMENT_URL = "https://fragment.com/username/{}"
TELEGRAM_API_URL = f"https://api.telegram.org/bot{BOT_TOKEN}/getChat"

STATUS_FREE = "free"
STATUS_TAKEN = "taken"
STATUS_FRAGMENT = "fragment"
STATUS_INVALID = "invalid"

STATUS_EMOJI = {
    STATUS_FREE: "🟢",
    STATUS_TAKEN: "🔴",
    STATUS_FRAGMENT: "🟡",
    STATUS_INVALID: "⚪",
}

STATUS_TEXT = {
    STATUS_FREE: "Свободен",
    STATUS_TAKEN: "Занят",
    STATUS_FRAGMENT: "На аукционе Fragment",
    STATUS_INVALID: "Невалидный",
}

_SEMAPHORE = asyncio.Semaphore(10)
PROXY_URL = None

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}


def normalize_username(raw: str) -> str | None:
    raw = raw.strip()
    raw = re.sub(r"^(https?://)?(www\.)?t\.me/", "", raw, flags=re.IGNORECASE)
    raw = raw.lstrip("@").strip("/").strip()
    return raw if raw else None


def is_valid_username(username: str) -> bool:
    return bool(re.match(r"^[a-zA-Z][a-zA-Z0-9_]{3,30}[a-zA-Z0-9]$", username))


async def check_fragment(session: aiohttp.ClientSession, username: str) -> str:
    """
    Возвращает:
      'auction'  — юзернейм активно продаётся на Fragment
      'free'     — свободен, можно зарегать через Telegram
      'other'    — занят/продан, не на аукционе
      'error'    — не удалось получить ответ
    """
    try:
        url = FRAGMENT_URL.format(username.lower())
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            if resp.status != 200:
                return "error"
            text = await resp.text()
            has_available = "Available" in text
            # Активный аукцион — кнопка ставки, НЕ просто "Bid History"
            has_active_bid = "Place a Bid" in text or "Make a Bid" in text or "place-bid" in text
            if has_available and not has_active_bid:
                return "free"
            if has_active_bid and not has_available:
                return "auction"
            return "other"
    except Exception:
        return "error"


async def check_telegram(session: aiohttp.ClientSession, username: str) -> bool:
    """
    Проверяет занятость через Telegram Bot API (getChat).
    Работает даже если t.me заблокирован — использует api.telegram.org.
    """
    try:
        async with session.get(
            TELEGRAM_API_URL,
            params={"chat_id": f"@{username}"},
            timeout=aiohttp.ClientTimeout(total=15)
        ) as resp:
            data = await resp.json()
            # ok=True означает что чат/юзер найден — занят
            return data.get("ok") is True
    except Exception:
        return False


async def check_username(username: str) -> dict:
    normalized = normalize_username(username)

    if not normalized or not is_valid_username(normalized):
        return {
            "username": username,
            "normalized": normalized or username,
            "status": STATUS_INVALID,
            "emoji": STATUS_EMOJI[STATUS_INVALID],
            "text": STATUS_TEXT[STATUS_INVALID],
        }

    async with _SEMAPHORE:
        connector = aiohttp.TCPConnector(ssl=True)
        try:
            async with aiohttp.ClientSession(connector=connector, headers=HEADERS) as session:
                fragment_result = await check_fragment(session, normalized)

                if fragment_result == "free":
                    # Fragment подтвердил что свободен — не нужно проверять t.me
                    status = STATUS_FREE
                elif fragment_result == "auction":
                    status = STATUS_FRAGMENT
                else:
                    # "other" или "error" — проверяем через t.me
                    taken = await check_telegram(session, normalized)
                    if taken:
                        status = STATUS_TAKEN
                    elif fragment_result == "error":
                        # Fragment недоступен, t.me тоже не занят — считаем свободным
                        status = STATUS_FREE
                    else:
                        # Fragment вернул "other" (занят/продан) и t.me не занят — занят
                        status = STATUS_TAKEN
        except Exception:
            status = STATUS_INVALID

    return {
        "username": username,
        "normalized": normalized,
        "status": status,
        "emoji": STATUS_EMOJI[status],
        "text": STATUS_TEXT[status],
    }


async def check_many(usernames: list[str]) -> list[dict]:
    tasks = [check_username(u) for u in usernames]
    return await asyncio.gather(*tasks)


def parse_input(text: str) -> list[str]:
    text = re.sub(r"[,\n\r]+", " ", text)
    parts = text.split()
    return [p for p in parts if p]
