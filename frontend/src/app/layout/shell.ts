import { Component, computed, inject, signal } from '@angular/core';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { filter } from 'rxjs';
import { Auth } from '../core/auth';
import { Theming, Toasts } from '../core/ui';
import { Conversations } from '../modules/chat/conversations';
import { ConversationSummary } from '../modules/chat/models';

interface Group { label: string; items: ConversationSummary[]; }

@Component({
  selector: 'app-shell',
  imports: [RouterOutlet, RouterLink, RouterLinkActive],
  templateUrl: './shell.html',
  styleUrl: './shell.scss',
})
export class Shell {
  protected readonly convs = inject(Conversations);
  protected readonly toasts = inject(Toasts);
  protected readonly theming = inject(Theming);
  private readonly auth = inject(Auth);
  private readonly router = inject(Router);

  protected readonly open = signal(false);
  protected readonly query = signal('');
  protected readonly editing = signal<number | null>(null);
  protected readonly activeId = signal<number | null>(null);

  protected readonly groups = computed<Group[]>(() => {
    const q = this.query().trim().toLowerCase();
    const list = this.convs.list().filter((c) => !q || c.title.toLowerCase().includes(q));
    const day = 86_400_000;
    const now = Date.now();
    const buckets: Group[] = [
      { label: 'Today', items: [] }, { label: 'Previous 7 days', items: [] }, { label: 'Older', items: [] },
    ];
    for (const c of list) {
      const age = now - new Date(c.updated_at).getTime();
      buckets[age < day ? 0 : age < 7 * day ? 1 : 2].items.push(c);
    }
    return buckets.filter((b) => b.items.length);
  });

  protected readonly themeIcon = computed(() => ({ system: '◐', light: '☀', dark: '☾' })[this.theming.theme()]);

  constructor() {
    this.convs.refresh();
    const sync = () => {
      this.open.set(false);
      const m = /^\/chat\/(\d+)/.exec(this.router.url);
      this.activeId.set(m ? Number(m[1]) : null);
    };
    sync();
    this.router.events.pipe(filter((e) => e instanceof NavigationEnd)).subscribe(sync);
  }

  protected channelBadge(c: ConversationSummary): string | null {
    return c.channel === 'web' ? null : c.channel === 'telegram' ? 'TG' : 'WA';
  }

  protected async remove(c: ConversationSummary, ev: Event): Promise<void> {
    ev.preventDefault(); ev.stopPropagation();
    if (!confirm(`Delete "${c.title}"?`)) return;
    try {
      await this.convs.remove(c.id);
      if (this.activeId() === c.id) this.router.navigate(['/chat']);
    } catch { this.toasts.err('Could not delete the conversation'); }
  }

  protected startRename(c: ConversationSummary, ev: Event): void {
    ev.preventDefault(); ev.stopPropagation();
    this.editing.set(c.id);
  }

  protected async finishRename(c: ConversationSummary, value: string): Promise<void> {
    this.editing.set(null);
    const title = value.trim();
    if (!title || title === c.title) return;
    try { await this.convs.rename(c.id, title); } catch { this.toasts.err('Could not rename'); }
  }

  protected logout(): void {
    this.auth.logout();
    this.router.navigate(['/login']);
  }
}
