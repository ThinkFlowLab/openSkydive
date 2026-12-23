/** How long a button must have been in its place before a pointer's press there counts as meant for it. */
export const AIMED_AFTER_MS = 500;

/**
 * Tells a press meant for a button from one that was on its way to what the button replaced. It judges only a
 * pointer's click: the keyboard and screen readers name the button they press, and their click counts no presses.
 */
export class Aim {
  private downAt = -Infinity;
  /** When the first press of this double-click went down; its later ones were aimed no later than that. */
  private firstDownAt = -Infinity;
  private presses = 0;
  private swappedAt = -Infinity;
  /** What came later than this was not in its place yet when the click being handled was aimed. */
  private aimedAt = Infinity;

  constructor(
    root: HTMLElement,
    readonly now: () => number,
  ) {
    root.addEventListener("mousedown", (event) => this.pressed(event));
    root.addEventListener("click", (event) => this.clicked(event), true);
  }

  /** The pill took the panel's place or the panel the pill's, so every button is in another's place. */
  swapped(): void {
    this.swappedAt = this.now();
  }

  /** Whether the click being handled was meant for a button in its place since `since`. */
  meantFor(since: number): boolean {
    return since <= this.aimedAt;
  }

  private pressed({ detail }: MouseEvent): void {
    this.downAt = this.now();
    // Earlier presses the page did not see (they went through the bar to the app behind it) do not date this one.
    const goesOn = detail > 1 && detail === this.presses + 1;
    if (!goesOn) this.firstDownAt = this.downAt;
    this.presses = detail;
  }

  private clicked(event: MouseEvent): void {
    this.aimedAt = event.detail === 0 ? Infinity : Math.min(this.downAt - AIMED_AFTER_MS, this.firstDownAt);
    if (!this.meantFor(this.swappedAt)) event.stopPropagation();
  }
}
