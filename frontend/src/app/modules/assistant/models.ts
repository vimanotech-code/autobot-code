export interface AgentSettings {
  system_prompt: string; default_provider_id: number | null; default_model: string | null;
  temperature: number | null; max_tokens: number | null; mail_tools_enabled: boolean; web_tools_enabled: boolean; connector_tools_enabled: boolean;
  resume_channel_chats: boolean; max_connector_tools: number;
  max_connector_calls_per_turn: number;
  notify_new_mail: boolean; notify_channel: string; notify_chat_id: string;
}
