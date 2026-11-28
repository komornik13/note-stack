"""Multi-process stress test: 8 processes post and read against one SQLite file.

Asserts no lost notes, unique ids, per-writer id ordering, and no lock/busy errors
surfacing to callers.
"""
from __future__ import annotations

import multiprocessing as mp
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

PROCS = 8
POSTS_PER_PROC = 50
BOARD = "stress"


def _worker(db_path: str, pid: int, out_q) -> None:
    """Post POSTS_PER_PROC notes, reading the inbox and a query between posts."""
    from notestack.store import Store

    ids = []
    errors = []
    seen_from_others = 0
    try:
        s = Store(db_path)
        who = f"worker{pid}"
        for i in range(POSTS_PER_PROC):
            try:
                r = s.post(BOARD, who, f"sub_{pid:02x}{i:04x}",
                           f"proc {pid} note {i} refs sub_{(pid + 1) % PROCS:02x}0000")
                ids.append(r["id"])
            except Exception as e:  # noqa: BLE001 - we want every failure reported
                errors.append(f"post: {type(e).__name__}: {e}")
            if i % 5 == 0:
                try:
                    picked, _ = s.take_unread(BOARD, who, max_notes=20)
                    seen_from_others += len(picked)
                    for n, _ in picked:
                        if n["author"] == who:
                            errors.append(f"inbox returned own note #{n['id']}")
                except Exception as e:  # noqa: BLE001
                    errors.append(f"inbox: {type(e).__name__}: {e}")
            if i % 7 == 0:
                try:
                    s.query(BOARD, text=f"proc {pid}", limit=10)
                    s.overview(BOARD)
                except Exception as e:  # noqa: BLE001
                    errors.append(f"read: {type(e).__name__}: {e}")
        s.close()
        out_q.put({"pid": pid, "ids": ids, "errors": errors, "seen": seen_from_others})
    except Exception as e:  # noqa: BLE001
        out_q.put({"pid": pid, "ids": ids, "errors": errors + [f"fatal: {e}"],
                   "seen": seen_from_others})


class ConcurrencyTests(unittest.TestCase):
    def test_eight_processes_no_lost_or_duplicate_notes(self):
        from notestack.store import Store

        d = tempfile.mkdtemp(prefix="notestack-stress-")
        db_path = os.path.join(d, "stress.db")
        self.addCleanup(_rm_tree, d)
        Store(db_path).close()  # create schema once, up front

        ctx = mp.get_context("spawn")
        q = ctx.Queue()
        procs = [ctx.Process(target=_worker, args=(db_path, pid, q)) for pid in range(PROCS)]
        for p in procs:
            p.start()
        results = [q.get(timeout=300) for _ in procs]
        for p in procs:
            p.join(timeout=60)
        exit_codes = [p.exitcode for p in procs]

        self.assertEqual(exit_codes, [0] * PROCS)
        errors = [(r["pid"], e) for r in results for e in r["errors"]]
        self.assertEqual(errors, [], "errors surfaced to callers")
        self.assertFalse(any("locked" in e.lower() or "busy" in e.lower() for _, e in errors))

        all_ids = [i for r in results for i in r["ids"]]
        self.assertEqual(len(all_ids), PROCS * POSTS_PER_PROC, "a post call returned no id")
        self.assertEqual(len(set(all_ids)), len(all_ids), "duplicate note ids")

        for r in results:
            self.assertEqual(r["ids"], sorted(r["ids"]), f"pid {r['pid']} ids not increasing")

        # every note is in the database exactly once, with the right author
        s = Store(db_path)
        try:
            count = s.stats(BOARD)["notes"]
            self.assertEqual(count, PROCS * POSTS_PER_PROC, "lost notes")
            rows = s.all_notes(BOARD)
            self.assertEqual({n["id"] for n in rows}, set(all_ids))
            per_author = {}
            for n in rows:
                per_author[n["author"]] = per_author.get(n["author"], 0) + 1
            self.assertEqual(per_author, {f"worker{p}": POSTS_PER_PROC for p in range(PROCS)})
            # a fresh reader sees everything (backfill covers the just-written notes)
            picked, remaining = s.take_unread(BOARD, "late-reader", max_notes=1000)
            self.assertEqual(len(picked) + remaining, PROCS * POSTS_PER_PROC)
        finally:
            s.close()


def _rm_tree(d: str) -> None:
    import shutil
    shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
