import { Routes } from '@angular/router';
import { authGuard } from './core/auth';
import { Shell } from './layout/shell';
import { routes as approvals } from './modules/approvals/routes';
import { routes as assistant } from './modules/assistant/routes';
import { routes as channels } from './modules/channels/routes';
import { routes as chat, settingsRoutes as chatSettings } from './modules/chat/routes';
import { routes as connectors } from './modules/connectors/routes';
import { routes as llm } from './modules/llm/routes';
import { routes as mail } from './modules/mail/routes';

/** Composition root: every feature module contributes its own routes; the app only decides where they mount. */
export const routes: Routes = [
  { path: 'login', loadComponent: () => import('./layout/login').then((m) => m.Login) },
  {
    path: '',
    component: Shell,
    canActivate: [authGuard],
    children: [
      { path: '', pathMatch: 'full', redirectTo: 'chat' },
      ...chat,
      {
        path: 'settings',
        loadComponent: () => import('./layout/settings').then((m) => m.Settings),
        children: [
          { path: '', pathMatch: 'full', redirectTo: 'providers' },
          ...llm, ...channels, ...mail, ...connectors, ...assistant, ...chatSettings, ...approvals,
        ],
      },
    ],
  },
  { path: '**', redirectTo: '' },
];
