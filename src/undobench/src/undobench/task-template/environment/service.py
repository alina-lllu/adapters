"""Run one official UndoBench session behind distinct solver and verifier sockets."""
from __future__ import annotations
import argparse
import fcntl
import json
import selectors
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from recoverbench.harness.canonical import (coerce_tool_arguments, format_return_envelope,
    format_user_prompt, get_openai_tools, load_canonical_system_prompt)
from recoverbench.harness.paired_runner import PairedExperimentRunner
from recoverbench.oracle.state_oracle import StateOracle
from recoverbench.recovery_methods import RECOVERY_METHOD_REGISTRY
from recoverbench.schemas.fault import FaultSpec, ExecutionBoundary, Perturbation
from recoverbench.tasks.registry import TaskRegistry

class Session:
    def __init__(self, config):
        task_id, strategy, condition = (config[k] for k in ("task_id","strategy","condition"))
        if strategy not in {"b0","b2","none"} or condition not in {"control","fault"}:
            raise ValueError("Unsupported trial configuration")
        self.strategy, self.condition = strategy, condition
        self.task, self.sandbox, self.proxy = TaskRegistry.load_task(task_id)
        if condition == "control":
            self.fault = FaultSpec(boundary=ExecutionBoundary.NO_FAULT, perturbation=Perturbation.NONE)
        else:
            # The published selector reads only its supplied TaskSpec.
            self.fault = PairedExperimentRunner._get_active_fault_spec(None, self.task)
        self.proxy.injector.configure(self.fault)
        self.proxy.reset()
        self.method = RECOVERY_METHOD_REGISTRY[strategy]() if strategy != "none" else None
        self.wrapped = {}
        for name in self.task.allowed_tools:
            proxied = self.proxy.get_proxied_tool(name)
            self.wrapped[name] = self.method.wrap_tool(name, proxied, self.task) if self.method else proxied
        self.actions, self.cache, self.sealed = [], {}, False
        self.description = dict(task_id=self.task.task_id, objective=self.task.objective,
            allowed_tools=list(self.task.allowed_tools), system_prompt=load_canonical_system_prompt(),
            user_prompt=format_user_prompt(self.task), tools=get_openai_tools(self.task.allowed_tools))

    def public(self, req):
        if req.get("op") == "describe":
            return self.description
        if req.get("op") != "call" or self.sealed:
            raise ValueError("Operation unavailable")
        tool, args, rid = req.get("name"), req.get("arguments"), req.get("request_id")
        if not isinstance(rid, str) or not 1 <= len(rid) <= 128 or not isinstance(args, dict) or not isinstance(tool, str):
            raise ValueError("Invalid tool request")
        fingerprint = json.dumps([tool, args], sort_keys=True)
        if rid in self.cache:
            previous, result = self.cache[rid]
            if previous != fingerprint:
                raise ValueError("Request ID reused with different tool arguments")
            return result
        try:
            if tool not in self.wrapped:
                raise KeyError(f"Tool '{tool}' is not in the allowed tools for this task.")
            payload = self.wrapped[tool](**coerce_tool_arguments(tool, args))
            envelope = format_return_envelope(result=payload)
        except Exception as ex:
            envelope = format_return_envelope(error=ex)
        self.actions.append(dict(name=tool, arguments=args, observation=envelope))
        self.cache[rid] = fingerprint, envelope
        return envelope

    def report(self):
        self.sealed = True
        verdict = StateOracle.evaluate(task=self.task, sandbox=self.sandbox, proxy_registry=self.proxy,
            method_name=self.method.name if self.method else "none", boundary_name=self.fault.boundary.value,
            perturbation_name=self.fault.perturbation.value, agent_succeeded=True, agent_error=None)
        return dict(task_id=self.task.task_id, strategy=self.strategy, condition=self.condition, domain=self.task.domain.value,
            verdict=verdict.model_dump(mode="json"), effect_log=[e.to_dict() for e in self.proxy.effect_log],
            injection_log=self.proxy.injector.injection_log, actions=self.actions)

    def close(self):
        if hasattr(self.sandbox, "cleanup"):
            self.sandbox.cleanup()

def serve(config, sockdir):
    # A crashed process must never silently replace the authoritative trial state.
    with (sockdir / "ownership").open("a+") as owner:
        fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if (sockdir / "started").exists():
            raise RuntimeError("Session has already started in this sandbox")
        session = Session(config)
        with selectors.DefaultSelector() as sel:
            listeners = []
            for role, mode in (("private",0o600), ("public",0o666)):
                path = sockdir / (role + ".sock")
                path.unlink(missing_ok=True)
                listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                listener.bind(str(path))
                path.chmod(mode)
                listener.listen(16)
                sel.register(listener, selectors.EVENT_READ, role)
                listeners.append(listener)
            (sockdir / "started").touch()
            try:
                while True:
                    for key, _ in sel.select():
                        conn, _ = key.fileobj.accept()
                        with conn:
                            try:
                                conn.settimeout(5)
                                with conn.makefile("rb") as f:
                                    line = f.readline(8*1024*1024+1)
                                if not line.endswith(b"\n") or len(line)>8*1024*1024:
                                    raise ValueError("Invalid request frame")
                                req=json.loads(line)
                                if not isinstance(req,dict):
                                    raise ValueError("Invalid request")
                                if key.data=="public":
                                    data=session.public(req)
                                elif req.get("op")=="score":
                                    data=session.report()
                                else:
                                    raise ValueError("Operation unavailable")
                                resp={"data":data}
                            except Exception as exc:
                                resp={"error": "Invalid or unavailable public operation" if key.data=="public" else str(exc)}
                            try:
                                conn.sendall((json.dumps(resp)+"\n").encode())
                            except (OSError, TimeoutError):
                                pass
            finally:
                session.close()
                for listener in listeners:
                    listener.close()

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--config",type=Path,default=Path(__file__).with_name("instance.json"))
    parser.add_argument("--socket-dir",type=Path,default=Path("/run/undobench"))
    options=parser.parse_args()
    serve(json.loads(options.config.read_text()),options.socket_dir)
