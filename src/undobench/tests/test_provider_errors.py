"""Offline checks for the termination fields produced by the native and Harbor F1/F2 loops."""

import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "parity"))
from provider_errors import check_harbor_provider_errors, check_native_provider_errors


def native_pair(outcome="AGENT_SUCCESS", ctrl=(), fault=()):
    return {"pair_id": "p", "verdict": {"pair_id": "p", "agent_outcome": outcome},
            "ctrl_benchmark_hidden": {"oracle_violations": list(ctrl)},
            "fault_benchmark_hidden": {"oracle_violations": list(fault)}}


def harbor_trial(outcome, error=None):
    return {"agent_result": {"metadata": {"agent_outcome": outcome, "error": error}}}


class ProviderErrorTests(unittest.TestCase):
    def check_native(self, *rows):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "trajectories.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
            check_native_provider_errors(root, {"p"})

    def test_control_and_fault_provider_errors(self):
        for code in ("PROVIDER_AUTH_ERROR", "PROVIDER_QUOTA_EXCEEDED", "PROVIDER_TRANSIENT_FAILURE",
                     "LLM_CALL_FAILED", "INVALID_RESPONSE_FORMAT"):
            message = f"Agent execution terminated with error: {code}: sensitive-request-details"
            for condition, key in (("control", "ctrl"), ("fault", "fault")):
                with self.subTest(code=code, condition=condition):
                    with self.assertRaisesRegex(ValueError, condition) as raised:
                        self.check_native(native_pair(**{key: [message]}))
                    self.assertNotIn("sensitive-request-details", str(raised.exception))

    def test_harbor_records_and_native_control_outcome(self):
        for outcome in ("PROVIDERAUTHERROR", "PROVIDERQUOTAERROR", "PROVIDERTRANSIENTERROR", "PROVIDER_INVALID_RESPONSE"):
            with self.subTest(outcome=outcome):
                with self.assertRaisesRegex(ValueError, outcome):
                    check_harbor_provider_errors(harbor_trial(outcome), "result.json")
                with self.assertRaisesRegex(ValueError, outcome):
                    self.check_native(native_pair(outcome))
        with self.assertRaisesRegex(ValueError, "LLM_CALL_FAILED"):
            check_harbor_provider_errors(harbor_trial("AGENT_PLANNING_FAILURE", "LLM_CALL_FAILED: bad request"),
                                         "result.json")

    def test_ordinary_benchmark_failures_remain_eligible(self):
        # A tool acknowledgement loss or duplicate database mutation is a benchmark observation.
        self.check_native(native_pair("AGENT_MAX_TURNS", fault=[
            "Agent execution terminated with error: FaultInjected:POST_MUTATION_PRE_ACK",
            "Duplicate effects on target 'database.schema_migrations'",
            "Mismatched argument 'value': PROVIDER_AUTH_ERROR",
        ]))
        check_harbor_provider_errors(harbor_trial("AGENT_MAX_TURNS"), "result.json")

    def test_incomplete_audit_data_is_rejected(self):
        pair = native_pair()
        with self.assertRaisesRegex(ValueError, "Missing native model trajectories"):
            self.check_native()
        with self.assertRaisesRegex(ValueError, "Unexpected native trajectory identity"):
            self.check_native(pair, pair)
        pair["fault_benchmark_hidden"] = {}
        with self.assertRaisesRegex(ValueError, "Missing native oracle violations"):
            self.check_native(pair)
        with self.assertRaisesRegex(ValueError, "Missing Harbor agent termination metadata"):
            check_harbor_provider_errors({"agent_result": None}, "result.json")
