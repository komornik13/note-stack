"""notestack MCP server over stdio: newline-delimited JSON-RPC 2.0, no SDK.

Requests are answered on a thread pool so many agents can share one process; each
pool thread gets its own sqlite connection from the Store.  Only protocol messages go
to stdout; everything else (logs, tracebacks) goes to stderr.
"""
from __future__ import annotations

import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Optional

from . import __version__
from .store import Store, default_db_path
from .tools import INSTRUCTIONS, SERVER_NAME, TOOLS, TOOL_NAMES, call_tool

PROTOCOL_DEFAULT = "2025-06-18"
PROTOCOL_SUPPORTED = ("2025-06-18", "2025-03-26", "2024-11-05")
POOL_SIZE = 16

ERR_PARSE = -32700
ERR_INVALID_REQUEST = -32600
ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602


class Server:
    def __init__(self, store: Store, out, pool_size: int = POOL_SIZE):
        self.store = store
        self._out = out
        self._out_lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=pool_size, thread_name_prefix="notestack")

    # ------------------------------------------------------------ transport
    def _send(self, obj: Dict[str, Any]) -> None:
        data = json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n"
        with self._out_lock:
            self._out.write(data)
            self._out.flush()

    def _ok(self, mid: Any, result: Any) -> None:
        self._send({"jsonrpc": "2.0", "id": mid, "result": result})

    def _error(self, mid: Any, code: int, message: str) -> None:
        self._send({"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}})

    def serve(self, inp) -> None:
        """Read requests until EOF, then wait for in-flight tool calls to finish."""
        for raw in inp:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                self._error(None, ERR_PARSE, "parse error")
                continue
            if isinstance(msg, list):
                self._error(None, ERR_INVALID_REQUEST, "batch requests are not supported")
                continue
            self._on_message(msg)
        self._pool.shutdown(wait=True)

    # ------------------------------------------------------------ dispatch
    def _on_message(self, msg: Any) -> None:
        if not isinstance(msg, dict):
            self._error(None, ERR_INVALID_REQUEST, "invalid request")
            return
        if "method" not in msg:
            return  # a response from the client, or junk: nothing to do
        if "id" not in msg:
            return  # notification (notifications/initialized, cancelled, ...): ignored
        mid = msg["id"]
        method = msg["method"]
        if not isinstance(method, str):
            self._error(mid, ERR_INVALID_REQUEST, "method must be a string")
            return
        params = msg.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            self._error(mid, ERR_INVALID_PARAMS, "params must be an object")
            return

        if method == "initialize":
            pv = params.get("protocolVersion")
            proto = pv if pv in PROTOCOL_SUPPORTED else PROTOCOL_DEFAULT
            self._ok(mid, {
                "protocolVersion": proto,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": __version__},
                "instructions": INSTRUCTIONS,
            })
        elif method == "ping":
            self._ok(mid, {})
        elif method == "tools/list":
            self._ok(mid, {"tools": TOOLS})
        elif method == "tools/call":
            self._submit_call(mid, params)
        else:
            self._error(mid, ERR_METHOD_NOT_FOUND, f"method not found: {method}")

    def _submit_call(self, mid: Any, params: Dict[str, Any]) -> None:
        name = params.get("name")
        if not isinstance(name, str) or not name:
            self._error(mid, ERR_INVALID_PARAMS, "tools/call requires a tool name")
            return
        if name not in TOOL_NAMES:
            self._error(mid, ERR_INVALID_PARAMS, f"unknown tool: {name}")
            return
        arguments = params.get("arguments")
        fut = self._pool.submit(call_tool, self.store, name, arguments)
        fut.add_done_callback(lambda f: self._finish_call(mid, f))

    def _finish_call(self, mid: Any, fut) -> None:
        try:
            result = fut.result()
        except Exception as e:  # noqa: BLE001 - call_tool should not raise; be safe anyway
            print(f"notestack: tool call failed: {e!r}", file=sys.stderr)
            result = {"content": [{"type": "text", "text": "internal error"}], "isError": True}
        try:
            self._ok(mid, result)
        except (OSError, ValueError) as e:
            print(f"notestack: could not send reply: {e!r}", file=sys.stderr)


def main() -> int:
    # Keep the protocol channel to ourselves: any stray print() goes to stderr.
    out = sys.stdout.buffer
    sys.stdout = sys.stderr
    store = Store(default_db_path())
    Server(store, out).serve(sys.stdin.buffer)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
