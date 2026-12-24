import { expect, it } from "vitest";

type Handler = (message: { payload: unknown }) => void;

it("on Windows, the bar says why dictation was refused and what to do", async () => {
  document.body.innerHTML = '<div id="root"></div>';
  Object.assign(globalThis, { ResizeObserver: class { observe(): void {} } });
  let starts = 0;
  class Refused {
    onerror: ((event: { error: string }) => void) | null = null;
    onend: (() => void) | null = null;
    start(): void {
      if (++starts > 50) return;
      setTimeout(() => {
        this.onerror?.({ error: "not-allowed" });
        this.onend?.();
      }, 0);
    }
    stop(): void {}
  }
  const settings = { micOn: true, defaultView: "pill", privateMode: false, privateApp: null, appearance: "pill", language: "auto" };
  const answers: Record<string, unknown> = { platform: "windows", get_bindings: {}, voice_in_use: "dictation", get_settings: settings };
  const callbacks: Handler[] = [];
  const listeners = new Map<string, Handler>();
  const invoke = async (command: string, args?: { event?: string; handler?: number }): Promise<unknown> => {
    if (command === "plugin:event|listen") listeners.set(args?.event ?? "", callbacks[args?.handler ?? 0] as Handler);
    return answers[command] ?? null;
  };
  Object.assign(window, { webkitSpeechRecognition: Refused, __TAURI_INTERNALS__: { invoke, transformCallback: (handler: Handler): number => callbacks.push(handler) - 1 } });
  await import("../src/main");
  await expect.poll(() => listeners.has("shortcut")).toBe(true);
  listeners.get("shortcut")?.({ payload: "toggle" });
  await expect.poll(() => document.body.textContent).toContain("Dictation may not use the microphone.");
  expect(document.body.textContent).not.toContain("Listening with dictation");
  expect(starts).toBe(1);
});
