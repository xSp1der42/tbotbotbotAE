"""Локальная симуляция флоу оплаты Platega БЕЗ реальных денег и Telegram.

Проверяет ВАЖНУЮ автоматику:
- при статусе CONFIRMED платёж убирается из опроса и выдаётся доступ
  (успех + ссылка на архив + перевод в режим ожидания «Кода компьютера»)
- при CANCELED платёж убирается БЕЗ выдачи доступа

Тест гоняет НАСТОЯЩИЙ poll_pending_payments (один круг), чтобы совпадать
с боевой логикой bot.py. Сеть (check_platega_payment) и БД (register_purchase)
подменяются моками, Telegram перехватывается — поэтому ничего не отправляется
и не пишется в настоящую database.db.
"""
import asyncio
import os
import sys
import unittest
from unittest.mock import AsyncMock, Mock

# Гарантируем импорт бота из этой же папки. main() НЕ вызывается ->
# БД не инициализируется, настоящий опрос не запускается, бот не стартует.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bot as b


async def fake_check(session, txn_id) -> dict:
    """Фейковый статус из таблицы, без обращения к Platega."""
    return {"status": b._fake_statuses[txn_id]}


class PaymentFlowTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Telegram в боте → мок (не уходит наружу).
        b.bot.send_message = AsyncMock()
        # БД-запись покупки → мок (register_purchase вызывается без await).
        b.register_purchase = Mock()
        # Запись активации (ключ+MachineID) → мок (без записи в БД).
        b.update_activation = Mock()
        b._pending_payments.clear()
        b._pending_uid.clear()
        # Минимальный интервал, чтобы один круг отработал почти мгновенно.
        self._old_interval = b.PLATEGA_POLL_INTERVAL
        b.PLATEGA_POLL_INTERVAL = 0.05
        # Статусы по транзакции, возвращаемые фейк-чеком.
        b._fake_statuses = {}

    async def asyncTearDown(self):
        b.PLATEGA_POLL_INTERVAL = self._old_interval

    async def _run_one_round(self):
        """Запускает пустой ClientSession-мок и одну итерацию poll_pending_payments."""
        session = Mock()
        stop = asyncio.Event()
        task = asyncio.create_task(b.poll_pending_payments(session, stop))
        # Даём задаче отработать хотя бы один круг опроса.
        await asyncio.sleep(0.2)
        stop.set()
        await asyncio.wait_for(task, timeout=2)

    async def test_confirmed_issues_access(self):
        txn = "test-confirmed-1111"
        b._pending_payments[txn] = {"user_id": 111, "chat_id": 222, "created_at": 0}
        b._fake_statuses[txn] = "CONFIRMED"
        b.check_platega_payment = AsyncMock(side_effect=fake_check)

        await self._run_one_round()

        self.assertNotIn(txn, b._pending_payments)
        # Доступ выдан: регистрация покупки + >=2 сообщения (success + download)
        b.register_purchase.assert_called_once()
        self.assertGreaterEqual(b.bot.send_message.await_count, 2)
        # Пользователь переведён в режим ожидания «Кода компьютера»
        self.assertIn(111, b._pending_uid)

    async def test_canceled_removes_without_access(self):
        txn = "test-canceled-2222"
        b._pending_payments[txn] = {"user_id": 333, "chat_id": 444, "created_at": 0}
        b._fake_statuses[txn] = "CANCELED"
        b.check_platega_payment = AsyncMock(side_effect=fake_check)

        await self._run_one_round()

        self.assertNotIn(txn, b._pending_payments)
        # Покупка НЕ зарегистрирована, доступ не выдан.
        b.register_purchase.assert_not_called()
        self.assertNotIn(333, b._pending_uid)

    async def test_missclick_code_does_not_issue_key(self):
        """Юзер в режиме ожидания кода прислал мусор -> ключ НЕ генерируется,
        платёж НЕ создаётся, только понятное сообщение + варианты."""
        # Имитируем пользователя, который оплатил и ждёт код.
        b._pending_uid.add(555)
        # reset register_purchase для изоляции
        b.register_purchase.reset_mock()
        b.bot.send_message.reset_mock()

        # Мок aiogram message: текст = мусор (не 64-hex)
        msg = Mock()
        msg.text = "привет, я случайно нажал лишнюю кнопку"
        msg.from_user.id = 555
        msg.answer = AsyncMock()

        # Прямой вызов: handle_machine_id ждёт message.text
        # Но message.answer вызывается как await message.answer(...)
        await b.handle_machine_id(msg)

        # Был ответ (объяснение), но НЕ выдача ключа
        msg.answer.assert_awaited()
        # register_purchase/update_activation НЕ вызывались -> ключ не выдан
        b.register_purchase.assert_not_called()
        b.update_activation.assert_not_called()

    async def test_second_key_without_new_purchase_is_blocked(self):
        """Юзер УЖЕ имеет активный ключ (не в _pending_uid) и шлёт ещё один
        валидный 64-hex код -> бот отвергает и не выдаёт второй ключ."""
        valid_code = "A" * 64
        # У юзера есть активный ключ (get_activation вернёт непустой ключ)
        b.get_activation = Mock(return_value=("AETH-xxxx-xxxx-xxxx-xxxx", "B" * 64))
        b._pending_uid.discard(777)
        b.register_purchase.reset_mock()
        b.update_activation.reset_mock()

        msg = Mock()
        msg.text = valid_code
        msg.from_user.id = 777
        msg.answer = AsyncMock()

        await b.handle_machine_id(msg)

        msg.answer.assert_awaited()
        # Ключ НЕ выдан повторно
        b.update_activation.assert_not_called()
        b.register_purchase.assert_not_called()

    async def test_new_purchase_allows_new_key(self):
        """После НОВОЙ покупки юзер снова в _pending_uid и может ввести
        другой код -> второй (новый) ключ выдается корректно."""
        valid_code = "C" * 64
        b._pending_uid.add(888)
        # Есть старая лицензия, но юзер купил новую и ждёт новый код
        b.get_activation = Mock(return_value=("OLD-KEY", "D" * 64))
        b.update_activation.reset_mock()

        msg = Mock()
        msg.text = valid_code
        msg.from_user.id = 888
        msg.answer = AsyncMock()

        # Мок make_key, чтобы не зависеть от SECRET
        b.make_key = Mock(return_value="AETH-NEW-KEY")

        await b.handle_machine_id(msg)

        # Новый ключ выдан и сохранён
        b.update_activation.assert_called_once()
        msg.answer.assert_awaited()
        # Ожидание снято -> второй раз не выдаст ещё ключ без новой покупки
        self.assertNotIn(888, b._pending_uid)

    async def test_second_key_without_new_purchase_is_blocked(self):
        """Юзер УЖЕ имеет активный ключ (не в _pending_uid) и шлёт ещё один
        валидный 64-hex код -> бот отвергает и не выдаёт второй ключ."""
        valid_code = "A" * 64
        # У юзера есть активный ключ (get_activation вернёт непустой ключ)
        b.get_activation = Mock(return_value=("AETH-xxxx-xxxx-xxxx-xxxx", "B" * 64))
        b._pending_uid.discard(777)
        b.register_purchase.reset_mock()
        b.update_activation.reset_mock()

        msg = Mock()
        msg.text = valid_code
        msg.from_user.id = 777
        msg.answer = AsyncMock()

        await b.handle_machine_id(msg)

        msg.answer.assert_awaited()
        # Ключ НЕ выдан повторно
        b.update_activation.assert_not_called()
        b.register_purchase.assert_not_called()

    async def test_new_purchase_allows_new_key(self):
        """После НОВОЙ покупки юзер снова в _pending_uid и может ввести
        другой код -> второй (новый) ключ выдается корректно."""
        valid_code = "C" * 64
        b._pending_uid.add(888)
        # Есть старая лицензия, но юзер купил новую и ждёт новый код
        b.get_activation = Mock(return_value=("OLD-KEY", "D" * 64))
        b.update_activation.reset_mock()

        msg = Mock()
        msg.text = valid_code
        msg.from_user.id = 888
        msg.answer = AsyncMock()

        # Мок make_key, чтобы не зависеть от SECRET
        b.make_key = Mock(return_value="AETH-NEW-KEY")

        await b.handle_machine_id(msg)

        # Новый ключ выдан и сохранён
        b.update_activation.assert_called_once()
        msg.answer.assert_awaited()
        # Ожидание снято -> второй раз не выдаст ещё ключ без новой покупки
        self.assertNotIn(888, b._pending_uid)


if __name__ == "__main__":
    unittest.main()