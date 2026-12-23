"""Daily JSON history of successfully applied activity changes."""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Iterator

_DAY_FILE = re.compile(r"^\d{4}-\d{2}-\d{2}\.json$")
_THREAD_LOCK = threading.RLock()


class ActivityLogError(Exception):
    """The persisted activity history is invalid or could not be updated."""


class ActivityHistory:
    def __init__(self, data_dir: Path, retention_days: int = 30):
        if type(retention_days) is not int or retention_days < 1:
            raise ValueError("Activity log retention must be a positive number of days.")
        self.directory = Path(data_dir) / "activity-logs"
        self.retention_days = retention_days

    @contextmanager
    def _locked(self) -> Iterator[None]:
        with _THREAD_LOCK:
            self.directory.mkdir(parents=True, exist_ok=True)
            lock_path = self.directory / ".lock"
            with lock_path.open("a+b") as lock_file:
                if os.name == "nt":
                    import msvcrt

                    lock_file.seek(0, os.SEEK_END)
                    if lock_file.tell() == 0:
                        lock_file.write(b"\0")
                        lock_file.flush()
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
                    try:
                        yield
                    finally:
                        lock_file.seek(0)
                        msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                    try:
                        yield
                    finally:
                        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def _prune_locked(self, today: date) -> None:
        cutoff = today - timedelta(days=self.retention_days - 1)
        for path in self.directory.iterdir():
            if not _DAY_FILE.fullmatch(path.name):
                continue
            try:
                day = date.fromisoformat(path.stem)
            except ValueError:
                continue
            if day < cutoff:
                path.unlink()
                continue

    @staticmethod
    def _read_day(path: Path) -> list[dict]:
        try:
            data = json.loads(path.read_text(encoding="utf8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ActivityLogError(f"Could not read activity history {path}: {exc}") from exc
        if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
            raise ActivityLogError(
                f"Activity history {path} must contain a JSON array of records.")
        return data

    @staticmethod
    def _write_day(path: Path, records: list[dict]) -> None:
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf8", dir=path.parent, delete=False,
                prefix=f".{path.stem}-", suffix=".tmp",
            ) as temp_file:
                temp_path = Path(temp_file.name)
                json.dump(records, temp_file, ensure_ascii=False, indent=2)
                temp_file.write("\n")
            os.replace(temp_path, path)
        except (OSError, UnicodeError, TypeError, ValueError) as exc:
            raise ActivityLogError(f"Could not write activity history {path}: {exc}") from exc
        finally:
            if temp_path is not None and temp_path.exists():
                temp_path.unlink()

    def prune(self, today: date | None = None) -> None:
        if not self.directory.is_dir():
            return
        try:
            with self._locked():
                self._prune_locked(today or date.today())
        except OSError as exc:
            raise ActivityLogError(
                f"Could not prune activity history in {self.directory}: {exc}") from exc

    def append_results(
        self, results: list[dict], today: date | None = None,
    ) -> None:
        changes = []
        for result in results:
            if result.get("status") != "applied" and result.get("applied") is not True:
                continue
            current = result.get("current") or {}
            proposed = result.get("proposed") or {}
            changes.append({
                "activity_id": result["activity_id"],
                "old_title": current.get("title"),
                "old_description": current.get("description"),
                "new_title": proposed.get("title"),
                "new_description": proposed.get("description"),
            })
        if not changes:
            return

        day = today or date.today()
        path = self.directory / f"{day.isoformat()}.json"
        try:
            with self._locked():
                records = self._read_day(path) if path.exists() else []
                records.extend(changes)
                self._write_day(path, records)
                self._prune_locked(day)
        except OSError as exc:
            raise ActivityLogError(
                f"Could not append activity history in {self.directory}: {exc}") from exc

    def list_entries(self, today: date | None = None) -> list[dict]:
        if not self.directory.is_dir():
            return []
        try:
            with self._locked():
                self._prune_locked(today or date.today())
                entries = []
                for path in sorted(self.directory.iterdir(), reverse=True):
                    if not _DAY_FILE.fullmatch(path.name):
                        continue
                    try:
                        date.fromisoformat(path.stem)
                    except ValueError:
                        continue
                    entries.extend(
                        {"date": path.stem, **record}
                        for record in self._read_day(path)
                    )
                return entries
        except OSError as exc:
            raise ActivityLogError(
                f"Could not read activity history in {self.directory}: {exc}") from exc
