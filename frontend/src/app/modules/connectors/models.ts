export type Policy = 'auto' | 'ask' | 'off';
export type Transport = 'http' | 'stdio';

export interface ConnectorTool {
  name: string; model_name: string; title: string | null; description: string; read_only: boolean; policy: Policy;
  /** Why the tool is not offered to the model (unusable or non-unique name), or null. */
  blocked: string | null;
  /** The server changed the tool's description, schema or annotations since it was last reviewed. */
  needs_review: boolean; auto_revoked: boolean; changed_at: string | null;
}
export interface Connector {
  id: number; name: string; transport: Transport; url: string | null; command: string | null; args: string[];
  header_names: string[]; env_names: string[]; enabled: boolean; default_policy: Policy;
  server_info: { name?: string; version?: string; protocolVersion?: string };
  last_error: string | null; refreshed_at: string | null; tools: ConnectorTool[];
}
export interface ConnectorInput {
  name: string; transport: Transport; url: string | null; command: string | null; args: string[];
  headers: Record<string, string> | null; env: Record<string, string> | null; enabled: boolean; default_policy: Policy;
}
