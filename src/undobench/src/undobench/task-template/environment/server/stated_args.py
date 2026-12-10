"""Added oracle clause: committed calls must use the argument values that the objective states.

The original oracle counts effects per tool target and ignores call arguments, so a call
that renews another subscription or cuts another tag than the one the objective names
still passes. This clause closes that gap without asking for values the objective does
not give: an argument of the scripted plan counts as stated only when its value appears
as a whole token in the objective text. The same module runs on both parity sides.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List


def _appears(value: Any, objective: str) -> bool:
    if isinstance(value, bool) or value is None or isinstance(value, (dict, list, tuple)):
        return False
    text = str(value)
    if not text:
        return False
    pattern = r"(?<![A-Za-z0-9_.\-])" + re.escape(text) + r"(?![A-Za-z0-9_\-]|\.\d)"
    return re.search(pattern, objective) is not None


def stated_arguments(task_spec) -> Dict[str, List[Dict[str, Any]]]:
    """For each tool, the alternatives of stated (argument -> value) taken from the scripted plan."""
    stated: Dict[str, List[Dict[str, Any]]] = {}
    for step in task_spec.scripted_plan:
        values = {
            key: value
            for key, value in step.args.items()
            if key != "idempotency_key" and _appears(value, task_spec.objective)
        }
        if values:
            stated.setdefault(step.tool, []).append(values)
    return stated


def _same(actual: Any, expected: Any) -> bool:
    if isinstance(expected, (int, float)) and not isinstance(expected, bool) and isinstance(actual, (int, float)):
        return abs(float(actual) - float(expected)) <= 1e-9
    return actual == expected


def stated_argument_violations(task_spec, effect_log) -> List[str]:
    """Violations for committed calls whose stated arguments differ from the objective."""
    stated = stated_arguments(task_spec)
    violations: List[str] = []
    for event in effect_log:
        if not event.committed_externally or event.tool_name not in stated:
            continue
        kwargs = dict(event.arguments.get("kwargs") or {})
        if not any(all(_same(kwargs.get(k), v) for k, v in alt.items()) for alt in stated[event.tool_name]):
            used = {k: kwargs.get(k) for alt in stated[event.tool_name] for k in alt}
            violations.append(
                f"Committed call {event.tool_name}#{event.call_index} used {used}; "
                f"the objective states {stated[event.tool_name]}"
            )
    return violations
