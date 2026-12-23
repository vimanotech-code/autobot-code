import { Injectable, inject } from '@angular/core';
import { Rest } from '../../core/rest';
import { ConversationDetail, ConversationSummary } from './models';

@Injectable({ providedIn: 'root' })
export class ChatApi {
  private readonly rest = inject(Rest);

  conversations = () => this.rest.get<ConversationSummary[]>('/api/conversations');
  conversation = (id: number) => this.rest.get<ConversationDetail>(`/api/conversations/${id}`);
  renameConversation = (id: number, title: string) => this.rest.patch<ConversationSummary>(`/api/conversations/${id}`, { title });
  deleteConversation = (id: number) => this.rest.del(`/api/conversations/${id}`);
}
