import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createAlarmView, type AlarmAnswer, type Ring, type Ringing } from "../src/ui/alarmView";
import { Tone } from "../src/ui/tone";
import type { UiLocale } from "../src/i18n";

const NOON = new Date(2026, 11, 26, 12);
const due = (ring: Partial<Ring> = {}): Ring => ({ id: "a", kind: "timer", due: NOON.getTime() / 1000, text: "", late: false, ...ring });
const ringing = (...rings: Ring[]): Ringing => ({ revision: 1, rings, unread: null });

function setUp(locale: UiLocale = "en", answered: (answer: AlarmAnswer, revision: number) => Promise<unknown> = () => Promise.resolve()) {
  const root = document.createElement("div");
  const tone = { finishRepeats: vi.fn(), repeating: vi.fn(() => true), play: vi.fn<(repeats: boolean) => void>(), stop: vi.fn<() => void>() };
  const answer = vi.fn(answered);
  const show = createAlarmView(root, { answer, tone, locale: () => locale, now: () => NOON });
  const press = (which: AlarmAnswer): void => root.querySelector<HTMLButtonElement>(`[data-answer=${which}]`)?.click();
  const texts = (of: string): string[] => [...root.querySelectorAll(of)].map((node) => node.textContent ?? "");
  return { root, tone, answer, show, press, names: () => texts(".alarm-name"), details: () => texts(".alarm-detail") };
}

describe("the window that rings", () => {
  it("names each one, a reminder by its words, and shows them as text", () => {
    const { show, names, root } = setUp();
    show(ringing(due(), due({ id: "b", kind: "alarm" }), due({ id: "c", kind: "reminder", text: "call <b>Mia</b>" })));
    expect(names()).toEqual(["Timer", "Alarm", "call <b>Mia</b>"]);
    expect(root.querySelector("b")).toBeNull();
  });

  it("says when it was due, with the day when that was not today", () => {
    const { show, details } = setUp();
    const { due: _, ...alarm } = due({ id: "b", kind: "alarm", at: "2026-12-24T06:30", late: true });
    show(ringing(due(), alarm));
    expect(details()[0]).toMatch(/^12:00/);
    expect(details()[1]).toMatch(/^Was due at .*24.*0?6:30/);
  });

  it("uses the local date for wall minutes on the same day", () => {
    const { show, details } = setUp();
    const { due: _, ...alarm } = due({ kind: "alarm", at: "2026-12-26T00:01" });
    show(ringing(alarm));
    expect(details()[0]).toMatch(/^12:01/);
  });

  it("keeps the original wall minute even in a skipped hour", () => {
    const { show, details } = setUp();
    const { due: _, ...alarm } = due({ kind: "alarm", at: "2027-03-28T02:30", late: true });
    show(ringing(alarm));
    expect(details()[0]).toMatch(/02:30/);
  });

  it("keeps both buttons disabled when the same snapshot arrives during Stop", () => {
    const { show, press, answer } = setUp();
    show(ringing(due()));
    press("stop");
    show(ringing(due()));
    press("snooze");
    expect(answer.mock.calls).toEqual([["stop", 1]]);
  });

  it("speaks the language of the app", () => {
    const { show, names, root } = setUp("zh-CN");
    show(ringing(due()));
    expect(names()).toEqual(["定时器"]);
    expect(root.querySelector("[data-answer=stop]")?.textContent).toBe("停止");
  });

  it("sounds when one begins, for longer when it is on time, and is quiet when none is left", () => {
    const { show, tone } = setUp();
    show(ringing(due({ late: true })));
    show(ringing(due({ late: true })));
    expect(tone.play.mock.calls).toEqual([[false]]);
    show({ ...ringing(due({ late: true }), due({ id: "b" })), revision: 2 });
    expect(tone.play.mock.calls).toEqual([[false], [true]]);
    show({ ...ringing(due({ id: "b" })), revision: 3 });
    expect([tone.play.mock.calls.length, tone.stop.mock.calls.length]).toEqual([2, 0]);
    show({ ...ringing(), revision: 4 });
    expect(tone.stop).toHaveBeenCalledTimes(1);
  });

  it("is quiet at once when a button is pressed, and says when that did not work", async () => {
    const { show, press, answer, tone, root } = setUp("en", () => Promise.reject(new Error("timed out")));
    show(ringing(due()));
    press("stop");
    expect(tone.stop).toHaveBeenCalledTimes(1);
    expect(answer.mock.calls).toEqual([["stop", 1]]);
    await expect.poll(() => root.querySelector(".alarm-note")?.textContent).toContain("timed out");
    press("stop");
    expect(answer).toHaveBeenCalledTimes(2);
  });

  it("updates the sound warning when the language changes with a timer still visible", () => {
    const root = document.createElement("div");
    let locale: UiLocale = "en";
    const { tone } = setUp();
    tone.play.mockImplementation(() => { throw new Error("no audio"); });
    const show = createAlarmView(root, { answer: async () => {}, tone, locale: () => locale, now: () => NOON });
    show(ringing(due(), due({ id: "b" })));
    expect(root.textContent).toContain("Alarm sound unavailable");
    locale = "zh-CN";
    show({ ...ringing(due()), revision: 2 });
    expect(root.querySelector(".alarm-note")?.textContent).toBe("无法播放闹铃");
    expect(tone.play).toHaveBeenCalledTimes(1);
  });

  it("separates a failed Stop from the sound warning", async () => {
    const { show, press, tone, root } = setUp("en", () => Promise.reject(new Error("timed out")));
    tone.play.mockImplementation(() => { throw new Error("no audio"); });
    show(ringing(due()));
    press("stop");
    await expect.poll(() => root.querySelector(".alarm-note")?.textContent).toContain("timed out Alarm sound unavailable");
  });

  it("ignores an older initial snapshot and answers only for the displayed revision", () => {
    const { show, names, press, answer } = setUp();
    show({ ...ringing(due({ text: "latest" })), revision: 9 });
    show(ringing());
    expect(names()).toEqual(["latest"]);
    press("snooze");
    press("stop");
    expect(answer.mock.calls).toEqual([["snooze", 9]]);
  });

  it("shows revision zero and stops a repeating alarm when only a late reminder remains", () => {
    const { names, show, tone } = setUp();
    const late = due({ id: "other", late: true, text: "missed" });
    show({ ...ringing(late, due()), revision: 0 });
    expect(names()).toEqual(["missed", "Timer"]);
    show({ ...ringing(late, due()), revision: 1 });
    expect(tone.stop).not.toHaveBeenCalled();
    show({ ...ringing(late), revision: 2 });
    expect(tone.finishRepeats).toHaveBeenCalledTimes(1);
    expect(tone.play.mock.calls).toEqual([[true]]);
  });

  it("chirps for two separate late reminders and stops after the last one", () => {
    const { show, tone } = setUp();
    show(ringing(due({ late: true })));
    show({ ...ringing(due({ late: true, id: "b" })), revision: 2 });
    show({ ...ringing(), revision: 4 });
    expect(tone.play.mock.calls).toEqual([[false], [false]]);
    expect(tone.stop).toHaveBeenCalledTimes(1);
  });

  it("keeps the active alarm audible when a late reminder arrives", () => {
    const { show, tone } = setUp();
    show(ringing(due()));
    show({ ...ringing(due(), due({ id: "b", late: true })), revision: 2 });
    expect(tone.play.mock.calls).toEqual([[true]]);
  });

  it("chirps for a late reminder when the visible alarm has fallen silent", () => {
    const { show, tone } = setUp();
    show(ringing(due()));
    tone.repeating.mockReturnValue(false);
    show({ ...ringing(due(), due({ id: "b", late: true })), revision: 2 });
    expect(tone.play.mock.calls).toEqual([[true], [false]]);
  });

  it("keeps the buttons usable when the browser refuses audio", () => {
    const { show, press, tone, answer, root } = setUp();
    tone.play.mockImplementation(() => { throw new Error("no audio"); });
    show(ringing(due()));
    expect(root.querySelector(".alarm-note")?.textContent).toContain("sound");
    press("stop");
    expect(answer).toHaveBeenCalledWith("stop", 1);
  });

  it("dismisses a read warning without silencing a ringing timer", () => {
    const { show, press, tone, answer } = setUp();
    show({ revision: 1, rings: [due()], unread: "/tmp/timers.json" });
    press("close");
    expect(answer.mock.calls).toEqual([["close", 1]]);
    expect(tone.stop).not.toHaveBeenCalled();
    show({ ...ringing(due()), revision: 2 });
    expect(tone.play).toHaveBeenCalledTimes(1);
    press("stop");
    expect(tone.stop).toHaveBeenCalledTimes(1);
  });

  it("names an unreadable schedule and lets the user dismiss the notice", () => {
    const { show, press, answer, names, details, tone, root } = setUp();
    show({ revision: 7, rings: [], unread: "/data/timers.json" });
    expect(names()).toEqual(["Your timers cannot be read"]);
    expect(details()[0]).toContain("/data/timers.json");
    expect(root.querySelector("[data-answer=stop]")).toBeNull();
    expect(tone.play.mock.calls).toEqual([[false]]);
    press("close");
    expect(answer.mock.calls).toEqual([["close", 7]]);
  });
});

describe("the tone", () => {
  const started: number[] = [];
  const close = vi.fn();
  const node = (): object => ({ connect: (next: unknown) => next });
  const audio = {
    currentTime: 10,
    destination: {},
    close,
    createOscillator: () => ({ ...node(), frequency: { value: 0 }, start: (at: number) => started.push(at), stop: () => {} }),
    createGain: () => ({ ...node(), gain: { setValueAtTime: () => {}, linearRampToValueAtTime: () => {} } }),
  } as unknown as AudioContext;
  beforeEach(() => void (started.length = 0));
  afterEach(() => close.mockClear());

  it("schedules a rising and falling gain for each beep before it stops", async () => {
    const stop = vi.fn();
    const envelope = vi.fn();
    const output = {
      ...audio,
      createOscillator: () => ({ ...audio.createOscillator(), stop }),
      createGain: () => ({ ...node(), gain: { setValueAtTime: envelope, linearRampToValueAtTime: envelope } }),
    } as unknown as AudioContext;
    await new Tone(() => output).play(false);
    expect(started).toEqual([10.05, 10.3]);
    expect(stop.mock.calls).toEqual([[10.25], [10.5]]);
    for (const [i, start] of started.entries()) {
      expect(envelope.mock.calls.slice(i * 4, i * 4 + 4)).toEqual([
        [0, start], [0.4, start + 0.02], [0.4, start + 0.14], [0, start + 0.18],
      ]);
    }
  });

  it("reports silence if the webview never accepts autoplay and discards late permission", async () => {
    vi.useFakeTimers();
    try {
      let permit!: () => void;
      const resume = () => new Promise<void>((resolve) => { permit = resolve; });
      const pending = { ...audio, state: "suspended", resume } as unknown as AudioContext;
      const tone = new Tone(() => pending);
      const rejected = vi.fn();
      const playing = tone.play(true).catch(rejected);
      await vi.advanceTimersByTimeAsync(1999);
      expect(rejected).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(1);
      expect(rejected).toHaveBeenCalledTimes(1);
      expect(close).toHaveBeenCalledTimes(1);
      permit();
      await playing;
      expect(started).toEqual([]);
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });

  it("clears the permission deadline when the webview starts audio", async () => {
    vi.useFakeTimers();
    try {
      const allowed = { ...audio, state: "suspended", resume: async () => {} } as unknown as AudioContext;
      const tone = new Tone(() => allowed);
      await tone.play(false);
      expect(started).toHaveLength(2);
      expect(vi.getTimerCount()).toBe(0);
      tone.stop();
    } finally {
      vi.useRealTimers();
    }
  });

  it.each([1100, 2500])("keeps the original deadline and repeat when a late row arrives before a %i ms grant", async (delay) => {
    vi.useFakeTimers();
    try {
      const root = document.createElement("div");
      const open = vi.fn(() => ({
        ...audio, state: "suspended", resume: () => new Promise<void>((resolve) => window.setTimeout(resolve, delay)),
      }) as unknown as AudioContext);
      const tone = new Tone(open);
      const show = createAlarmView(root, { answer: async () => {}, tone, locale: () => "en", now: () => NOON });
      show(ringing(due()));
      await vi.advanceTimersByTimeAsync(1000);
      show({ ...ringing(due(), due({ id: "b", late: true })), revision: 2 });
      await vi.advanceTimersByTimeAsync(1000);
      expect(open).toHaveBeenCalledTimes(1);
      expect(started).toHaveLength(delay < 2000 ? 60 : 0);
      expect(root.querySelector(".alarm-note")?.textContent?.includes("sound")).toBe(delay > 2000);
      await vi.runAllTimersAsync();
      expect(started).toHaveLength(delay < 2000 ? 60 : 0);
    } finally {
      vi.useRealTimers();
    }
  });

  it("stops a scheduled repeat when only a late reminder remains", async () => {
    const tone = new Tone(() => audio);
    await tone.play(true);
    tone.finishRepeats();
    expect(close).toHaveBeenCalledTimes(1);
  });

  it.each([150, 2100])("keeps the warning for a missed reminder when the timer leaves after %i ms", async (delay) => {
    vi.useFakeTimers();
    try {
      const root = document.createElement("div");
      const pending = { ...audio, state: "suspended", resume: () => new Promise<void>(() => {}) } as unknown as AudioContext;
      const tone = new Tone(() => pending);
      const show = createAlarmView(root, { answer: async () => {}, tone, locale: () => "en", now: () => NOON });
      const late = due({ id: "b", kind: "reminder", late: true });
      show(ringing(due(), late));
      await vi.advanceTimersByTimeAsync(delay);
      show({ ...ringing(late), revision: 2 });
      await vi.advanceTimersByTimeAsync(2200 - delay);
      expect(root.querySelector(".alarm-note")?.textContent).toContain("sound");
      expect(started).toEqual([]);
    } finally {
      vi.useRealTimers();
    }
  });

  it("plays just one chirp if permission arrives with only a missed reminder left", async () => {
    const root = document.createElement("div");
    const allowed = { ...audio, state: "suspended", resume: async () => {} } as unknown as AudioContext;
    const tone = new Tone(() => allowed);
    const show = createAlarmView(root, { answer: async () => {}, tone, locale: () => "en", now: () => NOON });
    const late = due({ id: "b", late: true });
    show(ringing(due(), late));
    show({ ...ringing(late), revision: 2 });
    await expect.poll(() => started.length).toBe(2);
    expect(tone.repeating()).toBe(false);
  });

  it("reports a permission timeout on the alarm that remains after another timer disappears", async () => {
    vi.useFakeTimers();
    try {
      const root = document.createElement("div");
      const pending = { ...audio, state: "suspended", resume: () => new Promise<void>(() => {}) } as unknown as AudioContext;
      const tone = new Tone(() => pending);
      const show = createAlarmView(root, { answer: async () => {}, tone, locale: () => "en", now: () => NOON });
      const alarm = due({ id: "b", kind: "alarm" });
      show(ringing(due(), alarm));
      show({ ...ringing(alarm), revision: 2 });
      await vi.advanceTimersByTimeAsync(2000);
      expect(root.querySelector(".alarm-note")?.textContent).toContain("sound");
      show({ ...ringing(alarm), revision: 3 });
      expect(root.querySelector(".alarm-note")?.textContent).toContain("sound");
      show({ ...ringing(alarm, due()), revision: 4 });
      expect(root.querySelector(".alarm-note")?.textContent).toBe("");
      await vi.advanceTimersByTimeAsync(2000);
      expect(root.querySelector(".alarm-note")?.textContent).toContain("sound");
      show({ ...ringing(), revision: 5 });
      expect(root.querySelector(".alarm-note")?.textContent).toBe("");
    } finally {
      vi.useRealTimers();
    }
  });

  it("reports blocked playback and releases the audio device", async () => {
    const blocked = { ...audio, state: "suspended", resume: () => Promise.reject(new Error("blocked")) } as unknown as AudioContext;
    const tone = new Tone(() => blocked);
    await expect(tone.play(true)).rejects.toThrow("blocked");
    expect(close).toHaveBeenCalledTimes(1);
  });

  it("lasts a minute at most, or is one chirp", () => {
    const tone = new Tone(() => audio);
    tone.play(false);
    expect(started).toHaveLength(2);
    started.length = 0;
    tone.play(true);
    expect(started).toHaveLength(60);
    expect(started[2]).toBeCloseTo(12.05);
    expect(started.at(-1)).toBeCloseTo(68.3);
    expect(Math.max(...started) - Math.min(...started)).toBeLessThan(60);
  });

  it("counts a repeating sequence only until the last beep stops on the audio clock", async () => {
    const output = { ...audio, state: "running", currentTime: 10 };
    const tone = new Tone(() => output as unknown as AudioContext);
    expect(tone.repeating()).toBe(false);
    await tone.play(false);
    expect(tone.repeating()).toBe(false);
    await tone.play(true);
    output.currentTime = 68.49;
    expect(tone.repeating()).toBe(true);
    output.currentTime = 68.5;
    expect(tone.repeating()).toBe(false);
    await tone.play(true);
    output.state = "closed";
    expect(tone.repeating()).toBe(false);
    output.state = "running";
    output.currentTime = 0;
    await tone.play(false);
    expect(tone.repeating()).toBe(false);
    await tone.play(true);
    tone.stop();
    expect(tone.repeating()).toBe(false);
  });

  it("ends the one before, and all of it when it stops", () => {
    const tone = new Tone(() => audio);
    tone.play(true);
    tone.play(true);
    expect(close).toHaveBeenCalledTimes(1);
    tone.stop();
    tone.stop();
    expect(close).toHaveBeenCalledTimes(2);
  });
});
