import { el, setAttr, setText } from "./dom";
import type { Invoker } from "./shellSync";

/** The name of the button under the pointer, and where it goes: in pixels from the bar's top left corner. */
export interface Chip {
  text: string;
  x: number;
  y: number;
  width: number;
  height: number;
}

interface Size {
  width: number;
  height: number;
}
type Box = Size & { left: number; top: number };

interface Drawer {
  measure(text: string): Size;
  show(chip: Chip | null): void;
}
type Placed = Pick<Chip, "text" | "x" | "y">;

/** `CHIP_MARGIN` in src-tauri/src/layout.rs. */
const CHIP_MARGIN = 14;
const GAP = 6;

/** `beside`: right of the bar, since what is below could be pressed next. `under`: below a bar of one line, not in it. */
type Side = "below" | "under" | "beside";

export function chipSpot(button: Box, chip: Size, bar: Size, side: Side): { x: number; y: number } {
  if (side === "beside") return { x: bar.width + GAP, y: button.top + (button.height - chip.height) / 2 };
  const centred = button.left + (button.width - chip.width) / 2;
  const below = button.top + button.height + GAP;
  return { x: Math.max(0, Math.min(centred, bar.width - chip.width)), y: side === "under" ? Math.max(below, bar.height - 2) : below };
}

function sideOf(button: HTMLElement): Side {
  if (button.matches(".panel > .fold, .pill[data-full] .fold")) return "beside";
  return button.closest(".pill:not([data-full])") === null ? "below" : "under";
}

/** Finds the chip for the pointer's place on the bar. */
class Chips {
  private button: HTMLElement | null = null;
  private words = "";
  private title: string | null = null;

  constructor(
    private readonly root: HTMLElement,
    private readonly page: Drawer,
  ) {}

  /** `under`: the node under the pointer, if it is over the bar. */
  readonly over = (under: Element | null): void => {
    const button = under === null ? null : under.closest<HTMLElement>("[data-chip]");
    if (button === null) return this.clear();
    const words = String(button.dataset["chip"]);
    if (button === this.button && words === this.words) return;
    this.clear();
    this.button = button;
    this.words = words;
    this.title = null;
    this.takeTitle(button);
    this.draw(button, words);
  };

  readonly clear = (): void => {
    const { button } = this;
    if (button === null) return;
    if (!button.hasAttribute("title")) setAttr(button, "title", this.title);
    this.button = null;
    this.page.show(null);
  };

  /** A press answers the question what the button is: no chip until it is called something else. */
  readonly pressed = (): void => {
    if (this.button !== null) this.page.show(null);
  };

  /** The button may be gone, or have been given its tooltip again. */
  readonly look = (): void => {
    const { button } = this;
    if (button === null) return;
    if (!button.isConnected || button.closest("[hidden]") !== null) return this.clear();
    this.takeTitle(button);
  };

  /** The system's own tooltip would come over the chip. */
  private takeTitle(button: HTMLElement): void {
    if (!button.hasAttribute("title")) return;
    this.title = button.getAttribute("title");
    button.removeAttribute("title");
  }

  private draw(button: HTMLElement, text: string): void {
    const bar = this.root.getBoundingClientRect();
    const { left, top, width, height } = button.getBoundingClientRect();
    const size = this.page.measure(text);
    const at = chipSpot({ left: left - bar.left, top: top - bar.top, width, height }, size, bar, sideOf(button));
    this.page.show({ text, ...size, ...at });
  }
}

/** Names the buttons of the bar. Returns what to call with the node under the pointer where the page is not told of it. */
export function attachChips(root: HTMLElement, page: Drawer): (under: Element | null) => void {
  const chips = new Chips(root, page);
  root.addEventListener("pointerover", (event) => chips.over(event.target as Element));
  root.addEventListener("pointerleave", chips.clear);
  root.addEventListener("pointerdown", chips.pressed);
  new MutationObserver(chips.look).observe(root, { childList: true, subtree: true, attributeFilter: ["hidden", "title"] });
  return chips.over;
}

/** Draws a chip in the page: the preview's own, or the one alone in the window the app gives it. */
export function pageChip(page: HTMLElement): { measure(text: string): Size; show(chip: Placed | null): void } {
  const node = el("div", { class: "tip", role: "tooltip" });
  // Fixed, or it would lengthen the page: the bar then scrolls out of the window that is cut to it.
  const hide = (): void => void Object.assign(node.style, { visibility: "hidden", position: "fixed", left: "0px", top: "0px" });
  hide();
  page.append(node);
  return {
    measure: (text) => {
      setText(node, text);
      return { width: Math.ceil(node.offsetWidth), height: node.offsetHeight };
    },
    show: (chip) => {
      if (chip === null) return hide();
      setText(node, chip.text);
      Object.assign(node.style, { left: `${chip.x}px`, top: `${chip.y}px`, position: "absolute", visibility: "visible" });
    },
  };
}

/** The app draws the chip in a window beside the bar, whose own window ends at its edge. */
export function shellChip(page: HTMLElement, shell: Invoker): Drawer {
  return {
    measure: pageChip(page).measure,
    show: (chip) => void (chip === null ? shell.invoke("hide_chip") : shell.invoke("show_chip", { chip })),
  };
}

/** The names in the app. On Linux the buttons keep the system's tooltips. */
export function nameButtons(root: HTMLElement, platform: string, shell: Invoker, hearPointer: (told: (at: [number, number] | null) => void) => void): void {
  if (platform === "linux") return;
  const over = attachChips(root, shellChip(document.body, shell));
  hearPointer((at) => over(at === null ? null : document.elementFromPoint(...at)));
}

/** The page of that window: a name, with room around it for its shadow. */
export function createChipView(page: HTMLElement): (text: string) => void {
  const { show } = pageChip(page);
  return (text) => show({ text, x: CHIP_MARGIN, y: CHIP_MARGIN });
}
