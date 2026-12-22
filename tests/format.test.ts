import { describe, expect, it } from "vitest";
import { elapsed, historyMeta, historyWhen, stepMeta } from "../src/core/format";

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

describe("stepMeta", () => {
  it("joins the step number and the elapsed time", () => {
    expect(stepMeta(2, 3_000)).toBe("step 2 · 0:03");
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
    expect(historyMeta(steps, durationMs)).toBe(text);
  });
});

describe("historyWhen", () => {
  const now = new Date(2026, 9, 14, 0, 30).getTime();
  const at = (month: number, day: number, year = 2026): string => historyWhen(new Date(year, month, day, 23, 5).getTime(), now);

  it("shows the time today, then the day, then the date", () => {
    expect(historyWhen(new Date(2026, 9, 14, 0, 5).getTime(), now)).toMatch(/05/);
    expect(at(9, 13)).toBe("Yesterday");
    expect(at(9, 12)).toBe("Monday");
    expect(at(9, 8)).toBe("Thursday");
    expect(at(9, 7)).toBe("Oct 7");
    expect(at(11, 31, 2025)).toBe("Dec 31, 2025");
  });
});
