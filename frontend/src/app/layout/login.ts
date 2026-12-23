import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { Auth } from '../core/auth';

@Component({
  selector: 'app-login',
  imports: [FormsModule],
  template: `
    <form class="box card" (ngSubmit)="submit()">
      <div class="logo" aria-hidden="true">◍</div>
      <h1>Autobot</h1>
      <p class="hint">Enter the admin token to continue. It was printed when the backend first started and is stored in
        <code>backend/data/admin_token</code>.</p>
      @if (error()) { <div class="banner err" role="alert">{{ error() }}</div> }
      <div class="field">
        <label for="tok">Admin token</label>
        <input id="tok" class="input" type="password" name="token" autocomplete="current-password" autofocus
               [ngModel]="token()" (ngModelChange)="token.set($event)" />
      </div>
      <button class="btn primary" style="width: 100%" [disabled]="busy() || !token().trim()">
        {{ busy() ? 'Checking…' : 'Sign in' }}
      </button>
    </form>
  `,
  styles: `
    :host { display: grid; place-items: center; min-height: 100dvh; padding: 16px; }
    .box { width: min(400px, 100%); padding: 28px; box-shadow: var(--shadow); }
    .logo { font-size: 34px; color: var(--accent); }
    h1 { margin: 4px 0 8px; }
  `,
})
export class Login {
  private readonly auth = inject(Auth);
  private readonly router = inject(Router);
  protected readonly token = signal('');
  protected readonly busy = signal(false);
  protected readonly error = signal('');

  async submit(): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    try {
      await this.auth.login(this.token().trim());
      this.router.navigate(['/']);
    } catch (e) {
      this.error.set(e instanceof TypeError ? 'Cannot reach the backend. Is it running?' : (e as Error).message);
    } finally {
      this.busy.set(false);
    }
  }
}
