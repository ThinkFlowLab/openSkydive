import { expect, it, vi } from "vitest";

type Handler = (message: { payload: unknown }) => void;

it("the desktop bar turns another agent's task down while the person types, and takes it once they are in another app", async () => {
  document.body.innerHTML = '<div id="root"></div>';
  Object.assign(globalThis, { ResizeObserver: class { observe(): void {} } });
  const callbacks: Handler[] = [];
  const listeners = new Map<string, Handler>();
  const calls: [string, unknown][] = [];
  const answers: Record<string, unknown> = {
    platform: "mac",
    get_bindings: {},
    voice_status: { available: false, reason: null },
    voice_in_use: "dictation", get_settings: { micOn: false, mode: "dry", defaultView: "pill", privateMode: false, privateApp: null, appearance: "pill", language: "auto" },
  };
  const invoke = async (command: string, args?: { event?: string; handler?: number }): Promise<unknown> => {
    if (command === "plugin:event|listen") listeners.set(args?.event ?? "", callbacks[args?.handler ?? 0] as Handler);
    calls.push([command, args]);
    return answers[command] ?? null;
  };
  Object.assign(window, { __TAURI_INTERNALS__: { invoke, transformCallback: (handler: Handler) => callbacks.push(handler) - 1 } });
  const emit = (event: string, payload: unknown): void => listeners.get(event)?.({ payload });
  const told = (word: string): boolean => calls.some((call) => JSON.stringify(call).includes(word));
  const box = (): HTMLTextAreaElement | null => document.querySelector<HTMLTextAreaElement>("[data-part=input]");
  const focused = vi.spyOn(document, "hasFocus").mockReturnValue(true);

  await import("../src/main");
  await expect.poll(() => calls.some(([command]) => command === "bar_listening")).toBe(true);
  emit("shortcut", "toggle");
  box()!.value = "delete the old invo";
  box()!.dispatchEvent(new Event("input", { bubbles: true }));
  emit("remote", { type: "run_task", text: "Export the ledger", mode: "act", request: "q1" });
  expect([told("remote_declined"), told("Export the ledger")]).toEqual([true, false]);
  expect([box()?.value, box()?.isConnected]).toEqual(["delete the old invo", true]);

  focused.mockReturnValue(false);
  emit("remote", { type: "run_task", text: "Export the ledger", mode: "act", request: "q2" });
  await expect.poll(() => told("Export the ledger")).toBe(true);
});
