"""Create a checked SQLite snapshot without replacing the destination."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from time import monotonic

SQLITE_HEADER = b"SQLite format 3\x00"
SIDECARS = ("-wal", "-shm", "-journal")


def require_new_path(path):
    if any(os.path.lexists(str(path) + suffix) for suffix in ("", *SIDECARS)):
        raise FileExistsError("Destination or its sidecar already exists.")


def snapshot(source, destination):
    source = Path(source).resolve(strict=True)
    target = Path(destination)
    if not source.is_file():
        raise ValueError("Source is not a regular file.")
    target = target.parent.resolve(strict=True) / target.name
    require_new_path(target)
    with source.open("rb") as file:
        if file.read(len(SQLITE_HEADER)) != SQLITE_HEADER:
            raise ValueError("Source does not have a SQLite database header.")

    fd, name = tempfile.mkstemp(prefix=".sqlite-snapshot-", dir=target.parent)
    os.close(fd)
    pending = Path(name)
    deadline = monotonic() + 30

    def progress(_status, _remaining, _total):
        if monotonic() > deadline:
            raise TimeoutError("Backup did not finish within 30 seconds.")

    cleanup_failed = False
    try:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=2)) as original:
            with closing(sqlite3.connect(pending, timeout=2)) as copy:
                original.backup(copy, pages=128, progress=progress, sleep=0.1)
                if copy.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
                    raise ValueError("Could not make the snapshot independent of a journal.")
                if copy.execute("PRAGMA integrity_check(1)").fetchall() != [("ok",)]:
                    raise ValueError("SQLite integrity check failed.")
        with pending.open("rb+") as file:
            os.fsync(file.fileno())
        require_new_path(target)
        # Atomic, no-replacement publish. Failure never falls back to an overwrite.
        os.link(pending, target)
    finally:
        for suffix in ("", *SIDECARS):
            try:
                Path(str(pending) + suffix).unlink(missing_ok=True)
            except OSError:
                cleanup_failed = True
    return not cleanup_failed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["backup", "restore"])
    parser.add_argument("source")
    parser.add_argument("new_destination")
    args = parser.parse_args(argv)
    try:
        cleaned = snapshot(args.source, args.new_destination)
    except FileExistsError:
        print("エラー：出力先または補助ファイルがすでに存在します。", file=sys.stderr)
    except TimeoutError:
        print("エラー：時間内にバックアップできませんでした。", file=sys.stderr)
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        print("エラー：入力の破損、読み書き権限、空き容量、ファイルシステムを確認してください。", file=sys.stderr)
    else:
        print("バックアップを作成しました。" if args.operation == "backup" else "別ファイルへ復元しました。")
        if not cleaned:
            print("警告：出力は作成されましたが、一時ファイルを削除できませんでした。", file=sys.stderr)
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
