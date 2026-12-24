import { Component, computed, input } from '@angular/core';
import { Approval, isToolCall } from './models';

/** What an approval request will do: the email it sends, or the tool it runs and with which arguments. */
@Component({
  selector: 'app-approval-details',
  template: `
    @let a = approval();
    <dl>
      @if (tool()) {
        <dt>Connector</dt><dd>{{ a.payload.connector }}</dd>
        <dt>Tool</dt><dd><code>{{ a.payload.tool }}</code></dd>
        <dt>Arguments</dt><dd class="body mono">{{ args() }}</dd>
      } @else {
        <dt>To</dt><dd>{{ a.payload.to }}</dd>
        <dt>Subject</dt><dd>{{ a.payload.subject }}</dd>
        <dt>Message</dt><dd class="body">{{ a.payload.body }}</dd>
      }
    </dl>
  `,
  styles: `
    dl { display: grid; grid-template-columns: 90px 1fr; gap: 6px 12px; margin: 12px 0; }
    dt { color: var(--muted); font-size: 13px; } dd { margin: 0; overflow-wrap: anywhere; }
    .body { white-space: pre-wrap; max-height: 180px; overflow: auto; }
    .mono { font-family: var(--mono, ui-monospace, monospace); font-size: 12.5px; }
  `,
})
export class ApprovalDetails {
  readonly approval = input.required<Approval>();
  protected readonly tool = computed(() => isToolCall(this.approval()));
  protected readonly args = computed(() => JSON.stringify(this.approval().payload.arguments ?? {}, null, 2));
}
