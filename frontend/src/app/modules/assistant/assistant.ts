import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { errorText } from '../../core/rest';
import { Toasts } from '../../core/ui';
import { LlmApi } from '../llm/api';
import { Provider } from '../llm/models';
import { AssistantApi } from './api';
import { AgentSettings } from './models';

@Component({
  selector: 'app-assistant',
  imports: [FormsModule, RouterLink],
  template: `
    @if (s(); as v) {
      <div class="card">
        <h3>Behaviour</h3>
        <div class="field" style="margin-top: 14px"><label for="sp">System prompt</label>
          <textarea id="sp" class="input" rows="6" [ngModel]="v.system_prompt" (ngModelChange)="patch({ system_prompt: $event })"></textarea>
          <span class="hint">Applied to every chat, including Telegram and WhatsApp. Safety rules for email are added automatically.</span></div>
        <div class="grid2">
          <div class="field"><label for="dp">Default provider</label>
            <select id="dp" class="input" [ngModel]="v.default_provider_id" (ngModelChange)="patch({ default_provider_id: $event })">
              <option [ngValue]="null">First enabled provider</option>
              @for (p of providers(); track p.id) { <option [ngValue]="p.id">{{ p.name }}</option> }
            </select></div>
          <div class="field"><label for="dm">Default model</label>
            <input id="dm" class="input mono" [ngModel]="v.default_model" (ngModelChange)="patch({ default_model: $event || null })" placeholder="Provider default" />
            <span class="hint">Used for Telegram and WhatsApp, and for new web chats.</span></div>
          <div class="field"><label for="tp">Temperature <span class="hint">(blank = provider default)</span></label>
            <input id="tp" class="input" type="number" min="0" max="2" step="0.1" [ngModel]="v.temperature" (ngModelChange)="patch({ temperature: $event === '' || $event === null ? null : +$event })" /></div>
          <div class="field"><label for="mt">Max output tokens</label>
            <input id="mt" class="input" type="number" min="1" [ngModel]="v.max_tokens" (ngModelChange)="patch({ max_tokens: $event === '' || $event === null ? null : +$event })" /></div>
        </div>
      </div>

      <div class="card">
        <h3>Web</h3>
        <label class="row" style="gap: 10px; margin: 12px 0 4px"><span class="switch"><input type="checkbox" [ngModel]="v.web_tools_enabled" (ngModelChange)="patch({ web_tools_enabled: $event })" /><span></span></span>
          Allow web search and browsing in chats that switch on 🌐 Web</label>
        <p class="hint" style="margin: 0">Uses a real Chrome browser you can watch in the chat. Logins, payments, purchases and form submissions are never done for you; the assistant guides you through them instead. Search engine and options: <a routerLink="/settings/web">Web search settings</a>.</p>
      </div>

      <div class="card">
        <h3>Connectors</h3>
        <label class="row" style="gap: 10px; margin: 12px 0 4px"><span class="switch"><input type="checkbox" [ngModel]="v.connector_tools_enabled" (ngModelChange)="patch({ connector_tools_enabled: $event })" /><span></span></span>
          Let the assistant use tools from connected MCP servers</label>
        <p class="hint" style="margin: 0">Which servers and which tools, and whether each one runs on its own or asks you first: <a routerLink="/settings/connectors">Connectors</a>.</p>
        <div class="field" style="margin: 12px 0 0; max-width: 320px"><label for="mct">Most connector tools per message</label>
          <input id="mct" class="input" type="number" min="0" max="128" [ngModel]="v.max_connector_tools" (ngModelChange)="patch({ max_connector_tools: +$event })" />
          <span class="hint">0–128. Providers accept at most 128 tools in total; tools over the limit are not offered (the assistant is told which).</span></div>
        <div class="field" style="margin: 12px 0 0; max-width: 320px"><label for="mcc">Most connector tool calls per message</label>
          <input id="mcc" class="input" type="number" min="1" max="100" [ngModel]="v.max_connector_calls_per_turn" (ngModelChange)="patch({ max_connector_calls_per_turn: +$event })" />
          <span class="hint">1–100. Calls that run and calls sent to you for approval both count; past the limit the assistant stops calling tools for that message.</span></div>
        <label class="row" style="gap: 10px; margin: 12px 0 4px"><span class="switch"><input type="checkbox" [ngModel]="v.resume_channel_chats" (ngModelChange)="patch({ resume_channel_chats: $event })" /><span></span></span>
          After I approve a request from Telegram or WhatsApp, let the assistant reply there on its own</label>
        <p class="hint" style="margin: 0">Off: the outcome is saved in that chat and the assistant uses it with your next message. Web chats always continue right after you decide.</p>
      </div>

      <div class="card">
        <h3>Email</h3>
        <label class="row" style="gap: 10px; margin: 12px 0"><span class="switch"><input type="checkbox" [ngModel]="v.mail_tools_enabled" (ngModelChange)="patch({ mail_tools_enabled: $event })" /><span></span></span>
          Let the assistant read mail and request sends (sends still need your approval)</label>
        <label class="row" style="gap: 10px"><span class="switch"><input type="checkbox" [ngModel]="v.notify_new_mail" (ngModelChange)="patch({ notify_new_mail: $event })" /><span></span></span>
          Notify me of new mail (sender and subject only)</label>
        @if (v.notify_new_mail) {
          <div class="grid2" style="margin-top: 14px">
            <div class="field"><label for="nc">Channel</label>
              <select id="nc" class="input" [ngModel]="v.notify_channel" (ngModelChange)="patch({ notify_channel: $event })">
                <option value="telegram">Telegram</option><option value="whatsapp">WhatsApp</option></select></div>
            <div class="field"><label for="ni">Chat ID</label>
              <input id="ni" class="input mono" [ngModel]="v.notify_chat_id" (ngModelChange)="patch({ notify_chat_id: $event })" placeholder="Your Telegram user ID or phone number" /></div>
          </div>
        }
      </div>

      <div class="row"><span class="spacer"></span><button class="btn primary" (click)="save()" [disabled]="saving()">{{ saving() ? 'Saving…' : 'Save settings' }}</button></div>
    }
  `,
  styles: `h3 { margin: 0; }`,
})
export class AssistantPage {
  private readonly api = inject(AssistantApi);
  private readonly llm = inject(LlmApi);
  private readonly toasts = inject(Toasts);
  protected readonly s = signal<AgentSettings | null>(null);
  protected readonly providers = signal<Provider[]>([]);
  protected readonly saving = signal(false);
  protected readonly ready = computed(() => !!this.s());

  constructor() {
    Promise.all([this.api.agentSettings(), this.llm.providers()])
      .then(([s, p]) => { this.s.set(s); this.providers.set(p); })
      .catch((e) => this.toasts.err(errorText(e)));
  }

  protected patch(v: Partial<AgentSettings>): void { this.s.update((x) => (x ? { ...x, ...v } : x)); }

  protected async save(): Promise<void> {
    const v = this.s();
    if (!v) return;
    this.saving.set(true);
    try { this.s.set(await this.api.saveAgentSettings(v)); this.toasts.ok('Settings saved'); }
    catch (e) { this.toasts.err(errorText(e)); }
    finally { this.saving.set(false); }
  }
}
