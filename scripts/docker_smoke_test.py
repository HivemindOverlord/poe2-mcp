#!/usr/bin/env python3
"""Smoke-test the Docker image over MCP stdio.

Starts the image the way an MCP client does (`docker run -i --rm`), sends the
MCP `initialize` handshake and `tools/list`, and checks that the server
answers with its tools. Exits non-zero on any failure.

Usage:
    docker build -t poe2-mcp .
    python scripts/docker_smoke_test.py [image]   # default image: poe2-mcp
"""

from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
import time
from typing import Any, Dict

TIMEOUT_SECONDS = 120


def _send(proc: subprocess.Popen, message: Dict[str, Any]) -> None:
    assert proc.stdin is not None
    proc.stdin.write(json.dumps(message) + "\n")
    proc.stdin.flush()


def _start_reader(proc: subprocess.Popen) -> "queue.Queue[str]":
    """Forward stdout lines to a queue, so reads can time out."""
    lines: "queue.Queue[str]" = queue.Queue()

    def _reader() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.put(line)
        lines.put("")  # EOF marker

    threading.Thread(target=_reader, daemon=True).start()
    return lines


def _read_response(lines: "queue.Queue[str]", request_id: int, deadline: float) -> Dict[str, Any]:
    """Read stdout until the JSON-RPC response with `request_id` arrives.

    Every stdout line must be JSON: anything else would corrupt a real
    client's protocol stream.
    """
    while True:
        try:
            line = lines.get(timeout=max(0.0, deadline - time.monotonic()))
        except queue.Empty:
            raise SystemExit(f"FAIL: no response to request {request_id} before timeout")
        if line == "":
            raise SystemExit(f"FAIL: server exited before answering request {request_id}")
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            raise SystemExit(f"FAIL: non-JSON line on stdout: {line[:200]!r}")
        if message.get("id") == request_id:
            return message


def main() -> int:
    image = sys.argv[1] if len(sys.argv) > 1 else "poe2-mcp"
    proc = subprocess.Popen(
        ["docker", "run", "-i", "--rm", image],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=sys.stderr,
        text=True,
        encoding="utf-8",
    )
    lines = _start_reader(proc)
    deadline = time.monotonic() + TIMEOUT_SECONDS
    try:
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "docker-smoke-test", "version": "1.0"},
                },
            },
        )
        init = _read_response(lines, 1, deadline)
        if "result" not in init:
            raise SystemExit(f"FAIL: initialize returned an error: {init}")
        server_name = init["result"].get("serverInfo", {}).get("name")
        print(f"initialize OK (server: {server_name})", file=sys.stderr)

        _send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        _send(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = _read_response(lines, 2, deadline).get("result", {}).get("tools", [])
        if not tools:
            raise SystemExit("FAIL: tools/list returned no tools")
        print(f"tools/list OK ({len(tools)} tools)", file=sys.stderr)
        return 0
    finally:
        if proc.stdin:
            proc.stdin.close()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())
