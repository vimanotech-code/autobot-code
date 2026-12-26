import { Approval } from '../approvals/models';

export interface ConversationSummary {
  id: number; title: string; channel: string; provider_id: number | null; model: string | null; web_enabled: boolean; updated_at: string;
}
export interface ToolCall { id: string; name: string; arguments: Record<string, unknown>; }
export interface StoredMessage {
  id: number; role: 'user' | 'assistant' | 'tool'; content: string; tool_calls: ToolCall[] | null;
  tool_call_id: string | null; tool_name: string | null;
  /** 'event': an automated notice, e.g. the outcome of an approval (not written by the user). */
  kind?: 'chat' | 'event';
}
export interface ConversationDetail extends ConversationSummary { messages: StoredMessage[]; }

/** Events streamed from POST /api/chat */
export type ChatEvent =
  | { type: 'conversation'; id: number; title: string }
  | { type: 'delta'; text: string }
  | { type: 'tool_call'; id: string; name: string; arguments: Record<string, unknown> }
  | { type: 'tool_result'; id: string; name: string; content: string }
  | { type: 'approval'; id: number; action: string; payload: Approval['payload'] }
  | ({ type: 'browser'; call_id: string } & BrowserStep)
  | {
      type: 'step'; phase: 'thinking'; round: number; provider: string; model: string; tools: number;
      /** Rough size of what the model must read first; its working context and CPU-only flag (Ollama, when known);
       *  the expected seconds before it starts answering, learned from earlier replies. */
      prompt_tokens?: number; context?: number | null; cpu_only?: boolean | null; eta_seconds?: number | null;
    }
  | { type: 'done'; message_id: number | null; waiting?: boolean }
  | { type: 'error'; message: string };

/** One step of the assistant's browser, streamed live while web_search / web_open / web_action run. */
export interface BrowserStep {
  n: number; step: string; status: 'running' | 'done' | 'error' | 'blocked';
  url?: string; shot?: string; results?: { title: string; url: string }[];
}

export interface WebSettings {
  engine: string; custom_url: string; fallback: boolean; safe_search: string; locale: string;
  pages_to_read: number; show_window: boolean;
}
export interface WebSettingsInfo {
  settings: WebSettings; available: boolean; engines: { id: string; label: string }[];
  locales: string[]; safe_levels: string[];
}
export interface WebTestResult {
  ok: boolean; message: string; seconds?: number; results: { title: string; url: string }[]; tried?: string[];
}
