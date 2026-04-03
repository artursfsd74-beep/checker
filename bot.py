import asyncio
import logging
from aiogram import Bot, Dispatcher, F
from aiogram.types import (
    Message, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton,
    BufferedInputFile,
)
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage

from config import BOT_TOKEN, PROXY_URL, CHECKER_PROXY
from checker import check_many, parse_input, STATUS_FREE, STATUS_TAKEN, STATUS_FRAGMENT, STATUS_INVALID
from generator import generate_variants

logging.basicConfig(level=logging.INFO)


# ─── Инициализация бота (с прокси если задан) ────────────────────────────────

def create_bot() -> Bot:
    if PROXY_URL:
        # aiogram 3: для HTTP-прокси передаём proxy прямо в Bot
        from aiogram.client.session.aiohttp import AiohttpSession
        session = AiohttpSession(proxy=PROXY_URL)
        return Bot(token=BOT_TOKEN, session=session)
    return Bot(token=BOT_TOKEN)


bot = create_bot()
dp = Dispatcher(storage=MemoryStorage())

# Передаём прокси в checker если задан
import checker as _checker
from config import CHECKER_PROXY as _cp
if _cp:
    _checker.PROXY_URL = _cp


# ─── FSM ─────────────────────────────────────────────────────────────────────

class CheckStates(StatesGroup):
    waiting_usernames = State()
    choosing_format = State()

class GenStates(StatesGroup):
    waiting_word = State()


# ─── Клавиатуры ──────────────────────────────────────────────────────────────

def kb_main() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔍 Проверить юзернеймы", callback_data="start_check")],
        [InlineKeyboardButton(text="✨ Генерировать юзернеймы", callback_data="start_gen")],
        [InlineKeyboardButton(text="ℹ️ Как пользоваться", callback_data="help")],
    ])


def kb_back(to: str = "main") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️ Назад", callback_data=f"back:{to}")],
    ])


def kb_format() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="💬 Сообщением", callback_data="fmt:msg"),
            InlineKeyboardButton(text="📄 TXT файлом", callback_data="fmt:txt"),
        ],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="back:main")],
    ])


def kb_after_check() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🟢 Выгрузить только свободные", callback_data="free:choose")],
        [InlineKeyboardButton(text="🔄 Проверить ещё", callback_data="start_check")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="back:main")],
    ])


def kb_free_format() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="💬 Сообщением", callback_data="free:msg"),
            InlineKeyboardButton(text="📄 TXT файлом", callback_data="free:txt"),
        ],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="back:main")],
    ])


def kb_gen_result() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="💬 Сообщением", callback_data="gen:msg"),
            InlineKeyboardButton(text="📄 TXT файлом", callback_data="gen:txt"),
        ],
        [InlineKeyboardButton(text="✅ Проверить сгенерированные", callback_data="gen:check")],
        [InlineKeyboardButton(text="🔄 Сгенерировать ещё", callback_data="start_gen")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="back:main")],
    ])


# ─── Утилиты ─────────────────────────────────────────────────────────────────

def split_text(text: str, limit: int = 4000) -> list[str]:
    """Разбивает текст на части по лимиту символов."""
    chunks, current, current_len = [], [], 0
    for line in text.split("\n"):
        if current_len + len(line) + 1 > limit:
            chunks.append("\n".join(current))
            current, current_len = [line], len(line)
        else:
            current.append(line)
            current_len += len(line) + 1
    if current:
        chunks.append("\n".join(current))
    return chunks


async def send_text_or_edit(call: CallbackQuery, text: str, kb: InlineKeyboardMarkup):
    """Отправляет текст — редактирует если влезает, иначе чанками через answer."""
    if len(text) > 4000:
        chunks = split_text(text)
        # при чанках редактируем текущее сообщение первым чанком, остальные — новые
        for i, chunk in enumerate(chunks):
            markup = kb if i == len(chunks) - 1 else None
            if i == 0:
                try:
                    await call.message.edit_text(chunk, reply_markup=markup)
                except Exception:
                    await call.message.answer(chunk, reply_markup=markup)
            else:
                await call.message.answer(chunk, reply_markup=markup)
    else:
        try:
            await call.message.edit_text(text, reply_markup=kb)
        except Exception:
            await call.message.answer(text, reply_markup=kb)


# ─── Форматирование результатов проверки ─────────────────────────────────────

def format_results(results: list[dict]) -> str:
    lines = []
    counts = {STATUS_FREE: 0, STATUS_TAKEN: 0, STATUS_FRAGMENT: 0, STATUS_INVALID: 0}
    for r in results:
        counts[r["status"]] += 1
        lines.append(f"{r['emoji']} @{r['normalized']} — {r['text']}")
    summary = (
        f"\n📊 Итого: {len(results)} шт.\n"
        f"🟢 Свободных: {counts[STATUS_FREE]}\n"
        f"🔴 Занятых: {counts[STATUS_TAKEN]}\n"
        f"🟡 На Fragment: {counts[STATUS_FRAGMENT]}\n"
        f"⚪ Невалидных: {counts[STATUS_INVALID]}"
    )
    return "\n".join(lines) + summary


def format_txt(results: list[dict]) -> bytes:
    lines = []
    counts = {STATUS_FREE: 0, STATUS_TAKEN: 0, STATUS_FRAGMENT: 0, STATUS_INVALID: 0}
    for r in results:
        counts[r["status"]] += 1
        lines.append(f"{r['emoji']} @{r['normalized']} — {r['text']}")
    lines += [
        "",
        f"Итого: {len(results)} шт.",
        f"Свободных: {counts[STATUS_FREE]}",
        f"Занятых: {counts[STATUS_TAKEN]}",
        f"На Fragment: {counts[STATUS_FRAGMENT]}",
        f"Невалидных: {counts[STATUS_INVALID]}",
    ]
    return "\n".join(lines).encode("utf-8")


# ─── /start и главное меню ───────────────────────────────────────────────────

@dp.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "👋 Привет! Я бот для работы с юзернеймами Telegram.\n\n"
        "🔍 Проверяю статус юзернеймов\n"
        "✨ Генерирую варианты по слову\n\n"
        "Статусы:\n"
        "🟢 Свободен  🔴 Занят  🟡 Fragment  ⚪ Невалидный",
        reply_markup=kb_main(),
    )


@dp.callback_query(F.data == "back:main")
async def back_to_main(call: CallbackQuery, state: FSMContext):
    await state.clear()
    text = (
        "👋 Привет! Я бот для работы с юзернеймами Telegram.\n\n"
        "🔍 Проверяю статус юзернеймов\n"
        "✨ Генерирую варианты по слову\n\n"
        "Статусы:\n"
        "🟢 Свободен  🔴 Занят  🟡 Fragment  ⚪ Невалидный"
    )
    try:
        await call.message.edit_text(text, reply_markup=kb_main())
    except Exception:
        await call.message.answer(text, reply_markup=kb_main())


@dp.callback_query(F.data == "help")
async def show_help(call: CallbackQuery):
    text = (
        "📖 Как пользоваться:\n\n"
        "<b>Проверка юзернеймов:</b>\n"
        "• <code>@username</code>\n"
        "• <code>username</code>\n"
        "• <code>t.me/username</code>\n"
        "• <code>https://t.me/username</code>\n"
        "Можно несколько — через пробел, запятую или с новой строки.\n\n"
        "<b>Генерация:</b>\n"
        "Отправь красивое слово (рус или англ), бот сгенерирует до 600 вариантов юзернеймов."
    )
    await call.message.edit_text(text, reply_markup=kb_back("main"), parse_mode="HTML")


# ─── Проверка юзернеймов ─────────────────────────────────────────────────────

@dp.callback_query(F.data == "start_check")
async def start_check(call: CallbackQuery, state: FSMContext):
    await state.set_state(CheckStates.waiting_usernames)
    text = (
        "✏️ Отправь юзернеймы для проверки.\n\n"
        "Форматы: <code>@user</code>, <code>user</code>, <code>t.me/user</code>\n"
        "Можно несколько через пробел, запятую или с новой строки."
    )
    try:
        await call.message.edit_text(text, reply_markup=kb_back("main"), parse_mode="HTML")
    except Exception:
        await call.message.answer(text, reply_markup=kb_back("main"), parse_mode="HTML")


@dp.message(CheckStates.waiting_usernames)
async def receive_usernames(message: Message, state: FSMContext):
    raw_list = parse_input(message.text or "")
    if not raw_list:
        await message.answer("❌ Не удалось распознать юзернеймы. Попробуй ещё раз.", reply_markup=kb_back("main"))
        return
    # Явно сбрасываем прошлые результаты чтобы не показывать старые
    await state.set_data({"raw_list": raw_list, "last_results": None})
    await state.set_state(CheckStates.choosing_format)
    await message.answer(
        f"📋 Найдено {len(raw_list)} юзернейм(ов).\n\nВ каком формате показать результат?",
        reply_markup=kb_format(),
    )


@dp.callback_query(F.data.startswith("fmt:"), CheckStates.choosing_format)
async def choose_format(call: CallbackQuery, state: FSMContext):
    fmt = call.data.split(":")[1]
    data = await state.get_data()

    # Если результаты уже есть (после gen:check) — не перепроверяем
    results = data.get("last_results")
    if results is None:
        raw_list = data.get("raw_list", [])
        await call.message.edit_text("⏳ Проверяю, подожди...")
        results = await check_many(raw_list)

    await state.clear()
    await state.update_data(last_results=results)

    if fmt == "msg":
        text = format_results(results)
        await send_text_or_edit(call, text, kb_after_check())
    elif fmt == "txt":
        content = format_txt(results)
        file = BufferedInputFile(content, filename="results.txt")
        await call.message.edit_text("✅ Файл готов, отправляю...")
        await call.message.answer_document(file, caption=f"✅ Проверено {len(results)} юзернейм(ов)", reply_markup=kb_after_check())


# ─── Выгрузка только свободных ───────────────────────────────────────────────

@dp.callback_query(F.data == "free:choose")
async def free_choose_format(call: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    results = data.get("last_results", [])
    free = [r for r in results if r["status"] == STATUS_FREE]
    if not free:
        await call.answer("🟢 Свободных юзернеймов нет.", show_alert=True)
        return
    await call.message.edit_text(
        f"🟢 Найдено свободных: {len(free)}\n\nВ каком формате выгрузить?",
        reply_markup=kb_free_format(),
    )


@dp.callback_query(F.data.in_({"free:msg", "free:txt"}))
async def free_export(call: CallbackQuery, state: FSMContext):
    fmt = call.data.split(":")[1]
    data = await state.get_data()
    results = data.get("last_results", [])
    free = [r for r in results if r["status"] == STATUS_FREE]
    if not free:
        await call.answer("🟢 Свободных юзернеймов нет.", show_alert=True)
        return

    if fmt == "msg":
        lines = [f"🟢 @{r['normalized']}" for r in free]
        lines.append(f"\n📊 Свободных: {len(free)}")
        await send_text_or_edit(call, "\n".join(lines), kb_after_check())
    elif fmt == "txt":
        content = ("\n".join(f"@{r['normalized']}" for r in free) + f"\n\nСвободных: {len(free)}").encode("utf-8")
        file = BufferedInputFile(content, filename="free_usernames.txt")
        await call.message.edit_text("✅ Файл готов, отправляю...")
        await call.message.answer_document(file, caption=f"🟢 Свободных: {len(free)}", reply_markup=kb_after_check())


# ─── Генерация юзернеймов ─────────────────────────────────────────────────────

@dp.callback_query(F.data == "start_gen")
async def start_gen(call: CallbackQuery, state: FSMContext):
    await state.set_state(GenStates.waiting_word)
    text = (
        "✨ Отправь слово (или несколько через пробел) для генерации юзернеймов.\n\n"
        "Поддерживается русский и английский язык.\n"
        "Пример: <code>angel</code> или <code>ангел</code>"
    )
    try:
        await call.message.edit_text(text, reply_markup=kb_back("main"), parse_mode="HTML")
    except Exception:
        await call.message.answer(text, reply_markup=kb_back("main"), parse_mode="HTML")


@dp.message(GenStates.waiting_word)
async def receive_gen_word(message: Message, state: FSMContext):
    words = (message.text or "").strip().split()
    if not words:
        await message.answer("❌ Не понял. Отправь слово для генерации.", reply_markup=kb_back("main"))
        return

    await message.answer("⚙️ Генерирую варианты...")

    all_variants = []
    per_word = max(1, 600 // len(words))
    for word in words:
        variants = generate_variants(word, limit=per_word)
        all_variants.extend(variants)

    # убираем дубли сохраняя порядок
    seen = set()
    unique = []
    for v in all_variants:
        if v not in seen:
            seen.add(v)
            unique.append(v)

    await state.set_data({"gen_variants": unique, "last_results": None})

    await message.answer(
        f"✅ Сгенерировано {len(unique)} вариантов для: <code>{', '.join(words)}</code>\n\n"
        f"Что делаем дальше?",
        reply_markup=kb_gen_result(),
        parse_mode="HTML",
    )


@dp.callback_query(F.data == "gen:msg")
async def gen_export_msg(call: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    variants = data.get("gen_variants", [])
    if not variants:
        await call.answer("Нет сгенерированных юзернеймов.", show_alert=True)
        return
    text = "\n".join(f"@{v}" for v in variants)
    text += f"\n\n📊 Всего: {len(variants)}"
    await send_text_or_edit(call, text, kb_gen_result())


@dp.callback_query(F.data == "gen:txt")
async def gen_export_txt(call: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    variants = data.get("gen_variants", [])
    if not variants:
        await call.answer("Нет сгенерированных юзернеймов.", show_alert=True)
        return
    content = ("\n".join(f"@{v}" for v in variants) + f"\n\nВсего: {len(variants)}").encode("utf-8")
    file = BufferedInputFile(content, filename="generated.txt")
    await call.message.edit_text("✅ Файл готов, отправляю...")
    await call.message.answer_document(file, caption=f"✨ Сгенерировано: {len(variants)} юзернеймов", reply_markup=kb_gen_result())


@dp.callback_query(F.data == "gen:check")
async def gen_check(call: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    variants = data.get("gen_variants", [])
    if not variants:
        await call.answer("Нет сгенерированных юзернеймов.", show_alert=True)
        return

    await call.message.edit_text(f"⏳ Проверяю {len(variants)} юзернеймов, это может занять время...")
    results = await check_many(variants)

    # Сохраняем результаты, сбрасываем gen_variants чтобы не было путаницы
    await state.set_data({"last_results": results, "raw_list": variants})
    await state.set_state(CheckStates.choosing_format)

    # Показываем выбор формата как после обычной проверки
    counts = {STATUS_FREE: 0, STATUS_TAKEN: 0, STATUS_FRAGMENT: 0, STATUS_INVALID: 0}
    for r in results:
        counts[r["status"]] += 1

    await call.message.edit_text(
        f"✅ Проверено {len(results)} юзернеймов.\n\n"
        f"🟢 Свободных: {counts[STATUS_FREE]}\n"
        f"🔴 Занятых: {counts[STATUS_TAKEN]}\n"
        f"🟡 На Fragment: {counts[STATUS_FRAGMENT]}\n"
        f"⚪ Невалидных: {counts[STATUS_INVALID]}\n\n"
        f"В каком формате показать результат?",
        reply_markup=kb_format(),
    )


# ─── Запуск ──────────────────────────────────────────────────────────────────

async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
