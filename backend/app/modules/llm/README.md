# llm module

LLM providers behind one streaming interface with tool calling.

| | |
|---|---|
| **Owns** | `providers` table, `/api/providers*`, `/api/provider-kinds` |
| **Adapters** | `openai_compat.py` (OpenAI, xAI, OpenRouter, Ollama, custom), `anthropic.py`, `gemini.py`; `registry.py` maps a provider kind to an adapter |
| **Depends on** | kernel only |
| **Used by** | chat (picks a provider and streams a reply) |
| **Packages** | `requirements.txt` |
| **Tests** | `tests/` (adapter wire formats, provider API) |
| **Frontend** | `frontend/src/app/modules/llm` (Settings → LLM providers) |

Model ids are never hard-coded, so new model releases need no code change. To add a provider type: implement
`LLMClient` from `base.py`, then register it in `registry.py`.
