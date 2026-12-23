import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute } from '@angular/router';
import { errorText } from '../../core/rest';
import { MailApi } from './api';
import { MailOverview } from './models';
import { Toasts } from '../../core/ui';

type Kind = 'gmail' | 'outlook';
const INFO: Record<Kind, { title: string; steps: string; link: string }> = {
  gmail: {
    title: 'Gmail',
    steps: 'Google Cloud Console → APIs & Services → enable the Gmail API → OAuth consent screen → Credentials → “OAuth client ID” (Web application). Add the redirect URI below. While the app is in “Testing”, add your address as a test user.',
    link: 'https://console.cloud.google.com/apis/credentials',
  },
  outlook: {
    title: 'Outlook / Microsoft 365',
    steps: 'Microsoft Entra admin center → App registrations → New registration. Add the redirect URI below (platform: Web), then add delegated Microsoft Graph permissions Mail.Read, Mail.Send, User.Read and offline_access. Create a client secret under “Certificates & secrets”.',
    link: 'https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade',
  },
};

@Component({
  selector: 'app-mail',
  imports: [FormsModule],
  template: `
    @if (flash()) { <div class="banner" [class.ok]="!flashErr()" [class.err]="flashErr()" role="status">{{ flash() }}</div> }
    <p class="hint intro">Mailboxes connect through OAuth 2.0 (basic passwords are no longer accepted by Gmail or Microsoft). The assistant can read mail
      freely, but <strong>sending always waits for your approval</strong>.</p>

    @if (data(); as m) {
      @for (k of kinds; track k) {
        <div class="card">
          <h3>{{ info[k].title }}</h3>
          <details style="margin: 8px 0 14px"><summary class="hint" style="cursor: pointer">How to get a client ID</summary>
            <p class="hint">{{ info[k].steps }} <a [href]="info[k].link" target="_blank" rel="noopener noreferrer">Open console ↗</a></p></details>

          <div class="field"><span class="label">Redirect URI</span>
            <div class="row"><code style="flex: 1; overflow-wrap: anywhere">{{ m.apps[k].redirect_uri }}</code>
              <button class="btn sm" (click)="copy(m.apps[k].redirect_uri)">Copy</button></div></div>

          <div class="grid2">
            <div class="field"><label [for]="k + '-id'">Client ID</label>
              <input [id]="k + '-id'" class="input mono" [ngModel]="app(k).client_id" (ngModelChange)="setApp(k, 'client_id', $event)" /></div>
            <div class="field"><label [for]="k + '-sec'">Client secret</label>
              <input [id]="k + '-sec'" class="input mono" type="password" autocomplete="off" [ngModel]="app(k).client_secret" (ngModelChange)="setApp(k, 'client_secret', $event)"
                     [placeholder]="m.apps[k].has_secret ? 'Saved - leave blank to keep' : 'Optional for public clients'" /></div>
          </div>
          @if (k === 'outlook') {
            <div class="field"><label for="tenant">Tenant</label>
              <input id="tenant" class="input mono" [ngModel]="app(k).tenant" (ngModelChange)="setApp(k, 'tenant', $event)" placeholder="common" />
              <span class="hint"><code>common</code> allows work and personal accounts; use your tenant ID to restrict to one organisation.</span></div>
          }
          <div class="row">
            <button class="btn" (click)="saveApp(k)" [disabled]="!app(k).client_id.trim()">Save credentials</button>
            <button class="btn primary" (click)="connect(k)" [disabled]="!m.apps[k].client_id">Connect {{ info[k].title.split(' ')[0] }} account</button>
          </div>

          @for (a of accountsOf(k); track a.id) {
            <div class="row acct">
              <strong>{{ a.email }}</strong>
              @if (results()[a.id]; as r) { <span class="badge" [class.ok]="r.ok" [class.err]="!r.ok" [title]="r.message">{{ r.ok ? 'working' : 'error' }}</span> }
              <span class="spacer"></span>
              <button class="btn sm" (click)="test(a.id)">Test</button>
              <button class="btn sm danger" (click)="disconnect(a.id, a.email)">Disconnect</button>
            </div>
            @if (results()[a.id]; as r) { @if (!r.ok) { <div class="banner err">{{ r.message }}</div> } }
          }
        </div>
      }
    }
  `,
  styles: `.intro { margin: 0 0 16px; font-size: 14px; } h3 { margin: 0; } .acct { padding: 10px 0; border-top: 1px solid var(--border); margin-top: 14px; }`,
})
export class MailPage {
  private readonly api = inject(MailApi);
  private readonly toasts = inject(Toasts);
  private readonly route = inject(ActivatedRoute);
  protected readonly kinds: Kind[] = ['gmail', 'outlook'];
  protected readonly info = INFO;
  protected readonly data = signal<MailOverview | null>(null);
  protected readonly forms = signal<Record<Kind, { client_id: string; client_secret: string; tenant: string }>>({
    gmail: { client_id: '', client_secret: '', tenant: 'common' }, outlook: { client_id: '', client_secret: '', tenant: 'common' },
  });
  protected readonly results = signal<Record<number, { ok: boolean; message: string }>>({});
  protected readonly flash = signal('');
  protected readonly flashErr = signal(false);

  constructor() {
    const q = this.route.snapshot.queryParamMap;
    if (q.get('connected')) this.flash.set(`Connected ${q.get('connected')}.`);
    if (q.get('error')) { this.flash.set(`Connection failed: ${q.get('error')}`); this.flashErr.set(true); }
    this.load();
  }

  private async load(): Promise<void> {
    try {
      const m = await this.api.mail();
      this.data.set(m);
      this.forms.update((f) => ({
        gmail: { ...f.gmail, client_id: m.apps.gmail.client_id, tenant: m.apps.gmail.tenant },
        outlook: { ...f.outlook, client_id: m.apps.outlook.client_id, tenant: m.apps.outlook.tenant },
      }));
    } catch (e) { this.toasts.err(errorText(e)); }
  }

  protected app = (k: Kind) => this.forms()[k];
  protected setApp(k: Kind, f: 'client_id' | 'client_secret' | 'tenant', v: string): void { this.forms.update((m) => ({ ...m, [k]: { ...m[k], [f]: v } })); }
  protected accountsOf = (k: Kind) => this.data()?.accounts.filter((a) => a.kind === k) ?? [];

  protected async saveApp(k: Kind): Promise<void> {
    const f = this.forms()[k];
    try {
      await this.api.saveMailApp(k, { client_id: f.client_id.trim(), client_secret: f.client_secret === '' ? null : f.client_secret, tenant: f.tenant.trim() || 'common' });
      this.toasts.ok('Credentials saved');
      this.setApp(k, 'client_secret', '');
      await this.load();
    } catch (e) { this.toasts.err(errorText(e)); }
  }

  protected async connect(k: Kind): Promise<void> {
    try { window.location.href = (await this.api.connectMail(k)).auth_url; } catch (e) { this.toasts.err(errorText(e)); }
  }

  protected async test(id: number): Promise<void> {
    try { const r = await this.api.testMail(id); this.results.update((m) => ({ ...m, [id]: r })); this.toasts.show(r.message, r.ok ? 'ok' : 'err'); }
    catch (e) { this.toasts.err(errorText(e)); }
  }

  protected async disconnect(id: number, email: string): Promise<void> {
    if (!confirm(`Disconnect ${email}? Stored tokens are deleted.`)) return;
    try { await this.api.disconnectMail(id); await this.load(); } catch (e) { this.toasts.err(errorText(e)); }
  }

  protected async copy(t: string): Promise<void> {
    try { await navigator.clipboard.writeText(t); this.toasts.ok('Copied'); } catch { this.toasts.err('Copy failed'); }
  }
}
