import { Routes, UrlMatchResult, UrlSegment } from '@angular/router';
import { authGuard } from './core/auth';
import { Shell } from './layout/shell';

/** One route config for both /chat and /chat/:id so the component survives the first message
 *  (creating a conversation changes the URL while a response is still streaming). */
export function chatMatcher(segments: UrlSegment[]): UrlMatchResult | null {
  if (segments[0]?.path !== 'chat' || segments.length > 2) return null;
  return { consumed: segments, posParams: segments[1] ? { id: segments[1] } : {} };
}

export const routes: Routes = [
  { path: 'login', loadComponent: () => import('./pages/login').then((m) => m.Login) },
  {
    path: '',
    component: Shell,
    canActivate: [authGuard],
    children: [
      { path: '', pathMatch: 'full', redirectTo: 'chat' },
      { matcher: chatMatcher, loadComponent: () => import('./pages/chat/chat').then((m) => m.Chat) },
      {
        path: 'settings',
        loadComponent: () => import('./pages/settings/settings').then((m) => m.Settings),
        children: [
          { path: '', pathMatch: 'full', redirectTo: 'providers' },
          { path: 'providers', loadComponent: () => import('./pages/settings/providers').then((m) => m.ProvidersPage) },
          { path: 'channels', loadComponent: () => import('./pages/settings/channels').then((m) => m.ChannelsPage) },
          { path: 'mail', loadComponent: () => import('./pages/settings/mail').then((m) => m.MailPage) },
          { path: 'assistant', loadComponent: () => import('./pages/settings/assistant').then((m) => m.AssistantPage) },
          { path: 'approvals', loadComponent: () => import('./pages/settings/approvals').then((m) => m.ApprovalsPage) },
        ],
      },
    ],
  },
  { path: '**', redirectTo: '' },
];
