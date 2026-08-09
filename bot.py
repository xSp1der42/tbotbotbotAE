import os
import sqlite3
import uuid
import logging
import asyncio
from datetime import datetime
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, types, F, Router
from aiogram.filters import CommandStart, Command
from aiogram.types import LabeledPrice, PreCheckoutQuery, FSInputFile, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

# ==================== ЗАГРУЗКА ПЕРЕМЕННЫХ ОКРУЖЕНИЯ ====================
load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
PAYMENT_TOKEN = os.getenv("PAYMENT_TOKEN")
PRODUCT_PRICE_RUB = int(os.getenv("PRODUCT_PRICE_RUB", 1490))
ARCHIVE_NAME = os.getenv("ARCHIVE_NAME", "aetheon.zip")
SUPPORT_USERNAME = os.getenv("SUPPORT_USERNAME", "support")
ADMIN_ID = int(os.getenv("ADMIN_ID", 0))

# Проверка наличия обязательных переменных
if not BOT_TOKEN or not PAYMENT_TOKEN:
    raise ValueError("ОШИБКА: BOT_TOKEN или PAYMENT_TOKEN не найдены в файле .env!")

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

def register_purchase(user_id: int, amount: int, key: str):
    """Регистрация успешной покупки."""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    purchased_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute(
        "INSERT INTO purchases (user_id, amount, activation_key, purchased_at) VALUES (?, ?, ?, ?)",
        (user_id, amount, key, purchased_at)
    )
    conn.commit()
    conn.close()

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
    builder.row(InlineKeyboardButton(text="💬 Служба поддержки", callback_data="support"))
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
        "▫️ <i>Бессрочная лицензия:</i> Покупаете один раз — пользуетесь всегда!\n\n"
        f"💵 <b>Текущая цена:</b> <code>{PRODUCT_PRICE_RUB} RUB</code>"
    )
    await callback.message.edit_text(about_text, reply_markup=get_back_keyboard(), parse_mode="HTML")
    await callback.answer()

@router.callback_query(F.data == "manual")
async def process_manual(callback: types.CallbackQuery):
    """Инструкция по установке и активации."""
    manual_text = (
        "📖 <b>Инструкция по покупке и запуску AETHEON:</b>\n\n"
        "<b>1.</b> Нажмите кнопку <b>«Купить AETHEON»</b> и оплатите счет через ЮKassa.\n"
        "<b>2.</b> Сразу после оплаты бот пришлет вам:\n"
        "   — Уникальный 25-значный лицензионный ключ.\n"
        "   — Архив <code>aetheon.zip</code> с файлами программы.\n"
        "<b>3.</b> Распакуйте архив на вашем ПК с Windows / macOS.\n"
        "<b>4.</b> Запустите программу и вставьте полученный ключ при первом старте.\n"
        "<b>5.</b> Заполните настройки поиска и запустите процесс!"
    )
    await callback.message.edit_text(manual_text, reply_markup=get_back_keyboard(), parse_mode="HTML")
    await callback.answer()

@router.callback_query(F.data == "support")
async def process_support(callback: types.CallbackQuery):
    """Контакты техподдержки."""
    support_text = (
        "🤝 <b>Служба поддержки AETHEON</b>\n\n"
        "Возникли вопросы до покупки или нужна помощь в настройке софта?\n"
        "Наша команда технической поддержки готова помочь вам!\n\n"
        f"👨‍💻 <b>Прямой контакт:</b> @{SUPPORT_USERNAME}\n"
        "⏱ <b>Время работы:</b> С 09:00 до 23:00 МСК"
    )
    await callback.message.edit_text(support_text, reply_markup=get_support_keyboard(), parse_mode="HTML")
    await callback.answer()

# ==================== ОПЛАТА ЧЕРЕЗ ЮКАССУ ====================

@router.callback_query(F.data == "buy_product")
async def process_buy(callback: types.CallbackQuery):
    """Отправка инвойса на оплату."""
    await callback.message.delete()
    
    # Расчет цены в копейках для Telegram Payments (1 рубль = 100 копеек)
    prices = [LabeledPrice(label="Лицензия AETHEON (Lifetime)", amount=PRODUCT_PRICE_RUB * 100)]
    
    await callback.message.answer_invoice(
        title="ПО AETHEON — hh.ru Auto-Bot",
        description="Бессрочная лицензия + Архив с приложением + Инструкция по настройке.",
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
    """Обработка успешной оплаты."""
    # Генерация уникального ключа активации
    raw_uuid = uuid.uuid4().hex.upper()
    activation_key = f"AETH-{raw_uuid[:4]}-{raw_uuid[4:8]}-{raw_uuid[8:12]}-{raw_uuid[12:16]}"
    
    # Сохранение покупки в базу данных
    register_purchase(
        user_id=message.from_user.id,
        amount=PRODUCT_PRICE_RUB,
        key=activation_key
    )
    
    success_text = (
        "🎉 <b>Оплата прошла успешно!</b>\n\n"
        "Благодарим вас за приобретение программы <b>AETHEON</b>.\n\n"
        f"🔑 <b>Ваш лицензионный ключ:</b>\n"
        f"<code>{activation_key}</code>\n"
        "<i>(Нажмите на код выше, чтобы скопировать его)</i>\n\n"
        "Ниже автоматически отправляется архив с программой..."
    )
    await message.answer(success_text, parse_mode="HTML")
    
    # Проверка наличия и отправка архива с приложением
    if os.path.exists(ARCHIVE_NAME):
        try:
            document = FSInputFile(path=ARCHIVE_NAME, filename=ARCHIVE_NAME)
            await message.answer_document(
                document=document,
                caption="📦 <b>Архив с программой AETHEON</b>\n\nРаспакуйте его в любую папку и следуйте инструкции из файла Readme.",
                parse_mode="HTML"
            )
        except Exception as e:
            logger.error(f"Ошибка при отправке файла: {e}")
            await message.answer(
                f"❌ Произошел сбой при передаче архива.\n"
                f"Пожалуйста, свяжитесь с поддержкой (@{SUPPORT_USERNAME}), "
                f"передав ваш лицензионный ключ, вам отправят файл вручную.",
                parse_mode="HTML"
            )
    else:
        logger.warning(f"Файл {ARCHIVE_NAME} не найден в рабочей директории бота!")
        await message.answer(
            f"⚠️ <b>Файл архива подготавливается на сервере.</b>\n\n"
            f"Пожалуйста, напишите в поддержку (@{SUPPORT_USERNAME}), "
            f"указав ваш ключ: <code>{activation_key}</code>, вам оперативно передадут архив.",
            parse_mode="HTML"
        )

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
        f"💰 Общая выручка: <b>{total_revenue} RUB</b>"
    )
    await message.answer(admin_text, parse_mode="HTML")

# ==================== ЗАПУСК БОТА ====================

async def main():
    # Создаем базу данных при запуске, если она отсутствует
    init_db()
    
    # Регистрируем роутер в диспетчере
    dp.include_router(router)
    
    # Удаляем застрявшие обновления перед запуском
    await bot.delete_webhook(drop_pending_updates=True)
    
    logger.info("Бот AETHEON успешно запущен и готов к работе.")
    await dp.start_polling(bot)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Бот остановлен.")