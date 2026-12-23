import { Injectable, inject } from '@angular/core';
import { Rest } from '../../core/rest';
import { AgentSettings } from './models';

@Injectable({ providedIn: 'root' })
export class AssistantApi {
  private readonly rest = inject(Rest);

  agentSettings = () => this.rest.get<AgentSettings>('/api/settings/agent');
  saveAgentSettings = (s: AgentSettings) => this.rest.put<AgentSettings>('/api/settings/agent', s);
}
