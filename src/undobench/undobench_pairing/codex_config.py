"""Generate a separate registered Codex CLI baseline. Preview configs are not model evaluations."""
import argparse
import json
import re
from importlib import metadata
from pathlib import Path
from urllib.parse import urlsplit
from .evidence import keys_for_manifest,condition,digest_table

def main():
    if metadata.version("harbor")!="0.28.0": raise ValueError("Use the locked Harbor 0.28.0 runtime")
    from harbor.agents.factory import AgentFactory
    from harbor.models.job.config import JobConfig
    from harbor.models.task.task import Task
    from harbor.publisher.packager import Packager
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dataset",type=Path,required=True);p.add_argument("--manifest",type=Path,required=True)
    p.add_argument("--scope",choices=("main","none"),required=True);p.add_argument("--jobs-dir",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True);p.add_argument("--job-name",required=True)
    p.add_argument("--preview",action="store_true",help="Emit conspicuous placeholders for static inspection only")
    p.add_argument("--model",help="Explicit selection in openai/MODEL format")
    p.add_argument("--base-url",help="Approved Responses API gateway")
    p.add_argument("--cli-version",help="Exact selected Codex CLI version")
    p.add_argument("--preinstalled",action="store_true",help="Require a previously installed matching CLI")
    a=p.parse_args()
    if a.preview:
        if any((a.model,a.base_url,a.cli_version)):p.error("Preview has no selected model, endpoint or CLI version")
        model="openai/UNSELECTED_MODEL_DO_NOT_RUN";url="https://unselected-gateway.invalid/v1"
        version="UNSELECTED_CLI_VERSION_DO_NOT_RUN";skip=True
    else:
        if not a.model or not a.model.startswith("openai/") or not a.cli_version or not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][\w.-]+)?",a.cli_version) or not a.base_url:
            p.error("Select an openai/MODEL, --cli-version and explicit --base-url")
        u=urlsplit(a.base_url)
        if u.scheme!="https" or not u.hostname or u.username is not None or u.password is not None or u.query or u.fragment:
            p.error("Use an approved HTTPS gateway without embedded credentials")
        model,url,version,skip=a.model,a.base_url,a.cli_version,a.preinstalled
    expected=keys_for_manifest(a.manifest,a.scope); frozen=digest_table(); tasks=[]
    for tid,s,c in sorted(expected):
        name=f"undobench-autoadapter-{tid.lower()}-{s}-{c}"
        path=(a.dataset/name).resolve(strict=True);t=Task(path)
        if (t.config.agent.user,t.config.verifier.user,t.config.agent.network_mode.value,t.config.verifier.network_mode.value)!=("agent","root","no-network","no-network"):
            raise ValueError("Frozen user/phase network policies differ")
        if "sha256:"+Packager.compute_content_hash(path)[0]!=frozen[name]["content_digest"]:
            raise ValueError("Task content digest mismatch")
        if t.checksum!=frozen[name]["legacy_task_checksum"]:raise ValueError("Task checksum mismatch")
        tasks.append({"path":str(path)})
    ag={"name":"codex","model_name":model,"base_url":url,"model_api_format":"openai_responses",
        "model_api_key_name":"OPENAI_API_KEY","kwargs":{"version":version,"skip_install":skip,
        "disable_web_search":True,"web_search":"disabled"}}
    config={"schema_version":2,"job_name":a.job_name,"jobs_dir":str(a.jobs_dir.resolve()),
            "environment":{"type":"docker"},"n_samples":1,"n_concurrent_trials":1,"agents":[ag],"tasks":tasks}
    parsed=JobConfig.model_validate(config);cls=AgentFactory.get_agent_class_from_config(parsed.agents[0])
    cls.options_model.model_validate(ag["kwargs"])
    if cls.name()!="codex" or {condition(t.path) for t in parsed.tasks}!=expected:raise ValueError("Config registration or identity changed")
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(config,indent=2)+"\n")
    print("STATIC CONFIG ONLY" if a.preview else "Config prepared; no execution",cls.import_path(),len(tasks),a.scope)

if __name__=="__main__":main()
