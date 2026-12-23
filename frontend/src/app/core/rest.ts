import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { firstValueFrom } from 'rxjs';

/** Turn an HttpErrorResponse into a readable message. */
export function errorText(e: unknown): string {
  const err = e as { error?: { detail?: unknown }; message?: string; status?: number };
  const d = err?.error?.detail;
  if (typeof d === 'string') return d;
  if (Array.isArray(d)) return d.map((x: { msg?: string }) => x.msg).filter(Boolean).join('; ');
  if (err?.status === 0) return 'Cannot reach the backend. Is it running?';
  return err?.message ?? 'Something went wrong';
}

/** Thin promise-based wrapper over HttpClient; every module's API service builds on it. */
@Injectable({ providedIn: 'root' })
export class Rest {
  private readonly http = inject(HttpClient);
  get = <T>(url: string) => firstValueFrom(this.http.get<T>(url));
  post = <T>(url: string, body: unknown = {}) => firstValueFrom(this.http.post<T>(url, body));
  put = <T>(url: string, body: unknown) => firstValueFrom(this.http.put<T>(url, body));
  patch = <T>(url: string, body: unknown) => firstValueFrom(this.http.patch<T>(url, body));
  del = (url: string) => firstValueFrom(this.http.delete<void>(url));
}
