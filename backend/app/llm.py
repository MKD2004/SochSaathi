"""The one place that talks to Gemini.

Every call uses structured JSON output (a Pydantic response schema) and is validated
here. Policy:
  * transient errors (503 / 429 / 5xx): short backoff, then the next fallback model;
  * schema-invalid output: retry once, then LLMError (callers show a kind error or
    use a safe fallback);
  * the API key never appears in errors or logs.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Optional, TypeVar

from google import genai
from google.genai import errors, types
from pydantic import BaseModel, ValidationError

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

ATTEMPTS_PER_MODEL = 2
BACKOFF_S = 1.5
COOLDOWN_S = 120.0   # skip a model this long after it was overloaded on every attempt
TIMEOUT_S = {"GEMINI_OCR_MODEL": 40.0}   # per request; a hung call fails over like a 503
DEFAULT_TIMEOUT_S = 10.0
BUDGET_S = {"GEMINI_OCR_MODEL": 90.0}   # whole call, all models; text calls have a template to fall back on
DEFAULT_BUDGET_S = 12.0

_cooldown_until: dict[str, float] = {}


class LLMError(RuntimeError):
    """The model could not produce a valid answer. Message is safe to show in logs."""


_client: Optional[genai.Client] = None


def _get_client() -> genai.Client:
    global _client
    if _client is None:
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise LLMError("GEMINI_API_KEY is not set (see .env.example)")
        _client = genai.Client(api_key=key)
    return _client


def models_for(env_var: str) -> list[str]:
    """Primary model from `env_var` (falls back to GEMINI_MODEL), then GEMINI_FALLBACK_MODELS."""
    primary = os.environ.get(env_var) or os.environ.get("GEMINI_MODEL")
    if not primary:
        raise LLMError(f"{env_var} / GEMINI_MODEL is not set (see .env.example)")
    fallbacks = [m.strip() for m in os.environ.get("GEMINI_FALLBACK_MODELS", "").split(",") if m.strip()]
    out: list[str] = []
    for m in [primary, *fallbacks]:
        if m not in out:
            out.append(m)
    return out


def _safe(msg: str) -> str:
    key = os.environ.get("GEMINI_API_KEY")
    return msg.replace(key, "<key>") if key else msg


def generate_json(
    contents: list,
    schema: type[T],
    *,
    model_env: str = "GEMINI_MODEL",
    system: Optional[str] = None,
    temperature: float = 0.0,
) -> tuple[T, str]:
    """Call Gemini and return (validated object, model name used)."""
    client = _get_client()
    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=schema,
        temperature=temperature,
        system_instruction=system,
        http_options=types.HttpOptions(timeout=int(1000 * TIMEOUT_S.get(model_env, DEFAULT_TIMEOUT_S))),
    )
    schema_failures = 0
    last_error = "no model tried"
    candidates = models_for(model_env)
    now = time.monotonic()
    deadline = now + BUDGET_S.get(model_env, DEFAULT_BUDGET_S)
    ready = [m for m in candidates if _cooldown_until.get(m, 0) <= now]
    if not ready and model_env != "GEMINI_OCR_MODEL":
        # Text calls have a code fallback: don't make the student wait on models we know are down.
        raise LLMError("all models cooling down after recent failures")
    for model in ready or candidates:   # OCR has no fallback, so it tries cooling models anyway
        transient = 0
        for attempt in range(ATTEMPTS_PER_MODEL):
            if time.monotonic() >= deadline:
                raise LLMError(f"time budget used up; last error: {last_error}")
            try:
                resp = client.models.generate_content(model=model, contents=contents, config=config)
            except errors.APIError as exc:
                last_error = _safe(f"{model}: {exc.code} {getattr(exc, 'status', '')}")
                if exc.code == 429 or exc.code >= 500:
                    log.warning("Gemini transient error, %s (attempt %d)", last_error, attempt + 1)
                    transient += 1
                    if transient == ATTEMPTS_PER_MODEL:
                        _cooldown_until[model] = time.monotonic() + COOLDOWN_S
                    if attempt + 1 < ATTEMPTS_PER_MODEL:
                        time.sleep(min(BACKOFF_S * (attempt + 1), max(0.0, deadline - time.monotonic())))
                    continue
                if exc.code == 404:
                    log.warning("Gemini model not found: %s", model)
                    break
                raise LLMError(last_error) from None
            except Exception as exc:  # network errors and timeouts
                last_error = _safe(f"{model}: {type(exc).__name__}: {exc}")
                log.warning("Gemini call failed, %s", last_error)
                transient += 1
                if transient == ATTEMPTS_PER_MODEL:
                    _cooldown_until[model] = time.monotonic() + COOLDOWN_S
                continue
            try:
                return schema.model_validate_json(resp.text or ""), model
            except ValidationError as exc:
                schema_failures += 1
                last_error = f"{model}: output did not match the schema ({exc.error_count()} errors)"
                log.warning(last_error)
                if schema_failures >= 2:
                    raise LLMError(last_error) from None
    raise LLMError(f"all models unavailable; last error: {last_error}")
