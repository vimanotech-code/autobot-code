import { Injectable, inject } from '@angular/core';
import { Rest } from '../../core/rest';
import { TestResult } from '../../core/models';
import { ChannelView } from './models';

@Injectable({ providedIn: 'root' })
export class ChannelsApi {
  private readonly rest = inject(Rest);

  channels = () => this.rest.get<ChannelView[]>('/api/channels');
  saveChannel = (kind: string, body: { enabled: boolean; allow_list: string[]; config: Record<string, string | null> }) =>
    this.rest.put<ChannelView>(`/api/channels/${kind}`, body);
  sendChannel = (kind: string, chat_id: string, text: string) => this.rest.post<{ ok: boolean }>(`/api/channels/${kind}/send`, { chat_id, text });
  checkChannel = (chat_id: string) => this.rest.post<TestResult>('/api/channels/telegram/check-channel', { chat_id });
  testChannel = (kind: string) => this.rest.post<TestResult>(`/api/channels/${kind}/test`);
  whatsappVerifyToken = () => this.rest.get<{ verify_token: string | null }>('/api/channels/whatsapp/verify-token');
}
