import { counted, fill, textIn, type UiLocale } from "../i18n";

/** Minutes and seconds, as shown in the pill: 7000 ms is "0:07". */
export function elapsed(ms: number): string {
  const seconds = Math.floor(Math.max(0, ms) / 1000);
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

/** Words from the recognizer on this computer, which writes Latin letters in capitals only, as a sentence. */
export function heardWords(words: string): string {
  if (/\p{Ll}/u.test(words)) return words;
  return words.toLowerCase()
    .replace(/^[^\p{L}\p{N}]*\p{L}/u, (start) => start.toUpperCase())
    .replace(/\p{L}+/gu, (word) => (word === "i" ? "I" : word));
}

const CHANGED = "Changed while it ran: "; // as adoptedRequest writes it

// ponytail: a request typed in capitals is shown as a sentence too; mark spoken requests in the state if that matters.
/** A request as it is shown, its parts apart. One word alone may be a name ("BBC") and stays. */
export function inSentenceCase(request: string): string {
  const part = (words: string): string => (/\p{Lu}\S*\s.*\p{Lu}/u.test(words) ? heardWords(words) : words);
  return request
    .split("\n")
    .map((line) => (line.startsWith(CHANGED) ? CHANGED + part(line.slice(CHANGED.length)) : part(line)))
    .join("\n");
}

/** The same, with the changes in it introduced in the interface's language. The request itself keeps the words the model gets. */
export const shownRequest = (request: string, locale: UiLocale): string =>
  inSentenceCase(request)
    .split("\n")
    .map((line) => (line.startsWith(CHANGED) ? fill(textIn(locale).bar.changedWhile, { request: line.slice(CHANGED.length) }) : line))
    .join("\n");

/** When a task ended, in full. English keeps the computer's own way to write a date. */
export const historyDate = (atMs: number, locale: UiLocale): string => new Date(atMs).toLocaleString(locale === "en" ? [] : locale);

/** What voice could not pass on, with the words it quotes as a sentence. */
export const alertText = (alert: string): string => alert.replace(/“[^”]*”/g, inSentenceCase);

/** How long a task took, as shown in History: 12000 ms is "12s", 65000 ms is "1m 5s". */
function duration(ms: number, locale: UiLocale): string {
  const text = textIn(locale).history.duration;
  const all = Math.floor(Math.max(0, ms) / 1000);
  const [hours, minutes, seconds] = [Math.floor(all / 3600), Math.floor((all % 3600) / 60), all % 60];
  return fill(hours > 0 ? text.hours : minutes > 0 ? text.minutes : text.seconds, { hours, minutes, seconds });
}

const DAY_MS = 86_400_000;
const dayStart = (ms: number): number => Date.parse(new Date(ms).toDateString());

/** Whether this computer writes the day before the month. */
function dayFirst(at: Date): boolean {
  const parts = new Intl.DateTimeFormat([], { month: "numeric", day: "numeric" }).formatToParts(at).map(({ type }) => type);
  return parts.indexOf("day") < parts.indexOf("month");
}

const has24Hours = (): boolean => new Intl.DateTimeFormat([], { hour: "numeric" }).resolvedOptions().hourCycle === "h23";

/** The locale for a date or time in English: this computer's own if that is English, else the one that writes it in the computer's way. */
function englishLocale(british: boolean): string | [] {
  if (new Intl.DateTimeFormat().resolvedOptions().locale.startsWith("en")) return [];
  return british ? "en-GB" : "en-US";
}

/** When a task ended, as short as it can be said: the time today, then the day, then the date. */
export function historyWhen(atMs: number, now: number, locale: UiLocale): string {
  const at = new Date(atMs);
  // Rounded: a day with a clock change is 23 or 25 hours long.
  const days = Math.round((dayStart(now) - dayStart(atMs)) / DAY_MS);
  if (days <= 0) return new Intl.DateTimeFormat(locale === "en" ? englishLocale(has24Hours()) : locale, { hour: "numeric", minute: "2-digit" }).format(at);
  if (days === 1) return textIn(locale).history.yesterday;
  if (days < 7) return at.toLocaleDateString(locale, { weekday: "long" });
  const year = at.getFullYear() === new Date(now).getFullYear() ? {} : { year: "numeric" as const };
  return new Intl.DateTimeFormat(locale === "en" ? englishLocale(dayFirst(at)) : locale, { month: "short", day: "numeric", ...year }).format(at);
}

/** The quiet detail under a History entry. Entries written before durations were kept have none to show. */
export function historyMeta(steps: number, durationMs: number | null | undefined, locale: UiLocale): string {
  const taken = counted(textIn(locale).history.steps, steps, locale);
  return durationMs === undefined || durationMs === null ? taken : `${taken} · ${duration(durationMs, locale)}`;
}

/** How a task ended, for one that left no words of its own. */
export function outcomeText(outcome: string, locale: UiLocale): string {
  const { outcomes } = textIn(locale).history;
  return Object.hasOwn(outcomes, outcome) ? outcomes[outcome as keyof typeof outcomes] : outcome;
}
