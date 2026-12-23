import { Approval } from '../approvals/models';

export interface ConversationSummary {
  id: number; title: string; channel: string; provider_id: number | null; model: string | null; updated_at: string;
}
export interface ToolCall { id: string; name: string; arguments: Record<string, unknown>; }
export interface StoredMessage {
  id: number; role: 'user' | 'assistant' | 'tool'; content: string; tool_calls: ToolCall[] | null;
  tool_call_id: string | null; tool_name: string | null;
}
export interface ConversationDetail extends ConversationSummary { messages: StoredMessage[]; }

/** Events streamed from POST /api/chat */
export type ChatEvent =
  | { type: 'conversation'; id: number; title: string }
  | { type: 'delta'; text: string }
  | { type: 'tool_call'; id: string; name: string; arguments: Record<string, unknown> }
  | { type: 'tool_result'; id: string; name: string; content: string }
  | { type: 'approval'; id: number; action: string; payload: Approval['payload'] }
  | { type: 'done'; message_id: number | null }
  | { type: 'error'; message: string };
