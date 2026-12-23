export interface Approval {
  id: number; conversation_id: number | null; action: string; account: string | null;
  payload: { to: string; subject: string; body: string }; status: 'pending' | 'approved' | 'rejected' | 'failed';
  result: string | null; created_at: string;
}
