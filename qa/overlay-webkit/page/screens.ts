// Every screen of tests/screens.ts, drawn with the real stylesheet in one language. The driver asks what does not fit.
import "../../../src/styles/glass.css";
import { LOCALES, textIn } from "../../../src/i18n";
import { farthest, overruns, SCREENS, stopGone, tooThick, wordBoxes, type Tag } from "../../../tests/screens";

// WebKit runs the timers of a page that is not on screen once a second. The screens only wait for what is next.
const soon = new MessageChannel();
const next = new Map<number, () => void>();
let given = 0;
soon.port1.onmessage = ({ data }: MessageEvent<number>) => {
  const run = next.get(data);
  next.delete(data);
  run?.();
};
const later = window.setTimeout.bind(window);
const never = window.clearTimeout.bind(window);
window.setTimeout = ((run: () => void, ms = 0) => {
  if (ms > 0) return later(run, ms);
  given -= 1; // below zero, where the page's own timers have no number
  next.set(given, run);
  soon.port2.postMessage(given);
  return given;
}) as typeof window.setTimeout;
window.clearTimeout = ((timer?: number) => void (next.delete(timer ?? 0) || never(timer))) as typeof window.clearTimeout;

/** What went wrong in the page since the last screen was drawn. */
let errors: string[] = [];
window.addEventListener("error", ({ message }) => errors.push(`error: ${message}`));
window.addEventListener("unhandledrejection", ({ reason }) => errors.push(`error: ${String(reason)}`));

const asked = new URLSearchParams(location.search);
const part = asked.get("part") as string;
const language = asked.get("language") as string;
const VIEWS: Record<string, string> = { bar: "bar", settings: "settings", setup: "welcome" };
document.documentElement.dataset["view"] = VIEWS[part] as string;

/** Doubles each vowel outside a `{placeholder}`: English words, about 40 % longer, as in many languages. */
const stretched = (text: string): string => text.replace(/\{\w+\}|[aeiou]/gi, (found) => (found.length > 1 ? found : found + found));
function stretch(texts: Record<string, unknown>): void {
  for (const [key, text] of Object.entries(texts)) {
    if (typeof text === "string") texts[key] = stretched(text);
    else stretch(text as Record<string, unknown>);
  }
}
if (language === "long") stretch(textIn("en"));
const root = document.getElementById("root") as HTMLElement;
const tag: Tag = LOCALES.find(([listed]) => listed === language)?.[0] ?? "en";

const wordsOf = (node: Element): string => [...node.childNodes].map((child) => (child instanceof Text ? child.data : "")).join("").trim();
const hides = (overflow: string): boolean => overflow === "hidden" || overflow === "clip";
/** Where the node's own words are, line by line; word by word where spaces are kept, since a space at the end of a line hangs out of its box. */
function lines(node: Element): DOMRect[] {
  const piece = getComputedStyle(node).whiteSpace === "pre-wrap" ? /\S+/g : /[^]+/g;
  return [...node.childNodes].filter((child): child is Text => child instanceof Text && child.data.trim() !== "").flatMap((text) =>
    [...text.data.matchAll(piece)].flatMap(({ 0: words, index }) => {
      const range = document.createRange();
      range.setStart(text, index);
      range.setEnd(text, index + words.length);
      return [...range.getClientRects()];
    }));
}
const besides = (line: DOMRect, box: DOMRect): boolean => line.left < box.left - 1 || line.right > box.right + 1;
const beyond = (line: DOMRect, box: DOMRect): boolean => line.top < box.top - 3 || line.bottom > box.bottom + 3;
const scrolls = (overflow: string): boolean => overflow === "auto" || overflow === "scroll";
/** Whether this box, or one around it up to the first that scrolls, hides part of these lines. */
function hidden(words: DOMRect[], box: HTMLElement | null): boolean {
  if (box === null || box === document.body) return false;
  const { overflowX, overflowY } = getComputedStyle(box);
  const area = box.getBoundingClientRect();
  if (words.some((line) => (hides(overflowX) && besides(line, area)) || (hides(overflowY) && beyond(line, area)))) return true;
  return !scrolls(overflowX) && !scrolls(overflowY) && hidden(words, box.parentElement);
}
/** Whether a tooltip has the node's words in full, and at least a few letters are left to point at. On a button it has only those words, as for a long answer. */
function toldOnHover(node: HTMLElement): boolean {
  const { width } = node.getBoundingClientRect();
  const sliver = width < 2 * parseFloat(getComputedStyle(node).fontSize) && lines(node).some((line) => line.width > width + 1);
  const told = node.closest("[title]")?.getAttribute("title") ?? "";
  return !sliver && (node.closest("button") === null ? told.includes(wordsOf(node)) : told === wordsOf(node));
}
/** Whether the node's words run over what is beside it, or a box hides part of them. */
function cut(node: HTMLElement): boolean {
  if (!forEyes(node) || toldOnHover(node)) return false;
  const words = wordBoxes(node);
  if (overruns(words, node.getBoundingClientRect(), node)) return true;
  return hidden(words, node);
}
/** The bar's window is as large as the bar itself (src/ui/barRoom.ts); the other windows are as wide as the page. */
const windowBox = (): DOMRect => (part === "bar" ? root.getBoundingClientRect() : new DOMRect(0, 0, document.documentElement.clientWidth, Infinity));
const scrolled = (box: HTMLElement | null): boolean => box !== null && box !== document.body && (scrolls(getComputedStyle(box).overflowY) || scrolled(box.parentElement));
/** Whether the node leaves the window on any side. What scrolls may be above or below it, and so may all of Settings and setup. */
function outside(node: HTMLElement): boolean {
  const [own, view] = [node.getBoundingClientRect(), windowBox()];
  return besides(own, view) || (part === "bar" && !scrolled(node.parentElement) && (own.top < view.top - 1 || own.bottom > view.bottom + 1));
}
/** Whether a button's words need a second line, which makes it taller than those beside it. The list of pages in Settings has none beside it. */
const wraps = (node: HTMLElement): boolean => node.closest(".btn, .segment") !== null && new Set(lines(node).map((line) => Math.round(line.top))).size > 1;
const missing = (node: HTMLElement): boolean => node instanceof HTMLImageElement && node.complete && node.naturalWidth === 0;
const isControl = (node: Element): boolean => node.matches("button, input, select, textarea");
const opacity = (node: HTMLElement | null): number => (node === null ? 1 : Number(getComputedStyle(node).opacity) * opacity(node.parentElement));
const small = ({ width, height }: DOMRect): boolean => width < 2 || height < 2;
const forEyes = (node: HTMLElement): boolean => getComputedStyle(node).clipPath === "none"; // clipped: for a screen reader only
/** Whether a control or words cannot be seen. The input of a switch or a choice is drawn by its label. */
function unseen(node: HTMLElement): boolean {
  if (!forEyes(node) || node.matches("label input") || !(isControl(node) || wordsOf(node) !== "")) return false;
  const words = lines(node); // an older WebKit counts the break of a wrapped line as a line without width
  return getComputedStyle(node).visibility !== "visible" || opacity(node) < 0.2 || small(node.getBoundingClientRect()) || (words.length > 0 && words.every(small));
}
/** Whether something else would get a click on the middle of this control. Only the part of the page in the window can be asked. */
function covered(node: HTMLElement): boolean {
  const { left, top, width, height } = seen(node.getBoundingClientRect(), node.parentElement);
  if (!isControl(node) || width < 2 || height < 2) return false;
  const hit = document.elementFromPoint(left + width / 2, top + height / 2);
  return hit !== null && !node.contains(hit) && hit.closest("label")?.contains(node) !== true;
}
const crossing = (a: DOMRect, b: DOMRect): boolean =>
  Math.min(a.right, b.right) - Math.max(a.left, b.left) > 2 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 4;
/** What is left of an area inside every box around it that hides or scrolls the rest. */
function seen(area: DOMRect, box: HTMLElement | null): DOMRect {
  if (box === null || box === document.body) return area;
  const { overflowX, overflowY } = getComputedStyle(box);
  const { left, right, top, bottom } = box.getBoundingClientRect();
  const [x1, x2] = overflowX === "visible" ? [area.left, area.right] : [Math.max(area.left, left), Math.min(area.right, right)];
  const [y1, y2] = overflowY === "visible" ? [area.top, area.bottom] : [Math.max(area.top, top), Math.min(area.bottom, bottom)];
  return seen(new DOMRect(x1, y1, Math.max(0, x2 - x1), Math.max(0, y2 - y1)), box.parentElement);
}
/** The words and buttons that lie on other words or on a button. */
function overlaps(drawn: HTMLElement[]): string[] {
  const areas = drawn.filter((node) => forEyes(node) && getComputedStyle(node).opacity !== "0")
    .map((node) => ({ node, words: lines(node).map((line) => seen(line, node)), box: isControl(node) ? [seen(node.getBoundingClientRect(), node)] : [] }));
  return areas.flatMap(({ node, words, box }) => areas
    .filter((other) => !other.node.contains(node) && !node.contains(other.node) && [...other.box, ...other.words].some((area) => [...words, ...box].some((own) => crossing(own, area))))
    .map((other) => `over ${named(other.node)}: ${named(node)}`));
}
/** Whether an empty box is too narrow for the words that say what goes into it. */
function hintCut(node: HTMLElement): boolean {
  if (!(node instanceof HTMLInputElement || node instanceof HTMLTextAreaElement) || node.placeholder === "" || node.value !== "") return false;
  if (language === "long" && node.matches(".field")) return false; // the bar's box ends a hint that is too long with "…"
  const { font, paddingLeft, paddingRight } = getComputedStyle(node);
  const pen = document.createElement("canvas").getContext("2d") as CanvasRenderingContext2D;
  pen.font = font;
  return pen.measureText(node.placeholder).width > node.clientWidth - parseFloat(paddingLeft) - parseFloat(paddingRight) + 1;
}

/** Whether one of the node's icons is drawn bold. A hidden icon has no width and so no line. */
const heavy = (node: HTMLElement): boolean => [...node.querySelectorAll(":scope > .glyph")].some((glyph) => tooThick(getComputedStyle(glyph.firstElementChild as Element), glyph.getBoundingClientRect().width));

/** Where Stop is on the bar on the first screen that has it. */
let stopPlace: string | null = null;
/** Whether Stop is elsewhere on the bar than on the screens before: a hand on its way to it would miss it. */
function stopMoved(drawn: HTMLElement[]): boolean {
  const stop = drawn.find((node) => node.dataset["intent"] === "stop");
  if (stop === undefined) return false;
  const [own, bar] = [stop.getBoundingClientRect(), root.getBoundingClientRect()];
  const place = `${Math.round(own.left - bar.left)}, ${Math.round(own.top - bar.top)}`;
  stopPlace ??= place;
  return place !== stopPlace;
}

const named = (node: HTMLElement): string => wordsOf(node) || node.getAttribute("placeholder") || node.getAttribute("aria-label") || node.textContent?.trim() || node.tagName;
let shown = "";
const screens = {
  names: (): string[] => (SCREENS[part] ?? []).map(([name]) => name),
  async draw(name: string): Promise<void> {
    localStorage.clear();
    root.replaceChildren();
    delete root.dataset["phase"];
    [shown, errors] = [name, []];
    await SCREENS[part]?.find(([each]) => each === name)?.[1](root, tag);
    await Promise.all([...root.querySelectorAll("img")].map((picture) => picture.decode().catch(() => {}))); // `missing` names it
    await new Promise((resolve) => later(resolve, 0)); // an unhandled rejection is told after the draw
  },
  /** The words on the screen that a person cannot read whole, and why. */
  misfits(): string[] {
    const drawn = [...root.querySelectorAll<HTMLElement>("*")].filter((node) => node.getClientRects().length > 0 && node.closest("svg") === null);
    const flaws: [string, (node: HTMLElement) => boolean][] = [
      ["cut", (node) => wordsOf(node) !== "" && cut(node)], ["outside", (node) => (wordsOf(node) !== "" || isControl(node)) && outside(node)],
      ["hint cut", hintCut], ["two lines", wraps], ["no picture", missing],
      ["not visible", unseen], ["covered", covered], ["thick icon", heavy],
    ];
    return [...drawn.flatMap((node) => flaws.filter(([, has]) => has(node)).map(([flaw]) => `${flaw === "cut" ? `cut (${farthest(wordBoxes(node), node.getBoundingClientRect())} px past its box)` : flaw}: ${named(node)}`)), ...overlaps(drawn), ...(stopGone(shown, root, drawn, tag) ? ["no Stop"] : []), ...(stopMoved(drawn) ? ["Stop moved"] : []), ...errors];
  },
  /** The part of the page that has something on it. */
  extent(): number[] {
    const { top, height } = root.getBoundingClientRect();
    return part === "bar" ? [0, 0, document.documentElement.clientWidth, top + height + 16] : [0, 0, document.documentElement.clientWidth, Math.max(innerHeight, document.documentElement.scrollHeight)];
  },
  /** How many boxes with words were looked at: none would prove nothing. */
  looked: (): number => [...root.querySelectorAll("*")].filter((node) => node.getClientRects().length > 0 && wordsOf(node) !== "").length,
};

declare global {
  interface Window {
    screens: typeof screens;
  }
}
window.screens = screens;
