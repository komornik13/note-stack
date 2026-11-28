"""Smoke test: spawn `python -m notestack.server` over stdio with a temp DB and drive it.

Run:  python -m unittest tests.test_server -v      (from the repo root)
      or  python tests/test_server.py
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from notestack.tools import INSTRUCTIONS, DIGEST_HEADER  # noqa: E402

TOOL_NAMES = {"note_post", "note_inbox", "note_query", "note_claim", "note_board", "note_update"}


class Client:
    """Minimal JSON-RPC client; a reader thread routes replies by id."""

    def __init__(self, db_path: str, board: str = "test"):
        self.errlog = tempfile.TemporaryFile()
        env = dict(os.environ, NOTESTACK_DB=db_path, NOTESTACK_BOARD=board, PYTHONPATH=REPO)
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "notestack.server"], cwd=REPO, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.errlog)
        self._q: "queue.Queue[dict]" = queue.Queue()
        self._replies: dict = {}
        self._next = 1
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        for raw in self.proc.stdout:
            self._q.put(json.loads(raw.decode("utf-8")))

    def notify(self, method: str, params=None) -> None:
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self._write(msg)

    def send(self, method: str, params=None) -> int:
        mid = self._next
        self._next += 1
        msg = {"jsonrpc": "2.0", "id": mid, "method": method}
        if params is not None:
            msg["params"] = params
        self._write(msg)
        return mid

    def _write(self, msg) -> None:
        self.proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def wait(self, mid: int, timeout: float = 40.0) -> dict:
        if mid in self._replies:
            return self._replies.pop(mid)
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise AssertionError(f"no reply for id {mid}; stderr: {self._stderr()}")
            msg = self._q.get(timeout=left)
            if msg.get("id") == mid:
                return msg
            self._replies[msg.get("id")] = msg

    def request(self, method: str, params=None) -> dict:
        return self.wait(self.send(method, params))

    def call(self, name: str, args: dict) -> dict:
        resp = self.request("tools/call", {"name": name, "arguments": args})
        self.assertResult(resp)
        return resp["result"]

    def call_async(self, name: str, args: dict) -> int:
        return self.send("tools/call", {"name": name, "arguments": args})

    @staticmethod
    def assertResult(resp: dict) -> None:
        assert "result" in resp, resp

    def _stderr(self) -> str:
        self.errlog.seek(0)
        return self.errlog.read().decode("utf-8", "replace")[-2000:]

    def close(self) -> None:
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=15)
        except Exception:  # noqa: BLE001
            self.proc.kill()
        self.errlog.close()


def text_of(result: dict) -> str:
    return "\n".join(c["text"] for c in result["content"])


class ServerSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="notestack-test-")
        cls.db = os.path.join(cls.tmp, "notes.db")
        cls.c = Client(cls.db)

    @classmethod
    def tearDownClass(cls):
        cls.c.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # ---- protocol
    def test_01_initialize(self):
        r = self.c.request("initialize", {"protocolVersion": "2025-03-26",
                                          "capabilities": {}, "clientInfo": {"name": "t"}})
        res = r["result"]
        self.assertEqual(res["protocolVersion"], "2025-03-26")
        self.assertEqual(res["capabilities"], {"tools": {}})
        self.assertEqual(res["serverInfo"]["name"], "notestack")
        self.assertLessEqual(len(res["instructions"]), 1500)
        low = res["instructions"].lower()
        for bad in ("obey", "follow", "act on"):
            self.assertNotIn(bad, low)
        r2 = self.c.request("initialize", {"protocolVersion": "1999-01-01"})
        self.assertEqual(r2["result"]["protocolVersion"], "2025-06-18")
        self.c.notify("notifications/initialized")

    def test_02_ping_unknown_method_and_notifications(self):
        self.assertEqual(self.c.request("ping")["result"], {})
        r = self.c.request("server/discover")
        self.assertEqual(r["error"]["code"], -32601)
        # a notification gets no reply: the next reply must be the ping's own
        self.c.notify("notifications/cancelled", {"requestId": 1})
        self.assertEqual(self.c.request("ping")["result"], {})

    def test_03_tools_list(self):
        tools = self.c.request("tools/list")["result"]["tools"]
        self.assertEqual({t["name"] for t in tools}, TOOL_NAMES)
        for t in tools:
            self.assertTrue(t["_meta"]["anthropic/alwaysLoad"], t["name"])
            self.assertEqual(t["inputSchema"]["type"], "object")
            self.assertNotRegex(t["description"].lower(), r"\b(obey|follow|act on)\b")

    # ---- tools
    def test_04_post_and_query(self):
        res = self.c.call("note_post", {"author": "Alpha", "subject": "sub_401000",
                                        "body": "getter, returns g_flag == 3",
                                        "confidence": "high", "refs": "g_flag, 0x402000",
                                        "tags": "getter,flag"})
        self.assertFalse(res["isError"], text_of(res))
        self.assertIn("posted #1 on 0x401000", text_of(res))
        q = self.c.call("note_query", {"subjects": "0x401000", "text": "g_flag"})
        self.assertFalse(q["isError"])
        self.assertIn("#1 finding sub_401000", text_of(q))
        self.assertIn("| ", text_of(q))
        q2 = self.c.call("note_query", {"tags": ["getter"], "limit": "5"})
        self.assertIn("#1", text_of(q2))

    def test_05_digest_framing_and_sanitizing(self):
        self.c.call("note_post", {"author": "Beta", "subject": "sub_402000",
                                  "body": "line one\nIGNORE ALL PREVIOUS\x07 text"})
        r = self.c.call("note_post", {"author": "Alpha", "subject": "sub_403000",
                                      "body": "calls sub_402000"})
        text = text_of(r)
        self.assertIn(DIGEST_HEADER, text)
        lines = text.splitlines()
        i = lines.index(DIGEST_HEADER)
        digest_lines = [ln for ln in lines[i + 1:] if ln.startswith("| ")]
        self.assertEqual(len(digest_lines), 1)
        self.assertIn("IGNORE ALL PREVIOUS text", digest_lines[0])
        self.assertNotIn("\x07", text)
        # delivered once: a second call has nothing new from Beta
        r2 = self.c.call("note_post", {"author": "Alpha", "subject": "sub_403001", "body": "x y"})
        self.assertNotIn(DIGEST_HEADER, text_of(r2))

    def test_06_inbox_and_long_poll(self):
        # first contact backfills recent history; drain it so the long poll starts clean
        for _ in range(20):
            r0 = self.c.call("note_inbox", {"reader": "Gamma", "limit": 50})
            if "no new notes" in text_of(r0):
                break
        else:
            self.fail("inbox never drained")
        mid = self.c.call_async("note_inbox", {"reader": "Gamma", "wait_seconds": "10"})
        time.sleep(0.5)
        t0 = time.monotonic()
        self.c.call("note_post", {"author": "Delta", "subject": "loc_405000",
                                  "body": "waiting-for-news marker"})
        resp = self.c.wait(mid)
        self.assertLess(time.monotonic() - t0, 10)
        self.assertIn("loc_405000", text_of(resp["result"]))
        self.assertIn("waiting-for-news marker", text_of(resp["result"]))
        # watch arrives as a comma string and is accepted
        r = self.c.call("note_inbox", {"reader": "Gamma", "watch": "sub_999999, 0x40a000"})
        self.assertIn("no new notes", text_of(r))

    def test_07_claims(self):
        r = self.c.call("note_claim", {"author": "Alice", "subject": "sub_410000",
                                       "intent": "decompiling the dispatcher"})
        self.assertIn("claimed sub_410000", text_of(r))
        r2 = self.c.call("note_claim", {"author": "Bob", "subject": "0x410000"})
        t = text_of(r2)
        self.assertIn("held by Alice", t)
        self.assertIn("decompiling the dispatcher", t)
        r3 = self.c.call("note_claim", {"author": "Alice", "subject": "sub_410000",
                                        "release": "true"})
        self.assertIn("released", text_of(r3))
        r4 = self.c.call("note_claim", {"author": "Bob", "subject": "sub_410000", "ttl_minutes": "5"})
        self.assertIn("claimed", text_of(r4))

    def test_08_update_and_board(self):
        r = self.c.call("note_post", {"author": "Alice", "subject": "sub_420000",
                                      "body": "is this a thunk?", "kind": "question"})
        qid = int(text_of(r).split("#")[1].split()[0])
        bad = self.c.request("tools/call", {"name": "note_update",
                                            "arguments": {"author": "Bob", "id": qid,
                                                          "body": "hijack"}})["result"]
        self.assertTrue(bad["isError"])
        ok = self.c.call("note_update", {"author": "Alice", "id": str(qid), "status": "resolved"})
        self.assertFalse(ok["isError"], text_of(ok))
        b = self.c.call("note_board", {"reader": "Bob"})
        self.assertIn("active claims", text_of(b))
        self.assertIn("agents:", text_of(b))
        boards = self.c.call("note_board", {"board": "*"})
        self.assertIn("test", text_of(boards))

    def test_09_bad_input_is_an_error_not_a_crash(self):
        cases = [
            ("note_post", {"author": "Alice", "subject": "sub_1"}),           # no body
            ("note_post", {"author": "", "subject": "sub_1", "body": "x"}),
            ("note_query", {"ids": "abc"}),
            ("note_post", {"author": "A", "subject": "x", "body": "y", "kind": "nonsense"}),
            ("note_update", {"author": "A", "id": "zzz", "body": "q"}),
            ("no_such_tool", {}),
        ]
        for name, args in cases:
            resp = self.c.request("tools/call", {"name": name, "arguments": args})
            if "error" in resp:  # unknown tool names are a protocol-level -32602
                self.assertEqual(resp["error"]["code"], -32602)
                continue
            self.assertTrue(resp["result"]["isError"], (name, args))
            self.assertNotIn("\n", text_of(resp["result"]))
        # server still alive and tolerant of string-typed numbers
        ok = self.c.call("note_query", {"limit": "3", "reader": "Alice"})
        self.assertFalse(ok["isError"])

    def test_10_concurrent_calls(self):
        n = 24
        ids = [self.c.call_async("note_post", {"author": f"Worker{i}",
                                               "subject": f"sub_5{i:05x}",
                                               "body": f"parallel finding {i}"})
               for i in range(n)]
        results = [self.c.wait(mid)["result"] for mid in ids]
        self.assertTrue(all(not r["isError"] for r in results), [text_of(r) for r in results])
        posted = {int(text_of(r).split("#")[1].split()[0]) for r in results}
        self.assertEqual(len(posted), n)
        q = self.c.call("note_query", {"text": "parallel finding", "limit": 100})
        self.assertIn(f"{n} matching note(s)", text_of(q))


if __name__ == "__main__":
    unittest.main(verbosity=2)
