import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { errorText } from '../../core/rest';
import { ChannelsApi } from './api';
import { ChannelView } from './models';
import { Toasts } from '../../core/ui';

interface Draft { enabled: boolean; allow: string; config: Record<string, string>; }

@Component({
  selector: 'app-channels',
  imports: [FormsModule],
  template: `
    <p class="hint intro">Only senders on a channel's allow-list can talk to the assistant. Anyone else is ignored and shows up under
      “Waiting for approval” so you can admit them with one click.</p>

    @for (c of channels(); track c.kind) {
      <div class="card">
        <div class="row">
          <h3>{{ c.kind === 'telegram' ? 'Telegram' : 'WhatsApp (Cloud API)' }}</h3>
          @if (c.running) { <span class="badge ok">running</span> }
          @else if (c.enabled) { <span class="badge warn">enabled but not running</span> }
          @else { <span class="badge">off - switch “Enabled” on and Save</span> }
          <span class="spacer"></span>
          <button class="btn sm" (click)="test(c.kind)">Test connection</button>
        </div>

        @if (results()[c.kind]; as r) { <div class="banner" [class.ok]="r.ok" [class.err]="!r.ok" role="status" style="margin-top: 10px">{{ r.message }}</div> }

        @if (c.error) { <div class="banner err" role="status" style="margin-top: 10px">{{ c.error }}</div> }

        @if (c.kind === 'telegram') {
          <ol class="steps">
            <li [class.done]="c.secrets_set['bot_token']">Paste the bot token from @BotFather and Save.</li>
            <li [class.done]="c.running">Switch <strong>Enabled</strong> on (bottom of this card) and Save. The status above turns “running”.</li>
            <li [class.done]="hasId(c) || c.pending.length">Open your bot in Telegram and send it any message. You appear under “Waiting for approval”.</li>
            <li [class.done]="hasId(c)">Click <strong>Allow</strong>. From then on, messages to the bot are answered by your default LLM.</li>
          </ol>
        }

        <div style="margin-top: 14px">
          @if (c.kind === 'telegram') {
            <div class="field"><label [for]="'t-token'">Bot token</label>
              <input id="t-token" class="input mono" type="password" autocomplete="off" [ngModel]="d(c.kind).config['bot_token']" (ngModelChange)="set(c.kind, 'bot_token', $event)"
                     [placeholder]="c.secrets_set['bot_token'] ? 'Saved - leave blank to keep' : '123456:ABC… from @BotFather'" />
              <span class="hint">Create a bot with @BotFather. The assistant uses long polling, so no public URL is needed.</span></div>
            <div class="field"><label for="t-bc">Telegram channels to post to <span class="hint">(optional, one per line)</span></label>
              <textarea id="t-bc" class="input mono" rows="2" [ngModel]="d(c.kind).config['broadcast_channels']" (ngModelChange)="set(c.kind, 'broadcast_channels', $event)"
                        placeholder="@mychannel   or   -1001234567890"></textarea>
              <span class="hint">One-way: the bot can post to a channel, not read it. In Telegram: create a channel → Administrators → add your bot with the
                “Post messages” right. A public channel shows posts to everyone, so don't route private mail alerts there.</span>
              @if (c.broadcast?.length) {
                <div class="chips">@for (b of c.broadcast; track b) {
                  <span class="chip2"><code>{{ b }}</code> <button class="btn sm ghost" (click)="checkTarget(b)">Check</button></span>
                }</div>
                @if (chanResult(); as r) { <div class="banner" [class.ok]="r.ok" [class.err]="!r.ok" role="status">{{ r.message }}</div> }
              }
            </div>
          } @else {
            <div class="grid2">
              <div class="field"><label for="w-pid">Phone number ID</label>
                <input id="w-pid" class="input mono" [ngModel]="d(c.kind).config['phone_number_id']" (ngModelChange)="set(c.kind, 'phone_number_id', $event)" /></div>
              <div class="field"><label for="w-ver">Graph API version</label>
                <input id="w-ver" class="input mono" [ngModel]="d(c.kind).config['api_version']" (ngModelChange)="set(c.kind, 'api_version', $event)" placeholder="v23.0" /></div>
            </div>
            <div class="grid2">
              <div class="field"><label for="w-tok">Access token</label>
                <input id="w-tok" class="input mono" type="password" autocomplete="off" [ngModel]="d(c.kind).config['access_token']" (ngModelChange)="set(c.kind, 'access_token', $event)"
                       [placeholder]="c.secrets_set['access_token'] ? 'Saved - leave blank to keep' : 'Permanent system-user token'" /></div>
              <div class="field"><label for="w-sec">App secret</label>
                <input id="w-sec" class="input mono" type="password" autocomplete="off" [ngModel]="d(c.kind).config['app_secret']" (ngModelChange)="set(c.kind, 'app_secret', $event)"
                       [placeholder]="c.secrets_set['app_secret'] ? 'Saved - leave blank to keep' : 'Required to verify webhook signatures'" /></div>
            </div>
            <div class="banner">
              <strong>Webhook setup (Meta developer console → WhatsApp → Configuration)</strong><br />
              Callback URL: <code>{{ c.webhook_url }}</code> <button class="btn sm ghost" (click)="copy(c.webhook_url!)">Copy</button><br />
              Verify token: @if (verifyToken()) { <code>{{ verifyToken() }}</code> <button class="btn sm ghost" (click)="copy(verifyToken()!)">Copy</button> }
              @else { <button class="btn sm" (click)="loadVerify()">Reveal</button> }<br />
              <span class="hint">Meta needs a public HTTPS URL - use a tunnel such as Cloudflare Tunnel or ngrok while developing, and set
                <code>AUTOBOT_PUBLIC_URL</code> to match. Subscribe to the <code>messages</code> field.</span>
            </div>
          }

          <div class="field"><label [for]="c.kind + '-allow'">Allowed sender IDs <span class="hint">(one per line)</span></label>
            <textarea [id]="c.kind + '-allow'" class="input mono" rows="3" [ngModel]="d(c.kind).allow" (ngModelChange)="setAllow(c.kind, $event)"
                      [placeholder]="c.kind === 'telegram' ? 'Numeric Telegram user IDs - message the bot /whoami to see yours' : 'Phone numbers in international format without +, e.g. 919876543210'"></textarea></div>

          @if (c.kind === 'telegram' && badIds(c.kind).length) {
            <div class="banner err" role="status">Telegram needs numeric user IDs, not phone numbers or usernames
              (<code>{{ badIds(c.kind).join(', ') }}</code>). Message the bot, then click <strong>Allow</strong> under “Waiting for approval”,
              or send it <code>/whoami</code> to see your ID.</div>
          }

          @if (c.pending.length) {
            <div class="field"><span class="label">Waiting for approval</span>
              @for (p of c.pending; track p.id) {
                <div class="row pend"><code>{{ p.id }}</code><span>{{ p.name }}</span><span class="spacer"></span>
                  <button class="btn sm primary" (click)="admit(c, p.id)">Allow</button></div>
              }
            </div>
          }

          @if (c.running && recipients(c).length) {
            <div class="field"><label [for]="c.kind + '-send'">Send a message from here</label>
              <div class="row">
                <select class="input" style="max-width: 200px" [ngModel]="sendTo(c)" (ngModelChange)="sendChat.set($event)" aria-label="Recipient">
                  @for (id of recipients(c); track id) { <option [value]="id">{{ id }}{{ id.startsWith('@') || id.startsWith('-') ? ' (channel)' : '' }}</option> }
                </select>
                <input [id]="c.kind + '-send'" class="input" style="flex: 1; min-width: 180px" [ngModel]="sendText()" (ngModelChange)="sendText.set($event)"
                       (keydown.enter)="send(c)" placeholder="Type a message to deliver through this channel" />
                <button class="btn" (click)="send(c)" [disabled]="!sendText().trim() || sending()">{{ sending() ? 'Sending…' : 'Send' }}</button>
              </div></div>
          }

          <div class="row">
            <label class="row" style="gap: 8px"><span class="switch"><input type="checkbox" [ngModel]="d(c.kind).enabled" (ngModelChange)="setEnabled(c.kind, $event)" /><span></span></span> Enabled</label>
            <span class="spacer"></span>
            <button class="btn primary" (click)="save(c.kind)">Save</button>
          </div>
        </div>
      </div>
    }

    <div class="banner"><strong>Why the official WhatsApp API?</strong> Unofficial WhatsApp-Web libraries (Baileys, whatsapp-web.js) break WhatsApp's terms
      and numbers get banned, sometimes permanently. The Cloud API is the supported route; it needs a Meta business app and a number not used in the
      regular WhatsApp app.</div>
  `,
  styles: `.chips { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 6px; } .chip2 { display: inline-flex; align-items: center; gap: 6px; padding: 2px 4px 2px 10px; border: 1px solid var(--border); border-radius: 999px; }
    .steps { margin: 12px 0 0; padding-left: 20px; font-size: 13px; color: var(--muted, #666); display: grid; gap: 4px; } .steps li.done { color: inherit; list-style: '✓  '; }
    .intro { margin: 0 0 16px; font-size: 14px; } h3 { margin: 0; } .pend { padding: 6px 0; border-bottom: 1px solid var(--border); }`,
})
export class ChannelsPage {
  private readonly api = inject(ChannelsApi);
  private readonly toasts = inject(Toasts);
  protected readonly channels = signal<ChannelView[]>([]);
  protected readonly drafts = signal<Record<string, Draft>>({});
  protected readonly results = signal<Record<string, { ok: boolean; message: string }>>({});
  protected readonly verifyToken = signal<string | null>(null);
  protected readonly sendChat = signal('');
  protected readonly sendText = signal('');
  protected readonly sending = signal(false);

  constructor() { this.load(); }

  private async load(): Promise<void> {
    try { this.apply(await this.api.channels()); } catch (e) { this.toasts.err(errorText(e)); }
  }

  private apply(list: ChannelView[]): void {
    this.channels.set(list);
    this.drafts.set(Object.fromEntries(list.map((c) => [c.kind, { enabled: c.enabled, allow: c.allow_list.join('\n'), config: { ...c.config } }])));
  }

  protected d = (k: string): Draft => this.drafts()[k] ?? { enabled: false, allow: '', config: {} };
  protected set(k: string, f: string, v: string): void { this.drafts.update((m) => ({ ...m, [k]: { ...m[k], config: { ...m[k].config, [f]: v } } })); }
  protected setAllow(k: string, v: string): void { this.drafts.update((m) => ({ ...m, [k]: { ...m[k], allow: v } })); }
  protected setEnabled(k: string, v: boolean): void { this.drafts.update((m) => ({ ...m, [k]: { ...m[k], enabled: v } })); }

  protected admit(c: ChannelView, id: string): void {
    const cur = this.d(c.kind).allow.split('\n').map((s) => s.trim()).filter(Boolean);
    if (!cur.includes(id)) this.setAllow(c.kind, [...cur, id].join('\n'));
    this.save(c.kind);
  }

  protected badIds(k: string): string[] {
    return this.d(k).allow.split('\n').map((s) => s.trim()).filter((s) => s && !/^-?\d+$/.test(s));
  }

  protected hasId(c: ChannelView): boolean { return c.allow_list.some((x) => /^-?\d+$/.test(x)); }

  protected recipients = (c: ChannelView): string[] => [...c.allow_list.filter((x) => /^\d+$/.test(x) || c.kind !== 'telegram'), ...(c.broadcast ?? [])];
  protected readonly chanResult = signal<{ ok: boolean; message: string } | null>(null);
  protected sendTo(c: ChannelView): string { const r = this.recipients(c); return r.includes(this.sendChat()) ? this.sendChat() : r[0]; }

  protected async checkTarget(chat: string): Promise<void> {
    this.chanResult.set({ ok: true, message: `Checking ${chat}…` });
    try { this.chanResult.set(await this.api.checkChannel(chat)); } catch (e) { this.chanResult.set({ ok: false, message: errorText(e) }); }
  }

  protected async send(c: ChannelView): Promise<void> {
    const text = this.sendText().trim();
    if (!text || this.sending()) return;
    this.sending.set(true);
    try { await this.api.sendChannel(c.kind, this.sendTo(c), text); this.sendText.set(''); this.toasts.ok('Sent'); }
    catch (e) { this.toasts.err(errorText(e)); } finally { this.sending.set(false); }
  }

  protected async save(kind: string): Promise<void> {
    const d = this.d(kind);
    // blank secret field = keep the stored value (the API treats null/absent as "unchanged")
    const config: Record<string, string | null> = {};
    const secretKeys = Object.keys(this.channels().find((c) => c.kind === kind)?.secrets_set ?? {});
    for (const [k, v] of Object.entries(d.config)) config[k] = v === '' && secretKeys.includes(k) ? null : v;
    try {
      const view = await this.api.saveChannel(kind, { enabled: d.enabled, allow_list: d.allow.split('\n').map((s) => s.trim()).filter(Boolean), config });
      this.channels.update((l) => l.map((c) => (c.kind === kind ? view : c)));
      this.drafts.update((m) => ({ ...m, [kind]: { enabled: view.enabled, allow: view.allow_list.join('\n'), config: { ...view.config } } }));
      this.toasts.ok(view.running ? 'Saved - channel is running' : 'Saved');
    } catch (e) { this.toasts.err(errorText(e)); }
  }

  protected async test(kind: string): Promise<void> {
    try { const r = await this.api.testChannel(kind); this.results.update((m) => ({ ...m, [kind]: r })); }
    catch (e) { this.results.update((m) => ({ ...m, [kind]: { ok: false, message: errorText(e) } })); }
  }

  protected async loadVerify(): Promise<void> {
    try { this.verifyToken.set((await this.api.whatsappVerifyToken()).verify_token ?? 'Save the channel once to generate a token'); } catch (e) { this.toasts.err(errorText(e)); }
  }

  protected async copy(t: string): Promise<void> {
    try { await navigator.clipboard.writeText(t); this.toasts.ok('Copied'); } catch { this.toasts.err('Copy failed'); }
  }
}
