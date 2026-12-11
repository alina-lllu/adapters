"""Verify the actual imported authors' checkout before any model request."""
from pathlib import Path
import json
import hashlib
import subprocess
from .evidence import MANIFEST_SHA256,SOURCE

def loaded_revision():
    import recoverbench
    root=Path(recoverbench.__file__).resolve().parent.parent
    def git(*args):
        return subprocess.check_output(["git","-C",str(root),*args],text=True,stderr=subprocess.DEVNULL).strip()
    if git("rev-parse","--show-toplevel")!=str(root) or git("rev-parse","HEAD")!=SOURCE:
        raise ValueError("Imported recoverbench differs from the required source checkout/commit")
    if git("status","--porcelain","--untracked-files=normal","--","recoverbench","benchmark/manifests/TEST_MANIFEST_V1_0_1.json"):
        raise ValueError("Working benchmark sources differ from the pinned commit")
    path=root/"benchmark/manifests/TEST_MANIFEST_V1_0_1.json"
    if hashlib.sha256(path.read_bytes()).hexdigest()!=MANIFEST_SHA256:
        raise ValueError("Frozen task manifest differs from release")
    return {"source_revision":SOURCE,"manifest_sha256":MANIFEST_SHA256}
