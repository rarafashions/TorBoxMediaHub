"""Multi-provider LLM router for the Smart News AI Agent (Gemini, OpenAI, Ollama, Local Fallback)."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

import database_manager as db

SUPPORTED_AI_PROVIDERS = ("disabled", "gemini", "openai", "ollama")

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_SECRET_QUERY_RE = re.compile(
    r"(?i)((?:api[_-]?key|apikey|key|token|access[_-]?token)=)[^&\s\"'<>]+"
)


def _redact_url(value: Any) -> str:
    """Mask credentials embedded in URLs before they reach a log or API response."""
    return _SECRET_QUERY_RE.sub(r"\1***", str(value or ""))


def _sanitize_detail(text: Any, secrets: Tuple[str, ...] = ()) -> str:
    """Return a short, log-safe provider message without keys or control chars."""
    clean = _redact_url(text)
    clean = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", clean)
    for secret in secrets:
        value = str(secret or "").strip()
        if len(value) >= 6:
            clean = clean.replace(value, "***")
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean[:180]


def validate_ai_endpoint(url: Any) -> Tuple[str, str]:
    """Validate and normalize an OpenAI-compatible or Ollama endpoint URL.

    Only ``http``/``https`` without embedded credentials are accepted, and plain
    ``http`` is limited to loopback hosts so an API key is never sent in clear
    text to a remote server.
    """
    raw = str(url or "").strip()
    if not raw:
        return "", "AI endpoint URL is required."
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return "", "AI endpoint URL contains control characters."
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError:
        return "", "AI endpoint URL is not valid."
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return "", "AI endpoint URL must use http or https."
    if "@" in parsed.netloc or parsed.username or parsed.password:
        return "", "AI endpoint URL must not include embedded credentials."
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return "", "AI endpoint URL must include a host name."
    if scheme == "http" and host not in _LOOPBACK_HOSTS:
        return "", (
            "Plain http is only allowed for local endpoints "
            "(127.0.0.1, localhost, ::1). Use https for remote providers."
        )
    return raw.rstrip("/"), ""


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
    clean_url, url_error = validate_ai_endpoint(base_url or "http://127.0.0.1:11434")
    if url_error:
        raise ValueError(url_error)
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
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{safe_model}:generateContent"
    )
    gen_cfg: Dict[str, Any] = {"temperature": 0.3}
    if expect_json:
        gen_cfg["responseMimeType"] = "application/json"
    body: Dict[str, Any] = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": gen_cfg,
    }
    res = _http_json(
        url,
        method="POST",
        payload=body,
        headers={"x-goog-api-key": api_key},
        timeout_s=timeout_s,
    )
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
    clean_base, url_error = validate_ai_endpoint(base_url or "https://api.openai.com/v1")
    if url_error:
        raise ValueError(url_error)
    endpoint = f"{clean_base}/chat/completions"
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
    timeout_s: float = 60.0,
) -> str:
    clean_base, url_error = validate_ai_endpoint(base_url or "http://127.0.0.1:11434")
    if url_error:
        raise ValueError(url_error)
    endpoint = f"{clean_base}/api/chat"
    body: Dict[str, Any] = {
        "model": model or DEFAULT_MODELS["ollama"],
        "stream": False,
        "keep_alive": "10m",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "options": {"temperature": 0.3, "num_ctx": 4096},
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
        return {
            "ok": True,
            "provider": "local_heuristic",
            "fallback": True,
            "degraded": False,
            "error": "",
            "data": data,
        }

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
                timeout_s=max(float(timeout_s or 20.0), 60.0),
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
            "degraded": False,
            "error": "",
            "data": parsed,
        }
    except Exception as exc:
        data = fallback_fn() if fallback_fn else {}
        secrets = (cfg.get("gemini_api_key", ""), cfg.get("openai_api_key", ""))
        return {
            "ok": bool(fallback_fn),
            "provider": provider,
            "fallback": True,
            "degraded": True,
            "error": _sanitize_detail(str(exc), secrets) or "LLM request failed.",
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
    label = {"gemini": "Gemini", "openai": "OpenAI", "ollama": "Ollama"}.get(
        clean_provider, clean_provider.title()
    )
    secrets = (cfg.get("gemini_api_key", ""), cfg.get("openai_api_key", ""))

    def _probe_ok(raw: str) -> bool:
        parsed = extract_json_object(raw)
        return isinstance(parsed, dict) and bool(parsed)

    try:
        if clean_provider == "gemini":
            key = api_key.strip() or cfg.get("gemini_api_key") or ""
            mdl = model.strip() or cfg.get("gemini_model") or DEFAULT_MODELS["gemini"]
            if not key:
                return {"ok": True, "valid": False, "provider": "gemini", "model": mdl, "message": "Enter a Gemini API key first."}
            raw = _call_gemini(key, mdl, probe_sys, probe_user, expect_json=True, timeout_s=12.0)
            if not _probe_ok(raw):
                return {"ok": True, "valid": False, "provider": "gemini", "model": mdl, "message": "Gemini responded but the probe was not valid JSON. Check the model name and key permissions."}
            return {"ok": True, "valid": True, "provider": "gemini", "model": mdl, "message": f"Gemini connected ({mdl})."}

        if clean_provider == "openai":
            key = api_key.strip() or cfg.get("openai_api_key") or ""
            mdl = model.strip() or cfg.get("openai_model") or DEFAULT_MODELS["openai"]
            url = base_url.strip() or cfg.get("openai_base_url") or "https://api.openai.com/v1"
            if not key:
                return {"ok": True, "valid": False, "provider": "openai", "model": mdl, "message": "Enter an OpenAI API key first."}
            raw = _call_openai(key, url, mdl, probe_sys, probe_user, expect_json=True, timeout_s=12.0)
            if not _probe_ok(raw):
                return {"ok": True, "valid": False, "provider": "openai", "model": mdl, "message": "OpenAI responded but the probe was not valid JSON. Check the model name and endpoint."}
            return {"ok": True, "valid": True, "provider": "openai", "model": mdl, "message": f"OpenAI connected ({mdl})."}

        url = base_url.strip() or cfg.get("ollama_url") or "http://127.0.0.1:11434"
        mdl = model.strip() or cfg.get("ollama_model") or DEFAULT_MODELS["ollama"]
        models = list_ollama_models(url, timeout_s=5.0)
        raw = _call_ollama(url, mdl, probe_sys, probe_user, expect_json=True, timeout_s=15.0)
        if not _probe_ok(raw):
            return {
                "ok": True,
                "valid": False,
                "provider": "ollama",
                "model": mdl,
                "models": models,
                "message": "Ollama responded but the probe was not valid JSON. Check the model name.",
            }
        note = ""
        if models and mdl not in models and f"{mdl}:latest" not in models:
            note = f" Note: '{mdl}' is not in the installed list: {', '.join(models[:5])}."
        return {
            "ok": True,
            "valid": True,
            "provider": "ollama",
            "model": mdl,
            "models": models,
            "message": f"Ollama connected ({mdl}).{note}",
        }
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:180]
        except Exception:
            pass
        if exc.code in (401, 403):
            headline = f"{label} authentication failed (HTTP {exc.code})."
        elif exc.code == 429:
            headline = f"{label} rate limit reached (HTTP 429)."
        else:
            headline = f"{label} request failed (HTTP {exc.code})."
        detail = _sanitize_detail(detail or exc.reason, secrets)
        return {
            "ok": True,
            "valid": False,
            "provider": clean_provider,
            "message": f"{headline} {detail}".strip(),
        }
    except Exception as exc:
        return {
            "ok": True,
            "valid": False,
            "provider": clean_provider,
            "message": _sanitize_detail(str(exc), secrets) or "Connection failed.",
        }
