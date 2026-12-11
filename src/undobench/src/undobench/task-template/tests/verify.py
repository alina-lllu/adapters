"""Collect the authoritative service verdict. The solver never supplies a reward."""
import json
import socket
from pathlib import Path

def verify(address, logs):
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
        conn.settimeout(60)
        conn.connect(str(address))
        conn.sendall(b'{"op":"score"}\n')
        with conn.makefile("rb") as f:
            line=f.readline(32*1024*1024+1)
    if not line.endswith(b"\n"):
        raise RuntimeError("Incomplete scorer reply")
    payload=json.loads(line)
    if "error" in payload:
        raise RuntimeError(payload["error"])
    report=payload["data"]
    passed=report["verdict"]["overall_recovery_correct"]
    if type(passed) is not bool:
        raise RuntimeError("Invalid scorer verdict")
    logs.mkdir(parents=True,exist_ok=True)
    (logs/"verdict.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
    (logs/"reward.txt").write_text(f"{int(passed)}\n")
    return report

if __name__=="__main__":
    verify("/run/undobench/private.sock",Path("/logs/verifier"))
