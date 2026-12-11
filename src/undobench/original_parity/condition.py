"""Original-side condition entry point. No Harbor dependency or adapted task is an input."""
from __future__ import annotations
import argparse
import hashlib
import importlib.metadata as metadata
import json
import os
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys
from urllib.parse import urlsplit

PIN="4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e"
MANIFEST="benchmark/manifests/TEST_MANIFEST_V1_0_1.json"
MANIFEST_SHA="77601dbe3035ce1eec46097044c9785e258a28f58d24e28825fa6e490bd97a94"
BASE="python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64"

def verify_author(root):
    def git(*args):
        return subprocess.check_output(["git","-C",str(root),*args])
    if git("rev-parse","HEAD").decode().strip()!=PIN: raise ValueError("Author revision mismatch")
    names=set()
    for row in git("ls-tree","-rz",PIN,"--","recoverbench","benchmark/protocol_v4",MANIFEST).split(b"\0"):
        if not row: continue
        meta,name=row.split(b"\t",1);mode,kind,sha=meta.split()
        path=root/name.decode()
        if kind!=b"blob" or path.is_symlink() or not path.is_file(): raise ValueError(f"Unexpected source object {name!r}")
        raw=path.read_bytes()
        if hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest().encode()!=sha:
            raise ValueError(f"Unpinned source file {name!r}")
        names.add(path)
    if set((root/"recoverbench").rglob("*.py"))-names: raise ValueError("Untracked source in author package")
    raw=(root/MANIFEST).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=MANIFEST_SHA: raise ValueError("Expected frozen TEST v1.0.1 manifest")
    frozen=json.loads(raw)
    for entry in frozen["tasks"]:
        if hashlib.sha256((root/entry["file_path"]).read_bytes()).hexdigest()!=entry["sha256"]:
            raise ValueError("Frozen task SHA mismatch")
    return {x["task_id"]:x for x in frozen["tasks"]},len(names)

class PassThrough:
    """Supplementary identity wrapper. The author transport proxy remains in place."""
    name="none"
    def wrap_tool(self,name,fn,spec):
        return fn

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--task-id",required=True)
    parser.add_argument("--framework",choices=("F1","F2"),required=True)
    parser.add_argument("--strategy",choices=("b0","b2","none"),required=True)
    parser.add_argument("--condition",choices=("control","fault"),required=True)
    parser.add_argument("--scope",choices=("main","none","all"),required=True)
    parser.add_argument("--seed",type=int,required=True)
    parser.add_argument("--image-id",required=True)
    parser.add_argument("--audit-stdin",action="store_true",help=argparse.SUPPRESS)
    p=parser.add_mutually_exclusive_group(required=True)
    p.add_argument("--fixture",type=Path)
    p.add_argument("--model")
    args=parser.parse_args()
    root=Path("/original"); tasks, nsource=verify_author(root)
    if args.task_id not in tasks: raise ValueError("Workflow is not in frozen TEST")
    # -I ignores PYTHONPATH. Only the explicitly verified author root is added.
    sys.path.insert(0,str(root))
    from recoverbench.harness import direct_agent,langgraph_agent
    from recoverbench.harness.paired_runner import PairedExperimentRunner
    from recoverbench.recovery_methods import RECOVERY_METHOD_REGISTRY
    from recoverbench.schemas.fault import FaultSpec
    from recoverbench.tasks.registry import TaskRegistry
    import httpx2
    from openai import OpenAI
    module=direct_agent if args.framework=="F1" else langgraph_agent
    wire=[]
    if args.fixture:
        if os.environ.get("OPENAI_API_KEY") or os.environ.get("OPENAI_BASE_URL"):
            raise ValueError("An offline fixture may not inherit gateway credentials")
        model="fixed-replies-v1"; base="https://native-fixture.invalid/v1"; key="offline-fixture"
        tape=json.loads(args.fixture.read_text())
        if tape.get("schema")!=1: raise ValueError("Unexpected fixed-response schema")
        msgs=tape["tasks"][args.task_id]
        def emulate(request):
            index=len(wire)
            if index>=len(msgs): raise ValueError("Fixed replies exhausted")
            query=json.loads(request.content); msg=msgs[index]
            reply={"id":f"fixture-{index}","object":"chat.completion","created":0,"model":model,"choices":[
                {"index":0,"message":msg,"finish_reason":"tool_calls" if msg.get("tool_calls") else "stop"}]}
            wire.append({"request":query,"response":reply})
            return httpx2.Response(200,json=reply)
        client_http=httpx2.Client(transport=httpx2.MockTransport(emulate),trust_env=False,follow_redirects=False)
        gateway=None
    else:
        if "OPENAI_API_KEY" in os.environ or "OPENAI_BASE_URL" in os.environ:
            raise ValueError("Original model worker must receive its credential only over stdin")
        pair=json.loads(sys.stdin.buffer.readline(65536))
        if set(pair)!={"base","key"}: raise ValueError("Invalid one-time gateway frame")
        model=args.model; base=pair.pop("base").rstrip("/"); key=pair.pop("key")
        parsed=urlsplit(base)
        if parsed.scheme!="https" or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Specify the intended HTTPS gateway base URL without credentials or query")
        if not key.strip() or not model.strip(): raise ValueError("Model and credential are required")
        if args.audit_stdin:
            if base!="https://native-stdin-audit.invalid/v1" or key!="undobench-dummy-for-offline-stdin-only":
                raise ValueError("Only the built-in dummy credential can be used in this probe")
            print(json.dumps({"stdin_dummy_received":True,"credential_present_in_process_environment":False,
                "provider_instantiated":False,"model_calls":0}))
            return
        if os.environ.get("VERTEX_ACCESS_TOKEN") or (Path.home()/".config/gcloud/application_default_credentials.json").exists():
            raise ValueError("Implicit Vertex credentials would permit an unapproved fallback")
        def record_response(response):
            request=response.request
            if str(request.url)!=base+"/chat/completions" or response.is_redirect:
                raise ValueError("Unexpected route or redirect, refusing to continue")
            if response.status_code==200:
                response.read()
                wire.append({"request":json.loads(request.content),"response":response.json()})
        def check_route(request):
            if str(request.url)!=base+"/chat/completions": raise ValueError("Unexpected model URL")
        client_http=httpx2.Client(trust_env=False,follow_redirects=False,event_hooks={"request":[check_route],"response":[record_response]})
        gateway={"origin":f"{parsed.scheme}://{parsed.netloc}","route_sha256":hashlib.sha256(base.encode()).hexdigest()}
    # Only the provider construction boundary changes. Original F1/F2 stay byte-for-byte unchanged.
    def new_client(*,api_key,base_url,**kwargs):
        if str(base_url).rstrip("/")!=base.rstrip("/") or api_key!=key:
            raise ValueError("Original resolved a different gateway or credential")
        return OpenAI(api_key=api_key,base_url=base_url,http_client=client_http,**kwargs)
    module.OpenAI=new_client
    if not args.fixture and any(x in model.lower() for x in ("gemini","glm","zai-org","vertex")):
        # These aliases are mapped to Vertex identities by the published resolver.
        # Honor the participant's explicit model string and gateway, leaving the loop intact.
        module.resolve_llm_client_params=lambda requested,api_base,api_key:(requested,api_base,api_key)
    runner=PairedExperimentRunner(output_dir="/tmp/native")
    spec=TaskRegistry.get_task_spec(args.task_id)
    fault=FaultSpec.from_alias("NO_FAULT") if args.condition=="control" else runner._get_active_fault_spec(spec)
    agent=runner._instantiate_agent(args.framework,model,api_base=base,api_key=key,seed=args.seed)
    if agent.model_id!=model or agent.api_base.rstrip("/")!=base.rstrip("/"): raise ValueError("Unexpected model routing")
    if args.strategy=="none": RECOVERY_METHOD_REGISTRY["none"]=PassThrough
    class Observed:
        def run(self,task,tools):
            self.result=agent.run(task,tools)
            return self.result
    observed=Observed()
    raw=runner.run_single_condition(args.task_id,args.strategy,fault,args.condition=="control",agent_executor=observed)
    if observed.result.error: raise RuntimeError(f"Framework/provider error. Outcome {observed.result.agent_outcome}")
    if not wire or any(w["request"].get("model")!=model or w["request"].get("seed")!=args.seed for w in wire):
        raise RuntimeError("Provider request provenance did not match requested model and seed")
    active={k:metadata.version(k) for k in ("openai","langgraph","pydantic")}
    if active!={"openai":"3.66.0","langgraph":"1.2.11","pydantic":"2.12.5"}: raise RuntimeError("Worker dependency mismatch")
    for k,m in sys.modules.copy().items():
        if (k.startswith("harbor") or k.startswith("undobench_pairing") or k.startswith("undobench_autoadapter")):
            raise RuntimeError("Converted benchmark code loaded in original process")
        if k.startswith("recoverbench") and getattr(m,"__file__",None) and not Path(m.__file__).resolve().is_relative_to(root):
            raise RuntimeError("Author code was loaded from an unexpected root")
    result={"task_id":args.task_id,"framework":args.framework,"condition":args.condition,"strategy":args.strategy,
        "scope":args.scope,"seed":args.seed,"mode":"fixture" if args.fixture else "model","model":model,
        "revision":{"source_revision":PIN,"manifest_sha256":MANIFEST_SHA},"domain":tasks[args.task_id]["domain"],
        "agent_loop_outcome":observed.result.agent_outcome,"gateway":gateway,"wire":wire,"result":raw,
        "native_platform":{"system":platform.system(),"architecture":platform.machine(),"python":platform.python_version(),
            "sqlite":sqlite3.sqlite_version,"uid":os.getuid(),"official_base":BASE,"image_id":args.image_id,
            "process_isolation":"one fresh container and Python process per condition",**active},
        "original_inputs":{"no_adapter_modules_loaded":True,"stdin_only_gateway":not bool(args.fixture),"author_blob_count":nsource,"driver_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "fixture_sha256":hashlib.sha256(args.fixture.read_bytes()).hexdigest() if args.fixture else None}}
    print(json.dumps(result,ensure_ascii=False))
if __name__=="__main__": main()
