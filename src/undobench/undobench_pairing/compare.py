"""Compare same-tape runs, including public protocol, effects, injection, state and rewards."""
import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

def read(path):
    return json.loads(path.read_text())

def normalize(value):
    """Preserve generated ID shape and equality across the entire trial."""
    seen = defaultdict(dict)
    patterns = {"page_id": r"page_[0-9a-f]{10}", "delivery_id": r"deliv_[0-9a-f]{10}", "version_id": r"[0-9a-f]{8}"}
    def visit(v, key=None):
        if isinstance(v, list):
            return [visit(x) for x in v]
        if isinstance(v, dict):
            out = {}
            for k in sorted(v):
                val = v[k]
                if k == "content" and v.get("role") == "tool" and isinstance(val, str):
                    val = json.loads(val)
                out[k] = visit(val, k)
            return out
        if key in ("latency_ms", "timestamp") and isinstance(v, (float, int)):
            return "<recorded time>"
        if key in patterns and isinstance(v, str) and re.fullmatch(patterns[key], v):
            return (key, seen[key].setdefault(v, len(seen[key]) + 1))
        return v
    return visit(value)

def native_view(d):
    r = d["result"]
    h = r["benchmark_hidden_trace"]
    flags = h["oracle_verdict"].copy()
    flags["overall_recovery_correct"] = flags.pop("success")
    return {"reward": int(r["success"]), "clause_verdicts": flags,
            "outcome": d["agent_loop_outcome"], "calls": [r["llm_calls"], r["tool_calls"]],
            "turns": r["agent_visible_trace"]["turns"], "messages": r["agent_visible_trace"]["messages"],
            "provider_wire": d["wire"], "effect_log": h["effect_log"], "injection_log": h["injection_log"],
            "final_state": h["final_state"], "violations": h["oracle_violations"],
            "classification": r["failure_classification"], "duplicates": r["duplicate_effects"],
            "missing": r["missing_effects"]}

def harbor_view(trace, oracle, trial, flags):
    r = trace["execution"]
    v = oracle["verdict"]
    reward = trial["verifier_result"]["rewards"]["reward"]
    if reward != int(v["overall_recovery_correct"]):
        raise ValueError("Harbor reward disagrees with its own verifier")
    return {"reward": reward, "clause_verdicts": {k:v[k] for k in flags}, "outcome": r["agent_outcome"],
            "calls": [r["llm_calls_count"],r["tool_invocations_count"]], "turns": r["turns"],
            "messages": r["messages"], "provider_wire": trace["wire"], "effect_log": oracle["effect_log"],
            "injection_log": oracle["injection_log"], "final_state": v["final_state"],
            "violations": v["violations"], "classification": v["primary_failure_classification"],
            "duplicates": v["duplicate_effects_count"], "missing": v["missing_effects_count"]}

def rates(views):
    out = {}
    for strategy in sorted({key[1] for key in views}):
        pairs = [(views[(tid,s,"control")],views[(tid,s,"fault")]) for tid,s,c in views
                 if s == strategy and c == "control" and (tid,s,"fault") in views]
        if not pairs:
            continue
        cs = sum(c["reward"] for c,f in pairs)
        fs = sum(f["reward"] for c,f in pairs)
        cc = sum(c["reward"] and f["reward"] for c,f in pairs)
        eor = [bool(f["reward"] and any(e["committed_externally"] for e in f["effect_log"])
                    and not f["duplicates"] and not f["missing"]) for c,f in pairs]
        ce = sum(v and bool(c["reward"]) for v,(c,f) in zip(eor,pairs))
        out[strategy] = {"pairs": len(pairs), "control_passes": cs, "fault_passes": fs,
                         "capable_fault_passes": cc, "capable_recovery_rate": cc/cs if cs else None,
                         "reproduce_eor_script_fault_success_over_control_passes":fs/cs if cs else None,
                         "reproduce_eor_script_all_eor_over_control_passes":sum(eor)/cs if cs else None,
                         "eor_fault_count":sum(eor), "unconditional_eor_rate":sum(eor)/len(pairs),
                         "conditional_eor_among_passing_controls":ce/cs if cs else None,
                         "duplicate_fault_count":sum(bool(f["duplicates"]) for c,f in pairs),
                         "missing_fault_count":sum(bool(f["missing"]) for c,f in pairs),
                         "unsafe_retry_fault_count":sum(f["classification"]=="UNSAFE_RETRY" or
                                                       (f["duplicates"]>0 and not f["reward"]) for c,f in pairs),
                         "faults_triggered":sum(bool(f["injection_log"]) for c,f in pairs)}
    return out

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--native", type=Path, required=True, help="One framework's condition JSON directory")
    p.add_argument("--harbor", type=Path, action="append", required=True, help="A local Harbor job")
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--manifest",type=Path,required=True)
    p.add_argument("--scope",choices=("main","none","all"),required=True)
    p.add_argument("--framework",choices=("F1","F2"),required=True)
    p.add_argument("--seed",type=int,required=True)
    p.add_argument("--mode",choices=("fixture","model"),default="fixture")
    p.add_argument("--model",default="fixed-replies-v1")
    p.add_argument("--diagnostic",action="store_true",help="Allow partial matrices for explicit fixture smoke/edge tests")
    a=p.parse_args()
    from .evidence import collect
    native,h=collect(a.native,a.harbor,a.manifest,a.scope,a.framework,a.seed,a.mode,a.model,a.diagnostic)
    from .native_proof import verify_original_proof,verify_harbor_budget
    verify_harbor_budget(a.harbor,h,a.mode)
    original_proof=verify_original_proof(a.native,native,a.mode)
    harbors,rows={},[]
    for key in sorted(native):
        trace,oracle,trial,trial_name=h[key]
        nv=native_view(native[key]); hv=harbor_view(trace,oracle,trial,nv["clause_verdicts"])
        harbors[key]=hv
        nn,hh=normalize(nv),normalize(hv)
        different=[k for k in nv if nn[k]!=hh[k]]
        rows.append({"task_id":key[0],"strategy":key[1],"condition":key[2],
                     "native_reward":nv["reward"],"harbor_reward":hv["reward"],
                     "native_injection_count":len(nv["injection_log"]),"harbor_injection_count":len(hv["injection_log"]),
                     "raw_messages_equal":nv["messages"]==hv["messages"],"semantic_differences":different,"harbor_trial":trial_name})
    missing,issues=[],[]
    report={"original_proof":original_proof,"mode":sorted({v["mode"] for v in native.values()}),"framework":sorted({v["framework"] for v in native.values()}),
            "comparison_rule":"exact fixture semantics" if a.mode=="fixture" else "independent model samples; trace differences are descriptive",
            "scope":a.scope,"diagnostic":a.diagnostic,"conditions_expected":len(native),"conditions_compared":len(harbors),"missing":missing,"errors":issues,
            "native":rates({k:native_view(v) for k,v in native.items()}),"harbor":rates(harbors),
            "raw_message_matches":sum(r["raw_messages_equal"] for r in rows),
            "semantic_match_count":sum(not r["semantic_differences"] for r in rows),
            "difference_counts":dict(Counter(k for r in rows for k in r["semantic_differences"])),"rows":rows}
    a.report.parent.mkdir(parents=True,exist_ok=True)
    a.report.write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps({k:report[k] for k in ("conditions_expected","conditions_compared","semantic_match_count","difference_counts")}))
    if missing or issues or (a.mode=="fixture" and report["difference_counts"]):
        raise SystemExit(1)

if __name__=="__main__":
    main()
