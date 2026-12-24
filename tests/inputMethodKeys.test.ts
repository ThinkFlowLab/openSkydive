// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import type { Intent } from "../src/core/intent";
import { initialState, reduce, type OverlayInput } from "../src/core/overlayState";
import { defaultBindings, NO_KEY_LABELS } from "../src/core/shortcuts";
import { PanelKeys } from "../src/ui/panelKeys";
import { createView } from "../src/ui/view";

const PROMPT: OverlayInput[] = [{ type: "ui/open" }];
const WORKING: OverlayInput[] = [...PROMPT, { type: "ui/submit", task: "t1", text: "Export", at: 0 }, { type: "step", task: "t1", n: 1, title: "Open", dry: false }, { type: "ui/open" }];
const ASKING: OverlayInput[] = [...WORKING, { type: "confirm", task: "t1", id: "c1", question: "Send it?", allow: "Send" }, { type: "ui/partSeen", id: "c1", part: "question" }];

let page: AbortController;
let intents: Intent[];

/** The box and the panel's shortcuts, joined as `src/main.ts` joins them. */
async function panel(inputs: OverlayInput[]): Promise<HTMLTextAreaElement> {
  page?.abort();
  page = new AbortController();
  intents = [];
  const current = inputs.reduce(reduce, initialState());
  const emit = (intent: Intent) => void intents.push(intent);
  document.body.innerHTML = '<div id="root"></div>';
  createView(document.getElementById("root")!, emit, () => NO_KEY_LABELS, true, async () => [])(current);
  const keys = await PanelKeys.load({ platform: "windows", bindings: async () => defaultBindings("windows"), showHints: async () => false });
  window.addEventListener("keydown", (event) => keys.press(event, { pausedUnasked: null, current, handle: emit }), { signal: page.signal });
  return document.querySelector<HTMLTextAreaElement>("[data-part=input]")!;
}

function press(box: HTMLElement, key: KeyboardEventInit): KeyboardEvent {
  const event = new KeyboardEvent("keydown", { bubbles: true, cancelable: true, ...key });
  box.dispatchEvent(event);
  return event;
}

/** How each engine sends a key that the input method took, and one it left alone while words were being composed. */
const TAKEN = [
  ["WebKit, still composing", { keyCode: 229, isComposing: true }],
  ["WebKit, the composition just ended", { keyCode: 229, isComposing: false }],
  ["WebView2", { key: "Process", keyCode: 229, isComposing: true }],
] as const;

describe("a key the input method took", () => {
  let box: HTMLTextAreaElement;

  describe.each(TAKEN)("%s", (_, sent) => {
    beforeEach(async () => (box = await panel(PROMPT)));

    it.each(["Escape", "Enter"])("%s neither closes the panel nor sends the words", (code) => {
      const event = press(box, { key: code, code, ...sent });
      expect(intents).toEqual([]);
      expect(event.defaultPrevented).toBe(false);
    });

    it("is no shortcut while a task runs", async () => {
      const event = press(await panel(WORKING), { key: "p", code: "KeyP", ctrlKey: true, ...sent });
      expect(intents).toEqual([]);
      expect(event.defaultPrevented).toBe(false);
    });

    it.each(["Enter", "Backspace"])("Ctrl+%s answers no question", async (code) => {
      press(await panel(ASKING), { key: code, code, ctrlKey: true, ...sent });
      expect(intents).toEqual([]);
    });
  });
});

describe("a key the input method left alone while words are being composed", () => {
  it.each([
    ["Escape", 27, {}],
    ["Enter", 13, {}],
    ["Enter", 13, { ctrlKey: true }],
    ["Backspace", 8, { ctrlKey: true }],
  ])("%s (%i) with %o does nothing to the panel or its question", async (code, keyCode, mods) => {
    press(await panel(ASKING), { key: code, code, keyCode, isComposing: true, ...mods });
    expect(intents).toEqual([]);
  });

  it("still pauses the task with its shortcut", async () => {
    const event = press(await panel(WORKING), { key: "p", code: "KeyP", keyCode: 80, isComposing: true, ctrlKey: true });
    expect(intents).toEqual([{ type: "pause" }]);
    expect(event.defaultPrevented).toBe(true);
  });
});

describe("the same keys with nothing being composed", () => {
  it("keeps Redo and delete-word in the steering box while editing", async () => {
    const box = await panel(ASKING);
    box.value = "change the file";
    press(box, { key: "Backspace", code: "Backspace", ctrlKey: true });
    press(box, { key: "y", code: "KeyY", ctrlKey: true });
    expect(intents).toEqual([]);
  });

  it("Escape closes the panel, and the shortcuts answer a question", async () => {
    press(await panel(PROMPT), { key: "Escape", code: "Escape", keyCode: 27 });
    expect(intents).toEqual([{ type: "close" }]);
    press(await panel(ASKING), { key: "Enter", code: "Enter", keyCode: 13, ctrlKey: true });
    expect(intents).toContainEqual({ type: "answer", allow: true });
    press(await panel(ASKING), { key: "Backspace", code: "Backspace", keyCode: 8, ctrlKey: true });
    expect(intents).toEqual([{ type: "answer", allow: false }]);
  });
});
