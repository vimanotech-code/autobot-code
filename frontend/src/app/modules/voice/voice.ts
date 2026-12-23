import { Injectable, signal } from '@angular/core';

/** Minimal typing for the (still vendor-prefixed) Web Speech API. */
interface RecognitionResult { isFinal: boolean; 0: { transcript: string }; }
interface RecognitionEvent { resultIndex: number; results: ArrayLike<RecognitionResult>; }
interface Recognition {
  lang: string; continuous: boolean; interimResults: boolean;
  onresult: ((e: RecognitionEvent) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void; stop(): void; abort(): void;
}
type RecognitionCtor = new () => Recognition;

export interface ListenHandlers {
  /** Live partial transcript while the user is still talking. */
  interim: (text: string) => void;
  /** The finished utterance. */
  final: (text: string) => void;
  /** Recognition ended with nothing recognised (silence) or was stopped. */
  empty: () => void;
  error: (code: string, message: string) => void;
}

const ERRORS: Record<string, string> = {
  'not-allowed': 'Microphone access was blocked. Allow it in the browser address bar and try again.',
  'service-not-allowed': 'Microphone access was blocked. Allow it in the browser address bar and try again.',
  'audio-capture': 'No microphone was found.',
  'network': 'Speech recognition needs an internet connection (the browser sends audio to its speech service).',
  'language-not-supported': 'This language is not supported for speech recognition.',
};

/** Browser speech-to-text and text-to-speech. No server involved; Chrome/Edge/Safari support recognition. */
@Injectable({ providedIn: 'root' })
export class Voice {
  private readonly Ctor: RecognitionCtor | undefined =
    (window as unknown as { SpeechRecognition?: RecognitionCtor; webkitSpeechRecognition?: RecognitionCtor }).SpeechRecognition ??
    (window as unknown as { webkitSpeechRecognition?: RecognitionCtor }).webkitSpeechRecognition;

  readonly canListen = !!this.Ctor;
  readonly canSpeak = 'speechSynthesis' in window;
  readonly listening = signal(false);
  readonly speaking = signal(false);

  private rec: Recognition | null = null;
  private current: SpeechSynthesisUtterance | null = null;

  listen(h: ListenHandlers): void {
    if (!this.Ctor) { h.error('unsupported', 'Voice input is not supported in this browser. Try Chrome or Edge.'); return; }
    this.stopListening();
    const rec = new this.Ctor();
    rec.lang = navigator.language || 'en-US';
    rec.continuous = false;
    rec.interimResults = true;
    let finalText = '';
    let failed = false;

    rec.onresult = (e) => {
      let interim = '';
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const r = e.results[i];
        if (r.isFinal) finalText += r[0].transcript;
        else interim += r[0].transcript;
      }
      h.interim((finalText + interim).trim());
    };
    rec.onerror = (e) => {
      if (e.error === 'no-speech' || e.error === 'aborted') return; // reported through onend as "empty"
      failed = true;
      h.error(e.error, ERRORS[e.error] ?? `Speech recognition error: ${e.error}`);
    };
    rec.onend = () => {
      if (this.rec === rec) this.rec = null;
      this.listening.set(false);
      if (failed) return;
      const text = finalText.trim();
      if (text) h.final(text); else h.empty();
    };

    this.rec = rec;
    try {
      rec.start();
      this.listening.set(true);
    } catch {
      this.rec = null;
      h.error('start-failed', 'Could not start the microphone.');
    }
  }

  /** Stop listening and discard anything not yet finalised. */
  stopListening(): void {
    const rec = this.rec;
    if (!rec) return;
    this.rec = null;
    rec.onresult = rec.onerror = rec.onend = null;
    try { rec.abort(); } catch { /* already stopped */ }
    this.listening.set(false);
  }

  speak(markdown: string, done: () => void): void {
    const text = toSpeech(markdown);
    if (!this.canSpeak || !text) { done(); return; }
    this.cancelSpeech();
    const u = new SpeechSynthesisUtterance(text);
    u.lang = navigator.language || 'en-US';
    // Cancelling fires onend/onerror too; only the utterance that is still current may call back.
    const end = () => { if (this.current !== u) return; this.current = null; this.speaking.set(false); done(); };
    u.onend = end;
    u.onerror = end;
    this.current = u;
    this.speaking.set(true);
    speechSynthesis.speak(u);
  }

  /** Silence the speaker without firing the "finished" callback of the interrupted utterance. */
  cancelSpeech(): void {
    if (!this.canSpeak) return;
    this.current = null;
    speechSynthesis.cancel();
    this.speaking.set(false);
  }
}

/** Turn a markdown answer into something pleasant to hear: no code blocks, URLs or formatting symbols. */
export function toSpeech(md: string): string {
  return md
    .replace(/```[\s\S]*?```/g, ' (code omitted) ')
    .replace(/`([^`]*)`/g, '$1')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, '')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/https?:\/\/\S+/g, 'link')
    .replace(/^\s{0,3}#{1,6}\s+/gm, '')
    .replace(/^\s*[-*+]\s+/gm, '')
    .replace(/[*_~>|]/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}
