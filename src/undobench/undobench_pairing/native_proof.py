"""Verify independently recorded original-side provenance without importing its driver."""
import hashlib
from pathlib import Path
import re
from .evidence import read,SOURCE,MANIFEST_SHA256

DRIVER="e856ca6d57a34fa624b3fbca51b02199f95f4061e9faadfb6882f8effa6cddcb"
LAUNCHER="83c1427115434b33728e55127fee3829e16107257c9200c07a5bc1ca0bb0a62c"
DISPATCH_GUARD="590c1525d420edffd317500f6aa8b74112a0c2eeba4bd960dd3443c985a7f7c5"
HARBOR_RELEASE={
    "provider.py": "42719e77832b6c94cc2ddff0ddbaf66a882bbb1137ffd9ffa91c8f6ba59aea46",
    "revision.py": "77beb9e08095bcc9449d2cf76de2229b56b50a13fa63359ee03d9fc3004f263e",
    "evidence.py": "c2bc0059a0cd9d0912f0f5213de1a1f72bf81c88b6f6b3d062005342a9a4e9f8",
    "attestation.py": "796a55411ed26d7aa9877358d6b09760f5248576f1aea49bf1212a886ff4cfcc",
    "worker.py": "95b4b9f6ccada4ba321f5a0969b63ec2d138a8e6e7b4c41fd10748b8ee999b44",
    "harbor_agent.py": "5d9aa707c815c171fbf34a8afb3c7b6120099c43d16703c26850253d1f5d2915"
}

def verify_harbor_budget(jobs,rows,mode):
    if mode!="model":return
    def check(config,agent):
        # Harbor 0.28.0 Trial._compute_agent_timeout_sec / _resolve_timeout_sec.
        base=agent.get("override_timeout_sec") or 1800
        maximum=agent.get("max_timeout_sec") or float("inf")
        factor=config.get("agent_timeout_multiplier")
        if factor is None:factor=config.get("timeout_multiplier",1.0)
        if min(base,maximum)*factor!=1800:
            raise ValueError("Harbor resolved agent timeout differs from the 1800-second native model budget")
    for path in jobs:
        cfg=read(path/"config.json");check(cfg,cfg["agents"][0])
    for _,_,trial,_ in rows.values():
        cfg=trial["config"];check(cfg,cfg["agent"])

def verify_original_proof(folder,rows,mode):
    if mode=="model":
        home=Path(__file__).resolve().parent
        for filename,expected in HARBOR_RELEASE.items():
            if hashlib.sha256((home/filename).read_bytes()).hexdigest()!=expected:
                raise ValueError("Analysis copy of Harbor worker/controller differs from the frozen release: "+filename)
    populated=["original_provenance" in r for r in rows.values()]
    if not populated or (any(populated) and not all(populated)):raise ValueError("Mixed original driver identities")
    if not any(populated):
        if mode=="model":raise ValueError("Formal model parity rejects the shared-helper engineering original")
        return {"classification":"shared-helper engineering fixture","formal_original":False}
    original=Path(__file__).resolve().parent.parent/"original_parity"
    for filename,expected in (("launch.py",LAUNCHER),("condition.py",DRIVER)):
        if hashlib.sha256((original/filename).read_bytes()).hexdigest()!=expected:
            raise ValueError(f"Original release file differs from its pinned hash: {filename}")
    if mode=="model" and hashlib.sha256((original/"model_launch.py").read_bytes()).hexdigest()!=DISPATCH_GUARD:
        raise ValueError("Formal original-side dispatch guard differs from pinned release")
    ids=set()
    for k,r in rows.items():
        p=r["original_provenance"]; inp=r["original_inputs"]
        cid=p["container_id"]
        if not re.fullmatch(r"[0-9a-f]{64}",cid) or cid in ids:raise ValueError("Invalid/reused original container ID")
        ids.add(cid)
        dirs=["/native/condition.py","/original"] if mode=="model" else ["/fixture/replies.json","/native/condition.py","/original"]
        network="bridge" if mode=="model" else "none"
        required={"schema":1,"driver_sha256":DRIVER,"launcher_sha256":LAUNCHER,"source_revision":SOURCE,
                  "manifest_sha256":MANIFEST_SHA256,"verified_author_blob_count":109,"all_bind_read_only":True,
                  "bind_targets":dirs,"entrypoint":["/usr/local/bin/python"],"network_mode":network,"read_only_root":True,
                  "no_adapter_modules_loaded":True,"stdin_only_gateway":mode=="model","gateway_in_config":False}
        if any(p.get(name)!=value for name,value in required.items()):raise ValueError("Original driver/launcher/source/mount attestation mismatch")
        if (inp.get("driver_sha256"),inp.get("author_blob_count"),inp.get("no_adapter_modules_loaded"),inp.get("stdin_only_gateway")) != (
                DRIVER,109,True,mode=="model"):
            raise ValueError("Inside-container original inputs/identity disagree")
        if mode=="model":
            guard=p.get("model_dispatch") or {}
            identity={f:r[f] for f in ("task_id","strategy","condition","framework","scope","model","seed")}
            cmd=["-I","/native/condition.py","--framework",r["framework"],"--task-id",r["task_id"],
                 "--strategy",r["strategy"],"--condition",r["condition"],"--seed",str(r["seed"]),
                 "--scope",r["scope"],"--image-id",r["native_platform"]["image_id"],"--model",r["model"]]
            dispatch_path=folder.parent/"dispatch"/r["framework"]/("-".join(k).lower()+".json")
            if not dispatch_path.is_file() or read(dispatch_path)!=guard:
                raise ValueError("Original dispatch sidecar differs from the embedded pre-start record")
            boundary=guard.get("execution_boundary") or {}
            if (boundary.get("timeout_sec")!=1800 or boundary.get("start_event")!="before docker start --attach --interactive"
                or boundary.get("stop_event")!="attached worker process exit" or boundary.get("outcome")!="completed"
                or type(boundary.get("start_monotonic_ns")) is not int or type(boundary.get("end_monotonic_ns")) is not int
                or not 0<=boundary["start_monotonic_ns"]<=boundary["end_monotonic_ns"]):
                raise ValueError("Original model runtime boundary differs from the 1800-second trial budget")
            if (guard.get("command_identity")!=identity or guard.get("expected_identity")!=identity or
                guard.get("safe_config_cmd")!=cmd or guard.get("dispatch_guard_sha256")!=DISPATCH_GUARD or
                guard.get("validated_before_start") is not True or guard.get("container_id")!=cid):
                raise ValueError("Original-only safe Docker Config.Cmd or pre-start dispatch identity failed")
        if mode=="model" and inp.get("fixture_sha256") is not None:raise ValueError("Unexpected response tape in model run")
        if mode=="fixture" and not re.fullmatch(r"[a-f0-9]{64}",inp.get("fixture_sha256","")):raise ValueError("Original fixture digest missing")
        audit=read(folder.parent/"audit"/r["framework"]/("-".join(k).lower()+".json"))
        check={"container_id":cid,"image_id":r["native_platform"]["image_id"],"uid":"999:999","network":network,
               "entrypoint":["/usr/local/bin/python"],"read_only_root":True,"gateway_in_config":False,
               "memory_bytes":1073741824,"nano_cpus":1000000000,"cap_drop":["ALL"],"security_opt":["no-new-privileges"]}
        if any(audit.get(name)!=value for name,value in check.items()):raise ValueError("Original Docker audit differs from recorded run")
        if set(audit["binds"])!=set(dirs):raise ValueError("Missing or unexpected actual original-side mounts")
        for dest,mount in audit["binds"].items():
            if not isinstance(mount,list) or len(mount)!=2 or not Path(mount[0]).is_absolute() or mount[1] is not False:
                raise ValueError("Original bind was not an absolute, read-only input")
        if Path(audit["binds"]["/native/condition.py"][0]).name!="condition.py" or r.get("comparison_binding")!="Added by the host after independent original scoring":
            raise ValueError("Original mount/input binding differs from release layout")
    return {"classification":"independent original-only driver","formal_original":True,"driver_sha256":DRIVER,"launcher_sha256":LAUNCHER,
            "audited_unique_containers":len(ids)}
