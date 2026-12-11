"""Launch isolated original-side UndoBench condition processes with Docker."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

PIN="4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e"
MANIFEST="benchmark/manifests/TEST_MANIFEST_V1_0_1.json"
MANIFEST_SHA="77601dbe3035ce1eec46097044c9785e258a28f58d24e28825fa6e490bd97a94"
IMAGE="sha256:e2dce20487d72209a59839e05daa74b5e014d1670ebd83f27b4476a8d9b821cb"

def run(*cmd,**kw):
    env=dict(os.environ)
    env.pop("OPENAI_API_KEY",None); env.pop("OPENAI_BASE_URL",None)
    return subprocess.run(list(cmd),capture_output=True,check=True,text=True,env=env,**kw).stdout.strip()

def file(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("x") as stream: json.dump(data,stream,ensure_ascii=False,indent=2);stream.write("\n")

def sha(data): return hashlib.sha256(data).hexdigest()

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("source","output"):p.add_argument("--"+name,type=Path,required=True)
    p.add_argument("--digests",type=Path,help="Optional public digest table, bound by the host only after scoring")
    p.add_argument("--image",default=IMAGE,help="An immutable local dependency image ID")
    p.add_argument("--framework",nargs="+",choices=["F1","F2"],required=True)
    p.add_argument("--scope",choices=["main","none","all"],default="main")
    p.add_argument("--seed",required=True,type=int)
    p.add_argument("--task-id",action="append",help="An optional fixed smoke/diagnostic selection")
    p.add_argument("--strategy",choices=["b0","b2","none"],help="Optional diagnostic")
    p.add_argument("--condition",choices=["control","fault"],help="Optional diagnostic")
    q=p.add_mutually_exclusive_group(required=True);q.add_argument("--fixture",type=Path);q.add_argument("--model")
    p.add_argument("--audit-stdin",action="store_true",help="Test the built-in dummy-only gateway frame without network or inference.")
    args=p.parse_args()
    if args.audit_stdin and not (args.model=="offline-stdin-audit" and args.task_id and len(args.task_id)==1 and len(args.framework)==1 and args.condition and args.strategy):
        raise ValueError("The stdin probe requires model offline-stdin-audit and one specific diagnostic condition")
    key=("undobench-dummy-for-offline-stdin-only" if args.audit_stdin else os.getenv("OPENAI_API_KEY")) if args.model else None
    route=("https://native-stdin-audit.invalid/v1" if args.audit_stdin else os.getenv("OPENAI_BASE_URL")) if args.model else None
    offline=bool(args.fixture) or args.audit_stdin
    src=args.source.resolve(strict=True);driver=Path(__file__).with_name("condition.py").resolve(strict=True)
    if run("git","-C",str(src),"rev-parse","HEAD")!=PIN:raise ValueError("Unexpected author source pin")
    man=(src/MANIFEST).read_bytes()
    if sha(man)!=MANIFEST_SHA:raise ValueError("Unexpected TEST manifest")
    if args.model and (not key or not route):
        raise ValueError("Supply the explicit gateway route and credential through the environment")
    image=run("docker","image","inspect","--format","{{.Id}}",args.image)
    if image!=args.image or not image.startswith("sha256:"):raise ValueError("Image must be addressed by immutable local ID")
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    mounts={"/original":src,"/native/condition.py":driver}
    if args.fixture:mounts["/fixture/replies.json"]=args.fixture.resolve(strict=True)
    scopes={"main":["b0","b2"],"none":["none"],"all":["b0","b2","none"]}
    ids=[e["task_id"] for e in json.loads(man)["tasks"]]
    if args.task_id and not set(args.task_id)<=set(ids): raise ValueError("Workflow outside TEST")
    if args.strategy and args.strategy not in scopes[args.scope]: raise ValueError("Strategy outside scope")
    roster=json.loads(args.digests.read_text()) if args.digests else None
    driver_sha=sha(driver.read_bytes()); launcher_sha=sha(Path(__file__).read_bytes())
    count=0;started=time.monotonic()
    for f in args.framework:
        for task in (args.task_id or ids):
            for strategy in ([args.strategy] if args.strategy else scopes[args.scope]):
                for condition in ([args.condition] if args.condition else ["control","fault"]):
                    tag=f"{task.lower()}-{strategy}-{condition}"
                    command=["docker","create","--pull=never","--cpus","1","--memory","1g",
                        "--read-only","--user","999:999","--cap-drop","ALL","--security-opt","no-new-privileges",
                        "--network","none" if offline else "bridge","--tmpfs","/tmp/native:rw,nosuid,nodev,mode=0700,uid=999,gid=999",
                        "--env","PYTHONPATH=","--env","PYTHONDONTWRITEBYTECODE=1","--label","undobench.owner=original-independent"]
                    for dst,local in mounts.items(): command+=["--mount",f"type=bind,src={local},dst={dst},readonly"]
                    if args.model:
                        command+=["--interactive"]
                    command+=["--entrypoint","/usr/local/bin/python",image,"-I","/native/condition.py","--framework",f,
                        "--task-id",task,"--strategy",strategy,"--condition",condition,"--seed",str(args.seed),
                        "--scope",args.scope,"--image-id",image]
                    command+=["--fixture","/fixture/replies.json"] if args.fixture else ["--model",args.model]
                    if args.audit_stdin: command+=["--audit-stdin"]
                    cid=run(*command)
                    try:
                        inspect=json.loads(run("docker","inspect",cid))[0]
                        # Only save the nonsecret projection. Model credentials are never read into an audit file.
                        actual={x["Destination"]:(x["Source"],x["RW"]) for x in inspect["Mounts"] if x["Type"]=="bind"}
                        wanted={dest:(str(loc),False) for dest,loc in mounts.items()}
                        host=inspect["HostConfig"];uid=inspect["Config"]["User"]
                        badenv=any(e.startswith(("OPENAI_API_KEY=","OPENAI_BASE_URL=")) for e in inspect["Config"].get("Env",[]))
                        if badenv or (args.model and key in json.dumps(inspect)):
                            raise RuntimeError("Credential present in container configuration before startup")
                        if actual!=wanted or inspect["Image"]!=image or uid!="999:999" or not host["ReadonlyRootfs"] or host["NetworkMode"]!=("none" if offline else "bridge"):
                            raise RuntimeError("Container isolation audit failed before worker startup")
                        audit={"container_id":cid,"image_id":image,"uid":uid,"network":host["NetworkMode"],
                            "read_only_root":host["ReadonlyRootfs"],"binds":actual,"entrypoint":inspect["Config"]["Entrypoint"],
                            "memory_bytes":host["Memory"],"nano_cpus":host["NanoCpus"],"cap_drop":host["CapDrop"],
                            "security_opt":host["SecurityOpt"],"tmpfs":host["Tmpfs"],"gateway_in_config":False}
                        file(out/"audit"/f/(tag+".json"),audit)
                        try:
                            attach=["docker","start","--attach"]
                            if args.model: attach+=["--interactive"]
                            output=run(*attach,cid,timeout=600,input=(json.dumps({"key":key,"base":route})+"\n") if args.model else None)
                        except subprocess.CalledProcessError as exc:
                            if args.model: raise RuntimeError(f"{tag} original worker failed (exit {exc.returncode}). Secret-bearing streams were discarded.") from None
                            raise RuntimeError(f"{tag} startup or agent failed: {exc.stderr[-2500:]}") from None
                        if args.model and key in output:
                            raise RuntimeError("Credential detected in worker output. No raw model artifact was written.")
                        try: raw=json.loads(output)
                        except ValueError: raise RuntimeError("Original worker returned invalid structured output") from None
                        if args.audit_stdin:
                            if raw!={"stdin_dummy_received":True,"credential_present_in_process_environment":False,"provider_instantiated":False,"model_calls":0}:
                                raise RuntimeError("Offline dummy credential probe failed")
                            file(out/"stdin-probe.json",{"worker":raw,"container":audit});count+=1;continue
                        if raw["original_inputs"]["driver_sha256"]!=driver_sha:
                            raise RuntimeError("Original worker digest changed during this run")
                        file(out/"raw"/f/(tag+".json"),raw)
                        projected=dict(raw)
                        projected["original_provenance"]={"schema":1,"driver_sha256":driver_sha,"launcher_sha256":launcher_sha,
                            "source_revision":PIN,"manifest_sha256":MANIFEST_SHA,"verified_author_blob_count":raw["original_inputs"]["author_blob_count"],
                            "all_bind_read_only":all(not item[1] for item in actual.values()),"bind_targets":sorted(actual),
                            "entrypoint":audit["entrypoint"],"network_mode":audit["network"],"read_only_root":audit["read_only_root"],
                            "no_adapter_modules_loaded":raw["original_inputs"]["no_adapter_modules_loaded"],"stdin_only_gateway":raw["original_inputs"]["stdin_only_gateway"],
                            "gateway_in_config":False,"container_id":cid}
                        if roster:
                            # The author process never mounts or imports this adapter metadata.
                            projected["task_digest"]=roster["undobench-autoadapter-"+tag]["content_digest"]
                            projected["comparison_binding"]="Added by the host after independent original scoring"
                        file(out/f/(tag+".json"),projected)
                        count+=1
                        if count%12==0:print(f"{count} completed original condition records",flush=True)
                    finally:
                        run("docker","rm","--force",cid)
    file(out/"run.json",{"conditions":count,"frameworks":args.framework,"scope":args.scope,"seed":args.seed,
        "elapsed_seconds":round(time.monotonic()-started,3),"image_id":image,"driver_sha256":sha(driver.read_bytes()),
        "launcher_sha256":sha(Path(__file__).read_bytes()),"source_revision":PIN,"manifest_sha256":MANIFEST_SHA,
        "fixture_sha256":sha(args.fixture.read_bytes()) if args.fixture else None,"digest_table_sha256":sha(args.digests.read_bytes()) if args.digests else None})
    print(f"Finished {count} independent original conditions in {out}")
if __name__=="__main__":main()
