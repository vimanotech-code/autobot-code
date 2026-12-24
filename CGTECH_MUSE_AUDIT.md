# CGTech Muse Existing Application Audit

**Assessment date:** 2026-12-24  
**Scope:** Read-only source and test inventory of `/home/neelesh/Documents/NK docs/automation`. No `.env` files or credentials were read. No test suites were executed and no database was accessed.  
**Important identity finding:** The checked-in product is branded **Autobot** in its UI and runtime defaults, not CGTech Muse. It is a single-user personal automation assistant, not currently a multi-tenant AI-agent authoring SaaS.

## A. Executive Summary

The codebase is a coherent, modular FastAPI and Angular application with a persistent chat flow, provider adapters for several LLM protocols, tool calling, Gmail/Outlook integrations, approval-gated mail sending, Telegram/WhatsApp channels, and browser-based web search. The backend has focused tests for these flows and architecture boundary checks. These are useful components to reuse.

The core CGTech Muse objective—users describe an agent conversationally, refine requirements, generate reusable instructions, configure agent-specific tools and knowledge, test, save, and publish—is **not implemented**. The existing assistant settings configure one global assistant. There are no agent CRUD endpoints, workspaces, tenant or user records, per-agent ownership, agent versions, knowledge/document tables, embeddings, vector search, or publish/runtime lifecycle. The project has no Hindi/Hinglish-specific locale, prompt orchestration, or language evaluation; ordinary chat can accept those languages if the configured model supports them, but there is no product-level guarantee.

This code is a good single-user prototype foundation, but it is not commercially deployable as a shared SaaS. A single admin bearer token gates most APIs. All persisted conversations, connected accounts, providers, and settings share one global namespace. There is no user/session lifecycle, tenant isolation, billing, usage metering, rate limiting, or durable distributed job system. SQLite and in-process channel/OAuth/webhook state also constrain horizontal scaling. Existing protections include Fernet encryption for configured provider/mail/channel secrets, constant-time admin-token comparison, signed WhatsApp webhooks, allow-listed messaging senders, HTML sanitization, bounded agent steps, and approval-gated email sends.

### Conversational builder: exact current state

| Requested step | Current status | Evidence-based assessment |
|---|---|---|
| Understand Hindi/English agent requirements | Missing | Chat is a generic assistant interface. No builder intent schema, language routing, requirement extraction, or builder state exists. |
| Ask relevant follow-up questions | Missing | There is no structured build interview or persisted draft state. A model can ask questions as generic chat, but the app does not guide or validate them. |
| Generate agent instructions | Partial | One global system prompt can be edited manually in Assistant settings. No generation, review, per-agent prompt, or save flow. |
| Configure tools and knowledge sources | Missing | Tool availability is hard-coded to mail and web settings; no user-configurable agent tool registry or knowledge source management. |
| Save an agent | Missing | There is no Agent model/table or agent CRUD API. |
| Test an agent | Partial | The generic chat tests the one configured assistant, not an isolated saved agent draft with its proposed configuration. |
| Publish an agent | Missing | No publish state, deployment endpoint, public runtime, versioning, or channel-to-agent assignment. |

## B. Existing Technology Stack

| Area | Found in repository |
|---|---|
| Backend | Python 3.10+ project using FastAPI (`backend/app/main.py`); project dependency pins currently specify FastAPI 0.162.5 and Uvicorn 0.54.0 in `backend/app/kernel/requirements.txt`. No Laravel/PHP application was found. |
| Frontend | Angular standalone components, TypeScript, RxJS, SCSS; `frontend/package.json` pins Angular 22.x and TypeScript 6.x ranges. UI modules use signals and lazy routes. |
| Database | SQLAlchemy 2 async ORM with aiosqlite and SQLite. Default file is `<data_dir>/autobot.db` (`backend/app/kernel/config.py:11-34`). Tables are created with `Base.metadata.create_all` on startup (`backend/app/main.py:43-45`); no migration framework or migration history was found. |
| Current schema | `settings` (`kernel/db.py:18-23`); `providers` (`modules/llm/models.py:11-20`); `mail_accounts` (`modules/mail/models.py:11-18`); `approvals` (`modules/approvals/models.py:11-21`); `channel_configs` (`modules/channels/models.py:9-15`); `conversations` and `messages` (`modules/chat/models.py:12-40`). No users, workspaces, agents, documents, chunks, usage, plans, or subscriptions. |
| LLM providers | OpenAI-compatible adapter, Anthropic Messages API, and Google Gemini adapter are registered in `modules/llm/`; OpenAI, xAI/Grok, OpenRouter, Ollama, and custom compatible endpoints are represented by provider kinds. Provider IDs and model IDs are configurable. Inspect `modules/llm/registry.py`, `openai_compat.py`, `anthropic.py`, and `gemini.py`. |
| Ollama | Supported through the OpenAI-compatible adapter and provider configuration; there is no separate Ollama service/client or lifecycle. See `modules/llm/registry.py` and `modules/llm/openai_compat.py`. |
| API architecture | JSON REST endpoints under `/api`, one SSE stream at `POST /api/chat`, unauthenticated health endpoint, public OAuth callback, and signed WhatsApp webhook routes. Routers are composed in `main.py:20-21, 53-56`. |
| Authentication | One admin bearer token. It is generated or supplied by `AUTOBOT_ADMIN_TOKEN`, compared in constant time by `require_admin` (`kernel/config.py:46-52`, `kernel/security.py:49-57`). Frontend login stores the token via `frontend/src/app/core/auth.ts`; there are no user accounts, roles, or OAuth login sessions. |
| Authorization | Route-level admin dependency on `/api` routers. No resource ownership checks because no per-user ownership model exists. WhatsApp inbound requests instead require a valid Meta signature; Telegram/WhatsApp sender allow-lists are enforced in channel handling. |
| Queue/background jobs | No Celery, RQ, Redis queue, or durable job table. `channels/module.py:21-28` starts an in-process mail poller; WhatsApp uses `asyncio.create_task` in `channels/webhooks.py`. Telegram long polling and webhooks are process-local. |
| Cache | No external cache. Some runtime state is held in `Ctx` dictionaries (`kernel/context.py:46-50`) and browser sessions in module runtime state. |
| Third-party integrations | Gmail REST/OAuth, Microsoft Graph/OAuth, Telegram Bot API, WhatsApp Meta Cloud API, LLM APIs, browser automation via Playwright/Chrome and web search engines. No payment/billing integration. |

## C. Feature-wise Audit Table

“Complete” here means the scoped feature has a concrete implementation and focused automated test evidence in the repository, not that it is production-ready. Tests were inspected, not executed in this audit. “Needs Testing” indicates important external/live behavior is explicitly unverified or a meaningful test gap remains.

| Feature | Status | Evidence | Remaining work |
|---|---|---|---|
| Web chat and SSE | Complete | `backend/app/modules/chat/router.py:115-205`; `chat/agent.py:62-127`; `chat/tests/test_chat_api.py:4-38`; Angular chat in `frontend/src/app/modules/chat/`. | Add concurrent-request, disconnect, long-response, and deployed-proxy coverage; harden per-user access once accounts exist. |
| Conversation history | Partial | Conversation/message schema in `chat/models.py:12-40`; CRUD and list routes in `chat/router.py:136-174`; existing persistence/history test `chat/tests/test_chat_api.py:4-18`. | Data is global and capped at the latest 40 messages for model context; no tenant ownership, retention controls, summarization, export, or privacy deletion workflow. |
| LLM provider configuration | Complete | CRUD/probe/model endpoints `llm/router.py:21-175`; provider model and secret storage `llm/models.py`; tests `llm/tests/test_providers_api.py`. | Add tenant-scoped credentials, credential rotation audit, model capability checks and provider-level operational telemetry. |
| LLM streaming and tool calling | Complete | Protocol adapters in `llm/openai_compat.py`, `llm/anthropic.py`, `llm/gemini.py`; bounded tool loop `chat/agent.py:76-127`; adapter and agent tool tests. | Verify current live provider API behavior and add robust limits/timeouts/cancellation and production metrics. README states external services were verified with fakes, not live services. |
| Ollama integration | Partial | OpenAI-compatible endpoint/provider support (`llm/registry.py`, `llm/openai_compat.py`); README documents local Ollama. | Add deployment discovery/health guidance and live integration matrix for common Ollama tool-call models; not tested here against a local model. |
| Agent creation and management | Missing | No Agent model or agent CRUD route found. `chat/router.py:21-44` edits a global `agent` setting. Assistant UI is a global settings form (`frontend/src/app/modules/assistant/assistant.ts:15-61`). | Create agent domain/API/UI with ownership, lifecycle and versioning. |
| Agent instructions/configuration | Partial | One shared prompt/default provider/model/tool toggles at `kernel/context.py:19-37`, API at `chat/router.py:21-44`, UI at `assistant/assistant.ts`. | Make configuration per agent; validate settings; support draft generation and review history. |
| Memory | Partial | Conversation turns persist in SQLite and a bounded recent history is sent (`chat/agent.py:50-59`, `76-80`); README describes last 40 messages. | No durable semantic/user memory, summaries, retention controls, memory consent or tenant isolation. |
| Knowledge base/document upload | Missing | No document upload routes, file storage, parser, chunk table, embeddings or vector index found. | Design secure ingest, extraction, indexing, ACL propagation, deletion and retrieval evaluation. |
| RAG | Missing | No embedding/retrieval implementation; models filter embedding-only provider models (`llm/openai_compat.py`, `llm/gemini.py`) rather than offering an embedding pipeline. | Add ingestion, chunking, embeddings/vector search, citation grounding, tenant ACLs and test corpus. |
| Tool/function calling | Partial | Protocol-level tool call normalization and fixed mail/web tool specs (`chat/tools.py:27-75`, `104-117`; adapters). `chat/tests/test_agent_tools.py`, `test_web_tools.py`. | Tool set is global and fixed; no per-agent tool authoring, OpenAPI/function registry, credentials boundary, permissions, sandbox, or tool marketplace. |
| Web search/browser | Complete | Playwright browser implementation `chat/browser.py`; settings and routes `chat/router.py:47-112`; private-address/sensitive-step tests `chat/tests/test_web_tools.py`. | Run live service/deployment tests, bound concurrency/resource use, and review SSRF/DNS rebinding behavior under production networking. |
| Email tools and approvals | Complete | Fixed tools in `chat/tools.py:27-44, 158-184`; approval API/service `approvals/router.py`, `approvals/service.py`; tests `chat/tests/test_agent_tools.py`, `approvals/tests/test_approvals.py`. | Approval decisions are global admin decisions; add tenant/user attribution, audit records, idempotency/race controls, and provider live tests. |
| Gmail/Outlook integration | Partial | OAuth PKCE and refresh in `mail/oauth.py`; REST clients in `mail/gmail.py` and `mail/outlook.py`; fake-shape OAuth tests in `mail/tests/test_oauth.py`. | No live provider validation in stated project limitations; add operational token revocation, mailbox consent UX and security review. |
| Telegram integration | Partial | Adapter and polling in `channels/telegram.py`, lifecycle in `channels/manager.py`; management routes `channels/router.py`; fake API tests `channels/tests/test_channels.py`. | Explicitly not live-tested per README; single-process polling and plain-text replies; no per-tenant bot/account isolation. |
| WhatsApp integration | Partial | Meta webhook validation/signature and dispatch in `channels/webhooks.py`; tests for signed/forged payloads in `channels/tests/test_channels.py`. | Public HTTPS/Meta configuration required and explicitly not live-tested; in-memory deduplication is non-durable and process-local. |
| User/workspace management | Missing | No user/workspace tables, APIs, routes or UI. Login form asks for one admin token (`frontend/src/app/layout/login.ts:10-23`). | Implement identity, membership, roles, invitations, workspace lifecycle and access-control policy. |
| Admin dashboard | Partial | Settings pages provide provider, mail, channels, assistant, web, approvals configuration; route composition `frontend/src/app/app.routes.ts:12-31`. No metrics/operations dashboard or user management. | Build SaaS admin/operator views, tenant management, usage/billing visibility, health and audit events. |
| Automated tests | Partial | Existing focused backend tests across modules and architecture rules. `rg` inventory found 59 test functions in Python test files (including architecture checks). `frontend/package.json` has `ng test`, but no frontend `*.spec.*` files were found in the source inventory. | Audit claims against CI configuration and run in a later verification pass; add frontend behavior/e2e, tenant/auth/abuse/security and migration tests. No tests were run during this read-only audit. |

## D. Architecture Assessment

The backend uses a simple modular monolith: each feature has models, routes, module registration, and tests; `main.py` is the composition root; modules communicate through a shared context and an in-process event bus. `backend/tests/test_architecture.py` enforces imports and module documentation/tests. The frontend mirrors feature modules and composes routes centrally in `frontend/src/app/app.routes.ts`.

This is a reasonable prototype structure and should be retained. Its primary architectural mismatch is domain scope: “chat” owns the one assistant loop and conversations, but there is no agent definition/runtime boundary. For Muse, an Agent should become a first-class domain with immutable or versioned configuration, then chat/test/publish sessions should reference an agent version. Avoid turning `settings` into a generic catch-all for agent definitions.

Persistence and runtime state assume one application process. SQLite is suitable for local development and a single-user installation, while in-memory OAuth states, Telegram pollers, WhatsApp deduplication and browser sessions do not coordinate across workers. `create_all` bootstrapping does not provide safe upgrades or rollback. The current process-wide `httpx.AsyncClient(timeout=300)` in `main.py:34` is shared across providers and services; production needs service-specific timeout/retry policies and observability.

## E. Database and API Assessment

The schema is small and readable, with SQLAlchemy models separated by module. Conversation-to-message is a cascading relationship; conversation provider uses a foreign key. Other important associations are weak or absent: approval `conversation_id` is an integer without a declared FK, and there are no user/workspace/agent foreign keys. Global settings are key/value JSON. There is no migration tool or schema version mechanism.

The API validates several inputs with Pydantic bounds (chat content length, temperature, token count, web settings, send payloads), but validation coverage is inconsistent. For example, provider update assigns `body.kind` without rechecking `PROVIDER_KINDS` (contrast create route at `llm/router.py:49-59` and update at `:65-77`); generic resource IDs have no ownership checks by design. API errors sometimes include truncated upstream exception text. Add consistent schemas, structured error responses, request IDs, and domain-level authorization before adding external users.

Current principal endpoints include:

- `/api/auth/check`, `/api/health` — kernel health/auth check (`kernel/router.py`, `main.py`).
- `/api/providers*`, `/api/provider-kinds` — model provider management (`llm/router.py`).
- `/api/settings/agent`, `/api/settings/web`, `/api/conversations*`, `/api/chat` — global assistant settings/chat (`chat/router.py`).
- `/api/mail*`, `/api/oauth/{kind}/callback` — mailbox config/connect (`mail/router.py`, `mail/public.py`).
- `/api/approvals*` — approval list/decision (`approvals/router.py`).
- `/api/channels*`, `/webhooks/whatsapp` — channel administration and inbound webhook (`channels/router.py`, `channels/webhooks.py`).

## F. Security Assessment

### Positive controls observed

- API keys, OAuth tokens and channel configuration are encrypted with Fernet at rest (`kernel/security.py:17-46`); admin tokens use constant-time comparison (`:49-55`).
- WhatsApp POSTs require HMAC signature verification; tests cover unsigned/forged requests (`channels/webhooks.py:39-47`, `channels/tests/test_channels.py`).
- Channel senders are allow-listed in shared inbound handling (`channels/handler.py`); email sending is an approval request and approval commands are parsed outside the model (`chat/tools.py:37-44`, `approvals/service.py`).
- Email and web page content are wrapped as untrusted input; frontend markdown uses DOMPurify (`frontend/src/app/shared/markdown.ts`). Browser navigation has public URL checks and sensitive action blocking (`chat/browser.py`, `chat/tests/test_web_tools.py`).
- Agent tool steps are bounded by configuration (`chat/agent.py:76-127`).

### Material risks and gaps

- **Single shared credential:** The admin token is the only identity and authorization boundary. It is not suitable for a public SaaS; compromise grants access to every configured mailbox, conversation and provider. Login token storage is implemented in `frontend/src/app/core/auth.ts`; use a proper identity/session design before multi-user exposure.
- **No tenant isolation or ownership:** all API callers with the admin token can access all conversation IDs, provider records, approvals and settings. This is expected in the present single-admin app but becomes a critical cross-tenant risk if a user layer is added without pervasive query scoping.
- **No rate limiting/abuse quotas:** no request throttling, per-user/provider budgets, or concurrency guards were found. Expensive LLM and browser operations can be repeatedly triggered.
- **No audit trail:** approval outcomes and settings are persisted, but there is no general actor/action audit log, access event history, or security event monitoring.
- **Secret/key operations:** the encryption key is a local file or environment setting and should be managed with production secret management, backups and rotation procedures. Do not lose the key when restoring encrypted database backups.
- **Process-local state:** OAuth state is in `Ctx.oauth_states`; webhook deduplication is in `Ctx.seen_messages`; both fail across restart or multiple workers. OAuth callback is unauthenticated by design and relies on signed, expiring state (`mail/public.py:1-27`, `mail/oauth.py:48-63,84-87`).
- **Input and output boundaries:** provider update kind is not validated like provider create; verify provider custom `base_url` SSRF restrictions and DNS rebinding protections. Browser URL checks are a positive control, but deployment egress rules remain important. Confirm error messages do not disclose sensitive upstream response data before public deployment.
- **Frontend/deployment:** the app requires HTTPS in any internet deployment; CORS defaults to localhost:4200 (`kernel/config.py:17-22`). Review reverse proxy headers, secure browser storage/CSP, CSRF posture if moving from bearer tokens to cookies, and production CORS allow-lists.
- **No dependency vulnerability scan evidence:** version pins exist, but no lock/security scan or CI evidence was inspected. The frontend package lock is present; backend requirements are pinned by module, yet transitive dependency scanning remains needed.

No credentials or `.env` contents are included in this report.

## G. SaaS Readiness Assessment

| Capability | Assessment |
|---|---|
| Multiple users | Not ready: one admin token, no identity/account lifecycle. |
| Tenant isolation | Not ready: no tenant key or ownership constraints in schema/query paths. |
| Workspaces | Missing. |
| Agent ownership | Missing; there are no agents. |
| API authentication | Prototype only: global bearer secret. No user-scoped API keys, OAuth/OIDC, roles, revocation or sessions. |
| Usage tracking | Missing as a product capability. Provider adapters may receive usage metadata, but agent loop does not persist it for accounting. |
| Subscription/billing | Missing: no plans, entitlements, payment provider, invoice/webhook or billing state. |
| Rate limits/quotas | Missing. |
| Security/privacy | Useful prototype controls, but not SaaS-ready due to shared admin identity, missing tenant isolation, audit and retention controls. |
| Scalability | Prototype: SQLite, one process, in-memory coordination and browser concurrency cap. No queue, distributed cache or worker model. |
| Deployment | Local/self-host launch scripts and static frontend serving exist; no evidence of hardened container/orchestration, migration workflow, production observability, backup/restore or CI/CD. |

## H. Missing Features and Technical Gaps

1. Product identity and navigation: CGTech Muse branding, onboarding, workspace selection and account management.
2. Agent domain: agent CRUD, draft/live states, ownership, versions, revisions, instruction/config schema and safe rollback.
3. Conversational builder orchestration: requirements extraction, structured draft, follow-up question selection, confirmation/edit loop, and Hindi/English/Hinglish quality tests.
4. Per-agent tool configuration and execution policy: registry, credential binding, scopes, approvals, sandbox/timeouts and publish-time validation.
5. Knowledge: upload UX/API, file validation and malware controls, extraction pipeline, chunking, embeddings, vector retrieval, citations and access controls.
6. Test and publish: isolated preview/test chats, tool/knowledge evaluation, deployment/version promotion, public API/widget/channel bindings and rollback.
7. SaaS foundation: users, workspaces, membership/roles, tenant isolation, audit logs, quota/usage metering, billing and rate limits.
8. Production operations: migrations, durable asynchronous jobs, distributed coordination, telemetry, backups/restore, deployment hardening and live integration testing.
9. Quality gaps: frontend tests not present in source inventory; no tests for multi-tenant access, usage accounting, builder completion, billing, migration upgrades or production abuse.

## I. Prioritized Development Roadmap

### P0 — Critical foundation before shared or public deployment

- Implement identity, workspace membership and authorization primitives; define tenant-scoped ownership for all existing data. Do not expose the existing global admin token as a SaaS credential.
- Establish a threat model and resource authorization matrix. Apply workspace filters centrally and add negative cross-tenant tests before migrating existing data.
- Introduce database migrations and a PostgreSQL target with backup/restore and encryption-key recovery procedures.
- Add rate limits, request/concurrency bounds, audit events, safe error handling, production secret management and deployment TLS/CORS/CSP controls.
- Persist external side-effect idempotency and move webhook dedupe/OAuth state to shared storage if running more than one worker.

### P1 — MVP completion for CGTech Muse

- Create Agent, AgentVersion, draft session/builder turn, and test conversation records with tenant/workspace ownership.
- Build the conversational agent-authoring state machine: parse intent into a structured draft, ask targeted missing-field questions, let users review/edit instructions and settings, and persist an agent only after confirmation.
- Add English/Hindi/Hinglish test scenarios for requirement understanding, follow-up quality and generated instruction fidelity. Keep model choice configurable and record prompt/model versions.
- Add per-agent tool selection with a safe initial allow-list (existing mail/web tools can be adapted), plus tool permissions and test-mode isolation.
- Deliver agent preview/testing and a minimal publish lifecycle with versioned deployment and rollback.

### P2 — Commercial SaaS

- Add knowledge ingestion and retrieval with document ownership, lifecycle, deletion, citations and evaluation. Select vector storage only after defining tenant filtering and retention.
- Add usage metering (tokens, tool calls, storage, channel traffic), plan entitlements, billing provider/webhooks, quota enforcement and customer-facing usage pages.
- Move long ingestion and other durable jobs to a queue/worker; add PostgreSQL-backed state, distributed cache/coordination where justified, observability and operational dashboards.
- Expand channel deployment to per-workspace/agent configurations and add secure API keys/widget integrations with scoped permissions.
- Add automated frontend, API, migration, tenant-isolation and live-provider contract test coverage in CI.

### P3 — Advanced enterprise features

- SSO/SAML/OIDC, SCIM, granular RBAC, organization policy and admin audit export.
- Agent release rings, approvals, environment promotion, analytics, eval suites, regression tracking and rollback automation.
- Advanced RAG: hybrid search, reranking, connectors, incremental sync, retention/legal hold and document-level ACL mapping.
- Enterprise deployment options, regional data residency, customer-managed keys, compliance evidence and configurable retention.

## J. Existing Code Reuse Recommendations

- **Keep the modular monolith and composition roots.** Extend the current backend modules and boundary checks rather than replacing the stack.
- **Reuse LLM adapters and normalized tool-call interface** in `backend/app/modules/llm/`; separate provider credentials/configuration by tenant/workspace as the identity layer arrives.
- **Reuse the generic SSE chat and conversation UI** from `backend/app/modules/chat/` and `frontend/src/app/modules/chat/` for agent preview/testing. Add an explicit agent/version context rather than making chat settings global.
- **Reuse the assistant settings UI concepts** as fields in an agent configuration editor; the existing global Assistant page is not an agent manager.
- **Reuse mail approval flows, channel adapters, and web safety controls** as optional tools. Add tool-level permissions, workspace-scoped credentials and durable idempotency before enabling them commercially.
- **Reuse Fernet vault abstraction and tests** as a local baseline, then add production key management and a documented rotation/restore approach.
- **Reuse existing fake provider tests** as protocol contract tests, but supplement them with controlled live smoke tests and resilient external-service behavior tests.

## K. Recommended Next Development Steps

1. Approve a target domain model and access-control design for `User`, `Workspace`, `Membership`, `Agent`, `AgentVersion`, `BuilderSession`, and `UsageEvent` before extending existing global tables.
2. Add migration tooling and define how current local data maps to an initial owner/workspace. Keep existing chat functionality available during migration.
3. Implement tenant-scoped auth and authorization across every API and test cross-tenant denial before adding agent sharing or public endpoints.
4. Build the agent draft schema and conversational builder state machine with explicit completion criteria and user review before save.
5. Ship agent preview/testing using existing chat streaming and tool adapters, then implement versioned publish/rollback.
6. Implement knowledge ingestion/RAG and per-agent tool permissions as separately testable modules.
7. Add usage, quotas, billing, durable jobs and operational monitoring before commercial onboarding.

## Evidence and limits

Primary evidence is the current source tree, especially `backend/app/main.py`, `backend/app/kernel/`, `backend/app/modules/{chat,llm,mail,approvals,channels}/`, `frontend/src/app/`, module test directories, `README.md`, and `FEATURES.md`. Project documentation describes 44 tests, while a source inventory found 59 Python `test_*` functions; these are different counting scopes and the suite was not run. Documentation also says real LLM/mail/Meta services were not used for verification and identifies the application as single-user. This report does not validate the running process at `localhost:8181`, inspect runtime data, or make claims based on a live database.
