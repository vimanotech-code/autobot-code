import { Injectable, inject } from '@angular/core';
import { Rest } from '../../core/rest';
import { Approval } from './models';

@Injectable({ providedIn: 'root' })
export class ApprovalsApi {
  private readonly rest = inject(Rest);

  approvals = (status?: string) => this.rest.get<Approval[]>('/api/approvals' + (status ? `?status=${status}` : ''));
  notifyApproval = (id: number) => this.rest.post<{ ok: boolean }>(`/api/approvals/${id}/notify`);
  decide = (id: number, decision: 'approve' | 'reject') => this.rest.post<Approval>(`/api/approvals/${id}/${decision}`);
}
