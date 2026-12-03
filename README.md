# Hisaab Kitaab (हिसाब किताब) - farm worker accounts with GenAI

Flask app for farmers to track workers' picking (17 crops), cash given, goods taken from shops
and the balance left - in 14 Indian languages, with SMS/WhatsApp to workers, AI features and offline mode.

## Features
- **Login** with mobile + password, **forgot password** (reset link by SMS, valid 1 hour, one use)
- **Shared account**: the owner gets a family code; family/village members register with it and use the same data
- **Team entry**: kilos and cash for many workers on one screen
- **Settle account**: balance becomes zero, a final slip is made, old rows move to "past settlements"
- **Charts**: top pickers, earnings by crop, weekly spending (works offline, no extra libraries)
- **PDF**: slip, settlement slip and full report open the browser print dialog -> "Save as PDF"
  (this keeps Punjabi/Hindi/Tamil... letters correct)
- **Receipt image**: download a polished PNG slip or share it from your phone's share menu;
  SMS messages remain text-only.
- **SMS + WhatsApp** to the worker when details are added (if a phone number is saved), and an
  automatic **weekly report** (default Sunday 18:00 India time)
- **GenAI (Gemini)**: handwritten receipt/ledger photo scan, chat assistant that can also **read answers aloud**
- **AI chat model picker**: choose automatic task-based routing or a configured provider in the chat screen
- **Multi-provider AI**: automatic task-aware routing across Gemini, Groq, and OpenRouter; owners can manage provider enablement, preference, fallback order and live connection checks in **More → AI model settings**. Chat responses show the actual provider, model, latency and any fallback used.
- **Offline mode (PWA)**: install to the home screen; with no internet add entries on "Offline entry",
  they sync automatically when the internet returns (no duplicates)
- 17 crops, 14 languages (Urdu right-to-left), mobile-first design, CSV download

## Run
```
python -m venv venv
venv\Scripts\activate        # Windows   (Mac/Linux: source venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env       # Mac/Linux: cp .env.example .env   then fill in your keys
python -m backend.app
```
Open http://127.0.0.1:5000. An older database from the previous version is upgraded automatically.

## Setup notes
- **Demo mode** (no SMS keys): nothing is really sent; every message is saved in "SMS history".
  While running with `python -m backend.app` (debug), the password-reset link is shown on screen for testing.
- **SMS**: `SMS_PROVIDER=fast2sms` (+ `FAST2SMS_API_KEY`) or `twilio` (+ 3 Twilio values). Indian 10-digit numbers.
- **WhatsApp**: Twilio WhatsApp (`TWILIO_WHATSAPP_FROM`). In the Twilio sandbox every worker must first join the sandbox;
  for real use you need an approved WhatsApp sender/template. To send a receipt image, open the worker's slip,
  choose **Share receipt image**, then select WhatsApp in your phone's share menu. SMS remains text-only.
- **Reset links in real SMS** need `APP_BASE_URL` set to your public address.
- **Weekly reports** use a background thread started by `python -m backend.app`. If you deploy with gunicorn, run
  `flask --app backend.app send-weekly` from a daily/weekly cron job and set `DISABLE_SCHEDULER=1`.
- **Offline/PWA and microphone** need `https` (or localhost) when deployed. Voice reading uses the phone's
  own voices; some languages may not have a voice installed.
- Voice recording uses browser microphone capture plus Gemini audio transcription; typing remains available as a fallback.
- Adding a language: copy `backend/translations/en.txt` to `backend/translations/xx.txt`, translate line by line, and add a row in `backend/translations.py`.

## Project layout
- `backend/`: Flask app and entry point, models, services, tests, and translation data
- `frontend/`: Jinja templates and static assets (CSS, JavaScript, PWA manifest, and icons)
- `instance/`: local database and secret key; `frontend/static/uploads/` stores uploaded images
- `Procfile`, `requirements.txt`: deployment and dependency configuration


## Updated AI gateway and readiness report
- The AI gateway supports Gemini, Groq, and OpenRouter. Configure `LLM_PROVIDER` and `LLM_FALLBACKS` in `.env`.
- Optional Groq settings: `GROQ_API_KEY`, `GROQ_MODEL=qwen/qwen3.8-27b`, `GROQ_BASE_URL=https://api.groq.com/openai/v1`.
- Optional OpenRouter settings: `OPENROUTER_API_KEY`, `OPENROUTER_MODEL=google/gemma-4-26b-a4b-it:free`, `OPENROUTER_BASE_URL=https://openrouter.ai/api/v1`. The default model supports images and structured JSON. OpenRouter's free models have request limits and availability can change; its current limit is 50 free-model requests per day without purchased credits. Enable providers in **More → AI model settings** after adding credentials.
- Free access is not guaranteed: Groq model availability and limits depend on the account, and OpenRouter free-model limits and availability can change. Check current provider terms before use.
- Gemini uses the Google Gen AI SDK Interactions API and defaults to `gemini-3.5-flash-lite`. API keys are environment-only; do not commit `.env`.
- TLS certificate verification is always enabled. For Windows system certificate trust set `USE_SYSTEM_CERT_STORE=1`; for a trusted private CA configure `REQUESTS_CA_BUNDLE` in `.env`.
- Run `python -m backend.diagnose_tls` to test the Gemini host TLS connection without sending your API key.
- Open **More → AI workflow & audit** to view recent provider/model/status/latency/approximate token records.
- See `docs/implementation_status.md` for the honest 15-phase completion matrix and pending ByteXL Nimbus/evaluation work.
\n## Hosted deployment preparation\n- `Procfile` and `wsgi.py` provide a Gunicorn entrypoint.\n- Set `SECRET_KEY`, `DATABASE_URL` (PostgreSQL), `COOKIE_SECURE=1`, `APP_BASE_URL`, and provider credentials in the hosting environment.\n- This is deployment preparation only; a real ByteXL Nimbus deployment and deployed URL still need to be completed and tested in that account.\n

## Voice recording and notebook scan updates

- Voice input now records audio with the browser MediaRecorder and sends it to the authenticated Flask endpoint for Gemini audio transcription. The transcript remains editable; press **Understand** to create the review rows. Microphone access requires HTTPS or localhost and user permission.
- Notebook scan now previews the selected image, checks supported image type and 12 MB size before upload, and sends the image to Gemini for structured extraction.
- For scans with receipt content but no ledger rows, the review page adds an editable expense row. Choose an existing person or add a new one; if the total was not detected, enter it manually before saving.
- Gemini uses the Google Gen AI Python SDK Interactions API. Default model: `gemini-3.5-flash-lite`; change `GEMINI_MODEL` only to a model actually available to your Google AI Studio API key.
- Install updated packages with `python -m pip install -r requirements.txt`.
