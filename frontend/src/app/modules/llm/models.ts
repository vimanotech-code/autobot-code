export interface Provider {
  id: number; name: string; kind: string; base_url: string | null; default_model: string | null;
  enabled: boolean; has_api_key: boolean; api_key_hint: string | null;
  /** Most connector tools offered to this provider's models per message; null = the assistant setting. */
  max_connector_tools: number | null;
}
export interface ProviderKind { kind: string; label: string; base_url: string; needs_key: boolean; }
export interface ProviderInput {
  name: string; kind: string; base_url: string | null; api_key?: string | null;
  default_model: string | null; enabled: boolean; max_connector_tools: number | null;
}
export interface ModelRefreshRow {
  id: number; name: string; kind: string; default_model: string | null;
  ok: boolean; models: string[]; error: string | null; default_listed: boolean | null;
}
