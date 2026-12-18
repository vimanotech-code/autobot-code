import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { firstValueFrom } from 'rxjs';
import {
  AgentSettings, Approval, ChannelView, ConversationDetail, ConversationSummary, MailOverview, Provider,
  ProviderInput, ProviderKind, TestResult,
  ModelRefreshRow,
} from './models';

/** Turn an HttpErrorResponse into a readable message. */
export function errorText(e: unknown): string {
  const err = e as { error?: { detail?: unknown }; message?: string; status?: number };
  const d = err?.error?.detail;
  if (typeof d === 'string') return d;
  if (Array.isArray(d)) return d.map((x: { msg?: string }) => x.msg).filter(Boolean).join('; ');
  if (err?.status === 0) return 'Cannot reach the backend. Is it running?';
  return err?.message ?? 'Something went wrong';
}

@Injectable({ providedIn: 'root' })
export class Api {
  private readonly http = inject(HttpClient);
  private get = <T>(url: string) => firstValueFrom(this.http.get<T>(url));
  private post = <T>(url: string, body: unknown = {}) => firstValueFrom(this.http.post<T>(url, body));
  private put = <T>(url: string, body: unknown) => firstValueFrom(this.http.put<T>(url, body));
  private patch = <T>(url: string, body: unknown) => firstValueFrom(this.http.patch<T>(url, body));
  private del = (url: string) => firstValueFrom(this.http.delete<void>(url));

  providerKinds = () => this.get<ProviderKind[]>('/api/provider-kinds');
  providers = () => this.get<Provider[]>('/api/providers');
  createProvider = (p: ProviderInput) => this.post<Provider>('/api/providers', p);
  updateProvider = (id: number, p: ProviderInput) => this.put<Provider>(`/api/providers/${id}`, p);
  deleteProvider = (id: number) => this.del(`/api/providers/${id}`);
  testProvider = (id: number) => this.post<TestResult>(`/api/providers/${id}/test`);
  refreshAllModels = () => this.post<{ providers: ModelRefreshRow[] }>('/api/providers/refresh-models', {}).then((r) => r.providers);
  probeModels = (b: { kind: string; base_url: string | null; api_key?: string | null; provider_id?: number | null }) =>
    this.post<{ models: string[] }>('/api/providers/probe-models', b).then((r) => r.models);
  models = (id: number) => this.get<{ models: string[] }>(`/api/providers/${id}/models`).then((r) => r.models);

  conversations = () => this.get<ConversationSummary[]>('/api/conversations');
  conversation = (id: number) => this.get<ConversationDetail>(`/api/conversations/${id}`);
  renameConversation = (id: number, title: string) => this.patch<ConversationSummary>(`/api/conversations/${id}`, { title });
  deleteConversation = (id: number) => this.del(`/api/conversations/${id}`);

  channels = () => this.get<ChannelView[]>('/api/channels');
  saveChannel = (kind: string, body: { enabled: boolean; allow_list: string[]; config: Record<string, string | null> }) =>
    this.put<ChannelView>(`/api/channels/${kind}`, body);
  sendChannel = (kind: string, chat_id: string, text: string) => this.post<{ ok: boolean }>(`/api/channels/${kind}/send`, { chat_id, text });
  checkChannel = (chat_id: string) => this.post<TestResult>('/api/channels/telegram/check-channel', { chat_id });
  testChannel = (kind: string) => this.post<TestResult>(`/api/channels/${kind}/test`);
  whatsappVerifyToken = () => this.get<{ verify_token: string | null }>('/api/channels/whatsapp/verify-token');

  mail = () => this.get<MailOverview>('/api/mail');
  saveMailApp = (kind: string, body: { client_id: string; client_secret?: string | null; tenant?: string }) =>
    this.put<{ ok: boolean }>(`/api/mail/apps/${kind}`, body);
  connectMail = (kind: string) => this.post<{ auth_url: string }>(`/api/mail/${kind}/connect`);
  disconnectMail = (id: number) => this.del(`/api/mail/accounts/${id}`);
  testMail = (id: number) => this.post<TestResult>(`/api/mail/accounts/${id}/test`);

  agentSettings = () => this.get<AgentSettings>('/api/settings/agent');
  saveAgentSettings = (s: AgentSettings) => this.put<AgentSettings>('/api/settings/agent', s);

  approvals = (status?: string) => this.get<Approval[]>('/api/approvals' + (status ? `?status=${status}` : ''));
  notifyApproval = (id: number) => this.post<{ ok: boolean }>(`/api/approvals/${id}/notify`);
  decide = (id: number, decision: 'approve' | 'reject') => this.post<Approval>(`/api/approvals/${id}/${decision}`);
}
