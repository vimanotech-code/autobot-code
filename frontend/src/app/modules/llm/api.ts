import { Injectable, inject } from '@angular/core';
import { Rest } from '../../core/rest';
import { TestResult } from '../../core/models';
import { ModelRefreshRow, Provider, ProviderInput, ProviderKind } from './models';

@Injectable({ providedIn: 'root' })
export class LlmApi {
  private readonly rest = inject(Rest);

  providerKinds = () => this.rest.get<ProviderKind[]>('/api/provider-kinds');
  providers = () => this.rest.get<Provider[]>('/api/providers');
  createProvider = (p: ProviderInput) => this.rest.post<Provider>('/api/providers', p);
  updateProvider = (id: number, p: ProviderInput) => this.rest.put<Provider>(`/api/providers/${id}`, p);
  deleteProvider = (id: number) => this.rest.del(`/api/providers/${id}`);
  testProvider = (id: number) => this.rest.post<TestResult>(`/api/providers/${id}/test`);
  refreshAllModels = () => this.rest.post<{ providers: ModelRefreshRow[] }>('/api/providers/refresh-models', {}).then((r) => r.providers);
  probeModels = (b: { kind: string; base_url: string | null; api_key?: string | null; provider_id?: number | null }) =>
    this.rest.post<{ models: string[] }>('/api/providers/probe-models', b).then((r) => r.models);
  models = (id: number) => this.rest.get<{ models: string[] }>(`/api/providers/${id}/models`).then((r) => r.models);
}
