# Research notes (December 2026)

Gathered before design. GitHub numbers were read from the GitHub API on 2026-12-18; everything else is from web
search results, much of it vendor blogs, so treat verdicts as opinions rather than benchmarks.

## GitHub analysis

| Project | Stars | Last push | Relevance / decision |
|---|---|---|---|
| openclaw/openclaw | ~396k | today | Closest analog: one long-lived gateway owns all chat channels (Baileys for WhatsApp, grammY for Telegram), agent runtime behind it. **Borrowed:** single-process gateway, allow-list + pairing, per-chat sessions. **Avoided:** shell access and auto-acting on email (see security below). |
| open-webui/open-webui | ~161k | today | Best Ollama-centric chat UI; licence is not plain OSI. Used as UX reference, not a dependency. |
| ollama/ollama | ~190k | today | Exposes an OpenAI-compatible `/v1`, so it rides the same adapter as OpenAI/xAI/OpenRouter. |
| BerriAI/litellm | ~65k | today | Python gateway normalising 100+ providers. **Not used:** a thin httpx layer covers 3 wire formats with far less surface, and keeps tool-call details (e.g. Gemini thought signatures) under our control. Easy to point a "Custom" provider at a LiteLLM proxy if wanted. |
| vercel/ai | ~29k | today | TypeScript SDK; irrelevant after the Python/Angular decision. |
| WhiskeySockets/Baileys | ~12k | yesterday | Unofficial WhatsApp Web protocol. v7 brought LID migration and breaking changes, Node 20+. **Not used** (ban risk, ToS). |
| grammyjs/grammY | ~3.8k | 5 days ago | Telegram framework (JS). The Bot API is simple enough to call directly with httpx long-polling in Python. |
| LibreChat, LobeChat, whatsapp-web.js | n/a | n/a | Repos have moved/renamed (API returned 301), so no stats. |

## Web / article findings that shaped decisions

- **Multi-provider chat UIs:** LibreChat is repeatedly recommended for multi-provider + team auth, Open WebUI for Ollama, LobeChat for polish.
  [typingmind comparison](https://www.typingmind.com/blog/best-llm-frontends),
  [dev.to comparison](https://dev.to/jovan_chan_9500711396d4e6/librechat-vs-open-webui-vs-chatbot-ui-2026-comparison-3750)
- **WhatsApp:** the Cloud API is the only low-risk route; Baileys/whatsapp-web.js both violate terms and bans are often permanent, driven by behaviour
  (new numbers, bulk sends, cold outreach). Single-domain source, so verify Meta pricing/policy on Meta's own pages.
  [source](https://whatsapp.checkleaked.cc/blog/whatsapp-cloud-api-vs-unofficial)
- **Mail auth:** Gmail and Microsoft both require OAuth 2.0; Exchange Online basic auth is gone and Graph is the supported API. Reported cutoff
  dates for SMTP/IMAP basic auth disagree between sources. [Unipile Graph guide](https://www.unipile.com/microsoft-graph-api-email/),
  [Nylas IMAP vs Gmail vs Graph](https://cli.nylas.com/guides/imap-vs-gmail-api-vs-graph-api)
- **Gateways:** LiteLLM suits Python/self-hosted; Vercel AI Gateway suits Next.js. Mostly vendor-authored.
  [dev.to: 8 AI gateways](https://dev.to/smakosh/8-best-ai-gateways-in-2026-compared-1jj9)
- **OpenClaw architecture:** [docs](https://docs.openclaw.ai/concepts/architecture.md),
  [DEV overview](https://dev.to/kevinzy189/one-gateway-every-chat-platform-how-openclaw-unifies-messaging-10j6)
- **Prompt injection through email (the main risk):** attacker emails with plain-English instructions, hidden instructions in forwarded mail/vCards,
  display-name spoofing that bypassed an allow-list, persistence attacks across sessions. The maintainers themselves call it unsolved.
  [The Hacker News](https://thehackernews.com/2026/06/new-attacks-trick-openclaw-ai-agent.html),
  [TechRadar](https://www.techradar.com/pro/here-are-the-openclaw-security-risks-you-should-know-about),
  [DEV: AI email agents are phishable](https://dev.to/coridev/ai-email-agents-are-phishable-how-openclaw-spilled-user-data-to-social-engineering-attacks-3ap9)
  -> design response: human approval outside the model, untrusted-content wrapping, allow-lists keyed on stable ids (never display names).
- **Model ids:** sources conflicted on current Gemini/xAI/OpenAI names and several were low-quality aggregators. -> model ids are not hard-coded;
  the UI lists them live from each provider and accepts any typed id.

## Gaps

No Reddit or Hacker News discussion threads surfaced from the search tool, so "forum" input here is mostly dev.to and vendor/security blogs.

## Model names per provider (checked 2026-12-18)

Web search and the live APIs disagreed, so the app never hard-codes model ids. It asks each provider's
models endpoint (Settings > LLM providers > "Fetch latest from all providers").

| Provider | What web search said | What the live API said |
|---|---|---|
| Gemini | Pages conflicted: `gemini-3.8-flash` + `gemini-4-argon` on one snapshot, `gemini-3.5/3.6-flash` on another | Live (real key): 66 models listed, including `gemini-3.8-flash`, `gemini-3.7-flash`, `gemini-3.5-flash`, `gemini-4-argon/carbon/hydrogen/neon`, `gemini-pro-latest`, `gemini-flash-latest`. `gemini-2.5-flash` returns 404 "no longer available to new users". |
| Anthropic | `claude-fable-5`, `claude-opus-4-8`, `claude-sonnet-5`, `claude-haiku-4-5-20251001` | Not tested live (no key) |
| OpenAI | Conflicting: GPT-6 / `gpt-6.2-astra` / `gpt-6.2-sol` vs. older GPT-5 pages | Not tested live |
| xAI | `grok-4.7`, `grok-4.6`, `grok-4.3`, `grok-build-0.1`; many older Grok models retired May 2026 | Not tested live |
| OpenRouter | Slugs like `deepseek/deepseek-v4-flash-...`, `z-ai/glm-5.3-flash-...` (search snippets only) | Not tested live; `/models` also reports `created`, used to sort newest first |
| Ollama | Families: gpt-oss, Llama, Gemma 4, DeepSeek, Qwen 3.5/3.6, kimi-k2.6 | Lists whatever is pulled locally (`/v1/models`) |

Takeaway: the Gemini live list proves the search snippets alone were unreliable (both "3.8/4" and "3.5" snapshots
were partly right). Use the live list. The Gemini list also includes music, TTS, image, live-audio and embedding
models, so the adapter filters those out and ranks the rest (aliases first, then highest version).

Sources: ai.google.dev/gemini-api/docs/models, platform.claude.com/docs/en/about-claude/models/overview,
developers.openai.com/api/docs/models, docs.x.ai/developers/pricing, openrouter.ai/rankings, ollama.com/library.
