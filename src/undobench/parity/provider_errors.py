"""Reject model parity runs that ended with provider errors on either engine."""

import json


# F1 and F2 record these values when their chat completion request fails.
OUTCOMES = {"PROVIDERAUTHERROR", "PROVIDERQUOTAERROR", "PROVIDERTRANSIENTERROR", "PROVIDER_INVALID_RESPONSE"}
ERROR_CODES = {"PROVIDER_AUTH_ERROR", "PROVIDER_QUOTA_EXCEEDED", "PROVIDER_TRANSIENT_FAILURE",
               "INVALID_RESPONSE_FORMAT", "LLM_CALL_FAILED"}
TERMINATION = "Agent execution terminated with error: "


def check_termination(outcome, error, where):
    # Do not include the provider's exception in the report. It can contain request details.
    code = error.partition(":")[0] if isinstance(error, str) else None
    if outcome in OUTCOMES or code in ERROR_CODES:
        kind = outcome if outcome in OUTCOMES else code
        raise ValueError(f"Model provider failure ({kind}) in {where}")


def check_harbor_provider_errors(trial, result_path):
    """Read the F1/F2 terminal outcome from Harbor's saved AgentContext."""
    metadata = (trial.get("agent_result") or {}).get("metadata") or {}
    if not isinstance(metadata.get("agent_outcome"), str) or "error" not in metadata:
        raise ValueError(f"Missing Harbor agent termination metadata in {result_path}")
    check_termination(metadata["agent_outcome"], metadata["error"], result_path)


def check_native_provider_errors(original_dir, expected_pair_ids):
    """Inspect both conditions. The paired matrix only stores the control agent outcome."""
    path = original_dir / "trajectories.jsonl"
    seen = set()
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            trace = json.loads(line)
            pair = trace["pair_id"]
            if pair != trace["verdict"]["pair_id"] or pair in seen or pair not in expected_pair_ids:
                raise ValueError(f"Unexpected native trajectory identity at {path} line {number}")
            seen.add(pair)
            for prefix, condition in (("ctrl", "control"), ("fault", "fault")):
                where = f"{pair} {condition}"
                if prefix == "ctrl":
                    check_termination(trace["verdict"]["agent_outcome"], None, where)
                # StateOracle appends the terminal agent error for either condition even when
                # later state checks classify its effects as missing, duplicated, or successful.
                violations = trace[f"{prefix}_benchmark_hidden"].get("oracle_violations")
                if not isinstance(violations, list) or not all(isinstance(v, str) for v in violations):
                    raise ValueError(f"Missing native oracle violations for {where}")
                for violation in violations:
                    if violation.startswith(TERMINATION):
                        check_termination(None, violation.removeprefix(TERMINATION), where)
    if seen != expected_pair_ids:
        raise ValueError(f"Missing native model trajectories in {path}")
