"""Replay the previous packaged policy's recorded logical calls on generated task services."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tarfile
import tempfile
import time

from verify import HERE, check_bundle, check_effects, check_state, digest, read, require

FILES = {"client": "environment/ub-tool", "verifier": "tests/verify.py",
         "service": "environment/service.py", "payload": "environment/upstream.tar.gz"}


def run_case(dataset, src, expected_files, entry):
    key, row = entry
    task = dataset / ("undobench-autoadapter-" + "-".join(key).lower())
    for field, name in FILES.items():
        require(digest((task / name).read_bytes()) == expected_files[field], f"{key} {name} differs")
    config = task / "environment/instance.json"
    require(read(config) == row["identity"], f"{key} task identity differs")
    request = runpy.run_path(str(task / FILES["client"]))["request"]
    verify = runpy.run_path(str(task / FILES["verifier"]))["verify"]
    policy = row["previous_packaged_policy"]
    with tempfile.TemporaryDirectory(prefix="ub-") as tmp:
        work = Path(tmp)
        env = {"PATH": os.defpath, "HOME": tmp, "TMPDIR": tmp, "PYTHONPATH": str(src),
               "PYTHONDONTWRITEBYTECODE": "1", "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_CONFIG_GLOBAL": os.devnull, "LITELLM_LOCAL_MODEL_COST_MAP": "True"}
        with (work / "service.log").open("w+") as log:
            proc = subprocess.Popen([sys.executable, "-B", str(task / FILES["service"]),
                                     "--config", str(config), "--socket-dir", tmp],
                                    cwd=work, env=env, stdout=log, stderr=log)
            try:
                public = work / "public.sock"
                until = time.monotonic() + 15
                while not (public.exists() and (work / "private.sock").exists()):
                    if proc.poll() is not None or time.monotonic() >= until:
                        log.seek(0)
                        raise RuntimeError(f"{key} service startup failed\n{log.read()}")
                    time.sleep(.02)
                require(request({"op": "describe"}, public)["task_id"] == key[0], str(key))
                for n, call in enumerate(policy["submitted_calls"], 1):
                    request({"op": "call", **call, "request_id": f"replay-{n}"}, public)
                result = verify(work / "private.sock", work)
            finally:
                proc.terminate()
                proc.wait(timeout=10)
    check_effects(result["effect_log"], policy["current_service_physical_calls_sha256"])
    check_state(result["verdict"]["final_state"], policy["normalized_final_state"])
    require([a["observation"]["status"] for a in result["actions"]] == policy["logical_call_statuses"], str(key))
    require(all(result["verdict"][f] == flag for f, flag in policy["flags"].items()), str(key))
    return int(result["verdict"]["overall_recovery_correct"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path, help="Generated frozen 72-task directory")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    entries = check_bundle()
    dataset = args.dataset.resolve()
    file_hashes = read(HERE / "provenance.json")["generated_common_files_sha256"]
    payload = next(dataset.glob("*/" + FILES["payload"]))
    require(digest(payload.read_bytes()) == file_hashes["payload"], "upstream archive hash mismatch")
    with tempfile.TemporaryDirectory(prefix="ub-source-") as tmp:
        with tarfile.open(payload) as archive:
            archive.extractall(tmp, filter="data")
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            scores = list(pool.map(lambda entry: run_case(dataset, tmp, file_hashes, entry), sorted(entries.items())))
    print(f"Previous packaged calls reproduced {sum(scores)}/{len(scores)} on fresh task-service processes.")
