import { Component, computed, input, signal } from '@angular/core';
import { BrowserStep } from './models';

/** Live view of the agent's browser: address bar, latest screenshot and the list of steps. */
@Component({
  selector: 'app-browser-view',
  template: `
    <figure class="win" [class.live]="running()" [attr.aria-busy]="running()" aria-label="Assistant's browser">
      <div class="bar">
        <span class="dots" aria-hidden="true"><i></i><i></i><i></i></span>
        <span class="addr" [title]="url()">{{ url() || 'about:blank' }}</span>
        <span class="pill" [class.on]="running()" [class.err]="!running() && failed()">
          {{ running() ? 'Live' : failed() ? 'Stopped' : 'Done' }}
        </span>
      </div>
      @if (shot(); as s) {
        <button type="button" class="shot" (click)="zoom.set(!zoom())" [class.zoom]="zoom()"
                [attr.aria-label]="zoom() ? 'Shrink screenshot' : 'Enlarge screenshot'">
          <img [src]="'data:image/jpeg;base64,' + s" alt="What the assistant's browser is showing" />
        </button>
      } @else if (running()) {
        <div class="shot empty">Starting the browser…</div>
      }
      <ol class="steps">
        @for (st of steps(); track st.n) {
          <li [class]="st.status">
            <span class="ico" aria-hidden="true">{{ icon(st.status) }}</span>
            <span class="txt">{{ st.step }}</span>
            @if (st.results?.length) {
              <ul class="results">
                @for (r of st.results; track r.url) { <li><a [href]="r.url" target="_blank" rel="noopener noreferrer">{{ r.title }}</a></li> }
              </ul>
            }
          </li>
        }
      </ol>
    </figure>
  `,
  styles: `
    .win { margin: 8px 0; border: 1px solid var(--border); border-radius: 12px; overflow: hidden; background: var(--surface); }
    .win.live { border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
    .bar { display: flex; align-items: center; gap: 10px; padding: 7px 10px; border-bottom: 1px solid var(--border); background: var(--hover); }
    .dots { display: flex; gap: 5px; } .dots i { width: 9px; height: 9px; border-radius: 50%; background: var(--border); }
    .addr { flex: 1; min-width: 0; font: 12px/1.6 var(--mono); padding: 1px 10px; border-radius: 99px; background: var(--surface);
            color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .pill { font-size: 11.5px; padding: 1px 9px; border-radius: 99px; background: var(--border); color: var(--text); }
    .pill.on { background: var(--accent); color: #fff; animation: blink 1.4s infinite; }
    .pill.err { background: var(--danger); color: #fff; }
    .shot { display: block; width: 100%; max-height: 300px; overflow: hidden; border: 0; padding: 0; background: #fff; cursor: zoom-in; }
    .shot.zoom { max-height: none; cursor: zoom-out; }
    .shot img { display: block; width: 100%; height: auto; }
    .shot.empty { display: grid; place-items: center; height: 120px; color: var(--muted); font-size: 13px; cursor: default; background: var(--surface); }
    .steps { list-style: none; margin: 0; padding: 8px 12px; display: grid; gap: 4px; font-size: 13px; }
    .steps > li { display: grid; grid-template-columns: 18px 1fr; gap: 6px; align-items: start; }
    .ico { text-align: center; } .running .ico { color: var(--accent); display: inline-block; animation: spin 1.2s linear infinite; }
    .done .ico { color: var(--ok); } .error .ico { color: var(--danger); } .blocked .ico { color: var(--warn); }
    .blocked .txt { color: var(--warn); font-weight: 500; }
    .results { grid-column: 2; margin: 2px 0 4px; padding-left: 16px; color: var(--muted); }
    .results a { color: inherit; }
    @keyframes spin { to { transform: rotate(360deg); } }
    @keyframes blink { 50% { opacity: .55; } }
    @media (prefers-reduced-motion: reduce) { .pill.on, .running .ico { animation: none; } }
  `,
})
export class BrowserView {
  readonly steps = input.required<BrowserStep[]>();
  readonly running = input(false);
  protected readonly zoom = signal(false);

  protected readonly shot = computed(() => [...this.steps()].reverse().find((s) => s.shot)?.shot ?? null);
  protected readonly url = computed(() => [...this.steps()].reverse().find((s) => s.url)?.url ?? '');
  protected readonly failed = computed(() => this.steps().some((s) => s.status === 'error'));

  protected icon(status: BrowserStep['status']): string {
    return { running: '◌', done: '✓', error: '✕', blocked: '⛨' }[status];
  }
}
