import { expect, it } from "vitest";

type Handler = (message: { payload: unknown }) => void;

/** The desktop core as the bar's page sees it: commands answered from a table, and events the test sends. */
function fakeCore(answers: Record<string, unknown>) {
  const callbacks: Handler[] = [];
  const listeners = new Map<string, Handler>();
  /** What the page listened for each time it said that it listens. */
  const heardBy: string[][] = [];
  const invoke = async (command: string, args?: { event?: string; handler?: number }): Promise<unknown> => {
    if (command === "plugin:event|listen") {
      // Real Tauri registers listeners over async IPC; delay "shortcut" so bar_listening waits only if it is in the barrier.
      if (args?.event === "shortcut") await new Promise<void>((resolve) => setTimeout(resolve, 0));
      listeners.set(args?.event ?? "", callbacks[args?.handler ?? 0] as Handler);
    }
    if (command === "bar_listening") heardBy.push([...listeners.keys()]);
    const answer = answers[command] ?? null;
    if (command === "unread_settings") answers[command] = null;
    return answer;
  };
  const transformCallback = (handler: Handler): number => callbacks.push(handler) - 1;
  Object.assign(window, { __TAURI_INTERNALS__: { invoke, transformCallback } });
  return { answers, heardBy, emit: (event: string, payload: unknown) => listeners.get(event)?.({ payload }) };
}

const text = (part: string): string | undefined => document.querySelector(`[data-part=${part}]`)?.textContent ?? undefined;

it("asks the core about the settings file, says when it listens, and shows a task that runs already", async () => {
  document.body.innerHTML = '<div id="root"></div>';
  Object.assign(globalThis, { ResizeObserver: class { observe(): void {} } });
  const settings = { micOn: false, privateMode: true, privateApp: null, language: "auto" };
  const core = fakeCore({
    platform: "mac",
    get_bindings: {},
    voice_status: { available: false, reason: null },
    get_settings: settings,
    unread_settings: "A copy is kept.",
  });
  await import("../src/main");
  await expect.poll(() => text("meta")).toBe("A copy is kept.");
  expect(text("title")).toBe("Your settings could not be read");
  core.answers["unread_settings"] = "Your last change replaced it.";
  core.emit("settings-changed", settings);
  await expect.poll(() => text("meta")).toBe("Your last change replaced it.");
  await expect.poll(() => core.heardBy).toHaveLength(1);
  expect(core.heardBy[0]).toEqual(expect.arrayContaining(["remote", "live-task", "agent-event", "open-bar", "shortcut"]));
  core.emit("live-task", { command: { task: "t1", text: "Export", mode: "act" }, fromAgent: false, elapsedMs: 0, events: [] });
  expect(document.getElementById("root")?.dataset["phase"]).toBe("thinking");
  expect(document.querySelector('#root [aria-label="Stop"], #root button')).not.toBeNull();
  // The app started again: its bar opens, and one that is open does not close.
  const collapse = (): Element | null => document.querySelector('#root [aria-label^="Collapse"]');
  expect(collapse()).toBeNull();
  for (let start = 0; start < 2; start++) {
    core.emit("open-bar", null);
    expect(collapse()).not.toBeNull();
  }
});
