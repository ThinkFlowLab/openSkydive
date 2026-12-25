import type { Schedule } from "./barSizer";
import type { Invoker } from "./shellSync";

/** How far, in pixels, the pointer must travel before a press becomes a drag. */
const THRESHOLD = 3;

/** Parts of the bar that keep their own pointer behaviour: they click, type or select. */
const OWN_POINTER = "button, input, textarea, select, a, [contenteditable]";

const ownsPointer = (target: EventTarget | null): boolean => target instanceof Element && target.closest(OWN_POINTER) !== null;

/** Assignable to the command's argument record. */
type Offset = { dx: number; dy: number };

/** The core's commands for one draggable window. */
export interface DragCommands {
  begin: string;
  move: string;
  end: string;
}

/** One press on the window, from pointer down to pointer up. */
class Press {
  dragging = false;
  private pending: Offset | null = null;

  constructor(
    private readonly shell: Invoker,
    private readonly commands: DragCommands,
    private readonly schedule: Schedule,
    private readonly x: number,
    private readonly y: number,
  ) {}

  private offset(event: PointerEvent): Offset {
    return { dx: event.screenX - this.x, dy: event.screenY - this.y };
  }

  private readonly flush = (): void => {
    if (this.pending === null) return;
    void this.shell.invoke(this.commands.move, this.pending);
    this.pending = null;
  };

  move(event: PointerEvent): void {
    const offset = this.offset(event);
    if (!this.dragging && Math.hypot(offset.dx, offset.dy) < THRESHOLD) return;
    if (!this.dragging) void this.shell.invoke(this.commands.begin);
    this.dragging = true;
    const waiting = this.pending !== null;
    this.pending = offset;
    if (!waiting) this.schedule(this.flush);
  }

  release(event: PointerEvent): void {
    if (this.dragging) this.pending = this.offset(event);
    this.flush();
    this.abandon();
  }

  /** Ends the drag at the last spot sent, for a press whose end position cannot be trusted. */
  abandon(): void {
    this.pending = null;
    if (this.dragging) void this.shell.invoke(this.commands.end);
  }
}

/**
 * Lets a person drag a window by `root`. The page reports the pointer's offset from the press;
 * the core snaps, clamps and moves the window, and saves the spot when the drag ends.
 * Returns whether the latest press became a drag: letting go of one is a click to the browser too.
 */
export function attachDrag(root: HTMLElement, shell: Invoker, commands: DragCommands, takes: (event: MouseEvent) => boolean, schedule: Schedule): () => boolean {
  let press: Press | null = null;
  let latest: Press | null = null;
  root.addEventListener("pointerdown", (event) => {
    if (event.button !== 0 || !takes(event)) return;
    press = new Press(shell, commands, schedule, event.screenX, event.screenY);
    latest = press;
    root.setPointerCapture(event.pointerId);
  });
  const abandon = (): void => {
    press?.abandon();
    press = null;
  };
  // A button let go outside the window sends no pointerup here; the next move shows no button held.
  root.addEventListener("pointermove", (event) => {
    if (press === null) return;
    if ((event.buttons & 1) === 0) abandon();
    else press.move(event);
  });
  root.addEventListener("pointerup", (event) => {
    press?.release(event);
    press = null;
  });
  root.addEventListener("pointercancel", abandon);
  root.addEventListener("lostpointercapture", abandon);
  return () => latest !== null && latest.dragging;
}

const BAR_DRAG: DragCommands = { begin: "begin_bar_drag", move: "drag_bar", end: "end_bar_drag" };

/** Lets a person drag the bar by any empty part of it, and double-click it back to its default place. */
export function attachBarDrag(root: HTMLElement, shell: Invoker, movable: () => boolean, schedule: Schedule): void {
  const takes = (event: MouseEvent): boolean => movable() && !ownsPointer(event.target);
  const dragged = attachDrag(root, shell, BAR_DRAG, takes, schedule);
  root.addEventListener("click", (event) => {
    if (dragged() && !ownsPointer(event.target)) event.stopImmediatePropagation();
  }, true);
  let pressed: EventTarget | null = null;
  let before: EventTarget | null = null;
  root.addEventListener("pointerdown", (event) => ([before, pressed] = [pressed, event.target]));
  root.addEventListener("dblclick", (event) => {
    // The first press may have opened or closed the bar: the second then meant what was there.
    const same = !(before instanceof Node) || before.isConnected;
    if (takes(event) && same) void shell.invoke("reset_bar_spot");
  });
}
