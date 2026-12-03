"""Punjabi/Hindi/English speech transcription and ledger parsing."""
import os
from . import ai

PROMPT = """The user spoke (or typed) a short note about their farm workers' accounts.
It may be in Punjabi, Hindi, English or a mix, and speech recognition may have spelled
words imperfectly. Numbers may be spoken as words (for example "ਚਾਲੀ", "चालीस", "forty").
Today's date is {today}. Words like aaj / ਅੱਜ / आज mean today; kal / ਕੱਲ / कल mean yesterday
when the sentence is in the past tense. If no date is given, use today.
Workers already in the app: {names}
If a spoken name sounds like one of these, use that exact spelling. Otherwise write the
name as heard.

Return ONLY a JSON object:
{{
  "entries":  [{{"worker": "name", "date": "YYYY-MM-DD", "quantity": 0, "rate": 0}}],
  "payments": [{{"worker": "name", "date": "YYYY-MM-DD", "amount": 0,
                "kind": "cash or goods", "item": "", "shop": ""}}]
}}
Rules:
- "entries" = crop picked by a worker (quantity in kg or the unit mentioned). rate = price per
  unit if said, else 0.
- "payments" with kind "cash" = money handed to the worker. kind "goods" = items bought for the
  worker from a shop (put the item and shop name if said, amount = cost).
- Use numbers only (no currency symbols). Never invent anything that was not said.

Note: \"\"\"{text}\"\"\""""


def parse_text(text, known_names, today):
    text = (text or "").strip()[:2000]
    prompt = PROMPT.format(today=today, names=", ".join(known_names) or "(none)", text=text)
    return ai.parse_json(ai.generate([{"parts": [{"text": prompt}]}], json_mode=True, task="voice_entry"))


def _install_system_cert_store():
    if os.environ.get("USE_SYSTEM_CERT_STORE", "").lower() in ("1", "true", "yes"):
        try:
            import truststore
            truststore.inject_into_ssl()
        except ImportError as exc:
            raise ai.AIError("Install truststore: python -m pip install truststore") from exc


def _response_text(response):
    value = getattr(response, "text", None)
    if value:
        return str(value).strip()
    # SDK versions can expose candidate text differently.
    try:
        return str(response.candidates[0].content.parts[0].text).strip()
    except Exception:
        return ""


def transcribe_audio(path, mime_type, language="pa-IN"):
    """Transcribe recorded audio; prefer Gemini 3.5 Transcribe on v1beta.

    If that model is not enabled for the API key, fall back to the configured
    multimodal Gemini chat model. Audio is never converted into a ledger action here.
    """
    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise ai.AIError(
            "Gemini SDK is missing. Run: python -m pip install --upgrade google-genai"
        ) from exc

    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        raise ai.AIError("Gemini is not configured: add GEMINI_API_KEY to .env.")

    _install_system_cert_store()
    try:
        with open(path, "rb") as audio_file:
            audio_bytes = audio_file.read()
        if not audio_bytes:
            raise ai.AIError("The recording is empty. Please record again.")

        # Gemini 3.5 Transcribe is exposed on the Gemini API v1beta surface.
        # Do not call it through Interactions API: that caused the reported 404.
        client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(api_version="v1beta"),
        )
        preferred = os.environ.get("GEMINI_TRANSCRIBE_MODEL", "gemini-3.5-transcribe").strip()
        fallback = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
        models = [preferred]
        if fallback and fallback not in models:
            models.append(fallback)

        lang_hint = {
            "pa-IN": "Punjabi (India), Punjabi Gurmukhi script",
            "hi-IN": "Hindi, Devanagari script",
            "en-US": "English",
        }.get(language, "Punjabi (India), Punjabi Gurmukhi script")
        prompt = (
            "Transcribe the audio exactly as spoken. The expected language is " + lang_hint + ". "
            "If the speaker uses Punjabi, write Punjabi in Gurmukhi script, not Hindi/Devanagari "
            "and do not translate it. Preserve the speaker's actual words, names, quantities, "
            "dates and money amounts. Do not summarize, correct, interpret, or invent words. "
            "Keep Punjabi-English or Punjabi-Hindi code-switching as spoken. If a word is unclear, "
            "mark it as [ਅਸਪਸ਼ਟ] instead of guessing. Return only the transcript."
        )

        last_error = None
        for index, model in enumerate(models):
            try:
                response = client.models.generate_content(
                    model=model,
                    contents=[
                        prompt,
                        types.Part.from_bytes(data=audio_bytes, mime_type=mime_type or "audio/webm"),
                    ],
                )
                transcript = _response_text(response)
                if transcript:
                    return transcript
                last_error = RuntimeError(f"Model {model} returned an empty transcript.")
            except Exception as exc:
                last_error = exc
                msg = str(exc).lower()
                # Only try the general audio-capable Gemini model for model/API availability errors.
                if index == 0 and len(models) > 1 and (
                    "404" in msg or "not_found" in msg or "not found" in msg
                    or "unsupported" in msg or "api version" in msg
                ):
                    continue
                raise

        raise last_error or RuntimeError("No transcription model returned a transcript.")
    except ai.AIError:
        raise
    except Exception as exc:
        message = str(exc)
        if "CERTIFICATE_VERIFY_FAILED" in message or "certificate verify failed" in message.lower():
            raise ai.AIError(
                "Gemini TLS certificate verification failed. Configure a trusted CA certificate; "
                "do not disable SSL verification. " + message[:240]
            ) from exc
        if "404" in message or "NOT_FOUND" in message or "not found" in message.lower():
            raise ai.AIError(
                "Gemini could not access the transcription model on v1beta, and the configured "
                "fallback model also failed. Check that GEMINI_MODEL is enabled for this API key. "
                f"Details: {message[:260]}"
            ) from exc
        raise ai.AIError(f"Punjabi voice transcription failed: {message[:320]}") from exc
    finally:
        try:
            client.close()
        except Exception:
            pass
