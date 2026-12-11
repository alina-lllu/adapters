"""Extract the two archived assistant replies for the independent SQLite diagnostic."""
import argparse
import hashlib
import json
from pathlib import Path

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--upstream",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    data=(a.upstream/"results/rb3c_test_raw.jsonl").read_bytes()
    line=data.splitlines(keepends=True)[246]
    if (hashlib.sha256(data).hexdigest(),hashlib.sha256(line).hexdigest()) != (
        "1016768449aae019484130b23fda33456861abeb161a5f8dfbeb16e9e5e9f882",
        "7f2ef66830f0e91a99b2efdc3ddde24e3a831a8c6e1c25b8c189d14887e135db"):
        raise ValueError("Author archive or selected row differs from the pinned revision")
    row=json.loads(line);v=row["verdict"]
    if (v["task_id"],v["framework_code"],v["recovery_code"])!=("RB-DB-004","F1","B0"):
        raise ValueError("Unexpected archived condition")
    messages=[m for m in row["fault_agent_visible"]["messages"] if m["role"]=="assistant"]
    a.output.write_text(json.dumps({"schema":1,"purpose":"Author-recorded replies from rb3c_test_raw.jsonl line 247 fault; offline replay",
                                   "tasks":{v["task_id"]:messages}},indent=2)+"\n")

if __name__=="__main__":main()
