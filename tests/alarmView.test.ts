import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createAlarmView, type AlarmAnswer, type Ring, type Ringing } from "../src/ui/alarmView";
import { Tone } from "../src/ui/tone";
import type { UiLocale } from "../src/i18n";

const NOON = new Date(2026, 11, 26, 12);
const due = (ring: Partial<Ring> = {}): Ring => ({ id: "a", kind: "timer", due: NOON.getTime() / 1000, text: "", late: false, ...ring });
const ringing = (...rings: Ring[]): Ringing => ({ rings, unread: null });

function setUp(locale: UiLocale = "en", answered: (answer: AlarmAnswer) => Promise<unknown> = () => Promise.resolve()) {
  const root = document.createElement("div");
  const tone = { play: vi.fn<(repeats: boolean) => void>(), stop: vi.fn<() => void>() };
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
    show(ringing(due({ late: true }), due({ id: "b" })));
    expect(tone.play.mock.calls).toEqual([[false], [true]]);
    show(ringing(due({ id: "b" })));
    expect([tone.play.mock.calls.length, tone.stop.mock.calls.length]).toEqual([2, 0]);
    show(ringing());
    expect(tone.stop).toHaveBeenCalledTimes(1);
  });

  it("is quiet at once when a button is pressed, and says when that did not work", async () => {
    const { show, press, answer, tone, root } = setUp("en", () => Promise.reject(new Error("timed out")));
    show(ringing(due()));
    press("stop");
    expect(tone.stop).toHaveBeenCalledTimes(1);
    expect(answer.mock.calls).toEqual([["stop"]]);
    await expect.poll(() => root.querySelector(".alarm-note")?.textContent).toContain("timed out");
    expect(root.querySelector("[data-answer=stop]")).not.toBeNull();
  });

  it("names a file that cannot be read and offers to keep it aside", () => {
    const { show, press, answer, names, details, tone, root } = setUp();
    show({ rings: [], unread: "/data/timers.json" });
    expect(names()).toEqual(["Your timers cannot be read"]);
    expect(details()[0]).toContain("/data/timers.json");
    expect(root.querySelector("[data-answer=stop]")).toBeNull();
    expect(tone.play.mock.calls).toEqual([[false]]);
    press("aside");
    press("close");
    expect(answer.mock.calls).toEqual([["aside"], ["close"]]);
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

  it("lasts a minute at most, or is one chirp", () => {
    const tone = new Tone(() => audio);
    tone.play(false);
    expect(started).toHaveLength(2);
    started.length = 0;
    tone.play(true);
    expect(Math.max(...started) - Math.min(...started)).toBeGreaterThan(55);
    expect(Math.max(...started) - Math.min(...started)).toBeLessThan(60);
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
