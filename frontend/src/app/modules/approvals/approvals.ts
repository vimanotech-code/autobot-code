import { Component, inject, signal } from '@angular/core';
import { errorText } from '../../core/rest';
import { ApprovalsApi } from './api';
import { Approval } from './models';
import { Toasts } from '../../core/ui';

@Component({
  selector: 'app-approvals',
  template: `
    <p class="hint intro">Actions the assistant wants to take on your behalf. Nothing here runs until you approve it - a pending
      request cannot be approved by the model or by anything written in an email.</p>
    @for (a of items(); track a.id) {
      <div class="card">
        <div class="row">
          <strong>#{{ a.id }} · Send email</strong>
          <span class="badge" [class.warn]="a.status === 'pending'" [class.ok]="a.status === 'approved'" [class.err]="a.status === 'failed'">{{ a.status }}</span>
          <span class="hint">from {{ a.account }} · {{ a.created_at.slice(0, 16).replace('T', ' ') }}</span>
        </div>
        <dl>
          <dt>To</dt><dd>{{ a.payload.to }}</dd><dt>Subject</dt><dd>{{ a.payload.subject }}</dd>
          <dt>Message</dt><dd class="body">{{ a.payload.body }}</dd>
        </dl>
        @if (a.result && a.status !== 'pending') { <p class="hint">Result: {{ a.result }}</p> }
        @if (a.status === 'pending') {
          <div class="row"><button class="btn primary sm" (click)="decide(a, 'approve')">Send email</button><button class="btn sm" (click)="decide(a, 'reject')">Reject</button>
            <span class="spacer"></span><button class="btn sm ghost" (click)="toPhone(a)" title="Send this request to Telegram with Approve / Reject buttons">Send to phone</button></div>
        }
      </div>
    } @empty {
      @if (loaded()) { <div class="banner">No approval requests yet.</div> }
    }
  `,
  styles: `
    .intro { margin: 0 0 16px; font-size: 14px; }
    dl { display: grid; grid-template-columns: 80px 1fr; gap: 6px 12px; margin: 12px 0; }
    dt { color: var(--muted); font-size: 13px; } dd { margin: 0; overflow-wrap: anywhere; }
    .body { white-space: pre-wrap; max-height: 160px; overflow: auto; }
  `,
})
export class ApprovalsPage {
  private readonly api = inject(ApprovalsApi);
  private readonly toasts = inject(Toasts);
  protected readonly items = signal<Approval[]>([]);
  protected readonly loaded = signal(false);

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
      r.status === 'failed' ? this.toasts.err(r.result ?? 'Failed') : this.toasts.ok(r.status === 'approved' ? 'Email sent' : 'Rejected');
    } catch (e) { this.toasts.err(errorText(e)); this.load(); }
  }
}
