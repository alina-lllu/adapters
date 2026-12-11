"""Run exactly one native UndoBench condition inside the independently built Linux image."""
from contextlib import redirect_stdout
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import sqlite3
import sys
from tempfile import TemporaryDirectory

BASE="python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64"

def main():
    conf=json.load(sys.stdin)
    if (sys.platform,platform.python_version(),sqlite3.sqlite_version,os.getuid())!=("linux","3.12.16","3.40.1",999):
        raise ValueError("Native worker runtime differs from pinned Linux/SQLite environment")
    if conf["mode"]=="model":
        os.environ["OPENAI_BASE_URL"]=conf.pop("gateway_url")
        os.environ["OPENAI_API_KEY"]=conf.pop("gateway_key")
    from .native import main as run_condition
    with TemporaryDirectory() as temp:
        sys.argv=["native","--manifest","/original/benchmark/manifests/TEST_MANIFEST_V1_0_1.json",
                  "--output",temp,"--framework",conf["framework"],"--scope",conf["scope"],"--seed",str(conf["seed"]),
                  "--task-id",conf["task_id"],"--strategy",conf["strategy"],"--condition",conf["condition"]]
        sys.argv+=(["--model",conf["model"]] if conf["mode"]=="model" else ["--fixture","/input/tape.json"])
        with redirect_stdout(sys.stderr):
            run_condition()
        path=next((Path(temp)/conf["framework"]).glob("*.json"))
        result=json.loads(path.read_text())
    result["native_platform"]={"system":"Linux","architecture":platform.machine(),"python":platform.python_version(),
        "sqlite":sqlite3.sqlite_version,"uid":os.getuid(),"official_base":BASE,"image_id":conf["image_id"],
        "process_isolation":"one fresh container and Python process per condition","openai":metadata.version("openai"),
        "langgraph":metadata.version("langgraph"),"pydantic":metadata.version("pydantic")}
    from .provider import safe_json
    print(safe_json(result))

if __name__=="__main__":main()
