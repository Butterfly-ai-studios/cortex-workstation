#!/usr/bin/env python3
"""
Minimal OpenAI-compatible chat client built on urllib (stdlib only).

Reads the endpoint, model and timeout from config.json (same directory).
The API key comes from the OMNIROUTE_API_KEY environment variable first,
falling back to llm.api_key in config.json. Env var is preferred so the
key never has to live in a file.

This is the ONLY module in the core that makes an outbound network call,
and only ever to the configured LLM endpoint.
"""

import json
import os
import time
import urllib.error
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(_HERE, "config.json")


class LLMError(Exception):
    """Any LLM call failure, with an actionable message for a human."""


class _Retriable(Exception):
    """Internal: a 429/503 worth one immediate retry."""

    def __init__(self, code, detail):
        super().__init__(code, detail)
        self.code = code
        self.detail = detail


def load_config():
    """Load config.json next to this file."""
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        raise LLMError(
            "config.json not found at %s. Copy it next to llm.py." % CONFIG_PATH
        )
    except json.JSONDecodeError as e:
        raise LLMError("config.json is not valid JSON: %s" % e)


def resolve_workdir(cfg):
    """Resolve the configured workdir to an absolute path."""
    wd = cfg.get("workdir", "./work")
    if os.path.isabs(wd):
        return wd
    return os.path.join(_HERE, wd)


def _api_key(cfg):
    key = os.environ.get("OMNIROUTE_API_KEY") or cfg.get("llm", {}).get("api_key", "")
    if not key:
        raise LLMError(
            "No LLM API key: set the OMNIROUTE_API_KEY environment variable "
            "(preferred) or fill llm.api_key in config.json. Never paste keys into chat."
        )
    return key


def _post_once(url, data, key, timeout):
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + key,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:400]
        if e.code == 401:
            raise LLMError(
                "LLM auth failed (401). Check OMNIROUTE_API_KEY / llm.api_key."
            )
        if e.code == 404:
            raise LLMError(
                "LLM endpoint not found (404) at %s. Is OmniRoute running?" % url
            )
        if e.code in (429, 503):
            raise _Retriable(e.code, detail)
        raise LLMError("LLM request failed (%s): %s" % (e.code, detail))
    except urllib.error.URLError as e:
        raise LLMError(
            "Cannot reach the LLM at %s (%s). Is OmniRoute running on this machine?"
            % (url, e.reason)
        )


def chat(messages, system_prompt=None):
    """Send chat messages, return the assistant's text reply.

    messages: list of {"role": ..., "content": ...} dicts.
    One immediate retry is made on 429/503; anything else raises LLMError.
    """
    cfg = load_config()
    llm_cfg = cfg.get("llm", {})
    base_url = llm_cfg.get("base_url", "http://localhost:20128/v1").rstrip("/")
    model = llm_cfg.get("model", "auto")
    timeout = float(llm_cfg.get("timeout_seconds", 90))
    # cap generations: voice replies are short by persona, but a missing cap
    # lets a wandering model add seconds to every answer. 400 tokens is
    # plenty for a chief-of-staff reply.
    max_tokens = int(llm_cfg.get("max_tokens", 400))
    key = _api_key(cfg)

    payload = {"model": model, "temperature": 0.3, "max_tokens": max_tokens,
               "messages": []}
    if system_prompt:
        payload["messages"].append({"role": "system", "content": system_prompt})
    payload["messages"].extend(messages)
    data = json.dumps(payload).encode("utf-8")
    url = base_url + "/chat/completions"

    try:
        body = _post_once(url, data, key, timeout)
    except _Retriable:
        time.sleep(2)  # single immediate retry on 429/503
        try:
            body = _post_once(url, data, key, timeout)
        except _Retriable as r:
            raise LLMError(
                "LLM still unavailable after one retry (%s): %s" % (r.code, r.detail)
            )

    try:
        return body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise LLMError("Unexpected LLM response shape: %s" % str(body)[:300])
