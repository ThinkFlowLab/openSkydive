/** How long a button that lets the agent act must have been in its place before a pointer's press there counts as meant for it. */
export const AIMED_AFTER_MS = 500;
/** How far around it an icon takes a press (glass.css), and what a pressed one shrinks by. */
const REACH = 5;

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
  /** When the click being handled went down, and the first of its burst. Endless for a click that names its button. */
  private click = { downAt: Infinity, burstAt: Infinity };
  /** The press is the second of a double-click that began on another button: the only one Stop does not take. */
  private strays = false;
  /** The Stop or Pause button held down now, and where in the page the pointer pressed it. */
  private held: HTMLElement | null = null;
  private heldAt = { x: 0, y: 0 };

  constructor(
    root: HTMLElement,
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
  }

  /** Shows on a button that waits (`data-early`) that a pointer's click there does nothing yet, until it does. `came`: when it came there, asked again. */
  settle(node: HTMLElement, came: () => number): void {
    const since = (): number => Math.max(came(), this.swappedAt);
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

  /**
   * Whether the click being handled was meant for a button in its place since `since`: not one of a burst that began
   * before, as the second of a double-click. For a button that `waits`, nor one too soon after it came to be aimed at it.
   */
  meantFor(since: number, waits: boolean): boolean {
    const from = Math.max(since, this.swappedAt);
    return from <= this.click.burstAt && (!waits || from <= this.click.downAt - AIMED_AFTER_MS);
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
    return x >= left - REACH && x <= right + REACH && y >= top - REACH && y <= bottom + REACH;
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
    this.click = event.detail === 0 || stops ? { downAt: Infinity, burstAt: Infinity } : { downAt: this.downAt, burstAt: this.burstAt };
    const strays = stops && this.strays && event.detail !== 0;
    if (!strays && this.meantFor(this.swappedAt, false)) return;
    event.stopImmediatePropagation(); // a click after a pointer capture is the root's own
    const button = buttonAt(event.target);
    if (button !== null) this.missed(button);
  }
}
