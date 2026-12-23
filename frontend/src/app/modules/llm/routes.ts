import { Routes } from '@angular/router';

/** Child routes of /settings contributed by the llm module. */
export const routes: Routes = [
  { path: 'providers', loadComponent: () => import('./providers').then((m) => m.ProvidersPage) },
];
