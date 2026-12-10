"""Model IDs supported by the shared OpenAI-compatible endpoint for parity."""

from hashlib import sha256
import os


def gateway_model_id(model):
    if not model or not isinstance(model, str) or model != model.strip():
        raise ValueError("Use the exact, nonempty model ID served by the shared endpoint.")
    # These exact substring tests select Vertex in pinned canonical.resolve_llm_client_params.
    if any(token in model.lower() for token in ("gemini", "glm", "zai-org", "vertex")):
        raise ValueError("The pinned native runner routes this ID through Vertex. "
                         "That route needs separate endpoint, model and authentication parity checks.")
    return model


def route_record(model, base_url):
    if not base_url:
        raise ValueError("Set OPENAI_BASE_URL for the shared model endpoint.")
    return {"model_id": gateway_model_id(model), "endpoint_sha256": sha256(base_url.rstrip("/").encode()).hexdigest()}


def configured_model(config, framework):
    [agent] = config["agents"]
    if agent.get("import_path") != f"undobench.{framework.lower()}_agent:UndoBench{framework}Agent":
        raise ValueError("The selected native framework differs from the Harbor job configuration.")
    for key in ("OPENAI_BASE_URL", "OPENAI_API_KEY"):
        shared = os.environ.get(key)
        if not shared or (agent.get("env") or {}).get(key, shared) != shared:
            raise ValueError(f"Both engines must use the same exported {key}.")
    return gateway_model_id(agent["model_name"])
