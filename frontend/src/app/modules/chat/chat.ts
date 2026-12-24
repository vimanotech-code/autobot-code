import { Component, DestroyRef, ElementRef, computed, effect, inject, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Auth } from '../../core/auth';
import { errorText } from '../../core/rest';
import { Toasts } from '../../core/ui';
import { MarkdownPipe } from '../../shared/markdown';
import { ApprovalsApi } from '../approvals/api';
import { ApprovalDetails } from '../approvals/details';
import { Approval, approveLabel, approvedToast, isToolCall } from '../approvals/models';
import { LlmApi } from '../llm/api';
import { Provider } from '../llm/models';
import { Voice } from '../voice/voice';
import { ChatApi } from './api';
import { streamChat } from './chat-stream';
import { Conversations } from './conversations';
import { BrowserView } from './browser-view';
import { BrowserStep, ChatEvent, StoredMessage } from './models';

type Part =
  | { type: 'text'; text: string }
  | { type: 'tool'; id: string; name: string; args: Record<string, unknown>; result?: string; live?: BrowserStep[] };
interface Turn { key: number; role: 'user' | 'assistant' | 'notice'; parts: Part[]; }

const PICK_KEY = 'autobot.pick';
const SUGGESTIONS = [
  'Summarize my unread email',
  'Draft a polite reply declining a meeting',
  'Explain the difference between OAuth and API keys',
  'Write a Python script to rename files by date',
];

@Component({
  selector: 'app-chat',
  imports: [FormsModule, RouterLink, MarkdownPipe, BrowserView, ApprovalDetails],
  templateUrl: './chat.html',
  styleUrl: './chat.scss',
})
export class Chat {
  private readonly api = inject(ChatApi);
  private readonly llm = inject(LlmApi);
  private readonly approvalsApi = inject(ApprovalsApi);
  private readonly auth = inject(Auth);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  private readonly convs = inject(Conversations);
  private readonly toasts = inject(Toasts);
  protected readonly voice = inject(Voice);

  private readonly scroller = viewChild<ElementRef<HTMLElement>>('scroller');
  private readonly box = viewChild<ElementRef<HTMLTextAreaElement>>('box');

  protected readonly suggestions = SUGGESTIONS;
  protected readonly convId = signal<number | null>(null);
  protected readonly turns = signal<Turn[]>([]);
  protected readonly streaming = signal(false);
  protected readonly loading = signal(false);
  protected readonly draft = signal('');
  protected readonly error = signal('');
  protected readonly approvals = signal<Approval[]>([]);
  /** This chat's web switch: browsing tools are offered to the model only when it is on. */
  protected readonly webEnabled = signal(false);

  protected readonly providers = signal<Provider[]>([]);
  protected readonly providersLoaded = signal(false);
  protected readonly providerId = signal<number | null>(null);
  protected readonly model = signal('');
  protected readonly modelOptions = signal<string[]>([]);
  protected readonly modelsError = signal('');
  protected readonly pickerOpen = signal(false);

  protected readonly provider = computed(() => this.providers().find((p) => p.id === this.providerId()) ?? null);
  protected readonly canSend = computed(() => !!this.draft().trim() && !this.streaming() && !!this.provider() && !!this.model());
  protected readonly pending = computed(() =>
    this.approvals().filter((a) => a.status === 'pending' && a.conversation_id === this.convId()));

  /** Hands-free loop: listen -> send -> speak the answer -> listen again. */
  protected readonly voiceMode = signal(false);
  protected readonly voiceStatus = computed(() => {
    if (!this.voiceMode()) return '';
    if (this.voice.listening()) return 'Listening…';
    if (this.voice.speaking()) return 'Speaking…';
    return this.streaming() ? 'Thinking…' : '';
  });
  private silentRounds = 0;
  private userStopped = false;

  private abort: AbortController | null = null;
  private stick = true;
  private nextKey = 0;
  /** Conversation the stream itself created: its URL change must not trigger a reload. */
  private ownId: number | null = null;

  constructor() {
    this.route.paramMap.subscribe((p) => {
      const id = p.get('id') ? Number(p.get('id')) : null;
      if (id !== null && id === this.ownId) return;
      this.openConversation(id);
    });
    this.loadProviders();
    inject(DestroyRef).onDestroy(() => this.endVoice());

    effect(() => {
      this.turns();
      const el = this.scroller()?.nativeElement;
      if (el && this.stick) queueMicrotask(() => (el.scrollTop = el.scrollHeight));
    });
  }

  // ---- loading ----
  private async loadProviders(): Promise<void> {
    try {
      const list = (await this.llm.providers()).filter((p) => p.enabled);
      this.providers.set(list);
      if (this.providerId() === null || !list.some((p) => p.id === this.providerId())) this.chooseDefaultModel(list);
    } catch (e) {
      this.error.set(errorText(e));
    } finally {
      this.providersLoaded.set(true);
    }
  }

  private chooseDefaultModel(list: Provider[]): void {
    let pick: { providerId: number; model: string } | null = null;
    try { pick = JSON.parse(localStorage.getItem(PICK_KEY) ?? 'null'); } catch { /* ignore */ }
    const saved = pick && list.find((p) => p.id === pick!.providerId);
    const p = saved ?? list[0];
    if (!p) return;
    this.providerId.set(p.id);
    this.model.set(saved ? pick!.model : (p.default_model ?? ''));
  }

  private async openConversation(id: number | null): Promise<void> {
    this.abort?.abort();
    this.ownId = null;
    this.error.set('');
    this.convId.set(id);
    this.turns.set([]);
    this.webEnabled.set(false);
    this.stick = true;
    if (id === null) {
      queueMicrotask(() => this.box()?.nativeElement.focus());
      return;
    }
    this.loading.set(true);
    try {
      const c = await this.api.conversation(id);
      this.turns.set(this.toTurns(c.messages));
      if (c.provider_id && c.model) { this.providerId.set(c.provider_id); this.model.set(c.model); }
      this.webEnabled.set(!!c.web_enabled);
      this.refreshApprovals();
    } catch (e) {
      this.error.set(errorText(e));
    } finally {
      this.loading.set(false);
    }
  }

  /** Fold stored rows into visual turns; consecutive assistant rows (tool loops) merge into one turn. */
  private toTurns(msgs: StoredMessage[]): Turn[] {
    const out: Turn[] = [];
    for (const m of msgs) {
      if (m.kind === 'event') {
        out.push({ key: this.nextKey++, role: 'notice', parts: [{ type: 'text', text: m.content.replace(/^\[Automated notice[^\]]*\]\s*/, '') }] });
      } else if (m.role === 'user') {
        out.push({ key: this.nextKey++, role: 'user', parts: [{ type: 'text', text: m.content }] });
      } else if (m.role === 'assistant') {
        let t = out[out.length - 1];
        if (!t || t.role !== 'assistant') { t = { key: this.nextKey++, role: 'assistant', parts: [] }; out.push(t); }
        if (m.content) t.parts.push({ type: 'text', text: m.content });
        for (const c of m.tool_calls ?? []) t.parts.push({ type: 'tool', id: c.id, name: c.name, args: c.arguments });
      } else {
        const t = out[out.length - 1];
        const part = t?.parts.find((p) => p.type === 'tool' && p.id === m.tool_call_id);
        if (part && part.type === 'tool') part.result = m.content;
      }
    }
    return out;
  }

  private async refreshApprovals(): Promise<void> {
    try { this.approvals.set(await this.approvalsApi.approvals('pending')); } catch { /* non-critical */ }
  }

  // ---- model picker ----
  protected togglePicker(): void {
    const open = !this.pickerOpen();
    this.pickerOpen.set(open);
    if (open) this.loadModels();
  }

  protected async onProviderChange(id: number): Promise<void> {
    const p = this.providers().find((x) => x.id === id);
    this.providerId.set(id);
    this.model.set(p?.default_model ?? '');
    this.persistPick();
    this.loadModels();
  }

  protected onModelChange(m: string): void {
    this.model.set(m.trim());
    this.persistPick();
  }

  private persistPick(): void {
    const id = this.providerId();
    if (id !== null) localStorage.setItem(PICK_KEY, JSON.stringify({ providerId: id, model: this.model() }));
  }

  protected async loadModels(): Promise<void> {
    const id = this.providerId();
    this.modelOptions.set([]);
    this.modelsError.set('');
    if (id === null) return;
    try {
      this.modelOptions.set(await this.llm.models(id));
    } catch (e) {
      this.modelsError.set(errorText(e));
    }
  }

  // ---- sending ----
  protected useSuggestion(text: string): void {
    this.draft.set(text);
    this.box()?.nativeElement.focus();
  }

  protected onKey(ev: KeyboardEvent): void {
    if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) {
      ev.preventDefault();
      this.send();
    }
  }

  protected grow(): void {
    const el = this.box()?.nativeElement;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 220) + 'px';
  }

  protected async send(): Promise<void> {
    if (!this.canSend()) return;
    const text = this.draft().trim();
    this.draft.set('');
    // ngModel only rewrites the DOM when the bound value changes between render passes; a fast
    // paste + Enter goes '' -> text -> '' inside one pass, so clear the element ourselves too.
    const el = this.box()?.nativeElement;
    if (el) el.value = '';
    queueMicrotask(() => this.grow());
    this.error.set('');
    this.stick = true;
    this.turns.update((t) => [...t, { key: this.nextKey++, role: 'user', parts: [{ type: 'text', text }] }]);
    await this.runStream(
      { conversation_id: this.convId(), content: text, provider_id: this.providerId(), model: this.model(), web_enabled: this.webEnabled() },
      '/api/chat');
  }

  /** After the last open approval of this chat is decided: show the outcomes and let the assistant respond. */
  private async continueAfterApprovals(): Promise<void> {
    const id = this.convId();
    if (id === null || this.streaming()) return;
    try {
      this.turns.set(this.toTurns((await this.api.conversation(id)).messages));
    } catch { /* the stream below still answers */ }
    if (this.pending().length || this.convId() !== id) return;
    this.stick = true;
    await this.runStream({}, `/api/conversations/${id}/continue`);
  }

  private async runStream(body: Parameters<typeof streamChat>[0], url: string): Promise<void> {
    this.turns.update((t) => [...t, { key: this.nextKey++, role: 'assistant', parts: [] }]);
    this.streaming.set(true);
    this.userStopped = false;
    this.abort = new AbortController();
    try {
      await streamChat(body, this.auth.token() ?? '', this.abort.signal, (ev) => this.onEvent(ev), url);
    } catch (e) {
      if ((e as Error).name !== 'AbortError') this.error.set((e as Error).message);
    } finally {
      this.streaming.set(false);
      this.abort = null;
      // an empty assistant turn (error before any output) is noise
      this.turns.update((t) => (t.at(-1)?.role === 'assistant' && !t.at(-1)!.parts.length ? t.slice(0, -1) : t));
      this.refreshApprovals();
      if (this.voiceMode()) this.speakReply();
    }
  }

  protected stop(): void {
    this.userStopped = true;
    this.abort?.abort();
  }

  // ---- web ----
  protected async toggleWeb(): Promise<void> {
    const on = !this.webEnabled();
    this.webEnabled.set(on);
    const id = this.convId();
    if (id === null) return; // a new chat sends the switch with its first message
    try {
      await this.api.setWeb(id, on);
      this.toasts.ok(on ? 'Web search is on for this chat' : 'Web search is off for this chat');
    } catch (e) {
      this.webEnabled.set(!on);
      this.error.set(errorText(e));
    }
  }

  // ---- voice ----
  protected toggleVoice(): void {
    if (this.voiceMode()) { this.endVoice(); return; }
    if (!this.voice.canListen) {
      this.error.set('Voice input is not supported in this browser. Use Chrome, Edge or Safari.');
      return;
    }
    this.error.set('');
    this.silentRounds = 0;
    this.voiceMode.set(true);
    this.listen();
  }

  private endVoice(): void {
    this.voiceMode.set(false);
    this.voice.stopListening();
    this.voice.cancelSpeech();
  }

  private listen(): void {
    if (!this.voiceMode() || this.streaming()) return;
    this.voice.listen({
      interim: (text) => this.draft.set(text),
      final: (text) => {
        this.silentRounds = 0;
        this.draft.set(text);
        this.send();
      },
      empty: () => {
        // Nothing heard: try again a couple of times, then leave voice mode so the mic is not open forever.
        if (++this.silentRounds >= 3) { this.endVoice(); this.draft.set(''); } else this.listen();
      },
      error: (_code, message) => { this.endVoice(); this.error.set(message); },
    });
  }

  /** Read the finished answer aloud, then go back to listening. */
  private speakReply(): void {
    if (this.userStopped || this.error()) { this.listen(); return; }
    const last = this.turns().at(-1);
    const text = last?.role === 'assistant'
      ? last.parts.filter((p) => p.type === 'text').map((p) => (p as { text: string }).text).join('\n')
      : '';
    this.voice.speak(text, () => this.listen());
  }

  private onEvent(ev: ChatEvent): void {
    switch (ev.type) {
      case 'conversation':
        this.convId.set(ev.id);
        this.ownId = ev.id;
        this.convs.touch(ev.id, ev.title);
        if (!this.route.snapshot.paramMap.get('id')) this.router.navigate(['/chat', ev.id], { replaceUrl: true });
        break;
      case 'delta':
        this.updateAssistant((parts) => {
          const last = parts.at(-1);
          if (last?.type === 'text') parts[parts.length - 1] = { type: 'text', text: last.text + ev.text };
          else parts.push({ type: 'text', text: ev.text });
        });
        break;
      case 'tool_call':
        this.updateAssistant((parts) => parts.push({ type: 'tool', id: ev.id, name: ev.name, args: ev.arguments }));
        break;
      case 'tool_result':
        this.updateAssistant((parts) => {
          const i = parts.findIndex((p) => p.type === 'tool' && p.id === ev.id);
          if (i >= 0) parts[i] = { ...(parts[i] as Extract<Part, { type: 'tool' }>), result: ev.content };
        });
        break;
      case 'browser': {
        const { type: _t, call_id, ...step } = ev;
        this.updateAssistant((parts) => {
          const i = parts.findIndex((p) => p.type === 'tool' && p.id === call_id);
          if (i < 0) return;
          const part = parts[i] as Extract<Part, { type: 'tool' }>;
          const live = [...(part.live ?? [])];
          const j = live.findIndex((x) => x.n === step.n);
          // a step that is updated (running -> done) keeps its earlier screenshot/url unless it brings new ones
          if (j >= 0) live[j] = { ...live[j], ...step }; else live.push(step);
          parts[i] = { ...part, live };
        });
        break;
      }
      case 'approval':
        this.refreshApprovals();
        break;
      case 'error':
        this.error.set(ev.message);
        break;
    }
  }

  private updateAssistant(fn: (parts: Part[]) => void): void {
    this.turns.update((turns) => {
      const last = turns.at(-1);
      if (!last || last.role !== 'assistant') return turns;
      const parts = [...last.parts];
      fn(parts);
      return [...turns.slice(0, -1), { ...last, parts }];
    });
  }

  // ---- misc UI ----
  protected onScroll(ev: Event): void {
    const el = ev.target as HTMLElement;
    this.stick = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  }

  protected async onThreadClick(ev: MouseEvent): Promise<void> {
    const btn = (ev.target as HTMLElement).closest<HTMLButtonElement>('[data-copy]');
    if (!btn) return;
    const code = btn.closest('.code')?.querySelector('code')?.textContent ?? '';
    await this.copy(code, btn);
  }

  protected async copyTurn(t: Turn, ev: Event): Promise<void> {
    const text = t.parts.filter((p): p is Extract<Part, { type: 'text' }> => p.type === 'text').map((p) => p.text).join('\n\n');
    await this.copy(text, ev.currentTarget as HTMLElement);
  }

  private async copy(text: string, el: HTMLElement): Promise<void> {
    try {
      await navigator.clipboard.writeText(text);
      const old = el.textContent;
      el.textContent = 'Copied';
      setTimeout(() => (el.textContent = old), 1200);
    } catch {
      this.toasts.err('Copy failed - your browser blocked clipboard access');
    }
  }

  protected noticeTitle(t: Turn): string {
    const p = t.parts[0];
    const first = (p?.type === 'text' ? p.text : '').split('\n')[0];
    return first.length > 120 ? first.slice(0, 120) + '…' : first;
  }

  protected argSummary(args: Record<string, unknown>): string {
    const s = Object.entries(args).map(([k, v]) => `${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`).join(', ');
    return s.length > 90 ? s.slice(0, 90) + '…' : s;
  }

  protected readonly approveLabel = approveLabel;
  protected readonly isToolCall = isToolCall;

  protected async decide(a: Approval, decision: 'approve' | 'reject'): Promise<void> {
    try {
      const r = await this.approvalsApi.decide(a.id, decision);
      this.approvals.update((l) => l.map((x) => (x.id === r.id ? r : x)));
      if (r.conversation_id === this.convId()) void this.continueAfterApprovals();
      r.status === 'approved' ? this.toasts.ok(approvedToast(r)) : r.status === 'rejected' ? this.toasts.ok('Request rejected') : this.toasts.err(r.result ?? 'Failed');
    } catch (e) {
      this.toasts.err(errorText(e));
      this.refreshApprovals();
    }
  }

  protected trackTurn = (_: number, t: Turn) => t.key;
}
