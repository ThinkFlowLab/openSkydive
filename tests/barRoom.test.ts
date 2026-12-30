import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { keepBarSized, type Room } from "../src/ui/barRoom";

/** The page's screen: `queries` are the media queries that wait for it to change. */
const screens = { width: 2560, height: 1440, availWidth: 2560, availHeight: 1415 };
let queries: { text: string; target: EventTarget }[];
let scale: number;
let root: HTMLElement;
let size: [width: number, height: number];
let resized: () => void;
let frames: (() => void)[];
let placed: unknown[];
let answer: Room | null;
let told: (room: Room) => void;
let redraws: number;

const laidOut = (): string[] => ["--bar-max", "--bar-height", "--body-max"].map((name) => document.documentElement.style.getPropertyValue(name));
/** The page is drawn: the window is sized, and the core's answer arrives. */
const frame = async (): Promise<void> => {
  resized();
  frames.splice(0).forEach((run) => run());
  await Promise.resolve();
  await Promise.resolve();
};
const screenChanges = async (): Promise<void> => {
  queries.at(-1)?.target.dispatchEvent(new Event("change"));
  await Promise.resolve();
  await Promise.resolve();
};

beforeEach(() => {
  [queries, frames, placed, scale, size, answer, redraws] = [[], [], [], 2, [680, 700.2], [2560, 1399], 0];
  root = document.createElement("div");
  document.documentElement.removeAttribute("style");
  root.getBoundingClientRect = () => new DOMRect(0, 0, ...size);
  vi.stubGlobal("ResizeObserver", class {
    constructor(run: () => void) {
      resized = run;
    }
    observe(): void {}
  });
  const page = {
    screen: screens,
    get devicePixelRatio() {
      return scale;
    },
    matchMedia: (text: string) => {
      const target = new EventTarget();
      queries.push({ text, target });
      return target;
    },
  } as unknown as Window;
  keepBarSized(root, {
    page,
    shell: { invoke: async (command, args) => (placed.push([command, args]), answer) },
    schedule: (run) => void frames.push(run),
    hearRoom: (heard) => (told = heard),
    redraw: () => (redraws += 1),
  });
});

afterEach(() => vi.unstubAllGlobals());

it("lays the bar out for the page's screen until the core has said how much room there is", () => {
  expect(laidOut()).toEqual(["2560px", "1399px", "1115px"]);
  expect(placed).toEqual([]);
});

it("lays it out for the room the core gives it when it places the window, and draws again only for another room", async () => {
  await frame();
  expect(placed).toEqual([["place_bar", { width: 680, height: 701, pixelRatio: 2 }]]);
  expect(redraws).toBe(1);
  answer = [1440, 834];
  size = [680, 800];
  await frame();
  expect(laidOut()).toEqual(["1440px", "834px", "550px"]);
  expect(redraws).toBe(2);
});

it("lays it out for the room the core tells after the bar moved to another screen, and leaves a low one enough to scroll", () => {
  told([911, 448]);
  expect(laidOut()).toEqual(["911px", "448px", "320px"]);
});

it("keeps its room when the core does not know the screen", async () => {
  answer = null;
  await frame();
  expect(laidOut()).toEqual(["2560px", "1399px", "1115px"]);
});

it("asks again each time the screen gets another size or scale, though the bar's own size stays", async () => {
  await frame();
  expect(queries.at(-1)?.text).toBe("(device-width: 2560px) and (device-height: 1440px) and (resolution: 2dppx)");
  answer = [1440, 834];
  scale = 1.5;
  await screenChanges();
  expect(placed).toHaveLength(2);
  expect(placed[1]).toEqual(["place_bar", { width: 680, height: 701, pixelRatio: 1.5 }]);
  expect(laidOut()[1]).toBe("834px");
  expect(queries.at(-1)?.text).toContain("1.5dppx");
  answer = [911, 448];
  await screenChanges();
  expect(laidOut()[1]).toBe("448px");
  queries[0]?.target.dispatchEvent(new Event("change")); // the first screen again
  expect(placed).toHaveLength(3);
});

it("places nothing for a screen change while the bar shows nothing", async () => {
  size = [0, 0];
  await screenChanges();
  expect(placed).toEqual([]);
  expect(queries).toHaveLength(2);
});
