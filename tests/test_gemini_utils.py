import unittest
from unittest.mock import patch

from src import gemini_utils


class TemporaryGeminiError(Exception):
    def __init__(self, code):
        self.code = code


class GeminiRetryTests(unittest.TestCase):
    def test_retries_temporary_errors_then_returns_result(self):
        generate = unittest.mock.Mock(
            side_effect=[TemporaryGeminiError(503), TemporaryGeminiError(503), "result"]
        )

        with (
            patch.object(gemini_utils, "APIError", TemporaryGeminiError),
            patch.object(gemini_utils.time, "sleep") as sleep,
        ):
            self.assertEqual(gemini_utils.generate_content_with_retry(generate), "result")

        self.assertEqual(generate.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2])

    def test_does_not_retry_non_transient_errors(self):
        generate = unittest.mock.Mock(side_effect=TemporaryGeminiError(400))

        with (
            patch.object(gemini_utils, "APIError", TemporaryGeminiError),
            patch.object(gemini_utils.time, "sleep") as sleep,
        ):
            with self.assertRaises(TemporaryGeminiError):
                gemini_utils.generate_content_with_retry(generate)

        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
