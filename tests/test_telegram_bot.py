import unittest
from unittest.mock import patch

from src import telegram_bot


class TelegramUpdatesTests(unittest.TestCase):
    def test_reads_updates_in_order_and_skips_other_chats(self):
        offset = 0
        responses = [
            {"result": [
                {"update_id": 10, "message": {"chat": {"id": 99}, "text": "other"}},
                {"update_id": 11, "message": {"chat": {"id": telegram_bot.TELEGRAM_CHAT_ID}, "text": "first"}},
                {"update_id": 12, "message": {"chat": {"id": telegram_bot.TELEGRAM_CHAT_ID}, "text": "second"}},
            ]},
            {"result": [
                {"update_id": 11, "message": {"chat": {"id": telegram_bot.TELEGRAM_CHAT_ID}, "text": "first"}},
                {"update_id": 12, "message": {"chat": {"id": telegram_bot.TELEGRAM_CHAT_ID}, "text": "second"}},
            ]},
            {"result": [
                {"update_id": 12, "message": {"chat": {"id": telegram_bot.TELEGRAM_CHAT_ID}, "text": "second"}},
            ]},
        ]

        def get_updates(_url, params):
            self.assertEqual(params["offset"], offset)
            response = unittest.mock.Mock()
            response.json.return_value = responses.pop(0)
            return response

        def save_offset(value):
            nonlocal offset
            offset = value

        with (
            patch.object(telegram_bot, "_get_saved_offset", side_effect=lambda: offset),
            patch.object(telegram_bot, "_save_offset", side_effect=save_offset),
            patch.object(telegram_bot.requests, "get", side_effect=get_updates),
        ):
            self.assertEqual(
                telegram_bot.get_unprocessed_updates(),
                {"type": "text", "content": "first"},
            )
            self.assertEqual(
                telegram_bot.get_unprocessed_updates(),
                {"type": "text", "content": "second"},
            )

        self.assertEqual(offset, 13)

    def test_returns_none_when_telegram_has_no_pending_updates(self):
        response = unittest.mock.Mock()
        response.json.return_value = {"result": []}

        with patch.object(telegram_bot.requests, "get", return_value=response):
            self.assertIsNone(telegram_bot.get_unprocessed_updates())


if __name__ == "__main__":
    unittest.main()
