"""Model route conformance without credentials, network traffic or model calls."""

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml
from undobench.model_routing import configured_model, gateway_model_id, route_record

ADAPTER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ADAPTER / "parity"))
from compare_runs import verify_model_route

SHARED = ("deepseek-v4.1-flash", "openai/gpt-5-mini", "gpt-5-mini", "vendor/name", "claude-model")
VERTEX = ("GEMINI-3.8-flash", "google/gemini-pro", "GLM-5.2", "zai-org/other", "anyVertexModel")


class ModelRoutingTests(unittest.TestCase):
    def test_all_documented_jobs_pass_config_check(self):
        env = {"OPENAI_BASE_URL": "https://fixture.invalid/v1", "OPENAI_API_KEY": "fixture"}
        with patch.dict(os.environ, env):
            for framework, suffix in (("F1", ""), ("F2", "_f2")):
                for scope in ("", "_none"):
                    config = yaml.safe_load((ADAPTER / f"run_undobench_parity{suffix}{scope}.yaml").read_text())
                    self.assertEqual(configured_model(config, framework), "deepseek-v4.1-flash")
                    config["agents"][0]["env"] = {"OPENAI_BASE_URL": "https://other.invalid/v1"}
                    with self.assertRaises(ValueError):
                        configured_model(config, framework)
        for model in SHARED:
            self.assertEqual(gateway_model_id(model), model)
        for model in VERTEX:
            with self.assertRaisesRegex(ValueError, "Vertex"):
                gateway_model_id(model)

    def test_comparison_rejects_route_substitution(self):
        model = "openai/gpt-5-mini"
        expected = route_record(model, "https://fixture.invalid/v1")
        original = {"model": model, "model_route": expected}
        def trial(route):
            return {"agent_result": {"metadata": {"model_route": route}}}
        verify_model_route(original, trial(expected), Path("fixture"))
        for changed in (None, route_record("gpt-5-mini", "https://fixture.invalid/v1"),
                        route_record(model, "https://other.invalid/v1")):
            with self.assertRaisesRegex(ValueError, "endpoint"):
                verify_model_route(original, trial(changed), Path("fixture"))

    @unittest.skipUnless(os.environ.get("UPSTREAM"), "set UPSTREAM to the pinned checkout for native conformance")
    def test_pinned_native_resolver_agrees_with_gateway_scope(self):
        env = {**os.environ, "OPENAI_BASE_URL": "https://fixture.invalid/v1", "OPENAI_API_KEY": "fixture",
               "PYTHONPATH": os.pathsep.join((os.environ["UPSTREAM"], str(ADAPTER / "parity"),
                   str(ADAPTER / "src/undobench/task-template/environment/server")))}
        code = f"""
from unittest.mock import patch
from run_original_parity import native_model_route
with patch('recoverbench.harness.canonical.get_vertex_adc_token', side_effect=AssertionError('ADC used')):
    for model in {SHARED!r}:
        assert native_model_route(model)['model_id'] == model
    for model in {VERTEX!r}:
        try:
            native_model_route(model)
        except ValueError as exc:
            assert 'Vertex' in str(exc)
        else:
            raise AssertionError(model)
"""
        subprocess.run([sys.executable, "-B", "-c", code], env=env, cwd=ADAPTER, check=True)

    @unittest.skipUnless(os.environ.get("UPSTREAM"), "set UPSTREAM to the pinned checkout for native conformance")
    def test_shared_gateway_401_does_not_retry_with_vertex_credentials(self):
        env = {**os.environ, "OPENAI_BASE_URL": "https://fixture.invalid/v1", "OPENAI_API_KEY": "shared-fixture",
               "VERTEX_ACCESS_TOKEN": "unrelated-fixture",
               "PYTHONPATH": os.pathsep.join((os.environ["UPSTREAM"], str(ADAPTER / "parity"),
                   str(ADAPTER / "src/undobench/task-template/environment/server")))}
        code = """
from pathlib import Path
import sys, tempfile
from unittest.mock import MagicMock, patch
import run_original_parity as runner
class Denied(Exception):
    status_code = 401
with tempfile.TemporaryDirectory() as tmp:
    client = MagicMock()
    client.api_key = "shared-fixture"
    client.chat.completions.create.side_effect = Denied("unauthorized fixture")
    with patch.object(runner.direct_agent, "OpenAI", return_value=client), patch.object(
            runner.canonical, "get_vertex_adc_token", return_value="unrelated-fixture") as adc, patch.object(
            sys, "argv", ["run", "--model", "offline", "--seed", "42", "--workers", "1", "--methods", "b0",
                         "--task-ids", "RB-DB-004", "--output", tmp]):
        runner.main()
        adc.assert_not_called()
    assert client.api_key == "shared-fixture"
    assert client.chat.completions.create.call_count == 2  # one denied call per condition
    assert "PROVIDER_AUTH_ERROR" in (Path(tmp) / "trajectories.jsonl").read_text()
"""
        subprocess.run([sys.executable, "-B", "-c", code], env=env, cwd=ADAPTER, check=True)
