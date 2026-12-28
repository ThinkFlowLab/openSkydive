import { el } from "./dom";

/** A number, and the box of its control in this page's pixels. */
export interface NumberMark {
  n: number;
  x: number;
  y: number;
  w: number;
  h: number;
}

/** Mirrors `Drawing` in src-tauri/src/numbers.rs. */
export interface Numbers {
  id: string;
  marks: NumberMark[];
  /** Whether each control has a frame: the one that a question is about. */
  outlined: boolean;
}

/** How near a number's corner may be to each side of the screen, for all of it to be seen. */
const ROOM = { left: 11, top: 8, right: 12, bottom: 9 };

const between = (least: number, value: number, most: number): number => Math.max(least, Math.min(value, most));

function drawing({ n, x, y, w, h }: NumberMark, outlined: boolean): HTMLElement[] {
  const label = el("div", { class: "control-number", "data-part": "number" }, [String(n)]);
  Object.assign(label.style, {
    left: `${between(ROOM.left, x, window.innerWidth - ROOM.right)}px`,
    top: `${between(ROOM.top, y, window.innerHeight - ROOM.bottom)}px`,
  });
  if (!outlined) return [label];
  const box = el("div", { class: "control-box", "data-part": "number-box" });
  Object.assign(box.style, { left: `${x}px`, top: `${y}px`, width: `${w}px`, height: `${h}px` });
  return [box, label];
}

/** Draws the numbers on the controls of the window in front, and says once they are drawn. It never takes the mouse. */
export function createNumbersView(page: HTMLElement, drawn: (id: string) => void): (numbers: Numbers | null) => void {
  const layer = el("div", { class: "control-numbers", "aria-hidden": "true" });
  page.append(layer);
  return (numbers) => {
    layer.replaceChildren(...(numbers === null ? [] : numbers.marks.flatMap((mark) => drawing(mark, numbers.outlined))));
    if (numbers !== null) drawn(numbers.id);
  };
}
