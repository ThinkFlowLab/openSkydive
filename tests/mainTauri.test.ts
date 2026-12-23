import { expect, it } from "vitest";

type Handler = (message: { payload: unknown }) => void;

/** The desktop core as the bar's page sees it: commands answered from a table, and events the test sends. */
function fakeCore(answers: Record<string, unknown>) {
  const callbacks: Handler[] = [];
  const listeners = new Map<string, Handler>();
  const invoke = async (command: string, args?: { event?: string; handler?: number }): Promise<unknown> => {
    if (command === "plugin:event|listen") listeners.set(args?.event ?? "", callbacks[args?.handler ?? 0] as Handler);
    const answer = answers[command] ?? null;
    if (command === "unread_settings") answers[command] = null;
    return answer;
  };
  const transformCallback = (handler: Handler): number => callbacks.push(handler) - 1;
  Object.assign(window, { __TAURI_INTERNALS__: { invoke, transformCallback } });
  return { answers, emit: (event: string, payload: unknown) => listeners.get(event)?.({ payload }) };
}

const text = (part: string): string | undefined => document.querySelector(`[data-part=${part}]`)?.textContent ?? undefined;

it("asks the core at the start and after a change of settings whether the file could be read, and shows the answer", async () => {
  document.body.innerHTML = '<div id="root"></div>';
  Object.assign(globalThis, { ResizeObserver: class { observe(): void {} } });
  const settings = { micOn: false, defaultView: "pill", privateMode: true, privateApp: null, appearance: "pill", language: "auto" };
  const core = fakeCore({
    platform: "mac",
    get_bindings: {},
    voice_status: { available: false, reason: null },
    get_settings: settings,
    unread_settings: "A copy is kept.",
  });
  await import("../src/main");
  await expect.poll(() => text("detail")).toBe("A copy is kept.");
  expect(text("answer")).toBe("Your settings could not be read");
  core.answers["unread_settings"] = "Your last change replaced it.";
  core.emit("settings-changed", settings);
  await expect.poll(() => text("detail")).toBe("Your last change replaced it.");
});
