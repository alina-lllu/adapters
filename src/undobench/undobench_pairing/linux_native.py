"""Run native conditions independently in one fresh, pinned Linux container per condition."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from .evidence import keys_for_manifest

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--upstream",type=Path,required=True)
    p.add_argument("--image",required=True,help="Immutable image ID from docker build --iidfile")
    p.add_argument("--framework",choices=("F1","F2"),required=True)
    p.add_argument("--scope",choices=("main","none","all"),default="main")
    p.add_argument("--seed",type=int,default=42)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--task-id",action="append")
    p.add_argument("--strategy",choices=("b0","b2","none"),action="append")
    p.add_argument("--condition",choices=("control","fault"),action="append")
    m=p.add_mutually_exclusive_group(required=True);m.add_argument("--fixture",type=Path);m.add_argument("--model")
    a=p.parse_args()
    source=a.upstream.resolve(strict=True); manifest=source/"benchmark/manifests/TEST_MANIFEST_V1_0_1.json"
    keys=keys_for_manifest(manifest,a.scope)
    if not re.fullmatch(r"sha256:[a-f0-9]{64}",a.image): p.error("Use an immutable sha256 image ID")
    actual=subprocess.check_output(["docker","image","inspect","--format","{{.Id}}",a.image],text=True).strip()
    if actual!=a.image: raise ValueError("Docker did not resolve the pinned native image")
    if a.task_id and not set(a.task_id)<={k[0] for k in keys}:p.error("Invalid task in manifest")
    if a.strategy and not set(a.strategy)<={k[1] for k in keys}:p.error("Strategy outside declared scope")
    out=a.output/a.framework;out.mkdir(parents=True,exist_ok=True)
    base_cmd=["docker","run","--rm","-i","--security-opt=no-new-privileges","--cap-drop=ALL","--cpus=1","--memory=1024m",
              "--mount",f"type=bind,source={source},target=/original,readonly",
              "--mount",f"type=bind,source={Path(__file__).resolve().parent},target=/driver/undobench_pairing,readonly"]
    base={"image_id":actual,"framework":a.framework,"scope":a.scope,"seed":a.seed,"mode":"model" if a.model else "fixture"}
    if a.model:
        from .provider import gateway_settings
        url,secret,_=gateway_settings()
        # Credentials travel only in memory via stdin. They are absent from
        # docker's argv, container config, image layers and saved run inputs.
        base.update(model=a.model,gateway_url=url,gateway_key=secret)
    else:
        base_cmd+=["--network","none","--mount",f"type=bind,source={a.fixture.resolve(strict=True)},target=/input/tape.json,readonly"]
    for tid,s,c in sorted(keys):
        if (a.task_id and tid not in a.task_id) or (a.strategy and s not in a.strategy) or (a.condition and c not in a.condition): continue
        name=f"{tid.lower()}-{s}-{c}"
        path=out/(name+".json")
        if path.exists(): raise FileExistsError(f"Use a fresh output directory: {path}")
        run=subprocess.run(base_cmd+[actual],input=json.dumps({**base,"task_id":tid,"strategy":s,"condition":c}),
                           capture_output=True,text=True)
        err=run.stderr
        if a.model:err=err.replace(secret,"[REDACTED]")
        (out/(name+".stderr")).write_text(err)
        if run.returncode:
            raise RuntimeError(f"Native Linux condition failed: {name}. See its stderr.")
        result=json.loads(run.stdout)
        if (result["task_id"],result["strategy"],result["condition"],result["native_platform"]["image_id"])!=(tid,s,c,actual):
            raise ValueError("Native result identity differs from dispatched condition")
        path.write_text(json.dumps(result,indent=2)+"\n")
        print(a.framework,name,int(result["result"]["success"]),flush=True)

if __name__=="__main__":main()
