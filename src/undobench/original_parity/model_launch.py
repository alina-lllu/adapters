"""Audited model-mode original launcher, including the dummy-only offline stdin check."""
import argparse
import hashlib
import itertools
import json
from pathlib import Path
import sys
import time
import subprocess

MODEL_AGENT_BUDGET_SEC=1800

# Only this driver's independent original-side host launcher may be imported.
sys.path.insert(0,str(Path(__file__).resolve().parent))
import launch

def identity(task_id, strategy, condition, framework, scope, model, seed):
    return dict(task_id=task_id,strategy=strategy,condition=condition,framework=framework,scope=scope,model=model,seed=seed)

def model_dispatch(command):
    if command[:2]!=["-I","/native/condition.py"]: raise ValueError("Unapproved native interpreter command")
    p=argparse.ArgumentParser(add_help=False,allow_abbrev=False)
    for key in ("framework","task-id","strategy","condition","scope","image-id","model"):p.add_argument("--"+key,required=True)
    p.add_argument("--seed",type=int,required=True);p.add_argument("--audit-stdin",action="store_true")
    args=p.parse_args(command[2:])
    return identity(args.task_id,args.strategy,args.condition,args.framework,args.scope,args.model,args.seed),args.image_id,args.audit_stdin

def main():
    p=argparse.ArgumentParser(add_help=False,allow_abbrev=False)
    for key in ("source","output"):p.add_argument("--"+key,type=Path,required=True)
    p.add_argument("--framework",nargs="+",choices=["F1","F2"],required=True)
    p.add_argument("--scope",choices=["main","none","all"],default="main")
    p.add_argument("--seed",type=int,required=True);p.add_argument("--model",required=True)
    p.add_argument("--task-id",action="append");p.add_argument("--strategy");p.add_argument("--condition")
    p.add_argument("--image",default=launch.IMAGE);p.add_argument("--audit-stdin",action="store_true")
    p.add_argument("--digests",type=Path)
    args=p.parse_args()
    milist=json.loads((args.source/launch.MANIFEST).read_text())["tasks"]
    ids=args.task_id or [t["task_id"] for t in milist]
    strategies=[args.strategy] if args.strategy else {"main":["b0","b2"],"none":["none"],"all":["b0","b2","none"]}[args.scope]
    schedule=[identity(t,s,c,f,args.scope,args.model,args.seed) for f,t,s,c in itertools.product(
        args.framework,ids,strategies,[args.condition] if args.condition else ["control","fault"])]
    results=[]; subprocess_call=launch.run
    guard=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    def audited(*cmd,**kwargs):
        if cmd[:3]==("docker","start","--attach"):
            if not results or cmd!=("docker","start","--attach","--interactive",results[-1]["container_id"]):
                raise ValueError("Unverified model worker startup")
            # Only this guarded model path changes the original fixture launcher's deadline.
            kwargs["timeout"]=MODEL_AGENT_BUDGET_SEC
            start=time.monotonic_ns()
            receipt={"timeout_sec":MODEL_AGENT_BUDGET_SEC,
                     "start_event":"before docker start --attach --interactive",
                     "stop_event":"attached worker process exit",
                     "start_monotonic_ns":start}
            try:
                output=subprocess_call(*cmd,**kwargs)
            except subprocess.TimeoutExpired:
                receipt.update(stop_event="attach exceeded deadline",end_monotonic_ns=time.monotonic_ns(),outcome="timeout")
                row=results[-1]
                launch.file(args.output/"model-timeout.json",{"identity":row["command_identity"],"container_id":row["container_id"],
                            "dispatch_guard_sha256":guard,"execution_boundary":receipt,"scored":False})
                raise RuntimeError("Original agent exceeded the 1800-second model execution limit; no numeric result.") from None
            receipt.update(end_monotonic_ns=time.monotonic_ns(),outcome="completed")
            results[-1]["execution_boundary"]=receipt
            return output
        output=subprocess_call(*cmd,**kwargs)
        if cmd[:2]==("docker","inspect"):
            container=json.loads(output)[0]
            config=container["Config"];host=container["HostConfig"]
            if config["Entrypoint"]!=["/usr/local/bin/python"] or config["User"]!="999:999":
                raise ValueError("Original process entrypoint/UID mismatch")
            actual,img,is_probe=model_dispatch(config["Cmd"])
            index=len(results)
            if index>=len(schedule) or actual!=schedule[index] or img!=args.image or is_probe!=args.audit_stdin:
                raise ValueError("Original dispatch differs from the authorized trial schedule")
            if host["NanoCpus"]!=1000000000 or host["Memory"]!=1073741824:
                raise ValueError("Native worker CPU or memory differs from the required configuration")
            if host["NetworkMode"]!=("none" if is_probe else "bridge"): raise ValueError("Unexpected connectivity")
            if not host["ReadonlyRootfs"] or host["CapDrop"]!=["ALL"] or "no-new-privileges" not in host["SecurityOpt"]:
                raise ValueError("Native isolation is incomplete")
            binds={m["Destination"]:(m["Source"],m["RW"]) for m in container["Mounts"] if m["Type"]=="bind"}
            if binds!={"/original":(str(args.source.resolve()),False),"/native/condition.py":(str(Path(__file__).with_name("condition.py").resolve()),False)}:
                raise ValueError("Unexpected model worker bind")
            if not config["OpenStdin"] or config["Tty"]: raise ValueError("Expected piped non-TTY worker stdin")
            rows={"command_identity":actual,"expected_identity":schedule[index],"safe_config_cmd":config["Cmd"],
                "dispatch_guard_sha256":guard,"validated_before_start":True,"container_id":container["Id"]}
            results.append(rows)
        return output
    launch.run=audited
    launch.main()
    if len(results)!=len(schedule): raise RuntimeError("Original dispatch audit incomplete")
    for audited_row in results:
        ident=audited_row["command_identity"]
        tag=f"{ident['task_id'].lower()}-{ident['strategy']}-{ident['condition']}.json"
        outfile=args.output/"dispatch"/ident["framework"]/tag
        launch.file(outfile,audited_row)
        if not args.audit_stdin:
            project=args.output/ident["framework"]/tag
            saved=json.loads(project.read_text())
            if saved["original_provenance"]["container_id"]!=audited_row["container_id"]: raise ValueError("Result container mismatch")
            saved["original_provenance"]["model_dispatch"]=audited_row
            tmp=project.with_suffix(".json.new");launch.file(tmp,saved);tmp.replace(project)
    print(f"Verified actual Docker Config.Cmd against {len(results)} model dispatch identities")
if __name__=="__main__":main()
