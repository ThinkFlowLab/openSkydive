import type { Settings } from "./api";

/** What one control changes, worked out from the settings stored when its turn to be saved comes. */
export type Change = (stored: Settings) => Partial<Settings>;
export type Draw = (stored: Settings) => void;

/** The settings as the core has them. Changes are saved one after another, and the open page's controls follow what is stored. */
export class StoredSettings {
  private draws: Draw[] = [];
  private last: Promise<void> = Promise.resolve();
  private waiting = 0;

  constructor(private stored: Settings, private readonly write: (next: Settings) => Promise<void>) {}

  get now(): Settings {
    return this.stored;
  }

  /** Saves one change on top of what is stored by then; rejects with the reason when it is refused. */
  change(change: Change): Promise<void> {
    this.waiting += 1;
    const saved = this.last.then(() => this.save(change));
    this.last = saved.catch(() => undefined);
    return saved;
  }

  /** What another window saved. */
  update(next: Settings): void {
    this.stored = next;
    this.redraw();
  }

  /** Draws a control now and each time the stored settings may have changed, while its page is shown. */
  follow(draw: Draw): void {
    this.draws.push(draw);
    draw(this.stored);
  }

  /** Call before a page's controls are made, and the answer once the page is shown: of the controls before it, only `kept` go on. It returns the page's own. */
  startPage(): (kept: Draw[]) => Draw[] {
    const earlier = this.draws;
    this.draws = [...earlier];
    return (kept) => {
      const own = this.draws.filter((draw) => !earlier.includes(draw));
      this.draws = this.draws.filter((draw) => !earlier.includes(draw) || kept.includes(draw));
      return own;
    };
  }

  private async save(change: Change): Promise<void> {
    const changed = change(this.stored);
    try {
      await this.write({ ...this.stored, ...changed });
      this.stored = { ...this.stored, ...changed };
    } finally {
      this.waiting -= 1;
      this.redraw();
    }
  }

  /** Not while a change waits: its control already shows it. */
  private redraw(): void {
    if (this.waiting === 0) for (const draw of this.draws) draw(this.stored);
  }
}
