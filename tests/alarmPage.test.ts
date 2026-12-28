import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, expect, it, vi } from "vitest";

const shell = vi.hoisted(() => ({
  invoke: vi.fn<(command: string, args?: object) => Promise<unknown>>(),
  listen: vi.fn<(event: string, callback: (payload: unknown) => void) => Promise<void>>(),
}));

vi.mock("../src/transport/tauriShell", () => ({
  inTauri: () => true,
  tauriShell: { invoke: shell.invoke },
  listenJson: shell.listen,
}));

afterEach(() => {
  vi.resetModules();
  vi.resetAllMocks();
});

it("still displays alarms if the initial settings request fails", async () => {
  window.history.replaceState(null, "", "/?view=alarm");
  document.body.innerHTML = '<div id="root"></div>';
  const listeners = new Map<string, (payload: unknown) => void>();
  shell.listen.mockImplementation(async (event, callback) => { listeners.set(event, callback); });
  let revision = 1;
  shell.invoke.mockImplementation(async (command) => {
    if (command === "get_settings") throw new Error("offline");
    return { revision, rings: [{ id: "a", kind: "timer", due: 1000, late: true, text: "" }], unread: null };
  });
  await import("../src/main");
  await expect.poll(() => document.querySelector(".alarm-name")?.textContent).toBe("Timer");
  listeners.get("settings-changed")?.({ uiLanguage: "zh-CN" });
  revision++;
  await listeners.get("ringing")?.(null);
  expect(document.querySelector(".alarm-name")?.textContent).toBe("定时器");
});

it("listens before fetching reminders, ignores event payloads and answers the visible revision", async () => {
  window.history.replaceState(null, "", "/?view=alarm");
  document.body.innerHTML = '<div id="root"></div>';
  const listeners = new Map<string, (payload: unknown) => void>();
  shell.listen.mockImplementation(async (event, callback) => { listeners.set(event, callback); });
  const row = { id: "a", kind: "timer", due: 1000, late: true, text: "" };
  let fail = true;
  let snapshot = { revision: 1, rings: [row], unread: null };
  shell.invoke.mockImplementation(async (command) => {
    if (command === "get_settings") return { uiLanguage: "en" };
    if (command === "ringing") {
      expect(listeners.has("ringing")).toBe(true);
      if (fail) throw new Error("offline");
      return snapshot;
    }
    if (command === "answer_alarm" && fail) throw new Error("stale revision");
    if (command === "answer_alarm") return;
    throw new Error(command);
  });
  await import("../src/main");
  const name = () => document.querySelector(".alarm-name")?.textContent;
  await expect.poll(() => document.querySelector("button")?.textContent).toContain("Retry");
  fail = false;
  document.querySelector("button")?.click();
  await expect.poll(name).toBe("Timer");
  listeners.get("settings-changed")?.({ uiLanguage: "zh-CN" });
  snapshot = { ...snapshot, revision: 2 };
  listeners.get("ringing")?.({ revision: 9, rings: [{ ...row, text: "untrusted" }] });
  await expect.poll(name).toBe("定时器");
  fail = true;
  listeners.get("ringing")?.(null);
  await expect.poll(() => document.querySelector(".alarm .alarm-retry")?.textContent).toContain("重试");
  expect(name()).toBe("定时器");
  document.querySelector<HTMLButtonElement>('[data-answer="stop"]')?.click();
  expect(document.querySelector<HTMLButtonElement>(".alarm-retry")?.disabled).toBe(false);
  await expect.poll(() => document.querySelector(".alarm-note")?.textContent).toContain("stale revision");
  const styles = document.createElement("style");
  styles.textContent = readFileSync(resolve("src/styles/glass.css"), "utf8");
  document.head.append(styles);
  try {
    const warning = document.querySelector<HTMLElement>(".alarm-note")!;
    expect(warning.textContent).toContain("无法播放闹铃");
    expect(getComputedStyle(warning).display).not.toBe("none");
    expect(getComputedStyle(document.querySelector(".alarm-retry")!).display).not.toBe("none");
  } finally {
    styles.remove();
  }
  expect(document.querySelector(".alarm-retry")).not.toBeNull();
  await listeners.get("ringing")?.(null);
  expect(document.querySelectorAll(".alarm-retry")).toHaveLength(1);
  fail = false;
  await listeners.get("ringing")?.(null);
  expect(document.querySelector(".alarm-retry")).toBeNull();
  expect(shell.listen.mock.calls.map(([name]) => name)).toEqual(["settings-changed", "ringing"]);
  document.querySelector<HTMLButtonElement>('[data-answer="snooze"]')?.click();
  expect(shell.invoke).toHaveBeenCalledWith("answer_alarm", { answer: "snooze", revision: 2 });
  snapshot = { ...snapshot, revision: 3, rings: [] };
  listeners.get("ringing")?.(null);
  await expect.poll(name).toBeUndefined();
});

it("retries listener registration before it reads the first reminder", async () => {
  window.history.replaceState(null, "", "/?view=alarm");
  document.body.innerHTML = '<div id="root"></div>';
  let offline = true;
  shell.listen.mockImplementation(async (event) => {
    if (event === "ringing" && offline) throw new Error("offline");
  });
  shell.invoke.mockImplementation(async (command) => {
    if (command === "get_settings") return { uiLanguage: "en" };
    return { revision: 1, rings: [{ id: "a", kind: "timer", due: 1000, late: true, text: "" }], unread: null };
  });
  await import("../src/main");
  await expect.poll(() => document.querySelector("button")?.textContent).toContain("Retry");
  expect(shell.invoke).not.toHaveBeenCalledWith("ringing");
  offline = false;
  document.querySelector("button")?.click();
  await expect.poll(() => document.querySelector(".alarm-name")?.textContent).toBe("Timer");
  expect(shell.listen.mock.calls.map(([name]) => name)).toEqual(["settings-changed", "ringing", "ringing"]);
});

it("keeps Retry when an old snapshot arrives after a newer read fails", async () => {
  window.history.replaceState(null, "", "/?view=alarm");
  document.body.innerHTML = '<div id="root"></div>';
  const listeners = new Map<string, (payload: unknown) => void>();
  shell.listen.mockImplementation(async (event, callback) => { listeners.set(event, callback); });
  let finish!: (value: unknown) => void;
  const initial = new Promise((resolve) => { finish = resolve; });
  shell.invoke.mockResolvedValueOnce({ uiLanguage: "en" })
    .mockReturnValueOnce(initial)
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValueOnce({ revision: 1, rings: [{ id: "a", kind: "timer", due: 1000, late: true, text: "" }], unread: null });
  await import("../src/main");
  await expect.poll(() => shell.invoke.mock.calls.length).toBe(2);
  await listeners.get("ringing")?.(null);
  const retry = document.querySelector<HTMLButtonElement>(".alarm-retry");
  expect(retry).not.toBeNull();
  finish({ revision: 0, rings: [], unread: null });
  await initial;
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(retry?.isConnected).toBe(true);
  retry?.click();
  await expect.poll(() => document.querySelector(".alarm-name")?.textContent).toBe("Timer");
});
