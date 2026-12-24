import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { errorText } from '../../core/rest';
import { Toasts } from '../../core/ui';
import { ConnectorsApi } from './api';
import { Connector, ConnectorInput, ConnectorTool, Policy, Transport } from './models';

interface Form {
  id?: number; name: string; transport: Transport; url: string; command: string; args: string;
  headers: string; env: string; enabled: boolean; default_policy: Policy;
}

const blank = (): Form => ({ name: '', transport: 'http', url: '', command: '', args: '', headers: '', env: '', enabled: true, default_policy: 'ask' });

/** Well-known MCP servers to start from. Paths and tokens still need to be filled in. */
const PRESETS: { label: string; form: Partial<Form>; note: string }[] = [
  { label: 'Files on this computer', note: 'Change the last line of Arguments to the folder the assistant may use.',
    form: { name: 'files', transport: 'stdio', command: 'npx', args: '-y\n@modelcontextprotocol/server-filesystem\n/home/you/Documents' } },
  { label: 'Memory (knowledge graph)', note: 'Needs Node.js.',
    form: { name: 'memory', transport: 'stdio', command: 'npx', args: '-y\n@modelcontextprotocol/server-memory' } },
  { label: 'Fetch web pages', note: 'Needs uv (uvx). Reads any URL, including private addresses: keep it on “ask”.',
    form: { name: 'fetch', transport: 'stdio', command: 'uvx', args: 'mcp-server-fetch' } },
  { label: 'GitHub (remote)', note: 'Replace <token> with a GitHub personal access token.',
    form: { name: 'github', transport: 'http', url: 'https://api.githubcopilot.com/mcp/', headers: 'Authorization: Bearer <token>' } },
];

const POLICY_LABELS: Record<Policy, string> = { auto: 'Run automatically', ask: 'Ask me first', off: 'Off (hidden)' };

@Component({
  selector: 'app-connectors',
  imports: [FormsModule],
  template: `
    <p class="hint intro">Connect MCP (Model Context Protocol) servers to give the assistant more tools: your files, GitHub,
      databases, calendars and <a href="https://github.com/modelcontextprotocol/servers" target="_blank" rel="noopener">many more</a>.
      Each tool either runs automatically, asks you first (the default: it becomes an approval request), or is hidden.</p>

    @for (c of items(); track c.id) {
      <div class="card">
        <div class="row">
          <h3>{{ c.name }}</h3>
          <span class="badge">{{ c.transport === 'http' ? 'Remote (HTTP)' : 'Local program' }}</span>
          @if (!c.enabled) { <span class="badge warn">disabled</span> }
          @else if (c.last_error) { <span class="badge err">not connected</span> }
          @else { <span class="badge ok">{{ c.tools.length }} tools</span> }
          <span class="spacer"></span>
          <button class="btn sm" (click)="refresh(c)" [disabled]="busy() === c.id || !c.enabled">{{ busy() === c.id ? 'Connecting…' : 'Reconnect' }}</button>
          <button class="btn sm" (click)="edit(c)">Edit</button>
          <button class="btn sm danger" (click)="remove(c)">Delete</button>
        </div>
        <p class="hint mono where">{{ c.transport === 'http' ? c.url : c.command + ' ' + c.args.join(' ') }}</p>
        @if (c.server_info.name) { <p class="hint">Server: {{ c.server_info.name }} {{ c.server_info.version || '' }}</p> }
        @if (c.enabled && c.last_error) { <div class="banner err" role="status">{{ c.last_error }}</div> }

        @if (c.tools.length) {
          <div class="row bulk">
            <span class="hint">New and unlisted tools:</span>
            <select class="input sm" [ngModel]="c.default_policy" (ngModelChange)="setDefault(c, $event)" aria-label="Default policy">
              @for (p of policies; track p) { <option [value]="p">{{ policyLabel[p] }}</option> }
            </select>
            <span class="spacer"></span>
            <button class="btn sm ghost" (click)="autoReadOnly(c)" title="Tools the server marks read-only run automatically, the rest ask first">Auto-run tools marked read-only</button>
            <button class="btn sm ghost" (click)="setAll(c, 'ask')">All ask first</button>
          </div>
          <div class="tools">
            @for (t of c.tools; track t.name) {
              <div class="tool">
                <div class="tname">
                  <code>{{ t.name }}</code>
                  @if (t.read_only) { <span class="badge ok" title="The server says this tool only reads">read-only</span> }
                  @if (t.blocked) { <span class="badge err" [title]="t.blocked">blocked</span> }
                  @if (t.needs_review) { <span class="badge warn" [title]="'The server changed this tool' + (t.auto_revoked ? '; it no longer runs automatically' : '') + '. Choose its policy again to confirm.'">changed: review</span> }
                  <div class="hint desc" [title]="t.description">{{ t.description || t.title || '—' }}</div>
                </div>
                <select class="input sm" [ngModel]="t.policy" (ngModelChange)="setPolicy(c, t, $event)" [attr.aria-label]="'Policy for ' + t.name">
                  @for (p of policies; track p) { <option [value]="p">{{ policyLabel[p] }}</option> }
                </select>
              </div>
            }
          </div>
        }
      </div>
    } @empty {
      @if (loaded()) { <div class="banner">No connectors yet. Add one below, or start from a preset.</div> }
    }

    <div class="card">
      <h3>{{ form().id ? 'Edit connector' : 'Add connector' }}</h3>
      @if (!form().id) {
        <div class="presets">
          <span class="hint">Start from:</span>
          @for (p of presets; track p.label) { <button class="chip" (click)="usePreset(p)">{{ p.label }}</button> }
        </div>
        @if (presetNote()) { <p class="hint">{{ presetNote() }}</p> }
      }
      <div class="grid2" style="margin-top: 14px">
        <div class="field"><label for="cn">Name</label>
          <input id="cn" class="input mono" [ngModel]="form().name" (ngModelChange)="patch({ name: $event })" placeholder="e.g. github" />
          <span class="hint">Lowercase, no spaces. Tools show up to the model as <code>{{ form().name || 'name' }}__tool</code>.</span></div>
        <div class="field"><label for="ct">Type</label>
          <select id="ct" class="input" [ngModel]="form().transport" (ngModelChange)="patch({ transport: $event })">
            <option value="http">Remote server (Streamable HTTP URL)</option>
            <option value="stdio">Local program (command on this computer)</option>
          </select></div>
      </div>

      @if (form().transport === 'http') {
        <div class="field"><label for="cu">Server URL</label>
          <input id="cu" class="input mono" [ngModel]="form().url" (ngModelChange)="patch({ url: $event })" placeholder="https://example.com/mcp" /></div>
        <div class="field"><label for="ch">Headers <span class="hint">(one per line, Name: value; stored encrypted)</span></label>
          <textarea id="ch" class="input mono" rows="3" [ngModel]="form().headers" (ngModelChange)="patch({ headers: $event })"
                    [placeholder]="savedHint('header_names', 'Authorization: Bearer <token>')"></textarea></div>
      } @else {
        <div class="grid2">
          <div class="field"><label for="cc">Command</label>
            <input id="cc" class="input mono" [ngModel]="form().command" (ngModelChange)="patch({ command: $event })" placeholder="npx, uvx, python, /path/to/server" /></div>
          <div class="field"><label for="ca">Arguments <span class="hint">(one per line)</span></label>
            <textarea id="ca" class="input mono" rows="3" [ngModel]="form().args" (ngModelChange)="patch({ args: $event })" placeholder="-y&#10;@modelcontextprotocol/server-memory"></textarea></div>
        </div>
        <div class="field"><label for="ce">Environment variables <span class="hint">(one per line, NAME=value; stored encrypted)</span></label>
          <textarea id="ce" class="input mono" rows="3" [ngModel]="form().env" (ngModelChange)="patch({ env: $event })"
                    [placeholder]="savedHint('env_names', 'API_KEY=…')"></textarea></div>
        <div class="banner" role="note">A local connector runs this command on this computer with Autobot's permissions. Only add programs you trust.</div>
      }

      <div class="row" style="margin-top: 12px">
        <label class="row" style="gap: 8px"><span class="switch"><input type="checkbox" [ngModel]="form().enabled" (ngModelChange)="patch({ enabled: $event })" /><span></span></span> Enabled</label>
        <label class="row" style="gap: 8px">Tools by default
          <select class="input sm" [ngModel]="form().default_policy" (ngModelChange)="patch({ default_policy: $event })">
            @for (p of policies; track p) { <option [value]="p">{{ policyLabel[p] }}</option> }
          </select></label>
        <span class="spacer"></span>
        @if (form().id) { <button class="btn" (click)="reset()">Cancel</button> }
        <button class="btn primary" (click)="save()" [disabled]="!canSave() || saving()">{{ saving() ? 'Connecting…' : form().id ? 'Save & reconnect' : 'Add & connect' }}</button>
      </div>
    </div>
  `,
  styles: `
    .intro { margin: 0 0 16px; font-size: 14px; } h3 { margin: 0; }
    .where { margin: 6px 0 0; overflow-wrap: anywhere; }
    .bulk { margin: 14px 0 6px; gap: 8px; flex-wrap: wrap; }
    .tools { display: grid; border: 1px solid var(--border); border-radius: 10px; overflow: hidden; }
    .tool { display: flex; align-items: center; gap: 12px; padding: 8px 12px; }
    .tool + .tool { border-top: 1px solid var(--border); }
    .tname { flex: 1; min-width: 0; }
    .desc { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-size: 12.5px; margin-top: 2px; }
    select.input.sm { width: auto; padding: 5px 8px; font-size: 13px; }
    .presets { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 10px; }
    .chip { border: 1px solid var(--border); background: transparent; color: inherit; border-radius: 999px; padding: 3px 10px; font-size: 12px; cursor: pointer; }
    .chip:hover { border-color: var(--accent); }
  `,
})
export class ConnectorsPage {
  private readonly api = inject(ConnectorsApi);
  private readonly toasts = inject(Toasts);

  protected readonly policies: Policy[] = ['auto', 'ask', 'off'];
  protected readonly policyLabel = POLICY_LABELS;
  protected readonly presets = PRESETS;
  protected readonly items = signal<Connector[]>([]);
  protected readonly loaded = signal(false);
  protected readonly form = signal<Form>(blank());
  protected readonly saving = signal(false);
  protected readonly busy = signal<number | null>(null);
  protected readonly presetNote = signal('');
  protected readonly editing = computed(() => this.items().find((c) => c.id === this.form().id));
  protected readonly canSave = computed(() => {
    const f = this.form();
    return !!f.name.trim() && (f.transport === 'http' ? !!f.url.trim() : !!f.command.trim());
  });

  constructor() { this.load(); }

  private async load(): Promise<void> {
    try { this.items.set(await this.api.list()); } catch (e) { this.toasts.err(errorText(e)); } finally { this.loaded.set(true); }
  }

  private replace(c: Connector): void {
    this.items.update((l) => (l.some((x) => x.id === c.id) ? l.map((x) => (x.id === c.id ? c : x)) : [...l, c]));
  }

  protected patch(p: Partial<Form>): void { this.form.update((f) => ({ ...f, ...p })); }

  protected reset(): void { this.form.set(blank()); this.presetNote.set(''); }

  protected usePreset(p: (typeof PRESETS)[number]): void {
    this.form.set({ ...blank(), ...p.form });
    this.presetNote.set(p.note);
  }

  protected savedHint(kind: 'header_names' | 'env_names', example: string): string {
    const saved = this.editing()?.[kind] ?? [];
    return saved.length ? `Saved: ${saved.join(', ')}. Leave blank to keep them, or type them all again to replace.` : example;
  }

  protected edit(c: Connector): void {
    this.presetNote.set('');
    this.form.set({ id: c.id, name: c.name, transport: c.transport, url: c.url ?? '', command: c.command ?? '',
      args: c.args.join('\n'), headers: '', env: '', enabled: c.enabled, default_policy: c.default_policy });
  }

  private pairs(text: string, sep: string): Record<string, string> | null {
    const lines = text.split('\n').map((l) => l.trim()).filter(Boolean);
    if (!lines.length) return null;
    const out: Record<string, string> = {};
    for (const l of lines) {
      const i = l.indexOf(sep);
      if (i <= 0) throw new Error(`"${l}" needs the form name${sep}value`);
      out[l.slice(0, i).trim()] = l.slice(i + 1).trim();
    }
    return out;
  }

  protected async save(): Promise<void> {
    const f = this.form();
    let body: ConnectorInput;
    try {
      const headers = f.transport === 'http' ? this.pairs(f.headers, ':') : null;
      const env = f.transport === 'stdio' ? this.pairs(f.env, '=') : null;
      body = {
        name: f.name.trim(), transport: f.transport, url: f.url.trim() || null, command: f.command.trim() || null,
        args: f.args.split('\n').map((a) => a.trim()).filter(Boolean), enabled: f.enabled, default_policy: f.default_policy,
        // On edit, empty means "keep what is saved"; on create there is nothing to keep.
        headers: headers ?? (f.id ? null : {}), env: env ?? (f.id ? null : {}),
      };
    } catch (e) { this.toasts.err((e as Error).message); return; }
    this.saving.set(true);
    try {
      const c = f.id ? await this.api.update(f.id, body) : await this.api.create(body);
      this.replace(c);
      this.reset();
      c.last_error ? this.toasts.err(`Saved, but could not connect: ${c.last_error}`) : this.toasts.ok(c.enabled ? `Connected: ${c.tools.length} tools` : 'Saved');
    } catch (e) { this.toasts.err(errorText(e)); } finally { this.saving.set(false); }
  }

  protected async refresh(c: Connector): Promise<void> {
    this.busy.set(c.id);
    try {
      const r = await this.api.refresh(c.id);
      this.replace(r);
      r.ok ? this.toasts.ok(`Connected: ${r.tools.length} tools`) : this.toasts.err(r.last_error ?? 'Could not connect');
    } catch (e) { this.toasts.err(errorText(e)); } finally { this.busy.set(null); }
  }

  protected async remove(c: Connector): Promise<void> {
    if (!confirm(`Delete connector "${c.name}"? Its tools disappear from every chat.`)) return;
    try {
      await this.api.remove(c.id);
      this.items.update((l) => l.filter((x) => x.id !== c.id));
      if (this.form().id === c.id) this.reset();
    } catch (e) { this.toasts.err(errorText(e)); }
  }

  protected async setPolicy(c: Connector, t: ConnectorTool, p: Policy): Promise<void> {
    await this.savePolicy(c, { tool_policy: { [t.name]: p } });
  }

  protected async setDefault(c: Connector, p: Policy): Promise<void> {
    await this.savePolicy(c, { default_policy: p });
  }

  /** The read-only mark comes from the server and cannot be verified, so the user confirms the exact list. */
  protected async autoReadOnly(c: Connector): Promise<void> {
    const names = c.tools.filter((t) => t.read_only && !t.blocked).map((t) => t.name);
    if (!names.length) { this.toasts.err('The server marks none of these tools as read-only.'); return; }
    if (!confirm(`The server says these tools only read data. Vrik cannot check that. Let them run without asking?\n\n${names.join('\n')}`)) return;
    await this.setAll(c, 'auto', true);
  }

  /** readOnlyOnly: read-only tools get `p`, every other tool asks first. */
  protected async setAll(c: Connector, p: Policy, readOnlyOnly = false): Promise<void> {
    const tool_policy = Object.fromEntries(c.tools.map((t) => [t.name, readOnlyOnly && !t.read_only ? 'ask' : p])) as Record<string, Policy>;
    await this.savePolicy(c, { tool_policy });
  }

  private async savePolicy(c: Connector, body: { default_policy?: Policy; tool_policy?: Record<string, Policy> }): Promise<void> {
    try { this.replace(await this.api.setPolicy(c.id, body)); } catch (e) { this.toasts.err(errorText(e)); this.load(); }
  }
}
