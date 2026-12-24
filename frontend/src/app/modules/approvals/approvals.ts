import { Component, inject, signal } from '@angular/core';
import { errorText } from '../../core/rest';
import { ApprovalsApi } from './api';
import { ApprovalDetails } from './details';
import { Approval, approvalTitle, approveLabel, approvedToast, isProblem, isToolCall } from './models';
import { Toasts } from '../../core/ui';

@Component({
  selector: 'app-approvals',
  imports: [ApprovalDetails],
  template: `
    <p class="hint intro">Actions the assistant wants to take on your behalf. Nothing here runs until you approve it - a pending
      request cannot be approved by the model or by anything written in an email.</p>
    @for (a of items(); track a.id) {
      <div class="card">
        <div class="row">
          <strong>#{{ a.id }} · {{ title(a) }}</strong>
          <span class="badge" [class.warn]="a.status === 'pending'" [class.ok]="a.status === 'approved'" [class.err]="problem(a.status)">{{ a.status === 'unknown' ? 'outcome unknown' : a.status }}</span>
          <span class="hint">{{ tool(a) ? 'connector' : 'from' }} {{ a.account }} · {{ a.created_at.slice(0, 16).replace('T', ' ') }}</span>
        </div>
        <app-approval-details [approval]="a" />
        @if (a.result && a.status !== 'pending') { <p class="hint result">Result: {{ a.result }}</p> }
        @if (a.status === 'pending') {
          <div class="row"><button class="btn primary sm" (click)="decide(a, 'approve')">{{ approveLabel(a) }}</button><button class="btn sm" (click)="decide(a, 'reject')">Reject</button>
            <span class="spacer"></span><button class="btn sm ghost" (click)="toPhone(a)" title="Send this request to Telegram with Approve / Reject buttons">Send to phone</button></div>
        }
      </div>
    } @empty {
      @if (loaded()) { <div class="banner">No approval requests yet.</div> }
    }
  `,
  styles: `
    .intro { margin: 0 0 16px; font-size: 14px; }
    .result { white-space: pre-wrap; max-height: 200px; overflow: auto; overflow-wrap: anywhere; }
  `,
})
export class ApprovalsPage {
  private readonly api = inject(ApprovalsApi);
  private readonly toasts = inject(Toasts);
  protected readonly items = signal<Approval[]>([]);
  protected readonly loaded = signal(false);
  protected readonly title = approvalTitle;
  protected readonly approveLabel = approveLabel;
  protected readonly tool = isToolCall;
  protected readonly problem = isProblem;

  constructor() { this.load(); }

  private async load(): Promise<void> {
    try { this.items.set(await this.api.approvals()); } catch (e) { this.toasts.err(errorText(e)); } finally { this.loaded.set(true); }
  }

  protected async toPhone(a: Approval): Promise<void> {
    try { await this.api.notifyApproval(a.id); this.toasts.ok('Sent - check your phone'); } catch (e) { this.toasts.err(errorText(e)); }
  }

  protected async decide(a: Approval, d: 'approve' | 'reject'): Promise<void> {
    try {
      const r = await this.api.decide(a.id, d);
      this.items.update((l) => l.map((x) => (x.id === r.id ? r : x)));
      isProblem(r.status) ? this.toasts.err(r.result ?? 'Failed') : this.toasts.ok(r.status === 'approved' ? approvedToast(r) : 'Rejected');
    } catch (e) { this.toasts.err(errorText(e)); this.load(); }
  }
}
