// Every screen of tests/screens.ts, drawn with the real stylesheet in one language. The driver asks what does not fit.
import "../../../src/styles/glass.css";
import { LOCALES, textIn } from "../../../src/i18n";
import { SCREENS, type Tag } from "../../../tests/screens";

// WebKit runs the timers of a page that is not on screen once a second. The screens only wait for what is next.
const soon = new MessageChannel();
const next: (() => void)[] = [];
soon.port1.onmessage = () => next.shift()?.();
const later = window.setTimeout.bind(window);
window.setTimeout = ((run: () => void, ms = 0) => (ms > 0 ? later(run, ms) : (soon.port2.postMessage(0), next.push(run)))) as typeof window.setTimeout;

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
const tag: Tag = LOCALES.find(([listed]) => listed === language)?.[0] ?? "en";

const wordsOf = (node: Element): string => [...node.childNodes].map((child) => (child instanceof Text ? child.data : "")).join("").trim();
const hides = (overflow: string): boolean => overflow === "hidden" || overflow === "clip";
/** Where the node's own words are, line by line. */
function lines(node: Element): DOMRect[] {
  return [...node.childNodes].filter((child) => child instanceof Text && child.data.trim() !== "").flatMap((text) => {
    const range = document.createRange();
    range.selectNodeContents(text);
    return [...range.getClientRects()];
  });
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
/** Whether a tooltip has the node's words in full, and at least a few letters are left to point at. */
function toldOnHover(node: HTMLElement): boolean {
  const { width } = node.getBoundingClientRect();
  const sliver = width < 2 * parseFloat(getComputedStyle(node).fontSize) && lines(node).some((line) => line.width > width + 1);
  return !sliver && node.closest("[title]")?.getAttribute("title")?.includes(wordsOf(node)) === true;
}
/** Whether the node's words run over what is beside it, or a box hides part of them. */
function cut(node: HTMLElement): boolean {
  if (getComputedStyle(node).clipPath !== "none" || toldOnHover(node)) return false; // clipped: for a screen reader only
  const words = lines(node);
  return words.some((line) => besides(line, node.getBoundingClientRect())) || hidden(words, node);
}
function outside(node: HTMLElement): boolean {
  const { left, right } = node.getBoundingClientRect();
  return left < -1 || right > document.documentElement.clientWidth + 1;
}
/** Whether an empty box is too narrow for the words that say what goes into it. */
function hintCut(node: HTMLElement): boolean {
  if (!(node instanceof HTMLInputElement) || node.placeholder === "" || node.value !== "") return false;
  const { font, paddingLeft, paddingRight } = getComputedStyle(node);
  const pen = document.createElement("canvas").getContext("2d") as CanvasRenderingContext2D;
  pen.font = font;
  return pen.measureText(node.placeholder).width > node.clientWidth - parseFloat(paddingLeft) - parseFloat(paddingRight) + 1;
}

const root = document.getElementById("root") as HTMLElement;
const screens = {
  names: (): string[] => (SCREENS[part] ?? []).map(([name]) => name),
  async draw(name: string): Promise<void> {
    localStorage.clear();
    root.replaceChildren();
    await SCREENS[part]?.find(([each]) => each === name)?.[1](root, tag);
  },
  /** The words on the screen that a person cannot read whole, and why. */
  misfits(): string[] {
    const drawn = [...root.querySelectorAll<HTMLElement>("*")].filter((node) => node.getClientRects().length > 0 && node.closest("svg") === null);
    return drawn.flatMap((node) => {
      const words = wordsOf(node);
      const wrong = words !== "" && cut(node) ? "cut" : (words !== "" || node.matches("button, input, select")) && outside(node) ? "outside" : hintCut(node) ? "hint cut" : null;
      return wrong === null ? [] : [`${wrong}: ${words || node.getAttribute("placeholder") || node.getAttribute("aria-label") || node.tagName}`];
    });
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
