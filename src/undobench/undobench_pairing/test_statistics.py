"""Offline SYNTHETIC statistics regression. Invented outcomes are not model scores."""
import copy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from .evidence import FRAMEWORKS,keys_for_manifest,collect,digest_table,SOURCE,MANIFEST_SHA256
from .statistics import run_comparison,summarize

MODEL="synthetic-statistics-test"
GW={"origin":"https://example.invalid","route_sha256":"synthetic-test-only"}
def dump(p,obj):
    p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(obj))
def synthetic(root,manifest,scope,seed,model=MODEL):
    native=root/"native";job=root/"job"
    ag={"import_path":"undobench_pairing.harbor_agent:UndoBenchAgent","model_name":model,"kwargs":{"framework":"F1","seed":seed}}
    from .linux_condition import BASE
    plat={"system":"Linux","architecture":"aarch64","python":"3.12.16","sqlite":"3.40.1","uid":999,
          "openai":"3.66.0","langgraph":"1.2.11","pydantic":"2.12.5","official_base":BASE,"process_isolation":"one fresh container and Python process per condition","image_id":"sha256:"+"2"*64}
    from .attestation import worker_files
    import hashlib
    worker={**worker_files(),"python":"3.12.16","openai":"3.66.0","langgraph":"1.2.11","pydantic":"2.12.5","platform":"Darwin","architecture":"arm64","sqlite":"3.54.1"}
    controller=hashlib.sha256(Path(__file__).with_name("harbor_agent.py").read_bytes()).hexdigest()
    revision={"source_revision":SOURCE,"manifest_sha256":MANIFEST_SHA256}; table=digest_table()
    planned=[]; keys=sorted(keys_for_manifest(manifest,scope))
    for i,k in enumerate(keys):
        tid,s,c=k; suffix="-".join(k).lower(); task="undobench-autoadapter-"+suffix
        planned.append({"path":"/synthetic/"+task})
        nr=(i+seed)%4!=0; hr=i%3!=0
        wire=[{"request":{"model":model,"seed":seed,"temperature":0.2,"top_p":1.0,"max_tokens":512},
               "response":{"synthetic":True,"model":model}}]
        eff=[{"committed_externally":True}]
        native_record={"native_platform":plat,"task_id":tid,"framework":"F1","mode":"model","seed":seed,"model":model,"gateway":GW,
                       "strategy":s,"condition":c,"wire":wire,"scope":scope,"revision":revision,"task_digest":table[task]["content_digest"],"agent_loop_outcome":"AGENT_SUCCESS",
                       "result":{"success":nr,"recovery_outcome":"SUCCESS" if nr else "RECOVERY_FAILURE",
                       "duplicate_effects":0,"missing_effects":0 if nr else 1,"failure_classification":None,
                       "llm_calls":1,"tool_calls":1,"agent_visible_trace":{"turns":[],"messages":[{"role":"assistant","content":"Native synthetic reply."}]},
                       "benchmark_hidden_trace":{"oracle_verdict":{"success":nr},"effect_log":eff,
                       "injection_log":[],"final_state":{},"oracle_violations":[]}}}
        from .native_proof import DRIVER,LAUNCHER,DISPATCH_GUARD
        cid=hashlib.sha256((suffix+str(seed)).encode()).hexdigest()
        dirs=["/native/condition.py","/original"]
        native_record.update(original_inputs={"driver_sha256":DRIVER,"author_blob_count":109,"no_adapter_modules_loaded":True,"stdin_only_gateway":True,"fixture_sha256":None},
            original_provenance={"schema":1,"container_id":cid,"driver_sha256":DRIVER,"launcher_sha256":LAUNCHER,"source_revision":SOURCE,"manifest_sha256":MANIFEST_SHA256,"verified_author_blob_count":109,"all_bind_read_only":True,"bind_targets":dirs,"entrypoint":["/usr/local/bin/python"],"network_mode":"bridge","read_only_root":True,"no_adapter_modules_loaded":True,"stdin_only_gateway":True,"gateway_in_config":False},
            comparison_binding="Added by the host after independent original scoring")
        ident={f:native_record[f] for f in ("task_id","strategy","condition","framework","scope","model","seed")}
        native_record["original_provenance"]["model_dispatch"]={"command_identity":ident,"expected_identity":ident,
            "safe_config_cmd":["-I","/native/condition.py","--framework","F1","--task-id",tid,"--strategy",s,"--condition",c,"--seed",str(seed),"--scope",scope,"--image-id",plat["image_id"],"--model",model],
            "dispatch_guard_sha256":DISPATCH_GUARD,"validated_before_start":True,"container_id":cid,
            "execution_boundary":{"timeout_sec":1800,"start_event":"before docker start --attach --interactive",
            "stop_event":"attached worker process exit","outcome":"completed","start_monotonic_ns":1000,"end_monotonic_ns":2000}}
        dump(root/"dispatch/F1"/(suffix+".json"),native_record["original_provenance"]["model_dispatch"])
        dump(root/"audit/F1"/(suffix+".json"),{"container_id":cid,"image_id":plat["image_id"],"uid":"999:999","network":"bridge","entrypoint":["/usr/local/bin/python"],"read_only_root":True,"gateway_in_config":False,"memory_bytes":1073741824,"nano_cpus":1000000000,"cap_drop":["ALL"],"security_opt":["no-new-privileges"],"binds":{"/native/condition.py":["/synthetic-release/original_parity/condition.py",False],"/original":["/synthetic-original",False]}})
        dump(native/(suffix+".json"),native_record)
        trial=job/("trial-"+suffix)
        dump(trial/"lock.json",{"task":{"name":task,"digest":table[task]["content_digest"]}})
        dump(trial/"result.json",{"task_checksum":table[task]["legacy_task_checksum"],"task_name":"namespace/"+task,"config":{"task":planned[-1],"agent":ag},
             "exception_info":None,"verifier_result":{"rewards":{"reward":int(hr)}}})
        dump(trial/"verifier/verdict.json",{"task_id":tid,"strategy":s,"condition":c,"actions":[],"effect_log":eff,
             "injection_log":[],"verdict":{"overall_recovery_correct":hr,"duplicate_effects_count":0,
             "missing_effects_count":0 if hr else 1,"primary_failure_classification":None,"final_state":{},"violations":[]}})
        dump(trial/"agent/undobench_trace.json",{"task_id":tid,"framework":"F1","mode":"model","seed":seed,
             "model":model,"gateway":GW,"wire":wire,"revision":revision,"scope":scope,
             "model_worker":worker,"controller_sha256":controller,"sandbox_platform":{f:plat[f] for f in ("system","architecture","python","sqlite")},"execution":{"task_id":tid,"framework_id":FRAMEWORKS["F1"],"model_id":model,"error":None,
             "agent_outcome":"AGENT_SUCCESS","llm_calls_count":1,"tool_invocations_count":1,"turns":[],
             "messages":[{"role":"assistant","content":"Independent synthetic reply."}]}})
        (trial/"agent/public_calls.jsonl").write_text("")
    dump(job/"config.json",{"agents":[ag],"n_samples":1,"tasks":planned})
    return native,job

class SyntheticStatistics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest=Path(os.environ["UNDOBENCH_TEST_MANIFEST"])

    def test_scope_and_errors(self):
        with TemporaryDirectory() as tmp:
            for scope,nconds in (("main",48),("none",24)):
                n,h=synthetic(Path(tmp)/scope,self.manifest,scope,11)
                args=(n,[h],self.manifest,scope,"F1",11,"model",MODEL)
                self.assertEqual(len(collect(*args)[0]),nconds)
                rec=next(n.glob("*.json")); orig=rec.read_text()
                for field,bad in (("native_platform",{"system":"Darwin"}),("revision",{"source_revision":"wrong","manifest_sha256":MANIFEST_SHA256}),("task_digest","sha256:wrong"),("scope","unexpected"),("model","wrong"),("seed",99),("gateway",{"origin":"https://wrong.invalid"})):
                    obj=json.loads(orig);obj[field]=bad;dump(rec,obj)
                    with self.assertRaises(ValueError): collect(*args)
                rec.write_text(orig);dup=n/"duplicate.json";dup.write_text(orig)
                with self.assertRaises(ValueError): collect(*args)
                dup.unlink();rec.unlink()
                with self.assertRaises(ValueError): collect(*args)
                rec.write_text(orig)
                cfg=h/"config.json";org=cfg.read_text()
                for change in ("duplicate","drop"):
                    d=json.loads(org)
                    if change=="drop": d["tasks"].pop()
                    else: d["tasks"].append(d["tasks"][0])
                    dump(cfg,d)
                    with self.assertRaises(ValueError): collect(*args)
                cfg.write_text(org)
                tr=next(h.glob("*/agent/undobench_trace.json")); saved=tr.read_text()
                for field in ("python","openai","langgraph","pydantic","sha256","platform","sqlite","architecture"):
                    obj=json.loads(saved);obj["model_worker"][field]="mismatch";dump(tr,obj)
                    with self.assertRaises(ValueError): collect(*args)
                for mod in json.loads(saved)["model_worker"]["files"]:
                    obj=json.loads(saved);obj["model_worker"]["files"][mod]="bad";dump(tr,obj)
                    with self.assertRaises(ValueError): collect(*args)
                obj=json.loads(saved);obj["controller_sha256"]="bad";dump(tr,obj)
                with self.assertRaises(ValueError): collect(*args)
                tr.write_text(saved)
                lock=next(h.glob("*/lock.json")); old_lock=lock.read_text(); bad=json.loads(old_lock)
                bad["task"]["digest"]="sha256:wrong";dump(lock,bad)
                with self.assertRaises(ValueError): collect(*args)
                lock.write_text(old_lock)
                altered=Path(tmp)/"same-but-wrong-manifest.json";altered.write_bytes(self.manifest.read_bytes()+b" ")
                with self.assertRaises(ValueError): collect(n,[h],altered,scope,"F1",11,"model",MODEL)
                trial=next(h.glob("*/result.json"));trial.unlink()
                with self.assertRaises(ValueError): collect(*args)

    def test_independent_model_outcomes_and_multiple_seeds(self):
        with TemporaryDirectory() as tmp:
            runs=[]
            for seed in (1,2,3):
                n,h=synthetic(Path(tmp)/str(seed),self.manifest,"none",seed)
                runs.append((seed,n,h))
            report=run_comparison(self.manifest,"none","F1",MODEL,runs)
            metric=report["summary"]["all"]["paper"]["rsr"]
            self.assertNotEqual(metric["original"]["runs"],metric["harbor"]["runs"])
            self.assertIsNotNone(metric["observed_ranges_overlap"])
            self.assertEqual(len(report["runs"]),3)
            with self.assertRaises(ValueError):run_comparison(self.manifest,"none","F1",MODEL,[runs[0],runs[0]])
            from .compare import main
            with patch("sys.argv",["compare","--native",str(n),"--harbor",str(h),"--framework","F1","--scope","none",
                        "--manifest",str(self.manifest),"--seed","3","--mode","model","--model",MODEL,"--report",tmp+"/single.json"]):
                main()
            one=json.loads(Path(tmp,"single.json").read_text())
            self.assertEqual(one["conditions_compared"],24)
            self.assertEqual(one["difference_counts"]["messages"],24)

    def test_model_requires_independent_origin_and_real_mounts(self):
        from .native_proof import verify_original_proof
        with TemporaryDirectory() as tmp:
            n,h=synthetic(Path(tmp),self.manifest,"none",42)
            def verify():
                rows,_=collect(n,[h],self.manifest,"none","F1",42,"model",MODEL)
                return verify_original_proof(n,rows,"model")
            self.assertTrue(verify()["formal_original"])
            from .native_proof import verify_harbor_budget
            _,observed=collect(n,[h],self.manifest,"none","F1",42,"model",MODEL)
            verify_harbor_budget([h],observed,"model")
            cfgfile=h/"config.json"; savedcfg=cfgfile.read_text()
            for name in ("override_timeout_sec","max_timeout_sec","agent_timeout_multiplier","timeout_multiplier"):
                changed=json.loads(savedcfg)
                if name.endswith("_sec"):changed["agents"][0][name]=600
                else:changed[name]=1/3
                dump(cfgfile,changed)
                with self.assertRaises(ValueError):verify_harbor_budget([h],observed,"model")
            cfgfile.write_text(savedcfg)
            first=next(iter(observed.values()))[2]["config"]
            first["agent"]["max_timeout_sec"]=600
            with self.assertRaises(ValueError):verify_harbor_budget([h],observed,"model")
            first["agent"].pop("max_timeout_sec")

            from .native_proof import HARBOR_RELEASE
            for module in HARBOR_RELEASE:
                with patch.dict(HARBOR_RELEASE,{module:"different-from-installed-module"}),self.assertRaises(ValueError):
                    verify()
            rec=next(n.glob("*.json"));orig=rec.read_text()
            for field in ("driver_sha256","launcher_sha256","source_revision","manifest_sha256","bind_targets","stdin_only_gateway","read_only_root"):
                d=json.loads(orig);d["original_provenance"][field]="wrong";dump(rec,d)
                with self.assertRaises(ValueError):verify()
            for field in ("expected_identity","command_identity","safe_config_cmd","dispatch_guard_sha256","validated_before_start","container_id"):
                d=json.loads(orig);d["original_provenance"]["model_dispatch"][field]="wrong";dump(rec,d)
                with self.assertRaises(ValueError):verify()
            d=json.loads(orig);d.pop("original_provenance");dump(rec,d)
            with self.assertRaises(ValueError):verify()
            rec.write_text(orig)
            dispatch=Path(tmp)/"dispatch/F1"/rec.name;previous=dispatch.read_text()
            dispatch.unlink()
            with self.assertRaises(ValueError):verify()
            dump(dispatch,{"synthetic_case":"old dispatch overwritten"})
            with self.assertRaises(ValueError):verify()
            dispatch.write_text(previous)
            for field,value in (("timeout_sec",600),("outcome","timeout"),("start_monotonic_ns",3000),("stop_event","unknown")):
                bad=json.loads(orig);bad["original_provenance"]["model_dispatch"]["execution_boundary"][field]=value
                dump(rec,bad);dump(dispatch,bad["original_provenance"]["model_dispatch"])
                with self.assertRaises(ValueError):verify()
            rec.write_text(orig);dispatch.write_text(previous)
            audit=Path(tmp)/"audit/F1"/rec.name;old=audit.read_text()
            for err in ("rw","extra","uid","network","key"):
                d=json.loads(old)
                if err=="rw":d["binds"]["/original"][1]=True
                if err=="extra":d["binds"]["/task"]=["/synthetic-dataset",False]
                if err=="uid":d["uid"]="0:0"
                if err=="network":d["network"]="host"
                if err=="key":d["gateway_in_config"]=True
                dump(audit,d)
                with self.assertRaises(ValueError):verify()

    def test_observed_ranges_are_the_matching_rule(self):
        v=summarize([0,0,0.6],[0.6,1,1])
        self.assertTrue(v["observed_ranges_overlap"])
        self.assertLess(v["original"]["mean"]+v["original"]["sample_sem"],v["harbor"]["mean"]-v["harbor"]["sample_sem"])
        self.assertIsNone(summarize([0],[0])["observed_ranges_overlap"])
        self.assertIsNone(summarize([None,0.2],[0.3,0.4])["observed_ranges_overlap"])

    def test_explicit_gateway_for_provider_keyword_model(self):
        from .provider import build_agent,safe_json
        import recoverbench.harness.direct_agent as direct
        state=[]
        def client(**opts):
            state.append(opts)
            return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: None)))
        import recoverbench.harness.langgraph_agent as langgraph
        for framework,module in (("F1",direct),("F2",langgraph)):
            with patch.dict(os.environ,{"OPENAI_BASE_URL":"https://approved.example.invalid/v1","OPENAI_API_KEY":"synthetic-test-credential"}),patch.object(module,"OpenAI",client):
                for model in ("gemini-test","zai-org/glm-test","vertex-test"):
                    agent,wire=build_agent(framework,"synthetic",model=model)
                    self.assertEqual(agent.model_id,model)
                    self.assertEqual(state[-1]["base_url"],"https://approved.example.invalid/v1")
                    self.assertEqual(agent.gateway_identity["origin"],"https://approved.example.invalid")
                    self.assertNotIn("synthetic-test-credential",safe_json({"error":state[-1]["api_key"]}))
                    self.assertEqual(wire,[])
                    state[-1]["http_client"].close()
        with patch.dict(os.environ,{"OPENAI_BASE_URL":"","OPENAI_API_KEY":"synthetic-test-credential"}),patch.object(direct,"OpenAI",side_effect=AssertionError("No fallback")):
            with self.assertRaises(ValueError): build_agent("F1","synthetic",model="vertex-test")

if __name__=="__main__":unittest.main()
