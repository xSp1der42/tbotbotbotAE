import os
import re
import time
import sqlite3
import hashlib
import hmac
import logging
import asyncio
from datetime import datetime
from dotenv import load_dotenv

from aiohttp import web, ClientSession, ClientTimeout, ClientError

from aiogram import Bot, Dispatcher, types, F, Router
from aiogram.filters import CommandStart, Command
from aiogram.types import InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

# ==================== ЗАГРУЗКА ПЕРЕМЕННЫХ ОКРУЖЕНИЯ ====================
load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
PAYMENT_TOKEN = os.getenv("PAYMENT_TOKEN", "").strip()  # необязателен: пока нет кассы — работает демо-режим
PRODUCT_PRICE_RUB = int(os.getenv("PRODUCT_PRICE_RUB", 1490))
ARCHIVE_LINK = os.getenv("ARCHIVE_LINK", "https://drive.google.com/drive/folders/1CcWsOzrLT3-He6ynICoknTryGLxyScTe?usp=sharing").strip()  # прямая ссылка на скачивание архива
SUPPORT_USERNAME = os.getenv("SUPPORT_USERNAME", "support")
ADMIN_ID = int(os.getenv("ADMIN_ID", 0))

# ==================== PLAтега (Platega) API ====================
# Платёжный токен Platega имеет формат "<merchant_id>:<api_key>".
# Он разбивается на идентификатор продавца (X-MerchantId) и секретный
# ключ (X-Secret), которые передаются в заголовках запросов к API Platega.
PLATEGA_BASE = os.getenv("PLATEGA_BASE", "https://app.platega.io")
_raw_pay = os.getenv("PAYMENT_TOKEN", "").strip()
if ":" in _raw_pay:
    PLATEGA_MERCHANT_ID, PLATEGA_SECRET = _raw_pay.split(":", 1)
else:
    PLATEGA_MERCHANT_ID = os.getenv("PLATEGA_MERCHANT_ID", "")
    PLATEGA_SECRET = os.getenv("PLATEGA_SECRET", "")
PLATEGA_PAYMENT_AVAILABLE = bool(PLATEGA_MERCHANT_ID and PLATEGA_SECRET)

# Интервал опроса статусов незакрытых платежей (секунды)
PLATEGA_POLL_INTERVAL = int(os.getenv("PLATEGA_POLL_INTERVAL", "20"))
# Срок жизни платёжной ссылки в минутах (после этого платёж закрывается)
PLATEGA_PAYMENT_TTL_MIN = 15

# ==================== ТЕКСТЫ ПОЛИТИК И ТАРИФОВ ====================
PRIVACY_POLICY_TEXT = (
    "📜 <b>Политика конфиденциальности</b>\n"
    "Актуальная дата: 28 августа 2026 г.\n\n"
    "Политика конфиденциальности регулирует сбор, использование и защиту информации пользователей сервиса.\n\n"
    "<b>1. Общие положения</b>\n"
    "1.1. Настоящая Политика конфиденциальности регулирует порядок обработки и защиты информации, "
    "которую Пользователь передаёт при использовании сервиса AETHEON (Telegram-бот).\n"
    "1.2. Используя Сервис, Пользователь подтверждает своё согласие с условиями Политики. "
    "Если Пользователь не согласен с условиями — он обязан прекратить использование Сервиса.\n\n"
    "<b>2. Сбор информации</b>\n"
    "2.1. Сервис может собирать следующие типы данных:\n"
    "— идентификаторы аккаунта (логин, ID, никнейм);\n"
    "— техническую информацию (IP-адрес, данные о браузере, устройстве);\n"
    "— историю взаимодействий с Сервисом.\n"
    "2.2. Сервис не требует от Пользователя предоставления паспортных данных, документов, "
    "фотографий или другой личной информации, кроме минимально необходимой для работы.\n\n"
    "<b>3. Использование информации</b>\n"
    "3.1. Сервис может использовать полученную информацию исключительно для:\n"
    "— обеспечения работы функционала;\n"
    "— связи с Пользователем (в том числе для уведомлений и поддержки);\n"
    "— анализа и улучшения работы Сервиса.\n\n"
    "<b>4. Передача информации третьим лицам</b>\n"
    "4.1. Администрация не передаёт полученные данные третьим лицам, за исключением случаев:\n"
    "— если это требуется по закону;\n"
    "— если это необходимо для исполнения обязательств перед Пользователем;\n"
    "— если Пользователь сам дал на это согласие.\n\n"
    "<b>5. Хранение и защита данных</b>\n"
    "5.1. Данные хранятся в течение срока, необходимого для достижения целей обработки.\n"
    "5.2. Администрация принимает разумные меры для защиты данных, но не гарантирует "
    "абсолютную безопасность информации при передаче через интернет.\n\n"
    "<b>6. Отказ от ответственности</b>\n"
    "6.1. Пользователь понимает и соглашается, что передача информации через интернет "
    "всегда сопряжена с рисками.\n"
    "6.2. Администрация не несёт ответственности за утрату, кражу или раскрытие данных, "
    "если это произошло по вине третьих лиц или самого Пользователя.\n\n"
    "<b>7. Изменения в Политике</b>\n"
    "7.1. Администрация вправе изменять условия Политики без предварительного уведомления.\n"
    "7.2. Продолжение использования Сервиса после внесения изменений означает согласие "
    "Пользователя с новой редакцией Политики.\n\n"
    "<i>По всем вопросам обращайтесь: @{support}</i>"
).format(support=SUPPORT_USERNAME)

USER_AGREEMENT_TEXT = (
    "📝 <b>Пользовательское соглашение</b>\n"
    "Актуальная дата: 28 августа 2026 г.\n\n"
    "<b>1. Общие положения</b>\n"
    "1.1. Настоящее Пользовательское соглашение регулирует порядок использования "
    "онлайн-сервиса AETHEON (Telegram-бот).\n"
    "1.2. Используя Сервис, Пользователь подтверждает, что полностью ознакомился "
    "с условиями настоящего Соглашения и принимает их.\n"
    "1.3. В случае несогласия с условиями Пользователь обязан прекратить использование Сервиса.\n\n"
    "<b>2. Характер услуг</b>\n"
    "2.1. Сервис предоставляет цифровые товары и услуги нематериального характера.\n"
    "2.2. Пользователь осознаёт, что ценность цифровых товаров заключается в систематизации, "
    "анализе, форме подачи и сопровождении.\n\n"
    "<b>3. Отказ от гарантий</b>\n"
    "3.1. Сервис предоставляется на условиях «как есть» (AS IS).\n"
    "3.2. Администрация не гарантирует бесперебойную и безошибочную работу Сервиса.\n"
    "3.3. Администрация не несёт ответственности за любые прямые или косвенные убытки.\n\n"
    "<b>4. Законность использования</b>\n"
    "4.1. Сервис не предназначен для поощрения противоправной деятельности.\n"
    "4.2. Пользователь обязуется использовать Сервис в рамках применимого законодательства.\n\n"
    "<b>5. Интеллектуальная собственность</b>\n"
    "5.1. Все материалы Сервиса охраняются законодательством об интеллектуальной собственности.\n"
    "5.2. Запрещается копировать и распространять материалы без разрешения правообладателя.\n\n"
    "<b>6. Ограничение доступа</b>\n"
    "6.1. Администрация вправе приостановить доступ при нарушении условий Соглашения.\n\n"
    "<b>7. Платежи и возвраты</b>\n"
    "7.1. Стоимость лицензии составляет {price} RUB и оплачивается единовременно.\n"
    "7.2. Лицензия является цифровым товаром и <b>возврату не подлежит</b>.\n"
    "7.3. Исключением является двойная или ошибочная оплата одного и того же заказа — "
    "излишне списанная сумма возвращается на тот же счёт/карту.\n"
    "7.4. При технических проблемах (ключ не подошёл, ошибка активации) перевыпуск ключа "
    "производится службой поддержки бесплатно.\n\n"
    "<b>8. Контактная информация</b>\n"
    "8.1. По всем вопросам Пользователь может обратиться в службу поддержки: @{support}\n\n"
    "<i>Используя Сервис (включая запуск бота и ввод команды /start), Пользователь "
    "подтверждает, что ознакомлен с настоящим Соглашением и принимает его условия.</i>"
).format(price=PRODUCT_PRICE_RUB, support=SUPPORT_USERNAME)

CONFIRM_BUY_TEXT = (
    "🛒 <b>Оформление покупки лицензии AETHEON</b>\n\n"
    "💰 <b>Цена:</b> <code>{price} RUB</code> — разовый платёж. Вы получаете 1 ключ активации "
    "НАВСЕГДА на один ПК (без подписок и тарифов).\n\n"
    "Перед оплатой, пожалуйста, ознакомьтесь с документами:\n"
    "• 📄 <b>«О продукции и правилах»</b> — раздел в главном меню (все документы внутри);\n"
    "• 📜 Политика конфиденциальности;\n"
    "• 📝 Пользовательское соглашение;\n"
    "• 🚫 Возврат: товар <b>возврату не подлежит</b> (цифровая лицензия выдаётся мгновенно).\n\n"
    "Нажимая <b>«Подтверждаю»</b>, вы подтверждаете, что полностью прочитали и принимаете "
    "указанные документы, ознакомлены со стоимостью лицензии и с тем, что "
    "<b>оплата возврату не подлежит</b>."
).format(price=PRODUCT_PRICE_RUB)

PAYMENT_TARIFFS_TEXT = (
    "💳 <b>Цена лицензии AETHEON</b>\n\n"
    "🏷 <b>Стоимость:</b> <code>{price} RUB</code> — разовый платёж.\n\n"
    "Что входит в лицензию:\n"
    "• 🔑 1 ключ активации <b>НАВСЕГДА</b> на один ПК (без подписок и периодических оплат);\n"
    "• 📦 установочный архив с программой;\n"
    "• 📖 инструкцию по установке и активации;\n"
    "• 💬 поддержку по установке и активации.\n\n"
    "⚠️ <b>Способ оплаты:</b> банковская карта / СБП (через защищённую платёжную ссылку Platega).\n\n"
    "💎 Оплата разовая, никаких тарифов и комиссий с покупателя: 1 ключ — 500 ₽ — и навсегда.\n\n"
    "Для оплаты нажмите кнопку «💎 Купить AETHEON» в главном меню.\n\n"
    "<b>Кодовое слово для согласования: «Платега тест»</b>"
).format(price=PRODUCT_PRICE_RUB)

REFUND_POLICY_TEXT = (
    "🚫 <b>Возврат</b>\n"
    "Актуальная дата: 28 августа 2026 г.\n\n"
    "Продукт — <b>цифровой товар</b> (электронная лицензия), передаётся покупателю мгновенно "
    "(ссылка на скачивание высылается сразу после оплаты, ключ активации — бессрочный).\n\n"
    "⚠️ <b>Товар возврату не подлежит.</b>\n"
    "Купленная лицензия AETHEON (500 ₽, 1 ключ активации навсегда на один ПК) не является "
    "услугой по подписке. Средства за оплаченную лицензию не возвращаются.\n\n"
    "<b>Исключение — двойная или ошибочная оплата</b> одного и того же заказа: излишне "
    "списанная сумма возвращается на тот же счёт/карту.\n\n"
    "<b>Технические проблемы</b> (ключ не подошёл, ошибка активации) решаются службой "
    "поддержки бесплатно — перевыпуском ключа: @{support}\n\n"
    "<i>Оплачивая лицензию, вы подтверждаете и принимаете данное условие.</i>"
).format(support=SUPPORT_USERNAME)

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


# ==================== PLAТЕГА (Platega) API — СОЗДАНИЕ И ПРОВЕРКА ПЛАТЕЖЕЙ ====================

# Платежи создаются через REST API, поэтому никакие платёжные токены в Telegram
# (BotFather -> Payments) не требуются. Достаточно merchant_id и api_key.

_PLATEGA_HEADERS = None
if PLATEGA_MERCHANT_ID and PLATEGA_SECRET:
    _PLATEGA_HEADERS = {
        "X-MerchantId": PLATEGA_MERCHANT_ID,
        "X-Secret": PLATEGA_SECRET,
        "Content-Type": "application/json",
    }


async def _platega_request(session: ClientSession, path: str, method: str = "GET", payload: dict | None = None):
    """Отправляет запрос к API Platega и возвращает JSON (или None при ошибке)."""
    url = f"{PLATEGA_BASE}{path}"
    timeout = ClientTimeout(total=30)
    try:
        async with session.request(
            method, url, json=payload, headers=_PLATEGA_HEADERS, timeout=timeout
        ) as resp:
            if resp.status >= 400:
                body = await resp.text()
                logger.warning("Platega %s %s -> HTTP %s: %s", method, path, resp.status, body)
                return None
            try:
                return await resp.json()
            except Exception:
                return None
    except (ClientError, asyncio.TimeoutError) as exc:
        logger.warning("Platega запрос не удался (%s): %s", method, path, exc)
        return None


async def create_platega_payment(session: ClientSession, chat_id: int, user_id: int, username: str = "") -> dict | None:
    """Создаёт платёжный платёж (ссылку) и возвращает данные платежа."""
    # Поля description / return / failedUrl обязательны по схеме API Platega.
    # В сценарии бота редиректы после оплаты не критичны — ведём их на бота
    # в Telegram (или на общую страницу, если юзернейма нет).
    fallback_return = f"https://t.me/{SUPPORT_USERNAME}"
    payload = {
        "paymentDetails": {
            "amount": PRODUCT_PRICE_RUB,
            "currency": "RUB",
        },
        "description": f"Лицензия AETHEON (lifetime) для Telegram user {user_id}",
        "return": fallback_return,
        "failedUrl": fallback_return,
        # Метаданные обязательны для антифрод-защиты: userId и userName.
        "metadata": {
            "userId": str(user_id),
            "userName": username or f"tg{user_id}",
        },
    }
    data = await _platega_request(session, "/v2/transaction/process", method="POST", payload=payload)
    if not data:
        return None

    txn_id = data.get("transactionId") or data.get("id")
    payment_url = data.get("url") or data.get("paymentUrl") or data.get("qr")
    return {"transaction_id": txn_id, "url": payment_url, "status": data.get("status")}


async def check_platega_payment(session: ClientSession, transaction_id: str) -> dict | None:
    """Запрашивает актуальный статус платежа."""
    if not transaction_id:
        return None
    data = await _platega_request(session, f"/transaction/{transaction_id}", method="GET")
    if not data:
        return None
    return {"status": data.get("status", "").upper()}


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

def is_machine_id_taken(machine_id: str) -> bool:
    """Проверяет, привязан ли Machine ID уже к какой-либо покупке."""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM purchases WHERE machine_id = ? LIMIT 1", (machine_id,))
    row = cursor.fetchone()
    conn.close()
    return row is not None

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
    """Клавиатура раздела «О системе / документация» — хаб всех документов."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="💰 Цена лицензии", callback_data="payment_tariffs"),
        InlineKeyboardButton(text="📜 Политика конфиденциальности", callback_data="privacy_policy")
    )
    builder.row(
        InlineKeyboardButton(text="📝 Пользовательское соглашение", callback_data="user_agreement"),
        InlineKeyboardButton(text="🚫 Возврат", callback_data="refund_policy")
    )
    builder.row(InlineKeyboardButton(text="🔙 В главное меню", callback_data="main_menu"))
    return builder.as_markup()

def get_confirm_keyboard():
    """Клавиатура подтверждения ознакомления перед оплатой."""
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="✅ Подтверждаю, я ознакомлен(а)", callback_data="confirm_terms"))
    builder.row(
        InlineKeyboardButton(text="📄 Документы", callback_data="system_docs"),
        InlineKeyboardButton(text="🔙 В главное меню", callback_data="main_menu")
    )
    return builder.as_markup()

def get_back_keyboard():
    """Клавиатура для возврата в главное меню."""
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="🔙 В главное меню", callback_data="main_menu"))
    return builder.as_markup()

def get_docs_back_keyboard():
    """Клавиатура для возврата из документа в раздел «О продукции и правилах»."""
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="📄 Все документы", callback_data="system_docs"))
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

# Активные платежи Platega: transaction_id -> {user_id, chat_id, created_at (unixts)}
# Фоновая задача периодически опрашивает их статус и вручает ключ при подтверждении.
_pending_payments: dict[str, dict] = {}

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
        f"• Умные задержки между действиями\n"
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
        "<b>1.</b> Нажмите <b>«Купить AETHEON»</b> в главном меню и оплатите счёт (банковская карта / СБП).\n"
        "<b>2.</b> После оплаты бот пришлёт <b>ссылку на скачивание</b> архива и попросит прислать "
        "<b>«Код этого компьютера»</b>.\n"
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
    """Шаг 1 покупки: показать условия и запросить подтверждение ознакомления."""
    await callback.message.edit_text(
        CONFIRM_BUY_TEXT,
        reply_markup=get_confirm_keyboard(),
        parse_mode="HTML"
    )
    await callback.answer()

@router.callback_query(F.data == "confirm_terms")
async def process_confirm_terms(callback: types.CallbackQuery):
    """Шаг 2 покупки: пользователь подтвердил ознакомление → создаём платёж Platega."""
    user_id = callback.from_user.id
    chat_id = callback.message.chat.id

    if not PLATEGA_PAYMENT_AVAILABLE:
        # Платёжные ключи Platega ещё не заданы. Оформление покупки идёт через службу поддержки
        # (ключ выдаётся после подтверждения оплаты вручную).
        _pending_uid.add(user_id)
        demo_text = (
            "🛒 <b>Оформление покупки AETHEON</b>\n\n"
            "Платёжная система (эквайеринг) в настоящий момент проходит подключение, "
            "поэтому онлайн-оплата кнопкой временно недоступна.\n\n"
            f"✅ Вы подтвердили ознакомление с документами и ценой "
            f"(<code>{PRODUCT_PRICE_RUB} RUB</code>).\n\n"
            "Для оформления лицензии:\n"
            "1️⃣ Откройте <code>AETHEON.exe</code> на вашем Windows ПК.\n"
            "2️⃣ Скопируйте <b>«Код этого компьютера»</b> из окна программы.\n"
            "3️⃣ Пришлите этот код сюда и напишите в поддержку @{SUPPORT_USERNAME} — "
            "менеджер подтвердит оплату и выдаст <b>ключ активации</b>.\n\n"
            f"📥 Ссылку на скачивание пришлёт служба поддержки после оформления."
        ).format(SUPPORT_USERNAME=SUPPORT_USERNAME)
        await callback.message.edit_text(demo_text, parse_mode="HTML")
        await callback.answer("Оформление через поддержку: пришлите код компьютера")
        return

    await callback.message.delete()

    # Создаём платёж через Platega REST API
    await callback.message.answer(
        "🛒 <b>Создание платёжной ссылки...</b>\n"
        "Подождите, пожалуйста, несколько секунд.",
        parse_mode="HTML"
    )
    create_error = None
    async with ClientSession() as session:
        payment = await create_platega_payment(
            session, chat_id, user_id,
            username=(callback.from_user.username or ""),
        )

    if not payment or not payment.get("transaction_id") or not payment.get("url"):
        create_error = True

    if create_error:
        await callback.message.answer(
            "⚠️ <b>Не удалось создать платёж. Попробуйте ещё раз через минуту.</b>\n\n"
            f"Если проблема повторяется — напишите в поддержку @{SUPPORT_USERNAME}.",
            parse_mode="HTML"
        )
        await callback.answer()
        return

    transaction_id = payment["transaction_id"]
    payment_url = payment["url"]

    # Запоминаем платёж для фонового опроса статуса
    created_at = int(time.time())
    _pending_payments[transaction_id] = {
        "user_id": user_id,
        "chat_id": chat_id,
        "created_at": created_at,
    }

    payment_text = (
        "💳 <b>Оплата лицензии AETHEON</b>\n\n"
        "ℹ️ Нажмите кнопку <b>«💳 Оплатить»</b> — откроется защищённая платёжная форма.\n"
        f"💰 <b>Сумма:</b> <code>{PRODUCT_PRICE_RUB} RUB</code> (разовый платёж, без подписок).\n\n"
        "После успешной оплаты бот <b>автоматически</b> выдаст вам ссылку на скачивание "
        "архива и запросит <b>«Код этого компьютера»</b> для генерации ключа активации.\n\n"
        "Ссылка действительна в течение нескольких минут. После оплаты возвращайтесь сюда."
    )

    keyboard = InlineKeyboardBuilder()
    keyboard.row(InlineKeyboardButton(text="💳 Оплатить", url=payment_url))
    keyboard.row(InlineKeyboardButton(text="🔙 В главное меню", callback_data="main_menu"))
    await callback.message.answer(payment_text, parse_mode="HTML", reply_markup=keyboard.as_markup())
    await callback.answer()

async def issue_paid_access(chat_id: int, user_id: int):
    """Выдаёт оплатившему пользователю ссылку на архив и переводит в режим
    ожидания «Кода этого компьютера» (ключ генерируется после получения кода)."""
    # Регистрируем покупку (ключ сгенерируем после получения Machine ID)
    register_purchase(
        user_id=user_id,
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
    await bot.send_message(chat_id, success_text, parse_mode="HTML")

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
        await bot.send_message(chat_id, download_text, parse_mode="HTML")
    else:
        logger.warning("ARCHIVE_LINK не задан в .env!")
        await bot.send_message(
            chat_id,
            f"⚠️ <b>Ссылка на скачивание подготавливается на сервере.</b>\n\n"
            f"Мы уже получили вашу оплату. Напишите в поддержку (@{SUPPORT_USERNAME}) — "
            f"вам оперативно передадут ссылку на архив.",
            parse_mode="HTML"
        )

    # После оплаты переводим пользователя в режим ожидания кода компьютера
    _pending_uid.add(user_id)

@router.message(F.text)
async def handle_machine_id(message: types.Message):
    """Приём «Код компьютера» после оплаты и выдача ключа активации."""
    user_id = message.from_user.id
    code = message.text.strip()

    if user_id not in _pending_uid:
        # Юзер НЕ в ожидании кода. Если он шлёт похожий на код текст,
        # а у него уже есть выданный ключ — вежливо объясняем, что повторный
        # ключ на ту же покупку не выдаётся (новая лицензия = новая оплата).
        if is_valid_machine_id(code):
            existing = get_activation(user_id)
            if existing and existing[0]:
                kb2 = InlineKeyboardBuilder()
                kb2.row(InlineKeyboardButton(text="🔑 Мой ключ", callback_data="my_key"))
                kb2.row(InlineKeyboardButton(text="💬 Служба поддержки", callback_data="support"))
                await message.answer(
                    "ℹ️ У вас уже есть <b>активный ключ</b> для этой лицензии.\n\n"
                    "Повторный ключ на ту же покупку не выдаётся. Чтобы получить новую "
                    "лицензию (например, на другой компьютер) — совершите <b>новую покупку</b> "
                    "через меню <b>«💎 Купить AETHEON»</b>, и сможете активировать ещё один ПК.\n\n"
                    "Просмотреть свой ключ или обратиться в поддержку можно кнопками ниже.",
                    parse_mode="HTML",
                    reply_markup=kb2.as_markup()
                )
                return
        # Обычный текст/чат — не по теме, просто игнорируем.
        return

    if not is_valid_machine_id(code):
        kb = InlineKeyboardBuilder()
        kb.row(InlineKeyboardButton(text="↩️ Я передумал / выйти", callback_data="cancel_pending_uid"))
        await message.answer(
            "❌ Похоже, вы ошиблись — это не похоже на код компьютера.\n\n"
            "<b>Как получить «Код этого компьютера»:</b>\n"
            "1. Скачайте и распакуйте архив AETHEON (ссылка выше).\n"
            "2. Запустите <code>AETHEON.exe</code>.\n"
            "3. Скопируйте код из окна <b>«Код этого компьютера»</b> (64 символа, цифры и A–F)\n"
            "4. Пришлите его сюда — без изменений и добавлений.\n\n"
            "Если ошиблись с шагом — нажмите кнопку ниже, чтобы выйти из ожидания кода.\n"
            "<i>Повторного ключа бот не выдаст: на один код компьютера — одна лицензия.</i>",
            parse_mode="HTML",
            reply_markup=kb.as_markup()
        )
        return

    # Проверяем, не привязан ли этот Machine ID уже к другой покупке
    if is_machine_id_taken(code):
        await message.answer(
            "❌ Этот код компьютера уже был использован для активации другой лицензии.\n\n"
            "Каждый код компьютера может быть привязан только к <b>одной лицензии</b>.\n"
            "Если у вас новый ПК — обратитесь в поддержку @{0} для перевыпуска ключа.".format(SUPPORT_USERNAME),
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

@router.callback_query(F.data == "cancel_pending_uid")
async def cancel_pending_uid(callback: types.CallbackQuery):
    """Пользователь решил не вводить код (передумал/ошибся). Снимаем ожидание,
    чтобы он не застревал и не путал — ключ при этом НЕ выдавался и НЕ генерируется."""
    user_id = callback.from_user.id
    _pending_uid.discard(user_id)
    await callback.answer()
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="🔙 В главное меню", callback_data="main_menu"))
    await callback.message.answer(
        "👌 Хорошо, ожидание кода снято.\n\n"
        "Когда будете готовы — вернитесь в меню и повторите оплату. "
        "Лицензия привязывается к одному коду компьютера, так что дубликатов ключей не будет.",
        parse_mode="HTML",
        reply_markup=kb.as_markup()
    )

# ==================== ДОКУМЕНТАЦИЯ / О СИСТЕМЕ ====================

def build_system_docs_text():
    """Развёрнутая официальная документация системы — для платёжной системы и пользователей."""
    payment_state = (
        "✅ активна (реальная оплата через Platega: ссылка на защищённую платёжную "
        "форму, карта/СБП)" if PLATEGA_PAYMENT_AVAILABLE
        else "⏳ ожидает настройки: ключи Platega (PAYMENT_TOKEN = merchant_id:api_key) "
             "в обработке, сейчас оформление покупки проходит через службу поддержки"
    )
    parts = [
        "📄 <b>AETHEON — официальная документация продукта и системы продаж</b>\n",

        "🛍 <b>1. Что продаётся и цена:</b>\n"
        "Цифровой товар — бессрочная лицензия на программное обеспечение AETHEON "
        "(автопоиск вакансий и авто-отклик на hh.ru, Windows).\n"
        "💰 <b>Стоимость лицензии:</b> <code>{price} RUB</code> — единый тариф для всех "
        "пользователей, бессрочная активация на один ПК.\n".format(price=PRODUCT_PRICE_RUB),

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
        "• Пользователь жмёт «Купить AETHEON» → подтверждает ознакомление с правилами → "
        "оплачивает по защищённой платёжной ссылке Platega (карта / СБП).\n"
        "• После оплаты бот выдаёт ссылку на скачивание и просит прислать код компьютера.\n"
        "• По коду компьютера бот рассчитывает и отправляет ключ активации.\n"
        "• <b>Стоимость:</b> <code>{price} RUB</code> — разовая, 1 ключ активации навсегда на один ПК. "
        "Никаких тарифов, подписок и периодических платежей.\n".format(state=payment_state, price=PRODUCT_PRICE_RUB),

        "🔁 <b>5. Политика возврата:</b>\n"
        "• Купленная лицензия (разовый платёж) <b>возврату не подлежит</b> — товар цифровой "
        "и передаётся мгновенно (ссылка + бессрочный ключ).\n"
        "• Исключение: двойная или ошибочная оплата — излишне списанная сумма возвращается.\n"
        "• Технические неполадки решаются перевыпуском ключа, а не возвратом.\n",

        "🤝 <b>6. Гарантии и ответственность:</b>\n"
        "• Продукт поставляется «как есть» для автоматизации поиска работы.\n"
        "• Продавец гарантирует: работоспособность ссылки, корректную выдачу ключа, "
        "перевыпуск ключа при смене ПК.\n"
        "• Покупатель несёт ответственность за законность и правила использования ПО.\n",

        "💬 <b>7. Поддержка:</b>\n"
        f"• Telegram: @{SUPPORT_USERNAME}\n"
        "• Ежедневно 09:00–23:00 (МСК), внутри бота кнопка «Служба поддержки».\n",

        "📜 <b>8. Политика конфиденциальности и Пользовательское соглашение:</b>\n"
        "• Полные тексты документов находятся в этом же разделе — кнопки ниже:\n"
        "   — 📜 «Политика конфиденциальности»;\n"
        "   — 📝 «Пользовательское соглашение»;\n"
        "   — 💳 «Цена лицензии»;\n"
        "   — 🚫 «Возврат».\n"
        "• Используя бота (запуск /start, оплата, покупка), пользователь принимает условия "
        "документов.\n",

        "💳 <b>9. Цена лицензии:</b>\n"
        f"• Стоимость: <code>{PRODUCT_PRICE_RUB} RUB</code> — разовый платёж.\n"
        "• Покупатель получает 1 бессрочный ключ активации на один ПК — НАВСЕГДА.\n"
        "• Без подписок, тарифов и периодических платежей.\n",

        "🔍 <b>Кодовое слово для согласования: «Платега тест»</b>\n",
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

@router.callback_query(F.data == "privacy_policy")
async def process_privacy_policy(callback: types.CallbackQuery):
    """Политика конфиденциальности."""
    await callback.message.edit_text(
        PRIVACY_POLICY_TEXT,
        reply_markup=get_docs_back_keyboard(),
        parse_mode="HTML"
    )
    await callback.answer()

@router.callback_query(F.data == "user_agreement")
async def process_user_agreement(callback: types.CallbackQuery):
    """Пользовательское соглашение."""
    await callback.message.edit_text(
        USER_AGREEMENT_TEXT,
        reply_markup=get_docs_back_keyboard(),
        parse_mode="HTML"
    )
    await callback.answer()

@router.callback_query(F.data == "payment_tariffs")
async def process_payment_tariffs(callback: types.CallbackQuery):
    """Цена лицензии."""
    await callback.message.edit_text(
        PAYMENT_TARIFFS_TEXT,
        reply_markup=get_docs_back_keyboard(),
        parse_mode="HTML"
    )
    await callback.answer()

@router.callback_query(F.data == "refund_policy")
async def process_refund_policy(callback: types.CallbackQuery):
    """Правила возврата."""
    await callback.message.edit_text(
        REFUND_POLICY_TEXT,
        reply_markup=get_docs_back_keyboard(),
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

TERMINAL_PAYMENT_STATUSES = {"CONFIRMED", "CANCELED", "CHARGEBACKED"}


async def poll_pending_payments(session: ClientSession, stop_event: asyncio.Event):
    """Фоновая задача: периодически опрашивает активные платежи Platega.
    При подтверждении — выдаёт доступ и ключ; при отмене/истечении — убирает платёж."""
    ttl_seconds = PLATEGA_PAYMENT_TTL_MIN * 60
    logger.info("Опрос платежей Platega запущен (интервал %s с)", PLATEGA_POLL_INTERVAL)

    while not stop_event.is_set():
        due = list(_pending_payments.keys())
        if due:
            for txn_id in list(due):
                info = _pending_payments.get(txn_id)
                if not info:
                    continue
                status = await check_platega_payment(session, txn_id)
                if status is None:
                    # Не смогли проверить — оставляем платёж до следующего круга
                    continue

                if status.get("status") == "CONFIRMED":
                    await issue_paid_access(info["chat_id"], info["user_id"])
                    _pending_payments.pop(txn_id, None)
                    logger.info("Платёж %s подтверждён (user %s)", txn_id, info["user_id"])
                elif status.get("status") in TERMINAL_PAYMENT_STATUSES:
                    # Отменён/спор — убираем платёж, пользователь не получил доступ
                    if status.get("status") == "CANCELED":
                        try:
                            await bot.send_message(
                                info["chat_id"],
                                "❌ Платёж был отменён или истёк.\n\n"
                                "Вы можете вернуться в меню и попробовать оплатить снова: "
                                "нажмите <b>«💎 Купить AETHEON»</b>.",
                                parse_mode="HTML"
                            )
                        except Exception:
                            pass
                    _pending_payments.pop(txn_id, None)
                    logger.info("Платёж %s закрыт (%s)", txn_id, status.get("status"))
                elif info.get("created_at") and (int(time.time()) - info["created_at"]) > ttl_seconds:
                    # Превышен TTL ссылки — закрываем, не дожидаясь ответа Platega
                    _pending_payments.pop(txn_id, None)
                    logger.info("Платёж %s убран по TTL", txn_id)

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=PLATEGA_POLL_INTERVAL)
        except asyncio.TimeoutError:
            continue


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

    # Фоновая задача опроса платежей Platega (общая aiohttp-сессия)
    stop_event = asyncio.Event()
    async with ClientSession() as session:
        poll_task = asyncio.create_task(poll_pending_payments(session, stop_event))
        logger.info("Бот AETHEON успешно запущен и готов к работе.")
        try:
            await dp.start_polling(bot)
        finally:
            # Останавливаем фоновую задачу опроса платежей
            stop_event.set()
            if not poll_task.done():
                poll_task.cancel()
                await poll_task

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Бот остановлен.")
