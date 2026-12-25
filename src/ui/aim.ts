/** How long a button must have been in its place before a pointer's press there counts as meant for it. */
export const AIMED_AFTER_MS = 500;

/** An ordinary double-click: its second press comes no later than this after its first. */
export const DOUBLE_CLICK_MS = 500;

/** The longest gap a system can be set to allow between two presses of one burst. */
const BURST_GAP_MS = 1000;

/** How long a button shows that it took no click. */
const MISSED_MS = 600;

const buttonAt = (target: EventTarget | null): HTMLElement | null => (target instanceof Element ? target.closest("button") : null);

/** Stop: a press nobody meant is cheap there, a lost one is not. */
const actsAtOnce = (button: HTMLElement | null): boolean => button?.dataset["atOnce"] === "true";

/** Pause: your hand on it may pause the task before you let go of it. */
const pauses = (button: HTMLElement | null): boolean => button?.dataset["pauses"] === "true";

/**
 * Tells a press meant for a button from one that was on its way to what the button replaced. It judges only a
 * pointer's click: the keyboard and screen readers name the button they press, and their click counts no presses.
 */
export class Aim {
  private downAt = -Infinity;
  private downOn: HTMLElement | null = null;
  /** When the first press of this burst went down; its later ones were aimed no later than that. */
  private burstAt = -Infinity;
  private swappedAt = -Infinity;
  /** What came later than this was not in its place yet when the click being handled was aimed. */
  private aimedAt = Infinity;
  /** The press is the second of a double-click that began on another button: the only one Stop does not take. */
  private strays = false;
  /** The Stop or Pause button held down now, and where in the page the pointer pressed it. */
  private held: HTMLElement | null = null;
  private heldAt = { x: 0, y: 0 };

  constructor(
    private readonly root: HTMLElement,
    readonly now: () => number,
    private readonly after: (ms: number, run: () => void) => void,
  ) {
    root.addEventListener("mousedown", (event) => this.pressed(event));
    root.addEventListener("click", (event) => this.clicked(event), true);
    root.ownerDocument.addEventListener("mouseup", () => (this.held = null));
  }

  /** The pill took the panel's place or the panel the pill's, so every button is in another's place. */
  swapped(): void {
    this.swappedAt = this.now();
    this.settle(this.root, () => this.swappedAt);
  }

  /** Shows on `node` (`data-early`) that a pointer's click there does nothing yet, until it does. `since`: when it came there, asked again. */
  settle(node: HTMLElement, since: () => number): void {
    const from = since();
    const left = from + AIMED_AFTER_MS - this.now();
    if (left <= 0) return node.removeAttribute("data-early");
    node.dataset["early"] = "true";
    this.after(left, () => {
      if (since() === from) node.removeAttribute("data-early");
    });
  }

  /** Shows on the button that it took no click: the person presses again. */
  missed(button: HTMLElement): void {
    button.dataset["missed"] = "true";
    this.after(MISSED_MS, () => button.removeAttribute("data-missed"));
  }

  /** Whether the click being handled was meant for a button in its place since `since`. */
  meantFor(since: number): boolean {
    return since <= this.aimedAt;
  }

  /** The button that left the page, or the pointer, while it was held down: the browser sends it no click. Asked once. */
  lost(): "stop" | "pause" | null {
    if (this.held === null || (this.held.isConnected && this.under(this.held))) return null;
    const lost = pauses(this.held) ? "pause" : "stop";
    this.held = null;
    return lost;
  }

  private under(button: HTMLElement): boolean {
    const { left, right, top, bottom } = button.getBoundingClientRect();
    const { x, y } = this.heldAt;
    return x >= left && x <= right && y >= top && y <= bottom;
  }

  private pressed({ button, detail, target, clientX, clientY }: MouseEvent): void {
    if (button !== 0) return;
    const now = this.now();
    const gap = now - this.downAt;
    const on = buttonAt(target);
    this.strays = detail === 2 && gap <= DOUBLE_CLICK_MS && this.downOn !== null && !actsAtOnce(this.downOn);
    if (detail === 1 || gap > BURST_GAP_MS) this.burstAt = now;
    this.downAt = now;
    this.downOn = on;
    this.heldAt = { x: clientX, y: clientY };
    this.held = (actsAtOnce(on) && !this.strays) || pauses(on) ? on : null;
  }

  private clicked(event: MouseEvent): void {
    const stops = actsAtOnce(buttonAt(event.target));
    this.aimedAt = event.detail === 0 || stops ? Infinity : Math.min(this.downAt - AIMED_AFTER_MS, this.burstAt);
    const strays = stops && this.strays && event.detail !== 0;
    if (!strays && this.meantFor(this.swappedAt)) return;
    event.stopImmediatePropagation(); // a click after a pointer capture is the root's own
    const button = buttonAt(event.target);
    if (button !== null) this.missed(button);
  }
}
