export interface Provider {
  id: number; name: string; kind: string; base_url: string | null; default_model: string | null;
  enabled: boolean; has_api_key: boolean; api_key_hint: string | null;
}
export interface ProviderKind { kind: string; label: string; base_url: string; needs_key: boolean; }
export interface ProviderInput {
  name: string; kind: string; base_url: string | null; api_key?: string | null;
  default_model: string | null; enabled: boolean;
}
export interface ConversationSummary {
  id: number; title: string; channel: string; provider_id: number | null; model: string | null; updated_at: string;
}
export interface ToolCall { id: string; name: string; arguments: Record<string, unknown>; }
export interface StoredMessage {
  id: number; role: 'user' | 'assistant' | 'tool'; content: string; tool_calls: ToolCall[] | null;
  tool_call_id: string | null; tool_name: string | null;
}
export interface ConversationDetail extends ConversationSummary { messages: StoredMessage[]; }
export interface Approval {
  id: number; conversation_id: number | null; action: string; account: string | null;
  payload: { to: string; subject: string; body: string }; status: 'pending' | 'approved' | 'rejected' | 'failed';
  result: string | null; created_at: string;
}
export interface PendingSender { id: string; name: string; chat_id: string; }
export interface ChannelView {
  kind: 'telegram' | 'whatsapp'; enabled: boolean; allow_list: string[]; pending: PendingSender[];
  config: Record<string, string>; secrets_set: Record<string, boolean>; webhook_url?: string;
  running: boolean; error: string | null; broadcast?: string[];
}
export interface MailApp { client_id: string; has_secret: boolean; tenant: string; redirect_uri: string; }
export interface MailOverview {
  accounts: { id: number; kind: 'gmail' | 'outlook'; email: string }[];
  apps: Record<'gmail' | 'outlook', MailApp>;
}
export interface AgentSettings {
  system_prompt: string; default_provider_id: number | null; default_model: string | null;
  temperature: number | null; max_tokens: number | null; mail_tools_enabled: boolean;
  notify_new_mail: boolean; notify_channel: string; notify_chat_id: string;
}
export interface TestResult { ok: boolean; message: string; }

/** Events streamed from POST /api/chat */
export type ChatEvent =
  | { type: 'conversation'; id: number; title: string }
  | { type: 'delta'; text: string }
  | { type: 'tool_call'; id: string; name: string; arguments: Record<string, unknown> }
  | { type: 'tool_result'; id: string; name: string; content: string }
  | { type: 'approval'; id: number; action: string; payload: Approval['payload'] }
  | { type: 'done'; message_id: number | null }
  | { type: 'error'; message: string };

export interface ModelRefreshRow {
  id: number; name: string; kind: string; default_model: string | null;
  ok: boolean; models: string[]; error: string | null; default_listed: boolean | null;
}
