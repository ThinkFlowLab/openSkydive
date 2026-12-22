import { beforeEach, describe, expect, it } from "vitest";
import { initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import { createMascotView, poseFor } from "../src/ui/mascotView";

const state = (inputs: OverlayInput[]): OverlayState => inputs.reduce(reduce, initialState());
const started: OverlayInput[] = [{ type: "ui/open" }, { type: "ui/submit", task: "t1", text: "Export", at: 0 }];
const working: OverlayInput[] = [...started, { type: "step", task: "t1", n: 1, title: "Clicking Export", dry: false }];

describe("poseFor", () => {
  it.each([
    ["idle", initialState(), "sitting"],
    ["listening", state([{ type: "ui/open" }]), "peek"],
    ["thinking", state(started), "left"],
    ["working", state(working), "laptop"],
    ["paused", state([...working, { type: "paused", task: "t1", reason: "r", resumable: true }]), "hop"],
    ["asking", state([...working, { type: "confirm", task: "t1", id: "c", question: "Send?", allow: "Send" }]), "hop"],
    ["done", state([...working, { type: "done", task: "t1", summary: "ok", steps: 1 }]), "happy"],
    ["failed", state([...working, { type: "failed", task: "t1", reason: "no", detail: "" }]), "sleepy"],
  ] as const)("is %s → %s", (_name, s, pose) => {
    expect(poseFor(s)).toBe(pose);
  });
});

describe("createMascotView", () => {
  let root: HTMLElement;
  let clicks: number;
  let show: (state: OverlayState) => void;

  beforeEach(() => {
    document.body.innerHTML = '<div id="root"></div>';
    root = document.getElementById("root") as HTMLElement;
    clicks = 0;
    show = createMascotView(root, () => clicks++);
  });

  it("shows Glide in its pose", () => {
    show(state(working));
    expect(root.querySelector("img")?.getAttribute("src")).toBe("/mascot/glide-laptop.svg");
  });

  it("plays the crash again for each failure", () => {
    const failed = state([...working, { type: "failed", task: "t1", reason: "no", detail: "" }]);
    show(failed);
    show(failed);
    expect(root.querySelector("img")?.getAttribute("src")).toBe("/mascot/glide-sleepy.svg?crash=1");
    show(initialState());
    show(failed);
    expect(root.querySelector("img")?.getAttribute("src")).toBe("/mascot/glide-sleepy.svg?crash=2");
  });

  it("describes what is happening for screen readers", () => {
    show(state(working));
    expect(root.querySelector("button")?.getAttribute("aria-label")).toBe("openSkydive: Clicking Export");
  });

  it("says it is ready when idle", () => {
    show(initialState());
    expect(root.querySelector("button")?.getAttribute("aria-label")).toBe("openSkydive: ready. Click to open.");
  });

  it("shows only its pose, and leaves the words to the bar", () => {
    show(state(working));
    expect(root.textContent).toBe("");
  });

  it("opens the bar when clicked", () => {
    show(initialState());
    root.querySelector("button")?.click();
    expect(clicks).toBe(1);
  });
});
