import os
import re
import sqlite3
import hashlib
import hmac
import logging
import asyncio
from datetime import datetime
from dotenv import load_dotenv

from aiohttp import web

from aiogram import Bot, Dispatcher, types, F, Router
from aiogram.filters import CommandStart, Command
from aiogram.types import LabeledPrice, PreCheckoutQuery, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

# ==================== ЗАГРУЗКА ПЕРЕМЕННЫХ ОКРУЖЕНИЯ ====================
load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
PAYMENT_TOKEN = os.getenv("PAYMENT_TOKEN", "").strip()  # необязателен: пока нет кассы — работает демо-режим
PRODUCT_PRICE_RUB = int(os.getenv("PRODUCT_PRICE_RUB", 1490))
ARCHIVE_LINK = os.getenv("ARCHIVE_LINK", "").strip()  # прямая ссылка на скачивание архива
SUPPORT_USERNAME = os.getenv("SUPPORT_USERNAME", "support")
ADMIN_ID = int(os.getenv("ADMIN_ID", 0))

# Проверка наличия обязательной переменной BOT_TOKEN
if not BOT_TOKEN:
    raise ValueError("ОШИБКА: BOT_TOKEN не найден. Укажите токен бота в настройках Render (Env Vars).")

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

# Инициализация бота и диспетчера
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
router = Router()

# ==================== ГЕНЕРАЦИЯ КЛЮЧЕЙ АКТИВАЦИИ ====================
# Логика полностью совпадает с activation.py программы AETHEON.
# Ключ привязан к конкретному компьютеру (Machine ID), поэтому бот просит
# у покупателя «Код этого компьютера» и по нему вычисляет подписанный ключ.
SECRET = b"AETHEON::ACTIVATION::2026::8F3A1C"
KEY_PREFIX = "AETH"
MACHINE_ID_RE = re.compile(r"^[0-9A-Fa-f]{64}$")


def make_key(uid: str) -> str:
    """Формирует ключ активации для машины с данным ID (как в программе)."""
    sig = hmac.new(SECRET, uid.encode("ascii"), hashlib.sha256).digest()[:8].hex().upper()
    return f"{KEY_PREFIX}-{sig[:4]}-{sig[4:8]}-{sig[8:12]}-{sig[12:16]}"


def is_valid_machine_id(value: str) -> bool:
    """Проверяет, что присланный код компьютера имеет корректный формат (64 hex)."""
    return bool(MACHINE_ID_RE.match(value or ""))


# ==================== РАБОТА С БАЗОЙ ДАННЫХ ====================
DB_FILE = "database.db"

def init_db():
    """Инициализация базы данных SQLite."""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    # Таблица пользователей
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            registered_at TEXT
        )
    """)

    # Таблица покупок и выданных ключей
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS purchases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            amount INTEGER,
            activation_key TEXT,
            machine_id TEXT,
            purchased_at TEXT,
            FOREIGN KEY(user_id) REFERENCES users(user_id)
        )
    """)
    conn.commit()
    conn.close()

def add_user(user_id: int, username: str):
    """Добавление нового пользователя в базу данных."""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
    user = cursor.fetchone()
    if not user:
        registered_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute(
            "INSERT INTO users (user_id, username, registered_at) VALUES (?, ?, ?)",
            (user_id, username, registered_at)
        )
        conn.commit()
    conn.close()

def register_purchase(user_id: int, amount: int, key: str, machine_id: str = ""):
    """Регистрация успешной покупки."""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    purchased_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute(
        "INSERT INTO purchases (user_id, amount, activation_key, machine_id, purchased_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (user_id, amount, key, machine_id, purchased_at)
    )
    conn.commit()
    conn.close()

def update_activation(user_id: int, key: str, machine_id: str):
    """Сохраняет ключ и Machine ID для последней покупки пользователя."""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE purchases SET activation_key = ?, machine_id = ? "
        "WHERE id = (SELECT MAX(id) FROM purchases WHERE user_id = ?)",
        (key, machine_id, user_id)
    )
    conn.commit()
    conn.close()

def get_activation(user_id: int):
    """Возвращает ключ и Machine ID для последней покупки пользователя."""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT activation_key, machine_id FROM purchases "
        "WHERE user_id = ? ORDER BY id DESC LIMIT 1",
        (user_id,)
    )
    row = cursor.fetchone()
    conn.close()
    return row  # (activation_key, machine_id) or None

def get_user_purchase_rows(user_id: int):
    """Все покупки пользователя (для повторной выдачи ключей)."""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id, activation_key, machine_id, purchased_at FROM purchases "
        "WHERE user_id = ? ORDER BY id DESC",
        (user_id,)
    )
    rows = cursor.fetchall()
    conn.close()
    return rows

def get_stats():
    """Получение статистики для администратора."""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(user_id) FROM users")
    total_users = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(id), SUM(amount) FROM purchases")
    purchases_data = cursor.fetchone()
    total_sales = purchases_data[0] or 0
    total_revenue = purchases_data[1] or 0

    conn.close()
    return total_users, total_sales, total_revenue

# ==================== КЛАВИАТУРЫ ====================
def get_main_keyboard():
    """Главное меню бота."""
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="💎 Купить AETHEON", callback_data="buy_product"))
    builder.row(
        InlineKeyboardButton(text="ℹ️ О программе", callback_data="about_product"),
        InlineKeyboardButton(text="📖 Инструкция", callback_data="manual")
    )
    builder.row(
        InlineKeyboardButton(text="🔑 Мой ключ", callback_data="my_key"),
        InlineKeyboardButton(text="💬 Служба поддержки", callback_data="support")
    )
    builder.row(InlineKeyboardButton(text="📄 О продукции и правилах", callback_data="system_docs"))
    return builder.as_markup()

def get_docs_keyboard():
    """Клавиатура раздела «О системе / документация»."""
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="🔙 В главное меню", callback_data="main_menu"))
    return builder.as_markup()

def get_back_keyboard():
    """Клавиатура для возврата в главное меню."""
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="🔙 В главное меню", callback_data="main_menu"))
    return builder.as_markup()

def get_support_keyboard():
    """Клавиатура для связи с поддержкой."""
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="✉️ Написать в поддержку", url=f"https://t.me/{SUPPORT_USERNAME}"))
    builder.row(InlineKeyboardButton(text="🔙 В главное меню", callback_data="main_menu"))
    return builder.as_markup()

# Пользователи, которые оплатили и ждут присылки Кода компьютера
_pending_uid: set = set()

# ==================== ОБРАБОТЧИКИ (HANDLERS) ====================

@router.message(CommandStart())
async def cmd_start(message: types.Message):
    """Приветственное сообщение при запуске бота."""
    user_id = message.from_user.id
    username = message.from_user.username or "Не указан"
    add_user(user_id, username)

    welcome_text = (
        f"⚡ <b>Добро пожаловать в официальный бот AETHEON!</b>\n\n"
        f"<b>AETHEON</b> — это передовое программное обеспечение для автоматизации "
        f"поиска вакансий и авто-откликов на платформе <b>hh.ru</b>.\n\n"
        f"🚀 <b>Что умеет программа:</b>\n"
        f"• Массовый поиск по фильтрам и ключевым словам\n"
        f"• Автоматический отклик с гибкими сопроводительными письмами\n"
        f"• Умные задержки и обход блокировок\n"
        f"• Повышение ваших шансов найти работу в 5-10 раз!\n\n"
        f"Выберите нужное действие в меню ниже 👇"
    )
    await message.answer(welcome_text, reply_markup=get_main_keyboard(), parse_mode="HTML")

@router.callback_query(F.data == "main_menu")
async def process_main_menu(callback: types.CallbackQuery):
    """Возврат в главное меню."""
    welcome_text = (
        "⚡ <b>Главное меню системы AETHEON</b>\n\n"
        "Используйте кнопки ниже для управления и покупки:"
    )
    try:
        await callback.message.edit_text(welcome_text, reply_markup=get_main_keyboard(), parse_mode="HTML")
    except Exception:
        await callback.message.answer(welcome_text, reply_markup=get_main_keyboard(), parse_mode="HTML")
    await callback.answer()

@router.callback_query(F.data == "about_product")
async def process_about(callback: types.CallbackQuery):
    """Информация о продукте."""
    about_text = (
        "🤖 <b>О софте AETHEON</b>\n\n"
        "<b>AETHEON</b> — это автономный десктопный бот, разработанный для автопоиска "
        "вакансий и отправки откликов на hh.ru без вашего постоянного участия.\n\n"
        "<b>Преимущества:</b>\n"
        "▫️ <i>Экономия времени:</i> Настраивается за 3 минуты и работает в фоновом режиме.\n"
        "▫️ <i>Персонализация:</i> Уникальные сопроводительные письма под группы вакансий.\n"
        "▫️ <i>Безопасность:</i> Полная имитация действий человека на сайте.\n"
        "▫️ <i>Лицензия на ПК:</i> Ключ привязывается к вашему компьютеру и работает бессрочно!\n\n"
        f"💵 <b>Текущая цена:</b> <code>{PRODUCT_PRICE_RUB} RUB</code>"
    )
    await callback.message.edit_text(about_text, reply_markup=get_back_keyboard(), parse_mode="HTML")
    await callback.answer()

@router.callback_query(F.data == "manual")
async def process_manual(callback: types.CallbackQuery):
    """Инструкция по установке и активации."""
    manual_text = (
        "📖 <b>Инструкция по покупке и запуску AETHEON:</b>\n\n"
        "<b>1.</b> Нажмите <b>«Купить AETHEON»</b> и оплатите счёт.\n"
        "<b>2.</b> Нажмите <b>«Купить AETHEON»</b> и оплатите счёт. "
        "Пока онлайн-оплата подключается — оформите покупку через службу поддержки, "
        "и бот попросит прислать <b>«Код этого компьютера»</b> и выдаст <b>ссылку на скачивание</b> архива.\n"
        "<b>3.</b> Распакуйте архив на вашем ПК с Windows и запустите <code>AETHEON.exe</code>.\n"
        "<b>4.</b> В окне программы скопируйте <b>«Код этого компьютера»</b> (Machine ID)\n"
        "   и отправьте его боту.\n"
        "<b>5.</b> Бот пришлёт ваш персональный <b>ключ активации</b> — вставьте его в программу "
        "и нажмите <b>«Активировать»</b>.\n\n"
        "💡 <i>Ключ привязан к вашему ПК: если вы сменили компьютер или переустановили Windows, "
        "обратитесь в поддержку, мы перевыпустим ключ по новому коду компьютера.</i>"
    )
    await callback.message.edit_text(manual_text, reply_markup=get_back_keyboard(), parse_mode="HTML")
    await callback.answer()

@router.callback_query(F.data == "support")
async def process_support(callback: types.CallbackQuery):
    """Контакты техподдержки."""
    support_text = (
        "🤝 <b>Служба поддержки AETHEON</b>\n\n"
        "Возникли вопросы до покупки или нужна помощь в активации?\n"
        "Наша команда технической поддержки готова помочь вам!\n\n"
        f"👨‍💻 <b>Прямой контакт:</b> @{SUPPORT_USERNAME}\n"
        "⏱ <b>Время работы:</b> С 09:00 до 23:00 МСК"
    )
    await callback.message.edit_text(support_text, reply_markup=get_support_keyboard(), parse_mode="HTML")
    await callback.answer()

@router.callback_query(F.data == "my_key")
async def process_my_key(callback: types.CallbackQuery):
    """Показ сохранённого ключа активации покупателя."""
    user_id = callback.from_user.id
    row = get_activation(user_id)
    if row and row[0]:
        key, machine_id = row
        text = (
            "🔑 <b>Ваш ключ активации:</b>\n\n"
            f"<code>{key}</code>\n"
            f"<i>(Нажмите на код, чтобы скопировать его)</i>\n\n"
        )
        if machine_id:
            text += f"🖥 <b>Ваш код компьютера:</b>\n<code>{machine_id}</code>"
        else:
            text += "❗ Если ключ не подходит — напишите в поддержку."
        await callback.message.edit_text(text, reply_markup=get_back_keyboard(), parse_mode="HTML")
    else:
        await callback.message.edit_text(
            "У вас пока нет активного ключа. Оформите покупку через кнопку «💎 Купить AETHEON».",
            reply_markup=get_back_keyboard(),
            parse_mode="HTML"
        )
    await callback.answer()

# ==================== ОПЛАТА ЧЕРЕЗ ЮКАССУ ====================

@router.callback_query(F.data == "buy_product")
async def process_buy(callback: types.CallbackQuery):
    """Покупка: реальная оплата (если есть токен кассы) или демо-режим (без кассы)."""
    user_id = callback.from_user.id

    if not PAYMENT_TOKEN:
        # Платёжный токен ещё не получен. Оформление покупки идёт через службу поддержки
        # (ключ выдаётся после подтверждения оплаты вручную).
        _pending_uid.add(user_id)
        demo_text = (
            "🛒 <b>Оформление покупки AETHEON</b>\n\n"
            "Платёжная система (эквайеринг) в настоящий момент проходит подключение, "
            "поэтому онлайн-оплата кнопкой временно недоступна.\n\n"
            "Для оформления лицензии:\n"
            "1️⃣ Откройте <code>AETHEON.exe</code> на вашем Windows ПК.\n"
            "2️⃣ Скопируйте <b>«Код этого компьютера»</b> из окна программы.\n"
            "3️⃣ Пришлите этот код сюда и напишите в поддержку @{SUPPORT_USERNAME} — "
            "менеджер подтвердит оплату и выдаст <b>ключ активации</b>.\n\n"
            f"📥 Ссылку на скачивание пришлёт служба поддержки после оформления."
        )
        await callback.message.edit_text(demo_text, parse_mode="HTML")
        await callback.answer("Оформление через поддержку: пришлите код компьютера")
        return

    await callback.message.delete()

    # Расчет цены в копейках для Telegram Payments (1 рубль = 100 копеек)
    prices = [LabeledPrice(label="Лицензия AETHEON (Lifetime)", amount=PRODUCT_PRICE_RUB * 100)]

    await callback.message.answer_invoice(
        title="ПО AETHEON — hh.ru Auto-Bot",
        description="Бессрочная лицензия + Архив с приложением + Ключ активации + Инструкция.",
        provider_token=PAYMENT_TOKEN,
        currency="RUB",
        prices=prices,
        payload="aetheon_lifetime_license",
        start_parameter="aetheon_buy"
    )
    await callback.answer()

@router.pre_checkout_query()
async def process_pre_checkout(pre_checkout_query: PreCheckoutQuery):
    """Подтверждение готовности принять платеж."""
    await bot.answer_pre_checkout_query(pre_checkout_query.id, ok=True)

@router.message(F.successful_payment)
async def process_successful_payment(message: types.Message):
    """Обработка успешной оплаты: отправка архива и запрос кода компьютера."""
    # Регистрируем покупку (ключ сгенерируем после получения Machine ID)
    register_purchase(
        user_id=message.from_user.id,
        amount=PRODUCT_PRICE_RUB,
        key=""
    )

    success_text = (
        "🎉 <b>Оплата прошла успешно!</b>\n\n"
        "Благодарим вас за приобретение программы <b>AETHEON</b>.\n\n"
        "✅ Ниже вы получите <b>ссылку на скачивание</b> архива с программой.\n\n"
        "После этого пришлите мне <b>«Код этого компьютера»</b> из окна программы — "
        "и я выдам вам персональный ключ активации."
    )
    await message.answer(success_text, parse_mode="HTML")

    # Отправка ссылки на скачивание архива
    if ARCHIVE_LINK:
        download_text = (
            "📦 <b>Скачайте архив с программой AETHEON по ссылке:</b>\n\n"
            f"{ARCHIVE_LINK}\n\n"
            "1. Скачайте и распакуйте архив на компьютере с Windows.\n"
            "2. Запустите <code>AETHEON.exe</code>.\n"
            "3. Скопируйте <b>«Код этого компьютера»</b> и пришлите его мне, "
            "чтобы получить ключ активации."
        )
        await message.answer(download_text, parse_mode="HTML")
    else:
        logger.warning(f"ARCHIVE_LINK не задан в .env!")
        await message.answer(
            f"⚠️ <b>Ссылка на скачивание подготавливается на сервере.</b>\n\n"
            f"Мы уже получили вашу оплату. Напишите в поддержку (@{SUPPORT_USERNAME}) — "
            f"вам оперативно передадут ссылку на архив.",
            parse_mode="HTML"
        )

    # После оплаты переводим пользователя в режим ожидания кода компьютера
    _pending_uid.add(message.from_user.id)

@router.message(F.text)
async def handle_machine_id(message: types.Message):
    """Приём «Код компьютера» после оплаты и выдача ключа активации."""
    user_id = message.from_user.id
    if user_id not in _pending_uid:
        return

    code = message.text.strip()
    if not is_valid_machine_id(code):
        await message.answer(
            "❌ Похоже, это не «Код этого компьютера».\n\n"
            "Код должен состоять из <b>64 символов</b> (цифры и буквы A–F).\n"
            "Откройте AETHEON.exe, скопируйте код из поля <b>«Код этого компьютера»</b> "
            "и пришлите его сюда ещё раз.",
            parse_mode="HTML"
        )
        return

    # Генерируем ключ, привязанный к этому компьютеру
    activation_key = make_key(code)
    update_activation(user_id, activation_key, code)
    _pending_uid.discard(user_id)

    key_text = (
        "✅ <b>Ваш компьютер распознан! Вот ваш ключ активации:</b>\n\n"
        f"<code>{activation_key}</code>\n"
        f"<i>(Нажмите на код, чтобы скопировать его)</i>\n\n"
        "Вставьте его в программу в поле <b>«Ключ активации»</b> и нажмите <b>«Активировать»</b>.\n\n"
        "💾 Ключ сохранён — в любой момент его можно посмотреть по кнопке <b>«🔑 Мой ключ»</b>.\n\n"
        "Если что-то не получится — пишите в поддержку @{0}.".format(SUPPORT_USERNAME)
    )
    await message.answer(key_text, parse_mode="HTML")

# ==================== ДОКУМЕНТАЦИЯ / О СИСТЕМЕ ====================

def build_system_docs_text():
    """Развёрнутая официальная документация системы — для платёжной системы и пользователей."""
    payment_state = (
        "✅ активна (реальная оплата через Telegram Payments)" if PAYMENT_TOKEN
        else "⏳ ожидает подключения: платёжный токен (PAYMENT_TOKEN) в обработке, "
             "сейчас оформление покупки проходит через службу поддержки"
    )
    parts = [
        "📄 <b>AETHEON — официальная документация продукта и системы продаж</b>\n",

        "🛍 <b>1. Что продаётся:</b>\n"
        "Цифровой товар — бессрочная лицензия на программное обеспечение AETHEON "
        "(автопоиск вакансий и авто-отклик на hh.ru, Windows).\n",

        "⚖️ <b>Соответствие правилам hh.ru:</b>\n"
        "• Используется личный аккаунт пользователя, без регистрации и взлома.\n"
        "• Настраиваемые задержки имитируют поведение человека и не перегружают сервис.\n"
        "• Ответственность за законность использования ПО несёт покупатель-пользователь "
        "(см. раздел «Гарантии», п. 6 ниже).\n",

        "📦 <b>2. Что получает покупатель:</b>\n"
        "• прямую ссылку на скачивание установочного архива (~244 МБ, облачное хранилище);\n"
        "• персональный бессрочный ключ активации на свой ПК;\n"
        "• поддержку по установке и активации.\n",

        "🔐 <b>3. Схема активации (Machine ID):</b>\n"
        "• Программа при запуске показывает «Код этого компьютера» (Machine ID, 64 символа).\n"
        "• Ключ <code>AETH-XXXX-XXXX-XXXX-XXXX</code> = HMAC-SHA256(SECRET, MachineID) → 16 hex.\n"
        "• Тот же SECRET — и в программе, и в боте, поэтому ключ гарантированно принимается.\n"
        "• Ключ бессрочный, привязан к ПК. При смене ПК/переустановке Windows перевыпускается "
        "поддержкой бесплатно.\n",

        "💳 <b>4. Порядок оплаты и доставки:</b>\n"
        "{state}.\n"
        "• Пользователь жмёт «Купить AETHEON» → оплачивает счёт Telegram Payments (ЮKassa).\n"
        "• После оплаты бот выдаёт ссылку на скачивание и просит прислать код компьютера.\n"
        "• По коду компьютера бот рассчитывает и отправляет ключ активации.\n".format(state=payment_state),

        "🔁 <b>5. Политика возврата:</b>\n"
        "• Средства возвращаются, если товар не передан или невозможна активация.\n"
        "• После выдачи ссылки на скачивание и/или активации ключа возврат не производится "
        "(цифровой товар).\n"
        "• Технические неполадки решаются перевыпуском ключа, а не возвратом.\n"
        "• Заявки на возврат рассматриваются в течение 1–3 рабочих дней.\n",

        "🤝 <b>6. Гарантии и ответственность:</b>\n"
        "• Продукт поставляется «как есть» для автоматизации поиска работы.\n"
        "• Продавец гарантирует: работоспособность ссылки, корректную выдачу ключа, "
        "перевыпуск ключа при смене ПК.\n"
        "• Покупатель несёт ответственность за законность и правила использования ПО.\n",

        "💬 <b>7. Поддержка:</b>\n"
        f"• Telegram: @{SUPPORT_USERNAME}\n"
        "• Ежедневно 09:00–23:00 (МСК), внутри бота кнопка «Служба поддержки».\n",

        "⚙️ <b>8. Админ-инструменты (внутренние):</b>\n"
        "• <code>/admin</code> — статистика (пользователи, продажи, выручка).\n"
        "• <code>/key &lt;Код компьютера&gt;</code> — выдать/перевыпустить ключ.\n"
        "• <code>/user &lt;user_id&gt;</code> — покупки и ключи пользователя.\n",
    ]
    return "\n".join(parts)

@router.callback_query(F.data == "system_docs")
async def process_system_docs(callback: types.CallbackQuery):
    """Раздел «О системе / документация» для платежной системы и всех."""
    await callback.message.edit_text(
        build_system_docs_text(),
        reply_markup=get_docs_keyboard(),
        parse_mode="HTML"
    )
    await callback.answer()

@router.message(Command("info"))
async def cmd_info(message: types.Message):
    """Команда /info — показать документацию."""
    await message.answer(build_system_docs_text(), reply_markup=get_docs_keyboard(), parse_mode="HTML")

@router.message(Command("docs"))
async def cmd_docs(message: types.Message):
    """Команда /docs — то же, что /info."""
    await message.answer(build_system_docs_text(), reply_markup=get_docs_keyboard(), parse_mode="HTML")

# ==================== АДМИН-ПАНЕЛЬ ====================

@router.message(Command("admin"))
async def cmd_admin(message: types.Message):
    """Просмотр статистики администратором."""
    if message.from_user.id != ADMIN_ID:
        return

    total_users, total_sales, total_revenue = get_stats()

    admin_text = (
        "📊 <b>Панель администратора AETHEON</b>\n\n"
        f"👥 Всего пользователей в боте: <b>{total_users}</b>\n"
        f"🛍 Всего успешных продаж: <b>{total_sales}</b>\n"
        f"💰 Общая выручка: <b>{total_revenue} RUB</b>\n\n"
        "⚙️ <b>Команды:</b>\n"
        "• <code>/key &lt;Код компьютера&gt;</code> — выдать/перевыпустить ключ\n"
        "• <code>/user &lt;user_id&gt;</code> — показать покупки пользователя"
    )
    await message.answer(admin_text, parse_mode="HTML")

@router.message(Command("key"))
async def cmd_key(message: types.Message):
    """Админ: выдать ключ для конкретного кода компьютера (перевыпуск)."""
    if message.from_user.id != ADMIN_ID:
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2 or not is_valid_machine_id(parts[1].strip()):
        await message.answer(
            "Использование: <code>/key &lt;Код компьютера (64 символа)&gt;</code>",
            parse_mode="HTML"
        )
        return

    key = make_key(parts[1].strip())
    await message.answer(
        f"🔑 Ключ для кода <code>{parts[1].strip()}</code>:\n"
        f"<code>{key}</code>",
        parse_mode="HTML"
    )

@router.message(Command("user"))
async def cmd_user(message: types.Message):
    """Админ: показать покупки и ключи пользователя."""
    if message.from_user.id != ADMIN_ID:
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip().isdigit():
        await message.answer(
            "Использование: <code>/user &lt;user_id&gt;</code>",
            parse_mode="HTML"
        )
        return

    rows = get_user_purchase_rows(int(parts[1].strip()))
    if not rows:
        await message.answer("Покупок у этого пользователя не найдено.", parse_mode="HTML")
        return

    lines = [f"🛍 Покупки пользователя <code>{parts[1].strip()}</code>:"]
    for rid, key, mid, dt in rows:
        k = key or "(ключ ещё не выдан)"
        m = mid or "(Machine ID не указан)"
        lines.append(f"\n<code>{dt}</code>\n🔑 {k}\n🖥 {m}")
    await message.answer("\n".join(lines), parse_mode="HTML")

# ==================== ЗАПУСК БОТА ====================

async def main():
    # Создаем базу данных при запуске, если она отсутствует
    init_db()

    # Регистрируем роутер в диспетчере
    dp.include_router(router)

    # Удаляем застрявшие обновления перед запуском
    await bot.delete_webhook(drop_pending_updates=True)

    # Поднимаем лёгкий HTTP-сервер для healthcheck.
    # Render (Web Service) требует открытый порт при старте, иначе падает с
    # "no open ports detected". Боту этот сервер не нужен для работы —
    # он лишь сообщает Render, что процесс жив. Порт берём из $PORT (Render).
    async def _handle_http(request: web.Request) -> web.Response:
        return web.Response(text="ok", status=200)

    port = int(os.getenv("PORT", "10000"))
    app = web.Application()
    app.router.add_get("/", _handle_http)
    app.router.add_get("/health", _handle_http)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host="0.0.0.0", port=port)
    await site.start()
    logger.info("HTTP healthcheck сервер запущен на порту %s", port)

    logger.info("Бот AETHEON успешно запущен и готов к работе.")
    await dp.start_polling(bot)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Бот остановлен.")
