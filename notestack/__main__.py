"""Human CLI for the notestack board.

    python -m notestack tail [--board B] [-f] [-n N]
    python -m notestack board [B]
    python -m notestack search TEXT [--board B]
    python -m notestack export --board B --md [-o FILE]
    python -m notestack purge --board B [--yes]

Plain text output. The database comes from NOTESTACK_DB (default ~/.notestack/notestack.db);
--db overrides it for one invocation.
"""
from __future__ import annotations

import argparse
import sys
import time
from typing import Any, Dict, List, Optional

from . import fmt
from .store import Store, UserError, default_board, default_db_path


def _ts(ts: Optional[float]) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if ts else "-"


def _store(args: argparse.Namespace) -> Store:
    path = args.db or default_db_path()
    return Store(path)


def _board(args: argparse.Namespace) -> str:
    return Store.board_of(args.board) if args.board else default_board()


def _note_row(n: Dict[str, Any]) -> str:
    return f"{_ts(n['created_at'])} [{n['board']}] {fmt.note_line(n, body_max=300)}"


# ---------------------------------------------------------------- commands
def cmd_tail(args: argparse.Namespace) -> int:
    s = _store(args)
    board = Store.board_of(args.board) if args.board else None  # None = all boards
    rows = _recent(s, board, args.lines)
    for n in rows:
        print(_note_row(n))
    if not rows and not args.follow:
        print("(no notes yet)")
    if not args.follow:
        return 0
    last = rows[-1]["id"] if rows else s.latest_id(board)
    try:
        while True:
            fresh = s.since(board, last, limit=200)
            for n in fresh:
                print(_note_row(n), flush=True)
                last = n["id"]
            if not fresh:
                time.sleep(args.interval)
    except KeyboardInterrupt:
        return 0


def _recent(s: Store, board: Optional[str], n: int) -> List[Dict[str, Any]]:
    """Last n notes, oldest first, on one board or across all boards."""
    if n <= 0:
        return []
    if board is None:
        cur = s.conn.execute("SELECT id FROM notes ORDER BY id DESC LIMIT ?", (n,))
    else:
        cur = s.conn.execute("SELECT id FROM notes WHERE board=? ORDER BY id DESC LIMIT ?",
                             (board, n))
    ids = [r[0] for r in cur]
    return s.notes_by_ids(ids)


def cmd_board(args: argparse.Namespace) -> int:
    s = _store(args)
    if not args.board:
        boards = s.boards()
        if not boards:
            print("(no boards yet)")
            return 0
        for b in boards:
            print(f"{b['board']}: {b['notes']} notes, {b['authors']} authors, "
                  f"last {_ts(b['last'])}")
        return 0
    board = Store.board_of(args.board)
    ov = s.overview(board)
    if ov["total"] == 0:
        print(f"board '{board}': empty")
        return 0
    kinds = ", ".join(f"{k} {v}" for k, v in sorted(ov["kinds"].items()))
    print(f"board '{board}': {ov['total']} notes, {ov['n_subjects']} subjects, last {_ts(ov['last'])}")
    print(f"kinds: {kinds}")
    print(f"open questions: {ov['n_questions']}   open todos: {ov['todos']}")
    print("")
    print("agents:")
    for a in ov["agents"]:
        word = "post" if a["posts"] == 1 else "posts"
        print(f"  {a['author']}: {a['posts']} {word}, last seen {_ts(a['last_seen'])}")
    print("")
    print("subjects (most active first):")
    for sj in ov["subjects"]:
        print(f"  {sj['subject']}  [{sj['n']} notes, {sj['authors']} authors, {sj['kinds']}]")
    if ov["claims"]:
        print("")
        print("active claims:")
        for cl in ov["claims"]:
            print(f"  {fmt.claim_line(cl, ov['now'])}")
    if ov["warnings"]:
        print("")
        print("warnings:")
        for w in ov["warnings"]:
            print(f"  {fmt.note_line(w, body_max=200)}")
    if ov["corrections"]:
        print("")
        print("recent corrections:")
        for c in ov["corrections"]:
            print(f"  {fmt.note_line(c, body_max=200)}")
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    s = _store(args)
    board = _board(args)
    res = s.query(board, text=args.text, limit=args.limit)
    if not res["notes"]:
        print(f"no notes matching {args.text!r} on board '{board}'")
        return 0
    print(f"{res['total']} match(es) on board '{board}' (showing up to {args.limit}):")
    print(fmt.threads(res["notes"], order=res["order"], now=time.time(), body_max=400))
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    s = _store(args)
    board = Store.board_of(args.board)
    notes = s.all_notes(board)
    if not notes:
        print(f"board '{board}' has no notes", file=sys.stderr)
        return 1
    text = _markdown(board, notes)
    if args.output:
        with open(args.output, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        print(f"wrote {len(notes)} notes to {args.output}")
    else:
        sys.stdout.write(text)
    return 0


def _markdown(board: str, notes: List[Dict[str, Any]]) -> str:
    out = [f"# notestack board: {board}", "", f"{len(notes)} notes, exported "
           f"{time.strftime('%Y-%m-%d %H:%M', time.localtime())}", ""]
    by_subject: Dict[str, List[Dict[str, Any]]] = {}
    order: List[str] = []
    for n in notes:
        if n["skey"] not in by_subject:
            by_subject[n["skey"]] = []
            order.append(n["skey"])
        by_subject[n["skey"]].append(n)
    for key in order:
        group = by_subject[key]
        out.append(f"## {group[0]['subject']}")
        out.append("")
        for n in group:
            meta = [f"#{n['id']}", n["kind"], f"by {n['author']}", _ts(n["created_at"])]
            if n.get("confidence"):
                meta.append(f"confidence {n['confidence']}")
            if n.get("reply_to"):
                meta.append(f"reply to #{n['reply_to']}")
            if n.get("status") and n["status"] != "open":
                meta.append(n["status"])
            out.append("- " + " · ".join(meta))
            for line in n["body"].splitlines():
                out.append("  " + line)
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def cmd_purge(args: argparse.Namespace) -> int:
    s = _store(args)
    board = Store.board_of(args.board)
    count = s.stats(board)["notes"]
    if not args.yes:
        print(f"would delete {count} notes (and cursors, claims, watches) from board '{board}'.")
        print(f"re-run with --yes to confirm: python -m notestack purge --board {board} --yes")
        return 2
    n = s.purge(board)
    print(f"purged {n} notes from board '{board}'")
    return 0


# ---------------------------------------------------------------- wiring
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="notestack", description="Human view of the notestack board.")
    p.add_argument("--db", help="database file (default: $NOTESTACK_DB or ~/.notestack/notestack.db)")
    sub = p.add_subparsers(dest="cmd", required=True)

    t = sub.add_parser("tail", help="show recent notes; -f to follow live")
    t.add_argument("--board", "-b", help="board (default: all boards)")
    t.add_argument("-f", "--follow", action="store_true", help="keep printing new notes")
    t.add_argument("-n", "--lines", type=int, default=20, help="recent notes to show first")
    t.add_argument("--interval", type=float, default=1.0, help="poll seconds with -f")
    t.set_defaults(fn=cmd_tail)

    b = sub.add_parser("board", help="overview of a board (or list boards)")
    b.add_argument("board", nargs="?", help="board name")
    b.set_defaults(fn=cmd_board)

    se = sub.add_parser("search", help="full-text search, shown as threads")
    se.add_argument("text")
    se.add_argument("--board", "-b", help="board (default: $NOTESTACK_BOARD or 'default')")
    se.add_argument("--limit", type=int, default=20)
    se.set_defaults(fn=cmd_search)

    ex = sub.add_parser("export", help="export a board")
    ex.add_argument("--board", "-b", required=True)
    ex.add_argument("--md", action="store_true", required=True, help="Markdown output")
    ex.add_argument("-o", "--output", help="write to file instead of stdout")
    ex.set_defaults(fn=cmd_export)

    pu = sub.add_parser("purge", help="delete every note on a board")
    pu.add_argument("--board", "-b", required=True)
    pu.add_argument("--yes", action="store_true", help="actually delete (irreversible)")
    pu.set_defaults(fn=cmd_purge)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except UserError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
