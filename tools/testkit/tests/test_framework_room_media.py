from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import verify_framework_room_media as media
from aios_room.store import RoomStore
from framework_room_volume import create_private_directory


class RecoveredDatabaseTest(unittest.TestCase):
    def setUp(self):
        self.fixture = media.room.make_fixture()
        with tempfile.TemporaryDirectory() as work:
            store = RoomStore(create_private_directory(Path(work) / "room"))
            self.view = store.initialize(**{k: self.fixture[k] for k in ("name", "reason", "identity_source")},
                                         request_id=str(uuid4()))
            store.update(expected_revision=1, request_id=str(uuid4()), next_task=self.fixture["task"],
                         task_source=self.fixture["task_source"])
            self.contents = store.path.read_bytes()

    def test_disk_pages_and_approved_ledger(self):
        observed = media.inspect_database(self.contents, self.fixture, self.view)
        self.assertEqual(observed["approved_revisions"], [1, 2])
        self.assertEqual(observed["matching_fields"], 5)

    def test_wrong_page_or_ledger_even_if_room_projection_survives(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.deserialize(self.contents)
            db.execute("UPDATE operations SET digest=? WHERE revision=1", ("0" * 64,))
            db.commit()
            with self.assertRaisesRegex(ValueError, "approval ledger"):
                media.inspect_database(db.serialize(), self.fixture, self.view)
        with self.assertRaises((ValueError, sqlite3.Error)):
            media.inspect_database(self.contents[:512], self.fixture, self.view)


if __name__ == "__main__":
    unittest.main()
