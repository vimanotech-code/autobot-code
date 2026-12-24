import { Routes } from '@angular/router';

/** Child routes of /settings contributed by the connectors module. */
export const routes: Routes = [
  { path: 'connectors', loadComponent: () => import('./connectors').then((m) => m.ConnectorsPage) },
];
