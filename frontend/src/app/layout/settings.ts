import { Component } from '@angular/core';
import { RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';

@Component({
  selector: 'app-settings',
  imports: [RouterOutlet, RouterLink, RouterLinkActive],
  template: `
    <div class="wrap">
      <h1>Settings</h1>
      <nav class="tabs" aria-label="Settings sections">
        @for (t of tabs; track t.path) {
          <a [routerLink]="t.path" routerLinkActive="on">{{ t.label }}</a>
        }
      </nav>
      <router-outlet />
    </div>
  `,
  styles: `
    :host { display: block; overflow-y: auto; flex: 1; }
    .wrap { max-width: 860px; margin: 0 auto; padding: 28px 20px 60px; }
    h1 { font-size: 24px; margin-bottom: 14px; }
    .tabs { display: flex; gap: 4px; border-bottom: 1px solid var(--border); margin-bottom: 22px; overflow-x: auto; }
    .tabs a { padding: 9px 14px; text-decoration: none; color: var(--muted); border-bottom: 2px solid transparent; white-space: nowrap; font-weight: 500; }
    .tabs a:hover { color: var(--text); }
    .tabs a.on { color: var(--text); border-bottom-color: var(--accent); }
  `,
})
export class Settings {
  protected readonly tabs = [
    { path: 'providers', label: 'LLM providers' },
    { path: 'channels', label: 'Channels' },
    { path: 'mail', label: 'Mail' },
    { path: 'connectors', label: 'Connectors' },
    { path: 'assistant', label: 'Assistant' },
    { path: 'web', label: 'Web search' },
    { path: 'approvals', label: 'Approvals' },
  ];
}
