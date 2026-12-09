"""One place that talks to Claude, for the tailor and the apply step.

Two backends, picked by what is set:
  ANTHROPIC_API_KEY        -> the anthropic SDK (pay per use, structured output)
  `claude` on PATH         -> `claude -p` (your Claude subscription: locally after `claude login`,
                              in CI with CLAUDE_CODE_OAUTH_TOKEN from `claude setup-token`)
Set NO_AI=1 to run without Claude (rule-based only).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

DEFAULT_MODEL = "claude-opus-5-5"


def backend() -> str:
    if os.environ.get("NO_AI"):
        return ""
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "api"
    if shutil.which("claude"):
        return "cli"
    return ""


def available() -> bool:
    return bool(backend())


def _json_in(text: str) -> dict:
    text = text.strip()
    if text.startswith("{"):
        try:
            return json.loads(text)
        except ValueError:
            pass
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise RuntimeError("no JSON object in the model output")
    return json.loads(m.group(0))


def _api(prompt: str, schema: dict | None, model: str, max_tokens: int) -> dict:
    import anthropic  # imported lazily: only needed with an API key

    client = anthropic.Anthropic()
    kw = {}
    if schema:
        kw["output_config"] = {"format": {"type": "json_schema", "schema": schema}}
    resp = client.beta.messages.create(
        model=model, max_tokens=max_tokens,
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        messages=[{"role": "user", "content": prompt}], **kw,
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("the model declined the request")
    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    return _json_in(text)


def _cli(prompt: str, model: str | None, timeout: int) -> dict:
    cmd = ["claude", "-p", "--output-format", "json"]
    if model:
        cmd += ["--model", model]
    r = subprocess.run(cmd, input=prompt + "\n\nReturn only the JSON object, nothing else.",
                       capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout)[-300:] or "claude exited with an error")
    text = r.stdout
    if text.strip().startswith("{"):
        try:
            outer = json.loads(text)
            if isinstance(outer, dict) and "result" in outer:
                text = str(outer.get("result") or "")
        except ValueError:
            pass
    return _json_in(text)


def complete_json(prompt: str, schema: dict | None = None, model: str | None = None,
                  timeout: int = 900, max_tokens: int = 4000) -> dict:
    """Ask Claude for a JSON object. Raises on any failure; callers fall back to rules."""
    b = backend()
    if not b:
        raise RuntimeError("no Claude backend: set ANTHROPIC_API_KEY or install the claude CLI")
    if b == "api":
        return _api(prompt, schema, model or os.environ.get("CLAUDE_MODEL") or DEFAULT_MODEL, max_tokens)
    return _cli(prompt, model or os.environ.get("CLAUDE_MODEL"), timeout)
