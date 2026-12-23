import { Injectable, inject, signal } from '@angular/core';
import { ChatApi } from './api';
import { ConversationSummary } from './models';

/** Sidebar conversation list, shared between the shell and the chat page. */
@Injectable({ providedIn: 'root' })
export class Conversations {
  private readonly api = inject(ChatApi);
  readonly list = signal<ConversationSummary[]>([]);

  async refresh(): Promise<void> {
    try { this.list.set(await this.api.conversations()); } catch { /* sidebar is best-effort */ }
  }

  touch(id: number, title: string): void {
    this.list.update((l) => {
      const existing = l.find((c) => c.id === id);
      const updated = { ...(existing ?? ({ id, channel: 'web', provider_id: null, model: null, web_enabled: false } as ConversationSummary)), title, updated_at: new Date().toISOString() };
      return [updated, ...l.filter((c) => c.id !== id)];
    });
  }

  async remove(id: number): Promise<void> {
    await this.api.deleteConversation(id);
    this.list.update((l) => l.filter((c) => c.id !== id));
  }

  async rename(id: number, title: string): Promise<void> {
    const c = await this.api.renameConversation(id, title);
    this.list.update((l) => l.map((x) => (x.id === id ? c : x)));
  }
}
