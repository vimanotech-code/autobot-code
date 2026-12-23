import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { errorText } from '../../core/rest';
import { Toasts } from '../../core/ui';
import { ChatApi } from './api';
import { WebSettings, WebSettingsInfo, WebTestResult } from './models';

const SAFE_LABEL: Record<string, string> = { strict: 'Strict', moderate: 'Moderate', off: 'Off' };

/** Settings → Web search: which search engine the assistant's browser uses, and how. */
@Component({
  selector: 'app-web-settings',
  imports: [FormsModule, RouterLink],
  template: `
    <p class="hint intro">The assistant searches with a real Chrome browser in chats where <strong>🌐 Web</strong> is switched on.
      Choose the search engine and how searches run. The on/off master switch is under <a routerLink="/settings/assistant">Assistant</a>.</p>

    @if (info(); as i) {
      @if (!i.available) {
        <div class="banner err" role="alert">Playwright is not installed on the server, so web search is unavailable. Run
          <code>backend/.venv/bin/pip install -r backend/requirements.txt</code> and restart.</div>
      }
      @if (s(); as v) {
        <div class="card">
          <h3>Search engine</h3>
          <div class="engines" role="radiogroup" aria-label="Search engine">
            @for (e of i.engines; track e.id) {
              <label class="engine" [class.on]="v.engine === e.id">
                <input type="radio" name="engine" [value]="e.id" [ngModel]="v.engine" (ngModelChange)="patch({ engine: $event })" />
                <span>{{ e.label }}</span>
              </label>
            }
          </div>
          @if (v.engine === 'custom') {
            <div class="field" style="margin-top: 12px"><label for="cu">Search URL</label>
              <input id="cu" class="input mono" [ngModel]="v.custom_url" (ngModelChange)="patch({ custom_url: $event })"
                     placeholder="https://search.example.org/search?q={q}" />
              <span class="hint">Must start with <code>https://</code> and contain <code>{{ '{' }}q{{ '}' }}</code> where the query goes.
                Works with most engines whose results are headings that link to the pages.</span>
              @if (customError()) { <span class="hint err">{{ customError() }}</span> }</div>
          }
          <label class="row" style="gap: 10px; margin-top: 14px"><span class="switch"><input type="checkbox" [ngModel]="v.fallback" (ngModelChange)="patch({ fallback: $event })" /><span></span></span>
            If it returns nothing (blocked, rate-limited, no results), try the other engines</label>
        </div>

        <div class="card">
          <h3>Search options</h3>
          <div class="grid2">
            <div class="field"><label for="ss">SafeSearch</label>
              <select id="ss" class="input" [ngModel]="v.safe_search" (ngModelChange)="patch({ safe_search: $event })">
                @for (l of i.safe_levels; track l) { <option [value]="l">{{ safeLabel[l] }}</option> }
              </select></div>
            <div class="field"><label for="lc">Language / region</label>
              <select id="lc" class="input" [ngModel]="v.locale" (ngModelChange)="patch({ locale: $event })">
                @for (l of i.locales; track l) { <option [value]="l">{{ l }}</option> }
              </select></div>
          </div>
          <div class="field"><label for="pr">Pages to read per search: <strong>{{ v.pages_to_read }}</strong></label>
            <input id="pr" type="range" min="0" max="5" step="1" [ngModel]="v.pages_to_read" (ngModelChange)="patch({ pages_to_read: +$event })" />
            <span class="hint">0 = answer from the result snippets only (fastest). More pages = better answers, slower searches.</span></div>
          <label class="row" style="gap: 10px"><span class="switch"><input type="checkbox" [ngModel]="v.show_window" (ngModelChange)="patch({ show_window: $event })" /><span></span></span>
            Show the browser window on the computer running Autobot (the chat always shows a live view)</label>
        </div>

        <div class="row" style="margin-bottom: 18px">
          <button class="btn primary" (click)="save()" [disabled]="saving() || !!customError()">{{ saving() ? 'Saving…' : 'Save' }}</button>
          @if (dirty()) { <span class="hint">Unsaved changes</span> }
        </div>

        <div class="card">
          <h3>Test search</h3>
          <p class="hint" style="margin-top: 4px">Runs a real search with the settings above (saved or not) and shows what comes back.</p>
          <form class="row" (ngSubmit)="test()">
            <input class="input" style="flex: 1" name="q" [(ngModel)]="query" placeholder="Search for…" aria-label="Test query" />
            <button class="btn" type="submit" [disabled]="testing() || !query.trim() || !!customError()">{{ testing() ? 'Searching…' : 'Test' }}</button>
          </form>
          @if (result(); as r) {
            <div class="result" [class.ok]="r.ok" role="status">
              <strong>{{ r.ok ? '✓' : '✕' }} {{ r.message }}</strong>@if (r.seconds) { <span class="hint"> · {{ r.seconds }}s</span> }
              @for (t of r.tried ?? []; track t) { <div class="hint err">{{ t }}</div> }
              @if (r.results.length) {
                <ol>@for (x of r.results; track x.url) { <li><a [href]="x.url" target="_blank" rel="noopener noreferrer">{{ x.title }}</a> <span class="hint">{{ host(x.url) }}</span></li> }</ol>
              }
            </div>
          }
        </div>
      }
    } @else if (loadError()) {
      <div class="banner err" role="alert">{{ loadError() }}</div>
    } @else {
      <p class="hint">Loading…</p>
    }
  `,
  styles: `
    h3 { margin: 0 0 10px; }
    .intro { margin-top: 0; }
    .engines { display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 8px; }
    .engine { display: flex; gap: 8px; align-items: center; padding: 9px 12px; border: 1px solid var(--border); border-radius: 10px; cursor: pointer; font-size: 14px; }
    .engine:hover { border-color: var(--accent); }
    .engine.on { border-color: var(--accent); background: var(--accent-soft); font-weight: 600; }
    .engine input { accent-color: var(--accent); }
    input[type=range] { width: 100%; accent-color: var(--accent); }
    .hint.err { color: var(--danger); }
    .result { margin-top: 12px; padding: 10px 12px; border-radius: 10px; border: 1px solid var(--danger); }
    .result.ok { border-color: var(--ok); }
    .result ol { margin: 8px 0 0; padding-left: 20px; display: grid; gap: 3px; }
    .result li .hint { margin-left: 6px; }
  `,
})
export class WebSettingsPage {
  private readonly api = inject(ChatApi);
  private readonly toasts = inject(Toasts);
  protected readonly safeLabel = SAFE_LABEL;
  protected readonly info = signal<WebSettingsInfo | null>(null);
  protected readonly s = signal<WebSettings | null>(null);
  private readonly saved = signal<string>('');
  protected readonly loadError = signal('');
  protected readonly saving = signal(false);
  protected readonly testing = signal(false);
  protected readonly result = signal<WebTestResult | null>(null);
  protected query = 'latest news';

  protected readonly dirty = computed(() => !!this.s() && JSON.stringify(this.s()) !== this.saved());
  protected readonly customError = computed(() => {
    const v = this.s();
    if (!v || v.engine !== 'custom') return '';
    if (!v.custom_url.includes('{q}')) return 'The URL needs {q} where the query goes.';
    if (!v.custom_url.trim().startsWith('https://')) return 'The URL must start with https://';
    return '';
  });

  constructor() {
    this.api.webSettings().then((i) => {
      this.info.set(i);
      this.s.set({ ...i.settings });
      this.saved.set(JSON.stringify(i.settings));
    }).catch((e) => this.loadError.set(errorText(e)));
  }

  protected patch(p: Partial<WebSettings>): void {
    this.s.update((v) => (v ? { ...v, ...p } : v));
  }

  protected async save(): Promise<void> {
    const v = this.s();
    if (!v) return;
    this.saving.set(true);
    try {
      const out = await this.api.saveWebSettings(v);
      this.s.set(out);
      this.saved.set(JSON.stringify(out));
      this.toasts.ok('Web search settings saved');
    } catch (e) {
      this.toasts.err(errorText(e));
    } finally {
      this.saving.set(false);
    }
  }

  protected async test(): Promise<void> {
    this.testing.set(true);
    this.result.set(null);
    try {
      this.result.set(await this.api.testWebSearch(this.query.trim(), this.s()));
    } catch (e) {
      this.result.set({ ok: false, message: errorText(e), results: [] });
    } finally {
      this.testing.set(false);
    }
  }

  protected host(url: string): string {
    try { return new URL(url).hostname.replace(/^www\./, ''); } catch { return ''; }
  }
}
