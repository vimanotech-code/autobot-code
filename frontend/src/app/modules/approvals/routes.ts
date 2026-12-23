import { Routes } from '@angular/router';

/** Child routes of /settings contributed by the approvals module. */
export const routes: Routes = [
  { path: 'approvals', loadComponent: () => import('./approvals').then((m) => m.ApprovalsPage) },
];
