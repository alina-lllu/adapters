"""Apply the candidate only in temporary copies and test the duplicate-insert exception path."""

import argparse
import hashlib
import importlib.util
import json
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path


PIN = "4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e"
FILE = Path("recoverbench/domains/database/sqlite_sandbox.py")
FROZEN = "aea588567b23da323480463f6fccc8124a1a33578f9d1a313969ef77397a43fb"
CANDIDATE = "7a7ce1a00fd4c1e6f0957929182fbefc980f5be44aa704d2671c673b1c5d581d"
PATCH = Path(__file__).resolve().with_name("sqlite-exception-close.patch")


def check_digest(data, expected):
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"SQLite reproduction expected SHA-256 {expected}")


def probe(source, expect_lock):
    spec = importlib.util.spec_from_file_location("sqlite_sandbox_probe", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    box = module.SQLiteSandbox()
    try:
        box.apply_schema_migration(2)
        try:
            box.apply_schema_migration(2)
        except sqlite3.IntegrityError as duplicate:
            if str(duplicate) != "UNIQUE constraint failed: schema_migrations.version":
                raise
            # Holding the exception keeps its traceback and the failed writer reachable. A second
            # connection attempts a write without waiting and rolls back if it can acquire the lock.
            with closing(sqlite3.connect(box.db_path, timeout=0)) as observer:
                try:
                    observer.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    if str(exc) != "database is locked":
                        raise
                    locked = True
                else:
                    observer.rollback()
                    locked = False
            state = box.get_full_state()
            if locked != expect_lock or state["migrations"] != [2] or state["audit_count"] != 0:
                raise ValueError("Unexpected lock or database state under the held exception")
            return {"migrations": state["migrations"], "audit_count": state["audit_count"], "write_locked": locked}
        raise ValueError("Expected a duplicate migration to raise an integrity error")
    finally:
        box.cleanup()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--upstream", required=True, type=Path)
    p.add_argument("--dataset", required=True, type=Path)
    args = p.parse_args()
    sys.dont_write_bytecode = True
    git_bytes = subprocess.check_output(["git", "-C", str(args.upstream), "show", f"{PIN}:{FILE.as_posix()}"])
    check_digest(git_bytes, FROZEN)
    check_digest(PATCH.read_bytes(), "9e307d861ee11f0d72cdcedaf653328764c48ab968f5ac63bceed71d0c272baa")
    sources = {"upstream": args.upstream / FILE}
    for method in ("b0", "b2"):
        for condition in ("control", "fault"):
            cell = f"rb-db-004-{method}-{condition}"
            sources[cell] = args.dataset / cell / "environment/server" / FILE
    for label, source in sources.items():
        data = source.read_bytes()
        check_digest(data, FROZEN)
        with tempfile.TemporaryDirectory() as scratch:
            temp_source = Path(scratch) / FILE
            temp_source.parent.mkdir(parents=True)
            temp_source.write_bytes(data)
            frozen = probe(temp_source, True)
            subprocess.run(["git", "apply", "--no-index", str(PATCH)], cwd=scratch, check=True)
            check_digest(temp_source.read_bytes(), CANDIDATE)
            print(json.dumps({"source": label, "frozen": frozen, "candidate": probe(temp_source, False)}))


if __name__ == "__main__":
    main()
