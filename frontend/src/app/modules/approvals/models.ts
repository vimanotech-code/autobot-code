/** Payload of a request: an email (action `mail_send`) or a connector tool call (action `connector_tool`). */
export interface ApprovalPayload {
  to?: string; subject?: string; body?: string;
  connector_id?: number; connector?: string; tool?: string; arguments?: Record<string, unknown>;
}
export interface Approval {
  id: number; conversation_id: number | null; action: string; account: string | null;
  payload: ApprovalPayload; status: 'pending' | 'approved' | 'rejected' | 'failed';
  result: string | null; created_at: string;
}

export const isToolCall = (a: Pick<Approval, 'action'>) => a.action === 'connector_tool';
export const approvalTitle = (a: Approval) => (isToolCall(a) ? `Run ${a.payload.connector} → ${a.payload.tool}` : 'Send email');
export const approveLabel = (a: Approval) => (isToolCall(a) ? 'Approve & run' : 'Send email');
export const approvedToast = (a: Approval) => (isToolCall(a) ? 'Tool ran' : 'Email sent');
