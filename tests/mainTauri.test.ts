import { expect, it } from "vitest";

type Handler = (message: { payload: unknown }) => void;

/** The desktop core as the bar's page sees it: commands answered from a table, and events the test sends. */
function fakeCore(answers: Record<string, unknown>) {
  const callbacks: Handler[] = [];
  const listeners = new Map<string, Handler>();
  const heardWhenListening: string[][] = [];
  const invoke = async (command: string, args?: { event?: string; handler?: number }): Promise<unknown> => {
    if (command === "plugin:event|listen") listeners.set(args?.event ?? "", callbacks[args?.handler ?? 0] as Handler);
    if (command === "bar_listening") heardWhenListening.push([...listeners.keys()]);
    return answers[command] ?? null;
  };
  const transformCallback = (handler: Handler): number => callbacks.push(handler) - 1;
  Object.assign(window, { __TAURI_INTERNALS__: { invoke, transformCallback } });
  return { heardWhenListening, emit: (event: string, payload: unknown) => listeners.get(event)?.({ payload }) };
}

it("listens for unreadable settings before it tells the core it listens, and shows what the core says", async () => {
  document.body.innerHTML = '<div id="root"></div>';
  Object.assign(globalThis, { ResizeObserver: class { observe(): void {} } });
  const core = fakeCore({
    platform: "mac",
    get_bindings: {},
    voice_status: { available: false, reason: null },
    get_settings: { micOn: false, defaultView: "pill", privateMode: true, privateApp: null, appearance: "pill", language: "auto" },
  });
  await import("../src/main");
  await expect.poll(() => core.heardWhenListening.length).toBe(1);
  expect(core.heardWhenListening[0]).toContain("settings-unread");
  core.emit("settings-unread", "A copy is kept.");
  expect(document.querySelector("[data-part=answer]")?.textContent).toBe("Your settings could not be read");
  expect(document.querySelector("[data-part=detail]")?.textContent).toBe("A copy is kept.");
});
