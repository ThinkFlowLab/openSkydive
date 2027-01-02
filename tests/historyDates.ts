// What History writes in English on computers set to other systems. format.test.ts checks it in Node, qa/overlay-webkit in WebKit.
import { historyWhen } from "../src/core/format";

/** A computer's locale, then how a task of today at 15:05, one of this year and one of the year before are dated there. */
export const COMPUTERS: readonly (readonly [string, string, string, string])[] = [
  ["en-US", "3:05 PM", "Mar 7", "Dec 31, 2025"],
  ["en-GB", "15:05", "7 Mar", "31 Dec 2025"],
  ["en-AU", "3:05 pm", "7 Mar", "31 Dec 2025"],
  ["de-DE", "15:05", "7 Mar", "31 Dec 2025"],
  ["de", "15:05", "7 Mar", "31 Dec 2025"],
  ["pt-BR", "15:05", "7 Mar", "31 Dec 2025"],
  ["tr-TR", "15:05", "7 Mar", "31 Dec 2025"],
  ["ja-JP", "15:05", "Mar 7", "Dec 31, 2025"],
  ["hu-HU", "15:05", "Mar 7", "Dec 31, 2025"],
  ["ko-KR", "3:05 PM", "Mar 7", "Dec 31, 2025"],
  ["zh-TW", "3:05 PM", "Mar 7", "Dec 31, 2025"],
  ["hi-IN", "3:05 PM", "7 Mar", "31 Dec 2025"],
  ["ar-EG", "3:05 PM", "7 Mar", "31 Dec 2025"],
  ["th-TH", "15:05", "7 Mar", "31 Dec 2025"],
];

/** The three dates as an English interface writes them on a computer set to `system`. */
export function datesOn(system: string): string[] {
  const Real = Intl.DateTimeFormat;
  Intl.DateTimeFormat = new Proxy(Real, {
    construct: (format, [locales, options]: [string | string[] | undefined, Intl.DateTimeFormatOptions | undefined]) =>
      new format(locales === undefined || locales.length === 0 ? system : locales, options),
  });
  try {
    const now = new Date(2026, 9, 14, 15, 30).getTime();
    return [new Date(2026, 9, 14, 15, 5), new Date(2026, 2, 7, 12), new Date(2025, 11, 31, 12)].map((at) =>
      historyWhen(at.getTime(), now, "en").replace(/\s/g, " "));
  } finally {
    Intl.DateTimeFormat = Real;
  }
}
