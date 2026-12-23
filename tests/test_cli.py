import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ui import cli


class CliTestCase(unittest.TestCase):
    def invoke(self, args, report):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        data_dir = Path(temp_dir.name)
        config_path = data_dir / "config.json"
        config_path.write_text("{}", encoding="utf8")
        settings = SimpleNamespace(data_dir=data_dir)
        config = {"dreeve_url": "http://example.test"}
        output = io.StringIO()
        with (
            patch.object(cli.Settings, "from_env", return_value=settings),
            patch.object(cli.bridge, "load"),
            patch.object(
                cli.bridge, "const",
                SimpleNamespace(CONFIG_FILE=config_path), create=True),
            patch.object(cli, "ConfigStore") as config_store,
            patch.object(cli, "run_all_activities", return_value=report) as run_all,
            contextlib.redirect_stdout(output),
        ):
            config_store.return_value.load.return_value = config
            exit_code = cli.main(args)
        return exit_code, output.getvalue(), run_all, config

    def test_preview_uses_test_action_and_prints_proposed_changes(self):
        report = {
            "action": "test",
            "scanned_count": 1,
            "eligible_count": 1,
            "processed_count": 1,
            "results": [{
                "activity_id": "activity-1",
                "status": "preview",
                "current": {"title": "Morning Run", "description": ""},
                "proposed": {"title": "Easy Run", "description": "Nice work"},
            }],
        }

        exit_code, output, run_all, config = self.invoke(["preview"], report)

        self.assertEqual(exit_code, 0)
        run_all.assert_called_once_with(config, "test")
        self.assertIn("Current:  'Morning Run' / ''", output)
        self.assertIn("Proposed: 'Easy Run' / 'Nice work'", output)

    def test_run_is_the_default_command(self):
        report = {
            "action": "run",
            "scanned_count": 0,
            "eligible_count": 0,
            "processed_count": 0,
            "results": [],
        }

        exit_code, output, run_all, config = self.invoke([], report)

        self.assertEqual(exit_code, 0)
        run_all.assert_called_once_with(config, "run")
        self.assertIn("Run complete", output)

    def test_activity_errors_return_nonzero(self):
        report = {
            "action": "run",
            "scanned_count": 1,
            "eligible_count": 1,
            "processed_count": 0,
            "results": [{"activity_id": "activity-1", "status": "error"}],
        }

        exit_code, _, _, _ = self.invoke(["run"], report)

        self.assertEqual(exit_code, 1)


if __name__ == "__main__":
    unittest.main()
