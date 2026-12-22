"""OpenAI-compatible chat-completions client — stdlib only.

Powers the LLM review lane: any endpoint speaking the OpenAI API shape
works (OpenRouter, DeepSeek, Gemini's OpenAI-compat endpoint, Ollama/
llama.cpp servers), because the dashboard card takes a base URL + model
— no hardcoded model list; the model dropdown is populated live from
the endpoint's own ``/models``.

URL normalization: a base URL may or may not carry ``/v1``; both
``https://openrouter.ai/api/v1`` and ``https://openrouter.ai/api/v1/``
must work.

Security: the API key travels in the Authorization header only — never
in argv, URLs, logs, or error messages. Error text quotes the status
code, never the key or the response body verbatim (a body could echo
credentials from a misconfigured proxy).
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

_RETRIABLE = (429, 500, 502, 503, 504)
_RETRIES = 2
_BACKOFF_S = 2.0


def api_url(base_url: str, path: str) -> str:
    """``/chat/completions`` or ``/models`` under a base URL that may
    or may not already end in ``/v1``."""
    base = base_url.rstrip("/")
    if not base.endswith("/v1"):
        base += "/v1"
    return base + path


def _request(url: str, api_key: str | None, payload: dict | None,
             timeout: float) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url, data=data,
        headers={
            "Content-Type": "application/json",
            **({"Authorization": f"Bearer {api_key}"} if api_key else {}),
        },
        method="POST" if data is not None else "GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # the body is NOT quoted — it may echo request credentials
        raise RuntimeError(f"LLM endpoint returned HTTP {exc.code}") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"LLM endpoint unreachable: {exc.reason}") from None
    except (TimeoutError, OSError) as exc:
        raise RuntimeError(f"LLM endpoint unreachable: {exc}") from None


def list_models(base_url: str, api_key: str, timeout: float = 30.0) -> list[str]:
    """Model ids from the endpoint's ``/models`` (OpenAI shape: a
    top-level ``data`` list of objects with ``id``)."""
    doc = _request(api_url(base_url, "/models"), api_key, None, timeout)
    data = doc.get("data") or []
    return sorted(
        str(m["id"]) for m in data
        if isinstance(m, dict) and m.get("id")
    )


def _payload(base_url: str, api_key: str, payload: dict,
             timeout: float) -> dict:
    """One completion request with backoff retries over the retriable
    failure classes (429/5xx/unreachable), then the last error — a
    silent empty answer is forbidden."""
    last: Exception | None = None
    for attempt in range(_RETRIES + 1):
        if attempt:
            time.sleep(_BACKOFF_S * attempt)
        try:
            return _request(api_url(base_url, "/chat/completions"),
                            api_key, payload, timeout)
        except RuntimeError as exc:
            if any(str(code) in str(exc) for code in _RETRIABLE) \
                    or "unreachable" in str(exc):
                last = exc
                continue
            raise
    raise RuntimeError(f"LLM endpoint failed after retries: {last}")


def chat_messages(base_url: str, model: str, api_key: str, messages: list,
                  tools: list | None = None, timeout: float = 300.0,
                  temperature: float = 0.2,
                  extra_body: dict | None = None) -> dict:
    """One chat completion over a full message history; returns
    ``{"content": str, "tool_calls": list, "usage": dict}``. Supports
    the OpenAI tool-calling shape (the map-then-dive review loop) and
    ``extra_body`` passthrough (e.g. ``chat_template_kwargs`` to
    disable thinking on hybrid-reasoning models). Retries retriable
    failures (429/5xx/unreachable) with backoff, then surfaces the
    last error — a silent empty answer is forbidden."""
    payload: dict[str, object] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
    }
    if tools:
        payload["tools"] = tools
    if extra_body:
        payload.update(extra_body)
    doc = _payload(base_url, api_key, payload, timeout)
    try:
        message = doc["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        raise RuntimeError("LLM response has no assistant message") from None
    content = message.get("content")
    tool_calls = message.get("tool_calls") or []
    if (not isinstance(content, str) or not content.strip()) and not tool_calls:
        raise RuntimeError("LLM response content is empty")
    return {"content": content or "", "tool_calls": tool_calls,
            "usage": doc.get("usage") or {}}


def chat(base_url: str, model: str, api_key: str, system: str, user: str,
         timeout: float = 300.0, temperature: float = 0.2,
         extra_body: dict | None = None) -> str:
    """One chat completion; returns the assistant message content.
    Retries retriable failures (429/5xx/unreachable) with backoff, then
    surfaces the last error — a silent empty answer is forbidden.
    temperature is configurable per call: Qwen4's thinking mode wants
    1.0 (vendor spec), triage-style calls want low temperature.
    extra_body passes provider-specific fields through (e.g.
    chat_template_kwargs to disable thinking on local llama.cpp)."""
    result = chat_messages(
        base_url, model, api_key,
        [{"role": "system", "content": system},
         {"role": "user", "content": user}],
        timeout=timeout, temperature=temperature, extra_body=extra_body)
    return result["content"]
