import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { errorText } from '../../core/rest';
import { LlmApi } from './api';
import { ModelRefreshRow, Provider, ProviderInput, ProviderKind } from './models';
import { Toasts } from '../../core/ui';

const blank = (): ProviderInput & { id?: number } => ({ name: '', kind: 'openai', base_url: '', api_key: '', default_model: '', enabled: true, max_connector_tools: null });

@Component({
  selector: 'app-providers',
  imports: [FormsModule],
  template: `
    <p class="hint intro">Connect one or more LLM backends. Keys are encrypted at rest and never sent back to the browser.
      Models are listed live from each provider, so new releases appear without any code change.</p>

    @if (providers().length) {
      <div class="card">
        <div class="row">
          <h3>Latest models</h3>
          <span class="spacer"></span>
          <button class="btn" (click)="refreshAll()" [disabled]="refreshing()">{{ refreshing() ? 'Fetching…' : 'Fetch latest from all providers' }}</button>
        </div>
        <p class="hint">Asks every enabled provider for its live model list (newest first where the provider reports dates). Click a model to make it that provider's default.</p>
        @for (r of refresh(); track r.id) {
          <div class="mrow">
            <div class="row"><strong>{{ r.name }}</strong><span class="badge">{{ label(r.kind) }}</span>
              @if (r.ok) { <span class="hint">{{ r.models.length }} models</span> }</div>
            @if (!r.ok) { <div class="banner err" role="status">{{ r.error }}</div> }
            @if (r.ok && r.default_model && r.default_listed === false) {
              <div class="banner err" role="status">Default model <code>{{ r.default_model }}</code> is not in this provider's live list. Pick one below.</div>
            }
            @if (r.ok) {
              <div class="chips">
                @for (m of shown(r); track m) {
                  <button class="chip mono" [class.on]="m === r.default_model" (click)="setDefault(r, m)" [title]="'Use ' + m + ' as default'">{{ m }}</button>
                }
                @if (r.models.length > 12 && !expanded()[r.id]) { <button class="chip" (click)="expand(r.id)">+{{ r.models.length - 12 }} more</button> }
              </div>
            }
          </div>
        }
      </div>
    }

    @for (p of providers(); track p.id) {
      <div class="card">
        <div class="row">
          <h3>{{ p.name }}</h3>
          <span class="badge">{{ label(p.kind) }}</span>
          @if (!p.enabled) { <span class="badge warn">disabled</span> }
          <span class="spacer"></span>
          <button class="btn sm" (click)="test(p)" [disabled]="testing() === p.id">{{ testing() === p.id ? 'Testing…' : 'Test' }}</button>
          <button class="btn sm" (click)="edit(p)">Edit</button>
          <button class="btn sm danger" (click)="remove(p)">Delete</button>
        </div>
        <p class="hint">Default model: <code>{{ p.default_model || '—' }}</code> ·
          {{ p.has_api_key ? 'key ' + p.api_key_hint : 'no API key' }}
          @if (p.base_url) { · <code>{{ p.base_url }}</code> }
          @if (p.max_connector_tools !== null) { · at most {{ p.max_connector_tools }} connector tools }</p>
        @if (results()[p.id]; as r) { <div class="banner" [class.ok]="r.ok" [class.err]="!r.ok" role="status">{{ r.message }}</div> }
      </div>
    } @empty {
      @if (loaded()) { <div class="banner">No providers yet. Add one below to start chatting.</div> }
    }

    <div class="card">
      <h3>{{ form().id ? 'Edit provider' : 'Add provider' }}</h3>
      <div class="grid2" style="margin-top: 14px">
        <div class="field"><label for="pk">Type</label>
          <select id="pk" class="input" [ngModel]="form().kind" (ngModelChange)="onKind($event)" [disabled]="!!form().id">
            @for (k of kinds(); track k.kind) { <option [value]="k.kind">{{ k.label }}</option> }
          </select></div>
        <div class="field"><label for="pn">Name</label>
          <input id="pn" class="input" [ngModel]="form().name" (ngModelChange)="patch({ name: $event })" placeholder="e.g. Claude work" /></div>
      </div>
      @if (kind()?.needs_key !== false) {
        <div class="field"><label for="pa">API key</label>
          <input id="pa" class="input" type="password" autocomplete="off" [ngModel]="form().api_key" (ngModelChange)="patch({ api_key: $event })" (change)="fetchModels()"
                 [placeholder]="form().id ? 'Leave blank to keep the saved key' : 'Paste your key'" /></div>
      }
      <div class="field"><label for="pb">Base URL</label>
        <input id="pb" class="input mono" [ngModel]="form().base_url" (ngModelChange)="patch({ base_url: $event })" (change)="fetchModels()" [placeholder]="kind()?.base_url || 'https://host/v1'" />
        @if (form().kind === 'ollama') { <span class="hint">Local Ollama listens on http://localhost:11434. Remote or Docker hosts: set the address here.</span> }
        @if (form().kind === 'custom') { <span class="hint">Any server that speaks the OpenAI Chat Completions protocol (LM Studio, vLLM, LiteLLM proxy, Azure…).</span> }
      </div>
      <div class="field"><label for="pm">Default model</label>
        <div class="row">
          @if (customModel()) {
            <input id="pm" class="input mono" style="flex: 1; min-width: 200px" [ngModel]="form().default_model" (ngModelChange)="patch({ default_model: $event })" placeholder="Type a model id" />
          } @else {
            <select id="pm" class="input mono" style="flex: 1; min-width: 200px" [ngModel]="form().default_model || ''" (ngModelChange)="onModel($event)">
              <option value="" disabled>{{ models().length ? 'Choose a model' : 'Click "Fetch models" first' }}</option>
              @for (m of modelChoices(); track m) { <option [value]="m">{{ m }}</option> }
              <option value="__custom__">Other (type an id)…</option>
            </select>
          }
          <button class="btn" (click)="fetchModels()" [disabled]="!canFetch() || fetching()" [title]="canFetch() ? '' : 'Enter the API key first'">{{ fetching() ? 'Fetching…' : 'Fetch models' }}</button>
        </div>
        @if (fetchError()) { <div class="banner err" role="status">{{ fetchError() }}</div> }
        @else if (models().length) { <span class="hint">{{ models().length }} models found, newest first.</span> }
      </div>
      <div class="field" style="max-width: 420px">
        <label for="pt">Most connector tools for this provider</label>
        <input id="pt" class="input" type="number" min="0" max="128" placeholder="Same as Settings → Assistant"
               [ngModel]="form().max_connector_tools" (ngModelChange)="patch({ max_connector_tools: toLimit($event) })" />
        <span class="hint">Leave empty to use the assistant setting. Every tool's description is part of each message the
          model must read first, so a model running on this computer's processor gets much faster with fewer tools
          (try 5; 0 turns connector tools off for it).</span>
      </div>
      <div class="row">
        <label class="row" style="gap: 8px"><span class="switch"><input type="checkbox" [ngModel]="form().enabled" (ngModelChange)="patch({ enabled: $event })" /><span></span></span> Enabled</label>
        <span class="spacer"></span>
        @if (form().id) { <button class="btn" (click)="reset()">Cancel</button> }
        <button class="btn primary" (click)="save()" [disabled]="!canSave()">{{ form().id ? 'Save changes' : 'Add provider' }}</button>
      </div>
    </div>
  `,
  styles: `.intro { margin: 0 0 16px; font-size: 14px; } h3 { margin: 0; }
    .mrow { margin-top: 14px; display: grid; gap: 8px; }
    .chips { display: flex; flex-wrap: wrap; gap: 6px; }
    .chip { border: 1px solid var(--border, #ddd); background: transparent; color: inherit; border-radius: 999px; padding: 3px 10px; font-size: 12px; cursor: pointer; }
    .chip:hover { border-color: var(--accent, #c96442); }
    .chip.on { background: var(--accent, #c96442); color: #fff; border-color: transparent; }`,
})
export class ProvidersPage {
  private readonly api = inject(LlmApi);
  private readonly toasts = inject(Toasts);

  protected readonly providers = signal<Provider[]>([]);
  protected readonly kinds = signal<ProviderKind[]>([]);
  protected readonly loaded = signal(false);
  protected readonly form = signal(blank());
  protected readonly models = signal<string[]>([]);
  protected readonly fetching = signal(false);
  protected readonly fetchError = signal('');
  protected readonly customModel = signal(false);
  protected readonly storedKey = signal(false);
  protected readonly testing = signal<number | null>(null);
  protected readonly refresh = signal<ModelRefreshRow[]>([]);
  protected readonly refreshing = signal(false);
  protected readonly expanded = signal<Record<number, boolean>>({});
  protected readonly results = signal<Record<number, { ok: boolean; message: string }>>({});
  protected readonly kind = computed(() => this.kinds().find((k) => k.kind === this.form().kind));
  protected readonly canFetch = computed(() => {
    const f = this.form();
    if (!(f.base_url || '').trim()) return false;
    return this.kind()?.needs_key === false || !!f.api_key || (!!f.id && this.storedKey());
  });
  protected readonly modelChoices = computed(() => {
    const cur = this.form().default_model;
    const m = this.models();
    return cur && !m.includes(cur) ? [cur, ...m] : m;
  });
  protected readonly canSave = computed(() => !!this.form().name.trim());

  constructor() { this.load(); }

  private async load(): Promise<void> {
    try {
      const [k, p] = await Promise.all([this.api.providerKinds(), this.api.providers()]);
      this.kinds.set(k); this.providers.set(p); this.patch({ base_url: this.defaultUrl(this.form().kind) });
    } catch (e) { this.toasts.err(errorText(e)); } finally { this.loaded.set(true); }
  }

  protected label = (k: string) => this.kinds().find((x) => x.kind === k)?.label ?? k;
  private defaultUrl = (k: string) => this.kinds().find((x) => x.kind === k)?.base_url ?? '';

  protected onKind(k: string): void {
    this.form.update((f) => ({ ...f, kind: k, base_url: this.defaultUrl(k), default_model: '' }));
    this.models.set([]); this.fetchError.set(''); this.customModel.set(false);
    this.fetchModels(); // keyless kinds (Ollama) can list right away
  }

  protected onModel(v: string): void {
    if (v === '__custom__') { this.customModel.set(true); this.patch({ default_model: '' }); } else this.patch({ default_model: v });
  }

  /** The limit field: empty means "use the assistant setting" (null); otherwise a whole number 0–128. */
  protected toLimit(v: unknown): number | null {
    if (v === null || v === undefined || v === '') return null;
    const n = Math.round(Number(v));
    return Number.isFinite(n) ? Math.min(128, Math.max(0, n)) : null;
  }

  protected patch(v: Partial<ProviderInput>): void { this.form.update((f) => ({ ...f, ...v })); }

  protected edit(p: Provider): void {
    this.form.set({ id: p.id, name: p.name, kind: p.kind, base_url: p.base_url || this.defaultUrl(p.kind), api_key: '', default_model: p.default_model ?? '', enabled: p.enabled, max_connector_tools: p.max_connector_tools });
    this.models.set([]); this.fetchError.set(''); this.customModel.set(false); this.storedKey.set(p.has_api_key);
    this.fetchModels();
    window.scrollTo({ top: document.body.scrollHeight, behavior: 'smooth' });
  }
  protected reset(): void {
    this.form.set({ ...blank(), base_url: this.defaultUrl('openai') });
    this.models.set([]); this.fetchError.set(''); this.customModel.set(false); this.storedKey.set(false);
  }

  protected async save(): Promise<void> {
    const f = this.form();
    const body: ProviderInput = { name: f.name.trim(), kind: f.kind, base_url: f.base_url?.trim() || null, default_model: f.default_model?.trim() || null, enabled: f.enabled, max_connector_tools: f.max_connector_tools };
    if (f.api_key) body.api_key = f.api_key; // omitted = keep the stored key
    try {
      if (f.id) await this.api.updateProvider(f.id, body); else await this.api.createProvider(body);
      this.toasts.ok(f.id ? 'Provider updated' : 'Provider added');
      this.reset();
      this.providers.set(await this.api.providers());
    } catch (e) { this.toasts.err(errorText(e)); }
  }

  protected async remove(p: Provider): Promise<void> {
    if (!confirm(`Delete provider "${p.name}"?`)) return;
    try { await this.api.deleteProvider(p.id); this.providers.update((l) => l.filter((x) => x.id !== p.id)); } catch (e) { this.toasts.err(errorText(e)); }
  }

  protected async test(p: Provider): Promise<void> {
    this.testing.set(p.id);
    try { const r = await this.api.testProvider(p.id); this.results.update((m) => ({ ...m, [p.id]: r })); }
    catch (e) { this.results.update((m) => ({ ...m, [p.id]: { ok: false, message: errorText(e) } })); }
    finally { this.testing.set(null); }
  }

  protected shown = (r: ModelRefreshRow) => (this.expanded()[r.id] ? r.models : r.models.slice(0, 12));
  protected expand(id: number): void { this.expanded.update((m) => ({ ...m, [id]: true })); }

  protected async refreshAll(): Promise<void> {
    this.refreshing.set(true);
    try { this.refresh.set(await this.api.refreshAllModels()); } catch (e) { this.toasts.err(errorText(e)); } finally { this.refreshing.set(false); }
  }

  protected async setDefault(r: ModelRefreshRow, model: string): Promise<void> {
    const p = this.providers().find((x) => x.id === r.id);
    if (!p) return;
    try {
      await this.api.updateProvider(p.id, { name: p.name, kind: p.kind, base_url: p.base_url, default_model: model, enabled: p.enabled, max_connector_tools: p.max_connector_tools });
      this.providers.set(await this.api.providers());
      this.refresh.update((l) => l.map((x) => (x.id === r.id ? { ...x, default_model: model, default_listed: true } : x)));
      this.toasts.ok(`${p.name}: default is now ${model}`);
    } catch (e) { this.toasts.err(errorText(e)); }
  }

  /** Lists models for the form as typed (works before the provider is saved).  Does nothing until the form is ready (key entered). */
  protected async fetchModels(): Promise<void> {
    if (!this.canFetch() || this.fetching()) return;
    const f = this.form();
    this.fetching.set(true); this.fetchError.set('');
    try {
      const list = await this.api.probeModels({ kind: f.kind, base_url: f.base_url?.trim() || null, api_key: f.api_key || null, provider_id: f.id ?? null });
      this.models.set(list);
      const cur = this.form().default_model;
      if (!cur && list.length && !this.customModel()) this.patch({ default_model: list[0] }); // newest first
      if (!list.length) this.fetchError.set('The provider returned no models.');
    } catch (e) {
      this.models.set([]); this.fetchError.set(errorText(e));
    } finally { this.fetching.set(false); }
  }
}
