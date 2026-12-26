import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { SetupGaps } from "../src/core/overlayState";

type Handler = (message: { payload: unknown }) => void;

const SETTINGS = { micOn: false, privateMode: false, privateApp: null, language: "auto", model: { provider: "openrouter", id: "a/b" } };
const BOTH_OFF: SetupGaps = { model: false, accessibility: true, screen: true };

let answers: Record<string, unknown>;
let asked: string[];
let emit: (event: string, payload: unknown) => void;

beforeEach(async () => {
  vi.useFakeTimers();
  vi.resetModules();
  document.body.innerHTML = '<div id="root"></div>';
  Object.assign(globalThis, { ResizeObserver: class { observe(): void {} } });
  answers = { platform: "mac", get_bindings: {}, voice_status: { available: false, reason: null }, voice_in_use: "dictation", get_settings: SETTINGS };
  asked = [];
  const callbacks: Handler[] = [];
  const listeners = new Map<string, Handler>();
  const invoke = async (command: string, args?: { event?: string; handler?: number }): Promise<unknown> => {
    if (command === "plugin:event|listen") listeners.set(args?.event ?? "", callbacks[args?.handler ?? 0] as Handler);
    asked.push(command);
    const answer = answers[command] ?? null;
    if (answer instanceof Error) throw answer;
    return answer;
  };
  Object.assign(window, { __TAURI_INTERNALS__: { invoke, transformCallback: (handler: Handler): number => callbacks.push(handler) - 1 } });
  emit = (event, payload) => listeners.get(event)?.({ payload });
});
afterEach(() => vi.useRealTimers());

const start = async (gaps: SetupGaps): Promise<void> => {
  answers["setup_gaps"] = gaps;
  answers["permission_status"] = { accessibility: !gaps.accessibility, screen: !gaps.screen };
  await import("../src/main");
  await vi.advanceTimersByTimeAsync(100);
  emit("open-bar", null);
  await vi.advanceTimersByTimeAsync(100);
};
const notice = (): string | null => {
  const banner = document.querySelector<HTMLElement>("[data-part=setup-banner]");
  return banner === null || banner.closest("[hidden]") !== null ? null : (banner.querySelector(".setup-banner-text")?.textContent ?? null);
};
const checks = (): number => asked.filter((command) => command === "permission_status").length;

it("takes the missing-permission notice away once macOS grants both, with the bar left open", async () => {
  await start(BOTH_OFF);
  expect(notice()).toBe("Missing macOS permission: Accessibility and Screen Recording.");
  answers["permission_status"] = { accessibility: true, screen: false };
  await vi.advanceTimersByTimeAsync(5000);
  expect(notice()).toBe("Missing macOS permission: Screen Recording.");
  answers["permission_status"] = { accessibility: true, screen: true };
  await vi.advanceTimersByTimeAsync(5000);
  expect(notice()).toBeNull();
  const before = checks();
  await vi.advanceTimersByTimeAsync(20000);
  expect(checks()).toBe(before);
});

it("keeps saying that the model is missing once the permissions are on, and asks for nothing more", async () => {
  await start({ ...BOTH_OFF, model: true });
  answers["permission_status"] = { accessibility: true, screen: true };
  await vi.advanceTimersByTimeAsync(5000);
  expect(notice()).not.toBeNull();
  expect(notice()).not.toContain("permission");
  const before = checks();
  await vi.advanceTimersByTimeAsync(20000);
  expect(checks()).toBe(before);
});

it("looks again after a check that failed", async () => {
  await start(BOTH_OFF);
  answers["permission_status"] = new Error("no answer");
  await vi.advanceTimersByTimeAsync(5000);
  expect(notice()).not.toBeNull();
  answers["permission_status"] = { accessibility: true, screen: true };
  await vi.advanceTimersByTimeAsync(5000);
  expect(notice()).toBeNull();
});

it("checks nothing while the notice is out of view, and again once it shows", async () => {
  await start(BOTH_OFF);
  emit("shortcut", "toggle");
  await vi.advanceTimersByTimeAsync(5000);
  const before = checks();
  await vi.advanceTimersByTimeAsync(20000);
  expect(checks()).toBe(before);
  emit("shortcut", "toggle");
  await vi.advanceTimersByTimeAsync(5000);
  expect(checks()).toBeGreaterThan(before);
});

it("lets a newer reading of the setup win over a slow check", async () => {
  await start(BOTH_OFF);
  let answer: (now: unknown) => void = () => {};
  answers["permission_status"] = new Promise((done) => (answer = done));
  await vi.advanceTimersByTimeAsync(5000);
  answers["setup_gaps"] = { model: true, accessibility: false, screen: false };
  emit("settings-changed", SETTINGS);
  await vi.advanceTimersByTimeAsync(100);
  const newest = notice();
  expect(newest).not.toContain("permission");
  answer({ accessibility: false, screen: false });
  await vi.advanceTimersByTimeAsync(100);
  expect(notice()).toBe(newest);
});

it("makes one check at a time, however often the bar is drawn", async () => {
  await start(BOTH_OFF);
  for (let drawn = 0; drawn < 10; drawn++) {
    emit("settings-changed", SETTINGS);
    await vi.advanceTimersByTimeAsync(10);
  }
  const before = checks();
  answers["permission_status"] = new Promise(() => {});
  await vi.advanceTimersByTimeAsync(5000);
  emit("settings-changed", SETTINGS);
  await vi.advanceTimersByTimeAsync(20000);
  expect(checks()).toBe(before + 1);
});
