# Change log

Every update to Vrik (called Autobot before 2026-12-25), newest first: what changed, why, which files, how it was tested, and its commit.
Add an entry with every change. `git log -p CHANGELOG.md` shows how this log itself evolved.

---

## 2026-12-25 · Per-provider connector tool limit and slow-model warnings
**Status:** not committed. Backend 218 passed (8 new); frontend build exit 0; module check ok. Browser-checked on a
throwaway instance (fake Ollama-style model, temp data): provider form field, the round detail with prompt size,
the wait estimate, the CPU-only note, the tool tip and the live countdown.

**Why.** A local model on a processor without a graphics card took many minutes to start answering because the
message carried the descriptions of ~40 connector tools (~14k tokens), and nothing told the user why.

**What.**
- Providers have an optional "Most connector tools for this provider" (0–128, empty = the Assistant setting). The
  lower of the two wins. A save that leaves the field out keeps the saved value; an explicit empty clears it.
  New column `providers.max_connector_tools`, added on startup to existing databases.
- Each round's `step` event now carries `prompt_tokens` (estimate), and when known `context`, `cpu_only` (Ollama
  `/api/ps`, 2 s timeout, cached 60 s, never fails the chat) and `eta_seconds` (from this provider+model's learned
  reading speed, setting `llm.speed`; tiny samples ignored, outliers damped).
- The Activity panel shows the prompt size, warns when the message nearly fills the model's context or the wait is
  ≥ 1 min, notes CPU-only models, suggests lowering the tool limit when many tools make it slow, and counts down
  ("About N min left…", then a note if it runs well over).

**Limits.** The estimate is chars / 3.5, not a tokenizer. The wait includes queueing behind other apps that use the
same Ollama and the model's thinking time. The context-overflow warning (prompt > 85% of context) was not
exercised in the browser (the demo prompt stayed under the threshold).

**Files.** `backend/app/modules/llm/{models,module,router,runtime}.py`, `backend/app/modules/chat/{agent,tools}.py`,
`backend/testing.py` (fake model answers `/api/ps`), tests `llm/tests/test_model_speed.py`,
`chat/tests/test_activity_steps.py`; frontend `llm/{models,providers}.ts`, `chat/{models,chat,activity}.ts`.

---

## 2026-12-25 · Renamed Autobot to Vrik
**Status:** not committed. Backend 210 passed (6 new); frontend build exit 0; module check ok.

**What.** Every "Autobot" in the app, scripts, docs and code is now "Vrik": UI (title, sidebar, login, chat
placeholder), the assistant's default prompt, API title, log names (`vrik.*`), the MCP client name, the OpenRouter
app title, settings variables (`VRIK_*`), browser storage keys (`vrik.*`), the database file (`data/vrik.db`) and the
connector cache (`~/.cache/vrik/mcp`). Older entries below keep the old name (they are history).

**Existing installs keep working.** On first start `data/autobot.db` (with its journal files) is renamed to
`data/vrik.db` (never overwriting an existing one); `~/.cache/autobot/mcp` moves to `~/.cache/vrik/mcp`; a saved
system prompt that says "Autobot" says "Vrik"; old `AUTOBOT_*` variables are still read (`VRIK_*` wins), also in
`start.sh` and for the secret key; the browser copies `autobot.*` keys to `vrik.*` before the app loads, so nobody
is logged out. Tests: `backend/tests/test_rename_to_vrik.py` (6).

**Not renamed.** Folder names (`automation/`, `backend/`, `frontend/`), the Angular project name `frontend`,
`CGTECH_MUSE_AUDIT.md` (not part of the app) and past changelog entries.

---

## 2026-12-24 · Chat: Activity panel with plain-language errors
**Status:** not committed. Backend 204 passed (3 new); frontend build exit 0; module check ok. Browser-checked on a
throwaway instance (fake model, temp data): 15/15 checks pass: approval waiting → approved → continued; approving
while the reply is still being written; Stop; live web search; reopened chat; narrow-window drawer; light theme.

**What.** A right-hand **Activity** panel in the chat shows what the agent is doing, step by step with live timers:
message sent → thinking (model, round, tools available) → each tool in plain words ("Checking your inbox",
"Using create_issue (github)") with its arguments, live browser step and a result preview → waiting for approval →
writing the answer → answer ready / stopped / failed. Toggle with the **Activity** button (remembered; open by
default on wide screens, a drawer on narrow ones). Reopening a chat lists the tools its last reply used.

**Errors in plain words.** Every failed step, and the chat's error banner, says what went wrong and what to do
(e.g. "Can't reach the AI model: nothing is answering at …; check that Ollama is running", "No email account is
connected: connect Gmail or Outlook in Settings → Mail", "This action may or may not have happened"), with the
original message under "Technical details". Errors written by a connector's server are untrusted and are never
interpreted, only shown in the details.

**Files.** Backend `chat/agent.py` (one `step` event per model round: phase, round, provider, model, tool count; no
conversation content), test `chat/tests/test_activity_steps.py` (new, 2). Frontend `chat/activity.ts` (new),
`chat/errors.ts` (new), `chat/chat.ts`, `chat.html`, `chat.scss`, `chat/models.ts`. Telegram/WhatsApp ignore the
new event. Not shown: a model's hidden reasoning text (the LLM layer does not stream it yet).

**Bug fixed (found by the browser check, from step 6A).** Approving while the assistant was still writing lost the
outcome: that reply had been generated from the chat before the decision, the page skipped continuing because a
reply was streaming, and `/continue` then saw a newer assistant message. Now the agent checks before finishing a
reply whether an approval outcome arrived meanwhile and takes one more round to answer it (`chat/agent.py`, test
`test_decision_while_the_model_is_answering_is_not_lost`; fails without the fix), and the page retries continuing
after the stream ends, only if an outcome is still unanswered.

---

## 2026-12-24 · MCP argument validation: `pattern` enforced safely (follow-up to 6C)
**Status:** not committed. Backend 201 passed (38 new); architecture 4 passed; module check ok; no frontend change.

**Problem.** Step 6C skipped JSON Schema `pattern` (so a server's regular expression could not stall Autobot with
catastrophic backtracking), which let non-matching strings through; several other standard keywords were skipped too.

**Fix.** New `connectors/safe_regex.py`: an ECMA-262 matcher that runs as a Thompson NFA (no backtracking; work at
most pattern size × string length, plus a step budget). Backreferences, lookaround, inline flags and unknown escapes
are refused, never approximated. `validation.py` now enforces `pattern`, `patternProperties`, `propertyNames`,
`uniqueItems`, `multipleOf`, min/maxProperties, dependentRequired/dependentSchemas/dependencies, prefixItems and tuple
`items`, `contains`, if/then/else. A schema the validator cannot fully check (invalid or unsupported pattern,
`unevaluated*`, `$dynamicRef`, external `$ref`) blocks the tool with the reason shown; validation fails closed if
one is met anyway. `execute()` validates again before every send (auto, approved, direct). `format` stays an
annotation (not asserted). Existing assertion in `test_argument_validation.py` that encoded the old skip now
expects the pattern error, within 2 s.

**Files.** `connectors/safe_regex.py` (new), `validation.py`, `metadata.py`, `service.py`, connectors `README.md`;
tests `test_pattern_validation.py` (new, 38), `test_argument_validation.py` (1 assertion updated).

---

## 2026-12-24 · MCP security & reliability, steps 2–6 (C2, C3, H3, C4, H1, H2, H4, H5)
**Status:** committed on branch `security/c1-mcp-sandbox` (hash: `git log -1 -- CHANGELOG.md`). Backend 163 passed, none skipped;
frontend `check:modules` ok; `npm run build` exit 0.

**Step 2 · C2 tool-name collisions.** Connector names must match `^[a-z0-9][a-z0-9_-]{0,29}$` without `__` or a
trailing `_`. Tool names that are not provider-safe get a sanitised name plus a short hash (max 64 chars). Any
model-facing name produced by two tools is blocked for all of them (never "first one wins"); blocked tools show a
badge in Settings → Connectors and cannot run. `find_tool` resolves only an unambiguous name.
Files: `connectors/service.py`, `router.py`, frontend `connectors/*`. Tests: `test_tool_names.py` (6).

**Step 3 · C3 double execution.** Approving is an atomic claim (`pending → running` in one conditional UPDATE), so
two approvals racing (web + Telegram) run the tool once. MCP errors are classified: never sent (retried once on a
fresh session), answered, or uncertain (never retried; the request ends as `unknown` and the user is told the outcome
is unknown). Each call carries an idempotency key in `_meta` (`io.vrik/idempotency-key`).
Files: `connectors/mcp.py`, `service.py`, `approvals/service.py`, `chat/tools.py`, frontend approvals.
Tests: `test_approval_execution.py` (9).

**Step 4 · H3 stale approvals.** Approval payloads record the connector's `uid`, `config_version` and the tool's
definition hash. Before running, every check is repeated (switches, connector exists/enabled/same uid, config
unchanged, tool still exists, not blocked, policy not off, definition unchanged, arguments valid); any mismatch ends
the request as `invalidated` without running. New columns `connectors.uid`, `connectors.config_version` (migrated in
place, uid backfilled). Fixed along the way: a deleted connector re-created with the same name re-used the SQLite row
id and could run old approvals. Files: `connectors/models.py`, `module.py`, `router.py`, `service.py`,
`approvals/service.py`, frontend approvals. Tests: `test_approval_revalidation.py` (15, incl. old-schema migration).

**Step 5 · C4 tool-metadata injection.** New `connectors/metadata.py`: descriptions, titles and schema text are length
limited and stripped of control, zero-width and bidi characters, wrapped in `<untrusted_tool_description>`; oversized or
too deep schemas are blocked. A changed tool definition is flagged "changed: review" and an auto-run tool falls back
to "ask" until reviewed. `readOnlyHint` auto-run asks for confirmation and lists the tools. Stronger system rules.
Tests: `test_tool_metadata.py` (9).

**Step 6A · H1 approval outcome feedback.** When an approval is decided, the outcome (approved result, rejected,
failed, unknown, invalidated) is saved into the conversation as an automated notice (marked as not written by the
user, tool output wrapped as untrusted), so the model sees it. Once nothing is pending, web chats continue
automatically (`POST /api/conversations/{id}/continue`, SSE); Telegram/WhatsApp only when the new setting
"resume_channel_chats" is on (default off). New column `messages.kind`; events `approval.decided`, `chat.resumable`.
Files: `kernel/events.py`, `kernel/context.py`, `chat/outcomes.py` (new), `chat/agent.py`, `models.py`, `module.py`,
`router.py`, `channels/handler.py`, `notify.py`, frontend chat + assistant. Tests: `test_approval_feedback.py` (10).

**Step 6B · H2 tool-count limits.** At most `max_connector_tools` (default 40, 0–128) connector tools are offered per
turn and never more than the provider's limit (128) in total; the model is told which tools were left out, and a tool
not offered in the turn cannot run. Tests: `test_tool_limits.py` (5).

**Step 6C · H4 argument validation.** New `connectors/validation.py`: bounded JSON-Schema checks (types, required,
enum/const, ranges, lengths, items, additionalProperties, anyOf/oneOf/allOf, local `$ref`) before a call runs or an
approval is created, and again before an approved call runs. `pattern` is not enforced.
Tests: `test_argument_validation.py` (8).

**Step 6D · H5 subprocess lifecycle and resource limits.** Local servers start as the leader of their own process
group; closing one (edit, delete, crash, shutdown) closes stdin, then SIGTERM, then SIGKILL to the whole group, so
grandchildren are stopped; Autobot's own group is never signalled. One reply is capped at 4 MiB (HTTP body, SSE
stream, stdio line; a stdio overrun stops that server); HTTP error bodies are read up to 300 bytes; stderr is read
in chunks, last 20 lines × 300 chars, with secret values (env and header values) redacted from error text. Timeouts
are settings (`AUTOBOT_MCP_INIT_TIMEOUT` 60 s, `AUTOBOT_MCP_CALL_TIMEOUT` 120 s); a timed-out or stopped call sends
`notifications/cancelled` to the server. New agent setting `max_connector_calls_per_turn` (default 20, 1–100) counts
both run and approval-requested calls. Files: `connectors/mcp.py`, `service.py`, `kernel/config.py`,
`kernel/context.py`, `chat/tools.py`, `agent.py`, `router.py`, frontend assistant.
Tests: `test_lifecycle.py` (12) + `lifecycle_mcp_server.py`; mutation check: without the group kill / cancel, 4 fail.

**Still open.** Not tested against a real remote MCP server or a live Gemini/Claude/OpenAI tool list; unsandboxed
servers (`AUTOBOT_MCP_SANDBOX=false`) can escape the group kill with `setsid`; no CPU/memory limits; agent-specific
connectors (one agent's connectors isolated from another's) are not built yet. A running Autobot must be restarted.

---

## 2026-12-24 · Security fix C1: local MCP servers can no longer read Autobot's secrets
**Status:** committed on branch `security/c1-mcp-sandbox` · commit `193dabd`.

**Problem.** A local (stdio) MCP server started in `backend/` as Autobot's own user, so it could read
`data/secret.key` (and with it decrypt every stored API key and token), `data/admin_token`, the database and `.env`.
It could also read secrets passed to Autobot as environment variables from `/proc/<pid>/environ`.

**Fix.** Local servers now start inside a bubblewrap (`bwrap`) sandbox:
- data directory hidden (empty read-only tmpfs), `.env` files replaced by `/dev/null`;
- the Autobot install directory is read-only (a server cannot plant code Autobot would run later);
- own PID namespace and `/proc` (Autobot's process and environment are invisible);
- private working directory `~/.cache/autobot/mcp/<name>`, never `backend/`; the sandbox dies with Autobot.
- No `bwrap` → local connectors refuse to start. `AUTOBOT_MCP_SANDBOX=false` runs them unsandboxed (opt-out).

**Files.** `backend/app/modules/connectors/sandbox.py` (new), `mcp.py`, `service.py`, `backend/app/kernel/config.py`
(`mcp_sandbox` setting), tests `test_sandbox.py` + `probe_mcp_server.py` (new), `test_connectors.py` (fixture moved
the server's note file out of the app's data directory, which the sandbox now hides), connectors `README.md`,
`FEATURES.md`, `SETUP.md`.

**Tests.** Backend 89 passed (8 new sandbox tests); architecture checks 4 passed; frontend module check ok. The
sandbox tests start a real server and ask it what it can see; with the sandbox switched off they fail (verified),
so they test the protection itself. Live: `@modelcontextprotocol/server-memory` via `npx` works inside the sandbox.

**Still open.** The user's home directory, network and CPU/memory are not restricted; Linux only; needs a restart of
a running Autobot to take effect.

---

## 2026-12-24 · MCP security review (no code changes)
Read-only architecture and security review of the MCP connectors for Vrik. Findings: C1 secret exposure (fixed
above), C2 tool-name collisions, C3 double execution of tools, C4 unwrapped tool descriptions, H1–H5; plus a design
for agent-specific connectors and a phased roadmap (P0–P4). Fixes are done one step at a time, each after approval.

---

## 2026-12-24 · MCP tool connectors · commit `c375494`
New `connectors` module: MCP servers over Streamable HTTP or local stdio; tools offered to the model as
`<connector>__<tool>`; per-tool policy (run automatically / ask me first / off); "ask" tools go through approvals
(web, Telegram, `/approve`); tool output wrapped as untrusted; headers and env encrypted. Frontend: Settings →
Connectors page with presets, shared approval card for email and tool requests, Assistant switch.
Tests: 81 backend passed; frontend build ok; live-tested with the MCP memory server.

---

## 2026-12-24 · Start script port message · commit `8180a3c`
`start.sh` printed "Port 8000 is busy" on every run after the default port moved to 8181; the message, the comment,
`SETUP.md` and `README.md` now say 8181.

---

## Earlier (from git history)
- 2026-12-23 `b9c31ea` Web search engine settings
- 2026-12-23 `0500154` Voice chat
- 2026-12-22 `f24674e` SETUP.md with required tools and run sequence
- 2026-12-18 `03f5af6` Sending email after approval through Telegram
- `f1d1635` First commit
