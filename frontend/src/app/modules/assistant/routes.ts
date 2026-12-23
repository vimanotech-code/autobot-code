import { Routes } from '@angular/router';

/** Child routes of /settings contributed by the assistant module. */
export const routes: Routes = [
  { path: 'assistant', loadComponent: () => import('./assistant').then((m) => m.AssistantPage) },
];
