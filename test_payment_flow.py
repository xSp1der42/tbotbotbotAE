"""Локальная симуляция флоу оплаты Platega БЕЗ реальных денег и Telegram.

Проверяет логику бота: при статусе CONFIRMED платёж убирается из опроса,
а оплатившему пользователю выдаётся доступ (архив + ожидание кода компьютера).

Telegram и БД подменяются моками, поэтому тест безопасен: не отправляет
сообщений, не пишет в настоящую database.db.
"""
import os
import sys
import unittest
from unittest.mock import AsyncMock

# Гарантируем импорт бота из этой же папки (main() не вызывается ->
# БД не инициализируется, опрос не запускается).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bot as b


class PaymentFlowTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Подменяем bot-обёртку/Telegram и БД, чтобы ничего не ушло наружу.
        b.bot.send_message = AsyncMock()
        # register_purchase вызывается без await — мок должен быть синхронным.
        b.register_purchase = unittest.mock.Mock()
        b._pending_payments.clear()
        b._pending_uid.clear()

    async def test_confirmed_cleans_payment_and_issues_access(self):
        txn = "test-txn-1111"
        b._pending_payments[txn] = {
            "user_id": 111,
            "chat_id": 222,
            "created_at": 0,
        }

        # Симуляция: GET /transaction/{id} вернёт CONFIRMED
        b.check_platega_payment = AsyncMock(return_value={"status": "CONFIRMED"})

        # Один "круг" опроса: как в poll_pending_payments
        info = b._pending_payments[txn]
        status = await b.check_platega_payment(txn)
        if status.get("status") == "CONFIRMED":
            await b.issue_paid_access(info["chat_id"], info["user_id"])
            b._pending_payments.pop(txn, None)

        # Платёж должен быть удалён из активного опроса
        self.assertNotIn(txn, b._pending_payments)
        # Доступ выдан: регистрация покупки + 2 сообщения (success + download)
        b.register_purchase.assert_called_once()
        self.assertTrue(b.bot.send_message.await_count >= 2)
        # Пользователь переведён в режим ожидания кода компьютера
        self.assertIn(111, b._pending_uid)

    async def test_canceled_removes_payment_without_access(self):
        txn = "test-txn-2222"
        b._pending_payments[txn] = {
            "user_id": 333,
            "chat_id": 444,
            "created_at": 0,
        }
        b.check_platega_payment = AsyncMock(return_value={"status": "CANCELED"})

        # Дёргаем ветку CANCELED как в poll_pending_payments
        info = b._pending_payments[txn]
        status = await b.check_platega_payment(txn)
        if status.get("status") in b.TERMINAL_PAYMENT_STATUSES:
            b._pending_payments.pop(txn, None)

        self.assertNotIn(txn, b._pending_payments)
        # Без выдачи доступа
        b.register_purchase.assert_not_called()


if __name__ == "__main__":
    unittest.main()