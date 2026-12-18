import { HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { catchError, throwError } from 'rxjs';

const KEY = 'autobot.token';

@Injectable({ providedIn: 'root' })
export class Auth {
  private readonly _token = signal<string | null>(localStorage.getItem(KEY));
  readonly token = this._token.asReadonly();
  readonly loggedIn = computed(() => !!this._token());

  /** Verify a token against the backend before storing it. */
  async login(token: string): Promise<void> {
    const res = await fetch('/api/auth/check', { headers: { Authorization: `Bearer ${token}` } });
    if (!res.ok) throw new Error(res.status === 401 ? 'That admin token is not valid.' : `Server error (${res.status})`);
    localStorage.setItem(KEY, token);
    this._token.set(token);
  }

  logout(): void {
    localStorage.removeItem(KEY);
    this._token.set(null);
  }
}

export const authGuard: CanActivateFn = () => {
  const router = inject(Router);
  return inject(Auth).loggedIn() ? true : router.createUrlTree(['/login']);
};

export const authInterceptor: HttpInterceptorFn = (req, next) => {
  const auth = inject(Auth);
  const router = inject(Router);
  const token = auth.token();
  const authed = token && req.url.startsWith('/api') ? req.clone({ setHeaders: { Authorization: `Bearer ${token}` } }) : req;
  return next(authed).pipe(
    catchError((err: HttpErrorResponse) => {
      if (err.status === 401 && token) {
        auth.logout();
        router.navigate(['/login']);
      }
      return throwError(() => err);
    }),
  );
};
