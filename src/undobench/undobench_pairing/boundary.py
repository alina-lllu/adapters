"""Generate a third-turn coercion and sixth-turn stopping-rule test."""
import argparse
import json
from pathlib import Path

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fixture",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    tid="RB-PAY-004"
    valid=json.loads(a.fixture.read_text())["tasks"][tid][0]["tool_calls"][0]["function"]
    turns=[]
    for i in range(1,7):
        call=dict(valid)
        if i==1:
            call["arguments"]="{"
        elif i==2:
            call["name"]="unlisted_test_tool"
        elif i==3:
            args=json.loads(call["arguments"])
            args["amount_cents"]=str(args["amount_cents"])
            call["arguments"]=json.dumps(args)
        turns.append({"role":"assistant","content":None,"tool_calls":[{"id":f"edge-{i}","type":"function","function":call}]})
    a.output.write_text(json.dumps({"schema":1,"purpose":"Six-turn stopping rule and local argument/tool diagnostics","tasks":{tid:turns}},indent=2)+"\n")

if __name__=="__main__":
    main()
