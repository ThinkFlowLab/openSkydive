import { beforeEach, describe, expect, it } from "vitest";
import { canAllow, takesDictation } from "../src/core/overlayState";
import { routeShortcut } from "../src/core/shortcutRouter";
import { WholeBar } from "./wholeBar";

const AREA = "data:image/png;base64,iVBORw0KGgo=";
const GUIDE = { type: "guide", task: "t1", n: 1, total: 2, title: "Click", shape: "none", x: 0, y: 0, w: 0, h: 0, label: "" };
const KEPT = { defaultView: "pill" } as const;
let bar: WholeBar;
beforeEach(() => {
  localStorage.clear();
  bar = new WholeBar();
});
const asks = (more: object = {}): void => bar.says({ type: "confirm", task: "t1", id: "c1", question: "Send it?", allow: "Send", ...more });
const arrows = (): HTMLElement[] => [...bar.root.querySelectorAll<HTMLElement>(".fold")].filter((each) => each.closest("[hidden]") === null);
const link = (): HTMLElement => bar.part("[data-part=new-task]")!;
const button = (label: string): HTMLElement | null =>
  [...bar.root.querySelectorAll("button")].find((each) => each.closest("[hidden]") === null && [each.getAttribute("aria-label"), each.textContent].includes(label)) ?? null;

/** Every small bar there is, and whether a task runs in it. */
const SMALL: [name: string, runs: boolean, make: () => void][] = [
  ["thinking", true, () => bar.do({ type: "open" }, { type: "submit", text: "Export" })],
  ["working", true, () => bar.run()],
  ["background", true, () => { bar.do({ type: "setMode", mode: "background" }); bar.run(); }],
  ["paused", true, () => { bar.run(); bar.pause(); }],
  ["question", true, () => { bar.run(); asks(); }],
  ["picture question", true, () => { bar.run(); asks({ preview: AREA }); }],
  ["guide", true, () => { bar.run(); bar.says(GUIDE); }],
  ["done", false, () => { bar.run(); bar.done(); }],
  ["done, folded", false, () => { bar.run(); bar.done(); bar.apply({ type: "ui/settle" }); }],
  ["failed", false, () => { bar.run(); bar.fail(); }],
  ["stopped", false, () => { bar.run(); bar.do({ type: "stop" }); }],
  ["stopped, folded", false, () => { bar.run(); bar.do({ type: "stop" }); bar.apply({ type: "ui/settle" }); }],
  ["settings warning", false, () => bar.apply({ type: "ui/settingsUnread", detail: "Line 3" })],
];

describe.each(SMALL)("the small bar: %s", (_, runs, make) => {
  it("ends in one arrow, which opens the large bar and, as the key does, puts it back", () => {
    const seen = (press: () => void): unknown[] => {
      bar = new WholeBar();
      make();
      const sent = bar.sent.length;
      expect(bar.state.view).toBe("pill");
      expect([arrows().length, [...bar.root.querySelectorAll(".pill button")].at(-1)]).toEqual([1, arrows()[0]]);
      press();
      const { phase, view, focused, turns, draft } = bar.state;
      expect([view, arrows().length]).toEqual(["panel", 1]);
      press();
      expect([bar.state.view, bar.state.phase === "idle", bar.sent.length]).toEqual(["pill", !runs, sent]);
      return [phase, view, focused, turns, draft, bar.state.phase];
    };
    expect(seen(() => arrows()[0]!.click())).toEqual(seen(() => bar.controller.toggle()));
  });

  it("opens with a click on its words", () => {
    make();
    bar.root.querySelector<HTMLElement>(".pill .title")!.click();
    expect(bar.state.view).toBe("panel");
  });
});

it("opens with a press on its words whose click goes to the whole bar, as after a pointer capture", () => {
  bar.run();
  bar.root.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  expect(bar.state.view).toBe("pill");
  bar.root.querySelector(".pill .title")!.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
  bar.root.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  expect(bar.state.view).toBe("panel");
});

it("offers no arrow and takes no click while the agent's own clicks pass through the bar", () => {
  bar.run();
  bar.says({ type: "hands", task: "t1", state: "busy", agreement: "a1" });
  bar.root.querySelector<HTMLElement>(".pill .title")!.click();
  expect([arrows(), bar.state.view]).toEqual([[], "pill"]);
});

describe("a question", () => {
  it.each([["a picture", { preview: AREA }], ["a command", { whole: true }]])("with %s waits in the small bar, is allowed only in the large one, and leaves it small", (_, more) => {
    bar.run();
    asks(more);
    expect([bar.state.view, bar.part("[data-part=title]")?.textContent, canAllow(bar.state), routeShortcut("allow", bar.state)]).toEqual(["pill", "Needs your OK", false, null]);
    bar.do({ type: "answer", allow: true });
    expect(bar.sent.at(-1)?.type).toBe("start");
    const words = [...bar.root.querySelectorAll(".pill .btn-label")].map((each) => each.textContent);
    expect(words.slice(0, 2)).toEqual(["Review", "Skip"]);
    bar.do({ type: "open" });
    expect(canAllow(bar.state)).toBe(false);
    if ("preview" in more) bar.do({ type: "picture", id: "c1", shown: true }, { type: "seen", id: "c1", part: "picture" });
    bar.do({ type: "seen", id: "c1", part: "question" });
    expect(canAllow(bar.state)).toBe(true);
    bar.do({ type: "answer", allow: true });
    expect([bar.sent.at(-1), bar.state.view]).toMatchObject([{ type: "answer", allow: true }, "pill"]);
  });

  it("too long for the small bar stays small, and is allowed only in the large one", () => {
    bar.run();
    asks();
    bar.do({ type: "tallQuestion", id: "c1" });
    expect([bar.state.view, bar.part("[data-part=title]")?.textContent, canAllow(bar.state)]).toEqual(["pill", "Needs your OK", false]);
  });

  it.each([["answered", () => bar.do({ type: "answer", allow: false })], ["given up", () => bar.says({ type: "thinking", task: "t1" })]])("opened for it and then %s leaves a small bar that the key opens at once", (_, ends) => {
    bar.run();
    asks({ whole: true });
    bar.controller.toggle();
    ends();
    expect([bar.state.view, bar.state.focused]).toEqual(["pill", false]);
    bar.controller.toggle();
    expect(bar.state.view).toBe("panel");
  });

  it("leaves a large bar large", () => {
    bar.run();
    bar.do({ type: "open" });
    asks({ whole: true });
    bar.do({ type: "seen", id: "c1", part: "question" }, { type: "answer", allow: true });
    expect(bar.state.view).toBe("panel");
  });

  it("answered too early by voice opens, so that the person sees what is left", () => {
    bar.do({ type: "open" });
    bar.cloudVoice();
    bar.run();
    asks({ whole: true });
    bar.says({ type: "voice_answer", task: "t1", id: "c1", allow: true });
    expect([bar.state.view, bar.state.phase]).toEqual(["panel", "confirm"]);
  });
});

it("grows for nothing the agent sends", () => {
  bar.run();
  for (const line of [{ type: "thinking" }, { type: "confirm", id: "c1", question: "q ".repeat(400), allow: "A" }, { type: "step", n: 2, title: "x", dry: false }, { type: "paused", reason: "Paused", resumable: true }, { type: "resumed" }, { ...GUIDE }, { type: "done", summary: "ok", steps: 1 }]) {
    bar.says({ task: "t1", ...line });
    expect([line.type, bar.state.view]).toEqual([line.type, "pill"]);
  }
});

it("keeps typed words, the task and the settings warning when it is put away", async () => {
  bar.do({ type: "open" }, { type: "typed", text: "half a" }, { type: "close" }, { type: "open" });
  expect(bar.box.value).toBe("half a");
  let told: string | null = "Line 3";
  bar = new WholeBar({}, { unreadSettings: async () => { const line = told; told = null; return line; } });
  await bar.controller.tellUnreadSettings();
  bar.controller.toggle();
  bar.controller.toggle();
  await expect.poll(() => [bar.state.phase, bar.state.view]).toEqual(["failed", "pill"]);
  bar.do({ type: "dismiss" });
  await Promise.resolve();
  expect(bar.state.phase).toBe("idle");
});

describe("Follow up and New task", () => {
  it.each([["Done", () => bar.done()], ["Failed", () => bar.fail()]])("switch both ways after a task that is %s, and typed words stay", (word, ends) => {
    bar.run("Export");
    ends();
    bar.do({ type: "open" }, { type: "typed", text: "mail it" });
    const line = (): unknown[] => [bar.part("[data-part=status]")?.textContent, bar.part("[data-part=following]")?.textContent, link().textContent, bar.box.value];
    expect(line()).toEqual([word, "↳ Export", "New task", "mail it"]);
    link().click();
    expect(line()).toEqual([word, "Export", "↪ Follow up", "mail it"]);
    link().click();
    expect(line()).toEqual([word, "↳ Export", "New task", "mail it"]);
    bar.do({ type: "submit", text: "mail it" });
    expect(bar.sent.at(-1)).toMatchObject({ type: "follow_up", text: "mail it", previous_request: "Export" });
  });

  it("send a new task without a word of the last one", () => {
    bar.run("Export");
    bar.done();
    bar.do({ type: "open" });
    link().click();
    bar.do({ type: "submit", text: "Open Notes" });
    expect([bar.sent.at(-1)?.type, JSON.stringify(bar.sent.at(-1)).includes("Export")]).toEqual(["start", false]);
  });

  it("start with a new task after a stop, and go on from the stopped one only when asked", () => {
    bar.run("Export");
    bar.do({ type: "stop" }, { type: "open" }, { type: "typed", text: "as png" });
    expect([bar.part("[data-part=status]")?.textContent, bar.part("[data-part=following]")?.textContent, link().textContent, bar.state.turns]).toEqual(["Stopped", "Export", "↪ Follow up", []]);
    link().click();
    expect([link().textContent, bar.box.value]).toEqual(["New task", "as png"]);
    bar.do({ type: "submit", text: "as png" });
    expect(bar.sent.at(-1)).toMatchObject({ type: "follow_up", previous_request: "Export", previous_summary: "Stopped" });
    expect(bar.state.fromAgent).toBe(false);
  });
});

it("shows the microphone that listens before the cross and the arrow", () => {
  bar.run();
  bar.done();
  bar.do({ type: "listen" });
  expect([...bar.root.querySelectorAll(".pill button")].map((each) => each.getAttribute("aria-label"))).toEqual(["Stop listening", "Dismiss", "Expand"]);
});

it("starts no listening after the end of a task whose bar was opened and put back", () => {
  bar.run();
  bar.do({ type: "open" }, { type: "close" });
  bar.done();
  expect([bar.state.micOn, takesDictation(bar.state)]).toEqual([true, false]);
});

it.each([["small", false], ["large", true]])("goes on from the last request of a conversation from the %s bar, which opening again does not do by itself", (_, large) => {
  bar.run("Export");
  bar.done();
  bar.do({ type: "open" }, { type: "submit", text: "Mail it" });
  bar.says({ type: "step", task: "t1", n: 1, title: "Mailing", dry: false });
  bar.do({ type: "stop" });
  if (large) {
    bar.do({ type: "open" }, { type: "open" });
    expect([bar.part("[data-part=following]")?.textContent, bar.state.turns]).toEqual(["Mail it", []]);
  }
  button("Resume")!.click();
  expect([bar.sent.at(-1), bar.state.request]).toMatchObject([{ type: "follow_up", previous_request: "Mail it" }, "Mail it"]);
});

describe("Resume after Stop", () => {
  it.each([["small", false], ["large", true]])("goes on with the task from the %s bar, and Stop has ended the run at once", (_, large) => {
    bar.run("Export");
    bar.do({ type: "stop" });
    expect(bar.sent.at(-1)).toMatchObject({ type: "stop", task: "t1" });
    if (large) bar.do({ type: "open" });
    const before = bar.sent.length;
    button("Resume")!.click();
    expect(bar.sent.slice(before)).toMatchObject([{ type: "set_mode", mode: "act" }, { type: "follow_up", task: "t2", previous_request: "Export", previous_summary: "Stopped" }]);
    expect(bar.sent.at(-1)).toMatchObject({ text: expect.stringContaining("Go on from where you stopped") });
    expect([bar.state.phase, bar.state.view, bar.state.request, bar.state.fromAgent]).toEqual(["thinking", "pill", "Export", false]);
  });

  it("gives way to the words the person types, which start a task", () => {
    bar.run("Export");
    bar.do({ type: "stop" }, { type: "open" });
    expect(button("Resume")).not.toBeNull();
    bar.do({ type: "typed", text: "Open Notes" });
    expect(button("Resume")).toBeNull();
  });

  it("is for a stopped task only, and not for one another agent asked for", () => {
    bar.run();
    bar.fail();
    bar.do({ type: "open" });
    link().click();
    expect(button("Resume")).toBeNull();
    bar = new WholeBar();
    bar.do({ type: "open", remote: true }, { type: "submit", text: "Export", remote: "r1" });
    expect([bar.state.phase, bar.state.fromAgent]).toEqual(["thinking", true]);
    bar.do({ type: "stop" });
    expect(button("Resume")).toBeNull();
    const before = bar.sent.length;
    bar.do({ type: "resume" });
    expect(bar.sent.length).toBe(before);
  });

  const last = (): unknown => bar.sent.at(-1);
  const modes = (): unknown[] => bar.sent.flatMap((line) => (line.type === "set_mode" ? [line.mode] : []));

  it("asks the same of the agent when it fails and is tried again, with what was changed since", () => {
    bar.run("Email the invoices");
    bar.do({ type: "stop" }, { type: "resume" });
    bar.do({ type: "open" }, { type: "submit", text: "only the paid ones" });
    for (const state of ["taken", "read"]) bar.says({ type: "steer", task: bar.state.task, state });
    bar.fail();
    bar.do({ type: "retry" });
    expect(last()).toMatchObject({ type: "follow_up", previous_request: "Email the invoices", text: expect.stringMatching(/^Go on from where you stopped[^]*only the paid ones$/) });
    expect(bar.state.request).toBe("Email the invoices\n\nChanged while it ran: only the paid ones");
    bar.fail();
    bar.do({ type: "retry" });
    expect(last()).toMatchObject({ text: expect.stringContaining("Go on from where you stopped") });
  });

  it("held back by Private mode, goes on once an app is picked", () => {
    bar.run("Email the invoices");
    bar.do({ type: "stop" }, { type: "setPreferences", chosen: { ...KEPT, sharing: { kind: "unpicked" } } }, { type: "resume" });
    expect([bar.state.phase, bar.state.request, bar.sent.at(-1)?.type]).toEqual(["failed", "Email the invoices", "stop"]);
    bar.do({ type: "setPreferences", chosen: { ...KEPT, sharing: { kind: "app", app: "Mail" } } }, { type: "retry" });
    expect(last()).toMatchObject({ text: expect.stringContaining("Go on from where you stopped") });
  });

  it("goes on in the mode the task ran in, unless the person has picked another since", () => {
    const real = (): void => {
      bar = new WholeBar({ mode: "dry" });
      bar.run();
      bar.done();
      bar.do({ type: "runForReal" }, { type: "stop" });
    };
    real();
    expect([button("Resume"), button("Resume in Act")?.title]).toEqual([null, "Resume in Act: Goes on from where it was."]);
    bar.do({ type: "open" });
    button("Resume in Act")!.click();
    expect([modes(), bar.state.mode]).toEqual([["act"], "dry"]);
    real();
    bar.do({ type: "open" }, { type: "setMode", mode: "guide" }, { type: "resume" });
    expect(modes()).toEqual(["guide"]);
    bar = new WholeBar();
    bar.run();
    bar.do({ type: "stop" }, { type: "setMode", mode: "dry" }, { type: "resume" });
    expect(modes()).toEqual(["dry"]);
  });
});

it("keeps another agent's conversation that agent's through New task and Follow up", () => {
  bar.do({ type: "open", remote: true }, { type: "submit", text: "Export", remote: "r1" });
  bar.done();
  bar.do({ type: "open" });
  link().click();
  expect(bar.state.fromAgent).toBe(false);
  link().click();
  bar.do({ type: "submit", text: "mail it" });
  expect(bar.state.fromAgent).toBe(true);
  bar.do({ type: "stop" });
  expect(button("Resume")).toBeNull();
});
