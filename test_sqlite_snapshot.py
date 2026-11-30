from contextlib import closing, redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from sqlite_snapshot import main, snapshot

SCRIPT = Path(__file__).with_name("sqlite_snapshot.py")


class TestSnapshot(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "架空 #%.db"
        self.target = self.root / "コピー #%.db"
        with closing(sqlite3.connect(self.source)) as db:
            db.execute("CREATE TABLE notes (value TEXT)")
            db.execute("INSERT INTO notes VALUES ('架空の一行')")
            db.commit()

    def invoke(self, op="backup", source=None, target=None):
        return subprocess.run([sys.executable, str(SCRIPT), op, str(source or self.source),
                               str(target or self.target)], capture_output=True, timeout=10)

    def rows(self, path):
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone(), ("delete",))
            return db.execute("SELECT value FROM notes").fetchall()

    def test_backup_restore_unicode_and_preserve_inputs(self):
        original = self.source.read_bytes()
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = self.target.read_bytes()
        restored = self.root / "復元.db"
        result = self.invoke("restore", self.target, restored)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.rows(restored), [("架空の一行",)])
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(self.target.read_bytes(), saved)

    def test_wal_includes_committed_excludes_uncommitted_and_is_standalone(self):
        with closing(sqlite3.connect(self.source)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
            db.execute("INSERT INTO notes VALUES ('コミット済み')")
            db.commit()
            db.execute("INSERT INTO notes VALUES ('未コミット')")
            self.assertTrue(Path(str(self.source) + "-wal").exists())
            result = self.invoke()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.rows(self.target), [("架空の一行",), ("コミット済み",)])
            self.assertFalse(Path(str(self.target) + "-wal").exists())

    def test_existing_destination_original_unchanged(self):
        self.target.write_bytes(b"do not replace")
        self.assertEqual(self.invoke().returncode, 1)
        self.assertEqual(self.target.read_bytes(), b"do not replace")
        self.assertEqual(self.invoke("restore", self.source, self.source).returncode, 1)

    def test_destination_sidecars_are_never_removed(self):
        for suffix in ("-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix):
                sidecar = Path(str(self.target) + suffix)
                sidecar.write_bytes(b"keep")
                self.assertEqual(self.invoke().returncode, 1)
                self.assertFalse(self.target.exists())
                self.assertEqual(sidecar.read_bytes(), b"keep")
                sidecar.unlink()

    def test_dangling_destination_and_sidecar_symlink(self):
        for path in (self.target, Path(str(self.target) + "-wal")):
            try:
                path.symlink_to("absent")
            except OSError:
                self.skipTest("Symlinks unavailable")
            self.assertEqual(self.invoke().returncode, 1)
            self.assertTrue(path.is_symlink())
            self.assertFalse((self.root / "absent").exists())
            path.unlink()

    def test_bad_header_and_correct_header_corruption_leave_no_output(self):
        invalid = self.root / "bad.db"
        for content in (b"not sqlite", self.source.read_bytes()[:180]):
            with self.subTest(content_length=len(content)):
                invalid.write_bytes(content)
                self.assertEqual(self.invoke("restore", invalid).returncode, 1)
                self.assertFalse(self.target.exists())
                self.assertFalse(list(self.root.glob(".sqlite-snapshot-*")))
                self.assertEqual(invalid.read_bytes(), content)

    def test_missing_source_does_not_create_source_or_output(self):
        missing = self.root / "missing.db"
        self.assertEqual(self.invoke(source=missing).returncode, 1)
        self.assertFalse(missing.exists())
        self.assertFalse(self.target.exists())

    def test_destination_appearing_immediately_before_publish_is_not_clobbered(self):
        actual_link = os.link

        def intervening_writer(source, target):
            target.write_bytes(b"later arrival")
            return actual_link(source, target)

        with patch("sqlite_snapshot.os.link", side_effect=intervening_writer):
            with self.assertRaises(FileExistsError):
                snapshot(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b"later arrival")
        self.assertFalse(list(self.root.glob(".sqlite-snapshot-*")))

    def test_link_unavailable_does_not_fall_back_to_overwrite(self):
        with patch("sqlite_snapshot.os.link", side_effect=OSError("not supported")):
            with self.assertRaises(OSError):
                snapshot(self.source, self.target)
        self.assertFalse(self.target.exists())
        self.assertFalse(list(self.root.glob(".sqlite-snapshot-*")))

    def test_cleanup_failure_after_publish_is_success_with_warning(self):
        with patch("sqlite_snapshot.Path.unlink", side_effect=PermissionError), redirect_stdout(StringIO()), redirect_stderr(StringIO()) as err:
            self.assertEqual(main(["backup", str(self.source), str(self.target)]), 0)
        self.assertIn("警告", err.getvalue())
        self.assertEqual(self.rows(self.target), [("架空の一行",)])

    def test_cleanup_failure_does_not_mask_primary_error(self):
        with patch("sqlite_snapshot.Path.unlink", side_effect=PermissionError):
            with patch("sqlite_snapshot.os.link", side_effect=OSError("primary error")):
                with self.assertRaisesRegex(OSError, "primary error"):
                    snapshot(self.source, self.target)
        self.assertFalse(self.target.exists())

    def test_source_symlink_loop_reports_normal_error(self):
        loop = self.root / "loop"
        try:
            loop.symlink_to("loop")
        except OSError:
            self.skipTest("Symlinks unavailable")
        result = self.invoke(source=loop)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn(b"Traceback", result.stderr)
        self.assertFalse(self.target.exists())
