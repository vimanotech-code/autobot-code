import { Injectable, signal } from '@angular/core';

export type Theme = 'light' | 'dark' | 'system';

@Injectable({ providedIn: 'root' })
export class Theming {
  readonly theme = signal<Theme>((localStorage.getItem('autobot.theme') as Theme) || 'system');

  cycle(): void {
    const next: Theme = ({ system: 'light', light: 'dark', dark: 'system' } as const)[this.theme()];
    this.theme.set(next);
    if (next === 'system') {
      localStorage.removeItem('autobot.theme');
      delete document.documentElement.dataset['theme'];
    } else {
      localStorage.setItem('autobot.theme', next);
      document.documentElement.dataset['theme'] = next;
    }
  }
}

export interface Toast { id: number; text: string; kind: 'ok' | 'err'; }

@Injectable({ providedIn: 'root' })
export class Toasts {
  readonly items = signal<Toast[]>([]);
  private n = 0;

  show(text: string, kind: Toast['kind'] = 'ok'): void {
    const id = ++this.n;
    this.items.update((l) => [...l, { id, text, kind }]);
    setTimeout(() => this.items.update((l) => l.filter((t) => t.id !== id)), kind === 'err' ? 6000 : 3000);
  }
  ok = (t: string) => this.show(t, 'ok');
  err = (t: string) => this.show(t, 'err');
}
