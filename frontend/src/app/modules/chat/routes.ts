import { Routes, UrlMatchResult, UrlSegment } from '@angular/router';

/** One route config for both /chat and /chat/:id so the component survives the first message
 *  (creating a conversation changes the URL while a response is still streaming). */
export function chatMatcher(segments: UrlSegment[]): UrlMatchResult | null {
  if (segments[0]?.path !== 'chat' || segments.length > 2) return null;
  return { consumed: segments, posParams: segments[1] ? { id: segments[1] } : {} };
}

export const routes: Routes = [
  { matcher: chatMatcher, loadComponent: () => import('./chat').then((m) => m.Chat) },
];
