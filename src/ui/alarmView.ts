import { fill, textIn, type UiLocale, type UiText } from "../i18n";
import { el } from "./dom";

/** One entry of timers.json that rings. `due`: seconds since 1970. `at`: a minute on this computer's clock. Mirrors `Ring` in src-tauri/src/timers.rs. */
export interface Ring {
  id: string;
  kind: "timer" | "alarm" | "reminder";
  due?: number;
  at?: string;
  text: string;
  late: boolean;
}

/** `unread`: the timers' file, when it cannot be read. */
export interface Ringing {
  rings: Ring[];
  unread: string | null;
}

export type AlarmAnswer = "stop" | "snooze" | "aside" | "close";

export interface AlarmDeps {
  answer(answer: AlarmAnswer): Promise<unknown>;
  tone: { play(repeats: boolean): void; stop(): void };
  locale(): UiLocale;
  now(): Date;
}

function clock(ring: Ring, { locale, now }: AlarmDeps): string {
  const when = new Date(ring.due === undefined ? (ring.at as string) : ring.due * 1000);
  const today = when.toDateString() === now().toDateString();
  return new Intl.DateTimeFormat(locale(), { hour: "2-digit", minute: "2-digit", ...(today ? {} : { weekday: "short", day: "numeric", month: "short" }) }).format(when);
}

function row(name: string, detail: string): HTMLElement {
  return el("div", { class: "alarm-row" }, [el("div", { class: "alarm-name" }, [name]), el("div", { class: "alarm-detail" }, [detail])]);
}

/** Draws what rings, and sounds when something begins to. */
export function createAlarmView(root: HTMLElement, deps: AlarmDeps): (ringing: Ringing) => void {
  let known = new Set<string>();

  const ringRow = (ring: Ring, text: UiText["alarm"]): HTMLElement =>
    row(ring.text || text[ring.kind], ring.late ? fill(text.wasDue, { time: clock(ring, deps) }) : clock(ring, deps));

  const button = (label: string, answer: AlarmAnswer, note: HTMLElement, look = "btn"): HTMLButtonElement => {
    const made = el("button", { class: look, type: "button", "data-answer": answer }, [label]);
    made.addEventListener("click", () => {
      deps.tone.stop();
      deps.answer(answer).catch((error: unknown) => {
        note.textContent = fill(textIn(deps.locale()).alarm.notChanged, { error: String(error) });
      });
    });
    return made;
  };

  const sound = (rings: Ring[], unread: boolean): void => {
    const names = [...rings.map(({ id, due, at }) => `${id} ${due ?? at}`), ...(unread ? ["unread"] : [])];
    const begun = names.filter((name) => !known.has(name));
    known = new Set(names);
    if (names.length === 0) deps.tone.stop();
    else if (begun.length > 0) deps.tone.play(rings.some((ring, n) => !ring.late && begun.includes(names[n] as string)));
  };

  return ({ rings, unread }) => {
    const text = textIn(deps.locale()).alarm;
    const note = el("div", { class: "alarm-note", role: "alert" });
    const rows = rings.map((ring) => ringRow(ring, text));
    if (unread !== null) rows.push(row(text.unread, fill(text.unreadDetail, { path: unread })));
    const buttons = [
      ...(rings.length > 0 ? [button(text.stop, "stop", note, "btn primary"), button(text.snooze, "snooze", note)] : []),
      ...(unread === null ? [] : [button(text.aside, "aside", note), button(text.close, "close", note)]),
    ];
    root.replaceChildren(el("div", { class: "glass alarm", role: "alertdialog", "aria-label": "openSkydive" }, [el("div", { class: "alarm-rows" }, rows), note, el("div", { class: "alarm-buttons" }, buttons)]));
    sound(rings, unread !== null);
  };
}
