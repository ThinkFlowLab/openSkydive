import { endingOf, isDemoActive, type OverlayState } from "../core/overlayState";

const KEY = "openskydive.taskDone";

/** Whether no task of the person's was ever done here: the panel then shows examples and tips. */
export class FirstUse {
  private over: boolean;

  constructor(private readonly storage: Pick<Storage, "getItem" | "setItem">) {
    this.over = this.read();
  }

  get now(): boolean {
    return !this.over;
  }

  update(state: OverlayState): void {
    if (this.over || endingOf(state) !== "done" || state.fromAgent || isDemoActive(state)) return;
    this.over = true;
    try {
      this.storage.setItem(KEY, "true");
    } catch (error) {
      console.warn("Could not save that a task was done; the examples show again after a restart", error);
    }
  }

  private read(): boolean {
    try {
      return this.storage.getItem(KEY) !== null;
    } catch (error) {
      console.warn("Could not read whether a task was done", error);
      return false;
    }
  }
}
