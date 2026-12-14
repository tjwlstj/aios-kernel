"""Local owner CLI storage. Give the model only the result of projection().

One trusted local directory belongs to one OS account and one room. A process
running with that account's privileges is trusted; textual names and request
UUIDs are never credentials. Each request consumes a revision atomically.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
import ctypes
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import time
import uuid


class RoomError(ValueError):
    """A stable refusal code safe to display without the user's data."""


class _UnlinkedFile(RoomError):
    """Windows can still name a transient SQLite journal with no links."""


_FIELDS = ("name", "reason", "identity_source", "next_task", "task_source", "private_memo")
_LIMITS = dict(zip(_FIELDS, (128, 2048, 1024, 2048, 1024, 8192)))
_PUBLIC = "room_id, persona_id, revision, name, reason, identity_source, next_task, task_source"
_APP_ID = 0x41524F4D  # SQLite application_id for AIOS userspace rooms.
_MAX_REVISION = (1 << 63) - 1


def _uuid(value):
    try:
        if not isinstance(value, str) or str(uuid.UUID(value)) != value:
            raise ValueError
    except ValueError:
        raise RoomError("invalid-uuid") from None
    return value


def _text(key, value):
    if not isinstance(value, str) or (key != "private_memo" and not value.strip()):
        raise RoomError("invalid-" + key)
    try:
        size = len(value.encode("utf-8"))
    except UnicodeEncodeError:
        raise RoomError("invalid-" + key) from None
    if size > _LIMITS[key] or any(ord(ch) < 32 and ch not in "\n\t" for ch in value):
        raise RoomError("invalid-" + key)
    return value


def _win_check_private(path):
    """Read the owner and allowed trustees directly from the Windows DACL."""
    from ctypes import wintypes as w

    adv = ctypes.windll.advapi32
    kernel = ctypes.windll.kernel32
    owner, dacl, descriptor = (ctypes.c_void_p() for _ in range(3))
    token = w.HANDLE()
    try:
        if not adv.OpenProcessToken(w.HANDLE(-1), 8, ctypes.byref(token)):  # TOKEN_QUERY
            raise RoomError("room-owner-unavailable")
        size = w.DWORD()
        adv.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # TokenUser
        if not size.value:
            raise RoomError("room-owner-unavailable")
        user = ctypes.create_string_buffer(size.value)
        if not adv.GetTokenInformation(token, 1, user, size, ctypes.byref(size)):
            raise RoomError("room-owner-unavailable")
        user_sid = ctypes.c_void_p.from_buffer(user)
        status = adv.GetNamedSecurityInfoW(str(path), 1, 5, ctypes.byref(owner), None,
                                          ctypes.byref(dacl), None, ctypes.byref(descriptor))
        if status in (2, 3):
            # A concurrent SQLite commit can remove its transient journal.
            raise FileNotFoundError(path)
        if status or not owner or not dacl or not adv.EqualSid(owner, user_sid):
            raise RoomError("room-not-private")
        if not adv.IsValidAcl(dacl):
            raise RoomError("room-not-private")
        # ACL.AceCount is a WORD at offset 4. ACCESS_ALLOWED_ACE.SidStart
        # follows its 4-byte header and 4-byte ACCESS_MASK.
        count = ctypes.c_ushort.from_address(dacl.value + 4).value
        for index in range(count):
            ace = ctypes.c_void_p()
            if not adv.GetAce(dacl, index, ctypes.byref(ace)):
                raise RoomError("room-not-private")
            kind = ctypes.c_ubyte.from_address(ace.value).value
            if kind == 1:  # ACCESS_DENIED_ACE grants nothing.
                continue
            if kind != 0:  # Only ordinary allow ACEs are supported.
                raise RoomError("room-not-private")
            sid = ctypes.c_void_p(ace.value + 8)
            if not (adv.EqualSid(user_sid, sid) or adv.IsWellKnownSid(sid, 22)
                    or adv.IsWellKnownSid(sid, 26)):  # SYSTEM, BUILTIN Administrators
                raise RoomError("room-not-private")
    finally:
        if descriptor:
            kernel.LocalFree(descriptor)
        if token:
            kernel.CloseHandle(token)


def _linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _private(path, *, directory):
    info = path.lstat()
    if _linked(info) or (directory and not stat.S_ISDIR(info.st_mode)):
        raise RoomError("unsafe-room-path")
    if os.name == "nt" and not directory and stat.S_ISREG(info.st_mode) and info.st_nlink == 0:
        raise _UnlinkedFile("unsafe-room-file")
    if not directory and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
        raise RoomError("unsafe-room-file")
    if os.name == "nt":
        _win_check_private(path)
    elif os.name == "posix":
        mode = 0o700 if directory else 0o600
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != mode:
            raise RoomError("room-not-private")
    else:
        raise RoomError("unsupported-os")


class RoomStore:
    """The trusted local owner chooses the directory before model interaction."""

    def __init__(self, root: Path):
        self.root = Path(os.path.abspath(root))
        self.path = self.root / "room.sqlite3"

    def _prepare(self, create):
        if self.root == self.root.parent:
            raise RoomError("unsafe-room-path")
        if os.name == "nt" and ctypes.windll.kernel32.GetDriveTypeW(self.root.anchor) != 3:
            raise RoomError("local-room-required")
        for item in (*reversed(self.root.parents), self.root):
            try:
                info = item.lstat()
            except FileNotFoundError:
                if not create:
                    raise RoomError("room-uninitialized") from None
                item.mkdir(mode=0o700, exist_ok=True)
                info = item.lstat()
            if _linked(info) or not stat.S_ISDIR(info.st_mode):
                raise RoomError("unsafe-room-path")
        _private(self.root, directory=True)
        try:
            _private(self.path, directory=False)
        except FileNotFoundError:
            if not create:
                raise RoomError("room-uninitialized") from None
            try:
                descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(descriptor)
            _private(self.path, directory=False)
        # SQLite creates the rollback journal inside the same protected root.
        # Windows may briefly report a regular journal with zero links while
        # SQLite removes it. Verify a fresh name or its absence before opening
        # SQLite. File type, positive link counts and ACL refusals stay final.
        for suffix in ("-journal", "-wal", "-shm"):
            sidecar = self.path.with_name(self.path.name + suffix)
            for attempt in range(6):
                try:
                    _private(sidecar, directory=False)
                except FileNotFoundError:
                    break
                except _UnlinkedFile:
                    if attempt == 5:
                        raise
                    time.sleep(0.002 * (2 ** attempt))
                else:
                    break

    @contextmanager
    def _connect(self, *, write=False, create=False):
        connection = None
        try:
            self._prepare(create)
            uri = self.path.as_uri() + ("?mode=rw" if write else "?mode=ro")
            for attempt in range(2):
                connection = sqlite3.connect(uri, uri=True, timeout=8, isolation_level=None)
                try:
                    connection.row_factory = sqlite3.Row
                    connection.execute("PRAGMA trusted_schema=OFF")
                    connection.execute("PRAGMA secure_delete=ON")
                    if write:
                        # In DELETE mode EXTRA also syncs the directory after journal unlink.
                        # Acknowledged revisions must survive an immediate loss of power.
                        connection.execute("PRAGMA synchronous=EXTRA")
                    connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                    app = connection.execute("PRAGMA application_id").fetchone()[0]
                    version = connection.execute("PRAGMA user_version").fetchone()[0]
                    break
                except sqlite3.OperationalError as error:
                    if write or attempt or getattr(error, "sqlite_errorcode", None) != sqlite3.SQLITE_READONLY_ROLLBACK:
                        raise
                    connection.close()
                    connection = None
                    self._recover_hot_journal()
            if (app, version) == (0, 0) and create:
                if connection.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                    raise RoomError("unknown-room-schema")
                self._schema(connection)
            elif (app, version) != (_APP_ID, 1):
                raise RoomError("unknown-room-schema")
            yield connection
            connection.commit()
        except (OSError, sqlite3.Error) as error:
            raise RoomError("room-storage-unavailable") from error
        finally:
            if connection is not None:
                connection.close()  # Rolls back an interrupted transaction.

    def _recover_hot_journal(self):
        """Let SQLite recover only a privately owned, identifiable existing Room."""
        self._prepare(create=False)
        journal = self.path.with_name(self.path.name + "-journal")
        try:
            _private(journal, directory=False)
            with journal.open("rb") as stream:
                magic = stream.read(8)
        except FileNotFoundError:
            return  # Another opener already recovered it. Retry read-only.
        if magic != bytes.fromhex("d9d505f920a163d7"):
            raise RoomError("room-storage-unavailable")
        with self.path.open("rb") as stream:
            header = stream.read(100)
        if (len(header) != 100 or not header.startswith(b"SQLite format 3\0") or
                int.from_bytes(header[60:64], "big") != 1 or int.from_bytes(header[68:72], "big") != _APP_ID):
            raise RoomError("unknown-room-schema")
        uri = self.path.as_uri() + "?mode=rw"
        with closing(sqlite3.connect(uri, uri=True, timeout=8, isolation_level=None)) as recovery:
            recovery.execute("PRAGMA trusted_schema=OFF")
            recovery.execute("PRAGMA query_only=ON")
            recovery.execute("PRAGMA synchronous=EXTRA")
            # SQLite owns journal validation, locking, rollback and cleanup. The
            # public read subsequently opens its original read-only URI again.
            recovery.execute("PRAGMA application_id").fetchone()

    @staticmethod
    def _schema(db):
        db.execute("""CREATE TABLE room (
                    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                    room_id TEXT NOT NULL, persona_id TEXT NOT NULL,
                    revision INTEGER NOT NULL CHECK (revision >= 1),
                    name TEXT, reason TEXT, identity_source TEXT, next_task TEXT, task_source TEXT,
                    private_memo TEXT NOT NULL,
                    CHECK ((name IS NULL) = (reason IS NULL) AND
                           (name IS NULL) = (identity_source IS NULL)),
                    CHECK ((next_task IS NULL) = (task_source IS NULL)))""")
        db.execute("""CREATE TABLE operations (
                    request_id TEXT PRIMARY KEY NOT NULL, digest TEXT NOT NULL,
                    revision INTEGER NOT NULL UNIQUE)""")
        db.execute(f"PRAGMA application_id={_APP_ID}")
        db.execute("PRAGMA user_version=1")

    @staticmethod
    def _read(db, private=False):
        columns = _PUBLIC + (", private_memo" if private else "")
        row = db.execute("SELECT " + columns + " FROM room WHERE singleton=1").fetchone()
        if row is None:
            raise RoomError("room-uninitialized")
        view = {"schema_version": 1, "room_id": _uuid(row["room_id"]),
                "persona_id": _uuid(row["persona_id"]), "revision": row["revision"],
                "identity": None, "next_task": None}
        if type(view["revision"]) is not int or not 1 <= view["revision"] <= _MAX_REVISION:
            raise RoomError("invalid-room-revision")
        if any(row[key] is not None for key in ("name", "reason", "identity_source")):
            view["identity"] = {"name": _text("name", row["name"]), "reason": _text("reason", row["reason"]),
                                "source": _text("identity_source", row["identity_source"])}
        if row["next_task"] is not None or row["task_source"] is not None:
            view["next_task"] = {"text": _text("next_task", row["next_task"]),
                                 "source": _text("task_source", row["task_source"])}
        if private:
            view["private_memo"] = _text("private_memo", row["private_memo"])
        return view

    def projection(self):
        """Read only the allowlisted data approved for the model."""
        with self._connect() as db:
            return self._read(db)

    def owner_view(self):
        with self._connect() as db:
            return self._read(db, private=True)

    def initialize(self, *, name, reason, identity_source, next_task=None, task_source=None,
                   private_memo="", request_id):
        if (next_task is None) != (task_source is None):
            raise RoomError("task-provenance-required")
        fields = {"name": _text("name", name), "reason": _text("reason", reason),
                  "identity_source": _text("identity_source", identity_source),
                  "next_task": next_task, "task_source": task_source,
                  "private_memo": _text("private_memo", private_memo)}
        if next_task is not None:
            fields["next_task"] = _text("next_task", next_task)
            fields["task_source"] = _text("task_source", task_source)
        return self._change("initialize", 0, request_id, fields)

    def update(self, *, expected_revision, request_id, name=None, reason=None, identity_source=None,
               next_task=None, task_source=None, private_memo=None):
        values = (name, reason, identity_source, next_task, task_source, private_memo)
        fields = {key: _text(key, value) for key, value in zip(_FIELDS, values) if value is not None}
        if not fields:
            raise RoomError("empty-update")
        if ("name" in fields or "reason" in fields) and identity_source is None:
            raise RoomError("identity-provenance-required")
        if next_task is not None and task_source is None:
            raise RoomError("task-provenance-required")
        return self._change("update", expected_revision, request_id, fields)

    def revoke(self, field, *, expected_revision, request_id):
        choices = {"identity": {"name": None, "reason": None, "identity_source": None},
                   "task": {"next_task": None, "task_source": None}, "private_memo": {"private_memo": ""}}
        if not isinstance(field, str) or field not in choices:
            raise RoomError("unknown-revocation")
        return self._change("revoke-" + field, expected_revision, request_id, choices[field])

    def _change(self, command, expected, request_id, fields):
        _uuid(request_id)
        create = command == "initialize"
        if type(expected) is not int or not (0 if create else 1) <= expected < _MAX_REVISION:
            raise RoomError("invalid-expected-revision")
        raw = json.dumps([command, expected, fields], sort_keys=True, ensure_ascii=False,
                         separators=(",", ":")).encode("utf-8")
        digest = hashlib.sha256(raw).hexdigest()
        with self._connect(write=True, create=create) as db:
            prior = db.execute("SELECT digest FROM operations WHERE request_id=?", (request_id,)).fetchone()
            if prior:
                if prior["digest"] != digest:
                    raise RoomError("idempotency-conflict")
                return self._read(db)
            if create:
                if db.execute("SELECT 1 FROM room").fetchone():
                    raise RoomError("room-already-initialized")
                db.execute("INSERT INTO room VALUES(1, ?, ?, 1, ?, ?, ?, ?, ?, ?)",
                           (str(uuid.uuid4()), str(uuid.uuid4()), *(fields[key] for key in _FIELDS)))
            else:
                current = self._read(db)
                if current["revision"] != expected:
                    raise RoomError("stale-revision")
                if command == "update":
                    if current["identity"] is None and fields.keys() & {"name", "reason", "identity_source"}:
                        if not {"name", "reason", "identity_source"} <= fields.keys():
                            raise RoomError("complete-identity-required")
                    if current["next_task"] is None and "task_source" in fields and "next_task" not in fields:
                        raise RoomError("complete-task-required")
                # Column names come exclusively from the fixed methods above.
                assignments = ", ".join(key + "=?" for key in fields)
                db.execute("UPDATE room SET " + assignments + ", revision=? WHERE singleton=1",
                           (*fields.values(), expected + 1))
            db.execute("INSERT INTO operations VALUES(?, ?, ?)", (request_id, digest, expected + 1))
            return self._read(db)
