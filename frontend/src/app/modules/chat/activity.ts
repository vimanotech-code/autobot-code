import { Component, DestroyRef, computed, effect, inject, input, output, signal } from '@angular/core';
import { Explained } from './errors';

/** One thing the agent did (or is doing) during a reply, as shown in the activity panel. */
export interface ActivityStep {
  id: number;
  kind: 'start' | 'thinking' | 'writing' | 'tool' | 'approval' | 'done' | 'error' | 'stopped';
  label: string;
  /** Secondary line: model and round, tool arguments, current browser step, request number. */
  detail?: string;
  /** Short preview of a tool's result. */
  result?: string;
  status: 'running' | 'done' | 'error' | 'waiting' | 'stopped';
  started?: number;
  ended?: number;
  callId?: string;
  approvalId?: number;
  /** Set when the step failed: what went wrong in plain words, what to do, and the original message. */
  error?: Explained;
  /** Warnings and tips about this step, e.g. a message too large or a model that will be slow. */
  notes?: StepNote[];
  /** Expected seconds until the model starts answering (thinking steps), for a countdown. */
  eta?: number;
}

export interface StepNote { level: 'warn' | 'tip' | 'info'; text: string; }

/** "45 s", "3 min", "1 h 05 min": rounded for people, not for stopwatches. */
export function duration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  const m = Math.round(s / 60);
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, '0')} min`;
}

export function tokens(n: number): string {
  return n >= 1000 ? `${(n / 1000).toFixed(n >= 10000 ? 0 : 1)}k` : String(n);
}

const OVERDUE = 'Taking much longer than expected. The model may be busy with another request (Ollama works on one '
  + 'at a time, also for other apps on this computer) or still loading. You can wait, press Stop, or pick a faster model.';
const SLOW = 'Still reading your message. A large message on a slow model can take several minutes; if it never starts, '
  + 'the model may be busy with another app\'s request.';

const TOOL_LABELS: Record<string, string> = {
  mail_list: 'Checking your inbox',
  mail_read: 'Reading an email',
  mail_send: 'Preparing an email',
  web_search: 'Searching the web',
  web_open: 'Opening a web page',
  web_action: 'Using the browser',
};

/** Plain-language name of a tool call: built-ins by purpose, connector tools as "tool (connector)". */
export function toolLabel(name: string): string {
  if (TOOL_LABELS[name]) return TOOL_LABELS[name];
  const i = name.indexOf('__');
  return i > 0 ? `Using ${name.slice(i + 2)} (${name.slice(0, i)})` : `Using ${name}`;
}

export function elapsed(ms: number): string {
  const s = Math.max(0, ms) / 1000;
  if (s < 10) return `${s.toFixed(1)}s`;
  if (s < 60) return `${Math.round(s)}s`;
  const m = Math.floor(s / 60);
  return `${m}m ${String(Math.round(s % 60)).padStart(2, '0')}s`;
}

@Component({
  selector: 'app-activity',
  template: `
    <header class="a-head">
      <h2>Activity</h2>
      @if (running()) { <span class="total live" role="status">Working… {{ total() }}</span> }
      @else if (total()) { <span class="total">{{ finishedLabel() }} {{ total() }}</span> }
      <button class="btn ghost sm close" (click)="closed.emit()" aria-label="Hide activity panel" title="Hide">✕</button>
    </header>
    @if (!steps().length) {
      <p class="empty">Send a message and you will see each step here: when the model is thinking, which tools it uses
        and with what, what they returned, and anything waiting for your approval.</p>
    } @else {
      <ol class="steps" aria-label="Steps of the assistant's reply">
        @for (s of steps(); track s.id) {
          <li class="step" [class]="s.status" [attr.aria-current]="s.status === 'running' ? 'step' : null">
            <span class="icon" aria-hidden="true">
              @switch (s.status) {
                @case ('running') { <i class="spinner"></i> }
                @case ('done') { ✓ }
                @case ('error') { ! }
                @case ('waiting') { ⏸ }
                @case ('stopped') { ■ }
              }
            </span>
            <div class="body">
              <div class="row1">
                <span class="label">{{ s.label }}</span>
                @if (s.started) { <span class="time">{{ stepTime(s) }}</span> }
              </div>
              @if (s.detail) { <div class="detail" [title]="s.detail">{{ s.detail }}</div> }
              @for (n of s.notes ?? []; track $index) { <div class="note" [attr.data-level]="n.level">{{ n.text }}</div> }
              @if (s.status === 'running' && s.kind === 'thinking') {
                @if (waitNote(s); as w) { <div class="note" [attr.data-level]="w.level" role="status">{{ w.text }}</div> }
              }
              @if (s.error; as e) {
                <div class="why" role="alert">
                  @if (e.title !== s.label) { <strong>{{ e.title }}</strong> }
                  <span>{{ e.hint }}</span>
                  @if (e.technical) {
                    <details class="result"><summary>Technical details</summary><pre>{{ e.technical }}</pre></details>
                  }
                </div>
              }
              @if (s.result) {
                <details class="result"><summary>Result</summary><pre>{{ s.result }}</pre></details>
              }
            </div>
          </li>
        }
      </ol>
    }
  `,
  styles: `
    :host { display: flex; flex-direction: column; min-height: 0; height: 100%; }
    .a-head { display: flex; align-items: center; gap: 8px; padding: 12px 14px 10px; border-bottom: 1px solid var(--border); }
    h2 { font-size: 14px; font-weight: 600; margin: 0; }
    .total { color: var(--muted); font-size: 12.5px; font-variant-numeric: tabular-nums; }
    .total.live { color: var(--accent); }
    .close { margin-left: auto; }
    .empty { color: var(--muted); font-size: 13px; line-height: 1.5; padding: 14px; margin: 0; }
    .steps { list-style: none; margin: 0; padding: 10px 12px 18px; overflow-y: auto; flex: 1; }
    .step { display: grid; grid-template-columns: 22px 1fr; gap: 8px; position: relative; padding-bottom: 14px; }
    .step:not(:last-child)::before { content: ''; position: absolute; left: 10px; top: 22px; bottom: 2px; width: 2px; background: var(--border); }
    .icon { width: 22px; height: 22px; border-radius: 50%; display: grid; place-items: center; font-size: 12px; font-weight: 700;
            border: 1px solid var(--border); background: var(--surface); color: var(--muted); }
    .done .icon { color: var(--accent); border-color: var(--accent); }
    .error .icon { color: #fff; background: var(--danger); border-color: var(--danger); }
    .waiting .icon { color: var(--warn); border-color: var(--warn); }
    .running .icon { border-color: var(--accent); }
    .spinner { width: 12px; height: 12px; border-radius: 50%; border: 2px solid var(--accent); border-right-color: transparent; animation: spin .9s linear infinite; }
    @keyframes spin { to { transform: rotate(360deg); } }
    @media (prefers-reduced-motion: reduce) { .spinner { animation: none; } }
    .body { min-width: 0; }
    .row1 { display: flex; gap: 8px; align-items: baseline; }
    .label { font-size: 13.5px; font-weight: 500; overflow-wrap: anywhere; }
    .running .label { color: var(--accent); }
    .error .label { color: var(--danger); }
    .time { margin-left: auto; color: var(--muted); font-size: 12px; font-variant-numeric: tabular-nums; white-space: nowrap; }
    .detail { color: var(--muted); font-size: 12.5px; margin-top: 2px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .why { margin-top: 6px; padding: 8px 10px; border-radius: 8px; border: 1px solid var(--danger);
           background: color-mix(in srgb, var(--danger) 8%, transparent); font-size: 12.5px; line-height: 1.45;
           display: grid; gap: 3px; overflow-wrap: anywhere; }
    .why strong { color: var(--danger); font-weight: 600; }
    .note { margin-top: 5px; font-size: 12.5px; line-height: 1.45; color: var(--muted); overflow-wrap: anywhere; }
    .note[data-level='warn'] { color: var(--text); padding: 6px 9px; border-radius: 8px; border: 1px solid var(--warn);
                               background: color-mix(in srgb, var(--warn) 10%, transparent); }
    .note[data-level='tip']::before { content: 'Tip: '; font-weight: 600; }
    .result { margin-top: 4px; font-size: 12.5px; }
    .result summary { cursor: pointer; color: var(--muted); }
    .result pre { margin: 4px 0 0; padding: 8px; border: 1px solid var(--border); border-radius: 8px; background: var(--surface);
                  white-space: pre-wrap; overflow-wrap: anywhere; max-height: 180px; overflow: auto; font: 12px/1.45 var(--mono); }
  `,
})
export class Activity {
  readonly steps = input.required<ActivityStep[]>();
  readonly running = input(false);
  readonly closed = output<void>();

  /** Ticks once a second while the agent is working, so running steps show a live timer. */
  private readonly now = signal(Date.now());

  protected readonly total = computed(() => {
    const timed = this.steps().filter((s) => s.started);
    if (!timed.length) return '';
    const end = this.running() ? this.now() : Math.max(...timed.map((s) => s.ended ?? s.started!));
    return elapsed(end - timed[0].started!);
  });

  protected readonly finishedLabel = computed(() => {
    const last = this.steps().at(-1);
    if (last?.status === 'error') return 'Failed after';
    if (last?.status === 'stopped') return 'Stopped after';
    if (last?.status === 'waiting' || this.steps().some((s) => s.status === 'waiting')) return 'Paused after';
    return 'Finished in';
  });

  constructor() {
    let timer: ReturnType<typeof setInterval> | null = null;
    effect(() => {
      if (this.running() && !timer) {
        this.now.set(Date.now());
        timer = setInterval(() => this.now.set(Date.now()), 1000);
      } else if (!this.running() && timer) {
        clearInterval(timer);
        timer = null;
      }
    });
    inject(DestroyRef).onDestroy(() => { if (timer) clearInterval(timer); });
  }

  /** Live note while the model is reading: time left, or a hint once it runs well past the estimate. */
  protected waitNote(s: ActivityStep): StepNote | null {
    if (!s.started) return null;
    const waited = (this.now() - s.started) / 1000;
    if (s.eta) {
      const left = s.eta - waited;
      if (left > 5) return { level: 'info', text: `About ${duration(left)} left before it starts answering.` };
      if (waited > s.eta * 1.5 + 20) return { level: 'warn', text: OVERDUE };
      return { level: 'info', text: 'It should start answering any moment.' };
    }
    return waited > 120 ? { level: 'warn', text: SLOW } : null;
  }

  protected stepTime(s: ActivityStep): string {
    if (!s.started) return '';
    if (s.status === 'running') return elapsed(this.now() - s.started);
    return s.ended ? elapsed(s.ended - s.started) : '';
  }
}
