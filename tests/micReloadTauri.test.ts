import { expect, it } from "vitest";

type Handler = (message: { payload: unknown }) => void;

it("a loaded page ends the dictation that the page before it began, and begins none", async () => {
  document.body.innerHTML = '<div id="root"></div>';
  Object.assign(globalThis, { ResizeObserver: class { observe(): void {} } });
  const answers: Record<string, unknown> = {
    platform: "mac", get_bindings: {}, voice_status: { available: true, reason: null },
    voice_in_use: "dictation", get_settings: { micOn: true, defaultView: "pill", privateMode: false, privateApp: null, appearance: "pill", language: "auto" },
  };
  const callbacks: Handler[] = [];
  const listeners = new Map<string, Handler>();
  const called: string[] = [];
  const invoke = async (command: string, args?: { event?: string; handler?: number }): Promise<unknown> => {
    called.push(command);
    if (command === "plugin:event|listen") listeners.set(args?.event ?? "", callbacks[args?.handler ?? 0] as Handler);
    return answers[command] ?? null;
  };
  Object.assign(window, { __TAURI_INTERNALS__: { invoke, transformCallback: (handler: Handler): number => callbacks.push(handler) - 1 } });
  await import("../src/main");
  await expect.poll(() => called).toContain("bar_listening");
  expect(called.filter((what) => what.startsWith("voice_st") && what !== "voice_status")).toEqual(["voice_stop"]);
  listeners.get("shortcut")?.({ payload: "toggle" });
  await expect.poll(() => called.filter((what) => what === "voice_start" || what === "voice_stop")).toEqual(["voice_stop", "voice_start"]);
});
