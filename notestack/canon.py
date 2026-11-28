"""Subject canonicalization and reference extraction.

Address-like subjects (IDA auto-names, 0x literals, MASM-style ``...h``) collapse
to one canonical key ``0x<lowercase hex, no leading zeros>`` so that
``sub_0A1234234``, ``0xA1234234``, ``A1234234h`` and ``loc_A1234234`` all hit the
same subject.  Everything else is trimmed, whitespace-collapsed and case-folded.
"""
from __future__ import annotations

import re
from typing import Iterable, List, NamedTuple, Optional, Set

# IDA dummy-name prefixes whose suffix is an address.  Deliberately excluded:
# nullsub_N (a counter), j_sub_X (a thunk: a different function), aFooBar (strings),
# seg000 (segment names).
ADDR_PREFIXES = (
    "sub", "loc", "locret", "unk", "off", "dword", "qword", "byte", "word",
    "xmmword", "ymmword", "zmmword", "oword", "tbyte", "flt", "dbl", "stru",
    "asc", "funcs", "jpt", "def", "algn", "nlist",
)
_PFX = "|".join(sorted(ADDR_PREFIXES, key=len, reverse=True))

_RE_PFX = re.compile(rf"^(?:{_PFX})_([0-9a-f]+)$", re.I)
_RE_0X = re.compile(r"^0x([0-9a-f]+)$", re.I)
_RE_H = re.compile(r"^((?=[0-9a-f]*[0-9])[0-9a-f]{4,})h$", re.I)        # A1234234h
_RE_BARE = re.compile(r"^((?=[0-9a-f]*[0-9])[0-9a-f]{6,})$", re.I)       # 140001000
_RE_OFF = re.compile(r"^(.+?)\s*\+\s*(0x[0-9a-f]+|[0-9a-f]+h?)$", re.I)  # sub_X+0x10
_RE_MOD = re.compile(
    r"^([a-z0-9_.\-]+\.(?:dll|exe|sys|so|dylib|elf|bin|node|pyd|drv|ocx))\s*([!+:])\s*(.+)$",
    re.I,
)

# Body extraction (stricter than subject parsing to avoid small constants).
_RE_BODY_PFX = re.compile(rf"\b(?:{_PFX})_[0-9a-f]{{4,}}\b", re.I)
_RE_BODY_0X = re.compile(r"\b0x[0-9a-f]{5,}\b", re.I)
_RE_BODY_H = re.compile(r"\b(?=[0-9a-f]*[0-9])[0-9a-f]{4,}h\b", re.I)  # A1234234h too
_RE_BODY_TICK = re.compile(r"`([^`\n]{2,80})`")
_RE_IDENT = re.compile(r"^[A-Za-z_~][\w:~<>.$@\-]*(?:\(\))?$")
_WS = re.compile(r"\s+")


class Canon(NamedTuple):
    key: str            # canonical subject key
    is_addr: bool
    base: Optional[str]  # for "sub_X+off": canonical key of sub_X (added as ref)


def _hexkey(h: str) -> str:
    return "0x%x" % int(h, 16)


def _parse_addr(s: str) -> Optional[int]:
    for rx in (_RE_PFX, _RE_0X, _RE_H, _RE_BARE):
        m = rx.match(s)
        if m:
            return int(m.group(1), 16)
    return None


def _parse_off(s: str) -> Optional[int]:
    t = s.strip()
    if t.lower().startswith("0x"):
        try:
            return int(t[2:], 16)
        except ValueError:
            return None
    if t.lower().endswith("h"):
        t = t[:-1]
    try:
        return int(t, 16)
    except ValueError:
        return None


def _addr_canon(s: str) -> Optional[Canon]:
    a = _parse_addr(s)
    if a is not None:
        return Canon("0x%x" % a, True, None)
    m = _RE_OFF.match(s)
    if m:
        base = _parse_addr(m.group(1).strip())
        off = _parse_off(m.group(2))
        if base is not None and off is not None:
            bkey = "0x%x" % base
            return Canon("0x%x" % (base + off), True, bkey if off else None)
    return None


def norm_name(s: str) -> str:
    s = s.strip().strip("`'\"").strip()
    if s.endswith("()"):
        s = s[:-2].rstrip()
    return _WS.sub(" ", s).casefold()


def canonicalize(subject: str) -> Canon:
    """Return the canonical key for a subject string."""
    if subject is None:
        raise ValueError("subject is required")
    raw = str(subject).strip().strip("`'\"").strip()
    if raw.endswith("()"):
        raw = raw[:-2].rstrip()
    if not raw:
        raise ValueError("subject is empty")
    c = _addr_canon(raw)
    if c:
        return c
    m = _RE_MOD.match(raw)
    if m:
        mod, sep, rest = m.group(1).casefold(), m.group(2), m.group(3).strip()
        inner = _addr_canon(rest)
        if inner:
            sep = "+" if sep == "+" else "!"
            base = f"{mod}{sep}{inner.base}" if inner.base else None
            return Canon(f"{mod}{sep}{inner.key}", True, base)
    return Canon(norm_name(raw), False, None)


def subject_key(subject: str) -> str:
    return canonicalize(subject).key


def extract_refs(text: str) -> Set[str]:
    """Canonical keys of address-like tokens and `backticked` identifiers in text."""
    out: Set[str] = set()
    if not text:
        return out
    for rx in (_RE_BODY_PFX, _RE_BODY_0X, _RE_BODY_H):
        for m in rx.finditer(text):
            c = _addr_canon(m.group(0))
            if c:
                out.add(c.key)
    for m in _RE_BODY_TICK.finditer(text):
        span = m.group(1).strip()
        c = _addr_canon(span)
        if c:
            out.add(c.key)
        elif _RE_IDENT.match(span):
            k = norm_name(span)
            if len(k) >= 3:
                out.add(k)
    return out


def canon_list(items: Iterable[str]) -> List[str]:
    """Canonicalize a list of subjects, dropping empties, keeping order, deduped."""
    seen: Set[str] = set()
    out: List[str] = []
    for it in items or ():
        try:
            k = canonicalize(it).key
        except ValueError:
            continue
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def norm_board(board: Optional[str], default: str = "default") -> str:
    b = _WS.sub("-", (board or "").strip()).casefold()
    return (b or default)[:64]


def norm_author(author: Optional[str]) -> str:
    return _WS.sub(" ", (author or "").strip()).casefold()


def norm_tags(tags: Iterable[str]) -> List[str]:
    out: List[str] = []
    for t in tags or ():
        t = _WS.sub("-", str(t).strip().lstrip("#").strip()).casefold()[:32]
        if t and t not in out:
            out.append(t)
    return out[:10]
