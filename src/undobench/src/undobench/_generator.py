"""Generate Harbor tasks from UndoBench's frozen manifest and executable factories."""
from __future__ import annotations
import gzip
import io
import tarfile
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from string import Template

PIN = "4a25c4fa0f12bb6c79dc6e0e3a8f31deeb6af21e"
COMPOSITE = "42ad17acaf97fcd480b8b152f8fbbc4df98acc54dfadd686c425b826dd69e0d8"
NAME = "undobench-autoadapter"
SPLITS = {"full": ("b0","b2","none"), "parity": ("b0","b2"), "supplement": ("none",)}
TEMPLATE = Path(__file__).resolve().parent/"task-template"

def git(source, *args):
    return subprocess.check_output(["git","-C",str(source),*args])

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def verified_inputs(source):
    if git(source,"rev-parse","HEAD").decode().strip() != PIN:
        raise ValueError(f"Expected UndoBench checkout {PIN}")
    if git(source,"diff","HEAD","--","recoverbench","benchmark","LICENSE","LICENSE-DATA"):
        raise ValueError("Tracked UndoBench source files differ from the pinned revision")
    manifest = json.loads((source/"benchmark/manifests/TEST_MANIFEST_V1_0_1.json").read_text())
    data = manifest["tasks"]
    if len(data) != 12 or len({x["task_id"] for x in data}) != 12 or manifest["benchmark_version"]!="1.0.1":
        raise ValueError("Invalid frozen TEST manifest")
    composite = hashlib.sha256()
    for entry in sorted(data,key=lambda x:x["file_path"]):
        path = source/entry["file_path"]
        if digest(path) != entry["sha256"]:
            raise ValueError(f"Frozen workflow changed: {path}")
        composite.update(path.read_bytes())
    if composite.hexdigest() != COMPOSITE or manifest["composite_test_set_sha256"] != COMPOSITE:
        raise ValueError("Frozen TEST composite digest mismatch")
    methods = json.loads((source/"benchmark/manifests/METHOD_MANIFEST_V1.json").read_text())
    for method in methods["methods"]:
        if method["code"] in {"B0","B2","B5"} and digest(source/method["file_path"]) != method["sha256"]:
            raise ValueError(f"Frozen method changed: {method['code']}")
    for name in ("SYSTEM_PROMPT_V4.txt","TASK_PROMPT_TEMPLATE_V4.txt","CANONICAL_TOOL_SCHEMAS_V4.json"):
        if (source/"benchmark/protocol_v4"/name).read_bytes() != (source/"recoverbench/data"/name).read_bytes():
            raise ValueError(f"Protocol and packaged asset differ: {name}")
    return data

def source_archive(source):
    # Read only pinned tracked blobs. This also works offline with sparse checkouts.
    records = git(source,"ls-tree","-rz",PIN,"--","recoverbench","LICENSE","LICENSE-DATA").split(b"\0")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        for record in records:
            if not record:
                continue
            meta, filename = record.split(b"\t",1)
            mode, kind, expected = meta.split()
            if kind != b"blob" or mode not in (b"100644",b"100755"):
                raise ValueError("Non-file in upstream source")
            data = (source/filename.decode()).read_bytes()
            if hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest().encode() != expected:
                raise ValueError(f"Upstream blob changed: {filename!r}")
            entry = tarfile.TarInfo(filename.decode())
            entry.size,entry.mode,entry.mtime = len(data),int(mode[-3:],8),0
            tf.addfile(entry,io.BytesIO(data))
    return gzip.compress(buf.getvalue(),compresslevel=9,mtime=0)


def dump(path, data):
    path.write_text(json.dumps(data,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")

def generate(source, output, split="full", ids=(), limit=None, overwrite=False, org="undobench-autoadapter"):
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*",org):
        raise ValueError("Invalid organization name")
    if split not in SPLITS or (limit is not None and limit < 1):
        raise ValueError("Invalid split or limit")
    source=Path(source).resolve()
    output=Path(output).resolve()
    entries=verified_inputs(source)
    archive=source_archive(source)
    sys.path.insert(0,str(source))
    from recoverbench.harness.canonical import format_user_prompt, load_canonical_system_prompt
    from recoverbench.tasks.registry import TaskRegistry
    if not Path(sys.modules["recoverbench"].__file__).resolve().is_relative_to(source):
        raise RuntimeError("UndoBench was already imported from a different checkout")
    variants = [(e,s,c,f"{NAME}-{e['task_id'].lower()}-{s}-{c}") for e in entries
                for s in SPLITS[split] for c in ("control","fault")]
    unknown=set(ids)-{v[3] for v in variants}-{v[0]["task_id"] for v in variants}
    if unknown:
        raise ValueError(f"Requested task IDs outside selected split: {sorted(unknown)}")
    selected=[v for v in variants if not ids or v[3] in ids or v[0]["task_id"] in ids][:limit]
    output.mkdir(parents=True,exist_ok=True)
    existing={x.name for x in output.iterdir() if x.is_dir() and (x/"task.toml").exists()}
    targets={v[3] for v in selected}
    if existing-targets:
        raise ValueError("Output contains tasks outside this selection. Use an empty directory to retain split counts.")
    if not overwrite and any((output/x).exists() for x in targets):
        raise FileExistsError("A generated target already exists. Use --overwrite to regenerate.")
    rows=[]
    for entry, strategy, condition, folder in selected:
        task_id=entry["task_id"]
        spec,sandbox,_=TaskRegistry.load_task(task_id)
        try:
            path=output/folder
            if path.exists():
                old=path/"task.toml"
                if path.is_symlink() or not old.is_file() or tomllib.loads(old.read_text()).get("task",{}).get("name")!=f"{org}/{folder}":
                    raise ValueError(f"Refusing to replace unrecognized task directory {path}")
                shutil.rmtree(path)
            shutil.copytree(TEMPLATE,path,ignore=shutil.ignore_patterns("__pycache__","*.pyc"))
            fields=dict(name=f"{org}/{folder}",task_id=task_id,strategy=strategy,condition=condition,domain=entry["domain"])
            (path/"task.toml").write_text(Template((TEMPLATE/"task.toml").read_text()).substitute(fields))
            (path/"instruction.md").write_text(Template((TEMPLATE/"instruction.md").read_text()).substitute(
                user_prompt=format_user_prompt(spec),system_prompt=load_canonical_system_prompt()))
            dump(path/"environment/instance.json",{k:fields[k] for k in ("task_id","strategy","condition")})
            (path/"environment/upstream.tar.gz").write_bytes(archive)
            dump(path/"solution/reference.json",[{"tool":x.tool,"args":x.args} for x in spec.scripted_plan])
            rows.append(fields)
        finally:
            if hasattr(sandbox,"cleanup"):
                sandbox.cleanup()
    return rows
