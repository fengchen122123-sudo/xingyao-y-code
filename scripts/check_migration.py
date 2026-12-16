"""Run with the repository's Python from the project root. Only synthetic data."""
import os
import json
import tempfile
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch


def seed(home):
    old = home / ".ycode"
    old.mkdir()
    (old / "config.json").write_text('{"providers":[]}', encoding="utf-8")
    with closing(sqlite3.connect(old / "ycode.db")) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        db.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY, body TEXT)")
        db.execute("INSERT INTO messages(body) VALUES('before')")
        db.commit()


def rows(root):
    db_file = root / "ycode.db"
    if not db_file.is_file():
        return None
    with closing(sqlite3.connect(db_file.as_uri() + "?mode=ro", uri=True)) as db:
        return [r[0] for r in db.execute("SELECT body FROM messages ORDER BY id")]


class MigrationChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="xingyaocode-review-")
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()
        self.old = self.home / ".ycode"
        self.new = self.home / ".xingyaocode"
        seed(self.home)

    def migrate(self, **kw):
        return m.run_user_data_migration(home=self.home, env={}, **kw)

    def test_normal_and_restart(self):
        first = self.migrate()
        self.assertFalse(first.block_writes)
        self.assertEqual(first.active_dir, self.new)
        self.assertEqual(rows(self.new), ["before"])
        self.assertFalse(self.old.exists())
        self.assertEqual(self.migrate().active_dir, self.new)
        self.assertFalse(self.old.exists())

    def test_late_committed_wal_must_survive(self):
        applied = []
        def after_validate(stage, state):
            if stage != m.STAGE_VALIDATED:
                return
            # Commit in an independent writer and exit without checkpointing.
            code = """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1], timeout=1.0)
db.execute("PRAGMA wal_autocheckpoint=0")
try:
    db.execute("INSERT INTO messages(body) VALUES('late')")
    db.commit()
except sqlite3.OperationalError as e:
    if getattr(e,'sqlite_errorcode',None) in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):
        os._exit(42)
    raise
os._exit(0)
"""
            proc = subprocess.run([sys.executable, "-I", "-B", "-c", code,
                                   str(self.old / "ycode.db")], timeout=15)
            if proc.returncode == 42:
                applied.append(False)
                return
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(rows(self.old), ["before", "late"])
            self.assertTrue((self.old / "ycode.db-wal").exists())
            applied.append(True)

        result = self.migrate(stage_hook=after_validate)
        self.assertEqual(len(applied), 1, "writer outcome unknown")
        expected = ["before", "late"] if applied[0] else ["before"]
        copies = [rows(self.new), rows(self.old)]
        self.assertIn(expected, copies, f"{result.status}: [new, old] = {copies}")
        if not result.block_writes:
            self.assertEqual(rows(result.active_dir), expected)

    def test_committed_restart_missing_target_db_preserves_source(self):
        class SimulatedStop(BaseException):
            pass
        def stop(stage, state):
            if stage == m.STAGE_COMMITTED:
                raise SimulatedStop
        with self.assertRaises(SimulatedStop):
            self.migrate(stage_hook=stop)
        self.assertEqual(rows(self.old), ["before"])
        self.assertEqual(rows(self.new), ["before"])
        # Only rename a synthetic database inside the dedicated test directory.
        (self.new / "ycode.db").rename(self.home / "simulated-unavailable.db")
        result = self.migrate()
        self.assertEqual(rows(self.old), ["before"], "source was deleted despite missing target")
        self.assertTrue(result.block_writes, result.status)

    def test_commit_record_write_failure_can_recover(self):
        original = m._atomic_write_json
        injected = []
        def fail_once(path, payload):
            if payload.get("stage") == m.STAGE_COMMITTED and not injected:
                injected.append(True)
                raise OSError("simulated failure persisting COMMITTED")
            return original(path, payload)
        error = None
        with patch.object(m, "_atomic_write_json", fail_once):
            try:
                self.migrate()
            except OSError as exc:
                error = str(exc)
        self.assertTrue(injected)
        self.assertEqual(rows(self.old), ["before"])
        result = self.migrate()
        self.assertNotEqual(result.status, "dual_dir_conflict", f"error={error}, restart={result.status}")
        self.assertEqual(rows(result.active_dir), ["before"])
        self.assertIsNone(error, "first launch must report controlled failure or rollback")


if __name__ == "__main__":
    repo = Path.cwd().resolve()
    if not (repo / "core" / "data_migration.py").is_file():
        raise SystemExit("Run from the XingYaoCode repository root")
    sys.path.insert(0, str(repo))
    with tempfile.TemporaryDirectory(prefix="xingyaocode-test-profile-") as profile:
        home = Path(profile)
        os.environ.update(USERPROFILE=profile, HOME=profile, LOCALAPPDATA=str(home / "Local"),
                          APPDATA=str(home / "Roaming"), YCODE_DATA_DIR=str(home / "test-config"))
        os.environ.pop("XINGYAOCODE_DATA_DIR", None)
        os.environ.pop("XINGYAOCODE_MIGRATION_STATE_DIR", None)
        from core import data_migration as m
        unittest.main(verbosity=2)
