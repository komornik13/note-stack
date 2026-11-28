"""Compact plain-text rendering (token-cheap for small models)."""
from __future__ import annotations

import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

PIN = "\U0001F4CC"  # pushpin marker for piggyback digests


def ago(ts: Optional[float], now: Optional[float] = None) -> str:
    if not ts:
        return "-"
    d = max(0.0, (now or time.time()) - ts)
    if d < 60:
        return f"{int(d)}s"
    if d < 3600:
        return f"{int(d // 60)}m"
    if d < 86400:
        return f"{int(d // 3600)}h"
    return f"{int(d // 86400)}d"


def left(ts: float, now: Optional[float] = None) -> str:
    d = max(0.0, ts - (now or time.time()))
    return f"{int(d // 60)}m" if d >= 60 else f"{int(d)}s"


def clip(s: str, n: int) -> str:
    s = s.strip()
    return s if len(s) <= n else s[: max(0, n - 1)].rstrip() + "…"


def one_line(s: str, n: int) -> str:
    return clip(" ".join(s.split()), n)


def head(n: Dict[str, Any], now: Optional[float] = None) -> str:
    """#42 finding sub_A1234234 by B2 (high, 3m) re#40 [superseded] tags:x,y"""
    meta = [m for m in (n.get("confidence"), ago(n.get("created_at"), now)) if m]
    s = f"#{n['id']} {n['kind']} {n['subject']} by {n['author']} ({', '.join(meta)})"
    if n.get("reply_to"):
        s += f" re#{n['reply_to']}"
    if n.get("status") and n["status"] != "open":
        s += f" [{n['status']}]"
    if n.get("updated_at") and n.get("status") == "open":
        s += " [edited]"
    if n.get("tags"):
        s += " tags:" + ",".join(n["tags"])
    return s


def note_block(n: Dict[str, Any], now: Optional[float] = None, body_max: int = 600,
               indent: str = "", show_refs: bool = False) -> str:
    lines = [indent + head(n, now)]
    body = clip(n["body"], body_max)
    for ln in body.splitlines():
        lines.append(indent + "  " + ln)
    if show_refs and n.get("refs"):
        lines.append(indent + "  refs: " + ", ".join(n["refs"][:12]))
    return "\n".join(lines)


def note_line(n: Dict[str, Any], body_max: int = 150, now: Optional[float] = None) -> str:
    s = f"#{n['id']} {n['kind']} {n['subject']} by {n['author']}"
    if n.get("confidence"):
        s += f" ({n['confidence']})"
    if n.get("reply_to"):
        s += f" re#{n['reply_to']}"
    return s + ": " + one_line(n["body"], body_max)


def digest(items: List[Tuple[Dict[str, Any], str]], remaining: int, title: str,
           body_max: int = 150) -> str:
    if not items and not remaining:
        return ""
    lines = [title]
    for n, reason in items:
        lines.append(("* " if reason else "- ") + note_line(n, body_max))
    if remaining:
        lines.append(f"+{remaining} more unread (note_inbox)")
    return "\n".join(lines)


def threads(notes: Iterable[Dict[str, Any]], order: Optional[List[int]] = None,
            now: Optional[float] = None, body_max: int = 1500, max_depth: int = 4) -> str:
    """Render notes as threads: roots in `order` (or id order), replies indented."""
    by_id = {n["id"]: n for n in notes}
    kids: Dict[int, List[Dict[str, Any]]] = {}
    roots: List[Dict[str, Any]] = []
    for n in sorted(by_id.values(), key=lambda x: x["id"]):
        p = n.get("reply_to")
        if p and p in by_id:
            kids.setdefault(p, []).append(n)
        else:
            roots.append(n)
    if order:
        rank = {}
        for pos, i in enumerate(order):
            # rank a root by the best-ranked note in its thread
            r = i
            seen = set()
            while by_id.get(r, {}).get("reply_to") in by_id and r not in seen:
                seen.add(r)
                r = by_id[r]["reply_to"]
            rank.setdefault(r, pos)
        roots.sort(key=lambda n: (rank.get(n["id"], 1 << 30), n["id"]))
    out: List[str] = []

    def walk(n: Dict[str, Any], depth: int) -> None:
        ind = "  " * depth + ("↳ " if depth else "")
        flags = ""
        corr = [k for k in kids.get(n["id"], []) if k["kind"] == "correction"]
        if corr and n.get("status") == "open":
            flags = f"  ⚠ disputed by " + ",".join(f"#{k['id']}" for k in corr)
        block = note_block(n, now, body_max=body_max, indent=ind, show_refs=depth == 0)
        if n.get("_context"):
            block = block.replace(head(n, now), head(n, now) + " (context)", 1)
        out.append(block + flags)
        if depth < max_depth:
            for k in kids.get(n["id"], []):
                walk(k, depth + 1)

    for r in roots:
        walk(r, 0)
    return "\n".join(out)


def claim_line(cl: Dict[str, Any], now: Optional[float] = None) -> str:
    s = f"{cl['subject']} → {cl['author']}"
    if cl.get("intent"):
        s += f" \"{one_line(cl['intent'], 60)}\""
    return s + f" ({left(cl['expires_at'], now)} left)"
