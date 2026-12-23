"""Console entry point for running or previewing new activities."""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Sequence

from . import bridge
from .activity_log import ActivityHistory, ActivityLogError
from .config_store import ConfigInvalid, ConfigStore
from .runner import DreeveApiError, run_all_activities
from .settings import Settings
from .validation import validate_config


def _print_table(report: dict) -> None:
    is_preview = report["action"] == "test"
    records = [
        result for result in report["results"]
        if result["status"] == ("preview" if is_preview else "applied")
    ]
    label = "Preview" if is_preview else "Run"
    outcome = "would update" if is_preview else "updated"
    print(
        f"{label} complete: scanned {report['scanned_count']} unseen activities, "
        f"{report['eligible_count']} eligible, {report['processed_count']} {outcome}."
    )
    if records:
        headings = ("Activity ID", "Old title", "New title")
        rows = [
            (
                str(result["activity_id"]),
                str((result.get("current") or {}).get("title") or ""),
                str((result.get("proposed") or {}).get("title") or ""),
            )
            for result in records
        ]
        widths = [
            max(len(headings[index]), *(len(row[index]) for row in rows))
            for index in range(len(headings))
        ]
        separator = "+-" + "-+-".join("-" * width for width in widths) + "-+"
        print(separator)
        print("| " + " | ".join(
            headings[index].ljust(widths[index]) for index in range(len(headings))
        ) + " |")
        print(separator)
        for row in rows:
            print("| " + " | ".join(
                row[index].ljust(widths[index]) for index in range(len(row))
            ) + " |")
        print(separator)
    else:
        print("No activities were updated." if not is_preview else "No activities would be updated.")

    for result in report["results"]:
        if result["status"] == "error":
            print(
                f"Error processing activity {result['activity_id']}: "
                f"{result.get('reason', 'Unknown error')}",
                file=sys.stderr,
            )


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
    parser.add_argument(
        "--format", choices=("table", "json"), default="table",
        help="report format (default: table)")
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
        history = ActivityHistory(
            settings.data_dir,
            config.get("activity_log_retention_days", settings.log_retention_days),
        )
        history.prune()
        report = run_all_activities(
            config, "test" if args.command == "preview" else "run")
        if args.command == "run":
            history.append_results(report["results"])
    except (ActivityLogError, ConfigInvalid, DreeveApiError, OSError, ValueError) as exc:
        if args.format == "json":
            json.dump({"action": args.command, "error": str(exc)}, sys.stdout)
            print()
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return -1

    if args.format == "json":
        json.dump(report, sys.stdout, ensure_ascii=False, indent=2)
        print()
    else:
        _print_table(report)
    return -1 if any(result["status"] == "error" for result in report["results"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
