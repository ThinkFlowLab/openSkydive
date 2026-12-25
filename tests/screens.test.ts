import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LOCALES } from "../src/i18n";
import { NOW, SCREENS, visible, type Screen, type Tag } from "./screens";

const TAGS = LOCALES.map(([tag]) => tag);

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

describe.each(TAGS)("what every screen says in %s", (tag) => {
  it.each(Object.entries(SCREENS))("%s", async (_, screens) => {
    let before: string[] = [];
    const all: string[] = [];
    for (const [name, draw] of screens) {
      const now = await drawn(draw, tag);
      expect(now, name).not.toEqual([]);
      expect(now.filter((line) => /\{\w+\}/.test(line)), name).toEqual([]);
      all.push(`## ${name}\n${told(now, before)}`);
      before = now;
    }
    await expect(`${all.join("\n\n")}\n`).toMatchFileSnapshot(`__snapshots__/${_}.${tag}.txt`);
  }, 30_000);
});
