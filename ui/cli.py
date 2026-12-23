"""Console entry point for running or previewing new activities."""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Sequence

from . import bridge
from .config_store import ConfigInvalid, ConfigStore
from .runner import DreeveApiError, run_all_activities
from .settings import Settings
from .validation import validate_config


def _print_report(report: dict) -> None:
    action = report["action"]
    is_preview = action == "test"
    processed_count = report["processed_count"]
    label = "preview" if is_preview else "run"
    outcome = "would update" if is_preview else "updated"
    print(
        f"{label.capitalize()} complete: scanned {report['scanned_count']} "
        f"unseen activities, {report['eligible_count']} eligible, "
        f"{processed_count} {outcome}."
    )
    for result in report["results"]:
        line = f"Activity {result['activity_id']}: {result['status']}"
        if result.get("reason"):
            line += f" ({result['reason']})"
        print(line)
        if is_preview and result.get("proposed"):
            current = result["current"]
            proposed = result["proposed"]
            print(f"  Current:  {current['title']!r} / {current['description']!r}")
            print(f"  Proposed: {proposed['title']!r} / {proposed['description']!r}")


def _load_config(config_path: Path) -> dict:
    if not config_path.is_file():
        raise ConfigInvalid(
            f"Configuration file not found: {config_path}. "
            "Create config.json using the web UI first."
        )
    return ConfigStore(config_path, validate_config).load()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run or preview processing of unseen Dreeve activities.")
    parser.add_argument(
        "command", nargs="?", choices=("run", "preview"), default="run",
        help="run applies updates; preview shows proposed changes without applying them "
        "(default: run)")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s: %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    try:
        settings = Settings.from_env()
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        bridge.load(settings.data_dir)
        config = _load_config(bridge.const.CONFIG_FILE)
        report = run_all_activities(
            config, "test" if args.command == "preview" else "run")
    except (ConfigInvalid, DreeveApiError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    _print_report(report)
    return 1 if any(result["status"] == "error" for result in report["results"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
