export interface MailApp { client_id: string; has_secret: boolean; tenant: string; redirect_uri: string; }
export interface MailOverview {
  accounts: { id: number; kind: 'gmail' | 'outlook'; email: string }[];
  apps: Record<'gmail' | 'outlook', MailApp>;
}
