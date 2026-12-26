import { createBarSizer, type Schedule } from "./barSizer";
import type { Invoker } from "./shellSync";

/** The most width and height the bar's window can have on the screen it is on. */
export type Room = readonly [width: number, height: number];

/** What the core leaves free under the menu bar (GAP_BELOW_MENU_BAR in src-tauri/src/layout.rs). */
const GAP = 16;

/** Lays the bar out within its room, so that no part of it is where the window is cut off. */
function fitRoom({ style }: HTMLElement, [width, height]: Room): void {
  style.setProperty("--bar-max", `${width}px`);
  style.setProperty("--bar-height", `${height}px`);
  // A long answer may use most of the room before the panel scrolls.
  style.setProperty("--body-max", `${Math.max(320, Math.round(height - 284))}px`);
}

/** Runs `changed` each time the page's screen gets another size or scale, or the page another screen. */
function onScreenChange(page: Window, changed: () => void): void {
  const { screen, devicePixelRatio } = page;
  const same = `(device-width: ${screen.width}px) and (device-height: ${screen.height}px) and (resolution: ${devicePixelRatio}dppx)`;
  const again = (): void => {
    changed();
    onScreenChange(page, changed);
  };
  const exact = page.matchMedia(same);
  // Device sizes reported by screen are rounded at fractional display scales.
  const media = exact.matches === false ? page.matchMedia(`(resolution: ${devicePixelRatio}dppx)`) : exact;
  media.addEventListener("change", again, { once: true });
}

export interface BarRoomDeps {
  shell: Invoker;
  page: Window;
  schedule: Schedule;
  /** Calls `told` when the core says that the bar's screen has another room, as after a drag to another screen. */
  hearRoom: (told: (room: Room) => void) => void;
  /** Runs after the bar was laid out for another room. */
  redraw: () => void;
}

/** Keeps the bar's window the size of the bar, and the bar within the room the core says its screen has. */
export function keepBarSized(root: HTMLElement, { shell, page, schedule, hearRoom, redraw }: BarRoomDeps): void {
  let last = "";
  const fit = (room: Room | null): void => {
    if (room === null || room.join() === last) return;
    last = room.join();
    fitRoom(root.ownerDocument.documentElement, room);
    redraw();
  };
  const place = async (width: number, height: number): Promise<void> =>
    fit((await shell.invoke("place_bar", { width, height, pixelRatio: page.devicePixelRatio })) as Room | null);
  fit([page.screen.availWidth, page.screen.availHeight - GAP]); // until the core has said so
  hearRoom(fit);
  // One path sizes the window: the root's own box, at most once a frame, only when it changed.
  const measure = createBarSizer((width, height) => void place(width, height), schedule);
  const size = (): DOMRect => root.getBoundingClientRect();
  new ResizeObserver(() => measure(size().width, size().height)).observe(root);
  onScreenChange(page, () => {
    const { width, height } = size();
    if (width !== 0) void place(Math.ceil(width), Math.ceil(height));
  });
}
