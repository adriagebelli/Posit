import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import main


class IngestWorkflowTests(unittest.TestCase):
    def test_processes_each_reply_and_sends_feedback(self):
        entry = SimpleNamespace(
            no_snooze=True,
            bed_made=False,
            summary="Resum del dia",
            daily_win="Victòria",
            actionable_feedback="Fes el pas següent.",
        )

        with (
            patch.object(main, "validate_config"),
            patch.object(
                main,
                "get_unprocessed_updates",
                side_effect=[
                    {"type": "text", "content": "primera resposta"},
                    {"type": "text", "content": "segona resposta"},
                    None,
                ],
            ),
            patch.object(main, "process_input_with_gemini", return_value=entry) as process,
            patch.object(main, "create_daily_entry", side_effect=["url-1", "url-2"]),
            patch.object(main, "send_message") as send_message,
            patch.object(sys, "argv", ["main.py", "--mode", "ingest"]),
        ):
            main.main()

        self.assertEqual(process.call_count, 2)
        self.assertEqual(send_message.call_count, 2)
        self.assertIn("Fes el pas següent.", send_message.call_args_list[0].args[0])
        self.assertIn("url-2", send_message.call_args_list[1].args[0])


if __name__ == "__main__":
    unittest.main()
