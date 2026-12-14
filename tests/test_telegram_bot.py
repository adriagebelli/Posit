import unittest
from datetime import datetime
from unittest.mock import Mock, patch

from src import telegram_bot


class TelegramBotTests(unittest.TestCase):
    def test_collects_all_user_updates_in_order_without_confirming_yet(self):
        payload = {
            "result": [
                {"update_id": 10, "message": {"chat": {"id": 999}, "date": 1700000000, "text": "other"}},
                {"update_id": 11, "message": {"chat": {"id": 12345}, "date": 1700003600, "text": "primera nota"}},
                {"update_id": 12, "message": {"chat": {"id": 12345}, "date": 1700007200, "text": "segona nota"}},
            ]
        }
        response = Mock()
        response.json.return_value = payload

        with (
            patch.object(telegram_bot, "TELEGRAM_CHAT_ID", "12345"),
            patch.object(telegram_bot, "_get_saved_offset", return_value=0),
            patch.object(telegram_bot, "_save_offset") as save_offset,
            patch.object(telegram_bot.requests, "get", return_value=response) as req_get,
        ):
            bundle = telegram_bot.get_unprocessed_updates()

        self.assertIsNotNone(bundle)
        self.assertEqual([item["content"] for item in bundle["items"]], ["primera nota", "segona nota"])
        self.assertEqual(bundle["last_timestamp"], 1700007200)
        self.assertEqual(bundle["next_offset"], 13)
        save_offset.assert_not_called()
        self.assertNotIn("offset", req_get.call_args.kwargs["params"])

    def test_returns_none_when_telegram_has_no_pending_updates(self):
        response = Mock()
        response.json.return_value = {"result": []}

        with (
            patch.object(telegram_bot, "_get_saved_offset", return_value=0),
            patch.object(telegram_bot.requests, "get", return_value=response),
        ):
            self.assertIsNone(telegram_bot.get_unprocessed_updates())

    def test_confirm_updates_acknowledges_offset_on_telegram_and_saves_locally(self):
        response = Mock()

        with (
            patch.object(telegram_bot, "_save_offset") as save_offset,
            patch.object(telegram_bot.requests, "get", return_value=response) as req_get,
        ):
            telegram_bot.confirm_updates(25)

        self.assertEqual(req_get.call_args.kwargs["params"], {"offset": 25, "timeout": 0})
        save_offset.assert_called_once_with(25)

    def test_check_evening_response_distinguishes_day_notes_from_evening_reply(self):
        now = datetime.now(telegram_bot.MADRID_TZ)
        day_ts = int(now.replace(hour=14, minute=0, second=0, microsecond=0).timestamp())
        evening_ts = int(now.replace(hour=22, minute=15, second=0, microsecond=0).timestamp())

        day_only_response = Mock()
        day_only_response.json.return_value = {
            "result": [
                {"update_id": 1, "message": {"chat": {"id": 12345}, "date": day_ts, "text": "nota del migdia"}},
            ]
        }

        with (
            patch.object(telegram_bot, "TELEGRAM_CHAT_ID", "12345"),
            patch.object(telegram_bot, "_get_saved_offset", return_value=0),
            patch.object(telegram_bot, "_save_offset") as save_offset,
            patch.object(telegram_bot.requests, "get", return_value=day_only_response),
        ):
            status = telegram_bot.check_evening_response(since_hour=21, since_minute=50)

        self.assertFalse(status["has_evening_response"])
        self.assertEqual(status["day_notes_count"], 1)
        save_offset.assert_not_called()

        with_evening_response = Mock()
        with_evening_response.json.return_value = {
            "result": [
                {"update_id": 1, "message": {"chat": {"id": 12345}, "date": day_ts, "text": "nota del migdia"}},
                {"update_id": 2, "message": {"chat": {"id": 12345}, "date": evening_ts, "text": "tancament nocturn"}},
            ]
        }

        with (
            patch.object(telegram_bot, "TELEGRAM_CHAT_ID", "12345"),
            patch.object(telegram_bot, "_get_saved_offset", return_value=0),
            patch.object(telegram_bot.requests, "get", return_value=with_evening_response),
        ):
            status_evening = telegram_bot.check_evening_response(since_hour=21, since_minute=50)

        self.assertTrue(status_evening["has_evening_response"])
        self.assertEqual(status_evening["day_notes_count"], 2)

    def test_send_message_splits_long_texts_below_telegram_limit(self):
        long_text = ("Paràgraf llarg de prova.\n\n" * 250).strip()
        response = Mock()
        response.json.return_value = {"ok": True}

        with (
            patch.object(telegram_bot, "TELEGRAM_CHAT_ID", "12345"),
            patch.object(telegram_bot.requests, "post", return_value=response) as req_post,
        ):
            telegram_bot.send_message(long_text)

        self.assertGreater(req_post.call_count, 1)
        for call in req_post.call_args_list:
            self.assertLessEqual(len(call.kwargs["json"]["text"]), telegram_bot.MAX_TELEGRAM_CHARS)


if __name__ == "__main__":
    unittest.main()
