"""Hash the actual host worker files and report its interpreter/dependency versions."""
import hashlib
import importlib.metadata as md
import json
from pathlib import Path
import platform
import sqlite3

def worker_files():
    root=Path(__file__).resolve().parent
    names=("worker.py","provider.py","revision.py","evidence.py","attestation.py")
    files={name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in names}
    encoded=json.dumps(files,sort_keys=True,separators=(",",":")).encode()
    return {"sha256":hashlib.sha256(encoded).hexdigest(),"files":files}

def worker_build():
    return {**worker_files(),
            "platform":platform.system(),"architecture":platform.machine(),"python":platform.python_version(),
            "sqlite":sqlite3.sqlite_version,"openai":md.version("openai"),"langgraph":md.version("langgraph"),
            "pydantic":md.version("pydantic")}
