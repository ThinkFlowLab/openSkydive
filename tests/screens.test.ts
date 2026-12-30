import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LOCALES } from "../src/i18n";
import { farthest, keyApart, NOW, overruns, SCREENS, visible, type Screen, type Tag, stopGone, tooThick, unseenRows, watchStop } from "./screens";

const OTHERS = LOCALES.map(([tag]) => tag).filter((tag) => tag !== "en");

beforeEach(() => {
  localStorage.clear();
  vi.useFakeTimers({ toFake: ["Date"], now: NOW });
  Element.prototype.scrollIntoView = () => {}; // jsdom has no layout, so it has none
});
afterEach(() => vi.useRealTimers());

async function drawn(draw: Screen, tag: Tag): Promise<string[]> {
  const root = document.createElement("main");
  document.body.replaceChildren(root);
  localStorage.clear();
  await draw(root, tag);
  return visible(root).flatMap((text) => text.split("\n"));
}

/** `all` without one of each line in `gone`. */
function without(all: string[], gone: string[]): string[] {
  const left = [...gone];
  return all.filter((line) => {
    const at = left.indexOf(line);
    if (at >= 0) left.splice(at, 1);
    return at < 0;
  });
}

/** A screen as its lines or as what changed since the screen before, whichever is shorter to read. */
function told(now: string[], before: string[]): string {
  const changes = [...without(before, now).map((line) => `- ${line}`), ...without(now, before).map((line) => `+ ${line}`)];
  return (changes.length < now.length ? ["(as before, but)", ...changes] : now).join("\n");
}

/** Every screen of one part in this language, as text to read through. */
async function toldIn(tag: Tag, screens: [string, Screen][]): Promise<string> {
  let before: string[] = [];
  const all: string[] = [];
  for (const [name, draw] of screens) {
    const now = await drawn(draw, tag);
    expect(now, name).not.toEqual([]);
    expect(now.filter((line) => /\{\w+\}/.test(line)), name).toEqual([]);
    all.push(`## ${name}\n${told(now, before)}`);
    before = now;
  }
  return `${all.join("\n\n")}\n`;
}

describe.each(Object.entries(SCREENS))("what every screen says: %s", (part, screens) => {
  it("has another name for each screen", () => {
    const names = screens.map(([name]) => name);
    expect(names.filter((name, at) => names.indexOf(name) !== at)).toEqual([]);
  });

  it("is what it said before, in English", async () => {
    await expect(await toldIn("en", screens)).toMatchFileSnapshot(`__snapshots__/${part}.en.txt`);
  }, 30_000);

  it("offers Stop wherever a task runs", async () => {
    const gone: string[] = [];
    for (const [name, draw] of screens) {
      const root = document.createElement("main");
      document.body.replaceChildren(root);
      await draw(root, "en");
      const buttons = [...root.querySelectorAll<HTMLElement>("button")].filter((each) => each.closest("[hidden]") === null);
      if (stopGone(name, root, buttons, "en")) gone.push(name);
    }
    expect(gone).toEqual([]);
  }, 30_000);

  // SCREENS_TO=<folder> also writes them there, for a translator to read.
  it.each(OTHERS)("has every value filled in, in %s", async (tag) => {
    const text = await toldIn(tag, screens);
    const folder = process.env["SCREENS_TO"];
    if (folder) writeFileSync(join(folder, `${part}.${tag}.txt`), text);
  }, 30_000);
});

describe("words that leave their box", () => {
  const box = { left: 100, right: 200 };
  const block = (scrollWidth: number, clientWidth = 100) => ({ clientWidth, scrollWidth });
  it.each([
    ["inside", [{ left: 100, right: 200 }], block(150), false],
    ["a pixel past on both sides", [{ left: 99, right: 201 }], block(101), false],
    ["past the right end", [{ left: 100, right: 150 }, { left: 150, right: 201.5 }], block(102), true],
    ["past it only by the space of a wrapped line", [{ left: 150, right: 203 }], block(100), false],
    ["past the left end, which nothing scrolls to", [{ left: 98.5, right: 150 }], block(100), true],
    ["past the right end of text in a line", [{ left: 150, right: 203 }], block(0, 0), true],
    ["past the right end of a box one pixel wide", [{ left: 150, right: 203 }], block(1, 1), false],
  ])("%s", (_, words, sizes, expected) => {
    expect(overruns(words, box, sizes)).toBe(expected);
  });

  it("says by how much, on the worse side", () => {
    expect(farthest([{ left: 90, right: 150 }, { left: 150, right: 203 }], box)).toBe(10);
    expect(farthest([{ left: 98, right: 150 }, { left: 150, right: 207 }], box)).toBe(7);
    expect(farthest([{ left: 110, right: 150 }], box)).toBe(0);
  });
});

it("finds an icon whose line grew with it, and none whose line keeps its width", () => {
  const thick = (strokeWidth: string, vectorEffect: string) => [12, 15, 21].map((width) => tooThick({ strokeWidth, vectorEffect }, width));
  expect(thick("1.6px", "none")).toEqual([false, true, true]);
  expect(thick("1.7px", "non-scaling-stroke")).toEqual([false, false, false]);
  expect(thick("1.8px", "non-scaling-stroke")).toEqual([false, false, false]);
  expect(thick("1.9px", "non-scaling-stroke")).toEqual([true, true, true]);
});

it("tells of a Stop that is elsewhere on the bar than before, and of nothing else", () => {
  const at = (left: number, top: number): DOMRect => ({ left, top }) as DOMRect;
  const bar = document.createElement("div");
  const stop = document.createElement("button");
  stop.dataset["intent"] = "stop";
  const other = document.createElement("button");
  other.dataset["intent"] = "open";
  other.getBoundingClientRect = () => at(0, 0);
  const moved = watchStop(bar);
  const drawnAt = (from: DOMRect, place: DOMRect): boolean => {
    bar.getBoundingClientRect = () => from;
    stop.getBoundingClientRect = () => place;
    return moved([other, stop]);
  };
  expect(moved([other])).toBe(false);
  expect([drawnAt(at(10, 5), at(110, 13)), drawnAt(at(40, 25), at(140.3, 33)), moved([other])]).toEqual([false, false, false]); // with the whole bar
  expect([drawnAt(at(10, 5), at(111, 13)), drawnAt(at(10, 5), at(110, 14)), drawnAt(at(10, 5), at(110, 13))]).toEqual([true, true, false]);
});

it("tells of a row whose move cannot be seen, only where a button in it waits to be aimed at", () => {
  const row = (kind: string, boxes: number): HTMLElement => {
    const node = document.createElement("span");
    node.className = "actions";
    node.innerHTML = `<button class="btn ${kind}"></button><button class="btn"></button>`;
    node.getClientRects = () => ({ length: boxes }) as DOMRectList;
    return node;
  };
  const [seen, unseen, waitsForNothing] = [row("primary", 1), row("primary", 0), row("", 0)];
  expect(unseenRows([seen!, unseen!, waitsForNothing!].flatMap((each) => [...each.querySelectorAll("button")]))).toEqual([unseen]);
});

it("tells of a key with something between it and Stop, and not where one of them is missing", () => {
  const at = (kind: string, left: number, right: number): HTMLElement => {
    const node = document.createElement("span");
    node.className = kind;
    if (kind === "btn") node.dataset["intent"] = "stop";
    node.getBoundingClientRect = () => ({ left, right }) as DOMRect;
    return node;
  };
  const stop = at("btn", 389, 421);
  expect([[at("keys", 296, 381), stop], [at("keys", 274, 359), stop], [stop], [at("keys", 0, 10)]].map(keyApart)).toEqual([false, true, false, false]);
});
