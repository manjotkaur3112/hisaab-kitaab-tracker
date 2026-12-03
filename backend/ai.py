"""Backend-controlled LLM gateway for Gemini, Groq and OpenRouter.

TLS verification is always enabled. For private/intercepting CAs configure REQUESTS_CA_BUNDLE
with a PEM bundle containing the public roots plus the trusted private root.
"""
import json
import logging
import os
import re
from dataclasses import dataclass
import time
from datetime import datetime

class AIError(Exception):
    pass


def _text_from_contents(contents):
    chunks = []
    for item in contents or []:
        for part in item.get("parts", []):
            if "text" in part:
                chunks.append(str(part["text"]))
    return "\n".join(chunks)


def _json_valid(data):
    if not isinstance(data, dict):
        raise AIError("AI response must be a JSON object.")
    entries = data.get("entries", [])
    payments = data.get("payments", [])
    if not isinstance(entries, list) or not isinstance(payments, list):
        raise AIError("AI response entries/payments must be lists.")
    for row in entries:
        if not isinstance(row, dict):
            raise AIError("An entry has an invalid format.")
        for key in ("worker", "date", "quantity", "rate"):
            if key not in row:
                raise AIError(f"An entry is missing '{key}'.")
        if not isinstance(row["worker"], str):
            raise AIError("Entry worker must be text.")
        for key in ("quantity", "rate"):
            try:
                row[key] = float(row[key])
            except (TypeError, ValueError):
                raise AIError(f"Entry {key} must be numeric.")
            if row[key] < 0 or row[key] > 1_000_000_000:
                raise AIError(f"Entry {key} is outside the allowed range.")
    for row in payments:
        if not isinstance(row, dict):
            raise AIError("A payment has an invalid format.")
        for key in ("worker", "date", "amount", "kind"):
            if key not in row:
                raise AIError(f"A payment is missing '{key}'.")
        if not isinstance(row["worker"], str):
            raise AIError("Payment worker must be text.")
        try:
            row["amount"] = float(row["amount"])
        except (TypeError, ValueError):
            raise AIError("Payment amount must be numeric.")
        if row["amount"] < 0 or row["amount"] > 1_000_000_000:
            raise AIError("Payment amount is outside the allowed range.")
        if row["kind"] not in ("cash", "goods"):
            raise AIError("Payment kind must be cash or goods.")
    data.setdefault("entries", [])
    data.setdefault("payments", [])
    # Optional receipt/document extraction fields are preserved for the review screen.
    receipt = data.setdefault("receipt", {})
    if receipt is None:
        receipt = data["receipt"] = {}
    if not isinstance(receipt, dict):
        raise AIError("Receipt details must be a JSON object.")
    items = receipt.setdefault("items", [])
    if not isinstance(items, list):
        raise AIError("Receipt items must be a list.")
    for item in items:
        if not isinstance(item, dict):
            raise AIError("A receipt item has an invalid format.")
        item.setdefault("quantity", None)
        item.setdefault("item", "")
        item.setdefault("rate", None)
        item.setdefault("amount", None)
        item.setdefault("confidence", "low")
        item["item"] = str(item.get("item") or "")
    receipt.setdefault("uncertain_fields", [])
    receipt.setdefault("raw_text", "")
    data.setdefault("header", {})
    if not isinstance(data["header"], dict):
        raise AIError("Document header must be an object.")
    return data


def parse_json(text):
    cleaned = re.sub(r"^```(?:json)?|```$", "", str(text).strip(), flags=re.M).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end == -1:
        raise AIError("Could not understand the result. Please try again with clearer input.")
    try:
        data = json.loads(cleaned[start:end + 1])
    except json.JSONDecodeError:
        raise AIError("The AI reply was not valid JSON. Please try again.")
    return _json_valid(data)


def _post_with_retry(url, **kwargs):
    """Retry transient HTTP/network failures a bounded number of times; never disable TLS."""
    import requests
    retry_statuses = {429, 500, 502, 503, 504}
    last_error = None
    for attempt in range(3):
        try:
            response = requests.post(url, **kwargs)
            if response.status_code not in retry_statuses or attempt == 2:
                return response
            retry_after = response.headers.get("Retry-After")
            try:
                delay = min(max(float(retry_after), 0), 8) if retry_after else 2 ** attempt
            except (TypeError, ValueError):
                delay = 2 ** attempt
            time.sleep(delay)
        except requests.exceptions.SSLError:
            raise
        except requests.exceptions.RequestException as exc:
            last_error = exc
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
    if last_error:
        raise last_error


def _gemini(contents, system, json_mode, temperature, model):
    """Call Gemini through Google's current Interactions API and Gen AI SDK."""
    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        raise AIError("Gemini is not configured: add GEMINI_API_KEY to .env.")

    try:
        from google import genai
    except ImportError as exc:
        raise AIError("Gemini SDK is missing. Run: python -m pip install --upgrade google-genai") from exc

    # Interactions accepts typed multimodal content. Keep user text/media separate
    # and place trusted system instructions before the untrusted user content.
    interaction_input = []
    if system:
        interaction_input.append({"type": "text", "text": "SYSTEM INSTRUCTIONS:\n" + str(system)})
    for item in contents or []:
        for part in item.get("parts", []):
            if "text" in part:
                interaction_input.append({"type": "text", "text": str(part["text"])})
            elif "inline_data" in part:
                media = part["inline_data"]
                mime = media.get("mime_type", "application/octet-stream")
                kind = "image" if mime.startswith("image/") else "audio" if mime.startswith("audio/") else None
                if not kind:
                    raise AIError(f"Gemini cannot process this uploaded media type: {mime}")
                interaction_input.append({"type": kind, "mime_type": mime,
                                          "data": media.get("data", "")})
    if json_mode:
        interaction_input.append({"type": "text", "text": "Return only one valid JSON object. Do not use Markdown fences or add explanations."})

    client = None
    try:
        client = genai.Client(api_key=key)
        request = {"model": model, "input": interaction_input}
        if json_mode:
            request["response_format"] = {
                "type": "text",
                "mime_type": "application/json",
            }
        interaction = client.interactions.create(**request)
        result_text = getattr(interaction, "output_text", None)
        if not result_text:
            raise AIError("Gemini returned no text. Please try a clearer photo or recording.")
        usage = getattr(interaction, "usage", None) or {}
        if not isinstance(usage, dict):
            usage = getattr(usage, "model_dump", lambda: {})() or {}
        actual_model = str(getattr(interaction, "model", None) or model)
        return str(result_text).strip(), usage, actual_model
    except AIError:
        raise
    except Exception as exc:
        message = str(exc)
        if "CERTIFICATE_VERIFY_FAILED" in message or "certificate verify failed" in message.lower():
            raise AIError("Gemini TLS certificate verification failed. Configure REQUESTS_CA_BUNDLE / SSL_CERT_FILE with your trusted certificate, or try a trusted network. Do not disable SSL verification. Details: " + message[:220]) from exc
        if "404" in message or "NOT_FOUND" in message:
            raise AIError(f"Gemini model '{model}' is not available for this API key. Check available models in Google AI Studio and set GEMINI_MODEL in .env. Details: {message[:220]}") from exc
        raise AIError(f"Gemini request failed: {message[:350]}") from exc
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass


def _openai_compatible(contents, system, json_mode, temperature, provider):
    import requests
    configs = {
        "groq": ("GROQ_BASE_URL", "https://api.groq.com/openai/v1",
                 ("GROQ_API_KEY",), "GROQ_MODEL", "qwen/qwen3.8-27b"),
        "openrouter": ("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1",
                       ("OPENROUTER_API_KEY",), "OPENROUTER_MODEL",
                       "google/gemma-4-26b-a4b-it:free"),
    }
    config = configs.get(provider)
    if not config:
        raise AIError(f"Unsupported OpenAI-compatible provider: {provider}")
    base_env, default_base, key_names, model_env, default_model = config
    base = os.environ.get(base_env, default_base).rstrip("/")
    key = next((os.environ.get(name) for name in key_names if os.environ.get(name)), None)
    model = os.environ.get(model_env, default_model).strip()
    if not key:
        raise AIError(f"{PROVIDER_LABELS[provider]} is not configured: add {key_names[0]} to .env.")
    headers = {"Authorization": f"Bearer {key}"}
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    for item in contents or []:
        role = "assistant" if item.get("role") in ("model", "assistant") else "user"
        pieces = []
        for part in item.get("parts", []):
            if "text" in part:
                pieces.append({"type": "text", "text": str(part["text"])})
            elif "inline_data" in part:
                raw = part["inline_data"]
                pieces.append({"type": "image_url", "image_url": {
                    "url": f"data:{raw.get('mime_type','image/jpeg')};base64,{raw.get('data','')}"}})
        content = pieces if any(p.get("type") != "text" for p in pieces) else "\n".join(
            p.get("text", "") for p in pieces)
        messages.append({"role": role, "content": content})
    token_limit = int(os.environ.get("AI_MAX_OUTPUT_TOKENS", "2048"))
    payload = {"model": model, "messages": messages, "temperature": temperature,
               "top_p": float(os.environ.get("AI_TOP_P", "0.9"))}
    payload["max_completion_tokens" if provider == "groq" else "max_tokens"] = token_limit
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    endpoint = base + "/chat/completions"
    response = _post_with_retry(endpoint, json=payload, headers=headers, timeout=(15, 120),
                                 verify=os.environ.get("REQUESTS_CA_BUNDLE") or True)
    if response.status_code >= 400:
        raise AIError(f"{PROVIDER_LABELS[provider]} error ({response.status_code}): {response.text[:300]}")
    result = response.json()
    text = result.get("choices", [{}])[0].get("message", {}).get("content", "")
    actual_model = str(result.get("model") or model)
    usage = result.get("usage", {})
    if not text:
        raise AIError(f"{provider.title()} returned no text.")
    return text.strip(), usage, actual_model


def _audit(provider, model, status, started, input_chars, output_chars=0, error="", task="general"):
    try:
        from flask import has_request_context, session
        from .models import AIExecution, db
        from flask import current_app
        if current_app and current_app.config.get("SQLALCHEMY_DATABASE_URI"):
            record = AIExecution(
                user_id=session.get("uid") if has_request_context() else None,
                provider=provider, model=model, task=str(task or "general")[:40],
                status=status, latency_ms=int((time.monotonic()-started)*1000),
                input_chars=input_chars, output_chars=output_chars,
                input_tokens_est=max(1, input_chars // 4),
                output_tokens_est=max(0, output_chars // 4),
                estimated_cost_usd=(
                    (max(1, input_chars // 4) * float(os.environ.get("AI_INPUT_USD_PER_1M", "0")) +
                     max(0, output_chars // 4) * float(os.environ.get("AI_OUTPUT_USD_PER_1M", "0"))) / 1_000_000
                ), error=str(error)[:500])
            db.session.add(record)
            db.session.commit()
    except Exception:
        try:
            from .models import db
            db.session.rollback()
        except Exception:
            pass


PROVIDERS = ("gemini", "groq", "openrouter")
PROVIDER_LABELS = {
    "gemini": "Google Gemini",
    "groq": "Groq",
    "openrouter": "OpenRouter",
}
_logger = logging.getLogger(__name__)


@dataclass
class AIResult:
    text: str
    provider: str
    model: str
    latency_ms: int
    fallback_used: bool
    fallback_from: list
    status_warning: str = ""


def _default_provider_settings():
    preferred = os.environ.get("LLM_PROVIDER", "gemini").strip().lower()
    if preferred not in PROVIDERS:
        preferred = "gemini"
    fallback = list(dict.fromkeys(
        p.strip().lower() for p in os.environ.get("LLM_FALLBACKS", "").split(",")
        if p.strip() in PROVIDERS))
    fallback.extend(p for p in PROVIDERS if p not in fallback)
    return {
        "mode": "auto",
        "preferred_provider": preferred,
        "enabled_providers": list(PROVIDERS),
        "fallback_order": fallback,
    }


def provider_settings(owner_id=None):
    """Load per-owner routing settings, falling back to environment defaults."""
    if owner_id is None:
        try:
            from flask import g, has_request_context
            owner = getattr(g, "owner", None) if has_request_context() else None
            owner_id = getattr(owner, "id", None)
        except ImportError:
            owner_id = None
    defaults = _default_provider_settings()
    if owner_id is None:
        return defaults

    from .models import AIProviderSettings, db
    row = db.session.get(AIProviderSettings, owner_id)
    if row is None:
        return defaults
    try:
        enabled = json.loads(row.enabled_providers)
        fallback = json.loads(row.fallback_order)
    except (TypeError, ValueError) as exc:
        raise AIError("AI routing settings are invalid. Save the AI settings again.") from exc
    if (row.mode not in ("auto", "preferred")
            or not isinstance(enabled, list) or not isinstance(fallback, list)
            or any(not isinstance(p, str) for p in enabled + fallback)):
        raise AIError("AI routing settings are invalid. Save the AI settings again.")
    removed_provider_enabled = (
        row.preferred_provider in ("openai", "ollama", "huggingface")
        or any(p in ("openai", "ollama", "huggingface") for p in enabled)
    )
    enabled = [provider for provider in enabled if provider in PROVIDERS]
    if removed_provider_enabled:
        enabled.extend(provider for provider in ("groq", "openrouter") if provider not in enabled)
    if not enabled:
        enabled = list(PROVIDERS)
    fallback = [provider for provider in fallback if provider in PROVIDERS]
    fallback += [provider for provider in PROVIDERS if provider not in fallback]
    preferred_provider = row.preferred_provider
    if (preferred_provider not in enabled or preferred_provider not in PROVIDERS
            or not provider_configured(preferred_provider)):
        preferred_provider = next(
            (provider for provider in enabled if provider_configured(provider)),
            "groq",
        )
    return {
        "mode": row.mode,
        "preferred_provider": preferred_provider,
        "enabled_providers": enabled,
        "fallback_order": fallback,
    }


def _model_name(provider):
    return {
        "gemini": os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip(),
        "groq": os.environ.get("GROQ_MODEL", "qwen/qwen3.8-27b").strip(),
        "openrouter": os.environ.get(
            "OPENROUTER_MODEL", "google/gemma-4-26b-a4b-it:free").strip(),
    }[provider]


def provider_configured(provider):
    """Check local configuration only; this does not imply a successful connection."""
    model = _model_name(provider)
    if not model:
        return False
    if provider == "gemini":
        return bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
    if provider == "groq":
        return bool(os.environ.get("GROQ_API_KEY"))
    if provider == "openrouter":
        return bool(os.environ.get("OPENROUTER_API_KEY"))
    return False


def provider_enabled(provider, owner_id=None):
    return provider in provider_settings(owner_id)["enabled_providers"]


def provider_statuses(owner_id=None):
    settings = provider_settings(owner_id)
    return [
        {
            "id": provider,
            "name": PROVIDER_LABELS[provider],
            "model": _model_name(provider),
            "configured": provider_configured(provider),
            "enabled": provider in settings["enabled_providers"],
        }
        for provider in PROVIDERS
    ]


def model_options(owner_id=None):
    """Return selectable automatic/provider choices without exposing credentials."""
    options = [("auto", "Automatic (task-based selection)")]
    for info in provider_statuses(owner_id):
        if info["configured"] and info["enabled"]:
            options.append((info["id"], f'{info["name"]} · {info["model"]}'))
    return options


def _is_complex_request(contents):
    text = _text_from_contents(contents).lower()
    complex_terms = ("analyze", "analysis", "compare", "trend", "report", "forecast",
                     "calculate", "detailed", "explain", "summary",
                     "ਵਿਸ਼ਲੇਸ਼ਣ", "ਤੁਲਨਾ", "ਰਿਪੋਰਟ", "ਵਿਸਥਾਰ", "ਹਿਸਾਬ",
                     "विश्लेषण", "तुलना", "रिपोर्ट", "विस्तार", "गणना")
    return len(text) > 180 or any(term in text for term in complex_terms)


def _supports_task(provider, task):
    if task != "photo_scan":
        return True
    model = _model_name(provider).lower()
    if provider == "gemini":
        return not any(marker in model for marker in ("embedding", "transcribe", "tts"))
    if provider == "groq":
        return any(marker in model for marker in ("qwen3.8-27b", "muse-spark-open", "vision"))
    if provider == "openrouter":
        return any(marker in model for marker in ("gemma-4", "vision", "vl"))
    return False


def _latency_rank(provider, task, owner_id):
    if owner_id is None:
        return None
    try:
        from flask import has_request_context, session
        from .models import AIExecution
        user_id = session.get("uid", owner_id) if has_request_context() else owner_id
        rows = (AIExecution.query.filter_by(user_id=user_id, provider=provider, task=task)
                .filter(AIExecution.status.in_(("success", "fallback")))
                .order_by(AIExecution.created_at.desc()).limit(5).all())
        return sum(row.latency_ms for row in rows) / len(rows) if rows else None
    except Exception as exc:
        raise AIError(f"Could not read recent AI response times: {exc}") from exc


def _rank_by_latency(providers, task, owner_id):
    ranked = []
    for priority, provider in enumerate(providers):
        latency = _latency_rank(provider, task, owner_id)
        ranked.append((latency is None, latency if latency is not None else 0,
                       priority, provider))
    return [row[3] for row in sorted(ranked)]


def _candidate_providers(task, contents, owner_id=None, provider_override=None,
                         allow_disabled=False):
    settings = provider_settings(owner_id)
    enabled = set(settings["enabled_providers"])
    if provider_override:
        if provider_override not in PROVIDERS:
            raise AIError("Unknown AI provider selection.")
        if not allow_disabled and provider_override not in enabled:
            raise AIError(f"{PROVIDER_LABELS[provider_override]} is disabled in AI Settings.")
        first = [provider_override]
    elif settings["mode"] == "preferred":
        first = [settings["preferred_provider"]]
    elif task == "photo_scan":
        first = ["gemini"]
    elif task == "voice_entry":
        first = ["groq", "gemini", "openrouter"]
    elif task == "ledger_chat" and _is_complex_request(contents):
        first = _rank_by_latency(["groq", "openrouter", "gemini"], task, owner_id)
    elif task == "ledger_chat":
        first = _rank_by_latency(["groq", "openrouter", "gemini"], task, owner_id)
    else:
        first = [settings["preferred_provider"]]

    order = list(dict.fromkeys(first + settings["fallback_order"] + list(PROVIDERS)))
    candidates = []
    for provider in order:
        if provider in candidates or (not allow_disabled and provider not in enabled):
            continue
        if provider_configured(provider) and _supports_task(provider, task):
            candidates.append(provider)
    if not candidates:
        if task == "photo_scan":
            raise AIError("No enabled, configured vision-capable AI model is available.")
        raise AIError("No enabled, configured AI provider is available. Check AI Settings and .env.")
    return candidates


def route_plan(task, text, owner_id=None, provider_override=None):
    """Choose one deterministic first provider/model for a task without claiming it is connected."""
    contents = [{"parts": [{"text": str(text or "")}]}]
    provider = _candidate_providers(task, contents, owner_id, provider_override)[0]
    return {
        "provider": provider,
        "provider_name": PROVIDER_LABELS[provider],
        "model": _model_name(provider),
    }


def _safe_error(error):
    message = str(error)
    for name in (
        "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "GROQ_API_KEY",
        "OPENROUTER_API_KEY",
        "HF_TOKEN", "HUGGINGFACE_API_KEY",
    ):
        secret = os.environ.get(name)
        if secret:
            message = message.replace(secret, "[REDACTED]")
    message = re.sub(r"(?i)(authorization\s*[:=]\s*bearer\s+)[^\s,;]+",
                     r"\1[REDACTED]", message)
    message = re.sub(r"(?i)(https?://)[^\s/@]+(?::[^\s/@]*)?@",
                     r"\1[REDACTED]@", message)
    message = re.sub(r"(?i)([?&](?:api[_-]?key|token|access_token|password|secret)=)[^&\s]+",
                     r"\1[REDACTED]", message)
    return message[:500]


def _record_provider_health(provider, configured_model, actual_model, status, latency_ms, error=""):
    from .models import AIProviderHealth, db
    row = db.session.get(AIProviderHealth, provider)
    if row is None:
        row = AIProviderHealth(provider=provider)
        db.session.add(row)
    now = datetime.utcnow()
    row.status = status
    row.last_checked_at = now
    row.last_latency_ms = latency_ms
    row.last_model = actual_model
    row.configured_model = configured_model
    row.last_error = _safe_error(error) if error else ""
    if status == "connected":
        row.last_success_at = now
    db.session.commit()


def _try_record_provider_health(provider, configured_model, actual_model, status, latency_ms, error=""):
    try:
        _record_provider_health(provider, configured_model, actual_model, status, latency_ms, error)
        return ""
    except Exception as exc:
        try:
            from .models import db
            db.session.rollback()
        except Exception as rollback_error:
            _logger.error("Could not roll back %s provider status update: %s",
                          provider, _safe_error(rollback_error))
        warning = "Provider status could not be saved; connection state may be stale."
        _logger.error("Could not save %s provider status: %s", provider, _safe_error(exc))
        return warning


def generate_with_metadata(contents, system=None, json_mode=False, temperature=0.0,
                           task="general", provider_override=None, owner_id=None,
                           allow_fallback=True, allow_disabled=False):
    """Run a deterministic provider sequence and return the actual provider/model metadata."""
    if os.environ.get("USE_SYSTEM_CERT_STORE", "").lower() in ("1", "true", "yes"):
        try:
            import truststore
            truststore.inject_into_ssl()
        except ImportError as exc:
            raise AIError("USE_SYSTEM_CERT_STORE is enabled; install truststore with python -m pip install truststore.") from exc

    if owner_id is None:
        try:
            from flask import g, has_request_context
            owner = getattr(g, "owner", None) if has_request_context() else None
            owner_id = getattr(owner, "id", None)
        except ImportError:
            owner_id = None

    providers = _candidate_providers(task, contents, owner_id, provider_override, allow_disabled)
    if not allow_fallback:
        providers = providers[:1]
    text_in = _text_from_contents(contents)
    input_chars = len(text_in) + len(system or "")
    failures = []
    errors = []
    status_warnings = []
    started_all = time.monotonic()
    tls_error = None
    for index, provider in enumerate(providers):
        started = time.monotonic()
        model = _model_name(provider)
        try:
            if provider == "gemini":
                response = _gemini(contents, system, json_mode, temperature, model)
                if len(response) == 3:
                    result, usage, model = response
                else:
                    result, usage = response
            elif provider in ("groq", "openrouter"):
                result, usage, model = _openai_compatible(contents, system, json_mode, temperature, provider)
            else:
                raise AIError(f"Unsupported LLM provider: {provider}")
        except Exception as exc:
            safe_error = _safe_error(exc)
            failures.append(provider)
            errors.append((provider, safe_error))
            health_warning = _try_record_provider_health(
                provider, model, model, "error", int((time.monotonic() - started) * 1000), safe_error)
            if health_warning:
                status_warnings.append(f"{provider}: {health_warning}")
            _audit(provider, model, "failed", started, input_chars, error=safe_error, task=task)
            if provider == "gemini" and "CERTIFICATE_VERIFY_FAILED" in str(exc):
                tls_error = AIError(
                    "Gemini TLS certificate verification failed. Configure a trusted CA certificate; "
                    "do not disable SSL verification. " + safe_error)
            if not allow_fallback:
                raise AIError(safe_error) from exc
            continue

        elapsed_ms = int((time.monotonic() - started_all) * 1000)
        health_warning = _try_record_provider_health(
            provider, _model_name(provider), model, "connected",
            int((time.monotonic() - started) * 1000))
        if health_warning:
            status_warnings.append(f"{provider}: {health_warning}")
        _audit(provider, model, "fallback" if failures else "success", started,
               input_chars, len(result), task=task)
        return AIResult(
            text=result,
            provider=provider,
            model=model,
            latency_ms=elapsed_ms,
            fallback_used=bool(failures),
            fallback_from=failures,
            status_warning=" ".join(status_warnings),
        )
    if tls_error and len(failures) == len(providers):
        raise tls_error
    details = [f"{provider}: {error}" for provider, error in errors]
    details.extend(status_warnings)
    raise AIError("All enabled AI providers failed. " + "; ".join(details))


def generate(contents, system=None, json_mode=False, temperature=0.0, task="general"):
    """Compatibility wrapper for existing callers that need only generated text."""
    return generate_with_metadata(contents, system, json_mode, temperature, task).text


