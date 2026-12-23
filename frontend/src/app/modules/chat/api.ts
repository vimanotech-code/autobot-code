import { Injectable, inject } from '@angular/core';
import { Rest } from '../../core/rest';
import { ConversationDetail, ConversationSummary, WebSettings, WebSettingsInfo, WebTestResult } from './models';

@Injectable({ providedIn: 'root' })
export class ChatApi {
  private readonly rest = inject(Rest);

  conversations = () => this.rest.get<ConversationSummary[]>('/api/conversations');
  conversation = (id: number) => this.rest.get<ConversationDetail>(`/api/conversations/${id}`);
  renameConversation = (id: number, title: string) => this.rest.patch<ConversationSummary>(`/api/conversations/${id}`, { title });
  setWeb = (id: number, web_enabled: boolean) => this.rest.patch<ConversationSummary>(`/api/conversations/${id}`, { web_enabled });
  webSettings = () => this.rest.get<WebSettingsInfo>('/api/settings/web');
  saveWebSettings = (s: WebSettings) => this.rest.put<WebSettings>('/api/settings/web', s);
  testWebSearch = (query: string, settings: WebSettings | null) =>
    this.rest.post<WebTestResult>('/api/settings/web/test', { query, settings });
  deleteConversation = (id: number) => this.rest.del(`/api/conversations/${id}`);
}
