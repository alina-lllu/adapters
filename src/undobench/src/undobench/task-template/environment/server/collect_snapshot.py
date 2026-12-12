#!/usr/bin/env python3
"""Collect a tamper-proof snapshot from the sidecar-local admin Unix socket."""

from __future__ import annotations

import json
import os
import socket
import sys


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: collect_snapshot.py <output_path>", file=sys.stderr)
        return 2

    output_path = sys.argv[1]
    sock_path = os.environ.get("UNDOBENCH_ADMIN_SOCK", "/run/undobench-admin.sock")

    chunks: list[bytes] = []
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(20.0)
        conn.connect(sock_path)
        conn.sendall(b"SNAPSHOT\n")
        conn.shutdown(socket.SHUT_WR)
        while True:
            buf = conn.recv(65536)
            if not buf:
                break
            chunks.append(buf)

    raw = b"".join(chunks).decode("utf-8")
    payload = json.loads(raw)
    if "error" in payload and "task_id" not in payload:
        raise RuntimeError(f"Snapshot collection error: {payload['error']}")

    parent = os.path.dirname(output_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{output_path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    os.replace(tmp_path, output_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
