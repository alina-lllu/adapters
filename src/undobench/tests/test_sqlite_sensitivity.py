"""Verify scope denominators and ensure missing evidence cannot become a zero or an exclusion."""

import csv
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

PARITY = Path(__file__).resolve().parents[1] / "parity"
sys.path.insert(0, str(PARITY))
from sqlite_sensitivity import SQLITE_PAIRS, database_observation, paired_summary, sensitivity_seed


class ReferenceEvidence(unittest.TestCase):
    def test_frozen_groups(self):
        with (PARITY / "evidence/reference_cells.csv").open() as f:
            rows = list(csv.DictReader(f))
        identities = [tuple(r[k] for k in ("workflow", "method", "condition", "reference", "engine")) for r in rows]
        self.assertEqual(len(identities), 288)
        self.assertEqual(len(set(identities)), 288)
        for engine in ("native", "harbor"):
            for reference, counts in (("scripted", (55, 33, 31, 22)), ("packaged", (60, 36, 34, 24))):
                full = [r for r in rows if r["engine"] == engine and r["reference"] == reference]
                main = [r for r in full if r["method"] in ("b0", "b2")]
                sensitivity = [r for r in main if (r["workflow"], r["method"]) not in SQLITE_PAIRS]
                none = [r for r in full if r["method"] == "none"]
                scopes = [full, main, sensitivity, none]
                self.assertEqual([len(s) for s in scopes], [72, 48, 44, 24])
                self.assertEqual(tuple(sum(int(r["reward"]) for r in s) for s in scopes), counts)


class SensitivityTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.original = Path(self.temp.name) / "original"
        self.harbor = Path(self.temp.name) / "harbor"
        self.original.mkdir()
        self.a, self.b, traces = {}, {}, []
        # Two affected pairs and one retained pair with an engine disagreement. DB-005 stays in.
        for workflow, method, passed in (("RB-DB-004", "b0", True), ("RB-DB-004", "b2", False),
                                         ("RB-DB-005", "b0", True)):
            key = workflow, method
            pair_id = "-".join(key)
            harbor_passed = False
            def row(fault):
                return {"task_id": workflow, "recovery_method": method, "pair_id": pair_id,
                        "ctrl_success": "True", "fault_success": str(fault),
                        "is_agent_capable": "True", "duplicate_effects": 0, "missing_effects": int(not fault)}
            self.a[key], self.b[key] = row(passed), row(harbor_passed)
            raw_method = {"b0": "naive_retry:v1", "b2": "idempotency:v1"}[method]
            trace = {"pair_id": pair_id, "verdict": {"task_id": workflow, "recovery_method": raw_method,
                     "framework_code": "F1", "model_id": "fixture", "trial_index": 42, "pair_id": pair_id,
                     "ctrl_success": True, "fault_success": passed}}
            for condition, prefix in (("control", "ctrl"), ("fault", "fault")):
                ok, harbor_ok = (True, True) if prefix == "ctrl" else (passed, harbor_passed)
                def effects(success):
                    return [] if success else [{"error": "database is locked", "tool_name": "write_audit_record",
                                                "call_index": 1}]
                state = {"migrations": [2], "audit_count": int(ok)}
                trace[f"{prefix}_benchmark_hidden"] = {
                    "oracle_verdict": {"success": ok}, "final_state": state, "effect_log": effects(ok)}
                directory = self.harbor / f"{workflow}-{method}-{condition}" / "verifier"
                directory.mkdir(parents=True)
                (directory / "verdict.json").write_text(json.dumps({
                    "task_id": workflow, "recovery": raw_method, "condition": condition, "final": True,
                    "success": harbor_ok, "original_success": harbor_ok, "verdict": {
                        "final_state": {**state, "audit_count": int(harbor_ok)}, "observed_effects": effects(harbor_ok)}}))
            traces.append(trace)
        self.traces = self.original / "trajectories.jsonl"
        self.traces.write_text("".join(json.dumps(trace) + "\n" for trace in traces))

    def report(self, **kwargs):
        return sensitivity_seed(self.original, self.harbor, self.a, self.b, 42, "F1", "fixture", **kwargs)

    def test_asymmetric_scores_remain_paired(self):
        result = self.report()
        self.assertEqual(result["pairs"], 1)
        self.assertEqual((result["original"]["crsr"], result["harbor"]["crsr"]), (1.0, 0.0))
        self.assertEqual([d["workflow"] for d in result["outcome_differences"]], ["RB-DB-005"])
        self.assertEqual(len(result["database_trials"]), 12)
        fault = [r for r in result["database_trials"] if (r["workflow"], r["method"], r["condition"]) ==
                 ("RB-DB-004", "b0", "fault")]
        self.assertEqual([r["audit_count"] for r in fault], [1, 0])
        self.assertEqual(fault[1]["lock_errors"], [{"tool_name": "write_audit_record", "call_index": 1}])
        self.assertEqual((len(self.a), len(self.b)), (3, 3))

    def test_missing_or_repeated_trace_is_an_error(self):
        text = self.traces.read_text()
        first = text.splitlines(keepends=True)[0]
        for broken in (text[len(first):], text + first, text.replace('"trial_index": 42', '"trial_index": 99')):
            with self.subTest(variant=broken[:20]):
                self.traces.write_text(broken)
                with self.assertRaises(ValueError):
                    self.report()

    def test_incomplete_input_cannot_hide_behind_exclusion(self):
        self.b.pop(("RB-DB-004", "b2"))
        with self.assertRaises(ValueError):
            self.report()
        with self.assertRaises(ValueError):
            paired_summary(self.a, self.b, 42)

    def test_native_oracle_can_differ_from_adapter_verdict(self):
        key = "RB-DB-004", "b2"
        self.a[key]["fault_success"] = "True"
        with self.assertRaises(ValueError):
            self.report()
        native_result = self.report(native=True)
        db = [r for r in native_result["database_trials"]
              if (r["workflow"], r["method"], r["condition"], r["engine"]) == (*key, "fault", "original")]
        self.assertTrue(db[0]["passed"])
        self.assertEqual(db[0]["audit_count"], 0)

    def test_missing_lock_fields_are_not_treated_as_zero(self):
        with self.assertRaises(KeyError):
            database_observation({"migrations": [2], "audit_count": 0}, [{}])
        with self.assertRaises(KeyError):
            database_observation({"migrations": [2]}, [])


if __name__ == "__main__":
    unittest.main()
