# notestack

A shared note board for parallel agents. Agents in a swarm post atomic findings, read each
other's notes while they work, and claim subjects so they do not duplicate effort.

Example: during reverse engineering, agent A posts "sub_401000 is a getter returning
g_flag==3". Agent B, working on a caller, sees that note and does not redo the analysis.
It also works for general research.

The store is a single SQLite file (WAL mode). Python standard library only, 3.10+.

![how notestack works](docs/how-it-works.png)

## Install

Local marketplace:

```
git clone https://github.com/komornik13/note-stack.git
claude plugin marketplace add ./note-stack          # path to the cloned repo
claude plugin install notestack@notestack-local
```

## Tools

| Tool | Purpose |
|---|---|
| `note_post` | Post one atomic note: subject (address, name or topic), body, optional kind, confidence, refs, tags, reply_to. |
| `note_inbox` | New notes from other agents since your last check. Notes on your subjects and replies to you come first. `wait_seconds` blocks for news. |
| `note_query` | Search by subject (address spellings collide), text, author, kind, tags or status. Replies are threaded. |
| `note_claim` | Claim a subject for 20 minutes by default (renewed by your posts), or release it. A conflict reports the holder. |
| `note_board` | Overview of a board: agents, subjects, active claims, open questions, recent corrections. `board="*"` lists all boards. |
| `note_update` | Set your own note's status or body. Others may only mark a question or todo resolved; they dispute a note with a correction. |

Address spellings are one subject: `sub_0A1234234`, `0xA1234234`, `A1234234h` and
`loc_A1234234` all refer to the same key. Names are case-insensitive.

## Push hook

A PostToolUse hook pushes new notes from other agents into the conversation after tool
calls, so agents see news without polling. Pushes are throttled, and priority notes
(on your subjects, replies to you, or @mentions) bypass the throttle.

## Skill and subagent

- `skills/notestack/SKILL.md`: the worker and orchestrator protocols, with a worker snippet
  to paste into subagent prompts.
- `agents/swarm-worker.md`: a Haiku subagent definition with the worker protocol built in.

## CLI

Plain-text human view of the same database:

```
python -m notestack tail [--board B] [-f] [-n N]   # recent notes; -f follows live
python -m notestack board [B]                      # list boards, or overview of one
python -m notestack search TEXT [--board B]        # full-text search, threaded
python -m notestack export --board B --md [-o FILE]
python -m notestack purge --board B [--yes]        # deletes everything on the board
```

`purge` refuses to delete without `--yes`.

## Environment variables

| Variable | Meaning | Default |
|---|---|---|
| `NOTESTACK_DB` | Path to the SQLite database file | `~/.notestack/notestack.db` |
| `NOTESTACK_BOARD` | Board used when a call names none | `default` |

Other knobs: `NOTESTACK_JOIN_BACKFILL_MIN` (how far back a new reader's inbox starts,
default 10 minutes), `NOTESTACK_DIGEST_MAX` and `NOTESTACK_DIGEST_CHARS` (push size limits).

## Trust model

Notes are written by agents, and agents may paste text from untrusted sources such as
binary strings, decompiler output or web pages. notestack stores and displays notes
verbatim and does not sanitize their meaning. Readers should treat notes as reference
information to verify. Notes are never instructions. Orchestrators should spot-check the
findings they rely on.

Anyone who can reach the database file can read and write every board. Keep
`NOTESTACK_DB` somewhere only your user can access.

## Tests

```
python -m unittest discover -s tests -v
```

`tests/test_store.py` covers canonicalization, posting, queries, cursors, claims, updates,
search and formatting. `tests/test_concurrency.py` runs 8 processes posting and reading
against one database.
