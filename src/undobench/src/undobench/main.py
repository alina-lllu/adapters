"""UndoBench dataset generator."""
import argparse
import os
from pathlib import Path
from ._generator import NAME, SPLITS, dump
from .adapter import UndoBenchAdapter

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",type=Path,default=os.environ.get("UNDOBENCH_SOURCE"), help="Pinned author checkout (or set UNDOBENCH_SOURCE).")
    p.add_argument("--output-dir",type=Path,default=Path("../../datasets")/NAME)
    p.add_argument("--limit",type=int)
    p.add_argument("--overwrite",action="store_true")
    p.add_argument("--task-ids",nargs="+",default=[],help="Workflow IDs or exact generated IDs (space or comma separated).")
    p.add_argument("--split",choices=list(SPLITS),default="full")
    p.add_argument("--organization",default=NAME)
    p.add_argument("--manifest",type=Path,help="Optional JSON manifest output outside the dataset directory")
    args=p.parse_args()
    if args.source is None:
        p.error("Supply --source or set UNDOBENCH_SOURCE to the pinned author checkout")
    ids=[i for token in args.task_ids for i in token.split(",") if i]
    rows=UndoBenchAdapter(args.source,args.output_dir,args.split,ids,args.limit,args.overwrite,args.organization).run()
    if args.manifest:
        args.manifest.parent.mkdir(parents=True,exist_ok=True)
        dump(args.manifest,rows)
    print(f"Generated {len(rows)} condition tasks in {args.output_dir.resolve()}")

def register_dataset(output, organization, rows):
    from harbor.models.dataset.manifest import DatasetInfo, DatasetManifest, DatasetTaskRef
    from harbor.models.task.task import Task
    from harbor.publisher.packager import Packager
    refs=[]
    for row in rows:
        path=Path(output)/row["name"].split("/",1)[1]
        task=Task(path)
        if task.name!=row["name"]:
            raise ValueError(f"Generated task name mismatch for {path}")
        digest,_=Packager.compute_content_hash(path)
        refs.append(DatasetTaskRef(name=task.name,digest=f"sha256:{digest}"))
    meta=DatasetInfo(name=f"{organization}/{NAME}",
        description="Frozen UndoBench v1.0.1 TEST workflows with B0, B2 and an unwrapped supplement.",
        authors=[{"name":x} for x in ("Dolly Sah","Tanmay Sah","Harshul Jain","Tanya Sah")])
    manifest=DatasetManifest(dataset=meta,tasks=refs)
    (Path(output)/"dataset.toml").write_text(manifest.to_toml())

if __name__=="__main__":
    main()
