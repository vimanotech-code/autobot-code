import { Routes } from '@angular/router';

/** Child routes of /settings contributed by the channels module. */
export const routes: Routes = [
  { path: 'channels', loadComponent: () => import('./channels').then((m) => m.ChannelsPage) },
];
