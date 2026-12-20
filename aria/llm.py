"""Switchable AI backends: Claude (Anthropic API) and local models (Ollama).

Messages use one neutral format so the agents don't care which brain is active:
  {"role": "user", "content": str}
  {"role": "assistant", "content": str, "tool_calls": [{"id", "name", "args"}]}
  {"role": "tool", "tool_call_id": str, "name": str, "content": str}
Tools: {"name", "description", "parameters": <JSON schema>}
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field


@dataclass
class Reply:
    text: str
    tool_calls: list[dict] = field(default_factory=list)


class BackendError(RuntimeError):
    pass


def _get(obj, key, default=None):
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


class ClaudeBackend:
    label = "Claude"

    def __init__(self, api_key: str, model: str, max_tokens: int = 4096):
        import anthropic

        self.client = anthropic.Anthropic(api_key=api_key)
        self.model = model
        self.max_tokens = max_tokens

    @staticmethod
    def convert(messages: list[dict]) -> list[dict]:
        out: list[dict] = []
        for m in messages:
            role = m["role"]
            if role == "user":
                item = {"role": "user", "content": [{"type": "text", "text": m["content"] or "(empty)"}]}
            elif role == "assistant":
                blocks = []
                if m.get("content"):
                    blocks.append({"type": "text", "text": m["content"]})
                for tc in m.get("tool_calls") or []:
                    blocks.append({"type": "tool_use", "id": tc["id"], "name": tc["name"], "input": tc["args"]})
                item = {"role": "assistant", "content": blocks or [{"type": "text", "text": "…"}]}
            elif role == "tool":
                item = {"role": "user", "content": [{
                    "type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"] or "(no output)",
                }]}
            else:
                continue
            # The API wants alternating roles: merge consecutive same-role messages.
            if out and out[-1]["role"] == item["role"]:
                prev = out[-1]["content"]
                if item["role"] == "user":
                    # tool_result blocks must come before any text in a user turn
                    results = [b for b in prev + item["content"] if b["type"] == "tool_result"]
                    others = [b for b in prev + item["content"] if b["type"] != "tool_result"]
                    out[-1]["content"] = results + others
                else:
                    out[-1]["content"] = prev + item["content"]
            else:
                out.append(item)
        return out

    def chat(self, system: str, messages: list[dict], tools: list[dict]) -> Reply:
        import anthropic

        kwargs = dict(model=self.model, max_tokens=self.max_tokens, system=system,
                      messages=self.convert(messages))
        if tools:
            kwargs["tools"] = [{"name": t["name"], "description": t["description"],
                                "input_schema": t["parameters"]} for t in tools]
        try:
            resp = self.client.messages.create(**kwargs)
        except anthropic.APIError as e:
            raise BackendError(f"Claude API error: {e}") from e
        text = "".join(b.text for b in resp.content if b.type == "text")
        calls = [{"id": b.id, "name": b.name, "args": dict(b.input or {})}
                 for b in resp.content if b.type == "tool_use"]
        return Reply(text=text.strip(), tool_calls=calls)


class OllamaBackend:
    label = "Local"

    def __init__(self, host: str, model: str, embed_model: str, num_ctx: int = 16384):
        import ollama

        self.client = ollama.Client(host=host)
        self.model = model
        self.embed_model = embed_model
        self.num_ctx = num_ctx

    @staticmethod
    def convert(system: str, messages: list[dict]) -> list[dict]:
        out = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "user":
                out.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                item = {"role": "assistant", "content": m.get("content") or ""}
                if m.get("tool_calls"):
                    item["tool_calls"] = [{"function": {"name": tc["name"], "arguments": tc["args"]}}
                                          for tc in m["tool_calls"]]
                out.append(item)
            elif m["role"] == "tool":
                out.append({"role": "tool", "content": m["content"], "tool_name": m.get("name", "")})
        return out

    def chat(self, system: str, messages: list[dict], tools: list[dict]) -> Reply:
        kwargs = dict(model=self.model, messages=self.convert(system, messages),
                      options={"num_ctx": self.num_ctx})
        if tools:
            kwargs["tools"] = [{"type": "function", "function": {
                "name": t["name"], "description": t["description"], "parameters": t["parameters"]}}
                for t in tools]
        try:
            resp = self.client.chat(**kwargs)
        except Exception as e:  # connection refused, model missing, …
            raise BackendError(
                f"Local model error ({e}). Is Ollama running and is '{self.model}' pulled? "
                f"Try: ollama pull {self.model}") from e
        msg = _get(resp, "message")
        calls = []
        for tc in _get(msg, "tool_calls") or []:
            fn = _get(tc, "function")
            args = _get(fn, "arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            calls.append({"id": "call_" + uuid.uuid4().hex[:10], "name": _get(fn, "name"), "args": dict(args)})
        return Reply(text=(_get(msg, "content") or "").strip(), tool_calls=calls)

    def embed(self, texts: list[str]) -> list[list[float]]:
        resp = self.client.embed(model=self.embed_model, input=texts)
        return [list(v) for v in _get(resp, "embeddings")]
