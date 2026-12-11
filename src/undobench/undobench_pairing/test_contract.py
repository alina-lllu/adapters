"""Unit regression tests for public routing. The transport here is a test double."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from recoverbench.harness.canonical import format_user_prompt, get_openai_tools, load_canonical_system_prompt

def run_worker(framework, replies, public, response):
    with TemporaryDirectory() as temp:
        tape=Path(temp)/"fixture.json"
        tape.write_text(json.dumps({"tasks":{public["task_id"]:replies}}))
        conf={"framework":framework,"fixture":str(tape),"seed":42,"public":public}
        commands=[]
        process=subprocess.Popen([sys.executable,"-m","undobench_pairing.worker"],stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            def send(obj):
                process.stdin.write(json.dumps(obj)+"\n")
                process.stdin.flush()
            send(conf)
            for line in process.stdout:
                obj=json.loads(line)
                if obj["kind"]=="done":
                    process.stdin.close()
                    assert process.wait(10)==0,process.stderr.read()
                    return commands,obj
                commands.append(obj)
                send({"envelope":response})
            raise RuntimeError(process.stderr.read())
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            process.stdout.close()
            process.stderr.close()

class ContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        task=SimpleNamespace(task_id="fixture-contract",objective="Test the public tool transport.",
                             allowed_tools=["process_subscription_renewal"])
        cls.public={"task_id":task.task_id,"objective":task.objective,"allowed_tools":task.allowed_tools,
                    "tools":get_openai_tools(task.allowed_tools),"system_prompt":load_canonical_system_prompt(),
                    "user_prompt":format_user_prompt(task)}
        cls.response={"status":"error","result":{},"message":"TimeoutError: Request timed out before response was received."}

    def tool(self, idx):
        return {"type":"function","id":f"call-{idx}","function":{"name":"process_subscription_renewal",
                "arguments":json.dumps({"amount_cents":"123","sub_id":"example","plan_id":"example"})}}

    def test_final_turn_and_retries(self):
        tape=[{"role":"assistant","content":None,"tool_calls":[self.tool(i)]} for i in range(6)]
        for framework,expected in [("F1",6),("F2",5)]:
            calls,trace=run_worker(framework,tape,self.public,self.response)
            self.assertEqual(len(calls),expected)
            self.assertEqual(len({c["request_id"] for c in calls}),expected)
            self.assertTrue(all(c["args"]["amount_cents"]==123 for c in calls))
            self.assertEqual(trace["execution"]["agent_outcome"],"AGENT_MAX_TURNS")
            self.assertEqual(trace["execution"]["llm_calls_count"],6)
            self.assertEqual([json.loads(m["content"]) for m in trace["execution"]["messages"] if m["role"]=="tool"],
                             [self.response]*expected)

    def test_multi_call_and_assistant_stop(self):
        tape=[{"role":"assistant","content":None,"tool_calls":[self.tool(1),self.tool(2)]},
              {"role":"assistant","content":"Done."}]
        for framework in ("F1","F2"):
            calls,trace=run_worker(framework,tape,self.public,self.response)
            self.assertEqual(len(calls),2)
            self.assertEqual(trace["execution"]["agent_outcome"],"AGENT_SUCCESS")
            self.assertEqual(trace["execution"]["messages"][-1],{"role":"assistant","content":"Done."})

if __name__=="__main__":
    unittest.main()
