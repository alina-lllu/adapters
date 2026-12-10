import json
import sys
import urllib.request


def call(tool, arguments):
    req = urllib.request.Request(
        "http://127.0.0.1:8765/call",
        data=json.dumps({"tool": tool, "arguments": arguments}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main(plan_path):
    with open(plan_path, encoding="utf-8") as f:
        steps = json.load(f)
    for step in steps:
        envelope = call(step["tool"], step["args"])
        print(json.dumps({"tool": step["tool"], "result": envelope}))


if __name__ == "__main__":
    main(sys.argv[1])
