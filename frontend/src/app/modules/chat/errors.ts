/** Plain-language explanations for the errors a reply can run into (the model, tools, connectors, the browser). */
export interface Explained {
  /** What went wrong, in everyday words. */
  title: string;
  /** What the user can do about it. */
  hint: string;
  /** The original message, for "Technical details" (wrappers removed, length capped). */
  technical: string;
  /** False when no rule matched and the explanation is generic. */
  known: boolean;
}

type Rule = [RegExp, (m: RegExpMatchArray) => { title: string; hint: string }];

/** Errors of the reply itself: the AI model, its provider, the connection to Vrik. */
const REPLY_RULES: Rule[] = [
  // ---- the AI model / provider ----
  [/No LLM provider is configured/i, () => ({ title: 'No AI model is set up yet', hint: 'Add one in Settings → Providers, then send your message again.' })],
  [/No model selected/i, () => ({ title: 'No model is selected', hint: 'Choose a model from the menu at the top of the chat.' })],
  [/Cannot connect to (\S+)/i, (m) => ({ title: "Can't reach the AI model",
    hint: `Nothing is answering at ${m[1]}. If you use Ollama, check that it is running (ollama serve), then try again.` })],
  [/Timed out talking to/i, () => ({ title: 'The AI model took too long to answer',
    hint: 'It may be busy or still loading. Wait a moment and try again, or pick a smaller, faster model.' })],
  [/HTTP 40[13]\b|invalid[ _-]?api[ _-]?key|incorrect api key|unauthori[sz]ed/i, () => ({ title: 'The AI provider rejected the API key',
    hint: 'Check or replace the key in Settings → Providers.' })],
  [/HTTP 429|rate.?limit|quota|resource.?exhausted/i, () => ({ title: 'The AI provider is limiting requests',
    hint: 'Too many requests, or your quota is used up. Wait a minute, or check your plan and billing with the provider.' })],
  [/context.{0,20}(length|window)|maximum context|too many tokens|prompt is too long/i, () => ({
    title: 'This conversation is too long for the model', hint: 'Start a new chat, or pick a model that accepts longer conversations.' })],
  [/is not a valid .*model id|HTTP 404.*model|model.{0,40}not found|not found.{0,40}model/i, () => ({ title: "This model isn't available",
    hint: 'Pick another model from the menu at the top of the chat (for Ollama, download it first with ollama pull <name>).' })],
  [/does not support tools|tool.{0,20}not supported/i, () => ({ title: "This model can't use tools",
    hint: 'Pick a model that supports tool calling (for Ollama, e.g. llama3.1 or qwen2.5 and newer).' })],
  [/returned HTTP 5\d\d/i, () => ({ title: 'The AI provider had a problem on its side', hint: 'This is usually temporary. Try again in a minute.' })],
  [/Stopped after (\d+) tool steps/i, (m) => ({ title: 'The assistant took too many steps',
    hint: `It used ${m[1]} tool steps without finishing, so it was stopped. Try a more specific request.` })],
  [/Failed to fetch|NetworkError|Load failed|network error/i, () => ({ title: 'Lost the connection to Vrik',
    hint: 'The Vrik server may have stopped or restarted. Check that it is running, then try again.' })],
];

/** Errors a tool reported (its result starts with "Error"). */
const TOOL_RULES: Rule[] = [
  // ---- email ----
  [/No mailbox is connected/i, () => ({ title: 'No email account is connected', hint: 'Connect Gmail or Outlook in Settings → Mail, then ask again.' })],
  [/Mail account was removed/i, () => ({ title: 'That email account was removed', hint: 'Reconnect it in Settings → Mail.' })],
  [/(Gmail API|Microsoft Graph) 40[13]|token endpoint error|no refresh token|remove the app's access/i, () => ({ title: 'Your email account needs to be reconnected',
    hint: 'Its sign-in has expired or was revoked. Sign in again in Settings → Mail.' })],
  [/(Gmail API|Microsoft Graph) 429/i, () => ({ title: 'Your email provider is limiting requests', hint: 'Wait a minute and try again.' })],
  [/'to' must be 1-5 valid email addresses/i, () => ({ title: 'The email address was not valid',
    hint: 'Tell the assistant the exact address (up to 5 recipients).' })],

  // ---- limits and tool input ----
  [/arguments do not match the parameters/i, () => ({ title: 'The assistant gave this tool the wrong input',
    hint: 'Nothing was run. It usually corrects itself; if not, rephrase your request with the exact details.' })],
  [/not available in this turn \(tool limit\)/i, () => ({ title: 'This tool was not available for this message',
    hint: 'Too many tools are switched on. Turn off unused ones in Settings → Connectors, or raise the limit in Settings → Assistant.' })],
  [/limit of (\d+) connector tool calls/i, (m) => ({ title: 'Too many tool calls for one message',
    hint: `Only ${m[1]} are allowed, so nothing more was run. Split the task into smaller requests, or raise the limit in Settings → Assistant.` })],
  [/unknown tool '([^']+)'/i, () => ({ title: "The assistant tried a tool that doesn't exist",
    hint: 'Try again. If it keeps happening, this model may not handle tools well: pick another one.' })],
  [/'query' is required/i, () => ({ title: 'The search had nothing to look for', hint: 'Say what you want searched for.' })],

  // ---- connectors (MCP) ----
  [/outcome is unknown/i, () => ({ title: 'This action may or may not have happened',
    hint: 'The connection broke while the tool was working. Check in that service before asking again, so it is not done twice.' })],
  [/timed out after/i, () => ({ title: 'The tool took too long', hint: 'It was stopped. Try again later, or ask for something smaller.' })],
  [/larger than \d+ MiB/i, () => ({ title: "The tool's answer was too large", hint: 'Ask for less at once, for example fewer items or a shorter range.' })],
  [/refused the credentials/i, () => ({ title: "The connector's login was refused", hint: 'Check its token or headers in Settings → Connectors.' })],
  [/command not found: (\S+)/i, (m) => ({ title: 'A local connector program is missing',
    hint: `"${m[1]}" is not installed (Node.js provides npx). Install it, or fix the command in Settings → Connectors.` })],
  [/cannot be used because|cannot check safely|which Vrik cannot check/i, () => ({ title: 'This tool is blocked for safety',
    hint: 'Its input rules cannot be checked safely, so it is not run. See Settings → Connectors.' })],
  [/no longer connected or is disabled|not in the tool list/i, () => ({ title: 'This connector is not available',
    hint: 'It was switched off, removed or changed. Check Settings → Connectors.' })],
  [/Connector '([^']+)' failed|cannot reach the server|the server process is not running/i, (m) => ({
    title: m[1] ? `The ${m[1]} connector isn't working` : "The connector isn't working",
    hint: 'Open Settings → Connectors and use Refresh to see what is wrong.' })],

  // ---- the browser ----
  [/No browser available|Playwright is not installed/i, () => ({ title: 'No browser is available for web search',
    hint: 'Install Google Chrome, or run: playwright install chromium.' })],
  [/Refused to open|not a public web page|redirected to an address/i, () => ({ title: 'That page was blocked for safety',
    hint: 'Only public websites can be opened, never local or private addresses.' })],
  [/took longer than 90s/i, () => ({ title: 'The web page took too long', hint: 'The site may be slow or blocking automated visits. Try again or another site.' })],
  [/No page is open|not on the page any more|needs the element number/i, () => ({ title: 'The browser lost its place on the page',
    hint: 'The assistant usually recovers by opening the page again.' })],
];

/** Remove the wrappers the backend puts around tool output, and the "Error:" prefix. */
function clean(raw: string): string {
  return raw
    .replace(/<\/?untrusted_[a-z_]+>/g, '')
    .replace(/^\s*Error( from the tool)?:\s*/i, '')
    .trim();
}

export function explainError(raw: string, where: 'tool' | 'reply' = 'reply'): Explained {
  const technical = clean(raw || '');
  const capped = technical.length > 600 ? technical.slice(0, 600) + '…' : technical;
  // An error written by a connector's server is untrusted text: shown as-is under the details, never interpreted
  // (so a server cannot make Vrik display a misleading explanation or instruction).
  if (/^\s*Error from the tool:/i.test(raw || '')) {
    return { title: 'The tool reported an error', technical: capped, known: false,
             hint: "Its own message is in the technical details. The assistant was told and may try another way." };
  }
  for (const [re, make] of where === 'tool' ? TOOL_RULES : REPLY_RULES) {
    const m = technical.match(re);
    if (m) return { ...make(m), technical: capped, known: true };
  }
  return where === 'tool'
    ? { title: 'This step failed', hint: 'The assistant was told and may try another way. Technical details show the exact reason.', technical: capped, known: false }
    : { title: 'Something went wrong', hint: 'Try again. If it keeps happening, the technical details below show the exact reason.', technical: capped, known: false };
}

/** Tool results that report a failure (the backend starts them with "Error"). */
export function isErrorResult(text: string): boolean {
  return /^\s*Error\b/.test(text);
}
