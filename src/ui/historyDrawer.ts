import { historyMeta, historyWhen, inSentenceCase } from "../core/format";
import type { HistoryItem } from "../settings/api";
import { el, setAttr, setShown } from "./dom";
import { MODES, modeInfo } from "./modes";

/** Reads the finished tasks, newest first. */
export type ReadHistory = () => Promise<HistoryItem[]>;

interface Row {
  node: HTMLElement;
  head: HTMLElement;
  body: HTMLElement;
  reuse: HTMLButtonElement;
}

/** The finished tasks, inside the panel: one line each, and one at a time opened in full. */
export class HistoryDrawer {
  readonly node = el("ul", { class: "drawer past", "data-part": "history-drawer", "aria-label": "History" });
  private rows: Row[] = [];
  private shown = false;
  private zh = false;
  private ru = false;
  private busy = false;

  constructor(
    private readonly read: ReadHistory,
    private readonly onReuse: (text: string) => void,
  ) {}

  update(shown: boolean, busy: boolean, zh = false, ru = false): void {
    const changed = zh !== this.zh || ru !== this.ru;
    this.zh = zh;
    this.ru = ru;
    setAttr(this.node, "aria-label", zh ? "历史" : ru ? "История" : "History");
    setShown(this.node, shown);
    const ended = this.busy && !busy;
    this.busy = busy;
    for (const row of this.rows) row.reuse.disabled = busy;
    if (shown && ((ended && !this.inUse()) || !this.shown || changed)) void this.load();
    this.shown = shown;
  }

  /** A row the person reads, or has the keyboard on, stays until the drawer opens again. */
  private inUse(): boolean {
    return this.node.contains(document.activeElement) || this.rows.some((row) => !row.body.hidden);
  }

  private async load(): Promise<void> {
    // A task that just ended is kept right after this draw.
    await Promise.resolve();
    try {
      this.fill(await this.read());
    } catch (error) {
      this.say(`The history could not be read: ${error instanceof Error ? error.message : String(error)}`);
    }
  }

  private say(words: string): void {
    this.rows = [];
    this.node.replaceChildren(el("li", { class: "past-empty" }, [words]));
  }

  private fill(items: HistoryItem[]): void {
    if (items.length === 0) return this.say(this.zh ? "暂无已结束的任务。" : this.ru ? "Завершённых задач пока нет." : "No finished tasks yet.");
    this.rows = items.map((item) => this.row(item));
    this.node.replaceChildren(...this.rows.map((row) => row.node));
  }

  private row(item: HistoryItem): Row {
    const request = inSentenceCase(item.request);
    const head = el("button", { type: "button", class: "past-head", "aria-expanded": "false" }, [
      el("span", { class: "past-dot", "aria-hidden": "true" }),
      el("span", { class: "past-request" }, [request]),
      el("span", { class: "past-when" }, [historyWhen(item.atMs, Date.now(), this.zh, this.ru)]),
    ]);
    const reuse = el("button", { type: "button", class: "btn past-reuse" }, [this.zh ? "编辑并重新执行" : this.ru ? "Открыть и повторить" : "Edit and run again"]);
    reuse.disabled = this.busy;
    reuse.addEventListener("click", () => this.onReuse(item.request));
    const known = MODES.find((info) => info.mode === item.mode);
    const mode = known === undefined ? item.mode : modeInfo(known.mode, this.zh, this.ru).label;
    const body = el("div", { class: "past-body" }, [
      el("p", { class: "past-summary" }, [item.summary || item.outcome]),
      el("p", { class: "past-meta" }, [`${mode} · ${historyMeta(item.steps, item.durationMs, this.zh, this.ru)}`]),
      reuse,
    ]);
    body.hidden = true;
    const row = { node: el("li", { "data-outcome": item.outcome }, [head, body]), head, body, reuse };
    head.addEventListener("click", () => this.open(row.body.hidden ? row : null));
    return row;
  }

  private open(chosen: Row | null): void {
    for (const row of this.rows) {
      setAttr(row.head, "aria-expanded", String(row === chosen));
      setShown(row.body, row === chosen);
    }
  }
}
