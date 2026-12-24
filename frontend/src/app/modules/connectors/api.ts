import { Injectable, inject } from '@angular/core';
import { Rest } from '../../core/rest';
import { Connector, ConnectorInput, Policy } from './models';

@Injectable({ providedIn: 'root' })
export class ConnectorsApi {
  private readonly rest = inject(Rest);

  list = () => this.rest.get<Connector[]>('/api/connectors');
  create = (c: ConnectorInput) => this.rest.post<Connector>('/api/connectors', c);
  update = (id: number, c: ConnectorInput) => this.rest.put<Connector>(`/api/connectors/${id}`, c);
  remove = (id: number) => this.rest.del(`/api/connectors/${id}`);
  refresh = (id: number) => this.rest.post<Connector & { ok: boolean }>(`/api/connectors/${id}/refresh`);
  setPolicy = (id: number, body: { default_policy?: Policy; tool_policy?: Record<string, Policy> }) =>
    this.rest.put<Connector>(`/api/connectors/${id}/policy`, body);
}
