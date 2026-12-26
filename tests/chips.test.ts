import { beforeEach, expect, it, vi } from "vitest";
import { attachChips, chipSpot, createChipView, nameButtons, pageChip, shellChip, type Chip } from "../src/ui/chips";

let root: HTMLElement;
let shown: (Chip | null)[];
const at = (left: number, top: number, width: number, height: number) => (): DOMRect => new DOMRect(left, top, width, height);
const drawer = { measure: () => ({ width: 90, height: 24 }), show: (chip: Chip | null) => void shown.push(chip) };
const over = (node: Element): void => void node.dispatchEvent(new MouseEvent("pointerover", { bubbles: true }));

beforeEach(() => {
  document.body.innerHTML = '<div id="root"><div class="glass pill"><span class="title" title="All of it">Working</span><button data-chip="Stop · Esc Esc" title="Stop: Ends the task"><svg></svg></button></div></div>';
  root = document.getElementById("root") as HTMLElement;
  root.getBoundingClientRect = at(10, 10, 400, 48);
  root.querySelector("button")!.getBoundingClientRect = at(330, 18, 32, 32);
  shown = [];
  attachChips(root, drawer);
});

it("names the button under the pointer in a chip below it, from the bar's corner", () => {
  over(root.querySelector("svg")!);
  expect(shown).toEqual([{ text: "Stop · Esc Esc", x: 291, y: 46, width: 90, height: 24 }]);
});

it("takes the longer tooltip away while the chip is there, and gives it back", () => {
  const stop = root.querySelector("button")!;
  over(stop);
  expect(stop.hasAttribute("title")).toBe(false);
  over(root.querySelector(".title")!);
  expect([stop.title, root.querySelector<HTMLElement>(".title")!.title, shown.at(-1)]).toEqual(["Stop: Ends the task", "All of it", null]);
});

it("draws a chip once while the pointer moves within its button, and again with its new words", () => {
  const stop = root.querySelector("button")!;
  over(stop);
  over(root.querySelector("svg")!);
  expect(shown.length).toBe(1);
  stop.dataset["chip"] = "Resume";
  over(stop);
  expect(shown.at(-1)?.text).toBe("Resume");
});

it.each(["pointerleave", "pointerdown"])("goes at %s", (event) => {
  over(root.querySelector("button")!);
  root.dispatchEvent(new MouseEvent(event));
  expect(shown.at(-1)).toBeNull();
});

it("stays away after a press on its button, and is taken from where the app says the pointer is", () => {
  const stop = root.querySelector("button")!;
  shown = [];
  const pointed = attachChips(root, drawer);
  pointed(stop);
  expect(shown.at(-1)?.text).toBe("Stop · Esc Esc");
  root.dispatchEvent(new MouseEvent("pointerdown"));
  const count = shown.length;
  pointed(stop);
  expect([shown.length, shown.at(-1)]).toEqual([count, null]);
  pointed(null);
  pointed(stop);
  expect(shown.at(-1)?.text).toBe("Stop · Esc Esc");
});

it("goes when its button does", async () => {
  over(root.querySelector("button")!);
  await Promise.resolve(); // what taking its tooltip changed is dealt with
  root.querySelector("button")!.remove();
  await vi.waitFor(() => expect(shown.at(-1)).toBeNull());
});

it("takes away a tooltip that the bar gives the button meanwhile, and gives that one back", async () => {
  const stop = root.querySelector("button")!;
  over(stop);
  stop.title = "Stop: Newer";
  await vi.waitFor(() => expect(stop.hasAttribute("title")).toBe(false));
  expect(shown.at(-1)?.text).toBe("Stop · Esc Esc");
  over(root.querySelector(".title")!);
  expect(stop.title).toBe("Stop: Newer");
});

it("goes when its button is hidden", async () => {
  over(root.querySelector("button")!);
  root.querySelector("button")!.hidden = true;
  await vi.waitFor(() => expect(shown.at(-1)).toBeNull());
});

it("is drawn in the page of the preview, and seen only while it has a place", () => {
  const { show, measure } = pageChip(document.body);
  const node = document.querySelector<HTMLElement>("[role=tooltip]")!;
  expect([measure("Stop"), node.textContent, node.style.visibility, node.style.position]).toEqual([{ width: 0, height: 0 }, "Stop", "hidden", "fixed"]);
  show({ text: "Run", x: 4, y: 5 });
  expect([node.textContent, node.style.left, node.style.top, node.style.visibility]).toEqual(["Run", "4px", "5px", "visible"]);
  show(null);
  expect([node.style.visibility, node.style.position]).toEqual(["hidden", "fixed"]);
});

it("has a window of its own in the app, whose page shows the name it is told", () => {
  const calls: unknown[] = [];
  const { show, measure } = shellChip(document.body, { invoke: async (...call) => void calls.push(call) });
  const chip = { text: "Run", x: 4, y: 5, width: 1, height: 1 };
  measure("Run");
  show(chip);
  show(null);
  expect(calls).toEqual([["show_chip", { chip }], ["hide_chip"]]);
  expect(document.querySelector<HTMLElement>("[role=tooltip]")!.style.visibility).toBe("hidden");
  document.body.replaceChildren();
  createChipView(document.body)("Stop");
  const node = document.querySelector<HTMLElement>("[role=tooltip]")!;
  expect([node.textContent, node.style.left, node.style.top, node.style.visibility]).toEqual(["Stop", "14px", "14px", "visible"]);
});

it.each([["mac", ["show_chip", "hide_chip"]], ["windows", ["show_chip", "hide_chip"]], ["linux", []]])("follows the pointer that the app reports, on %s", (platform, expected) => {
  const calls: string[] = [];
  document.elementFromPoint = (x) => (x === 330 ? root.querySelector("svg") : root);
  let told: (at: [number, number] | null) => void = () => {};
  nameButtons(root, platform, { invoke: async (command) => void calls.push(command) }, (hear) => (told = hear));
  told([330, 20]);
  told(null);
  expect(calls).toEqual(expected);
});

it("says nothing about changes and presses while the pointer is on no button", async () => {
  root.dispatchEvent(new MouseEvent("pointerdown"));
  root.querySelector("button")!.remove();
  await new Promise((resolve) => setTimeout(resolve));
  expect(shown).toEqual([]);
});

it.each([
  ["under a button in the middle", { left: 100, top: 8, width: 32, height: 32 }, "below", { x: 71, y: 46 }],
  ["inside the bar's right end", { left: 380, top: 8, width: 32, height: 32 }, "below", { x: 330, y: 46 }],
  ["inside its left end", { left: 0, top: 8, width: 32, height: 32 }, "below", { x: 0, y: 46 }],
  ["under the whole bar for a small sign in a bar of one line", { left: 300, top: 17, width: 14, height: 14 }, "under", { x: 262, y: 88 }],
  ["right of the bar for an arrow that has buttons below it", { left: 380, top: 8, width: 34, height: 34 }, "beside", { x: 426, y: 13 }],
] as const)("is %s", (_, button, side, spot) => {
  expect(chipSpot(button, { width: 90, height: 24 }, { width: 420, height: 90 }, side)).toEqual(spot);
});

it.each([
  ['<div class="panel"><button class="fold" data-chip="Collapse"></button></div>', "x", 406],
  ['<div class="pill" data-full="true"><button class="fold" data-chip="Expand"></button></div>', "x", 406],
  ['<div class="pill"><button class="fold" data-chip="Expand"></button></div>', "y", 46],
  ['<div class="panel"><button data-chip="Stop"></button></div>', "y", -4],
] as const)("never lies over the next button to press: %s", (html, axis, expected) => {
  root.innerHTML = html;
  over(root.querySelector("button")!);
  expect(shown.at(-1)?.[axis]).toBe(expected);
});
