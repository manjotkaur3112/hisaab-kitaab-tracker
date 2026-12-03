# Hisaab Kitaab — implementation and readiness report

## Project definition
**Title:** Hisaab Kitaab — Multilingual AI-assisted Farm Worker Ledger  
**Users:** farm owners and invited family/team members.  
**Problem:** maintain worker crop-picking earnings, cash advances, goods purchased for workers, balances and settlements.  
**Inputs:** manual form entries, notebook photos, typed/spoken notes and ledger questions.  
**Outputs:** validated ledger rows, worker balances, settlements, reports and read-only answers based on saved ledger records.  
**Core entities:** User, Worker, Crop, Entry, Payment, Settlement, SmsLog, AIExecution.  
**Important actions:** create/update/delete ledger records, settle worker accounts, invite team members, export reports and send optional worker notifications.

Title approval is an academic sign-off and must be obtained from the project supervisor; code cannot prove approval.

## End-to-end workflow currently present
Manual/photo input → AI extraction where used → normalization and basic schema checks → review screen → user confirmation → existing backend ownership checks and database write → AI gateway audit metadata → frontend result.

The app does **not** yet implement every stage of the requested ideal workflow. In particular, independent multi-model verification, a formal orchestration engine, complete action audit trail and Nimbus deployment remain outstanding.

## Mandatory phase status

| Phase | Status | Evidence / remaining work |
|---|---|---|
| 1. Project definition | Partial | Definition is documented here. Supervisor title approval is external and not evidenced. |
| 2. Full-stack foundation | Partial / largely present | Flask frontend/backend, SQLite persistence, login/register, CRUD, worker ownership checks and reports exist. PostgreSQL URL support and a Gunicorn Procfile are included; CSRF hardening and deployment validation remain. |
| 3. LLM gateway | Partial | Backend gateway supports Gemini, OpenAI-compatible API and local Ollama adapters. Only configured providers work; credentials and provider availability must be supplied/tested. |
| 4. Model selection | Partial | Primary provider plus ordered fallback is implemented. Complexity/latency/cost-based dynamic routing and benchmark comparison are not implemented. |
| 5. Prompt engineering | Partial | System/user prompts and ledger-data-as-untrusted-data instruction are present. Version registry, few-shot examples and prompt decision log remain. |
| 6. Structured output | Partial | JSON parsing and typed/range checks for entries/payments are implemented. Formal versioned JSON Schema, full date/enum constraints and schema-repair retries remain. |
| 7. Multi-stage orchestration | Partial | Photo extraction flows into review and confirmation. General sequential/parallel/conditional orchestration, resumable stages and human-review queue remain. |
| 8. Multi-model verification | Pending | No independent second-model comparison or disagreement workflow is implemented. |
| 9. Deterministic business logic | Partial | Database writes occur in backend routes, worker ownership is checked, and scan output is reviewed before confirmation. Additional limits, duplicate checks for every route and stronger confirmation for sensitive actions remain. |
| 10. Cost/token/context management | Partial | Approximate token counts and configurable cost-rate estimates are recorded. Provider-exact token usage, budget enforcement, caching and long-context chunking/summarization remain. |
| 11. Security/failure handling | Partial | API keys are read from environment, TLS verification remains enabled, and errors are surfaced. Prompt-injection test suite, rate limiting, CSRF protection, idempotency coverage and full outage tests remain. |
| 12. Database/audit/observability | Partial | AIExecution stores provider/model, status, latency, approximate tokens, estimated cost and errors; an audit page is available. Ledger action audit events and workflow-stage-level traces remain. |
| 13. Mandatory evaluation | Pending | The prompt references “10 evaluation tasks in Section 5”, but Section 5 and its 10 task definitions were not included in the supplied material. They must be provided before exact tests and pass/fail evidence can be produced. |
| 14. ByteXL Nimbus deployment | Pending | A generic Gunicorn/WSGI deployment entrypoint and PostgreSQL connection support are included, but no Nimbus account/project/deployment credentials or deployed URL were supplied. Deployment cannot be truthfully marked complete from a local ZIP. |
| 15. Final report/viva | Partial | This report and project README are included. Add actual evaluation evidence, deployment URL/screenshots and supervisor approval after completing those steps. |

## Minimum technical requirements assessment
- Frontend: present; existing mobile-first pages show ledger input, workers, balances and reports. AI audit page added.
- Backend: present; Flask routes control AI calls and ledger operations.
- Database: present; SQLAlchemy models and SQLite local database. Production database setup still required.
- LLM integration: three provider adapters included; only configured and reachable providers are operational.
- Prompt engineering: existing prompts retained; versioning and broader test coverage pending.
- Structured output: basic validation implemented; formal JSON Schema and robust repair flow pending.
- Orchestration: scan-to-review flow exists; general orchestration pending.
- Verification: pending independent model verification.
- Security: secrets remain environment-based and TLS verification is enabled; further security tests and CSRF/rate limiting pending.
- Cost management: approximate token/cost metadata; budgets and provider-exact accounting pending.
- Long context: chat context is currently bounded by row limits; chunking/summarization and token-aware truncation pending.
- Audit: AI request metadata is stored; business-action audit trail pending.
- Deployment: local app only; Nimbus deployment pending.

## Gemini TLS certificate error
`CERTIFICATE_VERIFY_FAILED: self-signed certificate in certificate chain` happens during the TLS handshake, before Gemini can validate the API key. Replacing the API key will not repair an untrusted certificate chain.

Safe troubleshooting:
1. Update packages in the same virtual environment: `python -m pip install --upgrade requests certifi truststore`.
2. Run `python -m backend.diagnose_tls` from the project folder.
3. If the computer/network uses HTTPS inspection (security software, proxy, school/work network), obtain the trusted root CA certificate from the network/device administrator and create a PEM bundle that includes the normal public roots plus that trusted CA. Set `REQUESTS_CA_BUNDLE` to that bundle in `.env`.
4. On Windows, try `USE_SYSTEM_CERT_STORE=1` so Python can use trusted certificates from the Windows certificate store.
5. Test on a different trusted network if allowed. Do not use `verify=False`, disable TLS checks, or paste unknown certificates into the trust store.
6. After TLS works, confirm the configured model ID and API key. The default model is `gemini-3.5-flash-lite`; a bad key/model then produces an HTTP API error rather than a certificate error.

## Local run
1. Extract the ZIP.
2. Create and activate a virtual environment.
3. Install dependencies with `python -m pip install -r requirements.txt`.
4. Copy `.env.example` to `.env` and fill only the providers you intend to use.
5. Run `python -m backend.diagnose_tls` if Gemini HTTPS fails.
6. Start with `python -m backend.app` and open `http://127.0.0.1:5000`.

The ZIP intentionally does not include `instance/hisaab.db`, `instance/secret.key`, `.env`, or private uploaded notebook images. The app creates a fresh database and secret key on first run. To keep your existing records, copy your backed-up original `instance/hisaab.db` and `instance/secret.key` into the extracted project before first launch. Back up your original local database and uploads separately before replacing your current project.
