import { beforeEach, describe, expect, it } from "vitest";
import { createNumbersView, type Numbers } from "../src/ui/numbersView";

let drawn: string[];
let show: (numbers: Numbers | null) => void;

const mark = { n: 14, x: 100, y: 200, w: 80, h: 24 };
const numbers = (over: Partial<Numbers> = {}): Numbers => ({ id: "n1", marks: [mark], outlined: false, ...over });
const labels = (): HTMLElement[] => [...document.querySelectorAll<HTMLElement>("[data-part=number]")];

beforeEach(() => {
  document.body.innerHTML = '<div id="root"><div class="ink"></div></div>';
  drawn = [];
  show = createNumbersView(document.body, (id) => drawn.push(id));
});

describe("the numbers on controls", () => {
  it("puts each number at the corner of its control and says that they are drawn", () => {
    show(numbers({ marks: [mark, { ...mark, n: 15, y: 300 }] }));
    expect(labels().map(({ textContent, style }) => [textContent, style.left, style.top])).toEqual([["14", "100px", "200px"], ["15", "100px", "300px"]]);
    expect(drawn).toEqual(["n1"]);
  });

  it("keeps a number whole on a control at the edge of the screen", () => {
    show(numbers({ marks: [{ ...mark, x: -30, y: -9 }, { ...mark, n: 2, x: window.innerWidth - 3, y: window.innerHeight - 2 }] }));
    expect(labels().map(({ style }) => [style.left, style.top])).toEqual([["11px", "8px"], [`${window.innerWidth - 12}px`, `${window.innerHeight - 9}px`]]);
  });

  it("shows where the control is that is asked about", () => {
    show(numbers({ outlined: true }));
    const { style } = document.querySelector<HTMLElement>("[data-part=number-box]") as HTMLElement;
    expect([style.left, style.top, style.width, style.height]).toEqual(["100px", "200px", "80px", "24px"]);
    show(numbers());
    expect(document.querySelector("[data-part=number-box]")).toBeNull();
  });

  it("takes them all away, and says nothing of that", () => {
    show(numbers());
    show(null);
    expect(labels()).toEqual([]);
    expect(drawn).toEqual(["n1"]);
  });

  it("is told to nobody who listens to the screen, and leaves the guide's marks alone", () => {
    show(numbers());
    expect(labels()[0]?.closest("[aria-hidden=true]")).not.toBeNull();
    expect(document.querySelector("#root .ink")).not.toBeNull();
  });
});
