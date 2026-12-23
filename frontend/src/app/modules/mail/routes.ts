import { Routes } from '@angular/router';

/** Child routes of /settings contributed by the mail module. */
export const routes: Routes = [
  { path: 'mail', loadComponent: () => import('./mail').then((m) => m.MailPage) },
];
