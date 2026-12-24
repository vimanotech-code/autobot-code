import { ChatEvent } from './models';

export interface ChatRequest {
  conversation_id?: number | null;
  content: string;
  provider_id?: number | null;
  model?: string | null;
  web_enabled?: boolean;
}

/**
 * POST /api/chat (or another streaming endpoint, e.g. /api/conversations/{id}/continue) and parse the
 * Server-Sent-Events body. EventSource cannot POST or send an Authorization header, so this reads the
 * fetch() body stream directly.
 */
export async function streamChat(
  body: ChatRequest | Record<string, never>, token: string, signal: AbortSignal, onEvent: (e: ChatEvent) => void,
  url = '/api/chat',
): Promise<void> {
  const res = await fetch(url, {
    method: 'POST', signal,
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    body: JSON.stringify(body),
  });
  if (!res.ok || !res.body) {
    let detail = `Request failed (${res.status})`;
    try { const j = await res.json(); if (typeof j.detail === 'string') detail = j.detail; } catch { /* keep default */ }
    throw new Error(detail);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let i: number;
    while ((i = buf.indexOf('\n\n')) >= 0) {
      const frame = buf.slice(0, i);
      buf = buf.slice(i + 2);
      for (const line of frame.split('\n')) {
        if (line.startsWith('data: ')) onEvent(JSON.parse(line.slice(6)) as ChatEvent);
      }
    }
  }
}
