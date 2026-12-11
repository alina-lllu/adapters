"""Drive the authors' scripted plan through the same public tools as the solver."""
import json
import subprocess
from pathlib import Path

def solve(plan, client):
    for step in plan:
        out=subprocess.run([*client,"call",step["tool"],json.dumps(step["args"])],check=True,
                           text=True,stdout=subprocess.PIPE)
        result=json.loads(out.stdout)
        print(json.dumps({"tool":step["tool"],"observation":result}),flush=True)
        if result["status"] == "error":
            break

if __name__=="__main__":
    solve(json.loads(Path(__file__).with_name("reference.json").read_text()),["/usr/local/bin/ub-tool"])
