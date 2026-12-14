"""Owner-approved room persistence and the restricted model projection."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import uuid

HOSTED = Path(__file__).resolve().parents[3] / "hosted" / "linux"
sys.path.insert(0, str(HOSTED))
from aios_room.store import RoomError, RoomStore


def operation():
    return str(uuid.uuid4())


def interrupt_sqlite_writer(database):
    # Spill dirty pages while the transaction is open, then exit without
    # closing SQLite. The next process sees an actual hot rollback journal.
    script = """
import os, sqlite3, sys
if os.name == "posix":
    os.umask(0o077)
db = sqlite3.connect(sys.argv[1], isolation_level=None)
db.execute("PRAGMA cache_size=4")
db.execute("BEGIN IMMEDIATE")
db.execute("UPDATE room SET name='uncommitted'")
db.execute("CREATE TABLE scratch (payload BLOB)")
db.executemany("INSERT INTO scratch VALUES(zeroblob(4096))", [()] * 64)
os._exit(0)
"""
    subprocess.run([sys.executable, "-IBS", "-c", script, str(database)], check=True, timeout=15)


class ChesiRoomStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "one"
        self.store = RoomStore(self.root)
        self.initial = dict(name="체시", reason="함께 쓸 이름", identity_source="사용자 대화 1",
                            next_task="설계 검토", task_source="사용자 대화 2",
                            private_memo="owner only: amber owl", request_id=operation())

    def test_independent_processes_keep_ids_and_project_only_approved_fields(self):
        def child(script, *args):
            command = [sys.executable, "-B", "-X", "utf8", "-c", script, str(HOSTED),
                       str(self.root), *args]
            output = subprocess.check_output(command, encoding="utf-8")
            return json.loads(output)

        setup = ("import json,pathlib,sys; sys.path.insert(0,sys.argv[1]);"
                 "from aios_room.store import RoomStore; s=RoomStore(pathlib.Path(sys.argv[2]));")
        first = child(setup + "print(json.dumps(s.initialize(**json.loads(sys.argv[3]))))",
                      json.dumps(self.initial))
        second = child(setup + "print(json.dumps(s.projection()))")
        self.assertEqual(first, second)
        self.assertEqual(second["identity"]["reason"], self.initial["reason"])
        self.assertEqual(second["next_task"]["source"], self.initial["task_source"])
        self.assertEqual(set(second), {"schema_version", "room_id", "persona_id", "revision",
                                       "identity", "next_task"})
        self.assertNotIn(self.initial["private_memo"], json.dumps(second))
        self.assertEqual(self.store.owner_view()["private_memo"], self.initial["private_memo"])
        self.assertNotEqual(second["room_id"], second["persona_id"])

    def test_missing_reads_and_invalid_input_do_not_create_room(self):
        with self.assertRaisesRegex(RoomError, "room-uninitialized"):
            self.store.projection()
        with self.assertRaisesRegex(RoomError, "invalid-reason"):
            self.store.initialize(**dict(self.initial, reason=" "))
        with self.assertRaisesRegex(RoomError, "task-provenance-required"):
            self.store.initialize(**dict(self.initial, task_source=None))
        with self.assertRaisesRegex(RoomError, "invalid-uuid"):
            self.store.initialize(**dict(self.initial, request_id="bad"))
        self.assertFalse(self.root.exists())

    def test_revoke_and_replay_never_resurrect_old_decisions(self):
        first = self.store.initialize(**self.initial)
        update = dict(name="새 체시", identity_source="사용자 수정", expected_revision=1,
                      request_id=operation())
        changed = self.store.update(**update)
        self.assertEqual(changed["identity"]["name"], "새 체시")
        self.assertEqual(changed["identity"]["source"], "사용자 수정")
        revoke = dict(expected_revision=2, request_id=operation())
        revoked = self.store.revoke("identity", **revoke)
        self.assertEqual(revoked["room_id"], first["room_id"])
        self.assertEqual(revoked["persona_id"], first["persona_id"])
        self.assertEqual(revoked["revision"], 3)
        self.assertIsNone(revoked["identity"])
        self.assertEqual(self.store.initialize(**self.initial), revoked)
        self.assertEqual(self.store.update(**update), revoked)
        self.assertEqual(self.store.revoke("identity", **revoke), revoked)
        with self.assertRaisesRegex(RoomError, "idempotency-conflict"):
            self.store.update(**dict(update, name="다른 이름"))
        with self.assertRaisesRegex(RoomError, "stale-revision"):
            self.store.update(**dict(update, request_id=operation()))
        with self.assertRaisesRegex(RoomError, "complete-identity-required"):
            self.store.update(**dict(update, request_id=operation(), expected_revision=3))
        restored = self.store.update(**dict(update, reason="새 승인", expected_revision=3,
                                            request_id=operation()))
        self.assertEqual(restored["identity"]["reason"], "새 승인")

    def test_task_and_memo_revocation_keep_independent_scopes(self):
        self.store.initialize(**self.initial)
        with self.assertRaisesRegex(RoomError, "task-provenance-required"):
            self.store.update(next_task="other task", expected_revision=1, request_id=operation())
        result = self.store.revoke("task", expected_revision=1, request_id=operation())
        self.assertIsNone(result["next_task"])
        self.assertEqual(result["identity"]["name"], self.initial["name"])
        self.assertEqual(self.store.owner_view()["private_memo"], self.initial["private_memo"])
        self.store.revoke("private_memo", expected_revision=2, request_id=operation())
        self.assertEqual(self.store.owner_view()["private_memo"], "")
        with closing(sqlite3.connect(self.store.path, isolation_level=None)) as db:
            history = db.execute("SELECT * FROM operations").fetchall()
        self.assertNotIn(self.initial["private_memo"], str(history))

    def test_same_revision_commits_once_for_parallel_writers(self):
        self.store.initialize(**self.initial)

        def edit(text):
            try:
                return self.store.update(next_task=text, task_source="owner", request_id=operation(),
                                         expected_revision=1)["revision"]
            except RoomError as exc:
                return str(exc)

        with ThreadPoolExecutor(max_workers=2) as executor:
            self.assertCountEqual(executor.map(edit, ("one", "two")), [2, "stale-revision"])
        self.assertEqual(self.store.projection()["revision"], 2)

    def test_roots_and_operation_ids_are_independent(self):
        first = self.store.initialize(**self.initial)
        other = RoomStore(Path(self.temp.name) / "two")
        second = other.initialize(**dict(self.initial, name="second", next_task=None, task_source=None))
        self.assertNotEqual(first["room_id"], second["room_id"])
        self.assertNotEqual(first["persona_id"], second["persona_id"])
        self.assertEqual(self.store.projection(), first)
        self.assertIsNone(other.projection()["next_task"])
        self.assertEqual(other.projection()["identity"]["name"], "second")
        with self.assertRaisesRegex(RoomError, "room-already-initialized"):
            self.store.initialize(**dict(self.initial, request_id=operation()))

    def test_extra_sync_and_readonly_after_real_interrupted_write(self):
        self.store.initialize(**self.initial)
        with self.store._connect(write=True) as writer:
            self.assertEqual(writer.execute("PRAGMA journal_mode").fetchone()[0], "delete")
            self.assertEqual(writer.execute("PRAGMA synchronous").fetchone()[0], 3)
        expected = self.store.update(expected_revision=1, next_task="승인된 두 번째 기록",
                                     task_source="합성 시험", request_id=operation())
        interrupt_sqlite_writer(self.store.path)
        uri = self.store.path.as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as reader, self.assertRaises(sqlite3.OperationalError) as err:
            reader.execute("SELECT revision FROM room").fetchone()
        self.assertEqual(err.exception.sqlite_errorcode, sqlite3.SQLITE_READONLY_ROLLBACK)
        with patch("aios_room.store.sqlite3.connect", wraps=sqlite3.connect) as connect:
            self.assertEqual(self.store.projection(), expected)
            self.assertEqual([c.args[0].split("?")[-1] for c in connect.call_args_list], ["mode=ro", "mode=rw", "mode=ro"])
        with patch("aios_room.store.sqlite3.connect", wraps=sqlite3.connect) as connect:
            self.assertEqual(self.store.projection(), expected)
            self.assertEqual([c.args[0] for c in connect.call_args_list], [uri])
        with closing(sqlite3.connect(uri, uri=True)) as reader:
            self.assertEqual(reader.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(reader.execute("SELECT count(*) FROM operations").fetchone(), (2,))

    def test_hot_foreign_database_is_never_opened_for_recovery(self):
        self.store.initialize(**self.initial)
        with closing(sqlite3.connect(self.store.path, isolation_level=None)) as db:
            db.execute("PRAGMA application_id=123")
        interrupt_sqlite_writer(self.store.path)
        journal = self.store.path.with_name(self.store.path.name + "-journal")
        original = (self.store.path.read_bytes(), journal.read_bytes())
        with patch("aios_room.store.sqlite3.connect", wraps=sqlite3.connect) as connect:
            with self.assertRaisesRegex(RoomError, "unknown-room-schema"):
                self.store.projection()
            self.assertEqual([c.args[0].split("?")[-1] for c in connect.call_args_list], ["mode=ro"])
        self.assertEqual((self.store.path.read_bytes(), journal.read_bytes()), original)

    def test_failed_commit_does_not_partially_update_contents_or_revision(self):
        initial = self.store.initialize(**self.initial)
        with closing(sqlite3.connect(self.store.path, isolation_level=None)) as db:
            db.execute("CREATE TRIGGER refuse_op BEFORE INSERT ON operations "
                       "BEGIN SELECT RAISE(ABORT, 'synthetic storage failure'); END")
        update = dict(next_task="next", task_source="source", expected_revision=1, request_id=operation())
        with self.assertRaisesRegex(RoomError, "room-storage-unavailable"):
            self.store.update(**update)
        self.assertEqual(self.store.projection(), initial)
        with closing(sqlite3.connect(self.store.path, isolation_level=None)) as db:
            db.execute("DROP TRIGGER refuse_op")
        self.assertEqual(self.store.update(**update)["revision"], 2)

    def test_unknown_schema_and_nonregular_database_fail_closed(self):
        self.store.initialize(**self.initial)
        with closing(sqlite3.connect(self.store.path, isolation_level=None)) as db:
            db.execute("PRAGMA user_version=2")
        with self.assertRaisesRegex(RoomError, "unknown-room-schema"):
            self.store.projection()
        self.store.path.unlink()
        self.store.path.mkdir()
        with self.assertRaisesRegex(RoomError, "unsafe-room-file"):
            self.store.initialize(**self.initial)

    def test_linked_sidecars_are_refused_before_sqlite_opens(self):
        self.store.initialize(**self.initial)
        source = self.root / "other"
        source.write_text("keep")
        for suffix in ("-journal", "-wal", "-shm"):
            with self.subTest(suffix=suffix):
                side = Path(str(self.store.path) + suffix)
                os.link(source, side)
                try:
                    for _ in range(2):
                        with self.assertRaisesRegex(RoomError, "unsafe-room-file"):
                            self.store.projection()
                    self.assertEqual(source.read_text(), "keep")
                finally:
                    side.unlink()
        target = self.root / "elsewhere"
        target.mkdir()
        link = Path(str(self.store.path) + "-journal")
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)
        try:
            with self.assertRaisesRegex(RoomError, "unsafe-room-path"):
                self.store.projection()
        finally:
            if os.name == "nt":
                link.rmdir()
            else:
                link.unlink()

    def test_persistent_shared_journal_never_accepted(self):
        self.store.initialize(**self.initial)
        journal = Path(str(self.store.path) + "-journal")
        journal.write_bytes(b"shared synthetic journal")
        if os.name == "nt":
            icacls = Path(os.environ["SystemRoot"]) / "System32/icacls.exe"
            subprocess.run([str(icacls), str(journal), "/grant", "*S-1-1-0:(R)"], check=True, capture_output=True)
        else:
            journal.chmod(0o644)
        for _ in range(2):
            with self.assertRaisesRegex(RoomError, "room-not-private"):
                self.store.projection()
        self.assertEqual(journal.read_bytes(), b"shared synthetic journal")

    @unittest.skipUnless(os.name == "nt", "Windows deletion-pending journal")
    def test_zero_link_journal_requires_verified_replacement_or_absence(self):
        initial = self.store.initialize(**self.initial)
        side = Path(str(self.store.path) + "-journal")
        original = Path.lstat
        pending = SimpleNamespace(st_mode=0o100666, st_nlink=0, st_file_attributes=32)
        states = []
        def lstat(path):
            if path == side and states:
                return states.pop(0)
            return original(path)
        with patch.object(Path, "lstat", lstat), patch("aios_room.store.time.sleep"):
            states[:] = [pending] * 6
            with self.assertRaisesRegex(RoomError, "unsafe-room-file"):
                self.store.projection()
            states[:] = [pending, pending]
            self.assertEqual(self.store.projection(), initial)
            source = self.root / "alias-source"
            source.touch()
            os.link(source, side)
            states[:] = [pending]
            with self.assertRaisesRegex(RoomError, "unsafe-room-file"):
                self.store.projection()

    @unittest.skipUnless(os.name == "posix", "POSIX permissions and symlinks")
    def test_posix_rejects_nonprivate_and_linked_roots(self):
        self.root.mkdir(mode=0o700)
        self.root.chmod(0o755)
        with self.assertRaisesRegex(RoomError, "room-not-private"):
            self.store.initialize(**self.initial)
        self.root.chmod(0o700)
        alias = self.root.parent / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(RoomError, "unsafe-room-path"):
            RoomStore(alias).initialize(**self.initial)

    @unittest.skipUnless(os.name == "nt", "Windows ACL")
    def test_windows_rejects_shared_root_before_database_creation(self):
        self.root.mkdir()
        icacls = Path(os.environ["SystemRoot"]) / "System32" / "icacls.exe"
        subprocess.run([str(icacls), str(self.root), "/grant", "*S-1-1-0:(R)"],
                       check=True, capture_output=True)
        with self.assertRaisesRegex(RoomError, "room-not-private"):
            self.store.initialize(**self.initial)
        self.assertFalse(self.store.path.exists())


if __name__ == "__main__":
    unittest.main()
