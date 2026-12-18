import { Pipe, PipeTransform, inject } from '@angular/core';
import { DomSanitizer, SafeHtml } from '@angular/platform-browser';
import DOMPurify from 'dompurify';
import { Marked } from 'marked';

const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

const marked = new Marked({
  gfm: true,
  breaks: true,
  renderer: {
    // Wrap code blocks so the chat page can offer a copy button via event delegation.
    code({ text, lang }) {
      const label = esc((lang ?? '').split(/\s/)[0] || 'code');
      return `<div class="code"><div class="code-head"><span>${label}</span><button type="button" data-copy>Copy</button></div><pre><code>${esc(text)}</code></pre></div>`;
    },
    // Model output is untrusted: never let raw HTML through the markdown layer.
    html({ text }) { return esc(text); },
  },
});

DOMPurify.addHook('afterSanitizeAttributes', (node) => {
  if (node.tagName === 'A') {
    node.setAttribute('target', '_blank');
    node.setAttribute('rel', 'noopener noreferrer nofollow');
  }
});

/** Markdown -> sanitized HTML. DOMPurify is the security boundary; the result is then trusted. */
@Pipe({ name: 'markdown' })
export class MarkdownPipe implements PipeTransform {
  private readonly sanitizer = inject(DomSanitizer);

  transform(value: string | null | undefined): SafeHtml {
    const html = marked.parse(value ?? '', { async: false }) as string;
    const clean = DOMPurify.sanitize(html, { ADD_ATTR: ['data-copy'], FORBID_TAGS: ['style', 'form', 'input', 'iframe'] });
    return this.sanitizer.bypassSecurityTrustHtml(clean);
  }
}
