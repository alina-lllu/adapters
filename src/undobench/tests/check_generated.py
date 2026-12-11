"""Check a freshly generated full dataset against the tested task identities."""

import argparse
import hashlib
import json
from pathlib import Path
import tomllib

from harbor.models.task.task import Task
from harbor.publisher.packager import Packager

DATASET_MANIFEST = "00809b95bfea621e9fd0906f66562b4b17f42973e9a5d31ee009831cd7fff0a1"


def check(dataset: Path) -> None:
    digests = Path(__file__).resolve().parents[1] / "undobench_pairing/frozen_task_digests.json"
    expected = json.loads(digests.read_text())
    if len(expected) != 72:
        raise ValueError("Expected 72 condition tasks")
    manifest = (dataset / "dataset.toml").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != DATASET_MANIFEST:
        raise ValueError("Full dataset manifest differs from the tested release")
    refs = {item["name"]: item["digest"] for item in tomllib.loads(manifest.decode())["tasks"]}
    if {p.name for p in dataset.iterdir() if p.is_dir()} != set(expected):
        raise ValueError("Generated task folders differ from the tested release")
    for folder, identity in expected.items():
        path = dataset / folder
        task = Task(path)
        digest = "sha256:" + Packager.compute_content_hash(path)[0]
        if (task.name, digest, task.checksum) != (
            "undobench-autoadapter/" + folder, identity["content_digest"],
            identity["legacy_task_checksum"],
        ) or refs.get(task.name) != digest:
            raise ValueError(f"Generated identity differs for {folder}")
    print(f"Validated {len(expected)} Harbor task digests and legacy checksums, plus dataset.toml")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    check(parser.parse_args().dataset)
