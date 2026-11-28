"""SQLite-backed note store shared by the MCP server, the hook and the CLI.

Concurrency model
- One sqlite connection per thread (``threading.local``), autocommit mode.
- WAL journal + busy_timeout so many processes can read while one writes.
- Every write goes through ``BEGIN IMMEDIATE`` (takes the write lock up front, so a
  read->write upgrade can never fail with SQLITE_BUSY mid-transaction).
- Note ids come from AUTOINCREMENT inside the write lock, so commit order equals id
  order and ``id`` is a safe monotonically increasing cursor.

"Seen" model (per board, per reader)
- ``cursors.last_id``: every note <= last_id counts as seen.
- ``seen``: notes above the cursor that were delivered out of order (priority first).
- After every delivery the cursor advances over the contiguous seen prefix and the
  covered ``seen`` rows are dropped.  Inbox, piggyback digests and hook pushes all
  share this state, so a note is shown to a reader once.
"""
from __future__ import annotations

import contextlib
import os
import random
import re
import sqlite3
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .canon import (
    canonicalize, extract_refs, norm_author, norm_board, norm_name, norm_tags,
)

KINDS = ("finding", "question", "answer", "correction", "warning", "todo", "status")
CONFIDENCES = ("low", "med", "high")
STATUSES = ("open", "resolved", "superseded")
DEFAULT_TTL_MIN = 20.0
MAX_BODY = 4000
SCHEMA_VERSION = 1

_KIND_ALIASES = {
    "fact": "finding", "find": "finding", "note": "finding", "info": "finding",
    "q": "question", "ask": "question", "reply": "answer", "fix": "correction",
    "correct": "correction", "warn": "warning", "task": "todo",
}
_CONF_ALIASES = {"medium": "med", "mid": "med", "m": "med", "l": "low", "h": "high",
                 "hi": "high", "lo": "low"}


class UserError(ValueError):
    """Bad input from the caller; reported as a tool error, never a crash."""


def default_db_path() -> str:
    p = os.environ.get("NOTESTACK_DB")
    if p:
        return os.path.abspath(os.path.expanduser(p))
    return os.path.join(os.path.expanduser("~"), ".notestack", "notestack.db")


def default_board() -> str:
    return norm_board(os.environ.get("NOTESTACK_BOARD"), "default")


def backfill_seconds() -> float:
    try:
        return float(os.environ.get("NOTESTACK_JOIN_BACKFILL_MIN", "10")) * 60.0
    except ValueError:
        return 600.0


_SCHEMA = """
CREATE TABLE IF NOT EXISTS notes(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  board TEXT NOT NULL,
  author TEXT NOT NULL,
  akey TEXT NOT NULL,
  subject TEXT NOT NULL,
  skey TEXT NOT NULL,
  kind TEXT NOT NULL,
  body TEXT NOT NULL,
  tags TEXT NOT NULL DEFAULT '',
  confidence TEXT,
  reply_to INTEGER,
  status TEXT NOT NULL DEFAULT 'open',
  created_at REAL NOT NULL,
  updated_at REAL,
  updated_by TEXT
);
CREATE INDEX IF NOT EXISTS ix_notes_board ON notes(board, id);
CREATE INDEX IF NOT EXISTS ix_notes_skey ON notes(board, skey, id);
CREATE INDEX IF NOT EXISTS ix_notes_akey ON notes(board, akey, id);
CREATE INDEX IF NOT EXISTS ix_notes_reply ON notes(reply_to);
CREATE TABLE IF NOT EXISTS refs(
  note_id INTEGER NOT NULL, board TEXT NOT NULL, rkey TEXT NOT NULL, src TEXT NOT NULL,
  PRIMARY KEY(note_id, rkey)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_refs_key ON refs(board, rkey);
CREATE TABLE IF NOT EXISTS cursors(
  board TEXT NOT NULL, reader TEXT NOT NULL, last_id INTEGER NOT NULL,
  PRIMARY KEY(board, reader)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS seen(
  board TEXT NOT NULL, reader TEXT NOT NULL, note_id INTEGER NOT NULL,
  PRIMARY KEY(board, reader, note_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS pushed(
  board TEXT NOT NULL, reader TEXT NOT NULL, note_id INTEGER NOT NULL,
  PRIMARY KEY(board, reader, note_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS claims(
  board TEXT NOT NULL, skey TEXT NOT NULL, subject TEXT NOT NULL,
  author TEXT NOT NULL, akey TEXT NOT NULL, intent TEXT NOT NULL DEFAULT '',
  created_at REAL NOT NULL, expires_at REAL NOT NULL,
  PRIMARY KEY(board, skey)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS watches(
  board TEXT NOT NULL, reader TEXT NOT NULL, wkey TEXT NOT NULL, raw TEXT NOT NULL,
  created_at REAL NOT NULL, PRIMARY KEY(board, reader, wkey)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS agents(
  board TEXT NOT NULL, akey TEXT NOT NULL, author TEXT NOT NULL,
  first_seen REAL NOT NULL, last_seen REAL NOT NULL,
  PRIMARY KEY(board, akey)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS hook_state(
  ikey TEXT PRIMARY KEY, board TEXT NOT NULL, reader TEXT NOT NULL,
  last_emit REAL NOT NULL DEFAULT 0) WITHOUT ROWID;
"""

_FTS_DDL = ("CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5("
            "subject, body, tags, tokenize=\"unicode61 tokenchars '_'\")")

_NOTE_COLS = ("id, board, author, akey, subject, skey, kind, body, tags, confidence, "
              "reply_to, status, created_at, updated_at")

# Wakes long-polling inbox calls in this process as soon as a note is posted here.
NEW_NOTE = threading.Condition()


def _row(r: sqlite3.Row) -> Dict[str, Any]:
    d = dict(r)
    t = d.get("tags") or ""
    d["tags"] = [x for x in t.split(",") if x]
    return d


class Store:
    def __init__(self, path: Optional[str] = None, busy_ms: int = 10000):
        self.path = path or default_db_path()
        self.busy_ms = busy_ms
        self._local = threading.local()
        d = os.path.dirname(self.path)
        if d:
            os.makedirs(d, exist_ok=True)
        self._init_schema()

    # ------------------------------------------------------------------ plumbing
    @property
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = self._connect()
            self._local.conn = c
        return c

    def _connect(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=self.busy_ms / 1000.0,
                            isolation_level=None, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute(f"PRAGMA busy_timeout={int(self.busy_ms)}")
        for attempt in range(50):
            try:
                c.execute("PRAGMA journal_mode=WAL")
                break
            except sqlite3.OperationalError:
                time.sleep(0.02 + random.random() * 0.05)
        c.execute("PRAGMA synchronous=NORMAL")
        return c

    def close(self) -> None:
        c = getattr(self._local, "conn", None)
        if c is not None:
            c.close()
            self._local.conn = None

    @contextlib.contextmanager
    def write(self):
        """BEGIN IMMEDIATE ... COMMIT with retry on lock contention."""
        c = self.conn
        delay = 0.01
        for attempt in range(200):
            try:
                c.execute("BEGIN IMMEDIATE")
                break
            except sqlite3.OperationalError as e:
                msg = str(e).lower()
                if "locked" not in msg and "busy" not in msg:
                    raise
                time.sleep(delay + random.random() * delay)
                delay = min(delay * 2, 0.25)
        else:
            raise sqlite3.OperationalError("database is locked (gave up)")
        try:
            yield c
        except BaseException:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        else:
            for attempt in range(100):
                try:
                    c.execute("COMMIT")
                    break
                except sqlite3.OperationalError as e:
                    if "locked" not in str(e).lower() and "busy" not in str(e).lower():
                        raise
                    time.sleep(0.02)

    def _init_schema(self) -> None:
        c = self.conn
        if c.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
            with self.write() as w:
                if w.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
                    for stmt in _SCHEMA.split(";"):
                        if stmt.strip():
                            w.execute(stmt)
                    try:
                        w.execute(_FTS_DDL)
                    except sqlite3.OperationalError:
                        pass  # no FTS5 in this build: LIKE fallback
                    w.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        try:
            c.execute("SELECT rowid FROM notes_fts LIMIT 0").fetchall()
            self._fts = True
        except sqlite3.OperationalError:
            self._fts = False

    @property
    def fts(self) -> bool:
        return self._fts

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def board_of(board: Optional[str]) -> str:
        return norm_board(board, default_board())

    def _touch_agent(self, c, board: str, akey: str, author: str, now: float) -> None:
        c.execute(
            "INSERT INTO agents(board, akey, author, first_seen, last_seen) VALUES (?,?,?,?,?) "
            "ON CONFLICT(board, akey) DO UPDATE SET last_seen=excluded.last_seen, "
            "author=excluded.author", (board, akey, author.strip(), now, now))

    def _ensure_reader(self, c, board: str, reader: str, now: float) -> bool:
        """Create the reader's cursor on first contact. Returns True if new.

        A newcomer's cursor starts just before notes from the last
        NOTESTACK_JOIN_BACKFILL_MIN minutes (default 10) so agents started together
        see each other's early notes, while older history is summarised instead.
        """
        r = c.execute("SELECT 1 FROM cursors WHERE board=? AND reader=?",
                      (board, reader)).fetchone()
        if r:
            return False
        cutoff = now - backfill_seconds()
        start = c.execute(
            "SELECT COALESCE(MAX(id), 0) FROM notes WHERE board=? AND created_at<?",
            (board, cutoff)).fetchone()[0]
        c.execute("INSERT OR IGNORE INTO cursors(board, reader, last_id) VALUES (?,?,?)",
                  (board, reader, start))
        return True

    def touch(self, board: str, who: str) -> bool:
        """Register activity + cursor for an identity. Returns True on first contact."""
        board = self.board_of(board)
        akey = _need_author(who)
        now = time.time()
        with self.write() as c:
            self._touch_agent(c, board, akey, who, now)
            return self._ensure_reader(c, board, akey, now)

    def latest_id(self, board: Optional[str] = None) -> int:
        if board is None:
            r = self.conn.execute("SELECT COALESCE(MAX(id),0) FROM notes").fetchone()
        else:
            r = self.conn.execute("SELECT COALESCE(MAX(id),0) FROM notes WHERE board=?",
                                  (self.board_of(board),)).fetchone()
        return int(r[0])

    def notes_by_ids(self, ids: Iterable[int], c=None) -> List[Dict[str, Any]]:
        ids = [int(i) for i in ids]
        if not ids:
            return []
        c = c or self.conn
        out: List[Dict[str, Any]] = []
        for chunk in _chunks(ids, 500):
            q = f"SELECT {_NOTE_COLS} FROM notes WHERE id IN ({','.join('?' * len(chunk))})"
            out.extend(_row(r) for r in c.execute(q, chunk))
        out.sort(key=lambda n: n["id"])
        return out

    def refs_for(self, ids: Sequence[int], c=None) -> Dict[int, List[str]]:
        c = c or self.conn
        res: Dict[int, List[str]] = {}
        for chunk in _chunks(list(ids), 500):
            q = f"SELECT note_id, rkey FROM refs WHERE note_id IN ({','.join('?' * len(chunk))})"
            for nid, k in c.execute(q, chunk):
                res.setdefault(nid, []).append(k)
        return res

    # ------------------------------------------------------------------ post
    def post(self, board: Optional[str], author: str, subject: str, body: str,
             kind: Optional[str] = None, tags: Optional[Sequence[str]] = None,
             refs: Optional[Sequence[str]] = None, confidence: Optional[str] = None,
             reply_to: Optional[int] = None) -> Dict[str, Any]:
        board = self.board_of(board)
        akey = _need_author(author)
        subj = (subject or "").strip()
        if not subj:
            raise UserError("subject is required (function/address like sub_401000, or a topic)")
        if len(subj) > 200:
            raise UserError("subject too long (max 200 chars); put details in body")
        try:
            canon = canonicalize(subj)
        except ValueError as e:
            raise UserError(str(e))
        body = (body or "").strip()
        if not body:
            raise UserError("body is required")
        if len(body) > MAX_BODY:
            raise UserError(f"body too long ({len(body)} chars, max {MAX_BODY}); "
                            "split into several atomic notes")
        kind = _norm_kind(kind)
        conf = _norm_conf(confidence)
        tag_list = norm_tags(tags or [])
        ref_keys: Dict[str, str] = {}
        for r in refs or []:
            try:
                ref_keys[canonicalize(r).key] = "x"
            except ValueError:
                pass
        for k in extract_refs(body):
            ref_keys.setdefault(k, "b")
        if canon.base:
            ref_keys.setdefault(canon.base, "s")
        ref_keys.pop(canon.key, None)
        reply_id = _opt_int(reply_to, "reply_to")
        now = time.time()
        with self.write() as c:
            self._touch_agent(c, board, akey, author, now)
            self._ensure_reader(c, board, akey, now)
            parent = None
            if reply_id is not None:
                parent = c.execute("SELECT id, board, akey, author, kind, status FROM notes "
                                   "WHERE id=?", (reply_id,)).fetchone()
                if parent is None or parent["board"] != board:
                    raise UserError(f"reply_to #{reply_id} not found on board '{board}'")
            dup = c.execute(
                "SELECT id FROM notes WHERE board=? AND akey=? AND skey=? AND body=? "
                "AND created_at>? ORDER BY id DESC LIMIT 1",
                (board, akey, canon.key, body, now - 300)).fetchone()
            if dup:
                return {"id": dup[0], "dup": True, "board": board, "skey": canon.key,
                        "subject": subj, "others": [], "claimed_by": None,
                        "renewed": False, "is_addr": canon.is_addr}
            cur = c.execute(
                "INSERT INTO notes(board, author, akey, subject, skey, kind, body, tags, "
                "confidence, reply_to, status, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (board, author.strip(), akey, subj, canon.key, kind, body,
                 ("," + ",".join(tag_list) + ",") if tag_list else "",
                 conf, reply_id, "open", now))
            nid = int(cur.lastrowid)
            c.executemany("INSERT OR IGNORE INTO refs(note_id, board, rkey, src) VALUES (?,?,?,?)",
                          [(nid, board, k, s) for k, s in ref_keys.items()])
            if self.fts:
                try:
                    c.execute("INSERT INTO notes_fts(rowid, subject, body, tags) VALUES (?,?,?,?)",
                              (nid, subj, body, " ".join(tag_list)))
                except sqlite3.OperationalError:
                    pass
            renewed = c.execute(
                "UPDATE claims SET expires_at=MAX(expires_at, ?) WHERE board=? AND skey=? "
                "AND akey=? AND expires_at>?",
                (now + DEFAULT_TTL_MIN * 60, board, canon.key, akey, now)).rowcount > 0
            superseded_parent = False
            if parent is not None and kind == "correction" and parent["akey"] == akey:
                c.execute("UPDATE notes SET status='superseded', updated_at=?, updated_by=? "
                          "WHERE id=?", (now, author.strip(), parent["id"]))
                superseded_parent = True
            others = [dict(r) for r in c.execute(
                "SELECT id, author, kind FROM notes WHERE board=? AND skey=? AND akey<>? "
                "ORDER BY id DESC LIMIT 6", (board, canon.key, akey))]
            cl = c.execute(
                "SELECT author, intent, expires_at FROM claims WHERE board=? AND skey=? "
                "AND akey<>? AND expires_at>?", (board, canon.key, akey, now)).fetchone()
        with NEW_NOTE:
            NEW_NOTE.notify_all()
        return {"id": nid, "dup": False, "board": board, "skey": canon.key, "subject": subj,
                "is_addr": canon.is_addr, "others": others,
                "claimed_by": dict(cl) if cl else None, "renewed": renewed,
                "superseded_parent": superseded_parent,
                "refs": sorted(ref_keys)}

    # ------------------------------------------------------------------ unread / seen
    def _unread_rows(self, c, board: str, reader: str, limit: int = 300) -> List[Dict[str, Any]]:
        q = (f"SELECT {', '.join('n.' + x.strip() for x in _NOTE_COLS.split(','))} "
             "FROM notes n JOIN cursors cu ON cu.board=n.board AND cu.reader=? "
             "WHERE n.board=? AND n.id>cu.last_id AND n.akey<>? AND NOT EXISTS("
             "SELECT 1 FROM seen s WHERE s.board=n.board AND s.reader=? AND s.note_id=n.id) "
             "ORDER BY n.id LIMIT ?")
        return [_row(r) for r in c.execute(q, (reader, board, reader, reader, limit))]

    def _count_unread(self, c, board: str, reader: str) -> int:
        q = ("SELECT COUNT(*) FROM notes n JOIN cursors cu ON cu.board=n.board AND cu.reader=? "
             "WHERE n.board=? AND n.id>cu.last_id AND n.akey<>? AND NOT EXISTS("
             "SELECT 1 FROM seen s WHERE s.board=n.board AND s.reader=? AND s.note_id=n.id)")
        return int(c.execute(q, (reader, board, reader, reader)).fetchone()[0])

    def has_unread(self, board: str, reader: str) -> bool:
        """Cheap read-only probe (no write lock)."""
        board = self.board_of(board)
        reader = norm_author(reader)
        q = ("SELECT 1 FROM notes n JOIN cursors cu ON cu.board=n.board AND cu.reader=? "
             "WHERE n.board=? AND n.id>cu.last_id AND n.akey<>? AND NOT EXISTS("
             "SELECT 1 FROM seen s WHERE s.board=n.board AND s.reader=? AND s.note_id=n.id) "
             "LIMIT 1")
        return self.conn.execute(q, (reader, board, reader, reader)).fetchone() is not None

    def cursor_exists(self, board: str, reader: str) -> bool:
        board = self.board_of(board)
        reader = norm_author(reader)
        return self.conn.execute("SELECT 1 FROM cursors WHERE board=? AND reader=?",
                                 (board, reader)).fetchone() is not None

    def _mark_seen(self, c, board: str, reader: str, ids: Iterable[int]) -> None:
        ids = list(ids)
        row = c.execute("SELECT last_id FROM cursors WHERE board=? AND reader=?",
                        (board, reader)).fetchone()
        if row is None:
            return
        cur = int(row[0])
        c.executemany("INSERT OR IGNORE INTO seen(board, reader, note_id) VALUES (?,?,?)",
                      [(board, reader, int(i)) for i in ids if int(i) > cur])
        nxt = c.execute(
            "SELECT MIN(n.id) FROM notes n WHERE n.board=? AND n.id>? AND n.akey<>? AND NOT "
            "EXISTS(SELECT 1 FROM seen s WHERE s.board=n.board AND s.reader=? AND s.note_id=n.id)",
            (board, cur, reader, reader)).fetchone()[0]
        if nxt is None:
            new = c.execute("SELECT COALESCE(MAX(id), ?) FROM notes WHERE board=?",
                            (cur, board)).fetchone()[0]
        else:
            new = int(nxt) - 1
        if new > cur:
            c.execute("UPDATE cursors SET last_id=? WHERE board=? AND reader=?",
                      (new, board, reader))
            c.execute("DELETE FROM seen WHERE board=? AND reader=? AND note_id<=?",
                      (board, reader, new))

    def mark_seen(self, board: str, reader: str, ids: Iterable[int]) -> None:
        board = self.board_of(board)
        reader = norm_author(reader)
        with self.write() as c:
            self._mark_seen(c, board, reader, ids)

    # ------------------------------------------------------------------ interest / priority
    def interest(self, c, board: str, reader: str, now: Optional[float] = None
                 ) -> Tuple[Set[str], List[str]]:
        """(keys, name_terms) the reader cares about: explicit watches, active claims,
        and subjects they posted on recently."""
        now = now or time.time()
        keys: Set[str] = set()
        for (k,) in c.execute("SELECT wkey FROM watches WHERE board=? AND reader=?",
                              (board, reader)):
            keys.add(k)
        for (k,) in c.execute("SELECT skey FROM claims WHERE board=? AND akey=? AND expires_at>?",
                              (board, reader, now)):
            keys.add(k)
        for (k,) in c.execute("SELECT DISTINCT skey FROM (SELECT skey FROM notes WHERE board=? "
                              "AND akey=? ORDER BY id DESC LIMIT 60)", (board, reader)):
            keys.add(k)
        terms = [k for k in keys if not k.startswith("0x") and "!0x" not in k
                 and "+0x" not in k and len(k) >= 4]
        return keys, terms

    def prioritize(self, c, board: str, reader: str, notes: List[Dict[str, Any]],
                   now: Optional[float] = None) -> List[Tuple[Dict[str, Any], str]]:
        """Order notes: on-your-subjects / replies-to-you / @mentions first; then
        corrections+warnings+questions; then the rest. Returns (note, reason)."""
        if not notes:
            return []
        keys, terms = self.interest(c, board, reader, now)
        refs = self.refs_for([n["id"] for n in notes], c)
        parents = {n["reply_to"] for n in notes if n.get("reply_to")}
        parent_author: Dict[int, str] = {}
        for chunk in _chunks(list(parents), 500):
            q = f"SELECT id, akey FROM notes WHERE id IN ({','.join('?' * len(chunk))})"
            for pid, ak in c.execute(q, chunk):
                parent_author[pid] = ak
        mention = "@" + reader
        out: List[Tuple[int, int, Dict[str, Any], str]] = []
        for n in notes:
            n["refs"] = refs.get(n["id"], [])
            reason = ""
            if n.get("reply_to") and parent_author.get(n["reply_to"]) == reader:
                reason = "reply to you"
            elif n["skey"] in keys:
                reason = "your subject"
            elif any(r in keys for r in n["refs"]):
                reason = "refs your subject"
            else:
                low = n["body"].casefold()
                if mention in low:
                    reason = "mentions you"
                elif any(t in low for t in terms):
                    reason = "mentions your subject"
            if reason:
                tier = 0
            elif n["kind"] in ("correction", "warning", "question"):
                tier = 1
            elif n["kind"] in ("finding", "answer"):
                tier = 2
            else:
                tier = 3
            out.append((tier, n["id"], n, reason))
        out.sort(key=lambda t: (t[0], t[1]))
        return [(n, r) for _, _, n, r in out]

    def take_unread(self, board: str, reader: str, max_notes: int, max_chars: int = 0,
                    measure=None, priority_only: bool = False,
                    exclude: Iterable[int] = (), via: Optional[str] = None,
                    throttle: Optional[Tuple[str, float]] = None
                    ) -> Tuple[List[Tuple[Dict[str, Any], str]], int]:
        """Atomically select up to max_notes unread notes (priority first), mark them seen,
        and return (picked, remaining_unread).  ``measure(note)->int`` sizes each note
        for the ``max_chars`` budget.  ``throttle=(ikey, seconds)``: unless a priority
        note is pending, deliver nothing if the identity emitted < seconds ago."""
        board = self.board_of(board)
        reader = norm_author(reader)
        excl = set(int(i) for i in exclude)
        now = time.time()
        with self.write() as c:
            self._ensure_reader(c, board, reader, now)  # first contact: create the cursor
            rows = [r for r in self._unread_rows(c, board, reader) if r["id"] not in excl]
            if excl:
                self._mark_seen(c, board, reader, excl)
            if not rows:
                return [], 0
            ordered = self.prioritize(c, board, reader, rows, now)
            has_prio = bool(ordered and ordered[0][1])
            if throttle is not None:
                ikey, secs = throttle
                r = c.execute("SELECT last_emit FROM hook_state WHERE ikey=?", (ikey,)).fetchone()
                last = float(r[0]) if r else 0.0
                if not has_prio and now - last < secs:
                    return [], len(rows)
            if priority_only:
                ordered = [t for t in ordered if t[1]]
            picked: List[Tuple[Dict[str, Any], str]] = []
            used = 0
            for n, reason in ordered:
                if len(picked) >= max_notes:
                    break
                size = measure(n) if measure else 0
                if max_chars and picked and used + size > max_chars:
                    break
                picked.append((n, reason))
                used += size
            if picked:
                self._mark_seen(c, board, reader, [n["id"] for n, _ in picked])
                if via == "hook":
                    c.executemany("INSERT OR IGNORE INTO pushed(board, reader, note_id) "
                                  "VALUES (?,?,?)", [(board, reader, n["id"]) for n, _ in picked])
                if throttle is not None:
                    c.execute("INSERT INTO hook_state(ikey, board, reader, last_emit) "
                              "VALUES (?,?,?,?) ON CONFLICT(ikey) DO UPDATE SET "
                              "last_emit=excluded.last_emit, board=excluded.board, "
                              "reader=excluded.reader", (throttle[0], board, reader, now))
            remaining = self._count_unread(c, board, reader)
        return picked, remaining

    def pop_pushed(self, board: str, reader: str, limit: int = 12) -> List[int]:
        board = self.board_of(board)
        reader = norm_author(reader)
        with self.write() as c:
            ids = [r[0] for r in c.execute(
                "SELECT note_id FROM pushed WHERE board=? AND reader=? ORDER BY note_id",
                (board, reader))]
            if ids:
                c.execute("DELETE FROM pushed WHERE board=? AND reader=?", (board, reader))
        return ids[-limit:]

    def add_watches(self, board: str, reader: str, subjects: Sequence[str]) -> List[str]:
        """Store watch subjects; returns canonical keys that were newly added."""
        board = self.board_of(board)
        reader = norm_author(reader)
        now = time.time()
        new: List[str] = []
        with self.write() as c:
            for s in subjects or []:
                try:
                    k = canonicalize(s).key
                except ValueError:
                    continue
                cur = c.execute("INSERT OR IGNORE INTO watches(board, reader, wkey, raw, created_at) "
                                "VALUES (?,?,?,?,?)", (board, reader, k, str(s).strip(), now))
                if cur.rowcount:
                    new.append(k)
            # cap watches per reader at the 80 most recent
            c.execute("DELETE FROM watches WHERE board=? AND reader=? AND wkey NOT IN ("
                      "SELECT wkey FROM watches WHERE board=? AND reader=? "
                      "ORDER BY created_at DESC LIMIT 80)", (board, reader, board, reader))
        return new

    def subject_notes(self, board: str, keys: Sequence[str], exclude_author: Optional[str] = None,
                      limit: int = 50, c=None) -> List[Dict[str, Any]]:
        """Notes whose subject is one of keys, or that reference / mention one of them."""
        c = c or self.conn
        board = self.board_of(board)
        keys = list(dict.fromkeys(keys))
        if not keys:
            return []
        ids: Set[int] = set()
        ph = ",".join("?" * len(keys))
        for (i,) in c.execute(f"SELECT id FROM notes WHERE board=? AND skey IN ({ph}) "
                              f"ORDER BY id DESC LIMIT ?", (board, *keys, limit)):
            ids.add(i)
        for (i,) in c.execute(f"SELECT note_id FROM refs WHERE board=? AND rkey IN ({ph}) "
                              f"ORDER BY note_id DESC LIMIT ?", (board, *keys, limit)):
            ids.add(i)
        for k in keys:
            if not k.startswith("0x") and len(k) >= 4:
                like = "%" + _like_escape(k) + "%"
                for (i,) in c.execute("SELECT id FROM notes WHERE board=? AND body LIKE ? "
                                      "ESCAPE '\\' ORDER BY id DESC LIMIT ?", (board, like, limit)):
                    ids.add(i)
        notes = self.notes_by_ids(ids, c)
        if exclude_author:
            ea = norm_author(exclude_author)
            notes = [n for n in notes if n["akey"] != ea]
        return notes[-limit:]

    # ------------------------------------------------------------------ query
    def query(self, board: Optional[str], subjects: Optional[Sequence[str]] = None,
              text: Optional[str] = None, author: Optional[str] = None,
              kind: Optional[str] = None, tags: Optional[Sequence[str]] = None,
              status: Optional[str] = None, ids: Optional[Sequence[int]] = None,
              limit: int = 20) -> Dict[str, Any]:
        board = self.board_of(board)
        c = self.conn
        limit = max(1, min(int(limit or 20), 100))
        where = ["n.board=?"]
        args: List[Any] = [board]
        cand: Optional[Set[int]] = None
        keys: List[str] = []
        if subjects:
            for s in subjects:
                try:
                    keys.append(canonicalize(s).key)
                except ValueError:
                    pass
            keys = list(dict.fromkeys(keys))
            cand = {n["id"] for n in self.subject_notes(board, keys, limit=500, c=c)}
        if ids:
            idset = {int(i) for i in ids}
            cand = idset if cand is None else (cand | idset)
        order = "n.id DESC"
        fts_ids: Optional[List[int]] = None
        if text and text.strip():
            fts_ids = self._text_search(board, text)
            tset = set(fts_ids)
            cand = tset if cand is None else (cand & tset)
        if cand is not None:
            if not cand:
                return {"board": board, "notes": [], "keys": keys, "total": 0}
            where.append(f"n.id IN ({','.join(str(int(i)) for i in cand)})")
        if author:
            where.append("n.akey=?")
            args.append(norm_author(author))
        if kind:
            where.append("n.kind=?")
            args.append(_norm_kind(kind))
        if status:
            st = str(status).strip().lower()
            if st not in STATUSES:
                raise UserError(f"status must be one of {', '.join(STATUSES)}")
            where.append("n.status=?")
            args.append(st)
        for t in norm_tags(tags or []):
            where.append("n.tags LIKE ? ESCAPE '\\'")
            args.append("%," + _like_escape(t) + ",%")
        cols = ", ".join("n." + x.strip() for x in _NOTE_COLS.split(","))
        sql = f"SELECT {cols} FROM notes n WHERE {' AND '.join(where)} ORDER BY {order}"
        rows = [_row(r) for r in c.execute(sql, args)]
        total = len(rows)
        if fts_ids is not None:
            rank = {i: p for p, i in enumerate(fts_ids)}
            rows.sort(key=lambda n: rank.get(n["id"], 1 << 30))
        rows = rows[:limit]
        # threading: pull in parents (to the root) and replies of matched notes
        have = {n["id"]: n for n in rows}
        frontier = [n["reply_to"] for n in rows if n.get("reply_to")]
        while frontier and len(have) < limit + 60:
            need = [i for i in frontier if i not in have]
            got = self.notes_by_ids(need, c)
            for n in got:
                n["_context"] = True
                have[n["id"]] = n
            frontier = [n["reply_to"] for n in got if n.get("reply_to")]
        layer = list(have)
        for _ in range(3):
            if not layer or len(have) >= limit + 60:
                break
            ph = ",".join("?" * len(layer))
            kids = [_row(r) for r in c.execute(
                f"SELECT {_NOTE_COLS} FROM notes WHERE reply_to IN ({ph}) ORDER BY id", layer)]
            layer = []
            for k in kids:
                if k["id"] not in have:
                    have[k["id"]] = k
                    layer.append(k["id"])
        refs = self.refs_for(list(have), c)
        for i, n in have.items():
            n["refs"] = refs.get(i, [])
        order_ids = [n["id"] for n in rows]
        return {"board": board, "notes": list(have.values()), "order": order_ids,
                "keys": keys, "total": total}

    def _text_search(self, board: str, text: str) -> List[int]:
        toks = [t for t in re.findall(r"[\w]+", text.casefold()) if t]
        if not toks:
            return []
        c = self.conn
        ids: List[int] = []
        if self.fts:
            q = " ".join('"%s"*' % t.replace('"', '') for t in toks[:12])
            try:
                ids = [r[0] for r in c.execute(
                    "SELECT f.rowid FROM notes_fts f JOIN notes n ON n.id=f.rowid "
                    "WHERE notes_fts MATCH ? AND n.board=? ORDER BY bm25(notes_fts) LIMIT 500",
                    (q, board))]
            except sqlite3.OperationalError:
                ids = []
        if not ids:
            where = []
            args: List[Any] = [board]
            for t in toks[:12]:
                like = "%" + _like_escape(t) + "%"
                where.append("(subject LIKE ? ESCAPE '\\' OR body LIKE ? ESCAPE '\\' "
                             "OR tags LIKE ? ESCAPE '\\')")
                args.extend([like, like, like])
            ids = [r[0] for r in c.execute(
                f"SELECT id FROM notes WHERE board=? AND {' AND '.join(where)} "
                "ORDER BY id DESC LIMIT 500", args)]
        # address-looking tokens also match by canonical subject/ref key
        extra: List[int] = []
        for raw in re.findall(r"[\w$@.:+]+", text):
            try:
                cn = canonicalize(raw)
            except ValueError:
                continue
            if cn.is_addr:
                extra.extend(n["id"] for n in self.subject_notes(board, [cn.key], limit=200, c=c))
        seen = set(ids)
        return ids + [i for i in sorted(set(extra), reverse=True) if i not in seen]

    # ------------------------------------------------------------------ claims
    def claim(self, board: Optional[str], author: str, subject: str, intent: Optional[str] = None,
              ttl_minutes: Optional[float] = None) -> Dict[str, Any]:
        board = self.board_of(board)
        akey = _need_author(author)
        try:
            canon = canonicalize(subject)
        except ValueError as e:
            raise UserError(str(e))
        ttl = _ttl(ttl_minutes)
        intent = (intent or "").strip()[:200]
        now = time.time()
        with self.write() as c:
            self._touch_agent(c, board, akey, author, now)
            self._ensure_reader(c, board, akey, now)
            c.execute("DELETE FROM claims WHERE board=? AND expires_at<=?", (board, now))
            cur = c.execute("SELECT * FROM claims WHERE board=? AND skey=?",
                            (board, canon.key)).fetchone()
            if cur is not None and cur["akey"] != akey:
                return {"ok": False, "board": board, "skey": canon.key, "subject": subject.strip(),
                        "holder": cur["author"], "intent": cur["intent"],
                        "since": cur["created_at"], "expires_at": cur["expires_at"]}
            created = cur["created_at"] if cur is not None else now
            if cur is not None and not intent:
                intent = cur["intent"]
            c.execute("INSERT INTO claims(board, skey, subject, author, akey, intent, created_at, "
                      "expires_at) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(board, skey) DO UPDATE SET "
                      "subject=excluded.subject, author=excluded.author, akey=excluded.akey, "
                      "intent=excluded.intent, created_at=excluded.created_at, "
                      "expires_at=excluded.expires_at",
                      (board, canon.key, subject.strip(), author.strip(), akey, intent, created,
                       now + ttl))
            # claiming == watching
            c.execute("INSERT OR IGNORE INTO watches(board, reader, wkey, raw, created_at) "
                      "VALUES (?,?,?,?,?)", (board, akey, canon.key, subject.strip(), now))
        return {"ok": True, "renewed": cur is not None, "board": board, "skey": canon.key,
                "subject": subject.strip(), "expires_at": now + ttl, "intent": intent}

    def release(self, board: Optional[str], author: str, subject: str) -> bool:
        board = self.board_of(board)
        akey = _need_author(author)
        try:
            key = canonicalize(subject).key
        except ValueError as e:
            raise UserError(str(e))
        with self.write() as c:
            self._touch_agent(c, board, akey, author, time.time())
            return c.execute("DELETE FROM claims WHERE board=? AND skey=? AND akey=?",
                             (board, key, akey)).rowcount > 0

    def active_claims(self, board: str, c=None, keys: Optional[Sequence[str]] = None,
                      akey: Optional[str] = None) -> List[Dict[str, Any]]:
        c = c or self.conn
        board = self.board_of(board)
        sql = "SELECT * FROM claims WHERE board=? AND expires_at>?"
        args: List[Any] = [board, time.time()]
        if keys:
            sql += f" AND skey IN ({','.join('?' * len(keys))})"
            args.extend(keys)
        if akey:
            sql += " AND akey=?"
            args.append(akey)
        return [dict(r) for r in c.execute(sql + " ORDER BY created_at", args)]

    # ------------------------------------------------------------------ update
    def update(self, board: Optional[str], author: str, note_id: Any,
               status: Optional[str] = None, body: Optional[str] = None) -> Dict[str, Any]:
        akey = _need_author(author)
        nid = _opt_int(note_id, "id")
        if nid is None:
            raise UserError("id is required")
        st = None
        if status is not None and str(status).strip():
            st = str(status).strip().lower()
            if st not in STATUSES:
                raise UserError(f"status must be one of {', '.join(STATUSES)}")
        nb = None
        if body is not None and str(body).strip():
            nb = str(body).strip()
            if len(nb) > MAX_BODY:
                raise UserError(f"body too long (max {MAX_BODY})")
        if st is None and nb is None:
            raise UserError("nothing to update: give status and/or body")
        now = time.time()
        with self.write() as c:
            n = c.execute(f"SELECT {_NOTE_COLS} FROM notes WHERE id=?", (nid,)).fetchone()
            if n is None:
                raise UserError(f"note #{nid} not found")
            own = n["akey"] == akey
            if nb is not None and not own:
                raise UserError(f"#{nid} is by {n['author']}; only the author can edit the body. "
                                "Post kind=correction with reply_to instead.")
            if st is not None and not own and not (
                    st == "resolved" and n["kind"] in ("question", "todo")):
                raise UserError(f"#{nid} is by {n['author']}; others may only mark a question/todo "
                                "resolved. Post kind=correction with reply_to to dispute it.")
            self._touch_agent(c, n["board"], akey, author, now)
            sets, args = ["updated_at=?", "updated_by=?"], [now, author.strip()]
            if st is not None:
                sets.append("status=?")
                args.append(st)
            if nb is not None:
                sets.append("body=?")
                args.append(nb)
            c.execute(f"UPDATE notes SET {', '.join(sets)} WHERE id=?", (*args, nid))
            if nb is not None:
                c.execute("DELETE FROM refs WHERE note_id=? AND src='b'", (nid,))
                skey = n["skey"]
                c.executemany("INSERT OR IGNORE INTO refs(note_id, board, rkey, src) "
                              "VALUES (?,?,?,'b')",
                              [(nid, n["board"], k) for k in extract_refs(nb) if k != skey])
                if self.fts:
                    try:
                        c.execute("DELETE FROM notes_fts WHERE rowid=?", (nid,))
                        c.execute("INSERT INTO notes_fts(rowid, subject, body, tags) "
                                  "VALUES (?,?,?,?)", (nid, n["subject"], nb,
                                                       " ".join(x for x in n["tags"].split(",") if x)))
                    except sqlite3.OperationalError:
                        pass
        return {"id": nid, "board": n["board"], "status": st or n["status"],
                "edited": nb is not None}

    # ------------------------------------------------------------------ overview
    def boards(self) -> List[Dict[str, Any]]:
        c = self.conn
        return [dict(r) for r in c.execute(
            "SELECT board, COUNT(*) AS notes, COUNT(DISTINCT akey) AS authors, "
            "MAX(created_at) AS last FROM notes GROUP BY board ORDER BY last DESC")]

    def overview(self, board: Optional[str]) -> Dict[str, Any]:
        board = self.board_of(board)
        c = self.conn
        now = time.time()
        tot = c.execute("SELECT COUNT(*), MAX(created_at), MAX(id) FROM notes WHERE board=?",
                        (board,)).fetchone()
        kinds = {k: n for k, n in c.execute(
            "SELECT kind, COUNT(*) FROM notes WHERE board=? GROUP BY kind", (board,))}
        agents = [dict(r) for r in c.execute(
            "SELECT a.author, a.last_seen, a.first_seen, "
            "(SELECT COUNT(*) FROM notes n WHERE n.board=a.board AND n.akey=a.akey) AS posts "
            "FROM agents a WHERE a.board=? ORDER BY a.last_seen DESC LIMIT 40", (board,))]
        subjects = [dict(r) for r in c.execute(
            "SELECT skey, COUNT(*) AS n, MAX(id) AS last_id, "
            "(SELECT subject FROM notes x WHERE x.board=n.board AND x.skey=n.skey "
            " ORDER BY id DESC LIMIT 1) AS subject, "
            "GROUP_CONCAT(DISTINCT kind) AS kinds, COUNT(DISTINCT akey) AS authors "
            "FROM notes n WHERE board=? GROUP BY skey ORDER BY n DESC, last_id DESC LIMIT 25",
            (board,))]
        nsubj = c.execute("SELECT COUNT(DISTINCT skey) FROM notes WHERE board=?",
                          (board,)).fetchone()[0]
        claims = self.active_claims(board, c)
        questions = [_row(r) for r in c.execute(
            f"SELECT {_NOTE_COLS} FROM notes WHERE board=? AND kind='question' AND status='open' "
            "ORDER BY id DESC LIMIT 12", (board,))]
        qids = [q["id"] for q in questions]
        answers: Dict[int, int] = {}
        if qids:
            for pid, cnt in c.execute(
                    f"SELECT reply_to, COUNT(*) FROM notes WHERE reply_to IN "
                    f"({','.join('?' * len(qids))}) GROUP BY reply_to", qids):
                answers[pid] = cnt
        nq = c.execute("SELECT COUNT(*) FROM notes WHERE board=? AND kind='question' "
                       "AND status='open'", (board,)).fetchone()[0]
        corrections = [_row(r) for r in c.execute(
            f"SELECT {_NOTE_COLS} FROM notes WHERE board=? AND kind='correction' "
            "ORDER BY id DESC LIMIT 6", (board,))]
        warnings = [_row(r) for r in c.execute(
            f"SELECT {_NOTE_COLS} FROM notes WHERE board=? AND kind='warning' AND status='open' "
            "ORDER BY id DESC LIMIT 5", (board,))]
        todos = c.execute("SELECT COUNT(*) FROM notes WHERE board=? AND kind='todo' "
                          "AND status='open'", (board,)).fetchone()[0]
        parents = self.notes_by_ids({x["reply_to"] for x in corrections if x.get("reply_to")}, c)
        return {"board": board, "total": tot[0] or 0, "last": tot[1], "max_id": tot[2] or 0,
                "kinds": kinds, "agents": agents, "subjects": subjects, "n_subjects": nsubj,
                "claims": claims, "questions": questions, "answers": answers, "n_questions": nq,
                "corrections": corrections, "parents": {p["id"]: p for p in parents},
                "warnings": warnings, "todos": todos, "now": now}

    def claims_of(self, board: str, reader: str) -> List[Dict[str, Any]]:
        return self.active_claims(board, akey=norm_author(reader))

    def stats(self, board: str) -> Dict[str, Any]:
        board = self.board_of(board)
        c = self.conn
        r = c.execute("SELECT COUNT(*), COUNT(DISTINCT akey), COUNT(DISTINCT skey) FROM notes "
                      "WHERE board=?", (board,)).fetchone()
        nc = c.execute("SELECT COUNT(*) FROM claims WHERE board=? AND expires_at>?",
                       (board, time.time())).fetchone()[0]
        return {"notes": r[0], "authors": r[1], "subjects": r[2], "claims": nc}

    def since(self, board: Optional[str], after_id: int, limit: int = 200) -> List[Dict[str, Any]]:
        """Notes with id > after_id (all authors). Used by the CLI tail."""
        c = self.conn
        if board is None:
            rows = c.execute(f"SELECT {_NOTE_COLS} FROM notes WHERE id>? ORDER BY id LIMIT ?",
                             (after_id, limit))
        else:
            rows = c.execute(f"SELECT {_NOTE_COLS} FROM notes WHERE board=? AND id>? "
                             "ORDER BY id LIMIT ?", (self.board_of(board), after_id, limit))
        return [_row(r) for r in rows]

    def all_notes(self, board: str) -> List[Dict[str, Any]]:
        board = self.board_of(board)
        rows = [_row(r) for r in self.conn.execute(
            f"SELECT {_NOTE_COLS} FROM notes WHERE board=? ORDER BY id", (board,))]
        refs = self.refs_for([n["id"] for n in rows])
        for n in rows:
            n["refs"] = refs.get(n["id"], [])
        return rows

    def purge(self, board: str) -> int:
        board = self.board_of(board)
        with self.write() as c:
            n = c.execute("SELECT COUNT(*) FROM notes WHERE board=?", (board,)).fetchone()[0]
            if self.fts:
                try:
                    c.execute("DELETE FROM notes_fts WHERE rowid IN "
                              "(SELECT id FROM notes WHERE board=?)", (board,))
                except sqlite3.OperationalError:
                    pass
            for t in ("refs", "notes", "cursors", "seen", "pushed", "claims", "watches",
                      "agents", "hook_state"):
                c.execute(f"DELETE FROM {t} WHERE board=?", (board,))
        return n


# ---------------------------------------------------------------------- utils
def _chunks(seq: Sequence[Any], n: int):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def _like_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _need_author(author: Optional[str]) -> str:
    a = norm_author(author)
    if not a:
        raise UserError("author/reader is required: use the unique agent name you were given")
    if len(a) > 64:
        raise UserError("author name too long (max 64)")
    return a


def _norm_kind(kind: Optional[str]) -> str:
    k = (kind or "finding").strip().lower()
    k = _KIND_ALIASES.get(k, k)
    if k not in KINDS:
        raise UserError(f"kind must be one of {'|'.join(KINDS)}")
    return k


def _norm_conf(conf: Optional[str]) -> Optional[str]:
    if conf is None or not str(conf).strip():
        return None
    k = str(conf).strip().lower()
    k = _CONF_ALIASES.get(k, k)
    if k not in CONFIDENCES:
        raise UserError("confidence must be low|med|high")
    return k


def _opt_int(v: Any, name: str) -> Optional[int]:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        return int(str(v).strip().lstrip("#"))
    except ValueError:
        raise UserError(f"{name} must be a note id (integer)")


def _ttl(ttl_minutes: Optional[float]) -> float:
    if ttl_minutes is None or ttl_minutes == "":
        return DEFAULT_TTL_MIN * 60
    try:
        t = float(ttl_minutes)
    except (TypeError, ValueError):
        raise UserError("ttl_minutes must be a number")
    return max(1.0, min(t, 240.0)) * 60
