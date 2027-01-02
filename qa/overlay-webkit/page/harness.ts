// The overlay's bar view, wired as src/main.ts wires it in a browser, but with a transport the QA driver feeds.
// Only the product's own view, controller and reducer run here; nothing in src/ is changed.
import { parseEvent, serializeCommand, type AgentCommand } from "../../../src/core/protocol";
import { routeShortcut } from "../../../src/core/shortcutRouter";
import { NO_KEY_LABELS } from "../../../src/core/shortcuts";
import type { AgentTransport, EventListener } from "../../../src/transport/transport";
import { Controller } from "../../../src/ui/controller";
import { createView, SEEN_AFTER_MS } from "../../../src/ui/view";
import { COMPUTERS, datesOn } from "../../../tests/historyDates";

class QaTransport implements AgentTransport {
  readonly sent: string[] = [];
  private readonly listeners = new Set<EventListener>();
  onEvent(listener: EventListener): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
  send(command: AgentCommand): void {
    this.sent.push(serializeCommand(command));
  }
  /** One bridge line, read by the product's own parser. */
  line(json: Record<string, unknown>): boolean {
    const event = parseEvent(JSON.stringify({ dir: "event", ...json }));
    if (event === null) return false;
    for (const listener of this.listeners) listener(event);
    return true;
  }
}

const root = document.getElementById("root") as HTMLElement;
const transport = new QaTransport();
let controller: Controller | null = null;
const log: string[] = [];
const t0 = performance.now();
const stamp = (what: string): void => void log.push(`${(performance.now() - t0).toFixed(0)}ms ${what}`);
const show = createView(root, (intent) => {
  if (intent.type === "seen" || intent.type === "picture") stamp(`intent ${JSON.stringify(intent)}`);
  controller?.handle(intent);
}, () => NO_KEY_LABELS, false, async () => []);
controller = new Controller({
  transport,
  render: show,
  clock: () => Date.now(),
  newTaskId: () => `task-${Math.random().toString(36).slice(2, 8)}`,
  openPane: () => {},
});
const active = controller;

// An offscreen page is hidden (`document.hidden`), and a hidden page sees nothing: the view waits until it is
// visible. To check the layout rules offscreen, the driver makes the page say it is visible, as a window brought on
// screen does: the same getters and the same `visibilitychange` event the view reads.
let pretendVisible = false;
const realHidden = Object.getOwnPropertyDescriptor(Document.prototype, "hidden")?.get;
const realState = Object.getOwnPropertyDescriptor(Document.prototype, "visibilityState")?.get;
Object.defineProperty(document, "hidden", {
  configurable: true,
  get: () => (pretendVisible ? false : (realHidden?.call(document) as boolean)),
});
Object.defineProperty(document, "visibilityState", {
  configurable: true,
  get: () => (pretendVisible ? "visible" : (realState?.call(document) as DocumentVisibilityState)),
});

// What the QA driver reads and does, through the same intents the UI and the shortcuts use.
const qa = {
  /** Makes the page say it is visible (true) or as WebKit has it (false), and tells the page it changed. */
  pretendVisible: (on: boolean) => {
    pretendVisible = on;
    document.dispatchEvent(new Event("visibilitychange"));
    return [document.visibilityState, document.hidden];
  },
  log,
  stamp,
  sent: transport.sent,
  line: (json: Record<string, unknown>) => transport.line(json),
  handle: (intent: Parameters<Controller["handle"]>[0]) => active.handle(intent),
  toggle: () => active.toggle(),
  /** What Cmd+Enter does: the shortcut router decides, then the controller. */
  allowKey: () => {
    const intent = routeShortcut("allow", active.current);
    if (intent !== null) active.handle(intent);
    return intent;
  },
  state: () => {
    const s = active.current;
    return { phase: s.phase, view: s.view, task: s.task, picture: s.confirm?.picture ?? null, seen: s.confirm?.seen ?? null };
  },
  scroller: () => root.querySelector<HTMLElement>('[data-part="panel-body"]'),
  /**
   * Stays where the panel is until the view has counted what is in view: it looks at the start and at the end, as on a
   * scroll event. A hidden page's own scroll events and timers can come a second late.
   */
  dwell: async () => {
    const look = (): void => void qa.scroller()?.dispatchEvent(new Event("scroll"));
    look();
    const from = performance.now();
    while (performance.now() - from < SEEN_AFTER_MS + 50) await new Promise((done) => setTimeout(done, 50));
    look();
  },
  /** The Allow button, as drawn: present, enabled, and in the panel's visible area below nothing. */
  buttons: () => [...root.querySelectorAll<HTMLButtonElement>('[data-part="ask-foot"] .actions button')].map((b) => ({
    label: b.textContent ?? "",
    disabled: b.disabled,
  })),
  rects: () => {
    const r = (sel: string) => {
      const n = root.querySelector(sel);
      if (n === null) return null;
      const { top, bottom } = n.getBoundingClientRect();
      return { top: Math.round(top), bottom: Math.round(bottom) };
    };
    const body = qa.scroller();
    return {
      body: r('[data-part="panel-body"]'),
      scrollTop: body?.scrollTop ?? null,
      scrollMax: body === null ? null : body.scrollHeight - body.clientHeight,
      picture: r('[data-part="preview"]'),
      question: r('[data-part="question"]'),
      screenText: r(".ask-block.screen-text"),
      buttons: r('[data-part="ask-foot"] > .actions'),
      foot: r('[data-part="ask-foot"]'),
    };
  },
  /** The scroll hint and its "Show the rest" button, as drawn, with the button's full rectangle. */
  hint: () => {
    const hint = root.querySelector<HTMLElement>('[data-part="scroll-hint"]');
    const rest = root.querySelector<HTMLButtonElement>('[data-part="show-rest"]');
    const box = (n: Element | null) => {
      if (n === null || !n.isConnected) return null;
      const { left, top, right, bottom } = n.getBoundingClientRect();
      return { left: Math.round(left), top: Math.round(top), right: Math.round(right), bottom: Math.round(bottom) };
    };
    const allow = [...root.querySelectorAll<HTMLButtonElement>('[data-part="ask-foot"] .actions button')].find((b) =>
      b.classList.contains("primary"),
    );
    return {
      shown: hint !== null && hint.isConnected,
      text: hint?.isConnected === true ? (hint.querySelector(".scroll-hint-text")?.textContent ?? "") : "",
      rest: box(rest),
      restDisabled: rest?.disabled ?? null,
      allow: box(allow ?? null),
    };
  },
  /** Says `words` while the task is held: whether the pill shows their end, whether it cut their start, and its whole text. */
  say: (words: string) => {
    qa.line({ type: "voice_activity", state: "hearing", text: words, resumes: true });
    const title = root.querySelector<HTMLElement>('[data-part="pill"] [data-part="title"]') as HTMLElement;
    const text = title.firstChild as Text;
    const box = title.getBoundingClientRect();
    const letter = (at: number): DOMRect => {
      const range = document.createRange();
      range.setStart(text, at);
      range.setEnd(text, at + 1);
      return range.getBoundingClientRect();
    };
    // The word said last, without the closing quote, whose side follows the sentence's direction.
    const last = letter(text.length - 2);
    const first = letter(0);
    return { end: last.left >= box.left - 1 && last.right <= box.right + 1, cut: first.left < box.left - 1 || first.right > box.right + 1, whole: text.data === `“${words}”` && title.title === text.data };
  },
  /**
   * What of the question or the failure on screen is not wholly in view: cut off, outside a window `width` wide or the
   * panel's scroll area. The pill's text and buttons, or the panel's.
   */
  outOfView: (width: number) => {
    const inPanel = root.querySelector('[data-part="panel"]') !== null;
    const parts = inPanel
      ? ['[data-part="question"]', '.result:not([hidden]) .answer', '.result:not([hidden]) .detail', '.ask-foot button']
      : ['[data-part="title"]', '[data-part="meta"]', '.actions button'];
    const area = qa.scroller()?.getBoundingClientRect();
    const start = root.getBoundingClientRect().left;
    return parts.flatMap((selector) => [...root.querySelectorAll<HTMLElement>(selector)]).filter((n) => n.getClientRects().length > 0).filter((n) => {
      const { left, right, top, bottom } = n.getBoundingClientRect();
      // An icon has no words to cut, and what it takes a click on is larger than it looks.
      const cut = n.textContent !== "" && (n.scrollWidth > n.clientWidth + 1 || n.scrollHeight > n.clientHeight + 2);
      const inside = n.closest(".panel-body") === null || area === undefined || (top >= area.top - 1 && bottom <= area.bottom + 1);
      return cut || !inside || right - left < 5 || left < start || right > start + width;
    }).map((n) => n.getAttribute("aria-label") ?? n.textContent ?? "");
  },
  /** The computers on which History's English dates differ from the table, with what WebKit wrote. */
  wrongDates: () => COMPUTERS.map(([system, ...dates]) => ({ system, dates, wrote: datesOn(system) })).filter(({ dates, wrote }) => dates.join() !== wrote.join()),
  /** Where the keyboard focus is: the focused element's data-part, or its tag when it has none. */
  focused: () => {
    const at = document.activeElement;
    return at?.getAttribute("data-part") ?? at?.tagName.toLowerCase() ?? null;
  },
  /** Presses "Show the rest", as a click does. */
  showRest: () => {
    const rest = root.querySelector<HTMLButtonElement>('[data-part="show-rest"]');
    if (rest === null || !rest.isConnected || rest.disabled) return false;
    rest.click();
    return true;
  },
  /** The element drawn at a point of the page, by its data-part or text. */
  at: (x: number, y: number) => {
    const n = document.elementFromPoint(x, y);
    const b = n?.closest("button");
    return b === null || b === undefined ? (n?.getAttribute("data-part") ?? n?.className ?? null) : `button:${b.textContent ?? ""}`;
  },
};
(window as unknown as { qa: typeof qa }).qa = qa;

// Count frames and scroll events, to tell whether offscreen WebKit runs them at all.
const counts = { raf: 0, scroll: 0, resize: 0 };
(window as unknown as { qaCounts: typeof counts }).qaCounts = counts;
const frame = (): void => {
  counts.raf += 1;
  requestAnimationFrame(frame);
};
requestAnimationFrame(frame);
document.addEventListener("scroll", () => void (counts.scroll += 1), { capture: true, passive: true });
new ResizeObserver(() => void (counts.resize += 1)).observe(root);
