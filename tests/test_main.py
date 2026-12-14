import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import main


class MainWorkflowTests(unittest.TestCase):
    def test_ingest_merges_day_notes_saves_once_and_confirms_offset(self):
        bundle = {
            "items": [
                {"type": "text", "content": "nota del migdia", "timestamp": 1700000000, "time_str": "13:00"},
                {"type": "text", "content": "resposta nocturna", "timestamp": 1700032400, "time_str": "22:00"},
            ],
            "last_timestamp": 1700032400,
            "next_offset": 42,
        }
        entry = SimpleNamespace(
            no_snooze=True,
            bed_made=False,
            summary="Resum del dia",
            daily_win="Victòria",
            tomorrow_commitment="Acabar els exercicis de TMM abans de dinar.",
            actionable_feedback="Anàlisi completa del dia.",
        )

        with (
            patch.object(main, "validate_config") as validate,
            patch.object(main, "should_run_scheduled_action", return_value=True),
            patch.object(main, "get_unprocessed_updates", return_value=bundle),
            patch.object(main, "get_last_7_days_entries", return_value={"text": "historial"}),
            patch.object(main, "get_active_goals_context", return_value="- [Examen] TMM"),
            patch.object(main, "process_input_with_gemini", return_value=entry) as process,
            patch.object(main, "create_daily_entry", return_value=("url-1", False)) as create_entry,
            patch.object(main, "send_message") as send_message,
            patch.object(main, "confirm_updates") as confirm_updates,
            patch.object(sys, "argv", ["main.py", "--mode", "ingest"]),
        ):
            main.main()

        validate.assert_called_once_with("ingest")
        process.assert_called_once_with(
            bundle,
            recent_history_text="historial",
            active_goals_text="- [Examen] TMM",
        )
        create_entry.assert_called_once_with(
            entry,
            message_timestamp=1700032400,
            allow_duplicate=False,
        )
        send_message.assert_called_once()
        sent_text = send_message.call_args.args[0]
        self.assertIn("2 notes fusionades", sent_text)
        self.assertIn("Acabar els exercicis de TMM", sent_text)
        self.assertIn("Anàlisi completa del dia.", sent_text)
        self.assertIn("url-1", sent_text)
        confirm_updates.assert_called_once_with(42)

    def test_ingest_skips_duplicate_entry_and_still_confirms_offset(self):
        bundle = {
            "items": [{"type": "text", "content": "resposta", "timestamp": 1700032400, "time_str": "22:00"}],
            "last_timestamp": 1700032400,
            "next_offset": 50,
        }
        entry = SimpleNamespace(
            no_snooze=True,
            bed_made=True,
            summary="Resum",
            daily_win="Victòria",
            tomorrow_commitment="Compromís",
            actionable_feedback="Feedback",
        )

        with (
            patch.object(main, "validate_config"),
            patch.object(main, "should_run_scheduled_action", return_value=True),
            patch.object(main, "get_unprocessed_updates", return_value=bundle),
            patch.object(main, "get_last_7_days_entries", return_value={"text": ""}),
            patch.object(main, "get_active_goals_context", return_value=""),
            patch.object(main, "process_input_with_gemini", return_value=entry),
            patch.object(main, "create_daily_entry", return_value=("url-existent", True)),
            patch.object(main, "send_message") as send_message,
            patch.object(main, "confirm_updates") as confirm_updates,
            patch.object(sys, "argv", ["main.py", "--mode", "ingest"]),
        ):
            main.main()

        self.assertIn("no s'ha duplicat", send_message.call_args.args[0])
        self.assertIn("url-existent", send_message.call_args.args[0])
        confirm_updates.assert_called_once_with(50)

    def test_ingest_does_not_confirm_offset_when_processing_fails(self):
        bundle = {
            "items": [{"type": "text", "content": "resposta", "timestamp": 1700032400, "time_str": "22:00"}],
            "last_timestamp": 1700032400,
            "next_offset": 99,
        }

        with (
            patch.object(main, "validate_config"),
            patch.object(main, "should_run_scheduled_action", return_value=True),
            patch.object(main, "get_unprocessed_updates", return_value=bundle),
            patch.object(main, "get_last_7_days_entries", return_value={"text": ""}),
            patch.object(main, "get_active_goals_context", return_value=""),
            patch.object(main, "process_input_with_gemini", side_effect=RuntimeError("Gemini caigut")),
            patch.object(main, "send_message") as send_message,
            patch.object(main, "confirm_updates") as confirm_updates,
            patch.object(sys, "argv", ["main.py", "--mode", "ingest"]),
        ):
            with self.assertRaises(RuntimeError):
                main.main()

        confirm_updates.assert_not_called()
        self.assertIn("Error a Pòsit", send_message.call_args.args[0])

    def test_prompt_instructions_include_previous_commitment_and_goals(self):
        previous = {
            "date": "2026-12-13",
            "summary": "Dia intens",
            "daily_win": "Entrenament complet",
            "commitment": "Tancar el tema 3 d'MMCS.",
        }
        instructions = main.build_daily_prompt_instructions(
            previous_entry=previous,
            active_goals_text="- [Examen] Examen de TMM | Falten 24 dies",
        )

        self.assertIn("MEMÒRIA ACTIVA D'AHIR", instructions)
        self.assertIn("Tancar el tema 3 d'MMCS.", instructions)
        self.assertIn("Examen de TMM", instructions)

    def test_nudge_sends_reminder_only_when_no_evening_response(self):
        with (
            patch.object(
                main,
                "check_evening_response",
                return_value={"has_evening_response": False, "day_notes_count": 2},
            ),
            patch.object(main, "send_message") as send_message,
        ):
            main.run_nudge()

        send_message.assert_called_once()
        self.assertIn("2 nota/es", send_message.call_args.args[0])

    def test_nudge_skips_when_user_already_replied_in_evening(self):
        with (
            patch.object(
                main,
                "check_evening_response",
                return_value={"has_evening_response": True, "day_notes_count": 1},
            ),
            patch.object(main, "send_message") as send_message,
        ):
            main.run_nudge()

        send_message.assert_not_called()


if __name__ == "__main__":
    unittest.main()
