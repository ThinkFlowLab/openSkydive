import { beforeEach, describe, expect, it } from "vitest";
import type { AgentCommand, AgentEvent } from "../src/core/protocol";
import { Controller } from "../src/ui/controller";
import { PanelKeys, type ShortcutSource } from "../src/ui/panelKeys";
import { defaultBindings, type Bindings } from "../src/core/shortcuts";

const HANDS: AgentEvent = { type: "paused", task: "t1", reason: "Paused: you used the mouse or keyboard", resumable: true };

/** The panel's keys on a real controller: the flags of each event are those of the keys held. */
describe("the pause shortcut, when a key of it was down before the task paused", () => {
  let now = 0;
  let sent: string[] = [];
  let deliver: (event: AgentEvent) => void;
  let keys: PanelKeys;
  let controller: Controller;
  const held = new Set<string>();

  const event = (code: string, repeat = false) => ({
    code, key: code.startsWith("Key") ? code.slice(3).toLowerCase() : code.replace(/Left|Right/, ""), keyCode: 0, isComposing: false, repeat,
    ctrlKey: held.has("ControlLeft") || held.has("ControlRight"), altKey: held.has("AltLeft"), shiftKey: false, metaKey: false,
    preventDefault: () => undefined,
  });
  const down = (code: string, repeat = false) => {
    held.add(code);
    keys.press(event(code, repeat), controller);
  };
  const up = (code: string) => {
    held.delete(code);
    keys.release(event(code));
  };
  const p = () => {
    down("KeyP");
    up("KeyP");
  };

  async function open(bound: Partial<Bindings> = {}) {
    const source: ShortcutSource = {
      platform: "linux", bindings: async () => ({ ...defaultBindings("linux"), ...bound }), showHints: async () => true,
    };
    keys = await PanelKeys.load(source);
  }

  beforeEach(async () => {
    now = 0;
    sent = [];
    held.clear();
    await open();
    let listener: (event: AgentEvent) => void = () => undefined;
    const transport = {
      send: (command: AgentCommand) => void sent.push(command.type),
      onEvent: (listen: (event: AgentEvent) => void) => {
        listener = listen;
        return () => undefined;
      },
    };
    deliver = (heard) => listener(heard);
    controller = new Controller({ transport, render: () => undefined, clock: () => now, newTaskId: () => "t1", openPane: () => undefined });
    controller.handle({ type: "open" });
    controller.handle({ type: "submit", text: "Export this report" });
    sent.length = 0;
  });

  it("still pauses however long after, and until that key is let go of", () => {
    down("ControlLeft");
    deliver(HANDS);
    now += 60_000;
    p();
    p();
    down("ControlLeft", true); // the system repeats a key held down
    p();
    expect(sent).toEqual(["pause", "pause", "pause"]);
    up("ControlLeft");
    down("ControlLeft");
    p();
    expect(sent.at(-1)).toBe("resume");
  });

  it("goes on with a shortcut pressed after the pause", () => {
    deliver(HANDS);
    now += 5_000;
    down("ControlLeft");
    p();
    expect(sent).toEqual(["resume"]);
  });

  it("does not go on with a key whose press the panel did not see", () => {
    deliver(HANDS);
    now += 5_000;
    down("ControlLeft");
    keys.forget(); // the panel lost the keyboard, and has it again
    p();
    down("ControlLeft", true);
    p();
    expect(sent).toEqual(["pause", "pause"]);
  });

  it("counts every key of the shortcut", async () => {
    await open({ pause: "Ctrl+Alt+P" });
    down("AltLeft");
    deliver(HANDS);
    now += 5_000;
    down("ControlLeft");
    p();
    expect(sent).toEqual(["pause"]);
  });

  it("counts a key held since an earlier pause, and either key of a pair", () => {
    deliver(HANDS);
    down("ControlLeft");
    controller.handle({ type: "resume" });
    deliver({ type: "resumed", task: "t1" });
    deliver(HANDS);
    now += 5_000;
    down("ControlRight");
    p();
    expect(sent).toEqual(["resume", "pause"]);
  });

  it("goes on at once after a pause by the shortcut itself", () => {
    down("ControlLeft");
    p();
    deliver({ ...HANDS, reason: "Paused" });
    p();
    expect(sent).toEqual(["pause", "resume"]);
  });
});
