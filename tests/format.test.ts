import { describe, expect, it, vi } from "vitest";
import { alertText, elapsed, historyDate, historyMeta, historyWhen, inSentenceCase } from "../src/core/format";

new Date(0).toLocaleString(); // The first call loads the locale's data: on a slow Windows runner that is longer than a test may take.

describe("elapsed", () => {
  it.each([
    [0, "0:00"],
    [7_000, "0:07"],
    [7_999, "0:07"],
    [65_000, "1:05"],
    [3_600_000, "60:00"],
  ])("formats %i ms as %s", (ms, text) => {
    expect(elapsed(ms)).toBe(text);
  });

  it("treats a negative duration as zero", () => {
    expect(elapsed(-5)).toBe("0:00");
  });
});

describe("alertText", () => {
  it.each([
    ["Not sent: “OPEN MY NOTES”", "Not sent: “Open my notes”"],
    ["Not sent: “BBC”", "Not sent: “BBC”"],
    ["没听清: “打开 BBC”", "没听清: “打开 BBC”"],
  ])("writes the quoted capitals of the recognizer as a sentence, and keeps a name: %s", (alert, shown) => {
    expect(alertText(alert)).toBe(shown);
  });
});

describe("inSentenceCase", () => {
  it.each([
    ["PLEASE OPEN THE CALCULATOR", "Please open the calculator"],
    ["OPEN CHROME AND I'LL READ WHAT I WROTE", "Open chrome and I'll read what I wrote"],
    ["昨天是 MONDAY TODAY IS 礼拜二", "昨天是 monday today is 礼拜二"],
    ["ĐI CHỢ", "Đi chợ"],
    ["2 APPLES PLEASE", "2 apples please"],
    ["ÖFFNE DEN RECHNER", "Öffne den rechner"],
    ["GO TO MY\n\nChanged while it ran: OPEN THE BBC PAGE\n\nChanged while it ran: Then open BBC.",
      "Go to my\n\nChanged while it ran: Open the bbc page\n\nChanged while it ran: Then open BBC."],
  ])("writes the recognizer's capitals as a sentence: %s", (heard, shown) => {
    expect(inSentenceCase(heard)).toBe(shown);
  });

  it.each(["Then open BBC NEWS.", "BBC", "继续", "2 + 3", ""])("leaves other words as they are: %j", (words) => {
    expect(inSentenceCase(words)).toBe(words);
  });
});

describe("historyMeta", () => {
  it.each([
    [4, 12_000, "4 steps · 12s"],
    [1, 3_000, "1 step · 3s"],
    [0, 0, "0 steps · 0s"],
    [7, 65_000, "7 steps · 1m 5s"],
    [2, 3_660_000, "2 steps · 1h 1m"],
    [4, undefined, "4 steps"],
    [1, null, "1 step"],
  ])("shows %i steps and %s ms as %s", (steps, durationMs, text) => {
    expect(historyMeta(steps, durationMs, "en")).toBe(text);
  });
});

describe("historyWhen", () => {
  const now = new Date(2026, 9, 14, 0, 30).getTime();
  const at = (month: number, day: number, year = 2026): string => historyWhen(new Date(year, month, day, 23, 5).getTime(), now, "en");

  it("shows the time today, then the day, then the date", () => {
    expect(historyWhen(new Date(2026, 9, 14, 0, 5).getTime(), now, "en")).toMatch(/05/);
    expect(at(9, 13)).toBe("Yesterday");
    expect(at(9, 12)).toBe("Monday");
    expect(at(9, 8)).toBe("Thursday");
  });

  it.each([
    ["en-US", "Oct 7", "Dec 31, 2025"],
    ["en-GB", "7 Oct", "31 Dec 2025"],
    ["de-DE", "7 Oct", "31 Dec 2025"],
    ["de", "7 Oct", "31 Dec 2025"],
    ["ja-JP", "Oct 7", "Dec 31, 2025"],
    ["xx", "Oct 7", "Dec 31, 2025"], // no region is known for it
  ])("writes an older date in English, in the order of a computer set to %s", (system, thisYear, before) => {
    const options = new Intl.DateTimeFormat().resolvedOptions();
    const computer = vi.spyOn(Intl.DateTimeFormat.prototype, "resolvedOptions").mockReturnValue({ ...options, locale: system });
    try {
      expect([at(9, 7), at(11, 31, 2025)]).toEqual([thisYear, before]);
    } finally {
      computer.mockRestore();
    }
  });

  it("writes an older date in Chinese in a Chinese interface", () => {
    const chinese = (year: number, month: number, day: number): string => historyWhen(new Date(year, month, day, 23, 5).getTime(), now, "zh-CN");
    expect([chinese(2026, 9, 7), chinese(2025, 11, 31)]).toEqual(["10月7日", "2025年12月31日"]);
  });
});

describe("a date in the history", () => {
  const at = new Date(2026, 9, 14, 15, 5);

  it("is written as the interface's language does, in full and as a time today", () => {
    expect(historyDate(at.getTime(), "zh-CN")).toBe(at.toLocaleString("zh-CN"));
    expect(historyWhen(at.getTime(), at.getTime(), "zh-CN")).toBe(at.toLocaleTimeString("zh-CN", { hour: "numeric", minute: "2-digit" }));
  });

  it("follows the computer in English", () => {
    expect(historyDate(at.getTime(), "en")).toBe(at.toLocaleString());
    expect(historyWhen(at.getTime(), at.getTime(), "en")).toBe(at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }));
  });
});
