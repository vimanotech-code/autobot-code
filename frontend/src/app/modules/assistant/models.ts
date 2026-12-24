export interface AgentSettings {
  system_prompt: string; default_provider_id: number | null; default_model: string | null;
  temperature: number | null; max_tokens: number | null; mail_tools_enabled: boolean; web_tools_enabled: boolean; connector_tools_enabled: boolean;
  notify_new_mail: boolean; notify_channel: string; notify_chat_id: string;
}
