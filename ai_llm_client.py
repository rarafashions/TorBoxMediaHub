"""Multi-provider LLM router for the Smart News AI Agent (Gemini, OpenAI, Ollama, Local Fallback)."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional

import database_manager as db

SUPPORTED_AI_PROVIDERS = ("disabled", "gemini", "openai", "ollama")

DEFAULT_MODELS: Dict[str, str] = {
    "gemini": "gemini-3.5-flash-lite",
    "openai": "gpt-4o-mini",
    "ollama": "llama3.2",
}


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout_s: float = 20.0,
) -> Dict[str, Any]:
    req_headers = {
        "Accept": "application/json",
        "User-Agent": "TorBoxMediaHub/1.0",
    }
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return json.loads(raw) if raw.strip() else {}


def extract_json_object(text: str) -> Optional[Dict[str, Any]]:
    """Parse JSON from raw model output, tolerating markdown fences or surrounding prose."""
    raw = str(text or "").strip()
    if not raw:
        return None
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw, flags=re.IGNORECASE)
    if fenced:
        raw = fenced.group(1).strip()
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {"items": parsed}
    except Exception:
        pass
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(raw[start : end + 1])
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None
    return None


def get_llm_config() -> Dict[str, str]:
    settings = db.get_settings()
    provider = str(settings.get("ai_provider") or "disabled").strip().lower()
    if provider not in SUPPORTED_AI_PROVIDERS:
        provider = "disabled"
    gemini_key = str(settings.get("ai_gemini_api_key") or os.environ.get("GEMINI_API_KEY") or "").strip()
    openai_key = str(settings.get("ai_openai_api_key") or os.environ.get("OPENAI_API_KEY") or "").strip()
    openai_base = str(settings.get("ai_openai_base_url") or "https://api.openai.com/v1").strip().rstrip("/")
    ollama_url = str(settings.get("ai_ollama_url") or os.environ.get("OLLAMA_BASE_URL") or "http://127.0.0.1:11434").strip().rstrip("/")
    return {
        "provider": provider,
        "gemini_api_key": gemini_key,
        "gemini_model": str(settings.get("ai_gemini_model") or DEFAULT_MODELS["gemini"]).strip() or DEFAULT_MODELS["gemini"],
        "openai_api_key": openai_key,
        "openai_model": str(settings.get("ai_openai_model") or DEFAULT_MODELS["openai"]).strip() or DEFAULT_MODELS["openai"],
        "openai_base_url": openai_base or "https://api.openai.com/v1",
        "ollama_url": ollama_url or "http://127.0.0.1:11434",
        "ollama_model": str(settings.get("ai_ollama_model") or DEFAULT_MODELS["ollama"]).strip() or DEFAULT_MODELS["ollama"],
    }


def list_ollama_models(base_url: str, timeout_s: float = 5.0) -> List[str]:
    clean_url = (base_url or "http://127.0.0.1:11434").strip().rstrip("/")
    data = _http_json(f"{clean_url}/api/tags", timeout_s=timeout_s)
    models = []
    for item in data.get("models") or []:
        if isinstance(item, dict) and item.get("name"):
            models.append(str(item["name"]))
    return models


def _call_gemini(
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    *,
    expect_json: bool = True,
    timeout_s: float = 20.0,
) -> str:
    if not api_key:
        raise ValueError("Gemini API key is not configured.")
    safe_model = urllib.parse.quote(model or DEFAULT_MODELS["gemini"], safe=".-_:")
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/{safe_model}:generateContent"
        f"?key={urllib.parse.quote(api_key, safe='')}"
    )
    gen_cfg: Dict[str, Any] = {"temperature": 0.3}
    if expect_json:
        gen_cfg["responseMimeType"] = "application/json"
    body: Dict[str, Any] = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": gen_cfg,
    }
    res = _http_json(url, method="POST", payload=body, timeout_s=timeout_s)
    candidates = res.get("candidates") or []
    if not candidates:
        raise RuntimeError("Gemini returned no candidates.")
    parts = ((candidates[0].get("content") or {}).get("parts") or [])
    return "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()


def _call_openai(
    api_key: str,
    base_url: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    *,
    expect_json: bool = True,
    timeout_s: float = 20.0,
) -> str:
    if not api_key:
        raise ValueError("OpenAI API key is not configured.")
    endpoint = f"{(base_url or 'https://api.openai.com/v1').rstrip('/')}/chat/completions"
    body: Dict[str, Any] = {
        "model": model or DEFAULT_MODELS["openai"],
        "temperature": 0.3,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    if expect_json:
        body["response_format"] = {"type": "json_object"}
    res = _http_json(
        endpoint,
        method="POST",
        payload=body,
        headers={"Authorization": f"Bearer {api_key}"},
        timeout_s=timeout_s,
    )
    choices = res.get("choices") or []
    if not choices:
        raise RuntimeError("OpenAI returned no choices.")
    msg = choices[0].get("message") or {}
    return str(msg.get("content") or "").strip()


def _call_ollama(
    base_url: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    *,
    expect_json: bool = True,
    timeout_s: float = 25.0,
) -> str:
    endpoint = f"{(base_url or 'http://127.0.0.1:11434').rstrip('/')}/api/chat"
    body: Dict[str, Any] = {
        "model": model or DEFAULT_MODELS["ollama"],
        "stream": False,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "options": {"temperature": 0.3},
    }
    if expect_json:
        body["format"] = "json"
    res = _http_json(endpoint, method="POST", payload=body, timeout_s=timeout_s)
    msg = res.get("message") or {}
    return str(msg.get("content") or "").strip()


def generate_json(
    system_prompt: str,
    user_prompt: str,
    *,
    fallback_fn: Optional[Callable[[], Dict[str, Any]]] = None,
    timeout_s: float = 20.0,
) -> Dict[str, Any]:
    """Run the configured LLM provider for structured JSON output with deterministic fallback."""
    cfg = get_llm_config()
    provider = cfg["provider"]
    if provider == "disabled":
        data = fallback_fn() if fallback_fn else {}
        return {"ok": True, "provider": "local_heuristic", "fallback": True, "data": data}

    try:
        if provider == "gemini":
            raw = _call_gemini(
                cfg["gemini_api_key"],
                cfg["gemini_model"],
                system_prompt,
                user_prompt,
                expect_json=True,
                timeout_s=timeout_s,
            )
            model = cfg["gemini_model"]
        elif provider == "openai":
            raw = _call_openai(
                cfg["openai_api_key"],
                cfg["openai_base_url"],
                cfg["openai_model"],
                system_prompt,
                user_prompt,
                expect_json=True,
                timeout_s=timeout_s,
            )
            model = cfg["openai_model"]
        elif provider == "ollama":
            raw = _call_ollama(
                cfg["ollama_url"],
                cfg["ollama_model"],
                system_prompt,
                user_prompt,
                expect_json=True,
                timeout_s=timeout_s,
            )
            model = cfg["ollama_model"]
        else:
            raise ValueError(f"Unsupported AI provider: {provider}")

        parsed = extract_json_object(raw)
        if parsed is None:
            raise ValueError("LLM response was not valid JSON.")
        return {
            "ok": True,
            "provider": provider,
            "model": model,
            "fallback": False,
            "data": parsed,
        }
    except Exception as exc:
        data = fallback_fn() if fallback_fn else {}
        return {
            "ok": bool(fallback_fn),
            "provider": provider,
            "fallback": True,
            "error": str(exc),
            "data": data,
        }


def test_llm_connection(
    provider: str,
    *,
    api_key: str = "",
    model: str = "",
    base_url: str = "",
) -> Dict[str, Any]:
    """Verify connectivity and basic JSON generation for Gemini, OpenAI, or Ollama."""
    clean_provider = str(provider or "disabled").strip().lower()
    if clean_provider == "disabled":
        return {
            "ok": True,
            "valid": True,
            "provider": "disabled",
            "message": "Local heuristic mode is active (no external LLM required).",
        }
    if clean_provider not in ("gemini", "openai", "ollama"):
        return {"ok": False, "valid": False, "provider": clean_provider, "message": "Unknown AI provider."}

    cfg = get_llm_config()
    probe_sys = "Return JSON only."
    probe_user = '{"ping": "ok"} -> reply with {"status": "ready"}'
    try:
        if clean_provider == "gemini":
            key = api_key.strip() or cfg["gemini_api_key"]
            mdl = model.strip() or cfg["gemini_model"]
            if not key:
                return {"ok": True, "valid": False, "provider": "gemini", "model": mdl, "message": "Enter a Gemini API key first."}
            raw = _call_gemini(key, mdl, probe_sys, probe_user, expect_json=True, timeout_s=12.0)
            return {"ok": True, "valid": bool(raw), "provider": "gemini", "model": mdl, "message": f"Gemini connected ({mdl})."}

        if clean_provider == "openai":
            key = api_key.strip() or cfg["openai_api_key"]
            mdl = model.strip() or cfg["openai_model"]
            url = base_url.strip() or cfg["openai_base_url"]
            if not key:
                return {"ok": True, "valid": False, "provider": "openai", "model": mdl, "message": "Enter an OpenAI API key first."}
            raw = _call_openai(key, url, mdl, probe_sys, probe_user, expect_json=True, timeout_s=12.0)
            return {"ok": True, "valid": bool(raw), "provider": "openai", "model": mdl, "message": f"OpenAI connected ({mdl})."}

        url = base_url.strip() or cfg["ollama_url"]
        mdl = model.strip() or cfg["ollama_model"]
        models = list_ollama_models(url, timeout_s=5.0)
        if models and mdl not in models and f"{mdl}:latest" not in models:
            return {
                "ok": True,
                "valid": True,
                "provider": "ollama",
                "model": mdl,
                "models": models,
                "message": f"Ollama reachable ({len(models)} models). Note: '{mdl}' not in installed list: {', '.join(models[:5])}.",
            }
        raw = _call_ollama(url, mdl, probe_sys, probe_user, expect_json=True, timeout_s=15.0)
        return {
            "ok": True,
            "valid": bool(raw),
            "provider": "ollama",
            "model": mdl,
            "models": models,
            "message": f"Ollama connected ({mdl}).",
        }
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:180]
        except Exception:
            pass
        return {
            "ok": True,
            "valid": False,
            "provider": clean_provider,
            "message": f"HTTP {exc.code}: {detail or exc.reason}",
        }
    except Exception as exc:
        return {
            "ok": True,
            "valid": False,
            "provider": clean_provider,
            "message": str(exc) or "Connection failed.",
        }
