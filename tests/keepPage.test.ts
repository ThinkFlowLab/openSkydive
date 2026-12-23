import { beforeEach, expect, it } from "vitest";
import { keepPage } from "../src/ui/keepPage";

beforeEach(() => {
  document.body.innerHTML = '<p id="words">An answer</p><textarea id="box"></textarea><input id="field"><button id="button">Stop</button>';
  getSelection()?.removeAllRanges();
});
keepPage(window);

const left = (event: Event, id = "box"): boolean => (document.getElementById(id)?.dispatchEvent(event), !event.defaultPrevented);
const key = (init: KeyboardEventInit): KeyboardEvent => new KeyboardEvent("keydown", { bubbles: true, cancelable: true, ...init });
const menu = (at: MouseEventInit = {}): MouseEvent => new MouseEvent("contextmenu", { bubbles: true, cancelable: true, ...at });

it.each([
  ["F5", { key: "F5", code: "F5" }],
  ["Ctrl+F5", { key: "F5", code: "F5", ctrlKey: true }],
  ["Shift+F5", { key: "F5", code: "F5", shiftKey: true }],
  ["the keyboard's own reload key", { key: "BrowserRefresh", code: "BrowserRefresh" }],
  ["Ctrl+R", { key: "r", code: "KeyR", ctrlKey: true }],
  ["Ctrl+Shift+R", { key: "R", code: "KeyR", ctrlKey: true, shiftKey: true }],
  ["Cmd+R", { key: "r", code: "KeyR", metaKey: true }],
  ["Ctrl+R on a Russian keyboard", { key: "к", code: "KeyR", ctrlKey: true }],
  ["Ctrl+R on a Dvorak keyboard", { key: "r", code: "KeyO", ctrlKey: true }],
])("keeps %s from loading the page again", (_name, init) => {
  expect(left(key(init))).toBe(false);
});

it.each([
  ["R typed", { key: "r", code: "KeyR" }],
  ["AltGr+R typed", { key: "®", code: "KeyR", ctrlKey: true, altKey: true }],
  ["copy", { key: "c", code: "KeyC", ctrlKey: true }],
  ["paste", { key: "v", code: "KeyV", metaKey: true }],
  ["select all", { key: "a", code: "KeyA", ctrlKey: true }],
  ["undo", { key: "z", code: "KeyZ", metaKey: true }],
])("leaves %s alone", (_name, init) => {
  expect(left(key(init))).toBe(true);
});

it("opens the menu where text can be edited or is selected, and nowhere else", () => {
  expect([left(menu(), "box"), left(menu(), "field")]).toEqual([true, true]);
  expect([left(menu(), "words"), left(menu(), "button")]).toEqual([false, false]);
  // jsdom has no layout: the selected words lie from 10 to 50 across and 20 to 30 down.
  Range.prototype.getClientRects = () => [new DOMRect(10, 20, 40, 10)] as unknown as DOMRectList;
  getSelection()?.selectAllChildren(document.getElementById("words") as HTMLElement);
  const at = (clientX: number, clientY: number): boolean => left(menu({ clientX, clientY }), "words");
  expect([at(10, 20), at(50, 30), at(30, 25)]).toEqual([true, true, true]);
  expect([at(9, 25), at(51, 25), at(30, 19), at(30, 31)]).toEqual([false, false, false, false]);
});
