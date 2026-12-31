import { beforeEach, expect, it, vi } from "vitest";
import { repositoryLink } from "../src/ui/starPrompt";
import { initialState, reduce, type OverlayState } from "../src/core/overlayState";
import { NO_KEY_LABELS } from "../src/core/shortcuts";
import { createView, PAGE_SEEING } from "../src/ui/view";

const root = document.createElement("div");
const openRepository = vi.fn(async () => {});
const bar = () => createView(root, () => {}, () => NO_KEY_LABELS, true, async () => [], PAGE_SEEING, openRepository);
const task = reduce(reduce(initialState(), { type: "ui/open" }), { type: "ui/submit", task: "t", text: "Save", at: 1 });
const real = reduce(task, { type: "task_model", task: "t", model: "local/test", brain: false });
const done = (state: OverlayState) => reduce(state, { type: "done", task: "t", summary: "Saved", steps: 1 });
const panel = (state: OverlayState) => reduce(state, { type: "ui/open" });
const button = (name: string) => [...root.querySelectorAll("button")].find((item) => item.textContent === name);
const star = "Star on GitHub";

function finish(show: ReturnType<typeof bar>, started: OverlayState) {
  show(started);
  show(panel(done(started)));
}

beforeEach(() => {
  document.body.replaceChildren(root);
  localStorage.clear();
  openRepository.mockClear();
});

it("counts real completions across launches and waits for an expanded result", () => {
  const show = bar();
  finish(show, task);
  finish(show, { ...real, fromAgent: true });
  finish(show, { ...real, mode: "dry" });
  show(real);
  show(reduce(real, { type: "failed", task: "t", reason: "Error", detail: "" }));
  finish(show, real);
  show(panel(done(real)));
  finish(show, real);
  expect(button(star)).toBeUndefined();
  const next = bar();
  next(real);
  next(done(real));
  expect(button(star)).toBeUndefined();
  next(panel(done(real)));
  next(panel(done(real)));
  expect(button(star)).toBeDefined();
  expect(root.querySelector("[data-part=answer]")?.textContent).toBe("Saved");
  next(real);
  expect(button(star)).toBeUndefined();
  finish(bar(), real);
  expect(button(star)).toBeUndefined();
});

it("neither counts a task that only answered nor asks after it", () => {
  const show = bar();
  const ended = panel(reduce(real, { type: "done", task: "t", summary: "Which report?", steps: 0, result: "answered" }));
  for (let n = 0; n < 4; n++) {
    show(real);
    show(ended);
  }
  expect(button(star)).toBeUndefined();
  finish(show, real);
  finish(show, real);
  expect(button(star)).toBeUndefined();
  finish(show, real);
  expect(button(star)).toBeDefined();
  show(real);
  show(ended);
  expect(button(star)).toBeUndefined();
});

it.each([star, "Already starred", "Hide"])("%s retires the request after a reload", async (label) => {
  const show = bar();
  for (let n = 0; n < 3; n++) finish(show, real);
  button(label)!.click();
  await Promise.resolve();
  expect(openRepository).toHaveBeenCalledTimes(Number(label === star));
  show(panel(done(real)));
  expect(button(star)).toBeUndefined();
  const reloaded = bar();
  for (let n = 0; n < 4; n++) finish(reloaded, real);
  expect(button(star)).toBeUndefined();
});

it("shows a browser error and lets the user retry", async () => {
  const show = bar();
  for (let n = 0; n < 3; n++) finish(show, real);
  openRepository.mockRejectedValueOnce(new Error("Cannot open GitHub"));
  button(star)!.click();
  await vi.waitFor(() => expect(root.textContent).toContain("Cannot open GitHub"));
  button(star)!.click();
  expect(openRepository).toHaveBeenCalledTimes(2);
});

it("leaves a dismissed or collapsed result alone on the next draw", () => {
  const show = bar();
  for (let n = 0; n < 3; n++) finish(show, real);
  expect(button(star)).toBeDefined();
  show(done(real));
  show(panel(done(real)));
  expect(button(star)).toBeUndefined();
});

it.each(["getItem", "setItem"] as const)("keeps results usable when storage fails on %s", (method) => {
  const show = bar();
  finish(show, real);
  finish(show, real);
  const warning = vi.spyOn(console, "warn").mockImplementation(() => {});
  const unavailable = vi.spyOn(Storage.prototype, method).mockImplementation(() => { throw new Error("blocked"); });
  try {
    finish(show, real);
    expect(root.textContent).toContain("Saved");
    expect(button(star)).toBeUndefined();
    expect(warning).toHaveBeenCalled();
  } finally {
    unavailable.mockRestore();
    warning.mockRestore();
  }
});

it("waits for a running task when a view first sees an old result", () => {
  const show = bar();
  show(panel(done(real)));
  expect(button(star)).toBeUndefined();
  show(initialState());
  show(panel(done(real)));
  expect(button(star)).toBeUndefined();
  for (let n = 0; n < 3; n++) finish(show, { ...real, mode: "background" });
  expect(button(star)).toBeDefined();
});

it("respects a Settings click between completion and opening the result", () => {
  const show = bar();
  finish(show, real);
  finish(show, real);
  show(real);
  show(done(real));
  repositoryLink(openRepository, "en").querySelector("button")!.click();
  show(panel(done(real)));
  expect(button(star)).toBeUndefined();
  finish(bar(), real);
  expect(button(star)).toBeUndefined();
});

it("skips the request when the first display cannot be saved", () => {
  const show = bar();
  finish(show, real);
  finish(show, real);
  show(real);
  show(done(real));
  const warning = vi.spyOn(console, "warn").mockImplementation(() => {});
  vi.spyOn(Storage.prototype, "setItem").mockImplementationOnce(() => { throw new Error("quota"); });
  try {
    show(panel(done(real)));
    expect(button(star)).toBeUndefined();
    expect(warning).toHaveBeenCalledOnce();
  } finally {
    vi.restoreAllMocks();
  }
});
