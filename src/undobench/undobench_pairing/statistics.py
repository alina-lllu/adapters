"""Aggregate independent sampled model trajectories across matched seeds."""
import argparse
from collections import defaultdict
import json
from math import sqrt
from pathlib import Path
from statistics import mean,stdev
from .evidence import collect,SOURCE

def count(v):
    if type(v) is not int or v<0: raise ValueError("Invalid oracle count")
    return v

def committed(events):
    if any(type(e["committed_externally"]) is not bool for e in events):
        raise ValueError("Invalid committed flag")
    return sum(e["committed_externally"] for e in events)

def rates(rows):
    items = list(rows)
    n = len(items)
    if not n:
        raise ValueError("Empty paired group")
    d = sum(x["control"] for x in items)
    f = sum(x["fault"] for x in items)
    r = sum(x["control"] and x["fault"] for x in items)
    exact = [x for x in items if x["fault"] and x["duplicate"] == x["missing"] == 0]
    main_exact = [x for x in exact if x["committed"] > 0]
    k = len(main_exact)
    ck = sum(x["control"] for x in main_exact)
    def ratio(a, b):
        return a / b if b else None
    return dict(counts=dict(pairs=n, control_pass=d, fault_pass=f, both_pass=r,
                            fault_only=f-r, control_only=d-r, eor_wire_pass=k,
                            eor_wire_and_control=ck),
                paper=dict(control=d/n, rsr=f/n, crsr=ratio(r, d),
                           eor_uncond=k/n, eor_cond=ratio(ck, d),
                           der=sum(x["duplicate"] > 0 for x in items)/n,
                           mer=sum(x["missing"] > 0 for x in items)/n,
                           urr=sum(x["outcome"] == "UNSAFE_RETRY" or
                                   (x["duplicate"] > 0 and not x["fault"]) for x in items)/n),
                # These literal archive script ratios omit the CONTROL mask.
                # Preserve their names separately, even when numerically equal.
                archive_script_ratios=dict(all_fault_over_control=ratio(f, d),
                                           all_wire_eor_over_control=ratio(k, d)),
                contemporary_audit=dict(eor_uncond=len(exact)/n,
                                        eor_cond=ratio(sum(x["control"] for x in exact), d),
                                        crsr=ratio(r, d)))


def summarize(original,harbor):
    sides={}
    for side,seq in (("original",original),("harbor",harbor)):
        defined=bool(seq) and all(v is not None for v in seq)
        sides[side]={"runs":seq,"mean":mean(seq) if defined else None,
                     "sample_sem":stdev(seq)/sqrt(len(seq)) if defined and len(seq)>1 else None,
                     "observed_range":[min(seq),max(seq)] if defined else None}
    a,b=sides["original"],sides["harbor"]
    overlap=None
    if len(original)>=2 and len(harbor)>=2 and a["observed_range"] is not None and b["observed_range"] is not None:
        overlap=max(original)>=min(harbor) and max(harbor)>=min(original)
    sides.update({"harbor_minus_original_mean":b["mean"]-a["mean"] if None not in (a["mean"],b["mean"]) else None,
                  "observed_ranges_overlap":overlap})
    return sides

def run_comparison(manifest,scope,framework,model,runs,mode="model",expected_native_image=None):
    if not runs: raise ValueError("At least one explicit run is required")
    seen=set(); report=[]; all_values=defaultdict(lambda:defaultdict(list)); gateway=None; served_model=None; image_id=None
    for seed,nat,job in runs:
        if seed in seen: raise ValueError("Duplicate seed")
        seen.add(seed)
        n,h=collect(nat,[job],manifest,scope,framework,seed,mode,model,expected_native_image=expected_native_image)
        from .native_proof import verify_original_proof,verify_harbor_budget
        verify_harbor_budget([job],h,mode)
        original_proof=verify_original_proof(nat,n,mode)
        if mode=="model":
            ids={row["native_platform"]["image_id"] for row in n.values()}
            if len(ids)!=1 or (image_id and ids!={image_id}): raise ValueError("Native worker image changed between runs")
            image_id=next(iter(ids))
        gateways={json.dumps(d.get("gateway"),sort_keys=True) for d in n.values()}
        if len(gateways)!=1 or (gateway and gateways!={gateway}): raise ValueError("Gateway changed across conditions or runs")
        gateway=next(iter(gateways))
        ids={e["response"].get("model") for d in n.values() for e in d["wire"] if "response" in e}
        if len(ids)!=1 or (served_model and ids!={served_model}): raise ValueError("Served model changed between runs")
        served_model=next(iter(ids))

        one={"seed":seed,"original_proof":original_proof}
        for side in ("original","harbor"):
            rows={}
            for task,strategy,condition in n:
                if condition!="control": continue
                ck=(task,strategy,"control"); fk=(task,strategy,"fault")
                if side=="original":
                    ctrl=n[ck]["result"]; fault=n[fk]["result"]
                    row={"control":ctrl["success"],"fault":fault["success"],"outcome":fault["recovery_outcome"],
                         "duplicate":count(fault["duplicate_effects"]),"missing":count(fault["missing_effects"]),
                         "committed":committed(fault["benchmark_hidden_trace"]["effect_log"])}
                else:
                    ctrl=h[ck][1]["verdict"];f=h[fk][1];fault=f["verdict"]
                    row={"control":ctrl["overall_recovery_correct"],"fault":fault["overall_recovery_correct"],
                         "outcome":"SUCCESS" if fault["overall_recovery_correct"] else fault["primary_failure_classification"] or "RECOVERY_FAILURE",
                         "duplicate":count(fault["duplicate_effects_count"]),"missing":count(fault["missing_effects_count"]),
                         "committed":committed(f["effect_log"])}
                rows[(task,strategy)]=row
            groups={}
            for group in sorted({k[1] for k in rows}|{"all"}):
                groups[group]=rates(v for k,v in rows.items() if group=="all" or k[1]==group)
                for family in ("paper","archive_script_ratios","contemporary_audit"):
                    for metric,v in groups[group][family].items():
                        all_values[(group,family,metric)][side].append(v)
            one[side]=groups
        report.append(one)
    summary={}
    for (group,family,metric),v in all_values.items():
        summary.setdefault(group,{}).setdefault(family,{})[metric]=summarize(v["original"],v["harbor"])
    return {"source_revision":SOURCE,"manifest":"TEST_MANIFEST_V1_0_1.json","scope":scope,
            "framework":framework,"model":model,"served_model":served_model,"mode":mode,"gateway":json.loads(gateway),
            "criterion":"Overlap of observed per-side run minima and maxima. Mean ± sample SEM is for display.",
            "original_worker_image_id":image_id,"units":"fractions","minimum_repeats_for_decision":2,"runs":report,"summary":summary}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest",type=Path,required=True)
    p.add_argument("--scope",choices=("main","none"),required=True)
    p.add_argument("--framework",choices=("F1","F2"),required=True)
    p.add_argument("--model",required=True)
    p.add_argument("--mode",choices=("model","fixture"),default="model")
    p.add_argument("--run",nargs=3,action="append",required=True,metavar=("SEED","NATIVE_FRAMEWORK_DIR","HARBOR_JOB_DIR"))
    p.add_argument("--expected-native-image",help="Explicit immutable Linux worker image ID")
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    result=run_comparison(a.manifest,a.scope,a.framework,a.model,[(int(s),Path(n),Path(h)) for s,n,h in a.run],a.mode,a.expected_native_image)
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    print("Summarized",len(a.run),"matched runs in",a.output)

if __name__=="__main__":
    main()
