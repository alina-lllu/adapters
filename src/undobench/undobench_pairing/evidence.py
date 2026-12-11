"""Validate the actual condition records against the sealed TEST matrix."""
import hashlib
import json
from pathlib import Path
import re

MANIFEST_SHA256 = "77601dbe3035ce1eec46097044c9785e258a28f58d24e28825fa6e490bd97a94"
SOURCE = "4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e"
FIXTURE_MODEL = "fixed-replies-v1"
FRAMEWORKS = {"F1":"direct_tool_calling:v4","F2":"langgraph_agent:v4"}

def read(path):
    return json.loads(path.read_text())

DIGEST_TABLE_SHA256 = "6f6e613e8adb9fb0cd83ec2f3692a5238ba9a1c935580ff086d83803094308c0"
def digest_table():
    path=Path(__file__).with_name("frozen_task_digests.json")
    if hashlib.sha256(path.read_bytes()).hexdigest()!=DIGEST_TABLE_SHA256:
        raise ValueError("The adapter's frozen task digest table was changed")
    return read(path)

def keys_for_manifest(manifest,scope):
    if hashlib.sha256(manifest.read_bytes()).hexdigest()!=MANIFEST_SHA256:
        raise ValueError("Expected pinned TEST_MANIFEST_V1_0_1.json")
    ids=[t["task_id"] for t in read(manifest)["tasks"]]
    strategies={"main":("b0","b2"),"none":("none",),"all":("b0","b2","none")}[scope]
    return {(tid,s,c) for tid in ids for s in strategies for c in ("control","fault")}

def condition(path):
    match=re.fullmatch(r"undobench-autoadapter-(rb-[a-z]+-\d+)-(b0|b2|none)-(control|fault)",Path(path).name)
    if match is None: raise ValueError(f"Invalid task identity: {path}")
    tid,s,c=match.groups()
    return tid.upper(),s,c

def key_from(data):
    return data["task_id"],data["strategy"].lower(),data["condition"].lower()

def matrix(actual,expected,label):
    if actual!=expected:
        raise ValueError(f"{label} matrix mismatch; missing={sorted(expected-actual)}, extra={sorted(actual-expected)}")

def validate_wire(wire,model,seed):
    if not wire or not any("response" in e for e in wire):
        raise ValueError("Empty or failed provider trajectory")
    for e in wire:
        q=e["request"]
        if (q["model"],q["seed"],q["temperature"],q["top_p"],q["max_tokens"])!=(model,seed,0.2,1.0,512):
            raise ValueError("Recorded provider request disagrees with pairing contract")

def collect(native_folder,jobs,manifest,scope,framework,seed,mode,model,diagnostic=False,expected_native_image=None):
    official=keys_for_manifest(manifest,scope); digests=digest_table()
    if framework not in FRAMEWORKS or type(seed) is not int or mode not in ("fixture","model"):
        raise ValueError("Invalid framework, seed or provider mode")
    if (model==FIXTURE_MODEL)!=(mode=="fixture") or not model:
        raise ValueError("A fixture cannot be compared as a real model")
    if diagnostic and mode!="fixture":
        raise ValueError("Partial diagnostic fixtures cannot produce model parity")
    planned=set()
    for job in jobs:
        cfg=read(job/"config.json")
        if len(cfg["agents"])!=1 or cfg["n_samples"]!=1:
            raise ValueError("Expected one agent and one sample per job")
        ag=cfg["agents"][0]; opts=ag["kwargs"]
        if (ag["import_path"],opts["framework"],opts["seed"],bool(opts.get("fixture")),ag.get("model_name")) != (
                "undobench_pairing.harbor_agent:UndoBenchAgent",framework,seed,mode=="fixture",model if mode=="model" else None):
            raise ValueError("Harbor job contract disagrees with requested solver")
        for obj in cfg["tasks"]:
            k=condition(obj["path"])
            if k in planned: raise ValueError(f"Duplicate Harbor configuration: {k}")
            planned.add(k)
    expected=planned if diagnostic else official
    if not planned or not planned<=official: raise ValueError("Tasks empty or outside scope")
    matrix(planned,expected,"Harbor configuration")
    native={}
    for p in sorted(native_folder.glob("*.json")):
        if p.name.endswith(".error.json"): raise ValueError(f"Native trial failed: {p.name}")
        n=read(p); k=key_from(n)
        if diagnostic and k not in expected: continue
        if k in native or p.name!="-".join(k).lower()+".json": raise ValueError(f"Duplicate or misnamed condition: {p.name}")
        if (n["framework"],n["seed"],n["mode"],n["model"])!=(framework,seed,mode,model):
            raise ValueError(f"Native solver identity mismatch: {k}")
        name="undobench-autoadapter-"+"-".join(k).lower()
        if mode=="model" or "revision" in n:
            if n.get("revision")!={"source_revision":SOURCE,"manifest_sha256":MANIFEST_SHA256} or n.get("task_digest")!=digests[name]["content_digest"]:
                raise ValueError("Native source, manifest or task digest disagrees with the frozen adapter")
            if mode=="model" and n.get("scope")!=scope:
                raise ValueError("Native scope disagreement")
        if mode=="model":
            from .linux_condition import BASE
            plat=n.get("native_platform") or {}
            if (plat.get("system"),plat.get("python"),plat.get("sqlite"),plat.get("uid"),plat.get("official_base"),
                plat.get("process_isolation"))!=("Linux","3.12.16","3.40.1",999,BASE,"one fresh container and Python process per condition"):
                raise ValueError("Formal model parity requires the pinned independently built Linux native worker")
            if (plat.get("openai"),plat.get("langgraph"),plat.get("pydantic"))!=("3.66.0","1.2.11","2.12.5"):
                raise ValueError("Native framework dependencies differ from the frozen worker")
            if not re.fullmatch(r"sha256:[a-f0-9]{64}",plat.get("image_id","")) or (expected_native_image and plat["image_id"]!=expected_native_image):
                raise ValueError("Native worker image ID disagreement")
        validate_wire(n["wire"],model,seed)
        r=n["result"]
        if type(r["success"]) is not bool or r["success"]!=r["benchmark_hidden_trace"]["oracle_verdict"]["success"]:
            raise ValueError(f"Native score and oracle disagree: {k}")
        native[k]=n
    matrix(set(native),expected,"Native conditions")
    if mode=="model" and len({v["native_platform"]["image_id"] for v in native.values()})!=1:
        raise ValueError("Native worker image varied across conditions")
    harbor={}
    served_ids=set()
    gateway_ids=set()
    for job in jobs:
        for p in sorted(job.glob("*/result.json")):
            trial=read(p)
            if trial.get("exception_info") is not None: raise ValueError(f"Harbor trial error: {p.parent.name}")
            trace=read(p.parent/"agent/undobench_trace.json"); oracle=read(p.parent/"verifier/verdict.json")
            k=key_from(oracle)
            if (k in harbor or k not in expected or condition(trial["config"]["task"]["path"])!=k or
                condition(trial["task_name"])!=k or trace["task_id"]!=k[0] or trace["execution"]["task_id"]!=k[0]):
                raise ValueError(f"Duplicate, misrouted or unexpected Harbor condition: {k}")
            name="undobench-autoadapter-"+"-".join(k).lower()
            locked=read(p.parent/"lock.json")["task"]
            if locked["digest"]!=digests[name]["content_digest"] or condition(locked["name"])!=k or trial.get("task_checksum")!=digests[name]["legacy_task_checksum"]:
                raise ValueError("Harbor trial lock/checksum differs from frozen task digest")
            if mode=="model" or "revision" in trace:
                if trace.get("revision")!={"source_revision":SOURCE,"manifest_sha256":MANIFEST_SHA256}:
                    raise ValueError("Harbor worker source revision/manifest disagreement")
                if mode=="model" and trace.get("scope")!=scope: raise ValueError("Harbor scope disagreement")
            e=trace["execution"]
            if (trace["mode"],trace["framework"],trace["seed"],e["model_id"],e["framework_id"]) != (
                    mode,framework,seed,model,FRAMEWORKS[framework]) or e["error"] is not None:
                raise ValueError(f"Harbor solver identity/error mismatch: {k}")
            ag=trial["config"]["agent"]
            if (ag["kwargs"]["framework"],ag["kwargs"]["seed"],ag.get("model_name")) != (framework,seed,trace.get("model")):
                raise ValueError(f"Trial config and actual requested model differ: {k}")
            if mode=="model":
                plat=native[k]["native_platform"]
                from .attestation import worker_files
                worker=trace.get("model_worker") or {}
                expected_files=worker_files()
                if any(worker.get(k)!=v for k,v in expected_files.items()):
                    raise ValueError("Harbor model worker module hashes differ from this frozen release")
                if (worker.get("python"),worker.get("openai"),worker.get("langgraph"),worker.get("pydantic")) != ("3.12.16","3.66.0","1.2.11","2.12.5"):
                    raise ValueError("Harbor model worker interpreter or dependencies differ from release")
                if (worker.get("platform"),worker.get("architecture"),worker.get("sqlite")) not in {
                        ("Darwin","arm64","3.54.1"),("Linux",plat["architecture"],"3.40.1")}:
                    raise ValueError("Unsupported host-only model worker platform")
                expected_controller=hashlib.sha256(Path(__file__).with_name("harbor_agent.py").read_bytes()).hexdigest()
                if trace.get("controller_sha256")!=expected_controller:
                    raise ValueError("Harbor controller source hash differs from the frozen release")
                if trace.get("sandbox_platform")!={f:plat[f] for f in ("system","architecture","python","sqlite")}:

                    raise ValueError("Harbor sandbox and original native runtime differ")
            if mode=="model" and (not trace.get("gateway") or native[k].get("gateway")!=trace["gateway"]):
                raise ValueError("Gateway identity mismatch")
            validate_wire(trace["wire"],model,seed)
            if mode=="model":
                def served(wire):
                    ids={row["response"].get("model") for row in wire if "response" in row}
                    if len(ids)!=1 or not next(iter(ids)): raise ValueError("Missing or changing served model ID")
                    return ids
                ids=served(trace["wire"])
                if ids!=served(native[k]["wire"]): raise ValueError("Provider served different model IDs on the two sides")
                served_ids.update(ids)
                gateway_ids.add(json.dumps(trace["gateway"],sort_keys=True))
            reward=trial["verifier_result"]["rewards"]["reward"]; verdict=oracle["verdict"]["overall_recovery_correct"]
            if type(reward) not in (float,int) or type(verdict) is not bool or reward!=int(verdict):
                raise ValueError(f"Harbor score and oracle disagree: {k}")
            calls=[json.loads(x) for x in (p.parent/"agent/public_calls.jsonl").read_text().splitlines()]
            if [{"name":v["name"],"arguments":v["args"],"observation":v["envelope"]} for v in calls]!=oracle["actions"] or len({v["request_id"] for v in calls})!=len(calls):
                raise ValueError(f"Host dispatch and broker evidence disagree: {k}")
            harbor[k]=(trace,oracle,trial,p.parent.name)
    if len(served_ids)>1 or len(gateway_ids)>1: raise ValueError("Served model or gateway changed within a run")
    matrix(set(harbor),expected,"Harbor trial results")
    return native,harbor
