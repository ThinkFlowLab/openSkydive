import { expect, it, vi } from "vitest";
import { initialState, reduce, type OverlayInput, type OverlayState } from "../src/core/overlayState";
import { FirstUse } from "../src/ui/firstUse";

const memory = () => {
  const kept = new Map<string, string>();
  return { getItem: (key: string) => kept.get(key) ?? null, setItem: (key: string, value: string) => void kept.set(key, value) };
};
const over = (end: OverlayInput, more: { fromAgent?: boolean } = {}): OverlayState =>
  ([{ type: "ui/open" }, { type: "ui/submit", task: "t1", text: "Export", at: 0, ...more }, end] as OverlayInput[]).reduce(reduce, initialState());
const done: OverlayInput = { type: "done", task: "t1", summary: "Saved", steps: 1 };

it("ends with the first task of the person's that is done, also after a restart", () => {
  const storage = memory();
  const first = new FirstUse(storage);
  first.update(over({ type: "failed", task: "t1", reason: "No", detail: "" }));
  expect(first.now).toBe(true);
  first.update(over(done));
  expect([first.now, new FirstUse(storage).now]).toEqual([false, false]);
});

it.each<[string, OverlayState]>([["another agent's task", over(done, { fromAgent: true })], ["the demo", { ...over(done), demo: true }]])("goes on after %s", (_, state) => {
  const first = new FirstUse(memory());
  first.update(state);
  expect(first.now).toBe(true);
});

it("goes on after a task that only answered", () => {
  const first = new FirstUse(memory());
  first.update(over({ type: "done", task: "t1", summary: "Which report?", steps: 0, result: "answered" }));
  expect(first.now).toBe(true);
});

it("shows the examples when nothing can be read or saved", () => {
  const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
  const refuse = (): never => { throw new Error("denied"); };
  const first = new FirstUse({ getItem: refuse, setItem: refuse });
  expect(first.now).toBe(true);
  first.update(over(done));
  expect(first.now).toBe(false);
  expect(warn).toHaveBeenCalledTimes(2);
  warn.mockRestore();
});
