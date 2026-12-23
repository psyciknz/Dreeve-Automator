import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from ui.activity_log import ActivityHistory, ActivityLogError
from ui.settings import Settings


class ActivityHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.data_dir = Path(self.temp_dir.name)

    def test_only_successful_updates_are_written_as_daily_array(self):
        history = ActivityHistory(self.data_dir)
        history.append_results([
            {
                "activity_id": "activity-1",
                "status": "applied",
                "current": {"title": "Morning Run", "description": ""},
                "proposed": {"title": "Easy Run", "description": "Good job"},
            },
            {"activity_id": "activity-2", "status": "skipped"},
            {"activity_id": "activity-3", "status": "error"},
        ], today=date(2026, 12, 24))

        log_file = self.data_dir / "activity-logs" / "2026-12-24.json"
        self.assertEqual(json.loads(log_file.read_text(encoding="utf8")), [{
            "activity_id": "activity-1",
            "old_title": "Morning Run",
            "old_description": "",
            "new_title": "Easy Run",
            "new_description": "Good job",
        }])
        self.assertEqual(history.list_entries(today=date(2026, 12, 24)), [{
            "date": "2026-12-24",
            "activity_id": "activity-1",
            "old_title": "Morning Run",
            "old_description": "",
            "new_title": "Easy Run",
            "new_description": "Good job",
        }])

    def test_no_empty_day_is_created(self):
        history = ActivityHistory(self.data_dir)

        history.append_results([{"activity_id": "activity-1", "status": "skipped"}])

        self.assertFalse((self.data_dir / "activity-logs").exists())

    def test_prune_keeps_the_configured_number_of_days_and_ignores_empty_arrays(self):
        history = ActivityHistory(self.data_dir, retention_days=30)
        log_dir = self.data_dir / "activity-logs"
        log_dir.mkdir()
        (log_dir / "2026-01-02.json").write_text("[]", encoding="utf8")
        (log_dir / "2026-01-03.json").write_text(
            '[{"activity_id":"kept"}]', encoding="utf8")
        (log_dir / "2026-01-04.json").write_text("[]", encoding="utf8")

        history.prune(today=date(2026, 2, 1))

        self.assertFalse((log_dir / "2026-01-02.json").exists())
        self.assertTrue((log_dir / "2026-01-03.json").exists())
        self.assertTrue((log_dir / "2026-01-04.json").exists())
        self.assertEqual(
            [entry["date"] for entry in history.list_entries(today=date(2026, 2, 1))],
            ["2026-01-03"],
        )

    def test_invalid_daily_json_is_reported(self):
        history = ActivityHistory(self.data_dir)
        log_dir = self.data_dir / "activity-logs"
        log_dir.mkdir()
        (log_dir / "2026-12-24.json").write_text("{}", encoding="utf8")

        with self.assertRaises(ActivityLogError):
            history.list_entries(today=date(2026, 12, 24))

    def test_retention_can_be_configured_and_rejects_invalid_values(self):
        with patch.dict(os.environ, {"DREEVE_LOG_RETENTION_DAYS": "45"}):
            self.assertEqual(Settings.from_env().log_retention_days, 45)
        with patch.dict(os.environ, {"DREEVE_LOG_RETENTION_DAYS": "0"}):
            with self.assertRaisesRegex(ValueError, "positive integer"):
                Settings.from_env()


if __name__ == "__main__":
    unittest.main()
