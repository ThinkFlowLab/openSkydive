import { expect, it } from "vitest";

type Handler = (message: { payload: unknown }) => void;

it("the desktop bar takes a changed microphone switch from Settings without a restart", async () => {
  document.body.innerHTML = '<div id="root"></div>';
  Object.assign(globalThis, { ResizeObserver: class { observe(): void {} } });
  const settings = { micOn: true, defaultView: "pill", privateMode: false, privateApp: null, appearance: "pill", language: "auto" };
  const answers: Record<string, unknown> = {
    platform: "mac", get_bindings: {}, voice_status: { available: true, reason: null }, voice_in_use: "dictation", get_settings: settings, voice_on_open: "gemini",
  };
  const callbacks: Handler[] = [];
  const listeners = new Map<string, Handler>();
  const called: string[] = [];
  const invoke = async (command: string, args?: { event?: string; handler?: number; line?: string }): Promise<unknown> => {
    if (command === "plugin:event|listen") listeners.set(args?.event ?? "", callbacks[args?.handler ?? 0] as Handler);
    else called.push(args?.line ?? command);
    return answers[command] ?? null;
  };
  Object.assign(window, { __TAURI_INTERNALS__: { invoke, transformCallback: (handler: Handler): number => callbacks.push(handler) - 1 } });
  await import("../src/main");
  await expect.poll(() => listeners.has("shortcut")).toBe(true);
  listeners.get("settings-changed")?.({ payload: { ...settings, micOn: false } });
  listeners.get("shortcut")?.({ payload: "toggle" });
  await expect.poll(() => document.querySelector("textarea")?.placeholder).toBe("Type what to do, or click the mic to talk");
  expect(called.filter((what) => what === "voice_start" || what.includes("set_live_voice"))).toEqual([]);
});
