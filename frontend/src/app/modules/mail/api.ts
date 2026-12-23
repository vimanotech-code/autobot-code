import { Injectable, inject } from '@angular/core';
import { Rest } from '../../core/rest';
import { TestResult } from '../../core/models';
import { MailOverview } from './models';

@Injectable({ providedIn: 'root' })
export class MailApi {
  private readonly rest = inject(Rest);

  mail = () => this.rest.get<MailOverview>('/api/mail');
  saveMailApp = (kind: string, body: { client_id: string; client_secret?: string | null; tenant?: string }) =>
    this.rest.put<{ ok: boolean }>(`/api/mail/apps/${kind}`, body);
  connectMail = (kind: string) => this.rest.post<{ auth_url: string }>(`/api/mail/${kind}/connect`);
  disconnectMail = (id: number) => this.rest.del(`/api/mail/accounts/${id}`);
  testMail = (id: number) => this.rest.post<TestResult>(`/api/mail/accounts/${id}/test`);
}
