export interface PendingSender { id: string; name: string; chat_id: string; }
export interface ChannelView {
  kind: 'telegram' | 'whatsapp'; enabled: boolean; allow_list: string[]; pending: PendingSender[];
  config: Record<string, string>; secrets_set: Record<string, boolean>; webhook_url?: string;
  running: boolean; error: string | null; broadcast?: string[];
}
